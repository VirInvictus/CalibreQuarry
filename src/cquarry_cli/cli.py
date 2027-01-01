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
from cquarry.virtual_libraries import VirtualLibraryError
from vir_tui import available_themes, configure_theme

from cquarry_cli.cli_parser import build_parser
from cquarry_cli.dests import (
    BATCH_BOOL_DESTS,
    BATCH_VALUE_DESTS,
    SCHEMA_WRITE_DESTS,
    WRITE_FLAG_DESTS,
)
from cquarry_cli.helpcli import MODES_TITLE, overview, paint
from cquarry_cli.modes.analytics import (
    show_author_stats,
    show_genre_breakdown,
    show_pace_stats,
    show_reading_stats,
    show_tag_tree,
    show_wing_overlap,
)
from cquarry_cli.modes.annotations import (
    run_annotations_export,
    run_annotations_search,
)
from cquarry_cli.modes.audit import run_audit, show_health
from cquarry_cli.modes.epub_quality import plan_epub_split, show_epub_quality
from cquarry_cli.modes.relations import show_relations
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
from cquarry_cli.modes.export import run_export, run_search_export
from cquarry_cli.modes.facets import show_categories, show_facets
from cquarry_cli.modes.fts import run_fts_evidence, run_fts_search, run_fts_status
from cquarry_cli.modes.info import show_columns, show_info
from cquarry_cli.modes.librarything import run_librarything_export
from cquarry_cli.modes.notes import run_notes_list, run_notes_search, run_notes_show
from cquarry_cli.modes.stats import show_format_stats, show_stats
from cquarry_cli.modes.tags import show_tag_dump
from cquarry_cli.modes.summarize import conflict as summary_conflict, show_summary
from cquarry_cli.modes.template import TemplateError, from_args as template_from_args
from cquarry_cli.modes.trash import show_trash
from cquarry_cli.modes.virtual import (
    export_vls,
    show_vl_compare,
    show_vl_info,
    show_vl_report,
)
from cquarry_cli.output import OutputRefusedError
from cquarry_cli.restrict import RestrictedView, evaluate_search, restrict_refusal
from cquarry_cli.schemawrite import dispatch_schema_write
from cquarry_cli.setwrite import dispatch_set_write
from cquarry_cli.targets import parse_book_id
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
    # Where the mode writes without --output/--outdir ("{format}" is the
    # chosen format); None prints to stdout.
    default_output: str | None = None
    exits: str | None = None  # only where 1 means more than a failed read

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
    _, _, matching_ids = resolved
    return run_annotations_export(
        db,
        args.book_id,
        args.output,
        user=args.annot_user,
        kind=args.annot_kind,
        style=args.annot_style,
        sort_by_cfi=args.sort_by_cfi,
        user_type=args.annot_user_type,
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
    outdir = args.outdir or args.output or _default_output("exportlt")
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
    output = args.output or _default_output("catalog", args.format)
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
    outdir = args.outdir or _default_output("all_wings")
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
    outdir = args.outdir or _default_output("all_saved_searches")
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


def _mode_epub_quality(db, args) -> int:
    if args.epub_quality_plan is not None:
        if args.book_id is not None:
            print(
                "ERROR: --epub-quality-plan names its own book. Remove --id.",
                file=sys.stderr,
            )
            return 2
        try:
            plan_id = parse_book_id(args.epub_quality_plan, "--epub-quality-plan")
        except ValueError as e:
            print(f"ERROR: {e}.", file=sys.stderr)
            return 2
        return plan_epub_split(
            db,
            book_id=plan_id,
            doc=getattr(args, "epub_quality_plan_doc", None),
            reviewer=getattr(args, "epub_quality_reviewer", "") or "",
            fmt=args.format,
            output=args.output,
            quiet=args.quiet,
        )
    return show_epub_quality(
        db,
        book_ids=None if args.book_id is None else [args.book_id],
        fmt=args.format,
        output=args.output,
        force_refresh=getattr(args, "epub_quality_refresh", False),
        details=getattr(args, "epub_quality_details", False),
        status_filter=getattr(args, "epub_quality_status", "all"),
        csv_path=getattr(args, "epub_quality_csv", None),
        limit=getattr(args, "epub_quality_limit", None),
        offset=getattr(args, "epub_quality_offset", 0),
        quiet=args.quiet,
    )


def _mode_relations(db, args) -> int:
    book_id = None
    if args.relations_book is not None:
        try:
            book_id = parse_book_id(args.relations_book, "--relations-book")
        except ValueError as e:
            print(f"ERROR: {e}.", file=sys.stderr)
            return 2
    return show_relations(
        db,
        fmt=args.format,
        output=args.output,
        book_id=book_id,
        quiet=args.quiet,
    )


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
    from cquarry_cli.modes.audit import _validate_checks

    try:
        checks = _validate_checks(getattr(args, "check", None))
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    return show_health(
        db,
        quiet=args.quiet,
        fmt=args.format,
        fail_on_findings=args.fail_on_findings,
        output=args.output,
        suggest=args.suggest,
        ignore_names=args.ignore_names or (),
        checks=checks,
    )


def _mode_audit(db, args) -> int:
    from cquarry_cli.modes.audit import _validate_checks

    try:
        checks = _validate_checks(getattr(args, "check", None))
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    output = args.output or _default_output("audit")
    run_audit(
        db, output, quiet=args.quiet, duplicate_keys=args.duplicate_key, checks=checks
    )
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
        template=args.template,
    )


