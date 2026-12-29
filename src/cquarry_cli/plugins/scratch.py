"""Scratch libraries for plugin probes and fixture-based tests, both on the
engine's real Calibre schema."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path


def build_scratch(root: Path) -> Path:
    """Create a scratch library dir with a seeded metadata.db; returns its path.

    Two books, one with an isbn identifier. The rows are written directly, so
    unlike ``build_verification_library`` the second book has no author and
    neither book has a folder on disk. A connection that writes ``books`` needs
    ``cquarry.write.register_udfs``, as with any real library.
    """
    from cquarry.write import create_library, register_udfs

    root = Path(root)
    if root.exists():
        # A scratch is disposable: a stale one must never poison a probe.
        shutil.rmtree(root, ignore_errors=True)
    db_path = Path(create_library(root))
    conn = sqlite3.connect(db_path)
    try:
        register_udfs(conn)
        conn.executemany(
            "INSERT INTO books (title, author_sort, timestamp, pubdate, has_cover,"
            " last_modified, path) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (title, author_sort, day, day, cover, day, f"{title} ({book_id})")
                for book_id, title, author_sort, day, cover in (
                    (1, "Scratch One", "One, Scratch", "2026-01-01 00:00:00+00:00", 0),
                    (2, "Scratch Two", "Two, Scratch", "2026-01-02 00:00:00+00:00", 1),
                )
            ],
        )
        conn.execute(
            "INSERT INTO authors (name, sort) VALUES ('Scratch, Author', 'Scratch, Author')"
        )
        conn.execute("INSERT INTO books_authors_link (book, author) VALUES (1, 1)")
        conn.execute(
            "INSERT INTO identifiers (book, type, val) VALUES (1, 'isbn', '9780140445688')"
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


def build_verification_library(root: Path) -> Path:
    """Seed a real Calibre schema for plugin verification probes."""
    from cquarry.write import WritableCalibreDB, create_library

    db_path = Path(create_library(root))
    with WritableCalibreDB(db_path) as db, db.batch():
        db.add_book(
            "Scratch One",
            ["Scratch, Author"],
            identifiers={"isbn": "9780140445688"},
            timestamp="2026-01-01",
            pubdate="2026-01-01",
        )
        db.add_book(
            "Scratch Two", ["Unknown"], timestamp="2026-01-02", pubdate="2026-01-02"
        )
    return db_path
