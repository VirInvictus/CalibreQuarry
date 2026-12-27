"""Pins for the 5.0.2 sweep: blank arguments refuse at the door, machine
output stays one valid document, and skipped checks never read as clean
(#345, #348, #349, #350, #351, #353, #359)."""

import argparse
import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from _fixtures import build_library

from cquarry.db import CalibreDB

from cquarry_cli import helpcli, tui, writeops
from cquarry_cli.cli import build_parser, main
from cquarry_cli.modes.audit import collect_issues


class SweepCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.library = self.root / "library"
        self.library.mkdir()
        self.db_path = build_library(
            str(self.library / "metadata.db"),
            [
                {
                    "book_id": 1,
                    "title": "Alpha",
                    "authors": [("Ada Author", "Author, Ada")],
                    "tags": ["Keep"],
                }
            ],
        )
        self.backups = self.root / "backups"
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--db", self.db_path, *argv])
        return code, out.getvalue(), err.getvalue()

    def apply(self, *argv):
        return self.cli(*argv, "--apply", "--backup-dir", str(self.backups))

    def tags(self):
        with closing(sqlite3.connect(self.db_path)) as con:
            return [r[0] for r in con.execute("SELECT name FROM tags ORDER BY name")]


class TestSelectiveHealth(SweepCase):
    def health(self, check):
        code, out, err = self.cli("--health", "--check", check, "--format", "json")
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def test_book_total_survives_a_run_without_the_books_check(self):
        payload = self.health("duplicate")
        self.assertEqual(payload["books"], 1)
        self.assertIsNone(payload["book_issues"])
        self.assertIsNone(payload["problem_counts"])
        self.assertIsNone(payload["metadata_quality"])

    def test_unrun_quality_checks_read_null(self):
        quality = self.health("invalid_uuid")["metadata_quality"]
        self.assertIsInstance(quality["invalid_uuids"], int)
        self.assertIsNone(quality["sentinel_pubdates"])
        self.assertIsNone(quality["bad_language_values"])

    def test_text_says_not_checked(self):
        code, out, err = self.cli("--health", "--check", "duplicate")
        self.assertEqual(code, 0, err)
        for line in (
            "book issues          : not checked",
            "duplicate groups     : 0",
            "series gaps          : not checked",
            "OPF drift            : not checked",
            "metadata quality     : not checked",
            "filesystem tree      : not checked",
            "FTS coverage         : not checked",
        ):
            self.assertIn(line, out)
        for clean in ("no discrepancies", "sidecar absent", ": none"):
            self.assertNotIn(clean, out)
        _code, out, _err = self.cli("--health", "--check", "invalid_uuid")
        self.assertIn("invalid uuid(s), sentinel pubdate(s) not checked", out)

    def test_formats_are_not_read_for_other_checks(self):
        with (
            CalibreDB(self.db_path) as db,
            mock.patch.object(
                db, "get_formats_bulk", side_effect=AssertionError("read formats")
            ),
        ):
            collect_issues(db, quiet=True, checks=["duplicate"])


class TestHelpTruth(unittest.TestCase):
    def test_apply_verbs_match_the_parser(self):
        run = helpcli._run_subparsers(build_parser())
        # The acquisition stages parse the shared flag but document that
        # they run a signed manifest instead of consulting it.
        accepts = {
            name
            for name, sub in run.items()
            if any("--apply" in action.option_strings for action in sub._actions)
        }
        self.assertEqual(
            accepts - helpcli.APPLY_VERBS,
            {"phase1", "approve", "sign", "verify-seal", "phase2", "phase3"} & accepts,
        )
        self.assertLessEqual(helpcli.APPLY_VERBS, accepts)

    def test_topic_list_matches_topics(self):
        action = next(
            a for a in build_parser()._actions if "--help" in a.option_strings
        )
        self.assertIsInstance(action, argparse.Action)
        self.assertIn("|".join(helpcli.TOPICS), action.help)
        self.assertNotIn("silent", helpcli.topic_read(build_parser()))