def _mode_series(db, args) -> int:
    show_series(db, quiet=args.quiet, fmt=args.format, output=args.output)
    return 0


def _mode_export(db, args) -> int:
    fmt = args.format or "json"
    output = args.output or _default_output("export", fmt)
    return run_export(
        db,
        output,
        fmt,
        show_custom=args.show_custom,
        author_details=args.show_author_details,
        quiet=args.quiet,
    )


def _mode_search(db, args) -> int:
    if args.summarize:
        return show_summary(
            db,
            args.search,
            show_custom=args.show_custom,
            fmt=args.format,
            output=args.output,
            quiet=args.quiet,
        )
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
        template=args.template,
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
    if args.fts_evidence:
        return run_fts_evidence(
            db,
            args.fts,
            args.output,
            fmt=args.format,
            fts_fmt=args.fts_fmt,
            max_books=args.fts_max_books,
            snippets=args.snippets,
            quiet=args.quiet,
        )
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
        sort=args.vl_sort,
        visible_only=args.vl_visible,
        expressions=args.vl_expressions,
    )
    return 0


def _mode_vl_info(db, args) -> int:
    return show_vl_info(
        db,
        args.vl_info,
        quiet=args.quiet,
        fmt=args.format,
        output=args.output,
        summary=args.vl_summary,
    )


def _mode_vl_report(db, args) -> int:
    if args.vl_max_pairs is not None and args.vl_max_pairs < 0:
        print("ERROR: --vl-max-pairs can't be negative.", file=sys.stderr)
        return 2
    return show_vl_report(
        db,
        args.vl_report,
        exclude=args.vl_exclude,
        group=args.vl_group,
        max_pairs=args.vl_max_pairs,
        summary=args.vl_summary,
        quiet=args.quiet,
        fmt=args.format,
        output=args.output,
    )


def _mode_vl_compare(db, args) -> int:
    return show_vl_compare(
        db,
        args.vl_compare,
        quiet=args.quiet,
        fmt=args.format,
        output=args.output,
    )


def _mode_vl_export(db, args) -> int:
    return export_vls(db, args.output, quiet=args.quiet)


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
    elif args.book == "-":
        from cquarry_cli.targets import parse_ids

        try:
            ids = parse_ids(args.book, "--book")
        except ValueError as e:
            print(f"ERROR: {e}.", file=sys.stderr)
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


