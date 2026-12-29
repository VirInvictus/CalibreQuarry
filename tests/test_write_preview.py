"""Tests for the structured write previews (#214): ``--preview`` upgrades
a set or schema dry run by executing the same action closures against
cquarry's isolated in-memory snapshot, then reports the ChangePlan:
per-book old/new diffs, set added/removed, cascaded ids, and the
engine's deferred file operations. Nothing touches the live database,
its WAL state, or the library files; the engine refuses an
uncheckpointed WAL up front.

Exit contracts pinned here: preview 0 when every row would apply clean,
1 when a row failed or is unsupported (or a guard refused), and the
plain dry run stays byte-compatible without the flag (no ``preview`` key
in JSON, no Preview section in text).
"""

import hashlib
import io
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from _fixtures import SCHEMA as _SCHEMA

from cquarry_cli.cli import main
from cquarry_cli.guards import CalibreProbeFailure
from cquarry_cli.preview import render_plan_lines, run_action, run_preview

# Set mode's audience column: the normalized value + link tables ride
# with this fixture (the registry row is seeded per test).
_SCHEMA += """
CREATE TABLE custom_column_1 (id INTEGER PRIMARY KEY, value TEXT);
CREATE TABLE books_custom_column_1_link (id INTEGER PRIMARY KEY, book INT,
    value INT, UNIQUE (book, value));
"""


class _TempDBCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="cquarry_prev_")
        self.db_path = os.path.join(self._tmp, "metadata.db")
        con = sqlite3.connect(self.db_path)
        con.executescript(_SCHEMA)
        con.executemany(
            "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
            "has_cover,last_modified,series_index,path,uuid) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    1,
                    "First Book",
                    "First Book",
                    "Author A",
                    "2020-01-01",
                    "2020-01-01",
                    1,
                    "2020-01-01 00:00:00",
                    1.0,
                    "Author A/First Book (1)",
                    "u1",
                ),
                (
                    2,
                    "Second Book",
                    "Second Book",
                    "Author A",
                    "2020-01-02",
                    "2020-01-02",
                    0,
                    "2020-01-02 00:00:00",
                    1.0,
                    "Author A/Second Book (2)",
                    "u2",
                ),
            ],
        )
        con.execute(
            "INSERT INTO authors (id, name, sort) VALUES (1, 'Author A', 'A, Author')"
        )
        con.executemany(
            "INSERT INTO books_authors_link (id, book, author) VALUES (?, ?, 1)",
            [(1, 1), (2, 2)],
        )
        con.execute("INSERT INTO tags (id, name) VALUES (1, 'Curated')")
        con.execute("INSERT INTO books_tags_link (book, tag) VALUES (1, 1)")
        con.execute(
            "INSERT INTO data (id, book, format, name, uncompressed_size) "
            "VALUES (1, 1, 'EPUB', 'First Book', 1024)"
        )
        con.execute(
            "INSERT INTO custom_columns (id, label, name, datatype, is_multiple, "
            "editable, display, normalized) "
            "VALUES (1, 'audience', 'Audience', 'text', 1, 1, '{}', 1)"
        )
        con.commit()
        con.close()
        # The suite must not depend on whether the real Calibre is running.
        self._guard = mock.patch(
            "cquarry_cli.guards.calibre_running", return_value=False
        )
        self._guard.start()
        self.addCleanup(self._guard.stop)

    def tearDown(self):
        shutil.rmtree(self._tmp)

    def _digest(self):
        with open(self.db_path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()

    def _side_files(self):
        return sorted(name for name in os.listdir(self._tmp) if name != "metadata.db")

    def _run(self, *flags):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["--db", self.db_path, *flags])
        return code, out.getvalue(), err.getvalue()

    def _preview_json(self, *flags):
        code, out, err = self._run(*flags, "--preview", "--format", "json")
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        return payload, err


