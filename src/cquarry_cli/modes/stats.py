from collections import Counter

from cquarry.analytics import rating_distribution
from cquarry.db import CalibreDB
from cquarry.helpers import normalize_author_display


def show_stats(db: CalibreDB, *, quiet: bool = False) -> None:
    """Display library statistics."""
    books = db.get_all_books()
    total = len(books)

    if not quiet:
        print(f"=== Library Statistics ({total} books) ===\n")

    # Format breakdown
    format_counts: Counter = Counter()
    for b in books:
        for fmt in b["formats"] or []:
            format_counts[fmt.strip()] += 1
    print("Formats:")
    for fmt, count in format_counts.most_common():
        bar = "\u2588" * (count * 40 // total) if total else ""
        print(f"  {fmt:6s} {count:5d}  {bar}")

    # Rating distribution (derivation lives in cquarry.analytics)
    print("\nRatings:")
    dist = rating_distribution(db)
    rating_counts = {k: v for k, v in dist.items() if isinstance(k, float)}
    max_count = max(rating_counts.values()) if rating_counts else 0
    for stars in sorted(rating_counts.keys()):
        count = rating_counts[stars]
        bar = "\u2588" * (count * 40 // max_count) if max_count else ""
        star_str = "\u2605" * int(stars)
        print(f"  {star_str:5s} ({stars:.1f})  {count:5d}  {bar}")
    unrated = dist.get("unrated", 0)
    pct = f"{unrated * 100 / total:.1f}%" if total else "N/A"
    print(f"  Unrated:       {unrated:5d}  ({pct})")

    # Top authors
    author_counts: Counter = Counter()
    for b in books:
        if b["authors"]:
            author = normalize_author_display(b["authors"], primary_only=True)
            author_counts[author] += 1
    print(f"\nTop authors ({len(author_counts)} distinct):")
    for author, count in author_counts.most_common(10):
        print(f"  {author}: {count}")

    # Top tags
    tag_counts: Counter = Counter()
    for b in books:
        for t in b["tags"] or []:
            tag_counts[t.strip()] += 1
    print(f"\nTop tags ({len(tag_counts)} distinct):")
    for tag, count in tag_counts.most_common(15):
        print(f"  {tag}: {count}")

    # Tag taxonomy
    tags = db.get_all_tags()
    top_level: Counter = Counter()
    for t in tags:
        prefix = t.split(".")[0]
        top_level[prefix] += 1
    print(f"\nTag taxonomy ({len(tags)} tags):")
    for prefix, count in top_level.most_common():
        print(f"  {prefix}: {count} tags")

    # Series
    all_series = db.get_all_series()
    print(f"\nSeries: {len(all_series)} series tracked")
    print("Largest:")
    for s in sorted(all_series, key=lambda x: x["book_count"], reverse=True)[:10]:
        print(f"  {s['name']}: {s['book_count']} books")

    # Publisher
    pub_counts: Counter = Counter()
    for b in books:
        if b["publisher"]:
            pub_counts[b["publisher"]] += 1
    print(f"\nPublishers: {len(pub_counts)} distinct")
    print("Most represented:")
    for pub, count in pub_counts.most_common(10):
        print(f"  {pub}: {count}")

    # Language
    lang_counts: Counter = Counter()
    for b in books:
        for lang in b["languages"] or []:
            lang_counts[lang.strip()] += 1
    if len(lang_counts) > 1:
        print("\nLanguages:")
        for lang, count in lang_counts.most_common():
            print(f"  {lang}: {count}")

    # Cover status
    no_cover = sum(1 for b in books if not b["has_cover"])
    if no_cover:
        print(f"\nMissing covers: {no_cover}")

    # Recently added
    if not quiet:
        print("\nMost recently added:")
        by_date = sorted(books, key=lambda b: b["timestamp"] or "", reverse=True)
        for b in by_date[:5]:
            date = (b["timestamp"] or "")[:10]
            author = normalize_author_display(b["authors"], primary_only=True)
            print(f"  [{date}] {author} \u2014 {b['title']}")


def show_format_stats(db: CalibreDB, *, quiet: bool = False) -> None:
    """Display per-format book counts and total stored bytes."""
    stats = db.get_format_stats()
    total = sum(s["bytes"] for s in stats.values())
    count_total = sum(s["count"] for s in stats.values())
    print(f"{'Format':<10}{'Books':>8}{'Bytes':>16}")
    for fmt, s in sorted(stats.items()):
        print(f"{fmt:<10}{s['count']:>8}{s['bytes']:>16,}")
    print("-" * 34)
    print(f"{'TOTAL':<10}{count_total:>8}{total:>16,}")
