"""Tests for cquarry_cli's first write flow (--set-title) and the audit
mode's "Pending OPF sync" section.

--set-title goes through cquarry.write.WritableCalibreDB, which registers
Calibre's trigger UDFs, refreshes the title's sort key, bumps last_modified,
and records the book in metadata_dirtied -- the queue upstream consumes to
regenerate sidecar .opfs. Both behaviors are asserted here against a temp
database built with stdlib only.
"""

import contextlib
import io
import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from cquarry.db import CalibreDB
from cquarry.write import WritableCalibreDB

from cquarry_cli import writeops
from cquarry_cli.cli import main
from cquarry_cli.plugins import gates
from cquarry_cli.writeops import run_write
from cquarry_cli.modes.audit import run_audit

from _fixtures import SCHEMA as _SCHEMA


class _TempDBCase(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )
        # #312: the db (and any directories WritableCalibreDB.add_book
        # creates beside it) lives in a per-test TemporaryDirectory now;
        # a mkstemp directly in $TMPDIR leaked book directories there
        # forever, and cquarry 2.19.0+'s occupied-directory guard made
        # the leak fatal to every later run sharing TMPDIR.
        self._tmpdir = tempfile.TemporaryDirectory(prefix="cquarry_write_")
        self.addCleanup(self._tmpdir.cleanup)
        self.db_path = os.path.join(self._tmpdir.name, "metadata.db")
        con = sqlite3.connect(self.db_path)
        con.executescript(_SCHEMA)
        con.executemany(
            "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
            "has_cover,last_modified,series_index,path,uuid) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    1,
                    "Old Title",
                    "Old Title",
                    "Author A",
                    "2020-01-01",
                    "2020-01-01",
                    1,
                    "2020-01-01 00:00:00",
                    1.0,
                    "p1",
                    "u1",
                ),
                (
                    2,
                    "Other",
                    "Other",
                    "Author A",
                    "2020-01-02",
                    "2020-01-02",
                    0,
                    "2020-01-02 00:00:00",
                    1.0,
                    "p2",
                    "u2",
                ),
            ],
        )
        con.execute(
            "INSERT INTO authors (id, name, sort) VALUES (1, 'Author A', 'A, Author')"
        )
        con.executemany(
            "INSERT INTO books_authors_link (book, author) VALUES (?, 1)", [(1,), (2,)]
        )
        con.commit()
        con.close()


class TestWritePreflight(_TempDBCase):
    def test_column_policy_normalizes_labels(self):
        for name in writeops.FORBIDDEN_COLUMNS:
            for label in (name, f" #{name.upper()} ", f"# {name}"):
                with self.subTest(label=label):
                    self.assertTrue(writeops.is_forbidden_column(label))
        self.assertFalse(writeops.is_forbidden_column(" #genre "))

    @mock.patch("cquarry_cli.guards.calibre_running", return_value=True)
    @mock.patch("cquarry.write.WritableCalibreDB")
    def test_cli_writes_refuse_before_opening_the_writer(self, writer, probe):
        for verbs in (
            ["--set-title", "1", "Renamed"],
            ["--set-title", "1", "Renamed", "--set-rating", "1", "4"],
        ):
            with self.subTest(verbs=verbs):
                err = io.StringIO()
                with redirect_stderr(err):
                    self.assertEqual(main(["--db", self.db_path, *verbs]), 1)
                self.assertIn("Calibre is running", err.getvalue())
        writer.assert_not_called()
        self.assertEqual(probe.call_count, 2)

    @mock.patch("cquarry_cli.guards.calibre_running", return_value=True)
    @mock.patch("cquarry.write.WritableCalibreDB")
    def test_tui_write_wrapper_refuses_and_remove_preview_stays_read_only(
        self, writer, probe
    ):
        with redirect_stderr(io.StringIO()):
            self.assertEqual(writeops.op_set_title(self.db_path, 1, "Renamed"), 1)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(writeops.op_remove_book(self.db_path, 1, confirm=False), 0)
        writer.assert_not_called()
        probe.assert_called_once()


