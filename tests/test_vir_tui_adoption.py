"""Tests for issue #100: full vir-tui >= 2.6.0 adoption and large-library
optimizations (streaming JSON export, scandir trash, bulk tree audit,
theme presets, NO_COLOR gating, and zero raw ANSI literals)."""

import contextlib
import io
import json
import os
import re
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import vir_tui
from cquarry.db import CalibreDB
from vir_tui import core as ui

from _fixtures import SCHEMA, seed_book
from cquarry_cli import helpcli, style, tui
from cquarry_cli.cli import main
from cquarry_cli.modes.export import _book_to_dict, _serialize
from cquarry_cli.modes.trash import collect_trash_entries
from cquarry_cli.modes.treeaudit import tree_audit

_ROOT = Path(__file__).resolve().parent.parent
_RAW_ANSI_RE = re.compile(r"\\033\[|\\x1b\[")
_MIGRATED_SCRIPTS = (
    "audit_conversion_overrides.py",
    "audit_drm.py",
    "reconcile_file_metadata.py",
    "screen_duplicate.py",
    "stamp_epub.py",
    "stamp_pdf.py",
    "validate_metadata.py",
)


class TestZeroRawAnsiTripwire(unittest.TestCase):
    def test_no_raw_ansi_literals_in_package(self):
        pkg_dir = _ROOT / "src" / "cquarry_cli"
        offenders: list[str] = []
        for py in sorted(pkg_dir.rglob("*.py")):
            text = py.read_text(encoding="utf-8")
            if _RAW_ANSI_RE.search(text):
                offenders.append(str(py.relative_to(_ROOT)))
        self.assertEqual(offenders, [])

    def test_no_cquarry_helpers_color_imports_in_package(self):
        pkg_dir = _ROOT / "src" / "cquarry_cli"
        offenders: list[str] = []
        for py in sorted(pkg_dir.rglob("*.py")):
            text = py.read_text(encoding="utf-8")
            if re.search(
                r"from cquarry\.helpers import[^\n]*\b(color|C_HEADER|C_TITLE|C_ERR|C_WARN|C_DIM)\b",
                text,
            ):
                offenders.append(str(py.relative_to(_ROOT)))
        self.assertEqual(offenders, [])

    def test_no_raw_ansi_literals_in_migrated_scripts(self):
        offenders: list[str] = []
        for name in _MIGRATED_SCRIPTS:
            py = _ROOT / "scripts" / name
            if _RAW_ANSI_RE.search(py.read_text(encoding="utf-8")):
                offenders.append(name)
        self.assertEqual(offenders, [])


