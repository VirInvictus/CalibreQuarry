from collections.abc import Sequence

from cquarry.db import CalibreDB
from cquarry.helpers import (
    normalize_rating,
    detect_series_gaps,
    detect_series_gap_runs,
    format_stars,
    normalize_author_display,
)
from cquarry.search import ParseException

from cquarry_cli.modes.common import (
    custom_segments,
    emit_json,
    format_gap_runs,
    load_custom_maps,
    normalize_custom_columns,
    series_index_value,
)
from cquarry_cli.modes.template import BookTemplate
from cquarry_cli.modes.virtual import fold_name, layout_state
from cquarry_cli.output import open_output
from cquarry_cli.style import C_DIM, C_TITLE, color


def show_recent(
    db: CalibreDB,
    count: int = 20,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
    show_id: bool = False,
    show_tags: bool = False,
    show_custom: str | Sequence[str] | None = None,
    template: BookTemplate | None = None,
) -> int:
    """Show most recently added books. ``fmt == "json"`` emits the same
    rows as the pretty listing, machine-shaped (issue #59): the slim
    per-book row a script wants from a list mode, not the --book
    dossier. ``show_id`` prefixes the text listing with the Calibre ID
    (issue #234); the JSON rows already carry ``id``. ``--show-tags``
    and ``--show-custom`` render like the sibling listings (#278): the
    full tag block instead of the rating stars (the catalog semantics),
    and the search listing's ``<column: value>`` suffixes, also carried
    onto the JSON rows like ``--search`` does. Returns 0, or 1 when a
    ``--show-custom`` column cannot be loaded (the loader prints the
    refusal)."""
    columns = normalize_custom_columns(show_custom)
    custom_maps = None
    if columns:
        custom_maps = load_custom_maps(db, columns)
        if custom_maps is None:
            return 1
    books = db.get_all_books()
    by_date = sorted(books, key=lambda b: b["timestamp"] or "", reverse=True)
    rows = by_date[:count]

    if template is not None:
        template.bind(db)
        with open_output(output, db.db_path) as (stream, _out_path):
            template.write(rows, stream)
        return 0

    if fmt == "json":
        payload = []
        for b in rows:
            row = {
                "id": b["id"],
                "title": b["title"],
                "authors": b["authors"] or [],
                "added": (b["timestamp"] or "")[:10],
                "rating": normalize_rating(b["rating"]),
                "tags": b["tags"] or [],
                "series": b["series"] or None,
                "series_index": b["series_index"],
            }
            if custom_maps is not None:
                for column in columns:
                    row[column] = (custom_maps.get(column) or {}).get(b["id"])
            payload.append(row)
        # --output works on the JSON path (#102): without it the array
        # rides stdout byte-identical to the old print.
        emit_json(
            payload, output, db.db_path, quiet=quiet, indent=1, ensure_ascii=False
        )
        return 0

    if not quiet:
        print(f"=== {count} Most Recently Added ===\n")
    for b in rows:
        date = (b["timestamp"] or "")[:10]
        author = normalize_author_display(b["authors"], primary_only=True)
        tags = b["tags"] or []
        if show_tags:
            # The catalog semantics (#278): the whole tag block instead
            # of the rating stars (the default keeps the historical
            # first-tag-plus-stars shape).
            tag_list = [t.strip() for t in tags if t.strip()]
            tag_str = f" [{', '.join(tag_list)}]" if tag_list else ""
            rating_str = ""
        else:
            tag_str = f" ({tags[0]})" if tags else ""
            rating = normalize_rating(b["rating"])
            rating_str = format_stars(rating)
        series_str = ""
        if b["series"]:
            idx = b["series_index"]
            if idx is not None:
                series_str = f" [{b['series']} #{series_index_value(idx)}]"
            else:
                series_str = f" [{b['series']}]"
        id_str = f"[{b['id']}] " if show_id else ""
        custom_str = (
            custom_segments(custom_maps, columns, b["id"])
            if custom_maps is not None
            else ""
        )

        print(
            f"  [{date}] {id_str}{author} \u2014 "
            f"{b['title']}{series_str}{tag_str}{rating_str}{custom_str}"
        )
    return 0


