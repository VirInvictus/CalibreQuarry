"""The ``cquarry`` argument parser: ``build_parser`` and the per-verb
``run``/``plugin`` subparser builders (issue #153).

Parser construction lives here; dispatch and the declarative read-mode
table live in :mod:`cquarry_cli.cli`. ``cli`` re-exports ``build_parser``,
which is the import path every existing caller (``helpcli``, ``dests``
pins, the tests) uses. Help output is generated from the live parser, so
flag order and group composition here are byte-load-bearing: the help
battery in the refactor lane diffs every help surface against the
pre-refactor tree.
"""

import argparse
import math

from cquarry_cli.modes.card import FIELDS as CARD_FIELDS
from cquarry_cli import VERSION
from cquarry_cli.helpcli import (
    DISPLAY_TITLE,
    MODES_TITLE,
    MODIFIERS_TITLE,
    OUTPUT_TITLE,
    SCOPING_TITLE,
    SET_TITLE,
    WRITE_TITLE,
)
from cquarry_cli.manifest import DEFAULT_AUDIENCE
from cquarry_cli.modes.audit import DUPLICATE_RULES
from cquarry_cli.targets import parse_id_text
from vir_tui import available_themes


def _book_ids(value: str) -> list[int] | str:
    """Parse --book's id list: `42` or `42,43,44` (whitespace tolerated).
    `-` stays as it is; the mode reads standard input once it runs.

    An empty string is the bare `--book` form (argparse applies the type to
    the const too) and comes back as an empty list for the dispatch to
    resolve: with --untagged it selects the untagged set, without one it is
    a usage error.
    """
    if value == "-":
        return value
    if not value.replace(",", " ").strip():
        return []
    try:
        return parse_id_text(value, "--book")
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from None


def _series_index_float(value: str) -> float:
    """Parse a series-index argument: a finite float (#275).

    ``float`` alone accepts ``nan``/``inf``, and a non-finite index used
    to survive into ``run add``'s JSON plan as bare ``NaN``/``Infinity``
    (invalid JSON for strict consumers) while the apply refused it after
    write preflight. The engine's independent guard stays."""
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"index must be a number, got {value!r}"
        ) from None
    if not math.isfinite(number):
        raise argparse.ArgumentTypeError(
            f"index must be a finite number, got {value!r}"
        )
    return number


