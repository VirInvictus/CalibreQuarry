"""Shared invocation and database resolution for the intake commands."""

from collections.abc import Callable, Iterator
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from html.parser import HTMLParser
from itertools import count
import re
import shutil
from pathlib import Path
import sqlite3
import subprocess
import sys
from typing import NamedTuple

from cquarry.helpers import find_db
from cquarry_cli.output import OutputRefusedError, refused_target, validate_output_file


class ToolResult(NamedTuple):
    returncode: int
    stdout: str
    stderr: str


def capture(tool: Callable[[list[str]], int], argv: list[str]) -> ToolResult:
    """Capture a command called by the acquisition pipeline."""
    with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
        rc = invoke(tool, argv)
    return ToolResult(rc, out.getvalue(), err.getvalue())


def invoke(tool, args) -> int:
    try:
        return tool(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1
    except OutputRefusedError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except (OSError, sqlite3.Error, subprocess.TimeoutExpired) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


def resolve_db_path(path: str | None) -> Path | None:
    """Resolve an explicit database or use metadata.db in the current directory."""
    try:
        return Path(find_db(path or "."))
    except FileNotFoundError:
        return None


def report_db_path(
    output: str, database: Path | None, *, create_parent: bool = True
) -> str | None:
    """Preflight an intake report against the selected and destination libraries."""
    selected = str(database) if database else None
    validate_output_file(output, selected, create_parent=create_parent)
    neighbour = Path(output).expanduser().resolve().with_name("metadata.db")
    if neighbour.is_file() and (reason := refused_target(output, str(neighbour))):
        raise OutputRefusedError(f"refusing to write the output: {reason}")
    return selected


def file_operand(path: str | Path) -> str:
    """Spell a leading-dash path so command-line tools read it as a file."""
    name = str(path)
    return str(Path(name).absolute()) if name.startswith("-") else name


def _is_ebook_meta_label(line: str, *, in_markup: bool = False) -> bool:
    """True for one of ``ebook-meta``'s field lines: the label left-justified
    to 20 columns, then ``": "`` and the value (a longer label is followed
    directly). Calibre 9.21 prints the embedded custom columns AFTER the
    Comments section (issue #237), so this is where a comment's prose ends.

    Only a padded label is unmistakable. A label of 20 columns or more looks
    like prose with a colon in it, so it needs the line's first colon, no
    markup before it, and ``in_markup`` false: a comment whose HTML elements
    are still open hasn't ended (issue #368)."""
    if not line or line[0].isspace():
        return False
    colons = [match.start() for match in re.finditer(r":(?= |$)", line)]
    if 20 in colons and line[19].isspace():
        return True
    return (
        not in_markup
        and bool(colons)
        and colons[0] >= 20
        and not line[colons[0] - 1].isspace()
        and not re.search(r"[<>]", line[: colons[0]])
    )


class _OpenElements(HTMLParser):
    """Which HTML elements the comment read so far has left open."""

    _VOID = frozenset({"br", "hr", "img", "input", "link", "meta", "wbr"})

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []

    def handle_starttag(self, tag, attrs) -> None:
        if tag not in self._VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs) -> None:
        pass

    def handle_endtag(self, tag) -> None:
        if tag in self.stack:
            while self.stack.pop() != tag:
                pass


def _comment_text(first: str, lines: Iterator[str]) -> str:
    """The Comments value: ``first`` and every line up to the next field."""
    markup = _OpenElements()
    markup.feed(first + "\n")
    parts = [first.strip()]
    for line in lines:
        if _is_ebook_meta_label(line, in_markup=bool(markup.stack)):
            break
        markup.feed(line + "\n")
        parts.append(line.strip())
    return " ".join(parts).strip()


def parse_ebook_meta(text: str, *, include_comments: bool = False) -> dict[str, str]:
    """Parse Calibre's labels and read the Comments section as prose, up to
    the next field line (custom columns print after Comments on 9.21)."""
    fields: dict[str, str] = {}
    lines = iter(text.splitlines())
    for line in lines:
        key, sep, value = line.partition(":")
        key = key.strip().lower()
        if not sep or not key:
            continue
        if key == "comments":
            if include_comments:
                fields[key] = _comment_text(value, lines)
            break
        if value.strip():
            fields[key] = value.strip()
    return fields


def is_placeholder_isbn10(value: str) -> bool:
    """Recognize repeated digits and the sequential ISBN-10 placeholder."""
    digits = "".join(value.replace("-", "").split()).upper()
    return digits == "0123456789" or (
        len(digits) == 10 and digits[0] in "0123456789X" and digits == digits[0] * 10
    )


def backup_original(source: Path, directory: Path) -> Path:
    """Reserve a backup name without replacing an earlier original."""
    for index in count(1):
        name = source.name if index == 1 else f"{source.stem}-{index}{source.suffix}"
        target = directory / name
        try:
            with target.open("xb"):
                pass
        except FileExistsError:
            continue
        try:
            shutil.copy2(source, target)
        except OSError:
            target.unlink()
            raise
        return target


def stamp_derive_from_filename(path: Path) -> tuple[str, str]:
    """Preview Calibre's filename-based title and author guess."""
    stem = path.stem.strip()
    if " - " in stem:
        title, _, author = stem.partition(" - ")
        return title.strip(), author.strip()
    return stem, ""


