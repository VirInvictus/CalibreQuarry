"""The CLI entry: mode dispatch and exit-code mapping.

Parser construction (``build_parser`` and the per-verb subparsers) lives
in :mod:`cquarry_cli.cli_parser`, re-exported here so every existing
import path keeps working. The read surface's shape is one declarative
registry: ``_READ_MODE_SPECS`` drives active-mode detection, the
``--format``/``--output`` validation, the modifier-owner checks, and the
dispatch loop, in place of the four parallel registries issue #153
replaced. The frontend contract lives in this file's shape: cquarry
derives every predicate and stat, the read modes render, the write verbs
funnel through writeops, and the output guard (``open_output``) refuses
any report aimed at the database or the library root. Argument problems
exit 2; lock/write and validation errors exit 1; read-surface parse
failures exit 1."""

import argparse
import json
import os
import shlex
import sqlite3
import sys
from collections.abc import Callable
from contextlib import suppress
from typing import Any, NamedTuple

from cquarry.db import CalibreDB
from cquarry.helpers import find_db
from cquarry.integrity import find_untagged
from vir_tui import available_themes, configure_theme

from cquarry_cli.cli_parser import build_parser
from cquarry_cli.dests import WRITE_FLAG_DESTS
from cquarry_cli.helpcli import MODES_TITLE, overview, paint
from cquarry_cli.modes.analytics import (
    show_author_stats,
    show_genre_breakdown,
    show_pace_stats,
    show_reading_stats,
    show_tag_tree,
    show_wing_overlap,
)
from cquarry_cli.modes.annotations import run_annotations_search
from cquarry_cli.modes.audit import run_audit, show_health
from cquarry_cli.modes.catalog import (
    run_all_saved_searches,
    write_all_wings,
    write_catalog,
)
from cquarry_cli.modes.common import emit_json
from cquarry_cli.modes.detail import show_book, show_book_json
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
from cquarry_cli.modes.notes import run_notes_list, run_notes_search, run_notes_show
from cquarry_cli.modes.stats import show_format_stats, show_stats
from cquarry_cli.modes.tags import show_tag_dump
from cquarry_cli.modes.trash import show_trash
from cquarry_cli.output import OutputRefusedError
from cquarry_cli.restrict import RestrictedView, evaluate_search, restrict_refusal
from cquarry_cli.schemawrite import dispatch_schema_write
from cquarry_cli.setwrite import dispatch_set_write
from cquarry_cli.tui import interactive_menu
from cquarry_cli.writeops import dispatch_write


class _ReadModeSpec(NamedTuple):
    """One read mode's declarative registration (issue #153).

    Detection, the ``--format``/``--output`` contract (#103), and the
    dispatch handler all derive from this row; modifier ownership lives
    in ``_MODIFIER_RULES`` below, in the pre-#153 evaluation order.
    Order matters twice here: the table is both the detection precedence
    and the dispatch order, so rows must keep the sequence the pre-#153
    ``if args.<mode>:`` chain used. ``handler`` is ``None`` for
    ``pick``, which binds its own terminal and dispatches before
    ``find_db``.
    """

    key: str
    dest: str
    flag: str
    value_mode: bool  # True: active when the dest "is not None" (the #139
    # class: an empty string is still a selection); False: truthiness.
    formats: tuple[str, ...]
    output: bool | str  # True / False / "json" (only with --format json)
    predicate: Callable[[Any], bool] | None = None
    handler: Callable[[Any, Any], int] | None = None

    def matches(self, args) -> bool:
        if self.predicate is not None:
            return bool(self.predicate(args))
        if self.value_mode:
            return getattr(args, self.dest, None) is not None
        return bool(getattr(args, self.dest, False))


def _mode_format_stats(db, args) -> int:
    show_format_stats(db, quiet=args.quiet, fmt=args.format, output=args.output)
    return 0


