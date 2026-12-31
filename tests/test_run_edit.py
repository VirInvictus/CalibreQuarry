"""Pins for the ``run edit`` verb (#330, Option A): the buffer round
trip, the diff review, the rails, and the refusal shapes."""

import contextlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cquarry_cli.cli import main

from _fixtures import SCHEMA as _SCHEMA


class RunEditCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / "library").mkdir()
        self.outside = self.root / "backup"
        self.outside.mkdir()
        self.db_path = str(self.root / "library" / "metadata.db")
        con = sqlite3.connect(self.db_path)
        con.executescript(_SCHEMA)
        from _fixtures import seed_book

        seed_book(con, 1, "Alpha", authors=("A, Author",), tags=("Old",))
        seed_book(con, 2, "Beta", authors=("B, Author",))
        con.commit()
        con.close()
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )

    def run_cli(self, *argv, env=None, tty=False, editor_script=None):
        out, err = io.StringIO(), io.StringIO()
        patches = [mock.patch("cquarry_cli.guards.calibre_running", return_value=False)]
        if editor_script is not None:
            # a deterministic "$EDITOR": a python one-liner rewriting the
            # buffer per the script, then exit 0
            patches.append(mock.patch.dict(os.environ, {"EDITOR": editor_script}))
        # Never the caller's stdin: the retry question would wait on it (#537).
        stdin = io.StringIO()
        stdin.isatty = lambda: tty
        patches.append(mock.patch("sys.stdin", stdin))
        # the ambient VISUAL/EDITOR must never leak into a test: an
        # interactive editor would hang the suite waiting on a terminal
        patches.append(mock.patch.dict(os.environ, {"VISUAL": "", "EDITOR": ""}))
        if env:
            patches.append(mock.patch.dict(os.environ, env))
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with __import__("contextlib").ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def fake_editor(self, mutate):
        """A deterministic $EDITOR: a helper script that merges the
        given per-id field edits into the JSON buffer in place."""
        helper = self.root / "_fake_editor.py"
        helper.write_text(
            "import json, sys\n"
            "path = sys.argv[1]\n"
            f"edits = {{int(k): v for k, v in json.loads({json.dumps(json.dumps(mutate))}).items()}}\n"
            "books = json.load(open(path))\n"
            "books = [{**b, **edits.get(b['id'], {})} for b in books]\n"
            "known = {b['id'] for b in books}\n"
            "books += [dict(edits[k], id=k) for k in edits if k not in known]\n"
            "json.dump(books, open(path, 'w'), indent=2)\n",
            encoding="utf-8",
        )
        return f"{sys.executable} {helper}"


