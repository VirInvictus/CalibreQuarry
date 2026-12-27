"""Library-schema writes: --saved-search, --vl, hierarchy, and custom-column verbs.

The Phase 20 preference-parity verbs over cquarry 1.24's typed
``set_preference`` writer and its ``saved_search_*`` wrappers, the
hierarchy verbs over the ``categories_using_hierarchy`` and
``categories_hierarchy_separators`` keys (cquarry 2.12.0), and the
custom-column verbs. They change library-wide GUI state (one
``preferences`` row), not books, so they refuse the company of any
book-targeting verb, and the standing rails apply in full: dry-run by
default, ``--apply`` with the closed-Calibre guard and an out-of-tree
timestamped backup, exit 0/1/2. Read modes never import this module.
"""

import json
import re
import sqlite3
import sys

from cquarry.db import CalibreDB

from cquarry.helpers import DEFAULT_HIERARCHY_SEPARATOR, HIERARCHY_SEPARATORS
from cquarry.search import ParseException

from cquarry.virtual_libraries import inspect_definitions

from cquarry_cli import guards
from cquarry_cli.dests import (
    BATCH_BOOL_DESTS,
    BATCH_VALUE_DESTS,
    SCHEMA_WRITE_DESTS,
    SET_MODE_SOURCES,
    SINGLE_BOOK_DESTS,
)
from cquarry_cli.modes.virtual import fold_name
from cquarry_cli.vlwrite import (
    VLChange,
    hidden_change,
    layout_change,
    odd_name_change,
    plannable,
    print_changes,
    read_change_file,
    reset_change,
)
from cquarry_cli.writeops import is_forbidden_column, parse_cover_state

#: The datatypes cquarry's create_custom_column accepts (upstream's set).
_COLUMN_DATATYPES = (
    "rating",
    "text",
    "comments",
    "datetime",
    "int",
    "float",
    "bool",
    "series",
    "composite",
    "enumeration",
)


class _UsageError(Exception):
    """Argument-level problem: printed by the dispatcher, exit 2."""


def _reject_empty(values, flag: str) -> None:
    for value in values:
        if not str(value or "").strip():
            raise _UsageError(
                f"{flag}: an empty name or expression is refused "
                "(cquarry's writer would raise anyway; this is the door)."
            )


def _wdb_preference(wdb, key: str, default=None):
    """Read one preference through a writer/connector handle (#329):
    JSON decode mirrors the engine's typed read. Accepts the writer or
    its raw connection."""
    conn = wdb if not hasattr(wdb, "conn") else wdb.conn
    row = conn.execute("SELECT val FROM preferences WHERE key = ?", (key,)).fetchone()
    if row is None:
        return default
    try:
        return json.loads(row[0])
    except json.JSONDecodeError, TypeError:
        return row[0]


def _pref_state(wdb, key: str, captured):
    """The preference state one action sees (#329): through the REAL
    writer's connection at apply time (post-guard, post-rollback of any
    prior batch), and the dispatch-captured value on the preview handle
    (whose restricted surface refuses raw reads; the capture matches the
    snapshot the preview was made from)."""
    from cquarry.write import WritableCalibreDB

    if isinstance(wdb, WritableCalibreDB):
        return _wdb_preference(wdb, key, None)
    return captured


