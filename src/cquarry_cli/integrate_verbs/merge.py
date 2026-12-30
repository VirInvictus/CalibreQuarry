"""run merge: move unique formats, and with --merge-missing the metadata the
keeper lacks, to the keeper; trash the duplicate."""

from __future__ import annotations

import shutil
import sqlite3
import sys
from pathlib import Path

from cquarry.helpers import (
    SENTINEL_DATE_PREFIXES,
    is_safe_book_path,
    sniff_image_format,
    strip_html,
)

from cquarry_cli import integrate, writeops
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
    _keeper_directory(db, db.get_book(int(keeper)))
    keeper_fmts = db.get_formats(int(keeper)) or {}
    dup_fmts = db.get_formats(int(duplicate)) or {}
    moves = [
        {"fmt": fmt, "src": meta["path"]}
        for fmt, meta in sorted(dup_fmts.items())
        if fmt.upper() not in {k.upper() for k in keeper_fmts}
    ]
    plan = {
        "book": int(keeper),
        "action": "merge",
        "duplicate": int(duplicate),
        "moves": moves,
    }
    if getattr(args, "merge_missing", False):
        plan["metadata"] = plan_metadata(db, int(keeper), int(duplicate))
    return [plan]


def _scalars(book: dict) -> dict[str, object]:
    """The one-value fields --merge-missing can fill, None where empty."""
    pubdate = str(book["pubdate"] or "")
    languages = [code for code in book["languages"] or () if code != "und"]
    comments = book.get("comments") or ""
    return {
        "publisher": book["publisher"] or None,
        "pubdate": None
        if not pubdate or pubdate.startswith(SENTINEL_DATE_PREFIXES)
        else pubdate,
        "series": {"name": book["series"], "index": book["series_index"]}
        if book["series"]
        else None,
        "languages": languages or None,
        "comments": comments if strip_html(comments) else None,
    }


def _same(field: str, one, other) -> bool:
    if field == "pubdate":
        return one[:10] == other[:10]
    if field == "comments":
        return strip_html(one) == strip_html(other)
    if field == "series":
        return (one["name"].casefold(), one["index"]) == (
            other["name"].casefold(),
            other["index"],
        )
    if field == "publisher":
        return one.casefold() == other.casefold()
    return one == other


def _usable_cover(db, book_id: int) -> str | None:
    path = db.get_cover_path(book_id)
    if path is None:
        return None
    try:
        with open(path, "rb") as f:
            return path if sniff_image_format(f.read(16)) else None
    except OSError:
        return None


def plan_metadata(db, keeper: int, duplicate: int) -> dict:
    """What --merge-missing copies, and what it leaves (#511).

    The keeper's own values always stay. A difference is reported, and so is
    everything on the duplicate that isn't copied: ratings and custom columns
    never are, which keeps the reading state out of reach.
    """
    mine = db.get_book(keeper, include_comments=True)
    theirs = db.get_book(duplicate, include_comments=True)
    fill: dict[str, object] = {}
    conflicts: list[dict] = []
    ours = _scalars(mine)
    for field, value in _scalars(theirs).items():
        if value is None:
            continue
        if ours[field] is None:
            fill[field] = value
        elif not _same(field, ours[field], value):
            conflicts.append(
                {"field": field, "keeper": ours[field], "duplicate": value}
            )
    have = {tag.casefold() for tag in mine["tags"]}
    identifiers = {}
    for kind, value in sorted(theirs["identifiers"].items()):
        kept = mine["identifiers"].get(kind)
        if kept is None:
            identifiers[kind] = value
        elif kept != value:
            conflicts.append(
                {"field": f"identifier {kind}", "keeper": kept, "duplicate": value}
            )
    not_copied = []
    cover = None
    if theirs["has_cover"] and not mine["has_cover"]:
        cover = _usable_cover(db, duplicate)
        if cover is None:
            not_copied.append("cover (its file is missing or not an image)")
    if theirs["rating"]:
        not_copied.append("rating")
    for meta in db.get_custom_columns().values():
        if db.load_custom_column(f"#{meta['label']}").get(duplicate) not in (
            None,
            "",
            [],
        ):
            not_copied.append(f"#{meta['label']}")
    return {
        "fill": fill,
        "tags": [tag for tag in theirs["tags"] if tag.casefold() not in have],
        "identifiers": identifiers,
        "cover": cover,
        "conflicts": conflicts,
        "not_copied": not_copied,
    }


