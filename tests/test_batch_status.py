"""``run status`` and ``run phase3 --resume`` (#379)."""

import contextlib
import io
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from _fixtures import build_library, seed_acquisition_receipt
from cquarry.write import WritableCalibreDB

from cquarry_cli import acquisition, manifest
from cquarry_cli.backups import make_backup
from cquarry_cli.cli import main
from cquarry_cli.intake import stage
from cquarry_cli.intake.common import capture
from cquarry_cli.run_phases import checkpoints


def result(code=0, stdout="", stderr=""):
    return subprocess.CompletedProcess([], code, stdout, stderr)


class StatusCase(unittest.TestCase):
    """A two-book batch, seen before or after its import."""

    FORMATS = ("EPUB", "EPUB", "EPUB")

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.library = self.root / "library"
        self.manifests = self.library / ".agents" / "manifests"
        self.manifests.mkdir(parents=True)
        self.db_path = str(self.library / "metadata.db")
        self.manifest = str(self.manifests / "2026-01-02-batch.json")
        self.backups = self.root / "backups"
        self.backups.mkdir()
        self.versions = {"tool": "1"}
        self.calls = []
        self.exits = {"bindery": 0, "reconcile": 0}
        self.stdout = {}
        self.validator = result()
        build_library(
            self.db_path,
            [
                {
                    "book_id": n,
                    "title": title,
                    "languages": ["eng"],
                    "formats": [(self.FORMATS[n - 1], title, 7)],
                }
                for n, title in ((1, "One"), (2, "Two"), (3, "Elsewhere"))
            ],
        )
        for target in (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("cquarry_cli.run.shutil.which", return_value="/bin/bindery"),
            mock.patch("cquarry_cli.run._run", side_effect=self.bindery),
            mock.patch("cquarry_cli.run.capture", side_effect=self.tool),
            mock.patch.object(
                checkpoints, "tools", side_effect=lambda _s: dict(self.versions)
            ),
        ):
            self.enterContext(target)

    def bindery(self, argv, **_kwargs):
        # The ids value, not the argv tail: since 5.27.0 the stage also
        # passes --json, so the tail is the report path (#548).
        self.calls.append(("bindery", argv[argv.index("--ids") + 1]))
        return result(self.exits["bindery"], stderr="bindery said")

    def tool(self, function, argv):
        if function.__module__.endswith("validate_metadata"):
            if "--format" in argv:
                return capture(function, argv)
            self.calls.append(("validation", ""))
            return self.validator
        self.calls.append(("reconcile", argv[argv.index("--id") + 1]))
        for path in sorted(self.library.rglob("*.epub")):
            if "Elsewhere" not in path.name:
                path.write_bytes(b"embedded " + path.read_bytes()[-7:])
        return result(self.exits["reconcile"], self.stdout.get("reconcile", ""))

    def entries(self, *, stamps=None, printed=()):
        man = manifest.new_manifest(str(self.root))
        for number in (1, 2):
            source = self.root / (
                f"download-{number}.{self.FORMATS[number - 1].lower()}"
            )
            source.write_bytes(b"fixture")
            entry = manifest.new_file_entry(str(source))
            entry["stamps"] = {"title": f"Book {number}", **(stamps or {})}
            entry["source"] = acquisition.fingerprint(source)
            entry["size"] = entry["source"]["size"]
            entry["verdict"] = "approved_for_import"
            if number <= len(printed):
                entry["checks"]["printed_isbns"] = printed[number - 1]
            manifest.add_file(man, entry)
        manifest.approve_from_verdicts(man)
        return man

    def reviewed(self, *, sign=True, **options):
        man = self.entries(**options)
        if sign:
            manifest.sign(man)
        manifest.save(man, self.manifest)
        return man

    def imported(self, **options):
        man = self.entries(**options)
        with WritableCalibreDB(self.db_path) as db, db.batch():
            for number, entry in enumerate(man["files"], 1):
                entry["import"]["imported_id"] = number
                if isbn := entry["stamps"].get("isbn"):
                    db.set_identifier(number, "isbn", isbn)
        seed_acquisition_receipt(self.db_path, self.manifest, man)
        return man

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["run", *map(str, args)])
        return code, out.getvalue(), err.getvalue()

    def status(self, *args, expect=0, manifest=True):
        before = self.snapshot()
        argv = ["status", "--format", "json", *args]
        if manifest:
            argv += ["--manifest", self.manifest]
        code, out, err = self.cli(*argv)
        self.assertEqual(code, expect, err or out)
        self.assertEqual(self.snapshot(), before)
        return json.loads(out)

    def snapshot(self):
        return {
            str(p): (p.stat().st_mtime_ns, p.read_bytes())
            for p in self.root.rglob("*")
            if p.is_file()
        }

    def stage(self, found, name):
        return next(s for s in found["stages"] if s["stage"] == name)

    def states(self, found):
        return {s["stage"]: s["state"] for s in found["stages"]}

    def phase3(self, *args, expect=0):
        self.calls = []
        code, out, err = self.cli(
            *("phase3", "--manifest", self.manifest, "--db", self.db_path),
            *("--backup-dir", self.backups, *args),
        )
        self.assertEqual(code, expect, out + err)
        return out + err

    def curate(self, choices=None, *, rest="keep", expect=0):
        plan_path = self.root / "plan.json"
        base = ("phase3", "--manifest", self.manifest, "--db", self.db_path)
        self.assertEqual(self.cli(*base, "--export-plan", plan_path)[0], 0)
        plan = json.loads(plan_path.read_text())
        for key, book in plan["books"].items():
            book["rest"] = rest
            book["decisions"] = (choices or {}).get(int(key), {})
        plan_path.write_text(json.dumps(plan))
        _code, out, _err = self.cli(*base, "--plan", plan_path, "--format", "json")
        plan_id = json.loads(out)["plan_id"]
        self.phase3(
            *("--plan", plan_path, "--apply", "--expect", plan_id), expect=expect
        )

    def receipt(self):
        return acquisition.load_receipt(acquisition.receipt_path(self.manifest))


