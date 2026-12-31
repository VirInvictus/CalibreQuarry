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

    def test_news_plan(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            news._print_plan([], self.root, [], mock.Mock(quiet=True, format=None))
        self.assertEqual(out.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
