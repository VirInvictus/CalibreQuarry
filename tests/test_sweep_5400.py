"""``run edit --export`` / ``--plan``: bulk edits without an editor (#373)."""

import contextlib
import io
import json
import os
import re
import shlex
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cquarry.db import CalibreDB

from cquarry_cli import writeops
from cquarry_cli.cli import main

from _fixtures import build_library

_ROOT = Path(__file__).resolve().parent.parent


class PlanCase(unittest.TestCase):
    books = [
        {"book_id": 1, "title": "Alpha", "authors": ("Ann B",), "tags": ("Old",)},
        {"book_id": 2, "title": "Beta", "authors": ("Cy D",), "tags": ("Old", "Food")},
        {"book_id": 3, "title": "Gamma", "authors": ("Cy D",), "tags": ("Food",)},
    ]

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / "library").mkdir()
        self.backup = self.root / "backup"
        self.backup.mkdir()
        self.db = str(self.root / "library" / "metadata.db")
        build_library(self.db, self.books)
        self.plan_path = self.root / "plan.json"
        self.running = self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )

    def cli(self, *argv, stdin=""):
        out, err = io.StringIO(), io.StringIO()
        with (
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
            mock.patch("sys.stdin", io.StringIO(stdin)),
            mock.patch.dict(os.environ, {"VISUAL": "", "EDITOR": ""}),
        ):
            code = main(["run", "edit", "--db", self.db, *map(str, argv)])
        return code, out.getvalue(), err.getvalue()

    def export(self, *argv):
        code, out, err = self.cli("--export", "-", *(argv or ("--ids", "1,2")))
        self.assertEqual((code, err), (0, ""))
        return json.loads(out)

    def run_plan(self, plan, *argv, code=0):
        """Run a plan from its file; returns the JSON report."""
        text = plan if isinstance(plan, str) else json.dumps(plan)
        self.plan_path.write_text(text, encoding="utf-8")
        rc, out, err = self.cli("--plan", self.plan_path, "--format", "json", *argv)
        self.assertEqual(rc, code, err)
        return json.loads(out)

    def apply(self, plan, *argv, code=0):
        return self.run_plan(
            plan, "--apply", "--backup-dir", self.backup, *argv, code=code
        )

    def refused(self, plan, kind, *argv, code=2, books=None):
        before = self.dump()
        report = self.apply(plan, *argv, code=code)
        self.assertEqual((report["status"], report["error"]["code"]), ("error", kind))
        if books is not None:
            self.assertEqual(report["error"]["books"], books)
        self.assertEqual(self.dump(), before)
        return report

    def dump(self):
        with contextlib.closing(sqlite3.connect(self.db)) as con:
            return list(con.iterdump())

    def book(self, bid):
        with CalibreDB(self.db) as db:
            return db.get_book(bid)


