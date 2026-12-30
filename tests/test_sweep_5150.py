"""5.15.0: ids from a pipe and the picker as targets (#454), --template (#449),
the editor retry, changed-part diffs and --select (#448), and run config with
the built-in field list (#451)."""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cquarry import search as engine_search
from cquarry.db import CalibreDB
from cquarry.write import WritableCalibreDB

from cquarry_cli import picker, setreview, style, textdiff
from cquarry_cli.cli import main
from cquarry_cli.modes.info import BUILTIN_FIELDS
from cquarry_cli.modes.template import FIELDS, BookTemplate, TemplateError

from _fixtures import build_library

BOOKS = [
    {
        "book_id": 1,
        "title": "Alpha",
        "authors": ("Ann Lee", "Bo Ray"),
        "tags": ("Old", "Kept"),
        "series": "Saga",
        "series_index": 4.0,
        "rating": 7,
        "identifiers": {"isbn": "9780000000002", "asin": "B0"},
        "formats": ("EPUB",),
        "timestamp": "2021-02-03 04:05:06+00:00",
    },
    {"book_id": 2, "title": "Beta", "tags": ("Old",)},
    {"book_id": 3, "title": "Gamma", "pubdate": "0101-01-01 00:00:00+00:00"},
]


class Terminal(io.StringIO):
    def isatty(self):
        return True


class LibraryCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / "library").mkdir()
        self.backups = self.root / "backups"
        self.backups.mkdir()
        self.db = str(self.root / "library" / "metadata.db")
        build_library(Path(self.db), BOOKS)
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )

    def cli(self, *argv, stdin="", terminal=False):
        out = io.StringIO()
        err = Terminal() if terminal else io.StringIO()
        given = Terminal(stdin) if terminal else io.StringIO(stdin)
        with (
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
            mock.patch.object(sys, "stdin", given),
        ):
            code = main(["--db", self.db, *argv])
        return code, out.getvalue(), err.getvalue()

    def apply(self, *argv, **kwargs):
        return self.cli(*argv, "--apply", "--backup-dir", str(self.backups), **kwargs)

    def tags(self) -> dict[int, list]:
        with CalibreDB(self.db) as db:
            return {b["id"]: sorted(b["tags"]) for b in db.get_all_books()}

    def pick(self, *ids):
        """The picker, answering with these books."""
        return mock.patch.object(picker, "choose_ids", return_value=list(ids))


class TestIdsFromStandardInput(LibraryCase):
    def test_set_mode_reads_lines_commas_and_repeats(self):
        code, _out, err = self.apply(
            "--ids", "-", "--batch-add-tag", "New", stdin="1\n2, 1\n\n"
        )
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(
            {i for i, tags in self.tags().items() if "New" in tags}, {1, 2}
        )

    def test_unusable_input_is_refused_before_anything_is_written(self):
        for given, why in (
            ("", "names no book"),
            (" \n,\n", "names no book"),
            ("id\n1\n", "invalid book id 'id'"),
            ("[1, 2]", "invalid book id"),
            ("1\n99\n", "unknown book id"),
        ):
            with self.subTest(given=given):
                code, out, err = self.apply(
                    "--ids", "-", "--batch-add-tag", "New", stdin=given
                )
                self.assertEqual((code, out), (2, ""))
                self.assertIn(why, err)
        self.assertEqual(list(self.backups.iterdir()), [])

    def test_run_verbs_book_and_edit_plans(self):
        code, out, err = self.cli(
            "run",
            "polish",
            "--ids",
            "-",
            "--polish-ops",
            "smarten",
            "--format",
            "json",
            stdin="1\n",
        )
        self.assertEqual(code, 0, err)
        self.assertIn("Alpha", out)
        code, out, _err = self.cli("--book", "-", "--format", "json", stdin="3\n1\n")
        self.assertEqual(
            (code, [b["book"]["id"] for b in json.loads(out)]), (0, [3, 1])
        )
        self.assertEqual(self.cli("--book", "-", stdin="x")[0], 2)
        code, out, _err = self.cli(
            "run", "edit", "--ids", "-", "--export", "-", stdin="2\n1\n"
        )
        self.assertEqual([b["id"] for b in json.loads(out)["books"]], [1, 2])

    def test_edit_refuses_two_readers_of_standard_input(self):
        code, _out, err = self.cli("run", "edit", "--ids", "-", terminal=True)
        self.assertEqual(code, 2)
        self.assertIn("which the editor needs", err)
        code, _out, err = self.cli("run", "edit", "--ids", "-", "--plan", "-")
        self.assertEqual(code, 2)
        self.assertIn("can't both read standard input", err)


