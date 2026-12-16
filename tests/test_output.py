"""Tests for the read surface's output guard (output.py).

The database and its sqlite sidecars are refused as file targets, and
the directory exporters may not write into the library tree: not the
root, not anything inside it, and not a symlink that resolves there
(#93 -- the old exact-equality check let subdirectories through, and
neither side resolved symlinks). A sibling whose name merely shares a
string prefix stays allowed, because the containment test compares path
components, not characters.
"""

import contextlib
import io
import os
import tempfile
import unittest
from unittest import mock

from cquarry_cli.cli import main
from cquarry_cli.output import (
    OutputRefusedError,
    ensure_output_dir,
    open_output,
    refused_target,
)


class _LibraryCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="cquarry_out_")
        self.lib = os.path.join(self._tmp, "Calibre Library")
        os.makedirs(self.lib)
        self.db_path = os.path.join(self.lib, "metadata.db")
        # An on-disk file so symlink targets and sidecar comparisons are
        # real; the guard is path-shaped, not content-shaped.
        open(self.db_path, "w").close()


class TestRefusedTarget(_LibraryCase):
    def test_db_and_sidecars_refused(self):
        self.assertIsNotNone(refused_target(self.db_path, self.db_path))
        for suffix in ("-wal", "-shm", "-journal"):
            self.assertIsNotNone(refused_target(self.db_path + suffix, self.db_path))

    def test_symlink_to_the_db_refused(self):
        # #93: a link that lands on the database refuses exactly like
        # the real file.
        link = os.path.join(self._tmp, "link_to_db")
        os.symlink(self.db_path, link)
        self.assertIsNotNone(refused_target(link, self.db_path))

    def test_symlink_to_a_sidecar_refused(self):
        real = self.db_path + "-wal"
        open(real, "w").close()
        link = os.path.join(self._tmp, "link_to_wal")
        os.symlink(real, link)
        self.assertIsNotNone(refused_target(link, self.db_path))

    def test_unrelated_file_allowed(self):
        self.assertIsNone(
            refused_target(os.path.join(self._tmp, "report.json"), self.db_path)
        )


