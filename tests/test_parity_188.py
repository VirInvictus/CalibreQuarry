"""End-to-end regression tests for the issue #188 wave (v4.22.0):

1. ``--search-annotations`` (FTS5 search: text/json/snippets/no-stemming,
   ``--restrict`` scoping, the ``--search`` pairing).
2. ``--export-annotations`` deepening (discovery dumps, collection-v1
   export with its local/web user vocabulary, ``--user-type``, the
   ``--search`` book scoping).
3. The entity-notes read surface (``--notes``, ``--notes-show``,
   ``--notes-search``, library-shape under ``--restrict``).
4. ``run annotations`` (import/remove/reindex: dry-run plans, usage
   doors, the apply rails over a faked writer).
5. ``run notes`` (the notes seam behind the verb: preview rows, doors,
   the mandatory ``--backup-dir`` apply door).
6. Help surfaces carry the new modes and run verbs.
"""

from __future__ import annotations

import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _fixtures import build_library
from cquarry.annotations import validate_annotation_collection

from cquarry_cli.cli import main


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = main(argv)
    return rc, out.getvalue(), err.getvalue()


def _searchable(annot_data: str) -> str:
    data = json.loads(annot_data)
    return "\n".join(
        data[key] for key in ("highlighted_text", "notes", "title") if data.get(key)
    )


def _seed_annotations(db_path: Path) -> None:
    """Two books' annotations, indexed by the schema's own triggers. One local
    highlight, one kobo bookmark."""
    con = sqlite3.connect(db_path)
    annots = [
        (
            1,
            "EPUB",
            "local",
            "viewer",
            "2025-03-01T12:00:00+00:00",
            "a-fear",
            "highlight",
            json.dumps(
                {
                    "type": "highlight",
                    "uuid": "a-fear",
                    "spine_index": 5,
                    "start_cfi": "/4/2/10",
                    "end_cfi": "/4/2/12",
                    "highlighted_text": "Fear is the mind-killer.",
                    "notes": "Litany against fear",
                    "style": {"kind": "color", "which": "yellow"},
                    "timestamp": "2025-03-01T12:00:00+00:00",
                }
            ),
        ),
        (
            1,
            "EPUB",
            "kobo",
            "reader2",
            "2025-03-03T12:00:00+00:00",
            "a-ch1",
            "bookmark",
            json.dumps(
                {
                    "type": "bookmark",
                    "uuid": "a-ch1",
                    "spine_index": 1,
                    "title": "Chapter 1",
                    "timestamp": "2025-03-03T12:00:00+00:00",
                }
            ),
        ),
        (
            2,
            "EPUB",
            "local",
            "viewer",
            "2025-04-01T09:00:00+00:00",
            "a-wiz",
            "highlight",
            json.dumps(
                {
                    "type": "highlight",
                    "uuid": "a-wiz",
                    "spine_index": 2,
                    "start_cfi": "/2/4/2",
                    "highlighted_text": "Speak, and be whole.",
                    "timestamp": "2025-04-01T09:00:00+00:00",
                }
            ),
        ),
    ]
    con.executemany(
        "INSERT INTO annotations (book, format, user_type, user, timestamp, "
        "annot_id, annot_type, annot_data, searchable_text) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(*row, _searchable(row[7])) for row in annots],
    )
    con.commit()
    con.close()


def _seed_notes(db_path: Path) -> None:
    """A minimal .calnotes/notes.db with one tag note. The read tier and
    the notes seam's plan/preview read this shape; the apply dispatch is
    never driven here (the seam's own battery covers it)."""
    notes_dir = db_path.parent / ".calnotes"
    notes_dir.mkdir(exist_ok=True)
    con = sqlite3.connect(notes_dir / "notes.db")
    con.executescript(
        """
        CREATE TABLE notes (
            id INTEGER PRIMARY KEY, item INTEGER NOT NULL,
            colname TEXT NOT NULL, doc TEXT NOT NULL,
            ctime TIMESTAMP, mtime TIMESTAMP, resource_urls TEXT);
        CREATE TABLE searchable_text (
            id INTEGER PRIMARY KEY, item INTEGER NOT NULL,
            colname TEXT NOT NULL, searchable_text TEXT NOT NULL);
        """
    )
    con.execute(
        "INSERT INTO notes (item, colname, doc, ctime, mtime) "
        "VALUES (1, 'tags', '<p>The litany tag documents Dune rereads.</p>', "
        "'2026-12-19', '2026-12-19')"
    )
    con.execute(
        "INSERT INTO searchable_text (item, colname, searchable_text) "
        "VALUES (1, 'tags', 'the litany tag documents dune rereads')"
    )
    con.commit()
    con.close()


def _make_library(root: Path) -> Path:
    db_path = build_library(
        root / "metadata.db",
        books=[
            dict(
                book_id=1,
                title="Dune",
                authors=("Frank Herbert",),
                tags=("sf", "litany"),
            ),
            dict(book_id=2, title="Nova", authors=("Samuel Delany",), tags=("sf",)),
        ],
    )
    _seed_annotations(db_path)
    _seed_notes(db_path)
    return db_path


