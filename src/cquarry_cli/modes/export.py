import csv
import json
import sys
from collections.abc import Sequence

from cquarry.db import CalibreDB
from cquarry.helpers import normalize_rating, strip_html

from cquarry_cli.restrict import evaluate_search
from cquarry_cli.modes.catalog import write_catalog
from cquarry_cli.modes.common import (
    custom_segments,
    emit_json,
    load_custom_maps,
    load_plugin_map,
    normalize_custom_columns,
)
from cquarry_cli.output import open_output
from cquarry_cli.style import progress_bar

_CSV_FIELDS = [
    "id",
    "title",
    "authors",
    "author_sort",
    "tags",
    "series",
    "series_index",
    "formats",
    "pages",
    "rating",
    "publisher",
    "languages",
    "added",
    "has_cover",
]

#: Selectable through ``--search --fields`` but never in a default shape:
#: the stored comments payload can be large, so it is read only on request
#: (issue #235). JSON and CSV carry the stored HTML; the text listing
#: carries plain text.
_OPT_IN_FIELDS = ("comments",)


def _custom_display(value):
    """Multi-valued custom columns are native lists since cquarry 1.16;
    CSV and text output re-join them with the historical comma form."""
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return value


def _book_to_dict(
    b,
    custom_maps,
    show_custom,
    author_details=False,
    plugin_data=None,
    plugin_map=None,
    comments_map=None,
) -> dict:
    d = {
        "id": b["id"],
        "title": b["title"],
        "authors": b["authors"],
        "author_sort": b["author_sort"],
        "tags": b["tags"],
        "series": b["series"],
        "series_index": b["series_index"],
        "formats": b["formats"],
        "pages": b.get("pages"),
        "rating": normalize_rating(b["rating"]),
        "publisher": b["publisher"],
        "languages": b["languages"],
        "added": (b["timestamp"] or "")[:10],
        "has_cover": bool(b["has_cover"]),
    }
    if author_details:
        d["author_sorts"] = list(b.get("author_sorts") or [])
        d["author_links"] = list(b.get("author_links") or [])
    if plugin_data and plugin_map is not None and b["id"] in plugin_map:
        d[plugin_data] = plugin_map[b["id"]]
    for column in normalize_custom_columns(show_custom):
        d[column] = (custom_maps.get(column) or {}).get(b["id"])
    if comments_map is not None:
        d["comments"] = comments_map.get(b["id"], "")
    return d


