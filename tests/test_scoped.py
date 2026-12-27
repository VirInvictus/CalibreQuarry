"""Typed reads of chosen books (#399)."""

import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cquarry.write import WritableCalibreDB

from cquarry_cli import scoped
from cquarry_cli.contract import check
from cquarry_cli.plugins.scratch import build_scratch
from cquarry_cli.scoped import OPERATIONS, ScopedLibrary, ScopeError

SECRET = "Outside Sentinel"


class ScopedCase(unittest.TestCase):
    """Book 1 is in the scope; book 2 carries the sentinel and isn't."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.db_path = self.build("library")
        self.library = self.db_path.parent
        with self.write() as db:
            db.set_tags(1, ["Inside"])
            db.update_title(2, SECRET)
            db.set_tags(2, [SECRET])
            db.set_publisher(2, SECRET)
        self.uuids = self.identities()

    def build(self, name):
        """A small library that, like a real one, has an identity."""
        path = build_scratch(self.root / name)
        db = sqlite3.connect(path)
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS library_id (uuid TEXT NOT NULL)")
            db.execute("DELETE FROM library_id")
            db.execute("INSERT INTO library_id VALUES (?)", (f"identity of {name}",))
        db.close()
        return path

    def write(self):
        return WritableCalibreDB(str(self.db_path))

    def identities(self):
        db = sqlite3.connect(self.db_path)
        found = dict(db.execute("SELECT id, uuid FROM books"))
        db.close()
        return found

    def scope(self, library=None, **chosen):
        chosen = chosen or {"uuids": [self.uuids[1]]}
        found = ScopedLibrary(library or self.library, **chosen)
        self.addCleanup(found.close)
        return found

    def ask(self, scope, operation, **request):
        """One answer, checked against the published schema."""
        answer = scope.run(operation, request)
        self.assertEqual(answer["schema"], "cquarry-outcome/1")
        text = json.dumps(answer)
        self.assertNotIn(SECRET, text)
        self.assertNotIn(str(self.root), text)
        self.assertNotIn(self.uuids[2], text)
        if operation in OPERATIONS:
            self.assertIn(answer["status"], OPERATIONS[operation]["statuses"])
            if answer["data"] is not None:
                output = OPERATIONS[operation]["output"]
                self.assertEqual(check(output, answer["data"], "output"), [])
        return answer


class TestReads(ScopedCase):
    def test_every_way_to_choose(self):
        with self.write() as db:
            db.virtual_library_add("Mine", "id:1")
        for chosen in (
            {"uuids": [self.uuids[1]]},
            {"ids": [1]},
            {"search": "tags:Inside"},
            {"virtual_library": "Mine"},
        ):
            with self.subTest(chosen):
                scope = self.scope(**chosen)
                found = self.ask(scope, "scope.describe")
                self.assertEqual(
                    (found["status"], found["data"]["books"]), ("clean", 1)
                )
                listed = self.ask(scope, "books.list")["data"]
                self.assertEqual(listed["matching"], 1)
                self.assertEqual(listed["books"][0]["fields"]["tags"], ["Inside"])
                self.assertIsNone(listed["books"][0]["fields"]["series_index"])
                book = self.ask(scope, "books.get", handle=listed["books"][0]["handle"])
                self.assertEqual(book["data"], listed["books"][0])

    def test_scopes_that_are_refused(self):
        for chosen in (
            {"uuids": []},
            {"uuids": ""},
            {"uuids": [""]},
            {"uuids": ["00000000-0000-0000-0000-000000000000"]},
            {"uuids": [self.uuids[1], "x"]},
            {"ids": [1, 99]},
            {"ids": [True]},
            {"ids": ["1"]},
            {"search": ""},
            {"search": "  "},
            {"search": "tags:Nothing"},
            {"search": "tags:("},
            {"virtual_library": "Missing"},
            {"ids": [1], "search": "id:1"},
            {"ids": [1], "fields": []},
            {"ids": [1], "fields": ["title", "path"]},
        ):
            with self.subTest(chosen), self.assertRaises(ScopeError):
                ScopedLibrary(self.library, **chosen)
        with self.assertRaises(ScopeError):
            ScopedLibrary(self.library)
        for library in ("", self.root / "missing", self.root):
            with self.subTest(library), self.assertRaises(ScopeError):
                ScopedLibrary(library, ids=[1])

    def test_a_linked_database_is_refused(self):
        other = self.root / "other"
        other.mkdir()
        (other / "metadata.db").symlink_to(self.db_path)
        with self.assertRaises(ScopeError):
            ScopedLibrary(other, ids=[1])

    def test_pages_and_matches(self):
        scope = self.scope(ids=[1, 2], fields=["title"])
        first = scope.run("books.list", {"limit": 1, "descending": True})["data"]
        second = scope.run("books.list", {"limit": 1, "descending": True, "offset": 1})[
            "data"
        ]
        self.assertEqual((first["next_offset"], second["next_offset"]), (1, None))
        titles = [b["fields"]["title"] for p in (first, second) for b in p["books"]]
        # By sort title: "One, Scratch" comes before "Outside Sentinel".
        self.assertEqual(titles, [SECRET, "Scratch One"])
        found = scope.run(
            "books.list", {"match": {"field": "title", "contains": "sentinel"}}
        )
        self.assertEqual(found["data"]["matching"], 1)
        for fields in (["authors"], ["tags"]):
            narrow = self.scope(ids=[1, 2], fields=fields).run("books.list")
            self.assertEqual(
                (narrow["status"], narrow["data"]["matching"]), ("clean", 2)
            )
        none = scope.run("books.list", {"match": {"field": "title", "contains": "zz"}})
        self.assertEqual((none["status"], none["data"]["books"]), ("not-found", []))

    def test_long_values_are_cut_and_say_so(self):
        with self.write() as db:
            db.set_comments(1, "<p>" + "a" * 9000 + "</p>")
            db.set_tags(1, [f"t{n}" for n in range(150)])
        scope = self.scope(ids=[1], fields=["title", "tags", "comments"])
        book = self.ask(scope, "books.list")["data"]["books"][0]
        self.assertEqual(book["cut"], ["tags", "comments"])
        self.assertEqual(len(book["fields"]["comments"]), scoped.MAX_TEXT)


class TestBoundary(ScopedCase):
    def test_nothing_else_is_reachable(self):
        scope = self.scope()
        self.assertEqual(
            [name for name in dir(scope) if not name.startswith("_")], ["close", "run"]
        )
        self.assertFalse(hasattr(scope, "__dict__"))
        self.assertNotIn(str(self.root), repr(scope))

    def test_requests_that_are_refused(self):
        scope = self.scope()
        for operation, request in (
            ("books.list", {"ids": [2]}),
            ("books.list", {"limit": 101}),
            ("books.list", {"limit": 0}),
            ("books.list", {"offset": -1}),
            ("books.list", {"limit": True}),
            ("books.list", {"sort": "path"}),
            ("books.list", {"sort": "timestamp"}),
            ("books.list", {"fields": ["comments"]}),
            ("books.list", {"fields": ["path"]}),
            ("books.list", {"match": {"field": "comments", "contains": "a"}}),
            ("books.list", {"match": {"field": "title", "contains": ""}}),
            ("books.list", {"search": f"tags:{SECRET}"}),
            ("books.list", ["title"]),
            ("books.get", {}),
            ("books.get", {"handle": 2}),
            ("scope.describe", {"library": "/"}),
            ("get_book", {"id": 2}),
            ("__describe", {}),
            ("notes.list", {}),
            (["books.list"], {}),
        ):
            with self.subTest(operation, request=request):
                answer = scope.run(operation, request)
                self.assertEqual((answer["status"], answer["data"]), ("refused", None))
                self.assertNotIn(SECRET, json.dumps(answer))
        for version in (0, 2, True, "1"):
            answer = scope.run("books.list", {}, version=version)
            self.assertEqual(answer["status"], "refused")

    def test_forged_and_foreign_handles(self):
        scope, wider = self.scope(), self.scope(ids=[1, 2])
        copy = self.root / "copy"
        shutil.copytree(self.library, copy)
        same_book = self.scope(library=copy, ids=[1])
        foreign = [
            book["handle"]
            for other in (wider, same_book)
            for book in other.run("books.list")["data"]["books"]
        ]
        for handle in (
            *foreign,
            "2",
            self.uuids[1],
            self.uuids[2],
            "../../metadata.db",
            "file:///etc/passwd",
            "book_",
        ):
            with self.subTest(handle):
                answer = self.ask(scope, "books.get", handle=handle)
                self.assertEqual(
                    (answer["status"], answer["data"]), ("not-found", None)
                )

    def test_errors_do_not_leak(self):
        scope = self.scope(fields=["title", "comments"], ids=[1])
        with mock.patch(
            "cquarry.db.CalibreDB.get_book",
            side_effect=OSError(f"{self.db_path}: {SECRET}"),
        ):
            answer = self.ask(scope, "books.list")
        self.assertEqual(answer["status"], "failed")
        self.assertIn("OSError", answer["problems"][0])

    @unittest.skipIf(os.geteuid() == 0, "root can read everything")
    def test_a_library_that_became_unreadable(self):
        scope = self.scope()
        with self.write() as db:
            db.update_title(1, "New")
        self.db_path.chmod(0)
        self.addCleanup(self.db_path.chmod, 0o600)
        self.assertEqual(self.ask(scope, "books.list")["status"], "stale")

    def test_a_closed_scope(self):
        with self.scope() as scope:
            pass
        self.assertEqual(self.ask(scope, "books.list")["status"], "refused")


class TestChanges(ScopedCase):
    def test_edits_show_and_the_scope_never_grows(self):
        scope = self.scope(search="tags:Inside")
        handle = self.ask(scope, "books.list")["data"]["books"][0]["handle"]
        with self.write() as db:
            db.update_title(1, "Edited")
            db.set_tags(2, ["Inside"])
            db.set_publisher(2, "")
        listed = self.ask(scope, "books.list")
        self.assertEqual((listed["status"], listed["data"]["matching"]), ("clean", 1))
        book = self.ask(scope, "books.get", handle=handle)
        self.assertEqual(book["data"]["fields"]["title"], "Edited")

        with self.write() as db:
            db.set_tags(1, ["Elsewhere"])
        self.assertEqual(self.ask(scope, "books.get", handle=handle)["status"], "stale")
        found = self.ask(scope, "scope.describe")
        self.assertEqual(found["status"], "partial")
        self.assertEqual(found["data"]["left_scope"], 1)

        # Once out, a book stays out.
        with self.write() as db:
            db.set_tags(1, ["Inside"])
        self.assertEqual(self.ask(scope, "books.get", handle=handle)["status"], "stale")

    def test_a_reused_id_is_another_book(self):
        scope = self.scope(ids=[1])
        handle = self.ask(scope, "books.list")["data"]["books"][0]["handle"]
        db = sqlite3.connect(self.db_path)
        db.create_function("title_sort", 1, str)
        db.create_function("uuid4", 0, str)
        with db:
            db.execute("UPDATE books SET uuid = 'other' WHERE id = 1")
        db.close()
        self.assertEqual(self.ask(scope, "books.get", handle=handle)["status"], "stale")
        self.assertEqual(self.ask(scope, "books.list")["data"]["books"], [])

    def test_another_library_in_the_same_place(self):
        scope = self.scope()
        handle = self.ask(scope, "books.list")["data"]["books"][0]["handle"]
        other = self.build("other")
        os.replace(other, self.db_path)
        self.assertEqual(self.ask(scope, "books.get", handle=handle)["status"], "stale")
        # It doesn't come back by itself.
        self.assertEqual(self.ask(scope, "books.list")["status"], "refused")

    def test_a_removed_library(self):
        scope = self.scope()
        os.rename(self.library, self.root / "moved")
        self.assertEqual(self.ask(scope, "books.list")["status"], "stale")


if __name__ == "__main__":
    unittest.main()
