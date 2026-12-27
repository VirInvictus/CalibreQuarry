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

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

from cquarry.write import WritableCalibreDB
from cquarry_cli import content_proof, guards, opf_apply
from cquarry_cli.db_ops import (
    plan_backup_metadata as plan_backup_metadata,
    plan_clone as plan_clone,
    run_backup_metadata as run_backup_metadata,
    run_clone as run_clone,
    run_data_files as run_data_files,
    run_fts_index as run_fts_index,
    run_restore_database as run_restore_database,
    run_trash as run_trash,
)
from cquarry_cli.epub_archive import inspect_metadata_edit
from cquarry_cli.epubdates import (
    canonical_date_target,
    normalize_epub,
)
from cquarry_cli.headless import (
    _CUSTOMIZE_ACTIONS as _CUSTOMIZE_ACTIONS,
    _DEBUG_TOOLS as _DEBUG_TOOLS,
    _DEVICE_ACTIONS as _DEVICE_ACTIONS,
    dispatch_headless as dispatch_headless,
    run_customize as run_customize,
    run_debug_tools as run_debug_tools,
    run_device as run_device,
)

from cquarry_cli.output import outside_library_target
from cquarry_cli.stagedwrite import StagedWrite
from cquarry_cli.targets import selector_problem

# convert: formats ebook-convert can produce; polish/cover: EPUB only.
POLISH_OPS = {
    "smarten": "--smarten-punctuation",
    "unused-css": "--remove-unused-css",
    "compress-images": "--compress-images",
    "subset-fonts": "--subset-fonts",
    "jacket": "--add-jacket",
    "kepubify": "--kepubify",
}


def resolve_targets(db, args) -> list[int]:
    """Exactly one of --search/--ids (merge uses --keeper/--duplicate
    instead); giving both is refused, because silently preferring one
    would leave the other's ids unvalidated. Unknown hand-supplied ids
    abort here, read-only."""
    search = getattr(args, "search", None)
    raw = getattr(args, "ids", None)
    problem = selector_problem(search, raw)
    if problem:
        raise ValueError(problem)
    if search is not None:
        from cquarry.search import ParseException

        try:
            return sorted(set(db.search(search)))
        except ParseException as e:
            raise ValueError(f"could not parse the search expression: {e}") from None
    if raw is None:
        return []
    known = db.all_ids()
    out = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            bid = int(part)
        except ValueError:
            raise ValueError(f"invalid book id {part!r}") from None
        if bid not in known:
            raise ValueError(f"unknown book id {bid}")
        out.append(bid)
    return sorted(set(out))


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
    to_fmt = (args.to or "").upper()
    if not to_fmt:
        raise ValueError("run convert needs --to FORMAT")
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
                (meta.get("size_bytes") or 0, fmt)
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
                with WritableCalibreDB(db.db_path) as wdb:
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
            with WritableCalibreDB(db.db_path) as wdb:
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
                with WritableCalibreDB(db.db_path) as wdb:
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
                with WritableCalibreDB(db.db_path) as wdb:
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
            with WritableCalibreDB(db.db_path) as wdb:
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
            with WritableCalibreDB(db.db_path) as wdb:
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


def _run_cover_source(db, args, *, apply: bool, before_apply=None) -> int:
    """`run cover-source` lives in coversource.py (the ladder is a module
    of its own, the news precedent); the import is lazy because
    coversource's plan half reuses this module's resolve_targets."""
    from cquarry_cli.coversource import run_cover_source

    return run_cover_source(db, args, apply=apply, take_backup=before_apply)


def plan_export(db, args) -> list[dict]:
    if not getattr(args, "dest", None):
        raise ValueError("run export needs --dest DIR")
    dest = outside_library_target(args.dest, db.db_path)
    if os.path.exists(dest) and not os.path.isdir(dest):
        raise ValueError(f"--dest is not a directory: {dest}")
    ids = resolve_targets(db, args)
    if not ids:
        raise ValueError("no books matched the selection")
    template = args.template or "{author_sort}/{title} {id}"
    return [
        {"book": bid, "action": "export", "dest": dest, "template": template}
        for bid in ids
    ]