class TestBeforeTheImport(StatusCase):
    def test_unsigned_then_signed(self):
        self.reviewed(sign=False)
        found = self.status()
        self.assertEqual(found["state"], "pending")
        self.assertEqual(found["next"]["stage"], "approval")
        self.assertIn("run sign", found["next"]["command"])
        self.reviewed()
        found = self.status()
        self.assertEqual(found["next"]["stage"], "import")
        self.assertIn("run phase2", found["next"]["command"])
        self.assertIn(self.manifest, found["next"]["command"])

    def test_a_printed_isbn_is_counted_apart_from_none(self):
        """#578: 45 of 57 books printed an ISBN that nobody had stamped."""
        isbns = [
            {"label": "ISBN", "raw": "978-0-306-40615-7"},
            {"label": "eISBN", "raw": "9780786970063"},
        ]
        man = self.reviewed(printed=(isbns, []))
        found = self.status()
        evidence = self.stage(found, "evidence")
        self.assertEqual(evidence["state"], "deferred")
        self.assertEqual(
            evidence["summary"],
            "1 printing an ISBN, not stamped, 1 without an ISBN, undecided",
        )
        self.assertEqual(
            evidence["printed_not_stamped"],
            [
                {
                    "file": man["files"][0]["path"],
                    "isbns": ["978-0-306-40615-7", "9780786970063"],
                    "state": "deferred",
                }
            ],
        )
        # It doesn't hold up the import.
        self.assertEqual(found["next"]["stage"], "import")
        _code, out, _err = self.cli("status", "--manifest", self.manifest)
        self.assertIn("1 printing an ISBN, not stamped", out)

    def test_a_manifest_from_before_the_check_says_unknown(self):
        self.reviewed()
        evidence = self.stage(self.status(), "evidence")
        self.assertEqual(
            evidence["summary"],
            "2 without an ISBN, undecided (printed ISBN unknown)",
        )
        self.assertNotIn("printed_not_stamped", evidence)

    def test_a_manifest_edited_into_another_shape_is_still_read(self):
        self.reviewed(printed=("978", ["978", None]))
        evidence = self.stage(self.status(), "evidence")
        self.assertEqual(
            evidence["summary"],
            "1 without an ISBN, undecided, "
            "1 without an ISBN, undecided (printed ISBN unknown)",
        )

    def test_open_decisions_come_before_signing(self):
        man = self.entries()
        path = man["files"][0]["path"]
        manifest.add_decision(man, "investigate", file=path, detail="odd title page")
        manifest.save(man, self.manifest)
        found = self.status()
        self.assertEqual(found["next"]["stage"], "vetting")
        self.assertEqual(
            self.stage(found, "vetting")["decisions"][0]["detail"], "odd title page"
        )
        self.assertNotIn("next", self.stage(found, "approval"))

    def test_an_edit_after_signing_breaks_the_seal(self):
        man = self.reviewed()
        man["files"][0]["stamps"]["title"] = "Edited"
        Path(self.manifest).write_text(json.dumps(man))
        found = self.status(expect=1)
        self.assertEqual(self.states(found)["approval"], "failed")
        self.assertNotIn("next", self.stage(found, "import"))

    def test_a_download_that_changed_since_the_review(self):
        man = self.reviewed()
        Path(man["files"][1]["path"]).write_bytes(b"other")
        found = self.status(expect=1)
        self.assertEqual(self.states(found)["approval"], "failed")
        self.assertIn("run phase1", found["next"]["command"])
        self.assertEqual([b["state"] for b in found["books"]], ["deferred", "failed"])

    def test_files_left_out_on_purpose_do_not_hold_the_batch(self):
        man = self.entries()
        man["files"][0]["verdict"] = "duplicate_refused"
        man["files"][0]["duplicate_of"] = 3
        manifest.add_decision(man, "duplicate", file=man["files"][0]["path"])
        manifest.approve_from_verdicts(man)
        manifest.sign(man)
        manifest.save(man, self.manifest)
        found = self.status()
        self.assertEqual(self.states(found)["vetting"], "complete")
        self.assertEqual(found["books"][0]["state"], "skipped")
        self.assertEqual(found["books"][0]["duplicate_of"], 3)

    def test_an_unavailable_validator_is_unknown_not_clean(self):
        man = self.entries()
        for entry in man["files"]:
            entry["checks"]["bindery"] = "unavailable"
        manifest.save(man, self.manifest)
        self.assertEqual(self.states(self.status(expect=1))["vetting"], "unknown")

    def test_an_earlier_manifest_over_the_same_files(self):
        self.imported()
        earlier, self.manifest = (
            self.manifest,
            str(self.manifests / "2026-01-02-batch-2.json"),
        )
        self.reviewed()
        found = self.status(expect=1)
        self.assertEqual(self.states(found)["vetting"], "failed")
        self.assertIn(earlier, found["next"]["command"])
        listed = self.status("--db", self.db_path, manifest=False)["batches"]
        self.assertEqual(len(listed), 2)


