"""Regression pins for the v4.29.0 engine-floor wave (#312, #321's
in-file pins live in their own suites; #322, #333, #334, #335 here).
One class per issue; every test names the finding it pins."""

import contextlib
import io
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from cquarry_cli.intake import extract_stamp_evidence, stamp_intake
from cquarry_cli.modes.detail import opf_drift_compare
from cquarry_cli.restrict import RestrictedView, evaluate_search

from _fixtures import SCHEMA as _SCHEMA


def _library(path, books=()):
    con = sqlite3.connect(path)
    try:
        con.executescript(_SCHEMA)
        from _fixtures import seed_book

        for spec in books:
            seed_book(con, **spec)
        con.commit()
    finally:
        con.close()
    return path


class _CliCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / "library").mkdir()
        self.db_path = str(self.root / "library" / "metadata.db")
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            from cquarry_cli.cli import main

            code = main(list(argv))
        return code, out.getvalue(), err.getvalue()


class TestOpfDiagnostics334(_CliCase):
    """#334: the engine's lossless OPF diagnostics surface in the
    sidecar drift row and the restore report."""

    _OPF = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" version="2.0">'
        "<metadata><dc:title>T</dc:title><dc:creator>A</dc:creator>"
        "<dc:contributor>Someone</dc:contributor></metadata></package>"
    ).encode()

    def test_unrecognized_tags_surface_as_a_drift_row(self):
        book = {
            "id": 1,
            "title": "T",
            "authors": ["A"],
            "publisher": "",
            "identifiers": {},
        }
        drift = opf_drift_compare(self._OPF, book)
        rows = [d for d in drift if d["field"] == "unrecognized"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["opf"], ["dc:contributor"])
        self.assertEqual(rows[0]["db"], "")

    def test_clean_sidecar_carries_no_unrecognized_row(self):
        book = {
            "id": 1,
            "title": "T",
            "authors": ["A"],
            "publisher": "",
            "identifiers": {},
        }
        clean = self._OPF.replace(b"<dc:contributor>Someone</dc:contributor>", b"")
        self.assertEqual(opf_drift_compare(clean, book), [])

    def test_restore_report_names_unrecognized_metadata(self):
        from cquarry_cli.db_lifecycle import _show_restore_unrecognized_meta

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            _show_restore_unrecognized_meta(
                {"unrecognized_meta": {"dc:contributor": [3, 1], "meta:weird": [2]}}
            )
        lines = err.getvalue().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("dc:contributor", lines[0])
        self.assertIn("book(s) 3, 1", lines[0])
        self.assertIn("not restored by tools", lines[1])

    def test_empty_report_prints_nothing(self):
        from cquarry_cli.db_lifecycle import _show_restore_unrecognized_meta

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            _show_restore_unrecognized_meta({"unrecognized_meta": {}})
        self.assertEqual(err.getvalue(), "")


class TestCombinatorComposition335(_CliCase):
    """#335: restriction and user search compose at the AST level, so
    the combined query carries the restriction's metadata."""

    def setUp(self):
        super().setUp()
        _library(
            self.db_path,
            [
                dict(book_id=1, title="Alpha", authors=("A",), tags=("Fic",)),
                dict(book_id=2, title="Beta", authors=("B",), tags=("Fic", "SciFi")),
            ],
        )

    def test_restricted_search_intersects_through_the_combinator(self):
        from cquarry.db import CalibreDB

        with CalibreDB(self.db_path) as db:
            query = db.compile_search("tags:Fic")
            view = RestrictedView(db, {2}, query=query)
            self.assertIs(view.restrict_query, query)
            result = evaluate_search(view, "tags:SciFi")
        self.assertEqual(result, {2})
        # a search matching only books outside the restriction is empty
        with CalibreDB(self.db_path) as db:
            view = RestrictedView(db, {2}, query=db.compile_search("tags:SciFi"))
            self.assertEqual(evaluate_search(view, "tags:Fic"), {2})

    def test_id_only_view_still_pipes_candidates(self):
        from cquarry.db import CalibreDB

        with CalibreDB(self.db_path) as db:
            view = RestrictedView(db, {1, 2})
            self.assertIsNone(view.restrict_query)
            self.assertEqual(evaluate_search(view, "tags:Fic"), {1, 2})

    def test_tui_scope_prompt_carries_the_query(self):
        from cquarry.db import CalibreDB

        from cquarry_cli import tui

        with CalibreDB(self.db_path) as db:
            with mock.patch.object(tui, "ask", return_value="tags:SciFi"):
                view = tui._restricted(db)
            self.assertIsNotNone(view.restrict_query)
            self.assertEqual(set(view.restrict_ids), {2})


