"""The `run versions` verb (#389 consumer): action routing, exit
contracts (0 done, 2 refused, 1 verify-with-defects), and the
library-is-only-read rule over a scratch library. The engine's own
matrix lives in cquarry's test_versionrepo; these tests pin the CLI
surface."""

import argparse
import json
import tempfile
import unittest
from pathlib import Path

from _fixtures import build_library

from cquarry_cli.run_versions import dispatch_versions

EPUB_PAYLOAD = b"original monolith bytes"


def _args(**kw):
    base = dict(
        db=None,
        versions_root=None,
        format=None,
        output=None,
        versions_init=False,
        versions_acquire=None,
        versions_history=None,
        versions_verify=None,
        versions_retention=None,
        versions_diff=None,
        versions_set_role=None,
        versions_restore=None,
        object_format=None,
        role=None,
        note="",
        into=None,
    )
    base.update(kw)
    return argparse.Namespace(**base)


class _VersionsCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        cls.library = cls.root / "Calibre Library"
        cls.library.mkdir()
        cls.db_path = cls.library / "metadata.db"
        build_library(
            cls.db_path,
            [
                {
                    "book_id": 1,
                    "title": "The Monolith",
                    "authors": ("Ann Leckie",),
                    "tags": ("Fic",),
                    "series": None,
                }
            ],
        )
        import sqlite3

        book_dir = cls.library / "The Monolith" / "The Monolith (1)"
        book_dir.mkdir(parents=True, exist_ok=True)
        cls.epub = book_dir / "The Monolith - Ann Leckie.epub.epub"
        cls.epub.write_bytes(EPUB_PAYLOAD)
        con = sqlite3.connect(cls.db_path)
        con.execute(
            "INSERT INTO data (id, book, format, name, uncompressed_size) "
            "VALUES (1, 1, 'EPUB', ?, 'x')",
            ("The Monolith - Ann Leckie.epub",),
        )
        con.commit()
        con.close()
        cls.versions_root = cls.root / "repo"
        if cls.PREINIT:
            from cquarry.versionrepo import initialize_repository

            initialize_repository(cls.versions_root)

    PREINIT = True

    def args(self, **kw):
        kw.setdefault("db", str(self.library))
        kw.setdefault("versions_root", str(self.versions_root))
        return _args(**kw)


class TestInitAction(_VersionsCase):
    PREINIT = False

    def test_init_creates_and_second_init_refuses(self):
        code = dispatch_versions(self.args(versions_init=True))
        self.assertEqual(code, 0)
        self.assertTrue((self.versions_root / "repository.json").is_file())
        code = dispatch_versions(self.args(versions_init=True))
        self.assertEqual(code, 2)

    def test_init_without_root_refuses(self):
        code = dispatch_versions(self.args(versions_init=True, versions_root=None))
        self.assertEqual(code, 2)

    def test_no_action_refuses(self):
        self.assertEqual(dispatch_versions(self.args()), 2)

    def test_root_outside_the_library_is_required(self):
        # --init refuses a root that IS a library: the guard lives in the
        # engine and the verb surfaces it as exit 2.
        occupied = self.root / "fake-library"
        occupied.mkdir()
        (occupied / "metadata.db").write_bytes(b"sqlite")
        code = dispatch_versions(
            self.args(versions_init=True, versions_root=str(occupied / "repo"))
        )
        self.assertEqual(code, 2)


class TestAcquireAndHistory(_VersionsCase):
    def test_acquire_then_history(self):
        before = {v["version_id"] for v in self._history_json()["versions"]}
        code = dispatch_versions(self.args(versions_acquire="1", role="master"))
        self.assertEqual(code, 0)
        code = dispatch_versions(self.args(versions_history="1"))
        self.assertEqual(code, 0)
        payload = self._history_json()
        fresh = [v for v in payload["versions"] if v["version_id"] not in before]
        self.assertEqual(len(fresh), 1)
        self.assertEqual(fresh[0]["role"], "master")
        # the live file is untouched by the acquisition
        self.assertEqual(self.epub.read_bytes(), EPUB_PAYLOAD)

    def test_acquire_json_envelope(self):
        import contextlib
        import io

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = dispatch_versions(
                self.args(versions_acquire="1", role="held", format="json")
            )
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["role"], "held")
        self.assertEqual(payload["book_id"], 1)

    def test_unknown_book_and_missing_format_refuse(self):
        self.assertEqual(dispatch_versions(self.args(versions_acquire="99")), 2)
        self.assertEqual(
            dispatch_versions(self.args(versions_acquire="1", object_format="MOBI")), 2
        )
        self.assertEqual(dispatch_versions(self.args(versions_history="42")), 2)

    def test_missing_root_refuses(self):
        self.assertEqual(
            dispatch_versions(self.args(versions_acquire="1", versions_root=None)),
            2,
        )

    def _history_json(self):
        import contextlib
        import io

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            dispatch_versions(self.args(versions_history="1", format="json"))
        return json.loads(out.getvalue())


