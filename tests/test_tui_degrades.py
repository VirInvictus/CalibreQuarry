"""The TUI must survive a malformed database (the 2026-09-08 sweep's P0:
CalibreDB was constructed outside every exception boundary, so a corrupt
or foreign sqlite file at the chosen path ended the session in a raw
traceback, including via Change Database). These tests drive the real
degrade wiring with the interactive layer patched out: a garbage file,
a valid sqlite file that is not a Calibre library, and a healthy fixture
all get handled without a traceback.
"""

import contextlib
import io
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock

from cquarry.db import CalibreDB

from cquarry_cli import picker, tui
from cquarry_cli.cli import main

from _fixtures import SCHEMA, seed_book

_GARBAGE = b"this is definitely not a sqlite database\n" * 8


def _build_minimal_library(db_path: str) -> None:
    # Just enough Calibre for the open probe (SELECT 1 FROM books).
    con = sqlite3.connect(db_path)
    con.execute("CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT)")
    con.execute("INSERT INTO books (title) VALUES ('Dune')")
    con.commit()
    con.close()


class TestDbOpens(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="cquarry_tui_")

    def tearDown(self):
        shutil.rmtree(self.temp_dir)

    def test_garbage_file_does_not_open(self):
        path = os.path.join(self.temp_dir, "metadata.db")
        with open(path, "wb") as f:
            f.write(_GARBAGE)
        self.assertFalse(tui._db_opens(path))

    def test_foreign_sqlite_does_not_open(self):
        # A valid sqlite file that is not a Calibre library fails the same
        # probe (no books table) and must degrade the same way.
        path = os.path.join(self.temp_dir, "other.db")
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE t (x)")
        con.commit()
        con.close()
        self.assertFalse(tui._db_opens(path))

    def test_minimal_calibre_fixture_opens(self):
        path = os.path.join(self.temp_dir, "metadata.db")
        _build_minimal_library(path)
        self.assertTrue(tui._db_opens(path))


class TestMenuDegrade(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="cquarry_tui_")
        self.good = os.path.join(self.temp_dir, "library", "metadata.db")
        os.makedirs(os.path.dirname(self.good))
        _build_minimal_library(self.good)
        self.bad = os.path.join(self.temp_dir, "junk", "metadata.db")
        os.makedirs(os.path.dirname(self.bad))
        with open(self.bad, "wb") as f:
            f.write(_GARBAGE)

    def tearDown(self):
        shutil.rmtree(self.temp_dir)

    def test_saved_config_wins_over_cwd_strays(self):
        # The sweep's P1: the TUI consulted a CWD-relative metadata.db
        # before the saved config and silently rebound it. The saved path
        # now wins and nothing is rewritten.
        with (
            mock.patch.object(tui, "get_db_path", return_value=self.good),
            mock.patch.object(tui, "set_db_path") as set_path,
            mock.patch.object(tui, "_resolve_db_input") as resolve_input,
        ):
            self.assertEqual(tui._resolve_db_for_tui(), self.good)
        set_path.assert_not_called()  # no silent rebind
        resolve_input.assert_not_called()  # no first-run prompt

    def test_malformed_start_db_degrades_to_a_notice_and_reprompt(self):
        # The sweep's P0 scenario: the resolved path is garbage. The menu
        # says so in prose and re-prompts; quitting there exits cleanly.
        with (
            mock.patch.object(tui, "_resolve_db_for_tui", side_effect=[self.bad, None]),
            mock.patch.object(tui, "get_db_path", return_value=None),
            mock.patch.object(tui, "_notify") as notify,
        ):
            rc = tui._menu_session()
        self.assertEqual(rc, 1)
        (message,), _ = notify.call_args
        self.assertIn("not a readable Calibre database", message)

    def test_change_database_refuses_a_malformed_file_and_keeps_the_old(self):
        with (
            mock.patch.object(tui, "_resolve_db_for_tui", side_effect=[self.good]),
            mock.patch.object(tui, "get_db_path", return_value=None),
            mock.patch.object(tui, "_db_opens", side_effect=[True, False, True]),
            mock.patch.object(
                tui, "_select_main", side_effect=[tui._SEL_CHANGE_DB, tui._SEL_QUIT]
            ),
            mock.patch.object(tui, "prompt_path", return_value=self.bad),
            mock.patch.object(tui, "reset_terminal"),
            mock.patch.object(tui, "_notify") as notify,
            mock.patch.object(tui, "set_db_path") as set_path,
        ):
            rc = tui._menu_session()
        self.assertEqual(rc, 0)
        set_path.assert_not_called()  # the old database stays configured
        messages = " | ".join(str(c.args[0]) for c in notify.call_args_list)
        self.assertIn("database unchanged", messages)