class TestStampIntakeSetupDoors322(_CliCase):
    """#322: stamp intake validates its rails and tools before the
    scan, and prints [i/N] progress."""

    def setUp(self):
        super().setUp()
        self.incoming = self.root / "incoming"
        self.incoming.mkdir()
        with zipfile.ZipFile(
            self.incoming / "Book.epub", "w", zipfile.ZIP_DEFLATED
        ) as z:
            z.writestr("mimetype", "application/epub+zip")
            z.writestr(
                "META-INF/container.xml",
                '<?xml version="1.0"?><container version="1.0" '
                'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                '<rootfiles><rootfile full-path="content.opf" '
                'media-type="application/oebps-package+xml"/></rootfiles></container>',
            )
            z.writestr(
                "content.opf",
                '<?xml version="1.0"?><package '
                'xmlns="http://www.idpf.org/2007/opf" '
                'xmlns:dc="http://purl.org/dc/elements/1.1/" version="2.0">'
                "<metadata><dc:title>T</dc:title><dc:creator>A</dc:creator>"
                "</metadata></package>",
            )

    def test_apply_without_backup_dir_refuses_before_any_scan(self):
        def explode(*a, **k):
            raise AssertionError("the scan ran before the rail refusal")

        with mock.patch.object(stamp_intake, "_plan_row", side_effect=explode):
            code, _, err = self.run_cli(
                "stamp", "intake", str(self.incoming), "--apply"
            )
        self.assertEqual(code, 2, err)
        self.assertIn("--backup-dir", err)

    def test_in_tree_results_refuse_before_any_scan(self):
        def explode(*a, **k):
            raise AssertionError("the scan ran before the rail refusal")

        with mock.patch.object(stamp_intake, "_plan_row", side_effect=explode):
            code, _, err = self.run_cli(
                "stamp",
                "intake",
                str(self.incoming),
                "--results",
                str(self.incoming / "results.json"),
            )
        self.assertEqual(code, 2, err)
        self.assertIn("inside the target directory", err)

    def test_missing_ebook_meta_is_a_setup_refusal(self):
        def explode(*a, **k):
            raise AssertionError("the scan ran before the tool check")

        with (
            mock.patch("shutil.which", return_value=None),
            mock.patch.object(stamp_intake, "_plan_row", side_effect=explode),
        ):
            code, _, err = self.run_cli("stamp", "intake", str(self.incoming))
        self.assertEqual(code, 2, err)
        self.assertIn("ebook-meta is not on PATH", err)

    def test_scan_progress_prints_one_line_per_file(self):
        with (
            mock.patch("shutil.which", return_value="/usr/bin/ebook-meta"),
            mock.patch.object(
                stamp_intake,
                "_plan_row",
                side_effect=lambda p: __import__(
                    "cquarry_cli.intake.drive_stamps", fromlist=["StampRow"]
                ).StampRow({}),
            ),
        ):
            code, _, err = self.run_cli("stamp", "intake", str(self.incoming))
        # the mocked skip rows fail the batch (exit 1); the pin is the
        # progress line's presence, not the report's verdict
        self.assertIn("[1/1] scanning Book.epub", err)


