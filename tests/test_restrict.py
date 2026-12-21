"""Tests for the --restrict scoping modifier (Phase 19 A.2).

The RestrictedView scopes the read surface's universe to the ids matching
a search expression; every mode must compose with it. These tests pin the
per-mode semantics: stats/analytics/audit/export/catalog/search compute
over the restricted set only, wing resolution intersects, the SQL-level
aggregations (entities, format stats) are recounted, and the impossible
combinations (write verbs, --book/--id) refuse with exit 2 while a bad
expression exits 1.
"""

import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from cquarry.db import CalibreDB

from cquarry_cli.cli import main
from cquarry_cli.restrict import RestrictedView

from _fixtures import SCHEMA as _SCHEMA

_BOOKS = [
    # (id, title, author, author_sort, tags, rating(0-10 or None), ts)
    (1, "Dune", "Frank Herbert", "Herbert, Frank", ["Fic.SciFi"], 8, "2024-01-01"),
    (
        2,
        "Neuromancer",
        "William Gibson",
        "Gibson, William",
        ["Fic.SciFi", "Fic.Cyberpunk"],
        None,
        "2024-02-01",
    ),
    (3, "Emma", "Jane Austen", "Austen, Jane", ["Fic.Classic"], 6, "2024-03-01"),
]


_TAG_IDS = {
    "Fic.SciFi": 1,
    "Fic.Cyberpunk": 2,
    "Fic.Classic": 3,
}


def _build(db_path):
    con = sqlite3.connect(db_path)
    con.executescript(_SCHEMA)
    for name, tid in _TAG_IDS.items():
        con.execute("INSERT INTO tags (id,name) VALUES (?,?)", (tid, name))
    for bid, title, author, author_sort, tags, rating, ts in _BOOKS:
        con.execute(
            "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
            "has_cover,last_modified,series_index,path,uuid) VALUES "
            f"({bid},'{title}','{title}','{author_sort}','{ts}','2024-01-01',0,"
            f"'2024-01-02 00:00:00',1.0,'a/b','uuid-{bid}')"
        )
        con.execute(
            "INSERT INTO authors (id,name,sort,link) VALUES "
            f"({bid},'{author}','{author_sort}','https://example.com/{bid}')"
        )
        con.execute(
            f"INSERT INTO books_authors_link (book,author) VALUES ({bid},{bid})"
        )
        for tag in tags:
            con.execute(
                "INSERT INTO books_tags_link (book,tag) VALUES (?,?)",
                (bid, _TAG_IDS[tag]),
            )
        if rating is not None:
            rid = bid * 10
            con.execute("INSERT INTO ratings (id,rating) VALUES (?,?)", (rid, rating))
            con.execute(
                "INSERT INTO books_ratings_link (book,rating) VALUES (?,?)",
                (bid, rid),
            )
        con.execute(
            "INSERT INTO data (book,format,name,uncompressed_size) "
            f"VALUES ({bid},'EPUB','book{bid}',{bid * 1024})"
        )
    # A virtual library over the SciFi tag, for the vl: composition test.
    con.execute(
        "INSERT INTO preferences (key,val) VALUES ('virtual_libraries',?)",
        (json.dumps({"SciFi Wing": "tags:Fic.SciFi"}),),
    )
    # Reading positions on every book; the restricted view must filter them.
    for bid, *_ in _BOOKS:
        con.execute(
            "INSERT INTO last_read_positions (book,format,user,device,cfi,"
            f"epoch,pos_frac) VALUES ({bid},'EPUB','r','Kobo','/body',1,0.5)"
        )
    con.commit()
    con.close()


