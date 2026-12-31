"""The cross-tool qualification lane (#391 vertical slice): the
INSTALLED release artifacts driven end to end over a synthetic
library -- the version-retention chain (`run versions` over cquarry
3.12.0's versionrepo), the EPUB quality sweep (bindery's rubric,
including the absent-tool fault injection), and the reviewed split
handoff (bindery plan draft/check/split) -- with the library itself
proven untouched by digest at every read-only step.

This suite is deliberately OPTIONAL (#391): it skips, naming the
missing surface, when the installed tool combination is absent, and
the CI `qualification` job pins the released artifacts (latest PyPI
calibrequarry + bindery-cli) rather than this PR's wheel -- promotion
to a release gate is a later, deliberate step. Paths carry Unicode
and spaces per #391's path contract. There is NO non-CLI step: the
synthetic EPUB enters through `run add --title --authors` (the
overrides carry the row when ebook-meta is absent), and the human
approval step of the split handoff is performed as the contract
demands it: by editing the plan's per-boundary approval by hand.
"""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

# The frontend's console script is named `cquarry` (the engine ships no
# CLI executable; this is calibrequarry's own entry point).
CALIBREQUARRY = shutil.which("cquarry")
BINDERY = shutil.which("bindery")

_EPUB_XML = (
    '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml">'
    "<head><title>t</title></head><body>"
    "<h1>Chapter One</h1><p>opening text</p>"
    "<h2>Section A</h2><p>more text follows here</p>"
    "<h2>Section B</h2><p>and still more text</p>"
    "</body></html>"
)
_OPF_XML = (
    '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" '
    'version="3.0" unique-identifier="id"><metadata '
    'xmlns:dc="http://purl.org/dc/elements/1.1/">'
    "<dc:title>Synthetic Qualification Book</dc:title>"
    "<dc:creator>Q. Author</dc:creator>"
    '<dc:identifier id="id">urn:uuid:qualification-1</dc:identifier>'
    "<dc:language>en</dc:language></metadata>"
    '<manifest><item id="c1" href="c1.xhtml" '
    'media-type="application/xhtml+xml"/></manifest>'
    '<spine><itemref idref="c1"/></spine></package>'
)