class _Parity188(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = _make_library(Path(self._tmp.name))

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        return _run_cli([*argv, "--db", str(self.db_path)])


class TestAnnotationSearch(_Parity188):
    def test_text_render_groups_by_book_in_rank_order(self):
        rc, out, err = self.run_cli("--search-annotations", "fear")
        self.assertEqual(rc, 0, err)
        self.assertIn("(1 matches)", out)
        self.assertIn("#1 Dune", out)
        self.assertIn("[1] highlight 2025-03-01: Fear is the mind-killer.", out)
        self.assertIn("1 annotation match(es).", out)

    def test_json_rows_carry_identity_and_rank(self):
        rc, out, err = self.run_cli(
            "--search-annotations", "fear", "--snippets", "--format", "json"
        )
        self.assertEqual(rc, 0, err)
        rows = json.loads(out)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["annot_id"], "a-fear")
        self.assertEqual(row["book_id"], 1)
        self.assertEqual(row["kind"], "highlight")
        self.assertIn("mind-killer", row["text"])
        self.assertIn("snippet", row)

    def test_no_stemming_hits_exact_forms_only(self):
        rc, out, _ = self.run_cli("--search-annotations", "fear", "--no-stemming")
        self.assertEqual(rc, 0)
        self.assertIn("(1 matches)", out)
        rc, out, _ = self.run_cli("--search-annotations", "fears", "--no-stemming")
        self.assertEqual(rc, 0)
        self.assertIn("(0 matches)", out)

    def test_restrict_scopes_the_hits(self):
        # book 2's highlight matches "speak" but sits outside the view
        # (tags:litany is book 1 only; tags:sf is both).
        rc, out, err = self.run_cli(
            "--restrict", "tags:litany", "--search-annotations", "speak OR fear"
        )
        self.assertEqual(rc, 0, err)
        self.assertIn("#1 Dune", out)
        self.assertNotIn("Nova", out)

    def test_search_pairing_scopes_by_expression(self):
        rc, out, err = self.run_cli(
            "--search-annotations", "speak OR fear", "--search", "tags:litany"
        )
        self.assertEqual(rc, 0, err)
        self.assertIn("#1 Dune", out)
        self.assertNotIn("Nova", out)
        # A scoping expression matching nothing exits 0 with the notice.
        rc, out, err = self.run_cli(
            "--search-annotations", "fear", "--search", "tags:NoSuchWing"
        )
        self.assertEqual(rc, 0, err)
        self.assertIn("No books matched", err)

    def test_empty_query_is_usage(self):
        rc, out, err = self.run_cli("--search-annotations", "   ")
        self.assertEqual(rc, 2)
        self.assertIn("non-empty", err)

    def test_bad_fts5_syntax_is_exit_1(self):
        rc, out, err = self.run_cli("--search-annotations", "AND nothing")
        self.assertEqual(rc, 1)
        self.assertIn("ERROR: annotation search failed", err)

    def test_format_refusal_and_modifier_doors(self):
        rc, _, err = self.run_cli("--search-annotations", "fear", "--format", "md")
        self.assertEqual(rc, 2)
        self.assertIn("supports --format json", err)
        rc, _, err = self.run_cli("--no-stemming", "--stats")
        self.assertEqual(rc, 2)
        self.assertIn("is a modifier of --search-annotations", err)
        rc, _, err = self.run_cli("--user-type", "web", "--stats")
        self.assertEqual(rc, 2)
        self.assertIn("is a modifier of", err)


class TestAnnotationsExportExtensions(_Parity188):
    def test_discovery_dumps(self):
        rc, out, err = self.run_cli("--export-annotations", "--list-users")
        self.assertEqual(rc, 0, err)
        self.assertIn('"user_type": "kobo"', out)
        self.assertIn('"user_type": "local"', out)
        rc, out, err = self.run_cli(
            "--export-annotations", "--list-users", "--format", "json"
        )
        self.assertEqual(rc, 0, err)
        rows = json.loads(out)
        self.assertEqual(
            sorted((r["user_type"], r["user"]) for r in rows),
            [("kobo", "reader2"), ("local", "viewer")],
        )
        rc, out, err = self.run_cli("--export-annotations", "--list-types")
        self.assertEqual(rc, 0, err)
        self.assertIn("bookmark", out)
        rc, out, err = self.run_cli(
            "--export-annotations", "--list-styles", "--format", "json"
        )
        self.assertEqual(rc, 0, err)
        self.assertIsInstance(json.loads(out), list)

    def test_discovery_list_flags_are_export_annotations_modifiers(self):
        for flag in ("--list-users", "--list-types", "--list-styles"):
            rc, _, err = self.run_cli(flag, "--stats")
            self.assertEqual(rc, 2, flag)
            self.assertIn("is a modifier of --export-annotations", err)

    def test_collection_export_round_trips_through_the_validator(self):
        rc, out, err = self.run_cli(
            "--export-annotations",
            "--id",
            "1",
            "--collection",
            "--output",
            str(Path(self._tmp.name) / "coll.json"),
            "--quiet",
        )
        self.assertEqual(rc, 0, err)
        payload = json.loads((Path(self._tmp.name) / "coll.json").read_text())
        self.assertEqual(payload["type"], "calibre_annotation_collection")
        self.assertEqual(payload["version"], 1)
        # The kobo bookmark cannot round-trip (the schema's user
        # vocabulary is local/web); the local highlight does.
        # The validator's clean rows keep the annotation identity, not
        # the collection's per-entry book/format columns.
        annotations, _skipped = validate_annotation_collection(payload, "EPUB")
        self.assertEqual(len(annotations), 1)
        self.assertEqual(annotations[0]["uuid"], "a-fear")
        self.assertEqual(payload["annotations"][0]["book_id"], 1)
        self.assertEqual(payload["annotations"][0]["format"], "EPUB")

    def test_collection_doors(self):
        rc, _, err = self.run_cli("--export-annotations", "--collection")
        self.assertEqual(rc, 2)
        self.assertIn("ONE source book", err)
        rc, _, err = self.run_cli(
            "--export-annotations", "--id", "1", "--collection", "--format", "text"
        )
        self.assertEqual(rc, 2)
        self.assertIn("v1", err)
        rc, _, err = self.run_cli("--collection", "--stats")
        self.assertEqual(rc, 2)
        self.assertIn("is a modifier of --export-annotations", err)

    def test_user_type_filter_and_disagreement_door(self):
        # kobo is not a --user-type choice; argparse refuses before main().
        with self.assertRaises(SystemExit) as ctx:
            self.run_cli(
                "--export-annotations",
                "--id",
                "1",
                "--user-type",
                "kobo",
                "--format",
                "json",
            )
        self.assertEqual(ctx.exception.code, 2)
        rc, out, err = self.run_cli(
            "--export-annotations",
            "--id",
            "1",
            "--user-type",
            "local",
            "--user",
            "kobo:reader2",
        )
        self.assertEqual(rc, 2)
        self.assertIn("disagrees", err)
        rc, out, err = self.run_cli(
            "--export-annotations",
            "--id",
            "1",
            "--user-type",
            "local",
            "--format",
            "json",
        )
        self.assertEqual(rc, 0, err)
        data = json.loads(out)
        kinds = [a.get("kind") or a.get("annot_type") for a in data[0]["annotations"]]
        self.assertEqual(kinds, ["highlight"])

    def test_search_scoping_pairs_with_export(self):
        rc, out, err = self.run_cli(
            "--export-annotations", "--search", "tags:litany", "--format", "json"
        )
        self.assertEqual(rc, 0, err)
        data = json.loads(out)
        self.assertEqual([b["book_id"] for b in data], [1])
        rc, _, err = self.run_cli("--export-annotations", "--search", "tags:NoSuchWing")
        self.assertEqual(rc, 0)
        rc, _, err = self.run_cli("--export-annotations", "--search-annotations", "x")
        self.assertEqual(rc, 2)
        self.assertIn("mutually exclusive", err)


