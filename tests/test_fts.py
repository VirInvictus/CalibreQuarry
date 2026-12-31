"""Tests for --fts content search and the FTS staleness report (Phase 19 A.1).

The fixture synthesizes a full-text-search.db sidecar beside the temp
metadata.db with known coverage: book 1 indexed (stale: queued in
dirtied_formats), book 2 indexed empty plus a PDF extraction error, and
book 3 never indexed. The missing-sidecar case (the real library's
state) is covered by deleting the sidecar.
"""

import contextlib
import gc
import io
import json
import os
import sqlite3
import tempfile
import unittest
import warnings
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from cquarry.db import CalibreDB

from cquarry_cli.cli import main
from cquarry_cli.modes.fts import fts_staleness

from _fixtures import SCHEMA as _SCHEMA

_BOOKS = [
    (1, "Dune", "Herbert, Frank", ["EPUB"]),
    (2, "Nova", "Delany, Samuel R.", ["EPUB", "PDF"]),
    (3, "Emma", "Austen, Jane", ["EPUB"]),
]

_SIDECAR_SCHEMA = """
CREATE TABLE books_text (book INTEGER, format TEXT, format_size INTEGER,
    format_hash TEXT, searchable_text TEXT, text_size INTEGER, text_hash TEXT,
    err_msg TEXT, timestamp TEXT);
CREATE TABLE dirtied_formats (book INTEGER, format TEXT, timestamp TEXT);
"""


def _build(db_path):
    con = sqlite3.connect(db_path)
    con.executescript(_SCHEMA)
    for bid, title, author_sort, formats in _BOOKS:
        con.execute(
            "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
            "has_cover,last_modified,series_index,path,uuid) VALUES "
            f"({bid},'{title}','{title}','{author_sort}','2024-01-01',"
            f"'2024-01-01',0,'2024-01-02 00:00:00',1.0,'a/b','uuid-{bid}')"
        )
        con.execute(
            "INSERT INTO authors (id,name,sort) VALUES "
            f"({bid},'{'A, Author' if bid == 3 else author_sort}','{author_sort}')"
        )
        con.execute(
            f"INSERT INTO books_authors_link (book,author) VALUES ({bid},{bid})"
        )
        if bid == 1:
            con.execute("INSERT INTO tags (id,name) VALUES (1,'Visible')")
            con.execute("INSERT INTO books_tags_link (book,tag) VALUES (1,1)")
        for n, fmt in enumerate(formats):
            con.execute(
                "INSERT INTO data (book,format,name,uncompressed_size) "
                f"VALUES ({bid},'{fmt}','book{bid}',{1024 * (n + 1)})"
            )
    con.commit()
    con.close()


def _build_sidecar(lib_dir):
    path = os.path.join(lib_dir, "full-text-search.db")
    con = sqlite3.connect(path)
    con.executescript(_SIDECAR_SCHEMA)
    con.execute(
        "INSERT INTO books_text VALUES (1,'EPUB',4096,'h1',"
        "'The spice must flow across the dunes.',39,'t1','','2024-01-03')"
    )
    con.execute(
        "INSERT INTO books_text VALUES (2,'EPUB',2048,'h2','',0,'t2','','2024-01-03')"
    )
    con.execute(
        "INSERT INTO books_text VALUES (2,'PDF',2048,'h3','',0,'t3',"
        "'DRM: encryption found','2024-01-03')"
    )
    con.execute("INSERT INTO dirtied_formats VALUES (1,'EPUB','2024-01-04')")
    con.commit()
    con.close()


class _FtsCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="cquarry_fts_")
        self.addCleanup(self._cleanup_dir, self.tmpdir)
        self.db_path = os.path.join(self.tmpdir, "metadata.db")
        _build(self.db_path)
        _build_sidecar(self.tmpdir)

    def _cleanup_dir(self, path):
        import shutil

        shutil.rmtree(path, ignore_errors=True)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def open_db(self):
        db = CalibreDB(self.db_path)
        self.addCleanup(db.close)
        return db


