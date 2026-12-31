"""Issue pins for 5.1.0: the menu reopens on the last choice, seals can be
checked, Bindery repairs must reproduce the reviewed bytes, and stamp
evidence reads further (#341, #343, #344, #361, #413)."""

import contextlib
import hashlib
import io
import json
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from _fixtures import build_library

from cquarry_cli import acquisition, manifest, tui
from cquarry_cli.cli import main
from cquarry_cli.intake import extract_stamp_evidence as evidence
from cquarry_cli.run_phases import phase1, phase2


class TestMenuDefault(unittest.TestCase):
    """#341."""

    def test_the_menu_reopens_on_the_last_choice(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        db_path = build_library(root / "metadata.db", [{"book_id": 1, "title": "One"}])
        choice = (1, 2)
        answers = iter([choice, tui.INVALID, None])
        offered = []

        def select(*args, default=None, **kwargs):
            offered.append(default)
            return next(answers)

        with (
            mock.patch.object(tui, "get_db_path", return_value=str(db_path)),
            mock.patch.object(tui, "tui_select", side_effect=select),
            mock.patch.object(tui, "reset_terminal"),
            mock.patch.object(tui, "text_mode", return_value=False),
            mock.patch.object(
                tui, "_main_dispatch_table", return_value={choice: mock.Mock()}
            ),
        ):
            self.assertEqual(tui._menu_session(), 0)
        self.assertEqual(offered, [None, choice, choice])


class TestVerifySeal(unittest.TestCase):
    """#344."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "batch.json"

    def write(self, *, flagged=False, sign=True):
        book = self.root / "Book.epub"
        book.write_bytes(b"book")
        man = manifest.new_manifest(str(self.root))
        entry = manifest.new_file_entry(str(book))
        entry["size"] = 4
        entry["source"] = acquisition.fingerprint(book)
        entry["verdict"] = "approved_for_import"
        if flagged:
            entry["lossy"] = {
                "flagged": True,
                "repairs": [{"summary": "strip", "applied": False}],
            }
        manifest.add_file(man, entry)
        manifest.approve(man, [str(book)])
        if sign:
            manifest.sign(man)
        manifest.save(man, str(self.path))
        return man

    def verify(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        before = self.path.read_bytes() if self.path.exists() else None
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["run", "verify-seal", "--manifest", str(self.path), *extra])
        if before is not None:
            self.assertEqual(self.path.read_bytes(), before)
        return code, out.getvalue(), err.getvalue()

    def test_a_valid_seal_exits_zero_and_describes_itself(self):
        self.write()
        code, out, _ = self.verify()
        self.assertEqual(code, 0)
        self.assertIn("Seal valid", out)
        self.assertIn("approved: 1; decisions: 0", out)
        self.assertIn("stamps", out)
        code, out, _ = self.verify("--format", "json")
        report = json.loads(out)
        self.assertEqual((code, report["valid"], report["approved"]), (0, True, 1))
        self.assertGreaterEqual(report["age_seconds"], 0)
        self.assertIn("decisions_needed", report["covered"])

    def test_an_edit_after_signing_exits_one(self):
        self.write()
        data = json.loads(self.path.read_text())
        data["files"][0]["stamps"] = {"title": "Changed"}
        self.path.write_text(json.dumps(data))
        code, out, _ = self.verify("--format", "json")
        report = json.loads(out)
        self.assertEqual((code, report["valid"]), (1, False))
        self.assertTrue(report["problems"])

    def test_an_unsigned_manifest_exits_one_and_names_open_consent(self):
        self.write(flagged=True, sign=False)
        code, out, _ = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("not signed", out)
        self.assertIn("lossy repairs without consent: 1", out)

    def test_malformed_and_missing_manifests_do_not_crash(self):
        self.path.write_text(json.dumps({"signed": True, "files": 3}))
        self.assertEqual(self.verify()[0], 1)
        for content in (b"[]", b"\xff\xfe", b"{"):
            self.path.write_bytes(content)
            code, out, err = self.verify()
            self.assertEqual((code, out), (2, ""))
            self.assertIn("ERROR", err)
        self.path.unlink()
        self.assertEqual(self.verify()[0], 2)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["run", "verify-seal"]), 2)


class TestReviewedCandidate(unittest.TestCase):
    """#413."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / "Book.epub"
        self.source.write_bytes(b"original")
        self.man = manifest.new_manifest(str(self.root))
        entry = manifest.new_file_entry(str(self.source))
        manifest.add_file(self.man, entry)
        self.repair = {
            "status": "accept",
            "summary": "fixed:1",
            "fixes": {"fixed": 1},
            "candidate_sha256": hashlib.sha256(b"reviewed").hexdigest(),
        }

    def review(self, version="1.26.1"):
        phase1._mirror_lossy(
            self.man,
            {
                "apply_lossy": False,
                "bindery_version": version,
                "books": [{"path": str(self.source), "repair": self.repair}],
            },
        )

    def candidates(self, produced, version="1.26.1"):
        def bindery(directory, *, apply_lossy):
            (path,) = Path(directory).rglob("*.epub")
            path.write_bytes(produced)
            return {
                "bindery_version": version,
                "books": [
                    {
                        "path": str(path),
                        "status": "clean",
                        "repair": self.repair | {"applied": True},
                    }
                ],
            }

        path = str(self.source)
        with mock.patch("cquarry_cli.run._bindery_phase1", side_effect=bindery):
            return phase2._bindery_candidates(
                self.man, {path: self.source}, {path}, self.root / "repairs"
            )

    def test_the_reviewed_bytes_are_accepted(self):
        self.review()
        results, refused = self.candidates(b"reviewed")
        self.assertEqual(refused, {})
        self.assertEqual(results[str(self.source)].read_bytes(), b"reviewed")

    def test_different_bytes_under_the_same_summary_are_refused(self):
        self.review()
        results, refused = self.candidates(b"something else")
        self.assertEqual(results, {})
        self.assertIn("byte for byte", refused[str(self.source)])

    def test_an_upgraded_bindery_is_named(self):
        self.review()
        _, refused = self.candidates(b"something else", version="1.40.0")
        self.assertIn("Bindery 1.26.1", refused[str(self.source)])
        self.assertIn("Bindery 1.40.0", refused[str(self.source)])

    def test_an_upgrade_that_reproduces_the_bytes_is_accepted(self):
        self.review()
        self.assertEqual(self.candidates(b"reviewed", version="1.40.0")[1], {})

    def test_the_report_carries_the_bindery_version(self):
        # The fake version must satisfy _BINDERY_MIN_VERSION (1.47.0 since
        # 5.27.0, #543; was 1.36.1 since 5.5.0, #423) or the floor refusal
        # fires before any report exists.
        def spawn(cmd, **_kwargs):
            if "--version" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "bindery 1.47.8\n", "")
            Path(cmd[cmd.index("--json") + 1]).write_text('{"books": []}')
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with (
            mock.patch("shutil.which", return_value="/tools/bindery"),
            mock.patch("cquarry_cli.run._run", side_effect=spawn),
        ):
            shape = phase1._bindery_phase1(str(self.root), apply_lossy=False)
        self.assertEqual(shape["bindery_version"], "1.47.8")