class TestRunEditVerb(RunEditCase):
    def test_dry_run_shows_the_diff_and_writes_nothing(self):
        script = self.fake_editor({1: {"title": "Alpha Prime"}})
        code, out, err = self.run_cli(
            "--db",
            self.db_path,
            "run",
            "edit",
            "--ids",
            "1",
            env={"EDITOR": script},
            tty=True,
        )
        self.assertEqual(code, 0, err)
        self.assertIn("'Alpha' -> 'Alpha Prime'", out)
        con = sqlite3.connect(self.db_path)
        title = con.execute("SELECT title FROM books WHERE id=1").fetchone()[0]
        con.close()
        self.assertEqual(title, "Alpha")

    def test_apply_commits_in_one_pass_behind_the_rails(self):
        script = self.fake_editor(
            {1: {"title": "Alpha Prime", "tags": ["SciFi", "New"]}}
        )
        code, out, err = self.run_cli(
            "--db",
            self.db_path,
            "run",
            "edit",
            "--ids",
            "1",
            "--apply",
            "--backup-dir",
            str(self.outside),
            env={"EDITOR": script},
            tty=True,
        )
        self.assertEqual(code, 0, err)
        con = sqlite3.connect(self.db_path)
        title = con.execute("SELECT title FROM books WHERE id=1").fetchone()[0]
        tags = [
            r[0]
            for r in con.execute(
                "SELECT t.name FROM books_tags_link l JOIN tags t ON t.id=l.tag "
                "WHERE l.book=1"
            )
        ]
        con.close()
        self.assertEqual(title, "Alpha Prime")
        self.assertEqual(sorted(tags), ["New", "SciFi"])

    def test_forbidden_and_id_edits(self):
        # the buffer's editable vocabulary never carries the
        # NON-NEGOTIABLES; an unknown-id edit refuses before any write
        script = self.fake_editor({404: {"title": "Ghost"}})
        code, _, err = self.run_cli(
            "--db",
            self.db_path,
            "run",
            "edit",
            "--ids",
            "1",
            env={"EDITOR": script},
            tty=True,
        )
        self.assertEqual(code, 2, err)
        self.assertIn("was not in the target set", err)

    def test_invalid_json_buffer_is_a_clean_two(self):
        script = f'{sys.executable} -c \'import sys;open(sys.argv[1],"w").write("{{broken")\''
        code, _, err = self.run_cli(
            "--db",
            self.db_path,
            "run",
            "edit",
            "--ids",
            "1",
            env={"EDITOR": script},
            tty=True,
        )
        self.assertEqual(code, 2, err)
        self.assertIn("not valid JSON", err)

    def test_non_tty_refuses_before_anything_opens(self):
        code, _, err = self.run_cli(
            "--db",
            self.db_path,
            "run",
            "edit",
            "--ids",
            "1",
            env={"EDITOR": "true"},
            tty=False,
        )
        self.assertEqual(code, 2, err)
        self.assertIn("needs a terminal", err)

    def test_missing_editor_refuses(self):
        code, _, err = self.run_cli(
            "--db",
            self.db_path,
            "run",
            "edit",
            "--ids",
            "1",
            env={"VISUAL": "", "EDITOR": ""},
            tty=True,
        )
        self.assertEqual(code, 2, err)
        self.assertIn("no editor to launch", err)

    def test_unchanged_buffer_writes_nothing(self):
        script = "true"  # leaves the buffer untouched
        code, out, err = self.run_cli(
            "--db",
            self.db_path,
            "run",
            "edit",
            "--ids",
            "1,2",
            env={"EDITOR": script},
            tty=True,
        )
        self.assertEqual(code, 0, err)
        self.assertIn("No changes", out)

    def test_fields_subset_refuses_unknown_names(self):
        code, _, err = self.run_cli(
            "--db",
            self.db_path,
            "run",
            "edit",
            "--ids",
            "1",
            "--fields",
            "title,#reading_status",
            env={"EDITOR": "true"},
            tty=True,
        )
        self.assertEqual(code, 2, err)
        self.assertIn("unknown or non-editable", err)

    def test_search_selection_and_ids_exclusivity(self):
        script = "true"
        code, _, err = self.run_cli(
            "--db",
            self.db_path,
            "run",
            "edit",
            "--ids",
            "1",
            "--search",
            "tags:Old",
            env={"EDITOR": script},
            tty=True,
        )
        self.assertEqual(code, 2, err)
        self.assertIn("exactly one", err)
        code, out, _ = self.run_cli(
            "--db",
            self.db_path,
            "run",
            "edit",
            "--search",
            "tags:Old",
            env={"EDITOR": script},
            tty=True,
        )
        self.assertEqual(code, 0)
        self.assertIn("No changes", out)


class TestRunEditRefusals(RunEditCase):
    """The reviewer's P1/P2 pins: null-clearing, injected keys, pubdate
    validation, and the duplicate-fields dedupe."""

    def test_null_field_change_refuses_naming_the_clear_verbs(self):
        # the title's old value is non-null: a null EDIT is a change
        script = self.fake_editor({1: {"title": None}})
        code, _, err = self.run_cli(
            "--db",
            self.db_path,
            "run",
            "edit",
            "--ids",
            "1",
            env={"EDITOR": script},
            tty=True,
        )
        self.assertEqual(code, 2, err)
        self.assertIn("clear verbs", err)

    def test_untouched_null_fields_stay_legal(self):
        # publisher is null in the buffer from the start; an edit to
        # another field must not trip the null refusal
        script = self.fake_editor({1: {"title": "New"}})
        code, _, err = self.run_cli(
            "--db",
            self.db_path,
            "run",
            "edit",
            "--ids",
            "1",
            env={"EDITOR": script},
            tty=True,
        )
        self.assertEqual(code, 0, err)

    def test_injected_non_editable_keys_refuse(self):
        helper = self.root / "_inject.py"
        helper.write_text(
            "import json, sys\n"
            "path = sys.argv[1]\n"
            "books = json.load(open(path))\n"
            "books[0]['status'] = 'Read'\n"
            "json.dump(books, open(path, 'w'), indent=2)\n",
            encoding="utf-8",
        )
        code, _, err = self.run_cli(
            "--db",
            self.db_path,
            "run",
            "edit",
            "--ids",
            "1",
            env={"EDITOR": f"{sys.executable} {helper}"},
            tty=True,
        )
        self.assertEqual(code, 2, err)
        self.assertIn("non-editable field", err)

    def test_unparseable_pubdate_refuses_before_any_write(self):
        script = self.fake_editor({1: {"pubdate": "Summer 1911"}})
        code, _, err = self.run_cli(
            "--db",
            self.db_path,
            "run",
            "edit",
            "--ids",
            "1",
            env={"EDITOR": script},
            tty=True,
        )
        self.assertEqual(code, 2, err)
        self.assertIn("not an ISO date", err)

    def test_duplicate_fields_dedupe(self):
        code, _, err = self.run_cli(
            "--db",
            self.db_path,
            "run",
            "edit",
            "--ids",
            "1",
            "--fields",
            "title,title",
            env={"EDITOR": "true"},
            tty=True,
        )
        self.assertEqual(code, 0, err)


