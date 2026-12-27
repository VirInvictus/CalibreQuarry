"""Issue pins for 5.2.0: JSON help describes the read modes as dispatched,
and the documented commands run (#363, #364, #365)."""

import contextlib
import io
import json
import os
import re
import shlex
import sqlite3
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from _fixtures import build_library

from cquarry_cli import cli, helpcli
from cquarry_cli.cli_parser import build_parser

_ROOT = Path(__file__).resolve().parent.parent
_VALUES = {
    "--analytics": "author",
    "--recent": "3",
    "--search": "",
    "--facets": "",
    "--fts": "spice",
    "--notes": "",
    "--notes-show": ("tags", "1"),
    "--notes-search": "x",
    "--search-annotations": "x",
    "--book": "1",
    "--show-card": "1",
    "--entities": "authors",
    "--wing": "Shelf",
    "--vl-info": "Shelf",
    "--vl-report": "Shelf",
    "--vl-compare": ("Shelf", "Zoo"),
}


class _LibraryCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        cls.library = cls.root / "Calibre Library"
        cls.library.mkdir()
        cls.db = cls.library / "metadata.db"
        build_library(
            cls.db,
            [
                {
                    "book_id": n,
                    "title": title,
                    "authors": (author,),
                    "tags": ("Fic.Fantasy",),
                    "series": "S" if n > 1 else None,
                    "series_index": float(n),
                }
                for n, title, author in (
                    (1, "The Zoo", "Ann Leckie"),
                    (2, "Apple", "Bob Zed"),
                    (3, "Pear", "Bob Zed"),
                )
            ],
        )
        con = sqlite3.connect(cls.db)
        con.execute(
            "INSERT OR REPLACE INTO preferences (key, val) VALUES (?, ?)",
            (
                "virtual_libraries",
                json.dumps({"Shelf": "tags:Fic.Fantasy", "Zoo": "title:zoo"}),
            ),
        )
        con.commit()
        con.close()
        cls.parser = build_parser()

    def setUp(self):
        self.enterContext(contextlib.chdir(self.enterContext(self._workdir())))
        # Building the parser is most of a refused run's cost.
        self.enterContext(
            mock.patch.object(cli, "build_parser", return_value=self.parser)
        )

    def _workdir(self):
        return tempfile.TemporaryDirectory(dir=self.root)

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main([str(arg) for arg in argv])
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()


