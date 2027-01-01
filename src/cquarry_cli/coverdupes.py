"""``run cover-duplicates``: books that share one cover image (#564).

A cover installed on the wrong book, or taken from a badly packed file, leaves
two books with the same bytes. This reads every cover and reports those groups.
It only reads, and the verdict is advice: ``same-work`` means every pair in the
group has the same title and a shared author, anything else is ``needs-eyes``.
"""

from __future__ import annotations

import os
import sys
from itertools import combinations

from cquarry_cli.db_ops_common import emit_verb_json, verb_format
from cquarry_cli.intake.screen_duplicate import _same_author_tokens, classify_titles
from cquarry_cli.streams import sha256_file
from cquarry_cli.style import progress_bar
from cquarry_cli.targets import resolve_targets, selector_problem


def _same_work(a: dict, b: dict) -> bool:
    titles = a["title"] or "", b["title"] or ""
    if titles[0] != titles[1] and classify_titles(*titles) != "duplicate":
        return False
    return any(
        _same_author_tokens(x, y)
        for x in a["authors"] or ()
        for y in b["authors"] or ()
    )


def find_shared_covers(db, *, quiet: bool = False) -> dict:
    """Every group of books whose ``cover.jpg`` has the same bytes."""
    books = {b["id"]: b for b in db.get_all_books() if b["has_cover"] and b["path"]}
    missing: list[int] = []
    unreadable: list[dict] = []
    # Equal bytes have equal sizes, so a cover with a size of its own is never
    # read.
    by_size: dict[int, list[tuple[int, str]]] = {}
    for bid in books:
        try:
            path = db.get_cover_path(bid)
            if path is None:
                missing.append(bid)
            else:
                by_size.setdefault(os.path.getsize(path), []).append((bid, path))
        except (OSError, ValueError) as exc:
            unreadable.append({"id": bid, "error": str(exc)})
    alike = [
        cover for covers in by_size.values() if len(covers) > 1 for cover in covers
    ]
    by_digest: dict[str, list[int]] = {}
    with progress_bar(len(alike), "Comparing covers", quiet=quiet) as bar:
        for bid, path in alike:
            bar.update(1)
            try:
                by_digest.setdefault(sha256_file(path), []).append(bid)
            except OSError as exc:
                unreadable.append({"id": bid, "error": str(exc)})
    clusters = []
    for digest, ids in by_digest.items():
        if len(ids) < 2:
            continue
        rows = [books[bid] for bid in sorted(ids)]
        same = all(_same_work(a, b) for a, b in combinations(rows, 2))
        clusters.append(
            {
                "verdict": "same-work" if same else "needs-eyes",
                "sha256": digest,
                "books": [
                    {
                        "id": row["id"],
                        "title": row["title"],
                        "authors": list(row["authors"] or ()),
                    }
                    for row in rows
                ],
            }
        )
    clusters.sort(key=lambda c: (c["verdict"] != "needs-eyes", c["books"][0]["id"]))
    return {
        "covers": len(books) - len(missing) - len(unreadable),
        "clusters": clusters,
        "missing": sorted(missing),
        "unreadable": sorted(unreadable, key=lambda row: row["id"]),
    }


def run_cover_duplicates(args) -> int:
    from cquarry.db import CalibreDB

    from cquarry_cli.cli import find_db

    search, ids = getattr(args, "search", None), getattr(args, "ids", None)
    if problem := selector_problem(search, ids):
        print(f"ERROR: run cover-duplicates: {problem}.", file=sys.stderr)
        return 2
    as_json = verb_format(args) is not None
    quiet = bool(getattr(args, "quiet", False))
    with CalibreDB(find_db(getattr(args, "db", None))) as db:
        try:
            chosen = set(resolve_targets(db, args))
        except ValueError as exc:
            print(f"ERROR: run cover-duplicates: {exc}.", file=sys.stderr)
            return 2
        found = find_shared_covers(db, quiet=quiet or as_json)
    if search is not None or ids is not None:
        # A new cover can match any book, so only the report is narrowed.
        found["clusters"] = [
            c for c in found["clusters"] if any(b["id"] in chosen for b in c["books"])
        ]
    if as_json:
        emit_verb_json(found)
    else:
        for cluster in found["clusters"]:
            print(f"{cluster['verdict']}  {cluster['sha256'][:12]}")
            for book in cluster["books"]:
                authors = ", ".join(book["authors"]) or "Unknown"
                print(f"  #{book['id']}  {book['title']} ({authors})")
        if not quiet:
            shared = len(found["clusters"])
            eyes = sum(c["verdict"] == "needs-eyes" for c in found["clusters"])
            print(
                f"{found['covers']} cover(s) compared: {shared} shared by more than "
                f"one book, {eyes} to look at."
            )
            if found["missing"]:
                print(
                    f"{len(found['missing'])} book(s) have no cover file where the "
                    "library says there is one; `cquarry --audit` lists them."
                )
    for row in found["unreadable"]:
        print(
            f"ERROR: can't read the cover of #{row['id']}: {row['error']}",
            file=sys.stderr,
        )
    return 1 if found["unreadable"] else 0