def _vl_change(verb: str, args, db_path: str) -> tuple[VLChange, list[str]]:
    """The change one virtual-library verb asks for, and the stored names it
    needs. Argument problems raise _UsageError here."""
    flag = "--" + verb.replace("_", "-")
    value = getattr(args, verb)
    needs: list[str] = []
    build = definition = direct = None
    if isinstance(value, list):
        _reject_empty(value, flag)
        value = [item.strip() for item in value]
    elif isinstance(value, str):
        _reject_empty((value,), flag)
        value = value.strip()
    with CalibreDB(db_path) as rdb:
        captured = {
            key: rdb.get_preference(key)
            for key in ("virtual_libraries", "virt_libs_hidden")
        }
        odd = (
            next((name for name in value if not plannable(name)), None)
            if verb in ("vl_delete", "vl_rename")
            else None
        )
        if verb == "vl_delete" or odd is not None:
            gone = {
                fold_name(name)
                for name in (value if verb == "vl_delete" else value[:1])
            }
            users = sorted(
                {
                    f"{'saved search' if ref.kind == 'search' else 'virtual library'}"
                    f" {ref.name!r}"
                    for item in inspect_definitions(rdb, safe_regex=False)
                    if item.reference.kind == "vl"
                    and fold_name(item.reference.name) in gone
                    for ref in item.dependents
                    if ref.kind != "vl" or fold_name(ref.name) not in gone
                }
            )
            if users:
                raise ValueError(
                    f"{flag}: still used by {', '.join(users)}. Change or "
                    "delete those first; nothing was changed."
                )
        if odd is not None and verb == "vl_delete" and len(value) > 1:
            raise _UsageError(
                f"--vl-delete: {odd!r} starts or ends with a quote; delete it "
                "in a command of its own."
            )
    if verb == "vl_add":
        replace = bool(getattr(args, "vl_replace", False))
        definition = (*value, replace)
        label = f"add virtual library {value[0]!r} -> {value[1]!r}"
    elif verb == "vl_edit":
        needs = value[:1]
        stored = next(
            (
                name
                for name in captured["virtual_libraries"] or {}
                if fold_name(name) == fold_name(value[0])
            ),
            value[0],
        )
        definition = (stored, value[1], True)
        label = f"edit virtual library {stored!r} -> {value[1]!r}"
    elif verb == "vl_delete":
        needs = value
        label = (
            f"delete virtual librar{'y' if len(value) == 1 else 'ies'} "
            f"{', '.join(map(repr, value))} (the view only; every book stays)"
        )

        def build(writer):
            return writer.plan_virtual_library_changes(delete=value)

        if odd is not None:
            direct = odd_name_change(value[0], None)
    elif verb == "vl_rename":
        needs = value[:1]
        label = f"rename virtual library {value[0]!r} -> {value[1]!r}"

        def build(writer):
            return writer.plan_virtual_library_changes(rename=dict([value]))

        if odd is not None:
            direct = odd_name_change(*value)
    elif verb in ("vl_hide", "vl_unhide"):
        needs = value
        label = f"{verb[3:]} {', '.join(map(repr, value))} in the sidebar"
        build = hidden_change(
            value, hide=verb == "vl_hide", pref=_pref_state, captured=captured
        )
    elif verb == "vl_order":
        needs = value
        label = f"put {', '.join(map(repr, value))} first in the sidebar"
        build = layout_change(order=tuple(value))
    elif verb == "vl_startup":
        needs = [value]
        label = f"open {value!r} when Calibre starts"
        build = layout_change(startup=value)
    elif verb == "vl_startup_clear":
        label = "open the whole library when Calibre starts"
        build = layout_change(startup="")
    elif verb == "vl_layout_reset":
        label = "show every virtual library, in name order, with no startup library"
        build = reset_change(pref=_pref_state, captured=captured)
    else:
        try:
            definitions, rename, delete = read_change_file(value)
        except OSError as e:
            raise _UsageError(f"--vl-import: cannot read {value}: {e}") from None
        except ValueError as e:
            raise _UsageError(f"--vl-import: {value}: {e}") from None
        mode = args.vl_mode or "merge"
        if definitions is None and mode == "replace":
            raise _UsageError("--vl-mode replace needs a file with definitions.")
        conflict = args.vl_conflict or "error"
        label = f"import virtual libraries from {value} ({mode}, conflicts: {conflict})"

        def build(writer):
            return writer.plan_virtual_library_changes(
                definitions,
                rename=rename,
                delete=delete,
                mode=mode,
                conflict=conflict,
            )

    change = VLChange(
        db_path,
        label,
        build=build,
        direct=direct,
        definition=definition,
        pref=_pref_state,
        expect=args.vl_expect,
    )
    return change, needs


def _check_column_label(label: str, flag: str) -> None:
    """The NON-NEGOTIABLES by label, at the schema doors too: deleting the
    reading_status column would be the biggest write to it there is."""
    if is_forbidden_column(label):
        raise _UsageError(
            f"{flag}: #{str(label).lstrip('#')} is banned (library "
            "NON-NEGOTIABLES: reading_status, status, and date_read are "
            "never written by tools; deleting the column is the biggest "
            "write there is)."
        )


