"""Issue pins for 5.3.0: virtual libraries can be inspected, compared,
managed and browsed (#369, #370, #371, #372)."""

import contextlib
import csv
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cquarry.db import CalibreDB

from _fixtures import build_library

from cquarry_cli import cli, tui
from cquarry_cli.cli_parser import build_parser
from cquarry_cli.modes.virtual import vl_search

_ODD = 'A (B) "C" D\\E'
_VLS = {
    "Fiction": "tags:=Fic",
    "Space": "tags:=Space",
    "Space Fic": 'vl:"Fiction" and vl:Space',
    "Nothing": "tags:=Zilch",
    _ODD: "tags:=Odd",
}
_PREFS = ("virt_libs_order", "virt_libs_hidden", "virtual_lib_on_startup")
_PARSER = build_parser()


class _VLCase(unittest.TestCase):
    vls = _VLS
    books = 12

    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(tmp)
        self.library = self.root / "Library"
        self.library.mkdir()
        self.db = self.library / "metadata.db"
        build_library(self.db, self.rows())
        self.set_prefs(
            virtual_libraries=self.vls,
            saved_searches={"sf": "vl:Space and tags:=Fic"},
            virt_libs_order=["Space", "Fiction"],
            virt_libs_hidden=["Nothing"],
            virtual_lib_on_startup="Space",
        )
        self.enterContext(mock.patch.object(cli, "build_parser", return_value=_PARSER))
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )

    def rows(self):
        # 1-5 Fic, odd ids Space, 9 Odd
        return [
            {
                "book_id": n,
                "title": f"Book {n:02}",
                "authors": ("Ann Leckie",),
                "tags": tuple(
                    tag
                    for tag, holds in (
                        ("Fic", n < 6),
                        ("Space", n % 2),
                        ("Odd", n == 9),
                    )
                    if holds
                ),
            }
            for n in range(1, self.books + 1)
        ]

    def set_prefs(self, **prefs):
        with contextlib.closing(sqlite3.connect(self.db)) as con, con:
            con.executemany(
                "INSERT OR REPLACE INTO preferences (key, val) VALUES (?, ?)",
                [(key, json.dumps(value)) for key, value in prefs.items()],
            )

    def pref(self, key):
        with contextlib.closing(sqlite3.connect(self.db)) as con:
            row = con.execute(
                "SELECT val FROM preferences WHERE key = ?", (key,)
            ).fetchone()
        return json.loads(row[0]) if row else None

    def cli(self, *argv, stdin=""):
        out, err = io.StringIO(), io.StringIO()
        with (
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
            mock.patch("sys.stdin", io.StringIO(stdin)),
        ):
            try:
                code = cli.main(["--db", str(self.library), *map(str, argv)])
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def json(self, *argv, code=0):
        rc, out, err = self.cli(*argv, "--format", "json")
        self.assertEqual(rc, code, err)
        return json.loads(out)

    def apply(self, *argv, code=0, stdin=""):
        rc, out, err = self.cli(
            *argv, "--apply", "--backup-dir", self.root / "bak", stdin=stdin
        )
        self.assertEqual(rc, code, out + err)
        return out + err


