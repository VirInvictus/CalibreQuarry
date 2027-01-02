"""Phase 3: curate, reconcile, and re-validate to zero errors.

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
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from cquarry_cli import acquisition, guards, manifest, run, writeops
from cquarry_cli.intake import (
    reconcile_file_metadata,
    validate_metadata,
)
from cquarry_cli.run_phases import checkpoints


def _precedent_tags(db_path: str, authors: list[str]) -> list[str]:
    """Tags shared by the same author's other books (tag-by-precedent).

    The four-table JOIN is cquarry's since 1.22 (CalibreDB.precedent_tags;
    the frontend-only split owns every SQL read, and this was the last
    unrecorded raw-SQL read in the tier). This wrapper only opens the
    read-only connection."""
    from cquarry.db import CalibreDB

    db = CalibreDB(db_path)
    try:
        return db.precedent_tags(authors)
    finally:
        db.close()


def _prompt_answers(db_path: str, dossiers: list[dict]) -> dict[int, dict]:
    """Interactive decision gates (tag-by-precedent, description rewrite,
    field fixes). Only used on a TTY; scripts pass --answer-file."""
    answers: dict[int, dict] = {}
    for d in dossiers:
        b = d["book"]
        print(f"\n=== {b['id']}: {b['title']} ===")
        suggestions = _precedent_tags(db_path, b["authors"])
        if suggestions:
            print(f"  precedent tags: {', '.join(suggestions)}")
        raw = input("tags (comma-separated, empty to skip): ").strip()
        entry: dict[str, Any] = {}
        if raw:
            entry["tags"] = [t.strip() for t in raw.split(",") if t.strip()]
        raw = input("replace description with pasted HTML? (empty = keep): ").strip()
        if raw:
            entry["comments_html"] = raw
        answers[b["id"]] = entry
    return answers


def _reviewed_receipt(man, manifest_path, association_path):
    path = acquisition.receipt_path(manifest_path)
    if path.exists():
        return acquisition.load_receipt(path)
    if man["schema"] != manifest.LEGACY_SCHEMA_NAME or association_path is None:
        raise ValueError(
            "phase 3 requires a committed receipt or reviewed legacy associations"
        )
    with open(association_path, encoding="utf-8") as stream:
        associations = json.load(stream)
    if (
        not isinstance(associations, dict)
        or associations.get("schema") != "acquisition-association/1"
        or not isinstance(associations.get("books"), dict)
    ):
        raise ValueError("invalid reviewed legacy associations")
    return {
        "schema": acquisition.RECEIPT_SCHEMA,
        "approval": manifest.review_identity(man),
        "library": associations.get("library"),
        "books": associations["books"],
        "catalogue": {},
        "history": [],
        "legacy": True,
    }


def _backup_artifacts(db, book_ids, receipt, backup_dir):
    """Keep originals of all scoped formats and covers before any curation."""
    destination = Path(tempfile.mkdtemp(prefix="phase3-files-", dir=backup_dir))
    expected = {row["book_id"]: row["artifacts"] for row in receipt["books"].values()}
    for book_id in book_ids:
        folder = destination / str(book_id)
        folder.mkdir()
        for fmt, original in acquisition.book_artifacts(db, book_id).items():
            copy = folder / original.name
            acquisition.fingerprint(original, copy_to=copy)
            if acquisition.content(copy) != expected[book_id][fmt]:
                raise ValueError(f"book #{book_id} changed while backing up {fmt}")
    return destination


def _detailed_fields(snapshot):
    return {
        book.book_id: {
            item.field: json.loads(item.detail_json)
            for item in book.fields
            if item.field in ("formats", "pages") and item.detail_json is not None
        }
        for book in snapshot.books
        if any(item.detail_json is not None for item in book.fields)
    }


def _pages_invalidated(before, after, previous, current):
    """Permit the page-cache change caused by replacing one file's bytes."""
    old_pages, new_pages = before.get("pages"), after.get("pages")
    if not isinstance(old_pages, dict) or not isinstance(new_pages, dict):
        return False
    name = old_pages.get("format")
    if not isinstance(name, str):
        return False
    fmt = name.upper()
    old_file, new_file = previous.get(fmt), current.get(fmt)
    if not old_file or not new_file or old_file == new_file:
        return False
    old_size, new_size = old_file["size"], new_file["size"]
    if old_pages.get("format_size") != old_size or old_pages.get("needs_scan") != 0:
        return False
    if new_pages != old_pages | {"format_size": new_size, "needs_scan": 1}:
        return False
    old_format = [row for row in before.get("formats", ()) if row["format"] == fmt]
    new_format = [row for row in after.get("formats", ()) if row["format"] == fmt]
    return (
        len(old_format) == 1
        and old_format[0]["uncompressed_size"] == old_size
        and new_format == [old_format[0] | {"uncompressed_size": new_size}]
    )


