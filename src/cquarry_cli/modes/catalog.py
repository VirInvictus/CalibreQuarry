import os
import re
import sys
from datetime import datetime
from pathlib import Path

from cquarry.db import CalibreDB
from cquarry.helpers import (
    author_sort_key,
    calibre_rating_to_stars,
    format_stars,
    normalize_author_display,
)

from cquarry_cli.modes.common import load_custom_map, load_plugin_map
from cquarry_cli.output import ensure_output_dir, open_output
from cquarry_cli.style import C_HEADER, C_TITLE, color


def write_catalog(
    db: CalibreDB,
    output: str | None,
    *,
    wing: str | None = None,
    matching_ids: set[int] | None = None,
    selected_books: list[dict] | None = None,
    preserve_order: bool = False,
    scope_note: str | None = None,
    primary_only: bool = False,
    show_tags: bool = False,
    show_id: bool = False,
    show_custom: str | None = None,
    plugin_data: str | None = None,
    author_details: bool = False,
    quiet: bool = False,
    fmt: str | None = None,
) -> int:
    """Write a formatted text catalog, optionally filtered to a virtual library.

    With ``plugin_data`` (a ``books_plugin_data`` name such as
    ``goodreads_id`` or ``wordcount``), each book line gains a
    ``<name: value>`` segment for books that carry that data.
    ``matching_ids`` (the saved-search sweep's filter) and ``scope_note``
    (a header provenance line) are the --all-saved-searches plumbing.
    ``fmt="md"`` renders the Markdown shape (headings per author,
    bulleted books, bold titles); every other value keeps the plain
    text form.
    """
    md = fmt == "md"
    # Copy: get_all_books() hands out the shared cache, and the sort below
    # must not reorder it for every later consumer in the session.
    books = list(db.get_all_books() if selected_books is None else selected_books)

    if wing and matching_ids is None:
        try:
            valid_ids = db.resolve_vl(wing)
        except ValueError as e:
            # An unknown wing must fail the verb: exit 0 here left a stale
            # catalog file standing in for a fresh one.
            print(f"ERROR: {e}", file=sys.stderr)
            return 2
        books = [b for b in books if b["id"] in valid_ids]
        if not quiet:
            print(f"Wing '{color(wing, C_TITLE)}': {len(books)} books")

    if matching_ids is not None:
        books = [b for b in books if b["id"] in matching_ids]

    if not books:
        if not quiet:
            print("No books found.", file=sys.stderr if output is None else sys.stdout)
        return 0

    if not preserve_order:
        books.sort(
            key=lambda b: (
                author_sort_key(b["author_sort"], primary_only),
                b["title_sort"] or "",
            )
        )

    custom_data = load_custom_map(db, show_custom)
    if custom_data is None:
        return 1
    plugin_map = load_plugin_map(db, plugin_data)

    # The output guard refuses the database itself (the sweep's P0) and
    # stages through a temp file, so a failed catalog never truncates.
    with open_output(output, db.db_path) as (f, out_path):
        header = f"Calibre Library Export: {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        if wing:
            header += f" [{wing}]"
        if scope_note:
            header += f" {scope_note}"
        # Library provenance: the identity UUID survives moves/restores, so a
        # catalog can always be traced back to its source library (cquarry 1.3).
        lib_uuid = db.get_library_uuid()
        if lib_uuid:
            header += f" (library {lib_uuid})"
        if md:
            f.write(f"# {header}\n\n")
        else:
            f.write(header + "\n")
            f.write("=" * len(header) + "\n\n")

        current_author_key = None
        book_count = 0

        for book in books:
            author_display = normalize_author_display(book["authors"], primary_only)
            key = author_sort_key(book["author_sort"], primary_only)

            if key != current_author_key:
                if current_author_key is not None:
                    f.write("\n")
                if md:
                    f.write(f"## {author_display}\n\n")
                else:
                    f.write(f"[{author_display}]\n")
                    f.write("-" * (len(author_display) + 2) + "\n")
                current_author_key = key

            title = book["title"] or "Unknown Title"
            if md:
                title = f"**{title}**"

            if show_tags:
                tag_list = [t.strip() for t in (book["tags"] or []) if t.strip()]
                meta_str = f" [{', '.join(tag_list)}]" if tag_list else ""
            else:
                rating = calibre_rating_to_stars(book["rating"])
                meta_str = format_stars(rating)

            series_str = ""
            if book["series"]:
                idx = book["series_index"]
                if idx is not None and idx == int(idx):
                    series_str = f" ({book['series']} #{int(idx)})"
                elif idx is not None:
                    series_str = f" ({book['series']} #{idx})"
                else:
                    series_str = f" ({book['series']})"

            formats = [str(f) for f in (book["formats"] or [])]
            fmt_str = f" [{','.join(formats)}]" if formats else ""

            id_str = f"[{book['id']}] " if show_id else ""

            custom_str = ""
            if show_custom:
                val = custom_data.get(book["id"])
                if isinstance(val, list):
                    # cquarry 1.16 native lists; catalog text uses the
                    # historical comma form.
                    val = ", ".join(str(v) for v in val)
                if val:
                    custom_str = f" <{show_custom}: {val}>"

            plugin_str = ""
            if plugin_data and book["id"] in plugin_map:
                plugin_str = f" <{plugin_data}: {plugin_map[book['id']]}>"

            details_str = ""
            if author_details:
                sorts = book.get("author_sorts") or []
                links = book.get("author_links") or []
                bits = [s for s in sorts if s]
                bits += [u for u in links if u]
                if bits:
                    details_str = " {" + "; ".join(bits) + "}"

            bullet = "- " if md else "  * "
            f.write(
                f"{bullet}{id_str}{title}{series_str}{fmt_str}{meta_str}"
                f"{custom_str}{plugin_str}{details_str}\n"
            )
            book_count += 1

        if md:
            f.write("\n---\n\n")
            f.write(f"**Total:** {book_count} books\n")
        else:
            f.write(f"\n{'=' * 40}\n")
            f.write(f"Total: {book_count} books\n")

    if output and not quiet:
        print(f"Catalog written: {color(output, C_TITLE)} ({book_count} books)")
    return 0