class TestNotesReadModes(_Parity188):
    def test_list_all_and_scoped(self):
        rc, out, err = self.run_cli("--notes")
        self.assertEqual(rc, 0, err)
        self.assertIn("[tags] #1 sf", out)
        self.assertIn("1 note(s) in the library.", out)
        rc, out, err = self.run_cli("--notes", "tags")
        self.assertEqual(rc, 0, err)
        self.assertIn("field tags", out)
        rc, out, err = self.run_cli("--notes", "authors")
        self.assertEqual(rc, 0, err)
        self.assertIn("0 note(s)", out)

    def test_list_json_shape(self):
        rc, out, err = self.run_cli("--notes", "--format", "json")
        self.assertEqual(rc, 0, err)
        rows = json.loads(out)
        self.assertEqual(rows[0]["colname"], "tags")
        self.assertEqual(rows[0]["item"], 1)
        self.assertEqual(rows[0]["name"], "sf")

    def test_show_plain_html_and_missing(self):
        rc, out, err = self.run_cli("--notes-show", "tags", "1")
        self.assertEqual(rc, 0, err)
        self.assertIn("The litany tag documents Dune rereads.", out)
        rc, out, err = self.run_cli("--notes-show", "tags", "1", "--as-html")
        self.assertEqual(rc, 0, err)
        self.assertIn("<p>", out)
        rc, out, err = self.run_cli("--notes-show", "tags", "99")
        self.assertEqual(rc, 1)
        self.assertIn("no note on tags item 99", err)
        rc, out, err = self.run_cli("--notes-show", "tags", "zz")
        self.assertEqual(rc, 2)
        self.assertIn("must be an integer", err)

    def test_search_with_field_and_snippets(self):
        rc, out, err = self.run_cli("--notes-search", "litany", "--snippets")
        self.assertEqual(rc, 0, err)
        self.assertIn("[tags] #1 sf", out)
        self.assertIn("Dune rereads", out)
        rc, out, err = self.run_cli(
            "--notes-search", "litany", "--field", "authors", "--format", "json"
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out), [])
        rc, _, err = self.run_cli("--notes-search", "   ")
        self.assertEqual(rc, 2)

    def test_notes_modes_refuse_restrict(self):
        for argv in (
            ("--restrict", "tags:sf", "--notes"),
            ("--restrict", "tags:sf", "--notes-show", "tags", "1"),
            ("--restrict", "tags:sf", "--notes-search", "litany"),
        ):
            rc, _, err = self.run_cli(*argv)
            self.assertEqual(rc, 2, argv)
            self.assertIn("hang off fields", err)

    def test_modifier_doors_and_exclusivity(self):
        rc, _, err = self.run_cli("--as-html", "--stats")
        self.assertEqual(rc, 2)
        self.assertIn("is a modifier of --notes-show", err)
        rc, _, err = self.run_cli("--field", "tags", "--stats")
        self.assertEqual(rc, 2)
        self.assertIn("is a modifier of --notes-search", err)
        rc, _, err = self.run_cli("--notes", "--notes-show", "tags", "1")
        self.assertEqual(rc, 2)
        self.assertIn("mutually exclusive", err)


class _ApplyHarness(_Parity188):
    """Shared fake-writer plumbing for the apply-rails tests: the rails
    themselves (guards.preflight_write_rails) are mocked to focus, the
    engine writer is a recording fake."""

    def _preflight_ok(self, backup_dir="/tmp/fake-backups"):
        return mock.patch(
            "cquarry_cli.guards.preflight_write_rails",
            return_value=(0, backup_dir),
        )