def _hierarchy_state(pref) -> tuple[list[str], dict[str, str]]:
    """The two preference rows behind Calibre's hierarchical categories:
    the categories using a hierarchy and each one's level separator.
    ``pref`` is a CalibreDB or a WritableCalibreDB — both expose a
    preference read on their own handle (#329: the action closures read
    through the writer, never a second live CalibreDB). A row of
    another shape is refused, never coerced: a stored string
    iterates as one category per character, and an apply would then
    write that list back."""
    get_pref = (
        (lambda key, default=None: _wdb_preference(pref, key, default))
        if hasattr(pref, "conn") and not hasattr(pref, "get_preference")
        else (lambda key, default=None: pref.get_preference(key, default))
    )
    using_row = get_pref("categories_using_hierarchy")
    separators_row = get_pref("categories_hierarchy_separators")
    if using_row is not None and not (
        isinstance(using_row, list) and all(isinstance(name, str) for name in using_row)
    ):
        raise ValueError(
            "the library's categories_using_hierarchy preference is not a "
            f"list of category names (found {type(using_row).__name__}); the "
            "hierarchy verbs refuse to guess: repair the preference in "
            "Calibre before retrying"
        )
    if separators_row is not None and not (
        isinstance(separators_row, dict)
        and all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in separators_row.items()
        )
    ):
        raise ValueError(
            "the library's categories_hierarchy_separators preference is not "
            f"a category-to-separator map (found {type(separators_row).__name__}); "
            "the hierarchy verbs refuse to guess: repair the preference in "
            "Calibre before retrying"
        )
    return [str(name) for name in (using_row or [])], dict(separators_row or {})


def _hierarchy_category(value: str, *, flag: str) -> str:
    """A category lookup name (``tags``, ``series``, ``#genre``): stripped
    and non-empty."""
    _reject_empty((value,), flag)
    return value.strip()


def _check_separator(separator: str, flag: str) -> None:
    """The level separator must come from Calibre's own vocabulary."""
    if separator not in HIERARCHY_SEPARATORS:
        raise _UsageError(
            f"{flag}: {separator!r} is not a hierarchy separator "
            f"(choose one of: {' '.join(repr(s) for s in HIERARCHY_SEPARATORS)})"
        )


def _schema_preview_tail(args, db_path: str, verb: str, action) -> int:
    """The ``--preview`` dry run for one schema verb: the action against
    the isolated engine snapshot, the ChangePlan's preference and
    custom-column diffs in the report, nothing written. The dry-run
    existence checks above have already refused unknown names (exit 2);
    a refusal the ENGINE raises at apply time (a duplicate label, an
    unparsable payload) surfaces here as the typed failed row, exit 1."""
    from cquarry_cli.preview import (
        preview_pass,
        preview_summary_counts,
        render_plan_lines,
        run_action,
    )

    def work(handle):
        return [{"verb": verb, **run_action(handle, verb, action)}]

    rc, rows, payload = preview_pass(db_path, work)
    if rc:
        return rc
    failed_rows = [r for r in rows if r["status"] in ("failed", "unsupported")]
    counts = preview_summary_counts(rows)
    if getattr(args, "format", None) == "json":
        # #326: the plan payload beside the typed rows, the setwrite
        # preview envelope's shape
        print(
            json.dumps(
                {"preview": rows, "plan": payload, "summary": counts},
                indent=2,
                ensure_ascii=False,
                default=str,
            )
        )
        return 1 if failed_rows else 0
    if not args.quiet:
        print("Preview (isolated engine snapshot; nothing written):")
        for line in render_plan_lines(payload):
            print(f"  {line}")
        print(
            f"Preview summary: {counts['applied']} would apply, "
            f"{counts['already']} already-so, {counts['failed']} failed, "
            f"{counts['unsupported']} unsupported."
        )
        print(
            "Preview only: nothing executed. --apply with --backup-dir "
            "(outside the library, Calibre closed) runs it."
            + (
                " NOTE: a new column sets Calibre's "
                "update_all_last_mod_dates_on_start, so the next Calibre "
                "start refreshes every book's last_modified."
                if verb == "add_custom_column"
                else ""
            )
        )
    if failed_rows:
        # The set-mode contract: quiet suppresses decoration, never
        # failure detail; the report goes to stdout, refusals to stderr.
        for r in failed_rows:
            print(
                f"  [{r['status']}] {r['verb']}: {r['detail']}",
                file=sys.stderr,
            )
    return 1 if failed_rows else 0


