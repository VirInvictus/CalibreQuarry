"""Shared invocation and database resolution for the intake commands."""

from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from itertools import count, takewhile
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


def report_db_path(output: str, database: Path | None) -> str | None:
    """Preflight an intake report against the selected and destination libraries."""
    selected = str(database) if database else None
    validate_output_file(output, selected)
    neighbour = Path(output).expanduser().resolve().with_name("metadata.db")
    if neighbour.is_file() and (reason := refused_target(output, str(neighbour))):
        raise OutputRefusedError(f"refusing to write the output: {reason}")
    return selected


def file_operand(path: str | Path) -> str:
    """Spell a leading-dash path so command-line tools read it as a file."""
    name = str(path)
    return str(Path(name).absolute()) if name.startswith("-") else name


def _is_ebook_meta_label(line: str) -> bool:
    """True for one of ``ebook-meta``'s field lines: the label left-justified
    to 20 columns, then ``": "`` and the value (a longer label is followed
    directly). Calibre 9.21 prints the embedded custom columns AFTER the
    Comments section (issue #237), so this is where a comment's prose ends."""
    if not line or line[0].isspace():
        return False
    for match in re.finditer(r":(?= |$)", line):
        pos = match.start()
        if pos == 20 or (pos > 20 and not line[pos - 1].isspace()):
            return True
    return False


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
                # takewhile, not a filter: the first field line ENDS the
                # comment; a filter would skip it and keep swallowing.
                fields[key] = " ".join(
                    [
                        value.strip(),
                        *(
                            line.strip()
                            for line in takewhile(
                                lambda line: not _is_ebook_meta_label(line), lines
                            )
                        ),
                    ]
                ).strip()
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


def stamp_validate_backup_dir(backup_dir: Path, files: list[Path]) -> int | None:
    """--backup-dir is required for --apply and must sit outside every target
    directory: a backup parked beside the file gets imported."""
    try:
        resolved = backup_dir.expanduser().resolve()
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