class TestRunAnnotationsVerbs(_ApplyHarness):
    def _write_collection(self, path: Path, book_id: int = 2) -> Path:
        payload = {
            "type": "calibre_annotation_collection",
            "version": 1,
            "annotations": [
                {
                    "type": "highlight",
                    "uuid": "new-1",
                    "timestamp": "2025-05-01T10:00:00+00:00",
                    "highlighted_text": "New quote.",
                    "book_id": book_id,
                    "format": "EPUB",
                    "user_type": "local",
                    "user": "viewer",
                }
            ],
        }
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_import_plan_from_collection(self):
        coll = self._write_collection(Path(self._tmp.name) / "c.json")
        rc, out, err = self.run_cli(
            "run",
            "annotations",
            "--import-book",
            "2",
            "--import-format",
            "EPUB",
            "--import-file",
            str(coll),
        )
        self.assertEqual(rc, 0, err)
        self.assertIn("import plan: 1 annotation(s) into book 2 (Nova)", out)
        self.assertIn("Dry run: nothing written", out)

    def test_import_plan_json_and_skipped_count(self):
        coll = self._write_collection(Path(self._tmp.name) / "c.json")
        rc, out, err = self.run_cli(
            "run",
            "annotations",
            "--import-book",
            "2",
            "--import-format",
            "txt",
            "--import-file",
            str(coll),
            "--format",
            "json",
        )
        self.assertEqual(rc, 0, err)
        plan = json.loads(out)["plan"]
        self.assertEqual(plan["book"], 2)
        self.assertEqual(plan["annotations"], 0)
        self.assertEqual(plan["skipped_format"], 1)

    def test_import_doors(self):
        coll = self._write_collection(Path(self._tmp.name) / "c.json")
        base = ("run", "annotations", "--import-book", "2", "--import-format", "EPUB")
        rc, _, err = self.run_cli(*base)
        self.assertEqual(rc, 2)
        self.assertIn("travel together", err)
        rc, _, err = self.run_cli("run", "annotations")
        self.assertEqual(rc, 2)
        self.assertIn("exactly one action", err)
        rc, _, err = self.run_cli(
            "run",
            "annotations",
            "--import-book",
            "99",
            "--import-format",
            "EPUB",
            "--import-file",
            str(coll),
        )
        self.assertEqual(rc, 2)
        self.assertIn("unknown book id 99", err)
        bad = Path(self._tmp.name) / "bad.json"
        bad.write_text('{"type": "nope"}', encoding="utf-8")
        rc, _, err = self.run_cli(
            "run",
            "annotations",
            "--import-book",
            "2",
            "--import-format",
            "EPUB",
            "--import-file",
            str(bad),
        )
        self.assertEqual(rc, 2)
        self.assertIn("invalid annotation collection", err)

    def test_remove_plan_and_unknown_ids(self):
        rc, out, err = self.run_cli("run", "annotations", "--remove-ids", "1,3")
        self.assertEqual(rc, 0, err)
        self.assertIn("remove plan: 2 annotation(s)", out)
        self.assertIn("[1] book 1 EPUB highlight", out)
        rc, _, err = self.run_cli("run", "annotations", "--remove-ids", "999")
        self.assertEqual(rc, 2)
        self.assertIn("unknown annotation row id(s) [999]", err)

    def test_reindex_plan_and_scope_door(self):
        rc, out, err = self.run_cli("run", "annotations", "--reindex")
        self.assertEqual(rc, 0, err)
        self.assertIn("rebuild both FTS tables library-wide", out)
        self.assertIn("3 annotation(s) in the library", out)
        rc, out, err = self.run_cli(
            "run", "annotations", "--reindex", "--ids", "2", "--format", "json"
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out)["plan"]["count_scope"], [2])
        rc, _, err = self.run_cli("run", "annotations", "--reindex", "--ids", "99")
        self.assertEqual(rc, 2)
        self.assertIn("unknown book id(s) [99]", err)

    def test_apply_import_rides_the_rails_and_one_engine_call(self):
        coll = self._write_collection(Path(self._tmp.name) / "c.json")
        instance = mock.MagicMock()
        instance.__enter__ = mock.Mock(return_value=instance)
        instance.__exit__ = mock.Mock(return_value=False)
        instance.merge_annotations = mock.Mock(
            return_value={"imported": 1, "unchanged": 0}
        )
        holder = mock.MagicMock(return_value=instance)
        with (
            self._preflight_ok(),
            mock.patch("cquarry.write.WritableCalibreDB", holder),
        ):
            rc, out, err = self.run_cli(
                "run",
                "annotations",
                "--apply",
                "--backup-dir",
                "/tmp/fake-backups",
                "--import-book",
                "2",
                "--import-format",
                "EPUB",
                "--import-file",
                str(coll),
            )
        self.assertEqual(rc, 0, err)
        holder.assert_called_once_with(str(self.db_path))
        instance.merge_annotations.assert_called_once()
        args = instance.merge_annotations.call_args[0]
        self.assertEqual(args[0], 2)
        self.assertEqual(args[1], "EPUB")
        self.assertIsInstance(args[2], dict)  # the collection payload, verbatim
        self.assertIn("Imported 1 annotation(s) into book 2", out)

    def test_apply_preweave_refusal_passthrough(self):
        coll = self._write_collection(Path(self._tmp.name) / "c.json")
        with mock.patch(
            "cquarry_cli.guards.preflight_write_rails", return_value=(2, None)
        ):
            rc, _, err = self.run_cli(
                "run",
                "annotations",
                "--apply",
                "--import-book",
                "2",
                "--import-format",
                "EPUB",
                "--import-file",
                str(coll),
            )
        self.assertEqual(rc, 2)

    def test_apply_lock_error_is_exit_1(self):
        import sqlite3 as _sqlite3

        coll = self._write_collection(Path(self._tmp.name) / "c.json")
        boom = mock.MagicMock()
        boom.return_value.__enter__ = mock.Mock(
            side_effect=_sqlite3.OperationalError("database is locked")
        )
        with self._preflight_ok(), mock.patch("cquarry.write.WritableCalibreDB", boom):
            rc, _, err = self.run_cli(
                "run",
                "annotations",
                "--apply",
                "--backup-dir",
                "/tmp/fake-backups",
                "--import-book",
                "2",
                "--import-format",
                "EPUB",
                "--import-file",
                str(coll),
            )
        self.assertEqual(rc, 1)
        self.assertIn("write lock", err)

    def test_apply_engine_refusal_is_exit_1(self):
        coll = self._write_collection(Path(self._tmp.name) / "c.json")
        instance = mock.MagicMock()
        instance.__enter__ = mock.Mock(return_value=instance)
        instance.__exit__ = mock.Mock(return_value=False)
        instance.merge_annotations = mock.Mock(
            side_effect=ValueError("Invalid annotation user")
        )
        holder = mock.MagicMock(return_value=instance)
        with (
            self._preflight_ok(),
            mock.patch("cquarry.write.WritableCalibreDB", holder),
        ):
            rc, _, err = self.run_cli(
                "run",
                "annotations",
                "--apply",
                "--backup-dir",
                "/tmp/fake-backups",
                "--import-book",
                "2",
                "--import-format",
                "EPUB",
                "--import-file",
                str(coll),
            )
        self.assertEqual(rc, 1)
        self.assertIn("the engine refused the import", err)

    def test_apply_remove_and_reindex_engine_calls(self):
        instance = mock.MagicMock()
        instance.__enter__ = mock.Mock(return_value=instance)
        instance.__exit__ = mock.Mock(return_value=False)
        instance.delete_annotations = mock.Mock(return_value=2)
        instance.reindex_annotations = mock.Mock(return_value=3)
        holder = mock.MagicMock(return_value=instance)
        with (
            self._preflight_ok(),
            mock.patch("cquarry.write.WritableCalibreDB", holder),
        ):
            rc, out, err = self.run_cli(
                "run",
                "annotations",
                "--apply",
                "--backup-dir",
                "/tmp/fake-backups",
                "--remove-ids",
                "1,3",
            )
            self.assertEqual(rc, 0, err)
            instance.delete_annotations.assert_called_once_with([1, 3])
            self.assertIn("Removed 2 annotation(s).", out)
            rc, out, err = self.run_cli(
                "run",
                "annotations",
                "--apply",
                "--backup-dir",
                "/tmp/fake-backups",
                "--reindex",
                "--ids",
                "1,2",
            )
            self.assertEqual(rc, 0, err)
            instance.reindex_annotations.assert_called_once_with([1, 2])
            self.assertIn("Reindexed 3 annotation(s).", out)


