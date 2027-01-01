import csv
import os
import shlex
from collections import Counter
from collections.abc import Sequence
from fnmatch import fnmatchcase

from cquarry.db import CalibreDB
from cquarry.helpers import detect_series_gap_runs, is_safe_book_path
from cquarry.integrity import (
    LibraryListing,
    check_library_disk,
    find_authorless,
    find_bad_language_codes,
    find_coverless,
    find_deprecated_formats,
    find_formatless,
    find_invalid_uuids,
    find_low_res_covers,
    find_missing_cover_files,
    find_sentinel_pubdates,
    find_duplicate_books,
    find_duplicate_groups,
    find_untagged,
    find_unrated,
)

from cquarry_cli.modes.common import emit_json, format_gap_runs
from cquarry_cli.modes.detail import opf_drift_compare
from cquarry_cli.modes.fts import fts_staleness
from cquarry_cli.modes.treeaudit import print_tree_summary, tree_audit
from cquarry_cli.output import open_output, validate_output_file
from cquarry_cli.style import C_ERR, C_HEADER, C_TITLE, C_WARN, color


def _stream_opf_drift(path: str | None, book: dict) -> list[dict[str, object]]:
    """Sidecar drift from the bulk path index: stream the bytes, never
    touch the catalogue. An absent or unreadable sidecar reads as absent,
    the answer ``read_backup`` itself delivers."""
    if path is None:
        return []
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return []
    return opf_drift_compare(raw, book)


#: The #331 check catalog: canonical keys matching the --health JSON's
#: own check families, so `--health --check NAME` reads as the JSON key
#: it gates. `books` bundles the per-book predicates (they share one
#: pass over the catalogue); everything else gates its own collector.
CHECK_CATALOG: dict[str, str] = {
    "books": "per-book predicates: no_tags/unrated/no_author/no_file/"
    "deprecated_format_only/no_cover/cover_file_missing/low_res_cover",
    "duplicate": "duplicate_books groups",
    "series_gap": "missing series indices",
    "conversion_override": "manual conversion recipes",
    "invalid_uuid": "malformed uuid rows",
    "sentinel_pubdate": "unset-pubdate sentinels",
    "bad_language": "non-ISO language values",
    "fts_coverage": "full-text index staleness and gaps",
    "catalogue_integrity": "link-table drift",
    "opf_drift": "sidecar vs database metadata drift",
    "format_size_drift": "stored vs on-disk format sizes",
    "filesystem_checks": "the 12 Calibre tree checks",
}


#: The --duplicate-key grouping rules, shared by the CLI and the menu.
DUPLICATE_RULES = ("title_author", "fuzzy_title_author", "isbn", "format_hash")


def _validate_checks(checks: Sequence[str] | None) -> list[str]:
    """Unknown --check names are usage (exit 2 at the door); returns the
    requested keys in catalog order ([] when everything runs)."""
    if not checks:
        return []
    unknown = [name for name in checks if name not in CHECK_CATALOG]
    if unknown:
        raise ValueError(
            "unknown check name(s): "
            + ", ".join(sorted(unknown))
            + "; valid checks: "
            + ", ".join(CHECK_CATALOG)
        )
    return [name for name in CHECK_CATALOG if name in checks]