class TestSetPreview(_TempDBCase):
    def test_structured_preview_renders_old_new_and_file_ops(self):
        payload, _err = self._preview_json("--ids", "1", "--batch-set-title", "Renamed")
        self.assertTrue(payload["dry_run"])
        self.assertFalse(payload["committed"])
        self.assertEqual(
            payload["results"],
            [
                {
                    "id": 1,
                    "verb": "set title 'Renamed'",
                    "status": "applied",
                    "detail": None,
                }
            ],
        )
        book = payload["preview"]["books"]["1"]
        self.assertEqual(book["title"], {"old": "First Book", "new": "Renamed"})
        self.assertEqual(book["title_sort"], {"old": "First Book", "new": "Renamed"})
        # The engine-computed relayout rides with the rename.
        self.assertIn("path", book)
        ops = payload["preview"]["file_ops"]
        self.assertTrue(ops)
        self.assertEqual({op["action"] for op in ops}, {"move_book", "rename_format"})
        self.assertEqual(payload["preview"]["cascade_book_ids"], [])
        self.assertEqual(payload["preview"]["preferences"], {})
        self.assertEqual(payload["preview"]["custom_columns"], {})

    def test_preview_text_section_renders_the_diff(self):
        code, out, _err = self._run(
            "--ids", "1", "--batch-set-title", "Renamed", "--preview"
        )
        self.assertEqual(code, 0)
        self.assertIn("SET WRITE PREVIEW", out)
        self.assertIn("title: 'First Book' -> 'Renamed'", out)
        self.assertIn("Deferred file operations:", out)
        self.assertIn("move_book book 1", out)
        self.assertIn("Preview summary: 1 would apply", out)
        # The live database never heard about it.
        con = sqlite3.connect(self.db_path)
        title = con.execute("SELECT title FROM books WHERE id = 1").fetchone()[0]
        con.close()
        self.assertEqual(title, "First Book")

    def test_set_diff_reports_added_and_removed(self):
        payload, _err = self._preview_json(
            "--ids",
            "1",
            "--batch-add-tag",
            "Owned",
            "--batch-remove-tag",
            "Curated",
        )
        tags = payload["preview"]["books"]["1"]["tags"]
        self.assertEqual(tags["added"], ["Owned"])
        self.assertEqual(tags["removed"], ["Curated"])
        self.assertIn("Curated", tags["old_order"])
        self.assertNotIn("Curated", tags["new_order"])

    def test_noop_preview_is_empty_with_exit_0(self):
        code, out, _err = self._run(
            "--ids", "1", "--batch-add-tag", "Curated", "--preview"
        )
        self.assertEqual(code, 0)
        self.assertIn("No changes would be made.", out)
        self.assertIn("0 would apply, 1 already-so, 0 failed", out)

    def test_empty_selection_reports_the_empty_shape_without_the_engine(self):
        payload, err = self._preview_json(
            "--from-search", "tags:zzznope", "--batch-add-tag", "x"
        )
        self.assertEqual(payload["ids"], [])
        self.assertEqual(
            payload["preview"],
            {
                "books": {},
                "preferences": {},
                "custom_columns": {},
                "file_ops": [],
                "cascade_book_ids": [],
            },
        )
        self.assertEqual(payload["results"], [])
        self.assertEqual(err, "")

    def test_failed_row_exits_1_and_names_the_cause(self):
        code, _out, err = self._run(
            "--ids", "1", "--batch-set-column", "nosuch", "v", "--preview"
        )
        self.assertEqual(code, 1)
        self.assertIn("Failures (the apply would fail):", err)
        self.assertIn("Custom column #nosuch not found", err)
        payload = json.loads(
            self._run(
                "--ids",
                "1",
                "--batch-set-column",
                "nosuch",
                "v",
                "--preview",
                "--format",
                "json",
            )[1]
        )
        row = payload["results"][0]
        self.assertEqual(row["status"], "failed")
        self.assertIn("Custom column #nosuch not found", row["detail"])

    def test_unsupported_verb_is_a_typed_row(self):
        def work(handle):
            return [
                run_action(
                    handle,
                    "add book (never a set verb)",
                    lambda h: h.add_book("Ghost", ["G. Author"]),
                )
            ]

        rows, plan = run_preview(self.db_path, work)
        self.assertEqual(rows[0]["status"], "unsupported")
        self.assertIn("unavailable in a write preview", rows[0]["detail"])
        # The plan still collected: the refusal never poisoned the pass.
        self.assertEqual(plan.books, {})

    def test_preview_rows_match_apply_rows(self):
        _code, out, _err = self._run(
            "--ids", "1,2", "--batch-add-tag", "Owned", "--format", "json"
        )
        plain = json.loads(out)
        self.assertEqual(plain["results"], [])
        self.assertNotIn("preview", plain)
        _code, out, _err = self._run(
            "--ids",
            "1,2",
            "--batch-add-tag",
            "Owned",
            "--preview",
            "--format",
            "json",
        )
        previewed = json.loads(out)
        self.assertTrue(all(r["status"] == "applied" for r in previewed["results"]))
        # Same command, now applied for real: the rows agree. The backup
        # dir must sit OUTSIDE the library directory (its own temp dir).
        with tempfile.TemporaryDirectory(prefix="cquarry_prev_bak_") as backup:
            code, out, err = self._run(
                "--ids",
                "1,2",
                "--batch-add-tag",
                "Owned",
                "--apply",
                "--backup-dir",
                backup,
                "--format",
                "json",
            )
        self.assertEqual(code, 0, err)
        applied = json.loads(out)
        self.assertEqual(applied["results"], previewed["results"])

    def test_preview_leaves_source_bytes_rows_and_wal_state_untouched(self):
        before = self._digest()
        code, _out, err = self._run(
            "--ids", "1", "--batch-set-title", "Renamed", "--preview"
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(self._digest(), before)
        self.assertEqual(self._side_files(), [])
        con = sqlite3.connect(self.db_path)
        title = con.execute("SELECT title FROM books WHERE id = 1").fetchone()[0]
        con.close()
        self.assertEqual(title, "First Book")

    def test_wal_refusal_is_a_clean_exit_1(self):
        # The engine refuses an uncheckpointed WAL before anything opens:
        # committed content in the sidecar, connection held open.
        wal = sqlite3.connect(self.db_path)
        self.addCleanup(wal.close)
        wal.execute("PRAGMA journal_mode=WAL")
        wal.execute("INSERT INTO tags (name) VALUES ('waltag')")
        wal.commit()
        self.assertGreater(os.path.getsize(self.db_path + "-wal"), 32)
        before = self._digest()
        code, _out, err = self._run("--ids", "1", "--batch-add-tag", "x", "--preview")
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("ERROR:"))
        self.assertIn("WAL", err)
        self.assertEqual(self._digest(), before)

    def test_live_calibre_refuses_the_preview(self):
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=True):
            code, _out, err = self._run(
                "--ids", "1", "--batch-add-tag", "x", "--preview"
            )
        self.assertEqual(code, 1)
        self.assertIn("Calibre is running", err)

    def test_probe_failure_refuses_closed(self):
        with mock.patch(
            "cquarry_cli.guards.calibre_running",
            return_value=CalibreProbeFailure(detail="pgrep vanished"),
        ):
            code, _out, err = self._run(
                "--ids", "1", "--batch-add-tag", "x", "--preview"
            )
        self.assertEqual(code, 1)
        self.assertIn("could not check whether Calibre is closed", err)

    def test_preview_and_apply_are_exclusive(self):
        code, _out, err = self._run(
            "--ids", "1", "--batch-add-tag", "x", "--preview", "--apply"
        )
        self.assertEqual(code, 2)
        self.assertIn("cannot combine with --apply", err)

    def test_bare_preview_is_a_usage_error(self):
        code, _out, err = self._run("--preview")
        self.assertEqual(code, 2)
        self.assertIn("need a target source", err)

    def test_quiet_json_still_reports(self):
        code, out, err = self._run(
            "--ids",
            "1",
            "--batch-add-tag",
            "Owned",
            "--preview",
            "--quiet",
            "--format",
            "json",
        )
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertIn("preview", payload)
        self.assertEqual(err, "")


