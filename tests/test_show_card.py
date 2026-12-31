"""``--show-card``: the book card (#362)."""

import contextlib
import io
import json
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from _fixtures import build_library
from cquarry.write import WritableCalibreDB

from cquarry_cli import style
from cquarry_cli.cli import main
from cquarry_cli.modes import card

ANSI = re.compile(r"\x1b\[[0-9;]*m")
RICH = (
    "<div><p>First <b>bold <i>both</i></b> and <u>under</u>.</p>"
    "<p>Two<br class='x'/>lines</p><h3>Inside</h3><ul><li><p>one</p></li><li>two</li></ul>"
    "<blockquote><p>Said</p><p>twice</p></blockquote>after</div>"
)


class CardCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        library = self.root / "library"
        library.mkdir()
        self.db_path = str(library / "metadata.db")
        self.config = {}
        build_library(
            self.db_path,
            [
                {
                    "book_id": 1,
                    "title": "The Long Way",
                    "authors": ("Ann Author", "Bo Writer"),
                    "series": "Roads",
                    "series_index": 2.0,
                    "tags": ("Travel", "Food"),
                    "languages": ("eng",),
                    "publisher": "A Press",
                    "pubdate": "2020-02-03",
                    "identifiers": {"isbn": "9780306406157"},
                    "formats": [("EPUB", "x", 2048)],
                },
                {"book_id": 2, "title": "Bare", "pubdate": "0101-01-01"},
            ],
        )
        with WritableCalibreDB(self.db_path) as db:
            db.create_custom_column("audience", "Audience", "text", is_multiple=True)
            db.create_custom_column("owned", "Owned", "bool")
            db.set_custom_column(1, "audience", ["Adult"])
            db.set_custom_column(1, "owned", False)
        self.comments(1, RICH)
        self.enterContext(
            mock.patch.object(card, "load_config", side_effect=lambda: self.config)
        )

    def comments(self, book_id, html):
        with WritableCalibreDB(self.db_path) as db:
            db.set_comments(book_id, html)

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main(["--db", self.db_path, *map(str, args)])
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def card(self, *args, book=1):
        code, out, err = self.cli("--show-card", book, *args)
        self.assertEqual(code, 0, err)
        return out

    def body(self, *args, book=1):
        """The card's text rows without the frame."""
        rows = self.card(*args, book=book).splitlines()
        self.assertEqual(len({style.cell_width(row) for row in rows}), 1)
        return [row[2:-2].rstrip() for row in rows[1:-1]]


