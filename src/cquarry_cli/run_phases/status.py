"""``cquarry run status``: where an intake batch stands and what comes next (#379).

Everything here reads. The verdicts come from the records the other verbs
keep (staging receipt, manifest, import receipt) checked against the files and
the library as they are now, so status never needs its own state.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
from collections import Counter
from pathlib import Path

from cquarry_cli import acquisition, manifest
from cquarry_cli.intake.stage import HOLD_REASONS, Batch, StageError
from cquarry_cli.output import open_output
from cquarry_cli.run_phases import checkpoints

SCHEMA = "batch-status/1"

#: Every state a stage or a book can be in, from most to least urgent.
#: ``failed`` and ``unknown`` need a person; ``pending`` is work to run;
#: ``deferred`` was put off on purpose; ``accepted`` finished with a known
#: leftover; ``skipped`` was left out on purpose.
STATES = (
    "failed",
    "unknown",
    "pending",
    "deferred",
    "accepted",
    "complete",
    "skipped",
)
_OPEN = ("failed", "unknown", "pending")

_REFUSED = {
    "quarantined": "quarantined by phase 1",
    "rejected": "rejected at review",
    "duplicate_refused": "refused as a duplicate",
}


def worst(states) -> str:
    return min(states, key=STATES.index, default="complete")


def _command(*args: str | None) -> str:
    return shlex.join(["cquarry", *(str(a) for a in args if a is not None)])


class _Report:
    def __init__(self) -> None:
        self.stages: list[dict] = []
        self.books: dict[str, dict] = {}

    def book(self, path: str, **facts) -> dict:
        row = self.books.setdefault(path, {"file": path, "stages": {}})
        row.update(facts)
        return row

    def add(self, name, state, summary, *, books=None, **facts) -> None:
        """One stage's result. ``books`` maps a file to ``(state, summary)``."""
        self.stages.append(
            {
                "stage": name,
                "state": state,
                "summary": summary,
                **{key: value for key, value in facts.items() if value},
            }
        )
        for path, (book_state, text) in (books or {}).items():
            self.book(path)["stages"][name] = {"state": book_state, "summary": text}

    def add_books(self, name, books, words, **facts) -> str:
        """A stage whose state and summary follow from its books."""
        counts = Counter(state for state, _text in books.values())
        summary = ", ".join(
            f"{counts[s]} {words.get(s, s)}" for s in STATES if counts[s]
        )
        states = [s for s in counts if s != "skipped"]
        state = worst(states) if states else "complete"
        self.add(name, state, summary or "no books", books=books, **facts)
        return state


# --- the stages before the import ----------------------------------------------------


def _intake(report, receipt, plan, *, imported, verify) -> Batch | None:
    try:
        batch = Batch.open(receipt)
    except (OSError, ValueError) as exc:
        report.add("intake", "failed", f"the staging receipt can't be used: {exc}")
        return None
    if plan is not None and batch.data["plan"] != plan:
        report.add(
            "intake",
            "failed",
            "the staging receipt belongs to another plan than the manifest",
            decision=f"Find out what replaced {receipt} before going on.",
        )
        return batch
    held = [
        {"file": row["path"], "reason": HOLD_REASONS.get(row["reason"], row["reason"])}
        for row in batch.data["held"]
    ]
    note = f"; {len(held)} held back" if held else ""
    waiting = [r["name"] for r in batch.rows.values() if r["state"] != "staged"]
    if waiting:
        report.add(
            "intake",
            "pending",
            f"{len(waiting)} of {len(batch.rows)} file(s) not copied yet{note}",
            held=held,
            decision="Run `cquarry stage apply` again with the plan this batch "
            "was made from.",
        )
        return batch
    # Once the books are in the library, the working copies have done their job.
    if verify and not imported and (found := batch.differences()):
        report.add(
            "intake",
            "failed",
            f"{len(found)} staged file(s) don't match the receipt{note}",
            differences=found,
            held=held,
            next=_command("stage", "check", str(batch.receipt)),
            decision="If you changed those files on purpose, accept them with "
            "`stage check --accept` and run phase 1 again.",
        )
        return batch
    report.add(
        "intake", "complete", f"{len(batch.rows)} file(s) staged{note}", held=held
    )
    return batch