def _serialize(
    books,
    stream,
    fmt,
    custom_maps,
    show_custom,
    author_details=False,
    plugin_data=None,
    plugin_map=None,
    *,
    fields: list[str] | None = None,
    quiet: bool = True,
    comments_map: dict[int, str] | None = None,
) -> bool:
    """Write books to a stream as json/csv/ai. Returns False for unknown fmt.

    JSON records stream one book dict at a time through JSONEncoder rather
    than materializing a duplicate full-library list in RAM (#100); the
    rendered bytes match ``json.dump([...], indent=2, ensure_ascii=False)``.
    ``custom_maps`` is ``{column: {book_id: value}}`` for every requested
    ``--show-custom`` column. ``comments_map`` (``{book_id: html}``, one
    bulk read) is consulted only when ``fields`` selects ``comments``.
    """
    columns = normalize_custom_columns(show_custom)
    with_comments = bool(fields and "comments" in fields)
    if fmt == "json":
        encoder = json.JSONEncoder(indent=2, ensure_ascii=False)
        stream.write("[")
        first = True
        with progress_bar(len(books), "Exporting JSON", quiet=quiet) as bar:
            for b in books:
                if not first:
                    stream.write(",")
                first = False
                rec = _book_to_dict(
                    b,
                    custom_maps,
                    show_custom,
                    author_details,
                    plugin_data,
                    plugin_map,
                    comments_map if with_comments else None,
                )
                if fields is not None:
                    rec = {k: rec.get(k) for k in fields}
                encoded = encoder.encode(rec)
                stream.write("\n  " + encoded.replace("\n", "\n  "))
                bar.update(1)
        if not first:
            stream.write("\n")
        stream.write("]\n")
    elif fmt == "csv":
        if fields is not None:
            fieldnames = list(fields)
        else:
            fieldnames = list(_CSV_FIELDS)
            if author_details:
                fieldnames += ["author_sorts", "author_links"]
            fieldnames += columns
            if plugin_data and plugin_map is not None:
                fieldnames.append(plugin_data)
        w = csv.DictWriter(stream, fieldnames=fieldnames)
        w.writeheader()
        with progress_bar(len(books), "Exporting CSV", quiet=quiet) as bar:
            for b in books:
                stars = normalize_rating(b["rating"])
                row = {
                    "id": b["id"],
                    "title": b["title"],
                    "authors": ", ".join(b["authors"]),
                    "author_sort": b["author_sort"] or "",
                    "tags": ", ".join(b["tags"]),
                    "series": b["series"] or "",
                    "series_index": b["series_index"]
                    if b["series_index"] is not None
                    else "",
                    "formats": ", ".join(b["formats"]),
                    "pages": b.get("pages") if b.get("pages") is not None else "",
                    "rating": stars if stars is not None else "",
                    "publisher": b["publisher"] or "",
                    "languages": ", ".join(b["languages"]),
                    "added": (b["timestamp"] or "")[:10],
                    "has_cover": b["has_cover"],
                }
                if author_details:
                    row["author_sorts"] = "; ".join(
                        s for s in (b.get("author_sorts") or []) if s
                    )
                    row["author_links"] = "; ".join(
                        u for u in (b.get("author_links") or []) if u
                    )
                for column in columns:
                    row[column] = _custom_display(
                        (custom_maps.get(column) or {}).get(b["id"], "")
                    )
                if plugin_data and plugin_map is not None:
                    row[plugin_data] = plugin_map.get(b["id"], "")
                if with_comments:
                    row["comments"] = (comments_map or {}).get(b["id"], "")
                if fields is not None:
                    row = {k: row.get(k, "") for k in fieldnames}
                w.writerow(row)
                bar.update(1)
    elif fmt == "ai":
        with progress_bar(len(books), "Exporting AI", quiet=quiet) as bar:
            for b in books:
                line = []
                if b["title"]:
                    line.append(b["title"])
                if b["author_sort"]:
                    line.append(f"by {b['author_sort']}")
                if b["series"]:
                    idx = (
                        f" #{b['series_index']}"
                        if b["series_index"] is not None
                        else ""
                    )
                    line.append(f"({b['series']}{idx})")
                if b.get("pages"):
                    line.append(f"{b['pages']}p")
                if b["tags"]:
                    line.append(f"[{', '.join(b['tags'])}]")
                stars = normalize_rating(b["rating"])
                if stars is not None:
                    line.append(f"{stars}/5")
                for column in columns:
                    val = _custom_display((custom_maps.get(column) or {}).get(b["id"]))
                    if val:
                        line.append(f"<{column}: {val}>")
                stream.write(" ".join(line) + "\n")
                bar.update(1)
    else:
        return False
    return True


def run_export(
    db: CalibreDB,
    output: str,
    fmt: str = "json",
    *,
    show_custom: str | Sequence[str] | None = None,
    author_details: bool = False,
    quiet: bool = False,
) -> int:
    """Export full library to JSON, CSV, or AI-readable format."""
    books = db.get_all_books()
    custom_maps = load_custom_maps(db, normalize_custom_columns(show_custom))
    if custom_maps is None:
        return 1

    if fmt not in ("json", "csv", "ai"):
        print(f"Unknown format: {fmt}. Use 'json', 'csv', or 'ai'.", file=sys.stderr)
        return 2

    with open_output(output, db.db_path) as (stream, out_path):
        _serialize(
            books,
            stream,
            fmt,
            custom_maps,
            show_custom,
            author_details,
            quiet=quiet or out_path is None,
        )

    if not quiet:
        dest = out_path or "stdout"
        print(
            f"Exported {len(books)} books to: {dest}",
            file=sys.stdout if out_path else sys.stderr,
        )
    return 0


