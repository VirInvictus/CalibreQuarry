"""--batch-rename-tag, --batch-set-template and --batch-set-column-template
(#512), through the command line."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cquarry.db import CalibreDB
from cquarry.write import WritableCalibreDB, create_library

from cquarry_cli.cli import main


class _Terminal(io.StringIO):
    def isatty(self):
        return True


class _Library(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        library = self.root / "library"
        self.db_path = str(library / "metadata.db")
        create_library(self.root / "library")
        with WritableCalibreDB(self.db_path) as wdb:
            for label, kind in (
                ("decade", "text"),
                ("year", "int"),
                ("status", "text"),
            ):
                wdb.create_custom_column(
                    label, label.title(), kind, is_multiple=False, editable=True
                )
            add = wdb.add_book
            self.one = add("One", ["A"], tags=["Scifi", "Keep"], pubdate="1969-03-01")
            self.two = add("Two", ["B", "C"], tags=["Keep"], pubdate="1974-01-01")
            self.three = add("Three", ["A"], tags=["Scifi", "Classic"], series="Hain")
            self.outside = add("Outside", ["A"], tags=["Scifi"])
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--db", self.db_path, *map(str, argv)])
        return code, out.getvalue(), err.getvalue()

    def edit(self, *argv, ids=None):
        ids = ids or f"{self.one},{self.two},{self.three}"
        return self.cli("--ids", ids, *argv)

    def apply(self, *argv, ids=None):
        return self.edit(
            *argv, "--apply", "--backup-dir", self.root / "backup", ids=ids
        )

    def select(self, answers, *argv):
        """--apply --select, answered from a terminal."""
        with (
            mock.patch("sys.stdin", _Terminal(answers)),
            mock.patch("sys.stderr", _Terminal()) as err,
            contextlib.redirect_stdout(io.StringIO()) as out,
        ):
            code = main(
                ["--db", self.db_path, "--ids", f"{self.one},{self.two},{self.three}",
                 *argv, "--select", "--apply", "--backup-dir", str(self.root / "backup")]
            )  # fmt: skip
        return code, out.getvalue(), err.getvalue()

    def books(self):
        with CalibreDB(self.db_path) as db:
            return {b["id"]: b for b in db.get_all_books()}

    def column(self, label):
        with CalibreDB(self.db_path) as db:
            return db.load_custom_column(label)


class TestRenameTag(_Library):
    def test_only_targeted_books_that_carry_the_tag_change(self):
        code, out, err = self.apply(
            "--batch-rename-tag", "scifi", "Science Fiction", "--format", "json"
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(
            [r["status"] for r in json.loads(out)["results"]],
            ["applied", "already-so", "applied"],
        )
        books = self.books()
        self.assertEqual(books[self.one]["tags"], ["Keep", "Science Fiction"])
        self.assertEqual(books[self.two]["tags"], ["Keep"])
        self.assertEqual(books[self.three]["tags"], ["Classic", "Science Fiction"])
        self.assertEqual(books[self.outside]["tags"], ["Scifi"])

    def test_the_new_name_takes_the_librarys_spelling(self):
        # Adding "classic" would re-case the shared row, on every book.
        self.assertEqual(
            self.apply("--batch-rename-tag", "Scifi", "classic", ids=str(self.one))[0],
            0,
        )
        books = self.books()
        self.assertEqual(books[self.one]["tags"], ["Classic", "Keep"])
        self.assertEqual(books[self.three]["tags"], ["Classic", "Scifi"])

    def test_a_change_of_case_is_refused(self):
        code, _out, err = self.apply("--batch-rename-tag", "Scifi", "SciFi")
        self.assertEqual(code, 2)
        self.assertIn("--rename-entity", err)
        self.assertEqual(self.edit("--batch-rename-tag", "Scifi", " ")[0], 2)

    def test_the_label_shows_the_librarys_spelling(self):
        # #534: the reports used the user's spelling even when the
        # library's row differs only in case, so dry run, preview and
        # apply all showed a rename the write does not do.
        code, out, _err = self.edit("--batch-rename-tag", "scifi", "classic")
        self.assertEqual(code, 0)
        self.assertIn("rename tag 'scifi' to 'Classic'", out)

    def test_select_renames_only_on_the_approved_books(self):
        code, _out, err = self.select("n\ny\n", "--batch-rename-tag", "Scifi", "SF")
        self.assertEqual(code, 0, err)
        books = self.books()
        self.assertEqual(books[self.one]["tags"], ["Keep", "Scifi"])
        self.assertEqual(books[self.three]["tags"], ["Classic", "SF"])

    def test_the_preview_shows_each_book(self):
        before = Path(self.db_path).read_bytes()
        code, out, err = self.edit(
            "--batch-rename-tag", "Scifi", "SF", "--preview", "--format", "json"
        )
        self.assertEqual(code, 0, err)
        changed = json.dumps(json.loads(out)["preview"])
        self.assertIn('"SF"', changed)
        self.assertEqual(Path(self.db_path).read_bytes(), before)


class TestTemplates(_Library):
    def test_each_book_gets_its_own_value(self):
        code, out, err = self.apply(
            "--batch-set-column-template", "decade", "{pubyear:.3}0s",
            "--batch-set-column-template", "#year", "{pubyear}",
            "--batch-set-template", "Title", "{title} by {authors}",
            ids=f"{self.one},{self.two}",
        )  # fmt: skip
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.column("decade"), {self.one: "1960s", self.two: "1970s"})
        self.assertEqual(self.column("year"), {self.one: 1969, self.two: 1974})
        self.assertEqual(self.books()[self.two]["title"], "Two by B & C")

    def test_a_separator_only_rendering_is_refused(self):
        # #534: a rendering that is only separators splits to no names,
        # and the authors action would take that as a clear. The bind
        # refuses naming the book instead. Placeholders alone are not a
        # template, so the value rides in through a field: book one's
        # publisher is exactly "&" (an authors separator).
        from cquarry.write import WritableCalibreDB

        with WritableCalibreDB(self.db_path) as wdb:
            wdb.set_publisher(self.one, "&")
        code, _out, err = self.edit(
            "--batch-set-template", "authors", "{publisher}", ids=str(self.one)
        )
        self.assertEqual(code, 2)
        self.assertIn("splits to no names", err)
        self.assertIn(str(self.one), err)

    def test_values_come_from_before_the_edit(self):
        self.apply(
            "--batch-set-title", "Changed",
            "--batch-set-column-template", "decade", "{title}",
            ids=str(self.one),
        )  # fmt: skip
        self.assertEqual(self.column("decade"), {self.one: "One"})

    def test_a_book_without_a_named_value_is_left_and_reported(self):
        code, _out, err = self.apply(
            "--batch-set-template", "title", "{series}: {title}"
        )
        self.assertEqual(code, 0)
        self.assertIn(f"2 book(s) lack a value it names and stay as they are: "
                      f"{self.one}, {self.two}", err)  # fmt: skip
        titles = [self.books()[b]["title"] for b in (self.one, self.two, self.three)]
        self.assertEqual(titles, ["One", "Two", "Hain: Three"])
        self.assertEqual(
            self.edit("--batch-set-template", "title", "{series}", "--quiet")[2], ""
        )

    def test_list_fields_split_the_way_the_template_joins_them(self):
        self.apply(
            "--batch-set-template", "authors", "{authors} & D",
            "--batch-set-template", "tags", "{tags}, {pubyear}",
            ids=str(self.two),
        )  # fmt: skip
        book = self.books()[self.two]
        self.assertEqual(book["authors"], ["B", "C", "D"])
        self.assertEqual(book["tags"], ["1974", "Keep"])

    def test_a_value_the_field_refuses_rolls_everything_back(self):
        code, _out, err = self.apply(
            "--batch-set-title", "Changed",
            "--batch-set-template", "series_index", "{title}",
            ids=str(self.three),
        )  # fmt: skip
        self.assertEqual(code, 1)
        self.assertIn("series index must be a number, got 'Three'", err)
        self.assertEqual(self.books()[self.three]["title"], "Three")

    def test_bad_requests_exit_2_before_anything_opens_for_writing(self):
        with mock.patch("cquarry.write.WritableCalibreDB") as writer:
            for argv, message in (
                (("--batch-set-template", "title", "{nope}"), "unknown field"),
                (("--batch-set-template", "title", "{title"), "brace"),
                (("--batch-set-template", "title", "plain"), "names no field"),
                (("--batch-set-template", "rating", "{title}"), "can't set 'rating'"),
                (("--batch-set-template", "title", "{#nope}"), "unknown custom column"),
                (("--batch-set-column-template", "#Status", "{title}"), "is banned"),
                (("--batch-set-column-template", "status", "{title}"), "is banned"),
                (("--batch-set-column-template", "date_read", "{title}"), "is banned"),
                (("--batch-set-column-template", "#", "{title}"), "label is blank"),
                (("--batch-set-column-template", "decade", ""), "empty value"),
            ):
                with self.subTest(argv=argv):
                    code, _out, err = self.apply(*argv)
                    self.assertEqual(code, 2, err)
                    self.assertIn(message, err)
        writer.assert_not_called()

    def test_select_sets_only_the_approved_books(self):
        code, _out, err = self.select(
            "y\nn\nn\n", "--batch-set-template", "title", "{title}!"
        )
        self.assertEqual(code, 0, err)
        titles = [self.books()[b]["title"] for b in (self.one, self.two, self.three)]
        self.assertEqual(titles, ["One!", "Two", "Three"])

    def test_json_reports_each_book(self):
        code, out, err = self.apply(
            "--batch-set-template", "title", "{series}: {title}", "--format", "json"
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(
            [(r["id"], r["status"]) for r in json.loads(out)["results"]],
            [
                (self.one, "already-so"),
                (self.two, "already-so"),
                (self.three, "applied"),
            ],
        )

    def test_braces_stay_literal_in_the_other_verbs(self):
        self.apply("--batch-set-column", "decade", "{title}", ids=str(self.one))
        self.assertEqual(self.column("decade"), {self.one: "{title}"})

    def test_the_preview_shows_each_value(self):
        code, out, err = self.edit(
            "--batch-set-column-template", "decade", "{pubyear}", "--preview"
        )
        self.assertEqual(code, 0, err)
        self.assertIn("#decade: None -> '1969'", out)
        self.assertIn("#decade: None -> '1974'", out)
        self.assertEqual(self.column("decade"), {})


if __name__ == "__main__":
    unittest.main()
