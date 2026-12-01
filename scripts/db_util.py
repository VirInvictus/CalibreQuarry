import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote


def resolve_db_path(arg: str | None) -> Path | None:
    """The library-directory shape every other tool accepts (issue #75):
    a directory argument resolves to ``<dir>/metadata.db``, a ``.db``
    suffix stays itself, and None means the cwd's library. None comes
    back when nothing exists, so a caller can keep its own missing-path
    behavior (the find_db doors keep their setup errors; connect_ro
    falls back to the raw argument so sqlite names the real problem)."""
    candidates: list[Path] = []
    if arg:
        p = Path(arg).expanduser()
        candidates.append(p if p.suffix == ".db" else p / "metadata.db")
    else:
        candidates.append(Path.cwd() / "metadata.db")
    for c in candidates:
        if c.exists():
            return c
    return None


def db_uri_ro(path: str) -> str:
    """Read-only SQLite URI for a path."""
    return f"file:{quote(str(path))}?mode=ro"


def connect_ro(db_path: str) -> tuple[sqlite3.Connection, str | None]:
    """Open the database read-only; fall back to a temp copy if locked.
    Accepts the library directory (resolved through resolve_db_path,
    issue #75); a path nothing resolves falls through unchanged so
    sqlite's own error names it."""
    resolved = resolve_db_path(db_path)
    if resolved is not None:
        db_path = str(resolved)
    conn = sqlite3.connect(db_uri_ro(db_path), uri=True)
    try:
        conn.execute("SELECT 1 FROM books LIMIT 1")
        return conn, None
    except sqlite3.OperationalError as e:
        conn.close()
        if "locked" not in str(e).lower():
            raise
    print(
        "NOTE: Database is locked (Calibre is running). Reading from a snapshot copy.",
        file=sys.stderr,
    )
    fd, tmp = tempfile.mkstemp(suffix=".db", prefix="cquarry_")
    os.close(fd)
    shutil.copy2(db_path, tmp)
    for suffix in ("-wal", "-shm"):
        src = str(db_path) + suffix
        if os.path.exists(src):
            shutil.copy2(src, tmp + suffix)
    return sqlite3.connect(db_uri_ro(tmp), uri=True), tmp


def cleanup_tmp(tmp_path: str | None):
    if tmp_path:
        for suffix in ("", "-wal", "-shm"):
            path = tmp_path + suffix
            try:
                os.unlink(path)
            except OSError:
                pass
