"""The book card (``--show-card ID``): one book at a glance (#362).

``--book`` is the full record. The card shows what you would look at when
picking something to read: title, series, authors and the description, with
its formatting. Everything else is off until the ``book_card`` section of the
configuration file, or ``--card-fields``, asks for it.
"""

from __future__ import annotations

import re
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cquarry.config import CONFIG_FILE, load_config
from cquarry.db import CalibreDB
from cquarry.helpers import (
    SENTINEL_DATE_PREFIXES,
    format_stars,
    normalize_author_display,
    normalize_rating,
    strip_html,
)
from vir_tui import (
    Document,
    Heading,
    ListItem,
    Paragraph,
    Quote,
    Span,
    html_to_document,
    images_enabled,
    place_image,
    render_document,
)

from cquarry_cli import style
from cquarry_cli.modes.common import series_index_value
from cquarry_cli.modes.detail import _fmt_custom, _human_size
from cquarry_cli.output import open_output

CONFIG_KEY = "book_card"
_MIN_WIDTH, _DEFAULT_WIDTH, _MAX_WIDTH = 24, 78, 200
_DEFAULT_LINES = 20
# Stands in for a line break while vir-tui parses the description.
_BREAK = "\ue000"


class CardError(ValueError):
    """A card setting that can't be used."""


# --- fields --------------------------------------------------------------------------


def _date(value) -> str:
    text = str(value or "")
    return "" if text.startswith(SENTINEL_DATE_PREFIXES) else text[:10]


def _progress(dossier) -> str:
    shown = []
    for row in dossier["reading_positions"]:
        if isinstance(row.get("pos_frac"), (int, float)):
            where = row.get("device") or row.get("format") or ""
            shown.append(f"{row['pos_frac'] * 100:.0f}% {where}".strip())
    return ", ".join(shown)


#: Every optional field: its label on the card and how to read it.
FIELDS: dict[str, tuple[str, Callable[[dict], Any]]] = {
    "publisher": ("Publisher", lambda d: d["book"]["publisher"]),
    "published": ("Published", lambda d: _date(d["book"].get("pubdate"))),
    "tags": ("Tags", lambda d: ", ".join(d["book"]["tags"] or ())),
    "rating": (
        "Rating",
        lambda d: (
            format_stars(stars)
            if (stars := normalize_rating(d["book"]["rating"])) is not None
            else ""
        ),
    ),
    "languages": ("Languages", lambda d: ", ".join(d["book"]["languages"] or ())),
    "pages": ("Pages", lambda d: d["book"].get("pages") or ""),
    "formats": ("Formats", lambda d: ", ".join(sorted(d["formats"]))),
    "size": (
        "Size",
        lambda d: _human_size(d["book"]["size"]) if d["book"].get("size") else "",
    ),
    "identifiers": (
        "Identifiers",
        lambda d: ", ".join(
            f"{kind}:{value}"
            for kind, value in sorted((d["book"].get("identifiers") or {}).items())
        ),
    ),
    "progress": ("Progress", _progress),
    "added": ("Added", lambda d: _date(d["book"].get("timestamp"))),
    "id": ("Book ID", lambda d: d["book"]["id"]),
}


@dataclass(frozen=True)
class Settings:
    fields: tuple[str, ...] = ()
    columns: tuple[str, ...] = ()
    width: int = _DEFAULT_WIDTH
    description_lines: int = _DEFAULT_LINES
    cover: str = "auto"  # "auto" renders on a graphics-capable terminal; "off" never


def _names(values: Sequence[Any], where: str) -> list[str]:
    """Known field names, in the card's own order, or a refusal."""
    unknown = [str(v) for v in values if v not in FIELDS]
    if unknown:
        raise CardError(
            f"{where}: unknown field {', '.join(unknown)}; the fields are "
            f"{', '.join(FIELDS)}"
        )
    return [name for name in FIELDS if name in values]


def _column(value: Any, where: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"#[a-z][a-z0-9_]*", value):
        raise CardError(f"{where}: {value!r} is not a column name such as #audience")
    return value


