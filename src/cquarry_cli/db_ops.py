"""Database-maintenance run verbs: backup-metadata, restore-database,
clone, fts-index, and trash.

Extracted from ``integrate.py`` (#103) so ``integrate.py`` owns format
and cover operations while this module owns library-level database and
trash lifecycle commands.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

#: The restore plan's walk is bounded so a huge (or cyclic-through-symlink)
#: tree cannot hang the dry run; a real library's book dirs number in the
#: thousands, not tens of thousands.
_RESTORE_WALK_CAP = 20000


def plan_backup_metadata(db, args) -> list[dict]:
    """One sidecar-OPF regeneration per queued book; --all widens to every
    book (upstream marks the whole library dirty first, so a full pass is a
    deliberate flood, not a refresh)."""
    if getattr(args, "all", False):
        return [
            {"book": bid, "action": "backup_opf", "detail": "--all"}
            for bid in sorted(db.all_ids())
        ]
    return [{"book": bid, "action": "backup_opf"} for bid in db.get_dirtied_books()]


def run_backup_metadata(db, args, *, apply: bool, before_apply=None) -> int:
    """`run backup-metadata`: calibredb backup_metadata, the headless form of
    the daemon job cquarry's metadata_dirtied feed exists for. Pairs with
    run flush: flush embeds into the format files, this refreshes the
    sidecar OPFs. Dry run lists the queue; --apply demands the same rails
    as flush (Calibre closed, backup outside the library) because calibre
    owns the queue rows it consumes."""
    from cquarry_cli.integrate import _print_plan, _print_results

    try:
        plans = plan_backup_metadata(db, args)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if not plans and not getattr(args, "all", False):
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
    if not shutil.which("calibredb"):
        print("ERROR: calibredb is not on PATH.", file=sys.stderr)
        return 2
    if before_apply and (rc := before_apply()):
        return rc
    library = str(Path(db.db_path).resolve().parent)
    cmd = ["calibredb", "backup_metadata", "--library", library]
    if getattr(args, "all", False):
        cmd.append("--all")
    proc = subprocess.run(
        cmd, capture_output=True, text=True, errors="replace", timeout=3600
    )
    if proc.returncode != 0:
        print(f"ERROR: backup_metadata failed: {proc.stderr[:300]}", file=sys.stderr)
        return 1
    if getattr(args, "format", None) == "json":
        for plan in plans:
            plan["result"] = "applied"
        return _print_results(plans, args, len(plans), 0)
    print(
        f"Regenerated sidecar OPFs for {len(plans)} book(s)"
        + (" (--all)." if getattr(args, "all", False) else ".")
    )
    return 0


def count_opf_book_dirs(target: Path) -> tuple[int, int]:
    """(book dirs holding a metadata.opf, dirs walked) under target."""
    seen = 0
    found = 0
    for _dirpath, _dirnames, filenames in os.walk(target):
        seen += 1
        if seen > _RESTORE_WALK_CAP:
            break
        if "metadata.opf" in {name.lower() for name in filenames}:
            found += 1
    return found, seen


def plan_restore_database(db, args) -> dict:
    """The restore plan and its guards. This verb CREATES a database, so
    destination confusion is refused at the plan door: an explicit --target,
    an existing metadata.db only over --force, and at least one stored OPF
    to rebuild from (an empty rebuild would silently mint an empty
    library)."""
    raw = getattr(args, "target", None)
    if not raw:
        raise ValueError("run restore-database needs --target DIR")
    target = Path(raw).expanduser()
    if not target.is_dir():
        raise ValueError(f"--target is not a directory: {target}")
    db_present = (target / "metadata.db").exists()
    if db_present and not getattr(args, "force", False):
        raise ValueError(
            f"--target already holds a metadata.db ({target}); restore would "
            "replace it (upstream keeps the old one as "
            "metadata_pre_restore.db). Re-run with --force if that is the "
            "point."
        )
    found, _walked = count_opf_book_dirs(target)
    if not found:
        raise ValueError(
            f"no metadata.opf book folders under {target}: there is nothing "
            "to restore from"
        )
    return {"target": str(target), "opf_dirs": found, "db_present": db_present}


def run_restore_database(db, args, *, apply: bool, before_apply=None) -> int:
    """`run restore-database`: calibredb restore_database over --target, the
    rebuild-a-corrupt-database door. The rebuilt library loses saved
    searches, user categories, plugboards, per-book conversion settings,
    and custom recipes; restored rows are only as good as the stored OPFs,
    so the dry run says so before --apply does it. No --backup-dir: the
    verb's --force gate covers the existing-database case, and upstream
    keeps its own metadata_pre_restore.db copy."""
    try:
        plan = plan_restore_database(db, args)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    note = (
        f"restore plan: {plan['opf_dirs']} OPF-bearing book folder(s) under "
        f"{plan['target']}; existing metadata.db: "
        f"{'YES (replaced under --force)' if plan['db_present'] else 'none (fresh build)'}"
    )
    if not apply:
        print(note)
        print(
            "Dry run: nothing executed. --apply runs calibredb "
            "restore_database (Calibre closed). WARNING: the rebuild loses "
            "saved searches, user categories, plugboards, per-book "
            "conversion settings, and custom recipes."
        )
        return 0
    if not shutil.which("calibredb"):
        print("ERROR: calibredb is not on PATH.", file=sys.stderr)
        return 2
    if before_apply and (rc := before_apply()):
        return rc
    try:
        proc = subprocess.run(
            [
                "calibredb",
                "restore_database",
                "--library",
                plan["target"],
                "--really-do-it",
            ],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=3600,
        )
    except subprocess.TimeoutExpired:
        print(
            "ERROR: restore_database timed out after 3600s; a "
            "whole-library rebuild can be slow, but a hung calibredb is a "
            "failure, not a wait.",
            file=sys.stderr,
        )
        return 1
    if proc.returncode != 0:
        print(
            f"ERROR: restore_database failed: {proc.stderr[:300]}",
            file=sys.stderr,
        )
        return 1
    print(
        f"Restored a database under {plan['target']} from {plan['opf_dirs']} book folder(s)."
    )
    if proc.stdout.strip():
        print(proc.stdout.strip())
    return 0


def plan_clone(db, args) -> dict:
    """The clone plan and its guards. calibredb clone creates a FRESH-SCHEMA
    EMPTY library (same custom columns, virtual libraries, saved searches,
    and other settings; no books), so the target must not exist or must be
    empty, and must never collide with the source library."""
    raw = getattr(args, "target", None)
    if not raw:
        raise ValueError("run clone needs --target DIR")
    target = Path(raw).expanduser()
    library = Path(db.db_path).resolve().parent
    resolved = target.resolve()
    if resolved == library:
        raise ValueError(f"--target is the current library ({library})")
    if resolved.is_relative_to(library):
        raise ValueError(
            f"--target ({resolved}) sits inside the library ({library}): a "
            "clone nested in its source would be scanned as library content"
        )
    if target.exists() and not target.is_dir():
        raise ValueError(f"--target is not a directory: {target}")
    if target.exists() and any(target.iterdir()):
        raise ValueError(
            f"--target is not empty: {target}. calibredb clone refuses to "
            "clone over content (an empty folder or a new path only)"
        )
    return {"target": str(target), "source": str(library)}


def run_clone(db, args, *, apply: bool, before_apply=None) -> int:
    """`run clone`: calibredb clone, the schema-fresh half of a library copy
    (cquarry's backup_to() is the consistent-with-books half). The clone
    carries the column schema and settings but NO books; the dry run says
    so loudly, because the verb's name promises more than it does. No
    backup: the source database is never opened writable."""
    try:
        plan = plan_clone(db, args)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if not apply:
        print(
            f"clone plan: {plan['source']} -> {plan['target']} "
            "(fresh schema: custom columns, virtual libraries, saved "
            "searches, and settings; NO books)"
        )
        print(
            "Dry run: nothing executed. --apply runs calibredb clone "
            "(Calibre closed). For a full duplicate including books, copy "
            "the library folder with filesystem tools."
        )
        return 0
    if not shutil.which("calibredb"):
        print("ERROR: calibredb is not on PATH.", file=sys.stderr)
        return 2
    if before_apply and (rc := before_apply()):
        return rc
    proc = subprocess.run(
        [
            "calibredb",
            "clone",
            "--library",
            plan["source"],
            str(Path(plan["target"]).absolute()),
        ],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=1800,
    )
    if proc.returncode != 0:
        print(f"ERROR: calibredb clone failed: {proc.stderr[:300]}", file=sys.stderr)
        return 1
    print(f"Cloned the schema of {plan['source']} into {plan['target']} (no books).")
    return 0


def run_fts_index(db, args, *, apply: bool, before_apply=None) -> int:
    """`run fts-index`: calibredb fts_index, the extraction half of the FTS
    story (cquarry contractually never touches the FTS5 tables; Calibre's
    own tokenizer does). The default action re-indexes the sidecar's
    dirtied_formats queue (read through cquarry's get_dirtied_formats(),
    the same feed --fts-status reports); --status reports Calibre's own
    progress view; --enable turns indexing on."""
    status = bool(getattr(args, "fts_status", False))
    enable = bool(getattr(args, "enable", False))
    if status and enable:
        print(
            "ERROR: run fts-index takes --fts-status or --enable, not both "
            "(no flags means: reindex the dirtied queue).",
            file=sys.stderr,
        )
        return 2
    library = str(Path(db.db_path).resolve().parent)

    if status:
        if not shutil.which("calibredb"):
            print("ERROR: calibredb is not on PATH.", file=sys.stderr)
            return 2
        proc = subprocess.run(
            ["calibredb", "fts_index", "--library", library, "status"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=300,
        )
        if proc.returncode == 2:
            print("FTS indexing is disabled for this library.")
            return 0
        if proc.returncode != 0:
            print(
                f"ERROR: fts_index status failed: {proc.stderr[:300]}",
                file=sys.stderr,
            )
            return 1
        print(proc.stdout.strip() or "FTS indexing is enabled.")
        return 0

    if enable:
        note = "enable plan: turn FTS indexing on for this library (Calibre "
        "builds the sidecar and drains the queue on its next start)"
        if not apply:
            print(note)
            print("Dry run: nothing executed. --apply with --backup-dir runs it.")
            return 0
        if not getattr(args, "backup_dir", None):
            print(
                "ERROR: run fts-index --enable --apply requires --backup-dir "
                "(outside the library): enabling writes the fts_enabled "
                "preference row.",
                file=sys.stderr,
            )
            return 2
        if not shutil.which("calibredb"):
            print("ERROR: calibredb is not on PATH.", file=sys.stderr)
            return 2
        if before_apply and (rc := before_apply()):
            return rc
        proc = subprocess.run(
            ["calibredb", "fts_index", "--library", library, "enable"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=300,
        )
        if proc.returncode != 0:
            print(
                f"ERROR: fts_index enable failed: {proc.stderr[:300]}",
                file=sys.stderr,
            )
            return 1
        print("FTS indexing enabled.")
        return 0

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


def run_trash(db_path: str, args, *, apply: bool, before_apply=None) -> int:
    """`run trash`: the .caltrash lifecycle over cquarry's trash verbs.

    Dry run (the default) lists every entry or shows the planned restore /
    delete / expire / empty action. ``--empty``, ``--expire DAYS``, and
    ``--delete ID[,ID...]`` are pure filesystem (no backup needed, closed-
    Calibre guard still applies). ``--restore ID[,ID...]`` (whole book or
    ``--formats FMT[,FMT...]``) mutates ``metadata.db`` and therefore
    demands ``--backup-dir`` at ``--apply``."""
    from cquarry_cli.modes.trash import collect_trash_entries

    empty = bool(getattr(args, "empty", False))
    raw_days = getattr(args, "expire", None)
    raw_restore = getattr(args, "restore", None)
    raw_formats = getattr(args, "formats", None)
    raw_delete = getattr(args, "delete", None)

    active_modes = sum(
        bool(x)
        for x in (
            empty,
            raw_days is not None,
            raw_restore is not None,
            raw_delete is not None,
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
                "--restore, --delete.",
                file=sys.stderr,
            )
        return 2
    if raw_formats is not None and raw_restore is None:
        print(
            "ERROR: --formats is only valid together with --restore.",
            file=sys.stderr,
        )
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
    entries = collect_trash_entries(library_dir)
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
    as_json = getattr(args, "format", None) == "json"

    ops = sum(bool(x) for x in (add_src, rename_pair, remove_list))
    if ops > 1:
        print(
            "ERROR: run data-files takes at most one of --add, --rename, --remove.",
            file=sys.stderr,
        )
        return 2
    if relpath is not None and not add_src:
        print("ERROR: --relpath is only valid together with --add.", file=sys.stderr)
        return 2
    if replace and not (add_src or rename_pair):
        print(
            "ERROR: --replace is only valid together with --add or --rename.",
            file=sys.stderr,
        )
        return 2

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
        if not apply:
            if as_json:
                print(json.dumps({"plan": plan}, indent=2, ensure_ascii=False))
            else:
                note = (
                    " (exists; would overwrite)"
                    if conflict and replace
                    else (" (exists; would skip without --replace)" if conflict else "")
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
                    book_id, target_rel, src_path, replace=replace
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
