"""The CLI entry: argument parsing, mode dispatch, exit-code mapping.

The frontend contract lives in this file's shape: cquarry derives every
predicate and stat, the read modes render, the write verbs funnel
through writeops, and the output guard (``open_output``) refuses any
report aimed at the database or the library root. Argument problems
exit 2; lock/write and validation errors exit 1; read-surface parse
failures exit 1."""

import argparse
import json
import os
import shlex
import sqlite3
import sys
from contextlib import suppress

from cquarry.db import CalibreDB
from cquarry.helpers import find_db
from cquarry.integrity import find_untagged
from vir_tui import available_themes, configure_theme

from cquarry_cli import VERSION
from cquarry_cli.dests import WRITE_FLAG_DESTS
from cquarry_cli.helpcli import (
    DISPLAY_TITLE,
    MODES_TITLE,
    MODIFIERS_TITLE,
    OUTPUT_TITLE,
    SCOPING_TITLE,
    SET_TITLE,
    WRITE_TITLE,
    overview,
    paint,
)
from cquarry_cli.manifest import DEFAULT_AUDIENCE
from cquarry_cli.output import OutputRefusedError
from cquarry_cli.restrict import RestrictedView, evaluate_search, restrict_refusal
from cquarry_cli.modes.analytics import (
    show_author_stats,
    show_genre_breakdown,
    show_pace_stats,
    show_reading_stats,
    show_tag_tree,
    show_wing_overlap,
)
from cquarry_cli.modes.audit import run_audit, show_health
from cquarry_cli.modes.catalog import (
    run_all_saved_searches,
    write_all_wings,
    write_catalog,
)
from cquarry_cli.modes.detail import show_book, show_book_json
from cquarry_cli.modes.common import emit_json
from cquarry_cli.modes.display import (
    show_entities,
    show_identifierless,
    show_reading_progress,
    show_recent,
    show_series,
    show_wings,
)
from cquarry_cli.modes.export import (
    run_annotations_export,
    run_export,
    run_search_export,
)
from cquarry_cli.modes.facets import show_categories, show_facets
from cquarry_cli.modes.fts import run_fts_search, run_fts_status
from cquarry_cli.modes.info import show_columns, show_info
from cquarry_cli.modes.librarything import run_librarything_export
from cquarry_cli.modes.stats import show_format_stats, show_stats
from cquarry_cli.modes.tags import show_tag_dump
from cquarry_cli.modes.trash import show_trash
from cquarry_cli.tui import interactive_menu
from cquarry_cli.schemawrite import dispatch_schema_write
from cquarry_cli.setwrite import dispatch_set_write
from cquarry_cli.writeops import dispatch_write