def read_settings(config: Mapping[str, Any]) -> Settings:
    """The ``book_card`` section, checked; anything unknown is refused."""
    section = config.get(CONFIG_KEY)
    if section is None:
        return Settings()
    where = f"{CONFIG_KEY} in {CONFIG_FILE}"
    if not isinstance(section, dict):
        raise CardError(f"{where} must be a JSON object")
    known = {"fields", "columns", "width", "description_lines", "cover"}
    if unknown := sorted(set(section) - known):
        raise CardError(
            f"{where}: unknown setting {', '.join(unknown)}; the settings are "
            f"{', '.join(sorted(known))}"
        )
    fields = section.get("fields", {})
    if not isinstance(fields, dict) or not all(
        isinstance(on, bool) for on in fields.values()
    ):
        raise CardError(f"{where}: fields must map each name to true or false")
    _names(list(fields), where)
    columns = section.get("columns", [])
    if not isinstance(columns, list):
        raise CardError(f'{where}: columns must be a list such as ["#audience"]')
    numbers = {}
    for name, default, low, high in (
        ("width", _DEFAULT_WIDTH, _MIN_WIDTH, _MAX_WIDTH),
        ("description_lines", _DEFAULT_LINES, 0, 10_000),
    ):
        value = section.get(name, default)
        if type(value) is not int or not low <= value <= high:
            raise CardError(f"{where}: {name} must be a number from {low} to {high}")
        numbers[name] = value
    cover = section.get("cover", "auto")
    if cover not in ("auto", "off"):
        raise CardError(f'{where}: cover must be "auto" or "off"')
    return Settings(
        fields=tuple(_names([n for n, on in fields.items() if on], where)),
        columns=tuple(_column(value, where) for value in columns),
        cover=cover,
        **numbers,
    )


def choose_fields(settings: Settings, text: str) -> Settings:
    """``--card-fields``: this list instead of the configured one."""
    names = [part.strip() for part in text.split(",")]
    if not all(names):
        raise CardError("--card-fields has a blank name")
    if names == ["none"]:
        names = []
    columns = [_column(name, "--card-fields") for name in names if name[0] == "#"]
    plain = [name for name in names if name[0] != "#"]
    fields = FIELDS if plain == ["all"] else _names(plain, "--card-fields")
    return Settings(
        tuple(fields),
        tuple(columns),
        settings.width,
        settings.description_lines,
        settings.cover,
    )


# --- the description -----------------------------------------------------------------


def _join_paragraphs(found: re.Match) -> str:
    """One quote or list item, its paragraphs turned into line breaks."""
    text = re.sub(r"(?i)</p>\s*<p\b[^>]*>", _BREAK, found[0])
    return re.sub(r"(?i)</?p\b[^>]*>", "", text)


def _description(html: str) -> list[tuple[Any, list[Any]]]:
    """The stored comments as blocks; each block's lines are kept apart.

    vir-tui reads a small set of tags and treats the rest as plain text, so
    adjoining ``<div>`` blocks and table cells would run together, and a quote
    made of paragraphs would lose its marker."""
    text = html.replace("\r\n", "\n").replace(_BREAK, "")
    if not re.search(r"<[A-Za-z!/][^<>]*>", text):
        text = text.replace("<", "&lt;")
        text = re.sub(r"\n[ \t]*\n\s*", "</p><p>", text.strip()).replace("\n", _BREAK)
        text = f"<p>{text}</p>"
    text = re.sub(r"(?i)<br\b[^>]*>", _BREAK, text)
    text = re.sub(r"(?i)</?(td|th)\b[^>]*>", " ", text)
    text = re.sub(
        r"(?i)</?(div|section|article|table|tbody|thead|tr|hr|dl|dt|dd)\b[^>]*>",
        "</p><p>",
        text,
    )
    for tag in ("blockquote", "li"):
        text = re.sub(rf"(?is)<{tag}\b(?:(?!</?{tag}\b).)*", _join_paragraphs, text)
    text = re.sub(r"(?i)(</(blockquote|h[1-6])>)", r"\1<p>", text)
    blocks = []
    for block in html_to_document(text).blocks:
        lines: list[list[Span]] = [[]]
        for span in block.spans:
            first, *rest = span.text.split(_BREAK)
            lines[-1].append(Span(first, span.style))
            lines.extend([Span(part, span.style)] for part in rest)
        while lines and not "".join(s.text for s in lines[-1]).strip():
            lines.pop()
        while lines and not "".join(s.text for s in lines[0]).strip():
            lines.pop(0)
        if lines:
            blocks.append((block, lines))
    return blocks


