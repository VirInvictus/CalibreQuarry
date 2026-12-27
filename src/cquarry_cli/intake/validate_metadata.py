"""
validate_metadata.py: an integrity linter for a Calibre `metadata.db`, with an
optional opinionated mode driven by a taxonomy file.

Two layers:

  * Integrity checks (always on, zero config). Taxonomy-agnostic, schema-level
    problems Calibre's UI and `cquarry --audit` do not surface: books with no
    language, duplicate ISBNs, placeholder/unparseable pubdates, junk
    identifier types, ISBN-10s filed as Amazon IDs, orphaned custom-column
    links. Safe to point at any library; needs no configuration.

  * Opinionated checks (on when a taxonomy is loaded). A `taxonomy.json`
    describes your tag tree, publisher consolidations, and identifier vocab,
    and these checks enforce it: every tag must be declared, alias publishers
    must be merged, and fiction should not be PDF-only. See
    `taxonomy.example.json` for a comprehensive, ready-to-adapt template.

Companion to audit_drm.py and external EPUB content auditors.
This script audits the Calibre *database* (metadata.db); and never opens a
book file. `cquarry --audit` covers curation gaps (untagged, unrated,
coverless, duplicates, series gaps); this is scoped to what it does not, so the
two do not overlap. Strictly read-only (`mode=ro`); it makes no changes.

Run from inside a Calibre library directory, or pass a path:
    cquarry validate                  # integrity checks on ./metadata.db
    cquarry validate ~/Calibre        # a library directory
    cquarry validate path/to/metadata.db
    cquarry validate --strict         # also flag non-canonical identifier types
    cquarry validate --quiet          # only problems; truncate long lists

Opinionated mode turns on automatically when a `taxonomy.json` sits next to the
library (or the script, or the working directory), or is passed explicitly:
    cp taxonomy.example.json taxonomy.json         # then edit it to match your tree
    cquarry validate --taxonomy taxonomy.json
    cquarry validate --no-taxonomy     # force integrity-only

Checks (ERROR = bad data Calibre or tooling can trip on; WARNING = hygiene):
    EVERY_BOOK_LANGUAGE       (E)  book has no language record
    NO_DUPLICATE_ISBN         (E)  one ISBN attached to more than one book
    PUBDATE_PARSEABLE         (E)  pubdate does not parse as a date
    ID_TYPE_FORBIDDEN         (E)  identifier type is junk (url, uri, guid, isbn13, ...)
    TAG_IN_SPEC               (E)  tag in use is not declared in the taxonomy   [opinionated]
    NO_SENTINEL_PUBDATE       (W)  pubdate is Calibre's 0101-01-01 or 0100-01-01 placeholder
    AMAZON_IS_ISBN10          (W)  an ISBN-10 is filed under amazon / mobi-asin
    ID_TYPE_UNDECLARED        (W)  identifier type outside the canonical set (--strict/taxonomy)
    ORPHAN_CC_LINKS           (W)  custom-column link rows pointing at deleted books
    AUTHOR_SORT_ORPHAN        (W)  author_sort matching none of the book's authors
    AUTHOR_SORT_NOT_INVERTED  (W)  author_sort identical to the display name (never inverted)
    INVALID_ISBN              (W)  stored ISBN placeholder or failed check digit
    PUBLISHER_NOT_CONSOLIDATED (W) an alias publisher should be merged into its canonical [opinionated]
    FORMAT_FICTION_PDF        (W)  a fiction book is PDF-only (no EPUB)            [opinionated]

Exit codes:
    0 = clean (no errors; warnings do not fail the run)
    1 = one or more errors found
    2 = setup error (metadata.db not found/unreadable, or a bad taxonomy file)

Stdlib plus vir_tui (the shared terminal helpers); no other dependencies. A locked
    database (Calibre open) is handled by reading a temporary
copy, mirroring how the cquarry package degrades.
"""

import argparse
import sys
from pathlib import Path