class TestSetTitleWriteFlow(_TempDBCase):
    def test_rename_updates_sort_and_queues_opf_regen(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--set-title", "1", "The New Title", "--db", self.db_path])
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db_path)
        try:
            title, sort, lm = con.execute(
                "SELECT title, sort, last_modified FROM books WHERE id=1"
            ).fetchone()
            self.assertEqual((title, sort), ("The New Title", "New Title, The"))
            self.assertNotEqual(lm, "2020-01-01 00:00:00")
            self.assertEqual(
                [r[0] for r in con.execute("SELECT book FROM metadata_dirtied")], [1]
            )
        finally:
            con.close()

    def test_missing_book_fails_cleanly(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err) as err_cap:
            rc = main(["--set-title", "99", "Nope", "--db", self.db_path])
        self.assertEqual(rc, 1)
        self.assertIn("Book 99 not found", err_cap.getvalue())
        con = sqlite3.connect(self.db_path)
        try:
            n = con.execute("SELECT COUNT(*) FROM metadata_dirtied").fetchone()[0]
            self.assertEqual(n, 0)
        finally:
            con.close()

    def test_non_integer_book_id_rejected(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--set-title", "abc", "Nope", "--db", self.db_path])
        self.assertEqual(rc, 2)


class TestSingleVerbBatchWrap(_TempDBCase):
    """The sweep's P1: run_write executed the action bare, so an interrupt
    landing between a setter's write and its bookkeeping could commit a
    torn edit. The single action now runs inside a batch() like every
    batched path, on top of cquarry 1.15's BaseException rollback."""

    def test_interrupt_mid_write_commits_nothing(self):
        def sabotage(wdb):
            wdb.add_tag(1, "ghost")
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            run_write(self.db_path, sabotage)
        con = sqlite3.connect(self.db_path)
        ghosts = con.execute(
            "SELECT COUNT(*) FROM books_tags_link l JOIN tags t ON t.id = l.tag "
            "WHERE t.name = 'ghost'"
        ).fetchone()[0]
        pending = con.execute("SELECT COUNT(*) FROM metadata_dirtied").fetchone()[0]
        con.close()
        self.assertEqual(ghosts, 0)
        self.assertEqual(pending, 0)  # no tag without its OPF-regen row


class TestParseBookId(_TempDBCase):
    """int() tolerates underscores; book ids do not ('5_0' is not a book)."""

    def test_underscore_form_is_rejected(self):
        from cquarry_cli.writeops import parse_book_id

        err = io.StringIO()
        with redirect_stderr(err):
            self.assertIsNone(parse_book_id("5_0"))
        self.assertIn("BOOK_ID must be an integer", err.getvalue())

    def test_plain_digits_still_parse(self):
        from cquarry_cli.writeops import parse_book_id

        self.assertEqual(parse_book_id("42"), 42)


class TestRemoveBookDryRunReadOnly(_TempDBCase):
    """The dry run described the removal while holding the read-WRITE
    handle; it now goes through a read-only connection and never opens
    WritableCalibreDB at all."""

    def test_dry_run_never_opens_the_write_handle(self):
        from cquarry.write import WritableCalibreDB

        with mock.patch.object(
            WritableCalibreDB,
            "__enter__",
            side_effect=AssertionError("dry run opened the write handle"),
        ):
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = main(["--remove-book", "1", "--db", self.db_path])
        self.assertEqual(rc, 0)
        self.assertIn("DRY RUN", out.getvalue())
        con = sqlite3.connect(self.db_path)
        still = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        con.close()
        self.assertEqual(still, 2)  # nothing removed

    def test_dry_run_names_title_and_formats(self):
        # The dry run's reads go through cquarry's read-only CalibreDB
        # (its raw sqlite3 reads retired in the L2.6 pass), and the
        # destructive-op line is recast with a colon, not a dash.
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = writeops._remove_book_dry_run(self.db_path, 1)
        self.assertEqual(rc, 0)
        text = out.getvalue()
        self.assertIn("DRY RUN: would permanently remove book 1", text)
        self.assertIn("'Old Title'", text)
        self.assertIn("formats: none", text)

    def test_dry_run_of_an_unknown_id_says_so(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = writeops._remove_book_dry_run(self.db_path, 99)
        self.assertEqual(rc, 0)
        self.assertIn("'<unknown>'", out.getvalue())


class TestForbiddenColumnChokepoint(_TempDBCase):
    """The sweep's P2: #reading_status/status/date_read were refused at
    set mode's door but open at the single-book verbs and the TUI. The
    refusal now lives in the writeops action builders (the shared
    chokepoint, cquarry 1.17 having deferred it upstream), so every door
    is closed and the three names come from one tuple."""

    def test_single_book_set_column_refuses_banned_labels(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err) as err_cap:
            rc = main(
                ["--set-column", "1", "reading_status", "read", "--db", self.db_path]
            )
        self.assertEqual(rc, 2)
        self.assertIn("banned for column writes", err_cap.getvalue())

    def test_single_book_clear_column_refuses_banned_labels(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err) as err_cap:
            rc = main(["--clear-column", "1", "#status", "--db", self.db_path])
        self.assertEqual(rc, 2)
        self.assertIn("banned for column writes", err_cap.getvalue())

    def test_tui_column_ops_refuse_banned_labels(self):
        from cquarry_cli import writeops

        err = io.StringIO()
        with redirect_stderr(err):
            rc = writeops.op_set_column(self.db_path, 1, "#reading_status", "read")
        self.assertEqual(rc, 2)
        self.assertIn("banned for column writes", err.getvalue())
        err = io.StringIO()
        with redirect_stderr(err):
            rc = writeops.op_clear_column(self.db_path, 1, "DATE_READ")
        self.assertEqual(rc, 2)
        self.assertIn("banned for column writes", err.getvalue())


class TestAuditPendingOPFSync(_TempDBCase):
    def test_pending_section_lists_queued_books(self):
        con = sqlite3.connect(self.db_path)
        con.executemany("INSERT INTO metadata_dirtied (book) VALUES (?)", [(2,), (1,)])
        con.commit()
        con.close()
        db = CalibreDB(self.db_path)
        try:
            outdir = tempfile.mkdtemp()
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                run_audit(db, os.path.join(outdir, "audit.csv"))
            text = out.getvalue()
            self.assertIn("Pending OPF sync: 2 book(s)", text)
            self.assertIn("#1 Old Title", text)
            self.assertIn("#2 Other", text)
        finally:
            db.close()

    def test_no_section_when_queue_empty(self):
        db = CalibreDB(self.db_path)
        try:
            outdir = tempfile.mkdtemp()
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                run_audit(db, os.path.join(outdir, "audit.csv"))
            self.assertNotIn("Pending OPF sync", out.getvalue())
        finally:
            db.close()


class TestWriteVerbs(_TempDBCase):
    """The v3.19 write-verb surface: authors/rating/comments/column/remove,
    all through _run_write's clean error paths."""

    def test_set_authors(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--set-authors",
                    "1",
                    "Leckie, Ann; Second Author",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db_path)
        names = [
            r[0]
            for r in con.execute(
                "SELECT a.name FROM books_authors_link l JOIN authors a "
                "ON a.id=l.author WHERE l.book=1 ORDER BY l.id"
            )
        ]
        asort = con.execute("SELECT author_sort FROM books WHERE id=1").fetchone()[0]
        dirtied = [r[0] for r in con.execute("SELECT book FROM metadata_dirtied")]
        con.close()
        # 1.26 cquarry stores NEW author rows comma-as-pipe (upstream's
        # creation path) and the author_sort joins each row's flipped
        # sort key, so even the comma-less author sorts "Author, Second".
        self.assertEqual(names, ["Leckie| Ann", "Second Author"])
        self.assertEqual(asort, "Leckie, Ann & Author, Second")
        self.assertEqual(dirtied, [1])

    def test_set_rating_and_range_check(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--set-rating", "1", "4.5", "--db", self.db_path])
        self.assertEqual(rc, 0)
        with contextlib.closing(sqlite3.connect(self.db_path)) as con:
            val = con.execute(
                "SELECT r.rating FROM books_ratings_link l "
                "JOIN ratings r ON r.id = l.rating WHERE l.book = 1"
            ).fetchone()
        self.assertEqual(val[0], 9)  # stored x2
        out2, err2 = io.StringIO(), io.StringIO()
        with redirect_stdout(out2), redirect_stderr(err2):
            rc = main(["--set-rating", "1", "7", "--db", self.db_path])
        self.assertEqual(rc, 2)  # range rejected before any write opens

    def test_set_column_enum_validation_surfaces_as_error(self):
        with WritableCalibreDB(self.db_path) as wdb:
            wdb.create_custom_column(
                "mood", "Mood", "enumeration", display={"enum_values": ["Calm", "Dark"]}
            )
        for column, value, message in (
            ("#mood", "Loud", "Loud"),
            ("#missing", "x", "missing"),
        ):
            with self.subTest(column):
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    rc = main(
                        ["--set-column", "1", column, value, "--db", self.db_path]
                    )
                self.assertEqual((rc, out.getvalue()), (1, ""))
                self.assertIn(message, err.getvalue())
        with redirect_stdout(io.StringIO()):
            rc = main(["--set-column", "1", "#mood", "Dark", "--db", self.db_path])
        self.assertEqual(rc, 0)
        with CalibreDB(self.db_path) as db:
            self.assertEqual(db.load_custom_column("#mood"), {1: "Dark"})

    def test_remove_book_dry_run_then_confirm(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--remove-book", "1", "--db", self.db_path])
        self.assertEqual(rc, 0)
        text = out.getvalue()
        self.assertIn("DRY RUN", text)
        with contextlib.closing(sqlite3.connect(self.db_path)) as con:
            still_there = con.execute(
                "SELECT COUNT(*) FROM books WHERE id=1"
            ).fetchone()[0]
        self.assertEqual(still_there, 1)

        out2, err2 = io.StringIO(), io.StringIO()
        with redirect_stdout(out2), redirect_stderr(err2):
            rc = main(["--remove-book", "1", "--confirm-remove", "--db", self.db_path])
        self.assertEqual(rc, 0)
        with contextlib.closing(sqlite3.connect(self.db_path)) as con:
            gone = con.execute("SELECT COUNT(*) FROM books WHERE id=1").fetchone()[0]
        self.assertEqual(gone, 0)


class TestSetPubdateWriteFlow(_TempDBCase):
    """--set-pubdate / --clear-pubdate ride cquarry 1.7's set_pubdate:
    TEXT normalization, sentinel clear, no-op honesty."""

    def test_set_pubdate_normalizes_to_calibre_text(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--set-pubdate", "1", "1991-10-01", "--db", self.db_path])
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db_path)
        try:
            pubdate, lm = con.execute(
                "SELECT pubdate, last_modified FROM books WHERE id=1"
            ).fetchone()
            self.assertEqual(pubdate, "1991-10-01 00:00:00+00:00")
            self.assertNotEqual(lm, "2020-01-01 00:00:00")
            self.assertEqual(
                [r[0] for r in con.execute("SELECT book FROM metadata_dirtied")], [1]
            )
        finally:
            con.close()

    def test_set_pubdate_unparseable_fails_cleanly(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err) as err_cap:
            rc = main(["--set-pubdate", "1", "sentinel pubdate", "--db", self.db_path])
        self.assertEqual(rc, 1)
        self.assertIn("Unparseable pubdate", err_cap.getvalue())

    def test_clear_pubdate_writes_sentinel(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--clear-pubdate", "1", "--db", self.db_path])
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db_path)
        try:
            pubdate = con.execute("SELECT pubdate FROM books WHERE id=1").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(pubdate, "0101-01-01 00:00:00+00:00")


class TestBatchedWriteVerbs(_TempDBCase):
    """Several write verbs in one invocation share ONE batch() transaction
    (cquarry >= 1.7): all-or-nothing, committed exactly once. This is the
    multi-mutation shape the 2026-08-27 phase-3 pass needed (~45 mutations
    that each committed separately)."""

    def test_multi_verb_commits_all(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--set-title",
                    "1",
                    "Batched",
                    "--set-pubdate",
                    "1",
                    "2001-02-03",
                    "--add-tag",
                    "1",
                    "Curated",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db_path)
        try:
            title, pubdate = con.execute(
                "SELECT title, pubdate FROM books WHERE id=1"
            ).fetchone()
            tags = [
                r[0]
                for r in con.execute(
                    "SELECT t.name FROM books_tags_link l JOIN tags t "
                    "ON t.id=l.tag WHERE l.book=1"
                )
            ]
        finally:
            con.close()
        self.assertEqual((title, pubdate), ("Batched", "2001-02-03 00:00:00+00:00"))
        self.assertEqual(tags, ["Curated"])
        self.assertIn("applied: add tag 'Curated' to book 1", out.getvalue())
        self.assertIn(
            "Committed as one transaction: 3 applied, 0 already-so", out.getvalue()
        )

    def test_multi_verb_failure_rolls_everything_back(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err) as err_cap:
            rc = main(
                [
                    "--set-title",
                    "1",
                    "Should Not Stick",
                    "--set-pubdate",
                    "99",
                    "2001-02-03",  # unknown book
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 1)
        self.assertIn("rolled back", err_cap.getvalue())
        con = sqlite3.connect(self.db_path)
        try:
            title = con.execute("SELECT title FROM books WHERE id=1").fetchone()[0]
            dirtied = con.execute("SELECT COUNT(*) FROM metadata_dirtied").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(title, "Old Title")
        self.assertEqual(dirtied, 0)

    def test_remove_book_refuses_batch_combinations(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err) as err_cap:
            rc = main(
                [
                    "--set-title",
                    "1",
                    "X",
                    "--remove-book",
                    "2",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 2)
        self.assertIn("cannot be combined", err_cap.getvalue())


class TestRenameEntityAndSortSetters(_TempDBCase):
    """3.45.0: the curation verbs over cquarry 1.19's rename_entity and
    the passthrough sort setters -- the riders shipped two releases
    before any consumer consumed them."""

    def _seed_tags(self):
        con = sqlite3.connect(self.db_path)
        con.executescript(
            """
            INSERT INTO tags (id, name) VALUES (1, 'Fic.SciFi'),
                (2, 'Fic.Science Fiction');
            INSERT INTO books_tags_link (book, tag) VALUES (1, 1), (2, 1);
            """
        )
        con.commit()
        con.close()

    def _tags(self):
        con = sqlite3.connect(self.db_path)
        rows = con.execute("SELECT name FROM tags ORDER BY id").fetchall()
        con.close()
        return [r[0] for r in rows]

    def test_rename_tag_updates_the_row_everywhere(self):
        self._seed_tags()
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--rename-entity",
                    "tags",
                    "Fic.SciFi",
                    "Fic.Speculative",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0)
        self.assertEqual(self._tags(), ["Fic.Speculative", "Fic.Science Fiction"])
        with contextlib.closing(sqlite3.connect(self.db_path)) as con:
            links = con.execute(
                "SELECT COUNT(*) FROM books_tags_link WHERE tag = 1"
            ).fetchone()[0]
        self.assertEqual(links, 2)  # every linking book moved with it

    def test_rename_into_an_existing_tag_merges(self):
        self._seed_tags()
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--rename-entity",
                    "tags",
                    "Fic.SciFi",
                    "Fic.Science Fiction",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0)
        self.assertEqual(self._tags(), ["Fic.Science Fiction"])
        with contextlib.closing(sqlite3.connect(self.db_path)) as con:
            links = con.execute("SELECT COUNT(*) FROM books_tags_link").fetchone()[0]
        self.assertEqual(links, 2)  # both books ride the survivor

    def test_unknown_kind_is_a_usage_error(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--rename-entity", "ratings", "4", "5", "--db", self.db_path])
        self.assertEqual(rc, 2)
        self.assertIn("unknown entity kind", err.getvalue())

    def test_no_match_rename_is_a_clean_exit_one(self):
        self._seed_tags()
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                ["--rename-entity", "tags", "Nope", "Whatever", "--db", self.db_path]
            )
        self.assertEqual(rc, 1)  # cquarry's ValueError: validation, not usage
        self.assertIn("Nope", err.getvalue())

    def _rename(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                rc = main(["--rename-entity", *args, "--db", self.db_path])
            except SystemExit as e:
                rc = e.code
        return rc, out.getvalue(), err.getvalue()

    def _book_tags(self, book):
        with contextlib.closing(sqlite3.connect(self.db_path)) as con:
            return {
                row[0]
                for row in con.execute(
                    "SELECT t.name FROM tags t JOIN books_tags_link l ON l.tag = t.id "
                    "WHERE l.book = ?",
                    (book,),
                )
            }

    def test_a_new_name_with_a_comma_makes_two_tags(self):
        self._seed_tags()
        rc, _out, err = self._rename("tags", "Fic.SciFi", "Modern Art, New")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self._book_tags(1), {"Modern Art", "New"})

    def test_entity_split_is_still_accepted(self):
        self._seed_tags()
        rc, _out, err = self._rename(
            "tags", "Fic.SciFi", "Modern Art, New", "--entity-split"
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(self._book_tags(1), {"Modern Art", "New"})

    def test_entity_literal_keeps_one_name(self):
        self._seed_tags()
        rc, _out, err = self._rename(
            "tags", "Fic.SciFi", "Modern Art, New", "--entity-literal"
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(self._book_tags(1), {"Modern Art, New"})

    def test_entity_literal_keeps_an_ampersand_in_an_author(self):
        for flags, names in (
            (["--entity-literal"], ["Simon & Schuster"]),
            ([], ["Simon", "Schuster"]),
        ):
            with (
                self.subTest(flags=flags),
                contextlib.closing(sqlite3.connect(self.db_path)) as con,
            ):
                old = con.execute("SELECT name FROM authors").fetchone()[0]
                rc, _out, err = self._rename("authors", old, "Simon & Schuster", *flags)
                self.assertEqual(rc, 0, err)
                self.assertEqual(
                    [r[0] for r in con.execute("SELECT name FROM authors ORDER BY id")],
                    names,
                )

    def test_a_blank_new_name_is_a_usage_error(self):
        self._seed_tags()
        for new in ("", "   ", " , ,"):
            with self.subTest(new=new):
                rc, out, err = self._rename("tags", "Fic.SciFi", new)
                self.assertEqual((rc, out), (2, ""))
                self.assertIn("non-empty new name", err)
        self.assertEqual(self._tags(), ["Fic.SciFi", "Fic.Science Fiction"])

    def test_split_and_literal_refuse_each_other(self):
        self._seed_tags()
        rc, _out, err = self._rename(
            "tags", "Fic.SciFi", "A, B", "--entity-literal", "--entity-split"
        )
        self.assertEqual(rc, 2)
        self.assertIn("not allowed with", err)
        self.assertEqual(self._tags(), ["Fic.SciFi", "Fic.Science Fiction"])

    def test_entity_literal_needs_a_rename(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--entity-literal", "--db", self.db_path])
        self.assertEqual(rc, 2)
        self.assertIn("--entity-literal modify", err.getvalue())

    def test_sort_setters_store_verbatim(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                ["--set-author-sort", "1", "Leckie, Annmmm", "--db", self.db_path]
            )
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db_path)
        sort = con.execute("SELECT author_sort FROM books WHERE id = 1").fetchone()[0]
        con.close()
        self.assertEqual(sort, "Leckie, Annmmm")

        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--set-title-sort", "1", "Fifth Head", "--db", self.db_path])
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db_path)
        sort = con.execute("SELECT sort FROM books WHERE id = 1").fetchone()[0]
        con.close()
        self.assertEqual(sort, "Fifth Head")

    def test_rename_entity_refused_in_set_mode_combination(self):
        # A source without a --batch-* verb is refused earlier in the
        # guard chain ("a target source needs..."); this combination
        # reaches the single-verb-vs-set-mode check itself.
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--rename-entity",
                    "tags",
                    "A",
                    "B",
                    "--batch-add-tag",
                    "X",
                    "--ids",
                    "1",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 2)
        self.assertIn("cannot be combined", err.getvalue())


class TestSetAuthorsPipedRowParity(_TempDBCase):
    """Issue #12, the cquarry 1.26.3 adoption: run.py's import path feeds
    verbatim creator strings to wdb.set_authors, so a comma-bearing byline
    over a piped artifact row died on UNIQUE(authors.name) before 1.26.3
    resolved incoming names through both spellings (the live 2026-10-11
    failure: a 143-book batch aborted at book 10083, rolled back cleanly).
    This pins the resolution at this repo's seam so a library regression
    cannot come back through the floor. Model: cquarry tests/test_write.py
    TestAuthorCreationParity.test_comma_name_reuses_existing_piped_row."""

    def _seed_piped_artifact(self):
        con = sqlite3.connect(self.db_path)
        # The pipe-import artifact: the create path's stored spelling of
        # the display form "A, Author", already in the table.
        con.execute(
            "UPDATE authors SET name = 'A| Author', sort = 'A, Author' WHERE id = 1"
        )
        con.commit()
        con.close()

    def test_comma_display_name_reuses_the_piped_row(self):
        self._seed_piped_artifact()
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--set-authors", "1", "A, Author", "--db", self.db_path])
        self.assertEqual(rc, 0, out.getvalue() + err.getvalue())
        con = sqlite3.connect(self.db_path)
        try:
            # The existing row is linked: stored spelling never rewritten,
            # its sort kept, no second author row created.
            self.assertEqual(
                con.execute("SELECT id, name, sort FROM authors").fetchall(),
                [(1, "A| Author", "A, Author")],
            )
            self.assertEqual(
                con.execute(
                    "SELECT book, author FROM books_authors_link ORDER BY book"
                ).fetchall(),
                [(1, 1), (2, 1)],
            )
            self.assertEqual(
                con.execute("SELECT author_sort FROM books WHERE id = 1").fetchone()[0],
                "A, Author",
            )
            self.assertEqual(
                [r[0] for r in con.execute("SELECT book FROM metadata_dirtied")],
                [1],
            )
        finally:
            con.close()


class TestRenameEntityDisplayFormParity(_TempDBCase):
    """The cquarry 1.27.0 adoption (the author display-form parity wave,
    the three issue-#5 follow-ups): --rename-entity is the one frontend
    consumer of the wave's verbs, and its author lookup now resolves the
    display comma form of a piped-stored row (1.26 and earlier answered
    no-match). Raw-first resolution is untouched, so addressing a row by
    its stored piped spelling keeps working; that is deliberate, the
    other name-taking verbs rely on it."""

    def _seed_piped_artifact(self):
        con = sqlite3.connect(self.db_path)
        con.execute(
            "UPDATE authors SET name = 'A| Author', sort = 'A, Author' WHERE id = 1"
        )
        con.commit()
        con.close()

    def test_display_comma_name_renames_the_piped_row(self):
        self._seed_piped_artifact()
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--rename-entity",
                    "authors",
                    "A, Author",
                    "B, Author",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0, out.getvalue() + err.getvalue())
        con = sqlite3.connect(self.db_path)
        try:
            # One row, renamed, with a sort key made from the new name
            # (cquarry 3.19.1); both books still ride it.
            self.assertEqual(
                con.execute("SELECT id, name, sort FROM authors").fetchall(),
                [(1, "B, Author", "B, Author")],
            )
            self.assertEqual(
                con.execute(
                    "SELECT book, author FROM books_authors_link ORDER BY book"
                ).fetchall(),
                [(1, 1), (2, 1)],
            )
        finally:
            con.close()

    def test_stored_piped_spelling_still_addresses_the_row(self):
        self._seed_piped_artifact()
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--rename-entity",
                    "authors",
                    "A| Author",
                    "B, Author",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0, out.getvalue() + err.getvalue())
        con = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(
                [r[0] for r in con.execute("SELECT name FROM authors")],
                ["B, Author"],
            )
            self.assertEqual(
                con.execute("SELECT COUNT(*) FROM books_authors_link").fetchone()[0],
                2,
            )
        finally:
            con.close()


class TestSetPublisherCaseChangeParity(_TempDBCase):
    """The cquarry 1.28.0 adoption (the entity case-change wave, cquarry
    issue #6): a name matching an existing entity row only by CASE is a
    real write now -- the shared row re-cases to the requested spelling
    (upstream change_case), every linked book is touched + queued for OPF
    resync, and the setter returns True. On 1.27 and earlier the same
    write resolved NOCASE and reported already-so, changing nothing, which
    is what left the canonical-form linter's findings unfixable through
    the verb (all three live occurrences came through these write verbs).
    --rename-entity stays the tool for PRE-EXISTING case-duplicate rows;
    cquarry no longer creates them and deliberately does not heal them."""

    def _set_publisher(self, book, value):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--set-publisher", str(book), value, "--db", self.db_path])
        return rc, out.getvalue()

    def test_case_variant_write_recases_the_shared_row(self):
        rc, out = self._set_publisher(1, "Orbit")
        self.assertEqual(rc, 0, out)
        rc, out = self._set_publisher(1, "ORBIT")
        self.assertEqual(rc, 0, out)
        con = sqlite3.connect(self.db_path)
        try:
            # The shared row re-cased IN PLACE: exactly one row, the
            # requested spelling. On 1.27 this kept the old spelling and
            # read as already-so.
            self.assertEqual(
                con.execute("SELECT name FROM publishers").fetchall(),
                [("ORBIT",)],
            )
        finally:
            con.close()

    def test_recase_propagates_to_every_book_sharing_the_row(self):
        self._set_publisher(1, "Daw Books")
        self._set_publisher(2, "Daw Books")
        rc, _ = self._set_publisher(2, "DAW Books")
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db_path)
        try:
            # Both books share the one row; the re-case is theirs too (the
            # spelling propagating is why a re-case dirties more books
            # than the calling one).
            self.assertEqual(
                [
                    r[0]
                    for r in con.execute(
                        "SELECT p.name FROM books_publishers_link l "
                        "JOIN publishers p ON p.id=l.publisher "
                        "WHERE l.book IN (1, 2) ORDER BY l.book"
                    )
                ],
                ["DAW Books", "DAW Books"],
            )
            self.assertEqual(
                con.execute("SELECT COUNT(*) FROM publishers").fetchone()[0], 1
            )
        finally:
            con.close()


class TestSetColumnNbspParity(_TempDBCase):
    """Issue #35, the cquarry 1.28.1 adoption: Calibre 9.17 shipped
    normalize_whitespace after users hit the corruption class where
    Python's str.split() destroys the three non-breaking spaces (U+00A0,
    U+2007, U+202F), and 1.28.1's text-family custom-column writers
    normalize through it. Our --set-column values ride set_custom_column
    verbatim, so below this floor an NBSP-bearing value stored corrupted
    bytes that disagreed with what the 9.17 GUI writes. This pins the
    round-trip at the seam -- the non-breaking spaces intact, interior
    breaking runs still collapsed to one space, ends still stripped -- so
    a library regression cannot come back through the floor."""

    def setUp(self):
        super().setUp()
        con = sqlite3.connect(self.db_path)
        # One single-valued text column: its registry row plus the
        # value/link tables, appended here per the _fixtures.py rule.
        con.execute(
            "INSERT INTO custom_columns (id, label, name, datatype, "
            "is_multiple, editable, display, normalized) "
            "VALUES (1, 'notes', 'Notes', 'text', 0, 1, '{}', 1)"
        )
        con.execute("CREATE TABLE custom_column_1 (id INTEGER PRIMARY KEY, value TEXT)")
        con.execute(
            "CREATE TABLE books_custom_column_1_link (id INTEGER PRIMARY KEY, "
            "book INT, value INT, UNIQUE (book, value))"
        )
        con.commit()
        con.close()

    def test_nbsp_bearing_value_stores_with_the_spaces_intact(self):
        value = "  Poems\u00a0of\u2007W.\u202fB.  Yeats\u00a0  "
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--set-column", "1", "notes", value, "--db", self.db_path])
        self.assertEqual(rc, 0, out.getvalue() + err.getvalue())
        con = sqlite3.connect(self.db_path)
        try:
            stored = con.execute(
                "SELECT c.value FROM books_custom_column_1_link l "
                "JOIN custom_column_1 c ON c.id = l.value WHERE l.book = 1"
            ).fetchone()[0]
        finally:
            con.close()
        # The three non-breaking spaces survive; the breaking runs
        # (leading double space, interior double space, trailing
        # NBSP+space) still collapse/strip.
        self.assertEqual(stored, "Poems\u00a0of\u2007W.\u202fB. Yeats")


class TestAddFormatExtensionRefusal(_TempDBCase):
    """Issue #42, the cquarry 1.28.2 adoption: the format-row setters
    refuse an extension-carrying `name` before any SQL (cquarry issue #9:
    a verbatim `.epub` name stored into data.name made every
    `<name>.<fmt>` consumer build a double-extended path -- the live 11305
    case where reconcile reported "1 unreadable/missing" off a
    `<stem>.epub.epub` row while ebook-meta on the real path succeeded).
    This frontend's free-text doors (`--add-format` here, the TUI Add
    Format prompt) fail loudly on the new floor: run_write catches the
    ValueError, prints the ERROR line naming the stem to pass, exits 1,
    and writes nothing. Pins both seams so a library regression cannot
    come back through the floor."""

    def test_api_refuses_extension_and_allows_a_dotted_stem(self):
        from cquarry.write import WritableCalibreDB

        with WritableCalibreDB(self.db_path) as wdb:
            with self.assertRaises(ValueError) as ctx:
                wdb.add_format(1, "EPUB", "Old Title.epub", 123)
            # The message names the stem to pass.
            self.assertIn("Old Title", str(ctx.exception))
            # A legitimate dotted stem passes and stores verbatim.
            with wdb.batch():
                wdb.add_format(1, "EPUB", "Anon.2023", 123)
        con = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(
                con.execute(
                    "SELECT book, format, name, uncompressed_size FROM data"
                ).fetchall(),
                [(1, "EPUB", "Anon.2023", 123)],
            )
        finally:
            con.close()

    def test_verb_fails_loudly_and_writes_nothing(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--add-format",
                    "1",
                    "EPUB",
                    "Old Title.epub",
                    "555",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 1)
        self.assertIn("ERROR:", err.getvalue())
        self.assertIn("filename stem", err.getvalue())
        self.assertNotIn("Old Title.epub", out.getvalue())
        con = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM data").fetchone()[0], 0)
        finally:
            con.close()


class TestImportAuthorSortFlipParity(_TempDBCase):
    """Issue #52, the cquarry 1.29.1 adoption: the phase-2 verb import is
    the add_book path that surfaced upstream's flawed flip assembly (the
    live 2026-11-08 30-book batch) -- the 1.26 port comma-joined EVERY
    flipped token, so a new three-token author row stored `Kemp, Paul,
    S.` where Calibre writes `Kemp, Paul S.` (two-token names never
    diverged, which is why the suite and the live library missed it).
    1.29.1 transcribes upstream's assembly verbatim: the comma rides the
    surname token alone, the given names space-join behind it, suffixes
    stay trailing. This pins both shapes at the seam the verb rides --
    the row's `authors.sort` AND the book's recomputed `author_sort`
    together, the call shape run.py's import batch makes. Model:
    cquarry tests/test_write.py
    TestAddBook.test_add_book_three_token_author_has_no_mid_comma."""

    def test_three_token_author_gets_the_upstream_sort(self):
        from cquarry.write import WritableCalibreDB

        with WritableCalibreDB(self.db_path) as wdb:
            book_id = wdb.add_book("The White Company", ["Paul S. Kemp"])
        con = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(
                con.execute(
                    "SELECT name, sort FROM authors WHERE name = 'Paul S. Kemp'"
                ).fetchall(),
                [("Paul S. Kemp", "Kemp, Paul S.")],
            )
            self.assertEqual(
                con.execute(
                    "SELECT author_sort FROM books WHERE id = ?", (book_id,)
                ).fetchone()[0],
                "Kemp, Paul S.",
            )
        finally:
            con.close()

    def test_suffix_stays_trailing_not_comma_joined(self):
        from cquarry.write import WritableCalibreDB

        with WritableCalibreDB(self.db_path) as wdb:
            wdb.add_book("The Silver Stair", ["Carlton Egremont III"])
        con = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(
                con.execute(
                    "SELECT sort FROM authors WHERE name = 'Carlton Egremont III'"
                ).fetchone()[0],
                "Egremont, Carlton III",
            )
        finally:
            con.close()


class TestSetSeriesPublisherEmptyNameClears(_TempDBCase):
    """Issue #66, the cquarry 1.29.2 adoption (the audit-fix wave,
    cquarry issue #15): an empty or whitespace-only name CLEARS the
    entity link (the series row prunes, `series_index` resets to 1.0)
    instead of INSERTing a ghost entity row with an empty name. These
    write verbs pass the name straight through to
    WritableCalibreDB.set_series/set_publisher, so the floor bump is
    the whole adoption; the flag help already documented `"" clears`
    and pre-1.29.2 the engine ghost-rowed it instead. Real names are
    unchanged, and the whitespace mirror is the same single_text
    collapse the custom-column writers have had since 1.26.2/1.28.1.
    Model: TestSetPublisherCaseChangeParity above."""

    def _set(self, flag, book, value, *extra):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main([flag, str(book), value, *extra, "--db", self.db_path])
        return rc, out.getvalue(), err.getvalue()

    def test_empty_series_name_clears_and_resets_the_index(self):
        rc, out, err = self._set("--set-series", 1, "Expanse", "--series-index", "3")
        self.assertEqual(rc, 0, out + err)
        rc, out, err = self._set("--set-series", 1, "")
        self.assertEqual(rc, 0, out + err)
        con = sqlite3.connect(self.db_path)
        try:
            # The link is gone, the index reset, and NO ghost row with an
            # empty name survives in the series table.
            self.assertEqual(
                con.execute(
                    "SELECT COUNT(*) FROM books_series_link WHERE book = 1"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                con.execute("SELECT series_index FROM books WHERE id = 1").fetchone()[
                    0
                ],
                1.0,
            )
            self.assertEqual(
                con.execute("SELECT COUNT(*) FROM series").fetchone()[0],
                0,
            )
        finally:
            con.close()

    def test_whitespace_series_name_clears_too(self):
        rc, out, err = self._set("--set-series", 1, "Expanse")
        self.assertEqual(rc, 0, out + err)
        rc, out, err = self._set("--set-series", 1, "   ")
        self.assertEqual(rc, 0, out + err)
        con = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(
                con.execute(
                    "SELECT COUNT(*) FROM books_series_link WHERE book = 1"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                con.execute("SELECT COUNT(*) FROM series").fetchone()[0],
                0,
            )
        finally:
            con.close()

    def test_empty_publisher_name_clears_and_prunes(self):
        rc, out, err = self._set("--set-publisher", 1, "Orbit")
        self.assertEqual(rc, 0, out + err)
        rc, out, err = self._set("--set-publisher", 1, "")
        self.assertEqual(rc, 0, out + err)
        con = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(
                con.execute(
                    "SELECT COUNT(*) FROM books_publishers_link WHERE book = 1"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                con.execute("SELECT COUNT(*) FROM publishers").fetchone()[0],
                0,
            )
        finally:
            con.close()

    def test_real_names_still_write(self):
        rc, out, err = self._set("--set-publisher", 1, "Orbit")
        self.assertEqual(rc, 0, out + err)
        rc, out, err = self._set("--set-series", 2, "Expanse")
        self.assertEqual(rc, 0, out + err)
        con = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(
                con.execute("SELECT name FROM publishers").fetchall(),
                [("Orbit",)],
            )
            self.assertEqual(
                con.execute("SELECT name FROM series").fetchall(),
                [("Expanse",)],
            )
        finally:
            con.close()


class TestRefreshFormatSizeAction(_TempDBCase):
    """Issue #102 (part 3): plan_refresh_format_size and its writeops
    action called WritableCalibreDB.format_metadata, a method the write
    class does not carry, so the stored-size repair died on
    AttributeError at apply time and cquarry-plugins' check_fix_book_size
    was blocked. The rewrite rides set_format, the sanctioned row half
    of a repaired-file swap: the plugin stats the real file through its
    read gate and passes name and size, and the identical-row path keeps
    queueing the FTS/pages follow-ups (cquarry >= 1.29.8). Pins the
    action's applied / already-so statuses and the gate path end to end
    (the AttributeError regression)."""

    def _seed_format(self, size):
        con = sqlite3.connect(self.db_path)
        try:
            con.execute(
                "INSERT INTO data (book, format, name, uncompressed_size) "
                "VALUES (1, 'EPUB', 'Old Title', ?)",
                (size,),
            )
            con.commit()
        finally:
            con.close()

    def _stored_size(self):
        con = sqlite3.connect(self.db_path)
        try:
            return con.execute(
                "SELECT uncompressed_size FROM data WHERE book = 1 AND format = 'EPUB'"
            ).fetchone()[0]
        finally:
            con.close()

    def test_stale_row_refreshes_to_the_given_size(self):
        self._seed_format(111)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = run_write(
                self.db_path,
                writeops.action_refresh_format_size(1, "EPUB", "Old Title", 4096),
            )
        self.assertEqual(rc, 0, out.getvalue() + err.getvalue())
        self.assertIn("Refreshed", out.getvalue())
        self.assertEqual(self._stored_size(), 4096)

    def test_identical_row_reports_already_so(self):
        self._seed_format(4096)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = run_write(
                self.db_path,
                writeops.action_refresh_format_size(1, "EPUB", "Old Title", 4096),
            )
        self.assertEqual(rc, 0, out.getvalue() + err.getvalue())
        self.assertIn("Already current:", out.getvalue())

    def test_gate_plan_applies_end_to_end(self):
        # The exact seam the issue reported: the gate's (label, action)
        # pair through run_write_batch, the path cquarry-plugins'
        # stored-size repair rides.
        self._seed_format(111)
        gate = gates.WriteGate()
        label, action = gate.plan_refresh_format_size(1, "EPUB", "Old Title", 4096)
        self.assertIn("refresh stored size", label)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = writeops.run_write_batch(self.db_path, [(label, action)])
        self.assertEqual(rc, 0, out.getvalue() + err.getvalue())
        self.assertEqual(self._stored_size(), 4096)
        self.assertIn("applied: refresh stored size", out.getvalue())


class TestFormatFileVerbs(_TempDBCase):
    """``--add-format-file``/``--replace-format`` and ``--remove-format``'s
    disposition modifiers (issue #186 slice B): the engine installs or
    removes the REAL file; the default row-drop shape is byte-identical
    to its pre-slice behavior."""

    def setUp(self):
        # The harness's mkstemp db sits in the SHARED /tmp, where the
        # fixture's relative book path "p1" would be one global directory
        # every format-file test and every prior run pollutes (the engine
        # rightly refuses an untracked file at the destination); this
        # class roots its library in a private temp dir instead.
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )
        self.temp_dir = tempfile.mkdtemp(prefix="cquarry_fmt_")
        self.db_path = os.path.join(self.temp_dir, "metadata.db")
        con = sqlite3.connect(self.db_path)
        con.executescript(_SCHEMA)
        con.execute(
            "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
            "has_cover,last_modified,series_index,path,uuid) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                1,
                "Old Title",
                "Old Title",
                "Author A",
                "2020-01-01",
                "2020-01-01",
                1,
                "2020-01-01 00:00:00",
                1.0,
                "p1",
                "u1",
            ),
        )
        con.execute(
            "INSERT INTO authors (id, name, sort) VALUES (1, 'Author A', 'A, Author')"
        )
        con.execute("INSERT INTO books_authors_link (book, author) VALUES (1, 1)")
        con.commit()
        con.close()
        os.makedirs(os.path.join(self.temp_dir, "p1"))
        self.source = os.path.join(self.temp_dir, "src.epub")
        with open(self.source, "wb") as f:
            f.write(b"EPUB-PAYLOAD")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _run(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["--db", self.db_path, *argv])
        return code, out.getvalue(), err.getvalue()

    def _formats(self):
        con = sqlite3.connect(self.db_path)
        try:
            return con.execute("SELECT format, name FROM data WHERE book=1").fetchall()
        finally:
            con.close()

    def _book_dir(self):
        return os.path.join(self.temp_dir, "p1")

    def _install(self, *extra):
        return self._run("--add-format-file", "1", "EPUB", self.source, *extra)

    def test_add_format_file_installs_the_real_file(self):
        code, _out, _err = self._install()
        self.assertEqual(code, 0)
        self.assertEqual(len(self._formats()), 1)
        landed = [
            name
            for name in os.listdir(self._book_dir())
            if name.lower().endswith(".epub")
        ]
        self.assertEqual(len(landed), 1, landed)
        with open(os.path.join(self._book_dir(), landed[0]), "rb") as f:
            self.assertEqual(f.read(), b"EPUB-PAYLOAD")
        # Sources are copy-only.
        with open(self.source, "rb") as f:
            self.assertEqual(f.read(), b"EPUB-PAYLOAD")

    def test_existing_format_refused_without_replace(self):
        code, _out, _err = self._install()
        self.assertEqual(code, 0)
        code, _out, err = self._install()
        self.assertEqual(code, 1)
        self.assertIn("already has a EPUB format", err)

    def test_replace_format_swaps_the_bytes_in_place(self):
        code, _out, _err = self._install()
        self.assertEqual(code, 0)
        with open(self.source, "wb") as f:
            f.write(b"REPLACED-PAYLOAD")
        code, _out, _err = self._install("--replace-format")
        self.assertEqual(code, 0)
        formats = self._formats()
        self.assertEqual(len(formats), 1)
        landed = [
            name
            for name in os.listdir(self._book_dir())
            if name.lower().endswith(".epub")
        ]
        self.assertEqual(len(landed), 1)
        with open(os.path.join(self._book_dir(), landed[0]), "rb") as f:
            self.assertEqual(f.read(), b"REPLACED-PAYLOAD")

    def test_remove_format_trash_moves_the_file(self):
        code, _out, _err = self._install()
        self.assertEqual(code, 0)
        code, out, _err = self._run("--remove-format", "1", "EPUB", "--format-trash")
        self.assertEqual(code, 0)
        self.assertIn("file moved to .caltrash", out)
        self.assertEqual(self._formats(), [])
        library = os.path.dirname(self.db_path)
        # The trashed entry is named by FORMAT (.caltrash/f/<id>/epub), not
        # by the original filename.
        trashed = [
            os.path.join(root, name)
            for root, _dirs, files in os.walk(os.path.join(library, ".caltrash"))
            for name in files
        ]
        self.assertEqual(len(trashed), 1, trashed)
        with open(trashed[0], "rb") as f:
            self.assertEqual(f.read(), b"EPUB-PAYLOAD")

    def test_remove_format_permanent_deletes_the_file(self):
        code, _out, _err = self._install()
        self.assertEqual(code, 0)
        code, out, _err = self._run(
            "--remove-format", "1", "EPUB", "--format-permanent"
        )
        self.assertEqual(code, 0)
        self.assertIn("file permanently deleted", out)
        self.assertEqual(self._formats(), [])
        landed = [
            name
            for name in os.listdir(self._book_dir())
            if name.lower().endswith(".epub")
        ]
        self.assertEqual(landed, [])

    def test_remove_format_default_leaves_the_file(self):
        code, _out, _err = self._install()
        self.assertEqual(code, 0)
        code, out, _err = self._run("--remove-format", "1", "EPUB")
        self.assertEqual(code, 0)
        self.assertNotIn(".caltrash", out)
        self.assertEqual(self._formats(), [])
        landed = [
            name
            for name in os.listdir(self._book_dir())
            if name.lower().endswith(".epub")
        ]
        self.assertEqual(len(landed), 1)

    def test_modifier_owner_doors(self):
        code, _out, err = self._run("--replace-format")
        self.assertEqual(code, 2)
        self.assertIn("modifier of --add-format-file", err)
        code, _out, err = self._run("--format-trash")
        self.assertEqual(code, 2)
        self.assertIn("modifiers of --remove-format", err)
        code, _out, err = self._run("--format-permanent")
        self.assertEqual(code, 2)
        self.assertIn("modifiers of --remove-format", err)
        code, _out, err = self._run(
            "--remove-format", "1", "EPUB", "--format-trash", "--format-permanent"
        )
        self.assertEqual(code, 2)
        self.assertIn("refuse each other", err)


class TestMetadataSetterVerbs(_TempDBCase):
    """The slice-C single-book setters (issue #186): --set-tags (full
    replace), --set-timestamp, --set-series-index, and
    --set-custom-series-index with its NON-NEGOTIABLES door."""

    def _run(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["--db", self.db_path, *argv])
        return code, out.getvalue(), err.getvalue()

    def _book_tags(self, book_id):
        con = sqlite3.connect(self.db_path)
        try:
            return [
                r[0]
                for r in con.execute(
                    "SELECT t.name FROM books_tags_link l JOIN tags t "
                    "ON t.id = l.tag WHERE l.book = ? ORDER BY t.name",
                    (book_id,),
                ).fetchall()
            ]
        finally:
            con.close()

    def _seed(self, sql):
        con = sqlite3.connect(self.db_path)
        try:
            con.execute(sql)
            con.commit()
        finally:
            con.close()

    def test_set_tags_full_replace(self):
        self._seed("INSERT INTO tags (id, name) VALUES (1, 'stale')")
        self._seed("INSERT INTO books_tags_link (book, tag) VALUES (1, 1)")
        code, _out, _err = self._run("--set-tags", "1", "fresh, second")
        self.assertEqual(code, 0)
        self.assertEqual(self._book_tags(1), ["fresh", "second"])

    def test_set_timestamp(self):
        code, _out, _err = self._run("--set-timestamp", "1", "2022-07-08")
        self.assertEqual(code, 0)
        con = sqlite3.connect(self.db_path)
        try:
            stamp = con.execute("SELECT timestamp FROM books WHERE id = 1").fetchone()[
                0
            ]
        finally:
            con.close()
        self.assertTrue(str(stamp).startswith("2022-07-08"))

    def test_set_series_index_needs_a_series(self):
        code, _out, err = self._run("--set-series-index", "1", "2.5")
        self.assertEqual(code, 1)
        self.assertIn("ERROR", err)

    def test_set_series_index_applies(self):
        code, _out, _err = self._run("--set-series", "1", "A Series")
        self.assertEqual(code, 0)
        code, _out, _err = self._run("--set-series-index", "1", "4.5")
        self.assertEqual(code, 0)
        con = sqlite3.connect(self.db_path)
        try:
            index = con.execute(
                "SELECT series_index FROM books WHERE id = 1"
            ).fetchone()[0]
        finally:
            con.close()
        self.assertEqual(index, 4.5)

    def test_series_index_doors_refuse_non_finite(self):
        # #275: the engine refuses a non-finite index after write
        # preflight; every CLI door refuses it as usage before anything
        # opens, and no plan JSON carries bare NaN/Infinity. (A bare
        # `-inf` is argparse-refused as an option before any door; the
        # equals form reaches the type door.)
        for raw in ("nan", "inf"):
            code, _out, err = self._run("--set-series-index", "1", raw)
            self.assertEqual(code, 2, raw)
            self.assertIn("finite", err)
            code, _out, err = self._run(
                "--set-custom-series-index", "1", "audience", raw
            )
            self.assertEqual(code, 2, raw)
            self.assertIn("finite", err)
        # The argparse-level type door: --series-index never parses.
        for raw in ("--series-index=nan", "--series-index=-inf"):
            with self.assertRaises(SystemExit) as ctx:
                self._run("--set-series", "1", "S", raw)
            self.assertEqual(ctx.exception.code, 2, raw)

    def test_set_custom_series_index_forbidden_label(self):
        code, _out, err = self._run(
            "--set-custom-series-index", "1", "reading_status", "2"
        )
        self.assertEqual(code, 2)
        self.assertIn("banned", err)

    def test_set_custom_series_index_refuses_non_series_column(self):
        # A text column: the engine refuses it as not-a-series (exit 1).
        self._seed(
            "INSERT INTO custom_columns (id, label, name, datatype,"
            " is_multiple, editable, display, normalized) VALUES"
            " (5, 'label5', 'Col Five', 'text', 0, 1, '{}', 1)"
        )
        self._seed("CREATE TABLE custom_column_5 (id INTEGER PRIMARY KEY, value TEXT)")
        self._seed(
            "CREATE TABLE books_custom_column_5_link (id INTEGER PRIMARY KEY,"
            " book INT, value INT, UNIQUE (book, value))"
        )
        code, _out, err = self._run("--set-custom-series-index", "1", "label5", "2")
        self.assertEqual(code, 1)
        self.assertIn("not a series column", err)


class TestEntityScopingVerbs(_TempDBCase):
    """Slice E (issue #186): scoped renames/removals, #label kinds, the
    split switches' doors, multi-entity removal, and the two leftover
    setters (--set-author-sort-name, --set-link-map)."""

    def setUp(self):
        super().setUp()
        self._seed_tag("old-name", book=1)
        self._seed_tag("old-name", book=2)

    def _seed_tag(self, name, *, book):
        con = sqlite3.connect(self.db_path)
        try:
            row = con.execute("SELECT id FROM tags WHERE name = ?", (name,)).fetchone()
            if row:
                tag_id = row[0]
            else:
                cur = con.execute("INSERT INTO tags (name) VALUES (?)", (name,))
                tag_id = cur.lastrowid
            con.execute(
                "INSERT INTO books_tags_link (book, tag) VALUES (?, ?)",
                (book, tag_id),
            )
            con.commit()
        finally:
            con.close()

    def _tag_books(self, name):
        con = sqlite3.connect(self.db_path)
        try:
            return [
                r[0]
                for r in con.execute(
                    "SELECT l.book FROM books_tags_link l JOIN tags t "
                    "ON t.id = l.tag WHERE t.name = ? ORDER BY l.book",
                    (name,),
                ).fetchall()
            ]
        finally:
            con.close()

    def _run(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["--db", self.db_path, *argv])
        return code, out.getvalue(), err.getvalue()

    def test_scoped_rename_moves_only_the_scope(self):
        code, out, _err = self._run(
            "--rename-entity", "tags", "old-name", "renamed", "--entity-ids", "1"
        )
        self.assertEqual(code, 0)
        self.assertIn("1 book(s) affected", out)
        self.assertEqual(self._tag_books("renamed"), [1])
        self.assertEqual(self._tag_books("old-name"), [2])

    def test_search_scope_resolves_read_only(self):
        code, out, _err = self._run(
            "--rename-entity",
            "tags",
            "old-name",
            "renamed",
            "--entity-search",
            "tags:old-name",
        )
        self.assertEqual(code, 0)
        self.assertIn("2 book(s) affected", out)
        self.assertEqual(self._tag_books("renamed"), [1, 2])

    def test_blank_scope_is_refused_before_the_writer(self):
        for verb in (
            ("--rename-entity", "tags", "old-name", "renamed"),
            ("--remove-entity", "tags", "old-name"),
        ):
            for scope in ("--entity-ids", "--entity-search"):
                for value in ("", "  "):
                    with (
                        self.subTest(verb=verb[0], scope=scope, value=value),
                        mock.patch("cquarry_cli.writeops.run_write") as writer,
                    ):
                        code, _, err = self._run(*verb, scope, value)
                        self.assertEqual(code, 2, err)
                        self.assertIn(scope, err)
                        writer.assert_not_called()
        self.assertEqual(self._tag_books("old-name"), [1, 2])

    def test_unknown_scope_id_aborts(self):
        code, _out, err = self._run(
            "--rename-entity", "tags", "a", "b", "--entity-ids", "99"
        )
        self.assertEqual(code, 2)
        self.assertIn("unknown book id(s): 99", err)

    def test_entity_modifier_doors(self):
        code, _out, err = self._run("--entity-ids", "1")
        self.assertEqual(code, 2)
        self.assertIn("modify --rename-entity/--remove-entity", err)
        code, _out, err = self._run(
            "--rename-entity",
            "tags",
            "a",
            "b",
            "--entity-ids",
            "1",
            "--entity-search",
            "tags:x",
        )
        self.assertEqual(code, 2)
        self.assertIn("refuse each other", err)

    def test_label_kind_renames_a_custom_column(self):
        # Seeded directly: the CLI's add-custom-column needs an --apply
        # backup and this harness's db lives in the shared /tmp, where no
        # backup may sit. The column schema mirrors a real library's.
        con = sqlite3.connect(self.db_path)
        try:
            con.executescript(
                """
                INSERT INTO custom_columns (id, label, name, datatype,
                    is_multiple, editable, display, normalized) VALUES
                    (9, 'shelfx', 'Shelf X', 'text', 0, 1, '{}', 1);
                CREATE TABLE custom_column_9 (id INTEGER PRIMARY KEY, value TEXT UNIQUE);
                CREATE TABLE books_custom_column_9_link (id INTEGER PRIMARY KEY,
                    book INT, value INT, UNIQUE (book, value));
                INSERT INTO custom_column_9 (id, value) VALUES (1, 'Old Item');
                INSERT INTO books_custom_column_9_link (book, value) VALUES (1, 1);
                """
            )
            con.commit()
        finally:
            con.close()
        code, out, _err = self._run(
            "--rename-entity", "#shelfx", "Old Item", "New Item"
        )
        self.assertEqual(code, 0, out + _err)
        con = sqlite3.connect(self.db_path)
        try:
            value = con.execute(
                "SELECT value FROM custom_column_9 WHERE id = 1"
            ).fetchone()
        finally:
            con.close()
        self.assertEqual(value, ("New Item",))

    def test_forbidden_label_kind_refused(self):
        code, _out, err = self._run("--rename-entity", "#date_read", "a", "b")
        self.assertEqual(code, 2)
        self.assertIn("banned", err)

    def test_multi_removal_in_one_pass(self):
        self._seed_tag("gone-a", book=1)
        self._seed_tag("gone-b", book=2)
        code, out, _err = self._run(
            "--remove-entity", "tags", "gone-a", "--remove-entity", "tags", "gone-b"
        )
        self.assertEqual(code, 0)
        self.assertIn("Committed as one transaction: 2 applied", out)
        self.assertEqual(self._tag_books("gone-a"), [])
        self.assertEqual(self._tag_books("gone-b"), [])

    def test_scoped_removal_keeps_other_books_linked(self):
        code, out, _err = self._run(
            "--remove-entity", "tags", "old-name", "--entity-ids", "1"
        )
        self.assertEqual(code, 0)
        self.assertEqual(self._tag_books("old-name"), [2])

    def test_set_author_sort_name(self):
        code, out, _err = self._run(
            "--set-author-sort-name", "Author A", "Sorted, Author"
        )
        self.assertEqual(code, 0)
        con = sqlite3.connect(self.db_path)
        try:
            sort = con.execute(
                "SELECT sort FROM authors WHERE name = 'Author A'"
            ).fetchone()[0]
        finally:
            con.close()
        self.assertEqual(sort, "Sorted, Author")

    def test_set_link_map_and_doors(self):
        code, out, _err = self._run(
            "--set-link-map", "authors", "Author A=https://example.com/a"
        )
        self.assertEqual(code, 0)
        con = sqlite3.connect(self.db_path)
        try:
            link = con.execute(
                "SELECT link FROM authors WHERE name = 'Author A'"
            ).fetchone()[0]
        finally:
            con.close()
        self.assertEqual(link, "https://example.com/a")
        code, _out, err = self._run("--set-link-map", "authors", "Broken")
        self.assertEqual(code, 2)
        self.assertIn("VALUE=LINK", err)


if __name__ == "__main__":
    unittest.main()