class TestStagedBatch(StatusCase):
    def staged(self):
        downloads = self.root / "downloads"
        downloads.mkdir()
        (downloads / "a.pdf").write_bytes(b"%PDF-1.4\n1\n%%EOF\n")
        (downloads / "b.pdf.part").write_bytes(b"half")
        os.utime(downloads / "a.pdf", (time.time() - 3600,) * 2)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            for argv in (
                ["plan", str(downloads), "--workspace", str(self.root / "work")]
                + ["--output", str(self.root / "p.json")],
                ["apply", str(self.root / "p.json")],
            ):
                # Planning reports the held download with exit 1.
                self.assertEqual(main(["stage", *argv]), int(argv[0] == "plan"))
        return next((self.root / "work").glob("*/receipt.json"))

    def test_before_phase_1(self):
        receipt = self.staged()
        found = self.status("--staged", receipt, manifest=False)
        self.assertEqual(self.states(found)["intake"], "complete")
        self.assertIn(f"run phase1 --staged {receipt}", found["next"]["command"])
        self.assertEqual(
            self.stage(found, "intake")["held"][0]["reason"], "an unfinished download"
        )
        (receipt.parent / stage.FILES_DIR / "a.pdf").write_bytes(b"changed")
        found = self.status("--staged", receipt, manifest=False, expect=1)
        self.assertIn("stage check", found["next"]["command"])

    def test_archiving_is_offered_last_and_is_optional(self):
        receipt = self.staged()
        man = self.entries()
        man["intake"] = {
            "receipt": str(receipt),
            "plan": stage.Batch.open(receipt).data["plan"],
        }
        for number, entry in enumerate(man["files"], 1):
            entry["import"]["imported_id"] = number
        seed_acquisition_receipt(self.db_path, self.manifest, man)
        self.assertEqual(self.status()["next"]["stage"], "curation")
        keep = {"identifiers": {"action": "keep", "note": "none printed"}}
        self.curate({1: keep, 2: keep})
        found = self.status()
        self.assertEqual(found["state"], "accepted")
        self.assertIn("stage archive", found["next"]["command"])
        stage.archive(str(receipt), manifest=None, apply=True)
        self.assertIsNone(self.status()["next"])