import json
import re
import shlex
import sqlite3
from typing import Any
from cquarry.db import CalibreDB
from cquarry.helpers import SENTINEL_DATE_PREFIXES, isbn_check_digit_is_valid
from cquarry_cli.intake.common import (
    is_placeholder_isbn10,
    report_db_path,
    resolve_db_path,
)
from cquarry_cli.output import open_output


from vir_tui import core as ui

# ANSI color codes delegated to vir_tui.core (honors NO_COLOR, TTY, themes).
RED = ui.RED
YELLOW = ui.YELLOW
GREEN = ui.GREEN
BOLD = ui.BOLD

# Defaults used when no taxonomy is loaded (a taxonomy may override both).
# Identifier types that are never legitimate: web locators, opaque GUIDs, and
# the many ways an ISBN gets mis-typed instead of going in the `isbn` field.
DEFAULT_FORBIDDEN_TYPES = frozenset(
    {
        "url",
        "uri",
        "urn",
        "guid",
        "id",
        "revision",
        "created",
        "genre",
        "author_origin",
        "notes_images",
        "maxpg",
        "grvotes",
        "grrating",
        "isbn-13",
        "isbn-10",
        "isbn13",
        "isbn10",
        "eisbn",
        "ean",
        "sbn",
        "urnisbn",
    }
)

# Identifier types recognised as legitimate; --strict (or a taxonomy) flags
# everything else as ID_TYPE_UNDECLARED. Deliberately broad so a normal library
# stays quiet.
DEFAULT_CANONICAL_TYPES = frozenset(
    {
        "isbn",
        "amazon",
        "amazon_uk",
        "amazon_de",
        "amazon_fr",
        "amazon_es",
        "amazon_it",
        "amazon_ca",
        "amazon_jp",
        "amazon_in",
        "mobi-asin",
        "goodreads",
        "google",
        "storygraph",
        "openlibrary",
        "isfdb",
        "isfdb-title",
        "kobo",
        "barnesnoble",
        "fictiondb",
        "doi",
        "oclc",
        "lccn",
        "hardcover",
        "hardcover-edition",
        "librarything",
        "douban",
        "dnb",
        "worldcat",
        "issn",
    }
)


class Reporter:
    """Collects findings, grouped by check code, into errors and warnings."""

    def __init__(self, *, suggest_for: Path | None = None) -> None:
        self.suggest_for = suggest_for
        self.suggestions: dict[tuple[str, str], str] = {}
        self.errors: list[tuple[str, str]] = []
        self.warnings: list[tuple[str, str]] = []

    def add_suggestion(self, code: str, message: str, *argv: str) -> None:
        if self.suggest_for is not None:
            self.suggestions[code, message] = shlex.join(
                ["cquarry", "--db", str(self.suggest_for), *argv]
            )

    def records(self, findings: list[tuple[str, str]]) -> list[dict[str, str]]:
        records = []
        for code, message in findings:
            record = {"code": code, "message": message}
            if suggestion := self.suggestions.get((code, message)):
                record["suggestion"] = suggestion
            records.append(record)
        return records

    def error(self, code: str, message: str) -> None:
        self.errors.append((code, message))

    def warning(self, code: str, message: str) -> None:
        self.warnings.append((code, message))


def is_isbn10(value: str) -> bool:
    """Recognize a checksum-valid ISBN-10 after rejecting placeholders.
    Strip hyphens and spaces before checking the number."""
    digits = value.replace("-", "").replace(" ", "")
    if len(digits) != 10 or is_placeholder_isbn10(digits):
        return False
    return (
        digits[:9].isdecimal()
        and (digits[9].isdecimal() or digits[9] in "Xx")
        and isbn_check_digit_is_valid(digits)
    )