def _resolve_annotation_args(db, args):
    """The one request resolution for both annotation read doors (#277):
    resolve the qualifier and book scope, print the zero-scope notice,
    and surface refusals with the door's own exit codes. Returns
    ``(resolved, exit_code)`` where resolved is
    ``(user_type, user_name, matching_ids)`` or None after printing a
    refusal."""
    from cquarry_cli.modes.annotations import (
        AnnotationRequestError,
        resolve_annotation_request,
    )

    try:
        user_type, user_name, matching_ids, notice = resolve_annotation_request(
            db,
            user=args.annot_user,
            user_type=args.annot_user_type,
            search=args.search,
        )
    except AnnotationRequestError as e:
        if e.exit_code == 2:
            print(f"ERROR: {e}", file=sys.stderr)
        else:
            print(e, file=sys.stderr)
        return None, e.exit_code
    if notice:
        print(notice, file=sys.stderr)
    return (user_type, user_name, matching_ids), 0


def _mode_export_annotations(db, args) -> int:
    resolved, rc = _resolve_annotation_args(db, args)
    if resolved is None:
        return rc
    user_type, user_name, matching_ids = resolved
    return run_annotations_export(
        db,
        args.book_id,
        args.output,
        user=user_name,
        kind=args.annot_kind,
        style=args.annot_style,
        sort_by_cfi=args.sort_by_cfi,
        user_type=user_type,
        matching_ids=matching_ids,
        collection=args.annot_collection,
        discovery=_annotations_discovery(args),
        fmt=args.format,
        quiet=args.quiet,
    )


def _annotations_discovery(args) -> str | None:
    """Which --list-* discovery dump is active, if any (one per invocation;
    the mutual-exclusion check below treats them as modifiers, so more
    than one lands here only by direct construction)."""
    if args.annot_list_users:
        return "users"
    if args.annot_list_types:
        return "types"
    if args.annot_list_styles:
        return "styles"
    return None


def _mode_search_annotations(db, args) -> int:
    resolved, rc = _resolve_annotation_args(db, args)
    if resolved is None:
        return rc
    user_type, user_name, matching_ids = resolved
    return run_annotations_search(
        db,
        args.search_annotations,
        args.output,
        fmt=args.format,
        book_id=args.book_id,
        user_type=user_type,
        user=user_name,
        annotation_type=args.annot_kind,
        stemmed=not args.no_stemming,
        snippets=args.snippets,
        matching_ids=matching_ids,
        quiet=args.quiet,
    )


def _mode_notes(db, args) -> int:
    return run_notes_list(
        db, args.notes or None, args.output, fmt=args.format, quiet=args.quiet
    )


def _mode_notes_show(db, args) -> int:
    field, item = args.notes_show
    try:
        item_id = int(item)
    except ValueError:
        print(
            f"ERROR: --notes-show ITEM_ID must be an integer, got {item!r}.",
            file=sys.stderr,
        )
        return 2
    return run_notes_show(
        db,
        field,
        item_id,
        args.output,
        as_html=args.as_html,
        fmt=args.format,
        quiet=args.quiet,
    )


def _mode_notes_search(db, args) -> int:
    return run_notes_search(
        db,
        args.notes_search,
        args.output,
        fmt=args.format,
        colname=args.notes_field,
        snippets=args.snippets,
        quiet=args.quiet,
    )


def _mode_exportlt(db, args) -> int:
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


def _mode_catalog(db, args) -> int:
    output = args.output or ("catalog.md" if args.format == "md" else "catalog.txt")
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


def _mode_all_wings(db, args) -> int:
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


def _mode_all_saved_searches(db, args) -> int:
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


def _mode_stats(db, args) -> int:
    show_stats(db, quiet=args.quiet, fmt=args.format, output=args.output)
    return 0


def _mode_analytics(db, args) -> int:
    if args.analytics == "author":
        show_author_stats(db, quiet=args.quiet, fmt=args.format, output=args.output)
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
        show_wing_overlap(db, quiet=args.quiet, fmt=args.format, output=args.output)
        return 0
    elif args.analytics == "reading":
        show_reading_stats(db, quiet=args.quiet, fmt=args.format, output=args.output)
        return 0
    return 0