class TestFtsSearch(_FtsCase):
    def test_content_match(self):
        code, out, _ = self.run_cli("--fts", "spice", "--db", self.db_path)
        self.assertEqual(code, 0)
        # One match; the staleness tail below names other books by design,
        # so assert on the match header, not the whole output.
        self.assertIn("FTS Content Search: 'spice' (1 books)", out)
        self.assertIn("#1 Dune", out)

    def test_case_folding(self):
        code, out, _ = self.run_cli("--fts", "SPICE", "--db", self.db_path)
        self.assertEqual(code, 0)
        self.assertIn("Dune", out)

    def test_no_match_exits_0(self):
        code, out, _ = self.run_cli("--fts", "zzzunfindable", "--db", self.db_path)
        self.assertEqual(code, 0)
        self.assertIn("0 book(s)", out)

    def test_empty_query_refused(self):
        code, _, err = self.run_cli("--fts", "  ", "--db", self.db_path)
        self.assertEqual(code, 2)
        self.assertIn("non-empty", err)

    def test_json_output(self):
        fd, path = tempfile.mkstemp(suffix=".json", prefix="cquarry_fts_out_")
        os.close(fd)
        self.addCleanup(os.unlink, path)
        code, _, _ = self.run_cli(
            "--fts",
            "spice",
            "--format",
            "json",
            "--output",
            path,
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0)
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["id"], 1)
        self.assertEqual(data[0]["formats"], ["EPUB"])

    def test_json_stdout_is_pure_json(self):
        # #102 part 1: without --output, the "Exported N..." status line
        # rode the same stdout as the JSON array and broke | jq; it
        # belongs on stderr (export.py's precedent).
        code, out, err = self.run_cli(
            "--fts", "spice", "--format", "json", "--db", self.db_path
        )
        self.assertEqual(code, 0)
        data = json.loads(out)  # raises on any trailer
        self.assertEqual(data[0]["id"], 1)
        self.assertIn("Exported", err)

    def test_engine_snippets_follow_selected_ids_and_format(self):
        fts = Path(self.tmpdir) / "full-text-search.db"
        with contextlib.closing(sqlite3.connect(fts)) as sidecar, sidecar:
            sidecar.execute(
                "UPDATE books_text SET searchable_text = ? WHERE book = 2 AND format = 'PDF'",
                ("Delany wrote SPÍCE into this PDF passage.",),
            )
        with mock.patch.object(
            CalibreDB, "get_book_text", side_effect=AssertionError("per-format reread")
        ):
            code, out, err = self.run_cli(
                "--fts",
                "spice",
                "--restrict",
                "id:2",
                "--fmt",
                "pdf",
                "--snippets",
                "--format",
                "json",
                "--db",
                self.db_path,
            )
        self.assertEqual(code, 0, err)
        (hit,) = json.loads(out)
        self.assertEqual(hit["id"], 2)
        self.assertEqual(hit["formats"], ["PDF"])
        self.assertEqual(
            hit["snippets"], {"PDF": "Delany wrote SPÍCE into this PDF passage."}
        )

    def test_restrict_closes_the_text_index(self):
        gc.collect()
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            code, _out, err = self.run_cli(
                "--fts", "spice", "--restrict", "id:1", "--db", self.db_path
            )
            gc.collect()
        self.assertEqual(code, 0, err)
        self.assertEqual([str(w.message) for w in caught], [])

    def test_restrict_composes(self):
        # Book 1 is the only content match; a universe without it finds none.
        code, out, _ = self.run_cli(
            "--fts", "spice", "--restrict", "id:3", "--db", self.db_path
        )
        self.assertEqual(code, 0)
        self.assertIn("0 book(s)", out)
        # The staleness tail is scoped too: book 3 alone is never indexed.
        self.assertIn("Never indexed: 1", out)


