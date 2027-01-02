"""run convert, polish and cover: one format file or cover per book."""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

from cquarry_cli import guards, integrate
from cquarry_cli.integrate_verbs.report import _print_plan, _print_results
from cquarry_cli.restrict import stored_size
from cquarry_cli.targets import resolve_targets

# convert: formats ebook-convert can produce; polish/cover: EPUB only.
POLISH_OPS = {
    "smarten": "--smarten-punctuation",
    "unused-css": "--remove-unused-css",
    "compress-images": "--compress-images",
    "subset-fonts": "--subset-fonts",
    "jacket": "--add-jacket",
    "kepubify": "--kepubify",
}


def _dest_path(db, book_id: int, ext: str) -> Path:
    """The book-dir file path a new format lands at (Calibre naming)."""
    row = db.get_book(book_id)
    if row is None:
        raise ValueError(f"unknown book id {book_id}")
    libdir = Path(db.db_path).resolve().parent
    safe = row["title"].replace("/", "_") or "book"
    return libdir / Path(row["path"]) / f"{safe} - {row['id']}.{ext.lower()}"


def plan_convert(db, args) -> list[dict]:
    """One planned conversion per book: source format -> --to. A book
    that already has the target skips at plan time (the merge verb's
    shape): running ebook-convert anyway used to overwrite the existing
    target file and then die on the registration."""
    if not args.to:
        raise ValueError("run convert needs --to FORMAT")
    if re.fullmatch(r"[A-Za-z0-9]+", args.to) is None:
        raise ValueError(
            f"invalid --to format {args.to!r}: use ASCII letters and digits"
        )
    to_fmt = args.to.upper()
    plans = []
    for bid in resolve_targets(db, args):
        formats = db.get_formats(bid) or {}
        if any(f.upper() == to_fmt for f in formats):
            plans.append(
                {
                    "book": bid,
                    "action": "skip",
                    "detail": f"already has {to_fmt}",
                }
            )
            continue
        source = None
        if getattr(args, "from_format", None):
            want = args.from_format.upper()
            if want in formats:
                source = want
        else:
            candidates = [
                (stored_size(meta) or 0, fmt)
                for fmt, meta in formats.items()
                if fmt.upper() != to_fmt
            ]
            if candidates:
                source = max(candidates)[1]
        if source is None:
            plans.append(
                {
                    "book": bid,
                    "action": "skip",
                    "detail": "no source format to convert from",
                }
            )
            continue
        src_path = formats[source]["path"]
        dst = _dest_path(db, bid, to_fmt)
        plans.append(
            {
                "book": bid,
                "action": "convert",
                "source": source,
                "target": to_fmt,
                "src": src_path,
                "dst": str(dst),
                "save_original": bool(getattr(args, "save_original", False)),
            }
        )
    return plans


def run_convert(db, args, *, apply: bool, before_apply=None) -> int:
    try:
        plans = plan_convert(db, args)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if not apply:
        return _print_plan(plans, args, "convert plan")
    if any(p["action"] == "convert" for p in plans) and not shutil.which(
        "ebook-convert"
    ):
        print("ERROR: ebook-convert is not on PATH.", file=sys.stderr)
        return 2
    if before_apply and (rc := before_apply()):
        return rc
    applied = failed = 0
    for p in plans:
        if p["action"] != "convert":
            p["result"] = "already-so"
            continue
        if p.get("save_original"):
            try:
                with integrate.WritableCalibreDB(db.db_path) as wdb:
                    with wdb.batch():
                        wdb.save_original_format(p["book"], p["source"])
            except Exception as e:
                p["result"] = "failed"
                p["detail"] = f"save-original failed: {guards.write_error(e)}"
                failed += 1
                continue
        # Only THIS run's output is removable on failure: a dst that
        # pre-dates the invocation (the registration-failure path's own
        # "file is there for a re-run" shape) survives a failed retry.
        dst_preexisted = Path(p["dst"]).exists()
        try:
            proc = subprocess.run(
                ["ebook-convert", p["src"], p["dst"]],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=1800,
            )
        except (subprocess.TimeoutExpired, FileNotFoundError) as e:
            # #86's convert half: a timeout fails the row and leaves no
            # partial output behind, the polish precedent.
            if not dst_preexisted:
                Path(p["dst"]).unlink(missing_ok=True)
            p["result"] = "failed"
            p["detail"] = (
                "ebook-convert timed out"
                if isinstance(e, subprocess.TimeoutExpired)
                else "ebook-convert was unavailable when conversion started"
            )
            failed += 1
            continue
        if proc.returncode != 0 or not Path(p["dst"]).exists():
            # A failed conversion's partial output is removed, not left
            # in the library book directory for the sweep to trip over.
            if proc.returncode != 0 and not dst_preexisted:
                Path(p["dst"]).unlink(missing_ok=True)
            p["result"] = "failed"
            p["detail"] = (proc.stderr or "ebook-convert failed")[:200]
            failed += 1
            continue
        try:
            with integrate.WritableCalibreDB(db.db_path) as wdb:
                with wdb.batch():
                    wdb.add_format(
                        p["book"],
                        p["target"],
                        Path(p["dst"]).stem,
                        Path(p["dst"]).stat().st_size,
                    )
        except Exception as e:
            # A registration failure is a failed row in the report, not
            # a traceback (the conversion itself succeeded; the file is
            # there for a re-run).
            p["result"] = "failed"
            p["detail"] = f"registration failed: {guards.write_error(e)}"
            failed += 1
            continue
        p["result"] = "applied"
        applied += 1
    return _print_results(plans, args, applied, failed)


