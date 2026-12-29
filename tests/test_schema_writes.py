"""Tests for the library-schema writes (--saved-search add/delete/rename).

The verbs ride cquarry 1.24's typed preference writer against a temp
database; the closed-Calibre pgrep guard is stubbed so the suite never
depends on whether the real Calibre happens to be running. The dry run
reads through CalibreDB and must never open the write handle.
"""

import contextlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from cquarry_cli.cli import main

from _fixtures import SCHEMA as _SCHEMA

_SEED_SEARCHES = '{"SciFi Picks": "tags:Fic.SciFi", "Recent": "date:>7d"}'


class _SchemaWriteCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="cquarry_schema_")
        self.addCleanup(self._rm)
        self.db_path = os.path.join(self._tmp, "metadata.db")
        con = sqlite3.connect(self.db_path)
        con.executescript(_SCHEMA)
        con.execute("INSERT INTO books (id,title) VALUES (1, 'One')")
        con.execute(
            "INSERT INTO preferences (key, val) VALUES ('saved_searches', ?)",
            (_SEED_SEARCHES,),
        )
        con.commit()
        con.close()
        pg = mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        pg.start()
        self.addCleanup(pg.stop)

    def _rm(self):
        import shutil

        shutil.rmtree(self._tmp, ignore_errors=True)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err):
            with contextlib.redirect_stdout(out):
                code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def stored(self):
        con = sqlite3.connect(self.db_path)
        try:
            row = con.execute(
                "SELECT val FROM preferences WHERE key = 'saved_searches'"
            ).fetchone()
        finally:
            con.close()
        return row[0] if row else None

    def backups(self):
        return self._tmp + "-backups"


