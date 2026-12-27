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
import os
import sys
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any

from cquarry.preservation import EventObject, make_receipt
from cquarry.preservation import PreservationStore

from cquarry_cli import VERSION

#: The tool record every CalibreQuarry receipt carries.
TOOL = {"name": "calibrequarry", "version": VERSION}

#: ``run flush`` staged outcomes mapped onto the receipt vocabulary.
_FLUSH_OUTCOMES = {"changed": "completed", "held": "held", "failed": "failed"}

#: Journal verdicts that mean the recorded work is on disk as recorded.
_CONVERGED = ("converged_before", "converged_after")


def object_for_path(
    path: str, library_root: str, object_id: str, *, provenance: str = "verified"
) -> EventObject | None:
    """Hash one on-disk object into an EventObject, or None if unreadable."""
    digest = hashlib.sha256()
    size = 0
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
                size += len(chunk)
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
) -> str | None:
    """Build and append one receipt; refusals are loud lines, not raises."""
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
            )
            is not None
        ):
            written += 1
    return written


def restoration_receipts(store_path: str, db, reports) -> int:
    """One ``restoration`` receipt per settled book per converged journal.

    Byte identity comes from the journal's recorded ops (``new_sha256``/
    ``new_size``/``target_rel``), never re-asserted; the journal's
    ``tx_id`` rides as ``recovery_ref``. A held or unreadable journal
    never settles here, so it never produces a receipt.
    """
    written = 0
    for report in reports:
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
            objects = tuple(
                EventObject(
                    object_id=f"{record_uuid}:{op.fmt}" if op.fmt else record_uuid,
                    digest=op.new_sha256,
                    size=op.new_size,
                    storage_ref=op.target_rel,
                    provenance="verified",
                )
                for op in ops
                if op.target_rel
            )
            outcome = "completed" if report.verdict in _CONVERGED else "unknown"
            if (
                emit_receipt(
                    store_path,
                    library_uuid=report.library_uuid,
                    record_uuid=record_uuid,
                    action="restoration",
                    outcome=outcome,
                    objects=objects,
                    facts={"verdict": report.verdict, "ops": len(ops)},
                    recovery_ref=report.tx_id,
                )
                is not None
            ):
                written += 1
    return written
