"""One shared fixture module for the suite: Calibre's own schema, plus a small
builder over it.

``SCHEMA`` is read from a library that ``cquarry.write.create_library()`` just
made, so the tables, columns, constraints and most triggers cannot drift from
the ones a real library has (#507). Test modules import it
(``from _fixtures import SCHEMA, build_library``) and append only their local
extras after the import. ``tests/`` is on sys.path under unittest discover and
under direct file runs, so the plain import works both ways.

``_LEFT_OUT`` names what the fixtures do without, and why.

The custom-column value and link tables (custom_column_N,
books_custom_column_N_link) are not here: their ids and labels are
fixture-specific, and an unregistered value table is a state no real library is
in. A file that needs them appends them beside the registry rows it seeds.
"""

import contextlib
import sqlite3
import tempfile
from pathlib import Path

from cquarry.write import create_library

_LEFT_OUT = (
    # These call title_sort() and uuid4(), which only the engine's connections
    # register, and they would overwrite the sort and uuid a test seeds.
    "books_insert_trg",
    "books_update_trg",
    "series_insert_trg",
    "series_update_trg",
)


def _engine_schema() -> str:
    with tempfile.TemporaryDirectory() as tmp:
        path = create_library(Path(tmp) / "library")
        with contextlib.closing(sqlite3.connect(path)) as con:
            rows = con.execute(
                "SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL "
                "AND name NOT LIKE 'sqlite_%' ORDER BY rowid"
            ).fetchall()
    # The tables behind an FTS5 index are made by the index itself.
    virtual = [name for name, sql in rows if sql.startswith("CREATE VIRTUAL")]
    return "".join(
        f"{sql};\n"
        for name, sql in rows
        if name not in _LEFT_OUT
        and not any(
            name in (f"{v}_{part}" for part in ("data", "idx", "docsize", "config"))
            for v in virtual
        )
    )


SCHEMA = _engine_schema()


def _entity_id(con, table, column, value, extra=""):
    """Resolve-or-create one entity row; returns its id. Entity ids grow
    from 1 like every hand-seeded fixture before this module."""
    row = con.execute(f"SELECT id FROM {table} WHERE {column} = ?", (value,)).fetchone()
    if row:
        return row[0]
    con.execute(f"INSERT INTO {table} ({column}{extra}) VALUES (?)", (value,))
    return con.execute(
        f"SELECT id FROM {table} WHERE {column} = ?", (value,)
    ).fetchone()[0]


def seed_book(
    con,
    book_id,
    title,
    *,
    authors=("A, Author",),
    tags=(),
    languages=(),
    publisher=None,
    series=None,
    series_index=1.0,
    pubdate="2020-01-01",
    timestamp=None,
    last_modified=None,
    has_cover=0,
    rating=None,
    identifiers=None,
    formats=(),
    path=None,
    uuid=None,
):
    """Seed one book row and every entity the spec names. Authors are
    display names (or (display, sort) pairs); formats are FMT strings or
    (FMT, name, size) tuples; identifiers map type -> value."""
    author_sort = " & ".join(
        (pair[1] if isinstance(pair, tuple) else pair) for pair in authors
    ).strip()
    con.execute(
        "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
        "has_cover,last_modified,series_index,path,uuid) VALUES "
        "(?,?,?,?,?,?,?,?,?,?,?)",
        (
            book_id,
            title,
            title,
            author_sort,
            timestamp or pubdate,
            pubdate,
            has_cover,
            last_modified or f"{pubdate} 00:00:00",
            series_index,
            path or f"{title}/{title} ({book_id})",
            uuid or f"uuid-{book_id}",
        ),
    )
    for pair in authors:
        name, sort = pair if isinstance(pair, tuple) else (pair, pair)
        aid = _entity_id(con, "authors", "name", name)
        if sort != name:
            con.execute("UPDATE authors SET sort = ? WHERE id = ?", (sort, aid))
        con.execute(
            "INSERT INTO books_authors_link (book, author) VALUES (?, ?)",
            (book_id, aid),
        )
    for tag in tags:
        tid = _entity_id(con, "tags", "name", tag)
        con.execute(
            "INSERT INTO books_tags_link (book, tag) VALUES (?, ?)", (book_id, tid)
        )
    for code in languages:
        lid = _entity_id(con, "languages", "lang_code", code)
        con.execute(
            "INSERT INTO books_languages_link (book, lang_code) VALUES (?, ?)",
            (book_id, lid),
        )
    if publisher is not None:
        pid = _entity_id(con, "publishers", "name", publisher)
        con.execute(
            "INSERT INTO books_publishers_link (book, publisher) VALUES (?, ?)",
            (book_id, pid),
        )
    if series is not None:
        sid = _entity_id(con, "series", "name", series)
        con.execute(
            "INSERT INTO books_series_link (book, series) VALUES (?, ?)",
            (book_id, sid),
        )
    if rating is not None:
        rid = _entity_id(con, "ratings", "rating", rating)
        con.execute(
            "INSERT INTO books_ratings_link (book, rating) VALUES (?, ?)",
            (book_id, rid),
        )
    for id_type, val in (identifiers or {}).items():
        con.execute(
            "INSERT INTO identifiers (book, type, val) VALUES (?, ?, ?)",
            (book_id, id_type, val),
        )
    for fmt in formats:
        name, size = (fmt, 1024) if isinstance(fmt, str) else (fmt[1], fmt[2])
        con.execute(
            "INSERT INTO data (book, format, name, uncompressed_size) "
            "VALUES (?, ?, ?, ?)",
            (book_id, fmt if isinstance(fmt, str) else fmt[0], name, size),
        )