def _book_ids(value: str) -> list[int]:
    """Parse --book's id list: `42` or `42,43,44` (whitespace tolerated).

    An empty string is the bare `--book` form (argparse applies the type to
    the const too) and comes back as an empty list for the dispatch to
    resolve: with --untagged it selects the untagged set, without one it is
    a usage error.
    """
    ids: list[int] = []
    for part in (value or "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            ids.append(int(part))
        except ValueError:
            raise argparse.ArgumentTypeError(f"invalid book id {part!r}") from None
    return ids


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
            "  cquarry --help read|write|set|run|plugin|intake|examples|all|json\n"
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
        help="compact overview (deep dives: --help read|write|set|run|examples|all)",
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
        choices=("title_author", "fuzzy_title_author", "isbn", "format_hash"),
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
    group.add_argument(
        "--recent",
        type=int,
        nargs="?",
        const=20,
        default=None,
        help="Show N most recently added books (default: 20; --format "
        "json emits the slim rows)",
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
        "(composes with --restrict, --category-sort, and --format json|csv)",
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
        "Case- and accent-folded; composes with --restrict, --fmt, and --snippets. "
        "Prints an index-staleness summary after the matches unless --quiet",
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
        help="With --fts: attach context snippets around the first match per format",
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
        "--wings", action="store_true", help="List all virtual library wings"
    )
    mods.add_argument(
        "--counts",
        action="store_true",
        help="With --wings: use Calibre sidebar order with book counts",
    )
    group.add_argument(
        "--tags", action="store_true", help="Dump every tag with its book count"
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
    group.add_argument(
        "--book",
        dest="book",
        nargs="?",
        const="",
        default=None,
        type=_book_ids,
        metavar="BOOK_ID[,BOOK_ID...]",
        help="Show the full record for one book or a comma-separated list: "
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

    mods.add_argument(
        "--id",
        dest="book_id",
        type=int,
        default=None,
        metavar="BOOK_ID",
        help="Scope --export-annotations to a single Calibre book id",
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
        "and --book/--id",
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
        "accepts json/md/text; --catalog sweeps accept md",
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
        help="Show tags instead of ratings in catalog output",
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
        type=float,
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
        "--remove-format",
        dest="remove_format",
        nargs=2,
        metavar=("BOOK_ID", "FORMAT"),
        default=None,
        help="Drop a format row (leaves the file on disk untouched)",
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
        "(merges into NEW when that row already exists)",
    )
    w.add_argument(
        "--remove-entity",
        dest="remove_entity",
        nargs=2,
        metavar=("KIND", "NAME"),
        default=None,
        help="Delete a series, publishers, or tags entity everywhere (unlinks "
        "every book carrying it and drops the entity row)",
    )
    w.add_argument(
        "--vl-add",
        dest="vl_add",
        nargs=2,
        metavar=("NAME", "EXPR"),
        default=None,
        help="Add (or replace) a virtual library (dry run by default; --apply "
        "with --backup-dir and Calibre closed)",
    )
    w.add_argument(
        "--vl-delete",
        dest="vl_delete",
        metavar="NAME",
        default=None,
        help="Delete a virtual library by its stored name (dry run by default; "
        "--apply with --backup-dir and Calibre closed)",
    )
    w.add_argument(
        "--vl-rename",
        dest="vl_rename",
        nargs=2,
        metavar=("OLD", "NEW"),
        default=None,
        help="Rename a virtual library (refuses to overwrite an existing name; "
        "dry run by default; --apply with --backup-dir and Calibre closed)",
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
        help="Target set: explicit book ids (set mode)",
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
        help="target set: books matching a search expression",
    )
    targets_p.add_argument(
        "--ids",
        default=None,
        help="target set: explicit book ids (ID[,ID...])",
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

    p2 = rsub.add_parser(
        "phase2",
        parents=[common_p, backup_p],
        help="import the signed manifest as one batch",
    )
    p2.add_argument("--manifest", metavar="FILE", help="the batch manifest")
    p2.add_argument(
        "--audience",
        default=None,
        help=f"the cc9 #audience value (default: {DEFAULT_AUDIENCE})",
    )

    p3 = rsub.add_parser(
        "phase3",
        parents=[common_p],
        help="curate the import, then the mechanical pass",
    )
    p3.add_argument("--manifest", metavar="FILE", help="the batch manifest")
    p3.add_argument(
        "--answer-file",
        dest="answer_file",
        metavar="FILE",
        help="JSON answers {book_id: {tags, comments_html, fixes}} instead of TTY prompts",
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
        "--format", default=None, help="json only (text is the default)"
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


#: Per-read-mode support table for ``--format`` and ``--output`` (#103).
#: Each entry maps ``mode_key -> (cli_flag, allowed_formats, allows_output)``.
#: ``allows_output`` is ``True`` (always), ``False`` (never), or ``"json"``
#: (only when ``--format json`` is active).
_READ_MODE_IO: dict[str, tuple[str, tuple[str, ...], bool | str]] = {
    "format_stats": ("--format-stats", ("json",), "json"),
    "export_annotations": ("--export-annotations", ("json", "md", "text"), True),
    "exportlt": ("--exportlt", (), True),
    "catalog": ("--catalog", ("md",), True),
    "all_wings": ("--all-wings", ("md",), False),
    "all_saved_searches": ("--all-saved-searches", ("md",), False),
    "stats": ("--stats", ("json",), "json"),
    "analytics": ("--analytics", ("json",), "json"),
    "health": ("--health", ("json",), "json"),
    "pick": ("--pick", (), False),
    "audit": ("--audit", ("csv",), True),
    "recent": ("--recent", ("json",), "json"),
    "series": ("--series", ("json",), "json"),
    "export": ("--export", ("json", "csv", "ai"), True),
    "search": ("--search", ("json", "csv", "ai", "md"), True),
    "facets": ("--facets", ("json", "csv"), True),
    "categories": ("--categories", ("json", "csv"), True),
    "fts": ("--fts", ("json",), True),
    "fts_status": ("--fts-status", ("json",), "json"),
    "identifierless": ("--identifierless", ("json",), "json"),
    "trash": ("--trash", ("json",), "json"),
    "wings": ("--wings", ("json",), "json"),
    "tags": ("--tags", ("json",), "json"),
    "book": ("--book", ("json",), "json"),
    "entities": ("--entities", ("json",), "json"),
    "reading_progress": ("--reading-progress", ("json",), "json"),
    "columns": ("--columns", ("json",), "json"),
    "info": ("--info", ("json",), "json"),
    "wing": ("--wing", ("md",), True),
}


def _active_read_mode(args) -> str | None:
    """Identify which read mode will execute for ``args``, or None."""
    if args.format_stats:
        return "format_stats"
    if args.export_annotations:
        return "export_annotations"
    if args.exportlt:
        return "exportlt"
    if args.catalog:
        return "catalog"
    if args.all_wings:
        return "all_wings"
    if args.all_saved_searches:
        return "all_saved_searches"
    if args.stats:
        return "stats"
    if args.analytics:
        return "analytics"
    if args.health:
        return "health"
    if args.pick:
        return "pick"
    if args.audit:
        return "audit"
    if args.recent is not None:
        return "recent"
    if args.series:
        return "series"
    if args.export:
        return "export"
    if args.search is not None:
        return "search"
    if args.facets is not None:
        return "facets"
    if args.categories:
        return "categories"
    if args.fts is not None:
        return "fts"
    if args.fts_status:
        return "fts_status"
    if getattr(args, "identifierless", False):
        return "identifierless"
    if args.trash:
        return "trash"
    if args.wings:
        return "wings"
    if args.tags:
        return "tags"
    if args.untagged or args.book is not None:
        return "book"
    if args.entities:
        return "entities"
    if args.reading_progress:
        return "reading_progress"
    if args.columns:
        return "columns"
    if args.info:
        return "info"
    if args.wing is not None:
        return "wing"
    return None


def _validate_mode_io(args) -> str | None:
    """Return an error string if ``--format`` or ``--output`` is unsupported
    by the active read mode, else None."""
    mode = _active_read_mode(args)
    if mode is None:
        return None
    if getattr(args, "as_opf", False):
        return "--as-opf does not accept --format." if args.format is not None else None
    flag, allowed_formats, allows_output = _READ_MODE_IO[mode]
    fmt = getattr(args, "format", None)
    if fmt is not None and fmt not in allowed_formats:
        if len(allowed_formats) == 1:
            return f"{flag} supports --format {allowed_formats[0]} only."
        if allowed_formats:
            return (
                f"Unknown format {fmt!r} for {flag} "
                f"(supports --format {'/'.join(allowed_formats)} only)."
            )
        return f"{flag} does not support --format (got {fmt!r})."
    out = getattr(args, "output", None)
    if out is not None:
        if allows_output is False:
            return f"{flag} does not support --output."
        if allows_output == "json" and fmt != "json":
            return f"{flag} supports --output with --format json only."
    return None


def _attach_subcommands(p: argparse.ArgumentParser) -> None:
    from cquarry_cli.intake.commands import attach as attach_intake

    sub = p.add_subparsers(dest="subcommand")
    _build_run_subparser(sub)
    _build_plugin_subparser(sub)
    attach_intake(sub)


def _preapply_theme(parser, argv: list[str]) -> None:
    """Apply the root theme before rendering help."""
    from cquarry_cli.helpcli import _walk_options

    valid = available_themes()
    selected = None
    for _, action, _, values in _walk_options(parser, argv):
        if action.dest != "theme":
            continue
        val = values[0] if values else ""
        if val not in valid:
            raise ValueError(
                f"--theme {val!r} is invalid; available themes: {', '.join(valid)}"
            )
        selected = val
    if selected is not None:
        configure_theme(preset=selected)


def _supplied(args, dest: str) -> bool:
    value = getattr(args, dest, None)
    return value is not None and value is not False and value != []


def main(argv: list[str] | None = None) -> int:
    try:
        code = _main(argv)
        sys.stdout.flush()
        return code
    except BrokenPipeError:
        # Keep interpreter shutdown from retrying a buffered write to a closed pipe.
        with suppress(AttributeError, OSError):
            fd = os.open(os.devnull, os.O_WRONLY)
            try:
                os.dup2(fd, sys.stdout.fileno())
            finally:
                os.close(fd)
        return 0


def _main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    argv = list(argv)
    from cquarry_cli.helpcli import _walk_options, first_positional_index, handle_help

    parser = None
    if ("--help" in argv or "-h" in argv) and any(
        arg == "--theme" or arg.startswith("--theme=") for arg in argv
    ):
        parser = build_parser()
        position = first_positional_index(parser, argv)
        try:
            _preapply_theme(parser, argv[:position])
        except ValueError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 2
    helped = handle_help(argv, parser=parser)
    if helped is not None:
        # text arrives final (painted by the intercept unless it is JSON)
        code, text = helped
        print(text, file=sys.stdout if code == 0 else sys.stderr)
        return code
    if len(argv) == 0:
        return interactive_menu()
    if (len(argv) == 2 and argv[0] == "--theme" and argv[1] in available_themes()) or (
        len(argv) == 1
        and argv[0].startswith("--theme=")
        and argv[0].partition("=")[2] in available_themes()
    ):
        _preapply_theme(parser or build_parser(), argv)
        return interactive_menu()

    try:
        parser = parser or build_parser()
        args = parser.parse_args(argv)
        if args.theme is not None:
            configure_theme(preset=args.theme)
        command = getattr(args, "subcommand", None)
        root_args = args
        prefix = []
        if command:
            position = first_positional_index(parser, argv)
            if position is not None:
                # Some verbs own a flag also used as a top-level read mode
                # (for example run export --search). Only inspect the prefix.
                prefix = argv[:position]
                root_args = parser.parse_args(prefix)
        modes_group = next(g for g in parser._action_groups if g.title == MODES_TITLE)
        picked = [a for a in modes_group._group_actions if _supplied(root_args, a.dest)]
        if len(picked) > 1 and {a.dest for a in picked} != {"exportlt", "search"}:
            print(
                "ERROR: modes are mutually exclusive; pick one of: "
                + ", ".join("/".join(a.option_strings) for a in picked),
                file=sys.stderr,
            )
            return 2
        read_mode = _active_read_mode(root_args)
        writes = [dest for dest in WRITE_FLAG_DESTS if _supplied(root_args, dest)]
        if command:
            if root_args.restrict is not None:
                print(
                    f"ERROR: --restrict scopes read modes only. Remove it when invoking {command} verbs.",
                    file=sys.stderr,
                )
                return 2
            child = parser
            while True:
                sub = next(
                    (
                        a
                        for a in child._actions
                        if isinstance(a, argparse._SubParsersAction)
                    ),
                    None,
                )
                if sub is None:
                    break
                child = sub.choices[getattr(args, sub.dest)]
            permitted = {"db", "theme", "quiet", "format", "apply", "backup_dir"}
            child_options = {a.dest: a for a in child._actions}
            conflicts = []
            for _, action, flag, _ in _walk_options(parser, prefix):
                dest = action.dest
                if dest in {"db", "theme"}:
                    continue
                option = child_options.get(dest)
                if (
                    dest not in permitted
                    or option is None
                    or (
                        option.choices is not None
                        and getattr(root_args, dest) not in option.choices
                    )
                ):
                    conflicts.append(flag)
            if conflicts:
                print(
                    f"ERROR: {command} takes its own arguments. Remove "
                    + ", ".join(conflicts)
                    + ".",
                    file=sys.stderr,
                )
                return 2
        elif read_mode and writes:
            print(
                "ERROR: read modes cannot be combined with write flags.",
                file=sys.stderr,
            )
            return 2
        for flag, supplied, valid, owner in (
            ("--untagged", root_args.untagged, root_args.book is not None, "--book"),
            (
                "--duplicate-key",
                root_args.duplicate_key,
                read_mode == "audit",
                "--audit",
            ),
            (
                "--fail-on-findings",
                root_args.fail_on_findings,
                root_args.health,
                "--health",
            ),
            ("--suggest", root_args.suggest, root_args.health, "--health"),
            ("--ignore-names", root_args.ignore_names, root_args.health, "--health"),
            ("--counts", root_args.counts, root_args.wings, "--wings"),
            ("--pick-field", root_args.pick_field, root_args.pick, "--pick"),
            ("--as-opf", root_args.as_opf, read_mode == "book", "--book"),
            (
                "--column-is-multiple",
                root_args.column_is_multiple,
                root_args.add_custom_column,
                "--add-custom-column",
            ),
        ):
            if supplied and not valid:
                print(f"ERROR: {flag} is a modifier of {owner}.", file=sys.stderr)
                return 2
        wing = root_args.wing
        if wing is not None:
            if not wing.strip():
                print("ERROR: --wing needs a non-empty wing name.", file=sys.stderr)
                return 2
            if read_mode not in ("catalog", "wing"):
                operand = (
                    wing if wing.isalnum() else json.dumps(wing, ensure_ascii=False)
                )
                restrict = shlex.quote(f"vl:{operand}")
                print(
                    f"ERROR: --wing is for catalogs. Use --restrict {restrict} to scope this read mode.",
                    file=sys.stderr,
                )
                return 2
        if root_args.fts is not None and not root_args.fts.strip():
            print("ERROR: --fts needs a non-empty search query.", file=sys.stderr)
            return 2
        if root_args.confirm_remove and root_args.remove_book is None:
            print("ERROR: --confirm-remove requires --remove-book.", file=sys.stderr)
            return 2
        if getattr(args, "intake_handler", None):
            from cquarry_cli.intake.common import invoke

            return invoke(args.intake_handler, args)
        if getattr(args, "subcommand", None) == "run":
            from cquarry_cli.run import dispatch_run

            return dispatch_run(args)
        if getattr(args, "plugin_command", None):
            # The plugin family dispatches before find_db: add/list/update/
            # verify are library-free, and `plugin run` binds its own library
            # (the fixture scratch under verify, the found one at run time).
            from cquarry_cli.plugins import dispatch_plugin

            return dispatch_plugin(args)
        if (
            args.series_index is not None
            and not args.set_series
            and not args.batch_set_series
        ):
            print(
                "ERROR: --series-index is only valid together with --set-series "
                "or --batch-set-series.",
                file=sys.stderr,
            )
            return 2
        # --restrict is a read-surface modifier (Phase 19 A.2). It composes
        # with every read mode through the RestrictedView; the combinations
        # where scoping is meaningless or dangerous are refused here,
        # before anything opens.
        if args.restrict:
            refusal = restrict_refusal(args)
            if refusal:
                print(f"ERROR: --restrict {refusal}.", file=sys.stderr)
                return 2

        if args.set_from_opf:
            if len(writes) != 1 or args.commit_per_book:
                print("ERROR: --set-from-opf is a standalone write.", file=sys.stderr)
                return 2
            from cquarry_cli.writeops import write_from_opf

            return write_from_opf(args)

        if not writes and (
            args.apply or args.backup_dir or args.commit_per_book or args.preview
        ):
            # The set dispatcher reports dangling modifiers without opening a DB.
            return dispatch_set_write(args, None)
        if read_mode is None and not writes:
            print(paint(overview(parser)))
            return 2
        if args.pick:
            from cquarry_cli.picker import run_picker

            if io_error := _validate_mode_io(args):
                print(f"ERROR: {io_error}", file=sys.stderr)
                return 2
            return run_picker(args.db, args.restrict, args.pick_field or "id")

        db_path = find_db(args.db)
        # Set writes dispatch FIRST so a single-book/set combination is
        # rejected before any single-book verb executes; it returns None
        # when no set-mode flag is present. Write verbs (opt-in) are
        # dispatched before any read mode opens the database read-only;
        # writeops owns WritableCalibreDB and the error-to-exit-code
        # mapping (validation -> 2, lock/write -> 1).
        # Schema writes dispatch first: mixing a library-wide preference
        # write with a book-targeting verb is refused, never sorted out.
        handled = dispatch_schema_write(args, db_path)
        if handled is not None:
            return handled

        handled = dispatch_set_write(args, db_path)
        if handled is not None:
            return handled

        handled = dispatch_write(args, db_path)
        if handled is not None:
            return handled

        io_error = _validate_mode_io(args)
        if io_error is not None:
            print(f"ERROR: {io_error}", file=sys.stderr)
            return 2

        with CalibreDB(db_path) as db:
            if args.restrict:
                # One resolve point for the whole read surface: the view
                # below scopes every mode's universe to these ids. A
                # parse failure exits 1, matching --search's.
                from cquarry.search import ParseException

                try:
                    restrict_ids = db.compile_search(args.restrict).evaluate()
                except (ParseException, ValueError) as e:
                    print(
                        f"ERROR: could not parse the --restrict expression: {e}",
                        file=sys.stderr,
                    )
                    return 1
                db = RestrictedView(db, restrict_ids)

            if args.format_stats:
                show_format_stats(
                    db, quiet=args.quiet, fmt=args.format, output=args.output
                )
                return 0

            if args.export_annotations:
                return run_annotations_export(
                    db,
                    args.book_id,
                    args.output,
                    user=args.annot_user,
                    kind=args.annot_kind,
                    style=args.annot_style,
                    sort_by_cfi=args.sort_by_cfi,
                    fmt=args.format,
                    quiet=args.quiet,
                )

            if args.exportlt:
                outdir = args.outdir or args.output or "librarything_export"
                matching_ids = None
                if args.search is not None:
                    try:
                        matching_ids = evaluate_search(db, args.search)
                    except Exception as e:
                        print(f"Error parsing search query: {e}", file=sys.stderr)
                        return 1
                    if not matching_ids:
                        print(
                            f"No books matched the query: '{args.search}'. Nothing written.",
                            file=sys.stderr,
                        )
                        return 0

                # The self-check verdict ("do not upload") is the
                # contract: a failed check must fail the verb, not exit 0
                # behind the operator's back.
                return run_librarything_export(
                    db, outdir=outdir, matching_ids=matching_ids, quiet=args.quiet
                )

            if args.catalog:
                output = args.output or (
                    "catalog.md" if args.format == "md" else "catalog.txt"
                )
                return write_catalog(
                    db,
                    output,
                    wing=args.wing,
                    primary_only=args.primary_only,
                    show_tags=args.show_tags,
                    show_id=args.show_id,
                    show_custom=args.show_custom,
                    plugin_data=args.plugin_data,
                    author_details=args.show_author_details,
                    quiet=args.quiet,
                    fmt=args.format,
                )

            if args.all_wings:
                outdir = args.outdir or "catalogs"
                return write_all_wings(
                    db,
                    outdir,
                    primary_only=args.primary_only,
                    show_tags=args.show_tags,
                    show_id=args.show_id,
                    show_custom=args.show_custom,
                    plugin_data=args.plugin_data,
                    author_details=args.show_author_details,
                    quiet=args.quiet,
                    fmt=args.format,
                )

            if args.all_saved_searches:
                outdir = args.outdir or "saved_search_catalogs"
                return run_all_saved_searches(
                    db,
                    outdir,
                    primary_only=args.primary_only,
                    show_tags=args.show_tags,
                    show_id=args.show_id,
                    show_custom=args.show_custom,
                    plugin_data=args.plugin_data,
                    author_details=args.show_author_details,
                    quiet=args.quiet,
                    fmt=args.format,
                )

            if args.stats:
                show_stats(db, quiet=args.quiet, fmt=args.format, output=args.output)
                return 0

            if args.analytics == "author":
                show_author_stats(
                    db, quiet=args.quiet, fmt=args.format, output=args.output
                )
                return 0
            elif args.analytics == "pace":
                show_pace_stats(
                    db,
                    quiet=args.quiet,
                    granularity=args.pace_granularity,
                    fmt=args.format,
                    output=args.output,
                )
                return 0
            elif args.analytics == "tags":
                show_tag_tree(db, quiet=args.quiet, fmt=args.format, output=args.output)
                return 0
            elif args.analytics == "genres":
                if args.genre_depth < 1:
                    print("--genre-depth must be at least 1", file=sys.stderr)
                    return 2
                show_genre_breakdown(
                    db,
                    depth=args.genre_depth,
                    quiet=args.quiet,
                    fmt=args.format,
                    output=args.output,
                )
                return 0
            elif args.analytics == "overlap":
                show_wing_overlap(
                    db, quiet=args.quiet, fmt=args.format, output=args.output
                )
                return 0
            elif args.analytics == "reading":
                show_reading_stats(
                    db, quiet=args.quiet, fmt=args.format, output=args.output
                )
                return 0

            if args.health:
                return show_health(
                    db,
                    quiet=args.quiet,
                    fmt=args.format,
                    fail_on_findings=args.fail_on_findings,
                    output=args.output,
                    suggest=args.suggest,
                    ignore_names=args.ignore_names or (),
                )

            if args.audit:
                output = args.output or "audit.csv"
                run_audit(
                    db, output, quiet=args.quiet, duplicate_keys=args.duplicate_key
                )
                return 0

            if args.recent is not None:
                if args.recent <= 0:
                    print(
                        f"ERROR: --recent needs a positive count, got {args.recent}.",
                        file=sys.stderr,
                    )
                    return 2
                show_recent(
                    db,
                    args.recent,
                    quiet=args.quiet,
                    fmt=args.format,
                    output=args.output,
                    show_id=args.show_id,
                )
                return 0

            if args.series:
                show_series(db, quiet=args.quiet, fmt=args.format, output=args.output)
                return 0

            if args.export:
                fmt = args.format or "json"
                output = args.output or f"library.{fmt}"
                return run_export(
                    db,
                    output,
                    fmt,
                    show_custom=args.show_custom,
                    author_details=args.show_author_details,
                    quiet=args.quiet,
                )

            if args.search is not None:
                # No --output: stream to stdout. --format selects a structured
                # form (json/csv/ai); otherwise a plain-text listing. A
                # parse failure exits 1, matching --exportlt --search.
                return run_search_export(
                    db,
                    args.search,
                    args.output,
                    fmt=args.format,
                    show_custom=args.show_custom,
                    plugin_data=args.plugin_data,
                    author_details=args.show_author_details,
                    sort_by=args.sort_by,
                    desc=args.desc,
                    limit=args.limit,
                    offset=args.offset,
                    fields=args.fields,
                    count_only=args.count_only,
                    ids_only=args.ids_only,
                    quiet=args.quiet,
                )

            if args.facets is not None:
                locations = (
                    [f.strip() for f in args.facet_fields.split(",") if f.strip()]
                    if args.facet_fields is not None
                    else None
                )
                if locations == []:
                    print(
                        "ERROR: --facet-fields needs at least one field.",
                        file=sys.stderr,
                    )
                    return 2
                return show_facets(
                    db,
                    args.facets,
                    locations=locations,
                    fmt=args.format,
                    output=args.output,
                    quiet=args.quiet,
                )

            if args.categories:
                return show_categories(
                    db,
                    sort=args.category_sort,
                    fmt=args.format,
                    output=args.output,
                    quiet=args.quiet,
                )

            if args.fts is not None:
                return run_fts_search(
                    db,
                    args.fts,
                    args.output,
                    fmt=args.format,
                    fts_fmt=args.fts_fmt,
                    snippets=args.snippets,
                    quiet=args.quiet,
                )

            if args.fts_status:
                run_fts_status(
                    db, quiet=args.quiet, fmt=args.format, output=args.output
                )
                return 0

            if getattr(args, "identifierless", False):
                show_identifierless(
                    db, quiet=args.quiet, fmt=args.format, output=args.output
                )
                return 0

            if args.trash:
                show_trash(db, quiet=args.quiet, fmt=args.format, output=args.output)
                return 0

            if args.wings:
                show_wings(
                    db,
                    quiet=args.quiet,
                    fmt=args.format,
                    output=args.output,
                    counts=args.counts,
                )
                return 0

            if args.tags:
                show_tag_dump(db, quiet=args.quiet, fmt=args.format, output=args.output)
                return 0

            if args.untagged or args.book is not None:
                if args.untagged:
                    if args.book:
                        print(
                            "ERROR: --untagged selects the books itself; give "
                            "--book ids, or use `--book --untagged` with no ids.",
                            file=sys.stderr,
                        )
                        return 2
                    ids = find_untagged(db)
                    if not ids:
                        if args.format == "json":
                            emit_json([], args.output, db.db_path, quiet=args.quiet)
                        if not args.quiet:
                            print(
                                "No untagged books: the library is fully tagged.",
                                file=sys.stderr
                                if args.format == "json"
                                else sys.stdout,
                            )
                        return 0
                elif not args.book:
                    print(
                        "ERROR: --book needs at least one id, or --book --untagged.",
                        file=sys.stderr,
                    )
                    return 2
                else:
                    ids = args.book
                if args.as_opf:
                    if len(ids) != 1 or args.untagged:
                        print(
                            "ERROR: --as-opf requires one explicit --book ID.",
                            file=sys.stderr,
                        )
                        return 2
                    from cquarry_cli.modes.detail import show_book_opf

                    return show_book_opf(db, ids[0], args.output)
                if args.format == "json":
                    # Phase 17: machine-readable dossiers (phase 3's input).
                    ok = show_book_json(db, ids, quiet=args.quiet, output=args.output)
                    return 0 if ok else 1
                ok = True
                for i, book_id in enumerate(ids):
                    if i and not args.quiet:
                        print()
                    ok = show_book(db, book_id, quiet=args.quiet) and ok
                return 0 if ok else 1

            if args.entities:
                show_entities(
                    db,
                    args.entities,
                    quiet=args.quiet,
                    fmt=args.format,
                    output=args.output,
                )
                return 0

            if args.reading_progress:
                show_reading_progress(
                    db, quiet=args.quiet, fmt=args.format, output=args.output
                )
                return 0

            if args.columns:
                show_columns(db, quiet=args.quiet, fmt=args.format, output=args.output)
                return 0

            if args.info:
                show_info(db, quiet=args.quiet, fmt=args.format, output=args.output)
                return 0

            # If --wing was given without a mode, default to catalog
            if args.wing is not None:
                output = args.output or (
                    "catalog.md" if args.format == "md" else "catalog.txt"
                )
                return write_catalog(
                    db,
                    output,
                    wing=args.wing,
                    primary_only=args.primary_only,
                    show_tags=args.show_tags,
                    show_id=args.show_id,
                    show_custom=args.show_custom,
                    plugin_data=args.plugin_data,
                    author_details=args.show_author_details,
                    quiet=args.quiet,
                    fmt=args.format,
                )

            print(paint(overview(parser)))
            return 2

    except OutputRefusedError as e:
        # The read surface's output guard: a report aimed at the database
        # (or its sidecars, or, for directory exporters, the library root)
        # is an argument-level refusal, exit 2, before anything is written.
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    except (FileNotFoundError, PermissionError, sqlite3.Error) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted by user.")
        return 130