def _vetting(report, man, manifest_path, mints) -> None:
    books = {}
    open_files = {d.get("file") for d in manifest.open_decisions(man)}
    for row in man["files"]:
        path, verdict = row["path"], row["verdict"]
        if row["checks"].get("bindery") == "unavailable" and row["format"] == "EPUB":
            books[path] = ("unknown", "Bindery wasn't available to check it")
        elif verdict in _REFUSED:
            books[path] = ("skipped", _REFUSED[verdict])
        elif verdict == "needs_decision" or path in open_files:
            books[path] = ("pending", "needs a decision")
        else:
            books[path] = ("complete", "approved")
    decisions = [
        {k: d[k] for k in ("kind", "file", "detail") if k in d}
        for d in manifest.open_decisions(man)
    ]
    imported = [m["manifest"] for m in mints if m["imported"]]
    facts: dict = {"decisions": decisions, "other_manifests": mints}
    if decisions or any(state == "pending" for state, _ in books.values()):
        facts["decision"] = (
            "Settle the open decisions in the manifest, then run `cquarry run approve`."
        )
        facts["next"] = _command("run", "approve", "--manifest", manifest_path)
    elif any(state == "unknown" for state, _ in books.values()):
        facts["decision"] = (
            "Install Bindery and run phase 1 again, or import without its check."
        )
    words = {"complete": "approved", "pending": "to decide", "unknown": "unchecked"}
    if imported and not acquisition.receipt_path(manifest_path).exists():
        report.add(
            "vetting",
            "failed",
            "files in this manifest were already imported from another one",
            books=books,
            other_manifests=mints,
            decision=f"Don't import this batch; continue with {imported[0]}.",
            next=_command("run", "status", "--manifest", imported[0]),
        )
        return
    report.add_books("vetting", books, words, tools=man.get("tools"), **facts)


def _approval(report, man, manifest_path, *, imported, verify) -> bool:
    problems = manifest.validate(man)
    if not man["signed"]:
        blocked = manifest.open_decisions(man)
        report.add(
            "approval",
            "pending",
            "not signed",
            next=None
            if blocked
            else _command("run", "sign", "--manifest", manifest_path),
            decision="Review the manifest; signing it approves the import and the "
            "repairs it lists.",
        )
        return False
    if problems:
        report.add(
            "approval",
            "failed",
            "the signature doesn't cover the manifest as it is now",
            problems=problems,
            next=_command("run", "sign", "--manifest", manifest_path),
            decision="Review what changed since it was signed before signing again.",
        )
        return False
    if verify and not imported:
        changed = {}
        for path in man["approved_for_import"]:
            row = manifest.file_by_path(man, path)
            try:
                same = acquisition.fingerprint(path) == row.get("source")
            except (OSError, ValueError) as exc:
                changed[path] = ("failed", f"can't be read: {exc}")
            else:
                if not same:
                    changed[path] = ("failed", "changed since it was reviewed")
        if changed:
            report.add(
                "approval",
                "failed",
                f"{len(changed)} approved file(s) changed since the review",
                books=changed,
                next=_phase1(man),
                decision="Put the reviewed files back, or run phase 1 again and "
                "review the new manifest.",
            )
            return False
    report.add(
        "approval",
        "complete",
        f"signed {man['signed_at']}, {len(man['approved_for_import'])} book(s)",
    )
    return True


def _phase1(man, library=None) -> str:
    intake = man.get("intake")
    where = ["--staged", intake["receipt"]] if intake else [man["downloads_dir"]]
    return _command("run", "phase1", *where, *(["--db", library] if library else []))


# --- the import and the stages after it ----------------------------------------------


def _identifiers(library, receipt) -> dict[str, dict]:
    """Each imported book's identifiers in the library, by its file."""
    from cquarry.db import CalibreDB

    if receipt is None or not library:
        return {}
    try:
        with CalibreDB(library) as db:
            return {
                path: db.get_book(row["book_id"])["identifiers"]
                for path, row in receipt["books"].items()
            }
    except (*acquisition.EVIDENCE_ERRORS, KeyError, TypeError):
        return {}  # the import stage says what is wrong