def _verify_and_record_stage(
    man,
    receipt,
    receipt_path,
    db_path,
    name,
    before,
    rc,
    *,
    expiry=None,
    evidence=None,
):
    """Record one mechanical stage once the catalogue and files check out.

    ``expiry`` is the trash clock read before a stage that runs calibredb;
    other stages leave it None and no preference may change."""
    from cquarry.catalogue import capture_catalogue
    from cquarry.db import CalibreDB

    with CalibreDB(db_path) as db:
        ids = acquisition.check_receipt(man, db, receipt, match_files=False)
        old_details = _detailed_fields(before) if name == "reconcile" else {}
        after = capture_catalogue(db, detail_book_ids=old_details)
        new_details = _detailed_fields(after) if old_details else {}
        updates = {book_id: frozenset({"formats"}) for book_id in ids}
        files = {}
        for row in receipt["books"].values():
            book_id = row["book_id"]
            previous = row["artifacts"]
            current = acquisition.artifact_contents(db, book_id)
            if set(current) != set(previous):
                raise ValueError(
                    f"{name} changed the format or cover set of book #{book_id}"
                )
            if current != previous:
                files[str(book_id)] = {"before": previous, "after": current}
            if book_id in old_details and _pages_invalidated(
                old_details[book_id], new_details.get(book_id, {}), previous, current
            ):
                updates[book_id] |= {"pages"}
        changes = acquisition.catalogue_change(
            before,
            after,
            updates=updates.items(),
            expiry_change=acquisition.trash_expiry_change(expiry, db),
        )
        changes["files"] = files
        for row in receipt["books"].values():
            change = files.get(str(row["book_id"]))
            if change:
                row["artifacts"] = change["after"]
        started = receipt.pop("running", None) or {}
        receipt["history"].append(
            {
                "phase": name,
                "exit_code": rc,
                "when": checkpoints.now(),
                "state_before": started.get("state"),
                "state": checkpoints.book_state(db, receipt),
                **changes,
                **(evidence or {}),
            }
        )
        acquisition.save_receipt(receipt_path, receipt)
        if changes["unknown_coverage"]:
            print(
                f"{name} catalogue coverage unavailable: {', '.join(changes['unknown_coverage'])}",
                file=sys.stderr,
            )


def _before_mechanical(man, receipt, db_path, label, *, start=None, detail_ids=()):
    """``start`` is saved as ``running``: an interrupted stage has to be
    visible, because it may have changed files the receipt doesn't know."""
    from cquarry.catalogue import capture_catalogue
    from cquarry.db import CalibreDB

    with CalibreDB(db_path) as db:
        acquisition.check_receipt(man, db, receipt)
        baseline = capture_catalogue(db, detail_book_ids=detail_ids)
        expiry = acquisition.trash_expiry(db)
    rc, _ = guards.preflight_write_rails(
        db_path, check_calibre=True, context_label=label
    )
    if rc:
        raise ValueError(f"{label} stopped before writing")
    if start is not None:
        path, details = start
        with CalibreDB(db_path) as db:
            receipt["running"] = {
                "when": checkpoints.now(),
                "state": checkpoints.book_state(db, receipt),
                **details,
            }
        acquisition.save_receipt(path, receipt)
    return baseline, expiry


def _csv(ids) -> str:
    return ",".join(str(i) for i in ids)


def _rebaseline_receipt(man, db, receipt, manifest_path) -> None:
    """Adopt the library's current files as the receipt's recorded state
    for every approved book (issue #546).

    ``--resume`` exists to finish a broken apply, but its strict file
    check refused the moment the apply's own committed stages had
    changed the library in a way no stage record had re-sealed -- every
    cover-bearing partial apply was unresumable, and the only way back
    was redoing the stages by hand OUTSIDE the verb's evidence rails.
    The adoption keeps every structural guard (the approval identity,
    the library identity, book presence, the UUID match -- all checked
    by the caller first) and records exactly what moved, one history
    entry naming every before/after, so the batch record shows what was
    vouched for."""
    adopted = {}
    for entry in man["files"]:
        path = entry["path"]
        row = receipt["books"].get(path)
        if row is None:
            continue
        current = acquisition.artifact_contents(db, row["book_id"])
        if current == row["artifacts"]:
            continue
        adopted[str(row["book_id"])] = {
            "before": row["artifacts"],
            "after": current,
        }
        row["artifacts"] = current
    if not adopted:
        return
    print(
        f"Rebaselined {len(adopted)} book(s): the receipt now records the "
        "library's current files."
    )
    receipt["history"].append(
        {
            "phase": "resume-rebaseline",
            "when": checkpoints.now(),
            "books": adopted,
        }
    )
    acquisition.save_receipt(acquisition.receipt_path(manifest_path), receipt)


def _stage_targets(receipt, db_path, stage, resume, quiet):
    """The books this run gives a stage, and the tool versions it runs with."""
    from cquarry.db import CalibreDB

    versions = checkpoints.tools(stage)
    if not resume:
        return checkpoints.concerned(receipt, stage), versions
    with CalibreDB(db_path) as db:
        state = checkpoints.book_state(db, receipt)
    targets = checkpoints.unfinished(receipt, stage, state, versions)
    if not quiet:
        kept = len(checkpoints.concerned(receipt, stage)) - len(targets)
        print(
            f"{stage}: {len(targets)} book(s) to run"
            + (f", {kept} unchanged since the last run" if kept else "")
        )
    return targets, versions


