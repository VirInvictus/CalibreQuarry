"""The menu's intake batches (#381)."""

import json
import unittest
from unittest import mock

from _menu import Script, pick
from test_batch_status import StatusCase
from cquarry.db import CalibreDB

from cquarry_cli import acquisition, manifest, tui, tui_batches
from cquarry_cli.run_phases import curation, review


class BatchCase(StatusCase):
    FORMATS = ("EPUB", "EPUB", "EPUB")

    def menu(self, *answers):
        """The main menu's Intake Batches, from first to last answer."""
        with CalibreDB(self.db_path) as db:
            return Script(*answers).run(tui_batches.browse, db, self.db_path)

    def saved(self):
        with open(self.manifest) as stream:
            return json.load(stream)

    def undecided(self, *, sign=False):
        """Two files with one open question each."""
        man = self.entries()
        one, two = man["files"]
        one["verdict"], two["verdict"] = "duplicate_refused", "needs_decision"
        one["duplicate_of"] = 3
        manifest.add_decision(
            man, "duplicate", file=one["path"], detail="matched book 3"
        )
        manifest.add_decision(
            man, "manual_repair", file=two["path"], detail="odd cover"
        )
        manifest.approve_from_verdicts(man)
        if sign:
            manifest.sign(man)
        manifest.save(man, self.manifest)
        return one["path"], two["path"]


class TestReview(BatchCase):
    def test_accepting_and_leaving_out(self):
        one, two = self.undecided()
        text = self.menu(
            pick("pending"), pick("Review the files"), "v 1", "a 1", "r 2", "c",
            "yes", "q", "q",
        )  # fmt: skip
        self.assertIn("odd cover", text)
        man = self.saved()
        self.assertEqual(man["approved_for_import"], [two])
        self.assertEqual(
            [f["verdict"] for f in man["files"]],
            ["duplicate_refused", "approved_for_import"],
        )
        self.assertEqual(
            [(s["file"], s["kind"], s["choice"]) for s in man["settled"]],
            [(two, "manual_repair", "accept")],
        )
        self.assertEqual([d["file"] for d in man["decisions_needed"]], [one])
        self.assertFalse(man["signed"])

    def test_leaving_the_screen_changes_nothing(self):
        self.undecided()
        before = self.snapshot()
        for answers in (("a 1", "q"), ("a 1", "c", "no"), ("a 1", "c", ""), ("c",)):
            with self.subTest(answers):
                text = self.menu(
                    pick("pending"), pick("Review the files"), *answers, "q", "q"
                )
                self.assertIn("Nothing was changed", text)
        self.assertEqual(
            {k: v for k, v in self.snapshot().items() if "cq-lock" not in k}, before
        )

    def test_unsigned_files_offer_no_import(self):
        self.undecided()
        batch = tui_batches._Batch(self.db_path, self.manifest, None)
        labels = [label for label, _run in batch.actions()]
        self.assertEqual(labels, ["Status", "Books", "Review the files"])
        self.reviewed(sign=False)
        batch.stale = True
        labels = [label for label, _run in batch.actions()]
        self.assertEqual(labels[2:], ["Review the files", "Sign the manifest"])

    def test_a_change_removes_the_signature(self):
        self.reviewed()
        man, digest = review.load(self.manifest)
        path = man["files"][0]["path"]
        new, lines = review.settle(man, {path: "reject"})
        self.assertIn("sign the manifest again", lines[-1])
        review.save(self.manifest, new, digest)
        self.assertFalse(self.saved()["signed"])
        self.assertTrue(man["signed"])
        with self.assertRaisesRegex(ValueError, "changed while"):
            review.save(self.manifest, new, digest)
        same, lines = review.settle(new, {path: "reject"})
        self.assertEqual((same["files"], lines), (new["files"], []))

    def test_files_that_cannot_be_accepted(self):
        one, two = self.undecided()
        man, _digest = review.load(self.manifest)
        with open(two, "ab") as stream:
            stream.write(b"changed")
        with self.assertRaisesRegex(ValueError, "changed since phase 1"):
            review.settle(man, {two: "accept"})
        man["files"][0]["verdict"] = "quarantined"
        with self.assertRaisesRegex(ValueError, "quarantined"):
            review.settle(man, {one: "accept"})
        with self.assertRaises(ValueError):
            review.settle(man, {"/elsewhere": "accept"})
        new, _lines = review.settle(man, {one: "reject"})
        self.assertEqual(new["files"][0]["verdict"], "quarantined")
        self.assertNotIn(one, [d["file"] for d in manifest.open_decisions(new)])

    def test_a_repair_that_removes_content_keeps_its_consent(self):
        man = self.entries()
        row = man["files"][0]
        row["lossy"] = {
            "flagged": True,
            "repairs": [{"summary": "strip", "lossy": True, "applied": False}],
        }
        manifest.add_decision(man, "lossy_consent", file=row["path"], detail="strip")
        manifest.save(man, self.manifest)
        new, _lines = review.settle(man, {row["path"]: "accept"})
        self.assertEqual(new["decisions_needed"][0]["resolution"], "apply")
        self.assertEqual(manifest.open_decisions(new), [])
        new, _lines = review.settle(new, {row["path"]: "reject"})
        self.assertEqual(new["decisions_needed"], [])
        self.assertNotIn("resolution", new["settled"][0])

    def test_settled_decisions_are_sealed(self):
        self.undecided()
        man, digest = review.load(self.manifest)
        new, _ = review.settle(man, {man["files"][1]["path"]: "accept"})
        manifest.sign(new)
        self.assertTrue(manifest.verify_seal(new))
        new["settled"][0]["choice"] = "reject"
        self.assertFalse(manifest.verify_seal(new))
        new["settled"] = "x"
        self.assertIn("settled must be a list of objects", manifest.validate(new))

    def test_an_imported_batch_is_not_reviewed_again(self):
        self.imported()
        man, digest = review.load(self.manifest)
        with self.assertRaisesRegex(ValueError, "already imported"):
            review.save(self.manifest, man, digest)