class TestAfterTheImport(StatusCase):
    def test_a_whole_batch(self):
        self.imported(stamps={"isbn": "9780306406157"})
        found = self.status()
        self.assertEqual(found["next"]["stage"], "curation")
        self.assertIn("--export-plan", found["next"]["command"])
        self.curate()
        found = self.status()
        self.assertEqual(found["state"], "complete", self.states(found))
        self.assertIsNone(found["next"])
        self.assertEqual({b["state"] for b in found["books"]}, {"complete"})
        self.assertEqual(
            found["evidence"]["import_receipt"]["sha256"],
            acquisition.content(acquisition.receipt_path(self.manifest))["sha256"],
        )
        code, out, _err = self.cli("status", "--manifest", self.manifest)
        self.assertEqual(code, 0)
        self.assertIn("Nothing left to do.", out)

    def test_a_missing_isbn_is_accepted_once_it_is_decided(self):
        self.imported()
        keep = {"identifiers": {"action": "keep", "note": "none printed"}}
        self.curate({1: keep, 2: keep})
        found = self.status()
        self.assertEqual(self.stage(found, "evidence")["state"], "accepted")
        self.assertEqual(found["state"], "accepted")
        one = self.status("--book", "1")["books"]
        self.assertEqual(len(one), 1)
        self.assertIn("none printed", one[0]["stages"]["evidence"]["summary"])

    def test_keeping_an_empty_field_without_a_note_is_not_a_decision(self):
        """#578: `rest: keep` answers every field, this one included."""
        self.imported()
        self.curate({1: {"identifiers": {"action": "keep", "note": "  "}}})
        evidence = self.stage(self.status(), "evidence")
        self.assertEqual(evidence["state"], "deferred")
        self.assertIn("2 without an ISBN, undecided", evidence["summary"])
        (one,) = self.status("--book", "1")["books"]
        self.assertIn("kept empty without a note", one["stages"]["evidence"]["summary"])

    def test_keeping_identifiers_the_library_has_needs_no_note(self):
        from cquarry.write import WritableCalibreDB

        with WritableCalibreDB(self.db_path) as wdb:
            wdb.set_identifier(1, "isbn", "9780306406157")
            wdb.set_identifier(2, "goodreads", "5")
        self.imported()
        self.curate()
        evidence = self.stage(self.status(), "evidence")
        self.assertEqual(
            evidence["summary"], "1 accepted without an ISBN, 1 with an ISBN"
        )

    def test_a_printed_isbn_stays_listed_until_it_is_set(self):
        isbns = [{"label": "eISBN", "raw": "978-0-306-40615-7"}]
        self.imported(printed=(isbns, isbns))
        self.curate({1: {"identifiers": {"action": "keep", "note": "print edition"}}})
        evidence = self.stage(self.status(), "evidence")
        self.assertEqual(
            evidence["summary"],
            "1 printing an ISBN, not stamped, 1 accepted without an ISBN",
        )
        self.assertEqual(
            [row["state"] for row in evidence["printed_not_stamped"]],
            ["accepted", "deferred"],
        )

    def test_setting_other_identifiers_keeps_the_printed_isbn_visible(self):
        printed = [{"label": "EBK", "raw": "9780306406157"}]
        batch = self.imported(printed=(printed, []))
        self.curate(
            {
                1: {"identifiers": {"action": "set", "value": {"lcc": "QA76"}}},
                2: {
                    "identifiers": {"action": "set", "value": {"isbn": "9780140445688"}}
                },
            }
        )
        evidence = self.stage(self.status(), "evidence")
        self.assertEqual(
            evidence["summary"], "1 accepted without an ISBN, 1 with an ISBN"
        )
        self.assertEqual(
            evidence["printed_not_stamped"],
            [
                {
                    "file": batch["files"][0]["path"],
                    "isbns": ["9780306406157"],
                    "state": "accepted",
                }
            ],
        )

    def test_deferred_fields_stay_visible(self):
        self.imported()
        self.curate({2: {"publisher": {"action": "defer"}}})
        found = self.status()
        self.assertEqual(found["state"], "deferred")
        self.assertEqual(
            found["books"][1]["stages"]["curation"]["summary"], "put off: publisher"
        )
        self.assertIsNone(found["next"])

    def test_answer_files_count_as_curated(self):
        self.imported()
        answers = self.root / "answers.json"
        answers.write_text(json.dumps({n: {"tags": ["A"]} for n in (1, 2)}))
        self.phase3("--answer-file", answers)
        self.assertEqual(self.states(self.status())["curation"], "complete")

    def test_a_ready_plan_names_the_apply_command(self):
        self.imported()
        plan_path = self.root / "p.json"
        base = ("phase3", "--manifest", self.manifest, "--db", self.db_path)
        self.cli(*base, "--export-plan", plan_path)
        found = self.status("--plan", plan_path, expect=1)
        self.assertIn("undecided", self.stage(found, "plan")["summary"])
        plan = json.loads(plan_path.read_text())
        for book in plan["books"].values():
            book["rest"] = "keep"
        plan_path.write_text(json.dumps(plan))
        shown = self.stage(self.status("--plan", plan_path), "plan")
        self.assertIn(f"--expect {shown['plan_id']}", shown["next"])

    def test_a_library_file_that_changed_outside_phase_3(self):
        self.imported()
        next(self.library.rglob("One.epub")).write_bytes(b"tampered")
        found = self.status(expect=1)
        self.assertEqual(self.states(found)["import"], "failed")
        self.assertEqual(found["books"][0]["state"], "failed")

    def test_the_wrong_library_and_a_damaged_receipt(self):
        self.imported()
        other = self.root / "other" / "metadata.db"
        other.parent.mkdir()
        build_library(str(other), [{"book_id": 1, "title": "One"}])
        found = self.status("--db", str(other), expect=1)
        self.assertIn(
            "doesn't match the import receipt", self.stage(found, "import")["summary"]
        )
        path = acquisition.receipt_path(self.manifest)
        path.write_text(path.read_text().replace('"book_id": 1', '"book_id": 2'))
        found = self.status(expect=1)
        self.assertIn("integrity", self.stage(found, "import")["summary"])

    def test_problems_in_other_books_are_told_apart(self):
        self.imported()
        self.validator = result(1)
        with WritableCalibreDB(self.db_path) as db:
            db.set_languages(3, [])
        self.curate(expect=1)
        entry = self.stage(self.status(), "validation")
        self.assertEqual(entry["state"], "accepted")
        self.assertIn("1 error(s) in other books", entry["summary"])
        with WritableCalibreDB(self.db_path) as db:
            db.set_languages(2, [])
        self.phase3("--resume", expect=1)
        found = self.status(expect=1)
        self.assertEqual(self.states(found)["validation"], "failed")
        self.assertEqual(found["books"][1]["state"], "failed")
        self.assertNotEqual(found["books"][0]["state"], "failed")

    def test_a_format_limit_is_an_accepted_leftover(self):
        self.imported()
        self.stdout["reconcile"] = "FORMAT-LIMITED (2): the azw3/mobi writer"
        self.curate()
        self.assertEqual(self.states(self.status())["reconcile"], "accepted")

    def test_usage(self):
        self.imported()
        for argv in (
            ("--book", "1"),
            ("--plan", "x"),
            ("--manifest", " "),
            ("--manifest", self.manifest, "--book", "99"),
            ("--manifest", self.root / "missing.json"),
            ("--staged", self.root / "missing.json"),
        ):
            with self.subTest(argv):
                self.assertEqual(self.cli("status", *argv)[0], 2)
        report = self.root / "status.json"
        code, out, _err = self.cli(
            "status",
            "--manifest",
            self.manifest,
            "--format",
            "json",
            "--output",
            report,
        )
        self.assertEqual((code, out), (0, ""))
        self.assertEqual(json.loads(report.read_text())["schema"], "batch-status/1")


