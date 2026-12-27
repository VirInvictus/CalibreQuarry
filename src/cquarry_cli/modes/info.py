"""Library-level information modes.

``show_info`` renders the library dossier -- identity, virtual libraries
with their expressions, saved searches, @Name user categories, grouped
search terms, news feeds, conversion overrides, sync queues, and the
tag-browser state -- everything cquarry exposes about the library as a
whole. ``show_columns`` lists the custom-column schema.
"""

from cquarry.db import CalibreDB

from cquarry_cli.modes.common import emit_json
from cquarry_cli.style import C_DIM, C_HEADER, color

_LIST_PREVIEW = 6


def _resolve_counts(db: CalibreDB, vls: dict[str, str]) -> dict[str, str]:
    out = {}
    for name in vls:
        try:
            out[name] = f"{len(db.resolve_vl(name))} books"
        except ValueError:
            out[name] = "unresolvable expression"
    return out


def show_info(
    db: CalibreDB,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
) -> None:
    """Print the library-wide dossier."""
    uuid = db.get_library_uuid()
    book_count = db.count_books()
    vls = db.get_virtual_libraries()
    saved = db.get_saved_searches()
    user_cats = db.get_user_categories()
    grouped = db.get_grouped_search_terms()
    feeds = db.get_feeds()
    overrides = db.get_conversion_profiles()
    dirtied = db.get_dirtied_books()
    annot_dirtied = db.get_annotations_dirtied_books()
    state = db.get_tag_browser_state()

    if fmt == "json":
        vl_entries = {}
        for name in sorted(vls):
            try:
                vl_entries[name] = {
                    "expression": vls[name],
                    "book_count": len(db.resolve_vl(name)),
                }
            except ValueError as e:
                vl_entries[name] = {
                    "expression": vls[name],
                    "book_count": None,
                    "error": str(e),
                }
        payload = {
            "database": db.db_path,
            "uuid": uuid,
            "books": book_count,
            "virtual_libraries": vl_entries,
            "saved_searches": saved,
            "user_categories": user_cats,
            "grouped_search_terms": grouped,
            "feeds": feeds,
            "conversion_overrides": overrides,
            "sync_queues": {
                "metadata_dirtied": dirtied,
                "annotations_dirtied": annot_dirtied,
            },
            "tag_browser": state,
        }
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return

    if not quiet:
        print(color("=== Library Information ===", C_HEADER))
        print()

    # Identity
    print(color("Identity:", C_HEADER))
    print(f"  database: {db.db_path}")
    print(f"  uuid: {uuid or '?'}")
    print(f"  books: {book_count}")

    # Virtual libraries (wings) with their defining expressions
    print(color(f"\nVirtual libraries ({len(vls)}):", C_HEADER))
    counts = _resolve_counts(db, vls)
    for name in sorted(vls):
        print(f"  {name} [{counts[name]}]")
        print(color(f"    {vls[name]}", C_DIM))

    # Saved searches
    print(color(f"\nSaved searches ({len(saved)}):", C_HEADER))
    for name in sorted(saved):
        print(f"  {name}")
        print(color(f"    {saved[name]}", C_DIM))

    # @Name user categories (searchable via @Name:query)
    print(color(f"\nUser categories ({len(user_cats)}):", C_HEADER))
    for name in sorted(user_cats):
        members = user_cats[name] or []
        names = [str(m[0] if isinstance(m, (list, tuple)) else m) for m in members]
        preview = ", ".join(names[:_LIST_PREVIEW])
        more = f" … +{len(names) - _LIST_PREVIEW}" if len(names) > _LIST_PREVIEW else ""
        print(f"  @{name}: {len(names)} members; {preview}{more}")

    # Grouped search terms (GroupName:query expansion)
    print(color(f"\nGrouped search terms ({len(grouped)}):", C_HEADER))
    for name in sorted(grouped):
        print(f"  {name}: {', '.join(grouped[name])}")

    # News feeds
    print(color(f"\nNews feeds ({len(feeds)}):", C_HEADER))
    for feed in feeds:
        script = feed.get("script") or ""
        script_note = f" ({script})" if script else ""
        print(f"  {feed.get('title') or feed.get('id')}{script_note}")
    if not feeds:
        print(color("  (none registered)", C_DIM))

    # Conversion overrides
    print(color(f"\nConversion overrides ({len(overrides)}):", C_HEADER))
    for row in overrides[:_LIST_PREVIEW]:
        print(f"  book {row['book']} ({row['format']})")
    if len(overrides) > _LIST_PREVIEW:
        print(color(f"  … +{len(overrides) - _LIST_PREVIEW} more", C_DIM))
    if not overrides:
        print(color("  (none)", C_DIM))

    # Sync queues Calibre will consume on its next startup
    print(color("\nSync queues:", C_HEADER))
    print(f"  metadata_dirtied (OPF resync): {len(dirtied)} book(s)")
    if dirtied:
        preview = ", ".join(str(b) for b in dirtied[:20])
        more = " …" if len(dirtied) > 20 else ""
        print(color(f"    ids: {preview}{more}", C_DIM))
    print(f"  annotations_dirtied: {len(annot_dirtied)} book(s)")
    if annot_dirtied:
        preview = ", ".join(str(b) for b in annot_dirtied[:20])
        more = " …" if len(annot_dirtied) > 20 else ""
        print(color(f"    ids: {preview}{more}", C_DIM))

    # Tag-browser layout mirrors
    hidden = state.get("hidden") or []
    order = state.get("order") or []
    print(color("\nTag browser:", C_HEADER))
    print(f"  ordered categories: {len(order)}, hidden: {len(hidden)}")
    if hidden:
        print(color(f"    hidden: {', '.join(str(h) for h in hidden)}", C_DIM))


