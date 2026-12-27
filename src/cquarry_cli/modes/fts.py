"""The --fts content search and the index-staleness report (Phase 19 A.1).

Content search reads Calibre's ``full-text-search.db`` sidecar: the
plain ``books_text`` table only, no FTS5 machinery (the index tables
use a custom tokenizer and are unqueryable outside Calibre). The search
itself goes through cquarry's ``search_book_text`` (case- and
accent-folded, restrict-aware), coverage comes through cquarry's
``get_text_extractions``, and the dirtied queue reads cquarry's
``get_dirtied_formats()`` (cquarry 1.24): the raw sidecar read this
module used to carry was the frontend tier's one recorded raw-SQL
exception until the promotion fired with the fts-index verb. The
evidence-backed variant rides cquarry 2.25.0's
``search_text_evidence()`` (#422): every indexed file in scope is
hashed against its extraction, so the report can say whether a
no-matches answer can be trusted at all.
"""

import os
import sys

from cquarry.db import CalibreDB
from cquarry.fulltext import search_text_evidence

from cquarry_cli.modes.common import emit_json
from cquarry_cli.output import open_output
from cquarry_cli.restrict import RestrictedView
from cquarry_cli.style import C_DIM, C_HEADER, C_WARN, color

# Formats Calibre's text extractor can index. Conservative by design: a
# format outside this set is never reported as "never indexed" (the
# false-positive note for the coverage audit).
TEXT_INDEX_FORMATS = {
    "EPUB",
    "PDF",
    "MOBI",
    "AZW3",
    "AZW",
    "DOCX",
    "RTF",
    "TXT",
    "TXTZ",
    "FB2",
    "HTMLZ",
    "LIT",
    "PDB",
    "MD",
    "MARKDOWN",
}


def fts_sidecar_path(db_path: str) -> str:
    return os.path.join(
        os.path.dirname(os.path.abspath(db_path)), "full-text-search.db"
    )


def fts_staleness(db: CalibreDB) -> dict:
    """Coverage classes over the sidecar, per (book, format) pair.

    ``never_indexed``: a text-capable format in the data table with no
    ``books_text`` row. ``indexed_empty``: a row with zero extracted text
    and no error (a genuinely textless document). ``extraction_errors``:
    rows with a non-empty ``err_msg``. ``stale_queued``: pairs in the
    sidecar's ``dirtied_formats`` table, i.e. queued for re-index after
    the file changed (the "stale hash" class). All four are restricted
    by the active view when --restrict is in play.
    """
    wanted: dict[int, set[str]] = {}
    for b in db.get_all_books():
        fmts = {f.upper() for f in (b["formats"] or []) if f}
        text_fmts = fmts & TEXT_INDEX_FORMATS
        if text_fmts:
            wanted[b["id"]] = text_fmts

    indexed: set[tuple[int, str]] = set()
    empty: list[tuple[int, str]] = []
    errors: dict[int, dict[str, str]] = {}
    queued: set[tuple[int, str]] = set()
    for row in db.get_text_extractions():
        fmt = (row["format"] or "").upper()
        pair = (row["book"], fmt)
        indexed.add(pair)
        msg = (row.get("err_msg") or "").strip()
        if msg:
            errors.setdefault(row["book"], {})[fmt] = msg
        elif not row["text_size"]:
            empty.append(pair)
    sidecar = fts_sidecar_path(db.db_path)
    if os.path.exists(sidecar):
        queued = {(book, (fmt or "").upper()) for book, fmt in db.get_dirtied_formats()}

    never = sorted(
        (bid, fmt)
        for bid, fmts in wanted.items()
        for fmt in fmts
        if (bid, fmt) not in indexed
    )
    empty = sorted(p for p in empty if p[0] in wanted and p[1] in wanted[p[0]])
    errors = {bid: fmts for bid, fmts in errors.items() if bid in wanted}
    stale = sorted(p for p in queued if p[0] in wanted and p[1] in wanted[p[0]])
    return {
        "sidecar_present": os.path.exists(sidecar),
        "never_indexed": never,
        "indexed_empty": empty,
        "extraction_errors": errors,
        "stale_queued": stale,
    }


def _label(pair: tuple[int, str], titles: dict[int, str]) -> str:
    bid, fmt = pair
    return f"  #{bid} {titles.get(bid, '?')} [{fmt}]"