class _OverviewHelp(argparse.Action):
    """Bare -h/--help prints the compact overview; the deep dives live
    behind `--help TOPIC`, which the pre-parse intercept in main()
    answers before argparse ever runs."""

    def __init__(
        self,
        option_strings,
        dest=argparse.SUPPRESS,
        default=argparse.SUPPRESS,
        help=None,
    ):
        super().__init__(
            option_strings=option_strings,
            dest=dest,
            nargs=0,
            default=default,
            help=help,
        )

    def __call__(self, parser, namespace, values, option_string=None):
        from cquarry_cli.helpcli import overview, paint

        print(paint(overview(parser)))
        parser.exit(0)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="cquarry",
        description="Calibre library toolkit: catalog, stats, audit, export",
        usage="cquarry [--db DB] [--restrict SEARCH] MODE [mode flags]"
        " | cquarry COMMAND [command flags]",
        epilog=(
            "two-level help:\n"
            "  cquarry --help read|write|set|run|plugin|intake|examples|all|json|operations\n"
            "  cquarry run --help VERB          per-verb detail"
            " (e.g. run --help phase2)\n"
            "\n"
            "modes are mutually exclusive: pick exactly one per invocation."
            " Write and set\nverbs need Calibre closed; run's mutating verbs"
            " are dry-run by default and take --apply."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        add_help=False,
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    p.add_argument(
        "-h",
        "--help",
        action=_OverviewHelp,
        help="compact overview (deep dives: --help "
        "read|write|set|run|plugin|intake|examples|all|json|operations)",
    )

    # The modes group is a TITLED section, not an argparse mutually
    # exclusive group: _MutuallyExclusiveGroup takes no title, so the
    # pick-one enforcement is the explicit post-parse check in main()
    # (same refusal, same exit 2).
    group = p.add_argument_group(
        MODES_TITLE,
        description="one per invocation; every mode only reads metadata.db",
    )
    scope = p.add_argument_group(SCOPING_TITLE)
    out = p.add_argument_group(OUTPUT_TITLE)
    disp = p.add_argument_group(DISPLAY_TITLE)
    mods = p.add_argument_group(MODIFIERS_TITLE)
    group.add_argument("--catalog", action="store_true", help="Build a text catalog")
    group.add_argument(
        "--all-wings",
        dest="all_wings",
        action="store_true",
        help="Generate catalogs for all virtual libraries",
    )
    group.add_argument(
        "--all-saved-searches",
        dest="all_saved_searches",
        action="store_true",
        help="Generate a catalog per saved search (the --all-wings "
        "analog; files land in --outdir, one per search, scoped by "
        "--restrict when given)",
    )
    group.add_argument("--stats", action="store_true", help="Show library statistics")
    group.add_argument(
        "--epub-quality",
        dest="epub_quality",
        action="store_true",
        help="Report each scoped book's EPUB technical quality (Bindery's "
        "grade, dimensions, recommendations), worst first; requires the "
        "optional bindery CLI, caches reports by content digest outside "
        "the book tree, and never writes",
    )
    mods.add_argument(
        "--epub-quality-refresh",
        dest="epub_quality_refresh",
        action="store_true",
        help="With --epub-quality: ignore cached reports and re-grade",
    )
    mods.add_argument(
        "--epub-quality-details",
        dest="epub_quality_details",
        action="store_true",
        help="With --epub-quality: show per-dimension evidence keys and "
        "recommendations per book",
    )
    mods.add_argument(
        "--epub-quality-plan",
        dest="epub_quality_plan",
        metavar="BOOK_ID",
        default=None,
        help="With --epub-quality: the review queue -- draft Bindery's "
        "UNAPPROVED split plan for this one book, store it under "
        ".cq-quality-work/, and print the reviewed handoff (plan check, "
        "split to a staged candidate); never executes a repair and "
        "never writes the library",
    )
    mods.add_argument(
        "--epub-quality-plan-doc",
        dest="epub_quality_plan_doc",
        metavar="DOC",
        default=None,
        help="With --epub-quality-plan: the spine document to split "
        "(archive path); required when the EPUB carries several",
    )
    mods.add_argument(
        "--epub-quality-reviewer",
        dest="epub_quality_reviewer",
        metavar="NAME",
        default="",
        help="With --epub-quality-plan: who is authoring the plan "
        "(recorded in the draft; bindery never self-approves)",
    )
    mods.add_argument(
        "--epub-quality-status",
        dest="epub_quality_status",
        choices=["all", "graded", "unknown", "unavailable", "non-epub"],
        default="all",
        help="With --epub-quality: keep only rows in this state",
    )
    mods.add_argument(
        "--epub-quality-csv",
        dest="epub_quality_csv",
        metavar="FILE",
        default=None,
        help="With --epub-quality: also write the filtered rows as CSV "
        "(one row per book; the export always covers the full filtered "
        "set, pagination is display-only)",
    )
    mods.add_argument(
        "--epub-quality-limit",
        dest="epub_quality_limit",
        type=int,
        metavar="N",
        default=None,
        help="With --epub-quality: show at most N rows after the "
        "worst-first sort (all counts stay whole-sweep)",
    )
    mods.add_argument(
        "--epub-quality-offset",
        dest="epub_quality_offset",
        type=int,
        metavar="N",
        default=0,
        help="With --epub-quality: skip the first N sorted rows "
        "(pagination window with --epub-quality-limit)",
    )
    group.add_argument(
        "--relations",
        dest="relations",
        action="store_true",
        help="Project cquarry's opt-in bibliographic relationship "
        "catalogue (the .calrelations sidecar): store identity, the "
        "bounded graph, and per-book dossiers with --relations-book. "
        "Read-only; reviewed relationships are written by cquarry's "
        "own verbs, never here",
    )
    mods.add_argument(
        "--relations-book",
        dest="relations_book",
        metavar="BOOK_ID",
        default=None,
        help="With --relations: the dossier of this one book's UUID "
        "(bindings, typed edges within one hop, candidates)",
    )
    group.add_argument(
        "--analytics",
        choices=["author", "pace", "tags", "genres", "overlap", "reading"],
        default=None,
        help="Extended analytics and visualizations (reading: status "
        "funnel and finish dates from #reading_status/#date_read; "
        "read-only)",
    )
    mods.add_argument(
        "--pace-granularity",
        dest="pace_granularity",
        choices=["month", "year"],
        default="month",
        help="Bucket size for --analytics pace (default: month)",
    )
    group.add_argument(
        "--audit",
        action="store_true",
        help="Report issues (untagged, unrated, series gaps, conversion overrides)",
    )
    mods.add_argument(
        "--duplicate-key",
        action="append",
        choices=DUPLICATE_RULES,
        help="With --audit: select duplicate grouping rules and show ranked "
        "canonical IDs (repeatable; format_hash reads candidate files)",
    )
    group.add_argument(
        "--pick",
        action="store_true",
        help="Filter and select books interactively, then print one result per line",
    )
    mods.add_argument(
        "--pick-field",
        choices=("id", "path"),
        help="With --pick: print book IDs (default) or absolute format paths",
    )
    group.add_argument(
        "--health",
        dest="health",
        action="store_true",
        help="One-shot health digest: the audit's finding counts in a "
        "short form (composes with --restrict and --format json; always "
        "exit 0 unless --fail-on-findings)",
    )
    mods.add_argument(
        "--fail-on-findings",
        dest="fail_on_findings",
        action="store_true",
        help="With --health: exit 1 when the digest found anything "
        "(default stays 0; the flag turns the dashboard into a gate)",
    )
    mods.add_argument(
        "--suggest",
        action="store_true",
        help="With --health: show dry-run commands for actionable findings",
    )
    mods.add_argument(
        "--ignore-names",
        action="append",
        metavar="GLOB",
        help="With --health: ignore matching filesystem names (repeatable, case-sensitive)",
    )
    mods.add_argument(
        "--check",
        dest="check",
        action="append",
        metavar="NAME",
        help="With --health/--audit: run only these check families "
        "(repeatable; see --list-checks; unrequested collectors never run)",
    )
    mods.add_argument(
        "--list-checks",
        dest="list_checks",
        action="store_true",
        help="With --health/--audit: list the check families --check accepts",
    )
    group.add_argument(
        "--recent",
        type=int,
        nargs="?",
        const=20,
        default=None,
        help="Show N most recent books by added timestamp (default: 20; "
        "--format json emits the slim rows)",
    )
    group.add_argument(
        "--series",
        action="store_true",
        help="List all series with completeness and gap detection",
    )
    group.add_argument(
        "--export",
        action="store_true",
        help="Export library to JSON, CSV, or AI format",
    )
    group.add_argument(
        "--search",
        default=None,
        metavar="QUERY",
        help="Show/export books matching a Calibre search expression "
        "(prints to stdout unless --output is given; empty query = whole "
        "library). Supports custom grouped-search terms (GroupName:query), "
        "annotations: full-text, --sort-by/--desc/--limit/--offset, "
        "--fields, --count, and --ids-only modifiers",
    )
    group.add_argument(
        "--facets",
        dest="facets",
        nargs="?",
        const="",
        default=None,
        metavar="QUERY",
        help="Show per-field facet counts over QUERY (or the whole library; "
        "composes with --restrict, --facet-fields, and --format json|csv)",
    )
    group.add_argument(
        "--categories",
        dest="categories",
        action="store_true",
        help="List tag-browser categories with book counts and average ratings "
        "(composes with --restrict, --category-sort, and --format json|csv); "
        "skip empty search_expression values because an empty query matches the whole scope",
    )
    mods.add_argument(
        "--sort-by",
        dest="sort_by",
        default=None,
        metavar="FIELD[,FIELD...]",
        help="With --search: sort by cquarry book fields or #custom columns. "
        "Examples: authors, publisher, tags, size, pages, formats, languages, "
        "uuid, last_modified, cover, comments, and identifiers. Add + or - for "
        "direction (e.g. --sort-by=-rating,+id). Series includes its index.",
    )
    mods.add_argument(
        "--desc",
        dest="desc",
        action="store_true",
        help="With --search: reverse sort order for unprefixed fields",
    )
    mods.add_argument(
        "--limit",
        dest="limit",
        type=int,
        default=None,
        metavar="N",
        help="With --search: return at most N matching books",
    )
    mods.add_argument(
        "--offset",
        dest="offset",
        type=int,
        default=0,
        metavar="N",
        help="With --search: skip the first N matching books (default: 0)",
    )
    mods.add_argument(
        "--fields",
        dest="fields",
        default=None,
        metavar="F[,F...]",
        help="With --search: project only the listed fields in text/JSON/CSV output "
        "(comments is opt-in: the stored HTML in JSON/CSV, plain text in the default listing)",
    )
    mods.add_argument(
        "--count",
        dest="count_only",
        action="store_true",
        help="With --search: print only the count of matching books",
    )
    mods.add_argument(
        "--ids-only",
        dest="ids_only",
        action="store_true",
        help="With --search: print only matching book IDs (one per line, or JSON array)",
    )
    mods.add_argument(
        "--summarize",
        action="store_true",
        help="With --search: print what the matching books have in common, one "
        "line per field, instead of the books (add columns with --show-custom)",
    )
    mods.add_argument(
        "--template",
        default=None,
        metavar="TEXT",
        help="With --search, --recent, or --pick: print one line per book in "
        "this layout, e.g. '{id}\\t{authors}\\t{title} ({pubyear})'; "
        "{#label} is a custom column",
    )
    mods.add_argument(
        "--all-fields",
        dest="all_fields",
        action="store_true",
        help="With --columns: also list the built-in fields, and what each "
        "one works with (search, sort, --fields)",
    )
    mods.add_argument(
        "--facet-fields",
        dest="facet_fields",
        default=None,
        metavar="FIELD[,FIELD...]",
        help="With --facets: restrict facet counts to specific browse fields "
        "(e.g. tags,authors,formats,#genre)",
    )
    mods.add_argument(
        "--category-sort",
        dest="category_sort",
        choices=["name", "popularity", "rating"],
        default="name",
        help="With --categories: sort nodes by name, popularity, or rating (default: name)",
    )
    group.add_argument(
        "--fts",
        default=None,
        metavar="QUERY",
        help="Full-text content search over Calibre's full-text-search.db "
        "sidecar (what the books' text actually says, not metadata). "
        "Case- and accent-folded; composes with --restrict, --fmt, and --snippets; "
        "--fts-evidence reports whether the answer can be trusted. Prints an "
        "index-staleness summary after the matches unless --quiet",
    )
    mods.add_argument(
        "--fmt",
        dest="fts_fmt",
        default=None,
        metavar="FORMAT",
        help="With --fts: restrict full-text search to a single format (e.g. EPUB, PDF)",
    )
    mods.add_argument(
        "--snippets",
        dest="snippets",
        action="store_true",
        help="With --fts: attach context snippets around the first match "
        "per format. With --search-annotations/--notes-search: attach "
        "the match context under each hit",
    )
    mods.add_argument(
        "--fts-evidence",
        dest="fts_evidence",
        action="store_true",
        help="With --fts: report whether the answer can be trusted. Every "
        "indexed file in scope is hashed against its extraction; the "
        "outcome is found, no_matches (complete coverage) or inconclusive, "
        "with a status and reason for each format. At most --fts-max-books "
        "books are accepted",
    )
    mods.add_argument(
        "--fts-max-books",
        dest="fts_max_books",
        type=int,
        default=500,
        metavar="N",
        help="With --fts --fts-evidence: the largest book set the evidence "
        "check accepts (default: 500)",
    )
    group.add_argument(
        "--fts-status",
        dest="fts_status",
        action="store_true",
        help="Report FTS index staleness only: never-indexed formats, "
        "indexed-empty documents, stale entries queued for re-index, and "
        "extraction errors",
    )
    group.add_argument(
        "--wings",
        "--list-all-vls",
        action="store_true",
        help="List every virtual library with its book count",
    )
    mods.add_argument(
        "--vl-sort",
        dest="vl_sort",
        choices=("name", "sidebar", "count"),
        default=None,
        help="With --wings: order by name (default), Calibre's sidebar, or "
        "most books first",
    )
    mods.add_argument(
        "--vl-visible",
        dest="vl_visible",
        action="store_true",
        help="With --wings: leave out the ones hidden in Calibre",
    )
    mods.add_argument(
        "--vl-expressions",
        dest="vl_expressions",
        action="store_true",
        help="With --wings: show each definition (always in JSON)",
    )
    group.add_argument(
        "--vl-info",
        dest="vl_info",
        metavar="NAME",
        default=None,
        help="Inspect one virtual library: definition, what it refers to and "
        "what refers to it, its books, and recent additions",
    )
    group.add_argument(
        "--vl-report",
        dest="vl_report",
        nargs="*",
        metavar="NAME",
        default=None,
        help="Coverage, exclusive books and overlaps for these virtual "
        "libraries (all of them without a name)",
    )
    mods.add_argument(
        "--vl-exclude",
        dest="vl_exclude",
        nargs="+",
        metavar="NAME",
        default=None,
        help="With --vl-report: leave these out, for views that cut across the others",
    )
    mods.add_argument(
        "--vl-group",
        dest="vl_group",
        nargs="*",
        metavar="NAME",
        default=None,
        help="With --vl-report: list the books in exactly these selected "
        "libraries and no other; without a name, those in none",
    )
    mods.add_argument(
        "--vl-max-pairs",
        dest="vl_max_pairs",
        type=int,
        metavar="N",
        default=None,
        help="With --vl-report: skip the pairwise comparison above N pairs "
        "(default 500, 32 libraries)",
    )
    mods.add_argument(
        "--vl-summary",
        dest="vl_summary",
        action="store_true",
        help="With --vl-info/--vl-report: add formats, size, top tags, authors "
        "and series, additions by month, and metadata gaps",
    )
    group.add_argument(
        "--vl-compare",
        dest="vl_compare",
        nargs=2,
        metavar=("A", "B"),
        default=None,
        help="Compare two virtual libraries: books in both, only in A, only in B",
    )
    group.add_argument(
        "--vl-export",
        dest="vl_export",
        action="store_true",
        help="Write every definition and the sidebar layout as JSON for --vl-import",
    )
    mods.add_argument(
        "--counts",
        action="store_true",
        help="With --wings: same as --vl-sort sidebar",
    )
    group.add_argument(
        "--tags", action="store_true", help="Dump every tag with its book count"
    )

    group.add_argument(
        "--notes",
        dest="notes",
        nargs="?",
        const="",
        default=None,
        metavar="FIELD",
        help="List entity notes from .calnotes/notes.db (colname, item, "
        "display name, timestamps); give a FIELD to list only that "
        "field's notes; orphaned notes show with no name. Library-shape: "
        "--restrict refuses it",
    )
    group.add_argument(
        "--notes-show",
        dest="notes_show",
        nargs=2,
        default=None,
        metavar=("FIELD", "ITEM_ID"),
        help="Print one note's document (the engine's plain-text "
        "export); --as-html emits the engine's HTML export, with "
        "calres:// attachments inlined as data URLs",
    )
    group.add_argument(
        "--notes-search",
        dest="notes_search",
        default=None,
        metavar="QUERY",
        help="Case- and accent-folded scan over the notes' searchable "
        "text (--field scopes to one field, --snippets attaches "
        "context). Library-shape: --restrict refuses it",
    )

    group.add_argument(
        "--identifierless",
        dest="identifierless",
        action="store_true",
        help="List books with no identifiers (id and title; the curation "
        "queue for Calibre-Companion style lookups)",
    )
    group.add_argument(
        "--trash",
        dest="trash",
        action="store_true",
        help="List the library's .caltrash entries (what run merge moved "
        "aside): category, book id, age, files; library-shape, so "
        "--restrict does not scope it",
    )
    mods.add_argument(
        "--as-opf",
        action="store_true",
        help="With a single --book ID: emit a Calibre OPF sidecar",
    )
    mods.add_argument(
        "--card-fields",
        metavar="LIST",
        help="With --show-card: show these fields instead of the configured "
        "ones, separated by commas: "
        + ", ".join(CARD_FIELDS)
        + ", columns such as #audience, all, or none",
    )
    mods.add_argument(
        "--card-full",
        action="store_true",
        help="With --show-card: show the whole description, however long",
    )
    group.add_argument(
        "--show-card",
        type=int,
        metavar="BOOK_ID",
        help="Show one book as a card: title, series, authors and the "
        "formatted description. More fields come from the book_card section of "
        "the configuration file or --card-fields; --book has the full record",
    )
    group.add_argument(
        "--book",
        dest="book",
        nargs="?",
        const="",
        default=None,
        type=_book_ids,
        metavar="BOOK_ID[,BOOK_ID...]",
        help="Show the full record for one book or a comma-separated list "
        "(- reads the ids from standard input): "
        "identifiers, format files, cover, comments, custom columns, "
        "annotations, reading progress. --format json emits the "
        "machine-readable dossier. With --untagged, give no ids to "
        "select every untagged book (also a standalone mode)",
    )
    # --untagged stays OUTSIDE the exclusive group on purpose: it is a
    # modifier of --book (`--book --untagged`), not an independent mode.
    mods.add_argument(
        "--untagged",
        dest="untagged",
        action="store_true",
        help="With --book: select every untagged book (the phase-3 entry "
        "state) instead of listing ids; use as `--book --untagged`",
    )
    group.add_argument(
        "--entities",
        dest="entities",
        choices=["authors", "series", "publishers", "tags", "languages", "ratings"],
        default=None,
        metavar="KIND",
        help="List an entity class with book counts (authors/series/publishers "
        "include sort and link columns)",
    )
    group.add_argument(
        "--reading-progress",
        dest="reading_progress",
        action="store_true",
        help="Show per-device reading positions with progress bars, newest first",
    )
    group.add_argument(
        "--columns",
        dest="columns",
        action="store_true",
        help="List custom columns: type, editability, enum values",
    )
    group.add_argument(
        "--info",
        dest="info",
        action="store_true",
        help="Library dossier: identity, wings + expressions, saved searches, "
        "@Name user categories, grouped search terms, feeds, sync queues",
    )

    group.add_argument(
        "--exportlt",
        action="store_true",
        help="Export to LibraryThing CSV format (can be used alone or with --search)",
    )

    group.add_argument(
        "--export-annotations",
        dest="export_annotations",
        action="store_true",
        help="Dump e-reader highlights/bookmarks/notes as JSON, Markdown, or plain text "
        "(filterable with --id, --user, --kind, --style, --sort-by-cfi)",
    )

    group.add_argument(
        "--search-annotations",
        dest="search_annotations",
        default=None,
        metavar="QUERY",
        help="Ranked FTS5 search over the library's annotation index "
        "(raw FTS5 MATCH syntax; best first). Filter with --id, --user, "
        "--kind, --user-type; --snippets attaches context; --no-stemming "
        "searches exact word forms; composes with --restrict and "
        "--search",
    )

    mods.add_argument(
        "--id",
        dest="book_id",
        type=int,
        default=None,
        metavar="BOOK_ID",
        help="With --export-annotations, --search-annotations or --epub-quality: "
        "only this book",
    )
    mods.add_argument(
        "--user",
        dest="annot_user",
        default=None,
        metavar="[TYPE:]USER",
        help="With --export-annotations: filter by user (e.g. local:viewer or viewer)",
    )
    mods.add_argument(
        "--kind",
        dest="annot_kind",
        default=None,
        metavar="TYPE",
        help="With --export-annotations: filter by annotation type (highlight, bookmark, ...)",
    )
    mods.add_argument(
        "--style",
        dest="annot_style",
        default=None,
        metavar="STYLE",
        help="With --export-annotations: filter by highlight style (color name or key=val,...)",
    )
    mods.add_argument(
        "--sort-by-cfi",
        dest="sort_by_cfi",
        action="store_true",
        help="With --export-annotations: sort annotations in EPUB CFI reading order",
    )
    mods.add_argument(
        "--user-type",
        dest="annot_user_type",
        choices=["local", "web"],
        default=None,
        help="With --export-annotations/--search-annotations: filter by "
        "user type (local or web); composes with --user",
    )
    mods.add_argument(
        "--collection",
        dest="annot_collection",
        action="store_true",
        help="With --export-annotations: emit Calibre's "
        "calibre_annotation_collection v1 JSON schema (needs --id: the "
        "collection describes one source book)",
    )
    mods.add_argument(
        "--list-users",
        dest="annot_list_users",
        action="store_true",
        help="With --export-annotations: dump the annotation users "
        "(user_type, user) instead of annotations; library-shape",
    )
    mods.add_argument(
        "--list-types",
        dest="annot_list_types",
        action="store_true",
        help="With --export-annotations: dump the annotation types; library-shape",
    )
    mods.add_argument(
        "--list-styles",
        dest="annot_list_styles",
        action="store_true",
        help="With --export-annotations: dump the highlight styles; library-shape",
    )
    mods.add_argument(
        "--no-stemming",
        dest="no_stemming",
        action="store_true",
        help="With --search-annotations: search the unstemmed index "
        "(exact word forms only)",
    )
    mods.add_argument(
        "--as-html",
        dest="as_html",
        action="store_true",
        help="With --notes-show: the engine's HTML export instead of the "
        "plain-text export (calres:// attachments inlined as data URLs "
        "when their resources resolve)",
    )
    mods.add_argument(
        "--field",
        dest="notes_field",
        default=None,
        metavar="FIELD",
        help="With --notes-search: scope the scan to one field (authors, "
        "publisher, #tag, ...)",
    )

    disp.add_argument(
        "--plugin-data",
        dest="plugin_data",
        default=None,
        metavar="NAME",
        help="With --catalog or --search: append a books_plugin_data value "
        "(e.g. goodreads_id, wordcount) to each book line",
    )

    scope.add_argument(
        "--db",
        default=None,
        help="Path to Calibre metadata.db, or the library directory "
        "containing it (auto-detected if omitted)",
    )
    scope.add_argument(
        "--restrict",
        default=None,
        metavar="SEARCH",
        help="Scope every read mode to books matching this search "
        "expression (or `vl:Name` for a virtual library): stats, audit, "
        "analytics, exports, catalogs, and the rest compute over the "
        "restricted set only. Refused with write verbs, the run verbs, "
        "--relations, --vl-export, --show-card, the --notes family, and "
        "--book/--id",
    )
    scope.add_argument(
        "--wing",
        default=None,
        help="Catalog a virtual library wing (other read modes use --restrict)",
    )
    out.add_argument("--output", default=None, help="Output file path")
    out.add_argument(
        "--outdir",
        default=None,
        help="Output directory for --all-wings (default: ./catalogs), "
        "--all-saved-searches (default: ./saved_search_catalogs), and --exportlt",
    )
    out.add_argument(
        "--format",
        choices=["json", "csv", "ai", "md", "text"],
        default=None,
        help="Output format. Read modes accept json (with --output); --export "
        "defaults to json (json/csv/ai); --search accepts json/csv/ai/md; "
        "--facets and --categories accept json/csv; --export-annotations "
        "accepts json/md/text; --search-annotations/--notes/--notes-search "
        "accept json; --catalog sweeps accept md",
    )
    disp.add_argument(
        "--primary-only",
        dest="primary_only",
        action="store_true",
        help="Use only the first author (useful for TTRPG collections)",
    )
    disp.add_argument(
        "--show-tags",
        dest="show_tags",
        action="store_true",
        help="Show tags instead of ratings in catalog and --recent listings",
    )
    disp.add_argument(
        "--show-id",
        dest="show_id",
        action="store_true",
        help="Prefix each book with its Calibre ID in catalog and --recent "
        "listings (JSON rows already carry id)",
    )
    disp.add_argument(
        "--genre-depth",
        dest="genre_depth",
        type=int,
        default=1,
        metavar="N",
        help="Levels of the tag hierarchy shown by --analytics genres "
        "(default: 1, top-level genres only)",
    )
    disp.add_argument(
        "--show-custom",
        dest="show_custom",
        action="append",
        default=None,
        metavar="COL_NAME",
        help="Load and display a custom column (repeatable: each flag adds "
        "a column, in flag order)",
    )
    disp.add_argument(
        "--show-author-details",
        dest="show_author_details",
        action="store_true",
        help="With --catalog/--all-wings/--export/--search: append each "
        "author's true sort key and link URL (from cquarry's entity "
        "secondary columns) to the output",
    )
    disp.add_argument(
        "--theme",
        choices=list(available_themes()),
        default=None,
        help="Terminal color and TUI theme preset (overrides VIR_TUI_THEME)",
    )

    out.add_argument("--quiet", action="store_true", help="Minimize output")

    # --- Write verbs (opt-in; all funnel through writeops/cquarry.write) ---
    w = p.add_argument_group(WRITE_TITLE)
    w.add_argument(
        "--set-from-opf",
        nargs=2,
        metavar=("BOOK_ID", "FILE"),
        help="Import Calibre OPF metadata into one book (dry run unless --apply with --backup-dir)",
    )
    w.add_argument(
        "--set-title",
        dest="set_title",
        nargs=2,
        metavar=("BOOK_ID", "TITLE"),
        default=None,
        help="Rename a book",
    )
    w.add_argument(
        "--set-authors",
        dest="set_authors",
        nargs=2,
        metavar=("BOOK_ID", "NAMES"),
        default=None,
        help='Replace authors ("Name One; Name Two"; ; = separator)',
    )
    w.add_argument(
        "--set-rating",
        dest="set_rating",
        nargs=2,
        metavar=("BOOK_ID", "STARS"),
        default=None,
        help="Set rating (0-5, halves allowed)",
    )
    w.add_argument(
        "--set-pubdate",
        dest="set_pubdate",
        nargs=2,
        metavar=("BOOK_ID", "DATE"),
        default=None,
        help="Set the publication date (YYYY-MM-DD or a full ISO datetime)",
    )
    w.add_argument(
        "--clear-pubdate",
        dest="clear_pubdate",
        metavar="BOOK_ID",
        default=None,
        help="Clear the publication date",
    )
    w.add_argument(
        "--set-comments",
        dest="set_comments",
        nargs=2,
        metavar=("BOOK_ID", "HTML"),
        default=None,
        help="Set the comments/description HTML",
    )
    w.add_argument(
        "--clear-comments",
        dest="clear_comments",
        metavar="BOOK_ID",
        default=None,
        help="Clear the comments/description",
    )
    w.add_argument(
        "--set-column",
        dest="set_column",
        nargs=3,
        metavar=("BOOK_ID", "LABEL", "VALUE"),
        default=None,
        help="Write a custom-column value (#label; enumerations are "
        "validated against the column's configured values)",
    )
    w.add_argument(
        "--clear-column",
        dest="clear_column",
        nargs=2,
        metavar=("BOOK_ID", "LABEL"),
        default=None,
        help="Clear a custom-column value",
    )
    w.add_argument(
        "--add-tag",
        dest="add_tag",
        nargs=2,
        metavar=("BOOK_ID", "TAG"),
        action="append",
        default=None,
        help="Attach a tag (repeat the flag for several)",
    )
    w.add_argument(
        "--remove-tag",
        dest="remove_tag",
        nargs=2,
        metavar=("BOOK_ID", "TAG"),
        action="append",
        default=None,
        help="Detach a tag (repeat the flag for several)",
    )
    w.add_argument(
        "--set-identifier",
        dest="set_identifier",
        nargs=3,
        metavar=("BOOK_ID", "TYPE", "VALUE"),
        default=None,
        help="Upsert an identifier (isbn, goodreads, ...); empty VALUE deletes it",
    )
    w.add_argument(
        "--clear-identifier",
        dest="clear_identifier",
        nargs=2,
        metavar=("BOOK_ID", "TYPE"),
        default=None,
        help="Delete one identifier type",
    )
    w.add_argument(
        "--set-series",
        dest="set_series",
        nargs=2,
        metavar=("BOOK_ID", "NAME"),
        default=None,
        help='Assign the series (index 1.0 unless --series-index; "" clears)',
    )
    w.add_argument(
        "--series-index",
        dest="series_index",
        type=_series_index_float,
        default=None,
        metavar="NUM",
        help="With --set-series: the book's number in the series",
    )
    w.add_argument(
        "--clear-series",
        dest="clear_series",
        metavar="BOOK_ID",
        default=None,
        help="Remove the book from its series",
    )
    w.add_argument(
        "--set-series-index",
        dest="set_series_index",
        nargs=2,
        metavar=("BOOK_ID", "NUM"),
        default=None,
        help="Set the book's series index verbatim (the book must already "
        "belong to a series; issue #186)",
    )
    w.add_argument(
        "--set-custom-series-index",
        dest="set_custom_series_index",
        nargs=3,
        metavar=("BOOK_ID", "LABEL", "NUM"),
        default=None,
        help="Set a custom series column's index for the book (the book "
        "must already belong to that column's series; the NON-NEGOTIABLES "
        "labels are refused)",
    )
    w.add_argument(
        "--set-tags",
        dest="set_tags",
        nargs=2,
        metavar=("BOOK_ID", "T[,T...]"),
        default=None,
        help="Replace the book's tags (comma-separated, the full-replace "
        "complement of --add-tag/--remove-tag)",
    )
    w.add_argument(
        "--set-timestamp",
        dest="set_timestamp",
        nargs=2,
        metavar=("BOOK_ID", "DATE"),
        default=None,
        help="Set the book's timestamp (its addition date; ISO date or datetime)",
    )
    w.add_argument(
        "--set-publisher",
        dest="set_publisher",
        nargs=2,
        metavar=("BOOK_ID", "NAME"),
        default=None,
        help="Replace the publisher",
    )
    w.add_argument(
        "--clear-publisher",
        dest="clear_publisher",
        metavar="BOOK_ID",
        default=None,
        help="Remove the publisher",
    )
    w.add_argument(
        "--set-languages",
        dest="set_languages",
        nargs=2,
        metavar=("BOOK_ID", "LANGS"),
        default=None,
        help='Replace languages ("en, fr"; English names or ISO codes)',
    )
    w.add_argument(
        "--clear-languages",
        dest="clear_languages",
        metavar="BOOK_ID",
        default=None,
        help="Remove all languages from the book",
    )
    w.add_argument(
        "--add-format",
        dest="add_format",
        nargs=4,
        metavar=("BOOK_ID", "FORMAT", "NAME", "SIZE"),
        default=None,
        help="Register a format row (metadata only; the file must already "
        "sit in the book's folder as NAME.format)",
    )
    w.add_argument(
        "--add-format-file",
        dest="add_format_file",
        nargs=3,
        metavar=("BOOK_ID", "FORMAT", "FILE"),
        default=None,
        help="Install a real format file into the book's folder "
        "(atomically; --replace-format overwrites an existing format; "
        "the source is copied, never moved)",
    )
    w.add_argument(
        "--replace-format",
        dest="replace_format",
        action="store_true",
        help="with --add-format-file: replace an existing format instead "
        "of refusing it",
    )
    w.add_argument(
        "--remove-format",
        dest="remove_format",
        nargs=2,
        metavar=("BOOK_ID", "FORMAT"),
        default=None,
        help="Drop a format row (--format-trash moves the file to "
        ".caltrash, --format-permanent deletes it; default leaves the "
        "file on disk untouched)",
    )
    w.add_argument(
        "--format-trash",
        dest="format_trash",
        action="store_true",
        help="with --remove-format: move the format file to .caltrash "
        "(restorable through run trash --restore)",
    )
    w.add_argument(
        "--format-permanent",
        dest="format_permanent",
        action="store_true",
        help="with --remove-format: permanently delete the format file "
        "(no trash, no recovery; plugins never get this at the gate)",
    )
    w.add_argument(
        "--set-cover",
        dest="set_cover",
        nargs=2,
        metavar=("BOOK_ID", "YES/NO"),
        default=None,
        help="Toggle the catalogued has_cover flag",
    )
    w.add_argument(
        "--remove-book",
        dest="remove_book",
        metavar="BOOK_ID",
        default=None,
        help="Permanently remove a book (dry run unless --confirm-remove)",
    )
    w.add_argument(
        "--confirm-remove",
        dest="confirm_remove",
        action="store_true",
        help="With --remove-book: actually delete instead of dry-running",
    )
    w.add_argument(
        "--rename-entity",
        dest="rename_entity",
        nargs=3,
        metavar=("KIND", "OLD", "NEW"),
        default=None,
        help="Rename an authors/series/publishers/tags entity everywhere "
        "(merges into NEW when that row already exists). As in Calibre, a comma "
        "in a tag or an '&' in an author makes several names; --entity-literal "
        "keeps one",
    )
    w.add_argument(
        "--remove-entity",
        dest="remove_entity",
        action="append",
        nargs=2,
        metavar=("KIND", "NAME"),
        default=None,
        help="Delete an entity everywhere (unlinks every book carrying it "
        "and drops the row; repeatable for several entities in one pass; "
        "KIND may be a #label custom column; scoping via --entity-ids/"
        "--entity-search)",
    )
    w.add_argument(
        "--entity-ids",
        dest="entity_ids",
        metavar="ID[,ID...]",
        default=None,
        help="with --rename-entity/--remove-entity: scope the affected "
        "books to these ids (unknown ids abort)",
    )
    w.add_argument(
        "--entity-search",
        dest="entity_search",
        metavar="EXPR",
        default=None,
        help="with --rename-entity/--remove-entity: scope the affected "
        "books to a search expression (resolved read-only)",
    )
    entity_name = w.add_mutually_exclusive_group()
    entity_name.add_argument(
        "--entity-literal",
        dest="entity_literal",
        action="store_true",
        help="with --rename-entity: store NEW as one name, even when it has a "
        "separator in it",
    )
    entity_name.add_argument(
        "--entity-split",
        dest="entity_split",
        action="store_true",
        help="with --rename-entity: split NEW into several names; this is now "
        "the default, so the flag does nothing",
    )
    w.add_argument(
        "--entity-series-preference",
        dest="entity_series_preference",
        action="store_true",
        help="with --rename-entity: use the series preference when the "
        "rename splits or merges series indexes (the engine's "
        "use_series_preference switch)",
    )
    w.add_argument(
        "--set-author-sort-name",
        dest="set_author_sort_name",
        nargs=2,
        metavar=("NAME", "SORT"),
        default=None,
        help="Set the AUTHOR ROW's sort key and recompute every linked "
        "book's author_sort (the entity-level writer behind the "
        "per-book --set-author-sort; issue #186)",
    )
    w.add_argument(
        "--set-link-map",
        dest="set_link_map",
        nargs=2,
        metavar=("KIND", "VALUE=LINK[,VALUE=LINK...]"),
        default=None,
        help="Set entity links (e.g. 'authors,A. Author=https://example.com'; "
        "an empty LINK clears; issue #186)",
    )
    w.add_argument(
        "--vl-add",
        dest="vl_add",
        nargs=2,
        metavar=("NAME", "EXPR"),
        default=None,
        help="Add (or with --vl-replace, overwrite) a virtual library; the "
        "expression is validated upfront and the startup/order/hidden UI "
        "preferences sync (issue #186; dry run by default; --apply with "
        "--backup-dir and Calibre closed)",
    )
    w.add_argument(
        "--vl-replace",
        dest="vl_replace",
        action="store_true",
        help="with --vl-add: overwrite an existing virtual library of the "
        "same name instead of refusing it",
    )
    w.add_argument(
        "--vl-edit",
        dest="vl_edit",
        nargs=2,
        metavar=("NAME", "EXPR"),
        default=None,
        help="Change what a virtual library matches (dry run by default; --apply with --backup-dir and Calibre closed, as for every --vl-* change)",
    )
    w.add_argument(
        "--vl-delete",
        dest="vl_delete",
        nargs="+",
        metavar="NAME",
        default=None,
        help="Delete virtual libraries. Only the view goes; its books stay. Refused while something else refers to one (dry run by default; --apply with --backup-dir and Calibre closed)",
    )
    w.add_argument(
        "--vl-rename",
        dest="vl_rename",
        nargs=2,
        metavar=("OLD", "NEW"),
        default=None,
        help="Rename a virtual library and update every definition and saved search that refers to it. Refuses to overwrite an existing name (dry run by default; --apply with --backup-dir and Calibre closed)",
    )
    w.add_argument(
        "--vl-hide",
        dest="vl_hide",
        nargs="+",
        metavar="NAME",
        default=None,
        help="Hide virtual libraries from Calibre's tabs",
    )
    w.add_argument(
        "--vl-unhide",
        dest="vl_unhide",
        nargs="+",
        metavar="NAME",
        default=None,
        help="Show hidden virtual libraries again",
    )
    w.add_argument(
        "--vl-order",
        dest="vl_order",
        nargs="+",
        metavar="NAME",
        default=None,
        help="Put these virtual libraries first, in this order; the rest keep theirs",
    )
    w.add_argument(
        "--vl-startup",
        dest="vl_startup",
        metavar="NAME",
        default=None,
        help="The virtual library Calibre opens with",
    )
    w.add_argument(
        "--vl-startup-clear",
        dest="vl_startup_clear",
        action="store_true",
        default=None,
        help="Open the whole library when Calibre starts",
    )
    w.add_argument(
        "--vl-layout-reset",
        dest="vl_layout_reset",
        action="store_true",
        default=None,
        help="Show every virtual library, sort them by name, and clear the startup library",
    )
    w.add_argument(
        "--vl-import",
        dest="vl_import",
        metavar="FILE",
        default=None,
        help="Apply a --vl-export file, or stdin with '-'. It may also hold 'rename' (old name to new) and 'delete' (a list). All of it applies or none does",
    )
    w.add_argument(
        "--vl-mode",
        dest="vl_mode",
        choices=("merge", "replace"),
        default=None,
        help="With --vl-import: merge (default) keeps libraries the file leaves out; replace deletes them",
    )
    w.add_argument(
        "--vl-conflict",
        dest="vl_conflict",
        choices=("error", "keep", "overwrite"),
        default=None,
        help="With --vl-import, when a name exists with another expression: error (default), keep, or overwrite",
    )
    w.add_argument(
        "--vl-expect",
        dest="vl_expect",
        metavar="PLAN_ID",
        default=None,
        help="With a --vl-* change: refuse unless its plan id is this one, printed by the dry run",
    )
    w.add_argument(
        "--hierarchy-add",
        dest="hierarchy_add",
        metavar="CATEGORY",
        default=None,
        help="Treat a category as hierarchical (Calibre's own list; a lookup "
        "name such as tags, series, or #genre; dry run by default; --apply "
        "with --backup-dir and Calibre closed)",
    )
    w.add_argument(
        "--hierarchy-remove",
        dest="hierarchy_remove",
        metavar="CATEGORY",
        default=None,
        help="Stop treating a category as hierarchical and drop its level "
        "separator (dry run by default; --apply with --backup-dir and Calibre "
        "closed)",
    )
    w.add_argument(
        "--hierarchy-separator",
        dest="hierarchy_separator",
        nargs=2,
        metavar=("CATEGORY", "SEP"),
        default=None,
        help="Set a category's hierarchy level separator and treat it as "
        "hierarchical (one of . / ' / ' > ' > ' | ' | '; dry run by default; "
        "--apply with --backup-dir and Calibre closed)",
    )
    w.add_argument(
        "--saved-search-add",
        dest="saved_search_add",
        nargs=2,
        metavar=("NAME", "EXPR"),
        default=None,
        help="Add (or replace) a saved search (dry run by default; --apply "
        "with --backup-dir and Calibre closed)",
    )
    w.add_argument(
        "--saved-search-delete",
        dest="saved_search_delete",
        metavar="NAME",
        default=None,
        help="Delete a saved search by its stored spelling (dry run by "
        "default; --apply with --backup-dir, like the set door)",
    )
    w.add_argument(
        "--saved-search-rename",
        dest="saved_search_rename",
        nargs=2,
        metavar=("OLD", "NEW"),
        default=None,
        help="Rename a saved search (refuses to overwrite an existing "
        "name, where upstream silently does; dry run by default; --apply "
        "with --backup-dir)",
    )
    w.add_argument(
        "--add-custom-column",
        dest="add_custom_column",
        nargs=3,
        metavar=("LABEL", "NAME", "DATATYPE"),
        default=None,
        help="Create a custom column headlessly (datatypes: rating, text, "
        "comments, datetime, int, float, bool, series, composite, "
        "enumeration; dry run by default; --apply with --backup-dir and "
        "Calibre closed; sets update_all_last_mod_dates_on_start)",
    )
    w.add_argument(
        "--column-is-multiple",
        dest="column_is_multiple",
        action="store_true",
        help="With --add-custom-column: the column holds multiple values "
        "per book (text and composite only)",
    )
    w.add_argument(
        "--set-column-meta",
        dest="set_column_meta",
        metavar="LABEL",
        default=None,
        help="Update a custom column's schema metadata (at least one of "
        "--meta-name/--meta-editable/--meta-display; NON-NEGOTIABLES "
        "labels refused; issue #186)",
    )
    w.add_argument(
        "--meta-name",
        dest="meta_name",
        metavar="NAME",
        default=None,
        help="with --set-column-meta: the column's display name",
    )
    w.add_argument(
        "--meta-editable",
        dest="meta_editable",
        metavar="YES/NO",
        default=None,
        help="with --set-column-meta: whether the GUI can edit the column",
    )
    w.add_argument(
        "--meta-display",
        dest="meta_display",
        metavar="JSON",
        default=None,
        help="with --set-column-meta: the display dict as JSON, e.g. "
        '\'{"enum_values": ["a", "b"]}\' (merged verbatim '
        "into the column's display)",
    )
    w.add_argument(
        "--user-category-add",
        dest="user_category_add",
        metavar="NAME",
        default=None,
        help="Add a GUI user category (needs at least one repeatable "
        "--user-category-member 'SEARCH@LOCATION'; issue #186)",
    )
    w.add_argument(
        "--user-category-member",
        dest="user_category_member",
        action="append",
        metavar="SEARCH@LOCATION",
        default=None,
        help="with --user-category-add: one member, e.g. "
        "'tags:Fic.Fantasy@tags' (stored as [search, category]; repeatable)",
    )
    w.add_argument(
        "--user-category-remove",
        dest="user_category_remove",
        metavar="NAME",
        default=None,
        help="Remove a GUI user category (issue #186)",
    )
    w.add_argument(
        "--grouped-term-add",
        dest="grouped_term_add",
        nargs=2,
        metavar=("NAME", "LOC[,LOC...]"),
        default=None,
        help="Add a grouped search term over comma-separated locations "
        "(e.g. 'genre,tags,#audience'; issue #186)",
    )
    w.add_argument(
        "--grouped-term-remove",
        dest="grouped_term_remove",
        metavar="NAME",
        default=None,
        help="Remove a grouped search term (issue #186)",
    )
    w.add_argument(
        "--remove-custom-column",
        dest="remove_custom_column",
        metavar="LABEL",
        default=None,
        help="Flag a custom column for deletion (Calibre purges the "
        "storage at its next start; #reading_status and friends are "
        "refused by label; dry run by default; --apply with --backup-dir)",
    )
    w.add_argument(
        "--set-author-sort",
        dest="set_author_sort",
        nargs=2,
        metavar=("BOOK_ID", "SORT"),
        default=None,
        help="Override the author_sort string verbatim (a later "
        "--set-authors recomputes over it)",
    )
    w.add_argument(
        "--set-title-sort",
        dest="set_title_sort",
        nargs=2,
        metavar=("BOOK_ID", "SORT"),
        default=None,
        help="Override the title_sort string verbatim (a later "
        "--set-title recomputes over it)",
    )
    group.add_argument(
        "--format-stats",
        dest="format_stats",
        action="store_true",
        help="Show per-format book counts and total bytes",
    )

    # --- Set-oriented writes: one target set, id-less --batch-* verbs ---
    s = p.add_argument_group(SET_TITLE)
    src = s.add_mutually_exclusive_group()
    src.add_argument(
        "--ids",
        dest="set_ids",
        default=None,
        metavar="ID[,ID...]",
        help="Target set: explicit book ids (set mode), or - to read them "
        "from standard input",
    )
    src.add_argument(
        "--from-pick",
        dest="from_pick",
        action="store_true",
        help="Target set: choose the books in the --pick screen (needs a "
        "terminal; Esc changes nothing)",
    )
    src.add_argument(
        "--from-search",
        dest="from_search",
        default=None,
        metavar="EXPR",
        help="Target set: books matching a Calibre search expression, "
        "resolved read-only before anything opens writable",
    )
    src.add_argument(
        "--from-untagged",
        dest="from_untagged",
        action="store_true",
        help="Target set: every untagged book (the phase-3 entry state)",
    )
    src.add_argument(
        "--from-manifest",
        dest="from_manifest",
        default=None,
        metavar="FILE",
        help="Target set: ids one per line or comma-separated in FILE; the "
        "only source that unlocks --batch-clear-rating",
    )
    s.add_argument(
        "--batch-add-tag",
        dest="batch_add_tag",
        action="append",
        metavar="TAG",
        default=None,
        help="Add a tag to every targeted book (repeatable)",
    )
    s.add_argument(
        "--batch-remove-tag",
        dest="batch_remove_tag",
        action="append",
        metavar="TAG",
        default=None,
        help="Remove a tag from every targeted book (repeatable)",
    )
    s.add_argument(
        "--batch-rename-tag",
        dest="batch_rename_tag",
        action="append",
        nargs=2,
        metavar=("OLD", "NEW"),
        default=None,
        help="Swap tag OLD for NEW on the targeted books that carry OLD "
        "(repeatable; --rename-entity renames a tag everywhere)",
    )
    s.add_argument(
        "--batch-clear-tags",
        dest="batch_clear_tags",
        action="store_true",
        help="Detach every tag from every targeted book",
    )
    s.add_argument(
        "--batch-clear-rating",
        dest="batch_clear_rating",
        action="store_true",
        help="Clear the rating on every targeted book; ONLY legal with "
        "--from-manifest (the NON-NEGOTIABLES bulk-ratings ban)",
    )
    s.add_argument(
        "--batch-set-column",
        dest="batch_set_column",
        action="append",
        nargs=2,
        metavar=("LABEL", "VALUE"),
        default=None,
        help="Write a custom-column value on every targeted book "
        "(repeatable; #reading_status/#status/#date_read are refused)",
    )
    s.add_argument(
        "--batch-set-template",
        dest="batch_set_template",
        action="append",
        nargs=2,
        metavar=("FIELD", "TEMPLATE"),
        default=None,
        help="Set FIELD on each targeted book from its own values, e.g. "
        "title '{series}: {title}' (repeatable; FIELD is one of title, "
        "authors, series, series_index, publisher, pubdate, languages, "
        "tags, while TEMPLATE uses the --template field set). A book "
        "that lacks a named value is left as it is",
    )
    s.add_argument(
        "--batch-set-column-template",
        dest="batch_set_column_template",
        action="append",
        nargs=2,
        metavar=("LABEL", "TEMPLATE"),
        default=None,
        help="Set a custom column the same way, e.g. '#decade' '{pubyear}' "
        "(repeatable; the --batch-set-column refusals apply)",
    )
    s.add_argument(
        "--batch-clear-column",
        dest="batch_clear_column",
        action="append",
        metavar="LABEL",
        default=None,
        help="Clear a custom-column value on every targeted book (repeatable)",
    )
    s.add_argument(
        "--batch-add-column-value",
        dest="batch_add_column_value",
        action="append",
        nargs=2,
        metavar=("LABEL", "VALUE"),
        default=None,
        help="Append a value to a multi-valued custom column on every "
        "targeted book (repeatable; deduped per book)",
    )
    s.add_argument(
        "--batch-set-title",
        dest="batch_set_title",
        metavar="TITLE",
        default=None,
        help="Rename every targeted book",
    )
    s.add_argument(
        "--batch-set-authors",
        dest="batch_set_authors",
        metavar="NAMES",
        default=None,
        help="Replace authors on every targeted book ('Name One; Name Two')",
    )
    s.add_argument(
        "--batch-set-pubdate",
        dest="batch_set_pubdate",
        metavar="DATE",
        default=None,
        help="Set the publication date on every targeted book",
    )
    s.add_argument(
        "--batch-clear-pubdate",
        dest="batch_clear_pubdate",
        action="store_true",
        help="Clear the publication date on every targeted book",
    )
    s.add_argument(
        "--batch-set-publisher",
        dest="batch_set_publisher",
        metavar="NAME",
        default=None,
        help="Set the publisher on every targeted book",
    )
    s.add_argument(
        "--batch-clear-publisher",
        dest="batch_clear_publisher",
        action="store_true",
        help="Clear the publisher on every targeted book",
    )
    s.add_argument(
        "--batch-set-languages",
        dest="batch_set_languages",
        metavar="CODES",
        default=None,
        help="Replace the languages on every targeted book",
    )
    s.add_argument(
        "--batch-clear-languages",
        dest="batch_clear_languages",
        action="store_true",
        help="Clear the languages on every targeted book",
    )
    s.add_argument(
        "--batch-set-series",
        dest="batch_set_series",
        metavar="NAME",
        default=None,
        help="Put every targeted book in a series (--series-index optional)",
    )
    s.add_argument(
        "--batch-clear-series",
        dest="batch_clear_series",
        action="store_true",
        help="Remove every targeted book from its series",
    )
    s.add_argument(
        "--batch-set-series-index",
        dest="batch_set_series_index",
        metavar="NUM",
        default=None,
        help="Set every targeted book's series index verbatim (each book "
        "must already belong to a series; issue #186)",
    )
    s.add_argument(
        "--batch-set-custom-series-index",
        dest="batch_set_custom_series_index",
        nargs=2,
        metavar=("LABEL", "NUM"),
        default=None,
        help="Set a custom series column's index for every targeted book "
        "(each book must already belong to that column's series; "
        "NON-NEGOTIABLES labels refused)",
    )
    s.add_argument(
        "--batch-set-tags",
        dest="batch_set_tags",
        metavar="T[,T...]",
        default=None,
        help="Replace every targeted book's tags (comma-separated, the "
        "full-replace complement of --batch-add-tag/--batch-remove-tag)",
    )
    s.add_argument(
        "--batch-set-timestamp",
        dest="batch_set_timestamp",
        metavar="DATE",
        default=None,
        help="Set every targeted book's timestamp (its addition date)",
    )
    s.add_argument(
        "--batch-set-identifier",
        dest="batch_set_identifier",
        action="append",
        nargs=2,
        metavar=("TYPE", "VALUE"),
        default=None,
        help="Set an identifier (isbn, goodreads, ...) on every targeted book (repeatable)",
    )
    s.add_argument(
        "--batch-clear-identifier",
        dest="batch_clear_identifier",
        action="append",
        metavar="TYPE",
        default=None,
        help="Clear an identifier type on every targeted book (repeatable)",
    )
    s.add_argument(
        "--batch-set-cover",
        dest="batch_set_cover",
        metavar="YES/NO",
        default=None,
        help="Set the catalogued has_cover flag on every targeted book",
    )
    s.add_argument(
        "--batch-remove-format",
        dest="batch_remove_format",
        metavar="FMT",
        default=None,
        help="Drop a format row from every targeted book (files untouched)",
    )
    s.add_argument(
        "--apply",
        dest="apply",
        action="store_true",
        help="Execute the planned set write (default is a dry run)",
    )
    s.add_argument(
        "--backup-dir",
        dest="backup_dir",
        metavar="DIR",
        default=None,
        help="REQUIRED with --apply: metadata.db is copied here first; must "
        "sit outside the library directory",
    )
    s.add_argument(
        "--commit-per-book",
        dest="commit_per_book",
        action="store_true",
        help="With --apply: one transaction per book instead of one for the "
        "whole pass (escape hatch for very large sets)",
    )
    s.add_argument(
        "--preview",
        dest="preview",
        action="store_true",
        help="With a set or schema write dry run: also execute the plan "
        "against an isolated engine snapshot and report the structured "
        "old/new changes, cascaded ids, and deferred file operations "
        "(requires Calibre closed; nothing is written)",
    )

    s.add_argument(
        "--select",
        dest="select",
        action="store_true",
        help="With --apply on a set write: show each book's changes and ask "
        "whether to make them, before anything is written (needs a terminal)",
    )

    # --- The acquisition run verbs (Phase 17) & plugin system (Phase 21) ---
    _attach_subcommands(p)
    return p


def _build_run_subparser(sub) -> None:
    """Attach ``cquarry run VERB ...`` as per-verb subparsers (#103).

    Shared parent parsers carry the dual-position flags (``--db``,
    ``--format``, ``--quiet``, ``--apply``, ``--backup-dir``, ``--search``)
    with ``default=argparse.SUPPRESS`` so a subparser can never clobber
    values already parsed at the top level. Splitting the 24 verbs gives
    each verb its own help text and lets argparse reject invalid cross-verb
    combinations (e.g. ``run trash --to EPUB``) with exit 2 before dispatch.
    """
    common_p = argparse.ArgumentParser(add_help=False)
    common_p.add_argument(
        "--db",
        default=argparse.SUPPRESS,
        help="Path to Calibre metadata.db (before or after `run`)",
    )
    common_p.add_argument(
        "--format",
        choices=["json"],
        default=argparse.SUPPRESS,
        help="emit the plan/report as JSON (before or after `run`)",
    )
    common_p.add_argument(
        "--quiet",
        action="store_true",
        default=argparse.SUPPRESS,
        help="suppress decorative output (before or after `run`)",
    )

    apply_p = argparse.ArgumentParser(add_help=False)
    apply_p.add_argument(
        "--apply",
        dest="apply",
        action="store_true",
        default=argparse.SUPPRESS,
        help="execute the plan (default is a dry run)",
    )

    targets_p = argparse.ArgumentParser(add_help=False)
    targets_p.add_argument(
        "--search",
        default=argparse.SUPPRESS,
        help="target set: books matching a search expression (true for every book)",
    )
    targets_p.add_argument(
        "--ids",
        default=None,
        help="target set: explicit book ids (ID[,ID...], or - for standard input)",
    )

    backup_p = argparse.ArgumentParser(add_help=False)
    backup_p.add_argument(
        "--backup-dir",
        dest="backup_dir",
        metavar="DIR",
        default=argparse.SUPPRESS,
        help="required at --apply (and phase2): metadata.db copied here first; outside the library",
    )

    run_p = sub.add_parser(
        "run",
        parents=[common_p],
        allow_abbrev=False,
        help="The acquisition pathway: vet (phase1), import (phase2), curate (phase3)",
    )
    rsub = run_p.add_subparsers(dest="phase", required=True, metavar="VERB")

    # -- acquisition pathway (no --apply; signed manifest is the gate) -----
    # allow_abbrev=False prevents `--apply` from silently abbreviating to
    # `--apply-lossy` on phase1 (or any other destructive prefix accident).
    p1 = rsub.add_parser(
        "phase1",
        parents=[common_p],
        allow_abbrev=False,
        help="vet a downloads dir into a manifest",
    )
    p1.add_argument(
        "dir",
        nargs="?",
        default=None,
        help="the downloads directory to vet",
    )
    p1.add_argument(
        "--staged",
        metavar="RECEIPT",
        help="vet the batch that `cquarry stage apply` made, instead of a "
        "directory; refused if its files no longer match the receipt",
    )
    p1.add_argument(
        "--bindery-report",
        dest="bindery_report",
        metavar="FILE",
        help="also write bindery's raw phase-1 JSON here",
    )
    p1.add_argument(
        "--stamp",
        action="store_true",
        help="drive stamp_pdf on PDFs whose filename parses (file-side write; originals backed up)",
    )
    p1.add_argument(
        "--apply-lossy",
        dest="apply_lossy",
        action="store_true",
        help="apply bindery's gated lossy repairs (file-side write)",
    )
    p1.add_argument(
        "--quarantine",
        action="store_true",
        help="MOVE true DRM hits into _quarantine/ (file-side write). "
        "Without it the verdict and decision are recorded and the file stays where it is",
    )
    p1.add_argument(
        "--exclude-dir",
        dest="exclude_dirs",
        action="append",
        default=None,
        metavar="NAME",
        help="skip every directory named NAME at any depth (repeatable; a "
        "name, not a path), so non-book folders never enter the manifest",
    )
    p1.add_argument(
        "--exclude",
        dest="exclude_globs",
        action="append",
        default=None,
        metavar="GLOB",
        help="skip files whose name matches GLOB, case-insensitively "
        "(repeatable; the file name only, never a path)",
    )

    sign_p = rsub.add_parser(
        "sign", parents=[common_p], help="seal the reviewed manifest for phase 2"
    )
    sign_p.add_argument("--manifest", metavar="FILE", help="the batch manifest")

    approve_p = rsub.add_parser(
        "approve",
        parents=[common_p],
        help="re-derive the approved set from the per-file verdicts",
    )
    approve_p.add_argument("--manifest", metavar="FILE", help="the batch manifest")

    verify_p = rsub.add_parser(
        "verify-seal",
        parents=[common_p],
        help="check a manifest's seal without writing",
    )
    verify_p.add_argument("--manifest", metavar="FILE", help="the batch manifest")

    status_p = rsub.add_parser(
        "status",
        parents=[common_p],
        help="show where a batch stands and what to do next",
    )
    status_p.add_argument(
        "--manifest",
        metavar="FILE",
        help="the batch manifest (default: list every batch in the library)",
    )
    status_p.add_argument(
        "--staged",
        metavar="RECEIPT",
        help="a staged folder's receipt, before phase 1 has made a manifest",
    )
    status_p.add_argument(
        "--plan", metavar="FILE", help="also check this curation plan"
    )
    status_p.add_argument(
        "--book", metavar="ID|FILE", help="show one book's state at every stage"
    )
    status_p.add_argument("--output", metavar="FILE", help="write the report to a file")

    p2 = rsub.add_parser(
        "phase2",
        parents=[common_p, backup_p],
        help="import the signed manifest as one batch",
    )
    p2.add_argument("--manifest", metavar="FILE", help="the batch manifest")
    p2.add_argument(
        "--no-download",
        action="store_true",
        help="preserve reviewed stamps and defer all metadata downloads to phase 3",
    )
    p2.add_argument(
        "--audience",
        default=None,
        help=f"the cc9 #audience value (default: {DEFAULT_AUDIENCE})",
    )
    p2.add_argument(
        "--preservation-store",
        dest="preservation_store",
        default=None,
        metavar="PATH",
        help="append a preservation-event receipt for each imported book "
        "to this JSONL ledger (created on first receipt; never another file)",
    )

    p3 = rsub.add_parser(
        "phase3",
        parents=[common_p, apply_p, backup_p],
        help="curate the import, then the mechanical pass",
    )
    p3.add_argument("--manifest", metavar="FILE", help="the batch manifest")
    p3.add_argument(
        "--reviewed-associations",
        metavar="FILE",
        help="explicit library, book UUID and format evidence for a legacy import",
    )
    p3.add_argument(
        "--recover-reconcile",
        metavar="DB_BACKUP",
        help="record a finished reconcile whose evidence was refused, using the "
        "database backup it reported (writes only the receipt)",
    )
    p3.add_argument(
        "--answer-file",
        dest="answer_file",
        metavar="FILE",
        help="JSON answers {book_id: {tags, comments_html, fixes}} instead of TTY prompts",
    )
    p3.add_argument(
        "--export-plan",
        metavar="FILE",
        help="write the imported books' current values as a curation plan to "
        "fill in (- for stdout); changes nothing else",
    )
    p3.add_argument(
        "--plan",
        metavar="FILE",
        help="check and preview a filled-in curation plan (- for stdin); --apply "
        "with --expect and --backup-dir runs it and the rest of phase 3",
    )
    p3.add_argument(
        "--expect",
        metavar="PLAN_ID",
        help="refuse unless --plan still produces this plan id",
    )
    p3.add_argument(
        "--resume",
        action="store_true",
        help="curate nothing; run only the stages that failed, never ran, or "
        "whose books changed since, then validate",
    )
    p3.add_argument(
        "--rebaseline",
        action="store_true",
        help="with --resume: adopt the library's current files into the "
        "receipt before resuming, for stage work the receipt does not yet "
        "record (the interrupted apply's own committed stages, or stage "
        "work completed by hand); every identity check still holds and "
        "the adoption is recorded per book",
    )

    # -- library operations (dry-run by default; --apply executes) ---------
    conv = rsub.add_parser(
        "convert",
        parents=[common_p, apply_p, targets_p, backup_p],
        help="ebook-convert targets to another format",
    )
    conv.add_argument(
        "--to", dest="to", default=None, metavar="FORMAT", help="the output format"
    )
    conv.add_argument(
        "--from-format",
        dest="from_format",
        default=None,
        metavar="FORMAT",
        help="the source format (default: the largest other format)",
    )
    conv.add_argument(
        "--save-original",
        dest="save_original",
        action="store_true",
        help="snapshot the source format as ORIGINAL_<FMT> before converting",
    )

    pol = rsub.add_parser(
        "polish",
        parents=[common_p, apply_p, targets_p, backup_p],
        help="ebook-polish EPUBs (smarten, subset, jacket, ...)",
    )
    pol.add_argument(
        "--polish-ops",
        dest="polish_ops",
        default=None,
        metavar="OP[,OP...]",
        help="comma list of smarten,unused-css,compress-images,subset-fonts,jacket,kepubify",
    )
    pol.add_argument(
        "--save-original",
        dest="save_original",
        action="store_true",
        help="snapshot the EPUB as ORIGINAL_EPUB before polishing",
    )
    pol.add_argument(
        "--restore-original",
        dest="restore_original",
        action="store_true",
        help="restore ORIGINAL_EPUB over the current EPUB instead of polishing",
    )

    cov = rsub.add_parser(
        "cover",
        parents=[common_p, apply_p, targets_p, backup_p],
        help="set or remove covers",
    )
    cov.add_argument(
        "--cover",
        dest="cover",
        default=None,
        metavar="FILE",
        help="image file to place on every targeted book",
    )
    cov.add_argument(
        "--remove-cover",
        dest="remove_cover",
        action="store_true",
        help="remove the cover instead of setting one",
    )

    csrc = rsub.add_parser(
        "cover-source",
        parents=[common_p, apply_p, targets_p, backup_p],
        help="source covers for coverless books (the ladder)",
    )
    csrc.add_argument(
        "--url",
        dest="url",
        action="append",
        default=None,
        metavar="ID=URL",
        help="fetch book ID's cover from URL (repeatable; overrides the ladder for that book; "
        "an image URL is used directly, an HTML page's og:image is extracted; network at --apply only)",
    )
    csrc.add_argument(
        "--spread-crop",
        dest="spread_crop",
        action="store_true",
        help="take the RIGHT HALF of a landscape render (page 1 or the page-2 fallback; "
        "a front/back cover spread) instead of declining it; measured from the render's own pixels",
    )
    csrc.add_argument(
        "--timeout",
        dest="timeout",
        type=int,
        default=None,
        metavar="SECONDS",
        help="per-URL fetch ceiling (default 60)",
    )

    rsub.add_parser(
        "cover-duplicates",
        parents=[common_p, targets_p],
        help="list books that share one cover image",
    )

    exp = rsub.add_parser(
        "export",
        parents=[common_p, apply_p, targets_p],
        help="copy formats and optional sidecars to a directory",
    )
    exp.add_argument(
        "--dest",
        dest="dest",
        default=None,
        metavar="DIR",
        help="destination directory (required)",
    )
    exp.add_argument(
        "--template",
        dest="template",
        default=None,
        metavar="TPL",
        help="save template (default '{author_sort}/{title} {id}')",
    )
    exp.add_argument(
        "--write-opf", action="store_true", help="write an OPF beside each book"
    )
    exp.add_argument(
        "--save-cover",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="copy standalone cover images (default: yes)",
    )
    exp.add_argument(
        "--save-extra-files",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="copy supplemental data files (default: yes)",
    )
    exp.add_argument(
        "--single-dir", action="store_true", help="save every format into one directory"
    )
    exp.add_argument(
        "--asciiize",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="use ASCII filenames (default: yes)",
    )
    exp.add_argument(
        "--to-lowercase", action="store_true", help="lowercase output names"
    )
    exp.add_argument(
        "--replace-whitespace",
        action="store_true",
        help="replace spaces with underscores",
    )
    exp.add_argument(
        "--update-metadata",
        action="store_true",
        help="use Calibre to embed fresh metadata into exported format copies",
    )

    mrg = rsub.add_parser(
        "merge",
        parents=[common_p, apply_p, backup_p],
        help="fold a duplicate into a keeper book",
    )
    mrg.add_argument(
        "--keeper",
        dest="keeper",
        default=None,
        metavar="ID",
        help="the book that survives",
    )
    mrg.add_argument(
        "--duplicate",
        dest="duplicate",
        default=None,
        metavar="ID",
        help="the book folded into the keeper (lands in the trash)",
    )
    mrg.add_argument(
        "--merge-missing",
        dest="merge_missing",
        action="store_true",
        help="also copy the publisher, date, series, languages, comments and "
        "cover the keeper lacks, and add the duplicate's tags and identifiers",
    )
    mrg.add_argument(
        "--drop-uncarried",
        dest="drop_uncarried",
        action="store_true",
        help="merge even when highlights, bookmarks or linked files can't be "
        "copied to the keeper, and lose them",
    )

    fls = rsub.add_parser(
        "flush",
        parents=[common_p, apply_p, targets_p, backup_p],
        help="embed the OPF-dirty queue (calibredb embed_metadata)",
    )
    fls.add_argument(
        "--chunk",
        dest="chunk",
        type=int,
        default=None,
        metavar="N",
        help="embed_metadata chunk size (default 50)",
    )
    fls.add_argument(
        "--preservation-store",
        dest="preservation_store",
        default=None,
        metavar="PATH",
        help="append a preservation-event receipt for each changed, held "
        "or failed file to this JSONL ledger (created on first receipt; never another file)",
    )

    bkf = rsub.add_parser(
        "backfill",
        parents=[common_p, apply_p, targets_p, backup_p],
        help="fetch title/authors/publisher/isbn from metadata sources",
    )
    bkf.add_argument(
        "--fields",
        dest="fields",
        default=argparse.SUPPRESS,
        metavar="F[,F...]",
        help="comma list of title,authors,publisher,isbn",
    )

    trsh = rsub.add_parser(
        "trash",
        parents=[common_p, apply_p, backup_p],
        help="list, restore, delete, empty, or expire .caltrash",
    )
    trsh.add_argument(
        "--empty",
        dest="empty",
        action="store_true",
        help="with --apply, permanently delete EVERYTHING in .caltrash "
        "(the dry run only lists what is there)",
    )
    trsh.add_argument(
        "--expire",
        dest="expire",
        default=None,
        metavar="DAYS",
        help="with --apply, delete entries older than DAYS (without the flag: upstream's 14-day rule)",
    )
    trsh.add_argument(
        "--restore",
        dest="restore",
        default=None,
        metavar="ID[,ID...]",
        help="with --apply and --backup-dir, restore trashed book(s) (or --formats) into the library",
    )
    trsh.add_argument(
        "--formats",
        dest="formats",
        default=None,
        metavar="FMT[,FMT...]",
        help="with --restore or --copy-to: select these trashed formats",
    )
    trsh.add_argument(
        "--delete",
        dest="delete",
        default=None,
        metavar="ID[,ID...]",
        help="with --apply, permanently delete specific trash entries by book id",
    )

    trsh.add_argument(
        "--copy-to",
        metavar="DIR",
        help="export copies of trash entries to a folder outside the library",
    )
    trsh.add_argument(
        "--ids",
        dest="copy_ids",
        metavar="ID[,ID...]",
        help="with --copy-to: copy only these book IDs (default: all entries)",
    )

    dfiles = rsub.add_parser(
        "data-files",
        parents=[common_p, apply_p],
        help="list, add, rename, or remove extra data/ files on a book",
    )
    dfiles.add_argument(
        "--book",
        dest="book_id",
        type=int,
        default=argparse.SUPPRESS,
        metavar="BOOK_ID",
        help="target book id (required)",
    )
    dfiles.add_argument(
        "--add",
        dest="add_file",
        default=None,
        metavar="FILE",
        help="add a local file into the book's data/ folder (dry run by default; --apply executes)",
    )
    dfiles.add_argument(
        "--relpath",
        dest="relpath",
        default=None,
        metavar="PATH",
        help="with --add: relative path inside data/ (default: source filename)",
    )
    dfiles.add_argument(
        "--rename",
        dest="rename_file",
        nargs=2,
        metavar=("OLD", "NEW"),
        default=None,
        help="rename/move a file within data/ (dry run by default; --apply executes)",
    )
    dfiles.add_argument(
        "--remove",
        dest="remove_file",
        action="append",
        default=None,
        metavar="RELPATH",
        help="permanently delete a file from data/ (repeatable; dry run by default; --apply executes)",
    )
    dfiles.add_argument(
        "--replace",
        dest="replace",
        action="store_true",
        help="with --add, --rename, or --get: overwrite an existing file at the destination",
    )
    dfiles.add_argument(
        "--get",
        dest="get_file",
        metavar="NAME",
        help="copy a book data file outside the library",
    )
    dfiles.add_argument(
        "--output",
        default=argparse.SUPPRESS,
        metavar="FILE",
        help="with --get: output file path outside the library",
    )
    dfiles.add_argument(
        "--auto-rename",
        action="store_true",
        help="with --add: put collisions under a merge conflict directory",
    )

    editp = rsub.add_parser(
        "edit",
        parents=[common_p, apply_p, backup_p, targets_p],
        allow_abbrev=False,
        help="edit one target set's metadata in $EDITOR or from a plan file "
        "(JSON, per-field diff, one batch on --apply)",
    )
    editp.add_argument(
        "--from-pick",
        dest="from_pick",
        action="store_true",
        help="target set: choose the books in the --pick screen",
    )
    editp.add_argument(
        "--fields",
        default=None,
        help="comma-separated subset of the editable fields (default: all)",
    )
    editp.add_argument(
        "--export",
        metavar="FILE",
        default=None,
        help="write the selected books and fields as a plan file and stop "
        "(- for stdout); no editor, no terminal",
    )
    editp.add_argument(
        "--plan",
        metavar="FILE",
        default=None,
        help="preview or --apply an edited plan file (- for stdin); no "
        "editor, no terminal",
    )
    editp.add_argument(
        "--expect",
        metavar="PLAN_ID",
        default=None,
        help="with --plan: refuse unless the plan id matches the dry run's",
    )

    configp = rsub.add_parser(
        "config",
        parents=[common_p],
        allow_abbrev=False,
        help="show which library, settings, plugin folder and theme are in use",
    )
    configp.add_argument(
        "--check-tools",
        action="store_true",
        help="also run each optional tool once and report whether it works, "
        "its version and what needs it",
    )

    completionp = rsub.add_parser(
        "completion",
        parents=[common_p],
        allow_abbrev=False,
        help="print a completion script for your shell",
    )
    completionp.add_argument(
        "shell",
        choices=["bash", "zsh", "fish"],
        help="the shell to print the script for",
    )

    # -- direct library writes (issue #186: calibredb parity) --------------
    addp = rsub.add_parser(
        "add",
        parents=[common_p, apply_p, backup_p],
        allow_abbrev=False,
        help="import book files (or one --empty record) into the library",
    )
    addp.add_argument(
        "files",
        nargs="*",
        default=None,
        metavar="FILE",
        help="book files to import; embedded metadata seeds "
        "title/authors/publisher/pubdate/language/tags (sources are "
        "copied, never moved)",
    )
    addp.add_argument(
        "--empty",
        dest="empty",
        action="store_true",
        help="create one empty book record instead of importing files "
        "(requires --title and --authors)",
    )
    addp.add_argument(
        "--title",
        dest="title",
        default=None,
        metavar="TITLE",
        help="override the seed title (required with --empty; one file "
        "per pass when given)",
    )
    addp.add_argument(
        "--authors",
        dest="authors",
        default=None,
        metavar="NAME;NAME",
        help="override the seed authors (';' = separator, the "
        "--set-authors convention; required with --empty)",
    )
    addp.add_argument(
        "--tags",
        dest="tags",
        default=None,
        metavar="T[,T...]",
        help="tags for the new book(s); replaces the file's embedded tags",
    )
    addp.add_argument(
        "--series",
        dest="series",
        default=None,
        metavar="NAME",
        help="series for the new book(s) (without --series-index the row "
        "lands at index 1.0)",
    )
    addp.add_argument(
        "--series-index",
        dest="series_index",
        type=_series_index_float,
        default=None,
        metavar="N",
        help="series index (requires --series)",
    )
    addp.add_argument(
        "--languages",
        dest="languages",
        default=None,
        metavar="C[,C...]",
        help="comma-separated languages for the new book(s) (canonicalized "
        "like --set-languages)",
    )
    addp.add_argument(
        "--automerge",
        dest="automerge",
        choices=("disabled", "ignore", "overwrite", "new_record", "add_missing"),
        default="disabled",
        help="duplicate policy against identical books (calibredb's "
        "vocabulary; default: disabled, every file imports). add_missing "
        "is CalibreQuarry's own opt-in (#276): a matching book gains the "
        "incoming formats it lacks, a colliding format is skipped with "
        "its bytes preserved",
    )
    addp.add_argument(
        "--cover",
        dest="cover",
        default=None,
        metavar="FILE",
        help="image file (JPEG/PNG) to set as the new book(s)' cover",
    )

    mnt = rsub.add_parser(
        "maintain",
        parents=[common_p, apply_p, backup_p],
        allow_abbrev=False,
        help="vacuum/analyze/integrity-check the database and FTS sidecar",
    )
    mnt.add_argument(
        "--no-vacuum",
        dest="no_vacuum",
        action="store_true",
        help="skip VACUUM (the compacting rewrite of both files)",
    )
    mnt.add_argument(
        "--no-analyze",
        dest="no_analyze",
        action="store_true",
        help="skip ANALYZE (the query planner statistics refresh)",
    )
    mnt.add_argument(
        "--integrity-check",
        dest="integrity_check",
        action="store_true",
        help="run PRAGMA integrity_check at --apply (the dry run always "
        "reports it read-only)",
    )
    mnt.add_argument(
        "--no-fts",
        dest="no_fts",
        action="store_true",
        help="leave full-text-search.db alone",
    )

    rsub.add_parser(
        "refresh-sizes",
        parents=[common_p, apply_p, backup_p],
        allow_abbrev=False,
        help="re-sync every format's stored size to the on-disk truth",
    )

    rcv = rsub.add_parser(
        "recover",
        parents=[common_p, apply_p, backup_p],
        allow_abbrev=False,
        help="list or settle file writes that a crash interrupted",
    )
    rcv.add_argument(
        "--acknowledge",
        dest="acknowledge",
        default=None,
        metavar="TX",
        help="retire one record that needs a decision; the files stay as they are",
    )
    rcv.add_argument(
        "--preservation-store",
        dest="preservation_store",
        default=None,
        metavar="PATH",
        help="with --apply, append a restoration receipt for each settled "
        "book to this JSONL ledger (created on first receipt; never another file)",
    )
    rcv.add_argument(
        "--preservation-verify",
        dest="preservation_verify",
        default=None,
        metavar="PATH",
        help="read-only: run one structured verification pass over this "
        "preservation ledger and exit 0 clean or 1 with findings",
    )
    rcv.add_argument(
        "--fixity",
        dest="fixity",
        default=None,
        choices=("stat", "full"),
        metavar="LEVEL",
        help="with --preservation-verify: stat checks presence and size "
        "(the default, sub-second over large libraries); full hashes bytes",
    )

    # -- annotations and notes writes (issue #188, calibredb parity) -------
    ann = rsub.add_parser(
        "annotations",
        parents=[common_p, apply_p, backup_p],
        allow_abbrev=False,
        help="import, remove, or reindex e-reader annotations",
    )
    ann_actions = ann.add_mutually_exclusive_group()
    ann_actions.add_argument(
        "--import-book",
        dest="import_book",
        type=int,
        default=None,
        metavar="BOOK_ID",
        help="import annotations into this book (with --import-format and "
        "--import-file)",
    )
    ann.add_argument(
        "--import-format",
        dest="import_format",
        default=None,
        metavar="FORMAT",
        help="the destination format of the import (e.g. EPUB)",
    )
    ann.add_argument(
        "--import-file",
        dest="import_file",
        default=None,
        metavar="FILE",
        help="the payload: '-' reads stdin; a JSON object is a "
        "calibre_annotation_collection v1 collection (book_id/format/"
        "user inside), a JSON array is raw annotations (--import-book's "
        "user applies)",
    )
    ann_actions.add_argument(
        "--remove-ids",
        dest="remove_ids",
        default=None,
        metavar="ID[,ID...]",
        help="delete these annotation row ids (the [id] --search-annotations "
        "and JSON exports carry)",
    )
    ann_actions.add_argument(
        "--reindex",
        dest="reindex",
        action="store_true",
        help="rebuild the annotations_fts rows (optionally scoped with --ids)",
    )
    ann.add_argument(
        "--ids",
        dest="annot_book_ids",
        default=None,
        metavar="BOOK_ID[,ID...]",
        help="with --reindex: rebuild and count only these books' annotations",
    )

    notes_p = rsub.add_parser(
        "notes",
        parents=[common_p, apply_p, backup_p],
        allow_abbrev=False,
        help="set or remove entity notes through the native notes seam",
    )
    notes_actions = notes_p.add_mutually_exclusive_group()
    notes_actions.add_argument(
        "--set-note",
        dest="set_note",
        nargs=3,
        default=None,
        metavar=("FIELD", "ITEM_ID", "FILE"),
        help="set one entity note's document; '-' reads the doc from stdin "
        "(HTML or plain text, stored verbatim)",
    )
    notes_actions.add_argument(
        "--remove-note",
        dest="remove_note",
        nargs=2,
        default=None,
        metavar=("FIELD", "ITEM_ID"),
        help="remove one entity note (the engine's empty-doc delete; the "
        "note's resources are garbage-collected)",
    )

    versions_p = rsub.add_parser(
        "versions",
        parents=[common_p],
        allow_abbrev=False,
        help="the opt-in version repository: retained masters, copies, candidates",
        description="The #389 version repository surface over cquarry's "
        "versionrepo: acquire retained representations (immutable masters "
        "as acquired, accepted reading copies, derived alternatives, "
        "held/rejected candidates), inspect history and byte diffs, run "
        "the retention DRY RUN (never deletes), and restore a version "
        "into NEW files. The repository root is an explicit "
        "--versions-root (never inside the library); the library is "
        "only ever read, so Calibre may stay open. Every refusal is "
        "exit 2 with a stated reason; verify with defects exits 1.",
    )
    vactions = versions_p.add_mutually_exclusive_group(required=True)
    vactions.add_argument(
        "--init",
        dest="versions_init",
        action="store_true",
        help="create the repository at --versions-root (refuses a "
        "non-empty directory and any root at or directly inside a "
        "Calibre library)",
    )
    vactions.add_argument(
        "--acquire",
        dest="versions_acquire",
        metavar="BOOK_ID",
        default=None,
        help="copy one book's --object-format file into the repository "
        "under --role (default master): a read-only, digest-verified "
        "private copy; identical bytes deduplicate within the root",
    )
    vactions.add_argument(
        "--history",
        dest="versions_history",
        metavar="BOOK_ID",
        default=None,
        help="list a book's retained versions, newest first",
    )
    vactions.add_argument(
        "--verify",
        dest="versions_verify",
        nargs="?",
        const="__all__",
        default=None,
        metavar="BOOK_ID",
        help="re-read actual bytes for every referenced object (whole "
        "repository, or one book's scope) and report missing, corrupted, "
        "and unreferenced objects; defects exit 1",
    )
    vactions.add_argument(
        "--retention",
        dest="versions_retention",
        nargs="?",
        const="__all__",
        default=None,
        metavar="BOOK_ID",
        help="the retention DRY RUN: per-version object sharing, unique "
        "recoverable copies and bytes; this verb never deletes",
    )
    vactions.add_argument(
        "--diff",
        dest="versions_diff",
        nargs=2,
        default=None,
        metavar=("VERSION_A", "VERSION_B"),
        help="byte-level object diff between two versions of one book",
    )
    vactions.add_argument(
        "--set-role",
        dest="versions_set_role",
        nargs=2,
        default=None,
        metavar=("VERSION_ID", "ROLE"),
        help="move a version's role (held->accepted/rejected, "
        "derived->accepted/rejected, accepted->held; master and "
        "rejected are terminal); the move is recorded in the "
        "manifest's role history",
    )
    vactions.add_argument(
        "--restore",
        dest="versions_restore",
        metavar="VERSION_ID",
        default=None,
        help="write the version's objects as NEW digest-verified files "
        "into --into DIR (which must be empty); a live representation "
        "switch is a separate, gated decision",
    )
    versions_p.add_argument(
        "--versions-root",
        dest="versions_root",
        metavar="DIR",
        default=None,
        help="the repository root (required; created by --init)",
    )
    versions_p.add_argument(
        "--object-format",
        dest="object_format",
        metavar="FMT",
        default=None,
        help="with --acquire: which format to acquire (default EPUB)",
    )
    versions_p.add_argument(
        "--role",
        dest="role",
        choices=["master", "accepted", "derived", "held", "rejected"],
        default=None,
        help="with --acquire: the new version's role (default master)",
    )
    versions_p.add_argument(
        "--note",
        dest="note",
        metavar="TEXT",
        default="",
        help="with --acquire/--set-role: a short recorded note",
    )
    versions_p.add_argument(
        "--into",
        dest="into",
        metavar="DIR",
        default=None,
        help="with --restore: the empty target directory for the new copies",
    )
    versions_p.add_argument(
        "--output",
        dest="output",
        metavar="FILE",
        default=None,
        help="write the report to a file instead of stdout (spec.md's "
        "documented destination; the guard refuses a library file)",
    )

    # -- headless calibre verbs (Phase 20 parity) --------------------------
    bmeta = rsub.add_parser(
        "backup-metadata",
        parents=[common_p, apply_p, backup_p],
        help="regenerate sidecar OPFs over the dirtied queue",
    )
    bmeta.add_argument(
        "--all",
        dest="all",
        action="store_true",
        help="regenerate sidecar OPFs for EVERY book (the default is the dirtied queue only)",
    )

    rstd = rsub.add_parser(
        "restore-database",
        parents=[common_p, apply_p],
        help="rebuild a metadata.db from stored OPFs",
    )
    rstd.add_argument(
        "--target",
        dest="target",
        default=None,
        metavar="DIR",
        help="the library directory to (re)build the database in (an existing metadata.db demands --force)",
    )
    rstd.add_argument(
        "--force",
        dest="force",
        action="store_true",
        help="replace an existing --target/metadata.db (upstream keeps the old one as metadata_pre_restore.db)",
    )

    cln = rsub.add_parser(
        "clone",
        parents=[common_p, apply_p],
        help="create a fresh-schema empty library",
    )
    cln.add_argument(
        "--target",
        dest="target",
        default=None,
        metavar="DIR",
        help="the empty folder receiving the fresh schema",
    )

    create = rsub.add_parser(
        "create-library",
        parents=[common_p, apply_p],
        help="initialize an empty Calibre library at a new destination",
    )
    create.add_argument(
        "--target", metavar="DIR", help="new or empty library directory"
    )

    ftsi = rsub.add_parser(
        "fts-index",
        parents=[common_p, apply_p, backup_p, targets_p],
        help="report or configure FTS, manage its queue, or extract with Calibre",
    )
    fts_actions = ftsi.add_mutually_exclusive_group()
    fts_actions.add_argument(
        "--enable", action="store_true", help="enable the durable FTS preference"
    )
    fts_actions.add_argument(
        "--disable", action="store_true", help="disable the durable FTS preference"
    )
    fts_actions.add_argument(
        "--fts-status",
        action="store_true",
        default=argparse.SUPPRESS,
        help="report the durable preference and queued format count",
    )
    fts_actions.add_argument(
        "--queue-reindex",
        action="store_true",
        help="queue format pairs for later extraction",
    )
    fts_actions.add_argument(
        "--queue-clear", action="store_true", help="clear pending extraction pairs"
    )
    fts_actions.add_argument(
        "--extract-now",
        action="store_true",
        help="use Calibre to index the pending queue (also the default)",
    )

    cepub = rsub.add_parser(
        "catalog-epub",
        parents=[common_p, apply_p, targets_p],
        help="calibredb's EPUB catalog plugin",
    )
    cepub.add_argument(
        "--dest",
        dest="dest",
        default=None,
        metavar="FILE",
        help="destination .epub file (extension enforced, required)",
    )

    cbib = rsub.add_parser(
        "catalog-bibtex",
        parents=[common_p, apply_p, targets_p],
        help="export a BibTeX catalog from Calibre metadata",
    )
    cbib.add_argument(
        "--dest",
        dest="dest",
        default=None,
        metavar="FILE",
        help="destination .bib file (extension enforced, required)",
    )

    cust = rsub.add_parser(
        "customize",
        parents=[common_p, apply_p],
        help="manage Calibre plugins without the GUI",
    )
    cust.add_argument(
        "--list-plugins",
        dest="list_plugins",
        action="store_true",
        help="list the installed plugins (read-only)",
    )
    cust.add_argument(
        "--add-plugin",
        dest="add_plugin",
        default=None,
        metavar="ZIP",
        help="install a plugin zip (dry run by default; --apply with Calibre closed)",
    )
    cust.add_argument(
        "--remove-plugin",
        dest="remove_plugin",
        default=None,
        metavar="NAME",
        help="remove a custom plugin by name (builtins are unaffected)",
    )
    cust.add_argument(
        "--enable-plugin",
        dest="enable_plugin",
        default=None,
        metavar="NAME",
        help="enable the named plugin",
    )
    cust.add_argument(
        "--disable-plugin",
        dest="disable_plugin",
        default=None,
        metavar="NAME",
        help="disable the named plugin",
    )

    dbg = rsub.add_parser(
        "debug-tools",
        parents=[common_p, apply_p],
        help="explode / implode / diff / kepubify / inspect-mobi",
    )
    dbg.add_argument(
        "--explode",
        dest="explode",
        nargs=2,
        metavar=("FILE", "DIR"),
        default=None,
        help="explode a book into editable parts (creates DIR; the file is untouched)",
    )
    dbg.add_argument(
        "--implode",
        dest="implode",
        nargs=2,
        metavar=("DIR", "FILE"),
        default=None,
        help="rebuild FILE from a previous explode's DIR",
    )
    dbg.add_argument(
        "--diff",
        dest="diff",
        nargs=2,
        metavar=("OLD", "NEW"),
        default=None,
        help="calibre's diff tool over two files",
    )
    dbg.add_argument(
        "--kepubify",
        dest="kepubify",
        nargs="+",
        metavar="FILE",
        default=None,
        help="KEPUB conversion without a full conversion (writes FILE.kepub.epub beside it)",
    )
    dbg.add_argument(
        "--un-kepubify",
        dest="un_kepubify",
        nargs="+",
        metavar="FILE",
        default=None,
        help="the reverse KEPUB conversion",
    )
    dbg.add_argument(
        "--inspect-mobi",
        dest="inspect_mobi",
        nargs="+",
        metavar="FILE",
        default=None,
        help="MOBI structure dump",
    )

    dev = rsub.add_parser(
        "device",
        parents=[common_p, apply_p],
        help="list, read, and (at --apply) change files on a reader",
    )
    for _dflag, _dhelp in (
        ("--device-ls", "list PATH on the connected device"),
        ("--device-cat", "print PATH from the device"),
    ):
        dev.add_argument(
            _dflag,
            dest=_dflag[2:].replace("-", "_"),
            nargs=1,
            metavar="PATH",
            default=None,
            help=_dhelp,
        )
    for _dflag, _dhelp in (
        ("--device-df", "show the device's filesystem usage"),
        ("--device-books", "list the books on the device"),
    ):
        dev.add_argument(
            _dflag,
            dest=_dflag[2:].replace("-", "_"),
            action="store_true",
            help=_dhelp,
        )
    for _dflag, _dhelp in (
        ("--device-mkdir", "create a folder on the device"),
        ("--device-rm", "DELETE a file or empty folder from the device"),
        ("--device-touch", "create an empty file on the device"),
    ):
        dev.add_argument(
            _dflag,
            dest=_dflag[2:].replace("-", "_"),
            nargs=1,
            metavar="PATH",
            default=None,
            help=_dhelp + " (dry run by default; --apply executes)",
        )
    dev.add_argument(
        "--device-cp",
        dest="device_cp",
        nargs=2,
        metavar=("SRC", "DST"),
        default=None,
        help="copy to/from the device (one side is a device path; dry run by default; --apply executes)",
    )

    nws = rsub.add_parser(
        "news",
        parents=[common_p, apply_p],
        help="fetch news editions via Calibre's recipes (network at --apply)",
    )
    nws.add_argument(
        "--recipe",
        dest="recipe",
        action="append",
        default=None,
        metavar="TITLE",
        help="fetch this recipe (exact title from `run news --list`); repeatable, overrides curated defaults",
    )
    nws.add_argument(
        "--all",
        dest="all",
        action="store_true",
        help="fetch EVERY builtin recipe (curated free defaults need no flag)",
    )
    nws.add_argument(
        "--list",
        dest="list",
        action="store_true",
        help="print every builtin recipe title (one per line) and exit; --format json wraps them",
    )
    nws.add_argument(
        "--dest",
        dest="dest",
        default=None,
        metavar="DIR",
        help="edition directory (default ./news/<date>)",
    )
    nws.add_argument(
        "--timeout",
        dest="timeout",
        type=int,
        default=None,
        metavar="SECONDS",
        help="per-recipe fetch ceiling (default 1200; image-heavy editions are the norm)",
    )
    nws.add_argument(
        "--force",
        dest="force",
        action="store_true",
        help="re-fetch editions whose output file already exists",
    )


def _build_plugin_subparser(sub) -> None:
    """Attach ``cquarry plugin <cmd> ...`` subparsers."""
    plugin_p = sub.add_parser(
        "plugin",
        help="The plugin system: add/list/install/remove/update/verify/run "
        "over git-sourced plugins; write-capable ones pass the "
        "verify-and-approve gate",
    )
    psub = plugin_p.add_subparsers(dest="plugin_command", required=True)
    add_p = psub.add_parser(
        "add",
        help="register a source (git URL or local path), discover its "
        "manifests, and install the plugins (write-capable through the gate)",
    )
    add_p.add_argument("url", help="a git URL or a local directory path")
    add_p.add_argument(
        "--plugin",
        action="append",
        metavar="NAME",
        help="install only this plugin from a multi-plugin source (repeatable)",
    )
    add_p.add_argument(
        "--no-install",
        action="store_true",
        help="register the source alone; install later with `plugin install`",
    )
    add_p.add_argument(
        "--force",
        action="store_true",
        help="re-discover an already-registered source (git sources fetch first)",
    )
    add_p.add_argument(
        "--yes",
        action="store_true",
        help="record the write approval without the interactive prompt",
    )
    list_p = psub.add_parser(
        "list", help="the registry rendered; --format json is the machine surface"
    )
    list_p.add_argument(
        "--format",
        # No parser choices: cmd_list validates explicitly so main()
        # RETURNS the exit-2 refusal instead of argparse raising, and a
        # prefix --format json restores in _main (#306).
        default=None,
        help="json only (text is the default)",
    )
    install_p = psub.add_parser(
        "install", help="install one plugin from an already-registered source"
    )
    install_p.add_argument("name", help="the plugin's manifest name")
    install_p.add_argument(
        "--yes", action="store_true", help="record the approval without the prompt"
    )
    remove_p = psub.add_parser(
        "remove", help="unregister a plugin, or forget a whole source with --source"
    )
    remove_p.add_argument(
        "name", nargs="?", default=None, help="the installed plugin's name"
    )
    remove_p.add_argument(
        "--source",
        default=None,
        help="forget this source (url or slug) and its plugins",
    )
    update_p = psub.add_parser(
        "update",
        help="fetch the sources, hash-compare every installed plugin, and "
        "re-gate write-capable changes (the old payload stays installed "
        "otherwise)",
    )
    update_p.add_argument(
        "names", nargs="*", help="installed plugin names (their sources are what sync)"
    )
    update_p.add_argument(
        "--all", dest="all", action="store_true", help="sync every registered source"
    )
    update_p.add_argument(
        "--yes", action="store_true", help="record re-approvals without the prompt"
    )
    verify_p = psub.add_parser(
        "verify",
        help="the test run (manifest checks, floors, load, probes) against a "
        "scratch library, then the approval prompt for write-capable plugins",
    )
    verify_p.add_argument("name", help="the plugin's manifest name")
    verify_p.add_argument(
        "--spec",
        default=None,
        help='a JSON test spec: {"probes": ["<verb> <args>", ...]} (the custom '
        "half of the harness)",
    )
    verify_p.add_argument(
        "--yes", action="store_true", help="record the approval without the prompt"
    )
    prun_p = psub.add_parser(
        "run",
        help="invoke an installed plugin verb (dry-run default; --apply executes)",
    )
    prun_p.add_argument("plugin_name", help="the installed plugin's name")
    prun_p.add_argument(
        "plugin_args",
        nargs=argparse.REMAINDER,
        help="[verb] [args...] passed verbatim to the plugin (bare: list the "
        "verbs); the host's --apply/--db precede the plugin NAME because the "
        "tail is the plugin's own flag space",
    )
    prun_p.add_argument(
        "--library",
        default=None,
        help="the library the verb reads (path to metadata.db; the saved "
        "default when omitted; a separate flag from --db so the subparser "
        "can never clobber the top-level value)",
    )
    prun_p.add_argument(
        "--apply",
        action="store_true",
        default=argparse.SUPPRESS,
        help="allow writes (the recorded approval must match the live payload)",
    )
    prun_p.add_argument(
        "--backup-dir",
        default=argparse.SUPPRESS,
        help="required with --apply on a write-capable plugin: the "
        "mandatory out-of-tree metadata.db backup lands here (outside "
        "the library directory)",
    )


def _attach_subcommands(p: argparse.ArgumentParser) -> None:
    from cquarry_cli.intake.commands import attach as attach_intake

    sub = p.add_subparsers(dest="subcommand")
    _build_run_subparser(sub)
    _build_plugin_subparser(sub)
    attach_intake(sub)