class TestRunNotesVerbs(_Parity188):
    def test_dry_run_renders_engine_preview_rows(self):
        with mock.patch("sys.stdin", io.StringIO("<p>authored note</p>")):
            rc, out, err = self.run_cli(
                "run", "notes", "--set-note", "authors", "1", "-"
            )
        self.assertEqual(rc, 0, err)
        self.assertIn("run notes set plan (1 op row(s)):", out)
        self.assertIn('"target": "authors[1]"', out)
        self.assertIn("Dry run: nothing written", out)
        rc, out, err = self.run_cli("run", "notes", "--remove-note", "tags", "1")
        self.assertEqual(rc, 0, err)
        self.assertIn('"effect": "delete-and-retire"', out)

    def test_dry_run_json_shape(self):
        with mock.patch("sys.stdin", io.StringIO("doc")):
            rc, out, err = self.run_cli(
                "run",
                "notes",
                "--set-note",
                "authors",
                "1",
                "-",
                "--format",
                "json",
            )
        self.assertEqual(rc, 0, err)
        plan = json.loads(out)["plan"]
        self.assertEqual(plan[0]["kind"], "set_note")
        self.assertEqual(plan[0]["target"], "authors[1]")

    def test_doors(self):
        rc, _, err = self.run_cli("run", "notes")
        self.assertEqual(rc, 2)
        self.assertIn("exactly one of --set-note", err)

    def test_a_snapshot_error_refuses_the_dry_run_as_exit_1(self):
        # Issue #560: cquarry's NotesSnapshotError (a linked .calnotes
        # path, planning I/O or lock failures) is a NotesWriteError, not
        # a ValueError, and escaped the dry-run preview gate as a
        # traceback until 5.28.1.
        from cquarry.writenotes import NotesSnapshotError

        with mock.patch("sys.stdin", io.StringIO("doc")):
            with mock.patch(
                "cquarry_cli.writeops.preview_notes_write",
                side_effect=NotesSnapshotError(
                    "linked .calnotes path outside the snapshot"
                ),
            ):
                rc, out, err = self.run_cli(
                    "run", "notes", "--set-note", "authors", "1", "-"
                )
        self.assertEqual(rc, 1)
        self.assertIn("linked .calnotes path", err)
        self.assertNotIn("Traceback", err)

    def test_a_snapshot_error_blocks_the_json_apply_dispatch(self):
        # The JSON apply preflight must not dispatch the write when the
        # preview cannot even read the sidecar (#560): exit 1, no
        # envelope over an unapplied write, run_notes_write never called.
        from cquarry.writenotes import NotesSnapshotError

        with mock.patch("sys.stdin", io.StringIO("doc")):
            with (
                mock.patch(
                    "cquarry_cli.writeops.preview_notes_write",
                    side_effect=NotesSnapshotError("sidecar unreadable"),
                ),
                mock.patch("cquarry_cli.writeops.run_notes_write") as apply_mock,
            ):
                rc, out, err = self.run_cli(
                    "run",
                    "notes",
                    "--set-note",
                    "authors",
                    "1",
                    "-",
                    "--apply",
                    "--backup-dir",
                    str(self._tmp.name),
                    "--format",
                    "json",
                )
        self.assertEqual(rc, 1)
        self.assertIn("sidecar unreadable", err)
        self.assertNotIn("Traceback", err)
        apply_mock.assert_not_called()
        # Both actions: the mutually exclusive group refuses before main().
        with self.assertRaises(SystemExit) as ctx:
            self.run_cli(
                "run",
                "notes",
                "--set-note",
                "authors",
                "1",
                "-",
                "--remove-note",
                "tags",
                "1",
            )
        self.assertEqual(ctx.exception.code, 2)
        rc, _, err = self.run_cli("run", "notes", "--set-note", "authors", "zz", "-")
        self.assertEqual(rc, 2)
        self.assertIn("must be an integer", err)
        rc, _, err = self.run_cli(
            "run",
            "notes",
            "--set-note",
            "authors",
            "1",
            str(Path(self._tmp.name) / "missing.md"),
        )
        self.assertEqual(rc, 2)
        self.assertIn("could not read the note document", err)
        # The banned-label door rides a nonempty doc (empty input has its
        # own door now); the label, not the document, is what this pins.
        with mock.patch("sys.stdin", io.StringIO("doc")):
            rc, _, err = self.run_cli(
                "run", "notes", "--set-note", "#reading_status", "1", "-"
            )
        self.assertEqual(rc, 2)
        self.assertIn("banned", err)

    def test_apply_demands_backup_dir(self):
        with mock.patch("sys.stdin", io.StringIO("doc")):
            rc, _, err = self.run_cli(
                "run", "notes", "--apply", "--set-note", "authors", "1", "-"
            )
        self.assertEqual(rc, 2)
        self.assertIn("requires --backup-dir", err)

    def test_apply_routes_through_the_seam(self):
        with (
            mock.patch("sys.stdin", io.StringIO("doc")),
            mock.patch(
                "cquarry_cli.writeops.run_notes_write",
                return_value=0,
            ) as apply_notes,
        ):
            rc, out, err = self.run_cli(
                "run",
                "notes",
                "--apply",
                "--backup-dir",
                "/tmp/fake-backups",
                "--set-note",
                "authors",
                "1",
                "-",
            )
        self.assertEqual(rc, 0, err)
        apply_notes.assert_called_once()
        _db_path, op = apply_notes.call_args[0]
        self.assertEqual(op.set_notes[0]["colname"], "authors")
        self.assertEqual(op.set_notes[0]["doc"], "doc")
        self.assertEqual(apply_notes.call_args[1]["backup_dir"], "/tmp/fake-backups")

    def test_apply_seam_failure_passthrough(self):
        with (
            mock.patch("sys.stdin", io.StringIO("doc")),
            mock.patch(
                "cquarry_cli.writeops.run_notes_write",
                return_value=1,
            ),
        ):
            rc, _, _ = self.run_cli(
                "run",
                "notes",
                "--apply",
                "--backup-dir",
                "/tmp/fake-backups",
                "--set-note",
                "authors",
                "1",
                "-",
            )
        self.assertEqual(rc, 1)

    def test_set_refuses_an_empty_document(self):
        # The engine's delete sentinel is exactly the empty string; the
        # door refuses it ahead of the plan (#269, Option A) instead of
        # silently planning a delete-and-retire.
        empty = Path(self._tmp.name) / "empty.md"
        empty.write_text("", encoding="utf-8")
        rc, _, err = self.run_cli("run", "notes", "--set-note", "tags", "1", str(empty))
        self.assertEqual(rc, 2)
        self.assertIn("--remove-note", err)
        with mock.patch("sys.stdin", io.StringIO("")):
            rc, _, err = self.run_cli("run", "notes", "--set-note", "tags", "1", "-")
        self.assertEqual(rc, 2)
        self.assertIn("--remove-note", err)

    def test_set_refuses_a_non_utf8_document_cleanly(self):
        raw = Path(self._tmp.name) / "cp1252.md"
        raw.write_bytes("Café né".encode("cp1252"))
        rc, _, err = self.run_cli("run", "notes", "--set-note", "tags", "1", str(raw))
        self.assertEqual(rc, 2)
        self.assertIn("not valid UTF-8", err)
        self.assertNotIn("Traceback", err)


