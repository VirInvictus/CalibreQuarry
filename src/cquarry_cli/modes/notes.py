"""The entity-notes read surface (issue #188): ``--notes``,
``--notes-show``, and ``--notes-search`` over Calibre's
``.calnotes/notes.db`` through the engine's read tier.

Everything here is read-only: the module never imports ``cquarry.write``
or ``writeops``. Notes hang off entity rows (an author, a publisher, a
custom-column item), not books, so the three modes are library-shape:
``--restrict`` refuses them the way it refuses ``--trash``. The plain
render prefers the engine's HTML-to-text export; ``--as-html`` emits the
engine's HTML export, with ``calres://`` attachments inlined as
self-contained data URLs when their resources resolve (#274).
"""

from __future__ import annotations

import sys

from cquarry.db import CalibreDB

from cquarry_cli.modes.common import emit_json
from cquarry_cli.output import open_output
from cquarry_cli.style import C_DIM, C_HEADER, color


def run_notes_list(
    db: CalibreDB,
    colname: str | None,
    output: str | None = None,
    *,
    fmt: str | None = None,
    quiet: bool = False,
) -> int:
    """``--notes [FIELD]``: every entity note, or one field's notes, as
    ``(colname, item, name, ctime, mtime)`` rows sorted by field then
    name. An orphaned note (its entity row was deleted) reports
    ``name: null`` so the cleanup queue stays visible."""
    if fmt is not None and fmt != "json":
        print("ERROR: --notes supports --format json only.", file=sys.stderr)
        return 2
    rows = db.list_entity_notes(colname or None)
    scope = f"field {colname}" if colname else "the library"
    if fmt == "json":
        emit_json(
            rows,
            output,
            db.db_path,
            quiet=quiet,
            status=f"Exported {len(rows)} note(s) to: {{dest}}",
            indent=2,
            ensure_ascii=False,
        )
        return 0
    with open_output(output, db.db_path) as (stream, out_path):
        stream.write(f"Entity Notes: {scope} ({len(rows)})\n")
        for row in rows:
            stamp = (str(row.get("mtime") or ""))[:10]
            name = row.get("name")
            stream.write(
                f"  [{row['colname']}] #{row['item']} "
                f"{name if name is not None else '(orphaned: entity row gone)'}"
                f"{' ' + stamp if stamp else ''}\n"
            )
    if not quiet:
        print(f"{len(rows)} note(s) in {scope}.")
        if out_path:
            print(f"Full report: {color(out_path, C_HEADER)}")
    return 0


def run_notes_show(
    db: CalibreDB,
    colname: str,
    item_id: int,
    output: str | None = None,
    *,
    as_html: bool = False,
    fmt: str | None = None,
    quiet: bool = False,
) -> int:
    """``--notes-show FIELD ITEM_ID``: one note's document. The default
    render is the engine's HTML-to-text export; ``--as-html`` is the
    engine's HTML export — the stored document with its ``calres://``
    attachments inlined as data URLs when the resources resolve (#274),
    the shareable shape phase-3 curation and plugins read. A missing
    note exits 1 with the cause, never an empty success."""
    if fmt is not None:
        print(
            "ERROR: --notes-show does not support --format (plain text, "
            "or --as-html for the HTML export).",
            file=sys.stderr,
        )
        return 2
    try:
        doc = (
            db.export_note_html(colname, item_id)
            if as_html
            else db.export_note_text(colname, item_id)
        )
    except (ValueError, OSError) as e:
        # The engine's typed refusals: a malformed calres:// hash, an
        # out-of-root resource path, a resource file whose bytes drifted
        # from the sidecar.
        print(f"ERROR: could not export the note: {e}", file=sys.stderr)
        return 1
    if doc is None:
        print(
            f"ERROR: no note on {colname} item {item_id} in this library's "
            ".calnotes/notes.db.",
            file=sys.stderr,
        )
        return 1
    with open_output(output, db.db_path) as (stream, out_path):
        stream.write(doc)
        if not doc.endswith("\n"):
            stream.write("\n")
    if not quiet:
        if out_path:
            print(f"Note written to: {color(out_path, C_HEADER)}")
        else:
            print(
                color(
                    f"[{colname}] #{item_id} "
                    f"({'HTML export' if as_html else 'plain text export'})",
                    C_DIM,
                ),
                file=sys.stderr,
            )
    return 0


def run_notes_search(
    db: CalibreDB,
    query: str,
    output: str | None = None,
    *,
    fmt: str | None = None,
    colname: str | None = None,
    snippets: bool = False,
    quiet: bool = False,
) -> int:
    """``--notes-search QUERY``: the engine's case- and accent-folded
    scan over ``notes.searchable_text`` (falling back to stripped
    ``doc``), optionally scoped to one field with ``--field``. Empty
    queries raise in the engine; they are refused here as usage (exit 2)
    before the library opens."""
    if fmt is not None and fmt != "json":
        print("ERROR: --notes-search supports --format json only.", file=sys.stderr)
        return 2
    if not query.strip():
        print("ERROR: --notes-search needs a non-empty query.", file=sys.stderr)
        return 2
    rows = db.search_notes_text(query, colname=colname, snippets=snippets)
    if fmt == "json":
        emit_json(
            rows,
            output,
            db.db_path,
            quiet=quiet,
            status=f"Exported {len(rows)} note match(es) to: {{dest}}",
            indent=2,
            ensure_ascii=False,
        )
        return 0
    with open_output(output, db.db_path) as (stream, out_path):
        stream.write(f"Notes Search: {query!r} ({len(rows)} matches)\n")
        for row in rows:
            name = row.get("name")
            stream.write(
                f"  [{row['colname']}] #{row['item']} "
                f"{name if name is not None else '(orphaned: entity row gone)'}\n"
            )
            if snippets and row.get("snippet"):
                stream.write(f"      ...{row['snippet']}...\n")
    if not quiet:
        print(f"{len(rows)} note match(es).")
        if out_path:
            print(f"Full report: {color(out_path, C_HEADER)}")
    return 0
