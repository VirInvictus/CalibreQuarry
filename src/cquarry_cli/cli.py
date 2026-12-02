"""The CLI entry: argument parsing, mode dispatch, exit-code mapping.

The frontend contract lives in this file's shape: cquarry derives every
predicate and stat, the read modes render, the write verbs funnel
through writeops, and the output guard (``open_output``) refuses any
report aimed at the database or the library root. Argument problems
exit 2; lock/write and validation errors exit 1; read-surface parse
failures exit 1."""

import argparse
import sys

from cquarry.db import CalibreDB
from cquarry.helpers import find_db
from cquarry.integrity import find_untagged
from vir_tui import available_themes, configure_theme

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
from cquarry_cli.output import OutputRefusedError
from cquarry_cli.restrict import RestrictedView, restrict_refusal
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
from cquarry_cli.modes.display import (
    show_entities,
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
from cquarry_cli.modes.fts import run_fts_search, run_fts_status
from cquarry_cli.modes.info import show_columns, show_info
from cquarry_cli.modes.librarything import run_librarything_export
from cquarry_cli.modes.stats import show_stats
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
        " | cquarry run VERB [verb flags]",
        epilog=(
            "two-level help:\n"
            "  cquarry --help read|write|set|run|plugin|examples|all|json\n"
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
        "library). Supports custom grouped-search terms (GroupName:query) "
        "and annotations: full-text over e-reader highlights",
    )
    group.add_argument(
        "--fts",
        default=None,
        metavar="QUERY",
        help="Full-text content search over Calibre's full-text-search.db "
        "sidecar (what the books' text actually says, not metadata). "
        "Case- and accent-folded; composes with --restrict. Prints an "
        "index-staleness summary after the matches unless --quiet",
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
        help="Dump e-reader highlights/bookmarks/notes as JSON "
        "(optionally scoped with --id)",
    )

    mods.add_argument(
        "--id",
        dest="book_id",
        type=int,
        default=None,
        metavar="BOOK_ID",
        help="Scope --export-annotations to a single Calibre book id",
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
        "--wing", default=None, help="Filter to a specific virtual library wing"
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
        choices=["json", "csv", "ai", "md"],
        default=None,
        help="Output format. --export defaults to json; --search defaults to a "
        "plain-text listing unless a format is given here; --catalog and "
        "the catalog sweeps accept md",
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
        help="Prefix each book with its Calibre ID for scripting",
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
        default=None,
        metavar="COL_NAME",
        help="Load and display a specific custom column",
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
        nargs=2,
        metavar=("LABEL", "VALUE"),
        default=None,
        help="Write a custom-column value on every targeted book "
        "(#reading_status/#status/#date_read are refused)",
    )
    s.add_argument(
        "--batch-clear-column",
        dest="batch_clear_column",
        metavar="LABEL",
        default=None,
        help="Clear a custom-column value on every targeted book",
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
        nargs=2,
        metavar=("TYPE", "VALUE"),
        default=None,
        help="Set an identifier (isbn, goodreads, ...) on every targeted book",
    )
    s.add_argument(
        "--batch-clear-identifier",
        dest="batch_clear_identifier",
        metavar="TYPE",
        default=None,
        help="Clear an identifier type on every targeted book",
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

    # --- The acquisition run verbs (Phase 17) ---
    sub = p.add_subparsers(dest="subcommand")
    run_p = sub.add_parser(
        "run",
        help="The acquisition pathway: vet (phase1), import (phase2), curate (phase3)",
    )
    run_p.add_argument(
        "phase",
        choices=(
            "phase1",
            "sign",
            "approve",
            "phase2",
            "phase3",
            "convert",
            "polish",
            "cover",
            "cover-source",
            "export",
            "merge",
            "flush",
            "backfill",
            "trash",
            "backup-metadata",
            "restore-database",
            "clone",
            "fts-index",
            "catalog-epub",
            "catalog-bibtex",
            "customize",
            "debug-tools",
            "device",
            "news",
        ),
        help="phase1: vet a downloads dir into a manifest; sign: seal the "
        "reviewed manifest for phase 2; approve: re-derive the approved set "
        "from the per-file verdicts (the sanctioned verdict-flip "
        "propagation); phase2: import the signed manifest; phase3: curate + "
        "mechanical pass; the Phase 19 C verbs (dry-run by default, --apply "
        "executes): convert (ebook-convert), polish (ebook-polish), cover "
        "(set/remove cover), cover-source (the cover ladder for coverless "
        "books: declared EPUB cover, gated PDF page-1 render, unique "
        "covered sibling, --url fetch), export (calibredb), merge (duplicate into "
        "keeper), flush (embed the OPF queue), backfill (metadata source), "
        "trash (list/empty/expire .caltrash), backup-metadata (regenerate "
        "sidecar OPFs over the dirtied queue), restore-database (rebuild a "
        "metadata.db from stored OPFs under --target), clone (a fresh-schema "
        "empty copy under --target), fts-index (Calibre's extractor over "
        "the dirtied queue; --fts-status, --enable), catalog-epub / "
        "catalog-bibtex (calibredb's catalog plugins over --dest), "
        "customize (calibre-customize: headless plugin install/enable/"
        "disable/list), debug-tools (the curated calibre-debug subset: "
        "explode/implode/diff/kepubify/un-kepubify/inspect-mobi; never "
        "-e/--exec-file), device (the ebook-device USBMS subset: ls/df/"
        "books/cat/mkdir/cp/rm/touch; MTP and wireless stay excluded), "
        "news (fetch news editions through Calibre's builtin recipes; "
        "curated free defaults, --recipe overrides, network at --apply)",
    )
    # --- The plugin system (Phase 21): git-sourced plugins over a registry ---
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
        help="invoke a registered plugin verb (dry-run default; --apply executes)",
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
        # SUPPRESS, the --db/--backup-dir precedent: a subparser default
        # would clobber the top-level set-mode --apply on the shared
        # namespace (#109); the verb reads getattr(args, "apply", False).
        default=argparse.SUPPRESS,
        help="allow writes (the recorded approval must match the live payload)",
    )
    prun_p.add_argument(
        "--backup-dir",
        # SUPPRESS, the --db precedent: a subparser default would clobber
        # the top-level set-mode --backup-dir on the shared namespace.
        default=argparse.SUPPRESS,
        help="required with --apply on a write-capable plugin: the "
        "mandatory out-of-tree metadata.db backup lands here (outside "
        "the library directory)",
    )
    for flag, help_text in (
        ("--search", "target set: books matching a search expression"),
        ("--ids", "target set: explicit book ids (ID[,ID...])"),
    ):
        run_p.add_argument(flag, default=None, help=help_text)
    run_p.add_argument(
        "--all",
        dest="all",
        action="store_true",
        help="backup-metadata: regenerate sidecar OPFs for EVERY book "
        "(the default is the dirtied queue only); news: fetch EVERY "
        "builtin recipe (hours of sequential fetches and many sites "
        "will refuse; the curated free defaults need no flag)",
    )
    run_p.add_argument(
        "--recipe",
        dest="recipe",
        action="append",
        default=None,
        metavar="TITLE",
        help="news: fetch this recipe (exact title from `run news "
        "--list`); repeatable, overrides the curated defaults",
    )
    run_p.add_argument(
        "--list",
        dest="list",
        action="store_true",
        help="news: print every builtin recipe title (one per line) and "
        "exit; --format json wraps them",
    )
    run_p.add_argument(
        "--timeout",
        dest="timeout",
        type=int,
        default=None,
        metavar="SECONDS",
        help="news: per-recipe fetch ceiling (default 1200; image-heavy "
        "editions are the norm); cover-source: per-URL fetch ceiling "
        "(default 60)",
    )
    run_p.add_argument(
        "--url",
        dest="url",
        action="append",
        default=None,
        metavar="ID=URL",
        help="cover-source: fetch book ID's cover from URL (repeatable; "
        "overrides the ladder for that book; an image URL is used "
        "directly, an HTML page's og:image is extracted; network at "
        "--apply only)",
    )
    run_p.add_argument(
        "--spread-crop",
        dest="spread_crop",
        action="store_true",
        help="cover-source: take the RIGHT HALF of a landscape render "
        "(page 1 or the page-2 fallback; a front/back cover spread) "
        "instead of declining it; the crop is measured from the render's "
        "own pixels",
    )
    run_p.add_argument(
        "--list-plugins",
        dest="list_plugins",
        action="store_true",
        help="customize: list the installed plugins (read-only)",
    )
    run_p.add_argument(
        "--add-plugin",
        dest="add_plugin",
        default=None,
        metavar="ZIP",
        help="customize: install a plugin zip (dry run by default; --apply "
        "with Calibre closed)",
    )
    run_p.add_argument(
        "--remove-plugin",
        dest="remove_plugin",
        default=None,
        metavar="NAME",
        help="customize: remove a custom plugin by name (builtins are unaffected)",
    )
    run_p.add_argument(
        "--enable-plugin",
        dest="enable_plugin",
        default=None,
        metavar="NAME",
        help="customize: enable the named plugin",
    )
    run_p.add_argument(
        "--disable-plugin",
        dest="disable_plugin",
        default=None,
        metavar="NAME",
        help="customize: disable the named plugin",
    )
    run_p.add_argument(
        "--explode",
        dest="explode",
        nargs=2,
        metavar=("FILE", "DIR"),
        default=None,
        help="debug-tools: explode a book into editable parts (creates DIR; "
        "the file is untouched)",
    )
    run_p.add_argument(
        "--implode",
        dest="implode",
        nargs=2,
        metavar=("DIR", "FILE"),
        default=None,
        help="debug-tools: rebuild FILE from a previous explode's DIR",
    )
    run_p.add_argument(
        "--diff",
        dest="diff",
        nargs=2,
        metavar=("OLD", "NEW"),
        default=None,
        help="debug-tools: calibre's diff tool over two files",
    )
    run_p.add_argument(
        "--kepubify",
        dest="kepubify",
        nargs="+",
        metavar="FILE",
        default=None,
        help="debug-tools: KEPUB conversion without a full conversion "
        "(writes FILE.kepub.epub beside it)",
    )
    run_p.add_argument(
        "--un-kepubify",
        dest="un_kepubify",
        nargs="+",
        metavar="FILE",
        default=None,
        help="debug-tools: the reverse KEPUB conversion",
    )
    run_p.add_argument(
        "--inspect-mobi",
        dest="inspect_mobi",
        nargs="+",
        metavar="FILE",
        default=None,
        help="debug-tools: MOBI structure dump",
    )
    for _dflag, _dhelp in (
        ("--device-ls", "list PATH on the connected device"),
        ("--device-cat", "print PATH from the device"),
    ):
        run_p.add_argument(
            _dflag,
            dest=_dflag[2:].replace("-", "_"),
            nargs=1,
            metavar="PATH",
            default=None,
            help="device: " + _dhelp,
        )
    for _dflag, _dhelp in (
        ("--device-df", "show the device's filesystem usage"),
        ("--device-books", "list the books on the device"),
    ):
        run_p.add_argument(
            _dflag,
            dest=_dflag[2:].replace("-", "_"),
            action="store_true",
            help="device: " + _dhelp,
        )
    for _dflag, _dhelp in (
        ("--device-mkdir", "create a folder on the device"),
        ("--device-rm", "DELETE a file or empty folder from the device"),
        ("--device-touch", "create an empty file on the device"),
    ):
        run_p.add_argument(
            _dflag,
            dest=_dflag[2:].replace("-", "_"),
            nargs=1,
            metavar="PATH",
            default=None,
            help="device: " + _dhelp + " (dry run by default; --apply executes)",
        )
    run_p.add_argument(
        "--device-cp",
        dest="device_cp",
        nargs=2,
        metavar=("SRC", "DST"),
        default=None,
        help="device: copy to/from the device (one side is a device path; dry run by default; --apply executes)",
    )
    run_p.add_argument(
        "--enable",
        dest="enable",
        action="store_true",
        help="fts-index: turn FTS indexing on for this library (the "
        "default action reindexes the dirtied queue)",
    )
    run_p.add_argument(
        "--fts-status",
        dest="fts_status",
        action="store_true",
        help="fts-index: report Calibre's own indexing status",
    )
    run_p.add_argument(
        "--target",
        dest="target",
        default=None,
        metavar="DIR",
        help="restore-database: the library directory to (re)build the "
        "database in (an existing metadata.db there demands --force); "
        "clone: the empty folder receiving the fresh schema",
    )
    run_p.add_argument(
        "--force",
        dest="force",
        action="store_true",
        help="restore-database: replace an existing --target/metadata.db "
        "(upstream keeps the old one as metadata_pre_restore.db); news: "
        "re-fetch editions whose output file already exists",
    )
    run_p.add_argument(
        "--empty",
        dest="empty",
        action="store_true",
        help="trash: with --apply, permanently delete EVERYTHING in "
        ".caltrash (the dry run only lists what is there)",
    )
    run_p.add_argument(
        "--expire",
        dest="expire",
        default=None,
        metavar="DAYS",
        help="trash: with --apply, delete entries older than DAYS "
        "(without the flag: upstream's 14-day rule)",
    )
    run_p.add_argument(
        "--apply",
        dest="apply",
        action="store_true",
        help="execute the plan (default is a dry run)",
    )
    run_p.add_argument(
        "--to",
        dest="to",
        default=None,
        metavar="FORMAT",
        help="convert: the output format",
    )
    run_p.add_argument(
        "--from-format",
        dest="from_format",
        default=None,
        metavar="FORMAT",
        help="convert: the source format (default: the largest other format)",
    )
    run_p.add_argument(
        "--polish-ops",
        dest="polish_ops",
        default=None,
        metavar="OP[,OP...]",
        help="polish: comma list of smarten,unused-css,compress-images,"
        "subset-fonts,jacket,kepubify",
    )
    run_p.add_argument(
        "--cover",
        dest="cover",
        default=None,
        metavar="FILE",
        help="cover: image file to place on every targeted book",
    )
    run_p.add_argument(
        "--remove-cover",
        dest="remove_cover",
        action="store_true",
        help="cover: remove the cover instead of setting one",
    )
    run_p.add_argument(
        "--dest",
        dest="dest",
        default=None,
        metavar="DIR",
        help="export: destination directory; catalog-epub/catalog-bibtex: "
        "the destination FILE (extension enforced: .epub / .bib) and "
        "export: the directory, both required; news: the edition "
        "directory (default ./news/<date>)",
    )
    run_p.add_argument(
        "--template",
        dest="template",
        default=None,
        metavar="TPL",
        help="export: calibredb save template (default '{author_sort}/{title} {id}')",
    )
    run_p.add_argument(
        "--keeper",
        dest="keeper",
        default=None,
        metavar="ID",
        help="merge: the book that survives",
    )
    run_p.add_argument(
        "--duplicate",
        dest="duplicate",
        default=None,
        metavar="ID",
        help="merge: the book folded into the keeper (lands in the trash)",
    )
    run_p.add_argument(
        "--chunk",
        dest="chunk",
        type=int,
        default=None,
        metavar="N",
        help="flush: embed_metadata chunk size (default 50)",
    )
    run_p.add_argument(
        "--fields",
        dest="fields",
        default=None,
        metavar="F[,F...]",
        help="backfill: comma list of title,authors,publisher,isbn",
    )
    # --db in subparser position too (SUPPRESS keeps the main parser's
    # value when the flag is only given before `run`).
    run_p.add_argument(
        "--db",
        default=argparse.SUPPRESS,
        help="Path to Calibre metadata.db (before or after `run`)",
    )
    # Same dual-position treatment for the report-shape and quiet flags.
    run_p.add_argument(
        "--format",
        choices=["json"],
        default=argparse.SUPPRESS,
        help="emit the plan/report as JSON (before or after `run`)",
    )
    run_p.add_argument(
        "--quiet",
        action="store_true",
        default=argparse.SUPPRESS,
        help="suppress decorative output (before or after `run`)",
    )
    run_p.add_argument(
        "dir",
        nargs="?",
        default=None,
        help="phase1 (required there): the downloads directory to vet",
    )
    run_p.add_argument(
        "--manifest",
        metavar="FILE",
        help="sign/approve/phase2/phase3: the batch manifest",
    )
    run_p.add_argument(
        "--backup-dir",
        dest="backup_dir",
        metavar="DIR",
        default=None,
        help="required at --apply (phase2 and every write verb): metadata.db copied here first; outside the library",
    )
    run_p.add_argument(
        "--audience",
        default=None,
        help=f"phase2: the cc9 #audience value (default: {DEFAULT_AUDIENCE})",
    )
    run_p.add_argument(
        "--answer-file",
        dest="answer_file",
        metavar="FILE",
        help="phase3: JSON answers {book_id: {tags, comments_html, fixes}} "
        "instead of TTY prompts",
    )
    run_p.add_argument(
        "--bindery-report",
        dest="bindery_report",
        metavar="FILE",
        help="phase1: also write bindery's raw phase-1 JSON here",
    )
    run_p.add_argument(
        "--stamp",
        action="store_true",
        help="phase1: drive stamp_pdf on PDFs whose filename parses "
        "(file-side write; originals backed up)",
    )
    run_p.add_argument(
        "--apply-lossy",
        dest="apply_lossy",
        action="store_true",
        help="phase1: apply bindery's gated lossy repairs (file-side write)",
    )
    run_p.add_argument(
        "--quarantine",
        action="store_true",
        help="phase1: MOVE true DRM hits into _quarantine/ (file-side "
        "write). Without it the verdict and decision are recorded and "
        "the file stays where it is",
    )

    return p


def _preapply_theme(argv: list[str]) -> None:
    """Apply a valid ``--theme`` preset ahead of the pre-parse help
    intercept so ``cquarry --theme hacker --help read`` paints in that
    preset. Invalid theme names are left alone for argparse to refuse."""
    valid = set(available_themes())
    for i, tok in enumerate(argv):
        if tok == "--theme" and i + 1 < len(argv) and argv[i + 1] in valid:
            configure_theme(preset=argv[i + 1])
            return
        if tok.startswith("--theme="):
            val = tok.partition("=")[2]
            if val in valid:
                configure_theme(preset=val)
                return


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    argv = list(argv)
    _preapply_theme(argv)
    from cquarry_cli.helpcli import handle_help

    helped = handle_help(argv)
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
        return interactive_menu()

    try:
        parser = build_parser()
        args = parser.parse_args(argv)
        if args.theme is not None:
            configure_theme(preset=args.theme)
        modes_group = next(g for g in parser._action_groups if g.title == MODES_TITLE)
        picked = [
            a
            for a in modes_group._group_actions
            if getattr(args, a.dest, None) not in (None, False, [], ())
        ]
        if len(picked) > 1:
            print(
                "ERROR: modes are mutually exclusive; pick one of: "
                + ", ".join("/".join(a.option_strings) for a in picked),
                file=sys.stderr,
            )
            return 2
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
        db_path = find_db(args.db)

        # --restrict is a read-surface modifier (Phase 19 A.2). It composes
        # with every read mode through the RestrictedView; the combinations
        # where scoping is meaningless or dangerous are refused here,
        # before anything opens.
        if args.restrict:
            refusal = restrict_refusal(args)
            if refusal:
                print(f"ERROR: --restrict {refusal}.", file=sys.stderr)
                return 2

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

        with CalibreDB(db_path) as db:
            if args.restrict:
                # One resolve point for the whole read surface: the view
                # below scopes every mode's universe to these ids. A
                # parse failure exits 1, matching --search's.
                from cquarry.search import ParseException

                try:
                    restrict_ids = set(db.search(args.restrict))
                except (ParseException, ValueError) as e:
                    print(
                        f"ERROR: could not parse the --restrict expression: {e}",
                        file=sys.stderr,
                    )
                    return 1
                db = RestrictedView(db, restrict_ids)

            if args.format_stats:
                stats = db.get_format_stats()
                total = sum(s["bytes"] for s in stats.values())
                count_total = sum(s["count"] for s in stats.values())
                print(f"{'Format':<10}{'Books':>8}{'Bytes':>16}")
                for fmt, s in sorted(stats.items()):
                    print(f"{fmt:<10}{s['count']:>8}{s['bytes']:>16,}")
                print("-" * 34)
                print(f"{'TOTAL':<10}{count_total:>8}{total:>16,}")
                return 0

            if args.export_annotations:
                return run_annotations_export(
                    db, args.book_id, args.output, quiet=args.quiet
                )

            if args.exportlt:
                outdir = args.outdir or args.output or "librarything_export"
                matching_ids = None
                if args.search is not None:
                    try:
                        matching_ids = set(db.search(args.search))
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
                output = args.output or "catalog.txt"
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
                show_stats(db, quiet=args.quiet)
                return 0

            if args.analytics == "author":
                show_author_stats(db, quiet=args.quiet)
                return 0
            elif args.analytics == "pace":
                show_pace_stats(db, quiet=args.quiet)
                return 0
            elif args.analytics == "tags":
                show_tag_tree(db, quiet=args.quiet)
                return 0
            elif args.analytics == "genres":
                if args.genre_depth < 1:
                    print("--genre-depth must be at least 1", file=sys.stderr)
                    return 2
                show_genre_breakdown(db, depth=args.genre_depth, quiet=args.quiet)
                return 0
            elif args.analytics == "overlap":
                show_wing_overlap(db, quiet=args.quiet)
                return 0
            elif args.analytics == "reading":
                show_reading_stats(db, quiet=args.quiet)
                return 0

            if args.health:
                if args.format is not None and args.format != "json":
                    print(
                        "ERROR: --health supports --format json only.",
                        file=sys.stderr,
                    )
                    return 2
                return show_health(
                    db,
                    quiet=args.quiet,
                    fmt=args.format,
                    fail_on_findings=args.fail_on_findings,
                    output=args.output,
                )

            if args.audit:
                output = args.output or "audit.csv"
                run_audit(db, output, quiet=args.quiet)
                return 0

            if args.recent is not None:
                if args.recent <= 0:
                    print(
                        f"ERROR: --recent needs a positive count, got {args.recent}.",
                        file=sys.stderr,
                    )
                    return 2
                if args.format is not None and args.format != "json":
                    # The --health guard's shape (issue #59): a flag that
                    # silently does nothing is worse than a refused flag.
                    print(
                        "ERROR: --recent supports --format json only.",
                        file=sys.stderr,
                    )
                    return 2
                show_recent(
                    db,
                    args.recent,
                    quiet=args.quiet,
                    fmt=args.format,
                    output=args.output,
                )
                return 0

            if args.series:
                show_series(db, quiet=args.quiet)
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
                    quiet=args.quiet,
                )

            if args.fts:
                return run_fts_search(
                    db, args.fts, args.output, fmt=args.format, quiet=args.quiet
                )

            if args.fts_status:
                run_fts_status(db, quiet=args.quiet)
                return 0

            if getattr(args, "identifierless", False):
                from cquarry.integrity import find_identifierless

                rows = find_identifierless(db)
                if not rows:
                    print("Every catalogued book carries at least one identifier.")
                    return 0
                books = {b["id"]: b for b in db.get_all_books()}
                for book_id in rows:
                    b = books.get(book_id)
                    if b:
                        print(f"[{b['id']}] {b['title']}")
                print(f"{len(rows)} book(s) without identifiers.")
                return 0

            if args.trash:
                show_trash(db, quiet=args.quiet)
                return 0

            if args.wings:
                show_wings(db)
                return 0

            if args.tags:
                show_tag_dump(db, quiet=args.quiet)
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
                        print("No untagged books: the library is fully tagged.")
                        return 0
                elif not args.book:
                    print(
                        "ERROR: --book needs at least one id, or --book --untagged.",
                        file=sys.stderr,
                    )
                    return 2
                else:
                    ids = args.book
                if args.format == "json":
                    # Phase 17: machine-readable dossiers (phase 3's input).
                    ok = show_book_json(db, ids, quiet=args.quiet, output=args.output)
                    return 0 if ok else 1
                if args.format in ("csv", "ai", "md"):
                    print(
                        "ERROR: --book supports --format json only.",
                        file=sys.stderr,
                    )
                    return 2
                ok = True
                for i, book_id in enumerate(ids):
                    if i and not args.quiet:
                        print()
                    ok = show_book(db, book_id, quiet=args.quiet) and ok
                return 0 if ok else 1

            if args.entities:
                show_entities(db, args.entities, quiet=args.quiet)
                return 0

            if args.reading_progress:
                show_reading_progress(db, quiet=args.quiet)
                return 0

            if args.columns:
                show_columns(db, quiet=args.quiet)
                return 0

            if args.info:
                show_info(db, quiet=args.quiet)
                return 0

            # If --wing was given without a mode, default to catalog
            if args.wing:
                output = args.output or "catalog.txt"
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

            parser.print_help()
            return 2

    except OutputRefusedError as e:
        # The read surface's output guard: a report aimed at the database
        # (or its sidecars, or, for directory exporters, the library root)
        # is an argument-level refusal, exit 2, before anything is written.
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    except (FileNotFoundError, PermissionError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted by user.")
        return 130