def _with_spans(block, spans, *, first: bool):
    """``block`` again, holding one of its lines."""
    if isinstance(block, Heading):
        return Heading(block.level, spans)
    if isinstance(block, ListItem):
        marker = block.marker if first else " " * style.cell_width(block.marker)
        return ListItem(marker, block.depth, spans)
    if isinstance(block, Quote):
        return Quote(spans)
    return Paragraph(spans, preformatted=block.preformatted)


# --- drawing -------------------------------------------------------------------------


class _Card:
    """Framed rows. Each row is measured without its colors, so styling never
    moves the border."""

    def __init__(self, width: int, ansi: bool) -> None:
        self.inner = width - 4
        self.ansi = ansi
        self.rows: list[tuple[str, int]] = []

    def blank(self) -> None:
        if self.rows and self.rows[-1][1]:
            self.rows.append(("", 0))

    def text(self, text: str, role: str | None = None, *, indent: int = 0) -> None:
        """Wrapped plain text in one color."""
        line = Paragraph([Span(" ".join(str(text).split()))])
        for row in render_document(
            Document([line]), max(self.inner - indent, 1), ansi=False
        ):
            shown = style.color(row, role, force=True) if self.ansi and role else row
            self.rows.append((" " * indent + shown, indent + style.cell_width(row)))

    def block(self, block) -> None:
        document = Document([block])
        plain = render_document(document, self.inner, ansi=False)
        shown = render_document(document, self.inner, ansi=self.ansi)
        self.rows.extend(
            (row, style.cell_width(bare))
            for row, bare in zip(shown, plain, strict=True)
        )

    def pair(self, label: str, value: str, label_width: int) -> None:
        if self.inner - label_width < 16:
            self.text(label, style.C_DIM)
            self.text(value, indent=2)
            return
        start = len(self.rows)
        self.text(value, indent=label_width)
        row, cells = self.rows[start]
        name = label + " " * (label_width - style.cell_width(label))
        shown = style.color(name, style.C_DIM, force=True) if self.ansi else name
        self.rows[start] = (shown + row[label_width:], cells)

    def lines(self) -> list[str]:
        while self.rows and not self.rows[-1][1]:
            self.rows.pop()
        side, rule = style.glyph("vline"), style.glyph("hline") * (self.inner + 2)
        return [
            style.glyph("tl") + rule + style.glyph("tr"),
            *(
                f"{side} {row}{' ' * max(self.inner - cells, 0)} {side}"
                for row, cells in self.rows
            ),
            style.glyph("bl") + rule + style.glyph("br"),
        ]


