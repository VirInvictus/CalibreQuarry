"""Regression pins for the v3.101.0 architectural refactoring (issue #103):

1. Consolidated write-rail guards (single pgrep implementation, preflight order).
2. Per-verb ``run`` subparsers rejecting cross-verb flags + extracted modules.
3. ``run_phase3`` curation routed through ``writeops.run_write_batch``.
4. ``modes/common.py`` helpers + central per-mode ``--format``/``--output`` exit 2.
5. Declarative TUI menu dispatch exposing Identifierless, Rename Entity, sort setters.
6. Plugin host ``api_version = 4`` ergonomics (context manager, cache_dir,
   library_key, open_output, progress/page, full PlanGate factories + trash remove).
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _fixtures import SCHEMA, seed_book
from cquarry.db import CalibreDB

from cquarry_cli import (
    db_files,
    db_fts,
    db_lifecycle,
    guards,
    headless,
    helpcli,
    opf_apply,
    run,
    tui,
    writeops,
)
from cquarry_cli.cli import build_parser, main
from cquarry_cli.modes.common import emit_json, load_custom_maps, load_plugin_map
from cquarry_cli.output import OutputRefusedError
from cquarry_cli.plugins.gates import PluginContext, _WRITE_GATE
from cquarry_cli.plugins.manifest import _HOST_API_VERSION
from cquarry_cli.plugins.scratch import build_scratch


def _make_library(root: Path) -> Path:
    lib_dir = root / "lib"
    lib_dir.mkdir(parents=True, exist_ok=True)
    db_path = lib_dir / "metadata.db"
    con = sqlite3.connect(db_path)
    con.executescript(SCHEMA)
    seed_book(
        con,
        1,
        "Dune",
        authors=["Frank Herbert"],
        tags=["Fic.SciFi"],
        formats=[("EPUB", "Dune - Frank Herbert", 2048)],
        identifiers={"isbn": "9780441172719"},
    )
    seed_book(con, 2, "Nameless Draft", authors=["Ada Lovelace"], tags=[])
    con.commit()
    con.close()
    return db_path


class TestConsolidatedGuards(unittest.TestCase):
    def test_single_pgrep_implementation_in_src(self):
        src_root = Path(__file__).resolve().parent.parent / "src" / "cquarry_cli"
        hits = [
            p.relative_to(src_root).as_posix()
            for p in sorted(src_root.rglob("*.py"))
            if re.search(r'["\']\^calibre["\']', p.read_text(encoding="utf-8"))
        ]
        self.assertEqual(hits, ["guards.py"])

    def test_preflight_checks_missing_backup_before_calibre_probe(self):
        probe_calls = []

        def _probe() -> bool:
            probe_calls.append(True)
            return True

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc, backup = guards.preflight_write_rails(
                "/tmp/lib/metadata.db",
                backup_dir=None,
                require_backup=True,
                calibre_probe=_probe,
            )
        self.assertEqual(rc, 2)
        self.assertIsNone(backup)
        self.assertEqual(probe_calls, [])

    def test_run_shares_forbidden_columns_tuple(self):
        self.assertIs(run._BANNED_ANSWER_FIELDS, writeops.FORBIDDEN_COLUMNS)


class TestRunSubparserDecomposition(unittest.TestCase):
    def test_invalid_cross_verb_flags_rejected_with_exit_2(self):
        parser = build_parser()
        for argv in (
            ["run", "trash", "--to", "EPUB"],
            ["run", "phase1", "--apply"],
            ["run", "sign", "--empty"],
            ["run", "clone", "--keeper", "1"],
        ):
            with self.subTest(argv=argv):
                err = io.StringIO()
                with (
                    contextlib.redirect_stderr(err),
                    self.assertRaises(SystemExit) as cm,
                ):
                    parser.parse_args(argv)
                self.assertEqual(cm.exception.code, 2)

    def test_per_verb_help_avoids_flag_collisions(self):
        news_page = helpcli.verb_page("news")
        cover_page = helpcli.verb_page("cover-source")
        self.assertIn("default 1200", news_page)
        self.assertNotIn("default 60", news_page)
        self.assertIn("default 60", cover_page)
        self.assertNotIn("default 1200", cover_page)

        export_page = helpcli.verb_page("export")
        epub_page = helpcli.verb_page("catalog-epub")
        self.assertIn("--dest DIR", export_page)
        self.assertIn("--dest FILE", epub_page)

    def test_extracted_modules_export_expected_handlers(self):
        self.assertTrue(callable(headless.dispatch_headless))
        self.assertTrue(callable(headless.run_customize))
        self.assertTrue(callable(headless.run_debug_tools))
        self.assertTrue(callable(headless.run_device))
        self.assertTrue(callable(db_files.run_trash))
        self.assertTrue(callable(db_lifecycle.run_clone))
        self.assertTrue(callable(db_lifecycle.run_restore_database))
        self.assertTrue(callable(db_lifecycle.run_backup_metadata))
        self.assertTrue(callable(db_fts.run_fts_index))
        self.assertTrue(callable(opf_apply.apply_opf_metadata))


class TestPhase3ThroughWriteops(unittest.TestCase):
    def test_phase3_curation_routes_through_run_write_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = _make_library(root)
            man_path = root / "manifest.json"
            from cquarry_cli import manifest

            man = manifest.new_manifest(str(root / "dl"))
            entry = manifest.new_file_entry(str(root / "dl" / "book.epub"))
            entry["verdict"] = "approved_for_import"
            entry["stamps"] = {"title": "Nameless Draft", "authors": ["Ada Lovelace"]}
            entry["provenance"] = "local"
            entry["import"]["imported_id"] = 2
            man["files"].append(entry)
            man["approved_for_import"] = [entry["path"]]
            from _fixtures import seed_acquisition_receipt

            seed_acquisition_receipt(db_path, man_path, man)

            answers_path = root / "answers.json"
            answers_path.write_text(
                json.dumps(
                    {
                        "2": {
                            "tags": ["Fic.Classic"],
                            "comments_html": "<p>Curated</p>",
                            "fixes": {"title": "Named Edition"},
                        }
                    }
                ),
                encoding="utf-8",
            )

            with (
                mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
                mock.patch(
                    "cquarry_cli.run.shutil.which", return_value="/usr/bin/bindery"
                ),
                mock.patch(
                    "cquarry_cli.run._run",
                    return_value=mock.Mock(returncode=0, stdout="", stderr=""),
                ),
                mock.patch(
                    "cquarry_cli.run.capture",
                    return_value=mock.Mock(returncode=0, stderr="", stdout=""),
                ),
                mock.patch(
                    "cquarry_cli.writeops.run_write_batch",
                    wraps=writeops.run_write_batch,
                ) as batch_spy,
            ):
                rc = run.run_phase3(
                    str(man_path),
                    str(db_path),
                    answer_file=str(answers_path),
                    backup_dir=str(root / "backups"),
                    quiet=True,
                )
            self.assertEqual(rc, 0)
            batch_spy.assert_called_once()
            with CalibreDB(str(db_path)) as db:
                book = db.get_book(2)
                self.assertEqual(book["title"], "Named Edition")
                self.assertEqual(book["tags"], ["Fic.Classic"])


class TestModeCommonAndIoValidation(unittest.TestCase):
    def test_emit_json_routes_status_to_stderr_for_stdout_and_stdout_for_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = _make_library(root)
            out_buf, err_buf = io.StringIO(), io.StringIO()
            with (
                contextlib.redirect_stdout(out_buf),
                contextlib.redirect_stderr(err_buf),
            ):
                emit_json(
                    {"ok": True},
                    None,
                    str(db_path),
                    status="Wrote to {dest}",
                )
            self.assertEqual(json.loads(out_buf.getvalue()), {"ok": True})
            self.assertIn("Wrote to stdout", err_buf.getvalue())

            target = root / "report.json"
            out_buf, err_buf = io.StringIO(), io.StringIO()
            with (
                contextlib.redirect_stdout(out_buf),
                contextlib.redirect_stderr(err_buf),
            ):
                emit_json(
                    {"ok": True},
                    str(target),
                    str(db_path),
                    status="Wrote to {dest}",
                )
            self.assertEqual(
                json.loads(target.read_text(encoding="utf-8")), {"ok": True}
            )
            self.assertIn(str(target), out_buf.getvalue())
            self.assertEqual(err_buf.getvalue(), "")

    def test_load_custom_and_plugin_map_helpers(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = _make_library(Path(tmp))
            with CalibreDB(str(db_path)) as db:
                self.assertEqual(load_custom_maps(db, []), {})
                self.assertEqual(load_plugin_map(db, None), {})
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    self.assertIsNone(load_custom_maps(db, ["#no_such_col"]))
                self.assertIn("ERROR:", err.getvalue())

    def test_unsupported_format_and_output_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = _make_library(root)
            out_file = str(root / "out.json")
            for extra in (
                ["--stats", "--format", "csv"],
                ["--stats", "--output", out_file],
                ["--series", "--format", "csv"],
                ["--wings", "--output", out_file],
                ["--tags", "--format", "md"],
                ["--entities", "authors", "--format", "csv"],
                ["--columns", "--output", out_file],
                ["--info", "--format", "md"],
                ["--trash", "--output", out_file],
                ["--identifierless", "--format", "csv"],
                ["--format-stats", "--output", out_file],
                ["--fts-status", "--format", "csv"],
                ["--health", "--output", out_file],
                ["--facets", "--format", "md"],
                ["--categories", "--format", "text"],
            ):
                with self.subTest(extra=extra):
                    out_buf, err_buf = io.StringIO(), io.StringIO()
                    with (
                        contextlib.redirect_stdout(out_buf),
                        contextlib.redirect_stderr(err_buf),
                    ):
                        rc = main([*extra, "--db", str(db_path)])
                    self.assertEqual(rc, 2, f"{extra}: {err_buf.getvalue()}")
                    self.assertIn("ERROR:", err_buf.getvalue())


class TestDeclarativeTuiDispatch(unittest.TestCase):
    def test_missing_modes_are_exposed_in_declarative_specs(self):
        sections = dict(tui._menu_sections())
        self.assertIn("Identifierless Books", sections["Display"])
        self.assertIn("Rename Entity", sections["Write (Calibre closed)"])
        edit_labels = [label for label, _ in tui._EDIT_BOOK_SPECS]
        self.assertIn("Set Author Sort", edit_labels)
        self.assertIn("Set Title Sort", edit_labels)

    def test_dispatch_table_covers_every_non_settings_entry(self):
        dispatch = tui._main_dispatch_table()
        for sec_i, (title, items) in enumerate(tui._menu_sections()):
            for item_i, label in enumerate(items):
                if title == "Settings":
                    self.assertNotIn((sec_i, item_i), dispatch)
                else:
                    self.assertIn((sec_i, item_i), dispatch, label)
                    self.assertTrue(callable(dispatch[(sec_i, item_i)]))


class TestPluginApiV4Ergonomics(unittest.TestCase):
    def test_host_api_version_is_4(self):
        self.assertEqual(_HOST_API_VERSION, 4)

    def test_context_manager_closes_db_and_exposes_helpers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "plugin-home"
            scratch = build_scratch(root / "lib")
            with mock.patch.dict(os.environ, {"CQUARRY_PLUGIN_HOME": str(home)}):
                with PluginContext(
                    plugin_name="demo",
                    capabilities=("read", "write"),
                    db_path=str(scratch),
                    dry_run=True,
                ) as ctx:
                    self.assertGreaterEqual(len(ctx.db.get_all_books()), 1)
                    self.assertIsNotNone(ctx._db)

                    cdir = ctx.cache_dir()
                    self.assertTrue(cdir.is_dir())
                    self.assertIn("plugin-cache", cdir.parts)

                    key = ctx.library_key()
                    self.assertTrue(key)

                    # open_output refuses metadata.db
                    with self.assertRaises(OutputRefusedError):
                        with ctx.open_output(scratch):
                            pass

                    out_target = root / "out.txt"
                    with ctx.open_output(out_target) as (fh, resolved):
                        fh.write("hello\n")
                        self.assertEqual(resolved, str(out_target))
                    self.assertEqual(out_target.read_text(encoding="utf-8"), "hello\n")

                    # progress & page work cleanly non-interactively
                    with ctx.progress(2, "Scanning", quiet=True) as bar:
                        bar.update(2)
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf):
                        ctx.page("Demo", "line1\nline2")
                    self.assertIn("line1", buf.getvalue())
                # Context manager closed the CalibreDB handle.
                self.assertIsNone(ctx._db)

    def test_plan_gate_v4_factories_and_trash_remove(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scratch = build_scratch(root / "lib")
            bak = root / "bak"
            ctx = PluginContext(
                plugin_name="demo",
                capabilities=("read", "write"),
                db_path=str(scratch),
                dry_run=False,
                backup_dir=str(bak),
            )
            # Forbidden columns refused even via PlanGate.
            with self.assertRaises(ValueError):
                ctx.plan.plan_set_column(1, "#reading_status", "read")
            # Permanent file deletion refused at the plugin gate.
            with self.assertRaises(ValueError):
                ctx.plan.plan_remove_book(2, delete_files="permanent")

            actions = [
                ctx.plan.plan_set_title(1, "Renamed Book"),
                ctx.plan.plan_set_series(1, "Chronicles", 2.0),
                ctx.plan.plan_set_cover(1, True),
                ctx.plan.plan_remove_book(2, delete_files="trash"),
            ]
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                rc = _WRITE_GATE.apply(
                    str(scratch), actions, backup_dir=str(bak), quiet=True
                )
            self.assertEqual(rc, 0)
            with CalibreDB(str(scratch)) as db:
                book1 = db.get_book(1)
                self.assertEqual(book1["title"], "Renamed Book")
                self.assertEqual(book1["series"], "Chronicles")
                self.assertTrue(book1["has_cover"])
                self.assertIsNone(db.get_book(2))


if __name__ == "__main__":
    unittest.main()