class TestSavedSearchWrites(_SchemaWriteCase):
    def test_schema_preflight_rejects_invalid_targets(self):
        for args, message in [
            (["--saved-search-delete", ""], "empty name"),
            (["--vl-delete", ""], "empty name"),
            (["--saved-search-delete", "Missing"], "no saved search"),
            (["--saved-search-rename", "Missing", "New"], "no saved search"),
            (["--saved-search-rename", "Recent", "SciFi Picks"], "already exists"),
            (
                [
                    "--add-custom-column",
                    "myint",
                    "My Int",
                    "int",
                    "--column-is-multiple",
                ],
                "text and composite",
            ),
            (
                ["--add-custom-column", "reading_index", "Reading Index", "int"],
                "must not end with _index",
            ),
        ]:
            with self.subTest(args=args):
                code, _, err = self.run_cli(*args, "--db", self.db_path)
                self.assertEqual(code, 2)
                self.assertIn(message, err)
        self.assertEqual(self.stored(), _SEED_SEARCHES)

    def test_dry_run_shows_the_plan_and_the_current_set(self):
        code, out, _ = self.run_cli(
            "--saved-search-add", "Fic", "tags:Fic", "--db", self.db_path
        )
        self.assertEqual(code, 0)
        self.assertIn("schema-write plan: add saved search 'Fic'", out)
        self.assertIn("SciFi Picks", out)
        self.assertIn("Dry run", out)
        self.assertEqual(self.stored(), _SEED_SEARCHES)  # untouched

    def test_add_apply_writes_and_readd_is_already_so(self):
        code, out, _ = self.run_cli(
            "--saved-search-add",
            "Fic",
            "tags:Fic",
            "--apply",
            "--backup-dir",
            self.backups(),
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0, out)
        self.assertIn("applied: add saved search 'Fic'", out)
        self.assertIn("Fic", self.stored())
        # The add is an upsert; an identical re-add is honest already-so.
        code, out, _ = self.run_cli(
            "--saved-search-add",
            "Fic",
            "tags:Fic",
            "--apply",
            "--backup-dir",
            self.backups(),
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0, out)
        self.assertIn("already-so", out)

    def test_delete_and_rename_round_trip(self):
        code, out, _ = self.run_cli(
            "--saved-search-rename",
            "Recent",
            "Last Week",
            "--apply",
            "--backup-dir",
            self.backups(),
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0, out)
        self.assertIn("applied: rename saved search 'Recent' -> 'Last Week'", out)
        stored = self.stored()
        self.assertIn("Last Week", stored)
        self.assertNotIn('"Recent"', stored)
        code, out, _ = self.run_cli(
            "--saved-search-delete",
            "Last Week",
            "--apply",
            "--backup-dir",
            self.backups(),
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0, out)
        self.assertNotIn("Last Week", self.stored())

    def test_delete_unknown_is_an_honest_already_so(self):
        code, out, _ = self.run_cli(
            "--saved-search-delete",
            "Nope",
            "--apply",
            "--backup-dir",
            self.backups(),
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0, out)
        self.assertIn("already-so", out)

    def test_rename_onto_existing_name_refuses(self):
        # Upstream's saved_searches add silently overwrites; the cquarry
        # rename refuses, and the refusal is exit 1 (validation class).
        code, _, err = self.run_cli(
            "--saved-search-rename",
            "Recent",
            "SciFi Picks",
            "--apply",
            "--backup-dir",
            self.backups(),
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)

    def test_rename_unknown_old_refuses(self):
        code, _, err = self.run_cli(
            "--saved-search-rename",
            "Nope",
            "Whatever",
            "--apply",
            "--backup-dir",
            self.backups(),
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 1)
        self.assertIn("No saved search named", err)

    def test_combination_with_a_book_verb_refused(self):
        code, _, err = self.run_cli(
            "--saved-search-add",
            "Fic",
            "tags:Fic",
            "--set-title",
            "1",
            "X",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 2)
        self.assertIn("refuse company", err)

    def test_combination_with_a_set_source_refused(self):
        code, _, err = self.run_cli(
            "--saved-search-add",
            "Fic",
            "tags:Fic",
            "--ids",
            "1",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 2)
        self.assertIn("refuse company", err)

    def test_two_saved_search_verbs_refused(self):
        code, _, err = self.run_cli(
            "--saved-search-add",
            "Fic",
            "tags:Fic",
            "--saved-search-delete",
            "Recent",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 2)
        self.assertIn("one schema write per invocation", err)

    def test_apply_demands_backup_dir(self):
        code, _, err = self.run_cli(
            "--saved-search-add", "Fic", "tags:Fic", "--apply", "--db", self.db_path
        )
        self.assertEqual(code, 2)
        self.assertIn("--backup-dir", err)
        self.assertEqual(self.stored(), _SEED_SEARCHES)  # nothing written

    def test_apply_takes_a_timestamped_backup(self):
        code, out, _ = self.run_cli(
            "--saved-search-add",
            "Fic",
            "tags:Fic",
            "--apply",
            "--backup-dir",
            self.backups(),
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0, out)
        import glob

        self.assertTrue(glob.glob(os.path.join(self.backups(), "metadata-*.db")))

    def test_live_calibre_refuses_apply(self):
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=True):
            code, _, err = self.run_cli(
                "--saved-search-add",
                "Fic",
                "tags:Fic",
                "--apply",
                "--backup-dir",
                self.backups(),
                "--db",
                self.db_path,
            )
        self.assertEqual(code, 1)
        self.assertIn("Calibre is running", err)

    def test_add_column_dry_run_plans_and_sets_nothing(self):
        code, out, _ = self.run_cli(
            "--add-custom-column",
            "lcc",
            "LCC",
            "text",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0)
        self.assertIn("create custom column #lcc ('LCC', text)", out)
        self.assertIn("update_all_last_mod_dates_on_start", out)
        con = sqlite3.connect(self.db_path)
        n = con.execute("SELECT COUNT(*) FROM custom_columns").fetchone()[0]
        con.close()
        self.assertEqual(n, 0)

    def test_add_column_apply_creates_it(self):
        code, out, _ = self.run_cli(
            "--add-custom-column",
            "hardcover",
            "Hardcover ID",
            "text",
            "--apply",
            "--backup-dir",
            self.backups(),
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0, out)
        self.assertIn("applied: create custom column #hardcover", out)
        con = sqlite3.connect(self.db_path)
        row = con.execute(
            "SELECT label, name, datatype FROM custom_columns WHERE label = 'hardcover'"
        ).fetchone()
        con.close()
        self.assertEqual(row, ("hardcover", "Hardcover ID", "text"))

    def test_add_column_refuses_bad_label_and_datatype(self):
        code, _, err = self.run_cli(
            "--add-custom-column", "Bad Label", "X", "text", "--db", self.db_path
        )
        self.assertEqual(code, 2)
        self.assertIn("lowercase letters", err)
        code, _, err = self.run_cli(
            "--add-custom-column", "ok", "X", "prose", "--db", self.db_path
        )
        self.assertEqual(code, 2)
        self.assertIn("not a supported datatype", err)

    def test_add_column_duplicate_label_fails_at_apply(self):
        con = sqlite3.connect(self.db_path)
        con.execute(
            "INSERT INTO custom_columns (label, name, datatype, normalized) "
            "VALUES ('taken', 'Taken', 'text', 1)"
        )
        con.commit()
        con.close()
        code, _, err = self.run_cli(
            "--add-custom-column",
            "taken",
            "Again",
            "text",
            "--apply",
            "--backup-dir",
            self.backups(),
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)

    def test_is_multiple_is_an_add_modifier(self):
        code, _, err = self.run_cli(
            "--column-is-multiple",
            "--saved-search-delete",
            "Recent",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 2)
        self.assertIn("modifier of --add-custom-column", err)

    def test_remove_column_dry_run_names_the_purge_semantics(self):
        con = sqlite3.connect(self.db_path)
        con.execute(
            "INSERT INTO custom_columns (label, name, datatype, normalized) "
            "VALUES ('old', 'Old', 'text', 1)"
        )
        con.commit()
        con.close()
        code, out, _ = self.run_cli(
            "--remove-custom-column", "old", "--db", self.db_path
        )
        self.assertEqual(code, 0)
        self.assertIn("mark_for_delete", out)
        self.assertIn("Column today: #old", out)

    def test_remove_column_apply_flags_it(self):
        con = sqlite3.connect(self.db_path)
        con.execute(
            "INSERT INTO custom_columns (label, name, datatype, normalized) "
            "VALUES ('old', 'Old', 'text', 1)"
        )
        con.commit()
        con.close()
        code, out, _ = self.run_cli(
            "--remove-custom-column",
            "old",
            "--apply",
            "--backup-dir",
            self.backups(),
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0, out)
        con = sqlite3.connect(self.db_path)
        flagged = con.execute(
            "SELECT mark_for_delete FROM custom_columns WHERE label = 'old'"
        ).fetchone()[0]
        con.close()
        self.assertEqual(flagged, 1)

    def test_remove_unknown_column_refused(self):
        code, _, err = self.run_cli(
            "--remove-custom-column", "nope", "--db", self.db_path
        )
        self.assertEqual(code, 2)
        self.assertIn("no custom column named", err)

    def test_blank_remove_column_fails_argument_validation(self):
        code, _, err = self.run_cli(
            "--remove-custom-column", "  ", "--db", self.db_path
        )
        self.assertEqual(code, 2)
        self.assertIn("empty name", err)

    def test_forbidden_labels_refused_at_both_doors(self):
        for flag, argv in (
            ("--add-custom-column", ["reading_status", "Status", "text"]),
            ("--remove-custom-column", ["date_read"]),
        ):
            code, _, err = self.run_cli(flag, *argv, "--db", self.db_path)
            self.assertEqual(code, 2, flag)
            self.assertIn("NON-NEGOTIABLES", err)

    def test_restrict_refuses_the_combination(self):
        code, _, err = self.run_cli(
            "--restrict",
            "tags:1",
            "--saved-search-add",
            "Fic",
            "tags:Fic",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 2)
        self.assertIn("--restrict", err)