def _remove_stale_catalog(output: str, scope_prefix: str, library_uuid: str | None):
    path = Path(output)
    if path.is_symlink() or not path.is_file():
        return
    with path.open(encoding="utf-8", errors="replace") as stream:
        heading = stream.readline(4096).removeprefix("# ").rstrip("\n")
    match = re.fullmatch(
        r"Calibre Library Export: \d{4}-\d\d-\d\d \d\d:\d\d (.*)", heading
    )
    if match and match[1].startswith(scope_prefix):
        if not library_uuid or heading.endswith(f"(library {library_uuid})"):
            path.unlink(missing_ok=True)


def write_all_wings(
    db: CalibreDB,
    outdir: str,
    *,
    primary_only: bool = False,
    show_tags: bool = False,
    show_id: bool = False,
    show_custom: str | None = None,
    plugin_data: str | None = None,
    author_details: bool = False,
    quiet: bool = False,
    fmt: str | None = None,
) -> int:
    """Generate a catalog file for each virtual library wing. Returns 1
    when any wing failed: the failure is dropped (any stale file goes
    with it), never swallowed behind a blanket exit 0."""
    vls = db.get_virtual_libraries()
    if not vls:
        print("No virtual libraries defined.", file=sys.stderr)
        return 0

    ensure_output_dir(outdir, db.db_path)

    used: set[str] = set()
    written = 0
    failed: list[str] = []
    for i, name in enumerate(sorted(vls.keys())):
        safe_name = re.sub(r"[^\w\s-]", "", name).strip().replace(" ", "_")
        # Sanitizing is lossy: "Tabletop: RPG" and "Tabletop RPG" both reduce to
        # Tabletop_RPG, and a punctuation-only name reduces to nothing at all.
        # Without a uniqueness pass one wing's catalog silently overwrote
        # another's, so both files claimed to be a wing that only one of them was.
        if not safe_name:
            safe_name = f"wing_{i + 1}"
        base = safe_name
        n = 1
        while safe_name.lower() in used:
            n += 1
            safe_name = f"{base}_{n}"
        used.add(safe_name.lower())
        ext = ".md" if fmt == "md" else ".txt"
        output = os.path.join(outdir, f"{safe_name}_Library{ext}")
        if not quiet:
            print(f"\u2192 {color(name, C_HEADER)}")
        try:
            ids = db.resolve_vl(name)
        except ValueError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            rc = 2
        else:
            if not ids:
                _remove_stale_catalog(output, f"[{name}]", db.get_library_uuid())
                if not quiet:
                    print("    (no books, no catalog written)")
                continue
            rc = write_catalog(
                db,
                output,
                wing=name,
                matching_ids=ids,
                primary_only=primary_only,
                show_tags=show_tags,
                show_id=show_id,
                show_custom=show_custom,
                plugin_data=plugin_data,
                author_details=author_details,
                quiet=True,
                fmt=fmt,
            )
        if rc:
            # The wing's catalog failed (an unresolvable expression, an
            # unknown column): drop any stale file so it cannot stand
            # in for the fresh one that was never written.
            if os.path.exists(output):
                os.unlink(output)
            failed.append(name)
            if not quiet:
                print(f"    FAILED ({rc}); no catalog written")
        elif os.path.exists(output):
            written += 1
        elif not quiet:
            print("    (no books, no catalog written)")

    if not quiet:
        print(
            f"\n{written} of {len(vls)} wing catalog(s) written to: "
            f"{color(outdir, C_TITLE)}"
        )
    for name in failed:
        # Failure detail is load-bearing; --quiet gates decoration, not this.
        print(f"WARNING: wing '{name}' failed; no catalog written.", file=sys.stderr)
    return 1 if failed else 0