def print_staleness(db: CalibreDB, report: dict, titles: dict[int, str]) -> None:
    never, empty, stale = (
        report["never_indexed"],
        report["indexed_empty"],
        report["stale_queued"],
    )
    if not report["sidecar_present"]:
        print(
            color(
                "No full-text-search.db sidecar found: Calibre's text index "
                "has never been built in this library.",
                C_WARN,
            )
        )
    if never:
        print(color(f"Never indexed: {len(never)}", C_WARN))
        for pair in never[:15]:
            print(_label(pair, titles))
        if len(never) > 15:
            print(f"  ... and {len(never) - 15} more")
    if empty:
        print(color(f"Indexed empty (no extractable text): {len(empty)}", C_WARN))
        for pair in empty[:15]:
            print(_label(pair, titles))
        if len(empty) > 15:
            print(f"  ... and {len(empty) - 15} more")
    if stale:
        print(
            color(
                f"Stale, queued for re-index (dirtied_formats): {len(stale)}",
                C_WARN,
            )
        )
        for pair in stale[:15]:
            print(_label(pair, titles))
        if len(stale) > 15:
            print(f"  ... and {len(stale) - 15} more")
    if report["extraction_errors"]:
        total = sum(len(fmts) for fmts in report["extraction_errors"].values())
        print(color(f"Extraction errors: {total}", C_WARN))
        for bid, fmts in list(report["extraction_errors"].items())[:10]:
            print(f"  #{bid} {titles.get(bid, '?')} [{', '.join(sorted(fmts))}]")
        if len(report["extraction_errors"]) > 10:
            print(f"  ... and {len(report['extraction_errors']) - 10} more")
    if never or empty or stale or report["extraction_errors"]:
        return
    if report["sidecar_present"]:
        print(color("Index coverage looks complete for text-capable formats.", C_DIM))


def run_fts_search(
    db: CalibreDB,
    query: str,
    output: str | None = None,
    *,
    fmt: str | None = None,
    fts_fmt: str | None = None,
    snippets: bool = False,
    quiet: bool = False,
) -> int:
    """Content search over the sidecar's extracted text. Returns exit code."""
    if not query.strip():
        print("ERROR: --fts needs a non-empty query.", file=sys.stderr)
        return 2
    try:
        matches = db.search_book_text(
            query, fmt=fts_fmt, snippets=snippets, snippet_size=20
        )
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    books = {b["id"]: b for b in db.get_all_books() if b["id"] in matches}
    rows = []
    for bid in sorted(books):
        b = books[bid]
        row: dict = {
            "id": bid,
            "title": b["title"] or "",
            "authors": b["authors"] or [],
            "formats": sorted(matches[bid]),
        }
        if snippets:
            row["snippets"] = {
                fmt_name: matches[bid][fmt_name] for fmt_name in row["formats"]
            }
        rows.append(row)

    if fmt is not None and fmt != "json":
        print("ERROR: --fts supports --format json only.", file=sys.stderr)
        return 2

    if fmt == "json":
        emit_json(
            rows,
            output,
            db.db_path,
            quiet=quiet,
            status=f"Exported {len(rows)} content matches to: {{dest}}",
            indent=2,
            ensure_ascii=False,
        )
        return 0

    with open_output(output, db.db_path) as (stream, out_path):
        stream.write(f"FTS Content Search: {query!r} ({len(rows)} books)\n")
        for row in rows:
            author = row["authors"][0] if row["authors"] else "?"
            stream.write(
                f"  #{row['id']} {row['title']} \u2014 {author} "
                f"[{','.join(row['formats'])}]\n"
            )
            if snippets and row.get("snippets"):
                for fmt_name, snip in row["snippets"].items():
                    stream.write(f"      [{fmt_name}] {snip}\n")

    if not quiet:
        print(f"{len(rows)} book(s) with matching content.")
        titles = {b["id"]: b["title"] or "" for b in db.get_all_books()}
        print()
        print_staleness(db, fts_staleness(db), titles)
        if out_path:
            print(f"\nFull report: {color(out_path, C_HEADER)}")
    return 0