#: Every built-in field: its type, whether ``--sort-by`` takes it, its name in
#: ``--fields`` when it has one there, and the other names a search accepts.
#: tests/test_fields.py runs each row against the engine.
BUILTIN_FIELDS: tuple[tuple[str, str, bool, str | None, tuple[str, ...]], ...] = (
    ("id", "int", True, "id", ()),
    ("title", "text", True, "title", ()),
    ("title_sort", "text", True, None, ()),
    ("authors", "names", True, "authors", ("author",)),
    ("author_sort", "text", True, "author_sort", ()),
    ("series", "text", True, "series", ()),
    ("series_index", "float", True, "series_index", ()),
    ("series_sort", "text", False, None, ()),
    ("tags", "names", True, "tags", ("tag",)),
    ("formats", "names", True, "formats", ("format",)),
    ("languages", "names", True, "languages", ("language", "lang")),
    ("publisher", "text", True, "publisher", ()),
    ("pubdate", "date", True, None, ()),
    ("timestamp", "date", True, "added", ("date",)),
    ("last_modified", "date", True, None, ()),
    ("rating", "rating", True, "rating", ()),
    ("size", "bytes", True, None, ()),
    ("pages", "int", True, "pages", ()),
    ("cover", "bool", True, "has_cover", ()),
    ("comments", "html", True, "comments", ("comment",)),
    ("identifiers", "identifiers", True, None, ("identifier", "isbn")),
    ("uuid", "text", True, None, ()),
    ("annotations", "text", False, None, ()),
    ("vl", "library name", False, None, ()),
    ("all", "text", False, None, ()),
)


def _show_all_fields(db: CalibreDB, cols: dict, *, quiet, fmt, output) -> None:
    rows = [
        {
            "name": name,
            "datatype": kind,
            "builtin": True,
            "searchable": True,
            "sortable": sortable,
            "fields_name": shown,
            "search_aliases": list(aliases),
        }
        for name, kind, sortable, shown, aliases in BUILTIN_FIELDS
    ]
    for name in sorted(cols, key=str.lower):
        label = f"#{cols[name]['label']}"
        rows.append(
            {
                "name": label,
                "datatype": cols[name]["datatype"],
                "builtin": False,
                "searchable": True,
                "sortable": True,
                "fields_name": label,
                "search_aliases": [],
                "column": {"name": name, **cols[name]},
            }
        )
    if fmt == "json":
        emit_json(rows, output, db.db_path, quiet=quiet, indent=2)
        return
    if not quiet:
        print(color(f"=== Fields ({len(rows)}) ===", C_HEADER))
        print()
    head = ("search", "type", "--sort-by", "--fields", "also searched as")
    table = [
        (
            f"{row['name']}:",
            row["datatype"],
            "yes" if row["sortable"] else "-",
            row["fields_name"] or "-",
            ", ".join(f"{alias}:" for alias in row["search_aliases"]),
        )
        for row in rows
    ]
    widths = [max(len(line[i]) for line in (head, *table)) for i in range(4)]
    for line in (head, *table):
        cells = [f"{cell:<{width}}" for cell, width in zip(line, widths, strict=False)]
        print("  " + "  ".join([*cells, line[4]]).rstrip())
    if not quiet:
        print()
        print("  A #column in --fields also needs --show-custom with its name.")


def show_columns(
    db: CalibreDB,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
    all_fields: bool = False,
) -> None:
    """List the custom-column schema with editability and enum values;
    ``all_fields`` puts the built-in fields first."""
    cols = db.get_custom_columns()
    if all_fields:
        _show_all_fields(db, cols, quiet=quiet, fmt=fmt, output=output)
        return
    if fmt == "json":
        payload = [{"name": name, **cols[name]} for name in sorted(cols, key=str.lower)]
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return
    if not cols:
        print("No custom columns defined in this library.")
        return

    if not quiet:
        print(color(f"=== Custom Columns ({len(cols)}) ===", C_HEADER))
        print()

    width = max(len(name) for name in cols)
    for name in sorted(cols, key=str.lower):
        meta = cols[name]
        flags = []
        if meta.get("is_multiple"):
            flags.append("multi")
        flags.append("editable" if meta.get("editable", True) else "read-only")
        if meta.get("normalized"):
            flags.append("normalized")
        display = meta.get("display") or {}
        enum_values = display.get("enum_values") or []
        if isinstance(enum_values, dict):
            enum_str = ", ".join(str(k) for k in enum_values)
        else:
            enum_str = ", ".join(str(v) for v in enum_values)
        enum_note = f"  enum: {enum_str}" if enum_str else ""
        composite = display.get("composite_template")
        comp_note = f"  template: {composite}" if composite else ""
        print(
            f"  {name:<{width}}  #{meta['label']:<12} {meta['datatype']:<10}"
            f" [{', '.join(flags)}]{enum_note}{comp_note}"
        )

    if not quiet:
        print()
        print(
            f"  {len(cols)} columns; search them as #label: "
            "write with --set-column ID #label value"
        )