class TestPlanRoundTrip(PlanCase):
    def test_export_holds_the_bounded_set_twice(self):
        plan = self.export("--search", "tags:=Old", "--fields", "tags,title")
        self.assertEqual(plan["schema_version"], 1)
        self.assertEqual(plan["fields"], ["tags", "title"])
        self.assertEqual([b["id"] for b in plan["books"]], [1, 2])
        self.assertEqual(plan["books"], plan["original"])
        self.assertEqual(plan["books"][0], {"id": 1, "tags": ["Old"], "title": "Alpha"})
        target = self.root / "out.json"
        code, out, _ = self.cli("--ids", "1", "--export", target)
        self.assertEqual((code, out), (0, ""))
        self.assertEqual(len(json.loads(target.read_text())["books"]), 1)

    def test_an_unedited_export_changes_nothing(self):
        before = self.dump()
        plan = self.export("--ids", "1,2,3")
        self.assertEqual(self.apply(plan)["status"], "unchanged")
        self.assertEqual(self.dump(), before)
        self.assertEqual(list(self.backup.iterdir()), [])

    def test_compound_edit_previews_then_applies(self):
        plan = self.export("--ids", "1,2")
        plan["books"][0] |= {
            "title": "Alpha Two",
            "tags": ["Fic", "New"],
            "series": "Saga",
            "series_index": 3,
        }
        # an omitted field stays as it is
        plan["books"][1] = {"id": 2, "publisher": "Tor"}
        before = self.dump()
        dry = self.run_plan(plan)
        self.assertEqual((dry["mode"], dry["status"]), ("dry-run", "planned"))
        self.assertEqual(self.dump(), before)
        self.assertIn(
            {
                "book_id": 1,
                "title": "Alpha",
                "field": "tags",
                "before": ["Old"],
                "after": ["Fic", "New"],
            },
            dry["changes"],
        )
        self.assertEqual(dry["preview"]["books"]["1"]["title"]["new"], "Alpha Two")
        done = self.apply(plan, "--expect", dry["plan_id"])
        self.assertEqual((done["status"], done["plan_id"]), ("applied", dry["plan_id"]))
        self.assertEqual({r["status"] for r in done["changes"]}, {"applied"})
        self.assertEqual(done["changed_books"], 2)
        one, two = self.book(1), self.book(2)
        self.assertEqual(
            (one["title"], one["tags"], one["series"], one["series_index"]),
            ("Alpha Two", ["Fic", "New"], "Saga", 3.0),
        )
        self.assertEqual((two["publisher"], two["tags"]), ("Tor", ["Food", "Old"]))
        self.assertEqual(len(list(self.backup.iterdir())), 1)
        with contextlib.closing(sqlite3.connect(self.db)) as con:
            dirty = {r[0] for r in con.execute("SELECT book FROM metadata_dirtied")}
        self.assertEqual(dirty, {1, 2})

    def test_stdin_and_text_output(self):
        plan = self.export("--ids", "1", "--fields", "tags")
        plan["books"][0]["tags"] = ["New"]
        code, out, err = self.cli("--plan", "-", stdin=json.dumps(plan))
        self.assertEqual((code, err), (0, ""))
        self.assertIn("tags: ['Old'] -> ['New']", out)
        self.assertIn("plan id: ", out)
        self.assertIn("Dry run", out)

    def test_simple_forms_need_a_target_set_and_a_reviewed_id(self):
        tags = {"1": ["New"], "2": ["Food"]}
        self.refused(tags, "usage")
        self.refused(tags, "usage", "--ids", "1,2")
        dry = self.run_plan(tags, "--ids", "1,2")
        rows = [{"id": 1, "tags": ["New"]}, {"id": 2, "tags": ["Food"]}]
        same = self.run_plan(rows, "--search", "tags:=Old", "--fields", "tags")
        self.assertEqual(same["plan_id"], dry["plan_id"])
        self.refused(tags, "missing_ids", "--ids", "1,2,3", "--expect", "x", books=[3])
        self.apply(tags, "--ids", "1,2", "--expect", dry["plan_id"])
        self.assertEqual(self.book(1)["tags"], ["New"])
        self.assertEqual(self.book(3)["tags"], ["Food"])

    def test_hundreds_of_books_reclassified_in_one_transaction(self):
        db = self.root / "library" / "metadata.db"
        db.unlink()
        build_library(
            str(db),
            [
                {"book_id": i, "title": f"Book {i}", "tags": ("Cooking",)}
                for i in range(1, 401)
            ],
        )
        plan = self.export("--search", "tags:=Cooking", "--fields", "tags")
        for row in plan["books"]:
            row["tags"] = [f"Cooking.Cuisine{row['id'] % 7}", "Cookbook"]
        dry = self.run_plan(plan)
        done = self.apply(plan, "--expect", dry["plan_id"])
        self.assertEqual((done["target_books"], done["changed_books"]), (400, 400))
        self.assertEqual(self.book(400)["tags"], ["Cookbook", "Cooking.Cuisine1"])
        self.assertEqual(len(list(self.backup.iterdir())), 1)
        self.refused(plan, "stale", code=1)


