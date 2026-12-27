"""``cquarry stage``: planned, checked copies of downloaded books (#377)."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from _fixtures import build_library

from cquarry_cli import acquisition, manifest
from cquarry_cli.cli import main
from cquarry_cli.intake import drive_stamps, stage

PDF = b"%%PDF-1.4\n%s\n%%%%EOF\n"


class StageCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.downloads = self.root / "downloads"
        self.workspace = self.root / "work"
        self.downloads.mkdir()
        self.plan_path = self.root / "plan.json"

    def add(self, name, data=b"one", *, age=3600):
        path = self.downloads / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if name.endswith(".epub"):
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("mimetype", data)
        else:
            path.write_bytes(PDF % data)
        then = time.time() - age
        os.utime(path, (then, then))
        return path

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([str(arg) for arg in argv])
        return code, out.getvalue(), err.getvalue()

    def plan(self, *extra, expect=0):
        code, out, err = self.cli(
            *("stage", "plan", self.downloads, "--workspace", self.workspace),
            *("--output", self.plan_path, "--format", "json", *extra),
        )
        self.assertEqual(code, expect, err)
        return json.loads(out)

    def apply(self, *extra, expect=0):
        code, out, err = self.cli("stage", "apply", self.plan_path, *extra)
        self.assertEqual(code, expect, out + err)
        return out + err

    def batch(self):
        (receipt,) = self.workspace.glob("*/receipt.json")
        return stage.Batch.open(receipt)

    def staged(self, *extra):
        self.plan(*extra)
        self.apply()
        return self.batch()

    def tree(self):
        return {
            str(p.relative_to(self.downloads)): p.read_bytes()
            for p in self.downloads.rglob("*")
            if p.is_file()
        }


class TestPlan(StageCase):
    def reasons(self, plan):
        return {Path(row["path"]).name: row["reason"] for row in plan["held"]}

    def test_the_plan_lists_every_file_and_changes_nothing(self):
        self.add("a/Žižek - Ünï.pdf")
        self.add("b/Two.epub")
        (self.downloads / "notes.txt").write_text("not a book")
        before = self.tree()
        plan = self.plan()
        self.assertEqual(
            [row["name"] for row in plan["files"]], ["Žižek - Ünï.pdf", "Two.epub"]
        )
        row = plan["files"][0]
        self.assertEqual(row["root"], str(self.downloads))
        self.assertEqual(
            row["source"]["sha256"], acquisition.content(row["path"])["sha256"]
        )
        self.assertEqual(self.tree(), before)
        self.assertFalse(self.workspace.exists())

    def test_unfinished_and_uncertain_files_are_held(self):
        self.add("good.pdf")
        self.add("half.pdf.crdownload")
        self.add("paired.epub")
        self.add("paired.epub.part")
        self.add("fresh.pdf", age=0)
        (self.downloads / "empty.epub").touch()
        os.utime(self.downloads / "empty.epub", (1, 1))
        cut = self.add("cut.epub")
        cut.write_bytes(cut.read_bytes()[:20])
        os.utime(cut, (1, 1))
        (self.downloads / "link.pdf").symlink_to("good.pdf")
        outside = self.root / "elsewhere"
        outside.mkdir()
        (outside / "secret.pdf").write_bytes(PDF % b"x")
        (self.downloads / "linked").symlink_to(outside)
        plan = self.plan(expect=1)
        self.assertEqual([row["name"] for row in plan["files"]], ["good.pdf"])
        self.assertEqual(
            self.reasons(plan),
            {
                "half.pdf.crdownload": "partial",
                "paired.epub": "partial",
                "paired.epub.part": "partial",
                "fresh.pdf": "active",
                "empty.epub": "empty",
                "cut.epub": "incomplete",
                "link.pdf": "symlink",
                "linked": "symlink",
            },
        )

    def test_a_file_that_a_program_is_writing_is_held(self):
        path = self.add("live.pdf")
        with path.open("ab"):
            plan = self.plan(expect=1)
        self.assertEqual(self.reasons(plan), {"live.pdf": "active"})
        with path.open("rb"):
            self.plan()

    def test_a_doubtful_pdf_is_staged_with_a_warning(self):
        path = self.add("cut.pdf")
        path.write_bytes(b"%PDF-1.4\nno end")
        os.utime(path, (1, 1))
        (row,) = self.plan()["files"]
        self.assertIn("no end marker", row["warning"])

    def test_a_name_that_cannot_be_saved_is_held(self):
        raw = os.fsencode(self.downloads) + b"/bad\xff.pdf"
        with open(raw, "wb") as stream:
            stream.write(PDF % b"x")
        os.utime(raw, (1, 1))
        plan = self.plan(expect=1)
        self.assertEqual(self.reasons(plan), {"bad\\xff.pdf": "name"})

    def test_same_names_get_their_own_copies(self):
        long = "n" * 251
        for folder, data in (("a", b"1"), ("b", b"2"), ("c", b"1")):
            self.add(f"{folder}/Book.pdf", data)
            self.add(f"{folder}/{long}.pdf", data + b"long")
        plan = self.plan()
        books = [r for r in plan["files"] if Path(r["path"]).name == "Book.pdf"]
        self.assertEqual(
            [r["name"] for r in books], ["Book.pdf", "Book (2).pdf", "Book (3).pdf"]
        )
        self.assertEqual(books[2]["identical_to"], books[0]["path"])
        self.assertNotIn("identical_to", books[1])
        self.assertTrue(all(len(r["name"]) <= 255 for r in plan["files"]))
        self.apply()
        self.assertEqual(len(list(self.batch().directory.iterdir())), 6)
        self.assertEqual(self.batch().differences(), [])

    def test_identical_files_can_be_skipped_on_request(self):
        self.add("a.pdf")
        self.add("b.pdf")
        batch = self.staged("--skip-identical")
        self.assertEqual(list(batch.rows), ["a.pdf"])
        self.assertTrue((self.downloads / "b.pdf").exists())

    def test_exclusions_match_phase_1(self):
        self.add("keep.pdf")
        self.add("homework/one.pdf")
        self.add("sample-x.pdf")
        plan = self.plan("--exclude-dir", "homework", "--exclude", "SAMPLE*")
        self.assertEqual([row["name"] for row in plan["files"]], ["keep.pdf"])
        self.assertEqual(len(plan["excluded"]), 2)
        code, _out, err = self.cli(
            *("stage", "plan", self.downloads, "--workspace", self.workspace),
            *("--exclude-dir", "a/b"),
        )
        self.assertEqual(code, 2)
        self.assertIn("--exclude-dir takes a directory name", err)

    def test_unsafe_folders_are_refused(self):
        library = self.root / "library"
        library.mkdir()
        (library / "metadata.db").touch()
        inner = self.downloads / "inner"
        inner.mkdir()
        for argv, message in (
            ((self.downloads, "--workspace", inner), "is inside"),
            ((self.downloads, "--workspace", library / "x"), "Calibre library"),
            ((library, "--workspace", self.workspace), "Calibre library"),
            ((self.downloads, inner, "--workspace", self.workspace), "overlap"),
            ((self.root / "none", "--workspace", self.workspace), "no such folder"),
            (
                (self.downloads, "--workspace", self.workspace)
                + ("--output", self.downloads / "p.json"),
                "--output must be outside",
            ),
        ):
            with self.subTest(message):
                code, _out, err = self.cli("stage", "plan", *argv)
                self.assertEqual(code, 2)
                self.assertIn(message, err)


class TestApply(StageCase):
    def test_copies_are_exact_and_originals_stay(self):
        path = self.add("sub/Book.pdf")
        before = self.tree()
        batch = self.staged()
        self.assertEqual(self.tree(), before)
        (row,) = batch.rows.values()
        self.assertEqual(row["original"]["path"], str(path))
        copy = batch.path(row)
        self.assertEqual(copy.read_bytes(), path.read_bytes())
        self.assertEqual(copy.stat().st_mtime_ns, path.stat().st_mtime_ns)
        self.assertNotEqual(copy.stat().st_ino, path.stat().st_ino)

    def test_only_the_reviewed_bytes_are_copied(self):
        self.add("good.pdf")
        changed = self.add("changed.pdf")
        self.plan()
        changed.write_bytes(PDF % b"other")
        self.add("late.pdf")
        out = self.apply(expect=1)
        self.assertIn("changed since the plan", out)
        batch = self.batch()
        self.assertEqual([p.name for p in batch.directory.iterdir()], ["good.pdf"])
        self.assertEqual(batch.rows["changed.pdf"]["state"], "pending")

    def test_an_edited_plan_is_refused(self):
        self.add("a.pdf")
        plan = self.plan()
        plan["files"][0]["name"] = "../../escape.pdf"
        self.plan_path.write_text(json.dumps(plan))
        self.assertIn("was edited", self.apply(expect=2))
        self.plan_path.write_text(json.dumps(stage._sealed(plan)))
        self.assertIn("outside its batch", self.apply(expect=2))
        self.assertFalse(self.workspace.exists())

    def test_an_existing_destination_is_never_replaced(self):
        self.add("a.pdf")
        self.add("b.pdf", b"two")
        self.plan()
        real = stage._install_copy

        def squat(source, expected, destination):
            if destination.name == "a.pdf":
                destination.write_bytes(b"someone else's file")
            real(source, expected, destination)

        with mock.patch.object(stage, "_install_copy", side_effect=squat):
            out = self.apply(expect=1)
        self.assertIn("already exists", out)
        batch = self.batch()
        self.assertEqual(
            (batch.directory / "a.pdf").read_bytes(), b"someone else's file"
        )
        self.assertEqual(batch.rows["b.pdf"]["state"], "staged")

    def test_a_foreign_batch_folder_is_refused(self):
        self.add("a.pdf")
        plan = self.plan()
        Path(plan["batch"]).mkdir(parents=True)
        self.assertIn("has no receipt", self.apply(expect=2))
        self.assertEqual(self.plan()["batch"], plan["batch"] + "-2")

    def test_a_killed_run_continues_where_it_stopped(self):
        for name in "abc":
            self.add(f"{name}.pdf", name.encode())
        self.plan()
        # Die after the second copy lands, before its receipt is written.
        script = (
            "import os, sys\n"
            "from cquarry_cli.cli import main\n"
            "from cquarry_cli.intake import stage\n"
            "real = stage._install_copy\n"
            "def install(source, expected, destination):\n"
            "    real(source, expected, destination)\n"
            "    if destination.name == 'b.pdf':\n"
            "        (destination.parent / stage._COPYING).write_bytes(b'half')\n"
            "        os._exit(9)\n"
            "stage._install_copy = install\n"
            "main(['stage', 'apply', sys.argv[1]])\n"
        )
        done = subprocess.run(
            [sys.executable, "-c", script, str(self.plan_path)], capture_output=True
        )
        self.assertEqual(done.returncode, 9, done.stderr)
        batch = self.batch()
        self.assertEqual(
            [row["state"] for row in batch.rows.values()],
            ["staged", "pending", "pending"],
        )
        with mock.patch.object(
            acquisition, "fingerprint", wraps=acquisition.fingerprint
        ) as read:
            self.apply()
        copied = [c for c in read.call_args_list if c.kwargs.get("copy_to")]
        self.assertEqual([c.args[0].name for c in copied], ["c.pdf"])
        self.assertEqual(self.batch().differences(), [])

    def test_a_full_disk_is_reported_before_copying(self):
        self.add("a.pdf")
        self.plan()
        with mock.patch.object(
            stage.shutil, "disk_usage", return_value=mock.Mock(free=1)
        ):
            self.assertIn("not enough space", self.apply(expect=2))
        self.assertFalse(self.workspace.exists())


class TestCheckAndArchive(StageCase):
    def test_check_names_every_difference_and_accepts_only_edits(self):
        for name in ("a", "b", "c"):
            self.add(f"{name}.pdf", name.encode())
        batch = self.staged()
        (batch.directory / "a.pdf").write_bytes(b"edited")
        (batch.directory / "b.pdf").unlink()
        (batch.directory / "extra.pdf").write_bytes(b"new")
        code, out, _err = self.cli("stage", "check", batch.receipt, "--format", "json")
        self.assertEqual(code, 1)
        self.assertEqual(
            {r["file"]: r["problem"] for r in json.loads(out)["differences"]},
            {"a.pdf": "changed", "b.pdf": "missing", "extra.pdf": "not in the receipt"},
        )
        code, out, _err = self.cli("stage", "check", batch.receipt, "--accept")
        self.assertEqual(code, 1)
        self.assertIn("Recorded the change to a.pdf", out)
        self.assertNotIn("a.pdf: changed", out)
        self.assertEqual(self.batch().data["history"][-1]["step"], "accept")

    def test_archive_moves_verified_originals(self):
        path = self.add("sub/Book.pdf")
        data = path.read_bytes()
        batch = self.staged()
        code, out, _err = self.cli("stage", "archive", batch.receipt)
        self.assertEqual(code, 0)
        self.assertIn(str(path), out)
        self.assertTrue(path.exists())
        code, _out, _err = self.cli("stage", "archive", batch.receipt, "--apply")
        self.assertEqual(code, 0)
        self.assertFalse(path.exists())
        archived = Path(self.batch().rows["Book.pdf"]["archived"])
        self.assertEqual(archived.read_bytes(), data)
        self.assertEqual(self.batch().differences(), [])

    def test_a_changed_original_stays_where_it_is(self):
        path = self.add("Book.pdf")
        batch = self.staged()
        path.write_bytes(b"a different file now")
        code, out, _err = self.cli("stage", "archive", batch.receipt, "--apply")
        self.assertEqual(code, 1)
        self.assertIn("changed since it was staged", out)
        self.assertEqual(path.read_bytes(), b"a different file now")

    def test_archive_recognizes_a_move_that_was_interrupted(self):
        path = self.add("Book.pdf")
        batch = self.staged()
        with (
            mock.patch.object(stage.Batch, "save", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            stage.archive(batch.receipt)
        self.assertFalse(path.exists())
        self.assertIsNone(self.batch().rows["Book.pdf"]["archived"])
        self.assertEqual(self.cli("stage", "archive", batch.receipt, "--apply")[0], 0)
        self.assertIsNotNone(self.batch().rows["Book.pdf"]["archived"])

    def test_a_move_to_another_disk_verifies_before_it_removes(self):
        path = self.add("Book.pdf")
        batch = self.staged()
        row = batch.rows["Book.pdf"]
        folder = batch.root / stage.ORIGINALS_DIR / "1"
        folder.mkdir(parents=True)
        # A verified copy is already there, as after a cross-disk copy.
        (folder / "Book.pdf").write_bytes(path.read_bytes())
        stage._archive_original(batch, row)
        self.assertFalse(path.exists())
        path.write_bytes(PDF % b"one")
        (folder / "Book.pdf").write_bytes(b"not the same")
        with self.assertRaises(stage.StageError):
            stage._archive_original(batch, row)
        self.assertTrue(path.exists())

    def test_relocate_stages_and_archives_in_one_step(self):
        path = self.add("Book.pdf")
        self.plan()
        self.apply("--relocate")
        self.assertFalse(path.exists())
        self.assertIsNotNone(self.batch().rows["Book.pdf"]["archived"])

    def test_archive_can_be_limited_to_imported_books(self):
        self.add("In.pdf")
        kept = self.add("Out.pdf", b"two")
        batch = self.staged()
        man = manifest.new_manifest(str(batch.directory))
        for name in ("In.pdf", "Out.pdf"):
            manifest.add_file(man, manifest.new_file_entry(str(batch.directory / name)))
        man["files"][0]["verdict"] = "approved_for_import"
        manifest.approve(man, [man["files"][0]["path"]])
        manifest.sign(man)
        path = self.root / "batch.json"
        manifest.save(man, str(path))
        acquisition.save_receipt(
            acquisition.receipt_path(str(path)),
            {
                "schema": acquisition.RECEIPT_SCHEMA,
                "approval": manifest.review_identity(man),
                "books": {man["files"][0]["path"]: {"book_id": 1}},
                "catalogue": {},
                "library": {},
                "history": [],
            },
        )
        code, _out, err = self.cli(
            *("stage", "archive", batch.receipt, "--manifest", path, "--apply")
        )
        self.assertEqual(code, 0, err)
        self.assertFalse((self.downloads / "In.pdf").exists())
        self.assertTrue(kept.exists())


class TestStagedConsumers(StageCase):
    def test_phase_1_takes_exactly_the_staged_set(self):
        self.add("sub/Author - Book.pdf")
        batch = self.staged()
        library = self.root / "library"
        library.mkdir()
        db_path = build_library(library / "metadata.db")
        argv = ("run", "phase1", "--staged", batch.receipt, "--db", db_path)
        self.enterContext(
            mock.patch.multiple(
                "cquarry_cli.run",
                _drm_verdicts=lambda _dir: {},
                _pdf_battery=lambda _files: {},
                _screen_duplicates=lambda *_a: set(),
                _bindery_phase1=lambda *_a, **_k: {},
                create=True,
            )
        )
        (batch.directory / "stray.pdf").write_bytes(PDF % b"x")
        code, _out, err = self.cli(*argv)
        self.assertEqual(code, 2)
        self.assertIn("stray.pdf: not in the receipt", err)
        (batch.directory / "stray.pdf").unlink()
        self.assertEqual(self.cli(*argv, "--quarantine")[0], 2)
        self.assertEqual(self.cli(*argv, self.downloads)[0], 2)
        code, _out, err = self.cli(*argv)
        self.assertEqual(code, 0, err)
        (path,) = library.rglob("*-batch.json")
        man = manifest.load(str(path))
        self.assertEqual(man["intake"]["plan"], batch.data["plan"])
        (entry,) = man["files"]
        self.assertEqual(
            entry["origin"]["path"], str(self.downloads / "sub/Author - Book.pdf")
        )
        manifest.sign(man)
        entry["origin"]["path"] = "/elsewhere"
        self.assertFalse(manifest.verify_seal(man))

    def test_a_manifest_without_origins_keeps_its_old_seal(self):
        path = self.add("a.pdf")
        man = manifest.new_manifest(str(self.downloads))
        manifest.add_file(man, manifest.new_file_entry(str(path)))
        self.assertNotIn("origins", manifest.sealed_fields(man))

    def test_stamping_updates_the_receipt_and_refuses_other_edits(self):
        self.add("a.pdf")
        self.add("b.pdf", b"two")
        batch = self.staged()
        stamps = self.root / "stamps.json"
        stamps.write_text(
            json.dumps({"a.pdf": {"title": "A"}, "b.pdf": {"title": "B"}})
        )

        def stamp(argv):
            path = Path(argv[0])
            path.write_bytes(path.read_bytes() + b"stamped")
            return 1 if path.name == "b.pdf" else 0

        argv = ("stamp", "drive", stamps, "--staged", batch.receipt, "--apply")
        argv += ("--backup-dir", self.root / "originals")
        tool = mock.Mock(main=stamp)
        with mock.patch.dict(drive_stamps._STAMP_TOOLS, {".pdf": tool}):
            code, _out, err = self.cli(*argv)
            self.assertEqual(code, 1, err)
            # Only the successful stamp is recorded.
            self.assertEqual(
                [(r["file"], r["problem"]) for r in self.batch().differences()],
                [("b.pdf", "changed")],
            )
            code, _out, err = self.cli(*argv)
        self.assertEqual(code, 2)
        self.assertIn("b.pdf: changed", err)

    def test_a_batch_in_use_is_refused(self):
        self.add("a.pdf")
        batch = self.staged()
        db_path = build_library(self.root / "metadata.db")
        with acquisition.batch_lock(str(batch.receipt)):
            for argv in (
                ("stage", "archive", batch.receipt, "--apply"),
                ("stamp", "intake", "--staged", batch.receipt),
                ("run", "phase1", "--staged", batch.receipt, "--db", db_path),
            ):
                code, _out, err = self.cli(*argv)
                self.assertEqual(code, 2)
                self.assertIn("another cquarry command", err)

    def test_a_stamp_command_needs_one_target(self):
        for verb in (("stamp", "intake"), ("stamp", "drive", self.plan_path)):
            code, _out, err = self.cli(*verb)
            self.assertEqual(code, 2)
            self.assertIn("--staged RECEIPT", err)


if __name__ == "__main__":
    unittest.main()
