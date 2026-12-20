import sys
from collections import Counter, defaultdict
from datetime import date
from statistics import mean, median
from types import SimpleNamespace

from cquarry.analytics import (
    addition_timeline,
    author_stats,
    genre_distribution,
    vl_overlap,
)
from cquarry.db import CalibreDB
from cquarry.helpers import (
    SENTINEL_DATE_PREFIXES,
    hierarchy_components,
    normalize_author_display,
    tag_rollup,
    tags_to_tree,
)

from cquarry_cli.modes.common import emit_json
from cquarry_cli.style import C_DIM, C_HEADER, color


def show_author_stats(
    db: CalibreDB,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
) -> None:
    """Display per-author breakdowns, rendered over cquarry.analytics."""
    stats = author_stats(db)
    series_by_author: dict[str, set[str]] = defaultdict(set)
    for b in db.get_all_books():
        if b["authors"] and b["series"]:
            author = normalize_author_display(b["authors"], primary_only=True)
            series_by_author[author].add(b["series"])

    if fmt == "json":
        payload = [
            {
                **s,
                "series_count": len(series_by_author.get(s["author"], set())),
            }
            for s in stats
        ]
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return

    if not quiet:
        print(f"=== Author Statistics ({len(stats)} authors) ===\n")

    for s in stats:
        series = series_by_author.get(s["author"], set())
        rating_str = (
            f"avg rating: {s['avg_rating']:.1f}" if s["rated_count"] else "unrated"
        )
        formats_str = ", ".join(s["formats"])
        series_str = f"{len(series)} series" if series else "no series"

        print(f"[{s['author']}]")
        print(f"  Books:   {s['book_count']}")
        print(f"  Ratings: {rating_str} ({s['rated_count']} rated)")
        print(f"  Formats: {formats_str}")
        print(f"  Series:  {series_str}")
        print()


def show_pace_stats(
    db: CalibreDB,
    *,
    quiet: bool = False,
    granularity: str = "month",
    fmt: str | None = None,
    output: str | None = None,
) -> None:
    """Show books added per month/year trend, rendered over cquarry.analytics."""
    pace = addition_timeline(db, granularity=granularity)

    if fmt == "json":
        payload = {"granularity": granularity, "buckets": dict(pace)}
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return

    if not quiet:
        print("=== Reading Pace Statistics ===\n")

    if not pace:
        print("No timestamp data available.")
        return

    max_count = max(pace.values())
    for ym, count in pace.items():  # already chronological
        bar_len = (count * 40) // max_count if max_count else 0
        bar = "\u2588" * bar_len
        print(f"  {ym}: {count:4d}  {bar}")


def show_tag_tree(
    db: CalibreDB,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
) -> None:
    """Display the full hierarchical tag taxonomy as a tree, every node
    annotated with its subtree total (its own direct books plus every
    tag beneath it; cquarry.helpers.tag_rollup's arithmetic). The tree
    splits on the tag category's own level separator (cquarry 2.12.0,
    issue #241), so a separator-configured library's tree agrees with
    its search behavior; ``.`` is the default."""
    tags = db.get_all_tags()
    counts = dict(db.get_tag_counts())
    sep = db.get_hierarchy_separators().get("tags", ".")
    tree = tags_to_tree(tags, sep=sep)
    rolled = tag_rollup(counts, sep=sep)

    if fmt == "json":

        def _tree_payload(node, prefix=()):
            out = []
            for key in sorted(node.keys()):
                path = (*prefix, key)
                full = sep.join(path)
                out.append(
                    {
                        "name": key,
                        "path": full,
                        "direct_count": counts.get(full, 0),
                        "subtree_count": rolled.get(full, 0),
                        "children": _tree_payload(node[key], path),
                    }
                )
            return out

        emit_json(_tree_payload(tree), output, db.db_path, quiet=quiet, indent=2)
        return

    if not quiet:
        print("=== Tag Taxonomy Tree ===\n")

    def _print_tree(node, prefix=(), indent=0):
        for key in sorted(node.keys()):
            path = (*prefix, key)
            total = rolled.get(sep.join(path), 0)
            print("  " * indent + "\u2514\u2500 " + key + f" ({total})")
            _print_tree(node[key], path, indent + 1)

    _print_tree(tree, indent=1)


