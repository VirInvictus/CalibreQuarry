"""run merge: move unique formats, extra files, highlights and bookmarks, and
with --merge-missing the metadata the keeper lacks, to the keeper; trash the
duplicate."""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

from cquarry.db import CalibreDB
from cquarry.helpers import (
    SENTINEL_DATE_PREFIXES,
    is_safe_book_path,
    sniff_image_format,
    strip_html,
)

from cquarry_cli import integrate, writeops
from cquarry_cli.integrate_verbs.report import (
    _loss_line,
    _print_plan,
    _print_results,
)

#: The problems --drop-uncarried can accept. The rest always stop a merge.
_DROPPABLE = ("annotations", "file")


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
    report = writeops.preview_merge_books(
        db.db_path,
        int(keeper),
        [int(duplicate)],
        uncarried="drop" if getattr(args, "drop_uncarried", False) else "refuse",
    )
    # The engine skips a format without a file; here that stops the merge, so
    # the duplicate isn't removed while its record still promises one (#85).
    # It lists no formats at all when another book uses the duplicate's folder
    # (#585), and then none of them is missing.
    shared = any(
        problem["kind"] == "book" and problem["book"] == int(duplicate)
        for problem in report["problems"]
    )
    missing = [
        {
            "book": int(duplicate),
            "kind": "format",
            "name": move["fmt"],
            "reason": "source file is empty"
            if Path(move["src"]).is_file()
            else "source file missing",
        }
        for move in moves
        if not shared
        and move["fmt"].upper()
        not in {row["format"] for row in report["formats"]["added"]}
    ]
    plan |= {
        "files": [
            {"path": row["relpath"], "written_as": row["written_as"]}
            for row in report["files"]
        ],
        "annotations": report["annotations"],
        "problems": missing + report["problems"],
        "lost": report["warnings"],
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


def _keeper_directory(db, keeper_row: dict) -> Path:
    """The keeper's directory, refusing an unsafe catalogued path (#530):
    a books.path of "" or ".." once dropped format files into the library
    root, because ``Path(root) / ""`` IS the root. The refusal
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


def _removed(db_path: str, book_id: int) -> bool:
    with CalibreDB(db_path) as db:
        return book_id not in db.all_ids()


def _apply_merge(db, plan: dict, *, drop: bool) -> None:
    """Merge in one batch and record the outcome on ``plan``."""
    step = ""
    try:
        with integrate.WritableCalibreDB(db.db_path) as wdb, wdb.batch():
            # The engine plans again inside the batch, so a change since the
            # preview is checked too.
            writeops.action_merge_books(
                plan["book"],
                [plan["duplicate"]],
                uncarried="drop" if drop else "refuse",
                quiet=True,
            )(wdb)
            step = "metadata: "
            for action in _metadata_actions(
                plan["book"], plan.get("metadata") or _NOTHING
            ):
                action(wdb)
            step = ""
    except (OSError, ValueError) as e:
        if not _removed(db.db_path, plan["duplicate"]):
            plan["results"] = [
                {**move, "result": "rolled_back"} for move in plan["moves"]
            ]
            plan["result"] = "failed"
            plan["detail"] = f"{step}{e}"
            return
        # The database has the merge, and only a file move after the commit
        # failed. The engine's journal lets `run recover` finish it.
        plan["result"] = "incomplete"
        plan["detail"] = (
            f"the merge is saved, but its file work stopped: {e}. "
            "Run `cquarry run recover` to finish it."
        )
    else:
        plan["result"] = "applied"
    plan["results"] = [{**move, "result": "applied"} for move in plan["moves"]]


def run_merge(db, args, *, apply: bool, before_apply=None) -> int:
    try:
        plans = plan_merge(db, args)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"ERROR: could not plan the merge: {e}", file=sys.stderr)
        return 1
    drop = bool(getattr(args, "drop_uncarried", False))
    hint = (
        "--drop-uncarried merges anyway and loses them."
        if all(
            problem["kind"] in _DROPPABLE for p in plans for problem in p["problems"]
        )
        else ""
    )
    if not apply:
        return _print_plan(plans, args, "merge plan", refusal_hint=hint)
    for p in plans:
        if not p["problems"]:
            continue
        reasons = {
            problem["name"]: problem["reason"]
            for problem in p["problems"]
            if problem["kind"] == "format"
        }
        p["results"] = [
            {**move, "result": "failed", "detail": reasons[move["fmt"]]}
            for move in p["moves"]
            if move["fmt"] in reasons
        ]
        p["result"] = "failed"
        lines = [_loss_line(problem, p["annotations"]) for problem in p["problems"]]
        p["detail"] = "; ".join(lines) + (f". {hint}" if hint else "")
    todo = [p for p in plans if "result" not in p]
    if todo and before_apply and (rc := before_apply()):
        return rc
    for p in todo:
        _apply_merge(db, p, drop=drop)
    applied = sum(p["result"] == "applied" for p in plans)
    return _print_results(plans, args, applied, len(plans) - applied)
