"""Phase 2: import the signed, sealed manifest as one batch().

The bodies here were ``cquarry_cli.run``'s until the #153 split; the
run module stays the import and patch surface. The seam rule: every
name tests patch on ``cquarry_cli.run`` is referenced through the
facade (``run.<name>``) at call time, so
``mock.patch("cquarry_cli.run.<name>")`` keeps intercepting. Never
import those helpers directly here.
"""

from __future__ import annotations

import filecmp
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from cquarry_cli import guards, manifest, opf_apply, run
from cquarry_cli.manifest import DEFAULT_AUDIENCE
from cquarry_cli.run_phases.phase1 import _replace_repaired_epub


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
    except subprocess.TimeoutExpired:
        # A hung lookup is a failure, not an ambiguity: there is nothing
        # to disambiguate.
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


def _recover_committed_ids(man, db_path: str, files: list[str]) -> int:
    """The #91 recovery pass: for each pending journal file, the book
    whose format is byte-identical AND whose #source, title, and authors
    all agree with the manifest's own record is the interrupted pass's
    commit; its id returns to the manifest. Anything less agreeing stays
    untouched -- the byte-identity floor refuses it on the retry, the
    same honest wall as before."""
    from cquarry.db import CalibreDB
    from cquarry.helpers import unpipe_author

    journal_paths = {os.path.abspath(p) for p in files}
    pending = {}
    for p in man["approved_for_import"]:
        entry = manifest.file_by_path(man, p)
        if (
            entry is not None
            and not entry["import"]["imported_id"]
            and os.path.abspath(p) in journal_paths
        ):
            pending[p] = entry
    if not pending:
        return 0
    db = CalibreDB(db_path)
    try:
        try:
            sources = db.load_custom_column("#source") or {}
        except ValueError:
            # A library without the #source column: the stamp half of
            # the check degenerates; bytes + title + authors still bind.
            sources = {}
        books = {book["id"]: book for book in db.get_all_books()}
        by_format: dict[str, list[tuple[str, int]]] = {}
        for candidate, book_id in db.format_path_index().items():
            fmt = Path(candidate).suffix.lstrip(".").upper()
            if book_id in books:
                by_format.setdefault(fmt, []).append((candidate, book_id))
        recovered = 0
        for path, entry in pending.items():
            fmt = entry["format"]
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            stamps = entry.get("stamps") or {}
            provenance = entry.get("provenance") or ""
            title = (stamps.get("title") or "").strip() or "Unknown"
            authors = {
                unpipe_author(author.strip()).lower()
                for author in (stamps.get("authors") or [])
                if author.strip()
            }
            for candidate, book_id in by_format.get(fmt, []):
                book = books[book_id]
                if book.get("title") != title:
                    continue
                if {
                    unpipe_author(author).lower()
                    for author in (book.get("authors") or [])
                } != authors:
                    continue
                if (sources.get(book_id) or "") != provenance:
                    continue
                try:
                    candidate_size = os.path.getsize(candidate)
                except OSError:
                    continue
                if candidate_size != size or not filecmp.cmp(
                    path, candidate, shallow=False
                ):
                    continue
                entry["import"]["imported_id"] = book_id
                recovered += 1
                break
        return recovered
    finally:
        db.close()