def flatten_tree(
    nodes: list[Any], prefix: str = "", *, field: str = "tree"
) -> set[str]:
    """Flatten a taxonomy tree into the set of valid tag strings. A node is a
    string (leaf) or an object {name, bare_allowed?, children?}. A path is valid
    when the node is a leaf (no children) or its `bare_allowed` is true; children
    are recursed with the path as the new prefix. So `bare_allowed` on a branch
    permits the branch itself as a tag, on top of all its leaves."""
    if not isinstance(nodes, list):
        raise ValueError(f"{field} must be a list")
    allowed: set[str] = set()
    for index, node in enumerate(nodes):
        location = f"{field}[{index}]"
        if isinstance(node, str):
            name, children, bare = node, [], False
        elif isinstance(node, dict) and isinstance(node.get("name"), str):
            name, children, bare = (
                node["name"],
                node.get("children", []),
                node.get("bare_allowed", False),
            )
            if not isinstance(children, list):
                raise ValueError(f"{location}.children must be a list")
            if not isinstance(bare, bool):
                raise ValueError(f"{location}.bare_allowed must be a boolean")
        else:
            raise ValueError(
                f"{location} must be a string or an object with a string name"
            )
        path = f"{prefix}.{name}" if prefix else name
        if not children or bare:
            allowed.add(path)
        if children:
            allowed |= flatten_tree(children, path, field=f"{location}.children")
    return allowed


def _taxonomy_tags(spec: dict) -> set[str]:
    def string_list(value: Any, field: str) -> None:
        if not isinstance(value, list) or any(
            not isinstance(item, str) for item in value
        ):
            raise ValueError(f"{field} must be a list of strings")

    for field in (
        "forbidden_identifier_types",
        "canonical_identifier_types",
        "fiction_roots",
    ):
        if field in spec:
            string_list(spec[field], field)
    if "format_prefer_epub" in spec and not isinstance(
        spec["format_prefer_epub"], bool
    ):
        raise ValueError("format_prefer_epub must be a boolean")
    canonicals = spec.get("publisher_canonicals", {})
    if not isinstance(canonicals, dict):
        raise ValueError("publisher_canonicals must be an object")
    for publisher, aliases in canonicals.items():
        string_list(aliases, f"publisher_canonicals[{publisher!r}]")
    return flatten_tree(spec.get("tree", []))


# --- Integrity checks (always on) ------------------------------------------


def check_every_book_language(cur, report: Reporter) -> None:
    cur.execute("""
        SELECT b.id, b.title FROM books b
        WHERE NOT EXISTS (SELECT 1 FROM books_languages_link WHERE book = b.id)
    """)
    for r in cur.fetchall():
        report.error(
            "EVERY_BOOK_LANGUAGE", f"#{r['id']} '{r['title']}' has no language"
        )


def check_no_duplicate_isbn(cur, report: Reporter) -> None:
    cur.execute("""
        SELECT val, GROUP_CONCAT(book) AS books FROM identifiers
        WHERE type = 'isbn' AND val <> ''
        GROUP BY val HAVING COUNT(DISTINCT book) > 1
    """)
    for r in cur.fetchall():
        report.error(
            "NO_DUPLICATE_ISBN", f"ISBN {r['val']} appears on books: {r['books']}"
        )


def check_pubdate_parseable(cur, report: Reporter) -> None:
    cur.execute("""
        SELECT id, title, pubdate FROM books
        WHERE pubdate IS NOT NULL AND date(pubdate) IS NULL
    """)
    for r in cur.fetchall():
        report.error(
            "PUBDATE_PARSEABLE",
            f"#{r['id']} '{r['title']}' has unparseable pubdate '{r['pubdate']}'",
        )


def check_no_sentinel_pubdate(cur, report: Reporter) -> None:
    cur.execute(
        "SELECT id, title, pubdate FROM books WHERE pubdate LIKE ? OR pubdate LIKE ?",
        [f"{prefix}%" for prefix in SENTINEL_DATE_PREFIXES],
    )
    for r in cur.fetchall():
        report.warning(
            "NO_SENTINEL_PUBDATE",
            f"#{r['id']} '{r['title']}' has sentinel pubdate {r['pubdate']}",
        )