def _parse_search_fields(
    raw: str | None,
    *,
    show_custom: str | Sequence[str] | None = None,
    plugin_data: str | None = None,
    author_details: bool = False,
) -> list[str] | None:
    if not raw:
        return None
    fields = [f.strip() for f in raw.split(",") if f.strip()]
    if not fields:
        raise ValueError("--fields requires at least one field name")
    allowed = set(_CSV_FIELDS) | set(_OPT_IN_FIELDS)
    if author_details:
        allowed.update({"author_sorts", "author_links"})
    allowed.update(normalize_custom_columns(show_custom))
    if plugin_data:
        allowed.add(plugin_data)
    bad = [f for f in fields if f not in allowed]
    if bad:
        raise ValueError(
            f"unknown --fields entry: {', '.join(bad)} "
            f"(available: {', '.join(sorted(allowed))})"
        )
    return list(dict.fromkeys(fields))


def run_search_export(
    db: CalibreDB,
    query: str,
    output: str | None = None,
    *,
    fmt: str | None = None,
    show_custom: str | Sequence[str] | None = None,
    plugin_data: str | None = None,
    author_details: bool = False,
    sort_by: str | None = None,
    desc: bool = False,
    limit: int | None = None,
    offset: int = 0,
    fields: str | None = None,
    count_only: bool = False,
    ids_only: bool = False,
    quiet: bool = False,
    show_id: bool = False,
) -> int:
    """Evaluate a search query and write matching books.

    Supports ``calibredb list`` parity modifiers (#104): ``sort_by``/``desc``
    and ``offset``/``limit`` via ``db.list_books()``, field projection via
    ``fields``, ``count_only``, and pipe-friendly ``ids_only``. ``comments``
    is an opt-in ``--fields`` entry (issue #235): one bulk read of the
    comments table, stored HTML in JSON and CSV, plain text in the listing.
    """
    from cquarry.search import ParseException

    if count_only and ids_only:
        print("ERROR: --count and --ids-only are mutually exclusive.", file=sys.stderr)
        return 2
    if (count_only or ids_only) and fmt not in (None, "json"):
        print(
            "ERROR: --count and --ids-only support --format json only.", file=sys.stderr
        )
        return 2
    if fields is not None and (fmt in ("ai", "md") or count_only or ids_only):
        print(
            "ERROR: --fields needs a search format that supports field selection.",
            file=sys.stderr,
        )
        return 2
    if limit is not None and limit < 0:
        print(f"ERROR: --limit must be >= 0, got {limit}.", file=sys.stderr)
        return 2
    if offset < 0:
        print(f"ERROR: --offset must be >= 0, got {offset}.", file=sys.stderr)
        return 2
    try:
        selected_fields = _parse_search_fields(
            fields,
            show_custom=show_custom,
            plugin_data=plugin_data,
            author_details=author_details,
        )
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    try:
        matching_ids = evaluate_search(db, query)
    except ParseException as e:
        print(f"ERROR: could not parse the search query: {e}", file=sys.stderr)
        return 1

    if count_only:
        if fmt == "json":
            emit_json(
                {"query": query, "count": len(matching_ids)},
                output,
                db.db_path,
                quiet=quiet,
                indent=2,
            )
            return 0
        with open_output(output, db.db_path) as (stream, _out_path):
            stream.write(f"{len(matching_ids)}\n")
        return 0

    if not matching_ids:
        # Validate columns before opening a destination, even for a header-only CSV.
        custom_maps = load_custom_maps(db, normalize_custom_columns(show_custom))
        if custom_maps is None:
            return 1
        if fmt == "json":
            emit_json([], output, db.db_path, quiet=quiet, indent=2)
        elif fmt == "csv" or output:
            with open_output(output, db.db_path) as (stream, _):
                if fmt == "csv":
                    _serialize(
                        [],
                        stream,
                        fmt,
                        custom_maps,
                        show_custom,
                        author_details,
                        plugin_data,
                        {},
                        fields=selected_fields,
                    )
        if ids_only:
            return 0
        if not quiet:
            print(f"No books matched the query: '{query}'.", file=sys.stderr)
        return 0

    # Use cquarry's list_books() whenever sorting/pagination/ids_only is requested;
    # keep legacy get_all_books() order when none of those modifiers are set.
    if sort_by or desc or limit is not None or offset or ids_only:
        sort_keys: str | list[str]
        if sort_by:
            parsed = [s.strip() for s in sort_by.split(",") if s.strip()]
            sort_keys = parsed[0] if len(parsed) == 1 else parsed
        else:
            sort_keys = "id" if ids_only else "sort"
        try:
            books = db.list_books(
                ids=sorted(matching_ids),
                sort=sort_keys,
                descending=desc,
                offset=offset,
                limit=limit,
            )
        except ValueError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 2
    else:
        books = [b for b in db.get_all_books() if b["id"] in matching_ids]

    if ids_only:
        id_list = [b["id"] for b in books]
        if fmt == "json":
            emit_json(id_list, output, db.db_path, quiet=quiet, indent=2)
            return 0
        with open_output(output, db.db_path) as (stream, _out_path):
            for bid in id_list:
                stream.write(f"{bid}\n")
        return 0

    if fmt == "md":
        return write_catalog(
            db,
            output,
            selected_books=books,
            show_id=show_id,
            preserve_order=bool(sort_by or desc),
            show_custom=show_custom,
            plugin_data=plugin_data,
            author_details=author_details,
            fmt="md",
            quiet=quiet,
            scope_note=f"search: {query}",
        )

    columns = normalize_custom_columns(show_custom)
    comments_map = (
        db.get_comments() if selected_fields and "comments" in selected_fields else None
    )
    custom_maps = load_custom_maps(db, columns)
    if custom_maps is None:
        return 1
    plugin_map = load_plugin_map(db, plugin_data)

    if fmt is not None and fmt not in ("json", "csv", "ai"):
        print(
            f"Unknown format: {fmt}. Use 'json', 'csv', 'ai', or 'md'.", file=sys.stderr
        )
        return 2

    with open_output(output, db.db_path) as (stream, out_path):
        if fmt in ("json", "csv", "ai"):
            _serialize(
                books,
                stream,
                fmt,
                custom_maps,
                show_custom,
                author_details,
                plugin_data,
                plugin_map,
                fields=selected_fields,
                comments_map=comments_map,
            )
        else:
            # #301: --show-id prefixes the text listing like --recent
            # (#234/#278); JSON, CSV, and ids-only already carry ids.
            for b in books:
                id_str = f"[{b['id']}] " if show_id else ""
                if selected_fields is not None:
                    rec = _book_to_dict(
                        b,
                        custom_maps,
                        show_custom,
                        author_details,
                        plugin_data,
                        plugin_map,
                        comments_map,
                    )
                    parts = []
                    for field_name in selected_fields:
                        val = rec.get(field_name)
                        if field_name == "comments":
                            # Stored HTML: the listing carries one line of
                            # plain text; JSON and CSV carry the payload.
                            val = " ".join(strip_html(val).split())
                        else:
                            val = _custom_display(val)
                        parts.append(f"{field_name}={val if val is not None else ''}")
                    stream.write("  * " + id_str + " | ".join(parts) + "\n")
                    continue
                author = b["author_sort"] or "Unknown"
                title = b["title"] or "Untitled"
                custom_str = custom_segments(custom_maps, columns, b["id"])
                plugin_str = ""
                if plugin_data and b["id"] in plugin_map:
                    plugin_str = f" <{plugin_data}: {plugin_map[b['id']]}>"
                stream.write(
                    f"  * {id_str}{title} - {author}{custom_str}{plugin_str}\n"
                )

    if not quiet:
        if out_path:
            print(f"Exported {len(books)} matches to: {out_path}")
        else:
            print(f"\n{len(books)} matches.", file=sys.stderr)
    return 0