def _evidence(report, man, decided, identifiers) -> None:
    """Which approved books have an ISBN, and what was decided about the rest.

    A file that prints an ISBN without having one stamped is counted apart
    from one that prints none (#578)."""
    books = {}
    groups = Counter()
    unstamped = []
    for path in man["approved_for_import"]:
        row = manifest.file_by_path(man, path)
        choice = decided.get(str(row["import"]["imported_id"]), {}).get("identifiers")
        action = (choice or {}).get("action")
        note = ((choice or {}).get("note") or "").strip()
        held = identifiers.get(path)
        choice_values = (choice or {}).get("value") or {}
        if held is not None:
            if held.get("isbn"):
                books[path] = ("complete", "the library has an ISBN")
        elif action == "set":
            if choice_values.get("isbn"):
                books[path] = ("complete", "ISBN set in phase 3")
        elif action != "clear" and (row["stamps"] or {}).get("isbn"):
            books[path] = ("complete", "ISBN stamped")
        if path in books:
            groups["with an ISBN"] += 1
            continue

        printed = row["checks"].get("printed_isbns")
        numbers = []
        if isinstance(printed, list):
            found = (str(isbn.get("raw")) for isbn in printed if isinstance(isbn, dict))
            numbers = list(dict.fromkeys(found))
        if not isinstance(printed, list):
            what = "no ISBN stamped; not known whether the file prints one"
            group = "without an ISBN, undecided (printed ISBN unknown)"
        elif numbers:
            what = f"prints an ISBN, not stamped ({', '.join(numbers)})"
            group = "printing an ISBN, not stamped"
        else:
            what, group = "no ISBN", "without an ISBN, undecided"
        # Keeping an empty field is only a decision when somebody says why.
        if action in ("clear", "set") or (action == "keep" and (note or held)):
            state, group = "accepted", "accepted without an ISBN"
            what += "; reviewed as it is"
        else:
            state = "deferred"
            what += {
                None: "; decide on it in phase 3",
                "defer": "; put off",
                "keep": "; kept empty without a note",
            }[action]
        books[path] = (state, what + (f": {note}" if note else ""))
        groups[group] += 1
        if numbers:
            unstamped.append({"file": path, "isbns": numbers, "state": state})
    order = (
        "printing an ISBN, not stamped",
        "without an ISBN, undecided",
        "without an ISBN, undecided (printed ISBN unknown)",
        "accepted without an ISBN",
        "with an ISBN",
    )
    report.add(
        "evidence",
        worst(state for state, _text in books.values()),
        ", ".join(f"{groups[name]} {name}" for name in order if groups[name])
        or "no books",
        books=books,
        printed_not_stamped=unstamped,
    )


def _repairs(report, man, receipt) -> None:
    applied = {
        p
        for p, r in (receipt or {"books": {}})["books"].items()
        if r.get("repair_applied")
    }
    books = {}
    for path in man["approved_for_import"]:
        repairs = manifest.file_by_path(man, path)["lossy"]["repairs"]
        if not repairs:
            continue
        if path in applied or all(r.get("applied") for r in repairs):
            books[path] = ("complete", "repaired")
        elif receipt is not None:
            books[path] = ("skipped", "imported without the repair")
        else:
            books[path] = ("complete", "repair reviewed; phase 2 applies it")
    if books:
        report.add_books("repairs", books, {"complete": "settled"})
    else:
        report.add("repairs", "complete", "none needed")


def _curation(report, man, receipt, untagged, commands) -> bool:
    if "pending" in receipt:
        report.add(
            "curation",
            "pending",
            "a curation was interrupted; the next phase 3 run settles it",
            next=commands["resume"],
        )
        return False
    decided = acquisition.recorded_decisions(receipt)
    answered = {
        book_id
        for entry in receipt["history"]
        if entry.get("phase") == "curation"
        for book_id in entry.get("answered", ())
    }
    books = {}
    for path, row in receipt["books"].items():
        book_id = row["book_id"]
        choices = decided.get(str(book_id))
        if choices:
            put_off = sorted(k for k, v in choices.items() if v["action"] == "defer")
            books[path] = (
                ("deferred", "put off: " + ", ".join(put_off))
                if put_off
                else ("complete", "every field decided")
            )
        elif book_id in answered:
            books[path] = ("complete", "answered")
        elif book_id in untagged:
            books[path] = ("pending", "not curated")
        else:
            books[path] = ("unknown", "tagged, but no decision is recorded")
    facts = {}
    if any(state in _OPEN for state, _ in books.values()):
        facts = {
            "next": commands["export"],
            "decision": "Fill in the curation plan, preview it with --plan, then "
            "apply it.",
        }
    words = {"complete": "decided", "deferred": "with fields put off"}
    return report.add_books("curation", books, words, **facts) not in _OPEN