def show_series(
    db: CalibreDB,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
) -> None:
    """List all series with gap detection.

    The missing-index output carries the engine's compact runs
    (``detect_series_gap_runs``, cquarry 2.17.2, issue #184): ``2-9, 15``
    instead of a list the engine silently caps at 1000 entries, so a
    pathological series reports its true shape. The JSON rows keep
    ``missing_indices`` for existing consumers and add ``missing_runs``."""
    all_series = db.get_all_series()
    sorted_series = sorted(all_series, key=lambda x: x["name"].lower())

    if fmt == "json":
        payload = []
        for s in sorted_series:
            gaps = detect_series_gaps(s["indices"], s["max_index"])
            runs = detect_series_gap_runs(s["indices"], s["max_index"])
            raw_max = s["max_index"]
            max_idx = series_index_value(raw_max)
            status = (
                "incomplete" if gaps else ("complete" if max_idx is not None else "")
            )
            payload.append(
                {
                    "name": s["name"],
                    "book_count": s["book_count"],
                    "max_index": max_idx,
                    "status": status,
                    "missing_indices": list(gaps),
                    "missing_runs": [list(run) for run in runs],
                }
            )
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return

    if not quiet:
        print(f"=== Series ({len(all_series)} total) ===\n")

    for s in sorted_series:
        runs = detect_series_gap_runs(s["indices"], s["max_index"])
        gap_str = f"  \u26a0 missing: {format_gap_runs(runs)}" if runs else ""
        count = s["book_count"]
        raw_max = s["max_index"]
        max_idx = series_index_value(raw_max)

        # "complete" means no missing integer indices up to the top volume, not
        # count == max_index: a series with novellas (0.5) or duplicate editions
        # has more books than its top index yet can still be complete.
        if runs:
            status = "incomplete"
        elif max_idx is not None:
            status = "complete"
        else:
            status = ""

        status_str = f" ({status})" if status else ""
        print(f"  {s['name']}: {count} of {max_idx}{status_str}{gap_str}")


def show_wings(
    db: CalibreDB,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
    counts: bool = False,
    sort: str | None = None,
    visible_only: bool = False,
    expressions: bool = False,
) -> None:
    """List virtual libraries with their counts and sidebar state."""
    vls = db.get_virtual_libraries()
    order, hidden, startup = layout_state(db)
    sort = sort or ("sidebar" if counts else "name")
    entries = []
    for name in order if sort == "sidebar" else sorted(vls):
        key = fold_name(name)
        if visible_only and key in hidden:
            continue
        entry = {"name": name, "expression": vls[name]}
        try:
            entry["book_count"] = len(db.resolve_vl(name))
            entry["status"] = "valid" if entry["book_count"] else "empty"
        except (ParseException, ValueError) as err:
            entry.update(book_count=None, error=str(err), status="invalid")
        entry.update(hidden=key in hidden, startup=key == startup)
        entries.append(entry)
    if sort == "count":
        entries.sort(
            key=lambda e: (e["book_count"] is None, -(e["book_count"] or 0), e["name"])
        )
    if fmt == "json":
        payload = {"wings": entries, "total_books": db.count_books()}
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return

    if not entries:
        if not quiet:
            print(
                "Every virtual library is hidden."
                if vls
                else "No virtual libraries defined."
            )
        return
    if not quiet:
        print(f"=== Virtual Libraries ({len(entries)} wings) ===\n")
    for entry in entries:
        marks = "".join(f" [{mark}]" for mark in ("hidden", "startup") if entry[mark])
        if "error" in entry:
            print(f"  {entry['name']}: (error resolving: {entry['error']}){marks}")
        else:
            print(f"  {entry['name']}: {entry['book_count']} books{marks}")
        if expressions:
            print(f"      {entry['expression']}")
    if not quiet:
        print(f"\n  Total library: {db.count_books()} books")


