"""The FTS index run verb (#327)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def _change_fts_state(db, args, verb: str, *, apply: bool, before_apply) -> int:
    from cquarry_cli.db_ops_common import emit_verb_json, verb_format

    as_json = verb_format(args) is not None

    from cquarry.write import WritableCalibreDB
    from cquarry_cli.backups import make_backup
    from cquarry_cli.integrate import resolve_targets
    from cquarry_cli.modes.fts import fts_sidecar_path

    queue_action = verb.startswith("queue_")
    ids = None
    if (
        getattr(args, "ids", None) is not None
        or getattr(args, "search", None) is not None
    ):
        if not queue_action:
            print(
                "ERROR: FTS targets are only valid with a queue action.",
                file=sys.stderr,
            )
            return 2
        try:
            ids = resolve_targets(db, args)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        if not ids:
            if as_json:
                emit_verb_json({"verb": f"fts_{verb}", "matched": 0})
            elif not getattr(args, "quiet", False):
                print("No books matched the FTS queue selection.")
            return 0
    sidecar = fts_sidecar_path(db.db_path)
    if queue_action and not os.path.isfile(sidecar):
        print(
            "ERROR: No FTS sidecar is present. Start Calibre with indexing enabled "
            "to initialize the queue.",
            file=sys.stderr,
        )
        return 1
    if not apply:
        if as_json:
            emit_verb_json({"plan": {"verb": f"fts_{verb}", "apply": False}})
        elif queue_action:
            scope = "all books" if ids is None else f"{len(ids)} selected book(s)"
            print(f"FTS {verb.replace('_', '-')} plan for {scope}.")
        else:
            print(
                f"FTS {verb} plan: set the indexing preference. Calibre manages its extraction workers."
            )
        if not as_json:
            print("Dry run: nothing executed. Use --apply with --backup-dir.")
        return 0
    if before_apply and (rc := before_apply()):
        return rc
    if queue_action:
        try:
            make_backup(sidecar, args.backup_dir, sidecar=True)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
    with WritableCalibreDB(db.db_path) as writer, writer.batch():
        if verb in ("enable", "disable"):
            writer.set_preference("fts_enabled", verb == "enable")
            summary = f"FTS indexing preference {'enabled' if verb == 'enable' else 'disabled'}."
        elif verb == "queue_reindex":
            count = (
                writer.fts_reindex_all()
                if ids is None
                else sum(writer.fts_reindex_book(bid) for bid in ids)
            )
            summary = f"Added {count} pair(s) to the FTS queue."
        else:
            count = (
                writer.fts_queue_clear()
                if ids is None
                else sum(writer.fts_queue_clear(bid) for bid in ids)
            )
            summary = f"Removed {count} pair(s) from the FTS queue."
    if as_json:
        emit_verb_json({"verb": f"fts_{verb}", "summary": summary})
    else:
        print(summary)
    return 0


def run_fts_index(db, args, *, apply: bool, before_apply=None) -> int:
    """Read and manage FTS state natively; let Calibre extract format text."""
    from cquarry_cli.db_ops_common import emit_verb_json, verb_format

    as_json = verb_format(args) is not None
    if getattr(args, "fts_status", False):
        if (
            getattr(args, "ids", None) is not None
            or getattr(args, "search", None) is not None
        ):
            print(
                "ERROR: FTS targets are only valid with a queue action.",
                file=sys.stderr,
            )
            return 2
        if not db.is_fts_enabled():
            if as_json:
                emit_verb_json({"verb": "fts-status", "enabled": False})
            else:
                print("FTS indexing is disabled for this library.")
            return 0
        if not Path(db.db_path).with_name("full-text-search.db").is_file():
            if as_json:
                emit_verb_json(
                    {"verb": "fts-status", "enabled": True, "sidecar_present": False}
                )
            else:
                print(
                    "FTS indexing is enabled. Calibre has not initialized the index sidecar."
                )
            return 0
        dirty, total = db.fts_indexing_progress()
        if as_json:
            emit_verb_json(
                {
                    "verb": "fts-status",
                    "enabled": True,
                    "sidecar_present": True,
                    "queued": dirty,
                    "catalogued": total,
                }
            )
        else:
            print(
                f"FTS indexing is enabled: {dirty} queued format(s) of {total} catalogued."
            )
        return 0
    for verb in ("enable", "disable", "queue_reindex", "queue_clear"):
        if getattr(args, verb, False):
            return _change_fts_state(
                db, args, verb, apply=apply, before_apply=before_apply
            )
    if (
        getattr(args, "ids", None) is not None
        or getattr(args, "search", None) is not None
    ):
        print("ERROR: FTS targets are only valid with a queue action.", file=sys.stderr)
        return 2

    library = str(Path(db.db_path).resolve().parent)
    queue = db.get_dirtied_formats()
    if not queue:
        if as_json:
            emit_verb_json({"verb": "fts-index", "queued": 0})
        else:
            print("The extraction queue is empty: nothing to index.")
        return 0
    items = [f"{book}:{fmt}" for book, fmt in queue]
    if not apply:
        if as_json:
            emit_verb_json({"plan": {"verb": "fts-index", "pairs": items}})
            return 0
        print(
            f"fts-index plan: {len(queue)} queued (book:format) pair(s) "
            "for Calibre's extractor:"
        )
        for item in items[:30]:
            print(f"  {item}")
        if len(items) > 30:
            print(f"  ... and {len(items) - 30} more")
        print(
            "Dry run: nothing executed. --apply runs calibredb fts_index "
            "reindex over exactly these pairs (Calibre closed)."
        )
        return 0
    if not shutil.which("calibredb"):
        print("ERROR: calibredb is not on PATH.", file=sys.stderr)
        return 2
    if before_apply and (rc := before_apply()):
        return rc
    chunk_size = 100
    for start in range(0, len(items), chunk_size):
        chunk = items[start : start + chunk_size]
        try:
            proc = subprocess.run(
                ["calibredb", "fts_index", "--library", library, "reindex", *chunk],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=3600,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            detail = str(exc)
        else:
            if proc.returncode == 0:
                continue
            detail = proc.stderr.strip()[:300]
        print(
            f"ERROR: fts_index reindex failed on items {start + 1}–{start + len(chunk)} "
            f"of {len(items)}: {detail}",
            file=sys.stderr,
        )
        return 1
    if as_json:
        emit_verb_json({"verb": "fts-index", "queued": len(items)})
    else:
        print(f"Queued {len(items)} (book:format) pair(s) for extraction.")
    return 0