def _mode_health(db, args) -> int:
    return show_health(
        db,
        quiet=args.quiet,
        fmt=args.format,
        fail_on_findings=args.fail_on_findings,
        output=args.output,
        suggest=args.suggest,
        ignore_names=args.ignore_names or (),
    )


def _mode_audit(db, args) -> int:
    output = args.output or "audit.csv"
    run_audit(db, output, quiet=args.quiet, duplicate_keys=args.duplicate_key)
    return 0


def _mode_recent(db, args) -> int:
    if args.recent <= 0:
        print(
            f"ERROR: --recent needs a positive count, got {args.recent}.",
            file=sys.stderr,
        )
        return 2
    return show_recent(
        db,
        args.recent,
        quiet=args.quiet,
        fmt=args.format,
        output=args.output,
        show_id=args.show_id,
        show_tags=args.show_tags,
        show_custom=args.show_custom,
    )


def _mode_series(db, args) -> int:
    show_series(db, quiet=args.quiet, fmt=args.format, output=args.output)
    return 0


def _mode_export(db, args) -> int:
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


def _mode_search(db, args) -> int:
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
        show_id=args.show_id,
    )


def _mode_facets(db, args) -> int:
    locations = (
        [f.strip() for f in args.facet_fields.split(",") if f.strip()]
        if args.facet_fields is not None
        else None
    )
    if locations == []:
        print("ERROR: --facet-fields needs at least one field.", file=sys.stderr)
        return 2
    return show_facets(
        db,
        args.facets,
        locations=locations,
        fmt=args.format,
        output=args.output,
        quiet=args.quiet,
    )


def _mode_categories(db, args) -> int:
    return show_categories(
        db,
        sort=args.category_sort,
        fmt=args.format,
        output=args.output,
        quiet=args.quiet,
    )


def _mode_fts(db, args) -> int:
    return run_fts_search(
        db,
        args.fts,
        args.output,
        fmt=args.format,
        fts_fmt=args.fts_fmt,
        snippets=args.snippets,
        quiet=args.quiet,
    )


def _mode_fts_status(db, args) -> int:
    run_fts_status(db, quiet=args.quiet, fmt=args.format, output=args.output)
    return 0


def _mode_identifierless(db, args) -> int:
    show_identifierless(db, quiet=args.quiet, fmt=args.format, output=args.output)
    return 0


def _mode_trash(db, args) -> int:
    show_trash(db, quiet=args.quiet, fmt=args.format, output=args.output)
    return 0


def _mode_wings(db, args) -> int:
    show_wings(
        db,
        quiet=args.quiet,
        fmt=args.format,
        output=args.output,
        counts=args.counts,
    )
    return 0


def _mode_tags(db, args) -> int:
    show_tag_dump(db, quiet=args.quiet, fmt=args.format, output=args.output)
    return 0


def _mode_book(db, args) -> int:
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
                    file=sys.stderr if args.format == "json" else sys.stdout,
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


def _mode_entities(db, args) -> int:
    show_entities(
        db,
        args.entities,
        quiet=args.quiet,
        fmt=args.format,
        output=args.output,
    )
    return 0


def _mode_reading_progress(db, args) -> int:
    show_reading_progress(db, quiet=args.quiet, fmt=args.format, output=args.output)
    return 0


def _mode_columns(db, args) -> int:
    show_columns(db, quiet=args.quiet, fmt=args.format, output=args.output)
    return 0


def _mode_info(db, args) -> int:
    show_info(db, quiet=args.quiet, fmt=args.format, output=args.output)
    return 0


def _mode_wing(db, args) -> int:
    # If --wing was given without a mode, default to catalog
    output = args.output or ("catalog.md" if args.format == "md" else "catalog.txt")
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