def show_entities(
    db: CalibreDB,
    kind: str,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
) -> None:
    """List an entity class with per-entity book counts.

    Backed by cquarry's ``get_entities()``: authors/series/publishers carry
    their sort and link secondary columns; ratings surface the half-star
    integer as their name. Unknown kinds raise ValueError upstream.
    """
    rows = db.get_entities(kind)
    if fmt == "json":
        payload = {"kind": kind, "entities": rows}
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return

    if not rows:
        print(f"No {kind} in this library.")
        return

    if not quiet:
        print(color(f"=== {kind.title()} ({len(rows)}) ===", C_TITLE))
        print()

    def _display_name(row) -> str:
        if kind == "ratings":
            try:
                stars = int(row["name"]) / 2
            except TypeError, ValueError:
                return str(row["name"]) if row["name"] is not None else "(unnamed)"
            return format_stars(stars).strip()
        return row["name"] or "(unnamed)"

    width = max(len(_display_name(r)) for r in rows)
    total_links = 0
    for row in rows:
        total_links += row["count"]
        line = f"  {_display_name(row):<{width}}  {row['count']:>4}"
        extras = []
        if kind in ("authors", "series", "publishers"):
            if row.get("sort") and row["sort"] != row["name"]:
                extras.append(f"sort: {row['sort']}")
            if row.get("link"):
                extras.append(row["link"])
        if extras:
            line += color("  · " + "  · ".join(extras), C_DIM)
        print(line)

    if not quiet:
        print()
        print(f"  {len(rows)} {kind}, {total_links} linked book-instances")


def show_reading_progress(
    db: CalibreDB,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
) -> None:
    """Show per-device reading positions, most recent first."""
    positions = db.get_last_read_positions()

    def timestamp(row):
        epoch = row.get("epoch")
        return epoch if isinstance(epoch, (int, float)) else 0

    positions.sort(key=timestamp, reverse=True)
    titles = {b["id"]: b for b in db.get_all_books()}

    if fmt == "json":
        payload = []
        for row in positions:
            book = titles.get(row["book"])
            payload.append(
                {
                    "book_id": row["book"],
                    "title": book["title"] if book else None,
                    "authors": book["authors"] if book else [],
                    "format": row.get("format"),
                    "device": row.get("device"),
                    "user": row.get("user"),
                    "pos_frac": row.get("pos_frac"),
                    "epoch": row.get("epoch"),
                }
            )
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return

    if not positions:
        print("No recorded reading positions in this library.")
        return

    if not quiet:
        print(color(f"=== Reading Progress ({len(positions)} positions) ===", C_TITLE))
        print()

    from datetime import datetime

    for row in positions:
        book = titles.get(row["book"])
        if book:
            author = normalize_author_display(book["authors"], primary_only=True)
            title = book["title"]
        else:
            author, title = "", f"book {row['book']}"
        frac = row.get("pos_frac")
        if isinstance(frac, (int, float)):
            pct = f"{frac * 100:5.1f}%"
            bar = "█" * round(max(0.0, min(1.0, frac)) * 20)
        else:
            pct, bar = "    ?", ""
        epoch = row.get("epoch")
        # A corrupt epoch (a milliseconds value, say) must not kill the
        # whole listing: show it raw instead of raising.
        try:
            when = f"[{datetime.fromtimestamp(epoch):%Y-%m-%d}] " if epoch else ""
        except OverflowError, OSError, TypeError, ValueError:
            when = f"[{epoch}?] " if epoch else ""
        who = row.get("device") or row.get("user") or "?"
        fmt_name = row.get("format") or "?"
        name = f"{author}: {title}" if author else title
        print(f"  {when}{pct} |{bar:<20}| {name}  ({who}, {fmt_name})")


def show_identifierless(
    db: CalibreDB,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
) -> None:
    """List books carrying no identifiers."""
    from cquarry.integrity import find_identifierless

    rows = find_identifierless(db)
    books = {b["id"]: b for b in db.get_all_books()}
    if fmt == "json":
        payload = [
            {
                "id": book_id,
                "title": (books.get(book_id) or {}).get("title", ""),
                "authors": (books.get(book_id) or {}).get("authors") or [],
            }
            for book_id in rows
        ]
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return
    if not rows:
        if not quiet:
            print("Every catalogued book carries at least one identifier.")
        return
    for book_id in rows:
        b = books.get(book_id)
        if b:
            print(f"[{b['id']}] {b['title']}")
    if not quiet:
        print(f"{len(rows)} book(s) without identifiers.")
