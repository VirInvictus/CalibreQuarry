"""Smoke tests for the ``--analytics genres`` mode: the genre share
breakdown rendered over cquarry.analytics' genre_distribution, including
the v3.28 ``--genre-depth`` hierarchy levels.

Exercised both directly (output assertions against a temp Calibre-shaped
database) and through cli.main() for exit-code plumbing, mirroring
test_read_modes.py.
"""

import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

import cquarry
from cquarry.db import CalibreDB

from cquarry_cli.cli import main
from cquarry_cli.modes.analytics import show_genre_breakdown

from _fixtures import SCHEMA as _SCHEMA


def _cquarry_at_least(major: int, minor: int, patch: int) -> bool:
    raw = getattr(cquarry, "__version__", None)
    if not raw:
        return False
    try:
        parts = tuple(int(p) for p in str(raw).split(".")[:3])
    except Exception:
        return False
    return parts >= (major, minor, patch)


def _build(db_path):
    con = sqlite3.connect(db_path)
    con.executescript(_SCHEMA)
    con.executemany(
        "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
        "has_cover,last_modified,series_index,path,uuid) VALUES "
        "(?,?,?,?,?,'2024-01-01',0,'2024-01-02 00:00:00',1.0,?,?)",
        [
            (1, "Dune", "Dune", "Herbert, Frank", "2024-01-01", "p1", "uuid-1"),
            (
                2,
                "Ficciones",
                "Ficciones",
                "Borges, Jorge Luis",
                "2024-01-01",
                "p2",
                "uuid-2",
            ),
            (3, "OSR Guide", "OSR Guide", "Gygax, Gary", "2024-01-01", "p3", "uuid-3"),
            (4, "Untouched", "Untouched", "Unknown", "2024-01-01", "p4", "uuid-4"),
        ],
    )
    con.executemany(
        "INSERT INTO authors (id,name,sort) VALUES (?,?,?)",
        [
            (1, "Herbert, Frank", "Herbert, Frank"),
            (2, "Borges, Jorge Luis", "Borges, Jorge Luis"),
            (3, "Gygax, Gary", "Gygax, Gary"),
            (4, "Unknown", "Unknown"),
        ],
    )
    con.executemany(
        "INSERT INTO books_authors_link (book,author) VALUES (?,?)",
        [(1, 1), (2, 2), (3, 3), (4, 4)],
    )
    # Book 2 crosses roots (Fic and NonFic at once); book 4 is untagged.
    con.executemany(
        "INSERT INTO tags (id,name) VALUES (?,?)",
        [
            (1, "Fic.SciFi"),
            (2, "Fic.Fantasy"),
            (3, "NonFic.History"),
            (4, "Gaming.TTRPG"),
        ],
    )
    con.executemany(
        "INSERT INTO books_tags_link (book,tag) VALUES (?,?)",
        [(1, 1), (2, 2), (2, 3), (3, 4)],
    )
    con.commit()
    con.close()