class TestReviewFixes188(_Parity188):
    """Regression pins for the code-review findings: the collection
    export's field fidelity (engine exporter + the local/web skip), the
    CSV-parse and stray-scope doors, the schema tolerance, and the
    reindex wording honesty."""

    def test_collection_export_is_field_faithful(self):
        # A real library's timestamp column holds epoch floats and this
        # branch's own remove creates tombstones: the engine exporter
        # must build entries from annot_data and never export removed
        # rows, and the payload must still re-validate.
        con = sqlite3.connect(self.db_path)
        con.execute("UPDATE annotations SET timestamp = 1740830400.0 WHERE id = 1")
        con.execute(
            "INSERT INTO annotations (book, format, user_type, user, timestamp, "
            "annot_id, annot_type, annot_data) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                1,
                "EPUB",
                "local",
                "viewer",
                1740830400.0,
                "a-dead",
                "highlight",
                json.dumps(
                    {
                        "type": "highlight",
                        "uuid": "a-dead",
                        "timestamp": "2025-02-01T12:00:00+00:00",
                        "highlighted_text": "gone",
                        "removed": True,
                    }
                ),
            ),
        )
        con.commit()
        con.close()
        out_file = Path(self._tmp.name) / "c.json"
        rc, out, err = self.run_cli(
            "--export-annotations",
            "--id",
            "1",
            "--collection",
            "--output",
            str(out_file),
            "--quiet",
        )
        self.assertEqual(rc, 0, err)
        payload = json.loads(out_file.read_text())
        entries = payload["annotations"]
        self.assertEqual([e["uuid"] for e in entries], ["a-fear"])
        self.assertEqual(entries[0]["timestamp"], "2025-03-01T12:00:00+00:00")
        annotations, _skipped = validate_annotation_collection(payload, "EPUB")
        self.assertEqual(len(annotations), 1)

    def test_collection_refuses_style(self):
        rc, _, err = self.run_cli(
            "--export-annotations",
            "--id",
            "1",
            "--collection",
            "--style",
            "yellow",
        )
        self.assertEqual(rc, 2)
        self.assertIn("no style dimension", err)

    def test_discovery_flags_refuse_each_other(self):
        rc, _, err = self.run_cli(
            "--export-annotations", "--list-users", "--list-types"
        )
        self.assertEqual(rc, 2)
        self.assertIn("refuse each other", err)

    def test_remove_malformed_ids_exit_2(self):
        rc, _, err = self.run_cli("run", "annotations", "--remove-ids", "abc")
        self.assertEqual(rc, 2)
        self.assertIn("ERROR:", err)
        rc, _, err = self.run_cli("run", "annotations", "--reindex", "--ids", "5,x")
        self.assertEqual(rc, 2)
        self.assertIn("ERROR:", err)

    def test_remove_refuses_stray_scope_flag(self):
        rc, _, err = self.run_cli(
            "run", "annotations", "--remove-ids", "1", "--ids", "2"
        )
        self.assertEqual(rc, 2)
        self.assertIn("modifier of --reindex", err)

    def test_reindex_plan_states_the_scoped_rebuild(self):
        rc, out, err = self.run_cli("run", "annotations", "--reindex", "--ids", "1")
        self.assertEqual(rc, 0, err)
        # The text must not claim library-wide for a scoped pass (#267).
        self.assertIn("rebuild the annotation search indexes for books 1", out)
        self.assertNotIn("library-wide", out)

    def test_remove_on_a_tableless_schema_is_exit_1(self):
        # A schema predating Calibre 6 has no annotations table; the
        # verb refuses with the cause, never a traceback.
        with tempfile.TemporaryDirectory() as tmp:
            db_path = build_library(
                Path(tmp) / "metadata.db",
                books=[dict(book_id=1, title="X", authors=("A",))],
            )
            con = sqlite3.connect(db_path)
            con.execute("DROP TABLE annotations")
            con.commit()
            con.close()
            rc, _, err = _run_cli(
                ["run", "annotations", "--remove-ids", "1", "--db", str(db_path)]
            )
            self.assertEqual(rc, 1)
            self.assertIn("no annotations table", err)

    def test_show_on_a_corrupt_note_is_exit_1(self):
        # A malformed calres:// reference raises in the engine's HTML
        # exporter; the mode surfaces it as exit 1, not a traceback.
        notes_dir = self.db_path.parent / ".calnotes"
        con = sqlite3.connect(notes_dir / "notes.db")
        con.execute(
            "INSERT INTO notes (item, colname, doc, ctime, mtime) "
            "VALUES (2, 'tags', '<img src=\"calres://zzzz\">', "
            "'2026-12-19', '2026-12-19')"
        )
        con.commit()
        con.close()
        rc, _, err = self.run_cli("--notes-show", "tags", "2", "--as-html")
        self.assertEqual(rc, 1)
        self.assertIn("could not export the note", err)