class TestResume(StatusCase):
    def ran(self):
        return [name for name, _ids in self.calls]

    def test_nothing_runs_twice(self):
        self.imported()
        self.curate()
        self.assertEqual(self.ran(), ["bindery", "reconcile", "validation"])
        self.phase3("--resume")
        self.assertEqual(self.ran(), ["validation"])
        history = [e["phase"] for e in self.receipt()["history"]]
        self.assertEqual(history.count("curation"), 1)

    def test_only_the_changed_book_runs_again(self):
        self.imported()
        self.curate()
        with WritableCalibreDB(self.db_path) as db:
            db.set_publisher(2, "Press")
        found = self.status()
        self.assertEqual(found["next"]["stage"], "bindery")
        self.assertIn("--resume", found["next"]["command"])
        self.phase3("--resume")
        self.assertEqual(
            self.calls, [("bindery", "2"), ("reconcile", "2"), ("validation", "")]
        )
        self.assertEqual(self.states(self.status())["bindery"], "complete")

    def test_a_failed_stage_runs_again_and_a_finished_one_does_not(self):
        self.imported()
        self.exits["reconcile"] = 1
        self.curate(expect=1)
        found = self.status(expect=1)
        self.assertEqual(self.states(found)["bindery"], "complete")
        self.assertEqual(self.states(found)["reconcile"], "failed")
        self.exits["reconcile"] = 0
        self.phase3("--resume")
        self.assertEqual(self.ran(), ["reconcile", "validation"])
        self.assertEqual(self.states(self.status())["reconcile"], "complete")

    def test_advisory_bindery_result_counts_as_done_on_status_and_resume(self):
        self.imported()
        self.curate()
        receipt = self.receipt()
        _, entry = checkpoints.last_entry(receipt, "bindery")
        entry.update(exit_code=2, advisory=True)
        acquisition.save_receipt(acquisition.receipt_path(self.manifest), receipt)

        shown = self.stage(self.status(), "bindery")
        self.assertEqual(shown["state"], "complete")
        self.assertTrue(shown["advisory"])
        self.phase3("--resume")
        self.assertNotIn("bindery", self.ran())

        entry["advisory"] = False
        acquisition.save_receipt(acquisition.receipt_path(self.manifest), receipt)
        self.assertEqual(self.states(self.status(expect=1))["bindery"], "failed")
        self.phase3("--resume")
        self.assertIn("bindery", self.ran())

    def test_new_and_unknown_tool_versions_run_again(self):
        self.imported()
        self.curate()
        self.versions = {"tool": "2"}
        self.phase3("--resume")
        self.assertEqual(self.ran(), ["bindery", "reconcile", "validation"])
        self.versions = {"tool": None}
        self.phase3("--resume")
        self.phase3("--resume")
        self.assertEqual(self.ran(), ["bindery", "reconcile", "validation"])

    def test_bindery_that_could_not_run_is_unknown(self):
        self.imported()
        self.exits["bindery"] = 1
        self.curate(expect=1)
        entry = self.stage(self.status(expect=1), "bindery")
        self.assertEqual(entry["state"], "unknown")
        self.assertIn("bindery said", entry["detail"])

    def test_an_interrupted_reconcile_names_its_recovery(self):
        self.imported()
        backup = []

        def stop(function, argv):
            backup.append(make_backup(self.db_path, str(self.backups)))
            next(self.library.rglob("One.epub")).write_bytes(b"embedded")
            raise KeyboardInterrupt

        with mock.patch("cquarry_cli.run.capture", side_effect=stop):
            self.curate(expect=130)
        found = self.status(expect=1)
        self.assertIn(
            "while reconcile was running", self.stage(found, "import")["summary"]
        )
        self.assertIn(f"--recover-reconcile {backup[0]}", found["next"]["command"])

    def test_resume_curates_nothing_and_stands_alone(self):
        self.imported()
        self.phase3("--resume")
        self.assertEqual(self.states(self.status())["curation"], "pending")
        for argv in (
            ("--answer-file", "x"),
            ("--plan", "x"),
            ("--export-plan", "-"),
            ("--recover-reconcile", "x"),
        ):
            with self.subTest(argv):
                self.phase3("--resume", *argv, expect=2)

    def test_a_receipt_from_before_checkpoints(self):
        self.imported()
        self.curate()
        path = acquisition.receipt_path(self.manifest)
        receipt = self.receipt()
        receipt["history"] = [
            {k: v for k, v in e.items() if k not in ("state", "tools", "when")}
            for e in receipt["history"]
            if e["phase"] != "validation"
        ]
        acquisition.save_receipt(path, receipt)
        found = self.status(expect=1)
        self.assertEqual(self.states(found)["bindery"], "complete")
        self.assertEqual(self.states(found)["validation"], "unknown")
        self.phase3("--resume")
        self.assertEqual(self.states(self.status())["validation"], "complete")