def check_identifier_types(
    cur, report: Reporter, forbidden: set[str], canonical: set[str], strict: bool
) -> None:
    cur.execute("SELECT type, COUNT(*) AS n FROM identifiers GROUP BY type")
    for r in cur.fetchall():
        t, n = r["type"], r["n"]
        if t in forbidden:
            code = "ID_TYPE_FORBIDDEN"
            message = f"identifier type '{t}' is forbidden (on {n} book(s))"
            report.error(code, message)
            # Match an exact type and preview the bulk change first. Restrict
            # the operand to type names the writer preserves as given.
            if report.suggest_for is not None and re.fullmatch(
                r"[a-z0-9_][a-z0-9_.-]*", t
            ):
                report.add_suggestion(
                    code,
                    message,
                    "--batch-clear-identifier",
                    t,
                    "--from-search",
                    f"identifiers:={t}:true",
                )
        elif strict and t not in canonical:
            report.warning(
                "ID_TYPE_UNDECLARED",
                f"identifier type '{t}' is not in the canonical list (on {n} book(s))",
            )


def check_amazon_is_isbn10(cur, report: Reporter) -> None:
    cur.execute(
        "SELECT book, type, val FROM identifiers WHERE type IN ('amazon', 'mobi-asin')"
    )
    for r in cur.fetchall():
        if is_isbn10(r["val"]):
            report.warning(
                "AMAZON_IS_ISBN10",
                f"#{r['book']} has ISBN-10 '{r['val']}' in {r['type']} field; should be isbn",
            )


def check_author_sort_sanity(cur, report: Reporter) -> None:
    """Advisory sweep of books.author_sort (Phase 19 B.3; hosted locally
    in this script by decision -- the cquarry-predicate promotion
    remains a future option, do not assume it exists).

    Two shapes are flagged: an author_sort that matches no legitimate
    shape of the book's authors, and an author_sort identical to a
    multi-word display name with no inversion comma (a person name that
    was never sorted). A sort "matches" when it equals the author's
    display name, the authors-table sort column, or the mechanical
    inversion of the display name ("Frank Herbert" -> "Herbert,
    Frank"): those are all legitimate Calibre shapes, and without the
    sort-column and inversion acceptance every properly-inverted book
    in a real library flags as an orphan (the 2026-09-12 first cut's
    false positive, caught by the real-library probe).

    Deliberate non-inverted sorts -- organizations, Anonymous, single
    names, non-Western orders -- are false positives by nature; that is
    why this is a warning and why the operator judges before editing.
    """
    cur.execute("""
        SELECT b.id, b.title, b.author_sort, a.name AS name, a.sort AS asort
        FROM books b
        JOIN books_authors_link bal ON bal.book = b.id
        JOIN authors a ON a.id = bal.author
        ORDER BY b.id, bal.rowid
    """)
    books: dict[int, dict] = {}
    for r in cur.fetchall():
        entry = books.setdefault(
            r["id"],
            {
                "title": r["title"],
                "author_sort": (r["author_sort"] or "").strip(),
                "names": [],
                "acceptable": set(),
                "parts": [],
            },
        )
        # The piped-stored row reads as its display comma form (#88),
        # and the join is ORDER BY bal.rowid (the id primary key's
        # alias on Calibre's own schema) so a multi-author book's
        # parts assemble in Calibre's own link order.
        try:
            from cquarry.helpers import unpipe_author

            name = unpipe_author((r["name"] or "")).strip()
        except ImportError:
            name = (r["name"] or "").replace("|", ",").strip()
        entry["names"].append(name)
        entry["acceptable"].add(name)
        if r["asort"]:
            entry["acceptable"].add(r["asort"].strip())
        if " " in name:
            head, _, tail = name.rpartition(" ")
            entry["acceptable"].add(f"{tail}, {head}")
        entry["parts"].append(r["asort"].strip() if r["asort"] else name)
    for bid in sorted(books):
        entry = books[bid]
        sort = entry["author_sort"]
        if not sort:
            continue
        if len(entry["parts"]) > 1:
            # Calibre joins multi-author sorts with " & " (book order).
            entry["acceptable"].add(" & ".join(entry["parts"]))
        if sort not in entry["acceptable"]:
            report.warning(
                "AUTHOR_SORT_ORPHAN",
                f"#{bid} '{entry['title']}' has author_sort '{sort}' "
                "matching none of its authors",
            )
        elif sort in entry["names"] and ", " not in sort and len(sort.split()) > 1:
            report.warning(
                "AUTHOR_SORT_NOT_INVERTED",
                f"#{bid} '{entry['title']}' has author_sort '{sort}' "
                "identical to the display name (never inverted)",
            )


