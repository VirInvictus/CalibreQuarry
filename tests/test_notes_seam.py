"""The notes.db write seam (issue #113 seam 3, cquarry >= 2.15.0): the
host door (FORBIDDEN_COLUMNS on explicit directives, the empty-op
refusal), the WriteGate notes siblings (dry_run_notes / apply_notes), and
the rails order over the engine's snapshot lifecycle.

The synthetic .calnotes/notes.db carries no FTS triggers (the compiled
calibre tokenizer ships only inside Calibre's interpreter), so dispatch
runs through the same stdlib fake the engine's own tests use: the host
seam's job is the door, the rails order, the out-of-tree snapshot
location, and the exit-code mapping, not the engine's mechanics. The
door and the metadata-batch refusal are engine-free and run on every
floor; everything that imports cquarry.writenotes is version-gated.
"""

import dataclasses
import io
import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import cquarry

from cquarry_cli.guards import CalibreProbeFailure
from cquarry_cli.plugins.gates import _PLAN_GATE, _WRITE_GATE
from cquarry_cli.writeops import notes_write_op


def _cquarry_at_least(major: int, minor: int, patch: int) -> bool:
    raw = getattr(cquarry, "__version__", None)
    if not raw:
        return False
    try:
        parts = tuple(int(p) for p in str(raw).split(".")[:3])
    except Exception:
        return False
    return parts >= (major, minor, patch)


class TestNotesDoor(unittest.TestCase):
    """The door runs on every floor: it touches only writeops."""

    def test_forbidden_set_note_refuses_by_label(self) -> None:
        for label in ("reading_status", "STATUS", "#date_read", " status "):
            with self.assertRaises(ValueError) as caught:
                _PLAN_GATE.plan_notes(
                    set_notes=[{"colname": label, "item": 1, "doc": "x"}]
                )
            self.assertIn("banned", str(caught.exception))

    def test_forbidden_repoint_refuses_by_label(self) -> None:
        with self.assertRaises(ValueError):
            _PLAN_GATE.plan_notes(
                repoints=[{"colname": "#reading_status", "from_item": 1, "to_item": 2}]
            )

    def test_empty_op_refuses_at_the_door(self) -> None:
        with self.assertRaises(ValueError):
            notes_write_op()
        with self.assertRaises(ValueError):
            _PLAN_GATE.plan_notes(gc_resources=False)

    def test_non_dict_directive_refuses_with_the_typed_message(self) -> None:
        for bad in (["not-a-dict"], [42]):
            with self.assertRaises(ValueError) as caught:
                notes_write_op(set_notes=bad)
            self.assertIn("dict", str(caught.exception))

    def test_directives_are_copied_and_the_op_frozen(self) -> None:
        directives = [{"colname": "tags", "item": 1, "doc": "d"}]
        op = notes_write_op(set_notes=directives, gc_resources=True)
        directives[0]["doc"] = "mutated-after"
        self.assertEqual(op.set_notes[0]["doc"], "d")
        self.assertIsInstance(op.set_notes, tuple)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            op.gc_resources = False

    def test_notes_op_is_not_a_metadata_action(self) -> None:
        self.assertFalse(callable(notes_write_op(normalize_colnames=True)))

    def test_metadata_batch_refuses_a_notes_op(self) -> None:
        op = notes_write_op(nfc_normalize_docs=True)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError) as caught:
                _WRITE_GATE.apply(
                    os.path.join(tmp, "metadata.db"),
                    [("notes", op)],
                    backup_dir=os.path.join(tmp, "backup"),
                )
            self.assertIn("apply_notes", str(caught.exception))


_SIDE = """
    CREATE TABLE notes (id INTEGER PRIMARY KEY AUTOINCREMENT,
        item INTEGER NOT NULL, colname TEXT NOT NULL COLLATE NOCASE,
        doc TEXT NOT NULL DEFAULT '',
        searchable_text TEXT NOT NULL DEFAULT '',
        ctime REAL DEFAULT 0, mtime REAL DEFAULT 0,
        UNIQUE(item, colname));
    CREATE TABLE resources (hash TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL);
    CREATE TABLE notes_resources_link (id INTEGER PRIMARY KEY,
        note INTEGER, resource TEXT);
    """


