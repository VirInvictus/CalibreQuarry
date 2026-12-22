"""Structured write previews over cquarry's isolated dry-run snapshot.

Wraps ``WritableCalibreDB.dry_run()`` (cquarry >= 2.9.0, current in the
2.13.0 floor) for the CLI's set and schema write surfaces: the same
action closures the apply path runs execute against an in-memory working
copy, the engine fills a ChangePlan, and the whole snapshot rolls back.
The live database, its WAL state, and the library files are never
touched; the engine refuses an uncheckpointed WAL up front and refuses
again if the catalogue file changes during the pass.

Rows carry the honest applied/already-so statuses the working copy
reports, plus one preview-only status: ``unsupported`` for operations
outside the engine's preview whitelist, recognized by the handle's own
"... is unavailable in a write preview" message. Everything else is
``failed``. A per-row catch keeps the snapshot batch un-poisoned, so the
plan still collects when individual rows fail: the same row semantics an
apply pass would produce, minus the commit.

Write-path code: imports cquarry.write. Read modes never import it.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Iterable
from dataclasses import asdict
from typing import Any

from cquarry_cli import guards

#: The engine's typed refusal text for operations outside the preview
#: whitelist (cquarry._write_preview._PreviewOperations). Matched by
#: substring because the whitelist itself is private.
_UNSUPPORTED_MARK = "unavailable in a write preview"

#: The shape ``plan_payload`` always produces; reported verbatim when an
#: empty selection skips the engine or a guard refuses the pass.
EMPTY_PAYLOAD: dict = {
    "books": {},
    "preferences": {},
    "custom_columns": {},
    "file_ops": [],
    "cascade_book_ids": [],
}


def run_preview(
    db_path: str, work: Callable[[Any], Iterable[dict]]
) -> tuple[list[dict], Any]:
    """Execute ``work(handle)`` against an isolated engine snapshot.

    Opens a ``WritableCalibreDB`` only to hand the engine its handle;
    every action writes to the in-memory working copy and the engine
    rolls the snapshot back on exit. Returns ``(rows, plan)`` where
    ``plan`` is the engine's filled ChangePlan (books, preferences,
    custom_columns, file_ops, cascade_book_ids).
    """
    from cquarry.write import WritableCalibreDB

    with WritableCalibreDB(db_path) as wdb, wdb.dry_run() as (handle, plan):
        rows = list(work(handle))
    return rows, plan


def run_action(handle: Any, label: str, action: Callable) -> dict:
    """Run one action on the preview handle; return its row (no book id).

    Two action shapes arrive here: writeops closures return an
    ``(exit_code, status)`` tuple, schema verbs return their bare
    ``changed`` value (bool or the created column number). The engine's
    whitelist refusal is the typed ``unsupported`` status; any other
    exception is a plain ``failed`` row, recorded and survived exactly
    like the apply loops record one.
    """
    try:
        result = action(handle)
        if isinstance(result, tuple) and len(result) == 2:
            _rc, changed = result
        else:
            changed = result
        if isinstance(changed, str):
            status = changed or "applied"
        else:
            status = "applied" if changed else "already-so"
        return {"verb": label, "status": status, "detail": None}
    except RuntimeError as e:
        if _UNSUPPORTED_MARK in str(e):
            return {"verb": label, "status": "unsupported", "detail": str(e)}
        return {"verb": label, "status": "failed", "detail": str(e)}
    except Exception as e:  # the row records it, the pass survives
        return {"verb": label, "status": "failed", "detail": str(e)}


def preview_pass(
    db_path: str,
    work: Callable[[Any], Iterable[dict]] | None,
    *,
    context_label: str = "--preview",
) -> tuple[int, list[dict], dict]:
    """One dispatch-ready preview pass: rails, snapshot, refusal mapping.

    Runs the closed-Calibre rails (no backup: nothing is written), then
    the isolated snapshot pass unless ``work`` is None (an empty
    selection: the engine is never opened). Engine refusals (WAL guard,
    active journal, catalogue changed mid-pass) and lock/OSError map to
    exit 1 with their message on stderr. Returns
    ``(exit_code, rows, payload)``; ``payload`` is the plan's JSON shape
    (``EMPTY_PAYLOAD`` whenever the pass did not run).
    """
    rc, _backup = guards.preflight_write_rails(
        db_path,
        backup_dir=None,
        require_backup=False,
        make_backup_now=False,
        check_calibre=True,
        context_label=context_label,
    )
    if rc:
        return rc, [], dict(EMPTY_PAYLOAD)
    if work is None:
        return 0, [], dict(EMPTY_PAYLOAD)

    import sqlite3 as _sqlite3

    try:
        rows, plan = run_preview(db_path, work)
    except RuntimeError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1, [], dict(EMPTY_PAYLOAD)
    except _sqlite3.OperationalError as e:
        print(guards.format_lock_error(e), file=sys.stderr)
        return 1, [], dict(EMPTY_PAYLOAD)
    except (_sqlite3.Error, ValueError) as e:
        # #318: a corrupt snapshot or an engine validation refusal is a
        # run-time failure with the typed empty payload, not a traceback.
        print(f"ERROR: {e}", file=sys.stderr)
        return 1, [], dict(EMPTY_PAYLOAD)
    except OSError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1, [], dict(EMPTY_PAYLOAD)
    return 0, rows, plan_payload(plan)


def plan_payload(plan: Any) -> dict:
    """ChangePlan -> the JSON contract: string book ids, plain dicts.

    ``preferences`` and ``custom_columns`` stay present (empty when
    nothing changed) so the machine shape is stable across passes.
    """
    return {
        "books": {
            str(book_id): {
                field: _diff_payload(diff) for field, diff in changes.items()
            }
            for book_id, changes in plan.books.items()
        },
        "preferences": {
            key: _diff_payload(diff) for key, diff in plan.preferences.items()
        },
        "custom_columns": {
            label: _diff_payload(diff) for label, diff in plan.custom_columns.items()
        },
        "file_ops": [asdict(op) for op in plan.file_ops],
        "cascade_book_ids": list(plan.cascade_book_ids),
    }


def _diff_payload(diff: Any) -> dict:
    # Duck-typed on purpose: FieldDiff and SetDiff live in the engine's
    # private preview module, and the payload keys are the stable surface.
    if hasattr(diff, "added"):
        return {
            "added": list(diff.added),
            "removed": list(diff.removed),
            "old_order": list(diff.old_order),
            "new_order": list(diff.new_order),
        }
    return {"old": diff.old, "new": diff.new}


def render_plan_lines(payload: dict) -> list[str]:
    """Human-readable Preview section lines for a plan payload."""
    lines: list[str] = []
    changed_books = {
        book_id for book_id, changes in payload["books"].items() if changes
    }
    if (
        not changed_books
        and not payload["preferences"]
        and not payload["custom_columns"]
        and not payload["file_ops"]
    ):
        return ["No changes would be made."]

    for book_id, changes in payload["books"].items():
        head = f"book {book_id}"
        if int(book_id) in payload["cascade_book_ids"]:
            head += " (cascaded)"
        lines.append(f"{head}:")
        if not changes:
            lines.append("  (no change)")
            continue
        for field, diff in changes.items():
            if "added" in diff:
                parts = [f"+ {v!r}" for v in diff["added"]]
                parts += [f"- {v!r}" for v in diff["removed"]]
                lines.append(f"  {field}: " + ", ".join(parts))
            else:
                lines.append(
                    f"  {field}: {_brief(diff['old'])} -> {_brief(diff['new'])}"
                )

    cascaded = payload["cascade_book_ids"]
    if cascaded:
        listed = ", ".join(str(i) for i in cascaded)
        lines.append(f"Cascaded (changed without being targeted): {listed}")

    for key, diff in payload["preferences"].items():
        lines.append(f"preference {key}:")
        lines.append(f"  old: {_jsonish(diff['old'])}")
        lines.append(f"  new: {_jsonish(diff['new'])}")
    for label, diff in payload["custom_columns"].items():
        if "added" in diff:
            parts = [f"+ {v!r}" for v in diff["added"]]
            parts += [f"- {v!r}" for v in diff["removed"]]
            lines.append(f"column #{label}: " + ", ".join(parts))
        else:
            lines.append(
                f"column #{label}: {_jsonish(diff['old'])} -> {_jsonish(diff['new'])}"
            )

    ops = payload["file_ops"]
    if ops:
        lines.append(f"Deferred file operations: {len(ops)}")
        for op in ops:
            lines.append(f"  - {_file_op_line(op)}")
    return lines


def _brief(value) -> str:
    text = repr(value)
    return text if len(text) <= 60 else text[:57] + "..."


def _jsonish(value) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    except TypeError, ValueError:
        text = repr(value)
    return text if len(text) <= 100 else text[:97] + "..."


def _file_op_line(op: dict) -> str:
    desc = f"{op['action']} book {op['book_id']}"
    if op.get("format"):
        desc += f" [{op['format']}]"
    if op.get("source") and op.get("destination"):
        desc += f": {op['source']} -> {op['destination']}"
    elif op.get("destination"):
        desc += f" -> {op['destination']}"
    elif op.get("source"):
        desc += f": {op['source']}"
    return desc


__all__ = [
    "EMPTY_PAYLOAD",
    "plan_payload",
    "preview_pass",
    "render_plan_lines",
    "run_action",
    "run_preview",
]


def preview_summary_counts(rows: list) -> dict:
    """The typed rows' four counts, shared by the setwrite and schema
    preview renderers (#329): applied / already-so / failed /
    unsupported. Unsupported rows are a separate count, not a subset of
    failed."""
    return {
        "applied": sum(1 for r in rows if r["status"] == "applied"),
        "already": sum(1 for r in rows if r["status"] == "already-so"),
        "failed": sum(1 for r in rows if r["status"] == "failed"),
        "unsupported": sum(1 for r in rows if r["status"] == "unsupported"),
    }
