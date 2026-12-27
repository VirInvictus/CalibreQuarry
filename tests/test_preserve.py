"""Preservation receipt pins for v5.16.0 (issues #460 and #469).

One class per seam: the upstream schema-drift canary, the shared
emitter's honesty rules, and the three verbs' receipt shapes. Every
test names the behavior it pins."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from types import SimpleNamespace

from cquarry.preservation import (
    PreservationStore,
    _canonical,
    receipt_digest,
    synthetic_vectors,
)
from cquarry.recovery import RecoveryOp, RecoveryReport

from cquarry_cli import VERSION, guards, preserve
from cquarry_cli.cli_parser import build_parser
from cquarry_cli.stagedwrite import FileOutcome


def _store_rows(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


class TestPreservationVectorCanary(unittest.TestCase):
    """The upstream acceptance chain stays stable through the public store.

    cquarry pins six receipts (import, stamp, repair, format_created,
    rejection, restoration) with digest-stable payloads. Any schema
    drift breaks this round trip before any consumer receipt can lie."""

    def test_six_vectors_validate_and_keep_their_digests(self):
        vectors = synthetic_vectors()
        self.assertEqual(
            [v["receipt"]["action"] for v in vectors],
            ["import", "stamp", "repair", "format_created", "rejection", "restoration"],
        )
        with tempfile.TemporaryDirectory() as d:
            store = PreservationStore(os.path.join(d, "ledger.jsonl"))
            blob = "\n".join(_canonical(v["receipt"]) for v in vectors)
            events = store.import_events(blob, library_uuid="vector-library-uuid")
            self.assertEqual(len(events), 6)
            coverage = store.read(library_uuid="vector-library-uuid")
            seen = {r["event_id"]: receipt_digest(r) for r in coverage.receipts}
            for vector in vectors:
                payload = vector["receipt"]
                self.assertEqual(seen[payload["event_id"]], vector["digest"])


class TestEmitReceipt(unittest.TestCase):
    """The shared emitter: stamps completions, refuses loudly, never raises."""

    def test_completed_outcome_carries_the_stamp_and_tool(self):
        with tempfile.TemporaryDirectory() as d:
            store_path = os.path.join(d, "ledger.jsonl")
            err = io.StringIO()
            with redirect_stderr(err):
                event = preserve.emit_receipt(
                    store_path,
                    library_uuid="lib-uuid",
                    record_uuid="rec",
                    action="observation",
                    outcome="completed",
                )
            self.assertIsNotNone(event)
            (row,) = _store_rows(store_path)
            self.assertEqual(row["action"], "observation")
            self.assertEqual(row["outcome"], "completed")
            self.assertTrue(row["completed"])
            self.assertEqual(row["tool"]["name"], "calibrequarry")
            self.assertEqual(row["tool"]["version"], VERSION)
        self.assertEqual(err.getvalue(), "")

    def test_no_library_uuid_is_a_loud_refusal(self):
        with tempfile.TemporaryDirectory() as d:
            store_path = os.path.join(d, "ledger.jsonl")
            err = io.StringIO()
            with redirect_stderr(err):
                event = preserve.emit_receipt(
                    store_path,
                    library_uuid=None,
                    record_uuid="rec",
                    action="import",
                    outcome="held",
                )
            self.assertIsNone(event)
        self.assertIn("library UUID", err.getvalue())
        self.assertFalse(os.path.exists(store_path))

    def test_unknown_action_is_a_loud_refusal(self):
        with tempfile.TemporaryDirectory() as d:
            store_path = os.path.join(d, "ledger.jsonl")
            err = io.StringIO()
            with redirect_stderr(err):
                event = preserve.emit_receipt(
                    store_path,
                    library_uuid="lib-uuid",
                    record_uuid="rec",
                    action="not-a-real-action",
                    outcome="held",
                )
            self.assertIsNone(event)
        self.assertIn("refused", err.getvalue())

    def test_unwritable_store_is_a_loud_failure(self):
        with tempfile.TemporaryDirectory() as d:
            blocker = os.path.join(d, "blocker")
            with open(blocker, "w", encoding="utf-8") as fh:
                fh.write("a file, not a directory")
            store_path = os.path.join(blocker, "sub", "ledger.jsonl")
            err = io.StringIO()
            with redirect_stderr(err):
                event = preserve.emit_receipt(
                    store_path,
                    library_uuid="lib-uuid",
                    record_uuid="rec",
                    action="observation",
                    outcome="held",
                )
            self.assertIsNone(event)
        self.assertIn("preservation store", err.getvalue())


class TestObjectForPath(unittest.TestCase):
    """Byte identity is hashed from disk; storage refs stay relative."""

    def test_hashes_bytes_and_relativizes(self):
        with tempfile.TemporaryDirectory() as d:
            root = os.path.join(d, "lib")
            book_dir = os.path.join(root, "A", "Title (1)")
            os.makedirs(book_dir)
            path = os.path.join(book_dir, "Title - Author.epub")
            with open(path, "wb") as fh:
                fh.write(b"payload")
            obj = preserve.object_for_path(path, root, "rec:EPUB")
            import hashlib

            self.assertEqual(obj.digest, hashlib.sha256(b"payload").hexdigest())
            self.assertEqual(obj.size, 7)
            self.assertEqual(obj.storage_ref, "A/Title (1)/Title - Author.epub")
            self.assertEqual(obj.provenance, "verified")

    def test_missing_file_is_none(self):
        err = io.StringIO()
        with redirect_stderr(err):
            obj = preserve.object_for_path("/no/such/file.epub", "/no", "x:EPUB")
        self.assertIsNone(obj)
        self.assertIn("preservation object", err.getvalue())


class TestGuardsPublicImport(unittest.TestCase):
    """#469: the preflight refusal rides cquarry's public export."""

    def test_identity_with_the_public_export(self):
        from cquarry.write import RecoveryPendingError as public

        self.assertIs(guards.RecoveryPendingError, public)

    def test_source_never_names_the_private_module(self):
        import inspect

        source = inspect.getsource(guards)
        self.assertNotIn("_write_recovery", source)