class TestStages(BatchCase):
    def test_signing_needs_a_yes(self):
        self.reviewed(sign=False)
        text = self.menu(pick("pending"), pick("Sign the manifest"), "", "q", "q")
        self.assertIn("Not signed", text)
        self.assertIn("Book 1", text)
        self.assertFalse(self.saved()["signed"])
        self.menu(pick("pending"), pick("Sign the manifest"), "y", "q", "q")
        self.assertTrue(self.saved()["signed"])
        self.assertEqual(manifest.validate(self.saved()), [])

    def test_import_runs_the_command_it_shows(self):
        self.reviewed()
        with mock.patch("cquarry_cli.run.run_phase2", return_value=0) as phase2:
            text = self.menu(
                pick("pending"), pick("Import the books"), "", str(self.backups), "no",
                pick("Import the books"), "", str(self.backups), "yes", "q", "q",
            )  # fmt: skip
        self.assertEqual(phase2.call_count, 1)
        self.assertTrue(phase2.call_args.kwargs["no_download"])
        self.assertIn("Nothing was imported", text)
        self.assertIn("run phase2 --manifest", text)

    def test_a_refused_command_reports_its_exit_code(self):
        self.reviewed()
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=True):
            text = self.menu(
                pick("pending"), pick("Import the books"), "", str(self.backups),
                "yes", "q", "q",
            )  # fmt: skip
        self.assertRegex(text, r"Exit code [12]")
        self.assertFalse(acquisition.receipt_path(self.manifest).exists())

    def test_the_status_page_is_the_command_s_own(self):
        self.undecided()
        _code, out, _err = self.cli("status", "--manifest", self.manifest)
        text = self.menu(pick("pending"), pick("Status"), "q", "q")
        self.assertIn(out.strip(), text)
        found = self.status()
        batch = tui_batches._Batch(self.db_path, self.manifest, None)
        batch.refresh()
        self.assertEqual(batch.found["stages"], found["stages"])
        self.assertIn(found["state"], batch.title())

    def test_a_damaged_receipt_offers_only_a_look(self):
        self.imported()
        path = acquisition.receipt_path(self.manifest)
        path.write_text(path.read_text().replace('"history"', '"histury"'))
        batch = tui_batches._Batch(self.db_path, self.manifest, None)
        self.assertEqual([label for label, _ in batch.actions()], ["Status", "Books"])
        self.assertIn("failed", batch.title())

    def test_other_files_are_refused(self):
        path = self.root / "other.json"
        path.write_text("[]")
        text = self.menu(pick("Open a file"), str(path), "q")
        self.assertIn("Can't read", text)
        path.write_text("{}")
        text = self.menu(pick("Open a file"), str(path), "q")
        self.assertIn("can't be used", text)

    def test_a_folder_starts_phase_1(self):
        folder = self.root / "downloads"
        folder.mkdir()

        def phase1(directory, *_args, **_kwargs):
            self.assertEqual(directory, str(folder))
            self.reviewed(sign=False)
            return 0

        with mock.patch("cquarry_cli.run.run_phase1", side_effect=phase1) as run:
            self.menu(pick("Open a file"), str(folder), "no", "q")
            run.assert_not_called()
            text = self.menu(pick("Open a file"), str(folder), "yes", "q", "q")
        self.assertIn("Sign the manifest", text)


