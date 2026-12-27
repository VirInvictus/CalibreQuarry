"""Settle a manifest's open questions (#381).

The menu's review screen works on this. Nothing here signs a manifest or
imports a book: a choice changes the file's verdict and moves its decisions to
``settled``, so the manifest still needs a signature afterwards.
"""

from __future__ import annotations

import copy
import json
import os
from datetime import UTC, datetime

from cquarry_cli import acquisition, manifest

KINDS = {
    "duplicate": "looks like a book you have",
    "lossy_consent": "the repair removes some content",
    "manual_repair": "needs a repair by hand",
    "investigate": "needs a closer look",
}
VERDICTS = {
    "approved_for_import": "will be imported",
    "quarantined": "quarantined",
    "rejected": "left out",
    "duplicate_refused": "refused as a duplicate",
    "needs_decision": "undecided",
}
_BOUND = 400


def _mine(man: dict, path: str) -> list[dict]:
    return [
        d
        for d in man["decisions_needed"]
        if d.get("file") == path and d["kind"] != "metadata_download"
    ]


def open_questions(man: dict) -> dict[str, list[dict]]:
    """The files that stop the import, with their open decisions."""
    found: dict[str, list[dict]] = {
        row["path"]: [] for row in man["files"] if row["verdict"] == "needs_decision"
    }
    for decision in manifest.open_decisions(man):
        found.setdefault(decision.get("file") or "", []).append(decision)
    return found


def why_not(row: dict, *, verify: bool = True) -> str | None:
    """Why this file can't be accepted as it is, or None. Without ``verify``
    only the size is compared, which is enough for a list."""
    if row["verdict"] == "quarantined":
        return "phase 1 quarantined it"
    try:
        if verify:
            same = acquisition.fingerprint(row["path"]) == row.get("source")
        else:
            same = os.path.getsize(row["path"]) == row["size"]
    except (OSError, ValueError) as exc:
        return f"it can't be read: {exc}"
    return None if same else "it changed since phase 1; run phase 1 again"


def settle(man: dict, choices: dict[str, str]) -> tuple[dict, list[str]]:
    """The manifest after ``choices`` (path to ``accept`` or ``reject``), and
    one line per change. Raises ValueError for a choice that isn't possible."""
    new = copy.deepcopy(man)
    when = datetime.now(UTC).isoformat(timespec="seconds")
    lines = []
    for path, choice in choices.items():
        if (row := manifest.file_by_path(new, path)) is None:
            raise ValueError(f"not a file in this manifest: {path}")
        before, decisions = row["verdict"], _mine(new, path)
        if choice == "accept":
            if reason := why_not(row):
                raise ValueError(f"{path} can't be imported: {reason}")
            row["verdict"] = "approved_for_import"
        elif choice != "reject":
            raise ValueError(f"unknown choice {choice!r}")
        elif before not in ("quarantined", "duplicate_refused"):
            row["verdict"] = "rejected"
        closed = []
        for decision in decisions:
            if choice == "accept" and decision["kind"] == "lossy_consent":
                # The consent stays in the list: phase 2 looks for it there.
                if decision.get("resolution") != "apply":
                    decision["resolution"] = "apply"
                    lines.append(f"{path}: apply the repair that removes content")
                continue
            if (
                decision["kind"] == "duplicate"
                and row["verdict"] == "duplicate_refused"
            ):
                continue  # the refusal's own record
            closed.append(decision)
        for decision in closed:
            new["decisions_needed"].remove(decision)
            decision.pop("resolution", None)
            new.setdefault("settled", []).append(
                decision | {"choice": choice, "when": when}
            )
            lines.append(f"{path}: {KINDS[decision['kind']]}: {choice}ed")
        if row["verdict"] != before:
            lines.append(f"{path}: {VERDICTS[before]} -> {VERDICTS[row['verdict']]}")
    if lines:
        manifest.approve_from_verdicts(new)
        if new["signed"]:
            lines.append("the signature is removed; sign the manifest again")
        new |= {"signed": False, "signed_at": None, "signature": None}
    return new, lines


def load(manifest_path: str) -> tuple[dict, str]:
    """The manifest and the digest of the file it was read from."""
    with open(manifest_path, "rb") as stream:
        data = stream.read()
    man = json.loads(data)
    if problems := manifest.validate(
        man, check_seal=False, check_approval_pairing=False
    ):
        raise ValueError("; ".join(problems))
    return man, acquisition.content(manifest_path)["sha256"]


def save(manifest_path: str, man: dict, digest: str) -> None:
    """Replace the manifest, unless it changed or its books are imported."""
    with acquisition.batch_lock(manifest_path):
        if acquisition.receipt_path(manifest_path).exists():
            raise ValueError("this batch is already imported")
        if acquisition.content(manifest_path)["sha256"] != digest:
            raise ValueError("the manifest changed while you were reviewing it")
        manifest.save(man, manifest_path)


# --- what the reviewer reads ---------------------------------------------------------


def _short(value) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = " ".join(text.split())
    return text if len(text) <= _BOUND else text[: _BOUND - 3] + "..."


def title(row: dict) -> str:
    stamps = row["stamps"] or {}
    authors = stamps.get("authors") or []
    name = stamps.get("title") or row["path"].rpartition("/")[2]
    return f"{name} - {' & '.join(map(str, authors))}" if authors else str(name)


def held_copy(db, row: dict) -> str | None:
    """The library book a duplicate matched."""
    from cquarry.helpers import normalize_author_display

    match = row.get("duplicate_of")
    if type(match) is not int or (book := db.get_book(match)) is None:
        return str(match) if match else None
    formats = ", ".join(sorted(db.get_formats(match))) or "no files"
    authors = normalize_author_display(book["authors"]) if book["authors"] else ""
    return f"book {match}: {book['title']} - {authors} ({formats})"


def describe(man: dict, row: dict, db) -> list[str]:
    """Everything the manifest knows about one file, bounded."""
    lines = [title(row), VERDICTS[row["verdict"]], "", f"File: {row['path']}"]
    if origin := row.get("origin"):
        lines.append(f"Downloaded as: {origin['path']}")
    lines.append(f"Source: {row['provenance'] or 'unknown'}")
    if match := held_copy(db, row):
        lines.append(f"Matches: {match}")
    if questions := _mine(man, row["path"]):
        lines += ["", "To decide"]
        for d in questions:
            state = " (accepted)" if d.get("resolution") == "apply" else ""
            lines.append(f"- {KINDS[d['kind']]}{state}: {_short(d.get('detail', ''))}")
    lines += ["", "Stamps"]
    lines += [f"- {key}: {_short(value)}" for key, value in row["stamps"].items()]
    lines += ["", "Checks"]
    lines += [
        f"- {key}: {_short(value)}"
        for key, value in row["checks"].items()
        if key != "bindery_evidence"
    ]
    if repairs := [*row["lossy"]["repairs"], *row["repairs"]]:
        lines += ["", "Repairs"]
        for repair in repairs:
            if isinstance(repair, dict):
                state = "applied" if repair.get("applied") else "not applied yet"
                repair = f"{repair.get('summary') or repair} ({state})"
            lines.append(f"- {_short(repair)}")
    if done := [s for s in man.get("settled", ()) if s.get("file") == row["path"]]:
        lines += ["", "Settled"]
        lines += [
            f"- {KINDS.get(s.get('kind'), s.get('kind'))}: {s.get('choice')}ed "
            f"{s.get('when')}"
            for s in done
        ]
    return lines
