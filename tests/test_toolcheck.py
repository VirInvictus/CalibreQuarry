"""5.30.0 (#526): ``run config --check-tools`` runs each optional tool once."""

import contextlib
import io
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cquarry_cli import toolcheck
from cquarry_cli.cli import main

_KEYS = {"name", "status", "path", "version", "minimum", "used_by", "problem"}


class TestCheckTools(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bin = self.root / "bin"
        self.bin.mkdir()
        env = {
            "PATH": str(self.bin),
            "HOME": str(self.root),
            "CQUARRY_PLUGIN_HOME": str(self.root / "plugins"),
        }
        self.enterContext(mock.patch.dict("os.environ", env))
        self.enterContext(
            mock.patch("cquarry.config.CONFIG_FILE", str(self.root / "config.json"))
        )
        self.enterContext(mock.patch("cquarry.config.DEFAULT_DB_PATHS", []))

    def tool(self, name, body):
        path = self.bin / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def run_config(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["run", "config", *argv])
        self.assertEqual((code, err.getvalue()), (0, ""))
        return out.getvalue()

    def rows(self):
        found = json.loads(self.run_config("--check-tools", "--format", "json"))
        self.assertEqual(found["schema"], "cquarry-config/1")
        for row in found["tools"]:
            self.assertEqual(row.keys(), _KEYS)
            self.assertTrue(row["used_by"])
        return {row["name"]: row for row in found["tools"]}

    def test_nothing_runs_without_the_flag(self):
        with mock.patch("subprocess.Popen", side_effect=AssertionError):
            self.assertNotIn("optional tools", self.run_config())
            self.assertNotIn("tools", json.loads(self.run_config("--format", "json")))

    def test_every_state(self):
        self.tool("ebook-meta", "echo 'ebook-meta (calibre 9.21)'")
        self.tool("bindery", "echo 'bindery 1.46.9'")
        self.tool("qpdf", "echo 'qpdf version 12.4.2' >&2; exit 3")
        self.tool("exiftool", "echo hello")
        self.tool("pdfinfo", "echo 'pdfinfo version 26.08.0' >&2")
        self.tool("ddjvu", "printf 'DDJVU --- DjVuLibre-3.5.29\\377\\n'; exit 1")
        self.tool("djvused", "echo 'sh: 1.2.3: not found'; exit 10")
        rows = self.rows()
        seen = {n: (r["status"], r["version"], r["problem"]) for n, r in rows.items()}
        self.assertEqual(seen["ebook-meta"], ("ok", "9.21", None))
        self.assertEqual(seen["bindery"], ("outdated", "1.46.9", None))
        self.assertEqual(seen["qpdf"], ("error", None, "exited 3"))
        self.assertEqual(seen["exiftool"], ("error", None, "printed no version"))
        self.assertEqual(seen["pdfinfo"], ("ok", "26.08.0", None))
        self.assertEqual(seen["ddjvu"], ("ok", "3.5.29", None))
        self.assertEqual(seen["djvused"], ("error", None, "printed no version"))
        self.assertEqual(seen["calibredb"], ("missing", None, None))
        self.assertIsNone(rows["calibredb"]["path"])
        self.assertEqual(rows["ebook-meta"]["path"], str(self.bin / "ebook-meta"))
        self.assertEqual(rows["bindery"]["minimum"], "1.47.0")
        text = self.run_config("--check-tools")
        self.assertRegex(text, r"(?m)^  bindery +1\.46\.9 \(outdated, needs 1\.47\.0\)")
        self.assertRegex(text, r"(?m)^  calibredb +\(missing\)$")
        self.assertRegex(text, r"(?m)^  qpdf +\(error\)  \S+/bin/qpdf\n +exited 3$")

    def test_a_tool_that_hangs_or_cannot_start(self):
        (self.bin / "exiftool").write_bytes(b"\x00not a program")
        (self.bin / "exiftool").chmod(0o755)
        sleep = next(p for p in ("/bin/sleep", "/usr/bin/sleep") if os.path.exists(p))
        self.tool("qpdf", f"exec {sleep} 30")
        with mock.patch.object(toolcheck, "TIMEOUT", 0.3):
            rows = self.rows()
        self.assertEqual(rows["qpdf"]["status"], "error")
        self.assertIn("no answer within", rows["qpdf"]["problem"])
        self.assertEqual(rows["exiftool"]["status"], "error")
        self.assertIn("could not run", rows["exiftool"]["problem"])

    def test_pillow(self):
        spec = mock.Mock(origin="/x/PIL/__init__.py")
        with (
            mock.patch.object(toolcheck, "version", return_value="12.0.0"),
            mock.patch.object(toolcheck, "find_spec", return_value=spec),
        ):
            row = toolcheck._pillow()
        self.assertEqual((row["status"], row["version"]), ("ok", "12.0.0"))
        with mock.patch.object(
            toolcheck, "version", side_effect=toolcheck.PackageNotFoundError
        ):
            self.assertEqual(toolcheck._pillow()["status"], "missing")

    def test_the_list_names_every_tool_the_code_calls(self):
        source = Path(toolcheck.__file__).parent
        called = set()
        for path in source.rglob("*.py"):
            if path.name != "toolcheck.py":
                called |= set(
                    re.findall(
                        r"\[\s*\"([a-z][a-z-]+)\"[,\]]",
                        path.read_text(encoding="utf-8"),
                    )
                )
        known = {tool.name for tool in toolcheck.TOOLS}
        tools = re.compile(
            r"^(calibre-|calibredb|ebook-|fetch-ebook|pdf|djv|ddjvu|qpdf|exif|bind)"
        )
        self.assertEqual({n for n in called if tools.match(n)} - known, set())


if __name__ == "__main__":
    unittest.main()