class TestFtsStaleness(_FtsCase):
    def test_staleness_classes(self):
        with self.open_db() as db:
            report = fts_staleness(db)
        self.assertTrue(report["sidecar_present"])
        self.assertEqual(report["never_indexed"], [(3, "EPUB")])
        self.assertEqual(report["indexed_empty"], [(2, "EPUB")])
        self.assertEqual(
            report["extraction_errors"], {2: {"PDF": "DRM: encryption found"}}
        )
        self.assertEqual(report["stale_queued"], [(1, "EPUB")])

    def test_status_mode_reports_all_classes(self):
        code, out, _ = self.run_cli("--fts-status", "--db", self.db_path)
        self.assertEqual(code, 0)
        self.assertIn("Never indexed: 1", out)
        self.assertIn("Indexed empty (no extractable text): 1", out)
        self.assertIn("Stale, queued for re-index (dirtied_formats): 1", out)
        self.assertIn("Extraction errors: 1", out)

    def test_status_adds_whole_library_indexing_progress(self):
        code, out, err = self.run_cli(
            "--fts-status",
            "--restrict",
            "id:2",
            "--format",
            "json",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(
            data["indexing_progress"], {"queued_formats": 1, "total_formats": 4}
        )
        self.assertFalse(data["indexing_enabled"])
        self.assertEqual(data["stale_queued"], [])

    def test_missing_sidecar_degrades(self):
        os.unlink(os.path.join(self.tmpdir, "full-text-search.db"))
        code, out, _ = self.run_cli("--fts-status", "--db", self.db_path)
        self.assertEqual(code, 0)
        self.assertIn("sidecar", out)
        self.assertIn("Never indexed: 4", out)  # 1/EPUB, 2/EPUB, 2/PDF, 3/EPUB

    def test_staleness_is_read_only(self):
        before = os.stat(os.path.join(self.tmpdir, "full-text-search.db"))
        code, _, _ = self.run_cli("--fts-status", "--db", self.db_path)
        self.assertEqual(code, 0)
        after = os.stat(os.path.join(self.tmpdir, "full-text-search.db"))
        self.assertEqual(before.st_mtime_ns, after.st_mtime_ns)


class TestFtsCoverageInAudit(_FtsCase):
    """Phase 19 B.6: the staleness classes render as --audit rows
    (fts_coverage) when the sidecar exists, and stay out of the CSV
    when it does not (the whole library would be one class)."""

    def run_audit_csv(self, *extra):
        import csv as csv_mod
        import tempfile as tf

        fd, path = tf.mkstemp(suffix=".csv", prefix="cquarry_fts_audit_")
        os.close(fd)
        self.addCleanup(os.unlink, path)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["--audit", "--db", self.db_path, "--output", path, *extra])
        self.assertEqual(code, 0, err.getvalue())
        with open(path) as f:
            rows = [
                r for r in csv_mod.DictReader(f) if r["issue_type"] == "fts_coverage"
            ]
        return rows, out.getvalue()

    def test_coverage_rows_render_with_sidecar(self):
        rows, out = self.run_audit_csv()
        found = {(r["id"], r["issues"]) for r in rows}
        self.assertIn(("3", "fts_never_indexed [EPUB]"), found)
        self.assertIn(("2", "fts_indexed_empty [EPUB]"), found)
        self.assertIn(("2", "fts_extraction_error [PDF]"), found)
        self.assertIn(("1", "fts_stale_queued [EPUB]"), found)
        self.assertIn("FTS coverage: 4 finding(s)", out)

    def test_no_sidecar_keeps_csv_silent(self):
        os.unlink(os.path.join(self.tmpdir, "full-text-search.db"))
        rows, out = self.run_audit_csv()
        self.assertEqual(rows, [])
        self.assertIn("FTS sidecar absent", out)
        self.assertIn("4 text-capable format(s) never indexed", out)

    def test_restrict_scopes_coverage_rows(self):
        rows, _ = self.run_audit_csv("--restrict", "id:2")
        found = {(r["id"], r["issues"]) for r in rows}
        self.assertIn(("2", "fts_indexed_empty [EPUB]"), found)
        self.assertNotIn(("3", "fts_never_indexed [EPUB]"), found)
        self.assertNotIn(("1", "fts_stale_queued [EPUB]"), found)