def collect_issues(
    db: CalibreDB,
    *,
    quiet: bool = False,
    duplicate_keys: Sequence[str] | None = None,
    checks: Sequence[str] | None = None,
    listing: LibraryListing | None = None,
) -> tuple[list[dict[str, str]], dict]:
    """Derive every audit row once for both renderers (the CSV audit
    and the --health digest). Returns (issues, extras); extras carries
    the FTS staleness report and the pending OPF queue, which are
    summarized rather than rendered as rows. ``checks`` (#331) names the
    only check families to run: unrequested collectors never execute
    (the expensive disk walk, the OPF streaming, the cover reads stay
    cold), and their JSON keys read as their skip sentinels instead of
    zero-findings. ``listing`` is passed to the tree audit, for a caller
    that walks the library too."""
    requested = set(checks or ())
    run_all = not requested

    def wanted(key: str) -> bool:
        return run_all or key in requested

    books = db.get_all_books()
    all_series = db.get_all_series() if wanted("series_gap") else []
    issues: list[dict[str, str]] = []

    # The per-book predicates live in cquarry.integrity now — one shared
    # definition of "incomplete" across the ecosystem; this frontend renders.
    # Flag names, per-book problem order, and the CSV shape are unchanged.
    DEPRECATED_FORMATS = {"MOBI", "LIT", "LRF", "DJVU", "PDB", "AZW"}
    books_wanted = wanted("books")
    untagged = set(find_untagged(db)) if books_wanted else set()
    unrated = set(find_unrated(db)) if books_wanted else set()
    authorless = set(find_authorless(db)) if books_wanted else set()
    formatless = set(find_formatless(db)) if books_wanted else set()
    deprecated = (
        set(find_deprecated_formats(db, DEPRECATED_FORMATS)) if books_wanted else set()
    )
    coverless = set(find_coverless(db)) if books_wanted else set()
    missing_covers = set(find_missing_cover_files(db)) if books_wanted else set()
    low_res = find_low_res_covers(db) if books_wanted else {}

    for b in books if books_wanted else ():
        problems: list[str] = []

        if b["id"] in untagged:
            problems.append("no_tags")
        if b["id"] in unrated:
            problems.append("unrated")
        if b["id"] in authorless:
            problems.append("no_author")
        if b["id"] in formatless:
            problems.append("no_file")
        elif b["id"] in deprecated:
            problems.append("deprecated_format_only")

        if b["id"] in coverless:
            problems.append("no_cover")
        elif b["id"] in missing_covers:
            problems.append("cover_file_missing")
        elif b["id"] in low_res:
            w, h = low_res[b["id"]]
            problems.append(f"low_res_cover({w}x{h})")

        if problems:
            issues.append(
                {
                    "id": str(b["id"]),
                    "title": b["title"] or "",
                    "author": b["author_sort"] or "",
                    "issue_type": "book",
                    "issues": ", ".join(problems),
                }
            )

    if wanted("duplicate") and duplicate_keys:
        books_by_id = {book["id"]: book for book in books}
        for group in find_duplicate_groups(db, keys=duplicate_keys):
            keeper = books_by_id[group.canonical_id]
            evidence = " / ".join(group.key)
            issues.append(
                {
                    "id": ", ".join(str(i) for i in group.book_ids),
                    "title": keeper["title"] or "",
                    "author": keeper["author_sort"] or "",
                    "issue_type": "duplicate",
                    "issues": (
                        f"duplicate_books ({group.rule}: {evidence}; "
                        f"canonical #{group.canonical_id})"
                    ),
                }
            )
    elif wanted("duplicate"):
        for (title, author), book_ids in find_duplicate_books(db).items():
            issues.append(
                {
                    "id": ", ".join(str(i) for i in book_ids),
                    "title": title,
                    "author": author,
                    "issue_type": "duplicate",
                    "issues": "duplicate_books",
                }
            )

    runs_by_series = {
        s["name"]: detect_series_gap_runs(s["indices"], s["max_index"])
        for s in all_series
    }
    for s in all_series:
        runs = runs_by_series.get(s["name"])
        if runs:
            # The compact runs render (#283): the capped list form can
            # hide a pathological series' true shape behind "..."-less
            # truncation, so the audit line carries the runs.
            issues.append(
                {
                    "id": "",
                    "title": s["name"],
                    "author": "",
                    "issue_type": "series_gap",
                    "issues": f"missing indices: {format_gap_runs(runs)}",
                }
            )

    # Manual conversion overrides (cquarry's get_conversion_profiles; the
    # frontend renders, never re-derives). The standalone
    # scripts/audit_conversion_overrides.py keeps its pipeable ids surface;
    # this is the audit's own view of the same drift.
    override_issues: list[dict[str, str]] = []
    book_names = {b["id"]: (b["title"] or "", b["author_sort"] or "") for b in books}
    for row in db.get_conversion_profiles() if wanted("conversion_override") else ():
        title, author = book_names.get(row["book"], ("", ""))
        override_issues.append(
            {
                "id": str(row["book"]),
                "title": title,
                "author": author,
                "issue_type": "conversion_override",
                "issues": f"[{row['format']}] recipe blob {row['data_size']} bytes",
            }
        )
    issues.extend(override_issues)

    # Metadata-quality rows (the routed bindery item, recorded 2026-09-12:
    # bindery counted 51 OPF-085 invalid-UUID warnings across this
    # library -- its view of the class cquarry owns). cquarry 1.21's
    # predicate, rendered the audit's way: one advisory row per book,
    # the stored value shown in brackets.
    # False positives: none by construction. A parseable UUID never
    # flags; an empty uuid (the pre-uuid-column reader degrade) and
    # hand-built garbage are reported as seen, not assumed away.
    uuid_values = {b["id"]: (b.get("uuid") or "") for b in books}
    uuid_rows: list[dict[str, str]] = []
    for bid in find_invalid_uuids(db) if wanted("invalid_uuid") else ():
        title, author = book_names.get(bid, ("", ""))
        value = uuid_values.get(bid, "")
        uuid_rows.append(
            {
                "id": str(bid),
                "title": title,
                "author": author,
                "issue_type": "invalid_uuid",
                "issues": f"invalid_uuid [{value or '(empty)'}]",
            }
        )
    issues.extend(uuid_rows)

    # Sentinel pubdates (cquarry 1.21's find_sentinel_pubdates): books
    # whose pubdate is Calibre's undefined-date sentinel (0101-01-01 or
    # its 0100-01-01 ancestor, the same pair the search engine and the
    # listing sort treat as dateless).
    # False positive: a genuine year-1/101 publication date would be
    # indistinguishable; nobody has one.
    pubdate_values = {b["id"]: (b.get("pubdate") or "") for b in books}
    sentinel_rows: list[dict[str, str]] = []
    for bid in find_sentinel_pubdates(db) if wanted("sentinel_pubdate") else ():
        title, author = book_names.get(bid, ("", ""))
        value = (pubdate_values.get(bid) or "")[:10]
        sentinel_rows.append(
            {
                "id": str(bid),
                "title": title,
                "author": author,
                "issue_type": "sentinel_pubdate",
                "issues": f"sentinel_pubdate [{value}]",
            }
        )
    issues.extend(sentinel_rows)

    # Bad language codes (cquarry 1.21's find_bad_language_codes): books
    # linked to a value that is not an ISO 639-2 code shape.
    # False positive: none from the shape check itself -- it demands
    # exactly three ASCII lowercase letters, so a valid but rare code
    # never flags; bare names ("English") and two-letter codes are the
    # smell the OPF linters flag.
    language_values = {b["id"]: (b.get("languages") or []) for b in books}
    language_rows: list[dict[str, str]] = []
    for bid in find_bad_language_codes(db) if wanted("bad_language") else ():
        title, author = book_names.get(bid, ("", ""))
        bad = [
            code
            for code in language_values.get(bid, [])
            if not (
                isinstance(code, str)
                and len(code) == 3
                and code.isascii()
                and code.isalpha()
                and code.islower()
            )
        ]
        language_rows.append(
            {
                "id": str(bid),
                "title": title,
                "author": author,
                "issue_type": "bad_language",
                "issues": f"bad_language [{', '.join(bad)}]",
            }
        )
    issues.extend(language_rows)

    # Filesystem-vs-database tree audit (Phase 19 A.3, CQ-native route):
    # book-level classes follow the active --restrict view, library-shape
    # classes (orphans, malformed dirs, root strays) are global. The
    # disk walk is the lane's most expensive collector (#331).
    if wanted("filesystem_checks"):
        issues.extend(tree_audit(db, quiet=quiet, listing=listing))

    # FTS coverage audit (Phase 19 B.6): one row per (book, format) in a
    # staleness class. With no sidecar the per-pair rows would be the
    # whole library, so the CSV stays silent and the prose summary
    # carries the never-indexed count instead.
    staleness = (
        fts_staleness(db)
        if wanted("fts_coverage")
        else {
            "sidecar_present": False,
            "never_indexed": [],
            "indexed_empty": [],
            "extraction_errors": {},
            "sidecar_missing_count": 0,
        }
    )
    if staleness["sidecar_present"]:
        for bid, fmt in staleness["never_indexed"]:
            title, author = book_names.get(bid, ("", ""))
            issues.append(
                {
                    "id": str(bid),
                    "title": title,
                    "author": author,
                    "issue_type": "fts_coverage",
                    "issues": f"fts_never_indexed [{fmt}]",
                }
            )
        for bid, fmt in staleness["indexed_empty"]:
            title, author = book_names.get(bid, ("", ""))
            issues.append(
                {
                    "id": str(bid),
                    "title": title,
                    "author": author,
                    "issue_type": "fts_coverage",
                    "issues": f"fts_indexed_empty [{fmt}]",
                }
            )
        for bid, fmts in staleness["extraction_errors"].items():
            title, author = book_names.get(bid, ("", ""))
            issues.append(
                {
                    "id": str(bid),
                    "title": title,
                    "author": author,
                    "issue_type": "fts_coverage",
                    "issues": f"fts_extraction_error [{', '.join(sorted(fmts))}]",
                }
            )
        for bid, fmt in staleness["stale_queued"]:
            title, author = book_names.get(bid, ("", ""))
            issues.append(
                {
                    "id": str(bid),
                    "title": title,
                    "author": author,
                    "issue_type": "fts_coverage",
                    "issues": f"fts_stale_queued [{fmt}]",
                }
            )

    # Catalogue integrity (issue #244, cquarry 2.10.1): the catalogue reader
    # blanks a books.path that would escape the library and drops format
    # rows it cannot resolve, so such a book reads as pathless or loses
    # its formats in every view. Either only comes from a damaged or
    # hostile metadata.db, so the book is named here rather than skipped.
    lib_root = os.path.dirname(os.path.abspath(db.db_path))
    stored_formats = (
        db.get_formats_bulk()
        if wanted("catalogue_integrity") or wanted("format_size_drift")
        else {}
    )
    catalogue_rows: list[dict[str, str]] = []
    for b in books if wanted("catalogue_integrity") else ():
        bid = b["id"]
        findings: list[str] = []
        if not is_safe_book_path(b.get("path")):
            findings.append("unsafe_book_path")
        resolvable = stored_formats.get(bid) or {}
        skipped = sorted(
            {
                str(fmt)
                for fmt in (b.get("formats") or [])
                if str(fmt).upper() not in resolvable
            }
        )
        if skipped:
            shown = ", ".join(fmt or "''" for fmt in skipped)
            findings.append(f"skipped_format_rows [{shown}]")
        if findings:
            title, author = book_names.get(bid, ("", ""))
            catalogue_rows.append(
                {
                    "id": str(bid),
                    "title": title,
                    "author": author,
                    "issue_type": "catalogue_integrity",
                    "issues": "; ".join(findings),
                }
            )

    # OPF-vs-DB drift and stored-vs-disk format size verification (#104):
    # only inspects books whose on-disk book directory actually exists so
    # synthetic metadata-only fixtures produce zero false positives. The
    # stored rows are the one bulk read above and the sidecar paths one
    # more (cquarry 2.13's backup_path_index, issue #248), so the
    # catalogue pays two queries for the lane instead of one per book
    # (issue #145); the sidecar bytes themselves stream per surviving
    # book.
    # The OPF streaming and size verification ride one book walk
    # (#248); either check requests the walk.
    drift_walk = wanted("opf_drift") or wanted("format_size_drift")
    backup_paths = db.backup_path_index() if drift_walk else {}
    opf_drift_rows: list[dict[str, str]] = []
    format_size_drift_rows: list[dict[str, str]] = []
    for b in books if drift_walk else ():
        rel_path = b.get("path") or ""
        if not rel_path:
            continue
        book_dir = os.path.join(lib_root, rel_path)
        if not os.path.isdir(book_dir):
            continue
        bid = b["id"]
        title, author = book_names.get(bid, ("", ""))
        drift = (
            _stream_opf_drift(backup_paths.get(bid), b) if wanted("opf_drift") else []
        )
        # #334: the `unrecognized` row is diagnostics (metadata the
        # engine never consumed), not a sidecar-vs-DB disagreement; the
        # audit worklist is for actionable drift, so it stays in
        # detail --opf and the restore report alone.
        drift = [d for d in drift if d["field"] != "unrecognized"]
        if drift:
            fields_str = ", ".join(str(d["field"]) for d in drift)
            opf_drift_rows.append(
                {
                    "id": str(bid),
                    "title": title,
                    "author": author,
                    "issue_type": "opf_drift",
                    "issues": f"opf_drift [{fields_str}]",
                }
            )
        for fmt_name, info in (
            sorted((stored_formats.get(bid) or {}).items())
            if wanted("format_size_drift")
            else ()
        ):
            path = info.get("path") or ""
            if not os.path.isfile(path):
                continue
            stored_size = info.get("size_bytes")
            try:
                disk_size = os.path.getsize(path)
            except OSError:
                continue
            if stored_size is None or disk_size == stored_size:
                continue
            format_size_drift_rows.append(
                {
                    "id": str(bid),
                    "title": title,
                    "author": author,
                    "issue_type": "format_size_drift",
                    "issues": (
                        f"format_size_drift [{fmt_name}: "
                        f"db={stored_size} disk={disk_size}]"
                    ),
                }
            )
    issues.extend(opf_drift_rows)
    issues.extend(format_size_drift_rows)
    issues.extend(catalogue_rows)

    return issues, {
        "checks_run": sorted(requested) or sorted(CHECK_CATALOG),
        "books": books,
        "series": all_series,
        "staleness": staleness,
        "dirtied": db.get_dirtied_books(),
        "override_issues": override_issues,
        "uuid_rows": uuid_rows,
        "sentinel_rows": sentinel_rows,
        "language_rows": language_rows,
        "opf_drift_rows": opf_drift_rows,
        "format_size_drift_rows": format_size_drift_rows,
        "catalogue_rows": catalogue_rows,
    }