def run_fts_evidence(
    db: CalibreDB,
    query: str,
    output: str | None = None,
    *,
    fmt: str | None = None,
    fts_fmt: str | None = None,
    max_books: int = 500,
    snippets: bool = False,
    quiet: bool = False,
) -> int:
    """The evidence-backed content search (#422): whether the answer about
    ``query`` can be relied on.

    Every indexed file in scope is hashed against its extraction; the
    outcome is ``found`` (a verified match), ``no_matches`` (complete
    coverage) or ``inconclusive`` (coverage is incomplete, so an empty
    answer cannot be trusted), with a status and reason for each format.
    Returns exit code."""
    if not query.strip():
        print("ERROR: --fts needs a non-empty query.", file=sys.stderr)
        return 2
    if max_books < 1:
        print("ERROR: --fts-max-books needs a positive integer.", file=sys.stderr)
        return 2
    if fmt is not None and fmt != "json":
        print("ERROR: --fts supports --format json only.", file=sys.stderr)
        return 2

    if isinstance(db, RestrictedView):
        scope = sorted(db.restrict_ids)
    else:
        scope = [b["id"] for b in db.get_all_books()]
    if not scope:
        print(
            "ERROR: --fts-evidence needs at least one book in scope.",
            file=sys.stderr,
        )
        return 2
    if len(scope) > max_books:
        print(
            f"ERROR: --fts-evidence hashes every indexed file in scope, and "
            f"{len(scope)} books are selected: more than --fts-max-books "
            f"{max_books}. Narrow the scope with --restrict or raise the cap.",
            file=sys.stderr,
        )
        return 2

    try:
        report = search_text_evidence(
            db,
            query,
            book_ids=scope,
            formats=None if fts_fmt is None else [fts_fmt],
            max_books=max_books,
        )
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    if fmt == "json":
        payload = report.to_dict()
        referenced = {m.book_id for m in report.matches}
        referenced.update(e.book_id for e in report.coverage.entries)
        referenced.update(report.coverage.uncovered_ids)
        payload["books"] = {
            str(b["id"]): {"title": b["title"] or "", "authors": b["authors"] or []}
            for b in sorted(db.get_all_books(), key=lambda b: b["id"])
            if b["id"] in referenced
        }
        emit_json(
            payload,
            output,
            db.db_path,
            quiet=quiet,
            status="Exported the FTS evidence report to: {dest}",
            indent=2,
            ensure_ascii=False,
        )
        return 0

    with open_output(output, db.db_path) as (stream, out_path):
        stream.write(f"FTS Evidence Report: {query!r} \u2014 {report.outcome}\n")
        if report.outcome == "found":
            stream.write(
                f"  {report.total_matches} match(es), "
                f"{report.verified_matches} verified against the current file.\n"
            )
        elif report.total_matches:
            stream.write(
                f"  Inconclusive: {report.total_matches} match(es) found, but none "
                "in text that is verified against the current file.\n"
            )
        elif report.outcome == "no_matches":
            stream.write(
                "  No matches. Coverage over the scope is complete, so the "
                "empty answer can be trusted.\n"
            )
        else:
            stream.write(
                "  Inconclusive: coverage is incomplete, so a no-matches "
                "answer cannot be trusted.\n"
            )
        stream.write(
            f"  Sidecar: {report.coverage.sidecar}; "
            f"{len(report.coverage.entries)} format(s) in scope, "
            f"{len(report.coverage.uncovered_ids)} book(s) with none.\n"
        )
        held = [e for e in report.coverage.entries if e.status != "verified"]
        if held:
            stream.write("  Formats whose evidence cannot back the answer:\n")
            for e in held:
                detail = f" \u2014 {e.reason}" if e.reason else ""
                stream.write(f"    #{e.book_id} {e.format}: {e.status}{detail}\n")
        if report.coverage.uncovered_ids:
            stream.write(
                "  No indexed format in scope: "
                + ", ".join(f"#{i}" for i in report.coverage.uncovered_ids)
                + "\n"
            )
        if report.matches:
            books = {b["id"]: b for b in db.get_all_books()}
            stream.write("  Matches:\n")
            for m in report.matches:
                book = books.get(m.book_id, {})
                author = (book.get("authors") or ["?"])[0]
                status = "" if m.status == "verified" else f" ({m.status})"
                stream.write(
                    f"    #{m.book_id} {book.get('title') or '?'} \u2014 {author} "
                    f"[{m.format}]{status}\n"
                )
                if snippets and m.snippet:
                    stream.write(f"        {m.snippet}\n")
            left = report.total_matches - len(report.matches)
            if left > 0:
                stream.write(f"    ... and {left} more match(es) not listed\n")

    if not quiet:
        print(
            f"FTS evidence: {report.outcome} "
            f"({report.total_matches} match(es), {report.verified_matches} verified)."
        )
        if out_path:
            print(f"Full report: {color(out_path, C_HEADER)}")
    return 0


def run_fts_status(
    db: CalibreDB,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
) -> None:
    """The index-staleness report on its own (the --fts tail, standalone)."""
    report = fts_staleness(db)
    origin = getattr(db, "origin", db)
    enabled = origin.is_fts_enabled()
    queued, total = origin.fts_indexing_progress()
    if fmt == "json":
        payload = {
            "indexing_enabled": enabled,
            "indexing_progress": {"queued_formats": queued, "total_formats": total},
            "sidecar_present": report["sidecar_present"],
            "never_indexed": [
                {"book": bid, "format": f} for bid, f in report["never_indexed"]
            ],
            "indexed_empty": [
                {"book": bid, "format": f} for bid, f in report["indexed_empty"]
            ],
            "stale_queued": [
                {"book": bid, "format": f} for bid, f in report["stale_queued"]
            ],
            "extraction_errors": {
                str(bid): fmts for bid, fmts in report["extraction_errors"].items()
            },
            "text_index_formats": sorted(TEXT_INDEX_FORMATS),
        }
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return
    titles = {b["id"]: b["title"] or "" for b in db.get_all_books()}
    if not quiet:
        print(color("=== FTS Index Status ===", C_HEADER))
        print(f"Indexing preference: {'enabled' if enabled else 'disabled'}")
        if report["sidecar_present"]:
            print(
                f"Extraction queue: {queued} of {total} catalogue format(s) (whole library)"
            )
        print()
    print_staleness(db, report, titles)
    if not quiet:
        print()
        print(
            "Text-capable formats audited: "
            + ", ".join(sorted(TEXT_INDEX_FORMATS)).lower()
        )
        print(
            color(
                "Advisory: the extractor set is conservative; formats outside "
                "it are never reported as never indexed.",
                C_DIM,
            )
        )
