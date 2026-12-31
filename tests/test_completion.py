"""5.30.0 (#525): ``run completion`` prints scripts made from the parser."""

import argparse
import contextlib
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cquarry_cli import completion, helpcli
from cquarry_cli.cli import main
from cquarry_cli.cli_parser import build_parser

#: How each shell answers for the words typed so far, one answer to a line.
_ASK = {
    "bash": """source "$1"; shift
COMP_WORDS=("$@"); COMP_CWORD=$(($#-1)); _cquarry
printf '%s\\n' "${COMPREPLY[@]}"
""",
    "zsh": """compdef() { : }
_describe() { print -rl -- "${(@P)argv[-1]}" }
_files() { print FILES }
source $1; shift
words=("$@"); CURRENT=$#; _cquarry
""",
}


def _run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = main(["run", "completion", *argv])
        except SystemExit as e:
            code = e.code
    return code, out.getvalue(), err.getvalue()


class TestTable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.parser = build_parser()
        cls.rows = [r.split("\t") for r in completion.table(cls.parser).splitlines()]
        cls.names = {(row[0], row[1]) for row in cls.rows}

    def walk(self, parser, path=""):
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                for name, child in action.choices.items():
                    yield path or "-", name
                    yield from self.walk(child, f"{path} {name}".strip())
            elif action.help != argparse.SUPPRESS:
                for flag in action.option_strings:
                    yield path or "-", flag

    def test_every_command_and_flag_is_there(self):
        self.assertEqual(set(self.walk(self.parser)) - self.names, set())
        for verb in helpcli.RUN_VERBS:
            self.assertIn(("run", verb), self.names)
        for name in (("audit", "drm"), ("plugin", "install"), ("stage", "plan")):
            self.assertIn(name, self.names)

    def test_every_row_has_five_plain_columns(self):
        for row in self.rows:
            self.assertEqual(len(row), 5, row)
            self.assertRegex(row[2], r"^(sub|word|some|\d+)$")

    def test_fixed_values(self):
        values = {(row[0], row[1]): row[3].split() for row in self.rows}
        self.assertIn("genres", values["-", "--analytics"])
        self.assertIn("operations", values["-", "--help"])
        self.assertIn("format_size_drift", values["-", "--check"])
        self.assertIn("hacker", values["-", "--theme"])
        self.assertIn(("run completion", "fish"), self.names)


class TestCommand(unittest.TestCase):
    def test_it_opens_nothing(self):
        with (
            mock.patch("cquarry.db.CalibreDB.__init__", side_effect=AssertionError),
            mock.patch("cquarry.helpers.find_db", side_effect=AssertionError),
            mock.patch("sqlite3.connect", side_effect=AssertionError),
            mock.patch("subprocess.Popen", side_effect=AssertionError),
        ):
            for shell in completion.SHELLS:
                code, out, err = _run(shell)
                self.assertEqual((code, err), (0, ""))
                self.assertIn(f"cquarry run completion {shell}", out)

    def test_usage_errors(self):
        self.assertEqual(_run("tcsh")[0], 2)
        self.assertEqual(_run()[0], 2)
        code, out, err = _run("bash", "--format", "json")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("not JSON", err)

    def test_quotes_survive_every_shell(self):
        self.assertEqual(completion._quoted("a'b\\", "bash"), "'a'\\''b\\'")
        self.assertEqual(completion._quoted("a'b\\", "fish"), "'a\\'b\\\\'")


class TestInTheShell(unittest.TestCase):
    """The scripts, answered by the shells that are installed."""

    #: Typed words, and the answers. None at all means file names.
    CASES = (
        (("run", "tra"), ["trash"]),
        (("run", "trash", "--rest"), ["--restore"]),
        (("run", "completion", ""), ["bash", "zsh", "fish"]),
        (("--db", "run", "--them"), ["--theme"]),
        (("--search", "run", "--analytics", "gen"), ["genres"]),
        (
            ("--set-title", "5", "run", "--epub-quality-re"),
            ["--epub-quality-refresh", "--epub-quality-reviewer"],
        ),
        (("--help", "run", "tra"), ["trash"]),
        (("--format=js",), ["--format=json"]),
        (("--check", "format_s"), ["format_size_drift"]),
        (("stamp", "p"), ["pdf"]),
        (("run", "trash", "--copy-to", ""), []),
    )

    def ask(self, shell, words):
        with tempfile.TemporaryDirectory() as tmp:
            script, ask = Path(tmp, "script"), Path(tmp, "ask")
            script.write_text(_run(shell)[1], encoding="utf-8")
            if shell == "fish":
                typed = "cquarry " + " ".join(words)
                ask.write_text(f"source {script}; complete -C '{typed}'")
                command = [shell, "--no-config", str(ask)]
            else:
                ask.write_text(_ASK[shell], encoding="utf-8")
                flag = "--norc" if shell == "bash" else "-f"
                command = [shell, flag, str(ask), str(script), "cquarry", *words]
            done = subprocess.run(
                command,
                capture_output=True,
                text=True,
                errors="replace",
                cwd=tmp,
                env={"PATH": os.environ["PATH"], "HOME": tmp},
                timeout=30,
            )
        self.assertEqual(done.stderr, "")
        return [line for line in done.stdout.splitlines() if line]

    def check(self, shell):
        if shutil.which(shell) is None or shutil.which("awk") is None:
            self.skipTest(f"{shell} or awk is not installed")
        for words, wanted in self.CASES:
            with self.subTest(words=words):
                found = self.ask(shell, words)
                if shell == "zsh":
                    found = [line.split(":")[0] for line in found if line != "FILES"]
                elif shell == "fish":
                    found = [line.split("\t")[0] for line in found]
                if shell == "fish" and not wanted:
                    wanted = ["ask", "script"]
                self.assertEqual(sorted(found), sorted(wanted))

    def test_bash(self):
        self.check("bash")

    def test_zsh(self):
        self.check("zsh")

    def test_fish(self):
        self.check("fish")


if __name__ == "__main__":
    unittest.main()