@unittest.skipUnless(
    _cquarry_at_least(2, 15, 0),
    "needs cquarry >= 2.15.0 (the cquarry.writenotes tier)",
)
class _NotesSidecar(unittest.TestCase):
    """A metadata.db the engine can plan against plus a trigger-free
    sidecar; the backup anchor sits OUTSIDE the library directory like a
    real --backup-dir."""

    def setUp(self):
        outer = tempfile.mkdtemp(prefix="cq-notes-seam-")
        self.addCleanup(shutil.rmtree, outer, True)
        self.outer = outer
        self.backup_dir = os.path.join(outer, "backup")
        self.lib_dir = os.path.join(outer, "lib")
        self.db_path = os.path.join(self.lib_dir, "metadata.db")
        os.makedirs(self.lib_dir)
        conn = sqlite3.connect(self.db_path)
        conn.executescript(
            """
            CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT);
            CREATE TABLE authors (id INTEGER PRIMARY KEY, name TEXT,
                sort TEXT, link TEXT DEFAULT '');
            CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE custom_columns (id INTEGER PRIMARY KEY, label TEXT,
                name TEXT, datatype TEXT, is_multiple BOOL NOT NULL DEFAULT 0,
                normalized BOOL NOT NULL DEFAULT 0, display TEXT DEFAULT '{}');
            CREATE TABLE custom_column_1 (id INTEGER PRIMARY KEY, value TEXT);
            INSERT INTO authors (id, name, sort) VALUES
                (1, 'Alpha Author', 'Author, Alpha'),
                (2, 'Beta Author', 'Author, Beta');
            INSERT INTO tags (id, name) VALUES (1, 'Probe'), (2, 'Other');
            INSERT INTO custom_columns VALUES
                (1, 'genre', 'Genre', 'text', 0, 1, '{}');
            """
        )
        conn.commit()
        conn.close()
        os.makedirs(os.path.join(self.lib_dir, ".calnotes", "resources", "ab"))
        self.notes_path = os.path.join(self.lib_dir, ".calnotes", "notes.db")
        nconn = sqlite3.connect(self.notes_path)
        nconn.executescript(_SIDE)
        # Row 4 stores a decomposed (NFD) accent for the NFC pass.
        nconn.execute(
            "INSERT INTO notes (item, colname, doc, searchable_text) VALUES "
            "(1, 'authors', '<p>alpha</p>', 'alpha'),"
            "(2, 'Authors', '<p>drift</p>', 'drift'),"
            "(3, 'tags', '<p>orphan</p>', 'orphan'),"
            "(1, 'tags', ?, 'nfd')",
            ("caf\u0065\u0301",),
        )
        nconn.executescript(
            """
            INSERT INTO resources VALUES
                ('xxh64:deadbeef', 'ref.png'),
                ('xxh64:cafebabe', 'junk.png');
            INSERT INTO notes_resources_link (note, resource) VALUES
                (1, 'xxh64:deadbeef');
            """
        )
        nconn.commit()
        nconn.close()
        referenced = os.path.join(
            self.lib_dir, ".calnotes", "resources", "de", "xxh64-deadbeef"
        )
        os.makedirs(os.path.dirname(referenced))
        with open(referenced, "wb") as handle:
            handle.write(b"ref")
        unreferenced = os.path.join(
            self.lib_dir, ".calnotes", "resources", "ca", "xxh64-cafebabe"
        )
        os.makedirs(os.path.dirname(unreferenced))
        with open(unreferenced, "wb") as handle:
            handle.write(b"junk")

    def _note_rows(self) -> list[tuple]:
        conn = sqlite3.connect(self.notes_path)
        try:
            return conn.execute(
                "SELECT item, colname, doc FROM notes ORDER BY id"
            ).fetchall()
        finally:
            conn.close()

    def _resource_rows(self) -> list[str]:
        conn = sqlite3.connect(self.notes_path)
        try:
            return [
                row[0] for row in conn.execute("SELECT hash FROM resources").fetchall()
            ]
        finally:
            conn.close()

    def _resource_file(self, resource_hash: str) -> str:
        _, _, digest = resource_hash.partition(":")
        return os.path.join(
            self.lib_dir,
            ".calnotes",
            "resources",
            digest[:2],
            resource_hash.replace(":", "-"),
        )

    def _fake_dispatcher(self):
        """A dispatcher that applies the plan's effects with stdlib
        sqlite (no triggers in the fixture) and answers runner-shaped
        result rows -- the engine's own test fake, mirrored."""

        from cquarry.writenotes import (
            GcResources,
            NotesDispatchError,
            RenameColname,
            RepointNote,
            SetNote,
        )

        def _kind(op) -> str:
            if isinstance(op, RenameColname):
                return "rename_colname"
            if isinstance(op, SetNote):
                return "set_note"
            if isinstance(op, RepointNote):
                return "repoint_note"
            if isinstance(op, GcResources):
                return "gc_resources"
            return "unknown"

        def dispatch(_writer, plan):
            rows = []
            conn = sqlite3.connect(self.notes_path)
            try:
                for index, op in enumerate(plan.ops):
                    detail = self._fake_apply_op(conn, op)
                    rows.append(
                        {"index": index, "kind": _kind(op), "status": "ok", **detail}
                    )
                conn.commit()
            except Exception as exc:
                conn.rollback()
                raise NotesDispatchError(f"fake failure at op {index}") from exc
            finally:
                conn.close()
            return rows

        return dispatch

    def _fake_apply_op(self, conn: sqlite3.Connection, op) -> dict:
        from cquarry.writenotes import GcResources, RenameColname, RepointNote, SetNote

        if isinstance(op, RenameColname):
            conn.execute(
                "UPDATE notes SET colname = ? WHERE colname = ?", (op.new, op.old)
            )
            return {}
        if isinstance(op, SetNote):
            if op.doc == "":
                conn.execute(
                    "DELETE FROM notes WHERE colname = ? AND item = ?",
                    (op.colname, op.item),
                )
                return {"deleted": True}
            conn.execute(
                "INSERT INTO notes (item, colname, doc, searchable_text) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(item, colname) DO UPDATE SET doc = excluded.doc",
                (op.item, op.colname, op.doc, "fake"),
            )
            return {}
        if isinstance(op, RepointNote):
            conn.execute(
                "UPDATE notes SET item = ? WHERE colname = ? AND item = ?",
                (op.to_item, op.colname, op.from_item),
            )
            return {"status": "renamed"}
        if isinstance(op, GcResources):
            for resource_hash in op.unreferenced:
                conn.execute("DELETE FROM resources WHERE hash = ?", (resource_hash,))
                path = self._resource_file(resource_hash)
                if os.path.isfile(path):
                    os.unlink(path)
            return {}
        raise AssertionError(f"fake dispatcher got unknown op {op!r}")

    def _sentinel_binary(self):
        """calibre-debug need not exist: the fake dispatcher replaces
        _dispatch, so a truthy sentinel satisfies the engine's fail-closed
        binary check on machines (and CI) without Calibre."""
        return mock.patch(
            "cquarry.writenotes.shutil.which", return_value="cq-sentinel-calibre-debug"
        )

    def _apply(self, op, *, quiet=False):
        stdout = io.StringIO()
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            self._sentinel_binary(),
            mock.patch(
                "cquarry.writenotes.NotesWriter._dispatch", self._fake_dispatcher()
            ),
            redirect_stdout(stdout),
        ):
            rc = _WRITE_GATE.apply_notes(
                self.db_path, op, backup_dir=self.backup_dir, quiet=quiet
            )
        return rc, stdout.getvalue()