class TestSchemaPreview(_TempDBCase):
    def test_saved_search_add_preview_shows_the_preference_diff(self):
        code, out, err = self._run(
            "--saved-search-add", "Mine", "tags:Owned", "--preview"
        )
        self.assertEqual(code, 0, err)
        self.assertIn("preference saved_searches:", out)
        self.assertIn('"Mine": "tags:Owned"', out)
        self.assertIn("Preview only: nothing executed", out)
        con = sqlite3.connect(self.db_path)
        rows = con.execute(
            "SELECT val FROM preferences WHERE key = 'saved_searches'"
        ).fetchall()
        con.close()
        self.assertEqual(rows, [])

    def test_hierarchy_add_already_hierarchical_is_already_so(self):
        con = sqlite3.connect(self.db_path)
        con.execute(
            "INSERT INTO preferences (key, val) VALUES "
            "('categories_using_hierarchy', '[\"tags\"]')"
        )
        con.commit()
        con.close()
        code, out, err = self._run("--hierarchy-add", "tags", "--preview")
        self.assertEqual(code, 0, err)
        self.assertIn("No changes would be made.", out)
        self.assertIn("0 would apply, 1 already-so", out)

    def test_duplicate_column_label_is_a_typed_failed_row(self):
        # The registry row exists (setUp); the engine refuses at
        # apply time, and the preview surfaces that as the typed row
        # instead of a traceback.
        code, _out, err = self._run(
            "--add-custom-column", "audience", "Audience", "text", "--preview"
        )
        self.assertEqual(code, 1)
        self.assertIn("[failed] add_custom_column:", err)
        self.assertIn("already exists", err)

    def test_schema_preview_and_apply_are_exclusive(self):
        code, _out, err = self._run(
            "--saved-search-add", "Mine", "tags:Owned", "--preview", "--apply"
        )
        self.assertEqual(code, 2)
        self.assertIn("cannot combine with --apply", err)

    def test_plain_schema_dry_run_is_unchanged(self):
        code, out, err = self._run("--saved-search-add", "Mine", "tags:Owned")
        self.assertEqual(code, 0, err)
        self.assertNotIn("Preview", out)
        self.assertIn("Dry run: nothing executed", out)


