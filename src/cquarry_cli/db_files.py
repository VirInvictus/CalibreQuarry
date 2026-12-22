"""Trash and data-file run verbs (#327)."""

from __future__ import annotations

import json
import math
import os
import shutil
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path

from cquarry_cli.db_ops_common import _parse_csv_ids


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