def stamp_check_isbn(isbn: str) -> int | None:
    """The tool-boundary checksum guard (stamp_pdf 3.52.0's, same shape): an
    ISBN failing its check digit (10- or 13-form, separators tolerated) is
    refused before anything stamps. A stamped wrong ISBN pulls the wrong
    book's metadata wholesale on import."""
    from cquarry.helpers import isbn_check_digit_is_valid

    if isbn and not isbn_check_digit_is_valid(isbn):
        print(
            f"ERROR: --isbn {isbn!r} fails its check digit; refusing to stamp "
            "garbage. Re-verify the number against the book itself (a wrong "
            "ISBN pulls in the wrong book's metadata on import).",
            file=sys.stderr,
        )
        return 2
    return None


def blank_stamp_option(args) -> int | None:
    """Refuse a stamp option that is given but blank (#442)."""
    for flag in ("title", "publisher", "isbn"):
        value = getattr(args, flag)
        if value and not value.strip():
            print(f"ERROR: --{flag} is blank.", file=sys.stderr)
            return 2
    if any(not name.strip() for name in args.author or ()):
        print("ERROR: --author is blank.", file=sys.stderr)
        return 2
    return None


def check_backup_arg(backup_dir: str | Path | None) -> int | None:
    """Reject an explicitly blank backup path before converting it to Path."""
    if backup_dir is not None and not str(backup_dir).strip():
        print(
            "ERROR: --backup-dir is blank; specify an out-of-tree directory.",
            file=sys.stderr,
        )
        return 2
    return None


def stamp_validate_backup_dir(backup_dir: str | Path, files: list[Path]) -> int | None:
    """--backup-dir is required for --apply and must sit outside every target
    directory: a backup parked beside the file gets imported."""
    if rc := check_backup_arg(backup_dir):
        return rc
    try:
        resolved = Path(backup_dir).expanduser().resolve()
    except OSError as e:
        print(f"ERROR: unusable --backup-dir: {e}", file=sys.stderr)
        return 2
    for f in files:
        target_dir = f.resolve().parent
        if resolved == target_dir or target_dir in resolved.parents:
            print(
                f"ERROR: --backup-dir ({resolved}) must be OUTSIDE the directory "
                f"holding the target files ({target_dir}) — a backup beside the "
                f"file gets imported.",
                file=sys.stderr,
            )
            return 2
    return None


def ebook_meta_seed(path, *, include_tags: bool = False) -> dict | None:
    """One ebook-meta read for every seed consumer (#327): phase 1's
    stamp seeding and ``run add``'s embedded metadata were two drifting
    copies of the same spawn-and-parse (the missing ``file_operand``
    and the tag-shape drift both came from that fork).

    Returns the seed dict ({}`` when the read succeeded and carried
    nothing usable), ``None`` when ebook-meta is missing or the read
    fails: a missing tool disables the read (phase 1 falls back to the
    filename parse; ``run add`` treats it as no seed). The three
    calibre-display rules are the shared contract: a traceback on
    stderr disables the read (calibre printed its own filename guess),
    "Unknown" placeholders drop, and the author bracket wraps the WHOLE
    list so the cut precedes the " & " split. ``include_tags=False``
    (phase 1) carries the first language under ``language`` and never
    tags; ``include_tags=True`` (``run add``) carries the full
    ``languages`` and ``tags`` lists. ISBN is deliberately never
    seeded: embedded identifiers are misidentification-prone, and the
    filename never seeded one either. The ``run._run`` patch seam is
    preserved (resolved at call time, exactly what both suites patch).
    """
    import subprocess
    from datetime import datetime

    from cquarry_cli import run

    try:
        # no shutil.which gate (#153's seam discipline): a missing
        # ebook-meta surfaces as the spawn's FileNotFoundError, an
        # OSError this door already maps to the disabled read, and a
        # patched run._run needs no PATH at all
        proc = run._run(["ebook-meta", file_operand(path)], timeout=120)
    except OSError, subprocess.TimeoutExpired:
        return None
    if proc.returncode != 0:
        return None
    if "traceback" in (proc.stderr or "").lower():
        return None
    fields: dict[str, str] = {}
    for line in (proc.stdout or "").splitlines():
        if " : " not in line:
            continue
        label, value = line.split(" : ", 1)
        fields[label.strip()] = value.strip()
    seed: dict = {}
    title = fields.get("Title") or ""
    if title and title != "Unknown":
        seed["title"] = title
    author_line = (fields.get("Author(s)") or "").partition(" [")[0]
    authors = [a.strip() for a in author_line.split(" & ") if a.strip()]
    if authors and authors != ["Unknown"]:
        seed["authors"] = authors
    if fields.get("Publisher"):
        seed["publisher"] = fields["Publisher"]
    published = fields.get("Published") or ""
    if published:
        try:
            datetime.fromisoformat(published)
        except ValueError:
            published = ""
    if published:
        seed["pubdate"] = published
    if include_tags:
        languages = [
            v.strip() for v in (fields.get("Languages") or "").split(",") if v.strip()
        ]
        if languages:
            seed["languages"] = languages
        tags = [v.strip() for v in (fields.get("Tags") or "").split(",") if v.strip()]
        if tags:
            seed["tags"] = tags
    elif fields.get("Languages"):
        seed["language"] = fields["Languages"].split(",")[0].strip()
    return seed