class TestListing(_VLCase):
    """#369: the listing shows state, and one library can be inspected."""

    def test_the_alias_lists_every_library_with_its_state(self):
        wings = self.json("--list-all-vls")["wings"]
        self.assertEqual([w["name"] for w in wings], sorted(_VLS))
        by_name = {w["name"]: w for w in wings}
        self.assertEqual(by_name["Nothing"]["status"], "empty")
        self.assertTrue(by_name["Nothing"]["hidden"])
        self.assertTrue(by_name["Space"]["startup"])
        self.assertEqual(self.json("--wings")["wings"], wings)

    def test_a_broken_definition_is_reported_not_raised(self):
        self.set_prefs(virtual_libraries=_VLS | {"Bad": "vl:Gone", "Loop": "vl:Loop"})
        wings = {w["name"]: w for w in self.json("--wings")["wings"]}
        for name in ("Bad", "Loop"):
            self.assertEqual(wings[name]["status"], "invalid")
            self.assertIsNone(wings[name]["book_count"])
            self.assertTrue(wings[name]["error"])
        self.assertIn("Bad: (error resolving", self.cli("--wings")[1])

    def test_order_visibility_and_expressions(self):
        def names(*flags):
            return [w["name"] for w in self.json("--wings", *flags)["wings"]]

        self.assertEqual(names("--vl-sort", "sidebar")[:2], ["Space", "Fiction"])
        self.assertEqual(names("--counts"), names("--vl-sort", "sidebar"))
        self.assertEqual(names("--vl-sort", "count")[:2], ["Space", "Fiction"])
        self.assertNotIn("Nothing", names("--vl-visible"))
        text = self.cli("--wings", "--vl-expressions")[1]
        self.assertIn("Nothing: 0 books [hidden]", text)
        self.assertIn("tags:=Zilch", text)

    def test_no_libraries(self):
        self.set_prefs(virtual_libraries={})
        self.assertIn("No virtual libraries", self.cli("--wings")[1])
        self.assertIn("No virtual libraries", self.cli("--vl-report")[1])
        self.assertEqual(self.json("--vl-report")["wings"], [])
        self.assertEqual(self.cli("--vl-info", "Space")[0], 1)

    def test_info_names_references_and_books(self):
        info = self.json("--vl-info", '"space"')
        self.assertEqual(info["name"], "Space")
        self.assertEqual(info["book_ids"], [1, 3, 5, 7, 9, 11])
        self.assertEqual(
            info["used_by"],
            [{"kind": "search", "name": "sf"}, {"kind": "vl", "name": "Space Fic"}],
        )
        self.assertNotIn("summary", info)
        self.assertEqual(
            self.json("--vl-info", "Space", "--vl-summary")["summary"]["tags"]["Fic"], 3
        )
        scoped = self.json("--vl-info", "Space", "--restrict", "tags:=Fic")
        self.assertEqual((scoped["book_count"], scoped["scope_books"]), (3, 5))

    def test_info_says_why_a_library_is_invalid(self):
        self.set_prefs(virtual_libraries=_VLS | {"Bad": "vl:Gone"})
        info = self.json("--vl-info", "Bad", code=1)
        self.assertEqual(info["missing"], [{"kind": "vl", "name": "Gone"}])
        self.assertIsNone(info["book_ids"])
        rc, _, err = self.cli("--vl-info", "Nope")
        self.assertEqual(rc, 1)
        self.assertIn("Unknown virtual library: 'Nope'", err)

    def test_the_printed_search_selects_the_library(self):
        with CalibreDB(str(self.db)) as db:
            for name in _VLS:
                with self.subTest(name=name):
                    self.assertEqual(db.search(vl_search(name)), db.resolve_vl(name))

    def test_the_book_dossier_lists_its_libraries(self):
        self.assertEqual(
            self.json("--book", 1)[0]["virtual_libraries"],
            ["Fiction", "Space", "Space Fic"],
        )
        self.assertIn(
            "Virtual libraries: Fiction, Space, Space Fic", self.cli("--book", 1)[1]
        )
        self.assertNotIn("Virtual libraries", self.cli("--book", 12)[1])


