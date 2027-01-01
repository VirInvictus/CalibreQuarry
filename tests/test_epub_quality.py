"""The EPUB technical-quality report (#374 core): cache keying by
content digest, the bindery bridge's explicit unavailability, and the
worst-first ordering. Bindery itself is stubbed at subprocess level."""

import contextlib
import csv
import hashlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cquarry_cli.modes.epub_quality import (
    CACHE_SCHEMA_VERSION,
    _bindery_quality,
    _cache_lookup,
    _cache_store,
)


class TestCacheKeying(unittest.TestCase):
    def test_store_and_lookup_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            report = {"grade": "B", "score": 82.0, "rubric_version": 1}
            _cache_store(cache, "a" * 64, report)
            hit = _cache_lookup(cache, "a" * 64, None)
            self.assertIsNotNone(hit)
            self.assertEqual(hit["grade"], "B")

    def test_different_digest_misses(self):
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            _cache_store(cache, "a" * 64, {"grade": "B"})
            self.assertIsNone(_cache_lookup(cache, "b" * 64, None))

    def test_rubric_version_bump_invalidates(self):
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            _cache_store(cache, "a" * 64, {"grade": "B", "rubric_version": 1})
            self.assertIsNone(_cache_lookup(cache, "a" * 64, 2))
            self.assertIsNotNone(_cache_lookup(cache, "a" * 64, 1))

    def test_corrupt_cache_entry_misses(self):
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            cache.mkdir(parents=True, exist_ok=True)
            (cache / ("c" * 64 + ".json")).write_text("not json", encoding="utf-8")
            self.assertIsNone(_cache_lookup(cache, "c" * 64, None))

    def test_foreign_schema_version_misses(self):
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            entry = {"cache_schema_version": 999, "content_sha256": "d" * 64}
            cache.mkdir(parents=True, exist_ok=True)
            (cache / ("d" * 64 + ".json")).write_text(
                json.dumps(entry), encoding="utf-8"
            )
            self.assertIsNone(_cache_lookup(cache, "d" * 64, None))

    def test_schema_version_is_current(self):
        self.assertEqual(CACHE_SCHEMA_VERSION, 1)

    def test_non_utf8_cache_entry_misses(self):
        # #523: a torn write can leave cache bytes no UTF-8 reader
        # accepts; the entry is a cache miss, never a crashed report.
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            cache.mkdir(parents=True, exist_ok=True)
            (cache / ("e" * 64 + ".json")).write_bytes(b'{"grade": "\xff\xfe"}')
            self.assertIsNone(_cache_lookup(cache, "e" * 64, None))


