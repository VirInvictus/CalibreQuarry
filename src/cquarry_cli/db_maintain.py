"""The maintain, refresh-sizes and recover run verbs (#327)."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

from cquarry_cli.db_ops_common import _readonly_connect, emit_verb_json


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
            emit_verb_json({"db": main_report, "fts": fts_report, "plan": plan})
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
        emit_verb_json({"results": outcome, "db": main_report, "fts": fts_report})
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

    from cquarry.db import CalibreDB

    from cquarry_cli import guards
    from cquarry_cli.cli import find_db

    db_path = find_db(getattr(args, "db", None))
    lib_root = os.path.dirname(os.path.abspath(db_path))

    # The engine's reader drops rows whose path leaves the library or runs
    # through a link, as its apply does (#432).
    with CalibreDB(db_path) as db:
        rows = [
            (fmt, row)
            for formats in db.get_formats_bulk().values()
            for fmt, row in formats.items()
        ]
    mismatches = []
    for fmt, row in rows:
        try:
            info = os.stat(row["path"])
        except OSError:
            continue  # a missing file is the catalogue-integrity lane's row
        if stat.S_ISREG(info.st_mode) and info.st_size != row["size_bytes"]:
            rel = os.path.relpath(os.path.dirname(row["path"]), lib_root)
            mismatches.append((rel, fmt, row["name"], row["size_bytes"], info.st_size))

    if not getattr(args, "apply", False):
        plan = {"mismatched": len(mismatches), "rows": len(rows)}
        if getattr(args, "format", None) == "json":
            emit_verb_json(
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
                }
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
        emit_verb_json({"refreshed": refreshed})
    elif not getattr(args, "quiet", False):
        print(f"Refreshed {refreshed} format size(s).")
    return 0


_RECOVERY_VERDICTS = {
    "converged_before": "unfinished: --apply puts the earlier file back",
    "converged_after": "committed: --apply finishes any file work left and clears the record",
    "recovered": "settled",
    "held": "needs a decision",
}


def _recovery_lines(rows) -> list[str]:
    lines = []
    for row in rows:
        verdict = _RECOVERY_VERDICTS.get(row["verdict"], row["verdict"])
        lines.append(f"{row['tx_id']}: {verdict}")
        for op in row["ops"]:
            what = op.get("target_rel") or op.get("new_rel_dir") or op.get("kind")
            lines.append(f"  book {op.get('book_id')}: {what}")
        lines += [f"  {reason}" for reason in row["reasons"]]
    return lines


def _verify_preservation(store_path, db_path, *, as_json, quiet, args) -> int:
    """``run recover --preservation-verify STORE`` (#519): one structured,
    read-only pass over a preservation ledger through cquarry 3.14.0's
    verify. The stat tier (the default) checks presence and size per
    active object; ``--fixity full`` hashes. Nothing is ever written."""
    from cquarry.db import CalibreDB

    from cquarry_cli import preserve

    for flag in ("apply", "acknowledge", "preservation_store"):
        if getattr(args, flag, None):
            print(
                f"ERROR: --preservation-verify is a read and cannot be "
                f"combined with --{flag.replace('_', '-')}.",
                file=sys.stderr,
            )
            return 2
    if preserve.refuse_store(store_path, db_path):
        return 2
    fixity = getattr(args, "fixity", None) or "stat"
    if fixity not in ("stat", "full"):
        print(
            f"ERROR: --fixity {fixity!r} is not one of stat, full.",
            file=sys.stderr,
        )
        return 2
    try:
        with CalibreDB(db_path) as db:
            report = preserve.verify_ledger(store_path, db, fixity_mode=fixity)
    except (OSError, ValueError) as e:
        print(f"ERROR: --preservation-verify: {e}", file=sys.stderr)
        return 2
    findings = report.findings
    lines = [
        f"  {finding.code}: {finding.event_id}: {finding.detail}"
        for finding in findings
    ]
    summary = [
        f"verify [{report.path}]: {report.receipt_count} receipt(s), "
        f"{len(findings)} finding(s), fixity {report.fixity_mode}"
        + (
            f", {report.fixity_objects_skipped} object(s) skipped by the "
            "active-representation rule"
            if report.fixity_objects_skipped
            else ""
        )
    ]
    if as_json:
        emit_verb_json(report.to_dict() | {"_summary": summary, "_lines": lines})
    elif quiet:
        pass  # the exit code says whether the ledger is clean
    else:
        print("\n".join(summary))
        if lines:
            print("\n".join(lines))
        if report.valid:
            print("The ledger is clean.")
        else:
            print("The ledger has findings.")
    return 0 if report.valid else 1


def run_recover(args) -> int:
    """``cquarry run recover``: settle writes a crash interrupted.

    cquarry keeps a small journal while it replaces or moves book files, and
    refuses to write to a book whose journal is still there. The dry run
    lists the journals; ``--apply`` settles the ones whose recorded state is
    clear. ``--acknowledge TX`` retires one that needs a decision, keeping the
    files as they are now."""
    import sqlite3 as _sqlite3

    from cquarry.db import CalibreDB
    from cquarry.recovery import RecoveryReport, interrupted_transactions

    from cquarry_cli import guards, preserve
    from cquarry_cli.cli import find_db

    db_path = find_db(getattr(args, "db", None))
    as_json = getattr(args, "format", None) == "json"
    quiet = getattr(args, "quiet", False)
    wanted = getattr(args, "acknowledge", None)
    store_path = getattr(args, "preservation_store", None)
    verify_path = getattr(args, "preservation_verify", None)
    if verify_path is not None:
        return _verify_preservation(
            verify_path, db_path, as_json=as_json, quiet=quiet, args=args
        )
    if preserve.refuse_store(store_path, db_path):
        return 2
    preservation_count = 0
    with CalibreDB(db_path) as db:
        rows = list(interrupted_transactions(db))
    directions = {row["tx_id"]: row["verdict"] for row in rows}
    if wanted is not None:
        match = next((row for row in rows if row["tx_id"] == wanted), None)
        if match is None or match["verdict"] != "held":
            why = "not found" if match is None else "not waiting for a decision"
            print(f"ERROR: --acknowledge {wanted!r}: {why}.", file=sys.stderr)
            return 2
        rows = [match]

    if not getattr(args, "apply", False):
        if as_json:
            emit_verb_json({"interrupted": rows})
        elif quiet:
            pass  # the exit code says whether anything was interrupted
        elif not rows:
            print("No interrupted writes.")
        else:
            print("\n".join(_recovery_lines(rows)))
            print("Dry run: nothing changed. Add --apply and --backup-dir.")
        return 1 if rows else 0

    rc, _backup = guards.preflight_write_rails(
        db_path,
        backup_dir=getattr(args, "backup_dir", None),
        require_backup=True,
        make_backup_now=bool(rows),
        context_label="run recover --apply",
    )
    if rc:
        return rc

    from cquarry.write import WritableCalibreDB

    reports: list[RecoveryReport] = []
    try:
        if rows:
            with WritableCalibreDB(db_path) as wdb:
                if wanted is not None:
                    wdb.acknowledge_held(wanted)
                else:
                    reports = list(wdb.recover_interrupted())
                    rows = [report.to_dict() for report in reports]
        with CalibreDB(db_path) as db:
            waiting = list(interrupted_transactions(db))
            if store_path and reports:
                preservation_count = preserve.restoration_receipts(
                    store_path,
                    db,
                    reports,
                    directions=directions,
                    library_root=str(Path(db_path).resolve().parent),
                    db_path=db_path,
                )
    except _sqlite3.OperationalError as e:
        print(guards.format_lock_error(e), file=sys.stderr)
        return 1
    except (_sqlite3.Error, OSError, ValueError, RuntimeError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    if as_json:
        emit_verb_json(
            {
                "results": rows,
                "acknowledged": wanted,
                "still_interrupted": [row["tx_id"] for row in waiting],
            }
        )
    elif quiet:
        if waiting:
            print("\n".join(_recovery_lines(waiting)), file=sys.stderr)
    elif not rows:
        print("No interrupted writes.")
    elif wanted is not None:
        print(f"Retired {wanted}. The files stay as they are now.")
    else:
        print("\n".join(_recovery_lines(rows)))
        line = preserve.preservation_line(preservation_count, store_path)
        if line is not None:
            print(line)
        if waiting:
            print(
                "Compare the files named above with your backups, then retire each "
                "record with --acknowledge TX."
            )
    return 1 if waiting else 0
