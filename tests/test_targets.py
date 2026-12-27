"""5.13.1 (#433): a blank ``--search`` or ``--ids`` never picks books."""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cquarry_cli.cli import main

from _fixtures import build_library

_VERBS = {
    "convert": ("--to", "EPUB"),
    "polish": ("--polish-ops", "smarten"),
    "cover": ("--remove-cover",),
    "cover-source": (),
    "export": ("--dest", "out"),
    "flush": (),
    "backfill": (),
    "catalog-epub": ("--dest", "out.epub"),
    "catalog-bibtex": ("--dest", "out.bib"),
    "fts-index": ("--queue-reindex",),
    "edit": (),
}


class TestBlankSelectors(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / "library").mkdir()
        self.db = self.root / "library" / "metadata.db"
        build_library(self.db, [{"book_id": n, "title": f"B{n}"} for n in (1, 2)])
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main(["run", *map(str, argv)])
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def test_every_verb_refuses(self):
        before = self.db.read_bytes()
        for verb, extra in _VERBS.items():
            extra = [str(self.root / a) if a.startswith("out") else a for a in extra]
            for chosen, messages in (
                (("--search", ""), ("--search is blank",)),
                (("--search", "   "), ("--search is blank",)),
                (("--ids", ""), ("--ids names no book",)),
                (("--ids", " , "), ("--ids names no book",)),
                (("--search", "", "--ids", "1"), ("exclusive", "exactly one")),
                (("--search", "true", "--ids", ""), ("exclusive", "exactly one")),
            ):
                for apply in ((), ("--apply",)):
                    with self.subTest(verb=verb, chosen=chosen, apply=bool(apply)):
                        code, out, err = self.cli(
                            verb, "--db", self.db, *extra, *chosen, *apply
                        )
                        self.assertEqual((code, out), (2, ""), (verb, err))
                        self.assertTrue(any(m in err for m in messages), err)
        self.assertEqual(self.db.read_bytes(), before)

    def test_a_blank_reindex_scope_is_not_the_whole_library(self):
        for ids in ("", " , "):
            code, _out, err = self.cli(
                "annotations", "--db", self.db, "--reindex", "--ids", ids
            )
            self.assertEqual(code, 2)
            self.assertIn("at least one book id", err)

    def test_true_names_every_book(self):
        code, out, err = self.cli(
            "cover", "--db", self.db, "--remove-cover", "--search", "true"
        )
        self.assertEqual(code, 0, err)
        self.assertIn("1", out)
        self.assertIn("2", out)


if __name__ == "__main__":
    unittest.main()