def check_isbn_checksum(cur, report: Reporter) -> None:
    """DB-level ISBN shape/checksum (Phase 19 B.4) via cquarry's
    existing helper: a typed-in ISBN with a bad check digit points at
    no book at all, and catching it needs no file open. Warning class:
    a mistyped ISBN is metadata damage, not library structure."""
    from cquarry.helpers import isbn_check_digit_is_valid

    cur.execute("SELECT book, val FROM identifiers WHERE type = 'isbn' AND val <> ''")
    for r in cur.fetchall():
        val = (r["val"] or "").strip()
        if not val:
            continue  # blank-ish is 'no ISBN', not an invalid one
        if is_placeholder_isbn10(val):
            report.warning("INVALID_ISBN", f"#{r['book']} has placeholder isbn '{val}'")
        elif not isbn_check_digit_is_valid(val):
            report.warning(
                "INVALID_ISBN",
                f"#{r['book']} has isbn '{val}' failing its check digit",
            )


def check_orphan_cc_links(cur, report: Reporter) -> None:
    cur.execute("SELECT id, label FROM custom_columns")
    for col in cur.fetchall():
        link = f"books_custom_column_{col['id']}_link"
        try:
            n = cur.execute(
                f"SELECT COUNT(*) AS n FROM {link} WHERE book NOT IN (SELECT id FROM books)"
            ).fetchone()["n"]
        except sqlite3.OperationalError:
            continue  # column has no standard link table; nothing to orphan-check
        if n:
            report.warning(
                "ORPHAN_CC_LINKS",
                f"custom column '{col['label']}' (cc{col['id']}) has {n} link row(s) "
                "pointing at deleted books",
            )


# --- Opinionated checks (taxonomy-driven) ----------------------------------


def check_tags_in_spec(cur, report: Reporter, allowed: set[str]) -> None:
    cur.execute(
        "SELECT DISTINCT t.name FROM tags t JOIN books_tags_link bl ON bl.tag = t.id "
        "ORDER BY t.name"
    )
    for r in cur.fetchall():
        if r["name"] not in allowed:
            report.error(
                "TAG_IN_SPEC", f"tag '{r['name']}' is not declared in the taxonomy"
            )


def check_publisher_canonicals(
    cur, report: Reporter, canonicals: dict[str, list[str]]
) -> None:
    cur.execute("SELECT name FROM publishers")
    names = {r["name"] for r in cur.fetchall()}
    for canonical, aliases in canonicals.items():
        for alias in aliases:
            if alias in names:
                code = "PUBLISHER_NOT_CONSOLIDATED"
                message = f"publisher '{alias}' should be merged into '{canonical}'"
                report.warning(code, message)
                if not any(
                    operand.startswith("-") or any(ord(char) < 32 for char in operand)
                    for operand in (alias, canonical)
                ):
                    report.add_suggestion(
                        code, message, "--rename-entity", "publishers", alias, canonical
                    )


def check_format_fiction_pdf(cur, report: Reporter, fiction_roots: list[str]) -> None:
    cur.execute("""
        SELECT DISTINCT b.id, b.title, t.name AS tag FROM books b
        JOIN books_tags_link bl ON bl.book = b.id
        JOIN tags t ON t.id = bl.tag
        JOIN data d ON d.book = b.id
        WHERE d.format = 'PDF'
          AND NOT EXISTS (SELECT 1 FROM data d2 WHERE d2.book = b.id AND d2.format = 'EPUB')
    """)
    # One warning per book, not per (book, tag) row: a crossover book carrying
    # two fiction tags used to be reported twice, inflating the check's count.
    matched: dict[int, tuple[str, list[str]]] = {}
    for r in cur.fetchall():
        tag = r["tag"]
        if any(tag == root or tag.startswith(root + ".") for root in fiction_roots):
            matched.setdefault(r["id"], (r["title"], []))[1].append(tag)
    for book_id, (title, tags) in matched.items():
        report.warning(
            "FORMAT_FICTION_PDF",
            f"#{book_id} '{title}' (tag '{', '.join(tags)}') is PDF-only; fiction prefers EPUB",
        )