def _metadata_actions(keeper: int, metadata: dict) -> list:
    setters = {
        "publisher": writeops.action_set_publisher,
        "pubdate": writeops.action_set_pubdate,
        "languages": writeops.action_set_languages,
        "comments": writeops.action_set_comments,
    }
    actions = []
    for field, value in metadata["fill"].items():
        if field == "series":
            actions.append(
                writeops.action_set_series(
                    keeper, value["name"], value["index"], quiet=True
                )
            )
        else:
            actions.append(setters[field](keeper, value, quiet=True))
    if metadata["tags"]:
        actions.append(writeops.action_add_tag(keeper, metadata["tags"], quiet=True))
    for kind, value in metadata["identifiers"].items():
        actions.append(writeops.action_set_identifier(keeper, kind, value, quiet=True))
    if metadata["cover"]:
        actions.append(
            writeops.action_set_cover_image(keeper, metadata["cover"], quiet=True)
        )
    return actions


_NOTHING: dict = {"fill": {}, "tags": [], "identifiers": {}, "cover": None}


class _MergeAborted(Exception):
    """Internal rollback sentinel: a failed move aborts the merge batch
    so the duplicate survives and no partial registration commits."""


def _keeper_directory(db, keeper_row: dict) -> Path:
    """The keeper's directory, refusing an unsafe catalogued path (#530):
    a books.path of "" or ".." once dropped format files into the library
    root, because ``Path(root) / ""`` IS the root. Checked at plan time
    and again at apply time (before any directory is made). The refusal
    names the STORED spelling: cquarry's reader blanks an escaping path
    to "" at hydration, so the sanitized value alone would hide what the
    catalogue actually holds."""
    path = keeper_row.get("path")
    if not is_safe_book_path(path):
        shown = path
        try:
            row = db.conn.execute(
                "SELECT path FROM books WHERE id = ?", (keeper_row["id"],)
            ).fetchone()
            if row is not None:
                shown = row[0]
        except sqlite3.Error:
            pass
        raise ValueError(
            f"keeper book {keeper_row['id']} has an unsafe catalogued "
            f"path {shown!r}; merge refused"
        )
    return Path(db.db_path).resolve().parent / path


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
                    try:
                        keeper_dir = _keeper_directory(db, db.get_book(p["book"]))
                    except ValueError as e:
                        p["detail"] = str(e)
                        raise _MergeAborted() from None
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
                    try:
                        for action in _metadata_actions(
                            p["book"], p.get("metadata") or _NOTHING
                        ):
                            action(wdb)
                    except (OSError, ValueError) as e:
                        p["detail"] = f"metadata: {e}"
                        raise _MergeAborted() from None
                    # The duplicate's removal lands in cquarry 1.20's trash
                    # (.caltrash/b/<id>/, recoverable by hand until expired).
                    # An occupied trash destination or a removal refusal is
                    # a failed merge, not a traceback (#530): the batch
                    # rolls back and the duplicate stays whole.
                    try:
                        wdb.remove_book(p["duplicate"], delete_files="trash")
                    except (OSError, ValueError) as e:
                        p["detail"] = f"trash: {e}"
                        raise _MergeAborted() from None
                # The flag moves AFTER the batch block: cquarry can roll
                # back on a rejected commit at batch exit, and the copies
                # must follow the registrations either way.
                merged = True
        except _MergeAborted:
            # The batch rolled back and the finally below unlinks the
            # copies, so any move row that said "applied" is now
            # "rolled_back" (#530): the report must name the state the
            # disk and database are actually in.
            for row in p["results"]:
                if row["result"] == "applied":
                    row["result"] = "rolled_back"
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