def _trouble(proc) -> dict:
    """The end of a failed tool's output, for the receipt. Kept generous
    (issue #547: a 20-line/2000-character cap cut tracebacks mid-path,
    which is exactly the part that names the real failure)."""
    if proc.returncode in (0, None):
        return {}
    lines = f"{proc.stdout or ''}\n{proc.stderr or ''}".strip().splitlines()
    return {"detail": "\n".join(lines[-200:])[-20000:]}


def _bindery_advisory(bindery, report_path):
    """Classify a bindery exit 2 as advisory when its trouble is only the
    residuals the seal already adjudicated (issue #548).

    Phase 1 adjudicated the batch's cosmetic residuals (the errors-are-
    nits class flips at seal), so a mechanical re-sweep that finds
    NOTHING NEW -- nothing applied, nothing needing a decision, no
    unreadable or rejected book, and a residual count that only carries
    ``nochange``/``equal`` books -- must not fail the stage. Reads the
    report the stage now writes beside the receipt
    (``<manifest>.bindery-phase3-report.json``); any other shape, a
    report that cannot be read, or a single new problem stays a
    failure."""
    if bindery.returncode != 2 or not report_path:
        return False, {}
    try:
        with open(report_path, encoding="utf-8") as f:
            report = json.load(f)
    except OSError, json.JSONDecodeError:
        return False, {}
    if not isinstance(report, dict) or report.get("decisions_needed"):
        return False, {}
    summary = report.get("summary")
    repair = summary.get("repair") if isinstance(summary, dict) else None
    if not isinstance(repair, dict):
        return False, {}
    if any(
        repair.get(key)
        for key in (
            "accepted",
            "applied",
            "partial",
            "unvalidated",
            "errors",
            "unreadable",
            "rejected",
        )
    ):
        return False, {}
    if not (repair.get("nochange", 0) + repair.get("equal", 0)):
        return False, {}
    return True, {"advisory": True, "repair": repair}


def _named_books(message: str) -> set[int]:
    """The books a validator message is about; empty for library-wide ones."""
    if found := re.match(r"#(\d+) ", message):
        return {int(found[1])}
    if found := re.search(r" appears on books: ([\d,]+)$", message):
        return {int(n) for n in found[1].split(",")}
    return set()


def _record_validation(receipt, receipt_path, db_path, rc) -> None:
    """Keep the validator's verdict, split into this batch and other books."""
    from cquarry.db import CalibreDB

    entry = {"phase": "validation", "exit_code": rc, "when": checkpoints.now()}
    entry["tools"] = checkpoints.tools("validation")
    if rc == 1:
        report = run.capture(
            validate_metadata.validate_library, [db_path, "--format", "json"]
        )
        try:
            errors = json.loads(report.stdout)["errors"]
        except KeyError, TypeError, ValueError:
            errors = None
        if errors:
            batch = {row["book_id"] for row in receipt["books"].values()}
            entry["errors"], entry["other_errors"] = [], 0
            for error in errors:
                named = _named_books(error["message"])
                if named and not named & batch:
                    entry["other_errors"] += 1
                else:
                    entry["errors"].append(
                        {
                            "code": error["code"],
                            "message": error["message"],
                            "books": sorted(named & batch),
                        }
                    )
    with CalibreDB(db_path) as db:
        entry["state_before"] = entry["state"] = checkpoints.book_state(db, receipt)
    receipt["history"].append(entry)
    acquisition.save_receipt(receipt_path, receipt)


def _recovery_hint(manifest_path, db_path, reconcile) -> str:
    """The recovery command, when reconcile reported its database backup."""
    prefix = "Database backup: "
    backup = next(
        (
            line[len(prefix) :]
            for line in (reconcile.stdout or "").splitlines()
            if line.startswith(prefix)
        ),
        None,
    )
    if backup is None:
        return ""
    command = shlex.join(
        [
            "cquarry",
            "run",
            "phase3",
            "--manifest",
            manifest_path,
            "--db",
            db_path,
            "--recover-reconcile",
            backup,
        ]
    )
    return (
        "\nThe reconciled files are not in the receipt yet. Do not repeat the "
        f"curation; inspect the change and record it with:\n  {command}"
    )


def recover_reconcile(
    manifest_path: str, db_path: str, database_backup: str, *, quiet: bool = False
) -> int:
    """Record a reconcile whose file work finished but whose evidence was refused.

    The only write is the receipt. The backup reconcile took must match the
    catalogue recorded after the Bindery stage, the library may differ from
    it only as reconcile allows, and every file must read back in sync."""
    try:
        with acquisition.batch_lock(manifest_path):
            return _recover_reconcile(
                str(Path(manifest_path).resolve()),
                db_path,
                database_backup,
                quiet=quiet,
            )
    except acquisition.EVIDENCE_ERRORS as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