class TestRobustness(unittest.TestCase):
    """#523: damaged inputs degrade to report rows and early refusals."""

    def test_negative_limit_refuses_before_the_sweep(self):
        from cquarry_cli.modes.epub_quality import show_epub_quality

        with tempfile.TemporaryDirectory() as td:
            epub = _build_epub(Path(td) / "a.epub", ["c1.xhtml"])
            db = _FakeDB([_book(1)], {(1, "EPUB"): str(epub)}, td)
            with (
                mock.patch.object(
                    subprocess, "run", side_effect=AssertionError("no sweep")
                ),
                mock.patch(
                    "cquarry_cli.modes.epub_quality.sha256_file",
                    side_effect=AssertionError("no hashing"),
                ),
            ):
                code = show_epub_quality(db, limit=-1, bindery_binary="bindery-stub")
        self.assertEqual(code, 2)
        self.assertFalse((Path(td) / ".cq-quality-cache").exists())

    def test_negative_offset_refuses_before_the_sweep(self):
        from cquarry_cli.modes.epub_quality import show_epub_quality

        with tempfile.TemporaryDirectory() as td:
            epub = _build_epub(Path(td) / "a.epub", ["c1.xhtml"])
            db = _FakeDB([_book(1)], {(1, "EPUB"): str(epub)}, td)
            with (
                mock.patch.object(
                    subprocess, "run", side_effect=AssertionError("no sweep")
                ),
                mock.patch(
                    "cquarry_cli.modes.epub_quality.sha256_file",
                    side_effect=AssertionError("no hashing"),
                ),
            ):
                code = show_epub_quality(db, offset=-2, bindery_binary="bindery-stub")
        self.assertEqual(code, 2)

    def test_an_unreadable_epub_degrades_to_unknown(self):
        from cquarry_cli.modes.epub_quality import show_epub_quality

        with tempfile.TemporaryDirectory() as td:
            epub = _build_epub(Path(td) / "a.epub", ["c1.xhtml"])
            db = _FakeDB([_book(1)], {(1, "EPUB"): str(epub)}, td)
            with (
                mock.patch(
                    "cquarry_cli.modes.epub_quality.sha256_file",
                    side_effect=PermissionError("locked"),
                ),
                mock.patch.object(
                    subprocess, "run", side_effect=AssertionError("no bindery")
                ),
            ):
                code = show_epub_quality(
                    db,
                    fmt="json",
                    output=str(Path(td) / "out.json"),
                    bindery_binary="bindery-stub",
                )
            self.assertEqual(code, 0)
            row = json.loads((Path(td) / "out.json").read_text(encoding="utf-8"))[
                "books"
            ][0]
        self.assertEqual(row["status"], "unknown")
        self.assertIn("could not read EPUB", row["reason"])

    def test_plan_refuses_an_unreadable_epub(self):
        from cquarry_cli.modes.epub_quality import plan_epub_split

        with tempfile.TemporaryDirectory() as td:
            epub = _build_epub(Path(td) / "a.epub", ["c1.xhtml"])
            db = _FakeDB([_book(1)], {(1, "EPUB"): str(epub)}, td)
            with mock.patch(
                "cquarry_cli.modes.epub_quality.sha256_file",
                side_effect=OSError("disk gone"),
            ):
                code = plan_epub_split(db, book_id=1)
        self.assertEqual(code, 2)

    def _draft(
        self,
        *,
        version="bindery 1.47.8",
        boundaries=3,
        skipped=0,
        text_out=None,
    ):
        import contextlib
        import io
        import json as _json

        from cquarry_cli.modes.epub_quality import plan_epub_split

        def fake_run(cmd, **kwargs):
            if "--version" in cmd:
                return mock.Mock(returncode=0, stdout=version + "\n", stderr="")
            out = Path(cmd[cmd.index("--json") + 1])
            out.parent.mkdir(parents=True, exist_ok=True)
            plan = {
                "splits": [{"boundaries": [{"offset": i} for i in range(boundaries)]}],
                "nested_headings_skipped": skipped,
            }
            out.write_text(_json.dumps(plan))
            return mock.Mock(returncode=0, stdout="", stderr="")

        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        epub = _build_epub(Path(td.name) / "a.epub", ["c1.xhtml"])
        db = _FakeDB([_book(1)], {(1, "EPUB"): str(epub)}, td.name)
        out = io.StringIO()
        with (
            # CI carries no bindery binary: the which probe points at the
            # stub so these tests exercise the faked draft everywhere,
            # never the real PATH (the suite's binary-env rule).
            mock.patch(
                "cquarry_cli.modes.epub_quality.shutil.which",
                return_value="bindery-stub",
            ),
            mock.patch.object(subprocess, "run", side_effect=fake_run),
            contextlib.redirect_stdout(out),
        ):
            code = plan_epub_split(db, book_id=1)
        return code, out.getvalue()

    def test_the_plan_refuses_a_bindery_below_the_1477_floor(self):
        # Issue #545: a draft from before bindery-cli #368 loses links
        # between the new files, breaks markup at headings inside a
        # <div>, and drops the opf: prefix; the verb refuses with the
        # upgrade line instead of baking those losses into the handoff.
        code, out = self._draft(version="bindery 1.47.6")
        self.assertEqual(code, 2)
        self.assertIn("needs 1.47.7+", out)
        self.assertIn("uv tool upgrade bindery-cli", out)

    def test_the_plan_reports_boundaries_and_skipped_headings(self):
        code, out = self._draft(boundaries=3, skipped=2)
        self.assertEqual(code, 0)
        self.assertIn("3 boundary(ies) drafted", out)
        self.assertIn("2 heading(s) left out", out)

    def test_an_empty_plan_says_so_plainly(self):
        # The none-case (#545): no review steps for a plan that holds no
        # boundaries; the skipped count is still named.
        code, out = self._draft(boundaries=0, skipped=1)
        self.assertEqual(code, 0)
        self.assertIn("holds no boundaries", out)
        self.assertIn("1 heading(s) were left out", out)
        self.assertNotIn("boundary(ies) drafted", out)
        self.assertNotIn("bindery plan check", out)


