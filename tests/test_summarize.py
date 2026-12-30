"""--search QUERY --summarize (#513), through the command line."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from cquarry.write import WritableCalibreDB, create_library

from cquarry_cli.cli import main
from cquarry_cli.modes.summarize import TOP_VALUES, summarize_field


class TestSummarizeField(unittest.TestCase):
    def test_the_three_states(self):
        self.assertEqual(
            summarize_field([None, "", []]),
            {"state": "empty", "books": 0, "missing": 3},
        )
        self.assertEqual(
            summarize_field(["Ace", None, "Ace"]),
            {"state": "uniform", "books": 2, "missing": 1, "value": "Ace"},
        )
        self.assertEqual(
            summarize_field([3, 9, 3], ranged=True),
            {
                "state": "mixed", "books": 3, "missing": 0, "distinct": 2,
                "min": 3, "max": 9,
                "top": [{"value": 3, "books": 2}, {"value": 9, "books": 1}],
            },
        )  # fmt: skip

    def test_lists_are_compared_whole_and_counted_by_item(self):
        entry = summarize_field([["A", "B"], ["A"]])
        self.assertEqual(entry["state"], "mixed")
        self.assertEqual(
            entry["top"], [{"value": "A", "books": 2}, {"value": "B", "books": 1}]
        )

    def test_false_and_zero_are_values(self):
        self.assertEqual(summarize_field([False, False])["state"], "uniform")
        self.assertEqual(summarize_field([0, None])["missing"], 1)

    def test_nan_is_a_missing_value(self):
        # #531: a NaN out of a float column is missing, not a value that
        # orders unpredictably in min/max or emits invalid JSON.
        entry = summarize_field([1.5, float("nan"), 2.5], ranged=True)
        self.assertEqual(entry["missing"], 1)
        self.assertEqual(entry["min"], 1.5)
        self.assertEqual(entry["max"], 2.5)
        self.assertNotIn("NaN", json.dumps(entry))

    def test_only_the_commonest_values_are_listed(self):
        entry = summarize_field([str(n) for n in range(TOP_VALUES + 3)])
        self.assertEqual(entry["distinct"], TOP_VALUES + 3)
        self.assertEqual(len(entry["top"]), TOP_VALUES)


class TestSummarizeMode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        library = cls.root / "library"
        cls.db_path = str(library / "metadata.db")
        create_library(cls.root / "library")
        with WritableCalibreDB(cls.db_path) as wdb:
            for label, kind in (("owned", "bool"), ("cost", "float")):
                wdb.create_custom_column(
                    label, label.title(), kind, is_multiple=False, editable=True
                )
            for n, (publisher, rating) in enumerate(
                (("Ace", 4), ("Tor", 3), (None, 4))
            ):
                book = wdb.add_book(
                    f"Book {n}", ["Le Guin"], tags=["SF", f"T{n}"], publisher=publisher,
                    pubdate=f"197{n}-01-02", rating=rating,
                )  # fmt: skip
                wdb.set_custom_column(book, "owned", True)
                if n:
                    wdb.set_custom_column(book, "cost", n * 1.5)
            wdb.add_book("Other", ["Someone"])

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--db", self.db_path, *map(str, argv)])
        return code, out.getvalue(), err.getvalue()

    def test_the_listing(self):
        code, out, err = self.cli(
            "--search", "author:guin", "--summarize",
            "--show-custom", "owned", "--show-custom", "cost",
        )  # fmt: skip
        self.assertEqual(code, 0, err)
        lines = [" ".join(line.split()) for line in out.splitlines()]
        for line in (
            "=== Summary for 'author:guin' (3 books) ===",
            "authors Le Guin",
            "series (none)",
            "publisher [various] (2 distinct) Ace (1), Tor (1) [missing: 1/3]",
            "tags [various] (4 distinct) SF (3), T0 (1), T1 (1), T2 (1)",
            "pubdate [various] (3 distinct) 1970-01-02 to 1972-01-02",
            "rating [various] (2 distinct) 3 to 4",
            "has_cover no",
            "#owned yes",
            "#cost [various] (2 distinct) 1.5 to 3 [missing: 1/3]",
        ):
            self.assertIn(line, lines)

    def test_limit_zero_conflicts_and_offset_zero_does_not(self):
        # #531: --limit 0 is a real choice, not the parser default, so it
        # conflicts like any other window; --offset 0 IS the default and
        # composes freely.
        code, _out, err = self.cli(
            "--search", "author:guin", "--summarize", "--limit", "0"
        )  # fmt: skip
        self.assertEqual(code, 2)
        self.assertIn("--limit", err)
        code, out, err = self.cli(
            "--search", "author:guin", "--summarize", "--offset", "0"
        )  # fmt: skip
        self.assertEqual(code, 0, err)

    def test_json_and_restrict(self):
        code, out, _err = self.cli(
            "--search", "", "--restrict", "publisher:Ace or publisher:Tor",
            "--summarize", "--format", "json",
        )  # fmt: skip
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual((data["query"], data["books"]), ("", 2))
        self.assertEqual(data["fields"]["authors"]["value"], ["Le Guin"])
        self.assertEqual(data["fields"]["pubdate"]["max"], "1971-01-02")

    def test_no_match(self):
        code, out, err = self.cli("--search", "title:nope", "--summarize")
        self.assertEqual((code, out), (0, ""))
        self.assertIn("No books matched", err)
        code, out, _err = self.cli(
            "--search", "title:nope", "--summarize", "--format", "json"
        )
        self.assertEqual(json.loads(out)["fields"], {})

    def test_output_is_guarded(self):
        target = self.root / "summary.txt"
        self.assertEqual(
            self.cli("--search", "", "--summarize", "--output", target)[0], 0
        )
        self.assertIn("(4 books)", target.read_text())
        before = Path(self.db_path).read_bytes()
        code, _out, _err = self.cli(
            "--search", "", "--summarize", "--output", self.db_path
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(Path(self.db_path).read_bytes(), before)

    def test_what_it_cannot_be_combined_with(self):
        for argv in (
            ("--count",), ("--ids-only",), ("--template", "{id}"), ("--fields", "id"),
            ("--limit", "2"), ("--offset", "1"), ("--sort-by", "title"), ("--desc",),
            ("--show-id",), ("--format", "csv"),
        ):  # fmt: skip
            with self.subTest(argv=argv):
                code, out, err = self.cli("--search", "", "--summarize", *argv)
                self.assertEqual((code, out), (2, ""), err)
                self.assertIn("ERROR", err)
        self.assertEqual(self.cli("--stats", "--summarize")[0], 2)
        code, _out, err = self.cli(
            "--search", "", "--summarize", "--show-custom", "nope"
        )
        self.assertEqual(code, 1)
        self.assertIn("nope", err)

    def test_a_bad_query_exits_1(self):
        self.assertEqual(self.cli("--search", "(title:x", "--summarize")[0], 1)


if __name__ == "__main__":
    unittest.main()