class TestLabeledIsbnCoverage322(unittest.TestCase):
    """#322: format-prefix and parenthetical-qualifier labels keep their
    full printed form in labeled_isbns."""

    def test_parenthetical_qualifiers_stay_in_the_label(self):
        for text, label in (
            ("ISBN (EPUB): 978-0-345-80745-8", "ISBN (EPUB)"),
            ("ISBN (13): 978-0-345-80745-8", "ISBN (13)"),
            ("ISBN (pbk.): 978-0-345-80745-8", "ISBN (pbk.)"),
            ("e-book ISBN (PDF): 978-0-345-80745-8", "e-book ISBN (PDF)"),
        ):
            with self.subTest(text=text):
                rows = extract_stamp_evidence._labeled_isbns(text)
                self.assertEqual(rows[0]["label"], label)
                self.assertEqual(rows[0]["raw"], "978-0-345-80745-8")

    def test_format_prefixes_keep_the_format_word(self):
        for text, label in (
            ("EPUB ISBN: 978-0-345-80745-8", "EPUB ISBN"),
            ("PDF ISBN: 978-0-345-80745-8", "PDF ISBN"),
            ("Print ISBN: 978-0-345-80745-8", "Print ISBN"),
            ("Electronic ISBN: 978-0-345-80745-8", "Electronic ISBN"),
            ("Hardcover ISBN: 978-0-345-80745-8", "Hardcover ISBN"),
            ("Paperback ISBN: 978-0-345-80745-8", "Paperback ISBN"),
            ("Trade Paperback ISBN: 978-0-345-80745-8", "Trade Paperback ISBN"),
            ("Kindle ISBN: 978-0-345-80745-8", "Kindle ISBN"),
        ):
            with self.subTest(text=text):
                rows = extract_stamp_evidence._labeled_isbns(text)
                self.assertEqual(rows[0]["label"], label)

    def test_a_trailing_digit_is_not_part_of_the_label(self):
        # the widened grammar's terminator refuses "ISBN9" (a digit does
        # not extend an ISBN label; the bare-number arm never saw it)
        self.assertEqual(
            extract_stamp_evidence._labeled_isbns("ISBN9: 978-0-345-80745-8"), []
        )

    def test_existing_shapes_are_unchanged(self):
        rows = extract_stamp_evidence._labeled_isbns("ISBN 978-0-345-80745-8")
        self.assertEqual(rows[0]["label"], "ISBN")
        rows = extract_stamp_evidence._labeled_isbns(
            "EPUB edition ISBN 978-0-345-80745-8"
        )
        self.assertEqual(rows[0]["label"], "EPUB edition")
        rows = extract_stamp_evidence._labeled_isbns("eISBN: 978-0-345-80745-8")
        self.assertEqual(rows[0]["label"], "eISBN")


class TestTempDBIsolation312(unittest.TestCase):
    """#312: the write-flow fixture's db (and add_book's directories)
    lives in a per-test TemporaryDirectory, never in $TMPDIR itself."""

    def test_db_path_lives_inside_an_isolated_tmpdir(self):
        from test_write_flow import TestWritePreflight

        method = next(
            m
            for m in dir(TestWritePreflight)
            if m.startswith("test_") and callable(getattr(TestWritePreflight, m))
        )
        case = TestWritePreflight(method)
        case.setUp()
        try:
            self.assertIn("cquarry_write_", case.db_path, "the db escaped its temp dir")
            self.assertEqual(
                len(list(Path(tempfile.gettempdir()).glob("cquarry_write_*.db"))),
                0,
                "a fixture db sat directly in $TMPDIR",
            )
        finally:
            case.tearDown()
            case.doCleanups()


class TestFloorAdoption333(_CliCase):
    """#333: the adopted write-edge semantics the host rides, pinned
    against the new floor (2.20.0)."""

    def setUp(self):
        super().setUp()
        _library(self.db_path)

    def test_saved_search_add_re_cases_a_case_variant(self):
        # the engine's 2.19.3 semantic: adding a name differing only by
        # case RE-CASES the shared entry instead of shadowing it; the
        # host's saved-search doors ride this unchanged
        from cquarry.db import CalibreDB
        from cquarry.write import WritableCalibreDB

        with WritableCalibreDB(self.db_path) as wdb:
            wdb.saved_search_add("Fic", "tags:Fic")
            wdb.saved_search_add("FIC", "tags:FIC")
        with CalibreDB(self.db_path) as db:
            self.assertEqual(list(db.get_saved_searches()), ["FIC"])

    def test_floor_supports_the_2200_contract(self):
        import re
        from pathlib import Path

        pyproject = Path(__file__).parent.parent.joinpath("pyproject.toml").read_text()
        m = re.search(r'"cquarry>=([\d.]+)"', pyproject)
        self.assertGreaterEqual(tuple(map(int, m.group(1).split("."))), (2, 20, 0))


if __name__ == "__main__":
    unittest.main()