class TestAnnotationReadFixes(_Parity188):
    """The 2026-12-20 audit-wave regression pins (#265, #267, #271,
    #272): a zero-book scope serializes its empty form instead of a bare
    success, the reindex plan's count honors --ids, the raw-array
    pre-check applies the engine's own timestamp parse, and the export
    renderers can never widen the resolved user and book filters."""

    def _seed_web_viewer(self):
        """Book 1 gains a web:viewer highlight: the same user name as the
        local row, a different type. That pairing is the #272
        distinguishing shape; the JSON path always resolved it, the
        md/text re-read did not."""
        con = sqlite3.connect(self.db_path)
        con.execute(
            "INSERT INTO annotations (book, format, user_type, user, timestamp, "
            "annot_id, annot_type, annot_data) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                1,
                "EPUB",
                "web",
                "viewer",
                "2025-05-01T12:00:00+00:00",
                "a-web",
                "highlight",
                json.dumps(
                    {
                        "type": "highlight",
                        "uuid": "a-web",
                        "timestamp": "2025-05-01T12:00:00+00:00",
                        "highlighted_text": "Web capture text.",
                    }
                ),
            ),
        )
        con.commit()
        con.close()

    # -- #265: the zero-book scope serializes its empty form ----------

    def test_zero_scope_search_serializes_empty_json(self):
        rc, out, err = self.run_cli(
            "--search-annotations",
            "fear",
            "--search",
            "title:=NoSuchBook",
            "--format",
            "json",
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out), [])
        self.assertIn("No books matched", err)
        # A stale --output file is replaced with the empty array.
        stale = Path(self._tmp.name) / "stale.json"
        stale.write_text('[{"old": true}]', encoding="utf-8")
        rc, _out, err = self.run_cli(
            "--search-annotations",
            "fear",
            "--search",
            "title:=NoSuchBook",
            "--format",
            "json",
            "--output",
            str(stale),
            "--quiet",
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(stale.read_text()), [])

    def test_zero_scope_export_serializes_empty_json(self):
        stale = Path(self._tmp.name) / "stale.json"
        stale.write_text('[{"old": true}]', encoding="utf-8")
        rc, _out, err = self.run_cli(
            "--export-annotations",
            "--search",
            "title:=NoSuchBook",
            "--format",
            "json",
            "--output",
            str(stale),
            "--quiet",
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(stale.read_text()), [])

    def test_zero_scope_still_validates_the_request(self):
        rc, _, err = self.run_cli(
            "--search-annotations", "   ", "--search", "title:=NoSuchBook"
        )
        self.assertEqual(rc, 2)
        self.assertIn("non-empty", err)
        rc, _, err = self.run_cli(
            "--export-annotations", "--collection", "--search", "title:=NoSuchBook"
        )
        self.assertEqual(rc, 2)
        self.assertIn("give --id BOOK_ID", err)

    def test_matching_scope_still_returns_rows(self):
        rc, out, err = self.run_cli(
            "--search-annotations",
            "fear",
            "--search",
            "tags:litany",
            "--format",
            "json",
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(json.loads(out)), 1)

    # -- #272: the renderers cannot widen the resolved filters --------

    def test_md_and_text_honor_the_qualified_user(self):
        self._seed_web_viewer()
        for fmt in ("md", "text"):
            rc, out, err = self.run_cli(
                "--export-annotations",
                "--id",
                "1",
                "--user",
                "local:viewer",
                "--format",
                fmt,
            )
            self.assertEqual(rc, 0, err)
            self.assertIn("mind-killer", out)
            self.assertNotIn("Web capture text.", out)

    def test_collection_intersects_the_book_scope(self):
        rc, out, err = self.run_cli(
            "--export-annotations",
            "--id",
            "1",
            "--collection",
            "--search",
            "title:=Nova",
            "--format",
            "json",
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out)["annotations"], [])
        rc, out, err = self.run_cli(
            "--export-annotations",
            "--id",
            "1",
            "--collection",
            "--search",
            "title:=Dune",
            "--format",
            "json",
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(json.loads(out)["annotations"]), 1)

    # -- #267: the reindex plan's count honors --ids ------------------

    def test_reindex_plan_counts_the_scope(self):
        rc, out, err = self.run_cli(
            "run", "annotations", "--reindex", "--ids", "2", "--format", "json"
        )
        self.assertEqual(rc, 0, err)
        plan = json.loads(out)["plan"]
        self.assertEqual(plan["annotations"], 1)
        self.assertEqual(plan["count_scope"], [2])
        self.assertEqual(plan["rebuild_scope"], "books")

    def test_reindex_plan_counts_the_library_without_ids(self):
        rc, out, err = self.run_cli(
            "run", "annotations", "--reindex", "--format", "json"
        )
        self.assertEqual(rc, 0, err)
        plan = json.loads(out)["plan"]
        self.assertEqual(plan["annotations"], 3)
        self.assertIsNone(plan["count_scope"])
        self.assertEqual(plan["rebuild_scope"], "library-wide")

    def test_import_refuses_stray_scope_flag_before_the_payload(self):
        rc, _, err = self.run_cli(
            "run",
            "annotations",
            "--import-book",
            "1",
            "--import-format",
            "EPUB",
            "--import-file",
            str(Path(self._tmp.name) / "never-read.json"),
            "--ids",
            "2",
        )
        self.assertEqual(rc, 2)
        self.assertIn("modifier of --reindex", err)

    # -- #271: the raw-array pre-check parses the timestamp ------------

    def _raw_payload(self, timestamp: str) -> Path:
        path = Path(self._tmp.name) / "raw.json"
        path.write_text(
            json.dumps(
                [
                    {
                        "type": "bookmark",
                        "title": "Fixture marker",
                        "timestamp": timestamp,
                        "pos_type": "epubcfi",
                        "pos": "epubcfi(/2/4/2)",
                    }
                ]
            ),
            encoding="utf-8",
        )
        return path

    def test_raw_import_dry_run_refuses_an_unparseable_timestamp(self):
        path = self._raw_payload("not a date")
        rc, _, err = self.run_cli(
            "run",
            "annotations",
            "--import-book",
            "1",
            "--import-format",
            "TXT",
            "--import-file",
            str(path),
            "--format",
            "json",
        )
        self.assertEqual(rc, 2)
        self.assertIn("not an ISO instant", err)

    def test_raw_import_dry_run_plans_a_parseable_timestamp(self):
        path = self._raw_payload("2025-06-01T10:00:00+00:00")
        rc, out, err = self.run_cli(
            "run",
            "annotations",
            "--import-book",
            "1",
            "--import-format",
            "TXT",
            "--import-file",
            str(path),
            "--format",
            "json",
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out)["plan"]["annotations"], 1)


