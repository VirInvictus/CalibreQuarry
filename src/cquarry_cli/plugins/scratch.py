"""Scratch libraries for plugin probes and fixture-based tests.

Verification uses the engine's real schema. The lightweight fixture stays
available for tests that seed specific rows directly.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

SCRATCH_SCHEMA = """
CREATE TABLE books (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, sort TEXT,
    author_sort TEXT, timestamp TEXT, pubdate TEXT, has_cover INT,
    last_modified TEXT, series_index REAL DEFAULT 1.0, path TEXT, uuid TEXT);
CREATE TABLE authors (id INTEGER PRIMARY KEY, name TEXT, sort TEXT, link TEXT);
CREATE TABLE books_authors_link (id INTEGER PRIMARY KEY, book INT, author INT,
    UNIQUE (book, author));
CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT, link TEXT);
CREATE TABLE books_tags_link (id INTEGER PRIMARY KEY, book INT, tag INT,
    UNIQUE (book, tag));
CREATE TABLE series (id INTEGER PRIMARY KEY, name TEXT, sort TEXT, link TEXT);
CREATE TABLE books_series_link (id INTEGER PRIMARY KEY, book INT, series INT,
    UNIQUE (book, series));
CREATE TABLE ratings (id INTEGER PRIMARY KEY, rating INT, link TEXT);
CREATE TABLE books_ratings_link (id INTEGER PRIMARY KEY, book INT, rating INT,
    UNIQUE (book, rating));
CREATE TABLE publishers (id INTEGER PRIMARY KEY, name TEXT, sort TEXT, link TEXT);
CREATE TABLE books_publishers_link (id INTEGER PRIMARY KEY, book INT, publisher INT,
    UNIQUE (book, publisher));
CREATE TABLE languages (id INTEGER PRIMARY KEY, lang_code TEXT, link TEXT);
CREATE TABLE books_languages_link (id INTEGER PRIMARY KEY, book INT, lang_code INT,
    item_order INT, UNIQUE (book, lang_code));
CREATE TABLE data (id INTEGER PRIMARY KEY, book INT, format TEXT, name TEXT,
    uncompressed_size INT);
CREATE TABLE identifiers (id INTEGER PRIMARY KEY, book INT, type TEXT, val TEXT,
    UNIQUE (book, type));
CREATE TABLE comments (id INTEGER PRIMARY KEY, book INT, text TEXT, UNIQUE (book));
CREATE TABLE annotations (id INTEGER PRIMARY KEY, book INT, format TEXT,
    user_type TEXT, user TEXT, timestamp TEXT, annot_id TEXT, annot_type TEXT,
    annot_data TEXT);
CREATE TABLE last_read_positions (id INTEGER PRIMARY KEY, book INT, format TEXT,
    user TEXT, device TEXT, cfi TEXT, epoch INT, pos_frac REAL);
CREATE TABLE books_pages_link (book INTEGER PRIMARY KEY, pages INTEGER,
    algorithm INTEGER, format TEXT, format_size INTEGER, timestamp TEXT,
    needs_scan INTEGER);
CREATE TABLE preferences (id INTEGER PRIMARY KEY, key TEXT NOT NULL,
    val TEXT NOT NULL, UNIQUE (key));
-- The modern custom_columns shape the column writers require
-- (editable/display/normalized are cquarry's create minimum;
-- mark_for_delete is the delete flag).
CREATE TABLE custom_columns (id INTEGER PRIMARY KEY, label TEXT UNIQUE, name TEXT,
    datatype TEXT, is_multiple BOOL, editable BOOL DEFAULT 1,
    display TEXT DEFAULT '{}', normalized BOOL, mark_for_delete BOOL DEFAULT 0);
CREATE TABLE metadata_dirtied (id INTEGER PRIMARY KEY, book INTEGER NOT NULL,
    UNIQUE(book));
CREATE TRIGGER books_delete_trg AFTER DELETE ON books
BEGIN
    DELETE FROM books_authors_link WHERE book = OLD.id;
    DELETE FROM books_publishers_link WHERE book = OLD.id;
    DELETE FROM books_ratings_link WHERE book = OLD.id;
    DELETE FROM books_series_link WHERE book = OLD.id;
    DELETE FROM books_tags_link WHERE book = OLD.id;
    DELETE FROM books_languages_link WHERE book = OLD.id;
    DELETE FROM data WHERE book = OLD.id;
    DELETE FROM comments WHERE book = OLD.id;
    DELETE FROM identifiers WHERE book = OLD.id;
END;
"""


def build_scratch(root: Path) -> Path:
    """Create a scratch library dir with a seeded metadata.db; returns its path.

    Two books, one with an isbn identifier: enough shape for a probe to
    prove a plugin can read the library and plan a write without touching
    anything real.
    """
    root = Path(root)
    if root.exists():
        # A scratch is disposable: rebuild over any prior run (the DDL has
        # no IF NOT EXISTS, and a stale scratch must never poison a probe).
        shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    db_path = root / "metadata.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCRATCH_SCHEMA)
        conn.execute("CREATE UNIQUE INDEX scratch_format_book ON data (book, format)")
        conn.execute(
            "INSERT INTO books (title, sort, author_sort, timestamp, pubdate,"
            " has_cover, last_modified, series_index, path, uuid)"
            " VALUES ('Scratch One', 'One, Scratch', 'One, Scratch',"
            " '2026-01-01 00:00:00+00:00', '2026-01-01 00:00:00+00:00', 0,"
            " '2026-01-01 00:00:00+00:00', 1.0, 'Scratch One (1)', 'uuid-scratch-1')"
        )
        conn.execute(
            "INSERT INTO books (title, sort, author_sort, timestamp, pubdate,"
            " has_cover, last_modified, series_index, path, uuid)"
            " VALUES ('Scratch Two', 'Two, Scratch', 'Two, Scratch',"
            " '2026-01-02 00:00:00+00:00', '2026-01-02 00:00:00+00:00', 1,"
            " '2026-01-02 00:00:00+00:00', 1.0, 'Scratch Two (2)', 'uuid-scratch-2')"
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
