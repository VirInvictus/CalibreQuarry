"""Database-maintenance run verbs: backup-metadata, restore-database,
clone, fts-index, trash, and maintain.

Extracted from ``integrate.py`` (#103) so ``integrate.py`` owns format
and cover operations while this module owns library-level database and
trash lifecycle commands.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path


def _readonly_connect(path: str):
    """A read-only SQLite connection over an encoded file URI (#266).

    A raw ``f"file:{path}?mode=ro"`` treats ordinary filename punctuation
    as URI syntax: ``#`` starts a fragment and ``%`` starts an escape, so
    the maintenance dry runs silently opened a different (empty)
    database for a library under ``Shelf #2``. ``Path.as_uri()`` is the
    encoding the sidecar backup already uses (``backups._backup_sidecar``).
    """
    import sqlite3 as _sqlite3

    return _sqlite3.connect(Path(path).absolute().as_uri() + "?mode=ro", uri=True)


def plan_backup_metadata(db, args) -> list[dict]:
    """An OPF per queued book, or every book with --all."""
    if getattr(args, "all", False):
        return [
            {"book": bid, "action": "backup_opf", "detail": "--all"}
            for bid in sorted(db.all_ids())
        ]
    return [{"book": bid, "action": "backup_opf"} for bid in db.get_dirtied_books()]


def run_backup_metadata(db, args, *, apply: bool, before_apply=None) -> int:
    """Regenerate sidecar OPFs without embedding metadata into book formats."""
    from cquarry.write import WritableCalibreDB
    from cquarry_cli.integrate import _print_plan, _print_results

    plans = plan_backup_metadata(db, args)
    if not plans:
        if getattr(args, "format", None) == "json":
            return (
                _print_results(plans, args, 0, 0)
                if apply
                else _print_plan(plans, args, "backup-metadata plan")
            )
        print("The OPF queue is empty: nothing to regenerate.")
        return 0
    if not apply:
        return _print_plan(plans, args, "backup-metadata plan")
    if before_apply and (rc := before_apply()):
        return rc
    with WritableCalibreDB(db.db_path) as writer:
        outcome = writer.backup_metadata(book_ids=[row["book"] for row in plans])
    written = set(outcome["written"])
    failed = outcome["failed"]
    for row in plans:
        bid = row["book"]
        if bid in written:
            row["result"] = "applied"
        elif bid in failed:
            row.update(result="failed", detail=failed[bid])
        else:
            row.update(result="skipped", detail="no book directory")
    if getattr(args, "format", None) == "json":
        return _print_results(plans, args, len(written), len(failed))
    for bid, detail in failed.items():
        print(f"ERROR: backup metadata for book #{bid}: {detail}", file=sys.stderr)
    print(
        f"Regenerated sidecar OPFs for {len(written)} book(s); {len(outcome['skipped'])} skipped."
    )
    return 1 if failed else 0


def _empty_library_target(raw: str) -> Path:
    target = Path(raw).expanduser()
    if target.is_symlink():
        raise ValueError(f"--target is a symbolic link: {target}")
    if target.exists() and not target.is_dir():
        raise ValueError(f"--target is not a directory: {target}")
    if target.exists() and any(target.iterdir()):
        raise ValueError(f"--target is not empty: {target}")
    return target


#: The engine's refusal of a reserved ``_index`` label, or such a label
#: named in a failure. ``series_index`` (the built-in column) is excluded,
#: so an unrelated error that merely mentions it gains no hint.
_LEGACY_INDEX_REFUSAL = re.compile(
    r"\bends? (?:in|with) _index\b"
    r"|\bending (?:in|with) _index\b"
    r"|\bend with _index\b"
    r"|\b(?!series_index\b)[a-z][a-z0-9]*_index\b"
)


def _legacy_index_hint(exc: BaseException) -> str:
    """The heal-first advice for a library holding a legacy ``_index`` column.

    cquarry's clone and restore rebuild the column schema through the
    guarded creator, which refuses ``_index`` labels (upstream Calibre
    9.21's reserved suffix), so a library that already carries such a
    column cannot be cloned or restored until Calibre renames or removes
    it (issue #243). Empty for every other refusal."""
    if not _LEGACY_INDEX_REFUSAL.search(str(exc)):
        return ""
    # The engine's refusal carries no terminal punctuation; the hint is a
    # sentence of its own.
    gap = "" if str(exc).rstrip().endswith((".", "!", "?")) else "."
    return (
        f"{gap} The library holds a legacy column whose label ends in _index; "
        "rename or remove that column in Calibre before cloning or restoring."
    )


def run_create_library(args, *, apply: bool, before_apply=None) -> int:
    from cquarry.write import create_library

    if not getattr(args, "target", None):
        print("ERROR: run create-library needs --target DIR.", file=sys.stderr)
        return 2
    try:
        target = _empty_library_target(args.target)
    except (ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if not apply:
        print(
            f"create-library plan: create an empty Calibre library in {target}. Pass --apply to create it."
        )
        return 0
    if before_apply and (rc := before_apply()):
        return rc
    try:
        database = create_library(target)
    except (ValueError, OSError) as exc:
        print(f"ERROR: could not create library: {exc}", file=sys.stderr)
        return 1
    print(f"Created {database}.")
    return 0


def _show_restore_conflicts(report: dict) -> None:
    for conflict in report.get("conflicts", ()):
        choices = ", ".join(
            f"{value!r} (book {book_id})"
            for value, book_id in zip(
                conflict["values"], conflict["book_ids"], strict=True
            )
        )
        print(
            f"Restore finding: {conflict['kind']} {conflict['name']!r} has conflicting "
            f"links {choices}. Restore selected {conflict['selected']!r}.",
            file=sys.stderr,
        )


def _show_restore_unrecognized_meta(report: dict) -> None:
    """#334: the engine's lossless OPF diagnostics (cquarry 2.20.0) --
    sidecar metadata a rebuild will not carry, named before the commit."""
    aggregated = report.get("unrecognized_meta") or {}
    for tag, ids in sorted(aggregated.items()):
        if not ids:
            continue
        print(
            f"Restore finding: {tag} on book(s) {', '.join(str(i) for i in ids)} "
            "is not restored by tools.",
            file=sys.stderr,
        )


def run_restore_database(db, args, *, apply: bool, before_apply=None) -> int:
    """Plan or recover a catalogue from its stored OPFs."""
    from cquarry.write import restore_database

    raw = getattr(args, "target", None)
    if not raw:
        print("ERROR: run restore-database needs --target DIR.", file=sys.stderr)
        return 2
    target = Path(raw).expanduser()
    if target.is_symlink() or not target.is_dir():
        print(f"ERROR: --target is not a directory: {target}", file=sys.stderr)
        return 2
    db_present = os.path.lexists(target / "metadata.db")
    if db_present and not getattr(args, "force", False):
        print(
            f"ERROR: --target already holds a metadata.db ({target}); use --force to replace it.",
            file=sys.stderr,
        )
        return 2

    try:
        plan = restore_database(target, dry_run=True)
    except (ValueError, OSError) as exc:
        print(
            f"ERROR: could not plan restore: {exc}{_legacy_index_hint(exc)}",
            file=sys.stderr,
        )
        return 2

    print(
        f"restore plan: {plan['recoverable']} recoverable book(s) under {target}; "
        f"existing metadata.db: {'YES' if db_present else 'none'}"
    )
    for error in plan["errors"]:
        print(f"Restore finding: {error}", file=sys.stderr)
    if not plan["recoverable"]:
        if plan["errors"]:
            return 1
        print(
            f"ERROR: no metadata.opf book folders under {target}: nothing to restore from.",
            file=sys.stderr,
        )
        return 2
    if not apply:
        _show_restore_conflicts(plan)
        _show_restore_unrecognized_meta(plan)
        print(
            "Dry run: nothing executed. --apply rebuilds the database from the stored OPFs "
            "and available preferences with Calibre closed. Recovery cannot recover "
            "unrecorded settings or content."
        )
        return 1 if plan["failed"] else 0
    if before_apply and (rc := before_apply()):
        return rc
    # Respect the force gate again after the recovery scan.
    if not getattr(args, "force", False) and os.path.lexists(target / "metadata.db"):
        print(
            "ERROR: a metadata.db appeared at --target; use --force to replace it.",
            file=sys.stderr,
        )
        return 2
    try:
        outcome = restore_database(target)
    except (ValueError, OSError) as exc:
        print(
            f"ERROR: restore_database failed: {exc}{_legacy_index_hint(exc)}",
            file=sys.stderr,
        )
        return 1
    for error in outcome["errors"]:
        if error not in plan["errors"]:
            print(f"Restore finding: {error}", file=sys.stderr)
    _show_restore_conflicts(outcome)
    _show_restore_unrecognized_meta(outcome)
    print(f"Restored {outcome['restored']} book(s) under {target}.")
    if outcome["pre_restore_path"]:
        print(f"Previous database: {outcome['pre_restore_path']}")
    return 1 if not outcome["restored"] or outcome["failed"] else 0


def plan_clone(db, args) -> dict:
    raw = getattr(args, "target", None)
    if not raw:
        raise ValueError("run clone needs --target DIR")
    target = Path(raw).expanduser()
    library = Path(db.db_path).resolve().parent
    resolved = target.resolve()
    if resolved == library:
        raise ValueError(f"--target is the current library ({library})")
    if resolved.is_relative_to(library):
        raise ValueError(f"--target ({resolved}) sits inside the library ({library})")
    return {"target": str(_empty_library_target(raw)), "source": str(library)}


def run_clone(db, args, *, apply: bool, before_apply=None) -> int:
    from cquarry.write import clone_library

    try:
        plan = plan_clone(db, args)
    except (ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if not apply:
        print(
            f"clone plan: {plan['source']} -> {plan['target']} "
            "(fresh schema: custom columns, virtual libraries, saved searches, and settings; NO books)"
        )
        print("Dry run: nothing executed. --apply creates the empty clone.")
        return 0
    if before_apply and (rc := before_apply()):
        return rc
    try:
        clone_library(db, plan["target"])
    except (OSError, ValueError) as exc:
        print(f"ERROR: clone failed: {exc}{_legacy_index_hint(exc)}", file=sys.stderr)
        return 1
    print(f"Cloned the schema of {plan['source']} into {plan['target']} (no books).")
    return 0


def _change_fts_state(db, args, verb: str, *, apply: bool, before_apply) -> int:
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
            print("No books matched the FTS queue selection.")
            return 0
    sidecar = fts_sidecar_path(db.db_path)
    if queue_action and not os.path.isfile(sidecar):
        print(
            "No FTS sidecar is present. Start Calibre with indexing enabled to initialize the queue."
        )
        return 1
    if not apply:
        if queue_action:
            scope = "all books" if ids is None else f"{len(ids)} selected book(s)"
            print(f"FTS {verb.replace('_', '-')} plan for {scope}.")
        else:
            print(
                f"FTS {verb} plan: set the indexing preference. Calibre manages its extraction workers."
            )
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
    print(summary)
    return 0


def run_fts_index(db, args, *, apply: bool, before_apply=None) -> int:
    """Read and manage FTS state natively; let Calibre extract format text."""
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
            print("FTS indexing is disabled for this library.")
        elif not Path(db.db_path).with_name("full-text-search.db").is_file():
            print(
                "FTS indexing is enabled. Calibre has not initialized the index sidecar."
            )
        else:
            dirty, total = db.fts_indexing_progress()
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
        print("The extraction queue is empty: nothing to index.")
        return 0
    items = [f"{book}:{fmt}" for book, fmt in queue]
    if not apply:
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
    print(f"Queued {len(items)} (book:format) pair(s) for extraction.")
    return 0


def _parse_csv_ids(raw: str, flag: str) -> list[int]:
    ids: list[int] = []
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            ids.append(int(part))
        except ValueError:
            raise ValueError(f"{flag} expects integer book ids, got {part!r}") from None
    if not ids:
        raise ValueError(f"{flag} requires at least one book id")
    return list(dict.fromkeys(ids))


def _parse_csv_formats(raw: str) -> list[str]:
    fmts = [p.strip().upper() for p in (raw or "").split(",") if p.strip()]
    if not fmts:
        raise ValueError("--formats requires at least one format name")
    return list(dict.fromkeys(fmts))


def _copy_trash(db_path: str, args, entries: list[dict], *, apply: bool) -> int:
    from cquarry_cli.output import ensure_output_dir, outside_library_target

    try:
        if not args.copy_to:
            raise ValueError("--copy-to requires a directory")
        target = Path(outside_library_target(args.copy_to, db_path)).resolve()
        if target.exists() and not target.is_dir():
            raise ValueError(f"--copy-to is not a directory: {target}")
        ids = (
            set(_parse_csv_ids(args.copy_ids, "--ids"))
            if args.copy_ids is not None
            else None
        )
        fmts = (
            set(_parse_csv_formats(args.formats)) if args.formats is not None else None
        )
        plan = []
        for entry in entries:
            bid = entry["book_id"]
            if not isinstance(bid, int) or (ids is not None and bid not in ids):
                continue
            if entry["category"] == "book":
                if fmts is None:
                    plan.append(
                        {"book": bid, "category": "book", "name": f"book-{bid}"}
                    )
            else:
                formats = entry["formats"]
                if fmts is not None:
                    formats = [fmt for fmt in formats if fmt in fmts]
                if formats:
                    plan.append(
                        {
                            "book": bid,
                            "category": "format",
                            "name": f"formats-{bid}",
                            "formats": formats,
                        }
                    )
        missing = (
            ids.difference(entry["book"] for entry in plan)
            if ids is not None
            else set()
        )
        if missing:
            raise ValueError(
                "no matching trash entries for book(s) "
                + ", ".join(map(str, sorted(missing)))
            )
        for entry in plan:
            if os.path.lexists(target / entry["name"]):
                raise ValueError(
                    f"trash export destination already exists: {target / entry['name']}"
                )
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if apply and plan:
        # The engine supplies the rescue copies. Stage every item first so a
        # failed item cannot publish a subset or overwrite an existing export.
        from cquarry.write import WritableCalibreDB

        try:
            ensure_output_dir(str(target), db_path)
            with tempfile.TemporaryDirectory(
                prefix=".cquarry-trash-", dir=target
            ) as temporary:
                stage = Path(temporary)
                with WritableCalibreDB(db_path) as adapter:
                    for entry in plan:
                        bid = entry["book"]
                        destination = stage / entry["name"]
                        if entry["category"] == "book":
                            _check_trash_source(db_path, "b", bid)
                            adapter.copy_book_from_trash(bid, destination)
                        else:
                            _check_trash_source(db_path, "f", bid, entry["formats"])
                            for fmt in entry["formats"]:
                                adapter.copy_format_from_trash(
                                    bid, fmt, destination / fmt.lower()
                                )
                with ExitStack() as rollback:
                    for entry in plan:
                        destination = target / entry["name"]
                        destination.mkdir()
                        rollback.callback(
                            shutil.rmtree, destination, ignore_errors=True
                        )
                        for child in (stage / entry["name"]).iterdir():
                            child.rename(destination / child.name)
                    rollback.pop_all()
        except (OSError, ValueError) as exc:
            print(f"ERROR: trash export failed: {exc}", file=sys.stderr)
            return 1
    if getattr(args, "format", None) == "json":
        print(
            json.dumps(
                {"destination": str(target), "entries": plan, "applied": apply},
                indent=2,
            )
        )
    else:
        print(
            f"{'Copied' if apply else 'Would copy'} {len(plan)} trash entr{'y' if len(plan) == 1 else 'ies'} to {target}."
        )
        for entry in plan:
            print(f"  {entry['name']}")
    return 0


def _check_trash_source(db_path: str, category: str, book_id: int, formats=()) -> None:
    """Reject links and special files before handing a source to the copier."""
    parent = Path(db_path).absolute().parent / ".caltrash"
    root = parent / category / str(book_id)
    if any(
        path.is_symlink() or not path.is_dir() for path in (parent, root.parent, root)
    ):
        raise ValueError(f"invalid trash directory for book #{book_id}")
    candidates = (root / fmt.lower() for fmt in formats) if formats else root.rglob("*")
    for path in candidates:
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError(f"invalid file in trash for book #{book_id}: {path.name}")


def run_trash(db_path: str, args, *, apply: bool, before_apply=None) -> int:
    """`run trash`: the .caltrash lifecycle over cquarry's trash verbs.

    Dry run (the default) lists every entry or shows the planned restore /
    delete / expire / empty action. ``--empty``, ``--expire DAYS``, and
    ``--delete ID[,ID...]`` are pure filesystem (no backup needed, closed-
    Calibre guard still applies). ``--restore ID[,ID...]`` (whole book or
    ``--formats FMT[,FMT...]``) mutates ``metadata.db`` and therefore
    demands ``--backup-dir`` at ``--apply``."""
    from cquarry.db import CalibreDB
    from cquarry_cli.modes.trash import trash_entries

    empty = bool(getattr(args, "empty", False))
    raw_days = getattr(args, "expire", None)
    raw_restore = getattr(args, "restore", None)
    raw_formats = getattr(args, "formats", None)
    raw_delete = getattr(args, "delete", None)
    copy_to = getattr(args, "copy_to", None)
    copy_ids = getattr(args, "copy_ids", None)

    active_modes = sum(
        bool(x)
        for x in (
            empty,
            raw_days is not None,
            raw_restore is not None,
            raw_delete is not None,
            copy_to is not None,
        )
    )
    if active_modes > 1:
        if empty and raw_days is not None and active_modes == 2:
            print(
                "ERROR: run trash takes --empty or --expire DAYS, not both.",
                file=sys.stderr,
            )
        else:
            print(
                "ERROR: run trash takes at most one of --empty, --expire, "
                "--restore, --delete, --copy-to.",
                file=sys.stderr,
            )
        return 2
    if raw_formats is not None and raw_restore is None and copy_to is None:
        print(
            "ERROR: --formats is only valid together with --restore or --copy-to.",
            file=sys.stderr,
        )
        return 2
    if copy_ids is not None and copy_to is None:
        print("ERROR: trash --ids requires --copy-to.", file=sys.stderr)
        return 2

    days: float | None = None
    if raw_days is not None:
        try:
            days = float(raw_days)
        except ValueError:
            print(
                f"ERROR: --expire wants a number of days, got {raw_days!r}.",
                file=sys.stderr,
            )
            return 2
        if not math.isfinite(days * 86400) or days < 0:
            print(
                "ERROR: --expire DAYS must be finite and nonnegative.", file=sys.stderr
            )
            return 2

    restore_ids: list[int] = []
    restore_formats: list[str] | None = None
    delete_ids: list[int] = []
    try:
        if raw_restore is not None:
            restore_ids = _parse_csv_ids(raw_restore, "--restore")
            if raw_formats is not None:
                restore_formats = _parse_csv_formats(raw_formats)
        if raw_delete is not None:
            delete_ids = _parse_csv_ids(raw_delete, "--delete")
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    if empty:
        mode = "empty"
    elif days is not None:
        mode = "expire"
    elif raw_restore is not None:
        mode = "restore"
    elif raw_delete is not None:
        mode = "delete"
    else:
        mode = "list"

    library_dir = os.path.dirname(os.path.abspath(db_path))
    with CalibreDB(db_path) as reader:
        entries = trash_entries(reader)
    if copy_to is not None:
        return _copy_trash(db_path, args, entries, apply=apply)
    book_entries = {e["book_id"]: e for e in entries if e["category"] == "book"}
    fmt_entries = {e["book_id"]: e for e in entries if e["category"] == "format"}
    as_json = getattr(args, "format", None) == "json"

    if mode == "restore":
        plan_items: list[dict] = []
        for bid in restore_ids:
            if restore_formats is not None:
                entry = fmt_entries.get(bid)
                avail = {f.lower() for f in (entry["files"] if entry else [])}
                for fmt_name in restore_formats:
                    plan_items.append(
                        {
                            "book": bid,
                            "action": "restore_format",
                            "format": fmt_name,
                            "present": fmt_name.lower() in avail,
                        }
                    )
            elif bid in book_entries:
                plan_items.append(
                    {
                        "book": bid,
                        "action": "restore_book",
                        "present": True,
                        "has_opf": "metadata.opf" in book_entries[bid]["files"],
                    }
                )
            elif bid in fmt_entries:
                trashed_fmts = [
                    f.upper()
                    for f in fmt_entries[bid]["files"]
                    if f.lower() != "metadata.json"
                ]
                if trashed_fmts:
                    for fmt_name in trashed_fmts:
                        plan_items.append(
                            {
                                "book": bid,
                                "action": "restore_format",
                                "format": fmt_name,
                                "present": True,
                            }
                        )
                else:
                    plan_items.append(
                        {"book": bid, "action": "restore_book", "present": False}
                    )
            else:
                plan_items.append(
                    {"book": bid, "action": "restore_book", "present": False}
                )

        if not apply:
            if as_json:
                print(
                    json.dumps(
                        {"plan": {"mode": "restore", "items": plan_items}},
                        indent=2,
                        ensure_ascii=False,
                    )
                )
            else:
                print(f"Trash restore plan ({len(plan_items)} item(s)):")
                for item in plan_items:
                    fmt_tag = f" {item['format']}" if item.get("format") else ""
                    note = "" if item["present"] else " (not found in trash)"
                    if (
                        item["action"] == "restore_book"
                        and item["present"]
                        and not item.get("has_opf")
                    ):
                        note = " (missing metadata.opf)"
                    print(f"  #{item['book']} {item['action']}{fmt_tag}{note}")
                print(
                    "Dry run: re-run with --apply and --backup-dir (Calibre closed) "
                    "to restore."
                )
            return 0

        if before_apply and (rc := before_apply()):
            return rc

        from cquarry.write import WritableCalibreDB

        results: list[dict] = []
        applied = 0
        failed = 0
        with WritableCalibreDB(db_path) as wdb:
            for item in plan_items:
                rec = dict(item)
                try:
                    if item["action"] == "restore_book":
                        wdb.move_book_from_trash(item["book"])
                    else:
                        wdb.move_format_from_trash(item["book"], item["format"])
                    rec["result"] = "applied"
                    applied += 1
                except (ValueError, OSError) as e:
                    rec["result"] = "failed"
                    rec["detail"] = str(e)
                    failed += 1
                results.append(rec)

        if as_json:
            print(
                json.dumps(
                    {
                        "plan": {"mode": "restore", "items": plan_items},
                        "results": results,
                        "applied": applied,
                        "failed": failed,
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
        else:
            print(f"Restored {applied}, failed {failed}.")
            for rec in results:
                if rec["result"] != "applied":
                    print(f"  #{rec['book']}: {rec['result']} {rec.get('detail', '')}")
        return 1 if failed else 0

    if mode == "delete":
        plan_items = []
        for bid in delete_ids:
            found = False
            if bid in book_entries:
                plan_items.append(
                    {"book": bid, "category": "book", "code": "b", "present": True}
                )
                found = True
            if bid in fmt_entries:
                plan_items.append(
                    {"book": bid, "category": "format", "code": "f", "present": True}
                )
                found = True
            if not found:
                plan_items.append(
                    {"book": bid, "category": "none", "code": None, "present": False}
                )

        if not apply:
            if as_json:
                print(
                    json.dumps(
                        {"plan": {"mode": "delete", "items": plan_items}},
                        indent=2,
                        ensure_ascii=False,
                    )
                )
            else:
                print(f"Trash delete plan ({len(plan_items)} item(s)):")
                for item in plan_items:
                    if item["present"]:
                        print(
                            f"  [{item['category']}] book {item['book']} (would delete)"
                        )
                    else:
                        print(f"  book {item['book']} (not found in trash)")
                print(
                    "Dry run: re-run with --apply (Calibre closed) to delete these "
                    "trash entries."
                )
            return 0

        if before_apply and (rc := before_apply()):
            return rc
        from cquarry.write import WritableCalibreDB

        results = []
        removed = 0
        failed = 0
        with WritableCalibreDB(db_path) as wdb:
            for item in plan_items:
                rec = dict(item)
                if item["code"] and wdb.delete_trash_entry(item["book"], item["code"]):
                    rec["result"] = "deleted"
                    removed += 1
                else:
                    rec["result"] = "not-found"
                    failed += 1
                results.append(rec)

        if as_json:
            print(
                json.dumps(
                    {
                        "plan": {"mode": "delete", "items": plan_items},
                        "results": results,
                        "removed": removed,
                        "failed": failed,
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
        else:
            print(f"Deleted {removed} trash entry(ies), {failed} not found.")
        return 1 if failed else 0

    if mode == "empty":
        planned = entries
    elif mode == "expire":
        planned = [e for e in entries if days <= 0 or e["age_days"] >= days]
    else:
        planned = []

    executing = apply and mode != "list"
    if not executing:
        if as_json:
            print(
                json.dumps(
                    {
                        "plan": {
                            "mode": mode,
                            "entries": len(entries),
                            "would_remove": len(planned),
                        },
                        "items": entries,
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
            return 0
        if not entries:
            print(f"No trash under {library_dir} (nothing merged away yet).")
            return 0
        planned_ids = {id(e) for e in planned}
        print(
            f"Trash: {len(entries)} entries under {library_dir}"
            + ("." if not planned else f"; {len(planned)} would be deleted:")
        )
        for e in entries:
            marker = " (would delete)" if id(e) in planned_ids else ""
            print(
                f"  [{e['category']}] book {e['book_id']}: "
                f"{len(e['files'])} file(s), {e['age_days']:.1f} days old"
                f"{marker}"
            )
        if not apply and mode != "list":
            print(
                f"Dry run: re-run with --apply to delete these {len(planned)} entries."
            )
        elif mode == "list":
            print(
                "Re-run with --empty, --expire DAYS, --restore ID, or --delete ID "
                "(and --apply) to act; the dry run is the listing."
            )
        return 0

    if before_apply and (rc := before_apply()):
        return rc
    from cquarry.write import WritableCalibreDB

    with WritableCalibreDB(db_path) as wdb:
        if mode == "empty":
            removed = wdb.empty_trash()
        else:
            removed = wdb.expire_trash(days * 86400)
    if as_json:
        print(
            json.dumps(
                {
                    "plan": {
                        "mode": mode,
                        "entries": len(entries),
                        "would_remove": len(planned),
                    },
                    "results": {"removed": removed},
                },
                indent=1,
            )
        )
    else:
        print(f"Removed {removed} trash entry(ies).")
    return 0


def _data_file_conflict(plan: dict, detail: str, *, as_json: bool) -> int:
    if as_json:
        print(
            json.dumps(
                {"plan": plan, "result": "failed", "detail": detail},
                indent=2,
                ensure_ascii=False,
            )
        )
    print(f"ERROR: {detail}", file=sys.stderr)
    return 1


def run_data_files(db, args, *, apply: bool, before_apply=None) -> int:
    """`run data-files`: list or manage extra files under a book's ``data/`` folder.

    Read-only listing by default; ``--add SRC`` (with optional ``--relpath`` /
    ``--replace``), ``--rename OLD NEW`` (with optional ``--replace``), and
    ``--remove RELPATH`` mutate ``data/`` at ``--apply`` (pure filesystem, no
    ``metadata.db`` writes, closed-Calibre guard enforced in dispatch).
    """
    book_id = getattr(args, "book_id", None)
    if book_id is None:
        print("ERROR: run data-files needs --book BOOK_ID.", file=sys.stderr)
        return 2
    if db.get_book(book_id) is None:
        print(f"ERROR: unknown book id {book_id}.", file=sys.stderr)
        return 2

    add_src = getattr(args, "add_file", None)
    relpath = getattr(args, "relpath", None)
    rename_pair = getattr(args, "rename_file", None)
    remove_list = getattr(args, "remove_file", None)
    replace = bool(getattr(args, "replace", False))
    get_file = getattr(args, "get_file", None)
    output = getattr(args, "output", None)
    auto_rename = bool(getattr(args, "auto_rename", False))
    as_json = getattr(args, "format", None) == "json"

    ops = sum(x is not None for x in (add_src, rename_pair, remove_list, get_file))
    if ops > 1:
        print(
            "ERROR: run data-files takes at most one of --add, --rename, --remove, --get.",
            file=sys.stderr,
        )
        return 2
    if relpath is not None and not add_src:
        print("ERROR: --relpath is only valid together with --add.", file=sys.stderr)
        return 2
    if replace and not (add_src or rename_pair or get_file is not None):
        print(
            "ERROR: --replace requires --add, --rename, or --get.",
            file=sys.stderr,
        )
        return 2
    if auto_rename and (not add_src or replace):
        print(
            "ERROR: --auto-rename requires --add and excludes --replace.",
            file=sys.stderr,
        )
        return 2
    if (output is None) != (get_file is None):
        print(
            "ERROR: data-files --get and --output must be supplied together.",
            file=sys.stderr,
        )
        return 2
    if get_file is not None:
        from cquarry_cli.output import open_binary_export

        try:
            if not output:
                raise ValueError("--output requires a file path")
            with open_binary_export(output, db.db_path, replace=replace) as (
                stream,
                copied,
            ):
                db.copy_data_file_to(book_id, get_file, stream)
        except (FileExistsError, FileNotFoundError, ValueError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        except OSError as exc:
            print(f"ERROR: could not export data file: {exc}", file=sys.stderr)
            return 1
        if as_json:
            print(json.dumps({"book": book_id, "relpath": get_file, "output": copied}))
        elif not getattr(args, "quiet", False):
            print(f"Copied data/{get_file} to {copied}.")
        return 0

    existing = db.list_data_files(book_id)
    existing_map = {entry["relpath"]: entry for entry in existing}

    if ops == 0:
        if as_json:
            print(
                json.dumps(
                    {"book": book_id, "data_files": existing},
                    indent=2,
                    ensure_ascii=False,
                )
            )
        elif not existing:
            print(f"No extra data/ files for book #{book_id}.")
        else:
            print(f"Data files for book #{book_id} ({len(existing)}):")
            for entry in existing:
                print(f"  {entry['relpath']} ({entry['size']:,} bytes)")
        return 0

    if add_src:
        src_path = Path(add_src).expanduser()
        if not src_path.is_file():
            print(f"ERROR: source file does not exist: {src_path}", file=sys.stderr)
            return 2
        target_rel = (relpath or src_path.name).replace("\\", "/")
        conflict = target_rel in existing_map
        plan = {
            "book": book_id,
            "action": "add",
            "source": str(src_path),
            "relpath": target_rel,
            "replace": replace,
            "exists": conflict,
        }
        if auto_rename:
            plan["auto_rename"] = True
        if not apply:
            if as_json:
                print(json.dumps({"plan": plan}, indent=2, ensure_ascii=False))
            else:
                note = (
                    " (exists; would overwrite)"
                    if conflict and replace
                    else (
                        " (exists; would use a merge conflict path)"
                        if conflict and auto_rename
                        else (
                            " (exists; would skip without --replace)"
                            if conflict
                            else ""
                        )
                    )
                )
                print(
                    f"data-files plan: book #{book_id} add {src_path} -> data/{target_rel}{note}"
                )
                print(
                    "Dry run: nothing executed. Re-run with --apply (Calibre closed)."
                )
            return 0

        if before_apply and (rc := before_apply()):
            return rc
        from cquarry.write import WritableCalibreDB

        try:
            with WritableCalibreDB(db.db_path) as wdb:
                written = wdb.add_data_file(
                    book_id,
                    target_rel,
                    src_path,
                    replace=replace,
                    auto_rename=auto_rename,
                )
        except ValueError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 2
        except OSError as e:
            print(f"ERROR: failed to add data file: {e}", file=sys.stderr)
            return 1
        if written is None:
            return _data_file_conflict(
                plan,
                f"data/{target_rel} already exists on book #{book_id} "
                "(pass --replace to overwrite).",
                as_json=as_json,
            )
        if as_json:
            print(
                json.dumps(
                    {"plan": plan, "result": "applied", "relpath": written},
                    indent=2,
                    ensure_ascii=False,
                )
            )
        else:
            print(f"Added data/{written} to book #{book_id}.")
        return 0

    if rename_pair:
        old_rel, new_rel = rename_pair
        plan = {
            "book": book_id,
            "action": "rename",
            "old_relpath": old_rel,
            "new_relpath": new_rel,
            "replace": replace,
            "source_exists": old_rel in existing_map,
            "dest_exists": new_rel in existing_map,
        }
        if not apply:
            if as_json:
                print(json.dumps({"plan": plan}, indent=2, ensure_ascii=False))
            else:
                print(
                    f"data-files plan: book #{book_id} rename data/{old_rel} -> data/{new_rel}"
                )
                print(
                    "Dry run: nothing executed. Re-run with --apply (Calibre closed)."
                )
            return 0

        if before_apply and (rc := before_apply()):
            return rc
        from cquarry.write import WritableCalibreDB

        try:
            with WritableCalibreDB(db.db_path) as wdb:
                ok = wdb.rename_data_file(book_id, old_rel, new_rel, replace=replace)
        except ValueError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 2
        except OSError as e:
            print(f"ERROR: failed to rename data file: {e}", file=sys.stderr)
            return 1
        if not ok:
            return _data_file_conflict(
                plan,
                f"could not rename data/{old_rel} -> data/{new_rel} "
                "(missing source or destination exists without --replace).",
                as_json=as_json,
            )
        if as_json:
            print(
                json.dumps(
                    {"plan": plan, "result": "applied"},
                    indent=2,
                    ensure_ascii=False,
                )
            )
        else:
            print(f"Renamed data/{old_rel} -> data/{new_rel} on book #{book_id}.")
        return 0

    # --remove
    targets = list(dict.fromkeys(remove_list))
    plan = {
        "book": book_id,
        "action": "remove",
        "relpaths": [{"relpath": r, "exists": r in existing_map} for r in targets],
    }
    if not apply:
        if as_json:
            print(json.dumps({"plan": plan}, indent=2, ensure_ascii=False))
        else:
            print(f"data-files plan: book #{book_id} remove {len(targets)} file(s):")
            for item in plan["relpaths"]:
                note = "" if item["exists"] else " (not found)"
                print(f"  data/{item['relpath']}{note}")
            print("Dry run: nothing executed. Re-run with --apply (Calibre closed).")
        return 0

    if before_apply and (rc := before_apply()):
        return rc
    from cquarry.write import WritableCalibreDB

    try:
        with WritableCalibreDB(db.db_path) as wdb:
            outcomes = wdb.remove_data_files(book_id, targets)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    results = []
    removed = 0
    failed = 0
    for rel, exc in outcomes.items():
        if exc is None:
            results.append({"relpath": rel, "result": "removed"})
            removed += 1
        else:
            results.append({"relpath": rel, "result": "failed", "detail": str(exc)})
            failed += 1
    if as_json:
        print(
            json.dumps(
                {
                    "plan": plan,
                    "results": results,
                    "removed": removed,
                    "failed": failed,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        print(f"Removed {removed} data file(s), failed {failed}.")
        for rec in results:
            if rec["result"] != "removed":
                print(f"  data/{rec['relpath']}: {rec.get('detail', '')}")
    return 1 if failed else 0


def run_maintain(args) -> int:
    """``cquarry run maintain`` (issue #186): vacuum/analyze/integrity-check
    the library database and its FTS sidecar through cquarry's
    ``WritableCalibreDB.maintain()``.

    The dry run computes the read-only report (integrity rows, page and
    free-list counts, sizes, the actions an --apply would run) over plain
    read-only connections; it always writes nothing and exits 0 -- a
    finding is the report's content, not a failed verb. ``--apply`` takes
    the full rails (closed Calibre, out-of-tree ``--backup-dir``: VACUUM
    rewrites the database file) and then runs the engine pass -- deliberately
    NOT inside ``batch()``: VACUUM cannot run in a transaction and the
    engine refuses ``batch()`` for ``maintain()`` itself, so the engine
    call IS this verb's transaction boundary. That is the one recorded
    deviation from the one-batch-per-pass rail (issue #186 patchnotes).
    """
    import sqlite3 as _sqlite3

    from cquarry_cli import guards
    from cquarry_cli.cli import find_db

    db_path = find_db(getattr(args, "db", None))
    want_vacuum = not getattr(args, "no_vacuum", False)
    want_analyze = not getattr(args, "no_analyze", False)
    want_integrity = bool(getattr(args, "integrity_check", False))
    want_fts = not getattr(args, "no_fts", False)
    as_json = getattr(args, "format", None) == "json"
    quiet = bool(getattr(args, "quiet", False))

    def _readonly_report(path: str) -> dict:
        con = _readonly_connect(path)
        try:
            report: dict = {
                "integrity": [row[0] for row in con.execute("PRAGMA integrity_check")],
                "page_count": con.execute("PRAGMA page_count").fetchone()[0],
                "freelist_pages": con.execute("PRAGMA freelist_count").fetchone()[0],
                "page_size": con.execute("PRAGMA page_size").fetchone()[0],
            }
        finally:
            con.close()
        report["reclaimable_bytes"] = report["freelist_pages"] * report["page_size"]
        return report

    main_report = _readonly_report(db_path)
    fts_path = Path(db_path).parent / "full-text-search.db"
    # The --no-fts promise covers the report too (#270): a catalogue-only
    # pass never opens the sidecar, so an unreadable sidecar cannot block
    # it and the exclusion is what the report says.
    fts_report = (
        _readonly_report(str(fts_path)) if want_fts and fts_path.is_file() else None
    )

    if not getattr(args, "apply", False):
        plan = {
            "vacuum": want_vacuum,
            "analyze": want_analyze,
            "integrity_check": want_integrity,
            "include_fts": want_fts,
        }
        if as_json:
            print(
                json.dumps(
                    {"db": main_report, "fts": fts_report, "plan": plan},
                    indent=2,
                    ensure_ascii=False,
                )
            )
        elif not quiet:
            print("run maintain plan (read-only report, nothing executed):")
            print(
                f"  database: integrity {'ok' if main_report['integrity'] == ['ok'] else main_report['integrity']}; "
                f"{main_report['page_count']} pages, "
                f"{main_report['freelist_pages']} free "
                f"(~{main_report['reclaimable_bytes'] / 1048576:.1f} MB reclaimable)"
            )
            if not want_fts:
                print("  fts sidecar: excluded (--no-fts)")
            elif fts_report is not None:
                print(
                    f"  fts sidecar: integrity {'ok' if fts_report['integrity'] == ['ok'] else fts_report['integrity']}; "
                    f"{fts_report['page_count']} pages, "
                    f"{fts_report['freelist_pages']} free "
                    f"(~{fts_report['reclaimable_bytes'] / 1048576:.1f} MB reclaimable)"
                )
            else:
                print("  fts sidecar: not present (left alone)")
            actions = []
            if want_vacuum:
                actions.append(
                    "vacuum (compacting rewrite, both files)"
                    if want_fts
                    else "vacuum (compacting rewrite, metadata.db)"
                )
            if want_analyze:
                actions.append("analyze (planner statistics refresh)")
            if want_integrity:
                actions.append("integrity check")
            print("  would run: " + ("; ".join(actions) or "nothing"))
            print(
                "Dry run: nothing executed. --apply with --backup-dir "
                "(outside the library, Calibre closed) runs it."
            )
        return 0

    rc, _backup_path = guards.preflight_write_rails(
        db_path,
        backup_dir=getattr(args, "backup_dir", None),
        require_backup=True,
        context_label="--apply",
        missing_backup_message=(
            "ERROR: run maintain --apply requires --backup-dir (outside "
            "the library): VACUUM rewrites the database file."
        ),
    )
    if rc:
        return rc

    if want_fts and (want_vacuum or want_analyze) and fts_path.is_file():
        # This pass can rewrite the sidecar: the VACUUM reaches it, and
        # the default-on ANALYZE writes sqlite_stat1 into it through the
        # engine's writable ATTACH (#270, review finding). It snapshots
        # into the same backup directory as metadata.db; the FTS
        # queue-edit path rides the same helper.
        from cquarry_cli.backups import make_backup

        try:
            make_backup(str(fts_path), args.backup_dir, sidecar=True)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

    from cquarry.write import WritableCalibreDB

    try:
        with WritableCalibreDB(db_path) as wdb:
            outcome = wdb.maintain(
                vacuum=want_vacuum,
                analyze=want_analyze,
                integrity_check=want_integrity,
                include_fts=want_fts,
            )
    except _sqlite3.OperationalError as e:
        print(guards.format_lock_error(e), file=sys.stderr)
        return 1
    except RuntimeError as e:
        # The engine's transaction-boundary refusal; unreachable through
        # this door (no batch here), kept typed rather than a traceback.
        print(f"ERROR: {e}", file=sys.stderr)
        return 1

    if as_json:
        print(
            json.dumps(
                {"results": outcome, "db": main_report, "fts": fts_report},
                indent=2,
                ensure_ascii=False,
            )
        )
    elif not quiet:
        ran = []
        if outcome.get("vacuumed"):
            ran.append("vacuumed")
        if outcome.get("analyzed"):
            ran.append("analyzed")
        print("Ran: " + ("; ".join(ran) or "nothing") + ".")
        if outcome.get("integrity_check") is not None:
            ok = outcome["integrity_check"] == ["ok"]
            print(f"  database integrity: {'ok' if ok else outcome['integrity_check']}")
        if outcome.get("fts_integrity_check") is not None:
            ok = outcome["fts_integrity_check"] == ["ok"]
            print(
                f"  fts sidecar integrity: {'ok' if ok else outcome['fts_integrity_check']}"
            )
    return 0


def run_refresh_sizes(args) -> int:
    """``cquarry run refresh-sizes`` (issue #186 slice E): re-sync every
    format's stored ``uncompressed_size`` to the file's on-disk truth
    through the engine's ``refresh_format_sizes()`` (the stored-size
    repair the polish/flush notes name verbatim; ``set_format``-class
    FTS/pages follow-ups queue per changed row).

    The dry run is read-only: it counts and lists the rows whose stored
    size disagrees with the disk. ``--apply`` takes the full rails
    (closed Calibre, out-of-tree ``--backup-dir``) and commits as ONE
    pass through the writer."""
    import sqlite3 as _sqlite3

    from cquarry_cli import guards
    from cquarry_cli.cli import find_db

    db_path = find_db(getattr(args, "db", None))
    lib_root = Path(db_path).parent

    mismatches = []
    con = _readonly_connect(db_path)
    try:
        rows = con.execute(
            "SELECT b.path, d.format, d.name, d.uncompressed_size FROM data d "
            "JOIN books b ON b.id = d.book"
        ).fetchall()
    finally:
        con.close()
    for rel, fmt, name, stored in rows:
        fpath = lib_root / rel / f"{name}.{fmt.lower()}"
        try:
            actual = fpath.stat().st_size
        except OSError:
            continue  # a missing file is the catalogue-integrity lane's row
        if actual != stored:
            mismatches.append((rel, fmt, name, stored, actual))

    if not getattr(args, "apply", False):
        plan = {"mismatched": len(mismatches), "rows": len(rows)}
        if getattr(args, "format", None) == "json":
            print(
                json.dumps(
                    {
                        "plan": plan,
                        "mismatches": [
                            {
                                "path": rel,
                                "format": fmt,
                                "stored": stored,
                                "actual": actual,
                            }
                            for rel, fmt, name, stored, actual in mismatches
                        ],
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
        elif not getattr(args, "quiet", False):
            print(
                f"run refresh-sizes plan: {len(mismatches)} of {len(rows)} "
                "format row(s) disagree with the disk."
            )
            for rel, fmt, name, stored, actual in mismatches[:20]:
                print(f"  {rel}/{name}.{fmt.lower()}: stored {stored}, disk {actual}")
            if len(mismatches) > 20:
                print(f"  ... and {len(mismatches) - 20} more")
            print(
                "Dry run: nothing executed. --apply with --backup-dir "
                "(outside the library, Calibre closed) runs it."
            )
        return 0

    rc, _backup = guards.preflight_write_rails(
        db_path,
        backup_dir=getattr(args, "backup_dir", None),
        require_backup=True,
        context_label="--apply",
    )
    if rc:
        return rc

    from cquarry.write import WritableCalibreDB

    try:
        with WritableCalibreDB(db_path) as wdb:
            refreshed = wdb.refresh_format_sizes()
    except _sqlite3.OperationalError as e:
        print(guards.format_lock_error(e), file=sys.stderr)
        return 1
    # #307: JSON mode owns stdout alone (the sibling verbs' as_json
    # shape); the human summary rides text mode only.
    if getattr(args, "format", None) == "json":
        print(json.dumps({"refreshed": refreshed}, indent=2))
    elif not getattr(args, "quiet", False):
        print(f"Refreshed {refreshed} format size(s).")
    return 0


def run_annotations_verbs(args) -> int:
    """``cquarry run annotations`` (issue #188, calibredb annotations
    parity): import (a calibre_annotation_collection v1 payload or a raw
    annotation list), remove by annotation row id, and the FTS reindex,
    through the engine's ``WritableCalibreDB`` tier.

    Dry run by default: a read-only plan over a ``mode=ro`` connection
    (the payload validated with the engine's own import validator, the
    book resolved, the row set listed), nothing written, exit 0.
    ``--apply`` takes the full rails (closed Calibre, out-of-tree
    ``--backup-dir``) and runs ONE engine call per verb. Usage doors
    (a malformed payload, an unknown book or row id, a half-specified
    import) exit 2 before anything opens; engine refusals at apply are
    exit 1 with the cause."""
    from cquarry_cli.cli import find_db

    db_path = find_db(getattr(args, "db", None))
    as_json = getattr(args, "format", None) == "json"
    quiet = bool(getattr(args, "quiet", False))

    import_selected = (
        getattr(args, "import_book", None) is not None
        or getattr(args, "import_format", None) is not None
        or getattr(args, "import_file", None) is not None
    )
    remove_selected = getattr(args, "remove_ids", None) is not None
    reindex_selected = bool(getattr(args, "reindex", False))
    actions = [s for s in (import_selected, remove_selected, reindex_selected) if s]
    if len(actions) != 1:
        print(
            "ERROR: run annotations takes exactly one action: "
            "--import-book/--import-format/--import-file (together), "
            "--remove-ids ID[,ID...], or --reindex.",
            file=sys.stderr,
        )
        return 2
    if import_selected and (
        getattr(args, "import_book", None) is None
        or not getattr(args, "import_format", None)
        or not getattr(args, "import_file", None)
    ):
        print(
            "ERROR: --import-book, --import-format, and --import-file travel together.",
            file=sys.stderr,
        )
        return 2

    # The read-only pre-checks and the dry-run plan read through one
    # mode=ro connection; nothing here writes.
    con = _readonly_connect(db_path)
    try:
        if import_selected:
            return _annotations_import(con, db_path, args, as_json=as_json, quiet=quiet)
        if remove_selected:
            return _annotations_remove(con, db_path, args, as_json=as_json, quiet=quiet)
        return _annotations_reindex(con, db_path, args, as_json=as_json, quiet=quiet)
    finally:
        con.close()


def _read_import_payload(raw_file: str) -> object:
    """The --import-file payload: '-' reads stdin, otherwise the file."""
    import sys as _sys

    if raw_file == "-":
        return json.loads(_sys.stdin.read())
    with open(raw_file, encoding="utf-8") as fh:
        return json.load(fh)


def _validate_annotation_entry(entry: object, position: int) -> str | None:
    """The raw-list pre-check (#271): the structural shape, plus a
    timestamp the engine can actually parse — ``datetime.fromisoformat``
    is the engine's own rule (``_annotation_datetime``), applied here so
    a dry run cannot plan an import the apply would refuse after the
    backup. The deep validation stays the engine's own, at apply, where
    it raises before writing. None means the entry has the shape of a
    live bookmark/highlight."""
    if not isinstance(entry, dict):
        return f"entry {position}: expected an object, got {type(entry).__name__}"
    kind = entry.get("type")
    if kind not in ("bookmark", "highlight"):
        return f"entry {position}: type must be 'bookmark' or 'highlight'"
    identity = "title" if kind == "bookmark" else "uuid"
    if not isinstance(entry.get(identity), str) or not entry[identity]:
        return f"entry {position}: missing the {kind} identity field ({identity})"
    if not isinstance(entry.get("timestamp"), str):
        return f"entry {position}: timestamp must be a string"
    try:
        datetime.fromisoformat(entry["timestamp"])
    except ValueError:
        return (
            f"entry {position}: timestamp {entry['timestamp']!r} is not an "
            "ISO instant the engine can parse"
        )
    return None


def _annotations_import(con, db_path, args, *, as_json: bool, quiet: bool) -> int:
    import sqlite3 as _sqlite3

    from cquarry.annotations import validate_annotation_collection
    from cquarry_cli import guards

    if getattr(args, "annot_book_ids", None):
        # The scope flag is the reindex door's; silence here would lie
        # (#267): the payload names its own book, so --ids can only
        # mislead. Refused before the payload is read.
        print("ERROR: --ids is a modifier of --reindex.", file=sys.stderr)
        return 2

    book_id = args.import_book
    fmt = str(args.import_format).strip().upper()
    try:
        payload = _read_import_payload(args.import_file)
    except (OSError, ValueError) as e:
        print(f"ERROR: could not read the import payload: {e}", file=sys.stderr)
        return 2

    skipped = 0
    if isinstance(payload, dict):
        try:
            annotations, skipped = validate_annotation_collection(payload, fmt)
        except ValueError as e:
            print(f"ERROR: invalid annotation collection: {e}", file=sys.stderr)
            return 2
    elif isinstance(payload, list):
        problems = [
            problem
            for position, entry in enumerate(payload, 1)
            if (problem := _validate_annotation_entry(entry, position)) is not None
        ]
        if problems:
            for line in problems[:10]:
                print(f"ERROR: {line}", file=sys.stderr)
            if len(problems) > 10:
                print(f"ERROR: ... and {len(problems) - 10} more", file=sys.stderr)
            return 2
        annotations = payload
    else:
        print(
            "ERROR: the import payload must be a collection object or an "
            f"annotation array, got {type(payload).__name__}.",
            file=sys.stderr,
        )
        return 2

    row = con.execute("SELECT title FROM books WHERE id = ?", (book_id,)).fetchone()
    if row is None:
        print(
            f"ERROR: unknown book id {book_id}: nothing to import into.",
            file=sys.stderr,
        )
        return 2

    kinds: dict[str, int] = {}
    for entry in annotations:
        kinds[entry.get("type", "?")] = kinds.get(entry.get("type", "?"), 0) + 1
    if not getattr(args, "apply", False):
        plan = {
            "book": book_id,
            "title": row[0],
            "format": fmt,
            "annotations": len(annotations),
            "skipped_format": skipped,
            "kinds": kinds,
        }
        if as_json:
            print(json.dumps({"plan": plan}, indent=2, ensure_ascii=False))
        elif not quiet:
            print(
                f"run annotations import plan: {len(annotations)} annotation(s) "
                f"into book {book_id} ({row[0]}) format {fmt}"
                + (f", {skipped} skipped (other format)" if skipped else "")
                + "."
            )
            print(
                "Dry run: nothing written. --apply with --backup-dir "
                "(outside the library, Calibre closed) imports."
            )
        return 0

    rc, _backup = guards.preflight_write_rails(
        db_path,
        backup_dir=getattr(args, "backup_dir", None),
        require_backup=True,
        context_label="--apply",
    )
    if rc:
        return rc

    from cquarry.write import WritableCalibreDB

    try:
        with WritableCalibreDB(db_path) as wdb:
            outcome = wdb.merge_annotations(book_id, fmt, payload)
    except _sqlite3.OperationalError as e:
        print(guards.format_lock_error(e), file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"ERROR: the engine refused the import: {e}", file=sys.stderr)
        return 1
    if as_json:
        print(
            json.dumps({"book": book_id, "format": fmt, "outcome": outcome}, indent=2)
        )
    elif not quiet:
        skipped_note = (
            f", {outcome.get('skipped', 0)} skipped" if outcome.get("skipped") else ""
        )
        print(
            f"Imported {outcome.get('imported', 0)} annotation(s) into book "
            f"{book_id} ({outcome.get('unchanged', 0)} unchanged{skipped_note})."
        )
    return 0


def _annotations_remove(con, db_path, args, *, as_json: bool, quiet: bool) -> int:
    import sqlite3 as _sqlite3

    from cquarry_cli import guards

    if getattr(args, "annot_book_ids", None):
        # The scope flag is the reindex door's; silence here would lie.
        print("ERROR: --ids is a modifier of --reindex.", file=sys.stderr)
        return 2
    try:
        ids = _parse_csv_ids(args.remove_ids, "--remove-ids")
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    try:
        placeholders = ",".join("?" * len(ids))
        rows = con.execute(
            "SELECT id, book, format, annot_type, timestamp FROM annotations "
            f"WHERE id IN ({placeholders})",
            ids,
        ).fetchall()
    except _sqlite3.OperationalError as e:
        # A schema predating Calibre 6 has no annotations table at all.
        if "no such table" in str(e).lower():
            print(
                "ERROR: this library has no annotations table (its schema "
                "predates Calibre 6): nothing to remove.",
                file=sys.stderr,
            )
            return 1
        raise
    found = {row[0] for row in rows}
    unknown = [i for i in ids if i not in found]
    if unknown:
        print(
            f"ERROR: unknown annotation row id(s) {unknown}: nothing removed.",
            file=sys.stderr,
        )
        return 2

    if not getattr(args, "apply", False):
        plan = [
            {
                "id": r[0],
                "book": r[1],
                "format": r[2],
                "kind": r[3],
                "timestamp": r[4],
            }
            for r in rows
        ]
        if as_json:
            print(json.dumps({"plan": plan, "count": len(plan)}, indent=2))
        elif not quiet:
            print(f"run annotations remove plan: {len(plan)} annotation(s):")
            for r in rows:
                print(f"  [{r[0]}] book {r[1]} {r[2]} {r[3]} {str(r[4])[:10]}")
            print(
                "Dry run: nothing written. --apply with --backup-dir "
                "(outside the library, Calibre closed) removes."
            )
        return 0

    rc, _backup = guards.preflight_write_rails(
        db_path,
        backup_dir=getattr(args, "backup_dir", None),
        require_backup=True,
        context_label="--apply",
    )
    if rc:
        return rc

    from cquarry.write import WritableCalibreDB

    try:
        with WritableCalibreDB(db_path) as wdb:
            removed = wdb.delete_annotations(ids)
    except _sqlite3.OperationalError as e:
        print(guards.format_lock_error(e), file=sys.stderr)
        return 1
    except ValueError as e:
        # The engine's typed tier refusals (a schema without the
        # annotations table, an unsupported row shape).
        print(f"ERROR: the engine refused the removal: {e}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps({"removed": removed}, indent=2))
    elif not quiet:
        print(f"Removed {removed} annotation(s).")
    return 0


def _engine_scopes_reindex() -> bool:
    """True when the installed engine scopes ``reindex_annotations``
    itself (cquarry 2.17.0, upstream #160): ``book_ids`` then limits the
    rebuild, not just the returned count. Older floors rebuild
    library-wide and ``book_ids`` only limits the count; the dry-run
    plan says which one apply will run (#267). An unparseable version
    describes the floor's semantics."""
    import cquarry

    try:
        major, minor = (int(p) for p in str(cquarry.__version__).split(".")[:2])
    except ValueError, AttributeError, IndexError:
        return False
    return (major, minor) >= (2, 17)


def _annotations_reindex(con, db_path, args, *, as_json: bool, quiet: bool) -> int:
    import sqlite3 as _sqlite3

    from cquarry_cli import guards

    raw_scope = getattr(args, "annot_book_ids", None)
    try:
        book_ids = _parse_csv_ids(raw_scope, "--ids") if raw_scope else None
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if book_ids:
        placeholders = ",".join("?" * len(book_ids))
        found = {
            r[0]
            for r in con.execute(
                f"SELECT id FROM books WHERE id IN ({placeholders})", book_ids
            ).fetchall()
        }
        unknown = [b for b in book_ids if b not in found]
        if unknown:
            print(f"ERROR: unknown book id(s) {unknown}.", file=sys.stderr)
            return 2

    try:
        if book_ids:
            # The reported count honors the scope (#267). What the
            # REBUILD itself covers depends on the engine: 2.17.0
            # (upstream #160) made book_ids scope the rebuild, older
            # floors rebuild library-wide and book_ids only limits the
            # count. The plan says which one apply will run.
            placeholders = ",".join("?" * len(book_ids))
            total = con.execute(
                f"SELECT COUNT(*) FROM annotations WHERE book IN ({placeholders})",
                book_ids,
            ).fetchone()[0]
        else:
            total = con.execute("SELECT COUNT(*) FROM annotations").fetchone()[0]
    except _sqlite3.OperationalError as e:
        if "no such table" in str(e).lower():
            total = 0
        else:
            raise
    rebuild_scoped = book_ids is not None and _engine_scopes_reindex()
    if not getattr(args, "apply", False):
        plan = {
            "annotations": total,
            "count_scope": book_ids,
            "rebuild_scope": "books" if rebuild_scoped else "library-wide",
        }
        if as_json:
            print(json.dumps({"plan": plan}, indent=2))
        elif not quiet:
            if rebuild_scoped:
                head = (
                    f"run annotations reindex plan: rebuild the annotation "
                    f"search indexes for books "
                    f"{', '.join(map(str, book_ids))}; {total} annotation(s) "
                    "in scope."
                )
            elif book_ids:
                head = (
                    f"run annotations reindex plan: rebuild both FTS tables "
                    f"library-wide (this engine's rebuild is always "
                    f"library-wide; --ids limits the reported count); "
                    f"{total} annotation(s) in count scope."
                )
            else:
                head = (
                    f"run annotations reindex plan: rebuild both FTS tables "
                    f"library-wide; {total} annotation(s) in the library."
                )
            print(head)
            print(
                "Dry run: nothing written. --apply with --backup-dir "
                "(outside the library, Calibre closed) reindexes."
            )
        return 0

    rc, _backup = guards.preflight_write_rails(
        db_path,
        backup_dir=getattr(args, "backup_dir", None),
        require_backup=True,
        context_label="--apply",
    )
    if rc:
        return rc

    from cquarry.write import WritableCalibreDB

    try:
        with WritableCalibreDB(db_path) as wdb:
            reindexed = wdb.reindex_annotations(book_ids)
    except _sqlite3.OperationalError as e:
        print(guards.format_lock_error(e), file=sys.stderr)
        return 1
    except ValueError as e:
        # The engine's typed refusals: a schema without the annotations
        # table, or FTS tables a never-indexed library has never built.
        print(f"ERROR: the engine refused the reindex: {e}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps({"reindexed": reindexed}, indent=2))
    elif not quiet:
        print(f"Reindexed {reindexed} annotation(s).")
    return 0


def run_notes_verbs(args) -> int:
    """``cquarry run notes`` (issue #188): set or remove one entity note
    through the notes seam shipped in 4.21.0 (``writeops.NotesWriteOp``
    over cquarry's ``NotesWriter``; the engine dispatches through
    Calibre's own interpreter behind a whole-tree ``.calnotes/``
    snapshot, because the ``notes_fts`` triggers tokenize with Calibre's
    compiled C tokenizer).

    Dry run by default: ``preview_notes_write`` renders the engine's
    per-op preview rows read-only. ``--apply`` takes the notes rails:
    the mandatory out-of-tree ``--backup-dir`` receives the snapshot,
    the closed-Calibre guard holds, and a verification mismatch exits 1
    with the retained snapshot's restore path. A directive naming a
    FORBIDDEN_COLUMNS label refuses at the door (exit 2) like every
    column write; an engine plan refusal (no sidecar, unknown field or
    item) is exit 1."""
    from cquarry_cli.writeops import (
        notes_write_op,
        preview_notes_write,
        run_notes_write,
    )

    set_note = getattr(args, "set_note", None)
    remove_note = getattr(args, "remove_note", None)
    if (set_note is None) == (remove_note is None):
        print(
            "ERROR: run notes takes exactly one of --set-note FIELD ITEM FILE "
            "or --remove-note FIELD ITEM.",
            file=sys.stderr,
        )
        return 2

    def _item(raw: str) -> int | None:
        try:
            return int(raw)
        except ValueError:
            return None

    if set_note is not None:
        field, item_raw, doc_file = set_note
        item_id = _item(item_raw)
        if item_id is None:
            print(
                f"ERROR: --set-note ITEM_ID must be an integer, got {item_raw!r}.",
                file=sys.stderr,
            )
            return 2
        try:
            if doc_file == "-":
                doc = sys.stdin.read()
            else:
                with open(doc_file, encoding="utf-8") as fh:
                    doc = fh.read()
        except OSError as e:
            print(f"ERROR: could not read the note document: {e}", file=sys.stderr)
            return 2
        except UnicodeDecodeError as e:
            print(
                f"ERROR: the note document is not valid UTF-8: {e}. "
                "Save it as UTF-8 and retry.",
                file=sys.stderr,
            )
            return 2
        if doc == "":
            # The engine's delete sentinel is exactly the empty string
            # (#269): an empty redirect or an empty generated file would
            # silently plan a delete-and-retire. Removal is the explicit
            # --remove-note action's job.
            print(
                "ERROR: --set-note refuses an empty document: the engine "
                "reads an empty doc as a deletion. To remove the note, "
                "use --remove-note FIELD ITEM.",
                file=sys.stderr,
            )
            return 2
        directives = [{"colname": field, "item": item_id, "doc": doc}]
    else:
        field, item_raw = remove_note
        item_id = _item(item_raw)
        if item_id is None:
            print(
                f"ERROR: --remove-note ITEM_ID must be an integer, got {item_raw!r}.",
                file=sys.stderr,
            )
            return 2
        # The engine's delete shape: an empty doc removes the note (and
        # its resources ride the GC pass).
        directives = [{"colname": field, "item": item_id, "doc": ""}]

    try:
        op = notes_write_op(set_notes=directives)
    except ValueError as e:
        # The door: a FORBIDDEN_COLUMNS label or a malformed directive is
        # a usage refusal, the argument-door shape.
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    db_path = getattr(args, "db", None)
    from cquarry_cli.cli import find_db

    db_path = find_db(db_path)
    as_json = getattr(args, "format", None) == "json"
    quiet = bool(getattr(args, "quiet", False))

    if getattr(args, "apply", False) and not getattr(args, "backup_dir", None):
        # The seam validates whatever directory it is GIVEN, so the
        # missing-directory door is the verb's: passing run_notes_write a
        # falsy backup_dir would snapshot into the literal path "None".
        print(
            "ERROR: run notes --apply requires --backup-dir (outside the "
            "library): the notes pass snapshots .calnotes there.",
            file=sys.stderr,
        )
        return 2

    if not getattr(args, "apply", False):
        try:
            rows = preview_notes_write(db_path, op)
        except ValueError as e:
            # The engine's plan refusals surface here too (no sidecar, a
            # non-canon colname, an unknown item): exit 1 with the cause,
            # the seam's own shape for plan-time refusals.
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
        if as_json:
            print(json.dumps({"plan": rows}, indent=2, ensure_ascii=False))
        elif not quiet:
            action = "set" if set_note is not None else "remove"
            print(f"run notes {action} plan ({len(rows)} op row(s)):")
            for row in rows:
                print(f"  {json.dumps(row, ensure_ascii=False, default=str)}")
            print(
                "Dry run: nothing written. --apply with --backup-dir "
                "(outside the library, Calibre closed) applies."
            )
        return 0

    if as_json:
        # JSON callers get the engine's planned op rows beside the rc; the
        # seam's human report (per-op statuses and the snapshot path)
        # stays a non-JSON render, so machine output stays parseable.
        try:
            rows = preview_notes_write(db_path, op)
        except ValueError:
            rows = []
        rc = run_notes_write(
            db_path, op, backup_dir=getattr(args, "backup_dir", None), quiet=True
        )
        # #307: --quiet silences chatter, never the JSON payload (the
        # dry-run branch above already emits under --quiet).
        if rc == 0:
            print(
                json.dumps(
                    {
                        "op": "set" if set_note is not None else "remove",
                        "ops": rows,
                        "applied": True,
                    },
                    indent=2,
                    ensure_ascii=False,
                    default=str,
                )
            )
        return rc

    return run_notes_write(db_path, op, backup_dir=getattr(args, "backup_dir", None))
