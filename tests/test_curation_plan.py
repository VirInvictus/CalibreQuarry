"""Phase 3's curation plans: export, decide, preview, apply (#378)."""

import contextlib
import hashlib
import io
import json
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from _fixtures import build_library, seed_acquisition_receipt
from cquarry.db import CalibreDB
from cquarry.write import WritableCalibreDB

from cquarry_cli import acquisition, manifest
from cquarry_cli.cli import main
from cquarry_cli.run_phases import curation

JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\0" * 40 + b"\xff\xd9"
COLUMNS = (
    ("audience", "text", True),
    ("shelf", "text", False),
    ("owned", "bool", False),
    ("copies", "int", False),
    ("stars", "rating", False),
    ("bought", "datetime", False),
    ("saga", "series", False),
    ("reading_status", "text", False),
)


class CurationCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        library = self.root / "library"
        library.mkdir()
        self.db_path = str(library / "metadata.db")
        self.manifest = str(self.root / "batch.json")
        self.plan_path = self.root / "plan.json"
        self.backups = self.root / "backups"
        books = [
            {"book_id": n, "title": title, "formats": [("EPUB", title, 7)]}
            for n, title in ((1, "One"), (2, "Two"), (3, "Elsewhere"))
        ]
        build_library(self.db_path, books)
        with WritableCalibreDB(self.db_path) as db:
            for label, kind, multiple in COLUMNS:
                db.create_custom_column(
                    label, label.title(), kind, is_multiple=multiple
                )
            db.set_tags(1, ["Old"])
            db.set_tags(3, ["Shared"])
        man = manifest.new_manifest(str(self.root))
        for book_id in (1, 2):
            entry = manifest.new_file_entry(f"{book_id}.epub")
            entry["import"]["imported_id"] = book_id
            manifest.add_file(man, entry)
        seed_acquisition_receipt(self.db_path, self.manifest, man)
        for target in (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("cquarry_cli.run.shutil.which", return_value="/bin/bindery"),
            mock.patch(
                "cquarry_cli.run._run",
                return_value=subprocess.CompletedProcess([], 0, "", ""),
            ),
            mock.patch(
                "cquarry_cli.run.capture",
                return_value=subprocess.CompletedProcess([], 0, "", ""),
            ),
        ):
            self.enterContext(target)

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        argv = ["--db", self.db_path, "run", "phase3", "--manifest", self.manifest]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([*argv, *map(str, args)])
        return code, out.getvalue(), err.getvalue()

    def export(self):
        code, _out, err = self.cli("--export-plan", self.plan_path)
        self.assertEqual(code, 0, err)
        return json.loads(self.plan_path.read_text())

    def fill(self, decisions, *, rest="keep", plan=None):
        """Export a plan and save it with these decisions per book."""
        plan = plan or self.export()
        for key, book in plan["books"].items():
            book["rest"] = rest
            book["decisions"] = decisions.get(int(key), {})
        self.plan_path.write_text(json.dumps(plan))
        return plan

    def preview(self, *args, expect=0):
        code, out, err = self.cli("--plan", self.plan_path, "--format", "json", *args)
        self.assertEqual(code, expect, err or out)
        return json.loads(out)

    def apply(self, plan_id=None, *, expect=0):
        plan_id = plan_id or self.preview()["plan_id"]
        return self.preview(
            *("--apply", "--expect", plan_id, "--backup-dir", self.backups),
            expect=expect,
        )

    def refused(self, code, **options):
        """The plan is refused with this code and the library is untouched."""
        before = self.library_bytes()
        error = self.preview(**options)["error"]
        self.assertEqual(error["code"], code, error)
        self.assertEqual(self.library_bytes(), before)
        return error

    def library_bytes(self):
        return {
            str(p): p.read_bytes()
            for p in Path(self.db_path).parent.rglob("*")
            if p.is_file()
        }

    def receipt(self):
        return acquisition.load_receipt(acquisition.receipt_path(self.manifest))

    def values(self, book_id):
        with CalibreDB(self.db_path) as db:
            return curation._values(db, book_id, curation._columns(db))


class TestExport(CurationCase):
    def test_the_template_holds_current_values_and_no_decisions(self):
        plan = self.export()
        self.assertEqual(set(plan["books"]), {"1", "2"})
        self.assertEqual(plan["original"]["1"]["values"]["tags"], ["Old"])
        self.assertEqual(plan["columns"]["#audience"], "list")
        self.assertNotIn("#reading_status", plan["columns"])
        self.assertNotIn("reading_status", self.plan_path.read_text())
        self.assertEqual(
            plan["books"]["1"], {"title": "One", "decisions": {}, "rest": None}
        )

    def test_an_unfilled_template_is_refused(self):
        self.export()
        error = self.refused("undecided", expect=2)
        self.assertIn('"rest"', error["message"])