def _mode_show_card(db, args) -> int:
    from cquarry_cli.modes.card import show_card

    return show_card(
        db,
        args.show_card,
        fields=args.card_fields,
        full=args.card_full,
        output=args.output,
    )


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
    show_columns(
        db,
        quiet=args.quiet,
        fmt=args.format,
        output=args.output,
        all_fields=args.all_fields,
    )
    return 0


def _mode_info(db, args) -> int:
    show_info(db, quiet=args.quiet, fmt=args.format, output=args.output)
    return 0


def _mode_wing(db, args) -> int:
    # If --wing was given without a mode, default to catalog
    output = args.output or _default_output("catalog", args.format)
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
        default_output="librarything_export",
        exits="0 files written, or nothing matched; 1 the self-check failed or the library can't be read; 2 usage",
    ),
    _ReadModeSpec(
        key="catalog",
        dest="catalog",
        flag="--catalog",
        value_mode=False,
        formats=("md",),
        output=True,
        handler=_mode_catalog,
        default_output="catalog.{format}",
    ),
    _ReadModeSpec(
        key="all_wings",
        dest="all_wings",
        flag="--all-wings",
        value_mode=False,
        formats=("md",),
        output=False,
        handler=_mode_all_wings,
        default_output="catalogs",
        exits="0 every catalog written; 1 one or more failed, or the library can't be read; 2 usage",
    ),
    _ReadModeSpec(
        key="all_saved_searches",
        dest="all_saved_searches",
        flag="--all-saved-searches",
        value_mode=False,
        formats=("md",),
        output=False,
        handler=_mode_all_saved_searches,
        default_output="saved_search_catalogs",
        exits="0 every catalog written; 1 one or more failed, or the library can't be read; 2 usage",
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
        key="epub-quality",
        dest="epub_quality",
        flag="--epub-quality",
        value_mode=False,
        formats=("json",),
        output="json",
        handler=_mode_epub_quality,
    ),
    _ReadModeSpec(
        key="relations",
        dest="relations",
        flag="--relations",
        value_mode=False,
        formats=("json",),
        output="json",
        handler=_mode_relations,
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
        exits="0 report produced; 1 findings with --fail-on-findings, or the library can't be read; 2 usage",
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
        default_output="audit.csv",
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
        default_output="library.{format}",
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
        key="vl_info",
        dest="vl_info",
        flag="--vl-info",
        value_mode=True,
        formats=("json",),
        output="json",
        handler=_mode_vl_info,
        exits="0 inspected; 1 no such virtual library, its definition is invalid, or the library can't be read; 2 usage",
    ),
    _ReadModeSpec(
        key="vl_report",
        dest="vl_report",
        flag="--vl-report",
        value_mode=True,
        formats=("json", "csv"),
        output=True,
        handler=_mode_vl_report,
        exits="0 complete report; 1 a name is unknown, a chosen definition is invalid so the report is partial, or the library can't be read; 2 usage",
    ),
    _ReadModeSpec(
        key="vl_compare",
        dest="vl_compare",
        flag="--vl-compare",
        value_mode=True,
        formats=("json", "csv"),
        output=True,
        handler=_mode_vl_compare,
        exits="0 compared; 1 a name is unknown or its definition is invalid, or the library can't be read; 2 usage",
    ),
    _ReadModeSpec(
        key="vl_export",
        dest="vl_export",
        flag="--vl-export",
        value_mode=False,
        formats=("json",),
        output=True,
        handler=_mode_vl_export,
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
        exits="0 note printed; 1 no note on that item, or the library can't be read; 2 usage",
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
        exits="0 every book found; 1 an id isn't in the library, or the library can't be read; 2 usage",
    ),
    _ReadModeSpec(
        key="show_card",
        dest="show_card",
        flag="--show-card",
        value_mode=True,
        formats=(),
        output=True,
        handler=_mode_show_card,
        exits="0 shown; 1 the book isn't in the library, or the library can't be read; 2 usage or an invalid card setting",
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
        default_output="catalog.{format}",
    ),
)