#: The single read-mode registry (issue #153): one row per mode, in the
#: detection and dispatch order the pre-#153 ``if args.<mode>:`` chain
#: used. ``value_mode=True`` marks the value-carrying flags whose
#: presence test is ``is not None``; ``predicate`` overrides for the
#: composite cases. Replaces the four parallel registries the issue
#: named (the parser group, ``_READ_MODE_IO``, ``_active_read_mode``'s
#: ladder, and the dispatch chain).
_READ_MODE_SPECS: tuple[_ReadModeSpec, ...] = (
    _ReadModeSpec(
        key="format_stats",
        dest="format_stats",
        flag="--format-stats",
        value_mode=False,
        formats=("json",),
        output="json",
        handler=_mode_format_stats,
    ),
    _ReadModeSpec(
        key="export_annotations",
        dest="export_annotations",
        flag="--export-annotations",
        value_mode=False,
        formats=("json", "md", "text"),
        output=True,
        handler=_mode_export_annotations,
    ),
    _ReadModeSpec(
        key="search_annotations",
        dest="search_annotations",
        flag="--search-annotations",
        value_mode=True,
        formats=("json",),
        output=True,
        handler=_mode_search_annotations,
    ),
    _ReadModeSpec(
        key="exportlt",
        dest="exportlt",
        flag="--exportlt",
        value_mode=False,
        formats=(),
        output=True,
        handler=_mode_exportlt,
    ),
    _ReadModeSpec(
        key="catalog",
        dest="catalog",
        flag="--catalog",
        value_mode=False,
        formats=("md",),
        output=True,
        handler=_mode_catalog,
    ),
    _ReadModeSpec(
        key="all_wings",
        dest="all_wings",
        flag="--all-wings",
        value_mode=False,
        formats=("md",),
        output=False,
        handler=_mode_all_wings,
    ),
    _ReadModeSpec(
        key="all_saved_searches",
        dest="all_saved_searches",
        flag="--all-saved-searches",
        value_mode=False,
        formats=("md",),
        output=False,
        handler=_mode_all_saved_searches,
    ),
    _ReadModeSpec(
        key="stats",
        dest="stats",
        flag="--stats",
        value_mode=False,
        formats=("json",),
        output="json",
        handler=_mode_stats,
    ),
    _ReadModeSpec(
        key="analytics",
        dest="analytics",
        flag="--analytics",
        value_mode=True,
        formats=("json",),
        output="json",
        handler=_mode_analytics,
    ),
    _ReadModeSpec(
        key="health",
        dest="health",
        flag="--health",
        value_mode=False,
        formats=("json",),
        output="json",
        handler=_mode_health,
    ),
    _ReadModeSpec(
        key="pick",
        dest="pick",
        flag="--pick",
        value_mode=False,
        formats=(),
        output=False,
        handler=None,  # dispatches before find_db; it binds its own terminal
    ),
    _ReadModeSpec(
        key="audit",
        dest="audit",
        flag="--audit",
        value_mode=False,
        formats=("csv",),
        output=True,
        handler=_mode_audit,
    ),
    _ReadModeSpec(
        key="recent",
        dest="recent",
        flag="--recent",
        value_mode=True,
        formats=("json",),
        output="json",
        handler=_mode_recent,
    ),
    _ReadModeSpec(
        key="series",
        dest="series",
        flag="--series",
        value_mode=False,
        formats=("json",),
        output="json",
        handler=_mode_series,
    ),
    _ReadModeSpec(
        key="export",
        dest="export",
        flag="--export",
        value_mode=False,
        formats=("json", "csv", "ai"),
        output=True,
        handler=_mode_export,
    ),
    _ReadModeSpec(
        key="search",
        dest="search",
        flag="--search",
        value_mode=True,
        formats=("json", "csv", "ai", "md"),
        output=True,
        handler=_mode_search,
    ),
    _ReadModeSpec(
        key="facets",
        dest="facets",
        flag="--facets",
        value_mode=True,
        formats=("json", "csv"),
        output=True,
        handler=_mode_facets,
    ),
    _ReadModeSpec(
        key="categories",
        dest="categories",
        flag="--categories",
        value_mode=False,
        formats=("json", "csv"),
        output=True,
        handler=_mode_categories,
    ),
    _ReadModeSpec(
        key="fts",
        dest="fts",
        flag="--fts",
        value_mode=True,
        formats=("json",),
        output=True,
        handler=_mode_fts,
    ),
    _ReadModeSpec(
        key="fts_status",
        dest="fts_status",
        flag="--fts-status",
        value_mode=False,
        formats=("json",),
        output="json",
        handler=_mode_fts_status,
    ),
    _ReadModeSpec(
        key="identifierless",
        dest="identifierless",
        flag="--identifierless",
        value_mode=False,
        formats=("json",),
        output="json",
        handler=_mode_identifierless,
    ),
    _ReadModeSpec(
        key="trash",
        dest="trash",
        flag="--trash",
        value_mode=False,
        formats=("json",),
        output="json",
        handler=_mode_trash,
    ),
    _ReadModeSpec(
        key="wings",
        dest="wings",
        flag="--wings",
        value_mode=False,
        formats=("json",),
        output="json",
        handler=_mode_wings,
    ),
    _ReadModeSpec(
        key="tags",
        dest="tags",
        flag="--tags",
        value_mode=False,
        formats=("json",),
        output="json",
        handler=_mode_tags,
    ),
    _ReadModeSpec(
        key="notes",
        dest="notes",
        flag="--notes",
        value_mode=True,
        formats=("json",),
        output="json",
        handler=_mode_notes,
    ),
    _ReadModeSpec(
        key="notes_show",
        dest="notes_show",
        flag="--notes-show",
        value_mode=True,
        formats=(),
        output=True,
        handler=_mode_notes_show,
    ),
    _ReadModeSpec(
        key="notes_search",
        dest="notes_search",
        flag="--notes-search",
        value_mode=True,
        formats=("json",),
        output=True,
        handler=_mode_notes_search,
    ),
    _ReadModeSpec(
        key="book",
        dest="book",
        flag="--book",
        value_mode=True,
        formats=("json",),
        output="json",
        predicate=lambda args: args.untagged or args.book is not None,
        handler=_mode_book,
    ),
    _ReadModeSpec(
        key="entities",
        dest="entities",
        flag="--entities",
        value_mode=True,
        formats=("json",),
        output="json",
        handler=_mode_entities,
    ),
    _ReadModeSpec(
        key="reading_progress",
        dest="reading_progress",
        flag="--reading-progress",
        value_mode=False,
        formats=("json",),
        output="json",
        handler=_mode_reading_progress,
    ),
    _ReadModeSpec(
        key="columns",
        dest="columns",
        flag="--columns",
        value_mode=False,
        formats=("json",),
        output="json",
        handler=_mode_columns,
    ),
    _ReadModeSpec(
        key="info",
        dest="info",
        flag="--info",
        value_mode=False,
        formats=("json",),
        output="json",
        handler=_mode_info,
    ),
    _ReadModeSpec(
        key="wing",
        dest="wing",
        flag="--wing",
        value_mode=True,
        formats=("md",),
        output=True,
        handler=_mode_wing,
    ),
)

