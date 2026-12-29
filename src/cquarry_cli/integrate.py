"""The integration verbs: `cquarry run convert/polish/cover/cover-source/
export/merge/flush/backfill/trash` (Phase 19 C, plus the 3.45 trash
lifecycle and cover-source's issue-#45 ladder).

Most verbs drive external programs (convert/polish: ebook-convert and
ebook-polish; export/flush: calibredb; backfill: fetch-ebook-metadata;
cover-source: pdftoppm/pdftotext plus, at --apply, the URLs the caller
supplied) and register the outcome through cquarry's write module; cover,
cover-source, merge, and trash work purely through cquarry's write APIs
and the filesystem. cover-source's ladder lives in coversource.py (the
news.py precedent: a verb with enough surface owns its module) and only
dispatches from here. No new Python dependencies, by design. The house
write discipline holds across all of them:

- dry-run by default: the plan (per-book actions) prints, nothing runs;
- `--apply` demands a closed Calibre (anchored pgrep guard) and, for
  every verb that mutates metadata.db, a `--backup-dir` OUTSIDE the
  library directory (a timestamped sqlite-API backup, a second run
  never destroys an earlier restore point);
- targets resolve read-only first (`--search EXPR` or `--ids`);
  unknown ids abort before anything opens writable;
- one report shape: per-book plan/results with applied/failed counts,
  `--format json` for the machine form.

C.8 (calibredb check_library parity) is deliberately absent: the A.3
tree audit shipped CQ-native, so there is nothing for a subprocess to
add.
"""

from __future__ import annotations

import shutil as shutil
import sqlite3
import subprocess as subprocess
import sys

from cquarry.write import WritableCalibreDB as WritableCalibreDB
from cquarry_cli import guards
from cquarry_cli.epub_archive import inspect_metadata_edit as inspect_metadata_edit
from cquarry_cli.epubdates import normalize_epub as normalize_epub
from cquarry_cli.targets import selector_problem


def dispatch_integrate(args) -> int:
    """The Phase 19 C verb dispatch: usage guards first (exit 2 before
    anything opens), then the shared dry-run/apply lifecycle with the
    house guards (Calibre closed, timestamped backup outside the
    library) for every verb that mutates state."""
    from cquarry.db import CalibreDB
    from cquarry_cli.cli import find_db
    from cquarry_cli.coversource import run_cover_source
    from cquarry_cli.db_files import run_data_files, run_trash
    from cquarry_cli.db_fts import run_fts_index
    from cquarry_cli.db_lifecycle import (
        run_backup_metadata,
        run_clone,
        run_create_library,
        run_restore_database,
    )
    from cquarry_cli.integrate_verbs.backfill import run_backfill
    from cquarry_cli.integrate_verbs.export import run_catalog, run_export
    from cquarry_cli.integrate_verbs.files import run_convert, run_cover, run_polish
    from cquarry_cli.integrate_verbs.flush import run_flush
    from cquarry_cli.integrate_verbs.merge import run_merge

    apply = bool(getattr(args, "apply", False))
    verbs_need_targets = {"convert", "polish", "cover", "export", "backfill"}
    # backfill mutates metadata.db at --apply too (matrix-C finding:
    # it was the one write verb escaping the backup requirement).
    # cover-source is deliberately absent from verbs_need_targets: its
    # default target IS the interesting set (every coverless book),
    # --search/--ids narrow it (the flush precedent).
    needs_backup = {
        "convert",
        "polish",
        "cover",
        "cover-source",
        "merge",
        "flush",
        "backfill",
        "backup-metadata",
    }

    problem = selector_problem(
        getattr(args, "search", None), getattr(args, "ids", None)
    )
    if problem:
        print(f"ERROR: run {args.phase}: {problem}.", file=sys.stderr)
        return 2
    # Usage guards BEFORE find_db (dispatch_run's rule): a missing --ids
    # is a usage error (exit 2) however resolvable the library is, and a
    # missing library must not turn it into an environment exit 1.
    if args.phase in verbs_need_targets and not (
        getattr(args, "search", None) or getattr(args, "ids", None)
    ):
        print(f"ERROR: run {args.phase} needs --search EXPR or --ids.", file=sys.stderr)
        return 2
    if args.phase == "merge" and not (args.keeper and args.duplicate):
        print("ERROR: run merge needs --keeper ID and --duplicate ID.", file=sys.stderr)
        return 2
    if args.phase == "clone" and not getattr(args, "target", None):
        print(
            "ERROR: run clone needs --target DIR (the empty folder that "
            "receives the fresh schema).",
            file=sys.stderr,
        )
        return 2
    if args.phase == "restore-database" and not getattr(args, "target", None):
        print(
            "ERROR: run restore-database needs --target DIR (this verb "
            "creates a database; the destination is never guessed).",
            file=sys.stderr,
        )
        return 2
    if args.phase == "data-files" and getattr(args, "book_id", None) is None:
        print("ERROR: run data-files needs --book BOOK_ID.", file=sys.stderr)
        return 2

    require_backup = (
        args.phase in needs_backup
        or (args.phase == "trash" and bool(getattr(args, "restore", None)))
        or (
            args.phase == "fts-index"
            and any(
                getattr(args, flag, False)
                for flag in ("enable", "disable", "queue_reindex", "queue_clear")
            )
        )
    )
    backup_dir = getattr(args, "backup_dir", None)
    if apply and require_backup and not backup_dir:
        print(
            f"ERROR: run {args.phase} --apply requires --backup-dir (outside the library).",
            file=sys.stderr,
        )
        return 2

    # Restore is driven entirely by the target's sidecars, even when
    # metadata.db is missing or unreadable.
    db_path = (
        None
        if args.phase in ("restore-database", "create-library")
        else find_db(getattr(args, "db", None))
    )

    def before_apply() -> int:
        """Run the write rails after the verb validates its plan."""
        rc, _ = guards.preflight_write_rails(
            db_path,
            backup_dir=backup_dir,
            require_backup=require_backup,
        )
        return rc

    try:
        if args.phase == "create-library":
            return run_create_library(args, apply=apply, before_apply=before_apply)
        if args.phase == "restore-database":
            return run_restore_database(
                None, args, apply=apply, before_apply=before_apply
            )
        if args.phase == "trash":
            return run_trash(db_path, args, apply=apply, before_apply=before_apply)

        with CalibreDB(db_path) as db:
            verb = {
                "convert": run_convert,
                "polish": run_polish,
                "cover": run_cover,
                "cover-source": run_cover_source,
                "export": run_export,
                "merge": run_merge,
                "flush": run_flush,
                "backfill": run_backfill,
                "backup-metadata": run_backup_metadata,
                "clone": run_clone,
                "fts-index": run_fts_index,
                "catalog-epub": run_catalog,
                "catalog-bibtex": run_catalog,
                "data-files": run_data_files,
            }[args.phase]
            return verb(db, args, apply=apply, before_apply=before_apply)
    except guards.RecoveryPendingError as e:
        print(f"ERROR: {guards.format_recovery_error(e)}", file=sys.stderr)
        return 1
    except sqlite3.OperationalError as e:
        print(guards.format_lock_error(e), file=sys.stderr)
        return 1


def __getattr__(name: str):
    """Names that moved to :mod:`cquarry_cli.integrate_verbs` still resolve
    here (#453), so imports and test patches keep working."""
    import importlib

    if not name.startswith("__"):
        for module in ("files", "export", "merge", "flush", "backfill", "report"):
            verbs = importlib.import_module(f"cquarry_cli.integrate_verbs.{module}")
            if name in vars(verbs):
                return vars(verbs)[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