class TestBinderyBridge(unittest.TestCase):
    def test_missing_binary_is_explicit_unavailable(self):
        with tempfile.TemporaryDirectory() as td:
            epub = Path(td) / "a.epub"
            epub.write_bytes(b"x")
            report, reason = _bindery_quality(epub, "bindery-not-on-path-xyz")
        self.assertIsNone(report)
        self.assertTrue(reason and "unavailable" in reason)

    def test_timeout_is_explicit_unavailable(self):
        with tempfile.TemporaryDirectory() as td:
            epub = Path(td) / "a.epub"
            epub.write_bytes(b"x")
            with mock.patch.object(
                subprocess,
                "run",
                side_effect=subprocess.TimeoutExpired(cmd="bindery", timeout=1),
            ):
                report, reason = _bindery_quality(epub, "bindery")
        self.assertIsNone(report)
        self.assertTrue("unavailable" in reason)

    def test_torn_envelope_is_explicit_unavailable(self):
        # The same degradation _cache_lookup carries (#523): a torn or
        # non-UTF-8 quality envelope is unavailable, never a crash.
        with tempfile.TemporaryDirectory() as td:
            epub = Path(td) / "a.epub"
            epub.write_bytes(b"x")
            out_file = Path(td) / "quality.json"

            def fake_run(cmd, **kwargs):
                out_file.write_bytes(b'{"grade": "\xff"}')
                return mock.Mock(returncode=0)

            with mock.patch.object(subprocess, "run", side_effect=fake_run):
                report, reason = _bindery_quality(epub, "bindery")
        self.assertIsNone(report)
        self.assertIn("unavailable", reason)

    def test_valid_report_passes_through(self):
        with tempfile.TemporaryDirectory() as td:
            epub = Path(td) / "a.epub"
            epub.write_bytes(b"x")
            out_file = Path(td) / "quality.json"
            out_file.write_text(
                json.dumps({"grade": {"grade": "A", "score": 95.0}}), encoding="utf-8"
            )

            def fake_run(cmd, **kwargs):
                Path(cmd[cmd.index("--json") + 1]).write_text(
                    json.dumps({"grade": {"grade": "A", "score": 95.0}}),
                    encoding="utf-8",
                )
                return subprocess.CompletedProcess(cmd, 0)

            with mock.patch.object(subprocess, "run", side_effect=fake_run):
                report, reason = _bindery_quality(epub, "bindery")
        self.assertIsNone(reason)
        self.assertEqual(report["grade"], "A")


CONTAINER_XML = (
    '<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:'
    'xmlns:container" version="1.0"><rootfiles><rootfile full-path="OEBPS/'
    'content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
    "</container>"
)

OPF_TEMPLATE = (
    '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" '
    'version="3.0" unique-identifier="id"><metadata/><manifest>{items}'
    "</manifest><spine>{spine}</spine></package>"
)


def _build_epub(path: Path, docs: list[str]) -> Path:
    """A synthetic two-entry EPUB: container, OPF, and one stub doc per
    spine entry (never a real book)."""
    import zipfile

    items = "".join(
        f'<item id="d{n}" href="{name}" media-type="application/xhtml+xml"/>'
        for n, name in enumerate(docs)
    )
    spine = "".join(f'<itemref idref="d{n}"/>' for n in range(len(docs)))
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("META-INF/container.xml", CONTAINER_XML)
        archive.writestr(
            "OEBPS/content.opf", OPF_TEMPLATE.format(items=items, spine=spine)
        )
        for n, name in enumerate(docs):
            archive.writestr(f"OEBPS/{name}", "<html><body><p>x</p></body></html>")
    return path


class _FakeDB:
    """Just the surfaces the quality modes touch."""

    def __init__(self, books, formats, root):
        self._books = books
        self._formats = formats
        self.db_path = str(Path(root) / "metadata.db")

    def get_all_books(self):
        return self._books

    def get_format_path(self, book_id, fmt, verify=True):
        found = self._formats.get((book_id, fmt))
        if found is None:
            raise ValueError("no such format")
        return found

    def get_book(self, book_id):
        return next((b for b in self._books if b["id"] == book_id), None)

    def get_formats_bulk(self, book_ids):
        return {
            book: {fmt: {"path": path}}
            for (book, fmt), path in self._formats.items()
            if book in book_ids
        }


def _book(book_id, title="T", formats=("EPUB",)):
    return {
        "id": book_id,
        "title": title,
        "authors": ["Author"],
        "formats": list(formats),
    }