class TestSchemaWriteArms(_SchemaWriteCase):
    """The arms the first pass missed: empty-string refusals, the
    batch-verb combination guard (the silent-drop class), a successful
    is_multiple create, and the lock arm."""

    def test_empty_name_or_expression_refused(self):
        for argv in (
            ("--saved-search-add", "", "tags:Fic"),
            ("--saved-search-add", "Fic", "  "),
            ("--saved-search-delete", " "),
            ("--saved-search-rename", "Recent", ""),
        ):
            code, _, err = self.run_cli(*argv, "--db", self.db_path)
            self.assertEqual(code, 2, argv)
            self.assertIn("empty", err)

    def test_batch_verb_company_refused_not_silently_dropped(self):
        # The silent-drop class: a schema verb beside a --batch-* flag used
        # to run the schema write, exit 0, and quietly ignore the batch
        # flag, so the user believed the tag landed.
        code, _, err = self.run_cli(
            "--saved-search-add",
            "Fic",
            "tags:Fic",
            "--batch-add-tag",
            "Curated",
            "--ids",
            "1",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 2)
        self.assertIn("refuse company", err)
        self.assertEqual(self.stored(), _SEED_SEARCHES)

    def test_clear_rating_bool_dest_company_refused(self):
        code, _, err = self.run_cli(
            "--saved-search-add",
            "Fic",
            "tags:Fic",
            "--batch-clear-tags",
            "--ids",
            "1",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 2)
        self.assertIn("refuse company", err)

    def test_add_column_with_is_multiple_creates_it(self):
        code, out, _ = self.run_cli(
            "--add-custom-column",
            "audiences",
            "Audiences",
            "text",
            "--column-is-multiple",
            "--apply",
            "--backup-dir",
            self.backups(),
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0, out)
        con = sqlite3.connect(self.db_path)
        row = con.execute(
            "SELECT is_multiple FROM custom_columns WHERE label = 'audiences'"
        ).fetchone()
        con.close()
        self.assertEqual(row, (1,))

    def test_lock_error_maps_to_exit_one(self):
        import sqlite3 as s3

        with mock.patch(
            "cquarry.write.WritableCalibreDB.saved_search_add",
            side_effect=s3.OperationalError("database is locked"),
        ):
            code, _, err = self.run_cli(
                "--saved-search-add",
                "Fic",
                "tags:Fic",
                "--apply",
                "--backup-dir",
                self.backups(),
                "--db",
                self.db_path,
            )
        self.assertEqual(code, 1)
        self.assertIn("write lock", err)