class TestPreviewRenderer(_TempDBCase):
    def test_cascade_lines_render_from_the_payload(self):
        # No live set-mode verb produces a cascade today (every changed
        # book was directly targeted), so the render is pinned from the
        # payload shape the engine defines; the engine's own suite owns
        # cascade truth.
        payload = {
            "books": {
                "5": {
                    "tags": {
                        "added": ["x"],
                        "removed": [],
                        "old_order": [],
                        "new_order": ["x"],
                    }
                }
            },
            "preferences": {},
            "custom_columns": {},
            "file_ops": [],
            "cascade_book_ids": [5],
        }
        lines = render_plan_lines(payload)
        self.assertTrue(any("book 5 (cascaded):" in line for line in lines))
        self.assertIn("Cascaded (changed without being targeted): 5", lines)


class TestPreviewHelpSurface(_TempDBCase):
    def test_set_topic_and_machine_help_document_the_flag(self):
        from cquarry_cli import helpcli

        # --preview is a set/schema dry-run modifier: the set topic page
        # and the machine help carry it, not the single-book write page.
        set_page = helpcli.render_topic("set")
        self.assertIn("--preview", set_page)
        json_page = helpcli.topic_json()
        self.assertIn("--preview", json_page)


if __name__ == "__main__":
    unittest.main()
