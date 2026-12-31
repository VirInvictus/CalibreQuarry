"""5.14.0 (#444): --quiet leaves only errors and requested data, on every
run verb. JSON output is never suppressed."""

import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cquarry.writerelations import WritableRelationStore

from _fixtures import build_library

from cquarry_cli import coversource, guards, headless, integrate, news
from cquarry_cli.cli import main


class TestQuiet(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.library = self.root / "Library"
        (self.library / "one").mkdir(parents=True)
        (self.library / "two").mkdir()
        (self.library / "one" / "One.epub").write_bytes(b"epub")
        build_library(
            self.library / "metadata.db",
            [
                {
                    "book_id": n,
                    "title": f"Book {n}",
                    "path": "one" if n == 1 else "two",
                    "formats": (("EPUB", "One", 4),) if n == 1 else (),
                }
                for n in (1, 2)
            ],
        )
        self.apply = ("--apply", "--backup-dir", self.root / "backups")
        self.enterContext(
            mock.patch.object(guards, "calibre_running", return_value=False)
        )
        self.enterContext(mock.patch("shutil.which", return_value="/usr/bin/tool"))
        self.done = subprocess.CompletedProcess([], 0, "tool output", "")

    def run_verb(self, *argv, library=True):
        out, err = io.StringIO(), io.StringIO()
        db = ("--db", self.library) if library else ()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["run", *map(str, (argv[0], *db, *argv[1:]))])
        return code, out.getvalue(), err.getvalue()

    def check(self, *argv, library=True):
        """Quiet prints nothing; the same call without it, or as JSON, does."""
        with self.subTest(argv=argv[:3]):
            loud = self.run_verb(*argv, library=library)
            self.assertEqual(loud[0], 0, loud[2])
            self.assertTrue(loud[1])
            quiet = self.run_verb(*argv, "--quiet", library=library)
            self.assertEqual(quiet, (0, "", loud[2]))
            as_json = self.run_verb(
                *argv, "--quiet", "--format", "json", library=library
            )
            self.assertEqual(as_json[0], 0)
            json.loads(as_json[1])

    def test_plans(self):
        cover = self.root / "cover.jpg"
        cover.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 64)
        for argv in (
            ("convert", "--ids", "1", "--to", "azw3"),
            ("polish", "--ids", "1", "--polish-ops", "smarten"),
            ("cover", "--ids", "1", "--cover", cover),
            ("cover-source",),
            ("merge", "--keeper", "1", "--duplicate", "2"),
            ("backup-metadata", "--all"),
            ("backup-metadata",),
            ("flush",),
            ("catalog-bibtex", "--dest", self.root / "all.bib"),
        ):
            self.check(*argv)
        for argv in (
            ("customize", "--enable-plugin", "X"),
            ("device", "--device-mkdir", "/x"),
            ("debug-tools", "--explode", cover, self.root / "x"),
        ):
            self.check(*argv, library=False)

    def test_applied_changes(self):
        cover = self.root / "cover.jpg"
        cover.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 64)
        self.check("cover", "--ids", "1", "--cover", cover, *self.apply)
        self.check("backup-metadata", "--all", *self.apply)
        self.check("catalog-bibtex", "--dest", self.root / "all.bib", "--apply")
        with mock.patch.object(headless.subprocess, "run", return_value=self.done):
            self.check("customize", "--enable-plugin", "X", "--apply", library=False)
            self.check("device", "--device-mkdir", "/x", "--apply", library=False)

    def test_requested_data_is_still_printed(self):
        with mock.patch.object(headless.subprocess, "run", return_value=self.done):
            for argv in (
                ("customize", "--list-plugins"),
                ("device", "--device-ls", "/"),
            ):
                self.assertEqual(
                    self.run_verb(*argv, "--quiet", library=False),
                    (0, "tool output\n", ""),
                )

    def versions(self, *argv, fmt=()):
        return self.run_verb(
            "versions", "--versions-root", self.root / "repo", *argv, "--quiet", *fmt
        )

    def test_versions_keeps_only_what_was_asked_for(self):
        self.assertEqual(self.versions("--init"), (0, "", ""))
        self.assertEqual(self.versions("--acquire", "1", "--role", "held"), (0, "", ""))
        code, out, _ = self.versions("--history", "1", fmt=("--format", "json"))
        version = json.loads(out)["versions"][0]["version_id"]
        code, out, err = self.versions("--history", "1")
        self.assertEqual((code, err, len(out.splitlines())), (0, "", 1))
        self.assertIn(version[:12], out)
        self.assertEqual(self.versions("--verify"), (0, "", ""))
        self.assertEqual(self.versions("--set-role", version, "accepted"), (0, "", ""))
        into = self.root / "out"
        self.assertEqual(
            self.versions("--restore", version, "--into", into), (0, "", "")
        )
        self.assertTrue(any(p.is_file() for p in into.rglob("*")))
        code, out, err = self.versions("--acquire", "9")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("not in this library", err)

    def test_versions_still_prints_defects(self):
        self.versions("--init")
        self.versions("--acquire", "1")
        for path in (self.root / "repo").rglob("*"):
            if path.is_file() and path.read_bytes() == b"epub":
                path.chmod(0o644)
                path.write_bytes(b"bad!")
        code, out, _ = self.versions("--verify")
        self.assertEqual(code, 1)
        self.assertRegex(out, r"^  [A-Z-]+: ")
        self.assertNotIn("defect(s)", out)

    def test_config_keeps_its_report(self):
        env = {"NO_COLOR": "1", "CQUARRY_PLUGIN_HOME": str(self.root / "plugins")}
        with (
            mock.patch.dict("os.environ", env),
            mock.patch("cquarry.config.CONFIG_FILE", str(self.root / "config.json")),
        ):
            loud = self.run_verb("config")[1]
            code, out, err = self.run_verb("config", "--quiet")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("library:", out)
        self.assertIn(f"{self.root / 'config.json'}  (missing)", out)
        self.assertIn("nothing is colored", loud)
        self.assertNotIn("nothing is colored", out)

    def test_recover(self):
        self.check("recover")
        self.check("recover", *self.apply)

    def test_failures_move_to_stderr(self):
        failed = subprocess.CompletedProcess([], 1, "", "it broke")
        with mock.patch.object(integrate.subprocess, "run", return_value=failed):
            code, out, err = self.run_verb(
                "convert", "--ids", "1", "--to", "azw3", *self.apply, "--quiet"
            )
        self.assertEqual((code, out), (1, ""))
        self.assertIn("it broke", err)
        (self.library / "one" / "One.epub").unlink()
        code, out, err = self.run_verb(
            "merge", "--keeper", "2", "--duplicate", "1", *self.apply, "--quiet"
        )
        self.assertEqual((code, out), (1, ""))
        self.assertIn("EPUB: source file missing", err)
        with mock.patch.object(
            coversource, "_fetch_url", side_effect=coversource._FetchError("no page")
        ):
            code, out, err = self.run_verb(
                *("cover-source", "--url", "2=https://example.com/x.jpg"),
                *self.apply,
                "--quiet",
            )
        self.assertEqual((code, out), (1, ""))
        self.assertIn("no page", err)

    def read(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--db", str(self.library), *map(str, argv)])
        return code, out.getvalue(), err.getvalue()

    def fill_trash(self):
        for kind, book, name in (("b", 7, "Old.epub"), ("f", 9, "pdf")):
            folder = self.library / ".caltrash" / kind / str(book)
            folder.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(b"x")

    def test_trash_listings_keep_the_entries(self):
        self.assertIn("No trash under", self.read("--trash")[1])
        self.assertEqual(self.read("--trash", "--quiet"), (0, "", ""))
        self.assertEqual(self.run_verb("trash", "--quiet"), (0, "", ""))
        self.fill_trash()
        _code, loud, _err = self.read("--trash")
        self.assertIn("--copy-to DIR", loud)
        code, out, err = self.read("--trash", "--quiet")
        self.assertEqual((code, err), (0, ""))
        self.assertIn(out, loud)
        self.assertTrue(out.startswith("  [book] book 7"))
        self.assertTrue(out.endswith("      pdf\n"))
        code, out, err = self.run_verb("trash", "--quiet")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(
            [line[:15] for line in out.splitlines()],
            ["  [book] book 7", "  [format] book"],
        )

    def test_trash_plans_and_changes(self):
        self.fill_trash()
        for argv in (
            ("--copy-to", self.root / "copies"),
            ("--restore", "7"),
            ("--delete", "7"),
            ("--expire", "0"),
            ("--empty",),
        ):
            self.check("trash", *argv)
        copied = self.run_verb(
            "trash", "--copy-to", self.root / "copies", "--apply", "--quiet"
        )
        self.assertEqual(copied, (0, "", ""))
        self.assertTrue((self.root / "copies" / "book-7" / "Old.epub").is_file())
        code, out, err = self.run_verb("trash", "--delete", "7,8", "--apply", "--quiet")
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(err, "  book 8 (not found in trash)\n")
        code, out, err = self.run_verb(
            "trash", "--restore", "8", *self.apply, "--quiet"
        )
        self.assertEqual((code, out), (1, ""))
        self.assertIn("#8: failed", err)
        self.assertEqual(
            self.run_verb("trash", "--empty", "--apply", "--quiet"), (0, "", "")
        )
        self.assertFalse(any((self.library / ".caltrash").rglob("pdf")))

    def news(self, *argv):
        def fetch(_exe, recipe, target, _timeout):
            if recipe == "Slow":
                raise subprocess.TimeoutExpired("ebook-convert", 1)
            if recipe == "Odd":
                raise ValueError("bad title")
            if recipe == "Bad":
                return subprocess.CompletedProcess([], 1, "", "blocked"), False
            target.write_bytes(b"edition")
            return self.done, True

        titles = ["Good", "Slow", "Odd", "Bad"]
        with (
            mock.patch.object(news, "list_recipe_titles", return_value=titles),
            mock.patch.object(news, "_fetch_edition", side_effect=fetch),
        ):
            return self.run_verb("news", *argv, library=False)

    def test_news(self):
        code, out, err = self.news("--list")
        self.assertEqual(err, "4 recipes available.\n")
        self.assertEqual(self.news("--list", "--quiet"), (code, out, ""))
        good = ("--recipe", "Good", "--apply", "--dest")
        self.assertIn("News: 1 fetched", self.news(*good, self.root / "loud")[1])
        self.assertEqual(self.news(*good, self.root / "still", "--quiet"), (0, "", ""))
        every = [a for t in ("Good", "Slow", "Odd", "Bad") for a in ("--recipe", t)]
        code, out, err = self.news(
            *every, "--apply", "--dest", self.root / "mixed", "--quiet"
        )
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(
            err.splitlines(),
            ["  TIMEOUT: Slow", "  FAILED: Odd: bad title", "  FAILED: Bad: blocked"],
        )
        with mock.patch.object(news, "resolve_plan", return_value=([], ["gone"])):
            for quiet, shown in (((), "No recipes to fetch.\n"), (("--quiet",), "")):
                self.assertEqual(
                    self.news("--apply", "--dest", self.root / "none", *quiet),
                    (0, shown, "WARNING: gone\n"),
                )

    def test_epub_quality_keeps_the_rows(self):
        with mock.patch("shutil.which", return_value=None):
            _code, loud, _err = self.read("--epub-quality")
            code, out, err = self.read("--epub-quality", "--quiet")
            plan = self.read("--epub-quality", "--epub-quality-plan", "2", "--quiet")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("epub quality: 0 graded", loud)
        self.assertEqual(
            out,
            "  [1] Book 1: unavailable (unavailable (bindery not on PATH))\n"
            "  [2] Book 2: non-epub\n",
        )
        self.assertTrue(loud.endswith(out))
        self.assertEqual(plan[:2], (2, ""))
        self.assertIn("refused -- book 2 has no EPUB", plan[2])

    def test_relations(self):
        self.assertIn("no catalogue sidecar", self.read("--relations")[1])
        self.assertEqual(self.read("--relations", "--quiet"), (0, "", ""))
        WritableRelationStore(self.library).initialize()
        for argv in (("--relations",), ("--relations", "--relations-book", "1")):
            self.assertTrue(self.read(*argv)[1])
            self.assertEqual(self.read(*argv, "--quiet"), (0, "", ""))

    def test_news_plan(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            news._print_plan([], self.root, [], mock.Mock(quiet=True, format=None))
        self.assertEqual(out.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