class TestFromPick(LibraryCase):
    def test_picked_books_are_the_targets(self):
        with self.pick(3, 1):
            code, _out, err = self.apply("--from-pick", "--batch-add-tag", "New")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(
            {i for i, tags in self.tags().items() if "New" in tags}, {1, 3}
        )
        with self.pick(2):
            code, out, _err = self.cli("run", "edit", "--from-pick", "--export", "-")
        self.assertEqual([b["id"] for b in json.loads(out)["books"]], [2])

    def test_escape_writes_nothing(self):
        before = self.tags()
        with self.pick():
            code, out, _err = self.apply("--from-pick", "--batch-add-tag", "New")
            self.assertEqual((code, out), (0, "Nothing chosen. Nothing written.\n"))
            code, out, _err = self.apply(
                "--from-pick", "--batch-add-tag", "New", "--format", "json"
            )
            self.assertEqual((code, json.loads(out)["committed"]), (0, False))
            plan = self.root / "plan.json"
            code, _out, _err = self.cli(
                "run", "edit", "--from-pick", "--export", str(plan)
            )
            self.assertEqual((code, plan.exists()), (0, False))
        self.assertEqual(self.tags(), before)
        self.assertEqual(list(self.backups.iterdir()), [])

    def test_it_is_the_only_source(self):
        with self.assertRaises(SystemExit) as stopped:
            self.cli("--from-pick", "--ids", "1", "--batch-add-tag", "x")
        self.assertEqual(stopped.exception.code, 2)

    def test_refusals_come_before_the_picker_opens(self):
        with self.pick(1) as opened:
            for argv in (
                ("--from-pick",),
                ("--from-pick", "--batch-clear-rating"),
                ("--from-pick", "--batch-add-tag", "x", "--apply"),
                ("--restrict", "id:1", "--from-pick", "--batch-add-tag", "x"),
                ("run", "edit", "--from-pick", "--ids", "1", "--export", "-"),
                ("run", "edit", "--from-pick", "--plan", "x.json"),
            ):
                with self.subTest(argv=argv):
                    self.assertEqual(self.cli(*argv)[0], 2)
        opened.assert_not_called()

    def test_without_a_terminal_it_is_a_usage_error(self):
        with mock.patch.object(picker.os, "open", side_effect=OSError("no tty")):
            code, _out, err = self.cli("--from-pick", "--batch-add-tag", "x")
        self.assertEqual(code, 2)
        self.assertIn("--from-pick needs an interactive terminal", err)