def _recover_reconcile(manifest_path, db_path, database_backup, *, quiet):
    from cquarry.catalogue import capture_catalogue
    from cquarry.db import CalibreDB

    man = manifest.load(manifest_path)
    if not man["signed"]:
        raise ValueError("phase 3 requires a signed approval")
    receipt_file = acquisition.receipt_path(manifest_path)
    receipt = acquisition.load_receipt(receipt_file)
    rc, _ = guards.preflight_write_rails(
        db_path, check_calibre=True, context_label="phase-3 recovery"
    )
    if rc:
        return rc
    with CalibreDB(db_path) as db:
        ids = acquisition.check_receipt(man, db, receipt, match_files=False)
        catalogue = capture_catalogue(db).digest
        files_match = all(
            acquisition.artifact_contents(db, row["book_id"]) == row["artifacts"]
            for row in receipt["books"].values()
        )
        covers = _covers(db, ids)
    last = next((e for e in reversed(receipt["history"]) if "after" in e), {})
    interrupted = (receipt.get("running") or {}).get("phase") == "reconcile"
    recorded_catalogue = acquisition.last_catalogue(receipt)
    if files_match and recorded_catalogue == catalogue:
        if not quiet:
            print("The receipt already matches the library; nothing to recover.")
        return 0
    if last.get("phase") != "bindery" and not interrupted:
        raise ValueError(
            "recovery needs a receipt whose last recorded stage is Bindery; "
            f"this one ends at {last.get('phase') or 'the import'}"
        )
    backup = Path(database_backup).expanduser().resolve(strict=True)
    if backup.samefile(db_path):
        raise ValueError("the database backup is the live library")
    with CalibreDB(str(backup)) as saved:
        before = capture_catalogue(saved, detail_book_ids=ids)
        expiry = acquisition.trash_expiry(saved)
    if recorded_catalogue is None:
        raise ValueError("the receipt records no catalogue to compare the backup with")
    if before.digest != recorded_catalogue:
        raise ValueError(
            "the database backup does not match the catalogue recorded after "
            f"{last.get('phase') or 'the import'}; use the backup that reconcile "
            "reported"
        )
    recorded = {
        row["book_id"]: row["artifacts"].get("@cover")
        for row in receipt["books"].values()
    }
    if covers != recorded:
        raise ValueError("a cover changed since the Bindery stage")
    readback = run.capture(
        reconcile_file_metadata.main,
        [db_path, "--id", ",".join(str(i) for i in ids)],
    )
    if readback.returncode != 0:
        detail = (readback.stdout + readback.stderr).strip()
        raise ValueError(f"the files are not in sync with the library:\n{detail}")
    _verify_and_record_stage(
        man,
        receipt,
        receipt_file,
        db_path,
        "reconcile",
        before,
        None,
        expiry=expiry,
        evidence={
            "recovered": True,
            "database_backup": str(backup),
            "metadata_readback": "in sync",
        },
    )
    if not quiet:
        entry = receipt["history"][-1]
        print(f"Recorded the interrupted reconcile for {len(ids)} book(s).")
        for book_id, change in entry["files"].items():
            for fmt, old in change["before"].items():
                new = change["after"][fmt]
                if new != old:
                    print(
                        f"  #{book_id} {fmt}: {old['sha256'][:12]} -> "
                        f"{new['sha256'][:12]}"
                    )
        for item in entry.get("calibre_bookkeeping", ()):
            print(
                f"  Calibre preference {item['preference']}: "
                f"{item['before']} -> {item['after']}"
            )
        print("Run phase 3 with --resume to finish validation.")
    return 0


def _covers(db, ids) -> dict:
    return {
        book_id: acquisition.artifact_contents(db, book_id).get("@cover")
        for book_id in ids
    }


#: The recovery pointer (issue #546): a resume that refuses on a
#: file-evidence mismatch names the two ways forward instead of closing
#: the crash-recovery path the verb exists for.
_REBASELINE_HINT = (
    "hint: if these changes are the interrupted apply's own committed "
    "work (or stage work you completed by hand and vouch for), rerun "
    "with --resume --rebaseline to adopt the current files into the "
    "receipt; otherwise restore the library from the phase-3 backup."
)


def run_phase3(
    manifest_path: str,
    db_path: str,
    *,
    answer_file: str | None = None,
    backup_dir: str | None = None,
    reviewed_associations: str | None = None,
    quiet: bool = False,
    plan: tuple | None = None,
    resume: bool = False,
    rebaseline: bool = False,
) -> int:
    """``plan`` is ``(file, plan id, results)``: the reviewed curation plan
    (#378) to use in place of answers. ``results`` receives its outcome.
    ``resume`` curates nothing and runs only the stages whose recorded result
    no longer holds (#379). ``rebaseline`` (resume-only) adopts the
    library's current files into the receipt first (#546)."""
    if rebaseline and not resume:
        print(
            "ERROR: run phase3 --rebaseline goes with --resume: it adopts "
            "the current files into the receipt before the resumed stages "
            "run.",
            file=sys.stderr,
        )
        return 2
    try:
        with acquisition.batch_lock(manifest_path):
            return _run_phase3(
                str(Path(manifest_path).resolve()),
                db_path,
                answer_file=answer_file,
                backup_dir=backup_dir,
                reviewed_associations=reviewed_associations,
                quiet=quiet,
                plan=plan,
                resume=resume,
                rebaseline=rebaseline,
            )
    except acquisition.EVIDENCE_ERRORS as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        if resume and "format or cover changed" in str(exc):
            print(_REBASELINE_HINT, file=sys.stderr)
        return 2