class TestEvidenceWidening(unittest.TestCase):
    """#343 and #361."""

    PROSE = "The road went on past the mill and the river turned with it. " * 8

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def epub(self, spine, extra=()):
        path = self.root / "book.epub"
        items = "".join(
            f'<item id="d{i}" href="{name}" media-type="application/xhtml+xml"/>'
            for i, (name, _) in enumerate(spine)
        )
        refs = "".join(f'<itemref idref="d{i}"/>' for i in range(len(spine)))
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(
                "META-INF/container.xml",
                '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                '<rootfiles><rootfile full-path="b.opf"/></rootfiles></container>',
            )
            archive.writestr(
                "b.opf",
                '<package xmlns="http://www.idpf.org/2007/opf"><metadata/>'
                f"<manifest>{items}</manifest><spine>{refs}</spine></package>",
            )
            for name, body in (*spine, *extra):
                archive.writestr(name, f"<html><body>{body}</body></html>")
        return path

    def row(self, path):
        with mock.patch.object(evidence, "_seed", return_value=(None, None)):
            return evidence._row(path)

    def chapters(self, count):
        return [(f"c{i:02}.xhtml", self.PROSE) for i in range(count)]

    def test_front_image_alts_are_reported(self):
        front = '<img src="t.jpg" alt="The Mill &amp; the River,\n Ann Leckie"/>'
        plain = "<IMG alt='' src='x'/><img src='y'/><img ALT='Publisher Logo'>"
        row = self.row(
            self.epub([("t.xhtml", front), ("p.xhtml", plain), *self.chapters(6)])
        )
        self.assertEqual(
            row["front_alts"], ["The Mill & the River, Ann Leckie", "Publisher Logo"]
        )

    def test_a_plainly_named_spine_page_is_found_by_its_text(self):
        docs = self.chapters(9)
        docs[5] = ("DeathsHeretic04.xhtml", "eISBN: 978-1-60125-370-5")
        row = self.row(self.epub(docs))
        self.assertEqual(row["copyright_scan_docs"], ["DeathsHeretic04.xhtml"])
        self.assertEqual(row["isbn_snips"], ["978-1-60125-370-5"])
        self.assertNotIn("978", row["front"])

    def test_an_off_spine_page_is_found_after_the_spine(self):
        row = self.row(
            self.epub(
                self.chapters(9),
                extra=[("legal.html", "First Edition: June 2024. LCCN 2023948985")],
            )
        )
        self.assertEqual(row["copyright_scan_docs"], ["legal.html"])
        self.assertIn("First Edition: June 2024", row["copyright_snips"])

    def test_prose_that_mentions_a_first_edition_is_not_a_copyright_page(self):
        docs = self.chapters(9)
        docs[5] = ("c05.xhtml", self.PROSE * 20 + "He owned a first edition. ")
        row = self.row(self.epub(docs))
        self.assertEqual(row["copyright_scan_docs"], [])
        self.assertEqual(row["copyright_snips"], [])

    def test_evidence_in_the_front_skips_the_scan(self):
        docs = self.chapters(9)
        docs[1] = ("c01.xhtml", "ISBN 978-1-60125-370-5")
        docs[5] = ("c05.xhtml", "ISBN 978-0-14-044568-8")
        row = self.row(self.epub(docs))
        self.assertEqual(row["copyright_scan_docs"], [])
        self.assertEqual(row["isbn_snips"], ["978-1-60125-370-5"])

    def test_a_pdf_with_no_evidence_reads_its_last_six_pages(self):
        path = self.root / "photos.pdf"
        path.write_bytes(b"%PDF-1.4 stub")
        asked = []

        def pages(_path, last=4, *, first=1):
            asked.append((first, last))
            text = "ISBN 978-1-60125-370-5" if first <= 97 <= last else "photo "
            return subprocess.CompletedProcess([], 0, text, "")

        with (
            mock.patch.object(evidence, "_run_pdftotext", side_effect=pages),
            mock.patch.object(evidence.shutil, "which", return_value="/tools/pdfinfo"),
            mock.patch.object(
                evidence.subprocess,
                "run",
                return_value=subprocess.CompletedProcess([], 0, "Pages: 100\n", ""),
            ),
        ):
            row = self.row(path)
        self.assertEqual(asked, [(1, 4), (1, 12), (99, 100), (95, 100)])
        self.assertEqual(row["isbn_snips"], ["978-1-60125-370-5"])


if __name__ == "__main__":
    unittest.main()