class TestDocumentedPipeline(PlanCase):
    doc = (_ROOT / "docs/library-maintenance.md").read_text(encoding="utf-8")

    def test_the_documented_commands_run_in_order(self):
        section = self.doc.partition("\n## Edit many books from a file\n")[2]
        lines = section.partition("```bash\n")[2].partition("```")[0].splitlines()
        self.assertEqual(len(lines), 3)
        plan_id = ""
        for line in lines:
            line = line.replace("tags:=Cooking", "tags:=Old")
            line = line.replace("$db", self.db).replace("$backup", str(self.backup))
            line = line.replace("plan.json", str(self.plan_path))
            argv = shlex.split(line.replace("PLAN_ID", plan_id))
            self.assertEqual(argv[:3], ["cquarry", "run", "edit"])
            code, out, err = self.cli(*argv[3:])
            self.assertEqual(code, 0, err)
            if "--export" in argv:
                plan = json.loads(self.plan_path.read_text())
                plan["books"][0]["tags"] = ["Baking"]
                self.plan_path.write_text(json.dumps(plan))
            plan_id = out.partition("plan id: ")[2].partition("\n")[0]
        self.assertEqual(self.book(1)["tags"], ["Baking"])

    def test_the_documented_codes_are_the_ones_raised(self):
        source = _ROOT / "src/cquarry_cli/run_editplan.py"
        raised = set(
            re.findall(r'PlanError\(\s*"(\w+)"', source.read_text(encoding="utf-8"))
        )
        raised |= {"refused", "write_failed"}
        listed = self.doc.partition("The codes are ")[2].partition("\n")[0]
        self.assertEqual(set(re.findall(r"`(\w+)`", listed)), raised)


