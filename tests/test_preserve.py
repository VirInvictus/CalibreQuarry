"""Preservation receipt pins for v5.16.0 (issues #460 and #469).

One class per seam: the upstream schema-drift canary, the shared
emitter's honesty rules, and the three verbs' receipt shapes. Every
test names the behavior it pins."""

from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace

from cquarry.preservation import (
    PreservationStore,
    receipt_digest,
    synthetic_vectors,
)
from cquarry.recovery import RecoveryOp, RecoveryReport
from cquarry.write import create_library

from cquarry_cli import VERSION, guards, preserve
from cquarry_cli.cli import main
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
            blob = "\n".join(json.dumps(v["receipt"]) for v in vectors)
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

    def _objects(self, *ops, verdict, root=None, directions=None):
        report = RecoveryReport("tx-123", "lib-uuid", "", ops, verdict, ())
        db = SimpleNamespace(get_book=lambda book_id: {"uuid": "book-uuid"})
        with tempfile.TemporaryDirectory() as d:
            store_path = os.path.join(d, "ledger.jsonl")
            written = preserve.restoration_receipts(
                store_path, db, [report], directions=directions, library_root=root
            )
            self.assertEqual(written, 1)
            (row,) = _store_rows(store_path)
        return row, [(o["digest"], o["size"]) for o in row["objects"]]

    @staticmethod
    def _swap(old=("11" * 32, 100), new=("22" * 32, 200), rel="A/T (1)/T.epub"):
        return RecoveryOp(
            kind="format_swap",
            book_id=1,
            fmt="EPUB",
            target_rel=rel,
            old_sha256=old[0],
            old_size=old[1],
            new_sha256=new[0],
            new_size=new[1],
        )

    def test_the_receipt_names_the_bytes_that_survived(self):
        # #492: a rolled-back journal was recorded with the discarded bytes.
        for verdict, expected in (
            ("converged_before", ("11" * 32, 100)),
            ("converged_after", ("22" * 32, 200)),
        ):
            with self.subTest(verdict=verdict):
                row, objects = self._objects(self._swap(), verdict=verdict)
                self.assertEqual((row["outcome"], objects), ("completed", [expected]))
                # The engine's own name for both once it has settled them.
                row, objects = self._objects(
                    self._swap(), verdict="recovered", directions={"tx-123": verdict}
                )
                self.assertEqual((row["outcome"], objects), ("completed", [expected]))
                self.assertEqual(row["facts"]["verdict"], verdict)

    def test_an_unsettled_journal_names_no_bytes(self):
        for verdict in ("held", "recovered"):
            row, objects = self._objects(self._swap(), verdict=verdict)
            self.assertEqual((row["outcome"], objects), ("unknown", []))

    def test_two_swaps_of_one_file_give_its_outer_state(self):
        ops = (
            self._swap(("11" * 32, 1), ("22" * 32, 2)),
            self._swap(("22" * 32, 2), ("33" * 32, 3)),
        )
        for verdict, expected in (
            ("converged_before", ("11" * 32, 1)),
            ("converged_after", ("33" * 32, 3)),
        ):
            self.assertEqual(self._objects(*ops, verdict=verdict)[1], [expected])

    def test_an_unrecorded_size_is_measured_or_left_out(self):
        content = b"the restored file"
        digest = hashlib.sha256(content).hexdigest()
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "T.epub"), "wb") as fh:
                fh.write(content)
            for op, expected in (
                (self._swap((digest, None), rel="T.epub"), [(digest, len(content))]),
                (self._swap((None, None), rel="T.epub"), [(digest, len(content))]),
                # Not the file the journal describes, and one that is gone.
                (self._swap(("11" * 32, None), rel="T.epub"), []),
                (self._swap((digest, None), rel="gone.epub"), []),
            ):
                with self.subTest(op=op):
                    _row, objects = self._objects(
                        op, verdict="converged_before", root=root
                    )
                    self.assertEqual(objects, expected)


