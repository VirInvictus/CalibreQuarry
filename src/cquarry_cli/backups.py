"""The one pre-write backup helper.

Three copies of this shape used to live side by side (run.py phase 2,
integrate.py's verbs, setwrite.py's --apply) with drifting exception
types; the shared door is the point. The recorded decision: a
``--backup-dir`` inside the library is a USAGE problem (exit 2 at every
door; all three already mapped it there), so the helper raises the
stdlib-neutral ``ValueError`` and each dispatcher keeps its own
usage-path mapping. Unwritable destinations and sqlite failures are the
same class of problem and raise ``ValueError`` too (setwrite already
wrapped them; run/integrate previously propagated a traceback).
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
from contextlib import closing, contextmanager, suppress
from datetime import datetime
from pathlib import Path

from cquarry.db import CalibreDB


def validate_backup_dir(db_path: str, backup_dir: str) -> Path:
    """Validate the destination without creating a directory or backup."""
    # #308: "" and whitespace resolve to CWD (or CWD/"   "), silently
    # defeating the out-of-tree rail; refuse them before resolving.
    if not backup_dir or not str(backup_dir).strip():
        raise ValueError("--backup-dir is blank; an out-of-tree directory is required.")
    resolved = Path(backup_dir).expanduser().resolve()
    lib_dir = Path(db_path).resolve().parent
    if resolved == lib_dir or resolved.is_relative_to(lib_dir):
        raise ValueError(
            f"--backup-dir ({resolved}) must sit OUTSIDE the library "
            f"directory ({lib_dir}): a backup beside metadata.db invites "
            "re-import and shares the disk."
        )
    parent = next(path for path in (resolved, *resolved.parents) if path.exists())
    if not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
        raise ValueError(
            f"could not write the backup: {parent} is not a writable directory"
        )
    return resolved


def make_backup(db_path: str, backup_dir: str, *, sidecar: bool = False) -> str:
    """A pre-run backup that a second run cannot destroy: the copy is
    timestamped (a fixed name let a rerun overwrite the only restore
    point) and taken through sqlite's backup API, so a hot journal can
    never leave the snapshot internally inconsistent. The timestamped
    name is reserved atomically (O_EXCL) before opening the library: two
    writers that compute the same stamp collide on the reservation and
    the loser takes the next suffix, never a shared destination (#96 --
    an exists-check plus connect let both report success while the
    later snapshot replaced the earlier one)."""
    resolved = validate_backup_dir(db_path, backup_dir)
    try:
        os.makedirs(resolved, exist_ok=True)
        stem = Path(db_path).stem
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest = None
        for attempt in range(1000):
            name = (
                f"{stem}-{stamp}.db"
                if attempt == 0
                else f"{stem}-{stamp}-{attempt + 1}.db"
            )
            candidate = resolved / name
            try:
                # 0o644 matches what sqlite's own file creation produced
                # before the reservation (the umask still applies on top).
                fd = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            except FileExistsError:
                continue
            os.close(fd)
            dest = candidate
            break
        if dest is None:
            raise OSError(f"could not reserve a backup name in {resolved}")
        try:
            if sidecar:
                _backup_sidecar(db_path, dest)
            else:
                with CalibreDB(db_path) as db:
                    db.backup_to(str(dest))
        except BaseException:
            # The engine atomically publishes a complete copy at our
            # reserved name. Clean up the reservation if the copy failed.
            with suppress(OSError):
                dest.unlink()
            raise
    except (OSError, sqlite3.Error, ValueError) as e:
        raise ValueError(f"could not write the backup: {e}") from None
    return str(dest)


@contextmanager
def planning_writer(db_path: str):
    """A writer for dry plans, over a private copy of the catalogue.

    It keeps the library's own path, so the engine checks the real folders,
    and Calibre may stay open: no writable handle to the live database exists
    (#501)."""
    from cquarry.write import WritableCalibreDB

    with tempfile.TemporaryDirectory(prefix="cquarry-plan-") as tmp:
        copy = os.path.join(tmp, "metadata.db")
        with CalibreDB(db_path) as db:
            db.backup_to(copy)
        with WritableCalibreDB(copy) as wdb:
            wdb.db_path = os.path.abspath(db_path)
            yield wdb


def _backup_sidecar(db_path: str, destination: Path) -> None:
    """Snapshot a SQLite sidecar, whose schema has no Calibre books table."""
    uri = Path(db_path).absolute().as_uri() + "?mode=ro"
    with tempfile.TemporaryDirectory(
        prefix=".cquarry-sidecar-", dir=destination.parent
    ) as tmp:
        staged = Path(tmp, destination.name)
        with (
            closing(sqlite3.connect(uri, uri=True)) as source,
            closing(sqlite3.connect(staged)) as backup,
        ):
            source.backup(backup)
        os.replace(staged, destination)