class TestReport(_VLCase):
    """#370: coverage, combinations and comparison."""

    def test_counts_agree_with_the_definitions(self):
        report = self.json("--vl-report", "Fiction", "Space")
        self.assertEqual(
            report["coverage"],
            {
                "covered": 8,
                "fraction": 8 / 12,
                "lower_bound": False,
                "unassigned": 4,
                "exactly_one": 5,
                "multiple": 3,
            },
        )
        self.assertEqual(report["unassigned_ids"], [6, 8, 10, 12])
        self.assertEqual(
            report["pairs"],
            [
                {
                    "left": "Fiction",
                    "right": "Space",
                    "shared": 3,
                    "left_only": 2,
                    "right_only": 3,
                    "union": 8,
                    "jaccard": 3 / 8,
                }
            ],
        )

    def test_exclusion_and_containment(self):
        self.set_prefs(virtual_libraries=_VLS | {"Same": "tags:Fic"})
        report = self.json("--vl-report", "--vl-exclude", _ODD, "nothing")
        self.assertEqual(report["excluded"], [_ODD, "Nothing"])
        self.assertEqual(report["identical"], [{"names": ["Fiction", "Same"]}])
        self.assertIn({"inner": "Space Fic", "outer": "Space"}, report["contained"])

    def test_an_invalid_library_leaves_partition_counts_unknown(self):
        self.set_prefs(virtual_libraries=_VLS | {"Bad": "vl:Gone"})
        report = self.json("--vl-report", code=1)
        self.assertFalse(report["complete"])
        self.assertTrue(report["coverage"]["lower_bound"])
        for key in ("unassigned", "exactly_one", "multiple"):
            self.assertIsNone(report["coverage"][key])
        self.assertIsNone(report["groups"])
        self.assertIsNone(report["unassigned_ids"])
        self.assertIn("at least 8", self.cli("--vl-report")[1])
        rc, out, err = self.cli("--vl-report", "Bad", "Space", "--vl-group", "Space")
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("'Bad'", err)

    def test_an_exact_group_is_the_search_it_prints(self):
        for members in (["Space"], ["Space", "Fiction"], []):
            with self.subTest(members=members):
                group = self.json(
                    "--vl-report", "Space", "Fiction", "--vl-group", *members
                )
                with CalibreDB(str(self.db)) as db:
                    self.assertEqual(
                        group["book_ids"], sorted(db.search(group["search"]))
                    )
                self.assertTrue(group["book_ids"])

    def test_restrict_and_csv(self):
        rc, out, _ = self.cli(
            "--vl-report", "Space", "--restrict", "tags:=Fic", "--format", "csv"
        )
        self.assertEqual(rc, 0)
        row = next(csv.DictReader(io.StringIO(out)))
        self.assertEqual((row["book_count"], row["scope_books"]), ("3", "5"))

    def test_text_reports_go_to_a_file(self):
        for argv in (("--vl-report",), ("--vl-compare", "Space", "Fiction")):
            path = self.root / "report.txt"
            rc, out, err = self.cli(*argv, "--output", path)
            self.assertEqual((rc, out), (0, ""), err)
            self.assertEqual(path.read_text(), self.cli(*argv)[1])

    def test_compare_partitions_the_union(self):
        result = self.json("--vl-compare", "Space", "Fiction")
        self.assertEqual(
            result["book_ids"],
            {"both": [1, 3, 5], "left_only": [7, 9, 11], "right_only": [2, 4]},
        )
        with CalibreDB(str(self.db)) as db:
            for key, search in result["searches"].items():
                self.assertEqual(sorted(db.search(search)), result["book_ids"][key])
        self.assertEqual(self.cli("--vl-compare", "Space", "space")[0], 2)

    def test_pairs_past_the_limit_are_named_not_dropped(self):
        report = self.json(
            "--vl-report", "Space", "Fiction", "Nothing", "--vl-max-pairs", 2
        )
        self.assertIsNone(report["pairs"])
        self.assertEqual((report["pairs_total"], report["pairs_limit"]), (3, 2))
        self.assertTrue(report["complete"])
        text = self.cli("--vl-report", "--vl-max-pairs", 2)[1]
        self.assertIn("Pairs not compared: 10 is over the limit of 2", text)
        self.assertEqual(self.cli("--vl-report", "--vl-max-pairs", -1)[0], 2)

    def test_modifiers_need_their_mode(self):
        for argv in (
            ("--stats", "--vl-group"),
            ("--wings", "--vl-summary"),
            ("--vl-info", "Space", "--vl-exclude", "Fiction"),
            ("--vl-report", "--vl-sort", "name"),
        ):
            with self.subTest(argv=argv):
                self.assertEqual(self.cli(*argv)[0], 2)
        self.assertEqual(self.cli("--vl-report", "--stats")[0], 2)


