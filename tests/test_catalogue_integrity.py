"""The audit lane over cquarry's bulk format read (issue #145): one
``get_formats_bulk`` call replaces the per-book ``get_formats`` and
``format_metadata`` storm, and the catalogue-integrity rows (issue #244)
name a book whose catalogued path the reader blanked or whose format rows
it could not resolve.
"""

import contextlib
import csv
import io
import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cquarry.db import CalibreDB

from cquarry_cli.cli import main
from cquarry_cli.modes.audit import collect_issues

from _fixtures import build_library


def _run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = main(list(argv))
    return rc, out.getvalue(), err.getvalue()


def _put_formats_on_disk(root: Path, db_path: Path, drift=None) -> None:
    """Write every catalogued format file at its stored size; ``drift``
    maps a book's catalogued path to a different on-disk byte count."""
    with contextlib.closing(sqlite3.connect(db_path)) as con:
        rows = con.execute(
            "SELECT b.path, d.name, d.format, d.uncompressed_size "
            "FROM data d JOIN books b ON b.id = d.book"
        ).fetchall()
    for rel, name, fmt, size in rows:
        book_dir = root / rel
        book_dir.mkdir(parents=True, exist_ok=True)
        payload = b"x" * (drift or {}).get(rel, size)
        (book_dir / f"{name}.{fmt.lower()}").write_bytes(payload)


class _AuditCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cquarry_catalogue_")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        # --audit refuses an output file inside the library folder.
        self.out = Path(tempfile.mkdtemp(prefix="cquarry_catalogue_out_"))
        self.addCleanup(shutil.rmtree, self.out, ignore_errors=True)

    def health(self, *extra):
        rc, out, err = _run(
            "--health", "--format", "json", "--db", str(self.db_path), "--quiet", *extra
        )
        self.assertEqual(rc, 0, err)
        return json.loads(out)

    def catalogue_rows(self):
        audit_csv = self.out / "audit.csv"
        rc, text, err = _run(
            "--audit", "--output", str(audit_csv), "--db", str(self.db_path)
        )
        self.assertEqual(rc, 0, err)
        with audit_csv.open(encoding="utf-8", newline="") as fh:
            rows = [
                r
                for r in csv.DictReader(fh)
                if r["issue_type"] == "catalogue_integrity"
            ]
        return text, [(r["id"], r["title"], r["issues"]) for r in rows]


class TestBulkFormatRead(_AuditCase):
    def setUp(self):
        super().setUp()
        self.db_path = build_library(
            self.root / "metadata.db",
            books=[
                {
                    "book_id": n,
                    "title": f"Book {n}",
                    "formats": [("EPUB", f"Book{n}", 7 * n)],
                }
                for n in (1, 2, 3)
            ],
        )
        _put_formats_on_disk(self.root, self.db_path, drift={"Book 2/Book 2 (2)": 9})

    def test_collect_issues_reads_the_formats_once_in_bulk(self):
        # Issue #145's acceptance: no get_formats or format_metadata call
        # per book, and the size drift is still found from the bulk rows.
        with (
            CalibreDB(self.db_path) as db,
            mock.patch.object(
                db, "get_formats", side_effect=AssertionError("N+1 get_formats")
            ) as per_book,
            mock.patch.object(
                db, "format_metadata", side_effect=AssertionError("N+1 format_metadata")
            ) as metadata,
            mock.patch.object(
                db, "get_formats_bulk", wraps=db.get_formats_bulk
            ) as bulk,
        ):
            _issues, extras = collect_issues(db, quiet=True)
        self.assertEqual(bulk.call_count, 1)
        per_book.assert_not_called()
        metadata.assert_not_called()
        self.assertEqual(
            [row["issues"] for row in extras["format_size_drift_rows"]],
            ["format_size_drift [EPUB: db=14 disk=9]"],
        )
        self.assertEqual(extras["catalogue_rows"], [])

    def test_size_drift_row_is_the_shape_the_per_book_reader_produced(self):
        with CalibreDB(self.db_path) as db:
            _issues, extras = collect_issues(db, quiet=True)
        (row,) = extras["format_size_drift_rows"]
        self.assertEqual(
            row,
            {
                "id": "2",
                "title": "Book 2",
                "author": "A, Author",
                "issue_type": "format_size_drift",
                "issues": "format_size_drift [EPUB: db=14 disk=9]",
            },
        )
        self.assertEqual(self.health()["catalogue_integrity"], 0)


class TestCatalogueIntegrity(_AuditCase):
    def setUp(self):
        super().setUp()
        self.db_path = build_library(
            self.root / "metadata.db",
            books=[
                {"book_id": 1, "title": "Healthy", "formats": [("EPUB", "Healthy", 7)]},
                {
                    "book_id": 2,
                    "title": "Escapee",
                    "path": "../outside/Escapee (2)",
                    "formats": ["EPUB"],
                },
                {"book_id": 3, "title": "Nameless", "formats": ["EPUB"]},
            ],
        )
        healthy = self.root / "Healthy" / "Healthy (1)"
        healthy.mkdir(parents=True)
        (healthy / "Healthy.epub").write_bytes(b"x" * 7)
        # An empty data.name: the catalogue reader cannot resolve the row.
        with contextlib.closing(sqlite3.connect(self.db_path)) as con, con:
            con.execute("UPDATE data SET name = '' WHERE book = 3")

    def test_blanked_path_and_unresolvable_row_are_named(self):
        health = self.health()
        self.assertEqual(health["catalogue_integrity"], 2)
        self.assertEqual(health["format_size_drift"], 0)  # the healthy file verified
        rc, text, err = _run(
            "--health", "--fail-on-findings", "--db", str(self.db_path)
        )
        self.assertEqual(rc, 1, err)
        # The label column lines up with its siblings in the health prose.
        self.assertIn("  Format size drift    : 0\n  Catalogue integrity  : 2\n", text)
        text, rows = self.catalogue_rows()
        self.assertIn("Catalogue integrity: 2 finding(s)", text)
        self.assertIn("#2 Escapee: unsafe_book_path; skipped_format_rows [EPUB]", text)
        self.assertEqual(
            rows,
            [
                ("2", "Escapee", "unsafe_book_path; skipped_format_rows [EPUB]"),
                ("3", "Nameless", "skipped_format_rows [EPUB]"),
            ],
        )

    def test_a_resolvable_library_reports_nothing(self):
        other = build_library(
            self.out / "clean.db",
            books=[
                {"book_id": n, "title": f"Clean {n}", "formats": ["EPUB"]}
                for n in (1, 2)
            ],
        )
        _put_formats_on_disk(self.out, other)
        rc, out, err = _run(
            "--health", "--format", "json", "--db", str(other), "--quiet"
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out)["catalogue_integrity"], 0)
        rc, text, err = _run("--health", "--db", str(other))
        self.assertRegex(text, r"Catalogue integrity\s*:\s*0")
        audit_csv = self.out / "clean.csv"
        rc, text, err = _run("--audit", "--output", str(audit_csv), "--db", str(other))
        self.assertNotIn("Catalogue integrity", text)


if __name__ == "__main__":
    unittest.main()