# The one user parser (#277): the definition lives beside the annotation
# request resolver; this alias keeps the historical import path working.
from cquarry_cli.modes.annotations import (  # noqa: E402
    parse_annotation_user as _parse_annotation_user,
)


def _parse_annotation_style(raw: str | None) -> dict[str, str] | None:
    """Parse ``--style`` as ``key=val[,key=val]`` or bare highlight color name."""
    if not raw:
        return None
    text = raw.strip()
    if not text:
        return None
    if "=" not in text:
        return {"which": text}
    out: dict[str, str] = {}
    for token in text.split(","):
        token = token.strip()
        if not token:
            continue
        if "=" not in token:
            raise ValueError(
                f"invalid --style entry {token!r}; use key=value pairs or a bare color name"
            )
        k, _, v = token.partition("=")
        out[k.strip()] = v.strip()
    return out or None


def _render_filtered_annotations(payload: list[dict], *, as_markdown: bool) -> str:
    """Render filtered annotation rows as Markdown or plain text."""
    lines: list[str] = []
    for entry in payload:
        title = entry.get("title") or f"Book {entry['book_id']}"
        if as_markdown:
            lines.append(f"# {title} (ID {entry['book_id']})")
        else:
            lines.append(f"{title} (ID {entry['book_id']})")
            lines.append("=" * len(lines[-1]))
        lines.append("")
        for row in entry["annotations"]:
            kind = row.get("kind") or row.get("annot_type") or "annotation"
            ts = (str(row.get("timestamp") or ""))[:10]
            data = row.get("annot_data")
            if isinstance(data, dict):
                text = (
                    data.get("highlighted_text")
                    or data.get("text")
                    or data.get("title")
                    or ""
                )
                note = data.get("notes") or data.get("note") or ""
            else:
                text = (
                    row.get("text") or row.get("title") or (str(data) if data else "")
                )
                note = row.get("notes") or ""
            prefix = f"[{ts}] {kind}" if ts else kind
            if as_markdown:
                lines.append(f"- **{prefix}**: {text}".rstrip())
                if note:
                    lines.append(f"  > {note}")
            else:
                lines.append(f"  {prefix}: {text}".rstrip())
                if note:
                    lines.append(f"    Note: {note}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def run_annotations_export(
    db: CalibreDB,
    book_id: int | None,
    output: str | None = None,
    *,
    user: str | None = None,
    kind: str | None = None,
    style: str | None = None,
    sort_by_cfi: bool = False,
    user_type: str | None = None,
    matching_ids: set[int] | None = None,
    collection: bool = False,
    discovery: str | None = None,
    fmt: str | None = None,
    quiet: bool = False,
) -> int:
    """Dump e-reader highlights/bookmarks/notes as JSON, Markdown, or plain text.

    Composes ``get_annotations_filtered()``, ``get_annotations(sort_by_cfi=...)``,
    and ``export_annotations_markdown()`` (#104). Default ``fmt`` remains JSON
    so existing callers stay byte-identical. Issue #188 adds the discovery
    dumps (``--list-users``/``-types``/``-styles``, library-shape), the
    collection-v1 JSON export (``--collection``, one explicit book: the
    schema describes a single source book), the explicit ``--user-type``
    filter, and ``--search`` book scoping through ``matching_ids``.
    """
    if discovery is not None:
        from cquarry_cli.modes.annotations import run_annotations_discovery

        return run_annotations_discovery(db, discovery, output, fmt=fmt, quiet=quiet)

    out_fmt = fmt or "json"
    if out_fmt not in ("json", "md", "text"):
        print(
            f"ERROR: --export-annotations supports --format json/md/text only (got {out_fmt!r}).",
            file=sys.stderr,
        )
        return 2
    if collection and out_fmt != "json":
        print(
            "ERROR: --collection exports the calibre_annotation_collection v1 "
            "JSON schema; drop --format or use --format json.",
            file=sys.stderr,
        )
        return 2
    if collection and book_id is None:
        print(
            "ERROR: --collection describes ONE source book: give --id BOOK_ID.",
            file=sys.stderr,
        )
        return 2

    parsed_user_type, user_name = _parse_annotation_user(user)
    if (
        user_type is not None
        and parsed_user_type is not None
        and user_type != parsed_user_type
    ):
        print(
            f"ERROR: --user-type {user_type} disagrees with the type prefix "
            f"in --user ({parsed_user_type}:{user_name}).",
            file=sys.stderr,
        )
        return 2
    effective_user_type = user_type or parsed_user_type
    try:
        style_dict = _parse_annotation_style(style)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    scope_ids = sorted(matching_ids) if matching_ids is not None else None
    if collection and style_dict is not None:
        # The engine's collection exporter has no style dimension; a
        # silently-dropped --style would export more rows than asked.
        print(
            "ERROR: --collection does not compose with --style (the "
            "collection exporter has no style dimension).",
            file=sys.stderr,
        )
        return 2
    if collection:
        # The engine's exporter owns the fidelity: entries build from the
        # stored annot_data (the ISO timestamp the schema requires, never
        # the epoch column), tombstones never enter, and only live
        # bookmark/highlight rows do. The host adds the one policy the
        # exporter does not enforce: the schema's user vocabulary is
        # local/web (or absent), so other device user types skip exactly
        # the way the import validator would refuse them.
        #
        # The --search book scope intersects the explicit --id (#272):
        # an expression that excludes the named book selects nothing, so
        # the envelope carries an empty annotation list instead of the
        # excluded book's rows.
        collection_ids = [book_id] if scope_ids is None or book_id in scope_ids else []
        payload = db.export_annotations_collection(
            book_ids=collection_ids,
            user_type=effective_user_type,
            user=user_name,
            annotation_type=kind,
        )
        payload["annotations"] = [
            entry
            for entry in payload["annotations"]
            if entry.get("user_type") is None
            or entry.get("user_type") in ("local", "web")
        ]
        out_path = emit_json(
            payload,
            output,
            db.db_path,
            quiet=True,
            indent=2,
            ensure_ascii=True,
            default=str,
        )
        if not quiet:
            count = len(payload["annotations"])
            if out_path:
                print(f"Collection exported ({count} annotations) to: {out_path}")
            else:
                print(f"{count} annotations in the collection.", file=sys.stderr)
        return 0

    filtered = any(
        x is not None for x in (effective_user_type, user_name, kind, style_dict)
    )
    if filtered:
        annotations = db.get_annotations_filtered(
            book_id=book_id,
            user_type=effective_user_type,
            user=user_name,
            kind=kind,
            style=style_dict,
            book_ids=scope_ids,
        )
        if sort_by_cfi:
            # Align filtered rows with CFI reading order from get_annotations().
            cfi_rows = db.get_annotations(book_id, sort_by_cfi=True, book_ids=scope_ids)
            order = {
                (r.get("book"), r.get("annot_id")): idx
                for idx, r in enumerate(cfi_rows)
            }
            annotations.sort(
                key=lambda r: order.get((r.get("book"), r.get("annot_id")), len(order))
            )
    else:
        annotations = db.get_annotations(
            book_id, sort_by_cfi=sort_by_cfi, book_ids=scope_ids
        )

    if not annotations:
        scope = f"book {book_id}" if book_id is not None else "the library"
        if out_fmt == "json":
            emit_json([], output, db.db_path, quiet=quiet)
        elif output:
            with open_output(output, db.db_path):
                pass
        if not quiet:
            print(f"No annotations found for {scope}.", file=sys.stderr)
        return 0

    by_book: dict[int, dict] = {}
    from cquarry_cli.modes.annotations import _titles_for_books

    titles = _titles_for_books(db, {row["book"] for row in annotations})
    for row in annotations:
        entry = by_book.setdefault(
            row["book"],
            {
                "book_id": row["book"],
                "title": (titles.get(row["book"], {}) or {}).get("title", ""),
                "annotations": [],
            },
        )
        entry["annotations"].append(row)

    payload = list(by_book.values())

    if out_fmt in ("md", "text"):
        as_markdown = out_fmt == "md"
        if kind is None and style_dict is None:
            chunks = []
            for entry in payload:
                rendered = db.export_annotations_markdown(
                    entry["book_id"],
                    as_markdown=as_markdown,
                    # The effective type, not the raw option (#272): a
                    # --user TYPE:NAME filter must reach the re-read, or
                    # the renderer re-includes rows the JSON excluded.
                    user_type=effective_user_type,
                    user=user_name,
                )
                if rendered.strip():
                    if len(payload) > 1:
                        heading = (
                            f"# {entry['title']}\n\n"
                            if as_markdown
                            else f"=== {entry['title']} ===\n\n"
                        )
                        chunks.append(heading + rendered.strip())
                    else:
                        chunks.append(rendered.strip())
            text = "\n\n".join(chunks) + "\n" if chunks else ""
        else:
            text = _render_filtered_annotations(payload, as_markdown=as_markdown)
        with open_output(output, db.db_path) as (stream, out_path):
            stream.write(text)
    else:
        out_path = emit_json(
            payload,
            output,
            db.db_path,
            quiet=True,
            indent=2,
            ensure_ascii=True,
            default=str,
        )

    total = sum(len(e["annotations"]) for e in payload)
    if not quiet:
        if out_path:
            print(
                f"Exported {total} annotations across {len(payload)} books to: {out_path}"
            )
        else:
            print(
                f"{total} annotations across {len(payload)} books.",
                file=sys.stderr,
            )
    return 0