class TestStoreGuard(unittest.TestCase):
    """--preservation-store appends to ledgers only (#496)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db_path = create_library(self.root / "library")
        self.before = Path(self.db_path).read_bytes()
        self.link = self.root / "ledger.jsonl"
        self.link.symlink_to(self.db_path)
        self.book = self.root / "library" / "book.epub"
        self.book.write_bytes(b"PK\x03\x04 not a ledger\n")

    def test_every_verb_refuses_before_it_starts(self):
        backups = self.root / "backups"
        for store in (
            self.db_path,
            f"{self.db_path}-wal",
            f"{self.db_path}-shm",
            f"{self.db_path}-journal",
            str(self.link),
            str(self.book),
            str(self.root),
            "",
        ):
            for argv in (
                ["phase2", "--manifest", str(self.root / "none.json")],
                ["flush"],
                ["flush", "--apply"],
                ["recover"],
                ["recover", "--apply"],
            ):
                err = io.StringIO()
                with (
                    self.subTest(store=store, argv=argv),
                    redirect_stderr(err),
                    redirect_stdout(io.StringIO()),
                ):
                    code = main(
                        [
                            "run",
                            *argv,
                            "--db",
                            self.db_path,
                            "--backup-dir",
                            str(backups),
                            "--preservation-store",
                            store,
                        ]
                    )
                    self.assertEqual(code, 2)
                    self.assertIn("--preservation-store", err.getvalue())
        self.assertEqual(Path(self.db_path).read_bytes(), self.before)
        self.assertEqual(self.book.read_bytes(), b"PK\x03\x04 not a ledger\n")
        self.assertFalse(Path(f"{self.db_path}-wal").exists())
        self.assertFalse(backups.exists())

    def test_the_emitter_refuses_too(self):
        for store, db_path in (
            (self.db_path, None),
            (f"{self.db_path}-wal", self.db_path),
        ):
            with redirect_stderr(io.StringIO()) as err:
                event = preserve.emit_receipt(
                    store,
                    library_uuid="lib-uuid",
                    record_uuid="rec",
                    action="observation",
                    outcome="completed",
                    db_path=db_path,
                )
            self.assertIsNone(event)
            self.assertIn("ERROR", err.getvalue())
        self.assertEqual(Path(self.db_path).read_bytes(), self.before)
        self.assertFalse(Path(f"{self.db_path}-wal").exists())

    def test_ledgers_stay_usable(self):
        receipt = (
            b'{"event_id": "1", "action": "import", "outcome": "completed", '
            b'"library_uuid": "lib-uuid"}\n'
        )
        for name, content in (
            ("new", None),
            ("empty", b""),
            ("whole", receipt),
            ("torn", b'{"event_id\n' + receipt),
        ):
            store = self.root / name
            if content is not None:
                store.write_bytes(content)
            with self.subTest(name=name):
                self.assertIsNone(preserve.store_problem(str(store), self.db_path))

    def test_other_json_and_bare_braces_are_refused(self):
        # #522: a JSON dict line alone is not a ledger — a config dump or
        # a manifest would take receipts just as happily. The probe needs
        # a receipt's identity and outcome keys, so anything else is a
        # refusal before the first append.
        for name, content in (
            ("config", b'{"db_path": "/lib/metadata.db"}\n'),
            ("manifestish", b'{"schema": "acquisition-manifest/2", "files": []}\n'),
            ("braces", b"a line with {} on it\n"),
            ("code", b"def main():\n    print({})\n"),
            ("eventless", b'{"outcome": "completed"}\n'),
            ("array", b'[{"event_id": "1", "outcome": "completed"}]\n'),
        ):
            store = self.root / name
            store.write_bytes(content)
            with self.subTest(name=name):
                self.assertIsNotNone(preserve.store_problem(str(store), self.db_path))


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


class TestRecoverPreservationVerify(unittest.TestCase):
    """``run recover --preservation-verify STORE`` (#519): one structured,
    read-only pass over a preservation ledger through cquarry 3.14.0's
    verify. Stat fixity is the default; nothing is ever written."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db_path = str(create_library(self.root / "library"))
        self.ledger = str(self.root / "ledger.jsonl")
        # The fixture object lives INSIDE the library: the verifier
        # resolves receipt storage refs against the library root, the
        # same relativization the flush receipts use.
        self.object = self.root / "library" / "object.epub"
        self.object.write_bytes(b"PK\x03\x04 fixture bytes")
        from cquarry.db import CalibreDB

        with CalibreDB(self.db_path) as db:
            uuid = db.get_library_uuid()
        self.uuid = uuid
        event = preserve.emit_receipt(
            self.ledger,
            library_uuid=uuid,
            record_uuid="rec-1",
            action="import",
            outcome="completed",
            objects=[
                preserve.object_for_path(
                    str(self.object), str(self.root / "library"), "book-1-EPUB"
                )
            ],
        )
        self.assertIsNotNone(event)

    def _run(self, *argv):
        from cquarry_cli.db_maintain import run_recover

        args = build_parser().parse_args(
            ["run", "recover", "--db", self.db_path, *argv]
        )
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = run_recover(args)
        return code, out.getvalue(), err.getvalue()

    def test_a_clean_ledger_verifies_in_stat_mode(self):
        code, out, _err = self._run("--preservation-verify", self.ledger)
        self.assertEqual(code, 0, out)
        self.assertIn("fixity stat", out)
        self.assertIn("The ledger is clean.", out)

    def test_a_size_drift_is_a_finding_and_exits_one(self):
        # The stat tier (#393): presence and size only. The file still
        # exists, so the drift is a size mismatch, and the report names
        # the mode so it is never mistaken for a cryptographic pass.
        self.object.write_bytes(b"PK\x03\x04 different bytes entirely")
        code, out, _err = self._run("--preservation-verify", self.ledger)
        self.assertEqual(code, 1)
        self.assertIn("FIXITY-SIZE-MISMATCH", out)
        self.assertIn("The ledger has findings.", out)

    def test_full_fixity_hashes_bytes(self):
        code, out, _err = self._run(
            "--preservation-verify", self.ledger, "--fixity", "full"
        )
        self.assertEqual(code, 0, out)
        self.assertIn("fixity full", out)

    def test_json_carries_the_structured_report(self):
        code, out, _err = self._run(
            "--preservation-verify", self.ledger, "--format", "json"
        )
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["fixity_mode"], "stat")
        self.assertEqual(payload["fixity_objects_skipped"], 0)
        self.assertTrue(payload["valid"])

    def test_the_read_refuses_the_write_flags(self):
        code, _out, err = self._run(
            "--preservation-verify",
            self.ledger,
            "--apply",
            "--backup-dir",
            str(self.root / "backups"),
        )
        self.assertEqual(code, 2)
        self.assertIn("cannot be combined with --apply", err)

    def test_a_library_ledger_is_refused(self):
        code, _out, err = self._run("--preservation-verify", self.db_path)
        self.assertEqual(code, 2)
        # The shared store-problem refusal names the database; the flag
        # spelling in the message follows --preservation-store.
        self.assertIn("is the database itself", err)


if __name__ == "__main__":
    unittest.main()