class TestFlushReceipts(unittest.TestCase):
    """run flush: one metadata_only receipt per working outcome."""

    def _fake_db(self, uuid="book-uuid"):
        return SimpleNamespace(
            get_library_uuid=lambda: "lib-uuid",
            get_book=lambda book_id: {"uuid": uuid},
        )

    def test_changed_held_failed_map_and_unchanged_skips(self):
        with tempfile.TemporaryDirectory() as d:
            lib = os.path.join(d, "lib")
            for rel in ("A", "B", "C"):
                os.makedirs(os.path.join(lib, rel))
            files = {}
            for rel, name in (
                ("A", "f.epub"),
                ("B", "g.mobi"),
                ("C", "h.pdf"),
            ):
                path = os.path.join(lib, rel, name)
                with open(path, "wb") as fh:
                    fh.write(b"x")
                files[rel] = path
            outcomes = [
                FileOutcome(
                    book_id=1, format="EPUB", path=files["A"], result="changed"
                ),
                FileOutcome(
                    book_id=1, format="EPUB", path=files["A"], result="unchanged"
                ),
                FileOutcome(
                    book_id=2,
                    format="MOBI",
                    path=files["B"],
                    result="held",
                    code="unprovable",
                ),
                FileOutcome(book_id=3, format="PDF", path=files["C"], result="failed"),
            ]
            store_path = os.path.join(d, "ledger.jsonl")
            written = preserve.flush_receipts(
                store_path,
                self._fake_db(),
                outcomes,
                library_root=lib,
            )
            self.assertEqual(written, 3)
            rows = _store_rows(store_path)
        self.assertEqual(
            [(r["action"], r["outcome"]) for r in rows],
            [
                ("metadata_only", "completed"),
                ("metadata_only", "held"),
                ("metadata_only", "failed"),
            ],
        )
        held = rows[1]
        self.assertEqual(held["facts"], {"code": "unprovable"})
        self.assertEqual(held["objects"][0]["object_id"], "book-uuid:MOBI")
        self.assertEqual(rows[0]["objects"][0]["storage_ref"], "A/f.epub")

    def test_completed_outcomes_are_stamped(self):
        with tempfile.TemporaryDirectory() as d:
            lib = os.path.join(d, "lib")
            os.makedirs(os.path.join(lib, "A"))
            path = os.path.join(lib, "A", "f.epub")
            with open(path, "wb") as fh:
                fh.write(b"x")
            store_path = os.path.join(d, "ledger.jsonl")
            preserve.flush_receipts(
                store_path,
                self._fake_db(),
                [FileOutcome(book_id=1, format="EPUB", path=path, result="changed")],
                library_root=lib,
            )
            (row,) = _store_rows(store_path)
        self.assertTrue(row["completed"])