def show_genre_breakdown(
    db: CalibreDB,
    *,
    depth: int = 1,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
) -> None:
    """Show the first `depth` levels of the tag hierarchy as library shares.

    The depth split follows the tags category's own separator (#282):
    ``genre_distribution`` reads the library's hierarchy preference since
    cquarry 2.17, so a separator-configured library's levels are counted
    with that separator, the way ``show_tag_tree`` already does. The
    engine's ``GenreDistribution.untagged``/``.total`` (2.17.2, issue
    #214) render the synthetic no-tags bucket honestly: a literal
    ``untagged`` tag's share stays a real node and the no-tag share
    carries its own line instead of being overwritten."""
    sep = db.get_hierarchy_separators().get("tags", ".")
    dist = genre_distribution(db, sep=sep)
    # The engine's migration window still writes the legacy "untagged"
    # KEY (with the synthetic share) when no real NODE holds that path
    # (#283, review finding): render the bucket from the attribute, and
    # keep the key as a row only when a real tag roots there. Node
    # membership, not leaf membership: a tag "untagged.Fantasy" makes
    # "untagged" a real root the leaf list would miss. Level and label
    # split through the engine's own components reader, so an unclean
    # hierarchy ("A .B") stays the one opaque level-1 node the tree
    # render shows, not a fabricated two-level path.
    real_tags = set(db.get_all_tags())
    untagged_is_real = any(
        t == "untagged" or t.startswith("untagged" + sep) for t in real_tags
    )
    rows = []
    for name, share in dist.items():
        if name == "untagged" and not untagged_is_real:
            continue
        parts = hierarchy_components(name, sep)
        if len(parts) > depth:
            continue
        rows.append((name, len(parts), parts[-1], share))

    if fmt == "json":
        payload = {
            "total_books": dist.total or db.count_books(),
            "depth": depth,
            "untagged": dist.untagged,
            "genres": [
                {"path": name, "level": level, "label": label, "share": share}
                for name, level, label, share in rows
            ],
        }
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return

    if not quiet:
        print(f"=== Genre Breakdown ({dist.total or db.count_books()} books) ===\n")

    if not dist and dist.untagged is None:
        print("No books in this library.")
        return

    if not rows and dist.untagged is None:
        print(f"Nothing to show at depth {depth}.")
        return
    if rows:
        width = max(len(label) for _name, _level, label, _share in rows)
        max_share = rows[0][3]  # tree order: biggest root first
        for _name, level, label, share in rows:
            bar_len = int(share * 40 / max_share) if max_share else 0
            bar = "\u2588" * bar_len
            print(f"{'  ' * level}{label:<{width}}  {share * 100:5.1f}%  {bar}")
    if dist.untagged is not None:
        # The engine's synthetic no-tags bucket (#283): its own line,
        # never a node in the tree and never a real tag's overwrite.
        label_width = max(
            (len(label) for _n, _l, label, _s in rows), default=len("untagged")
        )
        print(f"  {'untagged':<{label_width}}  {dist.untagged * 100:5.1f}%")
    print()
    print("  Multi-genre books count once per genre, so shares can sum over 100%.")


def show_wing_overlap(
    db: CalibreDB,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
) -> None:
    """Show which books appear in multiple virtual libraries."""
    vls = db.get_virtual_libraries()
    usable = {}
    for name in sorted(vls):
        try:
            usable[name] = db.resolve_vl(name)
        except Exception:
            pass
    # The engine owns the grouping and ordering. Give it the already-resolved
    # memberships so an invalid definition is skipped and each wing is read once.
    resolved = SimpleNamespace(resolve_vl=usable.__getitem__)
    overlap_counts = Counter(
        {wings: len(ids) for wings, ids in vl_overlap(resolved, list(usable)).items()}
    )

    if fmt == "json":
        payload = {
            "overlaps": [
                {"wings": list(wings), "count": count}
                for wings, count in overlap_counts.most_common()
            ]
        }
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return

    if not vls:
        print("No virtual libraries defined.", file=sys.stderr)
        return

    if not quiet:
        print("=== Wing Overlap Analysis ===\n")

    if not overlap_counts:
        print("No overlaps found between virtual libraries.")
        return

    for wings, count in overlap_counts.most_common():
        wings_str = " + ".join(wings)
        print(f"  {count:4d} books in: {wings_str}")


def _find_column(db: CalibreDB, label: str):
    for meta in db.get_custom_columns().values():
        if meta.get("label") == label:
            return meta
    return None