# --- Resolution & driver ----------------------------------------------------


def resolve_taxonomy_path(
    arg: str | None, db_path: Path, *, use_working_directory: bool = True
) -> Path | None:
    """An explicit --taxonomy wins; otherwise auto-detect a `taxonomy.json`
    next to the library or in the working directory. The shipped
    `taxonomy.example.json` is a template and is never auto-loaded."""
    if arg:
        return Path(arg).expanduser()
    locations = (
        (db_path.parent, Path.cwd()) if use_working_directory else (db_path.parent,)
    )
    for d in locations:
        candidate = d / "taxonomy.json"
        if candidate.exists():
            return candidate
    return None


def print_group(
    findings: list[tuple[str, str]],
    colour: str,
    quiet: bool,
    suggestions: dict[tuple[str, str], str],
    stream,
) -> None:
    by_code: dict[str, list[str]] = {}
    for code, msg in findings:
        by_code.setdefault(code, []).append(msg)
    for code in sorted(by_code):
        msgs = by_code[code]
        print(f"  {ui.color(code, colour)} ({len(msgs)})", file=stream)
        shown = msgs if not quiet else msgs[:5]
        for m in shown:
            print(f"    {m}", file=stream)
            if command := suggestions.get((code, m)):
                print(f"      Suggested command: {command}", file=stream)
        if quiet and len(msgs) > len(shown):
            print(f"    ... and {len(msgs) - len(shown)} more", file=stream)


def build_parser(*, add_help=True, prog="cquarry validate"):
    parser = argparse.ArgumentParser(
        add_help=add_help,
        prog=prog,
        allow_abbrev=False,
        description="Integrity linter for a Calibre metadata.db, with an "
        "optional taxonomy-driven opinionated mode.",
    )
    parser.add_argument(
        "path",
        nargs="?",
        help="library directory or metadata.db (default: ./metadata.db)",
    )
    parser.add_argument(
        "--db", default=argparse.SUPPRESS, help="library directory or metadata.db"
    )
    parser.add_argument(
        "--taxonomy", help="path to a taxonomy.json (enables opinionated checks)"
    )
    parser.add_argument(
        "--no-taxonomy",
        action="store_true",
        help="skip taxonomy auto-detection; integrity only",
    )
    parser.add_argument(
        "--strict", action="store_true", help="also flag non-canonical identifier types"
    )
    parser.add_argument(
        "--quiet", action="store_true", help="print only problems; truncate long lists"
    )
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default=argparse.SUPPRESS,
        help="render the findings as text (default) or JSON",
    )
    parser.add_argument(
        "--output", default=argparse.SUPPRESS, help="write the report to a file"
    )
    parser.add_argument(
        "--suggest",
        action="store_true",
        help="include follow-up commands with actionable findings",
    )
    return parser


def main(argv=None) -> int:
    return execute(build_parser().parse_args(argv))


def validate_library(argv: list[str]) -> int:
    """Phase 3 checks the target library's taxonomy."""
    return execute(build_parser().parse_args(argv), use_working_directory=False)