def _run_phase3(
    manifest_path,
    db_path,
    *,
    answer_file,
    backup_dir,
    reviewed_associations,
    quiet,
    plan,
    resume,
    rebaseline=False,
):
    """Curate the phase-2 imports (one batch for the decided fixes), then
    the mechanical pass: bindery phase3, file reconciliation, re-validate,
    and the prose batch record."""
    from cquarry.catalogue import capture_catalogue, catalogue_field
    from cquarry.db import CalibreDB
    from cquarry.integrity import find_untagged

    from cquarry_cli.run_phases import curation as curating

    reviewed = None
    try:
        man = manifest.load(manifest_path)
        if not man["signed"]:
            raise ValueError("phase 3 requires a signed approval")
        receipt = _reviewed_receipt(man, manifest_path, reviewed_associations)
        with CalibreDB(db_path) as db:
            settled = curating.settle(db, receipt)
            if rebaseline:
                # --rebaseline (issue #546): the strict file check ran on
                # every resume and closed the recovery path the moment
                # the apply's own committed stages (or hand-completed
                # stage work) had changed the library. The identity
                # checks still hold here (a vanished book or a changed
                # UUID refuses); only the file evidence is adopted.
                imported_ids = acquisition.check_receipt(
                    man, db, receipt, match_files=False
                )
                _rebaseline_receipt(man, db, receipt, manifest_path)
            else:
                imported_ids = acquisition.check_receipt(man, db, receipt)
            untagged = set(find_untagged(db))
            batch_set = [i for i in imported_ids if i in untagged]
            already = [i for i in imported_ids if i not in untagged]
            dossiers = [
                db.get_book_dossier(i, include_comments=True) for i in batch_set
            ]
    except acquisition.EVIDENCE_ERRORS as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        if resume and "format or cover changed" in str(exc):
            print(_REBASELINE_HINT, file=sys.stderr)
        return 2
    if already and plan is None and not resume and not quiet:
        print(f"{len(already)} imported book(s) already tagged; skipping them.")

    # The same rail as phase 2 and set mode: no writable open against a
    # live Calibre. It sits before the answer gates so a refused run
    # never prompts.
    rc, _ = guards.preflight_write_rails(
        db_path,
        backup_dir=backup_dir,
        require_backup=True,
        check_calibre=True,
        make_backup_now=False,
        context_label="phase 3",
    )
    if rc:
        return rc
    if settled:
        acquisition.save_receipt(acquisition.receipt_path(manifest_path), receipt)

    if imported_ids and shutil.which("bindery") is None:
        # The mechanical pass (bindery run phase3 + reconcile) runs later;
        # a missing bindery used to raise FileNotFoundError AFTER the
        # curation batch had already committed (issue #84). The check is
        # the phase-3 gate, and it sits with the other pre-answer gates
        # so a refused run never prompts the reviewer through the
        # dossiers first.
        print(
            "ERROR: bindery is not on PATH; phase 3's mechanical pass "
            "cannot run. Install it (uv tool install bindery-cli) and "
            "re-run.",
            file=sys.stderr,
        )
        return 1

    if plan is not None:
        reviewed = curating.check_plan(
            manifest_path,
            db_path,
            plan[0],
            expect=plan[1],
            reviewed=reviewed_associations,
        )
        dossiers, answers = [], {}
    elif resume:
        dossiers, answers = [], {}
    elif answer_file:
        try:
            with open(answer_file, encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            print(f"ERROR: cannot read the answer file: {e}", file=sys.stderr)
            return 2
        if not isinstance(raw, dict):
            print(
                "ERROR: the answer file must be a JSON object keyed by book id.",
                file=sys.stderr,
            )
            return 2
        try:
            answers = {int(k): v for k, v in raw.items()}
        except ValueError, TypeError:
            print(
                "ERROR: every answer-file key must be an integer book id.",
                file=sys.stderr,
            )
            return 2
        known = set(imported_ids)
        unknown = sorted(set(answers) - known)
        if unknown:
            print(
                f"ERROR: answer file names book IDs outside the receipt: {unknown}",
                file=sys.stderr,
            )
            return 2
        # The whole file is validated BEFORE the writer opens (#98): a
        # string where the tag list belongs used to commit one tag per
        # character at exit 0, and a non-object answer or fixes died
        # inside the batch. One malformed answer refuses the file, so a
        # valid first answer never half-applies around a bad second one.
        for book_id, answer in answers.items():
            if not isinstance(answer, dict):
                print(
                    f"ERROR: answer for book {book_id} must be a JSON object "
                    f"(got {type(answer).__name__}).",
                    file=sys.stderr,
                )
                return 2
            tags = answer.get("tags")
            if tags is not None and (
                not isinstance(tags, list) or not all(isinstance(t, str) for t in tags)
            ):
                print(
                    f"ERROR: answer for book {book_id}: 'tags' must be a "
                    "list of strings (a bare string would commit one tag "
                    "per character).",
                    file=sys.stderr,
                )
                return 2
            comments = answer.get("comments_html")
            if comments is not None and not isinstance(comments, str):
                print(
                    f"ERROR: answer for book {book_id}: 'comments_html' "
                    "must be a string.",
                    file=sys.stderr,
                )
                return 2
            fixes = answer.get("fixes")
            if fixes is not None and not isinstance(fixes, dict):
                print(
                    f"ERROR: answer for book {book_id}: 'fixes' must be a "
                    "JSON object of field -> value.",
                    file=sys.stderr,
                )
                return 2
            for field, value in (fixes or {}).items():
                if writeops.is_forbidden_column(field):
                    print(
                        f"ERROR: answer file for book {book_id} names {field!r}: "
                        f"{'/'.join(run._BANNED_ANSWER_FIELDS)} are never written "
                        "by tools (library NON-NEGOTIABLES).",
                        file=sys.stderr,
                    )
                    return 2
                if field == "authors" and (
                    not isinstance(value, list)
                    or not value
                    or any(not isinstance(author, str) for author in value)
                ):
                    print(
                        f"ERROR: answer for book {book_id}: fixes.authors "
                        "must be a non-empty list of strings.",
                        file=sys.stderr,
                    )
                    return 2
                if (
                    field == "title"
                    or (field in ("publisher", "pubdate") and value is not None)
                ) and not isinstance(value, str):
                    print(
                        f"ERROR: answer for book {book_id}: fixes.{field} must be a string.",
                        file=sys.stderr,
                    )
                    return 2
    elif sys.stdin.isatty():
        try:
            answers = _prompt_answers(db_path, dossiers)
        except EOFError:
            print(
                "ERROR: input ended during phase 3 review. Use --answer-file to provide answers.",
                file=sys.stderr,
            )
            return 2
    else:
        print(
            "ERROR: no --answer-file and stdin is not a TTY; phase 3's "
            "decision gates need answers or a terminal.",
            file=sys.stderr,
        )
        return 2

    actions: list[tuple[str, Any]] = []
    allowed: dict[int, frozenset[str]] = {}
    curated = 0
    for d in dossiers:
        book_id = d["book"]["id"]
        answer = answers.get(book_id) or {}
        if not answer:
            continue
        fields = set()
        if answer.get("tags") is not None:
            fields.add("tags")
            actions.append(
                (
                    f"clear tags on book {book_id}",
                    writeops.action_clear_tags(book_id, quiet=True),
                )
            )
            if answer["tags"]:
                actions.append(
                    (
                        f"add tags on book {book_id}",
                        writeops.action_add_tag(
                            book_id, list(answer["tags"]), quiet=True
                        ),
                    )
                )
        if answer.get("comments_html") is not None:
            fields.add("comments")
            actions.append(
                (
                    f"set comments on book {book_id}",
                    writeops.action_set_comments(
                        book_id, answer["comments_html"], quiet=True
                    ),
                )
            )
        for field, value in (answer.get("fixes") or {}).items():
            if field == "title":
                fields.update(
                    (
                        "book.title",
                        "book.sort",
                        "book.path",
                        "formats",
                    )
                )
                actions.append(
                    (
                        f"set title of book {book_id}",
                        writeops.action_set_title(book_id, value, quiet=True),
                    )
                )
            elif field == "authors":
                fields.update(
                    (
                        "authors",
                        "book.author_sort",
                        "book.path",
                        "formats",
                    )
                )
                actions.append(
                    (
                        f"set authors of book {book_id}",
                        writeops.action_set_authors(book_id, value, quiet=True),
                    )
                )
            elif field == "publisher":
                fields.update(("publishers",))
                if value:
                    actions.append(
                        (
                            f"set publisher of book {book_id}",
                            writeops.action_set_publisher(book_id, value, quiet=True),
                        )
                    )
                else:
                    actions.append(
                        (
                            f"clear publisher of book {book_id}",
                            writeops.action_clear_publisher(book_id, quiet=True),
                        )
                    )
            elif field == "pubdate":
                fields.update(("book.pubdate",))
                actions.append(
                    (
                        f"set pubdate of book {book_id}",
                        writeops.action_set_pubdate(book_id, value, quiet=True),
                    )
                )
            else:
                fields.add(catalogue_field("custom", field.lstrip("#")))
                actions.append(
                    (
                        f"set #{str(field).lstrip('#')} on book {book_id}",
                        writeops.action_set_column(book_id, field, value, quiet=True),
                    )
                )
        allowed[book_id] = frozenset(fields)
        curated += 1
    if reviewed is not None:
        actions, allowed = reviewed.batch_actions(), reviewed.allowed
        curated = len(allowed)

    rc, backup = guards.preflight_write_rails(
        db_path,
        backup_dir=backup_dir,
        require_backup=True,
        check_calibre=True,
        context_label="phase 3",
    )
    if rc:
        return rc
    backup_dir = str(Path(backup).parent)
    committed_receipt = acquisition.receipt_path(manifest_path)
    try:
        with CalibreDB(db_path) as db:
            acquisition.check_receipt(man, db, receipt)
            originals = _backup_artifacts(db, imported_ids, receipt, backup_dir)
        receipt["history"].append(
            {
                "phase": "phase3-backup",
                "database_backup": backup,
                "artifact_backups": str(originals),
            }
        )
        acquisition.save_receipt(committed_receipt, receipt)
    except acquisition.EVIDENCE_ERRORS as exc:
        print(f"ERROR: could not preserve phase-3 originals: {exc}", file=sys.stderr)
        if resume and "format or cover changed" in str(exc):
            print(_REBASELINE_HINT, file=sys.stderr)
        return 1

    if actions or reviewed is not None:

        def start_curation(wdb):
            if guards.calibre_running() is not False:
                raise ValueError("Calibre reopened before curation")
            with CalibreDB(db_path) as db:
                acquisition.check_receipt(man, db, receipt)
            evidence["before"] = capture_catalogue(wdb)
            return 0, ""

        def finish_curation(wdb):
            changes = acquisition.catalogue_change(
                evidence["before"], capture_catalogue(wdb), updates=allowed.items()
            )
            entry = {"phase": "curation", **changes}
            entry["answered"] = sorted(allowed)
            if reviewed is not None:
                entry |= {
                    "plan_id": reviewed.plan_id,
                    "decisions": reviewed.decisions(),
                }
            # Saved before the commit, so a crash on either side of it can
            # still be told apart (curation.settle).
            curating.prepare(receipt, entry, reviewed.covers if reviewed else {})
            acquisition.save_receipt(committed_receipt, receipt)
            return 0, ""

        evidence = {}
        try:
            rc = writeops.run_write_batch(
                db_path,
                [
                    ("verify receipt", start_curation),
                    *actions,
                    ("verify catalogue", finish_curation),
                ],
                quiet=True,
                check_calibre=True,
            )
            if rc:
                return rc
            changes = receipt["pending"]["entry"]
            with CalibreDB(db_path) as db:
                curating.commit(db, receipt)
            acquisition.save_receipt(committed_receipt, receipt)
            if reviewed is not None:
                reviewed.observed = {
                    (int(key), name): row["observed"]
                    for key, fields in changes["decisions"].items()
                    for name, row in fields.items()
                    if "observed" in row
                }
                plan[2].append(reviewed)
            if changes["unknown_coverage"]:
                print(
                    "Curation catalogue coverage unavailable: "
                    + ", ".join(changes["unknown_coverage"]),
                    file=sys.stderr,
                )
        except acquisition.EVIDENCE_ERRORS as exc:
            print(f"ERROR: could not verify phase-3 curation: {exc}", file=sys.stderr)
            return 1

    library_dir = os.path.dirname(db_path)
    if imported_ids:
        try:
            targets, versions = _stage_targets(
                receipt, db_path, "bindery", resume, quiet
            )
            bindery = subprocess.CompletedProcess([], 0, "", "")
            bindery_report = None
            advisory, advisory_evidence = False, {}
            if targets:
                before, _expiry = _before_mechanical(
                    man,
                    receipt,
                    db_path,
                    "Bindery phase 3",
                    start=(committed_receipt, {"phase": "bindery"}),
                )
                bindery_report = f"{manifest_path}.bindery-phase3-report.json"
                bindery = run._run(
                    [
                        "bindery",
                        "run",
                        "phase3",
                        "--ids",
                        _csv(targets),
                        "--json",
                        bindery_report,
                    ],
                    cwd=library_dir,
                    timeout=3600,
                )
                advisory, advisory_evidence = _bindery_advisory(bindery, bindery_report)
                _verify_and_record_stage(
                    man,
                    receipt,
                    committed_receipt,
                    db_path,
                    "bindery",
                    before,
                    bindery.returncode,
                    evidence={"tools": versions, "ran_for": targets}
                    | advisory_evidence
                    | _trouble(bindery),
                )
        except acquisition.EVIDENCE_ERRORS as exc:
            print(f"ERROR: Bindery phase-3 evidence: {exc}", file=sys.stderr)
            return 1
        # Bindery's contract: 0 clean, 2 trouble, 1 an INVOCATION error
        # (epubcheck missing, bad args) -- the old "not in (0, 1)" read
        # that invocation failure as a clean pass (issue #84). Failure
        # detail survives --quiet: quiet suppresses decoration, never
        # trouble. Any OTHER nonzero code (a crash or signal) prints its
        # stderr too (#320): exit 1 below regardless, but never silently.
        # An advisory exit 2 (issue #548: only seal-adjudicated
        # residuals, nothing new) still prints its detail as a note and
        # does not fail the stage.
        if bindery.returncode not in (0, None):
            label = (
                "failed to run"
                if bindery.returncode == 1
                else f"exited {bindery.returncode}"
            )
            print(
                f"bindery run phase3 {label}: {(bindery.stderr or '').strip()}",
                file=sys.stderr,
            )
            if advisory and not quiet:
                repair = advisory_evidence.get("repair", {})
                print(
                    "NOTE: bindery's exit 2 carries only residuals the "
                    "seal already adjudicated "
                    f"({repair.get('nochange', 0)} nochange, "
                    f"{repair.get('equal', 0)} equal, nothing new); the "
                    "stage counts as advisory, not trouble. Report: "
                    f"{bindery_report}",
                    file=sys.stderr,
                )
        reconcile = None
        try:
            targets, versions = _stage_targets(
                receipt, db_path, "reconcile", resume, quiet
            )
            if targets:
                before, expiry = _before_mechanical(
                    man,
                    receipt,
                    db_path,
                    "phase-3 reconciliation",
                    detail_ids=targets,
                    start=(
                        committed_receipt,
                        {"phase": "reconcile", "backup_dir": str(backup_dir)},
                    ),
                )
                reconcile = run.capture(
                    reconcile_file_metadata.main,
                    [
                        db_path,
                        "--apply",
                        "--repair-pdf",
                        "--id",
                        _csv(targets),
                        "--backup-dir",
                        str(backup_dir),
                    ],
                )
                limited = re.search(r"FORMAT-LIMITED \((\d+)\)", reconcile.stdout or "")
                _verify_and_record_stage(
                    man,
                    receipt,
                    committed_receipt,
                    db_path,
                    "reconcile",
                    before,
                    reconcile.returncode,
                    expiry=expiry,
                    evidence={"tools": versions, "ran_for": targets}
                    | ({"format_limited": int(limited[1])} if limited else {})
                    | _trouble(reconcile),
                )
            else:
                reconcile = subprocess.CompletedProcess([], 0, "", "")
        except acquisition.EVIDENCE_ERRORS as exc:
            hint = (
                _recovery_hint(manifest_path, db_path, reconcile) if reconcile else ""
            )
            print(
                f"ERROR: phase-3 reconciliation evidence: {exc}{hint}",
                file=sys.stderr,
            )
            return 1
        # Detail survives for ANY nonzero reconcile exit: a COMPLETED
        # WITH ERRORS run (its 1) fails the verb below, so its captured
        # detail must reach the console too.
        if reconcile.returncode != 0:
            print(f"reconcile reported: {reconcile.stderr.strip()}", file=sys.stderr)
        validate = run.capture(validate_metadata.validate_library, [db_path])
        validator_clean = validate.returncode == 0
        try:
            _record_validation(receipt, committed_receipt, db_path, validate.returncode)
        except acquisition.EVIDENCE_ERRORS as exc:
            print(f"ERROR: could not record the validation: {exc}", file=sys.stderr)
            return 1
        if not validator_clean:
            print("validator NOT clean", file=sys.stderr)
            for detail in (validate.stdout, validate.stderr):
                if detail.strip():
                    print(detail.strip(), file=sys.stderr)
        # Any nonzero bindery exit is mechanical trouble: 2 is bindery's
        # own "trouble found", and 1 is an invocation error (epubcheck
        # missing, bad args), not a clean pass (issue #84: the old
        # "not in (0, 1)" read that invocation failure as success).
        # Reconcile's own 1 means failed operations or unresolved drift
        # (its COMPLETED WITH ERRORS contract) -- mechanical trouble too.
        # An advisory bindery exit 2 (issue #548: only seal-adjudicated
        # residuals) is recorded honestly in the stage's own entry but is
        # not trouble.
        mechanical_trouble = (
            0 if advisory else bindery.returncode
        ) != 0 or reconcile.returncode != 0
    else:
        validator_clean = True
        mechanical_trouble = False

    record_path = os.path.join(
        os.path.dirname(manifest.manifests_dir(library_dir)),
        f"project_import_{datetime.now().strftime('%Y%m%d-%H%M%S')}.md",
    )
    os.makedirs(os.path.dirname(record_path), exist_ok=True)
    with open(record_path, "w", encoding="utf-8") as f:
        f.write(f"# Import batch {manifest_path}\n\n")
        f.write(f"- imported: {len(imported_ids)} book(s)\n")
        f.write(f"- curated this run: {curated}\n")
        f.write(f"- validator clean: {validator_clean}\n")
        f.write(
            f"- bindery/reconcile trouble: {'yes' if mechanical_trouble else 'no'}\n"
        )
        f.write(f"- decisions still open: {len(man['decisions_needed'])}\n\n")
        for entry in man["files"]:
            if entry["import"]["imported_id"]:
                f.write(
                    f"- #{entry['import']['imported_id']} "
                    f"{entry['stamps'].get('title', entry['path'])} "
                    f"(source: {entry.get('provenance') or 'unrecorded'})\n"
                )
    if reviewed is not None:
        reviewed.report = {
            "validator_clean": validator_clean,
            "mechanical_trouble": mechanical_trouble,
            "record": record_path,
        }
    if not quiet:
        print(
            f"Phase 3: curated {curated} book(s); validator "
            f"{'clean' if validator_clean else 'NOT clean'}; record {record_path}."
        )
        print("Remember to declare any new taxonomy vocabulary.")
    return 0 if validator_clean and not mechanical_trouble else 1