def _plan(report, manifest_path, db_path, plan, commands) -> None:
    """A filled-in plan that isn't applied yet."""
    from cquarry_cli.run_phases import curation

    try:
        reviewed = curation.check_plan(manifest_path, db_path, plan)
    except curation.PlanError as exc:
        report.add(
            "plan",
            "failed",
            f"{exc.code}: {exc}",
            decision=f"Correct {plan} and check it again.",
        )
        return
    report.add(
        "plan",
        "pending",
        f"ready to apply; plan id {reviewed.plan_id}",
        plan_id=reviewed.plan_id,
        next=commands["phase3"]
        + " "
        + shlex.join(["--plan", plan, "--apply", "--expect", reviewed.plan_id])
        + " --backup-dir DIR",
    )


def _interrupted(db, receipt, commands) -> dict:
    """What to do about a stage that started and never reported back."""
    running = receipt["running"]
    if running["phase"] == "reconcile":
        after = acquisition.last_catalogue(receipt)
        if (backup := _reconcile_backup(running, after)) is not None:
            return {
                "next": f"{commands['phase3']} --recover-reconcile "
                + shlex.quote(str(backup)),
                "decision": "Recovery checks every file before it records them.",
            }
    originals = next(
        (
            e["artifact_backups"]
            for e in reversed(receipt["history"])
            if "artifact_backups" in e
        ),
        None,
    )
    return {
        "decision": "Compare the library's files with the copies phase 3 made"
        + (f" in {originals}" if originals else "")
        + " and restore the ones that are damaged."
    }