def run_all_saved_searches(
    db: CalibreDB,
    outdir: str,
    *,
    primary_only: bool = False,
    show_tags: bool = False,
    show_id: bool = False,
    show_custom: str | None = None,
    plugin_data: str | None = None,
    author_details: bool = False,
    quiet: bool = False,
    fmt: str | None = None,
) -> int:
    """Generate a catalog file per saved search (the --all-wings analog).

    Saved searches live in the preferences table and resolve through the
    same engine as --search, so each catalog is the search's own answer,
    under the active --restrict view when one is in play. A saved search
    whose expression no longer parses is skipped with a warning, not a
    dead sweep. Returns 1 when any catalog write failed; the failure is
    dropped (any stale file goes with it), never swallowed behind a
    blanket exit 0.
    """
    searches = db.get_saved_searches()
    if not searches:
        print("No saved searches defined.", file=sys.stderr)
        return 0

    ensure_output_dir(outdir, db.db_path)

    used: set[str] = set()
    written = 0
    failed: list[str] = []
    for i, name in enumerate(sorted(searches)):
        expr = searches[name]
        try:
            ids = set(db.search(expr))
        except Exception as e:
            print(
                f"WARNING: saved search '{name}' does not resolve ({e}); skipped.",
                file=sys.stderr,
            )
            continue
        safe_name = re.sub(r"[^\w\s-]", "", name).strip().replace(" ", "_")
        if not safe_name:
            safe_name = f"saved_search_{i + 1}"
        base = safe_name
        n = 1
        while safe_name.lower() in used:
            n += 1
            safe_name = f"{base}_{n}"
        used.add(safe_name.lower())
        if not quiet:
            print(f"\u2192 {color(name, C_HEADER)}: {len(ids)} book(s)")
        ext = ".md" if fmt == "md" else ".txt"
        output = os.path.join(outdir, f"{safe_name}_SavedSearch{ext}")
        if not ids:
            _remove_stale_catalog(
                output, f'[saved search "{name}":', db.get_library_uuid()
            )
            if not quiet:
                print("    (no matches, no catalog written)")
            continue
        rc = write_catalog(
            db,
            output,
            matching_ids=ids,
            scope_note=f'[saved search "{name}": {expr}]',
            primary_only=primary_only,
            show_tags=show_tags,
            show_id=show_id,
            show_custom=show_custom,
            plugin_data=plugin_data,
            author_details=author_details,
            quiet=True,
            fmt=fmt,
        )
        if rc:
            if os.path.exists(output):
                os.unlink(output)
            failed.append(name)
        else:
            written += 1

    if not quiet:
        print(
            f"\n{written} of {len(searches)} saved-search catalog(s) written "
            f"to: {color(outdir, C_TITLE)}"
        )
    for name in failed:
        print(
            f"WARNING: catalog for saved search '{name}' failed; no file written.",
            file=sys.stderr,
        )
    return 1 if failed else 0