class TestThemeAndNoColor(unittest.TestCase):
    def tearDown(self):
        vir_tui.configure_theme(preset="default")
        ui._set_cli_theme(None)

    def test_no_color_suppresses_and_empty_keeps_color(self):
        with mock.patch("sys.stdout.isatty", return_value=True):
            with mock.patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False):
                self.assertEqual(style.color("Title", style.C_TITLE), "Title")
            with mock.patch.dict(os.environ, {"NO_COLOR": ""}, clear=False):
                rendered = style.color("Title", style.C_TITLE)
                self.assertIn(ui.CYAN, rendered)
                self.assertIn(ui.RESET, rendered)

    def test_vir_tui_theme_hacker_restyling_cli_and_help(self):
        with mock.patch.dict(
            os.environ, {"VIR_TUI_THEME": "hacker", "FORCE_COLOR": "1"}, clear=False
        ):
            os.environ.pop("NO_COLOR", None)
            with mock.patch("sys.stdout.isatty", return_value=True):
                styled = style.color("Header", style.C_HEADER)
                self.assertIn(ui.GREEN_BRIGHT, styled)
            painted = helpcli.paint("cquarry --stats FILE")
            self.assertIn(f"{ui.GREEN_BRIGHT}--stats{ui.RESET}", painted)
            # JSON help stays uncolored even with hacker + FORCE_COLOR.
            code, payload = helpcli.handle_help(["--help", "json"])
            self.assertEqual(code, 0)
            self.assertNotIn("\x1b", payload)
            json.loads(payload)

    def test_cli_theme_flag_applies_and_keeps_json_clean(self):
        temp_dir = tempfile.mkdtemp(prefix="cquarry_theme_")
        self.addCleanup(shutil.rmtree, temp_dir)
        db_path = os.path.join(temp_dir, "metadata.db")
        con = sqlite3.connect(db_path)
        con.executescript(SCHEMA)
        seed_book(con, 1, "Neuromancer", authors=("William Gibson",))
        con.commit()
        con.close()

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(
                ["--theme", "hacker", "--health", "--format", "json", "--db", db_path]
            )
        self.assertEqual(code, 0)
        self.assertEqual(style.active_theme(), "hacker")
        self.assertNotIn("\x1b", out.getvalue())
        parsed = json.loads(out.getvalue())
        self.assertEqual(parsed["books"], 1)

    def test_invalid_theme_flag_exits_2(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                main(["--theme", "nonexistent", "--stats"])
        self.assertEqual(ctx.exception.code, 2)


class TestTuiAndProgressAdoption(unittest.TestCase):
    def test_tui_notify_delegates_to_vir_tui_notify(self):
        with mock.patch.object(tui, "notify") as vir_notify:
            tui._notify("hello")
        vir_notify.assert_called_once_with("hello")

    def test_progress_bar_uses_vir_tui_progress_in_tui_and_silent_when_quiet(self):
        fake_bar = mock.MagicMock()
        fake_bar.__enter__.return_value = fake_bar
        with (
            mock.patch.object(vir_tui, "tui_active", return_value=True),
            mock.patch.object(vir_tui, "progress", return_value=fake_bar) as prog,
        ):
            with style.progress_bar(5, "Scanning", quiet=False) as bar:
                bar.update(1)
        prog.assert_called_once_with(5, "Scanning")
        fake_bar.update.assert_called_once_with(1)

        with (
            mock.patch.object(vir_tui, "tui_active", return_value=True),
            mock.patch.object(vir_tui, "progress") as prog,
        ):
            with style.progress_bar(5, "Scanning", quiet=True) as bar:
                bar.update(1)
        prog.assert_not_called()


class TestLargeLibraryOptimizations(unittest.TestCase):
    def test_streaming_json_matches_json_dump_byte_for_byte(self):
        sample_books = [
            {
                "id": 1,
                "title": 'Line "One"\nLine Two — Café',
                "authors": ["A, Author", "B, Author"],
                "author_sort": "A, Author",
                "tags": ["Fic.SciFi"],
                "series": "Dune",
                "series_index": 1.0,
                "formats": ["EPUB"],
                "pages": 412,
                "rating": 10,
                "publisher": "Chilton",
                "languages": ["eng"],
                "timestamp": "2026-01-01 00:00:00",
                "has_cover": 1,
            },
            {
                "id": 2,
                "title": "Second Book",
                "authors": ["Solo"],
                "author_sort": "Solo",
                "tags": [],
                "series": None,
                "series_index": None,
                "formats": [],
                "pages": None,
                "rating": None,
                "publisher": None,
                "languages": [],
                "timestamp": None,
                "has_cover": 0,
            },
        ]
        for subset in ([], sample_books[:1], sample_books):
            buf = io.StringIO()
            ok = _serialize(subset, buf, "json", {}, None, quiet=True)
            self.assertTrue(ok)
            expected = (
                json.dumps(
                    [_book_to_dict(b, {}, None) for b in subset],
                    indent=2,
                    ensure_ascii=False,
                )
                + "\n"
            )
            self.assertEqual(buf.getvalue(), expected)

    def test_trash_scandir_collects_nested_files(self):
        temp_dir = tempfile.mkdtemp(prefix="cquarry_trash_scandir_")
        self.addCleanup(shutil.rmtree, temp_dir)
        nested = Path(temp_dir) / ".caltrash" / "b" / "42" / "data"
        nested.mkdir(parents=True)
        (Path(temp_dir) / ".caltrash" / "b" / "42" / "book.epub").write_bytes(b"x")
        (nested / "notes.txt").write_text("hi", encoding="utf-8")

        entries = collect_trash_entries(temp_dir)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["category"], "book")
        self.assertEqual(entries[0]["book_id"], 42)
        self.assertEqual(entries[0]["files"], ["book.epub", "notes.txt"])

    def test_tree_audit_uses_bulk_format_path_index_without_n_plus_1(self):
        temp_dir = tempfile.mkdtemp(prefix="cquarry_tree_bulk_")
        self.addCleanup(shutil.rmtree, temp_dir)
        db_path = os.path.join(temp_dir, "metadata.db")
        con = sqlite3.connect(db_path)
        con.executescript(SCHEMA)
        seed_book(
            con, 1, "Dune", authors=("Frank Herbert",), formats=[("EPUB", "Dune", 1024)]
        )
        seed_book(
            con,
            2,
            "Hyperion",
            authors=("Dan Simmons",),
            formats=[("EPUB", "Hyperion", 2048)],
        )
        con.commit()
        con.close()

        with CalibreDB(db_path) as db:
            with mock.patch.object(
                db, "get_formats", side_effect=AssertionError("N+1 get_formats called")
            ):
                rows = tree_audit(db, quiet=True)
        self.assertTrue(any(r["issues"] == "missing_book_dir" for r in rows))


if __name__ == "__main__":
    unittest.main()