_SPECS_BY_KEY = {spec.key: spec for spec in _READ_MODE_SPECS}

#: Modifier-owner checks, in the pre-#153 evaluation order so a
#: multi-error input reports the same first refusal as before the
#: refactor (issue #153). Each row: (flag, dest, owner_flag, valid)
#: with ``valid(args, read_mode)``; the rows mirror the table's
#: ownership (audit/as_opf read the active mode, the rest read their
#: owner's dest) plus the write verb's --column-is-multiple.
_MODIFIER_RULES: tuple[tuple[str, str, str, Callable[[Any, str | None], bool]], ...] = (
    ("--untagged", "untagged", "--book", lambda a, m: a.book is not None),
    ("--duplicate-key", "duplicate_key", "--audit", lambda a, m: m == "audit"),
    ("--fail-on-findings", "fail_on_findings", "--health", lambda a, m: a.health),
    ("--suggest", "suggest", "--health", lambda a, m: a.health),
    ("--ignore-names", "ignore_names", "--health", lambda a, m: a.health),
    ("--counts", "counts", "--wings", lambda a, m: a.wings),
    ("--pick-field", "pick_field", "--pick", lambda a, m: a.pick),
    ("--as-opf", "as_opf", "--book", lambda a, m: m == "book"),
    (
        "--column-is-multiple",
        "column_is_multiple",
        "--add-custom-column",
        lambda a, m: a.add_custom_column,
    ),
    (
        "--user-type",
        "annot_user_type",
        "--export-annotations/--search-annotations",
        lambda a, m: m in ("export_annotations", "search_annotations"),
    ),
    (
        "--collection",
        "annot_collection",
        "--export-annotations",
        lambda a, m: m == "export_annotations",
    ),
    (
        "--list-users",
        "annot_list_users",
        "--export-annotations",
        lambda a, m: m == "export_annotations",
    ),
    (
        "--list-types",
        "annot_list_types",
        "--export-annotations",
        lambda a, m: m == "export_annotations",
    ),
    (
        "--list-styles",
        "annot_list_styles",
        "--export-annotations",
        lambda a, m: m == "export_annotations",
    ),
    (
        "--no-stemming",
        "no_stemming",
        "--search-annotations",
        lambda a, m: m == "search_annotations",
    ),
    ("--as-html", "as_html", "--notes-show", lambda a, m: m == "notes_show"),
    ("--field", "notes_field", "--notes-search", lambda a, m: m == "notes_search"),
)


