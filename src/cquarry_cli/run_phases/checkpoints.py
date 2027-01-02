"""What each phase-3 stage saw, so a later run can tell if it still holds (#379).

A stage's history entry carries ``when``, the ``tools`` it ran with, and
``state``: one digest per book over its catalogue record and its files. A
stage is current for a book while that digest still describes the book, or
while only later recorded stages moved it on.
"""

from __future__ import annotations

from datetime import UTC, datetime

from cquarry_cli import VERSION, acquisition, run

#: The mechanical stages of phase 3, in the order they run.
STAGES = ("bindery", "reconcile", "validation")


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def tools(stage: str) -> dict[str, str | None]:
    """The versions a stage's result depends on; None when one can't be read."""
    found: dict[str, str | None] = {"calibrequarry": VERSION}
    command = {"bindery": "bindery", "reconcile": "calibredb"}.get(stage)
    if command:
        try:
            proc = run._run([command, "--version"], timeout=30)
            lines = (proc.stdout or "").strip().splitlines()
        except Exception:
            lines = []
        found[command] = lines[0].strip() if lines else None
    return found


def book_state(db, receipt: dict) -> dict[str, str]:
    """One digest per imported book: its catalogue record and its files."""
    from cquarry.catalogue import capture_catalogue

    ids = [row["book_id"] for row in receipt["books"].values()]
    records = {
        row.book_id: [[field.field, field.digest] for field in row.fields]
        for row in capture_catalogue(db, book_ids=ids).books
    }
    return {
        str(book_id): acquisition.json_digest(
            [records.get(book_id), acquisition.artifact_contents(db, book_id)]
        )
        for book_id in ids
    }


def concerned(receipt: dict, stage: str) -> list[int]:
    """The books a stage works on. Bindery reads EPUBs and fails when none of
    the books it is given has one."""
    return [
        row["book_id"]
        for row in receipt["books"].values()
        if stage != "bindery" or "EPUB" in row["artifacts"]
    ]


def last_entry(receipt: dict, stage: str) -> tuple[int, dict] | None:
    return next(
        (
            (number, entry)
            for number, entry in reversed(list(enumerate(receipt["history"])))
            if entry.get("phase") == stage
        ),
        None,
    )


def current_books(receipt: dict, stage: str, state: dict[str, str]) -> set[str]:
    """The books a stage's last result still describes.

    Reconcile rewrites files after Bindery checked them, so a later recorded
    stage carries an earlier result forward from the state it started at."""
    found = last_entry(receipt, stage)
    if found is None:
        return set()
    number, entry = found
    reached = dict(entry.get("state") or {})
    for later in receipt["history"][number + 1 :]:
        if later.get("phase") not in STAGES:
            continue
        before, after = later.get("state_before") or {}, later.get("state") or {}
        for key, digest in reached.items():
            if key in after and before.get(key) == digest:
                reached[key] = after[key]
    return {key for key, digest in reached.items() if state.get(key) == digest}


def succeeded(entry: dict) -> bool:
    # None is a reconcile that --recover-reconcile proved by reading back.
    code = entry.get("exit_code")
    return code in (0, None) or (
        entry.get("phase") == "bindery" and code == 2 and entry.get("advisory") is True
    )


def unfinished(receipt: dict, stage: str, state: dict[str, str], versions) -> list[int]:
    """The books whose stage has to run again: it failed, never ran, used
    other tool versions, or the book changed since."""
    found = last_entry(receipt, stage)
    done: set[str] = set()
    if (
        found
        and succeeded(found[1])
        and found[1].get("tools") == versions
        and None not in versions.values()
    ):
        done = current_books(receipt, stage, state)
    return [n for n in concerned(receipt, stage) if str(n) not in done]