class TestReadModeContract(_LibraryCase):
    """#365: every advertised combination is what dispatch does."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.payload = json.loads(helpcli.topic_json())
        cls.modes = cls.payload["read_modes"]

    def select(self, mode):
        value = _VALUES.get(mode["flag"])
        if value is None:
            return [mode["flag"]]
        return [mode["flag"], *([value] if isinstance(value, str) else value)]

    def refused(self, *argv):
        code, _, err = self.cli("--db", self.library, *argv)
        self.assertNotIn("Traceback", err)
        return code == 2

    def dispatchable(self):
        # The picker needs a terminal; its flags are checked by rule below.
        return {key: mode for key, mode in self.modes.items() if key != "pick"}

    def test_every_registered_mode_is_described(self):
        self.assertEqual(set(self.modes), {s.key for s in cli._READ_MODE_SPECS})
        self.assertLessEqual({"groups", "run", "topic_details"}, set(self.payload))

    def test_formats_match_dispatch(self):
        for key, mode in self.dispatchable().items():
            for fmt in ("json", "csv", "ai", "md", "text"):
                with self.subTest(mode=key, format=fmt):
                    self.assertEqual(
                        self.refused(*self.select(mode), "--format", fmt),
                        fmt not in mode["formats"],
                    )

    def test_output_matches_dispatch(self):
        for key, mode in self.dispatchable().items():
            with self.subTest(mode=key):
                argv = [*self.select(mode), "--output", f"{key}.out"]
                self.assertEqual(self.refused(*argv), mode["output"] != "any")
                if mode["output"] == "with --format json":
                    self.assertFalse(self.refused(*argv, "--format", "json"))

    def test_default_output_is_where_the_report_lands(self):
        for key, mode in self.dispatchable().items():
            with self.subTest(mode=key):
                before = set(os.listdir())
                self.cli("--db", self.library, *self.select(mode))
                created = set(os.listdir()) - before
                expected = mode["default_output"].format(
                    format="json" if key == "export" else "txt"
                )
                if expected == "stdout":
                    self.assertEqual(created, set())
                elif created:
                    self.assertEqual(created, {expected})
                    with contextlib.suppress(OSError):
                        os.unlink(expected)
                else:
                    self.assertIn(key, ("all_saved_searches", "exportlt"))

    def test_restriction_matches_dispatch(self):
        for key, mode in self.dispatchable().items():
            with self.subTest(mode=key):
                refused = self.refused(*self.select(mode), "--restrict", "id:1")
                if key == "trash":
                    self.assertIn("no effect", mode["restrict"]["reason"])
                else:
                    self.assertEqual(refused, not mode["restrict"]["accepted"])

    def test_owned_modifiers_are_refused_elsewhere(self):
        actions = {f: a for a in self.parser._actions for f in a.option_strings}
        sample = {"--pace-granularity": "year", "--category-sort": "name"}
        for flag, _, _, _ in cli._MODIFIER_RULES:
            if flag == "--untagged":
                continue
            value = sample.get(flag, "1")
            argv = [flag] if actions[flag].nargs == 0 else [flag, value]
            for key, mode in self.modes.items():
                if flag in {entry["flag"] for entry in mode["modifiers"]}:
                    continue
                with self.subTest(mode=key, flag=flag):
                    self.assertTrue(self.refused(*self.select(mode), *argv))

    def test_variants_and_exclusions_are_named(self):
        analytics = {m["flag"]: m for m in self.modes["analytics"]["modifiers"]}
        self.assertEqual(analytics["--genre-depth"]["only_with"], "--analytics genres")
        self.assertFalse(self.refused("--analytics", "genres", "--genre-depth", "1"))
        self.assertTrue(self.refused("--analytics", "pace", "--genre-depth", "1"))
        book = {m["flag"]: m for m in self.modes["book"]["modifiers"]}
        self.assertEqual(book["--as-opf"]["excludes"], ["--format"])

    def test_pairs_match_dispatch(self):
        for key, mode in self.dispatchable().items():
            if key == "search":
                continue
            with self.subTest(mode=key):
                self.assertEqual(
                    self.refused(*self.select(mode), "--search", "id:1"),
                    "--search" not in mode["combines_with"],
                )

    def test_help_opens_no_library(self):
        with (
            mock.patch.object(sqlite3, "connect", side_effect=AssertionError),
            mock.patch.object(cli, "find_db", side_effect=AssertionError),
        ):
            code, out, _ = self.cli("--help", "json")
        self.assertEqual(code, 0)
        self.assertNotIn("\x1b", out)

    def test_flags_say_whether_they_take_a_value(self):
        flags = {
            name: flag
            for group in self.payload["groups"]
            for flag in group["flags"]
            for name in flag["flags"]
        }
        self.assertFalse(flags["--count"]["takes_value"])
        self.assertTrue(flags["--sort-by"]["takes_value"])
        self.assertEqual(flags["--limit"]["type"], "int")
        self.assertTrue(flags["--show-custom"]["repeatable"])


def _documented_commands(name, *headings):
    """The cquarry lines in a page's bash blocks, or in the named sections'."""
    text = (_ROOT / name).read_text(encoding="utf-8")
    sections = re.split(r"^## ", text, flags=re.MULTILINE)
    for section in sections:
        if headings and section.partition("\n")[0] not in headings:
            continue
        for block in re.findall(r"```bash\n(.*?)```", section, re.DOTALL):
            for line in block.splitlines():
                if line.startswith("cquarry "):
                    yield line


class TestDocumentedCommands(_LibraryCase):
    """#363."""

    def run_line(self, line):
        """Run a documented line; a pipe feeds each command to the next."""
        argv = shlex.split(line.replace("$db", str(self.library)))
        piped = ""
        while argv:
            stop = argv.index("|") if "|" in argv else len(argv)
            with mock.patch("sys.stdin", io.StringIO(piped)):
                code, piped, err = self.cli(*argv[1:stop])
            if code:
                break
            argv = argv[stop + 1 :]
        return code, piped, err

    def test_the_copied_commands_run_and_change_nothing(self):
        before = self.db.read_bytes()
        lines = [
            *_documented_commands(
                "README.md", "Get started", "Use it from a script", "Search and export"
            ),
            *_documented_commands("docs/automation.md"),
        ]
        self.assertGreater(len(lines), 15)
        for line in lines:
            with self.subTest(command=line):
                code, _, err = self.run_line(line)
                self.assertEqual(code, 0, err)
        self.assertEqual(self.db.read_bytes(), before)

    def test_the_documented_sorts_order_the_books(self):
        orders = re.findall(
            r"`--sort-by=([^`]+)`", (_ROOT / "docs/automation.md").read_text()
        )
        self.assertEqual(len(orders), 6)
        for order in orders:
            with self.subTest(order=order):
                code, out, err = self.run_line(
                    f'cquarry --db "$db" --search "" --sort-by={order} --ids-only'
                )
                self.assertEqual((code, len(out.split())), (0, 3), err)

    def test_the_documented_empty_results(self):
        for flags, expected in (
            ("--count", "0\n"),
            ("--ids-only", ""),
            ("--ids-only --format json", "[]\n"),
            ("--format json", "[]\n"),
            ("", ""),
            (
                "--format csv",
                "id,title,authors,author_sort,tags,series,series_index,formats,"
                "pages,rating,publisher,languages,added,has_cover\r\n",
            ),
            ("--format md", ""),
            ("--limit 1 --offset 9 --format json", "[]\n"),
        ):
            with self.subTest(flags=flags):
                query = "" if "offset" in flags else "title:zzz"
                code, out, _ = self.run_line(
                    f'cquarry --db "$db" --search "{query}" {flags}'
                )
                self.assertEqual((code, out), (0, expected))


class TestProjectMetadata(unittest.TestCase):
    """#364."""

    def test_links_and_readme_work_on_pypi(self):
        project = tomllib.loads((_ROOT / "pyproject.toml").read_text())["project"]
        self.assertNotIn("pypi.org", project["urls"]["Homepage"])
        path = project["urls"]["Documentation"].partition("/blob/main/")[2]
        self.assertTrue((_ROOT / path).is_file())
        readme = (_ROOT / "README.md").read_text(encoding="utf-8")
        for target in re.findall(r"\]\(([^)]+)\)", readme):
            self.assertRegex(target, r"^(https://|#)")
        for path in re.findall(r"CalibreQuarry/blob/main/([^)#\s]+)", readme):
            self.assertTrue((_ROOT / path).exists(), path)


if __name__ == "__main__":
    unittest.main()