class _TempDBCase(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db", prefix="cquarry_restrict_")
        os.close(fd)
        _build(self.db_path)
        self.addCleanup(os.unlink, self.db_path)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def open_view(self, expr):
        db = CalibreDB(self.db_path)
        self.addCleanup(db.close)
        return RestrictedView(db, set(db.search(expr)))


class TestRestrictView(_TempDBCase):
    def test_view_scopes_book_rows_and_counts(self):
        with self.open_view("tags:Fic.SciFi") as view:
            self.assertEqual({b["id"] for b in view.get_all_books()}, {1, 2})
            self.assertEqual(view.count_books(), 2)
            self.assertEqual(view.all_ids(), {1, 2})

    def test_search_composes_by_intersection(self):
        with self.open_view("tags:Fic.SciFi") as view:
            # tags:Fic.Classic alone hits book 3, outside the universe.
            self.assertEqual(view.search("tags:Fic.Classic"), set())
            self.assertEqual(view.search("tags:Fic.SciFi"), {1, 2})

    def test_resolve_vl_intersects(self):
        with self.open_view("id:1") as view:
            # The wing holds {1, 2} globally; the view's universe is {1}.
            self.assertEqual(view.resolve_vl("SciFi Wing"), {1})

    def test_series_rollup_recomputes_from_scoped_rows(self):
        con = sqlite3.connect(self.db_path)
        con.execute("INSERT INTO series (id,name) VALUES (1,'Realm')")
        con.executemany(
            "INSERT INTO books_series_link (book,series) VALUES (?,1)", [(1,), (3,)]
        )
        con.commit()
        con.close()
        with self.open_view("tags:Fic.SciFi") as view:
            names = [s["name"] for s in view.get_all_series()]
            self.assertEqual(names, ["Realm"])
            # book_count is the restricted count, not the global 2.
            self.assertEqual(view.get_all_series()[0]["book_count"], 1)

    def test_entities_recount_with_secondary_columns(self):
        with self.open_view("tags:Fic.SciFi") as view:
            rows = {r["name"]: r for r in view.get_entities("tags")}
            self.assertEqual(set(rows), {"Fic.SciFi", "Fic.Cyberpunk"})
            self.assertEqual(rows["Fic.SciFi"]["count"], 2)
            self.assertEqual(rows["Fic.Cyberpunk"]["count"], 1)
            authors = {r["name"]: r for r in view.get_entities("authors")}
            # Emma's author is outside the universe entirely.
            self.assertNotIn("Jane Austen", authors)
            self.assertEqual(authors["Frank Herbert"]["link"], "https://example.com/1")

    def test_ratings_recount_keys_the_raw_half_star_int(self):
        # Pinned against the recorded misdiagnosis (THE FINAL AUDIT L2.2):
        # get_all_books rows carry the RAW 0-10 int, so str() of it is
        # exactly the text the real rows name (CAST(rating AS TEXT)) and
        # the by_name merge already hits -- book 1's rating 8 renders with
        # its ratings-table id. The star-float formula the finding
        # suggested (int(round(stars*2))) would key "16" here; if this
        # test ever fails in that direction, the recount was "fixed" into
        # the bug.
        with self.open_view("tags:Fic.SciFi") as view:
            rows = {r["name"]: r for r in view.get_entities("ratings")}
        self.assertEqual(set(rows), {"8"})
        self.assertEqual(rows["8"]["count"], 1)
        self.assertEqual(rows["8"]["id"], 10)

    def test_tag_counts_obey_the_scope(self):
        # The one read mode that still read the global link table through
        # the view: --restrict ... --tags printed library-wide counts
        # (spec 3.4's contradiction).
        with self.open_view("tags:Fic.SciFi") as view:
            counts = dict(view.get_tag_counts())
        # Fic.Classic belongs to book 3, outside the universe.
        self.assertEqual(counts, {"Fic.SciFi": 2, "Fic.Cyberpunk": 1})

    def test_format_stats_recount(self):
        with self.open_view("id:1") as view:
            stats = view.get_format_stats()
            self.assertEqual(stats["EPUB"]["count"], 1)
            self.assertEqual(stats["EPUB"]["bytes"], 1024)

    def test_last_read_positions_filter(self):
        with self.open_view("id:2") as view:
            rows = view.get_last_read_positions()
            self.assertEqual([r["book"] for r in rows], [2])

    def test_per_book_getters_refuse_outside_universe(self):
        with self.open_view("id:1") as view:
            self.assertIsNone(view.get_book(3))
            self.assertIsNone(view.get_book_dossier(3))
            self.assertIsNotNone(view.get_book(1))


class TestRestrictModes(_TempDBCase):
    def test_stats_scoped(self):
        code, out, _ = self.run_cli(
            "--stats", "--restrict", "tags:Fic.SciFi", "--db", self.db_path
        )
        self.assertEqual(code, 0)
        self.assertIn("2 books", out)

    def test_quiet_stats_reports_the_scoped_book_total(self):
        code, out, err = self.run_cli(
            "--stats", "--quiet", "--restrict", "tags:Fic.SciFi", "--db", self.db_path
        )
        self.assertEqual(code, 0, err)
        self.assertIn("Total books: 2", out.splitlines())

    def test_tag_dump_scoped(self):
        code, out, _ = self.run_cli(
            "--tags", "--restrict", "tags:Fic.SciFi", "--db", self.db_path
        )
        self.assertEqual(code, 0)
        # Fic.Classic lives on book 3, outside the universe.
        self.assertIn("Fic.SciFi", out)
        self.assertNotIn("Fic.Classic", out)

    def _tempfile(self, suffix):
        import tempfile as tf

        fd, path = tf.mkstemp(suffix=suffix, prefix="cquarry_restrict_")
        os.close(fd)
        self.addCleanup(os.unlink, path)
        return path

    def test_export_scoped(self):
        out = self._tempfile(".json")
        code, _, _ = self.run_cli(
            "--export",
            "--format",
            "json",
            "--restrict",
            "tags:Fic.Classic",
            "--db",
            self.db_path,
            "--output",
            out,
        )
        self.assertEqual(code, 0)
        with CalibreDB(self.db_path) as db:
            self.assertEqual(db.count_books(), 3)  # the library itself untouched

    def test_export_json_content_scoped(self):
        path = self._tempfile(".json")
        code, _, _ = self.run_cli(
            "--export",
            "--format",
            "json",
            "--restrict",
            "tags:Fic.Classic",
            "--db",
            self.db_path,
            "--output",
            path,
        )
        self.assertEqual(code, 0)
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.assertEqual([b["id"] for b in data], [3])

    def test_search_intersects(self):
        code, out, _ = self.run_cli(
            "--search",
            "tags:Fic.SciFi",
            "--restrict",
            "id:2",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0)
        self.assertIn("Neuromancer", out)
        self.assertNotIn("Dune", out)

    def test_catalog_scoped_and_wing_composes(self):
        path = self._tempfile(".txt")
        code, _, _ = self.run_cli(
            "--catalog",
            "--restrict",
            "id:2",
            "--wing",
            "SciFi Wing",
            "--db",
            self.db_path,
            "--output",
            path,
        )
        self.assertEqual(code, 0)
        text = Path(path).read_text(encoding="utf-8")
        self.assertIn("Neuromancer", text)
        self.assertNotIn("Dune", text)
        self.assertIn("Total: 1 books", text)

    def test_recent_scoped(self):
        code, out, _ = self.run_cli(
            "--recent", "2", "--restrict", "tags:Fic.Classic", "--db", self.db_path
        )
        self.assertEqual(code, 0)
        self.assertIn("Emma", out)
        self.assertNotIn("Dune", out)

    def test_reading_progress_scoped(self):
        code, out, _ = self.run_cli(
            "--reading-progress", "--restrict", "id:3", "--db", self.db_path
        )
        self.assertEqual(code, 0)
        self.assertIn("Emma", out)

    def test_format_stats_scoped(self):
        code, out, _ = self.run_cli(
            "--format-stats", "--restrict", "id:1", "--db", self.db_path
        )
        self.assertEqual(code, 0)
        self.assertIn("1", out)

    def test_audit_scoped(self):
        out = self._tempfile(".csv")
        code, _, _ = self.run_cli(
            "--audit",
            "--restrict",
            "id:1",
            "--db",
            self.db_path,
            "--output",
            out,
        )
        self.assertEqual(code, 0)

    def test_bad_expression_exits_1(self):
        code, _, err = self.run_cli("--stats", "--restrict", "((", "--db", self.db_path)
        self.assertEqual(code, 1)
        self.assertIn("--restrict", err)

    def test_unknown_vl_in_expression_exits_1(self):
        code, _, err = self.run_cli(
            "--stats", "--restrict", "vl:NoSuchWing", "--db", self.db_path
        )
        self.assertEqual(code, 1)
        self.assertIn("--restrict", err)

    def test_write_verb_refused(self):
        code, _, err = self.run_cli(
            "--add-tag", "1", "x", "--restrict", "id:1", "--db", self.db_path
        )
        self.assertEqual(code, 2)
        self.assertIn("read modes only", err)

    def test_curation_verbs_refused(self):
        # rename_entity and the sort setters are write verbs too: the
        # refusal list must keep step with every new write dest.
        code, _, err = self.run_cli(
            "--restrict",
            "tags:Fic.SciFi",
            "--rename-entity",
            "tags",
            "A",
            "B",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 2)
        self.assertIn("read modes only", err)

    def test_set_write_refused(self):
        code, _, err = self.run_cli(
            "--from-untagged",
            "--batch-add-tag",
            "x",
            "--restrict",
            "id:1",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 2)
        self.assertIn("read modes only", err)

    def test_book_refused(self):
        code, _, err = self.run_cli(
            "--book", "1", "--restrict", "id:1", "--db", self.db_path
        )
        self.assertEqual(code, 2)
        self.assertIn("--book", err)

    def test_explicit_annotation_id_refused(self):
        code, _, err = self.run_cli(
            "--export-annotations",
            "--id",
            "1",
            "--restrict",
            "id:1",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 2)
        self.assertIn("--id", err)

    def test_run_verbs_refused(self):
        # 3.41.0: the run dispatch sits before the refusal gate in
        # main(), so `--restrict EXPR run ...` used to silently ignore
        # the modifier and execute unrestricted.
        code, _, err = self.run_cli(
            "--restrict", "id:1", "run", "flush", "--db", self.db_path
        )
        self.assertEqual(code, 2)
        self.assertIn("read modes only", err)
        self.assertIn("run verbs", err)

    def test_empty_restriction_is_a_valid_universe(self):
        code, out, _ = self.run_cli(
            "--stats", "--restrict", "tags:NoSuchTag", "--db", self.db_path
        )
        self.assertEqual(code, 0)
        self.assertIn("0 books", out)


def _cquarry_at_least(major: int, minor: int, patch: int) -> bool:
    import cquarry

    raw = getattr(cquarry, "__version__", None)
    if not raw:
        return False
    try:
        parts = tuple(int(p) for p in str(raw).split(".")[:3])
    except Exception:
        return False
    return parts >= (major, minor, patch)


@unittest.skipUnless(
    _cquarry_at_least(2, 18, 0),
    "needs cquarry >= 2.18.0 (the annotation_search_count scope keywords)",
)
class TestRestrictAnnotationsCount(_TempDBCase):
    """The restricted view's scoped COUNT (#283): the engine's
    annotation_search_count gained the row search's scope keywords in
    2.18, and the view override intersects the scope with the universe
    exactly like its row-search sibling."""

    def _seed_annotations(self):
        con = sqlite3.connect(self.db_path)
        con.executescript(
            """
            CREATE VIRTUAL TABLE annotations_fts USING fts5(
                annotations_id UNINDEXED, text, tokenize='unicode61');
            CREATE VIRTUAL TABLE annotations_fts_stemmed USING fts5(
                annotations_id UNINDEXED, text, tokenize='porter unicode61');
            """
        )
        rows = [
            (
                1,
                "EPUB",
                "local",
                "viewer",
                "2025-01-01T00:00:00+00:00",
                "a1",
                "highlight",
                '{"type":"highlight","uuid":"a1","highlighted_text":"alpha one"}',
            ),
            (
                2,
                "EPUB",
                "local",
                "viewer",
                "2025-01-02T00:00:00+00:00",
                "a2",
                "highlight",
                '{"type":"highlight","uuid":"a2","highlighted_text":"alpha two"}',
            ),
            (
                3,
                "EPUB",
                "local",
                "viewer",
                "2025-01-03T00:00:00+00:00",
                "a3",
                "highlight",
                '{"type":"highlight","uuid":"a3","highlighted_text":"alpha three"}',
            ),
        ]
        con.executemany(
            "INSERT INTO annotations (book, format, user_type, user, timestamp, "
            "annot_id, annot_type, annot_data) VALUES (?,?,?,?,?,?,?,?)",
            rows,
        )
        for r in rows:
            for table in ("annotations_fts", "annotations_fts_stemmed"):
                con.execute(
                    f"INSERT INTO {table}(annotations_id, text) VALUES (?,?)",
                    (r[5], r[7]),
                )
        con.commit()
        con.close()

    def test_count_agrees_with_the_row_search_and_the_universe(self):
        self._seed_annotations()
        # The view's universe is {1, 2}; book 3's row stays out.
        view = self.open_view("tags:Fic.SciFi")
        plain = view.search_annotations("alpha")
        self.assertEqual(len(plain), 2)
        self.assertEqual(view.search_annotations_count("alpha"), 2)
        # A book_ids scope disjoint from the view counts nothing.
        self.assertEqual(view.search_annotations_count("alpha", book_ids=[3]), 0)
        # The user filter rides the count like the row search.
        self.assertEqual(view.search_annotations_count("alpha", user="nobody"), 0)
        # Unscoped, the engine count answers 3.
        db = CalibreDB(self.db_path)
        try:
            self.assertEqual(db.annotation_search_count("alpha"), 3)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