class TestFtsEvidence(_FtsCase):
    """The #422 evidence check over a library whose files really exist.

    The engine's verified class requires the recorded hash to match the
    bytes on disk, so this case writes real format files and records
    their actual digests in the sidecar."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="cquarry_fts_ev_")
        self.addCleanup(self._cleanup_dir, self.tmpdir)
        self.db_path = os.path.join(self.tmpdir, "metadata.db")
        _build(self.db_path)
        self._write_book_files()
        self._build_evidence_sidecar()

    def _write_book_files(self):
        import hashlib

        book_dir = os.path.join(self.tmpdir, "a", "b")
        os.makedirs(book_dir, exist_ok=True)
        self._digests = {}
        for bid in (1, 2, 3):
            payload = f"payload {bid} with nothing findable here".encode()
            path = os.path.join(book_dir, f"book{bid}.epub")
            with open(path, "wb") as fh:
                fh.write(payload)
            self._digests[(bid, "EPUB")] = (
                hashlib.sha1(payload).hexdigest(),
                len(payload),
            )

    def _build_evidence_sidecar(self):
        import hashlib

        path = os.path.join(self.tmpdir, "full-text-search.db")
        con = sqlite3.connect(path)
        con.executescript(_SIDECAR_SCHEMA)

        def text_sha1(text):
            return hashlib.sha1(text.encode("utf-8")).hexdigest()

        # text_hash must be the SHA-1 of the extracted text bytes, or the
        # engine withdraws "verified" when it reads the text back.
        rows = [
            (1, "EPUB")
            + self._digests[(1, "EPUB")]
            + ("The spice must flow across the dunes.",),
            (2, "EPUB")
            + self._digests[(2, "EPUB")]
            + ("Quiet prose without the needle.",),
            (3, "EPUB") + self._digests[(3, "EPUB")] + ("Plain text with no needle.",),
        ]
        for bid, fmt, file_sha1, file_size, text in rows:
            con.execute(
                "INSERT INTO books_text VALUES (?,?,?,?,?,?,?,'','2024-01-03')",
                (bid, fmt, file_size, file_sha1, text, len(text), text_sha1(text)),
            )
        # Book 2's PDF carries a recorded extraction error; no file needed
        # (the error check fires before the digest read).
        con.execute(
            "INSERT INTO books_text VALUES (2,'PDF',2048,'h3','',0,'t3',"
            "'DRM: encryption found','2024-01-03')"
        )
        con.commit()
        con.close()

    def test_found_counts_verified_matches(self):
        code, out, _ = self.run_cli(
            "--fts", "spice", "--fts-evidence", "--db", self.db_path
        )
        self.assertEqual(code, 0)
        self.assertIn("FTS evidence: found", out)
        self.assertIn("1 match(es), 1 verified", out)
        # 5.13.3 (#438): the matches are named, snippets or not.
        self.assertIn("#1 Dune", out)
        self.assertIn("[EPUB]\n", out)

    def test_unverified_matches_are_not_called_missing(self):
        # 5.13.3 (#438)
        sidecar = os.path.join(self.tmpdir, "full-text-search.db")
        con = sqlite3.connect(sidecar)
        con.execute("INSERT INTO dirtied_formats VALUES (1,'EPUB','2024-01-04')")
        con.commit()
        con.close()
        code, out, _ = self.run_cli(
            "--fts", "spice", "--fts-evidence", "--snippets", "--db", self.db_path
        )
        self.assertEqual(code, 0)
        self.assertIn("Inconclusive: 1 match(es) found", out)
        self.assertNotIn("no-matches answer", out)
        self.assertIn("#1 Dune", out)
        self.assertIn("[EPUB] (dirty)", out)

    def test_matches_past_the_limit_are_counted(self):
        # 5.13.3 (#438)
        from functools import partial

        from cquarry_cli.modes import fts

        limited = partial(fts.search_text_evidence, limit=1)
        with mock.patch.object(fts, "search_text_evidence", limited):
            _, out, _ = self.run_cli(
                "--fts", "needle", "--fts-evidence", "--db", self.db_path
            )
        self.assertIn("... and 1 more match(es) not listed", out)

    def test_evidence_json_carries_coverage_and_books(self):
        fd, path = tempfile.mkstemp(suffix=".json", prefix="cquarry_fts_ev_out_")
        os.close(fd)
        self.addCleanup(os.unlink, path)
        code, _, _ = self.run_cli(
            "--fts",
            "spice",
            "--fts-evidence",
            "--format",
            "json",
            "--output",
            path,
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0)
        with open(path, encoding="utf-8") as fh:
            payload = json.load(fh)
        self.assertEqual(payload["outcome"], "found")
        self.assertEqual(payload["verified_matches"], 1)
        entries = {
            (e["book_id"], e["format"]): e["status"]
            for e in payload["coverage"]["entries"]
        }
        self.assertEqual(entries[(1, "EPUB")], "verified")
        self.assertEqual(entries[(2, "PDF")], "failed")
        self.assertEqual(payload["books"]["1"]["title"], "Dune")

    def test_no_matches_trusted_when_coverage_completes(self):
        # Only book 1 is in scope (its tag), its EPUB verifies, and the
        # needle is absent everywhere in that scope.
        code, out, _ = self.run_cli(
            "--fts",
            "zzzunfindable",
            "--fts-evidence",
            "--restrict",
            "tags:Visible",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0)
        self.assertIn("no_matches", out)
        self.assertIn("can be trusted", out)

    def test_inconclusive_names_the_reasons(self):
        # Whole library: book 2's PDF failed extraction and book 3's EPUB
        # is queued for re-extraction, so coverage is incomplete.
        import sqlite3 as sq

        sidecar = os.path.join(self.tmpdir, "full-text-search.db")
        con = sq.connect(sidecar)
        con.execute("INSERT INTO dirtied_formats VALUES (3,'EPUB','2024-01-04')")
        con.commit()
        con.close()
        code, out, _ = self.run_cli(
            "--fts", "zzzunfindable", "--fts-evidence", "--db", self.db_path
        )
        self.assertEqual(code, 0)
        self.assertIn("inconclusive", out)
        self.assertIn("#2 PDF: failed", out)
        self.assertIn("#3 EPUB: dirty", out)

    def test_scope_cap_refuses_with_guidance(self):
        code, _, err = self.run_cli(
            "--fts",
            "spice",
            "--fts-evidence",
            "--fts-max-books",
            "2",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 2)
        self.assertIn("--fts-max-books", err)
        self.assertIn("3 books are selected", err)

    def test_zero_cap_refuses(self):
        code, _, err = self.run_cli(
            "--fts",
            "spice",
            "--fts-evidence",
            "--fts-max-books",
            "0",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 2)
        self.assertIn("positive integer", err)

    def test_empty_scope_refuses(self):
        code, _, err = self.run_cli(
            "--fts",
            "spice",
            "--fts-evidence",
            "--restrict",
            "tags:NoSuchTagAnywhere",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 2)
        self.assertIn("at least one book", err)

    def test_evidence_modifier_refused_off_its_mode(self):
        code, _, err = self.run_cli("--stats", "--fts-evidence", "--db", self.db_path)
        self.assertEqual(code, 2)
        self.assertIn("--fts-evidence is a modifier of --fts", err)

    def test_max_books_modifier_refused_off_its_mode(self):
        # Truthy default: only an argv presence counts (#346 doctrine).
        code, _, err = self.run_cli(
            "--stats", "--fts-max-books", "5", "--db", self.db_path
        )
        self.assertEqual(code, 2)
        self.assertIn("--fts-max-books is a modifier of --fts", err)

    def test_evidence_respects_single_format_filter(self):
        code, out, _ = self.run_cli(
            "--fts",
            "zzzunfindable",
            "--fts-evidence",
            "--fmt",
            "EPUB",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0)
        # Only EPUB entries are in scope; book 2's failed PDF is not, and
        # all three EPUBs verify, so the empty answer is trusted.
        self.assertIn("no_matches", out)
        self.assertNotIn("failed", out)

    def test_evidence_empty_format_filter_refuses(self):
        # The pass-through shape: an exactly-empty --fmt reaches the
        # engine's refusal like the plain path, it never widens to all
        # formats (review finding on #422).
        code, _, err = self.run_cli(
            "--fts",
            "spice",
            "--fts-evidence",
            "--fmt",
            "",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 2)
        self.assertIn("format", err)

    def test_help_json_lists_the_evidence_modifiers(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["--help", "json"]), 0)
        modes = json.loads(out.getvalue())["read_modes"]["fts"]["modifiers"]
        flags = {m["flag"]: m for m in modes}
        # Mode-owned modifiers carry the flag name only (the --fmt shape).
        self.assertIn("--fts-evidence", flags)
        self.assertIn("--fts-max-books", flags)


if __name__ == "__main__":
    unittest.main()