def plan_polish(db, args) -> list[dict]:
    restore_original = bool(getattr(args, "restore_original", False))
    save_original = bool(getattr(args, "save_original", False))
    if restore_original and save_original:
        raise ValueError("--save-original and --restore-original are exclusive")
    ops = [o for o in (args.polish_ops or "").split(",") if o]
    if restore_original and ops:
        raise ValueError("--restore-original cannot be combined with --polish-ops")
    flags = []
    for o in ops:
        if o not in POLISH_OPS:
            raise ValueError(
                f"unknown polish op {o!r}; available: {', '.join(sorted(POLISH_OPS))}"
            )
        flags.append(POLISH_OPS[o])
    if not restore_original and not flags:
        raise ValueError("run polish needs --polish-ops (smarten,unused-css,...)")
    plans = []
    for bid in resolve_targets(db, args):
        formats = db.get_formats(bid) or {}
        if restore_original:
            orig = next(
                (f for f in ("ORIGINAL_EPUB", "ORIGINAL_KEPUB") if f in formats),
                None,
            )
            if orig is None:
                plans.append(
                    {
                        "book": bid,
                        "action": "skip",
                        "detail": "no ORIGINAL_EPUB/ORIGINAL_KEPUB to restore",
                    }
                )
                continue
            plans.append(
                {
                    "book": bid,
                    "action": "restore-original",
                    "original_fmt": orig,
                }
            )
            continue
        epub = formats.get("EPUB") or formats.get("KEPUB")
        if epub is None:
            plans.append({"book": bid, "action": "skip", "detail": "no EPUB to polish"})
            continue
        plans.append(
            {
                "book": bid,
                "action": "polish",
                "src": epub["path"],
                "flags": flags,
                "fmt": "EPUB" if "EPUB" in formats else "KEPUB",
                "save_original": save_original,
            }
        )
    return plans