class _TempDBCase(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db", prefix="cquarry_genres_")
        os.close(fd)
        _build(self.db_path)
        self.db = CalibreDB(self.db_path)

    def tearDown(self):
        self.db.close()
        os.unlink(self.db_path)

    def _capture(self, fn, *args, **kwargs):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = fn(*args, **kwargs)
        return result, out.getvalue(), err.getvalue()

    def _main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main([*argv, "--db", self.db_path])
        return rc, out.getvalue(), err.getvalue()


class TestGenreBreakdown(_TempDBCase):
    def test_renders_roots_shares_and_caveat(self):
        # 4 books: Fic 2/4, Gaming and NonFic 1/4 each, one book untagged.
        _, out, _ = self._capture(show_genre_breakdown, self.db)
        self.assertIn("Genre Breakdown (4 books)", out)
        self.assertIn("50.0%", out)
        self.assertIn("25.0%", out)
        # Roots only: the taxonomy's deeper nodes stay in the Tag Tree.
        self.assertNotIn("Fic.SciFi", out)
        self.assertNotIn("NonFic.History", out)
        # Biggest share first, ties by name, untagged last.
        self.assertLess(out.index("Fic"), out.index("Gaming"))
        self.assertLess(out.index("Gaming"), out.index("NonFic"))
        self.assertLess(out.index("NonFic"), out.index("untagged"))
        self.assertIn(
            "Multi-genre books count once per genre, so shares can sum over 100%.",
            out,
        )

    def test_cli_exit_code(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--analytics", "genres", "--db", self.db_path])
        self.assertEqual(rc, 0)
        self.assertIn("Genre Breakdown", out.getvalue())

    def test_depth_shows_children_under_their_roots(self):
        # Depth 2 renders the second level as last-segment labels indented
        # under their roots; each level stays a share of the whole library.
        _, out, _ = self._capture(show_genre_breakdown, self.db, depth=2)
        for label in ("Fantasy", "SciFi", "History", "TTRPG"):
            self.assertIn(label, out)
        self.assertNotIn("Fic.SciFi", out)  # last segment only, indented
        # Tree order: every root precedes its children.
        self.assertLess(out.index("Fic"), out.index("SciFi"))
        self.assertLess(out.index("Gaming"), out.index("TTRPG"))
        # Default depth keeps the root-only shape.
        _, out1, _ = self._capture(show_genre_breakdown, self.db)
        self.assertNotIn("SciFi", out1)

    def test_cli_genre_depth_flag(self):
        rc, out, _ = self._main("--analytics", "genres", "--genre-depth", "2")
        self.assertEqual(rc, 0)
        self.assertIn("SciFi", out)

    def test_cli_genre_depth_below_one_exits_2(self):
        rc, _, err = self._main("--analytics", "genres", "--genre-depth", "0")
        self.assertEqual(rc, 2)
        self.assertIn("--genre-depth", err)

    def test_cli_rejects_unknown_analytics_choice(self):
        out, err = io.StringIO(), io.StringIO()
        with (
            redirect_stdout(out),
            redirect_stderr(err),
            self.assertRaises(SystemExit) as ctx,
        ):
            main(["--analytics", "nope", "--db", self.db_path])
        self.assertEqual(ctx.exception.code, 2)


@unittest.skipUnless(
    _cquarry_at_least(2, 18, 0),
    "needs cquarry >= 2.18.0 (GenreDistribution attrs, the tags separator)",
)
def _cquarry_at_least(major: int, minor: int, patch: int) -> bool:
    """The suite's floor-pin gate (module-local copy, the convention)."""
    try:
        from importlib.metadata import version

        parts = tuple(int(p) for p in version("cquarry").split(".")[:3])
    except Exception:
        return False
    return parts >= (major, minor, patch)


class TestGenreAdoption(_TempDBCase):
    """The cquarry 2.17-2.18 adoption (#282/#283): the depth split
    follows the library's tags separator, and the synthetic no-tags
    bucket renders from ``GenreDistribution.untagged``/``.total``
    instead of living in the mapping (a literal ``untagged`` tag keeps
    its node)."""

    def test_untagged_bucket_renders_from_the_engine_attrs(self):
        # Book 4 carries no tags: 0.25 of the 4-book library.
        _rc, out, _err = self._capture(
            show_genre_breakdown, self.db, quiet=True, fmt="json"
        )
        payload = json.loads(out)
        self.assertEqual(payload["total_books"], 4)
        self.assertAlmostEqual(payload["untagged"], 0.25)
        # The mapping itself carries only real nodes.
        self.assertNotIn("untagged", {g["path"] for g in payload["genres"]})
        _rc, out, _err = self._capture(show_genre_breakdown, self.db)
        self.assertIn("untagged", out)

    def test_separator_configured_depth(self):
        con = sqlite3.connect(self.db_path)
        con.execute(
            "INSERT INTO preferences (key,val) VALUES (?,?)",
            ("categories_hierarchy_separators", json.dumps({"tags": " / "})),
        )
        con.execute(
            "INSERT INTO preferences (key,val) VALUES (?,?)",
            ("categories_using_hierarchy", json.dumps(["tags"])),
        )
        con.execute("UPDATE tags SET name='Fic / SciFi' WHERE id=1")
        con.commit()
        con.close()
        # depth 1: only the root; the child must not leak in (the old
        # hardcoded dot count read every slash path as one level, so
        # depth 1 showed the level-2 node).
        _rc, out, _err = self._capture(
            show_genre_breakdown, self.db, depth=1, fmt="json"
        )
        paths = [g["path"] for g in json.loads(out)["genres"]]
        self.assertIn("Fic", paths)
        self.assertNotIn("Fic / SciFi", paths)
        # depth 2: the child carries the separator-derived label and level.
        _rc, out, _err = self._capture(
            show_genre_breakdown, self.db, depth=2, fmt="json"
        )
        child = [g for g in json.loads(out)["genres"] if g["path"] == "Fic / SciFi"]
        self.assertEqual(child[0]["label"], "SciFi")
        self.assertEqual(child[0]["level"], 2)

    def test_literal_untagged_tag_keeps_its_node(self):
        con = sqlite3.connect(self.db_path)
        con.execute("INSERT INTO tags (id,name) VALUES (5,'untagged')")
        con.execute("INSERT INTO books_tags_link (book,tag) VALUES (1,5)")
        con.commit()
        con.close()
        _rc, out, _err = self._capture(
            show_genre_breakdown, self.db, quiet=True, fmt="json"
        )
        payload = json.loads(out)
        node = [g for g in payload["genres"] if g["path"] == "untagged"]
        # The real tag's share stays a node (book 1: 0.25).
        self.assertTrue(node and abs(node[0]["share"] - 0.25) < 1e-9)
        # The synthetic bucket (book 4) carries the attribute.
        self.assertAlmostEqual(payload["untagged"], 0.25)

    def test_untagged_rooted_tree_keeps_the_real_root(self):
        # Node membership, not leaf membership (review finding): a tag
        # "untagged.Fantasy" makes "untagged" a REAL root in the
        # distribution; the renderer must not drop it as the legacy
        # alias, and the synthetic bucket stays separate.
        con = sqlite3.connect(self.db_path)
        con.execute("INSERT INTO tags (id,name) VALUES (6,'untagged.Fantasy')")
        con.execute("INSERT INTO books_tags_link (book,tag) VALUES (1,6)")
        con.commit()
        con.close()
        _rc, out, _err = self._capture(
            show_genre_breakdown, self.db, depth=1, fmt="json"
        )
        payload = json.loads(out)
        root = [g for g in payload["genres"] if g["path"] == "untagged"]
        self.assertTrue(root, "the real untagged root must render at depth 1")
        self.assertEqual(root[0]["level"], 1)
        self.assertEqual(root[0]["label"], "untagged")
        # Book 4 still carries no tags: the synthetic bucket is separate.
        self.assertAlmostEqual(payload["untagged"], 0.25)

    def test_unclean_hierarchy_is_never_fabricated(self):
        # The engine's genre walk cannot reach an unclean path's opaque
        # node ("Fic .SciFi"'s rpartition parent "Fic " is never pushed
        # from the root), so the share never arrives at the renderer —
        # an upstream observation, not ours to fix here. The frontend
        # contract: no fabricated two-level path from the raw name, no
        # crash; the derivation goes through the engine's own components
        # reader so a future engine that emits the node renders right.
        con = sqlite3.connect(self.db_path)
        con.execute("INSERT INTO tags (id,name) VALUES (7,'Fic .SciFi')")
        con.execute("INSERT INTO books_tags_link (book,tag) VALUES (1,7)")
        con.commit()
        con.close()
        _rc, out, _err = self._capture(
            show_genre_breakdown, self.db, depth=2, fmt="json"
        )
        rows = json.loads(out)["genres"]
        paths = {g["path"] for g in rows}
        # The universal invariants hold on every engine: no fabricated
        # two-level path, no stripped "Fic " parent row, and the dotted
        # sibling renders normally.
        self.assertNotIn("Fic ", paths)
        self.assertIn("Fic.SciFi", paths)
        # The raw unclean name is engine-version-shaped: below cquarry
        # 2.19.2 the walk never reaches the opaque node, so it renders
        # nowhere; at 2.19.2+ (43070b4 moved the parent to
        # hierarchy_components) the round-trip mismatch makes the node a
        # legitimate single level-1 row -- the emission the comment
        # above anticipated, still one opaque row, never a fabricated
        # two-level path.
        raw_rows = [g for g in rows if g["path"] == "Fic .SciFi"]
        if _cquarry_at_least(2, 19, 2):
            self.assertEqual(len(raw_rows), 1)
            self.assertEqual(raw_rows[0]["level"], 1)
        else:
            self.assertNotIn("Fic .SciFi", paths)


if __name__ == "__main__":
    unittest.main()