class TestPlanRefusals(PlanCase):
    def test_ids_must_match_the_export(self):
        plan = self.export()
        extra = plan | {"books": [*plan["books"], {"id": 3, "tags": ["X"]}]}
        self.refused(extra, "extra_ids", books=[3])
        self.refused(plan | {"books": plan["books"][:1]}, "missing_ids", books=[2])
        twice = [plan["books"][0], *plan["books"]]
        self.refused(plan | {"books": twice}, "duplicate_ids", books=[1])
        self.refused(
            plan | {"original": twice, "books": twice}, "duplicate_ids", books=[1]
        )
        for bad in ("1", True, 1.0, None):
            self.refused(plan | {"books": [{"id": bad}]}, "invalid_plan")

    def test_shape_and_fields(self):
        plan = self.export()
        for bad in (
            plan | {"note": 1},
            {k: v for k, v in plan.items() if k != "original"},
            plan | {"schema_version": 2},
            plan | {"schema_version": True},
            plan | {"fields": []},
            plan | {"fields": ["tags", "tags"]},
            plan | {"fields": ["tags"]},
            plan | {"books": {"1": {}}},
        ):
            with self.subTest(bad=bad):
                self.refused(bad, "invalid_plan")
        self.refused(plan | {"fields": ["tags", "status"]}, "unknown_field")
        for name in ("#reading_status", "status", "date_read", "rating", "uuid"):
            plan["books"][0] = {"id": 1, name: "x"}
            self.refused(plan, "unknown_field", books=[1])
        self.refused("{nope", "invalid_json")
        self.refused('{"1": ["A"], "1": ["B"]}', "invalid_json", "--ids", "1")
        self.refused(self.export(), "usage", "--ids", "1")

    def test_invalid_values(self):
        for field, value in (
            ("tags", ["A,B"]),
            ("tags", [""]),
            ("tags", [" A"]),
            ("tags", ["A", "a"]),
            ("tags", "A"),
            ("tags", None),
            ("authors", []),
            ("title", " "),
            ("series_index", 4),  # the book has no series
            ("series_index", 10**400),
            ("pubdate", "soon"),
        ):
            with self.subTest(field=field, value=str(value)[:20]):
                plan = self.export()
                plan["books"][0][field] = value
                self.refused(plan, "invalid_value")
        plan = self.export("--fields", "tags", "--ids", "1,2")
        plan["books"][0]["tags"], plan["books"][1]["tags"] = ["SF"], ["sf"]
        self.refused(plan, "invalid_value", books=[1, 2])

    def test_stale_library(self):
        plan = self.export()
        plan["books"][0]["tags"] = ["New"]
        writeops.run_write_batch(
            self.db,
            [("t", writeops.action_add_tag(2, "Later", quiet=True))],
            quiet=True,
        )
        self.refused(plan, "stale", code=1, books=[2])
        with contextlib.closing(sqlite3.connect(self.db)) as con:
            con.execute("DELETE FROM books_tags_link WHERE book = 2")
            con.execute("DELETE FROM books WHERE id = 2")
            con.commit()
        self.refused(plan, "stale", code=1, books=[2])

    def test_a_change_between_the_preview_and_the_write_is_caught(self):
        plan = self.export()
        plan["books"][0]["tags"] = ["New"]
        real = writeops.run_write_batch

        def late(db_path, batch, **kwargs):
            real(
                db_path,
                [("t", writeops.action_add_tag(1, "Late", quiet=True))],
                quiet=True,
            )
            return real(db_path, batch, **kwargs)

        with mock.patch("cquarry_cli.writeops.run_write_batch", late):
            report = self.apply(plan, code=1)
        self.assertEqual(report["error"]["code"], "stale")
        self.assertEqual(self.book(1)["tags"], ["Late", "Old"])

    def test_a_failure_part_way_rolls_everything_back(self):
        plan = self.export()
        for row in plan["books"]:
            row["tags"] = ["New"]
        before = self.dump()
        real = writeops.run_write_batch

        def boom(_wdb):
            raise ValueError("boom")

        def failing(db_path, batch, **kwargs):
            return real(db_path, [*batch, ("last", boom)], **kwargs)

        with mock.patch("cquarry_cli.writeops.run_write_batch", failing):
            report = self.apply(plan, code=1)
        self.assertEqual(report["error"]["code"], "write_failed")
        self.assertIn("boom", report["error"]["message"])
        self.assertEqual(self.dump(), before)

    def test_expect_and_the_write_rails(self):
        plan = self.export()
        plan["books"][0]["tags"] = ["New"]
        self.refused(plan, "plan_id_mismatch", "--expect", "0" * 16, code=1)
        before = self.dump()
        report = self.run_plan(plan, "--apply", code=2)
        self.assertEqual(report["error"]["code"], "refused")
        self.assertIn("--backup-dir", report["error"]["message"])
        self.running.return_value = True
        self.refused(plan, "refused", code=1)
        self.assertEqual(self.dump(), before)

    def test_a_respelled_tag_reports_the_other_books_it_reaches(self):
        plan = self.export("--ids", "2", "--fields", "tags")
        plan["books"][0]["tags"] = ["Old", "FOOD"]
        report = self.run_plan(plan)
        self.assertEqual(report["cascade_book_ids"], [3])
        self.plan_path.write_text(json.dumps(plan))
        self.assertIn(
            "Also re-spells a shared name on book(s) 3",
            self.cli("--plan", self.plan_path)[1],
        )

    def test_flag_combinations(self):
        for argv in (
            ("--export", "-"),
            ("--export", "-", "--ids", "1", "--search", "a"),
            ("--export", "-", "--ids", "1", "--apply"),
            ("--export", "-", "--ids", "1", "--plan", "-"),
            ("--export", "-", "--ids", "1", "--expect", "x"),
            ("--export", "-", "--ids", "1", "--fields", "status"),
            ("--export", "-", "--ids", "99"),
            ("--export", self.db, "--ids", "1"),
            ("--export", "-", "--ids", "1", "--expect", ""),
            ("--export", "-", "--search", "   "),
            ("--export", "-", "--search", ""),
            ("--export", "-", "--ids", " , "),
            ("--export", "-", "--ids", "1", "--search", ""),
            ("--ids", "1", "--expect", "x"),
            ("--plan", self.root / "missing.json"),
        ):
            with self.subTest(argv=argv):
                code, out, err = self.cli(*argv)
                self.assertEqual((code, out), (2, ""))
                self.assertTrue(err.startswith("ERROR: "), err)