def card_lines(
    dossier: dict, settings: Settings, *, width: int, ansi: bool, full: bool = False
) -> list[str]:
    """The finished card. ``width`` is the outer width in terminal cells."""
    book = dossier["book"]
    card = _Card(width, ansi)
    card.text(book["title"] or "Untitled", style.C_TITLE)
    if book["series"]:
        index = book["series_index"]
        dot = "·" if style.glyph("vline") != "|" else "-"
        number = (
            f" {dot} Book {series_index_value(index):g}" if index is not None else ""
        )
        card.text(f"{book['series']}{number}", style.C_DIM)
    if book["authors"]:
        card.text(normalize_author_display(book["authors"]))

    blocks = _description((dossier.get("comments") or {}).get("html") or "")
    if blocks:
        card.blank()
        card.text("ABOUT", style.C_HEADER)
        start, previous = len(card.rows), None
        for block, lines in blocks:
            # A heading stays with what follows; list items stay together.
            if not isinstance(previous, (Heading, type(None))) and not (
                isinstance(block, ListItem) and isinstance(previous, ListItem)
            ):
                card.blank()
            for number, spans in enumerate(lines):
                if any(span.text.strip() for span in spans):
                    card.block(_with_spans(block, spans, first=number == 0))
                else:
                    card.blank()
            previous = block
        limit = settings.description_lines
        # One extra line is shorter than the note that would replace it.
        if not full and len(card.rows) - start > limit + 1:
            hidden = sum(1 for _row, cells in card.rows[start + limit :] if cells)
            del card.rows[start + limit :]
            card.text(f"{hidden} more lines: add --card-full", style.C_DIM)

    details = [(FIELDS[n][0], FIELDS[n][1](dossier)) for n in settings.fields]
    for name in settings.columns:
        column = dossier["custom_columns"].get(name)
        if column is None:
            print(f"NOTE: this library has no column {name}.", file=sys.stderr)
            continue
        value = column["value"]
        if value is not None and value != "" and value != []:
            kind = column["datatype"]
            value = {
                "comments": lambda v: strip_html(str(v)),
                "datetime": _date,
                "bool": lambda v: "yes" if v else "no",
            }.get(kind, _fmt_custom)(value)
            details.append((column["name"] or name, value))
    details = [(label, str(v)) for label, v in details if v is not None and str(v)]
    if details:
        card.blank()
        label_width = max(style.cell_width(label) for label, _v in details) + 2
        for label, value in details:
            card.pair(label, value, label_width)
    return card.lines()


# --- the optional terminal cover (#362's image slice; vir-tui 2.12.1) --------------

# The rendered cover targets about a third of a normal card width, capped:
# big enough to recognize, never the whole terminal.
_COVER_COLUMNS = 26
_CELL_ASPECT = 0.5  # terminal cells are ~twice as tall as wide
_MAX_COVER_PAYLOAD = 8 * 1024 * 1024  # vir_tui.graphics' bound


def _cover_png_bytes(cover_path) -> tuple[bytes, int, int] | None:
    """One cover file to (PNG payload, columns, rows), or None when the
    optional adapter cannot produce one. Pillow is the documented
    optional adapter (a JPEG cover cannot travel as a Kitty wire
    format); without it, an unreadable file, or an over-bound result,
    the card stays text-only. Never raises."""
    try:
        from PIL import Image  # the optional adapter; not a dependency

        with Image.open(cover_path) as image:
            width, height = image.size
            rgb = image.convert("RGB")
        import io

        buffer = io.BytesIO()
        rgb.save(buffer, format="PNG")
        payload = buffer.getvalue()
    except Exception:
        return None
    if not payload or len(payload) > _MAX_COVER_PAYLOAD:
        return None
    columns = min(_COVER_COLUMNS, max(1, width))
    # Terminal cells are roughly twice as tall as they are wide: the
    # image's raw pixel aspect against bare column counts produced a
    # reservation (and display) twice the intended height (live smoke
    # 2026-12-28). The 0.5 factor folds that cell shape in; 26 columns
    # lands the cover near 250px wide, inside the reviewed size band.
    rows = max(
        1,
        round(columns * (height / width) * _CELL_ASPECT) if width else 1,
    )
    return payload, columns, rows


def _gate_reason(db: CalibreDB, book_id: int) -> str | None:
    """Why cover=auto would not render on this run, for the one-line
    stderr notice (#362's discoverability): the env gate, a missing
    Pillow adapter, or no cover file. None when nothing blocks a
    graphics-capable render."""
    import os as _os

    if _os.environ.get("VIR_TUI_IMAGES") != "1":
        return "VIR_TUI_IMAGES=1 is not set (the graphics opt-in)"
    if not images_enabled():
        return "stdout is not an interactive terminal (or a curses session owns it)"
    try:
        from PIL import Image

        del Image
    except ImportError:
        return (
            "the optional Pillow adapter is missing; install with "
            "`uv tool install calibrequarry --with Pillow --force`"
        )
    try:
        if not db.get_cover_path(book_id):
            return "this book has no cover file"
    except OSError:
        return "the cover file could not be read"
    return None