class TestEnsureOutputDir(_LibraryCase):
    def test_library_root_refused(self):
        with self.assertRaises(OutputRefusedError):
            ensure_output_dir(self.lib, self.db_path)

    def test_existing_subdirectory_refused_and_untouched(self):
        sub = os.path.join(self.lib, "subdir")
        os.makedirs(sub)
        with self.assertRaises(OutputRefusedError):
            ensure_output_dir(sub, self.db_path)

    def test_nonexistent_subdirectory_refused_and_not_created(self):
        # The refusal fires before the makedirs: a refused export must
        # not leave a new folder inside the library.
        sub = os.path.join(self.lib, "subdir")
        with self.assertRaises(OutputRefusedError):
            ensure_output_dir(sub, self.db_path)
        self.assertFalse(os.path.exists(sub))

    def test_nonexistent_nested_subdirectory_refused(self):
        deep = os.path.join(self.lib, "a", "b")
        with self.assertRaises(OutputRefusedError):
            ensure_output_dir(deep, self.db_path)
        self.assertFalse(os.path.exists(deep))

    def test_symlink_to_the_library_refused(self):
        # #93: the link resolves onto the library root, so writing
        # "outside" through it is writing inside.
        link = os.path.join(self._tmp, "sym_to_lib")
        os.symlink(self.lib, link)
        with self.assertRaises(OutputRefusedError):
            ensure_output_dir(link, self.db_path)

    def test_subdirectory_through_a_library_symlink_refused(self):
        link = os.path.join(self._tmp, "sym_to_lib")
        os.symlink(self.lib, link)
        with self.assertRaises(OutputRefusedError):
            ensure_output_dir(os.path.join(link, "sub"), self.db_path)
        self.assertFalse(os.path.exists(os.path.join(self.lib, "sub")))

    def test_sibling_with_shared_prefix_allowed(self):
        # Component containment, not a string prefix: "Calibre
        # Library-export" is not inside "Calibre Library".
        sib = os.path.join(self._tmp, "Calibre Library-export")
        self.assertEqual(ensure_output_dir(sib, self.db_path), sib)
        self.assertTrue(os.path.isdir(sib))

    def test_directory_outside_the_library_allowed(self):
        out = ensure_output_dir(os.path.join(self._tmp, "exports"), self.db_path)
        self.assertTrue(os.path.isdir(out))

    def test_symlinked_output_root_to_an_outside_target_allowed(self):
        # The containment test resolves BOTH sides: a link pointing at a
        # real directory outside the library is a legal target even
        # though its link path does not spell the library prefix.
        real_out = os.path.join(self._tmp, "real_exports")
        os.makedirs(real_out)
        link = os.path.join(self._tmp, "link_out")
        os.symlink(real_out, link)
        ensure_output_dir(link, self.db_path)

    def test_cwd_inside_library_with_default_outdir_refused(self):
        # The directory exporters default outdir cwd-relative ("catalogs",
        # "saved_search_catalogs", "librarything_export"); run from inside
        # the library, that default IS a library subdirectory, so the CLI
        # refuses loudly instead of writing there (#93's default-outdir
        # face). A previously-working invocation breaks here by the
        # issue's demand; the honest door is --outdir outside the
        # library.
        import sqlite3

        from _fixtures import SCHEMA as _SCHEMA

        con = sqlite3.connect(self.db_path)
        con.executescript(_SCHEMA)
        # A wing must exist or the sweep short-circuits ("No virtual
        # libraries defined", exit 0) before the guard runs.
        con.execute(
            "INSERT INTO preferences (key, val) VALUES ('virtual_libraries', ?)",
            ('{"Wing": "title:Anything"}',),
        )
        con.commit()
        con.close()
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("os.getcwd", return_value=self.lib):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = main(["--all-wings", "--db", self.db_path])
        self.assertEqual(code, 2)
        self.assertIn("library directory", err.getvalue())
        self.assertFalse(os.path.exists(os.path.join(self.lib, "catalogs")))


class TestOpenOutputPin(_LibraryCase):
    def test_file_output_refuses_directories_and_non_directory_parents(self):
        for target in (self.lib, os.path.join(self.db_path, "report.json")):
            with self.subTest(target=target):
                with self.assertRaises(OutputRefusedError), open_output(target, None):
                    self.fail("invalid output reached the writer")
                self.assertFalse(os.path.exists(target + ".cquarry-tmp"))

    def test_overlapping_reports_keep_separate_staging_files(self):
        target = os.path.join(self._tmp, "report.json")
        with open_output(target, self.db_path) as (first, _):
            first.write("first")
            with open_output(target, self.db_path) as (second, _):
                second.write("second")
            with open(target) as saved:
                self.assertEqual(saved.read(), "second")
        with open(target) as saved:
            self.assertEqual(saved.read(), "first")
        self.assertEqual(
            sorted(os.listdir(self._tmp)), ["Calibre Library", "report.json"]
        )

    def test_directory_output_refuses_a_regular_file_ancestor(self):
        with self.assertRaises(OutputRefusedError):
            ensure_output_dir(f"{self.db_path}/out", None)

    def test_null_sink_is_written_without_replacement(self):
        sink = os.path.join(self._tmp, "sink")
        with open(sink, "w"):
            pass
        ino = os.stat(sink).st_ino
        with mock.patch.object(os, "devnull", sink):
            with open_output(sink, self.db_path) as (stream, _):
                stream.write("ignored")
        self.assertEqual(os.stat(sink).st_ino, ino)

    def test_file_target_into_the_library_subdir_still_writes(self):
        # Not #93's scope (directory exporters), pinned so a later
        # widening of the guard is a deliberate decision, not an
        # accident: file targets refuse only the db and sidecars today.
        target = os.path.join(self.lib, "sub", "report.json")
        with open_output(target, self.db_path) as (stream, path):
            stream.write("{}")
        self.assertTrue(os.path.exists(target))


if __name__ == "__main__":
    unittest.main()