class TestRunEditInputs(RunEditCase):
    """#347: rails and input checks that used to run too late, or not at all."""

    def edit(self, *argv, env=None):
        return self.run_cli(
            "--db", self.db_path, "run", "edit", "--ids", "1", *argv,
            env=env, tty=True,
        )  # fmt: skip

    def raw_editor(self, data: bytes) -> dict:
        helper = self.root / "_raw_editor.py"
        helper.write_text(
            f"import sys\nopen(sys.argv[1], 'wb').write({data!r})\n", encoding="utf-8"
        )
        return {"EDITOR": f"{sys.executable} {helper}"}

    def test_apply_rails_refuse_before_the_editor_opens(self):
        in_tree = str(self.root / "library" / "backups")
        with mock.patch("cquarry_cli.run_edit.subprocess.run") as editor:
            for argv in (("--apply",), ("--apply", "--backup-dir", in_tree)):
                with self.subTest(argv):
                    self.assertEqual(self.edit(*argv, env={"EDITOR": "vi"})[0], 2)
            with mock.patch(
                "cquarry_cli.guards.preflight_write_rails", return_value=(1, None)
            ):
                code, _out, _err = self.edit(
                    "--apply", "--backup-dir", str(self.outside), env={"EDITOR": "vi"}
                )
            self.assertEqual(code, 1)
        editor.assert_not_called()

    def test_no_backup_when_nothing_is_committed(self):
        script = {"EDITOR": self.fake_editor({1: {"series_index": "x"}})}
        code, _out, _err = self.edit(
            "--apply", "--backup-dir", str(self.outside), env=script
        )
        self.assertEqual(code, 2)
        self.assertEqual(list(self.outside.iterdir()), [])

    def test_series_and_index_commit_together_in_any_field_order(self):
        for name, index in (("Dune Saga", 3.0), ("Other Saga", 5.0)):
            script = {
                "EDITOR": self.fake_editor({1: {"series": name, "series_index": index}})
            }
            code, _out, err = self.edit(
                "--fields", "series_index,series",
                "--apply", "--backup-dir", str(self.outside), env=script,
            )  # fmt: skip
            self.assertEqual(code, 0, err)
            con = sqlite3.connect(self.db_path)
            row = con.execute(
                "SELECT s.name, b.series_index FROM books b JOIN books_series_link l "
                "ON l.book=b.id JOIN series s ON s.id=l.series WHERE b.id=1"
            ).fetchone()
            con.close()
            self.assertEqual(row, (name, index))

    def test_unusable_editors_and_fields_exit_two(self):
        for argv, env in (
            ((), {"VISUAL": "   "}),
            ((), {"VISUAL": "vim 'unclosed"}),
            ((), {"VISUAL": "''"}),
            (("--fields", " , "), {"EDITOR": "vi"}),
            (("--fields", ""), {"EDITOR": "vi"}),
        ):
            with (
                self.subTest(argv=argv, env=env),
                mock.patch("cquarry_cli.run_edit.subprocess.run") as editor,
            ):
                code, _out, err = self.edit(*argv, env=env)
                self.assertEqual(code, 2)
                self.assertTrue(err.startswith("ERROR: "))
                editor.assert_not_called()

    def test_malformed_buffers_exit_two(self):
        buffers = [b"\xff\xfe"]
        for entry in (
            {"id": True, "title": "X"},
            {"id": 1, "series_index": True},
            {"id": 1, "tags": [None, 123]},
            {"id": 1, "authors": "A"},
            {"id": 1, "title": 7},
            {"id": 1, "publisher": ["P"]},
            {"id": 1, "pubdate": 2024},
        ):
            buffers.append(json.dumps([entry]).encode())
        for data in buffers:
            with self.subTest(data):
                code, out, err = self.edit(env=self.raw_editor(data))
                self.assertEqual((code, out), (2, ""))
                self.assertIn("nothing written", err)


if __name__ == "__main__":
    unittest.main()