class TestManyOverlaps(_VLCase):
    vls = {f"V{n:02}": "id:>0" for n in range(40)}

    def test_forty_libraries_over_every_book(self):
        # Every subset of 40 would be 2^40 combinations per book.
        report = self.json("--vl-report")
        self.assertEqual(len(report["groups"]), 1)
        self.assertEqual(report["coverage"]["multiple"], self.books)
        self.assertEqual(report["pairs_total"], 780)
        self.assertIsNone(report["pairs"])


class TestManagement(_VLCase):
    """#371: definitions and layout change under the write rails."""

    def changes(self, *argv):
        return self.json(*argv)["changes"]

    def snapshot(self):
        return self.db.read_bytes()

    def test_every_verb_is_a_dry_run_by_default(self):
        exported = self.root / "vls.json"
        self.assertEqual(self.cli("--vl-export", "--output", exported)[0], 0)
        before = self.snapshot()
        for argv in (
            ("--vl-edit", "Space", "tags:=Fic"),
            ("--vl-delete", "Nothing", _ODD),
            ("--vl-rename", "Space", "Cosmos"),
            ("--vl-hide", "Space"),
            ("--vl-unhide", "Nothing"),
            ("--vl-order", "Nothing"),
            ("--vl-startup", "Fiction"),
            ("--vl-startup-clear",),
            ("--vl-layout-reset",),
            ("--vl-import", exported),
        ):
            with self.subTest(argv=argv):
                rc, out, err = self.cli(*argv)
                self.assertEqual(rc, 0, err)
                self.assertIn("Dry run", out)
                self.assertEqual(self.cli(*argv, "--apply")[0], 2)
        self.assertEqual(self.snapshot(), before)

    def test_edit_reports_membership_and_keeps_the_stored_name(self):
        change = self.changes("--vl-edit", "SPACE", "tags:=Odd")
        self.assertEqual(change["membership"][0]["removed_ids"], [1, 3, 5, 7, 11])
        self.assertEqual(change["used_by"], ["search:sf", "vl:Space Fic"])
        self.apply("--vl-edit", "SPACE", "tags:=Odd")
        self.assertEqual(self.pref("virtual_libraries")["Space"], "tags:=Odd")
        self.assertEqual(self.cli("--vl-edit", "Nope", "tags:x")[0], 2)

    def test_one_broken_library_does_not_block_repairing_another(self):
        self.set_prefs(virtual_libraries=_VLS | {"B1": "vl:Gone", "B2": "vl:Lost"})
        self.apply("--vl-edit", "B1", "vl:Space")
        self.assertEqual(self.pref("virtual_libraries")["B1"], "vl:Space")

    def test_rename_updates_what_refers_to_it(self):
        self.apply("--vl-rename", "Space", "Cosmos")
        self.assertIn('vl:"Cosmos"', self.pref("virtual_libraries")["Space Fic"])
        self.assertIn('vl:"Cosmos"', self.pref("saved_searches")["sf"])
        self.assertEqual(self.pref("virtual_lib_on_startup"), "Cosmos")
        self.assertEqual(self.json("--vl-info", "Space Fic")["book_ids"], [1, 3, 5])
        self.assertEqual(self.cli("--vl-rename", "Cosmos", "fiction")[0], 2)

    def test_a_name_ending_in_a_quote_can_still_be_renamed_and_deleted(self):
        name = 'The "A"'
        self.set_prefs(
            virtual_libraries=_VLS | {name: "tags:=Odd"},
            virt_libs_hidden=["Nothing", name],
        )
        self.assertIn(name, self.cli("--vl-rename", name, "Plain")[1])
        self.apply("--vl-rename", name, "Plain")
        self.assertEqual(self.pref("virt_libs_hidden"), ["Nothing", "Plain"])
        self.apply("--vl-rename", "Plain", name)
        self.apply("--vl-delete", name, "Nothing", code=2)
        self.apply("--vl-delete", name)
        self.assertEqual(self.pref("virtual_libraries"), _VLS)

    def test_delete_refuses_while_referenced(self):
        before = self.snapshot()
        out = self.apply("--vl-delete", "Fiction", "Nothing", code=1)
        self.assertIn("still used by virtual library 'Space Fic'", out)
        self.assertEqual(self.snapshot(), before)
        self.apply("--vl-delete", "Fiction", "Space Fic")
        self.assertEqual(
            set(self.pref("virtual_libraries")), {"Space", "Nothing", _ODD}
        )
        with CalibreDB(str(self.db)) as db:
            self.assertEqual(db.count_books(), self.books)

    def test_layout_verbs_leave_the_rest_alone(self):
        self.apply("--vl-hide", "space", "Fiction")
        self.assertEqual(self.pref("virt_libs_hidden"), ["Nothing", "Fiction", "Space"])
        self.apply("--vl-unhide", "Nothing")
        self.assertEqual(self.pref("virt_libs_hidden"), ["Fiction", "Space"])
        self.apply("--vl-order", "Nothing")
        self.assertEqual(self.pref("virt_libs_order"), ["Nothing", "Space", "Fiction"])
        self.apply("--vl-startup", "fiction")
        self.assertEqual(self.pref("virtual_lib_on_startup"), "Fiction")
        self.assertIn("already-so", self.apply("--vl-startup", "Fiction"))
        self.apply("--vl-layout-reset")
        self.assertEqual(self.pref("virt_libs_hidden"), [])
        self.assertEqual(self.pref("virtual_lib_on_startup"), "")
        self.assertEqual(self.pref("virtual_libraries"), _VLS)

    def test_order_keeps_the_dictionary_form(self):
        self.set_prefs(virt_libs_order={"Space": 0, "Fiction": 1})
        self.apply("--vl-order", "Fiction")
        self.assertEqual(self.pref("virt_libs_order"), {"Fiction": 0, "Space": 1})

    def test_export_and_import_round_trip(self):
        exported = self.root / "vls.json"
        self.cli("--vl-export", "--output", exported)
        self.apply("--vl-delete", "Nothing")
        self.apply("--vl-layout-reset")
        self.apply("--vl-import", exported)
        self.assertEqual(self.pref("virtual_libraries"), _VLS)
        self.assertEqual(self.pref("virt_libs_hidden"), ["Nothing"])
        self.assertEqual(self.pref("virtual_lib_on_startup"), "Space")
        self.assertEqual(self.cli("--vl-export", "--restrict", "id:1")[0], 2)

    def test_import_conflicts_and_replace(self):
        data = json.dumps(
            {
                "schema_version": 1,
                "definitions": [{"name": "Nothing", "expression": "id:12"}],
            }
        )
        before = self.snapshot()
        self.assertIn("Conflicting", self.apply("--vl-import", "-", stdin=data, code=1))
        self.assertEqual(self.snapshot(), before)
        self.apply("--vl-import", "-", "--vl-conflict", "keep", stdin=data)
        self.assertEqual(self.pref("virtual_libraries"), _VLS)
        self.apply("--vl-import", "-", "--vl-conflict", "overwrite", stdin=data)
        self.assertEqual(self.pref("virtual_libraries")["Nothing"], "id:12")
        # Replacing would strand the saved search that uses Space.
        self.apply("--vl-import", "-", "--vl-mode", "replace", stdin=data, code=1)
        self.set_prefs(saved_searches={})
        self.apply("--vl-import", "-", "--vl-mode", "replace", stdin=data)
        self.assertEqual(self.pref("virtual_libraries"), {"Nothing": "id:12"})

    def test_a_batch_file_applies_whole_or_not_at_all(self):
        batch = {
            "schema_version": 1,
            "rename": {"Space": "Cosmos"},
            "delete": ["Nothing"],
            "definitions": [{"name": "New", "expression": "vl:Cosmos"}],
        }
        bad = batch | {"definitions": [{"name": "New", "expression": "vl:Gone"}]}
        before = self.snapshot()
        self.apply("--vl-import", "-", stdin=json.dumps(bad), code=1)
        self.assertEqual(self.snapshot(), before)
        self.apply("--vl-import", "-", stdin=json.dumps(batch))
        self.assertEqual(
            set(self.pref("virtual_libraries")),
            {"Fiction", "Cosmos", "Space Fic", _ODD, "New"},
        )
        only = {"schema_version": 1, "delete": ["New"]}
        self.apply("--vl-import", "-", stdin=json.dumps(only))
        self.assertNotIn("New", self.pref("virtual_libraries"))

    def test_a_malformed_file_is_a_usage_error(self):
        for data in (
            "not json",
            "[]",
            "{}",
            '{"schema_version": 2, "definitions": []}',
            '{"schema_version": 1, "definitions": [], "extra": 1}',
            '{"schema_version": 1, "rename": ["a"]}',
            '{"schema_version": 1, "delete": "a"}',
        ):
            with self.subTest(data=data):
                self.assertEqual(self.cli("--vl-import", "-", stdin=data)[0], 2)
        self.assertEqual(self.cli("--vl-import", self.root / "none.json")[0], 2)

    def test_a_reviewed_plan_id_must_still_hold(self):
        argv = ("--vl-edit", "Fiction", "tags:=Fic or tags:=Odd")
        plan = self.changes(*argv)["plan_id"]
        rename = ("--vl-rename", "Space", "Cosmos")
        rename_plan = self.changes(*rename)["plan_id"]
        self.assertEqual(plan, self.changes(*argv)["plan_id"])
        with contextlib.closing(sqlite3.connect(self.db)) as con, con:
            con.execute("DELETE FROM books_tags_link WHERE book IN (1, 9)")
        before = self.snapshot()
        for verb, expected in ((argv, plan), (rename, rename_plan)):
            out = self.apply(*verb, "--vl-expect", expected, code=1)
            self.assertIn("changed since plan", out)
            self.assertEqual(self.snapshot(), before)
        self.apply(*argv, "--vl-expect", self.changes(*argv)["plan_id"])

    def test_a_blank_plan_id_is_refused(self):
        # 5.13.1 (#435): it used to skip the comparison and write.
        before = self.snapshot()
        for blank in ("", "  "):
            for argv in (
                ("--vl-edit", "Fiction", "tags:=Odd"),
                ("--vl-rename", "Space", "Cosmos"),
            ):
                with self.subTest(blank=blank, argv=argv):
                    self.assertEqual(self.cli(*argv, "--vl-expect", blank)[0], 2)
                    out = self.apply(*argv, "--vl-expect", blank, code=2)
                    self.assertIn("--vl-expect is blank", out)
                    self.assertEqual(self.snapshot(), before)

    def test_a_deeply_nested_import_is_a_usage_error(self):
        path = self.root / "deep.json"
        path.write_text("[" * 200_000, encoding="utf-8")
        code, _out, err = self.cli("--vl-import", path)
        self.assertEqual(code, 2)
        self.assertIn("nested too deeply", err)

    def test_the_receipt_carries_the_change_and_backup(self):
        rc, out, err = self.cli(
            "--vl-hide", "Space", "--apply", "--backup-dir", self.root / "bak",
            "--format", "json",
        )  # fmt: skip
        self.assertEqual(rc, 0, err)
        receipt = json.loads(out)
        self.assertEqual(receipt["status"], "applied")
        self.assertEqual(receipt["changes"]["layout"][0]["key"], "virt_libs_hidden")
        self.assertTrue(Path(receipt["backup"]).is_file())

    def test_preview_runs_the_same_change(self):
        before = self.snapshot()
        payload = self.json("--vl-rename", "Space", "Cosmos", "--preview")
        self.assertEqual(payload["preview"][0]["status"], "applied")
        self.assertIn("virtual_libraries", payload["plan"]["preferences"])
        self.assertEqual(self.snapshot(), before)


