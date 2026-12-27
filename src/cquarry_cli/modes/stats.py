from collections import Counter

from cquarry.analytics import rating_distribution
from cquarry.db import CalibreDB
from cquarry.helpers import hierarchy_components, normalize_author_display

from cquarry_cli.modes.common import emit_json


def show_stats(
    db: CalibreDB,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
) -> None:
    """Display library statistics (or emit JSON when ``fmt == 'json'``)."""
    books = db.get_all_books()
    total = len(books)

    format_counts: Counter = Counter()
    for b in books:
        for fmt_name in b["formats"] or []:
            format_counts[fmt_name.strip()] += 1
    dist = rating_distribution(db)
    rating_counts = {k: v for k, v in dist.items() if isinstance(k, float)}
    unrated = dist.get("unrated", 0)
    author_counts: Counter = Counter()
    for b in books:
        if b["authors"]:
            author = normalize_author_display(b["authors"], primary_only=True)
            author_counts[author] += 1
    tag_counts: Counter = Counter()
    for b in books:
        for t in b["tags"] or []:
            tag_counts[t.strip()] += 1
    tags = db.get_all_tags()
    top_level: Counter = Counter()
    separator = db.get_hierarchy_separators().get("tags", ".")
    for t in tags:
        top_level[hierarchy_components(t, separator)[0]] += 1
    all_series = db.get_all_series()
    pub_counts: Counter = Counter()
    for b in books:
        if b["publisher"]:
            pub_counts[b["publisher"]] += 1
    lang_counts: Counter = Counter()
    for b in books:
        for lang in b["languages"] or []:
            lang_counts[lang.strip()] += 1
    no_cover = sum(1 for b in books if not b["has_cover"])

    if fmt == "json":
        payload = {
            "total_books": total,
            "formats": dict(format_counts.most_common()),
            "ratings": {str(k): v for k, v in sorted(rating_counts.items())},
            "unrated": unrated,
            "distinct_authors": len(author_counts),
            "top_authors": [
                {"author": a, "count": c} for a, c in author_counts.most_common(10)
            ],
            "distinct_tags": len(tag_counts),
            "top_tags": [{"tag": t, "count": c} for t, c in tag_counts.most_common(15)],
            "tag_taxonomy": dict(top_level.most_common()),
            "series_count": len(all_series),
            "largest_series": [
                {"name": s["name"], "book_count": s["book_count"]}
                for s in sorted(
                    all_series, key=lambda x: x["book_count"], reverse=True
                )[:10]
            ],
            "distinct_publishers": len(pub_counts),
            "top_publishers": [
                {"publisher": p, "count": c} for p, c in pub_counts.most_common(10)
            ],
            "languages": dict(lang_counts.most_common()),
            "missing_covers": no_cover,
        }
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return

    if not quiet:
        print(f"=== Library Statistics ({total} books) ===\n")

    print(f"Total books: {total}\n")
    print("Formats:")
    for fmt_name, count in format_counts.most_common():
        bar = "\u2588" * (count * 40 // total) if total else ""
        print(f"  {fmt_name:6s} {count:5d}  {bar}")

    print("\nRatings:")
    max_count = max(rating_counts.values()) if rating_counts else 0
    for stars in sorted(rating_counts.keys()):
        count = rating_counts[stars]
        bar = "\u2588" * (count * 40 // max_count) if max_count else ""
        star_str = "\u2605" * int(stars)
        print(f"  {star_str:5s} ({stars:.1f})  {count:5d}  {bar}")
    pct = f"{unrated * 100 / total:.1f}%" if total else "N/A"
    print(f"  Unrated:       {unrated:5d}  ({pct})")

    print(f"\nTop authors ({len(author_counts)} distinct):")
    for author, count in author_counts.most_common(10):
        print(f"  {author}: {count}")

    print(f"\nTop tags ({len(tag_counts)} distinct):")
    for tag, count in tag_counts.most_common(15):
        print(f"  {tag}: {count}")

    print(f"\nTag taxonomy ({len(tags)} tags):")
    for prefix, count in top_level.most_common():
        print(f"  {prefix}: {count} tags")

    print(f"\nSeries: {len(all_series)} series tracked")
    print("Largest:")
    for s in sorted(all_series, key=lambda x: x["book_count"], reverse=True)[:10]:
        print(f"  {s['name']}: {s['book_count']} books")

    print(f"\nPublishers: {len(pub_counts)} distinct")
    print("Most represented:")
    for pub, count in pub_counts.most_common(10):
        print(f"  {pub}: {count}")

    if len(lang_counts) > 1:
        print("\nLanguages:")
        for lang, count in lang_counts.most_common():
            print(f"  {lang}: {count}")

    if no_cover:
        print(f"\nMissing covers: {no_cover}")

    if not quiet:
        print("\nMost recently added:")
        by_date = sorted(books, key=lambda b: b["timestamp"] or "", reverse=True)
        for b in by_date[:5]:
            date = (b["timestamp"] or "")[:10]
            author = normalize_author_display(b["authors"], primary_only=True)
            print(f"  [{date}] {author} \u2014 {b['title']}")


def show_format_stats(
    db: CalibreDB,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
) -> None:
    """Display per-format book counts and total stored bytes."""
    stats = db.get_format_stats()
    total = sum(s["bytes"] for s in stats.values())
    count_total = sum(s["count"] for s in stats.values())
    if fmt == "json":
        payload = {
            "formats": {
                k: {"count": v["count"], "bytes": v["bytes"]}
                for k, v in sorted(stats.items())
            },
            "total_books": count_total,
            "total_bytes": total,
        }
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return
    if not quiet:
        print(f"{'Format':<10}{'Books':>8}{'Bytes':>16}")
    for fmt_name, s in sorted(stats.items()):
        print(f"{fmt_name:<10}{s['count']:>8}{s['bytes']:>16,}")
    if not quiet:
        print("-" * 34)
        print(f"{'TOTAL':<10}{count_total:>8}{total:>16,}")
