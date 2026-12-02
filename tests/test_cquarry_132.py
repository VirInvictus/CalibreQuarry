"""The cquarry 1.32.0 adoption seam (issue #111): issue #35 deepening
completion and #36 mixin decomposition.

This frontend consumes cquarry's search engine, phase-2 add_book import
door, and annotation reader directly. The version-gated suite pins the
observable 1.32.0 behaviors that ride those seams: composite custom-column
search, add_book library defaults (and phase 2's clear_tags interaction
over new_book_tags), NFKD ASCII path transliteration, language-aware
title_sort, and EPUB CFI annotation sorting / Markdown export.
"""

import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

import cquarry
from cquarry import helpers
from cquarry.db import CalibreDB
from cquarry.write import WritableCalibreDB

from _fixtures import SCHEMA as _SCHEMA, seed_book


def _cquarry_at_least(major: int, minor: int, patch: int) -> bool:
    raw = getattr(cquarry, "__version__", None)
    if not raw:
        return False
    try:
        parts = tuple(int(p) for p in str(raw).split(".")[:3])
    except Exception:
        return False
    return parts >= (major, minor, patch)


@unittest.skipUnless(
    _cquarry_at_least(1, 32, 0),
    "needs cquarry >= 1.32.0 (composite search, add_book defaults, NFKD, CFI)",
)
class TestCquarry132Seam(unittest.TestCase):
    def setUp(self):
        self.lib_dir = tempfile.mkdtemp(prefix="cquarry_132_")
        self.addCleanup(self._cleanup)
        self.db_path = os.path.join(self.lib_dir, "metadata.db")
        con = sqlite3.connect(self.db_path)
        con.executescript(_SCHEMA)
        con.execute(
            "INSERT INTO custom_columns (id, label, name, datatype, is_multiple, "
            "editable, display, normalized, mark_for_delete) VALUES "
            "(1, 'summary', 'Summary', 'composite', 0, 1, ?, 0, 0)",
            (json.dumps({"composite_template": "{title} - {authors}"}),),
        )
        con.execute(
            "INSERT INTO custom_columns (id, label, name, datatype, is_multiple, "
            "editable, display, normalized, mark_for_delete) VALUES "
            "(2, 'shelf', 'Shelf', 'text', 0, 1, ?, 1, 0)",
            (json.dumps({"default_value": "Inbox"}),),
        )
        con.execute(
            "CREATE TABLE custom_column_2 (id INTEGER PRIMARY KEY, value TEXT NOT NULL COLLATE NOCASE, UNIQUE(value))"
        )
        con.execute(
            "CREATE TABLE books_custom_column_2_link (id INTEGER PRIMARY KEY, book INTEGER NOT NULL, value INTEGER NOT NULL, UNIQUE(book, value))"
        )
        con.execute(
            "INSERT INTO preferences (key, val) VALUES ('new_book_tags', ?)",
            (json.dumps(["Incoming"]),),
        )
        seed_book(
            con,
            1,
            "The Quiet American",
            authors=("Graham Greene",),
            tags=("Fic.Literary",),
            pubdate="1955-01-01",
        )
        con.execute(
            "INSERT INTO annotations (book, format, user_type, user, timestamp, "
            "annot_id, annot_type, annot_data) VALUES (?, 'EPUB', 'local', 'viewer', "
            "'2026-12-01T10:00:00+00:00', 'a2', 'highlight', ?)",
            (
                1,
                json.dumps(
                    {
                        "type": "highlight",
                        "uuid": "a2",
                        "highlighted_text": "Second passage",
                        "spine_index": 2,
                        "start_cfi": "/2/4/1:0",
                        "toc_family_titles": ["Chapter 2"],
                        "timestamp": "2026-12-01T10:00:00+00:00",
                    }
                ),
            ),
        )
        con.execute(
            "INSERT INTO annotations (book, format, user_type, user, timestamp, "
            "annot_id, annot_type, annot_data) VALUES (?, 'EPUB', 'local', 'viewer', "
            "'2026-12-01T11:00:00+00:00', 'a1', 'highlight', ?)",
            (
                1,
                json.dumps(
                    {
                        "type": "highlight",
                        "uuid": "a1",
                        "highlighted_text": "First passage",
                        "spine_index": 1,
                        "start_cfi": "/2/2/1:0",
                        "toc_family_titles": ["Chapter 1"],
                        "timestamp": "2026-12-01T11:00:00+00:00",
                    }
                ),
            ),
        )
        con.commit()
        con.close()

    def _cleanup(self):
        import shutil

        shutil.rmtree(self.lib_dir, ignore_errors=True)

    def test_composite_custom_column_answers_location_and_bare_search(self):
        with CalibreDB(self.db_path) as db:
            self.assertEqual(set(db.search('#summary:"Quiet American"')), {1})
            self.assertEqual(set(db.search('#summary:"Graham Greene"')), {1})

    def test_add_book_defaults_and_phase2_clear_tags_interaction(self):
        # cquarry 1.32.0 applies preferences.new_book_tags and custom-column
        # display.default_value inside add_book(..., apply_defaults=True);
        # phase 2 immediately runs clear_tags(book_id), which strips the
        # auto-added tag while preserving non-tag column defaults.
        src = Path(self.lib_dir) / "sample.epub"
        src.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
        with WritableCalibreDB(self.db_path) as wdb:
            with wdb.batch():
                book_id = wdb.add_book(
                    "Tinker Tailor",
                    ["John Le Carré"],
                    formats=[str(src)],
                    language="eng",
                )
                removed = wdb.clear_tags(book_id)
        self.assertGreaterEqual(removed, 1)
        with CalibreDB(self.db_path) as db:
            book = db.get_book(book_id)
            self.assertEqual(book["tags"], [])
            # NFKD ASCII transliteration: Le Carré -> Le Carre (not Le Carr_).
            self.assertIn("Le Carre", book["path"])
            self.assertNotIn("Carr_", book["path"])
            shelf = db.load_custom_column("shelf")
            self.assertEqual(shelf.get(book_id), "Inbox")

    def test_language_aware_title_sort_and_cfi_annotation_export(self):
        self.assertEqual(helpers.title_sort("Der Prozess", lang="deu"), "Prozess, Der")
        self.assertEqual(helpers.title_sort("The Trial", lang="pol"), "The Trial")
        with CalibreDB(self.db_path) as db:
            ordered = db.get_annotations(1, sort_by_cfi=True)
            self.assertEqual([a["annot_id"] for a in ordered], ["a1", "a2"])
            md = db.export_annotations_markdown(1)
            self.assertIn("First passage", md)
            self.assertLess(md.index("First passage"), md.index("Second passage"))


if __name__ == "__main__":
    unittest.main()