class TestVerifyDiffRetentionRestore(_VersionsCase):
    def _acquire_two_versions(self):
        before = {v["version_id"] for v in self._history_json()["versions"]}
        self.assertEqual(
            dispatch_versions(self.args(versions_acquire="1", role="master")), 0
        )
        self.epub.write_bytes(b"repaired monolith bytes")
        self.assertEqual(
            dispatch_versions(self.args(versions_acquire="1", role="held")), 0
        )
        after = {v["version_id"] for v in self._history_json()["versions"]}
        fresh = sorted(after - before)
        self.assertEqual(len(fresh), 2)
        by_id = {v["version_id"]: v for v in self._history_json()["versions"]}
        roles = {by_id[vid]["role"]: vid for vid in fresh}
        return roles["master"], roles["held"]

    def _history_json(self):
        import contextlib
        import io

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            dispatch_versions(self.args(versions_history="1", format="json"))
        return json.loads(out.getvalue())

    def test_verify_passes_then_fails_on_corruption(self):
        before = {v["version_id"] for v in self._history_json()["versions"]}
        self.assertEqual(
            dispatch_versions(self.args(versions_acquire="1", role="master")), 0
        )
        self.assertEqual(dispatch_versions(self.args(versions_verify="__all__")), 0)
        # corrupt THIS version's stored object in place (the class repo
        # may already hold other tests' objects)
        vid = next(
            v["version_id"]
            for v in self._history_json()["versions"]
            if v["version_id"] not in before and v["role"] == "master"
        )
        manifest = json.loads(
            (self.versions_root / "versions" / f"{vid}.json").read_text()
        )
        object_file = self.versions_root / manifest["objects"][0]["storage_ref"]
        object_file.chmod(0o644)  # stored objects land read-only
        original = object_file.read_bytes()
        object_file.write_bytes(b"tampered")
        code = dispatch_versions(self.args(versions_verify="__all__"))
        # put the bytes back: a corrupt object left behind would make the
        # next acquire's verify-before-sharing dedup refuse, which is the
        # engine's own contract
        object_file.write_bytes(original)
        self.assertEqual(code, 1)

    def test_verify_scoped_to_one_book(self):
        self.assertEqual(
            dispatch_versions(self.args(versions_acquire="1", role="master")), 0
        )
        self.assertEqual(dispatch_versions(self.args(versions_verify="1")), 0)
        self.assertEqual(dispatch_versions(self.args(versions_verify="99")), 2)

    def test_diff_reports_the_byte_change(self):
        master_id, held_id = self._acquire_two_versions()
        import contextlib
        import io

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = dispatch_versions(
                self.args(versions_diff=[master_id, held_id], format="json")
            )
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["objects"][0]["status"], "CHANGED-BYTES")

    def test_retention_is_a_dry_run(self):
        self._acquire_two_versions()
        count_before = self._history_json()["count"]
        code = dispatch_versions(self.args(versions_retention="__all__"))
        self.assertEqual(code, 0)
        # nothing was deleted by planning
        self.assertEqual(self._history_json()["count"], count_before)

    def test_set_role_moves_a_held_version_and_refuses_terminal(self):
        master_id, held_id = self._acquire_two_versions()
        self.assertEqual(
            dispatch_versions(
                self.args(versions_set_role=[held_id, "accepted"], note="reviewed")
            ),
            0,
        )
        self.assertEqual(
            dispatch_versions(self.args(versions_set_role=[master_id, "held"])), 2
        )
        self.assertEqual(
            dispatch_versions(self.args(versions_set_role=[held_id, "superb"])),
            2,
        )

    def test_restore_writes_new_files_and_refuses_an_occupied_target(self):
        import hashlib

        master_id, _held_id = self._acquire_two_versions()
        manifest = json.loads(
            (self.versions_root / "versions" / f"{master_id}.json").read_text()
        )
        expected_digest = manifest["objects"][0]["digest"]
        scratch = self.root / "scratch"
        self.assertEqual(
            dispatch_versions(self.args(versions_restore=master_id, into=str(scratch))),
            0,
        )
        written = list(scratch.iterdir())
        self.assertEqual(len(written), 1)
        # digest-verified against the version's own manifest, whatever
        # bytes the shared fixture held at acquisition time
        self.assertEqual(
            hashlib.sha256(written[0].read_bytes()).hexdigest(), expected_digest
        )
        # an occupied target refuses
        self.assertEqual(
            dispatch_versions(self.args(versions_restore=master_id, into=str(scratch))),
            2,
        )


if __name__ == "__main__":
    unittest.main()