def _run(argv, env=None):
    # The qualification drives the INSTALLED artifacts: the subprocess
    # never inherits a PYTHONPATH that could redirect its imports to a
    # source tree (the fault-injection call passes its own env; it
    # receives the same sanitation).
    environment = {k: v for k, v in (env or os.environ).items() if k != "PYTHONPATH"}
    return subprocess.run(
        argv,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=180,
        check=False,
        env=environment,
    )


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@unittest.skipUnless(
    CALIBREQUARRY,
    "the installed calibrequarry CLI is required "
    "(pip install calibrequarry; the suite drives release artifacts)",
)
@unittest.skipUnless(
    BINDERY,
    "the installed bindery CLI is required "
    "(pip install bindery-cli; the suite drives release artifacts)",
)
class TestQualificationSlice(unittest.TestCase):
    """One synthetic publication through the composed workflow: add,
    retain, grade, review-split -- the library's database digest held
    constant across every read-only stage."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        # Unicode + spaces in every path, per #391's path contract
        cls.root = Path(cls._tmp.name) / "Bibliothèque Démo"
        cls.root.mkdir(parents=True)
        cls.library = cls.root / "Calibre Library"
        cls.versions_root = cls.root / "Version Repo"
        cls.backup_dir = cls.root / "backups"

        guard = subprocess.run(["pgrep", "^calibre"], capture_output=True)
        if guard.returncode == 0:
            raise unittest.SkipTest(
                "Calibre is running; the write-gated setup verbs refuse "
                "by contract, so the qualification cannot set up"
            )

        cls.epub = cls._build_synthetic_epub()
        proc = _run(
            [
                CALIBREQUARRY,
                "run",
                "create-library",
                "--target",
                str(cls.library),
                "--apply",
            ]
        )
        assert proc.returncode == 0, proc.stderr or proc.stdout
        proc = _run(
            [
                CALIBREQUARRY,
                "run",
                "add",
                str(cls.epub),
                "--title",
                "Synthetic Qualification Book",
                "--authors",
                "Q. Author",
                "--apply",
                "--backup-dir",
                str(cls.backup_dir),
                "--db",
                str(cls.library),
            ]
        )
        assert proc.returncode == 0, proc.stderr or proc.stdout
        cls.epub_digest = _sha(cls.epub)
        cls.db_digest = cls._db_sha()
        # the fresh library's first import is book id 1; every later
        # stage names this id and would fail loudly if it differed
        cls.book_id = 1

    # -- helpers ---------------------------------------------------------

    @classmethod
    def _db_sha(cls):
        return _sha(cls.library / "metadata.db")

    @classmethod
    def _build_synthetic_epub(cls):
        target = cls.root / "staging" / "Synthetic Qualification Book.epub"
        target.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(target, "w") as archive:
            archive.writestr(
                "META-INF/container.xml",
                '<?xml version="1.0"?><container '
                'xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
                'version="1.0"><rootfiles><rootfile full-path="OEBPS/'
                'content.opf" media-type="application/oebps-package+xml"/>'
                "</rootfiles></container>",
            )
            archive.writestr("OEBPS/content.opf", _OPF_XML)
            archive.writestr("OEBPS/c1.xhtml", _EPUB_XML)
        return target

    def setUp(self):
        # a fresh repository root per test: the version repository
        # accumulates by design, and each stage asserts its own chain
        TestQualificationSlice._root_counter += 1
        self._test_repo = self.root / f"Version Repo {self._root_counter}"

    _root_counter = 0

    def _versions(self, *argv, fmt=None):
        command = [
            CALIBREQUARRY,
            "--db",
            str(self.library),
            "run",
            "versions",
            "--versions-root",
            str(self._test_repo),
            *argv,
        ]
        if fmt:
            command += ["--format", "json"]
        proc = _run(command)
        return proc

    def _assert_library_untouched(self):
        self.assertEqual(
            self._db_sha(),
            self.db_digest,
            "metadata.db changed during a read-only stage",
        )

    # -- the composed workflow ---------------------------------------------

    def test_1_init_and_acquire_bind_the_exact_bytes(self):
        proc = self._versions("--init")
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        proc = self._versions(
            "--acquire", str(self.book_id), "--role", "master", fmt="json"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["role"], "master")
        self.assertEqual(payload["digest"], _sha(self.epub))
        self.assertEqual(payload["size"], self.epub.stat().st_size)
        self._assert_library_untouched()

    def test_2_history_verify_and_retention_never_delete(self):
        self._versions("--init")
        self._versions("--acquire", str(self.book_id), "--role", "master")
        proc = self._versions("--history", str(self.book_id), fmt="json")
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["count"], 1)

        proc = self._versions("--verify", fmt="json")
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertTrue(json.loads(proc.stdout)["valid"])

        proc = self._versions("--retention", fmt="json")
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        plan = json.loads(proc.stdout)
        self.assertEqual(len(plan["versions"]), 1)
        self.assertGreater(plan["reclaimable_bytes_if_pruned"], 0)

        proc = self._versions("--history", str(self.book_id), fmt="json")
        self.assertEqual(json.loads(proc.stdout)["count"], 1)
        self._assert_library_untouched()

    def test_3_role_history_records_the_review_move(self):
        self._versions("--init")
        self._versions("--acquire", str(self.book_id), "--role", "held")
        self._versions("--acquire", str(self.book_id), "--role", "master")
        proc = self._versions("--history", str(self.book_id), fmt="json")
        versions = json.loads(proc.stdout)["versions"]
        held_id = next(v["version_id"] for v in versions if v["role"] == "held")
        master_id = next(v["version_id"] for v in versions if v["role"] == "master")
        proc = self._versions(
            "--set-role", held_id, "accepted", "--note", "qualification review"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        # master is terminal: the move refuses outright
        proc = self._versions("--set-role", master_id, "held")
        self.assertEqual(proc.returncode, 2)
        self._assert_library_untouched()

    def test_4_restore_writes_new_digest_verified_files(self):
        self._versions("--init")
        self._versions("--acquire", str(self.book_id), "--role", "master")
        proc = self._versions("--history", str(self.book_id), fmt="json")
        version_id = json.loads(proc.stdout)["versions"][0]["version_id"]
        target = self.root / "Restored Copy"
        proc = self._versions("--restore", version_id, "--into", str(target))
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        written = list(target.iterdir())
        self.assertEqual(len(written), 1)
        self.assertEqual(_sha(written[0]), _sha(self.epub))
        self._assert_library_untouched()

    def test_5_quality_sweep_grades_and_absent_bindery_is_explicit(self):
        proc = _run(
            [
                CALIBREQUARRY,
                "--db",
                str(self.library),
                "--epub-quality",
                "--format",
                "json",
            ]
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["bindery_available"])
        row = payload["books"][0]
        self.assertEqual(row["id"], self.book_id)
        self.assertEqual(row["status"], "graded")
        self.assertTrue(row.get("rubric_version"))
        self._assert_library_untouched()

        # fault injection: a PATH without bindery degrades every row to
        # an explicit unavailable, never a clean grade. The frontend
        # launches by ABSOLUTE path, so dropping the uv-bin directory
        # (bindery's home) cannot hide the frontend itself.
        bindery_dir = str(Path(BINDERY).parent)
        stripped = dict(os.environ)
        stripped["PATH"] = ":".join(
            entry
            for entry in stripped["PATH"].split(":")
            if os.path.realpath(entry) != os.path.realpath(bindery_dir)
        )
        self.assertIsNone(shutil.which("bindery", path=stripped["PATH"]))
        proc = _run(
            [
                CALIBREQUARRY,
                "--db",
                str(self.library),
                "--epub-quality",
                "--epub-quality-refresh",
                "--format",
                "json",
            ],
            env=stripped,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["bindery_available"])
        self.assertEqual(payload["books"][0]["status"], "unavailable")

    def test_6_reviewed_split_handoff_protects_the_library(self):
        # the CQ-authored handoff (draft -> approve -> check -> split),
        # executed here the way the verb instructs: by hand
        doc = "OEBPS/c1.xhtml"
        plan_path = self.root / "handoff plan.json"
        proc = _run(
            [
                BINDERY,
                "plan",
                "draft",
                str(self.epub),
                "--doc",
                doc,
                "--reviewer",
                "qualification",
                "--json",
                str(plan_path),
            ]
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        boundaries = plan["splits"][0]["boundaries"]
        self.assertGreater(len(boundaries), 0)
        # the human approval: every boundary, by hand, no approve-all
        for boundary in boundaries:
            boundary["approved"] = True
            boundary["approver"] = "qualification"
        plan_path.write_text(json.dumps(plan, indent=1), encoding="utf-8")

        candidate = self.root / "candidates" / "synthetic-split.epub"
        candidate.parent.mkdir(parents=True, exist_ok=True)
        proc = _run([BINDERY, "plan", "check", str(plan_path), str(self.epub)])
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        proc = _run(
            [
                BINDERY,
                "split",
                "--plan",
                str(plan_path),
                str(self.epub),
                "--output",
                str(candidate),
            ]
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertTrue(candidate.is_file())
        # the source's bytes and the library's database are untouched
        self.assertEqual(_sha(self.epub), self.epub_digest)
        self._assert_library_untouched()

    def test_7_unapproved_split_refuses_and_writes_nothing(self):
        plan_path = self.root / "unapproved plan.json"
        proc = _run(
            [
                BINDERY,
                "plan",
                "draft",
                str(self.epub),
                "--doc",
                "OEBPS/c1.xhtml",
                "--json",
                str(plan_path),
            ]
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        candidate = self.root / "candidates" / "never-written.epub"
        proc = _run(
            [
                BINDERY,
                "split",
                "--plan",
                str(plan_path),
                str(self.epub),
                "--output",
                str(candidate),
            ]
        )
        self.assertEqual(proc.returncode, 1)
        self.assertFalse(candidate.is_file())


if __name__ == "__main__":
    unittest.main()