class TestSavedDbMustOpen(unittest.TestCase):
    """#92: a saved path that EXISTS but does not OPEN used to bounce
    forever: the resolver returned it again on every recovery pass."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="cquarry_tui92_")
        self.addCleanup(shutil.rmtree, self.temp_dir)
        self.good = os.path.join(self.temp_dir, "library", "metadata.db")
        os.makedirs(os.path.dirname(self.good))
        _build_minimal_library(self.good)
        self.bad = os.path.join(self.temp_dir, "junk", "metadata.db")
        os.makedirs(os.path.dirname(self.bad))
        with open(self.bad, "wb") as f:
            f.write(_GARBAGE)

    def _exists_gate(self):
        # The resolver's default-library fallback probes real home
        # paths; the gate pins existence to the fixture files only.
        known = {self.good, self.bad}

        def fake_exists(path):
            return path in known

        return mock.patch.object(tui.os.path, "exists", side_effect=fake_exists)

    def test_saved_corrupt_db_prompts_instead_of_looping(self):
        with (
            mock.patch.object(tui, "get_db_path", return_value=self.bad),
            mock.patch.object(tui, "set_db_path") as set_path,
            self._exists_gate(),
            mock.patch.object(tui, "_resolve_db_input", return_value=self.good),
            mock.patch.object(tui, "prompt_path", return_value=self.good),
            mock.patch.object(tui, "_notify") as notify,
        ):
            self.assertEqual(tui._resolve_db_for_tui(), self.good)
        set_path.assert_called_once_with(self.good)
        # The recovery loop can never re-enter: one resolver call, one
        # prompt, and the corrupt saved path was never returned again.
        self.assertEqual(notify.call_args_list, [])

    def test_prompt_rejects_a_corrupt_selection_and_keeps_asking(self):
        # A corrupt selection at the prompt re-prompts and never
        # rebinds the saved config.
        with (
            mock.patch.object(tui, "get_db_path", return_value=None),
            mock.patch.object(tui, "set_db_path") as set_path,
            self._exists_gate(),
            mock.patch.object(
                tui, "_resolve_db_input", side_effect=[self.bad, self.good]
            ),
            mock.patch.object(tui, "prompt_path", return_value="x"),
            mock.patch.object(tui, "_notify") as notify,
        ):
            self.assertEqual(tui._resolve_db_for_tui(), self.good)
        set_path.assert_called_once_with(self.good)
        messages = " ".join(str(c.args[0]) for c in notify.call_args_list)
        self.assertIn("not a readable Calibre database", messages)

    def test_corrupt_start_db_then_quit_exits_one(self):
        with (
            mock.patch.object(tui, "get_db_path", return_value=self.bad),
            self._exists_gate(),
            mock.patch.object(tui, "prompt_path", side_effect=tui.CancelledError),
        ):
            self.assertEqual(tui._menu_session(), 1)


class TestMenuSections(unittest.TestCase):
    """The menu structure: the Phase 19 read surfaces have entries, and
    the Settings coordinates the s/q aliases pin are unchanged."""

    def test_new_read_surfaces_are_on_the_menu(self):
        sections = tui._menu_sections()
        first = dict(sections)[""]
        analytics = dict(sections)["Analytics"]
        self.assertIn("Content Search (FTS)", first)
        self.assertIn("Saved Search Catalogs", first)
        self.assertIn("Library Health", first)
        self.assertIn("Reading Analytics", analytics)
        self.assertIn("FTS Index Status", analytics)

    def test_settings_coordinates_are_stable(self):
        # s/q are letter aliases onto (5, 0)/(5, 1): inserting a section
        # or reordering Settings breaks them silently.
        sections = tui._menu_sections()
        self.assertEqual(sections[-1][0], "Settings")
        self.assertEqual(sections[-1][1], ["Change Database", "Quit"])
        self.assertEqual(tui._SEL_CHANGE_DB, (5, 0))
        self.assertEqual(tui._SEL_QUIT, (5, 1))


class TestRestrictedPrompt(unittest.TestCase):
    """The shared scope prompt behind the new entries: blank keeps the
    whole library, an expression wraps the session db in the CLI's
    RestrictedView, a parse failure notifies and stays unrestricted."""

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db", prefix="cquarry_tuir_")
        os.close(fd)
        con = sqlite3.connect(self.db_path)
        con.executescript(SCHEMA)
        con.execute(
            "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
            "has_cover,last_modified,series_index,path,uuid) VALUES "
            "(1,'Dune','Dune','H','2024-01-01','2020-01-01',0,'2024-01-01',"
            "1.0,'p1','u1'), (2,'Emma','Emma','A','2024-01-01','2020-01-01',0,"
            "'2024-01-01',1.0,'p2','u2')"
        )
        con.commit()
        con.close()
        self.db = CalibreDB(self.db_path)

    def tearDown(self):
        self.db.close()
        os.unlink(self.db_path)

    def test_blank_keeps_the_whole_library(self):
        with mock.patch.object(tui, "ask", return_value=""):
            self.assertIs(tui._restricted(self.db), self.db)

    def test_an_expression_scopes_the_view(self):
        with mock.patch.object(tui, "ask", return_value="id:1"):
            view = tui._restricted(self.db)
        self.assertIsNot(view, self.db)
        self.assertEqual(view.restrict_ids, frozenset({1}))
        self.assertIs(view.origin, self.db)

    def test_a_parse_failure_notifies_through_the_blocking_notice(self):
        # The note used to be a bare print, which the caller's following
        # reset_terminal() erased before it could be read: a typo'd scope
        # ran the mode UNRESTRICTED silently. _notify blocks on Enter, so
        # the notice survives the reset.
        with (
            mock.patch.object(tui, "ask", return_value="((nope"),
            mock.patch.object(tui, "_notify") as notify_mock,
        ):
            view = tui._restricted(self.db)
        self.assertIs(view, self.db)
        self.assertTrue(notify_mock.called)


class TestMenuEdges(unittest.TestCase):
    def test_remove_stops_after_a_failed_dry_run(self):
        with (
            mock.patch.object(tui, "prompt_int", return_value=7),
            mock.patch.object(tui, "reset_terminal"),
            mock.patch.object(
                tui, "run_with_capture", side_effect=lambda title, fn: fn()
            ),
            mock.patch.object(tui.writeops, "op_remove_book", return_value=1) as remove,
            mock.patch.object(tui, "confirm") as confirm,
        ):
            tui._remove_book_session("fixture.db")
        remove.assert_called_once_with("fixture.db", 7, confirm=False)
        confirm.assert_not_called()

    def test_capture_reports_an_output_refusal_without_a_traceback(self):
        def blocked():
            raise tui.OutputRefusedError("refused fixture output")

        out = io.StringIO()
        with (
            mock.patch("sys.stderr", out),
            mock.patch.object(
                tui, "run_with_capture", side_effect=lambda title, fn: fn()
            ),
        ):
            tui._capture_report("Example", blocked)
        self.assertEqual(out.getvalue(), "ERROR: refused fixture output\n")

    def test_catalog_menu_omits_unconditional_output_footer(self):
        with (
            mock.patch.object(tui, "ask", return_value=""),
            mock.patch.object(tui, "ask_yn", return_value=False),
            mock.patch.object(tui, "reset_terminal"),
            mock.patch.object(tui, "run_with_capture") as capture,
        ):
            tui._action_catalog(mock.Mock(), "fixture.db")
        self.assertNotIn("footer", capture.call_args.kwargs)

    def test_recent_rejects_nonpositive_counts(self):
        for count in (0, -1):
            with (
                self.subTest(count=count),
                mock.patch.object(tui, "prompt_int", return_value=count),
                mock.patch.object(tui, "_notify") as notify,
                mock.patch.object(tui, "reset_terminal"),
                mock.patch.object(tui, "run_with_capture") as capture,
            ):
                tui._action_recent(mock.Mock(), "unused")
                notify.assert_called_once()
                capture.assert_not_called()

    def test_invalid_book_id_never_opens_edit_menu(self):
        db = mock.Mock()
        db.get_book.return_value = None
        for bid in (0, -1, 400):
            with (
                self.subTest(bid=bid),
                mock.patch.object(tui, "session_screen", return_value=None),
                mock.patch.object(tui, "prompt_int", return_value=bid),
                mock.patch.object(tui, "_notify") as notify,
                mock.patch.object(tui, "tui_select") as select,
            ):
                tui._edit_book_session("fixture.db", db)
                notify.assert_called_once_with(f"No book with ID {bid}.")
                select.assert_not_called()

    def test_blank_custom_column_does_not_write(self):
        with (
            mock.patch.object(tui, "ask", side_effect=["audience", ""]),
            mock.patch.object(tui, "run_with_capture") as capture,
        ):
            tui._edit_set_custom_column("fixture.db", 1)
        capture.assert_not_called()

    def test_new_browse_menu_actions_display_fixture_data(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        db_path = tmp / "metadata.db"
        with contextlib.closing(sqlite3.connect(db_path)) as db, db:
            db.executescript(SCHEMA)
            seed_book(
                db, 1, "Fixture Book", tags=["FixtureTag"], path="Author/Fixture (1)"
            )
        data = tmp / "Author/Fixture (1)/data"
        data.mkdir(parents=True)
        (data / "attachment.txt").write_bytes(b"fixture")

        cases = (
            (tui._action_facets, "FixtureTag"),
            (tui._action_categories, "FixtureTag"),
            (tui._action_data_files, "attachment.txt"),
        )
        with (
            CalibreDB(db_path) as db,
            mock.patch.object(tui, "_restricted", side_effect=lambda db: db),
            mock.patch.object(tui, "ask", return_value=""),
            mock.patch.object(tui, "_pick_one_book", return_value=1),
            mock.patch.object(tui, "reset_terminal"),
            mock.patch.object(
                tui, "run_with_capture", side_effect=lambda title, fn: fn()
            ),
        ):
            for action, expected in cases:
                with (
                    self.subTest(action=action.__name__),
                    contextlib.redirect_stdout(io.StringIO()) as out,
                ):
                    action(db, str(db_path))
                self.assertIn(expected, out.getvalue())

    def test_cover_image_actions_use_the_guarded_cli(self):
        from test_coversource import _solid_png

        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        lib = tmp / "lib"
        folder = lib / "Author/Fixture (1)"
        folder.mkdir(parents=True)
        db_path = lib / "metadata.db"
        with contextlib.closing(sqlite3.connect(db_path)) as db, db:
            db.executescript(SCHEMA)
            seed_book(db, 1, "Fixture Book", path="Author/Fixture (1)")
        replacement = tmp / "replacement.png"
        replacement.write_bytes(_solid_png())
        backups = tmp / "backups"
        with (
            mock.patch.object(tui, "confirm", return_value=True),
            mock.patch.object(
                tui,
                "prompt_path",
                side_effect=[str(replacement), str(backups), str(backups)],
            ),
            mock.patch.object(
                tui, "run_with_capture", side_effect=lambda title, fn: fn()
            ),
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            tui._edit_replace_cover_image(str(db_path), 1)
            cover = folder / "cover.jpg"
            self.assertEqual(cover.read_bytes(), replacement.read_bytes())
            tui._edit_remove_cover_image(str(db_path), 1)
            self.assertFalse(cover.exists())
        self.assertEqual(len(list(backups.glob("metadata-*.db"))), 2)

    def test_pager_output_uses_shared_read_modes_without_a_destination(self):
        cases = (
            (tui._action_catalog, "write_catalog", ["", "", "", ""], (None,), {}),
            (
                tui._action_search,
                "run_search_export",
                ["dune", "", "", ""],
                ("dune", None),
                {},
            ),
            (
                tui._action_fts_search,
                "run_fts_search",
                ["spice", ""],
                ("spice", None),
                {},
            ),
            (
                tui._action_annotations,
                "run_annotations_export",
                [""],
                (None, None),
                {"fmt": "text"},
            ),
        )
        for action, renderer, prompts, tail, expected_kwargs in cases:
            with (
                self.subTest(action=action.__name__),
                mock.patch.object(tui, "ask", side_effect=prompts),
                mock.patch.object(tui, "ask_yn", return_value=False),
                mock.patch.object(tui, "prompt_int", return_value=0),
                mock.patch.object(tui, "reset_terminal"),
                mock.patch.object(tui, "_restricted", side_effect=lambda db: db),
                mock.patch.object(
                    tui, "run_with_capture", side_effect=lambda title, fn: fn()
                ),
                mock.patch.object(tui, renderer) as render,
            ):
                db = mock.Mock()
                action(db, "fixture.db")
                self.assertEqual(render.call_args.args, (db, *tail))
                for key, value in expected_kwargs.items():
                    self.assertEqual(render.call_args.kwargs[key], value)

    def test_cancelled_edit_returns_to_the_edit_book_menu(self):
        cancelled = mock.Mock(side_effect=tui.CancelledError)
        with (
            mock.patch.object(tui, "_EDIT_BOOK_SPECS", [("Edit", cancelled)]),
            mock.patch.object(tui, "prompt_int", return_value=7),
            mock.patch.object(tui, "tui_select", side_effect=[(0, 0), None]) as select,
            mock.patch.object(tui, "reset_terminal"),
        ):
            tui._edit_book_session("fixture.db", mock.Mock())
        self.assertEqual(select.call_count, 2)
        cancelled.assert_called_once_with("fixture.db", 7)


class TestCliPicker(unittest.TestCase):
    def test_missing_terminal_is_a_usage_error_before_opening_db(self):
        with (
            mock.patch.object(
                picker.os, "open", side_effect=OSError("no controlling tty")
            ),
            mock.patch.object(picker, "CalibreDB") as open_library,
            contextlib.redirect_stdout(io.StringIO()) as out,
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(main(["--pick", "--db", "missing.db"]), 2)
        open_library.assert_not_called()
        self.assertEqual(out.getvalue(), "")
        self.assertIn("needs an interactive terminal", err.getvalue())

    def test_ids_and_preferred_existing_paths_are_one_per_line(self):
        temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        db_path = temp / "metadata.db"
        for name in ("Folder One", "Folder Two"):
            (temp / name).mkdir()
        epub = temp / "Folder Two" / "File with spaces.epub"
        epub.write_bytes(b"epub")
        (epub.parent / "A format.pdf").write_bytes(b"pdf")
        with contextlib.closing(sqlite3.connect(db_path)) as db, db:
            db.executescript(SCHEMA)
            seed_book(db, 1, "First book", path="Folder One")
            seed_book(db, 2, "Second book", path="Folder Two")
            db.executemany(
                "INSERT INTO data (book, format, name, uncompressed_size) VALUES (?, ?, ?, 4)",
                [(2, "PDF", "A format"), (2, "EPUB", "File with spaces")],
            )

        def pick_visible(screen, db, *, multiple):
            self.assertTrue(multiple)
            books = db.list_books()
            self.assertEqual([book["id"] for book in books], [2])
            return books

        with (
            mock.patch.object(picker.os, "open", return_value=99),
            mock.patch.object(picker.os, "close"),
            mock.patch("curses.setupterm"),
            mock.patch.object(
                picker, "_terminal_stdio", return_value=contextlib.nullcontext()
            ),
            mock.patch.object(
                picker,
                "interactive_session",
                side_effect=lambda: contextlib.nullcontext(object()),
            ),
            mock.patch.object(picker, "pick_books", side_effect=pick_visible),
        ):
            args = ["--db", str(db_path), "--pick", "--restrict", "id:2"]
            for field, expected in (("id", "2"), ("path", str(epub))):
                with (
                    self.subTest(field=field),
                    contextlib.redirect_stdout(io.StringIO()) as out,
                ):
                    self.assertEqual(main([*args, "--pick-field", field]), 0)
                self.assertEqual(out.getvalue(), expected + "\n")


if __name__ == "__main__":
    unittest.main()
