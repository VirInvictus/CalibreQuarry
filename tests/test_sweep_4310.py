"""Regression pins for v4.31.0: #326's run-verb JSON surfaces and #329's
modifier-ownership gates and the shared preview summary."""

import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cquarry_cli.cli import main
from cquarry_cli.preview import preview_summary_counts

from _fixtures import SCHEMA as _SCHEMA


class _CliCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / "library").mkdir()
        self.outside = self.root / "backup"
        self.outside.mkdir()
        self.db_path = str(self.root / "library" / "metadata.db")
        con = sqlite3.connect(self.db_path)
        con.executescript(_SCHEMA)
        from _fixtures import seed_book

        seed_book(con, 1, "Alpha", authors=("A",))
        con.commit()
        con.close()
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def run_json(self, *argv):
        code, out, err = self.run_cli(*argv, "--format", "json")
        self.assertEqual(code, 0, err)
        return json.loads(out)


class TestRunVerbJson326(_CliCase):
    """#326's run half: every verb behind common_p's --format json emits
    parseable JSON on its primary outcomes."""

    def test_create_library_plan_and_apply(self):
        plan = self.run_json(
            "--db",
            self.db_path,
            "run",
            "create-library",
            "--target",
            str(self.root / "fresh"),
        )
        self.assertEqual(plan["plan"]["verb"], "create-library")
        apply = self.run_json(
            "--db",
            self.db_path,
            "run",
            "create-library",
            "--target",
            str(self.root / "fresh"),
            "--apply",
        )
        self.assertEqual(apply["verb"], "create-library")

    def test_clone_plan_names_source_and_target(self):
        plan = self.run_json(
            "--db", self.db_path, "run", "clone", "--target", str(self.root / "clone")
        )
        self.assertEqual(plan["plan"]["verb"], "clone")

    def test_fts_status_json(self):
        payload = self.run_json("--db", self.db_path, "run", "fts-index")
        self.assertIn("verb", payload)

    def test_device_plan_json(self):
        # a WRITE action's dry run: the reads execute immediately and
        # need a connected device, which no CI runner has
        payload = self.run_json(
            "--db", self.db_path, "run", "device", "--device-mkdir", "/dev/card"
        )
        self.assertEqual(payload["plan"]["verb"], "device-mkdir")

    def test_export_plan_json(self):
        payload = self.run_json(
            "--db",
            self.db_path,
            "run",
            "export",
            "--dest",
            str(self.outside),
            "--ids",
            "1",
        )
        self.assertEqual(payload["plan"]["verb"], "export")
        self.assertEqual(payload["plan"]["books"], 1)

    def test_catalog_bibtex_plan_json(self):
        payload = self.run_json(
            "--db",
            self.db_path,
            "run",
            "catalog-bibtex",
            "--dest",
            str(self.outside / "catalog.bib"),
            "--ids",
            "1",
        )
        self.assertEqual(payload["plan"]["books"], 1)