class TestTemplate(LibraryCase):
    def test_search_and_recent(self):
        code, out, err = self.cli(
            "--search",
            "id:1",
            "--template",
            r"{id}\t{authors}\t{title} ({pubyear})|{series} {series_index}|{rating}"
            "|{stars}|{tags}|{identifiers}|{added}|{{x}}",
        )
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(
            out,
            "1\tAnn Lee & Bo Ray\tAlpha (2020)|Saga 4|3.5|★★★½☆|Kept, Old"
            "|asin:B0, isbn:9780000000002|2021-02-03|{x}\n",
        )
        code, out, _err = self.cli("--recent", "1", "--template", "{title}")
        self.assertEqual((code, out), (0, "Alpha\n"))

    def test_a_missing_value_is_blank(self):
        _code, out, _err = self.cli(
            "--search", "id:3", "--template", "[{pubdate}{series}{series_index}{stars}]"
        )
        self.assertEqual(out, "[]\n")

    def test_every_field_renders(self):
        for field in FIELDS:
            with self.subTest(field=field):
                code, _out, err = self.cli(
                    "--search", "true", "--template", f"{{{field}}}"
                )
                self.assertEqual((code, err), (0, ""))

    def test_custom_columns(self):
        with WritableCalibreDB(self.db) as db:
            db.create_custom_column("shelf", "Shelf", "text", is_multiple=True)
            db.create_custom_column("owned", "Owned", "bool")
            db.create_custom_column("read_on", "Read on", "datetime")
            db.set_custom_column(1, "shelf", ["Top", "Low"])
            db.set_custom_column(1, "owned", True)
            db.set_custom_column(1, "read_on", "2024-05-06")
        code, out, err = self.cli(
            "--search", "id:<3", "--sort-by", "id",
            "--template", "{id} {#shelf}/{#Owned}/{#read_on}",
        )  # fmt: skip
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, "1 Top, Low/yes/2024-05-06\n2 //\n")
        code, out, err = self.cli("--search", "false", "--template", "{#nope}")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("unknown custom column {#nope}", err)

    def test_a_value_stays_on_its_line_and_in_its_column(self):
        line = BookTemplate("{title}|{id}").render(
            {"id": 1, "title": "a\tb\nc\x1b[31m\u2028d\u202ee"}
        )
        self.assertEqual(line, "a b c [31m de|1")

    def test_widths(self):
        book = {"id": 7, "title": "Long title"}
        self.assertEqual(
            BookTemplate("{id:>3}|{title:<6.4}|{title:^12}").render(book),
            "  7|Long  | Long title ",
        )

    def test_unusable_templates(self):
        for template in (
            "", "  ", "no field", "{", "{}", "{0}", "{title.__class__}",
            "{title[0]}", "{title!r}", "{title:{id}}", "{id:d}", "{id:>9999}",
            "{unknown}", "{#}", r"{id}\x", "{id}\\",
        ):  # fmt: skip
            with self.subTest(template=template), self.assertRaises(TemplateError):
                BookTemplate(template)

    def test_what_it_replaces_is_refused_without_a_library(self):
        for argv in (
            ("--format", "json"), ("--count",), ("--ids-only",), ("--show-id",),
            ("--fields", "id"), ("--show-custom", "x"),
        ):  # fmt: skip
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(
                    main(
                        ["--db", "/none", "--search", "x", "--template", "{id}", *argv]
                    ),
                    2,
                )
        self.assertEqual(self.cli("--stats", "--template", "{id}")[0], 2)

    def test_output_file(self):
        for mode in (("--search", "id:2"), ("--recent", "9")):
            target = self.root / "list.txt"
            code, out, _err = self.cli(
                *mode, "--template", "{title}", "--output", str(target)
            )
            self.assertEqual((code, out), (0, ""))
            self.assertIn("Beta\n", target.read_text(encoding="utf-8"))

    def test_pick_prints_the_chosen_books(self):
        with (
            mock.patch.object(
                picker, "_terminal", return_value=contextlib.nullcontext(9)
            ),
            mock.patch.object(
                picker,
                "_choose",
                side_effect=lambda _tty, db: db.list_books(ids=[2, 1], sort="id"),
            ),
        ):
            code, out, _err = self.cli("--pick", "--template", "{id}={title}")
            self.assertEqual((code, out), (0, "1=Alpha\n2=Beta\n"))
            self.assertEqual(self.cli("--pick", "--template", "{#no}")[0], 2)