def _active_read_mode(args) -> str | None:
    """Identify which read mode will execute for ``args``, or None."""
    for spec in _READ_MODE_SPECS:
        if spec.matches(args):
            return spec.key
    return None


def _validate_mode_io(args) -> str | None:
    """Return an error string if ``--format`` or ``--output`` is unsupported
    by the active read mode, else None."""
    mode = _active_read_mode(args)
    if mode is None:
        return None
    if getattr(args, "as_opf", False):
        return "--as-opf does not accept --format." if args.format is not None else None
    spec = _SPECS_BY_KEY[mode]
    flag, allowed_formats, allows_output = spec.flag, spec.formats, spec.output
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


def _supplied(args, dest: str, *, empty_counts: bool = False) -> bool:
    value = getattr(args, dest, None)
    if value is None or value is False:
        return False
    if value == [] and not empty_counts:
        return False
    return True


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
        picked = [
            a
            for a in modes_group._group_actions
            # #316: bare --book parses to [] but its spec predicate counts
            # it as active (an all-books selection), so the mode-conflict
            # check must count it too; --stats --book and --book --info
            # then refuse identically instead of by table order.
            if _supplied(root_args, a.dest, empty_counts=(a.dest == "book"))
        ]
        picked_dests = {a.dest for a in picked}
        # The sanctioned pairings: --search scopes exactly one export/search
        # surface (#104's --exportlt --search shape, extended by issue #188
        # to the annotations surfaces).
        allowed_pair = picked_dests in (
            {"exportlt", "search"},
            {"export_annotations", "search"},
            {"search_annotations", "search"},
        )
        if len(picked) > 1 and not allowed_pair:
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
            prefix_dests = set()
            conflicts = []
            for _, action, flag, _ in _walk_options(parser, prefix):
                prefix_dests.add(action.dest)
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
            # #306: a subparser's explicit defaults clobber prefix values
            # during the full parse (--apply --backup-dir D intake verb
            # parsed as a dry run; --format json plugin list parsed as
            # text). The run parents carry SUPPRESS defaults and never
            # hit this; for the rest, a permitted prefix flag the verb's
            # own tail did not set restores here. A tail value equal to
            # the child default reads as unset, so `--format json verb
            # --format text` (default text) restores json -- the one
            # ambiguous shape argparse cannot distinguish.
            for dest in permitted & prefix_dests & child_options.keys():
                child_default = child_options[dest].default
                if child_default is argparse.SUPPRESS:
                    continue
                if getattr(args, dest, None) == child_default:
                    setattr(args, dest, getattr(root_args, dest))
        elif read_mode and writes:
            print(
                "ERROR: read modes cannot be combined with write flags.",
                file=sys.stderr,
            )
            return 2
        for flag, dest, owner, valid in _MODIFIER_RULES:
            if getattr(root_args, dest) and not valid(root_args, read_mode):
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
        if (
            getattr(root_args, "replace_format", False)
            and root_args.add_format_file is None
        ):
            # The modifier-owner doors live here with --confirm-remove's:
            # a disposition flag alone is a usage error, never a silent
            # no-op (issue #186 slice B).
            print(
                "ERROR: --replace-format is a modifier of --add-format-file.",
                file=sys.stderr,
            )
            return 2
        if (
            getattr(root_args, "format_trash", False)
            or getattr(root_args, "format_permanent", False)
        ) and root_args.remove_format is None:
            print(
                "ERROR: --format-trash/--format-permanent are modifiers of "
                "--remove-format.",
                file=sys.stderr,
            )
            return 2
        entity_flags = [
            name
            for name, present in (
                ("entity-ids", getattr(root_args, "entity_ids", None)),
                ("entity-search", getattr(root_args, "entity_search", None)),
                ("entity-split", getattr(root_args, "entity_split", False)),
                (
                    "entity-series-preference",
                    getattr(root_args, "entity_series_preference", False),
                ),
            )
            if present
        ]
        if entity_flags and not (
            getattr(root_args, "rename_entity", None)
            or getattr(root_args, "remove_entity", None)
        ):
            print(
                "ERROR: --"
                + "/--".join(entity_flags)
                + " modify --rename-entity/--remove-entity.",
                file=sys.stderr,
            )
            return 2
        if getattr(root_args, "entity_ids", None) and getattr(
            root_args, "entity_search", None
        ):
            print(
                "ERROR: --entity-ids and --entity-search refuse each other: "
                "one scope, stated one way.",
                file=sys.stderr,
            )
            return 2
        if getattr(root_args, "vl_replace", False) and root_args.vl_add is None:
            print(
                "ERROR: --vl-replace is a modifier of --vl-add.",
                file=sys.stderr,
            )
            return 2
        if getattr(root_args, "format_trash", False) and getattr(
            root_args, "format_permanent", False
        ):
            print(
                "ERROR: --format-trash and --format-permanent refuse each "
                "other: one removal, one disposition.",
                file=sys.stderr,
            )
            return 2
        discovery_flags = [
            name
            for name, present in (
                ("--list-users", getattr(root_args, "annot_list_users", False)),
                ("--list-types", getattr(root_args, "annot_list_types", False)),
                ("--list-styles", getattr(root_args, "annot_list_styles", False)),
            )
            if present
        ]
        if len(discovery_flags) > 1:
            print(
                "ERROR: "
                + " and ".join(discovery_flags)
                + " refuse each other: one discovery dump.",
                file=sys.stderr,
            )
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
            if args.preview:
                # #304: the OPF importer has no snapshot preview; silently
                # ignoring --preview let --preview --apply mutate the db.
                print(
                    "ERROR: --set-from-opf has no snapshot preview; "
                    "drop --preview (the plain plan is the dry run).",
                    file=sys.stderr,
                )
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
                    restrict_query = db.compile_search(args.restrict)
                    restrict_ids = restrict_query.evaluate()
                except (ParseException, ValueError) as e:
                    print(
                        f"ERROR: could not parse the --restrict expression: {e}",
                        file=sys.stderr,
                    )
                    return 1
                db = RestrictedView(db, restrict_ids, query=restrict_query)

            # The declarative read-mode dispatch (issue #153): the
            # table's order is the chain's order, and each handler
            # body is the branch it replaced.
            for spec in _READ_MODE_SPECS:
                if spec.handler is None or not spec.matches(args):
                    continue
                return spec.handler(db, args)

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
                    restrict_query = db.compile_search(args.restrict)
                    restrict_ids = restrict_query.evaluate()
                except (ParseException, ValueError) as e:
                    print(
                        f"ERROR: could not parse the --restrict expression: {e}",
                        file=sys.stderr,
                    )
                    return 1
                db = RestrictedView(db, restrict_ids, query=restrict_query)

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
                return show_recent(
                    db,
                    args.recent,
                    quiet=args.quiet,
                    fmt=args.format,
                    output=args.output,
                    show_id=args.show_id,
                    show_tags=args.show_tags,
                    show_custom=args.show_custom,
                )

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
