"""Shared invocation and database resolution for the intake commands."""

from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from itertools import count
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


def parse_ebook_meta(text: str, *, include_comments: bool = False) -> dict[str, str]:
    """Parse Calibre's labels and treat the final Comments section as prose."""
    fields: dict[str, str] = {}
    lines = iter(text.splitlines())
    for line in lines:
        key, sep, value = line.partition(":")
        key = key.strip().lower()
        if not sep or not key:
            continue
        if key == "comments":
            if include_comments:
                fields[key] = " ".join(
                    [value.strip(), *(line.strip() for line in lines)]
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
