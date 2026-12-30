"""The cquarry 1.29.5 adoption seam: piped-stored comma authors answer
on the read surfaces this frontend rides (issue #79, the
#66/#52/#49/#42/#35/#14 floor-adoption precedent).

cquarry's create path stores a comma-bearing byline as a piped artifact
row ("Last| First", the 1.26.3 shape), and before 1.29.3 every read
surface matched the stored spelling only: a patron query
`authors:="Last, First"` -- the display form every human writes -- came
back empty over the piped rows, as did precedent-tag suggestions asked
in the display spelling. 1.29.3 (issues #20-#23) makes the display
comma form resolve on every read surface while the hydrated rows stay
raw piped, so the existing unpipe_author display sites keep their
contract. The version-gated class pins the shape this repo consumes at
its own seams: the quoted display-form search through the engine every
search surface routes through, the raw-piped hydration the display
sites ride, and the run tier's precedent wrapper (run.py
`_precedent_tags`) answering on both spellings -- the raw stored
spelling it actually hands it, and the display comma form the fix
added.
"""

import os
import sqlite3
import tempfile
import unittest

from cquarry.db import CalibreDB

from _fixtures import build_library
from cquarry_cli import run as _run


class TestPipedAuthorReadSurfaces(unittest.TestCase):
    """Three books: two by the same piped comma author (one tagged,
    one not) and one by a second piped author, so the positive search
    matches exactly its own author's books and the precedent call
    answers only from that author's books. The author rows are flipped
    to the piped create shape after seeding (the 1.26.3 artifact form
    the real create path stores)."""

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.addCleanup(os.unlink, self.db_path)
        build_library(
            self.db_path,
            books=(
                {
                    "book_id": 1,
                    "title": "The Warden's Key",
                    "authors": ("Kemp, Paul",),
                    "tags": ("Fantasy", "Adventure"),
                },
                {
                    "book_id": 2,
                    "title": "The Hollow Crown",
                    "authors": ("Kemp, Paul",),
                },
                {
                    "book_id": 3,
                    "title": "Other Roads",
                    "authors": ("Stirling, S. M.",),
                    "tags": ("Alternate History",),
                },
            ),
        )
        con = sqlite3.connect(self.db_path)
        try:
            # The pipe-import artifact: the create path's stored
            # spelling of each display form, already in the table.
            for piped, display in (
                ("Kemp| Paul", "Kemp, Paul"),
                ("Stirling| S. M.", "Stirling, S. M."),
            ):
                con.execute(
                    "UPDATE authors SET name = ? WHERE name = ?", (piped, display)
                )
            con.commit()
        finally:
            con.close()

    def test_display_comma_search_finds_piped_rows(self):
        # Pre-1.29.3 both queries came back empty: the read surface
        # matched the stored piped spelling only.
        with CalibreDB(self.db_path) as db:
            self.assertEqual(set(db.search('authors:="Kemp, Paul"')), {1, 2})
            self.assertEqual(set(db.search('authors:="Stirling, S. M."')), {3})

    def test_first_name_only_search_matches_nothing(self):
        # No author ROW is named "Paul"; the piped storage never splits,
        # and a read surface that started matching the halves would
        # break the exact-match contract the quoted form documents.
        with CalibreDB(self.db_path) as db:
            self.assertEqual(set(db.search('authors:="Paul"')), set())

    def test_hydrated_rows_stay_raw_piped(self):
        with CalibreDB(self.db_path) as db:
            self.assertEqual(db.get_book(1)["authors"], ["Kemp| Paul"])
            self.assertEqual(db.get_book(3)["authors"], ["Stirling| S. M."])

    def test_precedent_tags_answer_on_both_spellings_through_the_wrapper(self):
        # run.py's _precedent_tags is the phase-3 tag-by-precedent
        # seam: the run tier hands it the dossier's raw piped names,
        # which always resolved; the display comma form is what 1.29.3
        # added (pre-fix it came back empty). The wrapper now answers
        # either way, and only from the named author's books.
        piped = _run._precedent_tags(self.db_path, ["Kemp| Paul"])
        display = _run._precedent_tags(self.db_path, ["Kemp, Paul"])
        self.assertEqual(set(piped), {"Fantasy", "Adventure"})
        self.assertEqual(set(display), {"Fantasy", "Adventure"})

    def test_template_and_summarize_show_display_spellings(self):
        # #531: --template and --summarize join the display surfaces
        # that unpipe the stored artifact spelling; the aggregate
        # counts equivalent spellings together.
        import contextlib
        import io
        import json

        from cquarry_cli.cli import main

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(
                [
                    "--db",
                    self.db_path,
                    "--search",
                    'authors:="Kemp, Paul"',
                    "--template",
                    "{authors}",
                ]
            )
        self.assertEqual(code, 0, err.getvalue())
        text = out.getvalue()
        self.assertNotIn("Kemp| Paul", text)
        self.assertEqual(text.splitlines().count("Kemp, Paul"), 2)

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(
                [
                    "--db",
                    self.db_path,
                    "--search",
                    "",
                    "--summarize",
                    "--format",
                    "json",
                ]
            )
        self.assertEqual(code, 0, err.getvalue())
        authors = json.loads(out.getvalue())["fields"]["authors"]
        self.assertEqual(
            [top["value"] for top in authors["top"]],
            ["Kemp, Paul", "Stirling, S. M."],
        )
        self.assertEqual(authors["top"][0]["books"], 2)


if __name__ == "__main__":
    unittest.main()