class TestNotesPreview(_NotesSidecar):
    def test_dry_run_covers_every_op_shape(self) -> None:
        op = _PLAN_GATE.plan_notes(
            normalize_colnames=True,
            nfc_normalize_docs=True,
            set_notes=[{"colname": "tags", "item": 1, "doc": ""}],
            repoints=[
                {"colname": "tags", "from_item": 3, "to_item": 2},
            ],
            gc_resources=True,
        )
        rows = _WRITE_GATE.dry_run_notes(self.db_path, op)
        kinds = [row["kind"] for row in rows]
        self.assertEqual(
            kinds,
            [
                "rename_colname",
                # One set_note: the engine's dedupe folds the NFC rewrite
                # of (1, 'tags') into the explicit delete for that note,
                # and the NFC pass skips orphaned items.
                "set_note",
                "repoint_note",
                "gc_resources",
            ],
        )
        by_kind = {kind: row for kind, row in zip(kinds, rows, strict=True)}
        self.assertIn("Authors -> authors", by_kind["rename_colname"]["target"])
        self.assertEqual(by_kind["set_note"]["effect"], "delete-and-retire")
        self.assertIn("tags[3 -> 2]", by_kind["repoint_note"]["target"])
        self.assertIn("1 orphaned", by_kind["gc_resources"]["target"])

    def test_dry_run_of_a_clean_sidecar_is_empty(self) -> None:
        conn = sqlite3.connect(self.notes_path)
        with conn:
            # COLLATE BINARY: the column's NOCASE collation would match
            # both spellings and take the canon row with the drifted one.
            conn.execute("DELETE FROM notes WHERE colname = 'Authors' COLLATE BINARY")
            conn.execute("DELETE FROM notes WHERE doc <> 'alpha'")
        op = _PLAN_GATE.plan_notes(normalize_colnames=True, nfc_normalize_docs=True)
        self.assertEqual(_WRITE_GATE.dry_run_notes(self.db_path, op), [])