def run_audit(
    db: CalibreDB,
    output: str,
    *,
    quiet: bool = False,
    duplicate_keys: Sequence[str] | None = None,
    checks: Sequence[str] | None = None,
) -> None:
    """Report library issues to CSV."""
    requested = _validate_checks(checks)
    output = validate_output_file(output, db.db_path)
    issues, extras = collect_issues(
        db, quiet=quiet, duplicate_keys=duplicate_keys, checks=requested
    )
    staleness = extras["staleness"]
    override_issues = extras["override_issues"]
    uuid_rows = extras["uuid_rows"]
    sentinel_rows = extras["sentinel_rows"]
    language_rows = extras["language_rows"]
    books = extras["books"]
    all_series = extras["series"]

    def ran(check: str) -> bool:
        return not requested or check in requested

    fieldnames = ["id", "title", "author", "issue_type", "issues"]
    with open_output(output, db.db_path) as (f, out_path):
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for row in issues:
            w.writerow(row)

    if not quiet:
        book_issues = [i for i in issues if i["issue_type"] == "book"]
        series_issues = [i for i in issues if i["issue_type"] == "series_gap"]
        duplicate_issues = [i for i in issues if i["issue_type"] == "duplicate"]

        issue_counts: Counter = Counter()
        for i in book_issues:
            for problem in i["issues"].split(", "):
                issue_counts[problem] += 1

        lib_uuid = db.get_library_uuid()
        provenance = f" (library {lib_uuid})" if lib_uuid else ""
        series = f", {len(all_series)} series" if ran("series_gap") else ""
        print(f"Audited {len(books)} books{series}.{provenance}")

        issue_str = f"{len(issues)} issues"
        if len(issues) > 0:
            issue_str = color(issue_str, C_ERR)
        print(f"Found {issue_str} total.\n")

        if issue_counts:
            print(color("Book issues:", C_HEADER))
            for problem, count in issue_counts.most_common():
                print(f"  {problem}: {count}")

        if duplicate_issues:
            print("\n" + color(f"Duplicates found: {len(duplicate_issues)}", C_WARN))
            for i in duplicate_issues[:10]:
                print(f"  {i['title']} by {i['author']} (IDs: {i['id']})")
                if duplicate_keys:
                    print(f"    {i['issues']}")

        if series_issues:
            print("\n" + color(f"Series with gaps: {len(series_issues)}", C_WARN))
            for i in series_issues[:10]:
                print(f"  {i['title']}: {i['issues']}")

        if override_issues:
            print(
                "\n"
                + color(
                    f"Manual conversion overrides: {len(override_issues)} book(s)",
                    C_WARN,
                )
            )
            for i in override_issues[:10]:
                print(f"  #{i['id']} {i['title']}: {i['issues']}")
            if len(override_issues) > 10:
                print(f"  ... and {len(override_issues) - 10} more")
            print(
                "  The recipe blobs are Calibre pickles; open the book's "
                "conversion dialog in Calibre to inspect or clear them."
            )

        if uuid_rows:
            print(
                "\n"
                + color(
                    f"Metadata quality: {len(uuid_rows)} invalid uuid(s)",
                    C_WARN,
                )
            )
            for i in uuid_rows[:10]:
                print(f"  #{i['id']} {i['title']}: {i['issues']}")
            if len(uuid_rows) > 10:
                print(f"  ... and {len(uuid_rows) - 10} more")

        if sentinel_rows:
            print(
                "\n"
                + color(
                    f"Metadata quality: {len(sentinel_rows)} sentinel "
                    "pubdate(s) (Calibre's undefined-date value)",
                    C_WARN,
                )
            )
            for i in sentinel_rows[:10]:
                print(f"  #{i['id']} {i['title']}: {i['issues']}")
            if len(sentinel_rows) > 10:
                print(f"  ... and {len(sentinel_rows) - 10} more")

        if language_rows:
            print(
                "\n"
                + color(
                    f"Metadata quality: {len(language_rows)} book(s) with a "
                    "non-ISO-639-2 language value",
                    C_WARN,
                )
            )
            for i in language_rows[:10]:
                print(f"  #{i['id']} {i['title']}: {i['issues']}")
            if len(language_rows) > 10:
                print(f"  ... and {len(language_rows) - 10} more")

        for key, label in (
            ("opf_drift_rows", "OPF drift"),
            ("format_size_drift_rows", "Format size drift"),
            ("catalogue_rows", "Catalogue integrity"),
        ):
            rows = extras[key]
            if rows:
                print("\n" + color(f"{label}: {len(rows)} finding(s)", C_WARN))
                for issue in rows[:10]:
                    print(f"  #{issue['id']} {issue['title']}: {issue['issues']}")
                if len(rows) > 10:
                    print(f"  ... and {len(rows) - 10} more")

        # Books whose sidecar .opf Calibre will regenerate at next startup
        # (its metadata_dirtied queue — external writes land here).
        dirtied = extras["dirtied"]
        if dirtied:
            print(
                "\n"
                + color(f"Pending OPF sync: {len(dirtied)} book(s)", C_WARN)
                + " (regenerated by Calibre at its next startup)"
            )
            titles = {b["id"]: b["title"] for b in books}
            for bid in dirtied[:10]:
                print(f"  #{bid} {titles.get(bid, '?')}")
            if len(dirtied) > 10:
                print(f"  ... and {len(dirtied) - 10} more")

        if ran("filesystem_checks"):
            print_tree_summary(
                [i for i in issues if i["issue_type"] == "tree"], quiet=quiet
            )
        else:
            print(
                "\nFilesystem tree: not checked (--check filesystem_checks to run it)"
            )

        fts_rows = [i for i in issues if i["issue_type"] == "fts_coverage"]
        if not ran("fts_coverage"):
            print("FTS coverage: not checked (--check fts_coverage to run it)")
        elif staleness["sidecar_present"]:
            counts = Counter(r["issues"].split(" [")[0] for r in fts_rows)
            if counts:
                print(
                    "\n"
                    + color(
                        f"FTS coverage: {len(fts_rows)} finding(s)",
                        C_WARN,
                    )
                )
                for cls, count in counts.most_common():
                    print(f"  {cls}: {count}")
        else:
            never = len(staleness["never_indexed"])
            print(
                "\n"
                + color(
                    f"FTS sidecar absent ({never} text-capable "
                    "format(s) never indexed; run --fts-status)",
                    C_WARN,
                )
            )

        print(f"\nFull report: {color(out_path, C_TITLE)}")