class TestBlankArguments(SweepCase):
    def test_blank_restrict_is_refused_where_restrict_is(self):
        for argv in (
            ("--book", "1"),
            ("--notes",),
            ("--add-tag", "1", "Added"),
            ("--ids", "1", "--batch-add-tag", "Added"),
        ):
            with self.subTest(argv):
                code, _out, err = self.cli(*argv, "--restrict", "")
                self.assertEqual(code, 2)
                self.assertIn("--restrict", err)
        self.assertEqual(self.tags(), ["Keep"])

    def test_blank_and_unusable_set_values_refuse_before_a_backup(self):
        for argv in (
            ("--batch-set-tags", ""),
            ("--batch-set-timestamp", ""),
            ("--batch-set-timestamp", "   "),
            ("--batch-set-timestamp", "yesterday"),
            ("--batch-set-pubdate", "yesterday"),
            ("--batch-set-series-index", ""),
            ("--batch-clear-column", "#"),
            ("--batch-set-column", "#", "x"),
            ("--batch-add-column-value", " # ", "x"),
        ):
            with self.subTest(argv):
                self.assertEqual(self.cli("--ids", "1", *argv)[0], 2)
                self.assertEqual(self.apply("--ids", "1", *argv)[0], 2)
        self.assertFalse(self.backups.exists())


class TestMachineOutput(SweepCase):
    def test_restore_apply_emits_one_document(self):
        target = self.root / "restored"
        folder = target / "Ada Author" / "Alpha (1)"
        folder.mkdir(parents=True)
        (folder / "metadata.opf").write_text(
            '<package xmlns="http://www.idpf.org/2007/opf" version="2.0"><metadata '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Alpha</dc:title>'
            "<dc:creator>Ada Author</dc:creator></metadata></package>",
            encoding="utf-8",
        )
        argv = ("run", "restore-database", "--target", str(target), "--format", "json")
        code, out, err = self.cli(*argv)
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["plan"]["recoverable"], 1)
        code, out, err = self.cli(*argv, "--apply")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["restored"], 1)

        empty = self.root / "empty"
        empty.mkdir()
        code, out, _err = self.cli(
            "run", "restore-database", "--target", str(empty), "--format", "json",
            "--apply",
        )  # fmt: skip
        self.assertEqual((code, out), (2, ""))

    def test_fts_queue_answers_are_machine_readable(self):
        queue = ("run", "fts-index", "--queue-reindex", "--format", "json")
        code, out, err = self.cli(*queue, "--search", "title:NOPE")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), {"verb": "fts_queue_reindex", "matched": 0})
        code, out, err = self.cli(*queue)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("No FTS sidecar", err)

    def test_quiet_reaches_the_notes_apply(self):
        note = self.root / "note.html"
        note.write_text("<p>x</p>", encoding="utf-8")
        with mock.patch(
            "cquarry_cli.writeops.run_notes_write", return_value=0
        ) as write:
            code, _out, err = self.apply(
                "run", "notes", "--set-note", "tags", "1", str(note), "--quiet",
            )  # fmt: skip
        self.assertEqual(code, 0, err)
        self.assertTrue(write.call_args.kwargs["quiet"])