class TestSliceDSchemaVerbs(_SchemaWriteCase):
    """The slice-D schema verbs (issue #186): --set-column-meta,
    --user-category-add/remove, --grouped-term-add/remove, over the
    engine's typed preference writer."""

    def setUp(self):
        super().setUp()
        import tempfile as _tf

        self._bak = _tf.mkdtemp(prefix="cquarry_schema_bak_")
        self.addCleanup(lambda: __import__("shutil").rmtree(self._bak, True))

    def _pref(self, key):
        import json as _json

        con = sqlite3.connect(self.db_path)
        try:
            row = con.execute(
                "SELECT val FROM preferences WHERE key = ?", (key,)
            ).fetchone()
        finally:
            con.close()
        return _json.loads(row[0]) if row else None

    def _make_column(self):
        import tempfile as _tf

        # A SIBLING dir: the harness's db lives inside self._tmp (the
        # library), so the backup rail needs a target outside it.
        bak = _tf.mkdtemp(prefix="cquarry_schema_bak_")
        self.addCleanup(lambda: __import__("shutil").rmtree(bak, True))
        code, _, err = self.run_cli(
            "--add-custom-column",
            "shelf",
            "Shelf",
            "text",
            "--apply",
            "--backup-dir",
            bak,
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0, err)

    def test_set_column_meta_updates_name_and_editable(self):
        self._make_column()
        code, out, _err = self.run_cli(
            "--set-column-meta",
            "shelf",
            "--meta-name",
            "Shelf Name",
            "--meta-editable",
            "no",
            "--apply",
            "--backup-dir",
            self._bak,
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0, out)
        con = sqlite3.connect(self.db_path)
        try:
            row = con.execute(
                "SELECT name, editable FROM custom_columns WHERE label = 'shelf'"
            ).fetchone()
        finally:
            con.close()
        self.assertEqual(row, ("Shelf Name", 0))

    def test_set_column_meta_doors(self):
        self._make_column()
        # Missing column: exit 2 at the dry run.
        code, _, err = self.run_cli(
            "--set-column-meta", "nosuch", "--meta-name", "X", "--db", self.db_path
        )
        self.assertEqual(code, 2)
        self.assertIn("nothing to update", err)
        # No modifier: exit 2.
        code, _, err = self.run_cli("--set-column-meta", "shelf", "--db", self.db_path)
        self.assertEqual(code, 2)
        self.assertIn("--meta-name", err)
        # Bad JSON: exit 2.
        code, _, err = self.run_cli(
            "--set-column-meta",
            "shelf",
            "--meta-display",
            "not json",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 2)
        self.assertIn("not valid JSON", err)
        # A NON-NEGOTIABLES label: exit 2 at the door.
        code, _, err = self.run_cli(
            "--set-column-meta",
            "date_read",
            "--meta-name",
            "X",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 2)
        self.assertIn("banned", err)

    def test_user_category_add_remove(self):
        code, out, _err = self.run_cli(
            "--user-category-add",
            "My Shelf",
            "--user-category-member",
            "tags:drill@tags",
            "--apply",
            "--backup-dir",
            self._bak,
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0, out)
        cats = self._pref("user_categories")
        self.assertEqual(cats["My Shelf"], [["tags:drill", "tags"]])
        # A second add of the same name is already-so.
        code, out, _err = self.run_cli(
            "--user-category-add",
            "My Shelf",
            "--user-category-member",
            "tags:other@tags",
            "--apply",
            "--backup-dir",
            self._bak,
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0)
        self.assertIn("already-so", out)
        self.assertEqual(
            self._pref("user_categories")["My Shelf"], [["tags:drill", "tags"]]
        )
        # Remove.
        code, out, _err = self.run_cli(
            "--user-category-remove",
            "My Shelf",
            "--apply",
            "--backup-dir",
            self._bak,
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0, out)
        self.assertNotIn("My Shelf", self._pref("user_categories"))
        # Unknown removal: exit 2 at the dry run.
        code, _, err = self.run_cli(
            "--user-category-remove", "My Shelf", "--db", self.db_path
        )
        self.assertEqual(code, 2)
        self.assertIn("nothing to remove", err)

    def test_grouped_term_add_remove(self):
        code, out, _err = self.run_cli(
            "--grouped-term-add",
            "genre",
            "tags,#audience",
            "--apply",
            "--backup-dir",
            self._bak,
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0, out)
        self.assertEqual(
            self._pref("grouped_search_terms")["genre"], ["tags", "#audience"]
        )
        code, _, err = self.run_cli(
            "--grouped-term-remove", "nosuch", "--db", self.db_path
        )
        self.assertEqual(code, 2)
        self.assertIn("nothing to remove", err)
        code, out, _err = self.run_cli(
            "--grouped-term-remove",
            "genre",
            "--apply",
            "--backup-dir",
            self._bak,
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0, out)
        self.assertNotIn("genre", self._pref("grouped_search_terms"))


