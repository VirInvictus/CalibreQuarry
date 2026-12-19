"""The annotations FTS search, discovery, and collection-v1 assembly
(issue #188).

Everything here is read-only: the module never imports ``cquarry.write``
or ``writeops``. The FTS search rides the engine's ``search_annotations``
(the built-in unicode61/porter tokenizers make ``annotations_fts`` and
its stemmed sibling fully queryable outside Calibre, unlike the
full-text-search.db sidecar); discovery and the collection-v1 export
read the same annotation rows through the restricted view when
``--restrict`` is active. ``--search-annotations`` composes with
``--restrict`` through the view's book-id intersection; the raw FTS5
``rank`` orders matches best-first, so the text render keeps that order
instead of re-sorting by book.
"""

from __future__ import annotations

import json
import sys
from typing import Any

from cquarry.db import CalibreDB

from cquarry_cli.modes.common import emit_json
from cquarry_cli.output import open_output
from cquarry_cli.style import C_DIM, C_HEADER, color


def _annot_text(annot_data: Any) -> str:
    """The human-facing text of one annotation row (the export render's
    derivation, reused for search hits)."""
    if isinstance(annot_data, dict):
        return (
            annot_data.get("highlighted_text")
            or annot_data.get("text")
            or annot_data.get("title")
            or ""
        )
    if isinstance(annot_data, str):
        try:
            return _annot_text(json.loads(annot_data))
        except ValueError, TypeError:
            return ""
    return ""


def run_annotations_search(
    db: CalibreDB,
    query: str,
    output: str | None = None,
    *,
    fmt: str | None = None,
    book_id: int | None = None,
    user_type: str | None = None,
    user: str | None = None,
    annotation_type: str | None = None,
    stemmed: bool = True,
    snippets: bool = False,
    matching_ids: set[int] | None = None,
    quiet: bool = False,
) -> int:
    """``--search-annotations QUERY``: ranked FTS5 search over the
    library's annotation index. ``--restrict`` scopes through the view's
    ``search_annotations`` override; ``matching_ids`` (a ``--search``
    expression's book set) narrows further. Text output keeps the FTS
    rank order; JSON carries the raw rows."""
    if fmt is not None and fmt != "json":
        print(
            "ERROR: --search-annotations supports --format json only.",
            file=sys.stderr,
        )
        return 2
    if not query.strip():
        print("ERROR: --search-annotations needs a non-empty query.", file=sys.stderr)
        return 2
    scoped = sorted(matching_ids) if matching_ids is not None else None
    try:
        rows = db.search_annotations(
            query,
            book_id=book_id,
            book_ids=scoped,
            stemmed=stemmed,
            user_type=user_type,
            user=user,
            annotation_type=annotation_type,
            include_snippets=snippets,
        )
    except Exception as e:
        # FTS5 MATCH syntax errors surface as sqlite3.OperationalError;
        # a parse failure is a usage problem (exit 1, matching --search's
        # parse door), never a traceback.
        print(f"ERROR: annotation search failed: {e}", file=sys.stderr)
        return 1

    titles = {b["id"]: b for b in db.get_all_books()}
    if fmt == "json":
        payload: list[dict[str, Any]] = []
        for row in rows:
            data = row.get("annot_data")
            if isinstance(data, str):
                try:
                    data = json.loads(data)
                except ValueError, TypeError:
                    pass
            entry = {
                "annot_row_id": row["id"],
                "annot_id": row.get("annot_id"),
                "book_id": row["book"],
                "title": (titles.get(row["book"], {}) or {}).get("title", ""),
                "format": row.get("format"),
                "user_type": row.get("user_type"),
                "user": row.get("user"),
                "kind": row.get("annot_type"),
                "timestamp": row.get("timestamp"),
                "rank": row.get("rank"),
                "text": _annot_text(data),
            }
            if snippets and row.get("snippet"):
                entry["snippet"] = row["snippet"]
            payload.append(entry)
        emit_json(
            payload,
            output,
            db.db_path,
            quiet=quiet,
            status=f"Exported {len(payload)} annotation matches to: {{dest}}",
            indent=2,
            ensure_ascii=False,
        )
        return 0

    with open_output(output, db.db_path) as (stream, out_path):
        stream.write(f"Annotation Search: {query!r} ({len(rows)} matches)\n")
        last_book = object()
        for row in rows:
            if row["book"] != last_book:
                last_book = row["book"]
                title = (titles.get(row["book"], {}) or {}).get("title", "")
                stream.write(f"\n  #{row['book']} {title}\n")
            data = row.get("annot_data")
            if isinstance(data, str):
                try:
                    data = json.loads(data)
                except ValueError, TypeError:
                    data = None
            kind = row.get("annot_type") or "annotation"
            text = _annot_text(data)
            stamp = (str(row.get("timestamp") or ""))[:10]
            stream.write(f"    [{row['id']}] {kind} {stamp}: {text}\n".rstrip() + "\n")
            if snippets and row.get("snippet"):
                stream.write(f"        ...{row['snippet']}...\n")

    if not quiet:
        print(f"{len(rows)} annotation match(es).")
        if out_path:
            print(f"Full report: {color(out_path, C_HEADER)}")
        elif not rows:
            print(
                color(
                    "No matches: the annotations_fts index builds with "
                    "Calibre 6+; a library Calibre never indexed has no "
                    "rows to search.",
                    C_DIM,
                )
            )
    return 0


def run_annotations_discovery(
    db: CalibreDB,
    which: str,
    output: str | None = None,
    *,
    fmt: str | None = None,
    quiet: bool = False,
) -> int:
    """The ``--list-users``/``--list-types``/``--list-styles`` discovery
    dumps. Library-shape reads over the annotation table (like --trash,
    ``--restrict`` does not scope them); the JSON payloads carry exactly
    what ``calibredb annotations`` lists."""
    if fmt is not None and fmt != "json":
        print(
            f"ERROR: --list-{which} supports --format json only.",
            file=sys.stderr,
        )
        return 2
    if which == "users":
        rows = [
            {"user_type": utype, "user": name}
            for utype, name in db.get_annotation_users()
        ]
        header = "Annotation users"
    elif which == "types":
        rows = [{"type": t} for t in db.get_annotation_types()]
        header = "Annotation types"
    else:
        rows = list(db.get_annotation_styles())
        header = "Highlight styles"
    if fmt == "json":
        emit_json(
            rows,
            output,
            db.db_path,
            quiet=quiet,
            status=f"Exported {len(rows)} {which} entries to: {{dest}}",
            indent=2,
            ensure_ascii=False,
        )
        return 0
    with open_output(output, db.db_path) as (stream, _out_path):
        stream.write(f"{header} ({len(rows)}):\n")
        for row in rows:
            stream.write(f"  {json.dumps(row, ensure_ascii=False)}\n")
    if not quiet:
        print(f"{len(rows)} {which} entr{'y' if len(rows) == 1 else 'ies'}.")
    return 0