class TestNotesApplyRails(_NotesSidecar):
    def test_missing_backup_dir_raises_before_anything(self) -> None:
        op = notes_write_op(nfc_normalize_docs=True)
        probe = mock.Mock(side_effect=AssertionError("the guard must not run"))
        with (
            mock.patch("cquarry_cli.guards.calibre_running", probe),
            self.assertRaises(PermissionError),
        ):
            _WRITE_GATE.apply_notes(self.db_path, op, backup_dir=None)
        self.assertFalse(os.path.exists(self.backup_dir))
        probe.assert_not_called()

    def test_in_tree_backup_dir_is_a_usage_refusal(self) -> None:
        op = notes_write_op(nfc_normalize_docs=True)
        in_tree = os.path.join(self.lib_dir, "snapshots")
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            self._sentinel_binary(),
            redirect_stdout(io.StringIO()),
        ):
            rc = _WRITE_GATE.apply_notes(self.db_path, op, backup_dir=in_tree)
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(in_tree))

    def test_calibre_running_refuses_before_the_snapshot(self) -> None:
        op = notes_write_op(nfc_normalize_docs=True)
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=True),
            self._sentinel_binary(),
            redirect_stdout(io.StringIO()),
        ):
            rc = _WRITE_GATE.apply_notes(self.db_path, op, backup_dir=self.backup_dir)
        self.assertEqual(rc, 1)
        self.assertFalse(os.path.exists(self.backup_dir))

    def test_probe_failure_fails_closed(self) -> None:
        op = notes_write_op(nfc_normalize_docs=True)
        with (
            mock.patch(
                "cquarry_cli.guards.calibre_running",
                return_value=CalibreProbeFailure("pgrep exited 9"),
            ),
            self._sentinel_binary(),
            redirect_stdout(io.StringIO()),
        ):
            rc = _WRITE_GATE.apply_notes(self.db_path, op, backup_dir=self.backup_dir)
        self.assertEqual(rc, 1)
        self.assertFalse(os.path.exists(self.backup_dir))

    def test_plan_time_refusal_is_exit_1_with_the_cause(self) -> None:
        # plan_notes raises at plan time (not in apply): an entity item
        # no table knows refuses with the engine's cause, exit 1.
        op = notes_write_op(
            set_notes=[{"colname": "tags", "item": 999, "doc": "ghost"}]
        )
        stderr = io.StringIO()
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            self._sentinel_binary(),
            redirect_stderr(stderr),
        ):
            rc = _WRITE_GATE.apply_notes(self.db_path, op, backup_dir=self.backup_dir)
        self.assertEqual(rc, 1)
        self.assertIn("999", stderr.getvalue())
        self.assertFalse(os.path.exists(self.backup_dir))

    def test_missing_sidecar_is_exit_1_with_the_cause(self) -> None:
        shutil.rmtree(os.path.join(self.lib_dir, ".calnotes"))
        op = notes_write_op(set_notes=[{"colname": "tags", "item": 1, "doc": "x"}])
        stderr = io.StringIO()
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            self._sentinel_binary(),
            redirect_stderr(stderr),
        ):
            rc = _WRITE_GATE.apply_notes(self.db_path, op, backup_dir=self.backup_dir)
        self.assertEqual(rc, 1)
        self.assertIn("sidecar", stderr.getvalue())

    def test_missing_calibre_debug_fails_closed_before_the_snapshot(self) -> None:
        op = notes_write_op(nfc_normalize_docs=True)
        stderr = io.StringIO()
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("cquarry.writenotes.shutil.which", return_value=None),
            redirect_stderr(stderr),
        ):
            rc = _WRITE_GATE.apply_notes(self.db_path, op, backup_dir=self.backup_dir)
        self.assertEqual(rc, 1)
        self.assertFalse(os.path.exists(self.backup_dir))
        self.assertIn("calibre-debug", stderr.getvalue())