class TestHierarchyWrites(_SchemaWriteCase):
    """Issue #242: --hierarchy-add, --hierarchy-remove, and
    --hierarchy-separator over the two categories preference rows
    (cquarry 2.12.0's separator vocabulary)."""

    def prefs(self):
        con = sqlite3.connect(self.db_path)
        try:
            rows = dict(
                con.execute(
                    "SELECT key, val FROM preferences WHERE key IN "
                    "('categories_using_hierarchy', 'categories_hierarchy_separators')"
                )
            )
        finally:
            con.close()
        return (
            json.loads(rows.get("categories_using_hierarchy") or "[]"),
            json.loads(rows.get("categories_hierarchy_separators") or "{}"),
        )

    def apply(self, *argv):
        return self.run_cli(
            *argv, "--apply", "--backup-dir", self.backups(), "--db", self.db_path
        )

    def test_separator_dry_run_plans_and_sets_nothing(self):
        code, out, err = self.run_cli(
            "--hierarchy-separator", "tags", " / ", "--db", self.db_path
        )
        self.assertEqual(code, 0, err)
        self.assertIn(
            "schema-write plan: set the 'tags' hierarchy separator to ' / '", out
        )
        self.assertIn("Hierarchical categories now: (none).", out)
        self.assertIn("Dry run", out)
        self.assertEqual(self.prefs(), ([], {}))

    def test_separator_apply_lists_the_category_and_sets_it(self):
        code, out, err = self.apply("--hierarchy-separator", "tags", " / ")
        self.assertEqual(code, 0, err)
        self.assertIn("applied: set the 'tags' hierarchy separator to ' / '.", out)
        self.assertEqual(self.prefs(), (["tags"], {"tags": " / "}))
        # A dry run reports the repeat as already-so.
        code, out, _ = self.run_cli(
            "--hierarchy-separator", "tags", " / ", "--db", self.db_path
        )
        self.assertIn("Hierarchical categories now: tags (' / ').", out)
        self.assertIn("'tags' already uses ' / '.", out)

    def test_default_separator_is_the_unlisted_state(self):
        self.apply("--hierarchy-separator", "tags", " > ")
        self.assertEqual(self.prefs(), (["tags"], {"tags": " > "}))

        def set_default():
            code, out, err = self.apply("--hierarchy-separator", "tags", ".")
            self.assertEqual(code, 0, err)
            return out

        # Calibre's reader drops a default-valued entry, so "." clears it.
        set_default()
        self.assertEqual(self.prefs(), (["tags"], {}))
        self.assertIn("already-so", set_default())

    def test_add_then_remove_round_trip(self):
        code, out, err = self.apply("--hierarchy-add", "#genre")
        self.assertEqual(code, 0, err)
        self.assertIn("applied: treat '#genre' as a hierarchical category.", out)
        self.assertEqual(self.prefs(), (["#genre"], {}))
        code, out, _ = self.run_cli("--hierarchy-add", "#genre", "--db", self.db_path)
        self.assertIn("Hierarchical categories now: #genre ('.').", out)
        self.assertIn("'#genre' is already hierarchical.", out)
        self.assertIn("already-so", self.apply("--hierarchy-add", "#genre")[1])
        code, out, err = self.apply("--hierarchy-remove", "#genre")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.prefs(), ([], {}))

    def test_remove_drops_the_separator_entry_too(self):
        self.apply("--hierarchy-separator", "series", "|")
        self.assertEqual(self.prefs(), (["series"], {"series": "|"}))
        code, out, err = self.apply("--hierarchy-remove", "series")
        self.assertEqual(code, 0, err)
        self.assertIn(
            "applied: stop treating 'series' as a hierarchical category.", out
        )
        self.assertEqual(self.prefs(), ([], {}))

    def test_preflight_refusals(self):
        for args, message in [
            (["--hierarchy-separator", "tags", "::"], "is not a hierarchy separator"),
            (["--hierarchy-separator", "tags", ":"], "' / '"),
            (["--hierarchy-add", " "], "empty name"),
            (["--hierarchy-remove", "tags"], "no hierarchical category named 'tags'"),
            (
                ["--hierarchy-add", "tags", "--hierarchy-remove", "tags"],
                "one schema write per invocation",
            ),
            (["--hierarchy-add", "tags", "--set-title", "1", "X"], "refuse company"),
        ]:
            with self.subTest(args=args):
                code, _, err = self.run_cli(*args, "--db", self.db_path)
                self.assertEqual(code, 2)
                self.assertIn(message, err)
        self.assertEqual(self.prefs(), ([], {}))

    def test_apply_demands_backup_dir(self):
        code, _, err = self.run_cli(
            "--hierarchy-add", "tags", "--apply", "--db", self.db_path
        )
        self.assertEqual(code, 2)
        self.assertIn("--backup-dir", err)
        self.assertEqual(self.prefs(), ([], {}))

    def test_remove_of_an_unknown_category_refuses_at_apply_too(self):
        # The apply door refuses like its dry run does (the vl_delete
        # precedent, exit 1), never a silent already-so.
        code, out, err = self.apply("--hierarchy-remove", "tags")
        self.assertEqual(code, 1)
        self.assertIn("no hierarchical category named 'tags'; nothing to remove", err)
        self.assertNotIn("already-so", out)
        self.assertEqual(self.prefs(), ([], {}))

    def _plant(self, key, raw):
        con = sqlite3.connect(self.db_path)
        try:
            con.execute(
                "INSERT OR REPLACE INTO preferences (key, val) VALUES (?, ?)",
                (key, raw),
            )
            con.commit()
        finally:
            con.close()

    def _stored(self, key):
        con = sqlite3.connect(self.db_path)
        try:
            return con.execute(
                "SELECT val FROM preferences WHERE key = ?", (key,)
            ).fetchone()
        finally:
            con.close()

    def test_a_malformed_using_row_is_refused_and_never_rewritten(self):
        # A stored string iterates as one category per character. Reading
        # it that way and applying would write the expansion back, so
        # every hierarchy verb refuses the row at both doors.
        self._plant("categories_using_hierarchy", '"tags"')
        for argv in (
            ["--hierarchy-add", "series"],
            ["--hierarchy-remove", "tags"],
            ["--hierarchy-separator", "tags", "|"],
        ):
            with self.subTest(argv=argv):
                code, _, err = self.run_cli(*argv, "--db", self.db_path)
                self.assertEqual(code, 1)
                self.assertIn(
                    "categories_using_hierarchy preference is not a list of "
                    "category names (found str); the hierarchy verbs refuse to "
                    "guess",
                    err,
                )
                code, _, err = self.apply(*argv)
                self.assertEqual(code, 1)
                self.assertIn("refuse to guess", err)
        self.assertEqual(self._stored("categories_using_hierarchy"), ('"tags"',))
        self.assertIsNone(self._stored("categories_hierarchy_separators"))

    def test_a_malformed_separators_row_is_refused_and_never_rewritten(self):
        self._plant("categories_hierarchy_separators", '["tags", "."]')
        for argv in (
            ["--hierarchy-add", "tags"],
            ["--hierarchy-remove", "tags"],
            ["--hierarchy-separator", "series", "|"],
        ):
            with self.subTest(argv=argv):
                code, _, err = self.run_cli(*argv, "--db", self.db_path)
                self.assertEqual(code, 1)
                self.assertIn(
                    "categories_hierarchy_separators preference is not a "
                    "category-to-separator map (found list)",
                    err,
                )
                code, _, err = self.apply(*argv)
                self.assertEqual(code, 1)
                self.assertIn("refuse to guess", err)
        self.assertEqual(
            self._stored("categories_hierarchy_separators"), ('["tags", "."]',)
        )
        self.assertIsNone(self._stored("categories_using_hierarchy"))


if __name__ == "__main__":
    unittest.main()