def dispatch_schema_write(args, db_path: str) -> int | None:
    """Dispatch the library-schema writes; None when none is present (the
    caller falls through). Returns the process exit code otherwise."""
    present = [d for d in SCHEMA_WRITE_DESTS if getattr(args, d, None) is not None]
    if not present:
        return None
    try:
        # #318: presence for the value dests (dests.py's rule: an empty
        # string is a real argument), truthiness for the store_true
        # bools. Truthiness on the value dests let --ids "" and
        # --batch-set-title "" slip past the company refusal. The
        # mixed-vocabulary families test "is not None and is not False":
        # None means absent for a value flag, False for a bool flag.
        def _present(dest: str) -> bool:
            value = getattr(args, dest, None)
            return value is not None and value is not False

        combos = (
            [d for d in SET_MODE_SOURCES if _present(d)]
            + [d for d in SINGLE_BOOK_DESTS if _present(d)]
            + [d for d in BATCH_VALUE_DESTS if _present(d)]
            + [d for d in BATCH_BOOL_DESTS if getattr(args, d, None)]
        )
        if combos:
            raise _UsageError(
                "schema writes refuse company: they change "
                "library-wide state, not books; drop the book verb(s) "
                f"(--{'/--'.join(c.replace('_', '-') for c in combos)})."
            )
        if len(present) > 1:
            raise _UsageError(
                "run one schema write per invocation, got: "
                + ", ".join("--" + d.replace("_", "-") for d in present)
            )
        if args.vl_expect is not None and not args.vl_expect.strip():
            raise _UsageError("--vl-expect is blank; give the dry run's plan id.")
        verb = present[0]
        change = None
        apply = bool(getattr(args, "apply", False))
        preview = bool(getattr(args, "preview", False))
        quiet = bool(getattr(args, "quiet", False))
        fmt = getattr(args, "format", None)
        if fmt not in (None, "", "json"):
            # #326: setwrite's refusal shape; json is the only structured
            # form the schema doors render.
            raise _UsageError(f"schema writes support --format json only, got {fmt!r}")
        as_json = fmt == "json"
        if preview and apply:
            raise _UsageError(
                "--preview upgrades the dry run; it cannot combine with --apply."
            )
        column_multiple = bool(getattr(args, "column_is_multiple", False))
        if column_multiple and verb != "add_custom_column":
            raise _UsageError(
                "--column-is-multiple is a modifier of --add-custom-column."
            )

        if verb == "add_custom_column":
            label, name, datatype = args.add_custom_column
            label = label.strip()
            _check_column_label(label, "--add-custom-column")
            # cquarry's rule (upstream's): \w+ starting with a letter,
            # lowercase throughout.
            if (
                not label
                or not label[0].isalpha()
                or label != label.lower()
                or re.match(r"^\w*$", label) is None
            ):
                raise _UsageError(
                    f"--add-custom-column: the label must contain only "
                    f"lowercase letters, digits, and underscores and start "
                    f"with a letter, got {label!r}"
                )
            if label.endswith("_index"):
                # Calibre 9.21's reserved-suffix guard, mirrored at the
                # door (issue #240): the library's writer refuses it too,
                # but only at apply time, after a clean-looking dry run.
                raise _UsageError(
                    f"--add-custom-column: the label must not end with "
                    f"_index, got {label!r}; such names are reserved for "
                    "the index of a series column"
                )
            datatype = (datatype or "").strip().lower()
            if datatype not in _COLUMN_DATATYPES:
                raise _UsageError(
                    f"--add-custom-column: {datatype!r} is not a supported "
                    f"datatype (available: {', '.join(_COLUMN_DATATYPES)})"
                )
            if column_multiple and datatype not in ("text", "composite"):
                raise _UsageError(
                    "--column-is-multiple supports text and composite only."
                )
            _reject_empty((name,), "--add-custom-column")

            def action(wdb):
                return wdb.create_custom_column(
                    label,
                    name.strip(),
                    datatype,
                    is_multiple=column_multiple,
                )

            label_text = (
                f"create custom column #{label} ({name.strip()!r}, "
                f"{datatype}{', is_multiple' if column_multiple else ''})"
            )
        elif verb == "remove_custom_column":
            # metavar LABEL with no nargs: a plain string.
            label = args.remove_custom_column.strip()
            _reject_empty((label.lstrip("#"),), "--remove-custom-column")
            _check_column_label(label, "--remove-custom-column")

            def action(wdb):
                return wdb.delete_custom_column(label)

            label_text = f"delete custom column #{label.lstrip('#')}"
        elif verb == "saved_search_add":
            name, expression = args.saved_search_add
            _reject_empty((name, expression), "--saved-search-add")

            def action(wdb):
                return wdb.saved_search_add(name, expression)

            label_text = f"add saved search {name.strip()!r} -> {expression.strip()!r}"
        elif verb == "saved_search_delete":
            # metavar NAME with no nargs: argparse stores a plain string.
            name = args.saved_search_delete
            _reject_empty((name,), "--saved-search-delete")

            def action(wdb):
                return wdb.saved_search_delete(name)

            label_text = f"delete saved search {name.strip()!r}"
        elif verb == "saved_search_rename":
            old_name, new_name = args.saved_search_rename
            _reject_empty((old_name, new_name), "--saved-search-rename")

            def action(wdb):
                return wdb.saved_search_rename(old_name, new_name)

            label_text = (
                f"rename saved search {old_name.strip()!r} -> {new_name.strip()!r}"
            )
        elif verb.startswith("vl_"):
            change, needed = _vl_change(verb, args, db_path)
            action, label_text = change, change.label
        elif verb == "set_column_meta":
            label = args.set_column_meta.strip()
            _reject_empty((label.lstrip("#"),), "--set-column-meta")
            _check_column_label(label, "--set-column-meta")
            name = getattr(args, "meta_name", None)
            if name is not None and not name.strip() and not preview and not apply:
                # #318: a blank rename passed the plain dry run and died
                # only at the engine; refuse it here. --preview/--apply
                # keep the engine's own refusal (typed row / exit 1).
                raise _UsageError("--meta-name is blank.")
            editable_raw = getattr(args, "meta_editable", None)
            display_raw = getattr(args, "meta_display", None)
            if name is None and editable_raw is None and display_raw is None:
                raise _UsageError(
                    "--set-column-meta needs at least one of --meta-name, "
                    "--meta-editable, or --meta-display."
                )
            editable = None
            if editable_raw is not None:
                try:
                    editable = parse_cover_state(editable_raw)
                except ValueError as e:
                    # A bad modifier VALUE is usage (exit 2), not the
                    # engine-refusal class.
                    raise _UsageError(str(e)) from e
            display = None
            if display_raw is not None:
                import json as _json

                try:
                    display = _json.loads(display_raw)
                except _json.JSONDecodeError as e:
                    raise _UsageError(
                        f"--meta-display: not valid JSON ({e}); a display "
                        'dict such as \'{"enum_values": ["a", "b"]}\''
                    ) from None
                if not isinstance(display, dict):
                    raise _UsageError("--meta-display must be a JSON object.")

            def action(wdb):
                return wdb.set_custom_column_metadata(
                    label.lstrip("#"),
                    name=name,
                    editable=editable,
                    display=display,
                )

            bits = []
            if name is not None:
                bits.append(f"name={name!r}")
            if editable is not None:
                bits.append(f"editable={editable}")
            if display is not None:
                bits.append("display updated")
            label_text = (
                f"update column #{label.lstrip('#')} metadata ({'; '.join(bits)})"
            )
        elif verb == "user_category_add":
            raw_cat = args.user_category_add
            _reject_empty((raw_cat,), "--user-category-add")
            members_raw = getattr(args, "user_category_member", None) or []
            if not members_raw:
                raise _UsageError(
                    "--user-category-add needs at least one "
                    "--user-category-member 'SEARCH@LOCATION' (repeatable)."
                )
            cat_name = raw_cat.strip()
            members = []
            for raw in members_raw:
                if "@" not in raw:
                    raise _UsageError(
                        f"--user-category-member: {raw!r} needs a "
                        "'SEARCH@LOCATION' shape (the member stored as "
                        "[search expression, category])."
                    )
                expr, loc = raw.split("@", 1)
                if not expr.strip() or not loc.strip():
                    raise _UsageError(f"--user-category-member: blank part in {raw!r}.")
                members.append([expr.strip(), loc.strip()])

            with CalibreDB(db_path) as rdb:
                _cats_now = dict(rdb.get_preference("user_categories") or {})

            def action(wdb):
                cats = dict(_pref_state(wdb, "user_categories", _cats_now) or {})
                if cat_name in cats:
                    return False
                cats[cat_name] = members
                # The engine's typed writer validates the whole map
                # (name -> member lists) before anything lands.
                return wdb.set_preference("user_categories", cats)

            label_text = f"add user category {cat_name!r} ({len(members)} member(s))"
        elif verb == "user_category_remove":
            raw_cat = args.user_category_remove
            _reject_empty((raw_cat,), "--user-category-remove")
            cat_name = raw_cat.strip()

            with CalibreDB(db_path) as rdb:
                _cats_now = dict(rdb.get_preference("user_categories") or {})

            def action(wdb):
                cats = dict(_pref_state(wdb, "user_categories", _cats_now) or {})
                if cat_name not in cats:
                    raise ValueError(
                        f"no user category named {cat_name!r}; nothing to remove"
                    )
                del cats[cat_name]
                return wdb.set_preference("user_categories", cats)

            label_text = f"remove user category {cat_name!r}"
        elif verb == "grouped_term_add":
            term_name, locations_raw = args.grouped_term_add
            _reject_empty((term_name, locations_raw), "--grouped-term-add")
            term = term_name.strip()
            locations = [v.strip() for v in locations_raw.split(",") if v.strip()]
            if not locations:
                raise _UsageError(
                    "--grouped-term-add: a blank locations value is refused."
                )

            with CalibreDB(db_path) as rdb:
                _terms_now = dict(rdb.get_preference("grouped_search_terms") or {})

            def action(wdb):
                terms = dict(_pref_state(wdb, "grouped_search_terms", _terms_now) or {})
                if term in terms:
                    return False
                terms[term] = locations
                return wdb.set_preference("grouped_search_terms", terms)

            label_text = f"add grouped search term {term!r} -> {', '.join(locations)}"
        elif verb == "grouped_term_remove":
            term_name = args.grouped_term_remove
            _reject_empty((term_name,), "--grouped-term-remove")
            term = term_name.strip()

            with CalibreDB(db_path) as rdb:
                _terms_now = dict(rdb.get_preference("grouped_search_terms") or {})

            def action(wdb):
                terms = dict(_pref_state(wdb, "grouped_search_terms", _terms_now) or {})
                if term not in terms:
                    raise ValueError(
                        f"no grouped search term named {term!r}; nothing to remove"
                    )
                del terms[term]
                return wdb.set_preference("grouped_search_terms", terms)

            label_text = f"remove grouped search term {term!r}"
        elif verb == "hierarchy_add":
            category = _hierarchy_category(args.hierarchy_add, flag="--hierarchy-add")

            with CalibreDB(db_path) as rdb:
                _using_now, _seps_now = _hierarchy_state(rdb)

            def action(wdb):
                using = _pref_state(wdb, "categories_using_hierarchy", _using_now) or []
                if category in using:
                    return False
                return wdb.set_preference(
                    "categories_using_hierarchy", [*using, category]
                )

            label_text = f"treat {category!r} as a hierarchical category"
        elif verb == "hierarchy_remove":
            category = _hierarchy_category(
                args.hierarchy_remove, flag="--hierarchy-remove"
            )

            with CalibreDB(db_path) as rdb:
                _using_now, _seps_now = _hierarchy_state(rdb)

            def action(wdb):
                _using, _seps = (
                    _pref_state(wdb, "categories_using_hierarchy", _using_now) or [],
                    _pref_state(wdb, "categories_hierarchy_separators", _seps_now)
                    or {},
                )
                using, separators = list(_using), dict(_seps)
                if category not in using and category not in separators:
                    # The apply door refuses like its dry run does; the
                    # vl_delete precedent, never a silent already-so.
                    raise ValueError(
                        f"no hierarchical category named {category!r}; nothing to remove"
                    )
                changed = False
                if category in using:
                    changed = wdb.set_preference(
                        "categories_using_hierarchy",
                        [name for name in using if name != category],
                    )
                if category in separators:
                    del separators[category]
                    changed = (
                        wdb.set_preference(
                            "categories_hierarchy_separators", separators
                        )
                        or changed
                    )
                return changed

            label_text = f"stop treating {category!r} as a hierarchical category"
        elif verb == "hierarchy_separator":
            raw_category, raw_separator = args.hierarchy_separator
            category = _hierarchy_category(raw_category, flag="--hierarchy-separator")
            # Not stripped: the vocabulary's " / ", " > ", and " | "
            # spellings carry their own spaces.
            separator = raw_separator
            _check_separator(separator, "--hierarchy-separator")

            with CalibreDB(db_path) as rdb:
                _using_now, _seps_now = _hierarchy_state(rdb)

            def action(wdb):
                _using, _seps = (
                    _pref_state(wdb, "categories_using_hierarchy", _using_now) or [],
                    _pref_state(wdb, "categories_hierarchy_separators", _seps_now)
                    or {},
                )
                using, separators = list(_using), dict(_seps)
                changed = False
                if separator == DEFAULT_HIERARCHY_SEPARATOR:
                    # Calibre's reader drops a default-valued entry, so
                    # "." is the state of having no entry; store it that
                    # way and a repeat reads already-so.
                    if category in separators:
                        del separators[category]
                        changed = wdb.set_preference(
                            "categories_hierarchy_separators", separators
                        )
                elif separators.get(category) != separator:
                    separators[category] = separator
                    changed = wdb.set_preference(
                        "categories_hierarchy_separators", separators
                    )
                if category not in using:
                    # A separator only takes effect for a category Calibre
                    # treats as hierarchical, so the verb lists it too.
                    changed = (
                        wdb.set_preference(
                            "categories_using_hierarchy", [*using, category]
                        )
                        or changed
                    )
                return changed

            label_text = f"set the {category!r} hierarchy separator to {separator!r}"

        if not apply:
            if not quiet and not as_json:
                print(f"schema-write plan: {label_text}")
            db = CalibreDB(db_path)
            try:
                if verb.startswith("saved_search"):
                    searches = db.get_saved_searches()
                    names = sorted(searches)
                    if not quiet and not as_json:
                        print(
                            "Saved searches now: "
                            f"{', '.join(names) if names else '(none)'}."
                        )
                    if verb == "saved_search_delete" and name.strip() not in searches:
                        raise _UsageError(
                            f"no saved search named {name.strip()!r}; nothing to delete"
                        )
                    if verb == "saved_search_rename":
                        old_name, new_name = old_name.strip(), new_name.strip()
                        if old_name not in searches:
                            raise _UsageError(
                                f"no saved search named {old_name!r}; nothing to rename"
                            )
                        if new_name in searches and new_name != old_name:
                            raise _UsageError(
                                f"saved search {new_name!r} already exists; refusing to overwrite"
                            )
                elif verb.startswith("vl_"):
                    vls = db.get_virtual_libraries()
                    names = sorted(vls)
                    if not quiet and not as_json:
                        print(
                            "Virtual libraries now: "
                            f"{', '.join(names) if names else '(none)'}."
                        )
                    known = {fold_name(name) for name in vls}
                    for name in needed:
                        if fold_name(name) not in known:
                            done = {
                                "vl_delete": "delete",
                                "vl_rename": "rename",
                            }.get(verb, "change")
                            raise _UsageError(
                                f"no virtual library named {name!r}; nothing to {done}"
                            )
                    # A plain dry run refuses what the engine refuses at
                    # apply (#318); --preview reports the engine's refusal
                    # as its typed failed row instead.
                    if change.definition is not None and not preview:
                        vl_name, vl_expr, replace = change.definition
                        try:
                            db.compile_search(vl_expr)
                        except ParseException as e:
                            raise ValueError(
                                f"{'--' + verb.replace('_', '-')}: the expression "
                                f"does not compile: {e}"
                            ) from None
                        if vl_name.startswith("*"):
                            raise _UsageError(
                                f"--vl-add: virtual library names cannot "
                                f"start with '*', got {vl_name!r} (reserved "
                                "for the GUI's temporary libraries)"
                            )
                        if fold_name(vl_name) in known and not replace:
                            raise _UsageError(
                                f"virtual library {vl_name!r} already exists; "
                                "pass --vl-replace to overwrite it"
                            )
                    if verb == "vl_rename":
                        old_vl, new_vl = args.vl_rename
                        taken = fold_name(new_vl) in known
                        if taken and fold_name(new_vl) != fold_name(old_vl):
                            raise _UsageError(
                                f"virtual library {new_vl.strip()!r} already "
                                "exists; refusing to overwrite"
                            )
                elif verb.startswith("hierarchy_"):
                    using, separators = _hierarchy_state(db)
                    listed = ", ".join(
                        f"{name} ('{separators.get(name, '.')}')" for name in using
                    )
                    if not quiet and not as_json:
                        print(
                            f"Hierarchical categories now: {listed if using else '(none)'}."
                        )
                    if verb == "hierarchy_remove" and category not in (
                        using + list(separators)
                    ):
                        raise _UsageError(
                            f"no hierarchical category named {category!r}; "
                            "nothing to remove"
                        )
                    if (
                        verb == "hierarchy_add"
                        and category in using
                        and not quiet
                        and not as_json
                    ):
                        print(f"{category!r} is already hierarchical.")
                    if (
                        verb == "hierarchy_separator"
                        and category in using
                        and separators.get(category, ".") == separator
                        and not quiet
                        and not as_json
                    ):
                        print(f"{category!r} already uses {separator!r}.")
                elif verb == "user_category_add" or verb == "user_category_remove":
                    cats = db.get_preference("user_categories") or {}
                    names = sorted(cats)
                    if not quiet and not as_json:
                        print(
                            "User categories now: "
                            f"{', '.join(names) if names else '(none)'}."
                        )
                    if (
                        verb == "user_category_add"
                        and cat_name in cats
                        and not quiet
                        and not as_json
                    ):
                        print(f"{cat_name!r} already exists.")
                    if verb == "user_category_remove" and cat_name not in cats:
                        raise _UsageError(
                            f"no user category named {cat_name!r}; nothing to remove"
                        )
                elif verb == "grouped_term_add" or verb == "grouped_term_remove":
                    terms = db.get_preference("grouped_search_terms") or {}
                    names = sorted(terms)
                    if not quiet and not as_json:
                        print(
                            "Grouped search terms now: "
                            f"{', '.join(names) if names else '(none)'}."
                        )
                    if (
                        verb == "grouped_term_add"
                        and term in terms
                        and not quiet
                        and not as_json
                    ):
                        print(f"{term!r} already exists.")
                    if verb == "grouped_term_remove" and term not in terms:
                        raise _UsageError(
                            f"no grouped search term named {term!r}; nothing to remove"
                        )
                else:
                    # get_custom_columns is keyed by display NAME; the
                    # lookup here is by label, so scan the values.
                    key = label.lstrip("#")
                    col = next(
                        (
                            c
                            for c in db.get_custom_columns().values()
                            if str(c.get("label", "")).lower() == key.lower()
                        ),
                        None,
                    )
                    if col is not None:
                        if verb == "add_custom_column" and not preview:
                            # #318: plain dry-run parity with the engine's
                            # duplicate-label refusal at apply; --preview
                            # renders it as the typed failed row itself.
                            raise _UsageError(
                                f"a custom column named #{key} already "
                                "exists; refusing to add a duplicate"
                            )
                        if not quiet and not as_json:
                            print(
                                f"Column today: #{col.get('label')} "
                                f"{col.get('name')!r} ({col.get('datatype')}); "
                                "deletion FLAGS the column (mark_for_delete) and "
                                "Calibre purges the storage at its next start."
                            )
                    elif verb == "remove_custom_column":
                        raise _UsageError(
                            f"no custom column named #{key}; nothing to delete"
                        )
                    elif verb == "set_column_meta":
                        raise _UsageError(
                            f"no custom column named #{key}; nothing to update"
                        )
            finally:
                db.close()
            if preview:
                return _schema_preview_tail(args, db_path, verb, action)
            changes = change.describe() if change is not None else None
            if as_json:
                # #326: renderer-independent checks ran above; only the
                # output shape branches here, so the JSON dry run refuses
                # exactly what the text dry run refuses (#318 parity).
                print(
                    json.dumps(
                        {"plan": [{"verb": verb, "detail": label_text}]}
                        | ({"changes": changes} if change is not None else {}),
                        indent=2,
                        ensure_ascii=False,
                        default=str,
                    )
                )
                return 0
            if changes is not None and not quiet:
                print_changes(changes)
            if not quiet and not as_json:
                print(
                    "Dry run: nothing executed. --apply with --backup-dir "
                    "(outside the library, Calibre closed) runs it."
                    + (
                        " NOTE: a new column sets Calibre's "
                        "update_all_last_mod_dates_on_start, so the next Calibre "
                        "start refreshes every book's last_modified."
                        if verb == "add_custom_column"
                        else ""
                    )
                )
            return 0
        rc, backup = guards.preflight_write_rails(
            db_path,
            backup_dir=getattr(args, "backup_dir", None),
            require_backup=True,
            context_label="--apply",
            missing_backup_message=(
                "ERROR: --apply requires --backup-dir (outside the library): "
                "schema writes change library-wide settings."
            ),
        )
        if rc:
            return rc
        from cquarry.write import WritableCalibreDB

        if change is not None and change.direct is not None:
            change.describe()
        with WritableCalibreDB(db_path) as wdb:
            with wdb.batch():
                changed = action(wdb)
        status = "applied" if changed else "already-so"
        tail = ""
        if verb == "add_custom_column" and isinstance(changed, int):
            tail = f" as column number {changed}"
        if as_json:
            print(
                json.dumps(
                    {"verb": verb, "status": status, "detail": label_text + tail}
                    | (
                        {"changes": change.payload, "backup": backup}
                        if change is not None
                        else {}
                    ),
                    indent=2,
                    ensure_ascii=False,
                    default=str,
                )
            )
        elif not quiet:
            print(f"{status}: {label_text}{tail}.")
            if change is not None and changed:
                print_changes(change.payload)
                print(f"  backup: {backup}")
        return 0
    except _UsageError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    except ValueError as e:
        # cquarry's writer refusals: a rename onto an existing name, an
        # unknown old name, an unparsable payload. Validation class, exit 1.
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except ParseException as e:
        # The engine's upfront expression validation (the migrated
        # --vl-add; issue #186 slice D): a bad expression is the
        # validation class, exit 1, with the parser's cause.
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except sqlite3.OperationalError as e:
        print(guards.format_lock_error(e), file=sys.stderr)
        return 1