#: The exits every read mode shares; a row's own ``exits`` replaces it.
_READ_EXITS = (
    "0 report produced, including an empty one; 1 the library or an expression "
    "can't be read; 2 usage"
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
    ("--check", "check", "--health/--audit", lambda a, m: m in ("health", "audit")),
    ("--counts", "counts", "--wings", lambda a, m: a.wings),
    (
        "--epub-quality-refresh",
        "epub_quality_refresh",
        "--epub-quality",
        lambda a, m: a.epub_quality,
    ),
    (
        "--epub-quality-details",
        "epub_quality_details",
        "--epub-quality",
        lambda a, m: a.epub_quality,
    ),
    (
        "--epub-quality-plan",
        "epub_quality_plan",
        "--epub-quality",
        lambda a, m: a.epub_quality,
    ),
    (
        "--epub-quality-plan-doc",
        "epub_quality_plan_doc",
        "--epub-quality-plan",
        lambda a, m: getattr(a, "epub_quality_plan", None) is not None,
    ),
    (
        "--epub-quality-reviewer",
        "epub_quality_reviewer",
        "--epub-quality-plan",
        lambda a, m: getattr(a, "epub_quality_plan", None) is not None,
    ),
    (
        "--epub-quality-status",
        "epub_quality_status",
        "--epub-quality",
        lambda a, m: a.epub_quality,
    ),
    (
        "--relations-book",
        "relations_book",
        "--relations",
        lambda a, m: a.relations,
    ),
    (
        "--epub-quality-csv",
        "epub_quality_csv",
        "--epub-quality",
        lambda a, m: a.epub_quality,
    ),
    (
        "--epub-quality-limit",
        "epub_quality_limit",
        "--epub-quality",
        lambda a, m: a.epub_quality,
    ),
    (
        "--epub-quality-offset",
        "epub_quality_offset",
        "--epub-quality",
        lambda a, m: a.epub_quality,
    ),
    ("--pick-field", "pick_field", "--pick", lambda a, m: a.pick),
    (
        "--template",
        "template",
        "--search/--recent/--pick",
        lambda a, m: m in ("search", "recent", "pick"),
    ),
    ("--all-fields", "all_fields", "--columns", lambda a, m: m == "columns"),
    (
        "--select",
        "select",
        "the --batch-* verbs",
        lambda a, m: any(
            _supplied(a, dest) for dest in (*BATCH_VALUE_DESTS, *BATCH_BOOL_DESTS)
        ),
    ),
    ("--as-opf", "as_opf", "--book", lambda a, m: m == "book"),
    ("--card-fields", "card_fields", "--show-card", lambda a, m: m == "show_card"),
    ("--card-full", "card_full", "--show-card", lambda a, m: m == "show_card"),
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
    # The #329 extension: the mode-specific modifiers that used to be
    # silently ignored on non-owning modes. Each row names its owner(s);
    # the check uses parsed-VALUE presence (is-not-None), not truthiness,
    # so a negative or empty value still counts as supplied.
    ("--sort-by", "sort_by", "--search", lambda a, m: m == "search"),
    ("--desc", "desc", "--search", lambda a, m: m == "search"),
    ("--limit", "limit", "--search", lambda a, m: m == "search"),
    ("--offset", "offset", "--search", lambda a, m: m == "search"),
    ("--ids-only", "ids_only", "--search", lambda a, m: m == "search"),
    ("--summarize", "summarize", "--search", lambda a, m: m == "search"),
    ("--count", "count_only", "--search", lambda a, m: m == "search"),
    ("--fields", "fields", "--search", lambda a, m: m == "search"),
    ("--facet-fields", "facet_fields", "--facets", lambda a, m: m == "facets"),
    (
        "--category-sort",
        "category_sort",
        "--categories",
        lambda a, m: m == "categories",
    ),
    (
        "--pace-granularity",
        "pace_granularity",
        "--analytics pace",
        lambda a, m: m == "analytics" and a.analytics == "pace",
    ),
    (
        "--genre-depth",
        "genre_depth",
        "--analytics genres",
        lambda a, m: m == "analytics" and a.analytics == "genres",
    ),
    (
        "--id",
        "book_id",
        "--export-annotations/--search-annotations/--epub-quality",
        lambda a, m: m in ("export_annotations", "search_annotations", "epub-quality"),
    ),
    (
        "--user",
        "annot_user",
        "--export-annotations/--search-annotations",
        lambda a, m: m in ("export_annotations", "search_annotations"),
    ),
    (
        "--kind",
        "annot_kind",
        "--export-annotations/--search-annotations",
        lambda a, m: m in ("export_annotations", "search_annotations"),
    ),
    (
        "--style",
        "annot_style",
        "--export-annotations",
        lambda a, m: m == "export_annotations",
    ),
    (
        "--sort-by-cfi",
        "sort_by_cfi",
        "--export-annotations",
        lambda a, m: m == "export_annotations",
    ),
    (
        "--meta-name",
        "meta_name",
        "--set-column-meta",
        lambda a, m: a.set_column_meta is not None,
    ),
    (
        "--meta-editable",
        "meta_editable",
        "--set-column-meta",
        lambda a, m: a.set_column_meta is not None,
    ),
    (
        "--meta-display",
        "meta_display",
        "--set-column-meta",
        lambda a, m: a.set_column_meta is not None,
    ),
    (
        "--user-category-member",
        "user_category_member",
        "--user-category-add",
        lambda a, m: a.user_category_add is not None,
    ),
    (
        "--snippets",
        "snippets",
        "--fts/--search-annotations/--notes-search",
        lambda a, m: m in ("fts", "search_annotations", "notes_search"),
    ),
    ("--fmt", "fts_fmt", "--fts", lambda a, m: m == "fts"),
    ("--fts-evidence", "fts_evidence", "--fts", lambda a, m: m == "fts"),
    ("--fts-max-books", "fts_max_books", "--fts", lambda a, m: m == "fts"),
    ("--vl-sort", "vl_sort", "--wings", lambda a, m: m == "wings"),
    ("--vl-visible", "vl_visible", "--wings", lambda a, m: m == "wings"),
    ("--vl-expressions", "vl_expressions", "--wings", lambda a, m: m == "wings"),
    ("--vl-exclude", "vl_exclude", "--vl-report", lambda a, m: m == "vl_report"),
    ("--vl-group", "vl_group", "--vl-report", lambda a, m: m == "vl_report"),
    ("--vl-max-pairs", "vl_max_pairs", "--vl-report", lambda a, m: m == "vl_report"),
    (
        "--vl-summary",
        "vl_summary",
        "--vl-info/--vl-report",
        lambda a, m: m in ("vl_info", "vl_report"),
    ),
    (
        "--outdir",
        "outdir",
        "--all-wings/--all-saved-searches/--exportlt",
        lambda a, m: m in ("all_wings", "all_saved_searches", "exportlt"),
    ),
    ("--vl-mode", "vl_mode", "--vl-import", lambda a, m: a.vl_import is not None),
    (
        "--vl-conflict",
        "vl_conflict",
        "--vl-import",
        lambda a, m: a.vl_import is not None,
    ),
    (
        "--vl-expect",
        "vl_expect",
        "a --vl-* change",
        lambda a, m: any(
            getattr(a, dest, None) is not None
            for dest in SCHEMA_WRITE_DESTS
            if dest.startswith("vl_")
        ),
    ),
)


