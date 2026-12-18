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
from contextlib import suppress

from cquarry.db import CalibreDB
from cquarry.helpers import find_db
from cquarry.integrity import find_untagged
from vir_tui import available_themes, configure_theme

from cquarry_cli.cli_parser import build_parser
from cquarry_cli.dests import WRITE_FLAG_DESTS
from cquarry_cli.helpcli import MODES_TITLE, overview, paint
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