class TestSchemaWrites(SweepCase):
    def test_bad_vl_expression_previews_as_a_failed_row(self):
        argv = ("--vl-add", "Bad", "tags:(unclosed")
        code, out, _err = self.cli(*argv, "--preview", "--format", "json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["preview"][0]["status"], "failed")
        code, out, err = self.cli(*argv, "--format", "json")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("does not compile", err)

    def test_hierarchy_add_keeps_a_category_added_after_dispatch(self):
        from cquarry_cli import guards

        real = guards.preflight_write_rails

        def racing(*args, **kwargs):
            result = real(*args, **kwargs)
            with closing(sqlite3.connect(self.db_path)) as con, con:
                con.execute(
                    "INSERT OR REPLACE INTO preferences (key, val) VALUES "
                    "('categories_using_hierarchy', '[\"series\"]')"
                )
            return result

        with mock.patch("cquarry_cli.guards.preflight_write_rails", racing):
            code, _out, err = self.apply("--hierarchy-add", "tags")
        self.assertEqual(code, 0, err)
        with CalibreDB(self.db_path) as db:
            self.assertEqual(
                db.get_preference("categories_using_hierarchy"), ["series", "tags"]
            )

    def test_refusals_name_schema_writes(self):
        _code, _out, err = self.cli("--hierarchy-add", "tags", "--set-title", "1", "X")
        self.assertIn("schema writes", err)
        self.assertNotIn("saved-search", err)


class TestMenuPrompts(SweepCase):
    def answers(self, *values):
        return mock.patch.object(tui, "ask", side_effect=values)

    def test_blank_and_separator_only_answers_cancel(self):
        for handler in (
            tui._edit_set_tags,
            tui._edit_set_authors,
            tui._edit_set_languages,
            tui._edit_set_publisher,
            tui._edit_set_series,
            tui._edit_set_title,
            tui._edit_set_comments,
        ):
            blanks = {tui._edit_set_tags: ",", tui._edit_set_authors: " ; "}
            for value in ("   ", blanks.get(handler, "")):
                with (
                    self.subTest(handler.__name__, value=value),
                    self.answers(value),
                    mock.patch.object(tui, "run_with_capture") as capture,
                ):
                    handler(self.db_path, 1)
                    capture.assert_not_called()

    def test_custom_columns_are_split(self):
        seen = []

        def capture(_title, action):
            action()

        def ask(prompt, _default=""):
            if prompt.startswith("Custom columns"):
                return "#read, #genre"
            return "title:a" if prompt.startswith("Search query") else ""

        def record(*_args, show_custom=None, **_kwargs):
            seen.append(show_custom)

        with (
            mock.patch.object(tui, "ask", ask),
            mock.patch.object(tui, "ask_yn", return_value=False),
            mock.patch.object(tui, "prompt_int", return_value=5),
            mock.patch.object(tui, "reset_terminal"),
            mock.patch.object(tui, "run_with_capture", capture),
            mock.patch.object(tui, "write_catalog", record),
            mock.patch.object(tui, "run_search_export", record),
            mock.patch.object(tui, "show_recent", record),
        ):
            for action in (tui._action_catalog, tui._action_search, tui._action_recent):
                action(None, self.db_path)
        self.assertEqual(seen, [["#read", "#genre"]] * 3)

    def test_audit_and_pace_answers_are_checked(self):
        with (
            self.answers("isbn, nonsense"),
            mock.patch.object(tui, "prompt_out", return_value="audit.csv"),
            mock.patch.object(tui, "_notify") as notify,
            mock.patch.object(tui, "run_with_capture") as capture,
        ):
            tui._action_audit(None, self.db_path)
        capture.assert_not_called()
        self.assertIn("nonsense", notify.call_args.args[0])
        with (
            self.answers(" Year "),
            mock.patch.object(tui, "reset_terminal"),
            mock.patch.object(tui, "show_pace_stats") as pace,
            mock.patch.object(tui, "run_with_capture", lambda _t, action: action()),
        ):
            tui._action_pace_stats(None, self.db_path)
        self.assertEqual(pace.call_args.kwargs["granularity"], "year")

    def test_op_refusals_return_2(self):
        for call in (
            lambda: writeops.op_set_series_index(self.db_path, 1, float("nan")),
            lambda: writeops.op_set_custom_series_index(
                self.db_path, 1, "#reading_status", 1.0
            ),
            lambda: writeops.op_add_format_file(
                self.db_path, 1, "EPUB", str(self.root / "missing.epub")
            ),
            lambda: writeops.op_set_link_map(self.db_path, "authors", "no-equals"),
        ):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(call(), 2)
            self.assertTrue(err.getvalue().startswith("ERROR: "))


if __name__ == "__main__":
    unittest.main()