class TestMonolithSurfacing(unittest.TestCase):
    def test_monolith_evidence_marks_the_row(self):
        from cquarry_cli.modes.epub_quality import show_epub_quality

        with tempfile.TemporaryDirectory() as td:
            epub = _build_epub(Path(td) / "a.epub", ["c1.xhtml"])
            db = _FakeDB([_book(1)], {(1, "EPUB"): str(epub)}, td)
            report = {
                "grade": "B",
                "score": 82.0,
                "profile": "reflowable",
                "confidence": 0.9,
                "rubric_version": 1,
                "dimensions": {
                    "structure": {
                        "score": 60.0,
                        "known": True,
                        "evidence": ["monolithic", "no-chapter-structure"],
                        "reasons": ["largest document holds 90000 visible chars"],
                        "fatal": False,
                    }
                },
                "recommendations": ["manual review: monolith"],
            }
            with (
                mock.patch.object(
                    subprocess,
                    "run",
                    side_effect=AssertionError("no subprocess in tests"),
                ),
                mock.patch(
                    "cquarry_cli.modes.epub_quality._bindery_quality",
                    return_value=(report, None),
                ),
            ):
                code = show_epub_quality(
                    db,
                    fmt="json",
                    output=str(Path(td) / "out.json"),
                    bindery_binary="bindery-stub",
                )
            self.assertEqual(code, 0)
            payload = json.loads((Path(td) / "out.json").read_text(encoding="utf-8"))
        row = payload["books"][0]
        self.assertTrue(row["suspected_monolith"])
        self.assertEqual(row["monolith_evidence"], ["monolithic"])
        self.assertEqual(
            row["dimensions"]["structure"]["reasons"],
            ["largest document holds 90000 visible chars"],
        )
        self.assertEqual(payload["grade_distribution"], {"B": 1})

    def test_clean_report_carries_no_monolith_marker(self):
        from cquarry_cli.modes.epub_quality import show_epub_quality

        with tempfile.TemporaryDirectory() as td:
            epub = _build_epub(Path(td) / "a.epub", ["c1.xhtml"])
            db = _FakeDB([_book(1)], {(1, "EPUB"): str(epub)}, td)
            report = {
                "grade": "A",
                "score": 96.0,
                "profile": "reflowable",
                "confidence": 0.95,
                "rubric_version": 1,
                "dimensions": {
                    "structure": {"score": 98.0, "known": True, "evidence": []}
                },
                "recommendations": ["none: no actionable finding at this profile"],
            }
            with mock.patch(
                "cquarry_cli.modes.epub_quality._bindery_quality",
                return_value=(report, None),
            ):
                show_epub_quality(
                    db,
                    fmt="json",
                    output=str(Path(td) / "out.json"),
                    bindery_binary="bindery-stub",
                )
            payload = json.loads((Path(td) / "out.json").read_text(encoding="utf-8"))
        self.assertNotIn("suspected_monolith", payload["books"][0])

    def test_forced_refresh_regrades_never_grades_the_false(self):
        """--epub-quality-refresh with a warm cache used to grade the
        bool `False` (cached = dir and not refresh and lookup) and
        crash on False.get -- the qualification lane's first catch."""
        from cquarry_cli.modes.epub_quality import CACHE_DIR, show_epub_quality

        with tempfile.TemporaryDirectory() as td:
            epub = _build_epub(Path(td) / "a.epub", ["c1.xhtml"])
            db = _FakeDB([_book(1)], {(1, "EPUB"): str(epub)}, td)
            report = {
                "grade": "A",
                "score": 96.0,
                "profile": "reflowable",
                "confidence": 0.95,
                "rubric_version": 1,
                "dimensions": {"structure": {"score": 98.0, "known": True}},
                "recommendations": [],
            }
            # warm the cache the way a first sweep would
            (Path(td) / CACHE_DIR).mkdir(parents=True)
            from cquarry_cli.modes.epub_quality import _cache_store
            from cquarry_cli.streams import sha256_file

            _cache_store(Path(td) / CACHE_DIR, sha256_file(epub), dict(report))
            with mock.patch(
                "cquarry_cli.modes.epub_quality._bindery_quality",
                return_value=(report, None),
            ) as bridge:
                code = show_epub_quality(
                    db,
                    fmt="json",
                    output=str(Path(td) / "out.json"),
                    force_refresh=True,
                    bindery_binary="bindery-stub",
                )
            self.assertEqual(code, 0)
            payload = json.loads((Path(td) / "out.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["books"][0]["status"], "graded")
            self.assertEqual(payload["counts"]["graded"], 1)
            # the forced refresh really re-graded through the bridge
            bridge.assert_called_once()


class TestStatusFilter(unittest.TestCase):
    def _db(self, td):
        epub = _build_epub(Path(td) / "a.epub", ["c1.xhtml"])
        return _FakeDB(
            [_book(1), _book(2, formats=("MOBI",))],
            {(1, "EPUB"): str(epub)},
            td,
        )

    def test_filtered_rows_keep_full_counts(self):
        from cquarry_cli.modes.epub_quality import show_epub_quality

        with tempfile.TemporaryDirectory() as td:
            db = self._db(td)
            with mock.patch(
                "cquarry_cli.modes.epub_quality._bindery_quality",
                return_value=({"grade": "C", "score": 60.0, "dimensions": {}}, None),
            ):
                code = show_epub_quality(
                    db,
                    fmt="json",
                    output=str(Path(td) / "out.json"),
                    status_filter="graded",
                    bindery_binary="bindery-stub",
                )
            self.assertEqual(code, 0)
            payload = json.loads((Path(td) / "out.json").read_text(encoding="utf-8"))
        self.assertEqual([b["id"] for b in payload["books"]], [1])
        self.assertEqual(payload["counts"]["non_epub"], 1)

    def test_unknown_filter_keeps_only_unknown(self):
        from cquarry_cli.modes.epub_quality import show_epub_quality

        with tempfile.TemporaryDirectory() as td:
            db = _FakeDB(
                [_book(1)],
                {(1, "EPUB"): str(Path(td) / "gone.epub")},
                td,
            )
            with mock.patch(
                "cquarry_cli.modes.epub_quality._bindery_quality",
                return_value=(None, None),
            ):
                code = show_epub_quality(
                    db,
                    fmt="json",
                    output=str(Path(td) / "out.json"),
                    status_filter="unknown",
                )
            self.assertEqual(code, 0)
            payload = json.loads((Path(td) / "out.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["books"][0]["status"], "unknown")


class TestSpineDocs(unittest.TestCase):
    def test_spine_order_and_paths(self):
        from cquarry_cli.modes.epub_quality import _spine_docs

        with tempfile.TemporaryDirectory() as td:
            epub = _build_epub(Path(td) / "a.epub", ["c2.xhtml", "c1.xhtml"])
            self.assertEqual(_spine_docs(epub), ["OEBPS/c2.xhtml", "OEBPS/c1.xhtml"])

    def test_unreadable_archive_is_empty_not_a_guess(self):
        from cquarry_cli.modes.epub_quality import _spine_docs

        with tempfile.TemporaryDirectory() as td:
            junk = Path(td) / "junk.epub"
            junk.write_bytes(b"not a zip")
            self.assertEqual(_spine_docs(junk), [])


class TestPlanVerb(unittest.TestCase):
    """The review queue (#374): drafting is CQ's job, everything else
    stays the human's own bindery commands."""

    def _db(self, td, docs=("c1.xhtml", "c2.xhtml"), formats=("EPUB",)):
        epub = _build_epub(Path(td) / "a.epub", list(docs))
        return _FakeDB([_book(7, formats=formats)], {(7, "EPUB"): str(epub)}, td)

    def _refusal(self, *args, **kwargs):
        """The stated reason: every refusal is exit 2, so the code alone
        can't tell which guard answered (#494)."""
        from cquarry_cli.modes.epub_quality import plan_epub_split

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = plan_epub_split(*args, **kwargs)
        self.assertEqual(code, 2)
        return out.getvalue()

    def test_quiet_prints_only_the_plan(self):
        from cquarry_cli.modes import epub_quality

        def draft(cmd, **_kwargs):
            if "--version" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "bindery 1.47.7", "")
            Path(cmd[cmd.index("--json") + 1]).write_text('{"splits": []}')
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with tempfile.TemporaryDirectory() as td:
            db = self._db(td, docs=("solo.xhtml",))
            out = io.StringIO()
            with (
                mock.patch.object(epub_quality.subprocess, "run", side_effect=draft),
                contextlib.redirect_stdout(out),
            ):
                code = epub_quality.plan_epub_split(
                    db, book_id=7, bindery_binary="bindery-stub", quiet=True
                )
            self.assertEqual(code, 0)
            (line,) = out.getvalue().splitlines()
            self.assertTrue(Path(line).is_file())

    def test_draft_writes_the_plan_and_prints_the_handoff(self):
        from cquarry_cli.modes.epub_quality import WORK_DIR, plan_epub_split

        with tempfile.TemporaryDirectory() as td:
            db = self._db(td, docs=("solo.xhtml",))
            seen = {}

            def fake_run(cmd, **kwargs):
                if "--version" in cmd:
                    # The #545 floor probe: the stub reports a floor-capable
                    # bindery so the draft seam below is what runs.
                    return subprocess.CompletedProcess(
                        cmd, 0, stdout="bindery-stub 1.47.8\n"
                    )
                seen["cmd"] = cmd
                Path(cmd[cmd.index("--json") + 1]).write_text("{}", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0)

            with mock.patch.object(subprocess, "run", side_effect=fake_run):
                code = plan_epub_split(
                    db, book_id=7, reviewer="brandon", bindery_binary="bindery-stub"
                )
            self.assertEqual(code, 0)
            self.assertIn("plan", seen["cmd"])
            self.assertIn("--doc", seen["cmd"])
            self.assertTrue(seen["cmd"][3].endswith("a.epub"))
            self.assertEqual(
                seen["cmd"][seen["cmd"].index("--doc") + 1], "OEBPS/solo.xhtml"
            )
            self.assertEqual(
                seen["cmd"][seen["cmd"].index("--reviewer") + 1], "brandon"
            )
            plans = list((Path(td) / WORK_DIR / "plans").glob("book7-*.plan.json"))
            self.assertEqual(len(plans), 1)

    def test_multi_doc_without_doc_refuses_and_lists(self):
        from cquarry_cli.modes.epub_quality import plan_epub_split

        with tempfile.TemporaryDirectory() as td:
            db = self._db(td)
            with mock.patch.object(
                subprocess, "run", side_effect=AssertionError("must refuse first")
            ):
                code = plan_epub_split(db, book_id=7, bindery_binary="bindery-stub")
            self.assertEqual(code, 2)

    def test_doc_outside_the_spine_refuses(self):
        from cquarry_cli.modes.epub_quality import plan_epub_split

        with tempfile.TemporaryDirectory() as td:
            db = self._db(td)
            with mock.patch.object(
                subprocess, "run", side_effect=AssertionError("must refuse first")
            ):
                code = plan_epub_split(
                    db,
                    book_id=7,
                    doc="elsewhere.xhtml",
                    bindery_binary="bindery-stub",
                )
            self.assertEqual(code, 2)

    def test_existing_plan_is_never_overwritten(self):
        from cquarry_cli.modes.epub_quality import WORK_DIR

        with tempfile.TemporaryDirectory() as td:
            db = self._db(td, docs=("solo.xhtml",))
            digest8 = hashlib.sha256(
                Path(db._formats[(7, "EPUB")]).read_bytes()
            ).hexdigest()[:8]
            plans = Path(td) / WORK_DIR / "plans"
            plans.mkdir(parents=True)
            human_edit = plans / f"book7-{digest8}.plan.json"
            human_edit.write_text('{"edited": true}', encoding="utf-8")
            with mock.patch.object(
                subprocess, "run", side_effect=AssertionError("must refuse first")
            ):
                reason = self._refusal(
                    db,
                    book_id=7,
                    doc="OEBPS/solo.xhtml",
                    bindery_binary="bindery-stub",
                )
            self.assertIn("already exists", reason)
            self.assertEqual(human_edit.read_text(encoding="utf-8"), '{"edited": true}')

    def test_bindery_failure_refuses_with_its_tail(self):
        with tempfile.TemporaryDirectory() as td:
            db = self._db(td, docs=("solo.xhtml",))

            def failing_run(cmd, **kwargs):
                if "--version" in cmd:
                    return subprocess.CompletedProcess(
                        cmd, 0, stdout="bindery-stub 1.47.8\n"
                    )
                return subprocess.CompletedProcess(cmd, 3, stderr="boom: bad doc")

            with mock.patch.object(subprocess, "run", side_effect=failing_run):
                reason = self._refusal(
                    db,
                    book_id=7,
                    doc="OEBPS/solo.xhtml",
                    bindery_binary="bindery-stub",
                )
            self.assertIn("bindery plan draft failed: boom: bad doc", reason)

    def test_missing_bindery_refuses(self):
        with tempfile.TemporaryDirectory() as td:
            db = self._db(td, docs=("solo.xhtml",))
            with mock.patch(
                "cquarry_cli.modes.epub_quality.shutil.which", return_value=None
            ):
                reason = self._refusal(db, book_id=7, doc="OEBPS/solo.xhtml")
        self.assertIn("bindery not on PATH", reason)

    def test_unknown_book_and_non_epub_refuse(self):
        from cquarry_cli.modes.epub_quality import plan_epub_split

        with tempfile.TemporaryDirectory() as td:
            db = self._db(td)
            self.assertEqual(
                plan_epub_split(db, book_id=99, bindery_binary="bindery-stub"), 2
            )
            db2 = _FakeDB([_book(7, formats=("MOBI",))], {}, td)
            self.assertEqual(
                plan_epub_split(db2, book_id=7, bindery_binary="bindery-stub"), 2
            )


class TestReadsOnlyWhatItNeeds(unittest.TestCase):
    """#538: one path lookup for every book, and no file is hashed when its
    digest can't find or store a grade."""

    def _report(self, *, cache, **kwargs):
        from cquarry_cli.modes import epub_quality

        with tempfile.TemporaryDirectory() as td:
            epub = _build_epub(Path(td) / "a.epub", ["c1.xhtml"])
            if cache:
                (Path(td) / epub_quality.CACHE_DIR).mkdir()
            db = _FakeDB([_book(1)], {(1, "EPUB"): str(epub)}, td)
            out = io.StringIO()
            with (
                mock.patch.object(epub_quality.shutil, "which", return_value=None),
                mock.patch.object(db, "get_format_path", side_effect=AssertionError),
                mock.patch.object(
                    epub_quality, "sha256_file", return_value="ab" * 32
                ) as hashed,
                contextlib.redirect_stdout(out),
            ):
                code = epub_quality.show_epub_quality(db, fmt="json", **kwargs)
        self.assertEqual(code, 0)
        (row,) = json.loads(out.getvalue())["books"]
        self.assertEqual(row["status"], "unavailable")
        self.assertEqual(row["reason"], "unavailable (bindery not on PATH)")
        return hashed.call_count, row["epub_sha256"]

    def test_without_bindery_or_a_cache_no_file_is_read(self):
        self.assertEqual(self._report(cache=False), (0, None))
        self.assertEqual(self._report(cache=True, force_refresh=True), (0, None))

    def test_a_cache_is_still_searched_without_bindery(self):
        self.assertEqual(self._report(cache=True), (1, "ab" * 32))


class TestOutdatedGrades(unittest.TestCase):
    """#575: a saved grade names the Bindery it came from."""

    def _report(self, saved, installed="1.47.10", **kwargs):
        from cquarry_cli.modes import epub_quality
        from cquarry_cli.streams import sha256_file

        with tempfile.TemporaryDirectory() as td:
            epub = _build_epub(Path(td) / "a.epub", ["c1.xhtml"])
            cache = Path(td) / epub_quality.CACHE_DIR
            _cache_store(cache, sha256_file(epub), {"grade": "C", **saved})
            db = _FakeDB([_book(1)], {(1, "EPUB"): str(epub)}, td)
            out = io.StringIO()
            fresh = {"grade": "A", "bindery_version": "1.47.10"}
            with (
                mock.patch.object(
                    epub_quality, "_bindery_quality", return_value=(fresh, None)
                ) as graded,
                mock.patch.object(
                    epub_quality, "_installed_version", return_value=installed
                ) as asked,
                contextlib.redirect_stdout(out),
            ):
                code = epub_quality.show_epub_quality(
                    db, bindery_binary="bindery-stub", **kwargs
                )
            self.assertEqual(code, 0)
            kept = _cache_lookup(cache, sha256_file(epub), None)
        return out.getvalue(), graded.call_count, asked.call_count, kept

    def test_an_older_grade_is_shown_marked_and_counted(self):
        text, graded, _asked, kept = self._report({"bindery_version": "1.43.0"})
        self.assertIn("grade C", text)
        self.assertIn("[Bindery 1.43.0]", text)
        self.assertIn("1 saved grade(s)", text)
        self.assertIn("installed 1.47.10; --epub-quality-refresh", text)
        self.assertEqual((graded, kept["grade"]), (0, "C"))

    def test_a_grade_saved_without_a_version_counts_as_outdated(self):
        text, _graded, _asked, _kept = self._report({}, fmt="json")
        payload = json.loads(text)
        self.assertEqual(payload["outdated_grades"], 1)
        (row,) = payload["books"]
        self.assertTrue(row["outdated"])
        self.assertIsNone(row["bindery_version"])
        self.assertIn("[Bindery version not saved]", self._report({})[0])

    def test_a_current_grade_or_an_unreadable_version_marks_nothing(self):
        for installed in ("1.47.10", None):
            with self.subTest(installed=installed):
                text, *_ = self._report(
                    {"bindery_version": "1.47.10"}, installed=installed, fmt="json"
                )
                payload = json.loads(text)
                self.assertEqual(payload["outdated_grades"], 0)
                self.assertNotIn("outdated", payload["books"][0])

    def test_a_refresh_saves_the_new_version(self):
        text, graded, asked, kept = self._report(
            {"bindery_version": "1.43.0"}, force_refresh=True
        )
        self.assertNotIn("saved grade(s)", text)
        self.assertEqual((graded, asked), (1, 0))
        self.assertEqual(kept["bindery_version"], "1.47.10")


class TestPartialGrades(unittest.TestCase):
    def test_a_grade_without_numbers_still_prints(self):
        from cquarry_cli.modes.epub_quality import show_epub_quality

        with tempfile.TemporaryDirectory() as td:
            epub = _build_epub(Path(td) / "a.epub", ["c1.xhtml"])
            db = _FakeDB([_book(1)], {(1, "EPUB"): str(epub)}, td)
            out = io.StringIO()
            with (
                mock.patch(
                    "cquarry_cli.modes.epub_quality._bindery_quality",
                    return_value=({"grade": "C", "profile": "reflowable"}, None),
                ),
                contextlib.redirect_stdout(out),
            ):
                code = show_epub_quality(db, bindery_binary="bindery-stub")
        self.assertEqual(code, 0)
        self.assertIn(
            "grade C (unknown, reflowable, confidence unknown)", out.getvalue()
        )


class TestCsvAndPagination(unittest.TestCase):
    """#374 remainders: the CSV export covers the full filtered set
    while --epub-quality-limit/--epub-quality-offset page the view."""

    def _graded_db(self, td, n=3):
        """n graded books with descending scores, one per EPUB."""
        books = []
        formats = {}
        for k in range(1, n + 1):
            # Distinct chapter text per book: identical content would
            # share one cache digest and count as cached, not graded.
            epub = _build_epub(Path(td) / f"b{k}.epub", [f"<p>book {k} text.</p>"])
            formats[(k, "EPUB")] = str(epub)
            books.append(_book(k, title=f"Book {k}"))
        db = _FakeDB(books, formats, td)
        self._report = {
            "grade": "B",
            "score": 70.0,
            "profile": "reflowable",
            "confidence": 0.9,
            "rubric_version": 1,
            "dimensions": {},
            "recommendations": [],
        }
        patcher = mock.patch(
            "cquarry_cli.modes.epub_quality._bindery_quality",
            return_value=(self._report, None),
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        return db

    def _run(self, db, **kwargs):
        from cquarry_cli.modes.epub_quality import show_epub_quality

        return show_epub_quality(
            db, fmt="json", bindery_binary="bindery-stub", **kwargs
        )

    def test_pagination_windows_the_sorted_rows(self):
        with tempfile.TemporaryDirectory() as td:
            db = self._graded_db(td)
            out = Path(td) / "out.json"
            code = self._run(db, output=str(out), limit=2, offset=1)
            self.assertEqual(code, 0)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(payload["pagination"]["total_after_filter"], 3)
            self.assertEqual(payload["pagination"]["returned"], 2)
            self.assertEqual(len(payload["books"]), 2)
            # Whole-sweep counts never shrink with the window.
            self.assertEqual(payload["counts"]["graded"], 3)

    def test_pagination_offset_only_tails(self):
        with tempfile.TemporaryDirectory() as td:
            db = self._graded_db(td)
            out = Path(td) / "out.json"
            code = self._run(db, output=str(out), offset=2)
            self.assertEqual(code, 0)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(len(payload["books"]), 1)
            self.assertEqual(payload["pagination"]["returned"], 1)

    def test_negative_limit_and_offset_refuse_with_exit_2(self):
        with tempfile.TemporaryDirectory() as td:
            db = self._graded_db(td)
            self.assertEqual(self._run(db, limit=-1), 2)
            self.assertEqual(self._run(db, offset=-3), 2)

    def test_csv_export_covers_the_full_filtered_set(self):
        with tempfile.TemporaryDirectory() as td:
            db = self._graded_db(td)
            out = Path(td) / "out.json"
            reports = tempfile.TemporaryDirectory()
            self.addCleanup(reports.cleanup)
            csv_file = Path(reports.name) / "report.csv"
            code = self._run(db, output=str(out), csv_path=str(csv_file), limit=1)
            self.assertEqual(code, 0)
            payload = json.loads(out.read_text(encoding="utf-8"))
            # The JSON view is paginated; the CSV is not.
            self.assertEqual(len(payload["books"]), 1)
            self.assertEqual(payload["csv"], {"path": str(csv_file), "rows_written": 3})
            text_rows = list(
                csv.reader(csv_file.read_text(encoding="utf-8").splitlines())
            )
            self.assertEqual(len(text_rows), 4)  # header + 3 graded rows
            self.assertEqual(
                text_rows[0][-4:],
                ["suspected_monolith", "reason", "bindery_version", "outdated"],
            )
            self.assertEqual([r[0] for r in text_rows[1:]], ["1", "2", "3"])

    def test_csv_refuses_unwritable_path_with_exit_2(self):
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as out:
            db = self._graded_db(td)
            self.assertEqual(self._run(db, csv_path=out), 2)
            self.assertEqual(self._run(db, csv_path=str(Path(out, "gone", "r.csv"))), 2)
            self.assertFalse(Path(out, "gone").exists())

    def test_csv_never_replaces_a_library_file(self):
        # #491: this read mode wrote its CSV over metadata.db and exited 0.
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as out:
            library = Path(td, "library")
            library.mkdir()
            database = library / "metadata.db"
            database.write_bytes(b"the database")
            link = Path(out, "link.csv")
            link.symlink_to(database)
            db = self._graded_db(library)
            book = library / "b1.epub"
            before = book.read_bytes()
            for target in (
                database,
                link,
                book,
                library / "report.csv",
                library / "metadata.db-wal",
            ):
                err = io.StringIO()
                with self.subTest(target=target), contextlib.redirect_stderr(err):
                    self.assertEqual(self._run(db, csv_path=str(target)), 2)
                    self.assertIn("--epub-quality-csv", err.getvalue())
            self.assertEqual(database.read_bytes(), b"the database")
            self.assertEqual(book.read_bytes(), before)
            self.assertFalse((library / "report.csv").exists())

    def test_csv_and_output_must_be_two_files(self):
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as out:
            db = self._graded_db(td)
            report = Path(out, "report")
            report.write_bytes(b"earlier")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = self._run(
                    db, output=str(report), csv_path=str(Path(out, ".", "report"))
                )
            self.assertEqual(code, 2)
            self.assertIn("also the --output file", err.getvalue())
            self.assertEqual(report.read_bytes(), b"earlier")


if __name__ == "__main__":
    unittest.main()
