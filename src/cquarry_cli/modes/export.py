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
    series_index_value,
)
from cquarry_cli.modes.template import BookTemplate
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
                row = _book_to_dict(
                    b,
                    custom_maps,
                    show_custom,
                    author_details,
                    plugin_data,
                    plugin_map,
                    comments_map if with_comments else None,
                )
                # Text cells: the stored 0/1 flag, and "" for no value.
                row["has_cover"] = b["has_cover"]
                for key in ("author_sorts", "author_links"):
                    if key in row:
                        row[key] = "; ".join(v for v in row[key] if v)
                row = {
                    k: "" if v is None else _custom_display(v) for k, v in row.items()
                }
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
                    index = series_index_value(b["series_index"])
                    idx = f" #{index}" if index is not None else ""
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
    template: BookTemplate | None = None,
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
    if template is not None:
        template.bind(db)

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

    if template is not None:
        with open_output(output, db.db_path) as (stream, _out_path):
            template.write(books, stream)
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