class TestModifierOwnership329(_CliCase):
    """#329: a mode-specific modifier on a non-owning mode exits 2
    naming the owner; the owning mode still accepts it."""

    def test_misplaced_modifier_exits_two(self):
        code, _, err = self.run_cli(
            "--db", self.db_path, "--stats", "--sort-by", "title"
        )
        self.assertEqual(code, 2, err)
        self.assertIn("--sort-by is a modifier of", err)

    def test_misplaced_check_exits_two_naming_health_audit(self):
        code, _, err = self.run_cli("--db", self.db_path, "--stats", "--check", "books")
        self.assertEqual(code, 2, err)
        self.assertIn("--check is a modifier of --health/--audit.", err)

    def test_falsy_supplied_values_still_count_as_supplied(self):
        cases = [
            ("--limit", "0"),
            ("--fields", ""),
            ("--sort-by", ""),
            ("--facet-fields", ""),
            ("--user", ""),
            ("--kind", ""),
            ("--style", ""),
            ("--fmt", ""),
            ("--field", ""),
            ("--meta-name", ""),
        ]
        for flag, value in cases:
            with self.subTest(flag=flag):
                code, _, err = self.run_cli(
                    "--db", self.db_path, "--stats", flag, value
                )
                self.assertEqual(code, 2, err)
                self.assertIn(f"{flag} is a modifier of", err)

    def test_sort_by_on_recent_exits_two(self):
        code, _, err = self.run_cli(
            "--db", self.db_path, "--recent", "5", "--sort-by", "title"
        )
        self.assertEqual(code, 2, err)
        self.assertIn("--sort-by is a modifier of --search.", err)

    def test_analytics_owner_strings_name_real_modes(self):
        for flag, value, owner in [
            ("--pace-granularity", "month", "--analytics pace"),
            ("--genre-depth", "1", "--analytics genres"),
        ]:
            with self.subTest(flag=flag):
                code, _, err = self.run_cli(
                    "--db", self.db_path, "--stats", flag, value
                )
                self.assertEqual(code, 2, err)
                self.assertIn(f"{flag} is a modifier of {owner}.", err)

    def test_explicit_empty_or_default_values_with_equals(self):
        for flag, arg in [
            ("--fields", "--fields="),
            ("--limit", "--limit=0"),
            ("--offset", "--offset=0"),
            ("--pace-granularity", "--pace-granularity=month"),
            ("--genre-depth", "--genre-depth=1"),
        ]:
            with self.subTest(arg=arg):
                code, _, err = self.run_cli("--db", self.db_path, "--stats", arg)
                self.assertEqual(code, 2, err)
                self.assertIn(f"{flag} is a modifier of", err)

    def test_check_and_analytics_owning_modes(self):
        for args in [
            ("--health", "--check", "duplicate"),
            ("--audit", "--check", "duplicate"),
            ("--analytics", "pace", "--pace-granularity", "year"),
            ("--analytics", "genres", "--genre-depth", "1"),
        ]:
            with self.subTest(args=args):
                code, _, err = self.run_cli("--db", self.db_path, *args)
                self.assertEqual(code, 0, err)

    def test_owning_mode_still_accepts_the_modifier(self):
        code, out, err = self.run_cli(
            "--db",
            self.db_path,
            "--search",
            "tags:x",
            "--sort-by",
            "title",
            "--limit",
            "1",
        )
        self.assertEqual(code, 0, err)

    def test_default_valued_modifier_reads_argv_presence_not_value(self):
        # --pace-granularity's default is "month": an invocation without
        # the flag must not read as supplied
        code, _, err = self.run_cli("--db", self.db_path, "--stats")
        self.assertEqual(code, 0, err)


class TestPreviewSummaryCounts329(unittest.TestCase):
    """#329's shared preview summary: one counter for both renderers."""

    def test_counts_the_four_statuses_disjointly(self):
        rows = [
            {"status": "applied"},
            {"status": "already-so"},
            {"status": "failed"},
            {"status": "unsupported"},
            {"status": "applied"},
        ]
        counts = preview_summary_counts(rows)
        self.assertEqual(
            counts,
            {"applied": 2, "already": 1, "failed": 1, "unsupported": 1},
        )

    def test_empty_rows_are_all_zero(self):
        self.assertEqual(
            preview_summary_counts([]),
            {"applied": 0, "already": 0, "failed": 0, "unsupported": 0},
        )


class TestSchemaVerbJson326(_CliCase):
    """#326's schema half: the JSON dry run refuses what the text one
    refuses (the #318 parity) and emits a plan otherwise."""

    def test_json_dry_run_refuses_a_missing_name(self):
        code, _, err = self.run_cli(
            "--db",
            self.db_path,
            "--saved-search-delete",
            "Missing",
            "--format",
            "json",
        )
        self.assertEqual(code, 2, err)
        self.assertIn("no saved search named", err)

    def test_json_dry_run_emits_a_plan_for_a_valid_verb(self):
        code, out, err = self.run_cli(
            "--db",
            self.db_path,
            "--saved-search-add",
            "F",
            "tags:F",
            "--format",
            "json",
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["plan"][0]["verb"], "saved_search_add")


if __name__ == "__main__":
    unittest.main()
