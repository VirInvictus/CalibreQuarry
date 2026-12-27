"""The writer behavior CalibreQuarry relies on at its declared cquarry floor
(issue #408), driven through the CLI over a disposable library.

CI also runs the suite with exactly the declared minimum installed.
"""

import contextlib
import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from _fixtures import build_library

from cquarry_cli.cli import main


class TestEngineMinimum(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.library = self.root / "library"
        self.book_dir = self.library / "Ada Author" / "Old Title (1)"
        self.book_dir.mkdir(parents=True)
        (self.book_dir / "Old Title - Ada Author.epub").write_bytes(b"epub")
        self.db_path = build_library(
            str(self.library / "metadata.db"),
            [
                {
                    "book_id": 1,
                    "title": "Old Title",
                    "authors": [("Ada Author", "Author, Ada")],
                    "path": "Ada Author/Old Title (1)",
                    "formats": [("EPUB", "Old Title - Ada Author", 4)],
                }
            ],
        )
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )

    def _cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--db", self.db_path, *args])
        return code, out.getvalue(), err.getvalue()

    def _rows(self, sql):
        with closing(sqlite3.connect(self.db_path)) as con:
            return con.execute(sql).fetchall()

    def test_rename_keeps_an_occupied_destination(self):
        occupied = self.library / "Ada Author" / "New Title (1)"
        occupied.mkdir()
        keepsake = occupied / "notes.txt"
        keepsake.write_text("mine")
        code, _out, _err = self._cli("--set-title", "1", "New Title")
        self.assertNotEqual(code, 0)
        self.assertEqual(keepsake.read_text(), "mine")
        self.assertEqual(self._rows("SELECT title FROM books"), [("Old Title",)])
        self.assertTrue((self.book_dir / "Old Title - Ada Author.epub").is_file())

    def test_format_preview_writes_nothing(self):
        code, out, err = self._cli(
            "--ids", "1", "--batch-remove-format", "EPUB", "--preview",
            "--format", "json",
        )  # fmt: skip
        self.assertEqual(code, 0, err)
        self.assertIn("EPUB", json.dumps(json.loads(out)))
        self.assertTrue((self.book_dir / "Old Title - Ada Author.epub").is_file())
        self.assertEqual(self._rows("SELECT format FROM data"), [("EPUB",)])

    def test_format_install_publishes_the_exact_bytes(self):
        source = self.root / "candidate.pdf"
        source.write_bytes(b"%PDF candidate")
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        code, _out, err = self._cli("--add-format-file", "1", "PDF", str(source))
        self.assertEqual(code, 0, err)
        (installed,) = self.library.rglob("*.pdf")
        self.assertEqual(hashlib.sha256(installed.read_bytes()).hexdigest(), digest)
        self.assertEqual(
            self._rows("SELECT uncompressed_size FROM data WHERE format = 'PDF'"),
            [(source.stat().st_size,)],
        )

    def test_restore_keeps_the_publisher_link_from_the_sidecar(self):
        link = "https://example.org/publisher"
        links = json.dumps({"publishers": {"Fixture Press": link}}).replace(
            '"', "&quot;"
        )
        (self.book_dir / "metadata.opf").write_text(
            '<package xmlns="http://www.idpf.org/2007/opf" version="2.0">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:opf="http://www.idpf.org/2007/opf">'
            "<dc:title>Old Title</dc:title>"
            '<dc:creator opf:role="aut">Ada Author</dc:creator>'
            "<dc:publisher>Fixture Press</dc:publisher>"
            f'<meta name="calibre:link_maps" content="{links}"/>'
            "</metadata></package>",
            encoding="utf-8",
        )
        code, _out, err = self._cli(
            "run", "restore-database", "--target", str(self.library), "--apply",
            "--force",
        )  # fmt: skip
        self.assertEqual(code, 0, err)
        self.assertEqual(
            self._rows("SELECT name, link FROM publishers"), [("Fixture Press", link)]
        )


if __name__ == "__main__":
    unittest.main()