class TestNotesApplyDispatch(_NotesSidecar):
    def test_apply_writes_verifies_and_snapshots_out_of_tree(self) -> None:
        op = _PLAN_GATE.plan_notes(
            normalize_colnames=True,
            nfc_normalize_docs=True,
            set_notes=[
                {"colname": "tags", "item": 1, "doc": "written through the seam"}
            ],
            gc_resources=True,
        )
        rc, out = self._apply(op)
        self.assertEqual(rc, 0)
        rows = {(item, colname): doc for item, colname, doc in self._note_rows()}
        self.assertEqual(rows[(1, "authors")], "<p>alpha</p>")
        self.assertEqual(rows[(2, "authors")], "<p>drift</p>")  # renamed, not lost
        self.assertEqual(rows[(1, "tags")], "written through the seam")
        self.assertIn((3, "tags"), rows)  # the orphan survives untouched
        self.assertNotIn("xxh64:cafebabe", self._resource_rows())
        self.assertFalse(os.path.isfile(self._resource_file("xxh64:cafebabe")))
        snapshots = os.listdir(self.backup_dir)
        self.assertEqual(len(snapshots), 1)
        self.assertTrue(snapshots[0].startswith("notes-"))
        self.assertIn("notes op 0", out)
        self.assertIn("written and verified", out)

    def test_quiet_suppresses_the_report(self) -> None:
        op = notes_write_op(nfc_normalize_docs=True)
        rc, out = self._apply(op, quiet=True)
        self.assertEqual(rc, 0)
        self.assertEqual(out, "")

    def test_noop_plan_is_an_honest_already_state(self) -> None:
        conn = sqlite3.connect(self.notes_path)
        with conn:
            # COLLATE BINARY keeps the canon 'authors' row while the
            # NOCASE collation would take both spellings; the UPDATE
            # NFC-normalizes the remaining rows, including the NFD one.
            conn.execute("DELETE FROM notes WHERE colname = 'Authors' COLLATE BINARY")
            conn.execute("UPDATE notes SET doc = '<p>ok</p>', searchable_text = 'ok'")
        op = notes_write_op(nfc_normalize_docs=True)
        rc, out = self._apply(op)
        self.assertEqual(rc, 0)
        self.assertIn("nothing to write", out)
        self.assertFalse(os.path.exists(self.backup_dir))

    def test_dispatch_failure_restores_the_sidecar(self) -> None:
        from cquarry.writenotes import NotesDispatchError

        def failing_dispatch(_writer, plan):
            raise NotesDispatchError("runner exploded")

        op = notes_write_op(nfc_normalize_docs=True)
        before = self._note_rows()
        stderr = io.StringIO()
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            self._sentinel_binary(),
            mock.patch("cquarry.writenotes.NotesWriter._dispatch", failing_dispatch),
            redirect_stderr(stderr),
        ):
            rc = _WRITE_GATE.apply_notes(self.db_path, op, backup_dir=self.backup_dir)
        self.assertIn("runner exploded", stderr.getvalue())
        self.assertEqual(rc, 1)
        self.assertEqual(self._note_rows(), before)
        self.assertEqual(len(os.listdir(self.backup_dir)), 1)


if __name__ == "__main__":
    unittest.main()
