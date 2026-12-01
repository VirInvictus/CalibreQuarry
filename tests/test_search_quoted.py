"""The cquarry 1.29.6 adoption seam: quoted operands bind to their
match-kind/relational/count operator prefixes and integer locations
compare as exact Python ints (issue #107, the #49 adoption precedent).

On the 1.29.5 floor ``title:~"Foo Bar"`` split into an implicit AND
against ``all:`` and matched nothing, ``id:=<N>`` compared through
binary doubles so an exact id query also matched the adjacent id above
2^53, and an absolute date overflow (``pubdate:9999999999``) leaked a
raw OverflowError through the CLI's error contract. This frontend
passes every user query straight to ``db.search()``, so the floor bump
is the whole adoption; the version-gated class pins the three shapes.
"""

import os
import sqlite3
import tempfile
import unittest
from importlib.metadata import version as _dist_version

from cquarry.db import CalibreDB
from cquarry.search import ParseException

from _fixtures import SCHEMA as _SCHEMA, seed_book


def _cquarry_at_least(major: int, minor: int, patch: int) -> bool:
    try:
        parts = tuple(int(p) for p in _dist_version("cquarry").split(".")[:3])
    except Exception:
        return False
    return parts >= (major, minor, patch)


@unittest.skipUnless(
    _cquarry_at_least(1, 29, 6),
    "needs cquarry >= 1.29.6 (quoted operands bind, integer exact compare)",
)
class TestQuotedOperatorSearch(unittest.TestCase):
    """Two books whose ids differ by one above 2^53 and whose titles
    discriminate the regex: the quoted operand must bind its operator
    (one query, one match) and the integer compare must stay exact."""

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.addCleanup(os.unlink, self.db_path)
        con = sqlite3.connect(self.db_path)
        con.executescript(_SCHEMA)
        seed_book(con, 9007199254740992, "A Treatise on Stones", pubdate="2020-01-01")
        seed_book(con, 9007199254740993, "The Foo Bar Papers", pubdate="2020-01-01")
        con.commit()
        con.close()

    def test_quoted_regex_operand_binds_its_operator(self):
        with CalibreDB(self.db_path) as db:
            self.assertEqual(set(db.search('title:~"Foo Bar"')), {9007199254740993})

    def test_exact_integer_id_compares_exact_above_two_to_the_53(self):
        with CalibreDB(self.db_path) as db:
            self.assertEqual(set(db.search("id:=9007199254740993")), {9007199254740993})
            self.assertEqual(set(db.search("id:=9007199254740992")), {9007199254740992})

    def test_absolute_date_overflow_raises_parseexception(self):
        with CalibreDB(self.db_path) as db:
            with self.assertRaises(ParseException):
                db.search("pubdate:9999999999")


if __name__ == "__main__":
    unittest.main()
