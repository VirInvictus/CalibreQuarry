"""5.14.1 (#450, #453): one book selector, the integrate split, and
annotation export beside the other annotation code."""

import ast
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from cquarry.db import CalibreDB
from cquarry.search import ParseException

import cquarry_cli
from cquarry_cli import integrate
from cquarry_cli.modes.export import _serialize
from cquarry_cli.targets import parse_ids, resolve_selection, resolve_targets

from _fixtures import build_library

SOURCE = Path(cquarry_cli.__file__).parent


def imported(path: Path) -> set[str]:
    names = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            names |= {f"{node.module}.{a.name}" for a in node.names}
            names.add(node.module)
    return names


class TestSelection(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        build_library(
            root / "metadata.db",
            [{"book_id": n, "title": f"Book {n}"} for n in (1, 2, 3)],
        )
        self.db = self.enterContext(CalibreDB(str(root / "metadata.db")))

    def test_ids(self):
        self.assertEqual(parse_ids("3, 1,,3"), [3, 1])
        self.assertEqual(resolve_selection(self.db, None, "3, 1,,3"), [1, 3])
        self.assertEqual(resolve_selection(self.db, "title:2", None), [2])
        self.assertEqual(resolve_selection(self.db, None, None), [])

    def test_every_unknown_id_is_named(self):
        with self.assertRaisesRegex(ValueError, "unknown book ids 8, 9 "):
            resolve_selection(self.db, None, "9,1,8")
        with self.assertRaisesRegex(ValueError, "unknown book id 9 "):
            resolve_selection(self.db, None, "9")
        many = ",".join(str(n) for n in range(10, 30))
        with self.assertRaisesRegex(ValueError, r"16, 17, \.\.\. "):
            resolve_selection(self.db, None, many)

    def test_bad_lists(self):
        with self.assertRaisesRegex(ValueError, "invalid book id 'x'; --ids takes"):
            parse_ids("1,x")
        with self.assertRaisesRegex(ValueError, "--remove-ids names no annotation"):
            parse_ids(" , ", "--remove-ids", "annotation")

    def test_a_search_that_does_not_parse(self):
        with self.assertRaises(ParseException):
            resolve_selection(self.db, 'title:"', None)
        with self.assertRaisesRegex(ValueError, "could not parse"):
            resolve_targets(self.db, SimpleNamespace(search='title:"', ids=None))

    def test_ai_listing_writes_whole_series_numbers(self):
        book = self.db.get_book(1) | {"series": "Dune", "series_index": 4.0}
        for index, text in ((4.0, "(Dune #4)"), (4.5, "(Dune #4.5)")):
            stream = io.StringIO()
            _serialize([book | {"series_index": index}], stream, "ai", {}, None)
            self.assertIn(text, stream.getvalue())


class TestStructure(unittest.TestCase):
    def test_integrate_still_resolves_the_moved_names(self):
        for name in ("run_flush", "plan_merge", "_print_plan", "POLISH_OPS"):
            self.assertIsNotNone(getattr(integrate, name))
        with self.assertRaises(AttributeError):
            integrate.no_such_verb

    def test_a_patch_on_integrate_reaches_the_verbs(self):
        for path in (SOURCE / "integrate_verbs").glob("*.py"):
            self.assertFalse(
                {
                    "cquarry.write.WritableCalibreDB",
                    "cquarry_cli.epubdates.normalize_epub",
                    "cquarry_cli.epub_archive.inspect_metadata_edit",
                }
                & imported(path),
                path.name,
            )
        with mock.patch.object(integrate, "_flush_read_back", return_value=[1]):
            self.assertEqual(integrate._flush_read_back(None, None), [1])
        self.assertTrue(callable(integrate._flush_read_back))

    def test_annotations_do_not_import_export(self):
        self.assertNotIn(
            "cquarry_cli.modes.export", imported(SOURCE / "modes" / "annotations.py")
        )
        self.assertNotIn(
            "cquarry_cli.modes.annotations", imported(SOURCE / "modes" / "export.py")
        )


if __name__ == "__main__":
    unittest.main()