class TestSeriesNumberKept(PlanCase):
    """5.13.1 (#427): a renamed series keeps the book's number."""

    books = [
        {"book_id": 1, "title": "Alpha", "series": "Old Saga", "series_index": 5.0},
        {"book_id": 2, "title": "Beta", "series": "Old Saga", "series_index": 6.5},
    ]

    def series(self, bid):
        book = self.book(bid)
        return book["series"], book["series_index"]

    def test_an_exported_plan(self):
        plan = self.export("--ids", "1,2", "--fields", "series")
        self.assertEqual(plan["original"][0], {"id": 1, "series": "Old Saga"})
        plan["books"][0]["series"] = "New Saga"
        report = self.run_plan(plan)
        self.assertNotIn("series_index", json.dumps(report["preview"]))
        self.apply(plan)
        self.assertEqual(self.series(1), ("New Saga", 5.0))
        self.assertEqual(self.series(2), ("Old Saga", 6.5))

    def test_a_plan_without_a_baseline(self):
        plan = {"2": {"series": "New Saga"}}
        argv = ("--ids", "2", "--fields", "series")
        plan_id = self.run_plan(plan, *argv)["plan_id"]
        self.apply(plan, *argv, "--expect", plan_id)
        self.assertEqual(self.series(2), ("New Saga", 6.5))

    def test_clearing_the_series_still_resets_the_number(self):
        plan = self.export("--ids", "1", "--fields", "series")
        plan["books"][0]["series"] = ""
        self.apply(plan)
        self.assertEqual(self.series(1), (None, 1.0))

    def test_a_number_changed_during_the_apply_is_stale(self):
        plan = self.export("--ids", "1", "--fields", "series")
        plan["books"][0]["series"] = "New Saga"
        real = writeops.run_write_batch

        def renumber_first(*args, **kwargs):
            with contextlib.closing(sqlite3.connect(self.db)) as con, con:
                con.execute("UPDATE books SET series_index = 9 WHERE id = 1")
            return real(*args, **kwargs)

        with mock.patch.object(writeops, "run_write_batch", renumber_first):
            report = self.apply(plan, code=1)
        self.assertEqual(report["error"]["code"], "stale")
        self.assertEqual(report["error"]["books"], [1])
        self.assertEqual(self.series(1), ("Old Saga", 9.0))


class TestTrimmedValues(PlanCase):
    """5.13.1 (#445): text the engine would trim is refused."""

    def test_spaces_around_text(self):
        for field, value in (
            ("title", " Alpha two "),
            ("title", "   "),
            ("publisher", "   "),
            ("publisher", " Tor"),
            ("series", "Saga "),
        ):
            with self.subTest(field=field, value=value):
                plan = self.export("--ids", "1", "--fields", field)
                plan["books"][0][field] = value
                self.refused(plan, "invalid_value", books=[1])

    def test_an_empty_string_still_clears(self):
        plan = self.export("--ids", "1", "--fields", "publisher")
        plan["books"][0]["publisher"] = "Tor"
        self.apply(plan)
        plan = self.export("--ids", "1", "--fields", "publisher")
        plan["books"][0]["publisher"] = ""
        self.apply(plan)
        self.assertIsNone(self.book(1)["publisher"])


if __name__ == "__main__":
    unittest.main()