class TestRestorationReceipts(unittest.TestCase):
    """run recover --apply: one restoration receipt per settled book."""

    def _report(self, verdict="converged_after", book_id=1):
        op = RecoveryOp(
            kind="format_swap",
            book_id=book_id,
            fmt="EPUB",
            target_rel="A/T (1)/T - A.epub",
            new_sha256="ab" * 32,
            new_size=11,
        )
        return RecoveryReport(
            tx_id="tx-123",
            library_uuid="lib-uuid",
            created="2026-12-27T00:00:00+00:00",
            ops=(op,),
            verdict=verdict,
            reasons=(),
        )

    def test_receipt_carries_journal_identity_and_digests(self):
        db = SimpleNamespace(get_book=lambda book_id: {"uuid": "book-uuid"})
        with tempfile.TemporaryDirectory() as d:
            store_path = os.path.join(d, "ledger.jsonl")
            written = preserve.restoration_receipts(store_path, db, [self._report()])
            self.assertEqual(written, 1)
            (row,) = _store_rows(store_path)
        self.assertEqual(row["action"], "restoration")
        self.assertEqual(row["outcome"], "completed")
        self.assertEqual(row["recovery_ref"], "tx-123")
        self.assertEqual(row["facts"], {"verdict": "converged_after", "ops": 1})
        obj = row["objects"][0]
        self.assertEqual(obj["digest"], "ab" * 32)
        self.assertEqual(obj["size"], 11)
        self.assertEqual(obj["storage_ref"], "A/T (1)/T - A.epub")

    def test_held_style_verdict_degrades_to_unknown(self):
        db = SimpleNamespace(get_book=lambda book_id: {"uuid": "book-uuid"})
        with tempfile.TemporaryDirectory() as d:
            store_path = os.path.join(d, "ledger.jsonl")
            preserve.restoration_receipts(
                store_path, db, [self._report(verdict="unreadable")]
            )
            (row,) = _store_rows(store_path)
        self.assertEqual(row["outcome"], "unknown")


class TestImportReceipts(unittest.TestCase):
    """run phase2: one import receipt per book from its verified identity."""

    def test_row_becomes_a_legacy_import_receipt(self):
        with tempfile.TemporaryDirectory() as d:
            store_path = os.path.join(d, "ledger.jsonl")
            written = preserve.import_receipts(
                store_path,
                library_uuid="lib-uuid",
                rows=[
                    {
                        "uuid": "book-uuid",
                        "fmt": "EPUB",
                        "content": {"sha256": "cd" * 32, "size": 9},
                        "path": "/lib/A/T (1)/T - A.epub",
                    }
                ],
                library_root="/lib",
            )
            self.assertEqual(written, 1)
            (row,) = _store_rows(store_path)
        self.assertEqual(row["action"], "import")
        self.assertEqual(row["outcome"], "completed")
        self.assertEqual(row["facts"], {"source": "acquisition manifest"})
        obj = row["objects"][0]
        self.assertEqual(obj["provenance"], "legacy")
        self.assertEqual(obj["digest"], "cd" * 32)
        self.assertEqual(obj["object_id"], "book-uuid:EPUB")


class TestPreservationStoreFlag(unittest.TestCase):
    """The flag exists on exactly the three emitting verbs, nowhere else."""

    def test_three_verbs_take_the_flag(self):
        parser = build_parser()
        for argv in (
            ["run", "phase2", "--manifest", "m", "--preservation-store", "L"],
            ["run", "flush", "--preservation-store", "L"],
            ["run", "recover", "--preservation-store", "L"],
        ):
            ns = parser.parse_args(argv)
            self.assertEqual(ns.preservation_store, "L", argv)

    def test_default_is_none_everywhere(self):
        parser = build_parser()
        for argv in (
            ["run", "flush"],
            ["run", "recover"],
            ["run", "phase2", "--manifest", "m"],
        ):
            self.assertIsNone(parser.parse_args(argv).preservation_store, argv)


if __name__ == "__main__":
    unittest.main()