def run_export(db, args, *, apply: bool, before_apply=None) -> int:
    """Copy original formats natively, or embed metadata through Calibre."""
    from cquarry.export import export_books, plan_export as plan_files

    from cquarry_cli.db_ops_common import emit_verb_json, verb_format

    as_json = verb_format(args) is not None

    try:
        books = plan_export(db, args)
        ids = [row["book"] for row in books]
        dest = books[0]["dest"]
        options = {
            "template": books[0]["template"],
            "write_opf": getattr(args, "write_opf", False),
            "save_cover": getattr(args, "save_cover", True),
            "save_extra_files": getattr(args, "save_extra_files", True),
            "single_dir": getattr(args, "single_dir", False),
            "asciiize": getattr(args, "asciiize", True),
            "lowercase": getattr(args, "to_lowercase", False),
            "replace_whitespace": getattr(args, "replace_whitespace", False),
        }
        files = plan_files(db, ids, dest, **options)
    except (ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    embed = getattr(args, "update_metadata", False)
    quiet = bool(getattr(args, "quiet", False))
    if not apply:
        if as_json:
            emit_verb_json(
                {
                    "plan": {
                        "verb": "export",
                        "books": len(ids),
                        "files": len(files),
                        "dest": str(dest),
                        "template": options["template"],
                        "destinations": [row.destination for row in files],
                        "embed_metadata": embed,
                    }
                }
            )
            return 0
        if not quiet:
            print(
                f"export plan: {len(ids)} book(s), {len(files)} file(s) -> {dest} "
                f"(template {options['template']!r})"
            )
            for row in files:
                print(f"  #{row.book_id} {row.destination}")
            if embed:
                print("Calibre will embed metadata into the exported copies.")
        return 0
    if embed and not shutil.which("calibredb"):
        print("ERROR: calibredb is required for --update-metadata.", file=sys.stderr)
        return 2
    if before_apply and (rc := before_apply()):
        return rc
    if embed:
        library = str(Path(db.db_path).resolve().parent)
        cmd = [
            "calibredb",
            "export",
            "--library",
            library,
            "--to-dir",
            dest,
            "--template",
            options["template"],
        ]
        for key, flag in (
            ("write_opf", "--dont-write-opf"),
            ("save_cover", "--dont-save-cover"),
            ("save_extra_files", "--dont-save-extra-files"),
            ("asciiize", "--dont-asciiize"),
        ):
            if not options[key]:
                cmd.append(flag)
        for key, flag in (
            ("single_dir", "--single-dir"),
            ("lowercase", "--to-lowercase"),
            ("replace_whitespace", "--replace-whitespace"),
        ):
            if options[key]:
                cmd.append(flag)
        cmd.append(",".join(map(str, ids)))
        proc = subprocess.run(
            cmd, capture_output=True, text=True, errors="replace", timeout=3600
        )
        if proc.returncode != 0:
            print(
                f"ERROR: calibredb export failed: {proc.stderr[:300]}", file=sys.stderr
            )
            return 1
    else:
        try:
            export_books(db, ids, dest, **options)
        except (OSError, ValueError) as exc:
            print(f"ERROR: export failed: {exc}", file=sys.stderr)
            return 1
    if as_json:
        emit_verb_json({"verb": "export", "books": len(ids), "dest": str(dest)})
    elif not bool(getattr(args, "quiet", False)):
        print(f"Exported {len(ids)} book(s) to {dest}.")
    return 0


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
            with WritableCalibreDB(db.db_path) as wdb:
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


# Every format Calibre's metadata writers can edit.
CALIBRE_METADATA_FORMATS = content_proof.PROVABLE_FORMATS - {"DJVU"} | {
    "AZW1",
    "FB2",
    "FBZ",
    "LRF",
    "PDB",
    "RTF",
    "TPZ",
}


def run_flush(db, args, *, apply: bool, before_apply=None) -> int:
    """Embed database metadata into the files of every book in the
    metadata_dirtied queue, on staged copies (issue #386).

    ``stagedwrite`` compares each edited copy with its original before the
    library changes, so a failed, partial or unprovable edit leaves the
    library file as it was."""
    ids = db.get_dirtied_books()
    queued = len(ids)
    as_json = getattr(args, "format", None) == "json"
    quiet = bool(getattr(args, "quiet", False))
    if getattr(args, "ids", None) or getattr(args, "search", None):
        try:
            selected = set(resolve_targets(db, args))
        except ValueError as e:
            # A bad --ids list or search expression is a usage error,
            # not a traceback (every other verb wraps resolve_targets).
            print(f"ERROR: {e}", file=sys.stderr)
            return 2
        ids = [i for i in ids if i in selected]
    if not ids and not as_json:
        # Two different empty states, named apart (the flush-honesty fix):
        # an empty queue and an empty intersection with a target set read
        # as the same old line, which lied about the queue's state.
        if quiet:
            pass
        elif getattr(args, "ids", None) or getattr(args, "search", None):
            print("No targeted book is in the OPF queue: nothing to flush.")
        else:
            print("The OPF queue is empty: nothing to flush.")
        return 0
    chunk = max(1, args.chunk or 50)
    targets, skipped = _plan_flush_files(db, ids)
    if not apply:
        if as_json or not quiet:
            _print_flush_plan(ids, chunk, targets, skipped, as_json=as_json)
        return 0
    if not ids:
        return _print_flush_json(queue_remaining=queued)
    if not shutil.which("calibredb"):
        print("ERROR: calibredb is not on PATH.", file=sys.stderr)
        return 2
    if before_apply and (rc := before_apply()):
        return rc

    def run(book_ids: list[int], library: Path) -> str | None:
        # embed_metadata takes space-separated ids (its hyphen range is a
        # COUNT of every book between the endpoints, and the dirtied set is
        # generally non-contiguous: "5-900" once wrote 896 books the queue
        # never named); --library is a DIRECTORY, here the staged copy.
        names = [str(i) for i in book_ids]
        try:
            proc = subprocess.run(
                ["calibredb", "embed_metadata", "--library", str(library), *names],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=1800,
            )
        except subprocess.TimeoutExpired:
            return f"embed_metadata {names} timed out"
        except OSError as e:
            return f"embed_metadata {names} failed: {e}"
        if proc.returncode != 0:
            return f"embed_metadata {names} failed: {proc.stderr.strip()[:200]}"
        return None

    def finish(book_id: int, fmt: str, copy: Path, outcome) -> str | None:
        # The dc:date, identifier and NCX dtb:uid cleanups ride every EPUB
        # embed (issues #3, #11 and #37): calibredb's writer leaves junk
        # dates, scheme-less identifiers and the old NCX id behind.
        if fmt != "EPUB":
            return None
        book = db.get_book(book_id)
        result = normalize_epub(
            copy,
            date_target=canonical_date_target(book["pubdate"]),
            identifiers=book["identifiers"],
            uuid=book.get("uuid", ""),
            stop_on_failure=True,
        )
        for name, label in (
            ("dates", "dc:date"),
            ("identifiers", "identifier"),
            ("ncx", "NCX dtb:uid"),
        ):
            if not getattr(result, name):
                return f"{label} normalization failed on {outcome.path}"
        return None

    with StagedWrite(db, args.backup_dir, "flush") as staged:
        for book_id, fmt, path, code, detail in skipped:
            staged.hold(book_id, fmt, path, code, detail)
        staged.embed(targets, run, finish=finish, chunk=chunk)
    outcomes = staged.outcomes
    for outcome in outcomes:
        if not outcome.clean:
            print(f"ERROR: {outcome.line()}", file=sys.stderr)
    differs = _flush_read_back(db, outcomes)
    for row in differs:
        print(
            f"ERROR: #{row['book_id']} [{row['format']}]: the file still differs "
            f"from the database in {', '.join(row['fields'])}",
            file=sys.stderr,
        )
    troubled = {o.book_id for o in outcomes if not o.clean}
    done = len({o.book_id for o in outcomes} - troubled)
    # An EPUB finishes only when all three cleanup steps did.
    normalized = sum(o.clean and o.format == "EPUB" for o in outcomes)
    changed = sum(o.result == "changed" for o in outcomes)
    unchanged = sum(o.result == "unchanged" for o in outcomes)
    resized = sum(
        o.result == "changed" and o.before["size"] != o.after["size"] for o in outcomes
    )
    # Embedding never drains Calibre's queue, and neither does this: re-read
    # it so what is still waiting is reported, not silent.
    remaining = db.get_dirtied_books()
    if as_json:
        _print_flush_json(
            flushed=done,
            dates=normalized,
            identifiers=normalized,
            ncx=normalized,
            resized=resized,
            queue_remaining=len(remaining),
            held=[
                {
                    "book_id": o.book_id,
                    "format": o.format,
                    "reason": o.code,
                    "detail": o.detail,
                }
                for o in outcomes
                if o.result == "held"
            ],
            files=[
                {
                    "book_id": o.book_id,
                    "format": o.format,
                    "result": o.result,
                    "reason": o.code,
                    "detail": o.detail,
                }
                for o in outcomes
            ],
            differs=differs,
            receipt=str(staged.receipt) if outcomes else None,
        )
    elif not quiet:
        line = f"Flushed {done} book(s): embedded metadata regenerated."
        if normalized:
            line += (
                f" dc:date normalized in {normalized} EPUB file(s)."
                f" identifiers normalized in {normalized} EPUB file(s)."
                f" NCX dtb:uid normalized in {normalized} EPUB file(s)."
            )
        if resized:
            line += f" size re-synced in {resized} file(s)."
        print(line)
        print(
            f"Files: {changed} changed, {unchanged} unchanged, "
            f"{sum(o.result == 'held' for o in outcomes)} held, "
            f"{sum(o.result == 'failed' for o in outcomes)} failed."
        )
        if outcomes:
            print(f"File receipt: {staged.receipt}")
        if remaining:
            print(
                f"Queue after flush: {len(remaining)} book(s) still queued "
                "(the queue drains on Calibre's next start too)."
            )
    return 1 if troubled or differs else 0


def _plan_flush_files(db, ids) -> tuple[dict, list]:
    """The files a flush stages per book, and those it won't touch."""
    targets: dict[int, dict[str, Path]] = {}
    skipped = []
    for book_id in ids:
        files = {
            fmt: Path(entry["path"])
            for fmt, entry in db.get_formats(book_id).items()
            if fmt in CALIBRE_METADATA_FORMATS
        }
        for fmt in [f for f in files if not files[f].is_file()]:
            path = files.pop(fmt)
            skipped.append((book_id, fmt, path, "missing_file", "the file is missing"))
        # A protected EPUB holds its whole book, as it did when Calibre
        # edited every format in place.
        epub = files.get("EPUB")
        if epub is not None and (refusal := inspect_metadata_edit(epub)):
            skipped.append((book_id, "EPUB", epub, refusal.code, str(refusal)))
            continue
        for fmt in [f for f in files if f not in content_proof.PROVABLE_FORMATS]:
            skipped.append(
                (
                    book_id,
                    fmt,
                    files.pop(fmt),
                    "unsupported_format",
                    f"an edited {fmt} file can't be compared with its original",
                )
            )
        if files:
            targets[book_id] = files
    return targets, skipped


def _print_flush_plan(ids, chunk, targets, skipped, *, as_json: bool) -> None:
    chunks = -(-len(ids) // chunk)
    rows = [
        {
            "book_id": book_id,
            "format": fmt,
            "path": str(path),
            "size": path.stat().st_size,
            "action": "stage",
        }
        for book_id, files in targets.items()
        for fmt, path in files.items()
    ] + [
        {
            "book_id": book_id,
            "format": fmt,
            "path": str(path),
            "size": path.stat().st_size if path.is_file() else None,
            "action": "hold",
            "reason": code,
            "detail": detail,
        }
        for book_id, fmt, path, code, detail in skipped
    ]
    covers = [
        str(folder / "cover.jpg")
        for folder in sorted({p.parent for f in targets.values() for p in f.values()})
        if (folder / "cover.jpg").is_file()
    ]
    if as_json:
        plan = {
            "verb": "flush",
            "ids": ids,
            "chunks": chunks,
            "chunk_size": chunk,
            "files": rows,
            "covers_read": covers,
            "queues_added": ["metadata", "full_text", "pages"] if targets else [],
        }
        print(json.dumps({"plan": plan}, indent=1))
        return
    print(
        f"flush plan: {len(ids)} dirtied book(s) in {chunks} "
        f"chunk(s) of up to {chunk}: embed_metadata each"
    )
    for row in rows:
        note = f" (held: {row['detail']})" if row["action"] == "hold" else ""
        print(f"  #{row['book_id']} [{row['format']}] {row['path']}{note}")
    if targets:
        staged = [row for row in rows if row["action"] == "stage"]
        size = sum(row["size"] for row in staged) / 1048576
        print(
            f"--apply edits copies of {len(staged)} file(s) ({size:.1f} MB), compares "
            "each with its original, and replaces only the ones whose content is "
            f"unchanged. It reads {len(covers)} cover.jpg file(s) and leaves "
            "metadata.opf files alone. Each replaced file queues its book for OPF "
            "backup, full-text indexing and a page count."
        )


def _flush_read_back(db, outcomes) -> list[dict]:
    """Fields a finished file still has wrong, for formats that can be read.

    A zero exit is not proof of a write. The fields the AZW3 and MOBI writers
    can't carry are documented limits, not failures."""
    from cquarry_cli.intake import reconcile_file_metadata as reconcile

    rows = []
    comments = db.get_comments() if any(o.clean for o in outcomes) else {}
    for outcome in outcomes:
        if not outcome.clean or outcome.format not in reconcile.CALIBREDB_FORMATS:
            continue
        book = db.get_book(outcome.book_id)
        record = reconcile.db_record(book, comments.get(outcome.book_id) or "", {})
        found = reconcile.verify_embedded(
            [(record, Path(outcome.path), outcome.format)]
        )
        for book_id, _title, fmt, fields in found:
            if not reconcile.format_limited(fmt, fields):
                rows.append({"book_id": book_id, "format": fmt, "fields": fields})
    return rows


def _print_flush_json(
    *,
    flushed=0,
    dates=0,
    identifiers=0,
    ncx=0,
    resized=0,
    queue_remaining=0,
    held=(),
    files=(),
    differs=(),
    receipt=None,
) -> int:
    print(
        json.dumps(
            {
                "results": {
                    "flushed": flushed,
                    "epub_dates_normalized": dates,
                    "epub_identifiers_normalized": identifiers,
                    "epub_ncx_normalized": ncx,
                    "epub_sizes_resynced": resized,
                    "queue_remaining": queue_remaining,
                    **({"held": held} if held else {}),
                    "files": list(files),
                    "still_differs": list(differs),
                    "receipt": receipt,
                }
            },
            indent=1,
        )
    )
    return 0


def plan_backfill(db, args) -> list[dict]:
    fields = [f for f in (args.fields or "").split(",") if f]
    # comments is deliberately NOT offered: the OPF round-trip carries
    # publisher HTML and overwriting a curated description from it is a
    # curation decision, not a backfill.
    allowed = {"title", "authors", "publisher", "isbn"}
    bad = [f for f in fields if f not in allowed]
    if bad:
        raise ValueError(
            f"unknown field(s): {', '.join(bad)}; available: "
            + ", ".join(sorted(allowed))
        )
    if not fields:
        raise ValueError("run backfill needs --fields (title,authors,...)")
    plans = []
    for bid in resolve_targets(db, args):
        book = db.get_book(bid)
        plans.append(
            {
                "book": bid,
                "action": "backfill",
                "fields": fields,
                "title": book["title"],
                "authors": book["authors"],
                "isbn": book["identifiers"].get("isbn", ""),
            }
        )
    return plans


def run_backfill(db, args, *, apply: bool, before_apply=None) -> int:
    try:
        plans = plan_backfill(db, args)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if not apply:
        return _print_plan(plans, args, "backfill plan")
    if not shutil.which("fetch-ebook-metadata"):
        print("ERROR: fetch-ebook-metadata is not on PATH.", file=sys.stderr)
        return 2
    if before_apply and (rc := before_apply()):
        return rc
    applied = failed = 0
    import tempfile

    for p in plans:
        # No --allowed-plugin: by default every enabled metadata source
        # runs, which is what a backfill wants ("Google Images" here was
        # the cover plugin and silently allowed no metadata source at all
        # -- caught by the authorized live drill, 3.39.2-era).
        # -o alone: the OPF arrives on stdout (the stray "--opf <file>"
        # this used to append was a positional the binary ignores).
        query = ["fetch-ebook-metadata", "-o"]
        if p["isbn"]:
            query += ["--isbn", p["isbn"]]
        else:
            query += ["--title", p["title"] or ""]
            if p["authors"]:
                query += ["--authors", p["authors"][0]]
        opf = None
        try:
            fd, opf = tempfile.mkstemp(suffix=".opf")
            os.close(fd)
            proc = subprocess.run(
                query,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=300,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                p["result"] = "failed"
                p["detail"] = "metadata source returned nothing"
                failed += 1
                continue
            with open(opf, "w", encoding="utf-8") as f:
                f.write(proc.stdout)
            if _apply_backfill(db, p, opf):
                applied += 1
            else:
                failed += 1
        except subprocess.TimeoutExpired:
            p["result"] = "failed"
            p["detail"] = "metadata source timed out"
            failed += 1
        finally:
            if opf and os.path.exists(opf):
                os.unlink(opf)
    return _print_results(plans, args, applied, failed)


def _apply_backfill(db, plan: dict, opf_path: str) -> bool:
    """Apply the requested fields from an OPF through the shared applier."""
    ok, detail = opf_apply.apply_opf_metadata(
        db.db_path,
        plan["book"],
        opf_path,
        fields=plan["fields"],
        require_metadata_elem=True,
        writer_cls=WritableCalibreDB,
    )
    if not ok:
        plan["result"] = "failed"
        plan["detail"] = detail
        return False
    plan["result"] = "applied"
    return True


#: calibredb catalog picks its plugin from the output file's extension and
#: SILENTLY falls back to the EPUB plugin on anything it does not recognize,
#: so each verb enforces its own extension: a .bib request must never
#: quietly produce an EPUB.
_CATALOG_EXTS = {"catalog-epub": ".epub", "catalog-bibtex": ".bib"}


def run_catalog(db, args, *, apply: bool, before_apply=None) -> int:
    """`run catalog-epub` / `run catalog-bibtex`: calibredb catalog through
    the EPUB_MOBI and BIBTEX catalog plugins (the CSV/XML half of catalog
    output is already native, `--catalog --format csv`). Targets resolve
    read-only first (no selection means the whole library, upstream's
    default). The verb touches nothing in the library: no backup, ever."""
    phase = args.phase
    ext = _CATALOG_EXTS[phase]
    from cquarry_cli.db_ops_common import emit_verb_json, verb_format

    as_json = verb_format(args) is not None
    quiet = bool(getattr(args, "quiet", False))
    dest_raw = getattr(args, "dest", None)
    if not dest_raw:
        print(f"ERROR: run {phase} needs --dest FILE (a {ext} path).", file=sys.stderr)
        return 2
    dest = Path(dest_raw).expanduser()
    if dest.suffix.lower() != ext:
        print(
            f"ERROR: run {phase} writes a {ext} file; got {dest.name}. calibredb "
            "catalog picks its plugin from the extension and silently falls "
            "back to EPUB on anything else, so the extension is enforced.",
            file=sys.stderr,
        )
        return 2
    explicit_selection = args.search is not None or args.ids is not None
    try:
        output_path = outside_library_target(dest_raw, db.db_path)
        if os.path.isdir(output_path):
            raise ValueError(f"--dest is a directory: {output_path}")
        ids = resolve_targets(db, args) if explicit_selection else sorted(db.all_ids())
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if not ids:
        if as_json:
            emit_verb_json({"plan": {"verb": phase, "books": 0}})
        elif not quiet:
            message = (
                "0 book(s) matched the selection: nothing to catalog."
                if explicit_selection
                else "The library has no books: nothing to catalog."
            )
            print(message)
        return 0
    library = str(Path(db.db_path).resolve().parent)
    if not apply:
        if as_json:
            emit_verb_json(
                {"plan": {"verb": phase, "books": len(ids), "dest": str(dest)}}
            )
            return 0
        if not quiet:
            print(f"{phase} plan: {len(ids)} book(s) -> {dest}")
            print("Dry run: nothing executed. Pass --apply to write the catalog.")
        return 0
    if phase == "catalog-bibtex":
        from cquarry_cli.bibtex import write_bibtex
        from cquarry_cli.output import OutputRefusedError

        if before_apply and (rc := before_apply()):
            return rc
        try:
            write_bibtex(db, ids, output_path)
        except OutputRefusedError as e:
            # #315: an unguarded write seam must fail as a clean usage
            # refusal, not a traceback.
            print(f"ERROR: {e}", file=sys.stderr)
            return 2
        except OSError as e:
            print(f"ERROR: could not write the catalog: {e}", file=sys.stderr)
            return 1
        if as_json:
            emit_verb_json({"verb": phase, "wrote": str(dest), "books": len(ids)})
        elif not quiet:
            print(f"Wrote {dest} ({len(ids)} book(s)).")
        return 0
    if not shutil.which("calibredb"):
        print("ERROR: calibredb is not on PATH.", file=sys.stderr)
        return 2
    if before_apply and (rc := before_apply()):
        return rc
    # calibredb catalog's hand-written parser enforces a shape no other
    # command uses (verified live against calibre 9.15): the output
    # filename must be the FIRST token after the subcommand and every
    # option -- the library's own --library-path included -- comes after
    # it. Any option before the filename dies with "Must specify the
    # catalog output filename before any options", and the placement every
    # other verb uses (--library after the subcommand) dies with it.
    proc = subprocess.run(
        [
            "calibredb",
            "catalog",
            output_path,
            "--library-path",
            library,
            "--ids",
            ",".join(str(i) for i in ids),
        ],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=3600,
    )
    if proc.returncode != 0:
        print(f"ERROR: calibredb catalog failed: {proc.stderr[:300]}", file=sys.stderr)
        return 1
    if as_json:
        emit_verb_json({"verb": phase, "wrote": str(dest), "books": len(ids)})
    elif not quiet:
        print(f"Wrote {dest} ({len(ids)} book(s)).")
    return 0


def _print_plan(plans: list[dict], args, title: str) -> int:
    if getattr(args, "format", None) == "json":
        print(json.dumps({"plan": plans}, indent=2, ensure_ascii=False))
        return 0
    if getattr(args, "quiet", False):
        return 0
    print(f"{title} ({len(plans)}):")
    for p in plans:
        detail = p.get("detail") or p.get("source") or ""
        if p.get("moves"):
            detail += " moves: " + ", ".join(m["fmt"] for m in p["moves"])
        line = f"  #{p['book']} {p['action']}"
        if detail:
            line += f" {detail}"
        print(line)
    print(
        "\nDry run: nothing executed. Pass --apply to run it "
        "(Calibre closed, --backup-dir outside the library)."
    )
    return 0


def _print_results(plans: list[dict], args, applied: int, failed: int) -> int:
    if getattr(args, "format", None) == "json":
        print(
            json.dumps(
                {"results": plans, "applied": applied, "failed": failed},
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        quiet = getattr(args, "quiet", False)
        if not quiet:
            print(f"Applied {applied}, failed/skipped {failed}.")
        for p in plans:
            if p.get("result") not in ("applied", "already-so"):
                print(
                    f"  #{p['book']}: {p.get('result')} {p.get('detail', '')}",
                    file=sys.stderr if quiet else sys.stdout,
                )
    return 1 if failed else 0


def dispatch_integrate(args) -> int:
    """The Phase 19 C verb dispatch: usage guards first (exit 2 before
    anything opens), then the shared dry-run/apply lifecycle with the
    house guards (Calibre closed, timestamped backup outside the
    library) for every verb that mutates state."""
    from cquarry_cli.cli import find_db
    from cquarry.db import CalibreDB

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
            from cquarry_cli.db_ops import run_create_library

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
                "cover-source": _run_cover_source,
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