def _reconcile_backup(running, digest) -> Path | None:
    """The database copy reconcile took: newer than its start and equal to the
    catalogue the receipt ends at."""
    from cquarry.catalogue import capture_catalogue
    from cquarry.db import CalibreDB

    try:
        found = sorted(
            Path(running["backup_dir"]).glob("*.db"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        for path in found[:5]:
            with CalibreDB(str(path)) as saved:
                if capture_catalogue(saved).digest == digest:
                    return path
    except acquisition.EVIDENCE_ERRORS:
        pass
    return None


_LABELS = {
    "bindery": "Bindery",
    "reconcile": "reconcile",
    "validation": "the validator",
}


def _mechanical(report, receipt, stage, state, commands) -> None:
    found = checkpoints.last_entry(receipt, stage)
    label = _LABELS[stage]
    concerned = set(checkpoints.concerned(receipt, stage))
    if not concerned:
        report.add(stage, "complete", "no EPUB in this batch")
        return
    if found is None:
        # Receipts from before 5.10.0 don't record the validation at all.
        old = stage == "validation" and checkpoints.last_entry(receipt, "reconcile")
        report.add(
            stage,
            "unknown" if old else "pending",
            "no result is recorded" if old else "not run yet",
            next=commands["resume"],
        )
        return
    entry = found[1]
    facts = {key: entry.get(key) for key in ("when", "tools", "exit_code", "detail")}
    if stage == "bindery" and entry.get("advisory") is True:
        facts["advisory"] = True
    if not checkpoints.succeeded(entry) and stage != "validation":
        # Bindery's exit 1 means it could not run at all.
        absent = stage == "bindery" and entry["exit_code"] == 1
        report.add(
            stage,
            "unknown" if absent else "failed",
            f"{label} could not run" if absent else f"{label} reported problems",
            next=commands["resume"],
            decision="Read the detail and fix the cause first.",
            **facts,
        )
        return
    if stage == "validation" and entry["exit_code"] != 0:
        errors = entry.get("errors")
        if entry["exit_code"] != 1 or errors is None:
            report.add(
                stage,
                "unknown",
                "the validator could not finish",
                next=commands["resume"],
                **facts,
            )
            return
        if errors:
            by_book = {
                path: ("failed", "; ".join(e["message"] for e in mine))
                for path, row in receipt["books"].items()
                if (mine := [e for e in errors if row["book_id"] in e["books"]])
            }
            report.add(
                stage,
                "failed",
                f"{len(errors)} error(s) to fix",
                books=by_book,
                errors=errors,
                next=commands["resume"],
                decision="Correct the listed values first, with a curation plan or "
                "`cquarry run edit`.",
                **facts,
            )
            return
    if state is not None and "state" in entry:
        current = checkpoints.current_books(receipt, stage, state)
        stale = {
            path: ("pending", f"changed since {label} ran")
            for path, row in receipt["books"].items()
            if row["book_id"] in concerned and str(row["book_id"]) not in current
        }
        if stale:
            report.add(
                stage,
                "pending",
                f"{len(stale)} book(s) changed since {label} ran",
                books=stale,
                next=commands["resume"],
                **facts,
            )
            return
    verdict, summary = "complete", f"done {entry.get('when') or ''}".strip()
    if facts.get("advisory"):
        summary = "done; only previously reviewed Bindery findings remain"
    elif limited := entry.get("format_limited"):
        verdict = "accepted"
        summary = f"done; {limited} AZW3/MOBI file(s) can't hold every field"
    elif others := entry.get("other_errors"):
        verdict = "accepted"
        summary = f"this batch is clean; {others} error(s) in other books"
    # Leftovers belong to the stage: the record doesn't say which book has one.
    done = {
        path: ("complete", "done")
        for path, row in receipt["books"].items()
        if row["book_id"] in concerned
    }
    report.add(stage, verdict, summary, books=done, **facts)


def _archive(report, batch, manifest_path) -> None:
    left = [r for r in batch.rows.values() if r["archived"] is None]
    if not left:
        report.add("archive", "complete", "the originals are in the batch folder")
        return
    report.add(
        "archive",
        "pending",
        f"{len(left)} original(s) are still in the download folder",
        optional=True,
        next=_command(
            "stage", "archive", str(batch.receipt), "--manifest", manifest_path
        ),
    )


# --- putting a batch together --------------------------------------------------------


def _files(path) -> dict | None:
    try:
        return {"path": str(path), "sha256": acquisition.content(path)["sha256"]}
    except OSError, ValueError:
        return None


def _load_manifest(path: str) -> dict:
    with open(path, encoding="utf-8") as stream:
        man = json.load(stream)
    if not isinstance(man, dict):
        raise ValueError(f"{path} is not a manifest")
    if problems := manifest.validate(
        man, check_seal=False, check_approval_pairing=False
    ):
        raise ValueError(f"{path}: " + "; ".join(problems))
    return man


def other_manifests(manifest_path: str, man: dict) -> list[dict]:
    """Earlier or later manifests over any of the same file contents."""
    mine = {(f.get("source") or {}).get("sha256") for f in man["files"]} - {None}
    found = []
    for path in sorted(Path(manifest_path).parent.glob("*.json")):
        if path.samefile(manifest_path) or path.name.count(".") > 1:
            continue
        try:
            other = _load_manifest(str(path))
        except OSError, ValueError:
            continue
        shared = {
            f["source"]["sha256"]
            for f in other["files"]
            if f.get("source") and f["path"] in other["approved_for_import"]
        } & mine
        if shared:
            found.append(
                {
                    "manifest": str(path),
                    "shared_files": len(shared),
                    "signed": bool(other["signed"]),
                    "imported": acquisition.receipt_path(str(path)).exists(),
                }
            )
    return found


def batch_status(manifest_path, db_path, *, staged=None, plan=None, verify=True):
    """One batch's status. Raises OSError or ValueError when the manifest or
    the staging receipt it starts from can't be read."""
    report = _Report()
    if manifest_path is None:
        batch = Batch.open(staged)
        _intake(report, staged, None, imported=False, verify=verify)
        for row in batch.rows.values():
            report.book(row["original"]["path"], format=row["format"])
        library = ["--db", db_path] if db_path else []
        command = _command("run", "phase1", "--staged", str(batch.receipt), *library)
        report.add("vetting", "pending", "phase 1 hasn't run", next=command)
        evidence = {"intake_receipt": _files(batch.receipt)}
        return _finish(report, None, evidence, None)

    manifest_path = str(Path(manifest_path).resolve())
    man = _load_manifest(manifest_path)
    receipt_file = acquisition.receipt_path(manifest_path)
    evidence = {"manifest": _files(manifest_path)}
    receipt, problem = None, None
    if receipt_file.exists():
        evidence["import_receipt"] = _files(receipt_file)
        try:
            receipt = acquisition.load_receipt(receipt_file)
        except (OSError, ValueError) as exc:
            problem = str(exc)
    imported = receipt_file.exists()
    library = db_path or ((receipt or {}).get("library") or {}).get("path")
    base = ["run", "phase3", "--manifest", manifest_path]
    base += ["--db", library] if library else []
    phase3 = _command(*base)
    commands = {
        "phase3": phase3,
        "resume": f"{phase3} --resume --backup-dir DIR",
        "export": _command(*base, "--export-plan", "PLAN.json"),
        "phase2": _command(
            *("run", "phase2", "--manifest", manifest_path),
            *(["--db", library] if library else []),
        )
        + " --no-download --backup-dir DIR",
    }
    for row in man["files"]:
        report.book(
            row["path"],
            title=(row["stamps"] or {}).get("title"),
            format=row["format"],
            book_id=row["import"]["imported_id"],
            verdict=row["verdict"],
            **{k: row[k] for k in ("duplicate_of", "origin") if row.get(k)},
        )

    batch = None
    if staged or man.get("intake"):
        source = staged or man["intake"]["receipt"]
        expected = (man.get("intake") or {}).get("plan")
        batch = _intake(report, source, expected, imported=imported, verify=verify)
        if batch is not None:
            evidence["intake_receipt"] = _files(batch.receipt)
    _vetting(report, man, manifest_path, other_manifests(manifest_path, man))
    _evidence(
        report,
        man,
        acquisition.recorded_decisions(receipt) if receipt else {},
        _identifiers(library, receipt),
    )
    _repairs(report, man, receipt)
    approved = _approval(report, man, manifest_path, imported=imported, verify=verify)

    if problem is not None:
        report.add(
            "import",
            "failed",
            f"the import receipt can't be used: {problem}",
            decision="Restore the receipt from a backup; without it phase 3 can't "
            "tell which books belong to this batch.",
        )
    elif receipt is None:
        interrupted = Path(f"{manifest_path}.import-journal.json").exists()
        report.add(
            "import",
            "pending",
            "interrupted; phase 2 settles it" if interrupted else "not imported",
            next=commands["phase2"] if approved else None,
        )
    else:
        _after_import(
            report, man, receipt, library, commands, manifest_path, plan, verify
        )
    if batch is not None and receipt is not None:
        _archive(report, batch, manifest_path)
    return _finish(report, man, evidence, (receipt or {}).get("library"))


def _after_import(report, man, receipt, library, commands, manifest_path, plan, verify):
    from cquarry.db import CalibreDB
    from cquarry.integrity import find_untagged

    state = None
    changed: dict[str, tuple[str, str]] = {}
    try:
        with CalibreDB(library) as db:
            acquisition.check_receipt(man, db, receipt, match_files=False)
            untagged = set(find_untagged(db))
            for path, row in receipt["books"].items():
                book = db.get_book(row["book_id"])
                report.book(path, book_id=row["book_id"], title=book["title"])
                if verify and "pending" not in receipt:
                    files = acquisition.artifact_contents(db, row["book_id"])
                    if files != row["artifacts"]:
                        names = sorted(
                            fmt.lstrip("@")
                            for fmt in set(files) | set(row["artifacts"])
                            if files.get(fmt) != row["artifacts"].get(fmt)
                        )
                        changed[path] = ("failed", f"changed: {', '.join(names)}")
            running = receipt.get("running")
            if verify and not changed and "pending" not in receipt:
                state = checkpoints.book_state(db, receipt)
            interrupted = _interrupted(db, receipt, commands) if running else {}
    except acquisition.EVIDENCE_ERRORS as exc:
        report.add(
            "import",
            "failed",
            f"the library doesn't match the import receipt: {exc}",
            decision="Check that --db names the library this batch was imported "
            "into and that its books are still there.",
        )
        return
    if changed:
        facts = interrupted or {
            "decision": "Files changed outside phase 3. Compare them with your "
            "backups; phase 3 refuses them as they are."
        }
        what = f" while {_LABELS[running['phase']]} was running" if running else ""
        report.add(
            "import",
            "failed",
            f"{len(changed)} book(s) have files the receipt doesn't know{what}",
            books=changed,
            **facts,
        )
        return
    report.add(
        "import",
        "complete",
        f"{len(receipt['books'])} book(s) in the library",
        books={
            path: ("complete", f"book {row['book_id']}")
            for path, row in receipt["books"].items()
        },
    )
    settled = _curation(report, man, receipt, untagged, commands)
    if plan is not None:
        _plan(report, manifest_path, library, plan, commands)
        settled = False
    for stage in checkpoints.STAGES:
        _mechanical(report, receipt, stage, state, commands)
        if not settled:
            # Curating comes first; the stages after it can't be next yet.
            report.stages[-1].pop("next", None)


def _finish(report, man, evidence, library) -> dict:
    for row in report.books.values():
        states = [stage["state"] for stage in row["stages"].values()]
        skipped = row.get("verdict") in _REFUSED
        row["state"] = "skipped" if skipped else worst(states or ["pending"])
    work = [s for s in report.stages if not s.get("optional")]
    state = worst(s["state"] for s in work if s["state"] != "skipped")
    todo = [s for s in work if s["state"] in _OPEN] or [
        s for s in report.stages if s["state"] in _OPEN
    ]
    first = todo[0] if todo else {}
    return {
        "schema": SCHEMA,
        "manifest": (evidence.get("manifest") or {}).get("path"),
        "state": state,
        "next": {
            "stage": first.get("stage"),
            "command": first.get("next"),
            "decision": first.get("decision"),
        }
        if todo
        else None,
        "library": library,
        "created": (man or {}).get("created"),
        "evidence": evidence,
        "stages": report.stages,
        "books": list(report.books.values()),
    }


def list_batches(db_path: str, *, verify=False) -> list[dict]:
    """Every batch manifest in the library, newest last, from its records."""
    library = Path(db_path).parent
    rows = []
    for name in (manifest.LEGACY_MANIFESTS_DIRNAME, manifest.MANIFESTS_DIRNAME):
        for path in sorted((library / name).glob("*-batch*.json")):
            if path.name.count(".") > 1:
                continue  # a receipt or a journal
            try:
                found = batch_status(str(path), db_path, verify=verify)
            except acquisition.EVIDENCE_ERRORS as exc:
                rows.append(
                    {"manifest": str(path), "state": "unknown", "problem": str(exc)}
                )
                continue
            rows.append(
                {
                    "manifest": str(path),
                    "created": found["created"],
                    "state": found["state"],
                    "books": len(found["books"]),
                    "next": found["next"],
                }
            )
    return rows


# --- output --------------------------------------------------------------------------


def _print_batch(found: dict, stream, *, books: list[dict] | None) -> None:
    def show(text=""):
        print(text, file=stream)

    show(f"{found['manifest'] or 'Staged batch'}: {found['state']}")
    show()
    for stage in found["stages"]:
        show(f"  {stage['stage']:<11}{stage['state']:<10}{stage['summary']}")
        for key in ("problems", "differences", "decisions", "held", "errors"):
            for item in stage.get(key, ()):
                if isinstance(item, dict):
                    name = os.path.basename(str(item.get("file", "")))
                    text = next(
                        (
                            item[k]
                            for k in ("detail", "problem", "reason", "message", "kind")
                            if item.get(k)
                        ),
                        "",
                    )
                    item = f"{name}: {text}" if name else text
                show(f"             - {item}")
        for line in (stage.get("detail") or "").splitlines()[-5:]:
            show(f"             | {line}")
    for book in books or ():
        show()
        number = f"book {book['book_id']}: " if book.get("book_id") else ""
        show(f"  {number}{book.get('title') or book['file']}: {book['state']}")
        show(f"    {book['file']}")
        for name, stage in book["stages"].items():
            show(f"    {name:<11}{stage['state']:<10}{stage['summary']}")
    show()
    if found["next"] is None:
        show("Nothing left to do.")
        return
    step = found["next"]
    if step["decision"]:
        show(f"Decide: {step['decision']}")
    if step["command"]:
        show(f"Next:   {step['command']}")


def _select(books: list[dict], wanted: str) -> list[dict]:
    return [
        row
        for row in books
        if wanted in (str(row.get("book_id")), row["file"])
        or wanted == os.path.basename(row["file"])
    ]


def _usage(message: str) -> int:
    print(f"ERROR: run status: {message}", file=sys.stderr)
    return 2


def _library_output_refusal(output: str) -> str | None:
    """Why a report may not be written over a Calibre library (#528), or
    None. run status reads a staged receipt without any library
    reference, so the database-and-sidecar guard has nothing to compare
    against and ``--output <library>/metadata.db`` replaced the database,
    exit 0. The target and its ancestors name the library: the first
    directory above the resolved target holding a metadata.db is one,
    and any target inside it lands on the database, a sidecar, or a
    book file."""
    target = Path(os.path.realpath(os.path.abspath(os.path.expanduser(output))))
    for parent in (target, *target.parents):
        if (parent / "metadata.db").is_file():
            return f"refusing to write the output into the Calibre library at {parent}"
    return None


def run_status(args, find_db) -> int:
    """0 when the status was read and nothing failed, 1 when a stage failed or
    can't be told, 2 when the batch can't be read."""
    as_json = getattr(args, "format", None) == "json"
    for name in ("manifest", "staged", "plan", "book", "output"):
        value = getattr(args, name, None)
        if value is not None and not value.strip():
            return _usage(f"--{name} is blank.")
    if args.manifest is None and args.staged is None:
        if args.book is not None or args.plan is not None:
            return _usage("--book and --plan need --manifest.")
    if args.plan is not None and args.manifest is None:
        return _usage("--plan needs --manifest.")
    output = getattr(args, "output", None)
    if output:
        reason = _library_output_refusal(output)
        if reason:
            return _usage(reason)
    explicit = getattr(args, "db", None)
    db_path = None
    try:
        if explicit is not None or (args.manifest is None and args.staged is None):
            db_path = find_db(explicit)
        elif args.manifest is not None:
            # A manifest lives in its library: LIBRARY/.agents/manifests/.
            beside = Path(args.manifest).resolve().parents
            if len(beside) > 2 and (beside[2] / "metadata.db").is_file():
                db_path = str(beside[2] / "metadata.db")
        if args.manifest is None and args.staged is None:
            rows = list_batches(db_path)
            with open_output(args.output, db_path) as (stream, _path):
                if as_json:
                    json.dump(
                        {"schema": SCHEMA, "library": db_path, "batches": rows},
                        stream,
                        indent=2,
                        ensure_ascii=False,
                    )
                    stream.write("\n")
                elif not rows:
                    print("No batch manifests in this library.", file=stream)
                else:
                    for row in rows:
                        print(f"{row['state']:<10}{row['manifest']}", file=stream)
                        step = row.get("next") or {}
                        if text := row.get("problem") or step.get("stage"):
                            print(f"          stopped at: {text}", file=stream)
            return 0
        found = batch_status(args.manifest, db_path, staged=args.staged, plan=args.plan)
    except StageError as exc:
        return _usage(str(exc))
    except acquisition.EVIDENCE_ERRORS as exc:
        return _usage(str(exc))
    books = None
    if args.book is not None:
        books = found["books"] = _select(found["books"], args.book)
        if not books:
            return _usage(f"no book in this batch matches {args.book!r}.")
    with open_output(args.output, db_path) as (stream, _path):
        if as_json:
            json.dump(found, stream, indent=2, ensure_ascii=False, default=str)
            stream.write("\n")
        else:
            _print_batch(found, stream, books=books)
    return 1 if found["state"] in ("failed", "unknown") else 0
