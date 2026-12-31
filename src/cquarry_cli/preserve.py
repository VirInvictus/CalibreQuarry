"""Preservation-event receipts from CalibreQuarry's write workflows (#460).

cquarry owns the evidence-interchange contract (``cquarry.preservation``);
this module is the consumer side: the byte-identity helper, the shared
builder, and the per-verb emission behind ``--preservation-store PATH``.
Write-path code; read modes never import it.

Slice shipped in 5.16.0: ``run phase2`` (one ``import`` receipt per
imported book, provenance ``legacy``), ``run flush`` (one
``metadata_only`` receipt per staged file outcome except ``unchanged``),
and ``run recover --apply`` (one ``restoration`` receipt per settled
book in each converged journal, carrying the journal's ``tx_id`` as
``recovery_ref``).

Honesty rules this consumer keeps: a receipt is appended only after the
work it describes has committed; byte identity is hashed from disk or
read from the recovery journal, never asserted; storage references are
library-relative; an emission failure prints ``ERROR`` and returns None
without touching the verb's exit code, because the mutation it describes
has already happened.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any

from cquarry.preservation import EventObject, make_receipt
from cquarry.preservation import PreservationStore

from cquarry_cli import VERSION
from cquarry_cli.output import refused_target
from cquarry_cli.streams import feed

#: The tool record every CalibreQuarry receipt carries.
TOOL = {"name": "calibrequarry", "version": VERSION}

#: ``run flush`` staged outcomes mapped onto the receipt vocabulary.
_FLUSH_OUTCOMES = {"changed": "completed", "held": "held", "failed": "failed"}

#: Journal verdicts that mean the recorded work is on disk as recorded.
_CONVERGED = ("converged_before", "converged_after")

#: How much of an existing file is read to tell whether it is a ledger.
_LEDGER_PROBE_BYTES = 1024 * 1024


def store_problem(store_path: str, db_path: str | None) -> str | None:
    """Why ``--preservation-store`` can't be appended to, or None (#496).

    The engine's store skips lines it can't read and appends after them, so
    any existing file would take a receipt: the database, or a book. Only a
    missing or empty file, or one that already holds preservation receipts,
    is a ledger: a JSON dict line with a receipt's identity and outcome keys
    (#522) -- any other JSON (a config dump, a manifest) and text that
    merely contains ``{}`` is refused."""
    path = os.path.abspath(os.path.expanduser(store_path))
    if reason := refused_target(path, db_path):
        return reason
    if not os.path.exists(path):
        return None
    if not os.path.isfile(path):
        return f"{store_path} is not a regular file"
    try:
        with open(path, "rb") as fh:
            head = fh.read(_LEDGER_PROBE_BYTES)
    except OSError as e:
        return f"{store_path} can't be read: {e}"
    for line in head.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if (
            isinstance(row, dict)
            and isinstance(row.get("event_id"), str)
            and ("outcome" in row or "library_uuid" in row or "action" in row)
        ):
            return None
    return f"{store_path} is not a preservation ledger" if head.strip() else None


def refuse_store(store_path: str | None, db_path: str | None) -> bool:
    """Report an unusable store before a verb changes anything."""
    if store_path is None:
        return False
    problem = store_problem(store_path, db_path) if store_path else "it is blank"
    if problem:
        print(f"ERROR: --preservation-store: {problem}.", file=sys.stderr)
    return problem is not None


def object_for_path(
    path: str, library_root: str, object_id: str, *, provenance: str = "verified"
) -> EventObject | None:
    """Hash one on-disk object into an EventObject, or None if unreadable."""
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            size = feed(fh, digest.update)
    except OSError as e:
        print(f"ERROR: preservation object {path}: {e}", file=sys.stderr)
        return None
    return EventObject(
        object_id=object_id,
        digest=digest.hexdigest(),
        size=size,
        storage_ref=os.path.relpath(path, library_root),
        provenance=provenance,
    )


def emit_receipt(
    store_path: str,
    *,
    library_uuid: str | None,
    record_uuid: str,
    action: str,
    outcome: str,
    objects: Iterable[EventObject] = (),
    facts: dict[str, Any] | None = None,
    recovery_ref: str | None = None,
    db_path: str | None = None,
) -> str | None:
    """Build and append one receipt; refusals are loud lines, not raises."""
    if problem := store_problem(store_path, db_path):
        print(f"ERROR: preservation store: {problem}.", file=sys.stderr)
        return None
    if not library_uuid:
        print(
            "ERROR: preservation store needs the library UUID "
            "(this library reports none); no receipt written.",
            file=sys.stderr,
        )
        return None
    if outcome == "completed":
        # The contract demands a completion timestamp on a completed
        # receipt; emission happens right after the work commits, so
        # the observation moment is the honest stamp.
        completed = datetime.now(timezone.utc).isoformat(timespec="seconds")
    else:
        completed = None
    try:
        receipt = make_receipt(
            library_uuid=library_uuid,
            record_uuid=record_uuid,
            action=action,
            outcome=outcome,
            objects=list(objects),
            tool=dict(TOOL),
            facts=dict(facts or {}),
            recovery_ref=recovery_ref,
            completed=completed,
        )
    except ValueError as e:
        print(f"ERROR: preservation receipt refused: {e}", file=sys.stderr)
        return None
    try:
        PreservationStore(store_path).append(receipt, library_uuid=library_uuid)
    except (OSError, ValueError) as e:
        print(f"ERROR: preservation store {store_path}: {e}", file=sys.stderr)
        return None
    return receipt.event_id


def preservation_line(count: int, store_path: str | None) -> str | None:
    """The one prose line a verb prints when receipts were written."""
    if not count or not store_path:
        return None
    return f"Preservation receipts: {count} written to {store_path}."


def import_receipts(
    store_path: str,
    *,
    library_uuid: str | None,
    rows: list[dict[str, Any]],
    library_root: str,
    db_path: str | None = None,
) -> int:
    """One ``import`` receipt per phase-2 book from its verified identity.

    ``rows`` carry the book UUID, the format, the installed content proof
    (``sha256``/``size`` recorded before the commit was allowed) and the
    installed absolute path. Provenance is ``legacy``: an unverified
    import, per the vector vocabulary.
    """
    written = 0
    for row in rows:
        content = row["content"]
        obj = EventObject(
            object_id=f"{row['uuid']}:{row['fmt']}",
            digest=content["sha256"],
            size=content["size"],
            storage_ref=os.path.relpath(row["path"], library_root),
            provenance="legacy",
        )
        if (
            emit_receipt(
                store_path,
                library_uuid=library_uuid,
                record_uuid=row["uuid"],
                action="import",
                outcome="completed",
                objects=(obj,),
                facts={"source": "acquisition manifest"},
                db_path=db_path,
            )
            is not None
        ):
            written += 1
    return written


def flush_receipts(
    store_path: str,
    db,
    outcomes,
    *,
    library_root: str,
) -> int:
    """One ``metadata_only`` receipt per staged flush outcome that did work.

    ``unchanged`` files write nothing: no mutation, no receipt. ``held``
    and ``failed`` outcomes hash the library file as it stands (the bytes
    this run left behind).
    """
    library_uuid = db.get_library_uuid()
    written = 0
    uuids: dict[int, str | None] = {}
    for o in outcomes:
        outcome = _FLUSH_OUTCOMES.get(o.result)
        if outcome is None:
            continue
        if o.book_id not in uuids:
            uuids[o.book_id] = (db.get_book(o.book_id) or {}).get("uuid")
        record_uuid = uuids[o.book_id]
        if not record_uuid:
            print(
                f"ERROR: preservation receipt for book {o.book_id}: no UUID.",
                file=sys.stderr,
            )
            continue
        obj = object_for_path(o.path, library_root, f"{record_uuid}:{o.format}")
        if obj is None:
            continue
        facts = {"code": o.code} if o.code else None
        if (
            emit_receipt(
                store_path,
                library_uuid=library_uuid,
                record_uuid=record_uuid,
                action="metadata_only",
                outcome=outcome,
                objects=(obj,),
                facts=facts,
                db_path=getattr(db, "db_path", None),
            )
            is not None
        ):
            written += 1
    return written


def _settled_objects(ops, verdict: str, record_uuid: str, library_root: str | None):
    """The files a settled journal left on disk, one object for each.

    A rolled-back journal left the bytes from before its first operation on a
    file, a committed one those from after its last. When the journal doesn't
    record them whole, the file itself is hashed; a file that is gone, or that
    isn't the one the journal describes, gives no object (#492)."""
    before = verdict == "converged_before"
    settled = {}
    for op in ops:
        if op.target_rel and not (before and op.target_rel in settled):
            settled[op.target_rel] = op
    objects = []
    for target_rel, op in settled.items():
        object_id = f"{record_uuid}:{op.fmt}" if op.fmt else record_uuid
        digest = op.old_sha256 if before else op.new_sha256
        size = op.old_size if before else op.new_size
        if digest is not None and size is not None:
            objects.append(
                EventObject(
                    object_id=object_id,
                    digest=digest,
                    size=size,
                    storage_ref=target_rel,
                    provenance="verified",
                )
            )
            continue
        path = os.path.join(library_root, target_rel) if library_root else ""
        if not os.path.isfile(path):
            continue
        found = object_for_path(path, library_root, object_id)
        if found is not None and digest in (None, found.digest):
            objects.append(found)
    return tuple(objects)


def restoration_receipts(
    store_path: str,
    db,
    reports,
    *,
    directions: dict[str, str] | None = None,
    library_root: str | None = None,
    db_path: str | None = None,
) -> int:
    """One ``restoration`` receipt per book per journal.

    The engine reports every journal it settled as ``recovered``, whichever way
    it went. ``directions`` maps each ``tx_id`` to the verdict it had before
    that, which says whether the old or the new bytes survived. The journal's
    ``tx_id`` rides as ``recovery_ref``. A journal that didn't settle proves
    nothing about the files, so its receipt is ``unknown`` and names none.
    """
    written = 0
    for report in reports:
        verdict = report.verdict
        if verdict == "recovered":
            verdict = (directions or {}).get(report.tx_id, verdict)
        settled = verdict in _CONVERGED
        by_book: dict[int, list] = {}
        for op in report.ops:
            by_book.setdefault(op.book_id, []).append(op)
        for book_id, ops in sorted(by_book.items()):
            record_uuid = (db.get_book(book_id) or {}).get("uuid")
            if not record_uuid:
                print(
                    f"ERROR: preservation receipt for book {book_id}: no UUID.",
                    file=sys.stderr,
                )
                continue
            if (
                emit_receipt(
                    store_path,
                    library_uuid=report.library_uuid,
                    record_uuid=record_uuid,
                    action="restoration",
                    outcome="completed" if settled else "unknown",
                    objects=_settled_objects(ops, verdict, record_uuid, library_root)
                    if settled
                    else (),
                    facts={"verdict": verdict, "ops": len(ops)},
                    recovery_ref=report.tx_id,
                    db_path=db_path,
                )
                is not None
            ):
                written += 1
    return written


def verify_ledger(store_path: str, db, *, fixity_mode: str = "stat"):
    """One structured pass over a preservation ledger (issue #519).

    Read-only: the ledger and the library are never modified. The stat
    tier (cquarry 3.14.0's #393) checks presence and size for every
    active object in sub-second time over large libraries; ``full``
    hashes. The returned report carries ``fixity_mode`` so a stat-only
    pass is never mistaken for cryptographic fixity, and
    ``fixity_objects_skipped`` names the historical representations the
    active-representation rule left unchecked (#389)."""
    from cquarry.preservation import PreservationStore

    return PreservationStore(store_path).verify(
        library_uuid=db.get_library_uuid(),
        db=db,
        fixity_mode=fixity_mode,
    )