def execute(args, *, use_working_directory: bool = True) -> int:
    as_json = getattr(args, "format", None) == "json"
    output = getattr(args, "output", None)
    if not args.quiet and not as_json and not output:
        ui.print_header("cquarry validate")

    path = args.path or getattr(args, "db", None)
    db_path = resolve_db_path(path)
    if db_path is None:
        where = path or "the current directory"
        print(f"ERROR: no metadata.db found at {where}.", file=sys.stderr)
        return 2

    if output:
        report_db_path(output, db_path)

    spec: dict | None = None
    spec_path: Path | None = None
    allowed: set[str] = set()
    if not args.no_taxonomy:
        spec_path = resolve_taxonomy_path(
            args.taxonomy, db_path, use_working_directory=use_working_directory
        )
        if spec_path is not None:
            try:
                taxonomy = json.loads(spec_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                print(
                    f"ERROR: cannot read taxonomy {spec_path}: {exc}", file=sys.stderr
                )
                return 2
            if not isinstance(taxonomy, dict):
                print(
                    f"ERROR: taxonomy {spec_path} must contain a JSON object.",
                    file=sys.stderr,
                )
                return 2
            try:
                allowed = _taxonomy_tags(taxonomy)
            except (ValueError, RecursionError) as exc:
                print(f"ERROR: invalid taxonomy {spec_path}: {exc}", file=sys.stderr)
                return 2
            spec = taxonomy
        elif args.taxonomy:
            print(f"ERROR: taxonomy not found: {args.taxonomy}", file=sys.stderr)
            return 2

    forbidden = (
        set(spec.get("forbidden_identifier_types", DEFAULT_FORBIDDEN_TYPES))
        if spec
        else set(DEFAULT_FORBIDDEN_TYPES)
    )
    canonical = (
        set(spec.get("canonical_identifier_types", DEFAULT_CANONICAL_TYPES))
        if spec
        else set(DEFAULT_CANONICAL_TYPES)
    )
    # A loaded taxonomy is an explicit identifier vocabulary, so honour it like --strict.
    strict_ids = args.strict or spec is not None

    try:
        db = CalibreDB(str(db_path))
    except (OSError, sqlite3.Error) as exc:
        print(f"ERROR: cannot open {db_path}: {exc}", file=sys.stderr)
        return 2

    try:
        cur = db.conn.cursor()
        report = Reporter(
            suggest_for=db_path if getattr(args, "suggest", False) else None
        )
        # Integrity layer
        check_every_book_language(cur, report)
        check_no_duplicate_isbn(cur, report)
        check_pubdate_parseable(cur, report)
        check_no_sentinel_pubdate(cur, report)
        check_identifier_types(cur, report, forbidden, canonical, strict_ids)
        check_amazon_is_isbn10(cur, report)
        check_author_sort_sanity(cur, report)
        check_isbn_checksum(cur, report)
        check_orphan_cc_links(cur, report)
        # Opinionated layer
        if spec is not None:
            check_tags_in_spec(cur, report, allowed)
            check_publisher_canonicals(
                cur, report, spec.get("publisher_canonicals", {})
            )
            if spec.get("format_prefer_epub"):
                check_format_fiction_pdf(cur, report, spec.get("fiction_roots", []))
    finally:
        db.close()

    with open_output(output, str(db_path)) as (stream, _):
        if as_json:
            json.dump(
                {
                    "db": str(db_path),
                    "taxonomy": str(spec_path) if spec_path is not None else None,
                    "errors": report.records(report.errors),
                    "warnings": report.records(report.warnings),
                    "passed": not report.errors,
                },
                stream,
                indent=2,
            )
            stream.write("\n")
        else:
            _print_report(report, db_path, spec_path, args.quiet, stream)
    return 1 if report.errors else 0


def _print_report(report, db_path, spec_path, quiet, stream) -> None:
    n_err, n_warn = len(report.errors), len(report.warnings)
    if not quiet:
        print(f"{ui.color('Validating', BOLD)} {db_path}", file=stream)
        print(
            f"Taxonomy: {spec_path if spec_path else 'none (integrity checks only)'}",
            file=stream,
        )
    if n_err:
        print(f"\n{ui.color('ERRORS', BOLD)} ({n_err})", file=stream)
        print_group(report.errors, RED, quiet, report.suggestions, stream)
    if n_warn:
        print(f"\n{ui.color('WARNINGS', BOLD)} ({n_warn})", file=stream)
        print_group(report.warnings, YELLOW, quiet, report.suggestions, stream)

    if n_err:
        print(
            f"\n{ui.color('FAIL', RED)}: {n_err} error(s), {n_warn} warning(s).",
            file=stream,
        )
    elif n_warn:
        print(
            f"\n{ui.color('PASS WITH WARNINGS', YELLOW)}: 0 errors, {n_warn} warning(s).",
            file=stream,
        )
    elif not quiet:
        print(f"\n{ui.color('PASS', GREEN)}: 0 errors, 0 warnings.", file=stream)


if __name__ == "__main__":
    sys.exit(main())