def _health_suggestions(db_path, issues, dirtied) -> dict[str, str]:
    prefix = ["cquarry", "--db", db_path]
    suggestions = {}
    if dirtied:
        suggestions["pending_opf_sync"] = shlex.join([*prefix, "run", "flush"])
    if any(row["issue_type"] == "opf_drift" for row in issues):
        suggestions["opf_drift"] = shlex.join(
            [*prefix, "run", "backup-metadata", "--all"]
        )
    size_ids = sorted(
        {int(row["id"]) for row in issues if row["issue_type"] == "format_size_drift"}
    )
    if size_ids:
        suggestions["format_size_drift"] = shlex.join(
            [*prefix, "reconcile", "--id", ",".join(map(str, size_ids))]
        )
    cover_ids = sorted(
        int(row["id"])
        for row in issues
        if row["issue_type"] == "book" and "no_cover" in row["issues"].split(", ")
    )
    if cover_ids:
        suggestions["coverless"] = shlex.join(
            [*prefix, "run", "cover-source", "--ids", ",".join(map(str, cover_ids))]
        )
    return suggestions


def show_health(
    db: CalibreDB,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    fail_on_findings: bool = False,
    output: str | None = None,
    suggest: bool = False,
    ignore_names: Sequence[str] = (),
    checks: Sequence[str] | None = None,
) -> int:
    """The one-shot health digest: every audit class's row count in a
    short form, always exit 0 by default (a dashboard, not --audit's
    CSV). Book-level classes follow the active --restrict view;
    library-shape classes stay global, exactly as in --audit, because
    both renderers consume the same collect_issues derivation.

    ``fmt="json"`` serializes the counts dict instead of the prose
    dashboard, an annotations-dirtied line rides beside the OPF one
    (cquarry 1.23's get_annotations_dirtied_books), and
    ``fail_on_findings`` flips the exit to 1 when anything was found
    (opt-in: scripts that gate on the exit code ask for it). ``checks``
    (#331) names the only check families to run; the JSON payload carries
    ``checks_run`` so a skipped check never reads as zero-findings."""
    requested = _validate_checks(checks)
    origin = getattr(db, "origin", db)
    # The disk walk is the filesystem_checks family's collector (#331):
    # a skipped walk reads as checked-nothing, never as clean.
    fs_wanted = not requested or "filesystem_checks" in requested
    # Two checks read the same folders, so they share one listing (#538).
    listing = LibraryListing(origin) if fs_wanted else None
    issues, extras = collect_issues(
        db, quiet=quiet or fmt == "json", checks=requested, listing=listing
    )

    def ignored(path: str) -> bool:
        return any(
            fnmatchcase(name, pattern)
            for name in path.split("/")
            for pattern in ignore_names
        )

    if ignore_names:
        issues = [
            row
            for row in issues
            if row["issue_type"] != "tree" or not ignored(row["title"])
        ]
    # Classify against the whole catalogue first, then narrow only findings
    # attached to live books. Global directory findings remain visible.
    disk = (
        check_library_disk(
            origin, name_ignores=ignore_names, parity=True, listing=listing
        )
        if fs_wanted
        else {}
    )
    selected = db.all_ids()
    live = origin.all_ids() if db is not origin else selected
    filesystem_checks = {
        category: sum(
            (entry["book_id"] in selected or entry["book_id"] not in live)
            and not ignored(entry["path"])
            for entry in entries
        )
        for category, entries in disk.items()
    }
    books = extras["books"]
    staleness = extras["staleness"]
    dirtied = extras["dirtied"]
    try:
        annotations_dirtied = len(db.get_annotations_dirtied_books())
    except Exception:
        # the sidecar-backed queue is optional; absent == empty
        annotations_dirtied = 0

    by_type: Counter = Counter(i["issue_type"] for i in issues)
    book_rows = [i for i in issues if i["issue_type"] == "book"]
    problem_counts: Counter = Counter()
    for row in book_rows:
        for problem in row["issues"].split(", "):
            problem_counts[problem] += 1

    findings = len(issues)
    status = (
        1
        if fail_on_findings
        and (findings or (fs_wanted and any(filesystem_checks.values())))
        else 0
    )
    suggestions = _health_suggestions(db.db_path, issues, dirtied) if suggest else {}

    if fmt == "json":
        payload = {
            "library_uuid": db.get_library_uuid(),
            "checks_run": extras.get("checks_run") or sorted(CHECK_CATALOG),
            "books": len(books),
            "issue_count": findings,
            "book_issues": len(book_rows),
            "problem_counts": dict(problem_counts),
            "duplicate_groups": by_type["duplicate"],
            "series_gaps": by_type["series_gap"],
            "conversion_overrides": by_type["conversion_override"],
            "metadata_quality": {
                "invalid_uuids": len(extras["uuid_rows"]),
                "sentinel_pubdates": len(extras["sentinel_rows"]),
                "bad_language_values": len(extras["language_rows"]),
            },
            "filesystem_tree_findings": by_type["tree"],
            "filesystem_checks": filesystem_checks,
            "fts_coverage_findings": by_type["fts_coverage"],
            "fts_sidecar_present": staleness["sidecar_present"],
            "opf_drift": len(extras.get("opf_drift_rows") or ()),
            "format_size_drift": len(extras.get("format_size_drift_rows") or ()),
            "catalogue_integrity": len(extras.get("catalogue_rows") or ()),
            "pending_opf_sync": len(dirtied),
            "pending_annotations_sync": annotations_dirtied,
        }
        # #331: a skipped family's keys read as null, never as
        # zero-findings; checks_run names what ran.
        skipped_keys = {
            "books": ("book_issues", "problem_counts"),
            "duplicate": ("duplicate_groups",),
            "series_gap": ("series_gaps",),
            "conversion_override": ("conversion_overrides",),
            "invalid_uuid": ("metadata_quality",),
            "sentinel_pubdate": ("metadata_quality",),
            "bad_language": ("metadata_quality",),
            "fts_coverage": ("fts_coverage_findings", "fts_sidecar_present"),
            "catalogue_integrity": ("catalogue_integrity",),
            "opf_drift": ("opf_drift",),
            "format_size_drift": ("format_size_drift",),
            "filesystem_checks": ("filesystem_tree_findings", "filesystem_checks"),
        }
        requested = extras.get("checks_run") or sorted(CHECK_CATALOG)
        if len(requested) < len(CHECK_CATALOG):
            touched = {
                key
                for family, keys in skipped_keys.items()
                if family in requested
                for key in keys
            }
            all_family_keys = {key for keys in skipped_keys.values() for key in keys}
            for key in all_family_keys - touched - {"library_uuid", "checks_run"}:
                payload[key] = None
            quality = payload["metadata_quality"]
            for family, key in (
                ("invalid_uuid", "invalid_uuids"),
                ("sentinel_pubdate", "sentinel_pubdates"),
                ("bad_language", "bad_language_values"),
            ):
                if quality is not None and family not in requested:
                    quality[key] = None
        if suggest:
            payload["suggestions"] = suggestions
        # --output works on the JSON path (#102); stdout stays
        # byte-identical without it.
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2, ensure_ascii=True)
        return status
    if quiet:
        for code, command in suggestions.items():
            print(f"  {code}: {command}")
        # quiet scripts still gate on the exit code when asked
        return status

    print(f"=== Library health ({len(books)} books) ===")
    lib_uuid = db.get_library_uuid()
    if lib_uuid:
        print(f"library {lib_uuid}")

    checked = set(requested or CHECK_CATALOG)

    def count(family: str) -> str:
        return str(by_type[family]) if family in checked else "not checked"

    if "books" not in checked:
        print("  book issues          : not checked")
    elif book_rows:
        top = ", ".join(f"{p} {n}" for p, n in problem_counts.most_common(5))
        print(f"  book issues          : {len(book_rows)} book(s) ({top})")
    else:
        print("  book issues          : none")
    print(f"  duplicate groups     : {count('duplicate')}")
    print(f"  series gaps          : {count('series_gap')}")
    print(f"  conversion overrides : {count('conversion_override')}")
    print(f"  OPF drift            : {count('opf_drift')}")
    print(f"  Format size drift    : {count('format_size_drift')}")
    print(f"  Catalogue integrity  : {count('catalogue_integrity')}")
    quality = [
        f"{len(extras[rows])} {label}" if family in checked else f"{label} not checked"
        for family, rows, label in (
            ("invalid_uuid", "uuid_rows", "invalid uuid(s)"),
            ("sentinel_pubdate", "sentinel_rows", "sentinel pubdate(s)"),
            ("bad_language", "language_rows", "bad language value(s)"),
        )
    ]
    if checked.isdisjoint({"invalid_uuid", "sentinel_pubdate", "bad_language"}):
        quality = ["not checked"]
    print(f"  metadata quality     : {', '.join(quality)}")
    tree_count = by_type["tree"]
    if not fs_wanted:
        print("  filesystem tree      : not checked")
        print("  Calibre filesystem checks: not checked")
    else:
        print(
            f"  filesystem tree      : {tree_count} finding(s)"
            if tree_count
            else "  filesystem tree      : no discrepancies"
        )
        print("  Calibre filesystem checks")
        for category, found in filesystem_checks.items():
            print(f"    {category}: {found}")
    if "fts_coverage" not in checked:
        print("  FTS coverage         : not checked")
    elif staleness["sidecar_present"]:
        print(f"  FTS coverage         : {by_type['fts_coverage']} finding(s)")
    else:
        never = len(staleness["never_indexed"])
        print(
            f"  FTS coverage         : sidecar absent ({never} text-capable "
            "format(s) never indexed)"
        )
    print(f"  pending OPF sync     : {len(dirtied)} book(s)")
    print(f"  pending annotations  : {annotations_dirtied} book(s)")
    print("  Full detail: --audit (CSV); tree/metadata rows carry their own views.")
    if suggestions:
        print("  Suggested commands (dry run):")
        for code, command in suggestions.items():
            print(f"    {code}: {command}")
    return status
