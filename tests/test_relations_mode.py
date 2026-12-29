"""The --relations read mode (#388 consumer) through the command line: the
sidecar projection, per-book dossiers, and the answers for a missing or
unreadable sidecar. The catalogue's writers are cquarry's own verbs; this
mode only reads."""

import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from _fixtures import build_library
from cquarry.writerelations import WritableRelationStore

from cquarry_cli.cli import main


class TestRelationsMode(unittest.TestCase):
    def setUp(self):
        self.library = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.library / "metadata.db"
        build_library(self.db, [{"book_id": 1, "title": "One", "tags": ("A",)}])

    def _cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--db", str(self.db), *argv])
        return code, out.getvalue(), err.getvalue()

    def _json(self, *argv):
        code, out, err = self._cli("--relations", *argv, "--format", "json")
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def _seed(self):
        store = WritableRelationStore(self.library)
        store.initialize()

    def _sidecar(self):
        path = self.library / ".calrelations" / "relations.db"
        path.parent.mkdir(exist_ok=True)
        return path

    def test_absent_sidecar_is_an_explicit_empty_answer(self):
        payload = self._json()
        self.assertFalse(payload["sidecar"]["present"])
        self.assertIsNone(payload["graph"])
        self.assertIsNone(payload["identity"])
        code, out, _err = self._cli("--relations", "--relations-book", "1")
        self.assertEqual(code, 0)
        self.assertIn("no catalogue sidecar", out)

    def test_present_sidecar_projects_identity_and_graph(self):
        self._seed()
        payload = self._json()
        self.assertTrue(payload["sidecar"]["present"])
        self.assertIsNotNone(payload["identity"])
        self.assertEqual(payload["graph"]["counts"]["entities"], 0)
        _code, out, _err = self._cli("--relations")
        self.assertEqual(
            out, "relations: 0 entities, 0 relationships, 0 candidates (0 bindings)\n"
        )

    def test_dossier_mode_answers_per_book(self):
        self._seed()
        payload = self._json("--relations-book", "1")
        self.assertTrue(payload["book_uuid"])
        self.assertEqual(payload["dossier"]["coverage"]["entities_bound"], 0)

    def test_dossier_text_has_no_graph_header(self):
        self._seed()
        code, out, _err = self._cli("--relations", "--relations-book", "1")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("book 1 ("), out)
        self.assertNotIn("?", out)

    def test_a_bad_book_id_is_a_usage_error(self):
        self._seed()
        for value in ("abc", "", "0", "-1", "999"):
            with self.subTest(value):
                code, out, err = self._cli("--relations", f"--relations-book={value}")
                self.assertEqual((code, out), (2, ""))
                self.assertIn("ERROR: ", err)

    def test_restrict_is_refused(self):
        self._seed()
        for extra in ((), ("--relations-book", "1")):
            code, out, err = self._cli("--restrict", "tags:A", "--relations", *extra)
            self.assertEqual((code, out), (2, ""))
            self.assertIn("does not scope --relations", err)

    def test_an_unreadable_sidecar_is_a_read_failure(self):
        with contextlib.closing(sqlite3.connect(self._sidecar())) as con, con:
            con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
            con.execute("INSERT INTO meta VALUES ('schema_version', '999')")
        foreign = self._sidecar().read_bytes()
        for content in (foreign, b"not a database, " * 100):
            self._sidecar().write_bytes(content)
            for extra in (
                (),
                ("--relations-book", "1"),
                ("--format", "json"),
            ):
                with self.subTest(content=content[:8], extra=extra):
                    code, out, err = self._cli("--relations", *extra)
                    self.assertEqual((code, out), (1, ""))
                    self.assertIn("ERROR: could not read ", err)


if __name__ == "__main__":
    unittest.main()