class TestCard(CardCase):
    def test_the_default_card_is_only_the_core(self):
        self.assertEqual(
            self.body(),
            [
                "The Long Way",
                "Roads · Book 2",
                "Ann Author & Bo Writer",
                "",
                "ABOUT",
                "First bold both and under.",
                "",
                "Two",
                "lines",
                "",
                "Inside",
                "- one",
                "- two",
                "",
                "> Said",
                "> twice",
                "",
                "after",
            ],
        )

    def test_missing_parts_leave_no_trace(self):
        body = self.body("--card-fields", "all", book=2)
        self.assertEqual(body[0], "Bare")
        text = "\n".join(body)
        for label in ("ABOUT", "Book 1", "Published", "Publisher", "Tags", "Pages"):
            self.assertNotIn(label, text)

    def test_chosen_fields_keep_the_card_s_order(self):
        body = self.body("--card-fields", "id, tags,publisher,#audience,#owned")
        self.assertEqual(
            body[-5:],
            [
                "Publisher  A Press",
                "Tags       Food, Travel",
                "Book ID    1",
                "Audience   Adult",
                "Owned      no",
            ],
        )
        everything = "\n".join(self.body("--card-fields", "all"))
        for text in ("2020-02-03", "isbn:9780306406157", "EPUB", "2.0 KiB", "eng"):
            self.assertIn(text, everything)

    def test_configured_fields_and_the_override(self):
        self.config = {
            "db_path": "x",
            "book_card": {
                "fields": {"tags": True, "publisher": False},
                "columns": ["#audience", "#elsewhere"],
            },
        }
        code, out, err = self.cli("--show-card", 1)
        self.assertEqual(code, 0)
        self.assertIn("Food, Travel", out)
        self.assertIn("Adult", out)
        self.assertNotIn("A Press", out)
        self.assertIn("no column #elsewhere", err)
        self.assertNotIn("Travel", self.card("--card-fields", "none"))

    def test_settings_that_cannot_be_used(self):
        for section in (
            [],
            {"cover": "beside"},
            {"fields": ["tags"]},
            {"fields": {"tags": "yes"}},
            {"fields": {"nope": True}},
            {"columns": "#audience"},
            {"columns": ["audience"]},
            {"width": 10},
            {"width": True},
            {"description_lines": -1},
        ):
            with self.subTest(section):
                self.config = {"book_card": section}
                code, out, err = self.cli("--show-card", 1)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("book_card", err)
        self.config = {}
        for value in ("nope", "tags,,id", "#", ""):
            with self.subTest(value):
                self.assertEqual(
                    self.cli("--show-card", 1, "--card-fields", value)[0], 2
                )

    def test_a_long_description_is_cut_until_asked_for(self):
        self.comments(1, "".join(f"<p>Paragraph {n}</p>" for n in range(30)))
        body = self.body()
        self.assertIn("20 more lines: add --card-full", body)
        self.assertNotIn("Paragraph 10", body)
        self.assertIn("Paragraph 29", self.body("--card-full"))
        self.config = {"book_card": {"description_lines": 0}}
        self.assertIn("30 more lines: add --card-full", self.body())
        self.config = {"book_card": {"description_lines": 58}}
        self.assertIn("Paragraph 29", self.body())

    def test_wide_characters_and_narrow_cards_keep_the_frame(self):
        with WritableCalibreDB(self.db_path) as db:
            db.update_title(1, "日本語のとても長い題名 " * 6 + "e\u0301" * 40)
        self.comments(1, "<p>" + "説明" * 60 + "</p><p>" + "x" * 200 + "</p>")
        for width in (24, 40, 78, 120):
            with self.subTest(width):
                self.config = {"book_card": {"width": width}}
                self.body("--card-fields", "all,#audience")
                rows = self.card().splitlines()
                self.assertEqual(style.cell_width(rows[0]), width)

    def test_control_characters_never_reach_the_terminal(self):
        with WritableCalibreDB(self.db_path) as db:
            db.update_title(1, "Bad\x1b[31m title\x07")
            db.set_custom_column(1, "audience", ["\x1b]0;x\x07"])
        self.comments(
            1,
            "<p>a\x1b[2Jb</p><script>evil()</script>"
            '<p onclick="x">c <a href="http://e.example">link</a> &#27;[1m</p>',
        )
        with mock.patch.object(style, "use_color", return_value=True):
            shown = ANSI.sub("", self.card("--card-fields", "all,#audience"))
        self.assertNotRegex(shown, r"[\x00-\x09\x0b-\x1f\x7f-\x9f]")
        self.assertNotIn("evil", shown)
        self.assertNotIn("e.example", shown)
        self.assertIn("c link", shown)

    def test_plain_comments_keep_their_paragraphs(self):
        self.comments(1, "One & two\nnext a<b\n\n  \nLast")
        body = self.body()
        self.assertEqual(
            body[body.index("ABOUT") + 1 :], ["One & two", "next a<b", "", "Last"]
        )

    def test_blocks_that_only_divide_do_not_run_together(self):
        self.comments(
            1,
            "<div>one</div><div>two</div><table><tr><td>a</td><td>b</td></tr></table>",
        )
        body = self.body()
        self.assertEqual(
            [" ".join(r.split()) for r in body[body.index("ABOUT") + 1 :] if r],
            ["one", "two", "a b"],
        )

    def test_nested_lists_and_unclosed_tags(self):
        self.comments(
            1, "<ul><li><p>a</p><p>b</p><ul><li><p>c</p></li></ul></li><li>d</li></ul>"
        )
        body = self.body()
        self.assertEqual(
            body[body.index("ABOUT") + 1 :], ["- a", "  b", "  - c", "- d"]
        )
        start = time.monotonic()
        card._description("<blockquote>" * 20_000 + "<li>" * 20_000)
        self.assertLess(time.monotonic() - start, 5)

    def test_deeply_nested_lists_hold_width_24(self):
        # Issue #520: vir-tui 2.14.1's shared-prefix width bug let deeply
        # nested list blocks measure 29 and 30 cells on a 24-cell card,
        # in ANSI and plain modes alike; the 2.14.2 reconciliation holds
        # every row at the frame width. CJK and combining marks ride in
        # the same body so the narrow-character path is covered too.
        self.config = {"book_card": {"width": 24}}
        self.comments(
            1,
            "<ul><li>" * 12 + "<b>Nested hello</b> 説明 e\u0301" + "</li></ul>" * 12,
        )
        for color in (False, True):
            with self.subTest(color=color):
                if color:
                    with mock.patch.object(style, "use_color", return_value=True):
                        shown = self.card("--card-full")
                else:
                    shown = self.card("--card-full")
                for row in shown.splitlines():
                    # SGR stripped first (the issue's acceptance shape):
                    # cell_width counts display cells, never escapes.
                    self.assertEqual(style.cell_width(ANSI.sub("", row)), 24, repr(row))
        # The 12-level indent consumes most of a 24-cell card, so the
        # body wraps hard; the acceptance contract is that every wrapped
        # fragment survives. Join the fragments without their indent and
        # marker spaces and the body reads back whole.
        fragments = [
            ANSI.sub("", row[2:-2]).strip()
            for row in self.card("--card-full").splitlines()[1:-1]
        ]
        joined = "".join(fragments)
        self.assertIn("Nestedhello", joined)
        self.assertIn("説明", joined)
        self.assertIn("e\u0301", joined)

    def test_color_changes_nothing_but_color(self):
        plain = self.card("--card-fields", "all")
        with mock.patch.object(style, "use_color", return_value=True):
            shown = self.card("--card-fields", "all")
        self.assertIn("\x1b[1mbold", shown)
        self.assertIn("\x1b[1;3mboth", shown)
        self.assertIn("\x1b[4munder", shown)
        self.assertEqual(ANSI.sub("", shown), plain)

    def test_output_files_and_exit_codes(self):
        path = self.root / "card.txt"
        with mock.patch.object(style, "use_color", return_value=True):
            code, out, _err = self.cli("--show-card", 1, "--output", path)
        self.assertEqual((code, out), (0, ""))
        self.assertEqual(path.read_text(), self.card())
        for argv, expected in (
            (("--show-card", "99"), 1),
            (("--show-card", "-1"), 1),
            (("--show-card", "x"), 2),
            (("--show-card", "1", "--format", "json"), 2),
            (("--show-card", "1", "--book", "1"), 2),
            (("--show-card", "1", "--restrict", "tags:x"), 2),
            (("--card-full",), 2),
            (("--book", "1", "--card-fields", "id"), 2),
        ):
            with self.subTest(argv):
                self.assertEqual(self.cli(*argv)[0], expected)

    def test_a_terminal_narrower_than_the_setting(self):
        class Terminal(io.StringIO):
            def isatty(self):
                return True

        out = Terminal()
        with (
            contextlib.redirect_stdout(out),
            mock.patch.dict(os.environ, {"COLUMNS": "50", "NO_COLOR": "1"}),
        ):
            self.assertEqual(main(["--db", self.db_path, "--show-card", "1"]), 0)
        self.assertEqual({len(r) for r in out.getvalue().splitlines()}, {50})
        self.assertNotIn("\x1b", out.getvalue())

    def test_an_ascii_only_terminal(self):
        with WritableCalibreDB(self.db_path) as db:
            db.update_title(1, "Résumé")
        raw = io.BytesIO()
        with contextlib.redirect_stdout(io.TextIOWrapper(raw, encoding="ascii")) as out:
            self.assertEqual(main(["--db", self.db_path, "--show-card", "1"]), 0)
            out.flush()
            rows = raw.getvalue().decode("ascii").splitlines()
        self.assertIn("| R?sum? ", rows[1])
        self.assertIn("| Roads - Book 2 ", rows[2])
        self.assertEqual({len(row) for row in rows}, {78})


class TestDocumentation(unittest.TestCase):
    def test_the_example_configuration_lists_every_setting(self):
        doc = Path(__file__).parents[1] / "docs" / "book-card.md"
        example = json.loads(
            re.search(r"```json\n(.*?)```", doc.read_text(), re.DOTALL)[1]
        )
        section = example["book_card"]
        self.assertEqual(list(section["fields"]), list(card.FIELDS))
        self.assertFalse(any(section["fields"].values()))
        self.assertEqual(
            card.read_settings({"book_card": {**section, "columns": []}}),
            card.Settings(),
        )


if __name__ == "__main__":
    unittest.main()