def build_library(path, books=()):
    """Create the canonical schema at ``path`` and seed each book spec
    through seed_book. Returns the path (chaining-friendly)."""
    con = sqlite3.connect(path)
    try:
        con.executescript(SCHEMA)
        for spec in books:
            seed_book(con, **spec)
        con.commit()
    finally:
        con.close()
    return path


def seed_acquisition_receipt(db_path, manifest_path, data):
    """Model an already committed import without invoking external tools."""
    from cquarry.db import CalibreDB

    from cquarry_cli import acquisition, manifest

    with contextlib.closing(sqlite3.connect(db_path)) as con:
        con.execute(
            "INSERT INTO library_id (uuid) SELECT lower(hex(randomblob(16))) WHERE NOT EXISTS (SELECT 1 FROM library_id)"
        )
        for entry in data["files"]:
            book_id = entry["import"]["imported_id"]
            fmt = entry["format"]
            if (
                book_id
                and con.execute(
                    "SELECT id FROM books WHERE id=?", (book_id,)
                ).fetchone()
            ):
                con.execute(
                    "INSERT INTO data (book,format,name,uncompressed_size) "
                    "SELECT ?,?,'fixture',7 WHERE NOT EXISTS (SELECT 1 FROM data WHERE book=? AND format=?)",
                    (book_id, fmt, book_id, fmt),
                )
        con.commit()

    books = {}
    with CalibreDB(str(db_path)) as db:
        identity = acquisition.library_identity(db)
        for entry in data["files"]:
            book_id = entry["import"]["imported_id"]
            if not book_id:
                continue
            book = db.get_book(book_id)
            assert book
            entry["verdict"] = "approved_for_import"
            paths = acquisition.book_artifacts(db, book_id)
            for path in paths.values():
                path.parent.mkdir(parents=True, exist_ok=True)
                if not path.exists():
                    path.write_bytes(b"fixture")
            source = Path(manifest_path).parent / f"original-{book_id}.epub"
            source.write_bytes(b"fixture")
            entry["source"] = acquisition.fingerprint(source)
            entry["size"] = entry["source"]["size"]
            books[entry["path"]] = {
                "book_id": book_id,
                "uuid": book["uuid"],
                "artifacts": acquisition.artifact_contents(db, book_id),
                "reviewed": entry["source"],
            }
    manifest.approve(data, list(books))
    manifest.sign(data)
    manifest.save(data, str(manifest_path))
    if books:
        acquisition.save_receipt(
            acquisition.receipt_path(str(manifest_path)),
            {
                "schema": acquisition.RECEIPT_SCHEMA,
                "approval": manifest.review_identity(data),
                "library": identity,
                "catalogue": {},
                "books": books,
                "history": [],
            },
        )