class TestAnnotationReadCoherence(_Parity188):
    """#277 (the one request resolver behind both annotation read doors)
    and #273 (focused reads resolve titles through an ids-scoped
    projection instead of hydrating the whole catalogue)."""

    def _seed_web_viewer(self):
        """Book 1 gains a web:viewer highlight: the same user name as the
        local row, a different type (the #272 distinguishing shape)."""
        con = sqlite3.connect(self.db_path)
        con.execute(
            "INSERT INTO annotations (book, format, user_type, user, timestamp, "
            "annot_id, annot_type, annot_data) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                1,
                "EPUB",
                "web",
                "viewer",
                "2025-05-01T12:00:00+00:00",
                "a-web",
                "highlight",
                json.dumps(
                    {
                        "type": "highlight",
                        "uuid": "a-web",
                        "timestamp": "2025-05-01T12:00:00+00:00",
                        "highlighted_text": "Web capture text.",
                    }
                ),
            ),
        )
        con.commit()
        con.close()

    def test_user_type_disagreement_is_exit_2_on_both_doors(self):
        for argv in (
            (
                "--search-annotations",
                "fear",
                "--user",
                "local:viewer",
                "--user-type",
                "web",
            ),
            ("--export-annotations", "--user", "local:viewer", "--user-type", "web"),
        ):
            rc, _, err = self.run_cli(*argv)
            self.assertEqual(rc, 2, argv)
            self.assertIn("disagrees with the type prefix", err)

    def test_search_honors_the_qualified_user(self):
        self._seed_web_viewer()
        rc, out, err = self.run_cli(
            "--search-annotations",
            "litany OR capture",
            "--user",
            "local:viewer",
            "--format",
            "json",
        )
        self.assertEqual(rc, 0, err)
        rows = json.loads(out)
        self.assertEqual([r["user_type"] for r in rows], ["local"])
        self.assertEqual([r["annot_id"] for r in rows], ["a-fear"])

    def test_zero_hits_run_no_title_lookup(self):
        # #273, instrumented: an empty result never resolves titles (a
        # plain no-hit query keeps the scope evaluator out of the way).
        with (
            mock.patch(
                "cquarry.db.CalibreDB.get_all_books",
                side_effect=AssertionError("hydration"),
            ),
            mock.patch(
                "cquarry.db.CalibreDB.get_book",
                side_effect=AssertionError("title lookup"),
            ),
        ):
            rc, out, err = self.run_cli(
                "--search-annotations", "zzznothing", "--format", "json"
            )
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out), [])

    def test_single_hit_resolves_through_the_indexed_get_book(self):
        # #273's headline acceptance: a focused read's title comes from
        # the engine's indexed get_book, and the whole-catalogue read
        # never happens (the engine's list_books filters over it, so it
        # would not have saved the hydration the issue measured).
        with mock.patch(
            "cquarry.db.CalibreDB.get_all_books",
            side_effect=AssertionError("whole-library hydration"),
        ):
            rc, out, err = self.run_cli(
                "--search-annotations", "fear", "--format", "json"
            )
        self.assertEqual(rc, 0, err)
        rows = json.loads(out)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "Dune")

    def test_broad_result_retains_the_batched_catalogue_read(self):
        # The issue's "retain the batched approach": a multi-book result
        # uses the catalogue read; the projection pretense is gone.
        with mock.patch(
            "cquarry.db.CalibreDB.list_books",
            side_effect=AssertionError("projection"),
        ):
            rc, out, err = self.run_cli(
                "--search-annotations", "fear OR speak", "--format", "json"
            )
        self.assertEqual(rc, 0, err)
        rows = json.loads(out)
        self.assertEqual(sorted(r["book_id"] for r in rows), [1, 2])
        self.assertEqual(rows[0]["title"], "Dune")


class TestHelpSurfaces188(_Parity188):
    def test_run_verb_pages_render(self):
        for verb in ("annotations", "notes"):
            rc, out, err = _run_cli(["run", "--help", verb])
            self.assertEqual(rc, 0, err)
            self.assertIn(f"run {verb}", out)

    def test_help_json_carries_the_new_verbs(self):
        rc, out, err = _run_cli(["--help", "json"])
        self.assertEqual(rc, 0, err)
        doc = json.loads(out)
        verbs = doc["run"]["verbs"]
        for verb in ("annotations", "notes"):
            self.assertIn(verb, verbs)
            self.assertTrue(verbs[verb]["takes_apply"])
            self.assertTrue(verbs[verb]["prose"])
        self.assertEqual(
            verbs["annotations"]["summary"],
            "import, remove, or reindex e-reader annotations",
        )

    def test_overview_names_the_new_read_modes(self):
        rc, out, err = _run_cli(["--help", "read"])
        self.assertEqual(rc, 0, err)
        self.assertIn("--search-annotations", out)
        self.assertIn("--notes-show", out)


if __name__ == "__main__":
    unittest.main()