class TestPreviewAndApply(CurationCase):
    def test_every_field_can_be_set(self):
        cover = self.root / "new.jpg"
        cover.write_bytes(JPEG)
        values = {
            "title": "New Title",
            "authors": ["Ann Author", "Bo Writer"],
            "publisher": "A Press",
            "pubdate": "2020-02-03",
            "series": "Saga",
            "series_index": 2.5,
            "tags": ["Fresh", "Other"],
            "languages": ["eng", "fra"],
            "comments": "<p>About it.</p>",
            "identifiers": {"isbn": "9780306406157", "lccn": "12345"},
            "cover": {
                "path": str(cover),
                "sha256": hashlib.sha256(JPEG).hexdigest(),
            },
            "#audience": ["Adult"],
            "#shelf": "A3",
            "#owned": False,
            "#copies": 0,
            "#stars": 3.5,
            "#bought": "2024-05-06",
            "#saga": {"name": "Cycle", "index": 0},
        }
        decisions = {k: {"action": "set", "value": v} for k, v in values.items()}
        decisions["identifiers"]["note"] = "copyright page"
        self.fill({1: decisions})
        before = self.library_bytes()
        shown = self.preview()
        self.assertEqual(self.library_bytes(), before)
        self.assertEqual(shown["counts"]["set"], len(values))
        done = self.apply(shown["plan_id"])
        self.assertEqual(done["status"], "applied")
        self.assertTrue(done["validator_clean"])
        now = self.values(1)
        for name, value in values.items():
            if name == "cover":
                value = {"sha256": value["sha256"], "size": len(JPEG)}
            with self.subTest(name):
                if name in ("pubdate", "#bought"):
                    self.assertTrue(str(now[name]).startswith(value), now[name])
                else:
                    self.assertEqual(now[name], value)
        observed = {row["field"]: row["observed"] for row in done["changes"]}
        self.assertEqual(observed, {name: now[name] for name in values})
        entry = next(e for e in self.receipt()["history"] if e["phase"] == "curation")
        self.assertEqual(entry["plan_id"], shown["plan_id"])
        self.assertEqual(
            entry["decisions"]["1"]["identifiers"]["note"], "copyright page"
        )
        self.assertEqual(entry["decisions"]["2"]["tags"], {"action": "keep"})

    def test_every_clearable_field_can_be_cleared(self):
        self.test_every_field_can_be_set()
        names = [n for n in self.values(1) if n not in curation._REQUIRED]
        self.fill({1: {name: {"action": "clear"} for name in names}})
        self.apply()
        now = self.values(1)
        self.assertEqual({n: v for n, v in now.items() if n in names and v}, {})
        self.assertNotIn("@cover", self.receipt()["books"]["1.epub"]["artifacts"])
        self.assertEqual(now["title"], "New Title")

    def test_a_new_series_keeps_the_index(self):
        with WritableCalibreDB(self.db_path) as db:
            db.set_series(1, "First", 4)
        self.fill({1: {"series": {"action": "set", "value": "Second"}}})
        self.apply()
        self.assertEqual(self.values(1)["series_index"], 4)

    def test_already_tagged_books_are_included(self):
        self.fill({1: {"tags": {"action": "set", "value": ["New"]}}})
        self.apply()
        self.assertEqual(self.values(1)["tags"], ["New"])

    def test_the_review_table_shows_changes_and_deferrals(self):
        self.fill(
            {
                1: {"tags": {"action": "set", "value": ["New"], "note": "genre"}},
                2: {"publisher": {"action": "defer", "note": "ask"}},
            }
        )
        code, out, _err = self.cli("--plan", self.plan_path)
        self.assertEqual(code, 0)
        for text in ('now: ["Old"]', 'new: ["New"]', "why: genre", "book 2: publisher"):
            self.assertIn(text, out)
        self.assertIn("--expect", out)

    def test_deferred_and_kept_decisions_come_back_in_the_next_export(self):
        self.fill({2: {"publisher": {"action": "defer", "note": "ask"}}})
        self.apply()
        plan = self.export()
        self.assertEqual(plan["books"]["1"]["rest"], "keep")
        self.assertEqual(
            plan["books"]["2"]["decisions"],
            {"publisher": {"action": "defer", "note": "ask"}},
        )