def _parse_date(value) -> date | None:
    if value is None:
        return None
    text = str(value).strip()[:10]
    if text in SENTINEL_DATE_PREFIXES:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _collect_reading_stats(db: CalibreDB) -> dict:
    """Build the common reading statistics for the JSON and text reports."""
    books = db.get_all_books()
    total = len(books)
    status_meta = _find_column(db, "reading_status")
    date_meta = _find_column(db, "date_read")

    funnel: list[dict] = []
    if status_meta is not None:
        try:
            values = db.load_custom_column("#" + status_meta["label"])
        except ValueError:
            values = {}
        enum_order = [
            str(v) for v in (status_meta.get("display") or {}).get("enum_values") or []
        ]
        counts: Counter = Counter()
        for b in books:
            raw = values.get(b["id"])
            text = str(raw).strip() if raw is not None else ""
            counts[text or "(no status)"] += 1
        known = [v for v in enum_order if counts.get(v)]
        unknown = [v for v in counts if v not in enum_order and v != "(no status)"]
        order = (
            known
            + sorted(unknown)
            + (["(no status)"] if counts.get("(no status)") else [])
        )
        funnel = [{"status": label, "count": counts[label]} for label in order]

    finished_rows: list[dict] = []
    spans: list[int] = []
    if date_meta is not None:
        try:
            finished_raw = db.load_custom_column("#" + date_meta["label"])
        except ValueError:
            finished_raw = {}
        finished = []
        for b in books:
            parsed = _parse_date(finished_raw.get(b["id"]))
            if parsed is not None:
                finished.append((parsed, b))
        finished.sort(key=lambda pair: pair[0], reverse=True)
        for parsed, b in finished:
            finished_rows.append(
                {
                    "book_id": b["id"],
                    "title": b["title"],
                    "authors": b["authors"] or [],
                    "date_read": parsed.isoformat(),
                }
            )
            added = _parse_date(b["timestamp"])
            if added is not None:
                spans.append((parsed - added).days)

    def _span_summary(vals: list[int]) -> dict | None:
        if not vals:
            return None
        return {
            "count": len(vals),
            "median": median(vals),
            "mean": mean(vals),
            "min": min(vals),
            "max": max(vals),
        }

    era = [s for s in spans if s >= 0]
    pre = [s for s in spans if s < 0]
    return {
        "total_books": total,
        "has_reading_status": status_meta is not None,
        "has_date_read": date_meta is not None,
        "status_funnel": funnel,
        "finished": finished_rows,
        "days_to_read": {
            "library_era": _span_summary(era),
            "pre_library": _span_summary(pre),
        },
    }


def show_reading_stats(
    db: CalibreDB,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
) -> None:
    """Reading analytics over #reading_status and #date_read."""
    payload = _collect_reading_stats(db)
    total = payload["total_books"]
    if fmt == "json":
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return

    if not quiet:
        print(f"=== Reading Analytics ({total} books) ===\n")

    if not payload["has_reading_status"] and not payload["has_date_read"]:
        print(
            "No #reading_status or #date_read column in this library; "
            "nothing to report."
        )
        return

    if payload["has_reading_status"]:
        if not quiet:
            print(color("Reading status funnel:", C_HEADER))
        for row in payload["status_funnel"]:
            label, count = row["status"], row["count"]
            pct = f"{count * 100 / total:5.1f}%" if total else "  N/A"
            bar = "█" * (count * 40 // total) if total else ""
            print(f"  {label:<20} {count:5d}  {pct}  {bar}")
        if not quiet:
            print()

    if payload["has_date_read"]:
        finished = payload["finished"]
        if not quiet:
            print(
                color(
                    f"Recently finished ({len(finished)} with #date_read):",
                    C_HEADER,
                )
            )
        for row in finished[:15]:
            author = normalize_author_display(row["authors"], primary_only=True)
            print(f"  {row['date_read']}  {row['title']} \u2014 {author}")
        if len(finished) > 15 and not quiet:
            print(f"  ... and {len(finished) - 15} more")
        if not finished and not quiet:
            print("  (no books carry a #date_read value)")
        if not quiet:
            print()

        era = payload["days_to_read"]["library_era"]
        pre = payload["days_to_read"]["pre_library"]
        if (era or pre) and not quiet:
            print(color("Days from added to finished:", C_HEADER))
            if pre:
                # The era cut (2026-09-13): backfilled pre-library reads
                # dominated the combined median (the real library's was
                # -489), so the two populations report separately.
                if era:
                    print(
                        f"  library era:  median {era['median']:.0f}   "
                        f"mean {era['mean']:.1f}   min {era['min']}   "
                        f"max {era['max']}   ({era['count']} books)"
                    )
                print(
                    f"  pre-library:  median {pre['median']:.0f}   "
                    f"mean {pre['mean']:.1f}   min {pre['min']}   "
                    f"max {pre['max']}   ({pre['count']} book(s) finished "
                    "before their added date)"
                )
                print(
                    color(
                        "  Pre-library reads are backfilled history; the "
                        "era split keeps them from dominating the median.",
                        C_DIM,
                    )
                )
            else:
                print(
                    f"  median {era['median']:.0f}   mean {era['mean']:.1f}   "
                    f"min {era['min']}   max {era['max']}   ({era['count']} books)"
                )
            print(
                color(
                    "  The span uses the date each book entered the "
                    "library, not the date reading started.",
                    C_DIM,
                )
            )