def run_phase2(
    manifest_path: str,
    db_path: str,
    *,
    backup_dir: str | None = None,
    audience: str = DEFAULT_AUDIENCE,
    no_download: bool = False,
    quiet: bool = False,
) -> int:
    """Import the manifest's approved files. Guards first: signed,
    decisions_needed empty, Calibre closed; --backup-dir mandatory."""
    try:
        man = manifest.load(manifest_path)
    except (OSError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if not man["signed"]:
        print(
            "ERROR: the manifest is not signed; sign the phase-1 report "
            "(the signature is the standing lossy consent) before phase 2.",
            file=sys.stderr,
        )
        return 2
    # metadata_download entries are phase 2's own product (phase 3's
    # input); every other kind predates the import and blocks it. Two
    # exceptions. A lossy_consent the reviewer resolved in-manifest
    # ("resolution": "apply"): that resolution IS the consent, and the
    # strips are driven below instead of blocking the import. And a
    # duplicate decision on a file the mint already refused (issue #60):
    # the verdict IS the resolution -- duplicate_refused plus the match
    # named in the decision's detail is the durable record, and the
    # approved list already excludes the file -- so it is not open work.
    # A duplicate decision pointing at any other verdict (a stale or
    # hand-edited pairing) still blocks, fail-closed.
    dup_refused = {
        f.get("path") for f in man["files"] if f.get("verdict") == "duplicate_refused"
    }
    blockers = [
        d
        for d in man["decisions_needed"]
        if d["kind"] != "metadata_download"
        and not (d["kind"] == "lossy_consent" and d.get("resolution") == "apply")
        and not (d["kind"] == "duplicate" and d.get("file") in dup_refused)
    ]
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
    if pending or lossy_consents:
        # The re-drive is scoped to THIS manifest's files (#108): bindery's
        # sweep walks whatever tree it is handed, so handing it the
        # downloads root let one trigger apply repairs -- lossy strips
        # included -- to every EPUB under it, including other mints'
        # completed/ staging trees and _quarantine/ refusals whose consent
        # records never covered this pass. The trigger files stage into a
        # temp slice (one file per subdir, so repeated basenames cannot
        # collide), bindery drives that slice only, and the repaired bytes
        # copy back onto the real files before the flip gate judges them.
        staged: dict[str, str] = {}
        copy_failed: set[str] = set()
        flip_set = pending | (lossy_consents & approved)
        with tempfile.TemporaryDirectory(prefix="cquarry-redrive-") as staging_dir:
            stage = os.path.realpath(staging_dir)
            for i, path in enumerate(sorted(flip_set)):
                sub = os.path.join(stage, str(i))
                os.makedirs(sub, exist_ok=True)
                staged_path = os.path.join(sub, os.path.basename(path))
                shutil.copy2(path, staged_path)
                staged[os.path.abspath(staged_path)] = os.path.abspath(path)
            shape = run._bindery_phase1(stage, apply_lossy=True)
            for b in shape.get("books", []):
                if isinstance(b, dict):
                    real = staged.get(os.path.abspath(str(b.get("path") or "")))
                    if real is not None:
                        # The records ride the REAL paths from here on;
                        # the flip gate reads manifest paths.
                        b["path"] = real
            # A staged repair lands only when it copies back: a failed
            # copy joins the flip pass's failures below, whatever its
            # record says.
            for staged_path, real in staged.items():
                try:
                    _replace_repaired_epub(Path(staged_path), Path(real).resolve())
                except OSError as e:
                    copy_failed.add(real)
                    print(
                        f"ERROR: could not copy the repaired file back to "
                        f"{os.path.basename(real)}: {e}",
                        file=sys.stderr,
                    )
        books_by_path = {
            os.path.abspath(str(b.get("path") or "")): b
            for b in shape.get("books", [])
            if isinstance(b, dict)
        }
        # The refuse/flip pass judges the per-book record bindery's
        # re-drive wrote: `applied` true with an accept/partial status
        # and a summary means the strips landed (a still-fatal partial
        # is never applied; stamping it applied would import an
        # unrepaired file, issue #84). A book the re-drive reads CLEAN
        # -- audit clean, no repair record at all, or an explicit
        # nochange -- is satisfied, not refused: the preemption class
        # (#19, a same-day sweep got there first) and this pass's own
        # retry after a sibling failed both land here, which is what
        # breaks the old retry deadlock. An `equal` verdict is NOT
        # satisfied: bindery's equal branch SKIPS the apply (its bar
        # said no change was warranted, which for the dead-font strip
        # means the consented strip never landed), so it refuses like
        # any other unapplied repair.
        failed: list[str] = []
        # The nochange-with-measured-errors class (issue #233): the
        # re-drive changed nothing and bindery still reports the book as
        # less than clean, so the refusal is named apart from the
        # unapplied repairs instead of sending the operator probing.
        # Path -> the book status bindery reported.
        nochange_residual: dict[str, str] = {}
        for path in sorted(flip_set):
            absolute = os.path.abspath(path)
            if absolute in copy_failed:
                failed.append(path)
                continue
            book = books_by_path.get(absolute)
            repair = book.get("repair") if isinstance(book, dict) else None
            book_clean = isinstance(book, dict) and book.get("status") == "clean"
            nochange = isinstance(repair, dict) and repair.get("status") == "nochange"
            already_clean = book_clean and (repair is None or nochange)
            if not already_clean and (
                not isinstance(repair, dict)
                or not repair.get("applied")
                or repair.get("status") not in ("accept", "partial")
                or not (repair.get("summary") or "").strip()
            ):
                failed.append(path)
                if nochange and isinstance(book, dict):
                    nochange_residual[path] = str(book.get("status") or "unknown")
                continue
            entry = manifest.file_by_path(man, path)
            for record in entry["lossy"]["repairs"]:
                record["applied"] = True
        if failed:
            # Durable before the exit: the succeeded files' strips
            # already happened on disk, so their flips record, and each
            # failure carries its own manual_repair decision the
            # blockers filter enforces on the retry (the old shape
            # returned WITHOUT saving; the retry's nochange reports then
            # deadlocked the batch forever, issue #84).
            for path in failed:
                if not any(
                    d["kind"] == "manual_repair" and d.get("file") == path
                    for d in man["decisions_needed"]
                ):
                    if path in nochange_residual:
                        detail = (
                            "bindery's re-drive made no change and still reports "
                            f"the book as {nochange_residual[path]} (repair "
                            "nochange): the consented strip leaves errors bindery "
                            "will not clear; fix the file by hand or exclude it "
                            "from the batch"
                        )
                    else:
                        detail = (
                            "bindery could not apply the pending repair "
                            "(still-fatal, refused, or bindery's equal "
                            "bar skipped it): fix the file by hand or "
                            "exclude it from the batch"
                        )
                    manifest.add_decision(
                        man, "manual_repair", file=path, detail=detail
                    )
            manifest.save(man, manifest_path)
            print(
                "ERROR: bindery could not apply the pending repairs to "
                f"{len(failed)} file(s) "
                f"({', '.join(os.path.basename(p) for p in failed)}); "
                "nothing was imported. The pass recorded what it did; "
                "resolve the manual_repair decision(s), then re-sign.",
                file=sys.stderr,
            )
            if nochange_residual:
                statuses = ", ".join(sorted(set(nochange_residual.values())))
                print(
                    f"  {len(nochange_residual)} of those made no change and "
                    f"still measure errors (repair nochange, book {statuses}): "
                    + ", ".join(os.path.basename(p) for p in nochange_residual),
                    file=sys.stderr,
                )
            return 1
        man["decisions_needed"] = [
            d for d in man["decisions_needed"] if d["kind"] != "lossy_consent"
        ]
        # Durable before the import: a crash after this point must not
        # re-drive the strips on a resume (save re-seals the signed
        # manifest).
        manifest.save(man, manifest_path)

    # #91: the recovery pass rides a journal written just before the
    # batch. A crash (or a failed save) between the import commit and
    # the manifest save used to strand the committed books without
    # their ids: the retry refused on the byte-identity floor and phase
    # 3 refused for lack of ids. On a retry, a byte-identical library
    # match whose #source, title, and authors all agree with the
    # manifest's own record restores the id instead of refusing.
    journal_path = f"{manifest_path}.import-journal.json"
    journal = None
    try:
        with open(journal_path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("manifest") == os.path.abspath(
            manifest_path
        ):
            journal = data
    except OSError, json.JSONDecodeError:
        journal = None
    if journal:
        recovered = _recover_committed_ids(man, db_path, journal.get("files") or [])
        if recovered:
            print(
                f"Recovered {recovered} committed import(s) from the "
                "interrupted pass's journal; the manifest carries their "
                "ids again.",
                file=sys.stderr,
            )
            manifest.save(man, manifest_path)
    # The fresh journal for THIS attempt: a fault before the commit
    # leaves a journal whose files recover nothing, and the next attempt
    # overwrites it; the durable save after the batch is what removes it.
    with open(journal_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "manifest": os.path.abspath(manifest_path),
                "files": [os.path.abspath(p) for p in man["approved_for_import"]],
            },
            f,
        )

    from cquarry.write import WritableCalibreDB

    imported: list[tuple[str, int]] = []
    vanished: list[str] = []
    try:
        with WritableCalibreDB(db_path) as wdb:
            with wdb.batch():
                for path in man["approved_for_import"]:
                    entry = manifest.file_by_path(man, path)
                    if entry is None or entry["import"]["imported_id"]:
                        continue  # resumable: already imported
                    if not os.path.exists(path):
                        manifest.add_decision(
                            man,
                            "manual_repair",
                            file=path,
                            detail="approved file vanished since phase 1",
                        )
                        vanished.append(path)
                        continue
                    stamps = entry["stamps"] or {}
                    # The GUI add door catalogues a declared EPUB cover on
                    # import; the verb door owns the same extraction now
                    # (issue #34). A file with no declared cover imports
                    # uncovered exactly as before (has_cover=0; the library
                    # linter's EVERY_BOOK_COVER check is the surfacing
                    # mechanism), and the extractor never raises.
                    cover = (
                        run.declared_epub_cover(path)
                        if entry["format"] == "EPUB"
                        else None
                    )
                    if cover is not None:
                        entry["import"]["fixes"].append("declared EPUB cover applied")
                    book_id = wdb.add_book(
                        stamps.get("title") or "Unknown",
                        stamps.get("authors") or [],
                        formats=[path],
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

    # The resume record goes to disk BEFORE the download segment: the
    # downloads are unguarded subprocess work, and a crash there must not
    # cost the imported ids (a rerun would re-import or refuse on the
    # byte-identity floor).
    manifest.save(man, manifest_path)
    # The batch is durable in the manifest now; the #91 journal's job is
    # done. A crash before this line left it in place for the retry's
    # recovery pass.
    try:
        os.unlink(journal_path)
    except OSError:
        pass

    # The download segment: per-book, Calibre-open-safe, never a guess.
    # Include journal-recovered imports and any earlier imports whose
    # metadata outcome was never saved. If Calibre opened since commit,
    # defer the downloads to phase 3.
    from cquarry.db import CalibreDB

    deferrals = {
        decision.get("file"): decision
        for decision in man["decisions_needed"]
        if decision["kind"] == "metadata_download"
        and decision.get("detail") == "deferred_to_phase3"
        and isinstance(decision.get("file"), str)
    }
    downloads_allowed = not no_download and not guards.calibre_running()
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
            outcome = run._fetch_metadata(isbn, opf_path)
            if outcome == "ok" and not run._apply_opf(book_id, opf_path, db_path):
                outcome = "failed"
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
        manifest.save(man, manifest_path)

    if not quiet:
        # #299: read the backup back from disk and print the on-disk
        # name (with its size as the proof of the read), so a caller
        # copying the printed path finds the file.
        try:
            backup_note = (
                f"backup {os.path.basename(backup)} ({os.path.getsize(backup)} bytes)"
            )
        except OSError:
            backup_note = f"backup {os.path.basename(backup)} (not re-readable)"
        print(f"Phase 2: imported {len(imported)} book(s); {backup_note}.")
        for path, book_id in imported:
            print(f"  {os.path.basename(path)} -> book {book_id}")
        for path in vanished:
            print(
                f"  APPROVED FILE MISSING: {os.path.basename(path)} "
                "(manual_repair decision queued; see phase 3)."
            )
        pending = len(man["decisions_needed"])
        if pending:
            print(f"{pending} decision(s) queued for phase 3.")
    if vanished:
        # #320: an approved file vanishing between phase 1 and phase 2 is
        # a partial import, not a clean pass; exit 1 so the lane stops
        # instead of reading the summary as success.
        print(
            f"ERROR: {len(vanished)} approved file(s) vanished since phase 1; "
            "imported the rest, queued manual_repair decision(s).",
            file=sys.stderr,
        )
        return 1
    return 0


# ---------------------------------------------------------------------------
# phase 3: curation, then the mechanical pass
# ---------------------------------------------------------------------------
