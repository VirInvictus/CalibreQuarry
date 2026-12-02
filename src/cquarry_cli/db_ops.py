"""Database-maintenance run verbs: backup-metadata, restore-database,
clone, fts-index, and trash.

Extracted from ``integrate.py`` (#103) so ``integrate.py`` owns format
and cover operations while this module owns library-level database and
trash lifecycle commands.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from cquarry_cli.backups import make_backup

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


def run_backup_metadata(db, args, *, apply: bool, take_backup=None) -> int:
    """`run backup-metadata`: calibredb backup_metadata, the headless form of
    the daemon job cquarry's metadata_dirtied feed exists for. Pairs with
    run flush: flush embeds into the format files, this refreshes the
    sidecar OPFs. Dry run lists the queue; --apply demands the same rails
    as flush (Calibre closed, backup outside the library) because calibre
    owns the queue rows it consumes."""
    from cquarry_cli.integrate import _print_plan

    try:
        plans = plan_backup_metadata(db, args)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if not plans and not getattr(args, "all", False):
        print("The OPF queue is empty: nothing to regenerate.")
        return 0
    if not apply:
        return _print_plan(plans, args, "backup-metadata plan")
    if not shutil.which("calibredb"):
        print("ERROR: calibredb is not on PATH.", file=sys.stderr)
        return 2
    if take_backup and (rc := take_backup()):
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


def run_restore_database(db, args, *, apply: bool, take_backup=None) -> int:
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


def run_clone(db, args, *, apply: bool, take_backup=None) -> int:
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
    proc = subprocess.run(
        ["calibredb", "clone", "--library", plan["source"], plan["target"]],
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


def run_fts_index(db, args, *, apply: bool, take_backup=None) -> int:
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
        try:
            make_backup(db.db_path, args.backup_dir)
        except ValueError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 2
        if not shutil.which("calibredb"):
            print("ERROR: calibredb is not on PATH.", file=sys.stderr)
            return 2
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
    proc = subprocess.run(
        ["calibredb", "fts_index", "--library", library, "reindex", *items],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=3600,
    )
    if proc.returncode != 0:
        print(
            f"ERROR: fts_index reindex failed: {proc.stderr.strip()[:300]}",
            file=sys.stderr,
        )
        return 1
    print(f"Queued {len(items)} (book:format) pair(s) for extraction.")
    return 0


def run_trash(db_path: str, args, *, apply: bool) -> int:
    """`run trash`: the .caltrash lifecycle over cquarry 1.20's verbs.

    Dry run (the default) lists every entry with its age and file
    count; `--empty --apply` deletes the whole trash, `--expire DAYS
    --apply` deletes entries older than DAYS (no flag: upstream's
    14-day rule). The apply half opens metadata.db writable to reach
    the upstream verbs, which is why the closed-Calibre guard applies
    in dispatch -- but no backup is required, because the verbs are
    pure filesystem and the database itself never changes."""
    from cquarry_cli.modes.trash import collect_trash_entries

    empty = bool(getattr(args, "empty", False))
    raw_days = getattr(args, "expire", None)
    if empty and raw_days is not None:
        print(
            "ERROR: run trash takes --empty or --expire DAYS, not both.",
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
        if days < 0:
            print("ERROR: --expire DAYS must not be negative.", file=sys.stderr)
            return 2

    mode = "empty" if empty else ("expire" if days is not None else "list")
    library_dir = os.path.dirname(os.path.abspath(db_path))
    entries = collect_trash_entries(library_dir)
    if mode == "empty":
        planned = entries
    elif mode == "expire":
        planned = [e for e in entries if days <= 0 or e["age_days"] >= days]
    else:
        planned = []

    executing = apply and mode != "list"
    if not executing:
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
                "Re-run with --empty or --expire DAYS (and --apply) to "
                "delete; the dry run is the listing."
            )
        return 0

    from cquarry.write import WritableCalibreDB

    with WritableCalibreDB(db_path) as wdb:
        if mode == "empty":
            removed = wdb.empty_trash()
        else:
            removed = wdb.expire_trash(days * 86400)
    if getattr(args, "format", None) == "json":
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