class TestWorkspace(_VLCase):
    """#372: the TUI works inside one virtual library."""

    def drive(self, *picks, asks=(), book=()):
        """Run the action with scripted menu picks; labels resolve by prefix."""
        self.menus, self.reports = [], []
        script = iter(picks)

        def select(title, sections, default=None, **_):
            self.menus.append((title, default))
            want = next(script)
            if want is None:
                return None
            for si, (_, labels) in enumerate(sections):
                for ii, label in enumerate(labels):
                    if label.startswith(want):
                        return (si, ii)
            raise AssertionError(f"{want!r} not offered in {sections}")

        def capture(title, action):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                action()
            self.reports.append((title, out.getvalue()))

        before = self.db.read_bytes()
        with (
            CalibreDB(str(self.db)) as db,
            mock.patch.object(tui, "tui_select", side_effect=select),
            mock.patch.object(tui, "run_with_capture", side_effect=capture),
            mock.patch.object(tui, "ask", side_effect=list(asks)),
            mock.patch.object(tui, "prompt_int", side_effect=list(book)),
            mock.patch.object(tui, "session_screen", return_value=None),
            mock.patch.object(tui, "_notify") as self.notify,
        ):
            tui._action_wings(db, str(self.db))
        self.assertEqual(self.db.read_bytes(), before)
        self.assertIsNone(next(script, None))

    def test_reports_and_menus_name_the_scope(self):
        self.drive("Space  ", "Statistics", "Series", "Health", "Facets", "Clear")
        self.assertIn("whole library: 12", self.menus[0][0])
        for title, _ in self.menus[1:]:
            self.assertIn("Space: 6 of 12 books", title)
        for title, _ in self.reports:
            self.assertIn("[Space: 6 of 12 books]", title)
        self.assertIn("6 books", self.reports[0][1])

    def test_search_and_browse_stay_inside(self):
        self.drive(
            "Space  ", "Search", "Browse", "Clear",
            asks=["tags:=Fic"], book=[9, 2],
        )  # fmt: skip
        self.assertIn("Book 05", self.reports[0][1])
        self.assertNotIn("Book 02", self.reports[0][1])
        self.assertIn("Book 09", self.reports[1][1])
        self.assertEqual(len(self.reports), 2)
        self.notify.assert_called_once_with("No book with ID 2.")

    def test_switching_keeps_the_menu_position(self):
        self.drive("Space  ", "Facets", "Change", "Fiction", "Clear")
        self.assertEqual(self.menus[3][1], (0, 0))
        self.assertIn("Fiction: 5 of 12", self.menus[4][0])
        self.assertEqual(self.menus[4][1], (0, 4))

    def test_backing_out_and_a_cancelled_search(self):
        self.drive("Space  ", "Search", None, None, asks=[""])
        self.assertEqual(self.reports, [])

    def test_empty_hidden_and_invalid_are_told_apart(self):
        self.set_prefs(virtual_libraries=_VLS | {"Bad": "vl:Gone"})
        self.drive("Nothing  (empty, hidden)", "Browse", None, "Bad", None)
        self.assertIn("is empty", self.notify.call_args.args[0])
        self.assertEqual(self.reports[0][0], "Bad: invalid definition")
        self.assertIn("Gone", self.reports[0][1])
        self.assertIn("whole library", self.menus[-1][0])

    def test_compare_and_coverage(self):
        self.drive("Coverage", "Space  ", "Compare", "Fiction", "Clear")
        self.assertIn("In several", self.reports[0][1])
        self.assertIn("3 shared", self.reports[1][1])

    def test_no_libraries(self):
        self.set_prefs(virtual_libraries={})
        self.drive()
        self.notify.assert_called_once_with("No virtual libraries defined.")


if __name__ == "__main__":
    unittest.main()