class TestDiffs(unittest.TestCase):
    def shown(self, old, new):
        with mock.patch.object(
            textdiff, "color", side_effect=lambda text, role: f"<{text}>"
        ):
            return textdiff.change(old, new)

    def test_only_the_changed_part_is_marked(self):
        self.assertEqual(
            self.shown("The old man", "The odd man"),
            "'The o<l>d man' -> 'The o<d>d man'",
        )
        self.assertEqual(self.shown("Dune", "Emma"), "'<Dune>' -> '<Emma>'")

    def test_lists(self):
        self.assertEqual(self.shown(["a", "b"], ["a", "c"]), "<+ 'c'>, <- 'b'>")
        # An order that changed is what matters about it.
        self.assertEqual(self.shown(["a", "b"], ["b", "a"]), "['a', 'b'] -> ['b', 'a']")
        self.assertEqual(self.shown(None, "x"), "None -> 'x'")

    def test_long_text_shows_the_change(self):
        old = "x" * 300 + "one" + "y" * 300
        new = "x" * 300 + "two" + "y" * 300
        text = textdiff.change(old, new)
        self.assertIn("one", text)
        self.assertIn("two", text)
        self.assertLess(len(text), 200)
        self.assertLess(len(textdiff.change("a" * 90000, "b" * 90000)), 500)

    def test_plain_text_is_the_value_escaped(self):
        # Isolated from the host terminal and NO_COLOR (#542): the plain
        # branch must hold piped AND interactive.
        with (
            mock.patch.object(sys, "stdout", io.StringIO()),
            mock.patch.dict(os.environ),
        ):
            os.environ.pop("NO_COLOR", None)
            for old, new in (("it's", "its"), ('a"b', "a'b\"c"), ("a\x1bb", "a\nb")):
                with self.subTest(old=old):
                    self.assertEqual(textdiff.change(old, new), f"{old!r} -> {new!r}")

    def test_color_only_on_a_terminal(self):
        # Both branches asserted deterministically (#542): plain when
        # piped, ANSI when stdout really is a terminal, and neither
        # inherits the host's NO_COLOR.
        with (
            mock.patch.object(sys, "stdout", io.StringIO()),
            mock.patch.dict(os.environ),
        ):
            os.environ.pop("NO_COLOR", None)
            self.assertNotIn("\x1b", textdiff.change("one", "two"))
            with mock.patch.object(style, "color", wraps=style.color):
                self.assertNotIn("\x1b", textdiff.items_change(["a"], ["b"]))
            with mock.patch.object(sys, "stdout", Terminal()):
                self.assertIn("\x1b", textdiff.change("one", "two"))


