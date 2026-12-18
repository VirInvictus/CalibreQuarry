from cquarry.db import CalibreDB
from cquarry.helpers import (
    normalize_rating,
    detect_series_gaps,
    format_stars,
    normalize_author_display,
)

from cquarry_cli.modes.common import series_index_value
from cquarry_cli.modes.common import emit_json
from cquarry_cli.style import C_DIM, C_TITLE, color


def show_recent(
    db: CalibreDB,
    count: int = 20,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
    show_id: bool = False,
) -> None:
    """Show most recently added books. ``fmt == "json"`` emits the same
    rows as the pretty listing, machine-shaped (issue #59): the slim
    per-book row a script wants from a list mode, not the --book
    dossier. ``show_id`` prefixes the text listing with the Calibre ID
    (issue #234); the JSON rows already carry ``id``."""
    books = db.get_all_books()
    by_date = sorted(books, key=lambda b: b["timestamp"] or "", reverse=True)
    rows = by_date[:count]

    if fmt == "json":
        payload = [
            {
                "id": b["id"],
                "title": b["title"],
                "authors": b["authors"] or [],
                "added": (b["timestamp"] or "")[:10],
                "rating": normalize_rating(b["rating"]),
                "tags": b["tags"] or [],
                "series": b["series"] or None,
                "series_index": b["series_index"],
            }
            for b in rows
        ]
        # --output works on the JSON path (#102): without it the array
        # rides stdout byte-identical to the old print.
        emit_json(
            payload, output, db.db_path, quiet=quiet, indent=1, ensure_ascii=False
        )
        return

    if not quiet:
        print(f"=== {count} Most Recently Added ===\n")
    for b in rows:
        date = (b["timestamp"] or "")[:10]
        author = normalize_author_display(b["authors"], primary_only=True)
        rating = normalize_rating(b["rating"])
        rating_str = format_stars(rating)
        tags = b["tags"] or []
        tag_str = f" ({tags[0]})" if tags else ""
        series_str = ""
        if b["series"]:
            idx = b["series_index"]
            if idx is not None:
                series_str = f" [{b['series']} #{series_index_value(idx)}]"
            else:
                series_str = f" [{b['series']}]"
        id_str = f"[{b['id']}] " if show_id else ""

        print(
            f"  [{date}] {id_str}{author} \u2014 "
            f"{b['title']}{series_str}{tag_str}{rating_str}"
        )


def show_series(
    db: CalibreDB,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
) -> None:
    """List all series with gap detection."""
    all_series = db.get_all_series()
    sorted_series = sorted(all_series, key=lambda x: x["name"].lower())

    if fmt == "json":
        payload = []
        for s in sorted_series:
            gaps = detect_series_gaps(s["indices"], s["max_index"])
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
                }
            )
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return

    if not quiet:
        print(f"=== Series ({len(all_series)} total) ===\n")

    for s in sorted_series:
        gaps = detect_series_gaps(s["indices"], s["max_index"])
        gap_str = f"  \u26a0 missing: {', '.join(str(g) for g in gaps)}" if gaps else ""
        count = s["book_count"]
        raw_max = s["max_index"]
        max_idx = series_index_value(raw_max)

        # "complete" means no missing integer indices up to the top volume, not
        # count == max_index: a series with novellas (0.5) or duplicate editions
        # has more books than its top index yet can still be complete.
        if gaps:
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
) -> None:
    """List virtual libraries with counts, optionally in Calibre sidebar order."""
    entries = []
    if counts:
        for name, (
            expression,
            count,
        ) in db.list_virtual_libraries_with_counts().items():
            entry = {"name": name, "expression": expression, "book_count": count}
            if count is None:
                entry["error"] = "virtual library could not be resolved"
            entries.append(entry)
    else:
        for name, expression in sorted(db.get_virtual_libraries().items()):
            entry = {"name": name, "expression": expression}
            try:
                entry["book_count"] = len(db.resolve_vl(name))
            except ValueError as err:
                entry.update(book_count=None, error=str(err))
            entries.append(entry)
    if fmt == "json":
        payload = {"wings": entries, "total_books": db.count_books()}
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return

    if not entries:
        if not quiet:
            print("No virtual libraries defined.")
        return
    if not quiet:
        print(f"=== Virtual Libraries ({len(entries)} wings) ===\n")
    for entry in entries:
        if "error" in entry:
            print(f"  {entry['name']}: (error resolving: {entry['error']})")
        else:
            print(f"  {entry['name']}: {entry['book_count']} books")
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