def _prepare_cover(db: CalibreDB, book_id: int, *, notice: bool = False):
    """The prepared cover (payload, columns, rows) or None when nothing
    will render. One decode pass, shared by the reservation and the
    placement. The stderr notice names whichever gate closed, so a
    silently text-only card is never a mystery."""
    if not images_enabled():
        if notice:
            reason = _gate_reason(db, book_id)
            if reason:
                print(f"note: cover not rendered: {reason}", file=sys.stderr)
        return None
    try:
        cover_path = db.get_cover_path(book_id)
        if not cover_path:
            if notice:
                print(
                    "note: cover not rendered: this book has no cover file",
                    file=sys.stderr,
                )
            return None
        prepared = _cover_png_bytes(Path(cover_path))
        if prepared is None:
            if notice:
                print(
                    "note: cover not rendered: the image adapter produced "
                    "nothing (Pillow missing or the payload exceeded the bound)",
                    file=sys.stderr,
                )
            return None
        return prepared
    except OSError:
        return None


def _place_cover(prepared: tuple[bytes, int, int]) -> None:
    """Place the prepared cover at the current cursor. Called after the
    reserved rows exist and the cursor sits at the block's top -- the
    Kitty graphics protocol anchors the image to the grid AT the cursor,
    and newlines printed after a placement scroll the image away before
    the card draws (observed live 2026-12-28: an empty reserved block)."""
    payload, columns, rows = prepared
    place_image(payload, columns=columns, rows=rows, format=100)


def show_card(
    db: CalibreDB,
    book_id: int,
    *,
    fields: str | None = None,
    full: bool = False,
    output: str | None = None,
) -> int:
    """Print or save one book's card. Exit 1 for an unknown book, 2 for a
    setting that can't be used."""
    try:
        settings = read_settings(load_config())
        if fields is not None:
            settings = choose_fields(settings, fields)
    except CardError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    dossier = db.get_book_dossier(book_id, include_comments=True)
    if dossier is None:
        print(f"ERROR: no book with id {book_id} in this library.", file=sys.stderr)
        return 1
    width = settings.width
    terminal = output is None and sys.stdout is not None and sys.stdout.isatty()
    if terminal:
        width = min(width, shutil.get_terminal_size((80, 24)).columns)
    if terminal and settings.cover == "auto":
        # Above the card (the narrow-screen layout #362 describes). The
        # dance: reserve the rows FIRST (at a screen bottom the newlines
        # scroll), park a DECSC mark at the block's end, move up, place
        # into the block, DECRC restores the card's start. Newlines after
        # a placement scroll the image away before the card draws (live
        # smoke 2026-12-28). The notice is stderr-only, never in --output.
        prepared = _prepare_cover(db, book_id, notice=True)
        if prepared is not None:
            rows = prepared[2]
            # A grid-anchored image scrolls with content: if the reserved
            # block plus the card would exceed the window, the card's
            # tail would push the cover off -- stay text-only there.
            screen_rows = shutil.get_terminal_size((80, 24)).lines
            lines = card_lines(
                dossier,
                settings,
                width=max(width, _MIN_WIDTH),
                ansi=output is None and style.use_color(),
                full=full,
            )
            if rows + len(lines) + 2 <= screen_rows:
                print("\n" * rows, end="")
                sys.stdout.write("\x1b7")  # DECSC: the card's cursor position
                sys.stdout.write(f"\x1b[{rows}A")  # up to the block's top
                sys.stdout.flush()
                _place_cover(prepared)
                sys.stdout.write("\x1b8")  # DECRC: card starts here
                sys.stdout.flush()
            sys.stdout.write("\x1b8")  # DECRC: back down, card starts here
            sys.stdout.flush()
    lines = card_lines(
        dossier,
        settings,
        width=max(width, _MIN_WIDTH),
        ansi=output is None and style.use_color(),
        full=full,
    )
    text = "\n".join(lines)
    with open_output(output, db.db_path) as (stream, _path):
        # An ASCII-only terminal shows "?" instead of stopping halfway.
        if encoding := getattr(stream, "encoding", None):
            text = text.encode(encoding, "replace").decode(encoding)
        print(text, file=stream)
    return 0