class TestSomePdfs(StatusCase):
    FORMATS = ("EPUB", "PDF", "EPUB")
    GIVEN = ("1",)

    def test_bindery_gets_only_the_books_it_can_read(self):
        self.imported()
        self.curate()
        given = tuple(ids for name, ids in self.calls if name == "bindery")
        self.assertEqual(given, self.GIVEN)
        found = self.status()
        self.assertEqual(self.states(found)["bindery"], "complete")
        self.assertNotIn("bindery", found["books"][1]["stages"])


class TestOnlyPdfs(TestSomePdfs):
    FORMATS = ("PDF", "PDF", "EPUB")
    GIVEN = ()


class TestOutputGuard(StatusCase):
    """#528: --output refuses any target inside a Calibre library, even
    when no --db names one."""

    def staged(self):
        downloads = self.root / "downloads"
        downloads.mkdir()
        (downloads / "a.pdf").write_bytes(b"%PDF-1.4\n1\n%%EOF\n")
        (downloads / "b.pdf.part").write_bytes(b"half")
        os.utime(downloads / "a.pdf", (time.time() - 3600,) * 2)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            for argv in (
                ["plan", str(downloads), "--workspace", str(self.root / "work")]
                + ["--output", str(self.root / "p.json")],
                ["apply", str(self.root / "p.json")],
            ):
                self.assertEqual(main(["stage", *argv]), int(argv[0] == "plan"))
        return next((self.root / "work").glob("*/receipt.json"))

    def refuse(self, *args):
        before = self.snapshot()
        code, _out, err = self.cli("status", *args)
        self.assertEqual(code, 2, err)
        self.assertIn("refusing to write the output", err)
        self.assertEqual(self.snapshot(), before)

    def test_the_database_is_refused_without_a_db_flag(self):
        self.imported()
        self.refuse(
            "--manifest", self.manifest, "--output", self.library / "metadata.db"
        )

    def test_a_sidecar_is_refused(self):
        self.refuse(
            "--manifest", self.manifest, "--output", self.library / "metadata.db-wal"
        )

    def test_a_book_file_is_refused(self):
        self.refuse(
            "--manifest",
            self.manifest,
            "--output",
            self.library / "One" / "One (1)" / "One.epub",
        )

    def test_a_staged_receipt_needs_no_db_to_refuse(self):
        # The staged view discovers no library: db_path stays None, so
        # the database-sidecar guard alone would have waved the write
        # through. The library walk is what refuses it.
        receipt = self.staged()
        self.refuse("--staged", receipt, "--output", self.library / "metadata.db")

    def test_an_outside_report_still_writes(self):
        code, _out, err = self.cli(
            "status",
            "--db",
            self.db_path,
            "--format",
            "json",
            "--output",
            self.root / "listing.json",
        )
        self.assertEqual(code, 0, err)
        self.assertIn("batches", json.loads((self.root / "listing.json").read_text()))


if __name__ == "__main__":
    unittest.main()