class TestRefusals(CurationCase):
    def decide(self, name, decision, **options):
        self.fill({1: {name: decision}}, **options)

    def test_apply_needs_the_reviewed_plan_id(self):
        self.decide("tags", {"action": "set", "value": ["New"]})
        code, _out, err = self.cli(
            "--plan", self.plan_path, "--apply", "--backup-dir", self.backups
        )
        self.assertEqual(code, 2)
        self.assertIn("--expect", err)
        plan_id = self.preview()["plan_id"]
        self.decide("tags", {"action": "set", "value": ["Other"]})
        self.assertEqual(
            self.apply(plan_id, expect=1)["error"]["code"], "plan_id_mismatch"
        )
        self.assertEqual(self.values(1)["tags"], ["Old"])

    def test_scope_and_identity(self):
        plan = self.export()
        for change, code, rc in (
            (lambda p: p["books"].pop("2"), "missing_ids", 2),
            (lambda p: p["books"].update({"3": p["books"]["1"]}), "extra_ids", 2),
            (lambda p: p.update(approval="0" * 64), "wrong_batch", 2),
            (lambda p: p.update(library="other"), "wrong_batch", 2),
            (lambda p: p.update(surprise=1), "invalid_plan", 2),
            (lambda p: p["original"]["1"].update(uuid="other"), "stale", 1),
            (
                lambda p: p["original"]["1"]["values"].update(title="Was"),
                "stale",
                1,
            ),
            (lambda p: p["columns"].pop("#shelf"), "stale", 1),
        ):
            with self.subTest(code):
                self.fill({}, plan=json.loads(json.dumps(plan)))
                data = json.loads(self.plan_path.read_text())
                change(data)
                self.plan_path.write_text(json.dumps(data))
                self.refused(code, expect=rc)

    def test_a_library_change_after_the_export_is_stale(self):
        self.decide("publisher", {"action": "set", "value": "Press"})
        with WritableCalibreDB(self.db_path) as db:
            db.set_tags(2, ["Changed"])
        self.assertEqual(self.refused("stale", expect=1)["books"], [2])

    def test_malformed_decisions(self):
        cover = self.root / "c.jpg"
        cover.write_bytes(JPEG)
        for name, decision, code in (
            ("nope", {"action": "keep"}, "unknown_field"),
            ("#nope", {"action": "keep"}, "unknown_field"),
            ("#reading_status", {"action": "keep"}, "forbidden_field"),
            ("status", {"action": "set", "value": "x"}, "forbidden_field"),
            ("date_read", {"action": "clear"}, "forbidden_field"),
            ("tags", {"action": "replace"}, "invalid_plan"),
            ("tags", ["New"], "invalid_plan"),
            ("tags", {"action": "keep", "value": ["x"]}, "invalid_plan"),
            ("tags", {"action": "set"}, "invalid_value"),
            ("tags", {"action": "set", "value": "New"}, "invalid_value"),
            ("tags", {"action": "set", "value": []}, "invalid_value"),
            ("tags", {"action": "set", "value": ["a, b"]}, "invalid_value"),
            ("title", {"action": "clear"}, "invalid_value"),
            ("title", {"action": "set", "value": 5}, "invalid_value"),
            ("pubdate", {"action": "set", "value": "soon"}, "invalid_value"),
            ("series_index", {"action": "set", "value": True}, "invalid_value"),
            ("comments", {"action": "set", "value": " "}, "invalid_value"),
            (
                "identifiers",
                {"action": "set", "value": {"isbn": "9780306406158"}},
                "invalid_value",
            ),
            ("identifiers", {"action": "set", "value": {"ISBN": "x"}}, "invalid_value"),
            ("#owned", {"action": "set", "value": "yes"}, "invalid_value"),
            ("#copies", {"action": "set", "value": 1.5}, "invalid_value"),
            ("#copies", {"action": "set", "value": True}, "invalid_value"),
            ("#stars", {"action": "set", "value": 9}, "invalid_value"),
            ("#audience", {"action": "set", "value": "Adult"}, "invalid_value"),
            ("#saga", {"action": "set", "value": "Cycle"}, "invalid_value"),
            ("#bought", {"action": "set", "value": "today"}, "invalid_value"),
            (
                "cover",
                {"action": "set", "value": {"path": str(cover), "sha256": "0" * 64}},
                "cover_mismatch",
            ),
            (
                "cover",
                {"action": "set", "value": {"path": "c.jpg", "sha256": "0" * 64}},
                "invalid_value",
            ),
        ):
            with self.subTest(name=name, decision=decision):
                self.decide(name, decision)
                self.refused(code, expect=2)

    def test_a_shared_name_cannot_be_respelled(self):
        self.decide("tags", {"action": "set", "value": ["shared"]})
        self.assertEqual(self.refused("cascade", expect=2)["books"], [3])
        with WritableCalibreDB(self.db_path) as db:
            db.set_tags(3, [])
            db.set_tags(2, ["Pair"])
        self.decide("tags", {"action": "set", "value": ["pair"]})
        self.assertEqual(self.refused("cascade", expect=2)["books"], [2])

    def test_flags_that_do_not_combine(self):
        for argv in (
            ("--export-plan", self.plan_path, "--plan", self.plan_path),
            ("--export-plan", self.plan_path, "--apply"),
            ("--plan", self.plan_path, "--answer-file", self.plan_path),
            ("--expect", "abc", "--backup-dir", self.backups),
        ):
            with self.subTest(argv):
                self.assertEqual(self.cli(*argv)[0], 2)

    def test_a_failed_write_keeps_nothing(self):
        self.decide("tags", {"action": "set", "value": ["New"]})
        plan_id = self.preview()["plan_id"]
        with mock.patch.object(
            acquisition, "catalogue_change", side_effect=ValueError("unexpected")
        ):
            self.assertEqual(self.apply(plan_id, expect=1)["error"]["code"], "refused")
        self.assertEqual(self.values(1)["tags"], ["Old"])
        phases = [row["phase"] for row in self.receipt()["history"]]
        self.assertNotIn("curation", phases)