#: The modes --search may scope instead of running on its own (#104's
#: --exportlt --search shape, extended by issue #188 to annotations).
_SEARCH_SCOPED_MODES = ("exportlt", "export_annotations", "search_annotations")

#: --list-checks answers before the library opens, so no handler reads it.
_LIST_CHECKS_MODES = ("health", "audit")


def _default_output(key: str, fmt: str | None = None) -> str:
    return (_SPECS_BY_KEY[key].default_output or "").format(format=fmt or "txt")


def _names_read(handler) -> set[str]:
    """Every attribute name the handler, and the helpers in this module it
    passes ``args`` to, read."""
    names: set[str] = set()
    pending = [handler]
    while pending:
        code = pending.pop().__code__
        for name in set(code.co_names) - names:
            names.add(name)
            target = globals().get(name)
            if getattr(target, "__module__", None) == __name__ and "args" in getattr(
                getattr(target, "__code__", None), "co_varnames", ()
            ):
                pending.append(target)
        names.update(c for c in code.co_consts if isinstance(c, str))
    return names


def read_mode_contracts(parser) -> dict[str, dict[str, Any]]:
    """What each read mode accepts, derived from the tables and handlers
    that dispatch it, for ``--help json`` (issue #365). Opens nothing."""
    from cquarry_cli.helpcli import (
        DISPLAY_TITLE,
        MODIFIERS_TITLE,
        OUTPUT_TITLE,
        SCOPING_TITLE,
    )

    defaults = vars(parser.parse_args([]))
    actions = {
        action.dest: action
        for group in parser._action_groups
        for action in group._group_actions
        if group.title in (MODIFIERS_TITLE, DISPLAY_TITLE, OUTPUT_TITLE, SCOPING_TITLE)
    }
    by_flag = {
        flag: action for action in parser._actions for flag in action.option_strings
    }
    contracts = {}
    for spec in _READ_MODE_SPECS:
        selector = by_flag[spec.flag]
        probes = {
            choice: argparse.Namespace(**defaults | {spec.dest: choice})
            for choice in selector.choices or ([1] if spec.value_mode else [True])
        }
        rules = {}
        for flag, dest, owner, valid in _MODIFIER_RULES:
            allowing = [c for c, probe in probes.items() if valid(probe, spec.key)]
            if allowing:
                rules[dest] = None if len(allowing) == len(probes) else owner
        ruled = {dest for _, dest, _, _ in _MODIFIER_RULES}
        read = _names_read(spec.handler) if spec.handler else set()
        if spec.key in _LIST_CHECKS_MODES:
            read.add("list_checks")
        modifiers = []
        for dest, action in actions.items():
            if dest in ("format", "output", "restrict", "quiet", spec.dest):
                continue
            if dest not in rules and (dest in ruled or dest not in read):
                continue
            entry = {"flag": action.option_strings[0]}
            if rules.get(dest):
                entry["only_with"] = rules[dest]
            if action.nargs == 0 and spec.formats:
                combined = argparse.Namespace(
                    **vars(next(iter(probes.values())))
                    | {dest: True, "format": spec.formats[0]}
                )
                if _validate_mode_io(combined):
                    entry["excludes"] = ["--format"]
            modifiers.append(entry)
        probe = next(iter(probes.values()))
        refusal = (
            "is library-wide here and has no effect"
            if spec.key == "trash"
            else restrict_refusal(probe)
        )
        contracts[spec.key] = {
            "flag": spec.flag,
            "read_only": True,
            "formats": list(spec.formats),
            "output": {True: "any", False: "never", "json": "with --format json"}[
                spec.output
            ],
            "default_output": spec.default_output or "stdout",
            "modifiers": modifiers,
            "combines_with": ["--search"] if spec.key in _SEARCH_SCOPED_MODES else [],
            "restrict": {"accepted": refusal is None}
            | ({"reason": f"--restrict {refusal}"} if refusal else {}),
            "exits": spec.exits or _READ_EXITS,
        }
    return contracts


