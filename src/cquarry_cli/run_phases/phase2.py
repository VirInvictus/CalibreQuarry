"""Phase 2: import the signed, sealed manifest as one batch().

The bodies here were ``cquarry_cli.run``'s until the #153 split; the
run module stays the import and patch surface. The seam rule: every
name tests patch on ``cquarry_cli.run`` is referenced through the
facade (``run.<name>``) at call time, so
``mock.patch("cquarry_cli.run.<name>")`` keeps intercepting. Never
import those helpers directly here.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from cquarry_cli import acquisition, guards, manifest, opf_apply, preserve, run
from cquarry_cli.manifest import DEFAULT_AUDIENCE


def _fetch_metadata(isbn: str, opf_path: str) -> str:
    """fetch-ebook-metadata for one ISBN. Returns ok / no_result /
    ambiguous / failed (the timeout the manifest schema records).

    -o/--opf is a store flag: the OPF arrives on STDOUT, never at a
    path. The old cut passed opf_path after -o, a silently-ignored
    stray positional, so the file never existed, the success gate
    always failed, and the ok branch, _apply_opf, and the clobber
    watch were dead code (every import queued a bogus
    metadata_download decision). The stdout is staged to opf_path,
    exactly like run_backfill stages its own fetch."""
    try:
        proc = run._run(
            ["fetch-ebook-metadata", "--identifier", f"isbn:{isbn}", "-o"],
            timeout=120,
        )
    except OSError, subprocess.TimeoutExpired:
        # A hung or missing lookup is a failure, not an ambiguity: there
        # is nothing to disambiguate.
        return "failed"
    if proc.returncode != 0 or not proc.stdout.strip():
        # "multiple" only: the no-result output also says "No matches
        # found", so the bare word "matches" classified every empty
        # lookup as ambiguous.
        text = (proc.stdout + proc.stderr).lower()
        if "multiple" in text:
            return "ambiguous"
        return "no_result"
    with open(opf_path, "w", encoding="utf-8") as f:
        f.write(proc.stdout)
    return "ok"


def _date_only(value: str) -> str:
    return opf_apply.date_only(value)


def _apply_opf(book_id: int, opf_path: str, db_path: str) -> bool:
    """Apply a downloaded OPF through the shared applier."""
    ok, _detail = opf_apply.apply_opf_metadata(db_path, book_id, opf_path)
    return ok


def _recover_receipt(man, db, journal_path):
    """Recover a committed batch by exact UUID and installed bytes."""
    from cquarry.catalogue import capture_catalogue

    if not journal_path.exists():
        return None
    receipt = acquisition.load_receipt(journal_path)
    if receipt.get("approval") != manifest.review_identity(man) or receipt.get(
        "library"
    ) != acquisition.library_identity(db):
        raise ValueError(
            "pending import journal belongs to a different approval or library"
        )
    ids = [row.get("book_id") for row in receipt["books"].values()]
    if not ids or any(type(book_id) is not int or book_id < 1 for book_id in ids):
        raise ValueError("invalid pending journal book ID")
    if not any(db.get_book(book_id) for book_id in ids):
        if capture_catalogue(db).digest != receipt["catalogue"].get("before"):
            raise ValueError(
                "uncommitted import journal needs review: catalogue evidence changed"
            )
        journal_path.unlink()
        return None
    acquisition.check_receipt(man, db, receipt)
    return receipt


def _bindery_candidates(man, staged, flip_set, directory):
    """Repair private copies and accept only the reviewed operation."""
    directory.mkdir()
    paths = {}
    for number, path in enumerate(sorted(flip_set)):
        candidate = directory / str(number) / staged[path].name
        candidate.parent.mkdir()
        shutil.copyfile(staged[path], candidate)
        paths[path] = candidate
    reports = run._bindery_phase1(str(directory), apply_lossy=True)
    books = {}
    for row in reports.get("books", []):
        if not isinstance(row, dict) or not row.get("path"):
            continue
        key = Path(row["path"]).resolve()
        if key in books:
            raise ValueError(f"Bindery reported a candidate twice: {key.name}")
        books[key] = row
    results = {}
    refused = {}
    for path, candidate in paths.items():
        entry = manifest.file_by_path(man, path)
        book = books.get(candidate.resolve(), {})
        repair = book.get("repair") or {}
        expected = {
            item.get("summary", "")
            for item in entry["lossy"]["repairs"]
            if not item.get("applied")
        }
        reviewed_operation = entry["checks"].get("bindery_operation")
        reviewed_candidate = entry["checks"].get("bindery_candidate")
        produced = acquisition.content(candidate)
        unchanged = acquisition.content(staged[path]) == produced
        if reviewed_candidate is not None:
            # The bytes the reviewer's report described, or nothing (#413).
            if repair.get("applied") and produced["sha256"] == reviewed_candidate:
                results[path] = candidate
                continue
            before = entry["checks"].get("bindery_version") or "(version unrecorded)"
            after = reports.get("bindery_version")
            refused[path] = (
                f"Bindery {before} made the reviewed repair and Bindery {after} "
                "did not reproduce it; run phase 1 again"
                if before != after
                else "Bindery did not reproduce the reviewed repair byte for "
                f"byte (book {book.get('status', 'unreported')}); run phase 1 again"
            )
            continue
        if (
            book.get("status") == "clean"
            and repair.get("status") in (None, "nochange")
            and unchanged
        ):
            results[path] = staged[path]
            continue
        if (
            repair.get("applied")
            and not unchanged
            and repair.get("status") in ("accept", "partial")
            and expected == {(repair.get("summary") or "").strip()}
            and (
                reviewed_operation is None
                or reviewed_operation
                == acquisition.json_digest(repair.get("fixes") or {})
            )
        ):
            results[path] = candidate
            continue
        status = book.get("status", "unreported")
        if repair.get("status") == "nochange":
            refused[path] = (
                f"Bindery repair nochange with measured errors (book {status})"
            )
        else:
            refused[path] = (
                f"Bindery result ({status}) did not match the reviewed repair"
            )
    return results, refused


def run_phase2(
    manifest_path: str,
    db_path: str,
    *,
    backup_dir: str | None = None,
    audience: str = DEFAULT_AUDIENCE,
    no_download: bool = False,
    quiet: bool = False,
    preservation_store: str | None = None,
) -> int:
    if preserve.refuse_store(preservation_store, db_path):
        return 2
    try:
        with (
            acquisition.batch_lock(manifest_path),
            tempfile.TemporaryDirectory(prefix="cquarry-acquisition-") as directory,
        ):
            return _run_phase2(
                str(Path(manifest_path).resolve()),
                db_path,
                stage=Path(directory).resolve(),
                backup_dir=backup_dir,
                audience=audience,
                no_download=no_download,
                quiet=quiet,
                preservation_store=preservation_store,
            )
    except acquisition.EVIDENCE_ERRORS as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


def _run_phase2(
    manifest_path: str,
    db_path: str,
    *,
    stage: Path,
    backup_dir: str | None = None,
    audience: str = DEFAULT_AUDIENCE,
    no_download: bool = False,
    quiet: bool = False,
    preservation_store: str | None = None,
) -> int:
    """Import the manifest's approved files. Guards first: signed,
    decisions_needed empty, Calibre closed; --backup-dir mandatory."""
    try:
        man = manifest.load(manifest_path)
    except (OSError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if man["schema"] != manifest.SCHEMA_NAME:
        print(
            "ERROR: legacy manifests require a fresh phase-1 review before importing.",
            file=sys.stderr,
        )
        return 2
    if not man["signed"]:
        print(
            "ERROR: the manifest is not signed; sign the phase-1 report "
            "(the signature is the standing lossy consent) before phase 2.",
            file=sys.stderr,
        )
        return 2
    blockers = manifest.open_decisions(man)
    if blockers:
        print(
            f"ERROR: {len(blockers)} decision(s) still open; "
            "resolve them before importing.",
            file=sys.stderr,
        )
        return 2
    rc, backup = guards.preflight_write_rails(
        db_path,
        backup_dir=backup_dir,
        require_backup=True,
        check_calibre=True,
        context_label="phase 2",
        make_backup_now=False,
        missing_backup_message=(
            "ERROR: phase 2 requires --backup-dir (outside the library)."
        ),
    )
    if rc:
        return rc

    # The file-side repair step: bindery's gate-accepted repairs apply
    # NOW, before anything is imported. Two triggers: the in-manifest
    # lossy consent (see _mirror_bindery_decisions) and any signed
    # pending repair record on an approved file -- bindery 1.3.0's
    # decision split moved gate-accepted NON-lossy repairs to an "apply"
    # decision needing no consent, but phase 1 is read-only, so phase 2
    # owns the application (issue #97: the old trigger keyed only on
    # lossy consent, so a wave with only structural repairs imported
    # unrepaired EPUBs). Consent is all-or-nothing (bindery's re-drive
    # applies every gate-accepted repair in the tree), so lossy consent
    # must cover every flagged file before anything runs.
    flagged = {f["path"] for f in man["files"] if f["lossy"]["flagged"]}
    lossy_consents = {
        # .get: validate() checks the decision kind, not its payload keys,
        # so a hand-edited consent without a file key reaches this door's
        # clean refusal path, not a KeyError (same shape as sealing.py).
        d.get("file")
        for d in man["decisions_needed"]
        if d["kind"] == "lossy_consent" and d.get("resolution") == "apply"
    }
    lossy_consents.discard(None)
    approved = set(man["approved_for_import"])
    pending = {
        f["path"]
        for f in man["files"]
        if f["lossy"]["repairs"]
        and f["path"] in approved
        and any(not r.get("applied") for r in f["lossy"]["repairs"])
    }
    # All-or-nothing, keyed on what can still be stripped: an
    # --apply-lossy mint carries flagged records that are already
    # applied and deliberately NO lossy_consent decisions (the flag
    # carried the consent), so flagging on `flagged` alone would
    # dead-end that documented path. What needs consent is a flagged
    # file still PENDING: if any re-drive trigger exists while an
    # unconsented pending flagged file exists, refuse -- the re-drive
    # would strip it without consent (and hand-deleted decisions on a
    # dry mint hit exactly this shape).
    pending_flagged = {p for p in pending if p in flagged}
    if (
        (pending or lossy_consents)
        and pending_flagged
        and not pending_flagged <= lossy_consents
    ):
        print(
            "ERROR: lossy consent is all-or-nothing: "
            f"{len(pending_flagged - lossy_consents)} lossy-flagged "
            "file(s) still pending consent while repairs are ready to "
            "apply; resolve every lossy_consent (or none), then re-sign.",
            file=sys.stderr,
        )
        return 2
    from cquarry.catalogue import capture_catalogue
    from cquarry.db import CalibreDB

    approved_receipt = acquisition.receipt_path(manifest_path)
    journal_path = Path(f"{manifest_path}.import-journal.json")
    try:
        with CalibreDB(db_path) as db:
            target_library = acquisition.library_identity(db)
            target_catalogue_id = capture_catalogue(db, book_ids=[]).library_id
            if approved_receipt.exists():
                receipt = acquisition.load_receipt(approved_receipt)
                acquisition.check_receipt(man, db, receipt)
            else:
                receipt = _recover_receipt(man, db, journal_path)
        if receipt is None and any(
            entry["import"]["imported_id"] is not None for entry in man["files"]
        ):
            raise ValueError("manifest records imported IDs without a verified receipt")
        staged = acquisition.stage_approved(man, stage) if receipt is None else {}
    except acquisition.EVIDENCE_ERRORS as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if receipt is not None:
        # A crash after database commit but before its manifest update can
        # resume only using the durable, independently verified journal.
        for path, row in receipt["books"].items():
            entry = manifest.file_by_path(man, path)
            entry["import"].update(row["outcome"])
        if not approved_receipt.exists():
            acquisition.save_receipt(approved_receipt, receipt)
        manifest.save(man, manifest_path)
        journal_path.unlink(missing_ok=True)

    candidates = staged.copy()
    flip_set = pending | (lossy_consents & approved)
    if staged and flip_set:
        try:
            repaired, refused = _bindery_candidates(
                man, staged, flip_set, stage / "repairs"
            )
            if refused:
                for path, reason in refused.items():
                    manifest.add_decision(
                        man, "manual_repair", file=path, detail=reason
                    )
                    print(f"ERROR: {path}: {reason}", file=sys.stderr)
                manifest.save(man, manifest_path)
                return 1
            candidates.update(repaired)
        except acquisition.EVIDENCE_ERRORS as exc:
            print(f"ERROR: {exc}. No files were imported.", file=sys.stderr)
            return 1

    if staged:
        try:
            for path in staged:
                entry = manifest.file_by_path(man, path)
                if acquisition.fingerprint(path) != entry["source"]:
                    raise ValueError(
                        f"{path}: input changed before import, review it again"
                    )
        except acquisition.EVIDENCE_ERRORS as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        rc, backup = guards.preflight_write_rails(
            db_path,
            backup_dir=backup_dir,
            require_backup=True,
            check_calibre=True,
            context_label="phase 2",
        )
        if rc:
            return rc
    from cquarry.write import WritableCalibreDB

    imported: list[tuple[str, int]] = []
    preserve_rows: list[dict] = []
    library_uuid: str | None = None
    try:
        if staged:
            with WritableCalibreDB(db_path) as wdb, wdb.batch():
                if guards.calibre_running() is not False:
                    raise ValueError("Calibre reopened before the import write")
                before = capture_catalogue(wdb)
                if before.library_id != target_catalogue_id:
                    raise ValueError(
                        "Calibre library changed between verification and import"
                    )
                for path, candidate in candidates.items():
                    entry = manifest.file_by_path(man, path)
                    stamps = entry["stamps"] or {}
                    # The GUI add door catalogues a declared EPUB cover on
                    # import; the verb door owns the same extraction now
                    # (issue #34). A file with no declared cover imports
                    # uncovered exactly as before (has_cover=0; the library
                    # linter's EVERY_BOOK_COVER check is the surfacing
                    # mechanism), and the extractor never raises.
                    cover = (
                        run.declared_epub_cover(str(candidate))
                        if entry["format"] == "EPUB"
                        else None
                    )
                    if cover is not None:
                        entry["import"]["fixes"].append("declared EPUB cover applied")
                    book_id = wdb.add_book(
                        stamps.get("title") or "Unknown",
                        stamps.get("authors") or [],
                        formats=[str(candidate)],
                        cover=cover,
                        identifiers=(
                            {"isbn": stamps["isbn"]} if stamps.get("isbn") else None
                        ),
                        language=stamps.get("language"),
                        pubdate=stamps.get("pubdate"),
                        publisher=stamps.get("publisher"),
                    )
                    entry["import"]["imported_id"] = book_id
                    imported.append((path, book_id))
                    # The pathway's reset, scoped to the ids this run imported.
                    entry["import"]["clears"]["tags_removed"] = wdb.clear_tags(book_id)
                    entry["import"]["clears"]["rating_cleared"] = wdb.clear_rating(
                        book_id
                    )
                    provenance = entry.get("provenance")
                    if provenance:
                        changed = wdb.set_custom_column(book_id, "#source", provenance)
                        if not changed:
                            # A matching add-book default is already in this
                            # transaction. Clear just that value and require a
                            # real write to prove the stamp landed.
                            changed = wdb.set_custom_column(
                                book_id, "#source", None
                            ) and (
                                wdb.set_custom_column(book_id, "#source", provenance)
                            )
                        if not changed:
                            raise RuntimeError(
                                f"#source stamp {provenance!r} for book "
                                f"{book_id} ({os.path.basename(path)}) "
                                "wrote no state; the import batch rolls "
                                "back"
                            )
                    wdb.add_custom_column_values(book_id, "#audience", [audience])
                    entry["import"]["fixes"].append("filename-derived stamps applied")
                ids = [book_id for _, book_id in imported]
                after = capture_catalogue(wdb, detail_book_ids=ids)
                changes = acquisition.catalogue_change(before, after, added=ids)
                uuids = {
                    row.book_id: next(
                        json.loads(f.detail_json)
                        for f in row.fields
                        if f.field == "book.uuid"
                    )
                    for row in after.books
                    if row.book_id in ids
                }
                receipt = {
                    "schema": acquisition.RECEIPT_SCHEMA,
                    "approval": manifest.review_identity(man),
                    "library": target_library,
                    "catalogue": changes,
                    "books": {},
                    "history": [],
                }
                for path, book_id in imported:
                    entry = manifest.file_by_path(man, path)
                    fmt = entry["format"]
                    candidate = acquisition.content(candidates[path])
                    installed_path = wdb.catalogued_format_path(book_id, fmt)
                    installed = acquisition.content(installed_path)
                    if installed != candidate or not uuids.get(book_id):
                        raise ValueError(
                            f"{path}: installed format or UUID did not verify"
                        )
                    artifacts = {fmt: installed}
                    preserve_rows.append(
                        {
                            "uuid": uuids[book_id],
                            "fmt": fmt,
                            "content": installed,
                            "path": installed_path,
                        }
                    )
                    cover_path = Path(wdb.book_dir_path(book_id)) / "cover.jpg"
                    if cover_path.is_file():
                        artifacts["@cover"] = acquisition.content(cover_path)
                    receipt["books"][path] = {
                        "book_id": book_id,
                        "uuid": uuids[book_id],
                        "reviewed": entry["source"],
                        "candidate": candidate,
                        "artifacts": artifacts,
                        "outcome": entry["import"],
                        "repair_applied": path in flip_set,
                    }
                # Persist exact identities before the DB commit. If the
                # process stops after commit, the next run verifies them
                # before promoting this journal to a committed receipt.
                acquisition.save_receipt(journal_path, receipt)
    except Exception as e:
        # The batch rolled back, so the library was never modified (and
        # since cquarry 1.15 no orphaned book directories survive it
        # either). The backup is the belt-and-braces restore point.
        print(
            f"ERROR: import failed; the batch rolled back and nothing was "
            f"written ({e}). Pre-run backup: {backup}.",
            file=sys.stderr,
        )
        return 1

    if receipt is None:
        print("No approved files to import.")
        return 0
    try:
        with CalibreDB(db_path) as db:
            acquisition.check_receipt(man, db, receipt)
            library_uuid = db.get_library_uuid()
        for path, row in receipt["books"].items():
            if row["repair_applied"]:
                entry = manifest.file_by_path(man, path)
                for repair in entry["lossy"]["repairs"]:
                    repair["applied"] = True
        man["decisions_needed"] = [
            decision
            for decision in man["decisions_needed"]
            if decision["kind"] != "lossy_consent"
        ]
        acquisition.save_receipt(approved_receipt, receipt)
        manifest.save(man, manifest_path)
        journal_path.unlink(missing_ok=True)
    except acquisition.EVIDENCE_ERRORS as exc:
        print(
            f"ERROR: could not verify or preserve the import receipt: {exc}",
            file=sys.stderr,
        )
        return 1

    preservation_count = 0
    if preservation_store and preserve_rows:
        preservation_count = preserve.import_receipts(
            preservation_store,
            library_uuid=library_uuid,
            rows=preserve_rows,
            library_root=os.path.dirname(db_path),
            db_path=db_path,
        )

    deferrals = {
        decision.get("file"): decision
        for decision in man["decisions_needed"]
        if decision["kind"] == "metadata_download"
        and decision.get("detail") == "deferred_to_phase3"
        and isinstance(decision.get("file"), str)
    }
    downloads_allowed = not no_download and guards.calibre_running() is False
    for path in man["approved_for_import"]:
        entry = manifest.file_by_path(man, path)
        if entry is None or entry["import"]["download_outcome"] is not None:
            continue
        book_id = entry["import"]["imported_id"]
        if not book_id:
            continue
        isbn = (entry["stamps"] or {}).get("isbn")
        outcome = "deferred_to_phase3"
        deferral = deferrals.get(path)
        if downloads_allowed and isbn and deferral is None:
            opf_dir = manifest.manifests_dir(os.path.dirname(db_path))
            os.makedirs(opf_dir, exist_ok=True)
            opf_path = os.path.join(opf_dir, f"_download_{book_id}.opf")
            try:
                outcome = run._fetch_metadata(isbn, opf_path)
                if outcome == "ok":
                    with CalibreDB(db_path) as db:
                        acquisition.check_receipt(man, db, receipt)
                    if guards.calibre_running() is not False:
                        outcome = "failed"
                    else:
                        if backup is None:
                            rc, backup = guards.preflight_write_rails(
                                db_path,
                                backup_dir=backup_dir,
                                require_backup=True,
                                context_label="phase 2 metadata download",
                            )
                            if rc:
                                return rc
                        if not run._apply_opf(book_id, opf_path, db_path):
                            outcome = "failed"
            except acquisition.EVIDENCE_ERRORS as exc:
                print(
                    f"ERROR: phase 2 metadata download for book #{book_id}: {exc}",
                    file=sys.stderr,
                )
                return 1
            finally:
                Path(opf_path).unlink(missing_ok=True)
        entry["import"]["download_outcome"] = outcome
        if deferral is not None:
            deferral["book_id"] = book_id
        elif outcome != "ok":
            manifest.add_decision(
                man,
                "metadata_download",
                file=path,
                book_id=book_id,
                detail=outcome,
            )
        else:
            db = CalibreDB(db_path)
            try:
                book = db.get_book(book_id)
                downloaded_authors = (book or {}).get("authors") or []
                stamped = (entry["stamps"] or {}).get("authors") or []
                if downloaded_authors != stamped:
                    entry["import"]["clobber_watch"] = {
                        "stamped": stamped,
                        "post_download": downloaded_authors,
                    }
            finally:
                db.close()
        receipt["books"][path]["outcome"] = entry["import"]
        acquisition.save_receipt(approved_receipt, receipt)
        manifest.save(man, manifest_path)

    if receipt["catalogue"]["unknown_coverage"]:
        print(
            "Catalogue coverage unavailable: "
            + ", ".join(receipt["catalogue"]["unknown_coverage"]),
            file=sys.stderr,
        )
    if not quiet:
        # #299: read the backup back from disk and print the on-disk
        # name (with its size as the proof of the read), so a caller
        # copying the printed path finds the file.
        summary = f"Phase 2: imported {len(imported)} book(s)"
        if backup is not None:
            name = os.path.basename(backup)
            try:
                summary += f"; backup {name} ({os.path.getsize(backup)} bytes)"
            except OSError:
                summary += f"; backup {name} (not re-readable)"
        print(f"{summary}.")
        for path, book_id in imported:
            print(f"  {os.path.basename(path)} -> book {book_id}")
        line = preserve.preservation_line(preservation_count, preservation_store)
        if line is not None:
            print(line)
        pending = len(man["decisions_needed"])
        if pending:
            print(f"{pending} decision(s) queued for phase 3.")
    return 0


# ---------------------------------------------------------------------------
# phase 3: curation, then the mechanical pass
# ---------------------------------------------------------------------------
