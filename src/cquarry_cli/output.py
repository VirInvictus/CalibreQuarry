"""The read surface's output guard.

The 2026-09-08 sweep's P0: no output writer compared its path to the
database path, so ``--export --output <library>/metadata.db`` replaced a
fixture database with a JSON report, exit 0. The read-only contract held
at the SQL layer only. Every read-mode file output goes through
:func:`open_output` (directory-target exporters through
:func:`ensure_output_dir`), which refuses the database and its sqlite
sidecars and writes through a temp file so a failed report never leaves
a truncated output behind.
"""

from __future__ import annotations

import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Iterator

#: Clobbering a sidecar damages a live database just as surely as the
#: main file, so the refusal covers all three.
_SIDECARS = ("-wal", "-shm", "-journal")


class OutputRefusedError(ValueError):
    """The requested output target cannot be used safely."""


def refused_target(path: str, db_path: str | None) -> str | None:
    """Why ``path`` may not be written given this database, or None.

    Both sides compare in two spellings, the absolute path and its
    symlink-resolved realpath, so a link that lands on the database or
    a sidecar refuses exactly like the real file (#93)."""
    if not db_path:
        return None
    db = os.path.abspath(os.path.expanduser(db_path))
    out = os.path.abspath(os.path.expanduser(path))
    if out == db or os.path.realpath(out) == os.path.realpath(db):
        return f"{path} is the database itself"
    for suffix in _SIDECARS:
        if out == db + suffix or os.path.realpath(out) == os.path.realpath(db + suffix):
            return f"{path} is the database sidecar {os.path.basename(db)}{suffix}"
    return None


def _prepare_output_file(
    output: str, db_path: str | None, *, create_parent: bool = True
) -> str:
    out_path = os.path.abspath(os.path.expanduser(output))
    reason = refused_target(out_path, db_path)
    if reason:
        raise OutputRefusedError(f"refusing to write the output: {reason}")
    if os.path.isdir(out_path):
        raise OutputRefusedError(f"output needs a file path, got directory: {output}")
    parent = os.path.dirname(out_path) or "."
    if not create_parent:
        return out_path
    try:
        os.makedirs(parent, exist_ok=True)
    except (FileExistsError, NotADirectoryError) as e:
        raise OutputRefusedError(f"output parent is not a directory: {parent}") from e
    return out_path


def validate_output_file(
    output: str, db_path: str | None, *, create_parent: bool = True
) -> str:
    """Check a report destination before starting the scan or any writes.

    Without ``create_parent`` nothing is created: a missing folder is checked
    through the nearest one that exists."""
    try:
        path = _prepare_output_file(output, db_path, create_parent=create_parent)
    except OSError as exc:
        raise OutputRefusedError(f"cannot prepare output {output}: {exc}") from exc
    parent = Path(path).parent
    if not create_parent:
        parent = next(p for p in (parent, *parent.parents) if os.path.lexists(p))
        if not parent.is_dir():
            raise OutputRefusedError(f"output parent is not a directory: {parent}")
    if os.path.realpath(path) != os.path.realpath(os.devnull) and not os.access(
        parent, os.W_OK | os.X_OK
    ):
        raise OutputRefusedError(f"output parent is not writable: {parent}")
    return path


@contextmanager
def open_output(
    output: str | None, db_path: str | None
) -> Iterator[tuple[IO, str | None]]:
    """Yield (stream, path) for one output file: stdout when ``output`` is
    falsy (path None), else a temp file replaced into place only after the
    writer closed clean. Raises OutputRefusedError for the database,
    its sidecars, directory targets, and parents that are regular files."""
    if not output:
        yield sys.stdout, None
        return
    out_path = _prepare_output_file(output, db_path)
    parent = os.path.dirname(out_path)
    if os.path.realpath(out_path) == os.path.realpath(os.devnull):
        with open(out_path, "w", newline="", encoding="utf-8") as stream:
            yield stream, out_path
        return

    with tempfile.NamedTemporaryFile(
        mode="w",
        newline="",
        encoding="utf-8",
        dir=parent,
        prefix=".cquarry-",
        suffix=".tmp",
        delete=False,
    ) as stream:
        tmp = Path(stream.name)
        try:
            yield stream, out_path
            stream.close()
            try:
                os.replace(tmp, out_path)
            except IsADirectoryError as e:
                raise OutputRefusedError(
                    f"output needs a file path, got directory: {output}"
                ) from e
        finally:
            stream.close()
            tmp.unlink(missing_ok=True)


def outside_library_target(path: str, db_path: str | None) -> str:
    """Validate a destination against the database and library without creating it."""
    out = os.path.abspath(os.path.expanduser(path))
    reason = refused_target(out, db_path)
    if reason:
        raise OutputRefusedError(f"refusing to write the export: {reason}")
    if db_path:
        lib_root = os.path.dirname(os.path.abspath(os.path.expanduser(db_path)))
        # Containment on REAL paths and whole components (#93): the old
        # exact-equality check let a library subdirectory through, and
        # neither side resolved symlinks, so a link onto the library
        # root passed. is_relative_to compares components, so a sibling
        # sharing a string prefix ("/x/lib-export" vs "/x/lib") stays
        # legal. Fires before the makedirs: a refused export creates
        # nothing.
        if Path(os.path.realpath(out)).is_relative_to(Path(os.path.realpath(lib_root))):
            raise OutputRefusedError(
                f"refusing to write the export into the library directory: {path}"
            )
    return out


@contextmanager
def open_binary_export(output: str, db_path: str, *, replace: bool):
    """Stage an outside-library file export and publish without partial writes."""
    path = outside_library_target(output, db_path)
    if os.path.realpath(path) == os.devnull:
        with open(os.devnull, "wb") as stream:
            yield stream, path
        return
    if os.path.lexists(path):
        if not replace:
            raise FileExistsError(f"destination already exists: {path}")
        if not os.path.isfile(path):
            raise OutputRefusedError(f"export destination needs a regular file: {path}")
    path = validate_output_file(path, db_path)
    with tempfile.NamedTemporaryFile(
        dir=os.path.dirname(path), prefix=".cquarry-", suffix=".tmp", delete=False
    ) as stream:
        staged = Path(stream.name)
        try:
            yield stream, path
            stream.close()
            if replace:
                os.replace(staged, path)
            else:
                # Unlike an existence check followed by replace, this cannot
                # overwrite a destination created while the input was read.
                os.link(staged, path)
        finally:
            stream.close()
            staged.unlink(missing_ok=True)


def ensure_output_dir(outdir: str, db_path: str | None) -> str:
    """Validate and create a directory-target exporter's output directory."""
    out = outside_library_target(outdir, db_path)
    if os.path.exists(out) and not os.path.isdir(out):
        raise OutputRefusedError(
            f"refusing the export target: {outdir} exists and is not a "
            "directory (did you mean a file flag?)"
        )
    try:
        os.makedirs(out, exist_ok=True)
    except (FileExistsError, NotADirectoryError) as e:
        raise OutputRefusedError(f"export path is not a directory: {outdir}") from e
    return out