#: #329: modifiers whose parser default is truthy — their gate reads
#: argv presence (the flag token itself), not the value. A bare --vl-group
#: is an empty list that still selects.
_DEFAULT_VALUED_MODS = {
    "pace_granularity",
    "genre_depth",
    "offset",
    "category_sort",
    "vl_group",
    "fts_max_books",
    "epub_quality_reviewer",
    "epub_quality_status",
    "epub_quality_offset",
}
#: Modes a bare flag selects: --book needs --untagged, --vl-report takes all.
_EMPTY_LIST_MODES = ("book", "vl_report")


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
        if allows_output == "json" and fmt != "json" and not args.template:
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
    except RuntimeError as e:
        from cquarry_cli import guards

        if not isinstance(e, guards.RecoveryPendingError):
            raise
        print(f"ERROR: {guards.format_recovery_error(e)}", file=sys.stderr)
        return 1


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
            if _supplied(root_args, a.dest, empty_counts=(a.dest in _EMPTY_LIST_MODES))
        ]
        picked_dests = {a.dest for a in picked}
        allowed_pair = "search" in picked_dests and picked_dests <= {
            "search",
            *_SEARCH_SCOPED_MODES,
        }
        if len(picked) > 1 and not (allowed_pair and len(picked) == 2):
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
                    # reconcile's --format picks a book format, not JSON output.
                    or (command == "reconcile" and dest == "format")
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
        # #329: argv presence for the modifiers whose parser defaults
        # are truthy (a default month/1/0 must not read as supplied);
        # parsed-value presence for the rest, so a falsy supplied value
        # such as --limit 0 or --fields "" still counts (#346). For a
        # subcommand only the prefix before it is walked.
        supplied_mods = {
            option
            for _, action, option, _ in _walk_options(
                parser, prefix if command else argv or []
            )
        }
        for flag, dest, owner, valid in _MODIFIER_RULES:
            supplied = (
                flag in supplied_mods
                if dest in _DEFAULT_VALUED_MODS
                else _supplied(root_args, dest)
            )
            if supplied and not valid(root_args, read_mode):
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
                ("entity-ids", getattr(root_args, "entity_ids", None) is not None),
                (
                    "entity-search",
                    getattr(root_args, "entity_search", None) is not None,
                ),
                ("entity-literal", getattr(root_args, "entity_literal", False)),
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
        if (
            getattr(root_args, "entity_ids", None) is not None
            and getattr(root_args, "entity_search", None) is not None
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
        if args.restrict is not None:
            refusal = restrict_refusal(args)
            if refusal:
                print(f"ERROR: --restrict {refusal}.", file=sys.stderr)
                return 2
        if getattr(args, "list_checks", False):
            # #331: the catalog answers before the library opens; the
            # flag needs --health or --audit so a stray --list-checks
            # never hijacks an unrelated mode.
            if read_mode not in _LIST_CHECKS_MODES:
                print(
                    "ERROR: --list-checks belongs to --health/--audit.",
                    file=sys.stderr,
                )
                return 2
            from cquarry_cli.modes.audit import CHECK_CATALOG

            for name, description in CHECK_CATALOG.items():
                print(f"{name}: {description}")
            return 0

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
        if args.template is not None:
            try:
                args.template = template_from_args(args)
            except TemplateError as e:
                print(f"ERROR: --template: {e}.", file=sys.stderr)
                return 2
        if args.summarize and (problem := summary_conflict(args)):
            print(f"ERROR: {problem}", file=sys.stderr)
            return 2
        if read_mode is None and not writes:
            print(paint(overview(parser)))
            return 2
        if args.pick:
            from cquarry_cli.picker import run_picker

            if io_error := _validate_mode_io(args):
                print(f"ERROR: {io_error}", file=sys.stderr)
                return 2
            return run_picker(
                args.db, args.restrict, args.pick_field or "id", args.template
            )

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

    except TemplateError as e:
        # A custom column this library doesn't have shows up once it is open.
        print(f"ERROR: --template: {e}.", file=sys.stderr)
        return 2
    except OutputRefusedError as e:
        # The read surface's output guard: a report aimed at the database
        # (or its sidecars, or, for directory exporters, the library root)
        # is an argument-level refusal, exit 2, before anything is written.
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    except (
        FileNotFoundError,
        PermissionError,
        VirtualLibraryError,
        sqlite3.Error,
    ) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted by user.")
        return 130