class TestEditorRetry(LibraryCase):
    def edit(self, versions, answers):
        """Run the editor verb; each save writes the next of ``versions``."""
        seen, saves = [], iter(versions)

        def save(argv, *args, **kwargs):
            path = Path(argv[-1])
            seen.append(path.read_text(encoding="utf-8"))
            path.write_text(next(saves), encoding="utf-8")
            return mock.Mock(returncode=0)

        with (
            mock.patch.dict(os.environ, {"VISUAL": "", "EDITOR": "ed"}),
            mock.patch("cquarry_cli.run_edit.subprocess.run", side_effect=save),
        ):
            result = self.apply(
                "run", "edit", "--ids", "2", "--fields", "title,authors",
                stdin=answers, terminal=True,
            )  # fmt: skip
        return *result, seen

    def title(self):
        with CalibreDB(self.db) as db:
            return db.get_book(2)["title"]

    def test_a_mistake_opens_the_same_text_again(self):
        broken = '[{"id": 2, "title": "Better"'
        blank = '[{"id": 2, "title": " "}]'
        code, _out, err, seen = self.edit(
            [broken, blank, '[{"id": 2, "title": "Better"}]'], "\ne\n"
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(seen[1:], [broken, blank])
        self.assertIn("not valid JSON", err)
        self.assertIn("title is empty", err)
        self.assertEqual(self.title(), "Better")

    def test_cancel_and_end_of_input_write_nothing(self):
        for answers in ("c\n", ""):
            with self.subTest(answers=answers):
                code, _out, err, seen = self.edit(["{"], answers)
                self.assertEqual((code, len(seen)), (2, 1))
                self.assertIn("Cancelled; nothing written.", err)
        self.assertEqual(self.title(), "Beta")
        self.assertEqual(list(self.backups.iterdir()), [])


class TestSelect(LibraryCase):
    def select(self, answers, *argv):
        return self.apply(
            "--ids", "1,2,3", "--batch-add-tag", "New", "--select", *argv,
            stdin=answers, terminal=True,
        )  # fmt: skip

    def changed(self):
        return {i for i, tags in self.tags().items() if "New" in tags}

    def test_only_the_approved_books_change(self):
        code, out, err = self.select("y\nmaybe\nn\ny\n", "--format", "json")
        self.assertEqual(code, 0)
        report = json.loads(out)
        self.assertEqual((report["ids"], report["left_out"]), ([1, 3], [2]))
        self.assertEqual(self.changed(), {1, 3})
        self.assertIn("book 2 (Beta):\n  tags: + 'New'", err)
        self.assertIn("[2 of 3]", err)

    def test_all_the_rest(self):
        code, out, _err = self.select("n\na\n")
        self.assertEqual((code, self.changed()), (0, {2, 3}))
        self.assertIn("Left out 1 book(s): 1", out)

    def test_quitting_or_refusing_all_writes_nothing(self):
        for answers in ("y\nq\n", "n\nn\nn\n", "y\n"):
            with self.subTest(answers=answers):
                code, out, _err = self.select(answers)
                self.assertEqual((code, out), (0, "Nothing chosen. Nothing written.\n"))
        self.assertEqual(self.changed(), set())
        self.assertEqual(list(self.backups.iterdir()), [])

    def test_books_the_edit_leaves_alone_are_not_asked_about(self):
        code, _out, err = self.apply(
            "--ids", "1,2,3", "--batch-add-tag", "Old", "--select",
            stdin="y\n", terminal=True,
        )  # fmt: skip
        self.assertEqual(code, 0)
        self.assertIn("[1 of 1]\nbook 3", err)

    def test_a_left_out_book_that_would_change_anyway_stops_the_edit(self):
        before = self.tags()
        code, _out, err = self.apply(
            "--ids", "1,2", "--batch-remove-tag", "Old", "--batch-add-tag", "OLD",
            "--select", stdin="y\nn\n", terminal=True,
        )  # fmt: skip
        self.assertEqual(code, 1)
        self.assertIn("would change anyway", err)
        self.assertEqual(self.tags(), before)
        self.assertEqual(list(self.backups.iterdir()), [])

    def test_a_result_that_moved_is_asked_about_again(self):
        for answer, expected in (("y", (0, [1, 3])), ("n", (0, []))):
            plans = iter(
                [
                    (0, {1: {"n": 1}, 2: {"n": 2}, 3: {"n": 3}}, {}),
                    (0, {1: {"n": 1}, 3: {"n": 2}}, {}),
                ]
            )
            with (
                self.subTest(answer=answer),
                mock.patch.object(
                    setreview, "_plan", side_effect=lambda *a, p=plans: next(p)
                ),
                mock.patch.object(setreview, "_show") as shown,
                mock.patch.object(
                    setreview, "ask", side_effect=["y", "n", "y", answer]
                ),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(
                    setreview.choose_books("db", [1, 2, 3], {}, None), expected
                )
                self.assertEqual(shown.call_args.args[0], 3)

    def test_where_it_does_not_belong(self):
        base = ("--ids", "1", "--batch-add-tag", "x")
        self.assertEqual(self.cli(*base, "--select", terminal=True)[0], 2)
        code, _out, err = self.apply(*base, "--select")
        self.assertEqual(code, 2)
        self.assertIn("needs a terminal", err)
        for argv in (("--stats",), ("--set-title", "1", "X"), ()):
            with self.subTest(argv=argv):
                self.assertEqual(self.cli(*argv, "--select", terminal=True)[0], 2)

    def test_a_row_that_would_fail_is_reported_before_the_questions(self):
        code, _out, err = self.apply(
            "--ids", "1", "--batch-set-column", "nope", "x", "--select", terminal=True
        )
        self.assertEqual(code, 1)
        self.assertIn("ERROR: book 1", err)
        self.assertNotIn("[y]es", err)


class TestRunConfig(LibraryCase):
    def setUp(self):
        super().setUp()
        self.config = self.root / "config" / "config.json"
        self.enterContext(mock.patch("cquarry.config.CONFIG_FILE", str(self.config)))
        self.enterContext(mock.patch("cquarry.config.DEFAULT_DB_PATHS", []))
        self.enterContext(
            mock.patch.dict(
                os.environ,
                {
                    "CQUARRY_PLUGIN_HOME": str(self.root / "plugins"),
                    "VIR_TUI_THEME": "",
                    "NO_COLOR": "",
                    "VISUAL": "",
                    "EDITOR": "vi",
                },
            )
        )

    def report(self, *argv):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = main([*argv, "run", "config", "--format", "json"])
        self.assertEqual(code, 0)
        return json.loads(out.getvalue())

    def save(self, path):
        self.config.parent.mkdir(exist_ok=True)
        self.config.write_text(json.dumps({"db_path": path}), encoding="utf-8")

    def test_where_the_library_comes_from(self):
        with mock.patch("sys.stdin.isatty", return_value=True):
            library = self.report()["library"]
        self.assertEqual((library["path"], library["source"]), (None, None))
        self.assertFalse(self.config.parent.exists())

        self.save(self.db)
        library = self.report()["library"]
        self.assertEqual((library["path"], library["source"]), (self.db, "saved"))

        library = self.report("--db", str(Path(self.db).parent))["library"]
        self.assertEqual((library["path"], library["source"]), (self.db, "--db"))
        library = self.report("--db", "/none")["library"]
        self.assertEqual((library["path"], library["source"]), (None, "--db"))
        self.assertIn("/none", library["problem"])

        self.save("/gone")
        before = self.config.read_bytes()
        with mock.patch("cquarry.config.DEFAULT_DB_PATHS", [self.db]):
            library = self.report()["library"]
        self.assertEqual(
            (library["path"], library["source"]), (self.db, "default location")
        )
        self.assertIn("/gone", library["problem"])
        self.assertEqual(self.config.read_bytes(), before)

    def test_plugins_theme_and_text(self):
        found = self.report("--theme", "hacker")
        self.addCleanup(style_reset)
        self.assertEqual(found["plugins"]["home"], str(self.root / "plugins"))
        self.assertEqual(found["plugins"]["source"], "CQUARRY_PLUGIN_HOME")
        self.assertEqual(found["plugins"]["registry"]["state"], "missing")
        self.assertEqual(found["theme"]["source"], "--theme")
        self.assertEqual(found["editor"], {"command": "vi", "source": "EDITOR"})
        self.assertFalse((self.root / "plugins").exists())
        style_reset()
        with mock.patch.dict(os.environ, {"VIR_TUI_THEME": "HACKER"}):
            theme = self.report()["theme"]
        self.assertEqual((theme["name"], theme["source"]), ("default", "default"))
        self.assertIn("HACKER", theme["problem"])
        self.config.parent.mkdir()
        self.config.write_text("{", encoding="utf-8")
        code, out, err = self.cli("run", "config")
        self.assertEqual((code, err), (0, ""))
        self.assertIn(f"{self.config}  (invalid)", out)
        self.assertIn(f"{self.db}  (--db)", out)


def style_reset():
    from vir_tui import configure_theme

    configure_theme(preset="default")


class TestBuiltinFields(LibraryCase):
    def test_every_row_is_true_of_the_engine(self):
        with CalibreDB(self.db) as db:
            for name, _kind, sortable, _shown, aliases in BUILTIN_FIELDS:
                with self.subTest(field=name):
                    if sortable:
                        db.list_books(sort=name)
                    else:
                        with self.assertRaises(ValueError):
                            db.list_books(sort=name)
                    if name not in ("all", "vl"):
                        query = db.compile_search(f"{name}:1")
                        self.assertEqual(query.locations, {name})
                    for alias in aliases:
                        self.assertEqual(
                            db.compile_search(f"{alias}:1").locations, {name}
                        )

    def test_no_searchable_field_is_missing(self):
        # The engine's own table; read here only, never by the shipped code.
        self.assertEqual(
            {row[0] for row in BUILTIN_FIELDS}, set(engine_search._BUILTIN_DATATYPES)
        )

    def test_the_fields_names_work(self):
        names = [row[3] for row in BUILTIN_FIELDS if row[3]]
        code, out, _err = self.cli(
            "--search", "id:1", "--fields", ",".join(names), "--format", "json"
        )
        self.assertEqual((code, set(json.loads(out)[0])), (0, set(names)))

    def test_the_plain_listing_is_unchanged(self):
        with WritableCalibreDB(self.db) as db:
            db.create_custom_column("shelf", "Shelf", "text")
        _code, plain, _err = self.cli("--columns", "--format", "json")
        self.assertEqual([row["name"] for row in json.loads(plain)], ["Shelf"])
        _code, out, _err = self.cli("--columns", "--all-fields", "--format", "json")
        rows = json.loads(out)
        self.assertEqual(rows[-1]["name"], "#shelf")
        self.assertEqual(rows[-1]["column"], json.loads(plain)[0])
        self.assertEqual(sum(row["builtin"] for row in rows), len(BUILTIN_FIELDS))
        code, out, _err = self.cli("--columns", "--all-fields")
        self.assertEqual(code, 0)
        self.assertIn("timestamp:", out)
        self.assertEqual(self.cli("--info", "--all-fields")[0], 2)


if __name__ == "__main__":
    unittest.main()
