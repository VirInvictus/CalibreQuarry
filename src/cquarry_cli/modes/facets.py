"""Browse facets (``--facets``) and tag-browser categories (``--categories``).

Exposes ``cquarry``'s ``facet_counts_for_ids()`` and ``get_categories()``
(including ``cquarry >= 1.32.0``'s ``sort='name'|'popularity'|'rating'``),
composing cleanly with ``--restrict``, ``--format json|csv``, and ``--output``.
"""

from __future__ import annotations

import csv
import sys

from cquarry.db import CalibreDB

from cquarry_cli.modes.common import emit_json
from cquarry_cli.output import open_output
from cquarry_cli.restrict import RestrictedView, evaluate_search
from cquarry_cli.style import C_DIM, C_HEADER, C_TITLE, color


def show_facets(
    db: CalibreDB,
    query: str = "",
    *,
    locations: list[str] | None = None,
    fmt: str | None = None,
    output: str | None = None,
    quiet: bool = False,
) -> int:
    """Compute per-field facet counts over ``query`` (or the active universe)."""
    from cquarry.search import ParseException

    if query and query.strip():
        try:
            ids = evaluate_search(db, query)
        except (ParseException, ValueError) as e:
            print(f"ERROR: could not parse the facet query: {e}", file=sys.stderr)
            return 1
    else:
        ids = db.all_ids()

    try:
        counts = db.facet_counts_for_ids(ids, locations=locations or None)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    if fmt == "json":
        payload = {
            "query": query or "",
            "matched_books": len(ids),
            "facets": {
                loc: [{"value": val, "count": cnt} for val, cnt in entries]
                for loc, entries in counts.items()
            },
        }
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return 0

    if fmt == "csv":
        with open_output(output, db.db_path) as (stream, out_path):
            writer = csv.writer(stream)
            writer.writerow(["location", "value", "count"])
            for loc, entries in counts.items():
                for val, cnt in entries:
                    writer.writerow([loc, val, cnt])
        if not quiet and out_path:
            print(f"Exported facets to: {out_path}")
        return 0

    with open_output(output, db.db_path) as (stream, out_path):
        styled = out_path is None
        if not quiet:
            scope = f" for {query!r}" if query and query.strip() else ""
            header = f"=== Facets{scope} ({len(ids)} books) ==="
            stream.write((color(header, C_TITLE) if styled else header) + "\n\n")
        if not counts or all(not entries for entries in counts.values()):
            stream.write("No facet values found for the matched set.\n")
        else:
            for loc, entries in counts.items():
                if not entries:
                    continue
                heading = f"{loc} ({len(entries)}):"
                stream.write((color(heading, C_HEADER) if styled else heading) + "\n")
                for val, cnt in entries:
                    stream.write(f"  {val}: {cnt}\n")
                stream.write("\n")
    if not quiet and out_path:
        print(f"Exported facets to: {out_path}")
    return 0


def show_categories(
    db: CalibreDB,
    *,
    sort: str = "name",
    fmt: str | None = None,
    output: str | None = None,
    quiet: bool = False,
) -> int:
    """Render tag-browser categories over the library (or ``--restrict`` view)."""
    book_ids = sorted(db.all_ids()) if isinstance(db, RestrictedView) else None
    try:
        cats = db.get_categories(book_ids=book_ids, sort=sort)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    if fmt == "json":
        payload = {
            category: [
                {
                    "id": node.get("id"),
                    "name": node.get("name"),
                    "sort": node.get("sort"),
                    "count": node.get("count"),
                    "avg_rating": node.get("avg_rating"),
                    "id_set": sorted(node.get("id_set") or ()),
                    "search_expression": node.get("search_expression"),
                }
                for node in nodes
            ]
            for category, nodes in cats.items()
        }
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return 0

    if fmt == "csv":
        with open_output(output, db.db_path) as (stream, out_path):
            writer = csv.writer(stream)
            writer.writerow(
                ["category", "name", "count", "avg_rating", "search_expression"]
            )
            for category, nodes in cats.items():
                for node in nodes:
                    avg = node.get("avg_rating")
                    writer.writerow(
                        [
                            category,
                            node.get("name", ""),
                            node.get("count", 0),
                            f"{avg:.2f}" if avg is not None else "",
                            node.get("search_expression", ""),
                        ]
                    )
        if not quiet and out_path:
            print(f"Exported categories to: {out_path}")
        return 0

    with open_output(output, db.db_path) as (stream, out_path):
        styled = out_path is None
        if not quiet:
            header = f"=== Tag-Browser Categories ({len(cats)} groups, sort={sort}) ==="
            stream.write((color(header, C_TITLE) if styled else header) + "\n\n")
        if not cats or all(not nodes for nodes in cats.values()):
            stream.write("No categories found.\n")
        else:
            for category, nodes in cats.items():
                if not nodes:
                    continue
                heading = f"{category} ({len(nodes)}):"
                stream.write((color(heading, C_HEADER) if styled else heading) + "\n")
                for node in nodes:
                    avg = node.get("avg_rating")
                    avg_note = f"  avg {avg:.1f}*" if avg is not None else ""
                    expr = node.get("search_expression") or ""
                    expr_note = (
                        color(f"  [{expr}]", C_DIM)
                        if (styled and expr)
                        else (f"  [{expr}]" if expr else "")
                    )
                    stream.write(
                        f"  {node['name']} ({node['count']}){avg_note}{expr_note}\n"
                    )
                stream.write("\n")
    if not quiet and out_path:
        print(f"Exported categories to: {out_path}")
    return 0
