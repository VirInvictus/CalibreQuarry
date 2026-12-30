"""``--template``: one line per book, laid out by the caller (#449).

A template holds plain ``{field}`` names. Values are text by the time they are
placed, so a template can't reach into Python objects, and a value can't add a
line or a column to the output."""

from __future__ import annotations

import re
import string
import unicodedata
from collections.abc import Callable, Iterable

from cquarry.db import CalibreDB
from cquarry.helpers import (
    SENTINEL_DATE_PREFIXES,
    format_stars,
    normalize_rating,
    unpipe_author,
)

from cquarry_cli.modes.common import series_index_value


class TemplateError(ValueError):
    """A template that can't be used; the message says which part."""


def _date(value) -> str:
    text = str(value or "")
    return "" if text.startswith(SENTINEL_DATE_PREFIXES) else text[:10]


def _joined(value) -> str:
    return ", ".join(str(item) for item in value or ())


def _stars(rating) -> str:
    # " [★★★☆☆ 3.0/5]" in the listings; the number is {rating}.
    return format_stars(normalize_rating(rating)).strip(" []").partition(" ")[0]


def _identifiers(value) -> str:
    return ", ".join(f"{key}:{value[key]}" for key in sorted(value or {}))


#: Every built-in field, and how a book row becomes its text.
FIELDS: dict[str, Callable[[dict], object]] = {
    "id": lambda b: b["id"],
    "title": lambda b: b["title"],
    "authors": lambda b: " & ".join(unpipe_author(a) for a in (b["authors"] or ())),
    "author_sort": lambda b: b["author_sort"],
    "series": lambda b: b["series"],
    "series_index": lambda b: (
        series_index_value(b["series_index"]) if b["series"] else ""
    ),
    "tags": lambda b: _joined(b["tags"]),
    "formats": lambda b: _joined(b["formats"]),
    "languages": lambda b: _joined(b["languages"]),
    "publisher": lambda b: b["publisher"],
    "pubdate": lambda b: _date(b.get("pubdate")),
    "pubyear": lambda b: _date(b.get("pubdate"))[:4],
    "added": lambda b: _date(b["timestamp"]),
    "modified": lambda b: _date(b.get("last_modified")),
    "rating": lambda b: normalize_rating(b["rating"]),
    "stars": lambda b: _stars(b["rating"]),
    "pages": lambda b: b.get("pages"),
    "identifiers": lambda b: _identifiers(b.get("identifiers")),
    "uuid": lambda b: b.get("uuid"),
}

_ESCAPES = {"t": "\t", "n": "\n", "\\": "\\"}
_WIDTH = re.compile(r"[<>^]?\d{0,3}(?:\.\d{1,3})?")


def _unescape(template: str) -> str:
    def replace(match: re.Match) -> str:
        try:
            return _ESCAPES[match[1]]
        except KeyError:
            raise TemplateError(
                f"unknown escape {match[0]!r}; use \\t, \\n or \\\\"
            ) from None

    return re.sub(r"\\(.?)", replace, template, flags=re.DOTALL)


def _one_line(value) -> str:
    """Text that stays in its place: control and line characters become spaces,
    and characters that reorder text are dropped."""
    out = []
    for char in str(value):
        kind = unicodedata.category(char)
        if kind in ("Cc", "Cs", "Zl", "Zp"):
            out.append(" ")
        elif unicodedata.bidirectional(char) in _REORDERING:
            continue
        else:
            out.append(char)
    return "".join(out)


_REORDERING = {"LRE", "RLE", "LRO", "RLO", "PDF", "LRI", "RLI", "FSI", "PDI"}


class BookTemplate:
    """A checked template. ``render(book)`` returns the book's line."""

    def __init__(self, template: str):
        if not template.strip():
            raise TemplateError("it is blank")
        try:
            parts = list(string.Formatter().parse(_unescape(template)))
        except TemplateError:
            raise
        except ValueError as e:
            raise TemplateError(
                f"{e}; write {{{{ or }}}} for a literal brace"
            ) from None
        self._parts: list[tuple[str, str | None, str]] = []
        self.columns: list[str] = []
        for text, field, spec, conversion in parts:
            if field is None:
                self._parts.append((text, None, ""))
                continue
            if field.startswith("#") and len(field) > 1:
                field = field.casefold()
                if field not in self.columns:
                    self.columns.append(field)
            elif field not in FIELDS:
                raise TemplateError(
                    f"unknown field {{{field}}}; use {', '.join(FIELDS)} "
                    "or a custom column such as {#genre}"
                )
            if conversion is not None:
                raise TemplateError(
                    f"{{{field}!{conversion}}}: conversions aren't used"
                )
            if not _WIDTH.fullmatch(spec or ""):
                raise TemplateError(
                    f"{{{field}:{spec}}}: only a width such as {{{field}:>6}} or "
                    f"{{{field}:<40.40}} can follow the name"
                )
            self._parts.append((text, field, spec or ""))
        if not any(field for _, field, _ in self._parts):
            raise TemplateError("it names no field, such as {title}")
        self._maps: dict[str, dict] = {}

    def bind(self, db: CalibreDB) -> BookTemplate:
        """Read the custom columns the template names."""
        known = {
            f"#{m['label']}".casefold(): m["datatype"]
            for m in db.get_custom_columns().values()
        }
        for column in self.columns:
            if column not in known:
                raise TemplateError(
                    f"unknown custom column {{{column}}}; this library has "
                    + (", ".join(sorted(known)) or "none")
                )
            values = db.load_custom_column(column)
            if known[column] == "datetime":
                values = {book: _date(value) for book, value in values.items()}
            elif known[column] == "bool":
                yes_no = {True: "yes", False: "no"}
                values = {book: yes_no.get(value, "") for book, value in values.items()}
            self._maps[column] = values
        return self

    def _value(self, book: dict, field: str) -> str:
        if field in FIELDS:
            value = FIELDS[field](book)
        else:
            value = self._maps[field].get(book["id"])
            if isinstance(value, (list, tuple)):
                value = _joined(value)
        return "" if value is None else _one_line(value)

    def missing(self, book: dict) -> list[str]:
        """The named fields this book has no value for."""
        return [
            field
            for _, field, _ in self._parts
            if field and not self._value(book, field).strip()
        ]

    def render(self, book: dict) -> str:
        return "".join(
            text + (format(self._value(book, field), spec) if field else "")
            for text, field, spec in self._parts
        )

    def write(self, books: Iterable[dict], stream) -> None:
        for book in books:
            stream.write(self.render(book) + "\n")


#: The options that also say what a line shows; a template replaces them.
_REPLACED = (
    ("format", "--format"),
    ("fields", "--fields"),
    ("count_only", "--count"),
    ("ids_only", "--ids-only"),
    ("summarize", "--summarize"),
    ("show_id", "--show-id"),
    ("show_tags", "--show-tags"),
    ("show_custom", "--show-custom"),
    ("show_author_details", "--show-author-details"),
    ("plugin_data", "--plugin-data"),
    ("pick_field", "--pick-field"),
)


def from_args(args) -> BookTemplate | None:
    """The template these arguments ask for, or None."""
    if args.template is None:
        return None
    for dest, flag in _REPLACED:
        if getattr(args, dest, None) not in (None, False, []):
            raise TemplateError(f"it says what each line shows, so leave out {flag}")
    return BookTemplate(args.template)