class TestInterruption(CurationCase):
    def setUp(self):
        super().setUp()
        cover = self.root / "new.jpg"
        cover.write_bytes(JPEG)
        value = {"path": str(cover), "sha256": hashlib.sha256(JPEG).hexdigest()}
        self.fill(
            {
                1: {
                    "tags": {"action": "set", "value": ["New"]},
                    "cover": {"action": "set", "value": value},
                }
            }
        )
        self.plan_id = self.preview()["plan_id"]

    def stop_at(self, target):
        with mock.patch(target, side_effect=KeyboardInterrupt):
            self.interrupted()
        self.assertIn("pending", self.receipt())

    def interrupted(self):
        argv = ("--plan", self.plan_path, "--apply", "--expect", self.plan_id)
        self.assertEqual(self.cli(*argv, "--backup-dir", self.backups)[0], 130)

    def test_a_stop_after_the_commit_is_recorded_on_the_next_run(self):
        self.stop_at("cquarry_cli.run_phases.curation.commit")
        self.assertEqual(self.values(1)["tags"], ["New"])
        self.fill({})
        self.apply()
        receipt = self.receipt()
        self.assertNotIn("pending", receipt)
        entries = [e for e in receipt["history"] if e["phase"] == "curation"]
        self.assertEqual(entries[0]["plan_id"], self.plan_id)
        self.assertEqual(entries[0]["decisions"]["1"]["tags"]["observed"], ["New"])
        self.assertEqual(
            receipt["books"]["1.epub"]["artifacts"]["@cover"]["size"], len(JPEG)
        )

    def test_a_stop_before_the_commit_is_dropped(self):
        real = curation.prepare

        def prepare(*args):
            real(*args)
            acquisition.save_receipt(acquisition.receipt_path(self.manifest), args[0])
            raise KeyboardInterrupt

        with mock.patch.object(curation, "prepare", side_effect=prepare):
            self.interrupted()
        self.assertIn("pending", self.receipt())
        self.assertEqual(self.values(1)["tags"], ["Old"])
        self.apply(self.plan_id)
        self.assertEqual(self.values(1)["tags"], ["New"])

    def test_a_library_that_moved_on_is_not_guessed_at(self):
        self.stop_at("cquarry_cli.run_phases.curation.commit")
        with closing(sqlite3.connect(self.db_path)) as con, con:
            con.execute("UPDATE books SET pubdate='1999-01-01' WHERE id=3")
        code, _out, err = self.cli("--export-plan", self.plan_path)
        self.assertEqual(code, 0, err)
        self.assertIn("interrupted", err)
        plan = json.loads(self.plan_path.read_text())
        self.assertIsNone(plan["books"]["1"]["rest"])
        self.fill({})
        self.apply()
        phases = [e["phase"] for e in self.receipt()["history"]]
        self.assertIn("curation-interrupted", phases)


if __name__ == "__main__":
    unittest.main()
