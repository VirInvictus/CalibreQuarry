"""run merge: move unique formats to the keeper, trash the duplicate."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

from cquarry_cli import integrate
from cquarry_cli.integrate_verbs.report import _print_plan, _print_results


def plan_merge(db, args) -> list[dict]:
    keeper, duplicate = args.keeper, args.duplicate
    if not keeper or not duplicate:
        raise ValueError("run merge needs --keeper ID and --duplicate ID")
    known = db.all_ids()
    if int(keeper) not in known:
        raise ValueError(f"unknown keeper id {keeper}")
    if int(duplicate) not in known:
        raise ValueError(f"unknown duplicate id {duplicate}")
    if int(keeper) == int(duplicate):
        raise ValueError("keeper and duplicate are the same book")
    keeper_fmts = db.get_formats(int(keeper)) or {}
    dup_fmts = db.get_formats(int(duplicate)) or {}
    moves = [
        {"fmt": fmt, "src": meta["path"]}
        for fmt, meta in sorted(dup_fmts.items())
        if fmt.upper() not in {k.upper() for k in keeper_fmts}
    ]
    return [
        {
            "book": int(keeper),
            "action": "merge",
            "duplicate": int(duplicate),
            "moves": moves,
        }
    ]


class _MergeAborted(Exception):
    """Internal rollback sentinel: a failed move aborts the merge batch
    so the duplicate survives and no partial registration commits."""


def run_merge(db, args, *, apply: bool, before_apply=None) -> int:
    try:
        plans = plan_merge(db, args)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if not apply:
        return _print_plan(plans, args, "merge plan")
    if before_apply and (rc := before_apply()):
        return rc
    applied = failed = 0
    for p in plans:
        p["results"] = []
        ok = True
        copied: list[Path] = []
        merged = False
        try:
            with integrate.WritableCalibreDB(db.db_path) as wdb:
                with wdb.batch():
                    keeper_row = db.get_book(p["book"])
                    keeper_dir = Path(db.db_path).resolve().parent / Path(
                        keeper_row["path"]
                    )
                    keeper_dir.mkdir(parents=True, exist_ok=True)
                    for move in p["moves"]:
                        src = Path(move["src"])
                        if not src.exists():
                            p["results"].append(
                                {
                                    **move,
                                    "result": "failed",
                                    "detail": "source file missing",
                                }
                            )
                            ok = False
                            continue
                        # A same-named keeper file is never overwritten:
                        # the copy derives a non-colliding stem and the
                        # registration names what actually landed.
                        target = keeper_dir / src.name
                        if target.exists():
                            n = 2
                            while (keeper_dir / f"{src.stem}-{n}{src.suffix}").exists():
                                n += 1
                            target = keeper_dir / f"{src.stem}-{n}{src.suffix}"
                        # The copy is tracked BEFORE it starts: a mid-write
                        # OSError (ENOSPC, EIO) must leave the partial in
                        # the abort cleanup's hands, not orphaned.
                        copied.append(target)
                        try:
                            shutil.copy2(src, target)
                        except OSError as e:
                            p["results"].append(
                                {
                                    **move,
                                    "result": "failed",
                                    "detail": f"copy failed: {e}",
                                }
                            )
                            ok = False
                            continue
                        try:
                            wdb.add_format(
                                p["book"],
                                move["fmt"],
                                target.stem,
                                target.stat().st_size,
                            )
                        except ValueError as e:
                            # cquarry's add_format RAISES on an existing
                            # format (the keeper gained it between plan
                            # and apply): a failed row that aborts the
                            # merge, never a traceback.
                            p["results"].append(
                                {
                                    **move,
                                    "result": "failed",
                                    "detail": f"registration failed: {e}",
                                }
                            )
                            ok = False
                            continue
                        p["results"].append({**move, "result": "applied"})
                    if not ok:
                        # A failed move means NO merge (#85): the
                        # duplicate keeps its row and its files instead
                        # of riding the trash behind a "failed" report,
                        # and the partial add_format rows roll back.
                        raise _MergeAborted()
                    # The duplicate's removal lands in cquarry 1.20's trash
                    # (.caltrash/b/<id>/, recoverable by hand until expired).
                    wdb.remove_book(p["duplicate"], delete_files="trash")
                # The flag moves AFTER the batch block: cquarry can roll
                # back on a rejected commit at batch exit, and the copies
                # must follow the registrations either way.
                merged = True
        except _MergeAborted:
            pass
        finally:
            # Anything short of a completed merge cleans its copies: a
            # failed plan, or an unexpected error (whose batch the
            # WritableCalibreDB already rolled back), leaves no orphan
            # bytes in the keeper directory.
            if not merged:
                for target in copied:
                    target.unlink(missing_ok=True)
        p["result"] = "applied" if merged and ok else "failed"
        if not ok:
            p["detail"] = "; ".join(
                f"{r['fmt']}: {r['detail']}"
                for r in p["results"]
                if r["result"] == "failed"
            )
        applied += 1 if merged and ok else 0
        failed += 0 if merged and ok else 1
    return _print_results(plans, args, applied, failed)