def run_polish(db, args, *, apply: bool, before_apply=None) -> int:
    try:
        plans = plan_polish(db, args)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if not apply:
        return _print_plan(plans, args, "polish plan")
    if any(p["action"] == "polish" for p in plans) and not shutil.which("ebook-polish"):
        print("ERROR: ebook-polish is not on PATH.", file=sys.stderr)
        return 2
    if before_apply and (rc := before_apply()):
        return rc
    applied = failed = 0
    for p in plans:
        if p["action"] == "restore-original":
            try:
                with integrate.WritableCalibreDB(db.db_path) as wdb:
                    with wdb.batch():
                        wdb.restore_original_format(p["book"], p["original_fmt"])
                p["result"] = "applied"
                p["detail"] = f"restored from {p['original_fmt']}"
                applied += 1
            except Exception as e:
                p["result"] = "failed"
                p["detail"] = guards.write_error(e)
                failed += 1
            continue
        if p["action"] != "polish":
            p["result"] = "skipped"
            continue
        before = os.path.getsize(p["src"]) if os.path.exists(p["src"]) else 0
        if p.get("save_original"):
            try:
                with integrate.WritableCalibreDB(db.db_path) as wdb:
                    with wdb.batch():
                        wdb.save_original_format(p["book"], p["fmt"])
            except Exception as e:
                p["result"] = "failed"
                p["detail"] = f"save-original failed: {guards.write_error(e)}"
                failed += 1
                continue
        # The live library EPUB is never the polisher's own output
        # (#86): the polish lands in a sibling temp file that replaces
        # the original only after a clean exit, so a crash, a kill, or
        # a timeout leaves the library file byte-identical.
        tmp = Path(p["src"] + ".cquarry-polish.tmp")
        try:
            proc = subprocess.run(
                ["ebook-polish", *p["flags"], p["src"], str(tmp)],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=1800,
            )
        except (subprocess.TimeoutExpired, FileNotFoundError) as e:
            tmp.unlink(missing_ok=True)
            p["result"] = "failed"
            p["detail"] = (
                "ebook-polish timed out"
                if isinstance(e, subprocess.TimeoutExpired)
                else "ebook-polish was unavailable when polishing started"
            )
            failed += 1
            continue
        if proc.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
            tmp.unlink(missing_ok=True)
            p["result"] = "failed"
            p["detail"] = (proc.stderr or "ebook-polish failed")[:200]
            failed += 1
            continue
        try:
            after = tmp.stat().st_size
            with integrate.WritableCalibreDB(db.db_path) as wdb:
                with wdb.batch():
                    wdb.replace_format_file(p["book"], p["fmt"], tmp)
        except guards.RecoveryPendingError as e:
            p["result"] = "failed"
            p["detail"] = guards.format_recovery_error(e)
            print(f"ERROR: {p['detail']}", file=sys.stderr)
            failed += 1
            continue
        except sqlite3.OperationalError as e:
            p["result"] = "failed"
            p["detail"] = guards.format_lock_error(e)
            print(p["detail"], file=sys.stderr)
            failed += 1
            continue
        except (ValueError, OSError) as e:
            p["result"] = "failed"
            p["detail"] = str(e)[:200]
            failed += 1
            continue
        finally:
            tmp.unlink(missing_ok=True)
        p["result"] = "applied"
        p["detail"] = f"size {before} -> {after}"
        applied += 1
    return _print_results(plans, args, applied, failed)


def plan_cover(db, args) -> list[dict]:
    if not args.cover and not args.remove_cover:
        raise ValueError("run cover needs --cover FILE or --remove-cover")
    if args.cover and args.remove_cover:
        raise ValueError("--cover FILE and --remove-cover are exclusive")
    cover = os.path.abspath(args.cover) if args.cover else None
    if cover and not os.path.exists(cover):
        raise ValueError(f"cover file not found: {cover}")
    plans = []
    for bid in resolve_targets(db, args):
        plans.append(
            {
                "book": bid,
                "action": "set_cover" if cover else "remove_cover",
                "cover": cover,
            }
        )
    return plans


def run_cover(db, args, *, apply: bool, before_apply=None) -> int:
    try:
        plans = plan_cover(db, args)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if not apply:
        return _print_plan(plans, args, "cover plan")
    if before_apply and (rc := before_apply()):
        return rc
    applied = failed = 0
    for p in plans:
        try:
            with integrate.WritableCalibreDB(db.db_path) as wdb:
                with wdb.batch():
                    if p["action"] == "set_cover":
                        changed = wdb.set_cover(p["book"], p["cover"])
                    else:
                        changed = wdb.remove_cover(p["book"])
        except (ValueError, OSError, sqlite3.OperationalError) as e:
            p["result"] = "failed"
            p["detail"] = str(e)[:200]
            if isinstance(e, sqlite3.OperationalError):
                p["detail"] = guards.format_lock_error(e)
                print(p["detail"], file=sys.stderr)
            failed += 1
            continue
        p["result"] = "applied" if changed else "already-so"
        # An already-so row is not an application (run_convert's
        # counting, not the old blanket +1).
        applied += 1 if changed else 0
    return _print_results(plans, args, applied, failed)