class TestCuration(BatchCase):
    def setUp(self):
        super().setUp()
        self.imported()
        self.plan = str(self.root / "plan.json")

    def data(self):
        with open(self.plan) as stream:
            return json.load(stream)

    def test_a_plan_from_export_to_apply(self):
        text = self.menu(
            pick("pending"), pick("Decide the metadata"), self.plan,
            pick("Preview and apply"),
            pick("OPEN: One"), pick("tags"), pick("Set a new value"), "Food, Travel", "seen",
            pick("publisher"), pick("Clear it"), "", "q",
            pick("Go through every book"), "a 1", "d 2", "c",
            pick("Preview and apply"), str(self.backups), "no",
            pick("Preview and apply"), str(self.backups), "yes",
            "q", "q",
        )  # fmt: skip
        self.assertIn("The plan isn't ready", text)
        self.assertIn("Nothing was written", text)
        self.assertIn("[1 set, 1 cleared, ", text)
        with CalibreDB(self.db_path) as db:
            self.assertEqual(sorted(db.get_book(1)["tags"]), ["Food", "Travel"])
        books = self.data()["books"]
        self.assertEqual(
            books["1"]["decisions"]["tags"],
            {"action": "set", "value": ["Food", "Travel"], "note": "seen"},
        )
        self.assertEqual(books["2"]["rest"], "defer")
        receipt = acquisition.load_receipt(acquisition.receipt_path(self.manifest))
        decided = acquisition.recorded_decisions(receipt)
        self.assertEqual(decided["1"]["tags"]["note"], "seen")
        self.assertEqual(decided["2"]["tags"]["action"], "defer")

    def test_an_unfinished_plan_is_continued(self):
        leave = pick("pending"), pick("Decide the metadata"), self.plan
        self.menu(
            *leave, pick("OPEN: Two"), pick("Keep everything"), "q", "q", "q", "q"
        )
        self.assertEqual(self.data()["books"]["2"]["rest"], "keep")
        text = self.menu(*leave, "q", "q", "q")
        self.assertIn("done: Two", text)
        with open(self.plan, "w") as stream:
            stream.write('{"schema": "curation-plan/1"}')
        self.assertIn("damaged", self.menu(*leave, "q", "q"))

    def test_the_library_changing_makes_the_plan_stale(self):
        self.menu(
            pick("pending"), pick("Decide the metadata"), self.plan,
            pick("Go through every book"), "A", "c", "q", "q", "q",
        )  # fmt: skip
        from cquarry.write import WritableCalibreDB

        with WritableCalibreDB(self.db_path) as db:
            db.set_publisher(1, "Someone")
        with self.assertRaises(curation.PlanError):
            curation.check_plan(self.manifest, self.db_path, self.plan)
        text = self.menu(
            pick("pending"), pick("Decide the metadata"), self.plan,
            pick("Preview and apply"), "q", "q", "q",
        )  # fmt: skip
        self.assertIn("isn't ready", text)

    def test_values_read_back_as_they_are_shown(self):
        for name, kind, value in (
            ("title", None, "A: B"),
            ("authors", None, ["Ann A", "Bo B"]),
            ("tags", None, ["Food", "Far Away"]),
            ("identifiers", None, {"doi": "10.1/x:y", "isbn": "9780306406157"}),
            ("series_index", None, 2.5),
            ("#n", "int", 3),
            ("#b", "bool", False),
            ("#s", "series", {"name": "Saga [old]", "index": 2}),
            ("#l", "list", ["a", "b"]),
        ):
            with self.subTest(name):
                text = tui_batches.to_text(name, kind, value)
                self.assertEqual(tui_batches.from_text(name, kind, text), value)
        for name, kind, text in (
            ("title", None, "  "),
            ("identifiers", None, "9780306406157"),
            ("cover", None, "/nowhere.jpg"),
            ("series_index", None, "nan"),
            ("#s", "series", "Saga"),
            ("#b", "bool", "maybe"),
            ("#n", "int", "2.5"),
        ):
            with self.subTest(text), self.assertRaises(ValueError):
                tui_batches.from_text(name, kind, text)

    def test_remaining_stages_and_a_wrong_answer(self):
        self.exits["reconcile"] = 1
        text = self.menu(
            pick("pending"), pick("Decide the metadata"), self.plan,
            pick("Go through every book"), "A", "c",
            pick("Preview and apply"), str(self.backups), "yes", "q", "q",
        )  # fmt: skip
        self.assertIn("Exit code", text)
        self.calls.clear()
        self.exits["reconcile"] = 0
        text = self.menu(
            pick("failed"), pick("Run the remaining stages"), str(self.backups),
            "yesterday", "q", "q",
        )  # fmt: skip
        self.assertEqual(self.calls, [])
        self.assertIn("Nothing was changed", text)
        self.menu(
            pick("failed"), pick("Run the remaining stages"), str(self.backups), "y",
            "q", "q",
        )  # fmt: skip
        self.assertEqual({name for name, _ in self.calls}, {"reconcile", "validation"})


class TestMenuEntry(unittest.TestCase):
    def test_the_main_menu_has_both_workflows(self):
        sections = dict(tui._menu_sections())
        self.assertEqual(sections["Workflows"], ["Intake Batches", "Plugins"])


if __name__ == "__main__":
    unittest.main()
