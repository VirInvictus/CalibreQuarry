"""Library lifecycle run verbs (#327): backup-metadata, create-library,
restore-database, and clone."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path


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
    from cquarry_cli.integrate_verbs.report import _print_plan, _print_results

    quiet = bool(getattr(args, "quiet", False))
    plans = plan_backup_metadata(db, args)
    if not plans:
        if getattr(args, "format", None) == "json":
            return (
                _print_results(plans, args, 0, 0)
                if apply
                else _print_plan(plans, args, "backup-metadata plan")
            )
        if not quiet:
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
    if not quiet:
        print(
            f"Regenerated sidecar OPFs for {len(written)} book(s); "
            f"{len(outcome['skipped'])} skipped."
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

    from cquarry_cli.db_ops_common import emit_verb_json, verb_format

    as_json = verb_format(args) is not None

    if not getattr(args, "target", None):
        print("ERROR: run create-library needs --target DIR.", file=sys.stderr)
        return 2
    try:
        target = _empty_library_target(args.target)
    except (ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    quiet = bool(getattr(args, "quiet", False))
    if not apply:
        if as_json:
            emit_verb_json({"plan": {"verb": "create-library", "target": str(target)}})
        elif not quiet:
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
    if as_json:
        emit_verb_json({"verb": "create-library", "created": str(database)})
    elif not quiet:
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

    from cquarry_cli.db_ops_common import emit_verb_json, verb_format

    as_json = verb_format(args) is not None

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

    if as_json and not apply:
        emit_verb_json(
            {
                "plan": {
                    "verb": "restore-database",
                    "target": str(target),
                    "recoverable": plan["recoverable"],
                    "existing_metadata_db": db_present,
                    "errors": list(plan["errors"]),
                    "conflicts": list(plan.get("conflicts") or []),
                    "unrecognized_meta": plan.get("unrecognized_meta") or {},
                }
            }
        )
    elif not as_json:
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
        if not as_json and not bool(getattr(args, "quiet", False)):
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
    if as_json:
        emit_verb_json(
            {
                "verb": "restore-database",
                "restored": outcome["restored"],
                "failed": outcome["failed"],
                "errors": list(outcome["errors"]),
                "conflicts": list(outcome.get("conflicts") or []),
                "unrecognized_meta": outcome.get("unrecognized_meta") or {},
                "pre_restore_path": outcome["pre_restore_path"],
            }
        )
    elif not getattr(args, "quiet", False):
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

    from cquarry_cli.db_ops_common import emit_verb_json, verb_format

    as_json = verb_format(args) is not None
    try:
        plan = plan_clone(db, args)
    except (ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if not apply:
        quiet = bool(getattr(args, "quiet", False))
        if as_json:
            emit_verb_json({"plan": {"verb": "clone", **plan}})
        elif not quiet:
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
    if as_json:
        emit_verb_json(
            {"verb": "clone", "source": plan["source"], "target": plan["target"]}
        )
    else:
        print(
            f"Cloned the schema of {plan['source']} into {plan['target']} (no books)."
        )
    return 0
