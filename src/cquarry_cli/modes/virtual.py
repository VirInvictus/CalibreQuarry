"""Virtual-library reads: inspect one, report on several, compare two, export.

cquarry resolves the definitions and computes every membership
(``inspect_definitions``, ``analyze_membership``, ``export_definitions``);
this module selects, scopes and renders. Definitions are read without the
engine's regex guard, so a library Calibre accepts is never called invalid.
"""

import contextlib
import csv
import functools
import io
import shlex
import sys

from cquarry.db import CalibreDB
from cquarry.helpers import normalize_author_display
from cquarry.virtual_libraries import (
    VirtualLibraryError,
    analyze_membership,
    export_definitions,
    inspect_definitions,
)

from cquarry_cli.modes.common import emit_json
from cquarry_cli.output import open_output, validate_output_file
from cquarry_cli.style import C_DIM, C_HEADER, C_WARN, color

#: Pairs compared by default: every pair of 32 virtual libraries fits.
DEFAULT_MAX_PAIRS = 500
_TEXT_ROWS = 20
_RECENT = 10


def fold_name(name: str) -> str:
    """The spelling the engine compares virtual-library names by."""
    return name.strip().strip('"').strip().lower()


def vl_search(name: str) -> str:
    """The search expression that selects one virtual library."""
    escaped = "".join("\\" + ch if ch in '\\"()' else ch for ch in name)
    return f'vl:"{escaped}"'


def _scope(db):
    """The library behind a --restrict view, and the ids it allows."""
    return getattr(db, "origin", db), getattr(db, "restrict_ids", None)


def _resolve(vls, names) -> list[str]:
    known = {fold_name(name): name for name in vls}
    found = []
    for name in names:
        match = known.get(fold_name(name))
        if match is None:
            raise VirtualLibraryError(
                f"Unknown virtual library: {name!r}. "
                f"Available: {', '.join(sorted(vls)) or '(none)'}"
            )
        if match not in found:
            found.append(match)
    return found


def _analyze(db, names, **kwargs):
    origin, ids = _scope(db)
    return analyze_membership(
        origin,
        names,
        candidates=ids,
        max_wings=max(1, len(names)),
        safe_regex=False,
        **kwargs,
    )


def layout_state(db) -> tuple[list[str], set[str], str]:
    """Sidebar order, folded hidden names, and the folded startup name."""
    startup = db.get_preference("virtual_lib_on_startup")
    return (
        db.ordered_virtual_library_names(include_hidden=True),
        {fold_name(name) for name in db.get_vl_ui_state()["hidden"]},
        fold_name(startup) if isinstance(startup, str) else "",
    )


def _status(count, error) -> str:
    if error or count is None:
        return "invalid"
    return "valid" if count else "empty"


def _percent(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}%" if whole else "n/a"


def _text_to_file(show):
    """Send a report's text form to ``--output`` when one is given."""

    @functools.wraps(show)
    def run(db, names, *, fmt=None, output=None, **kwargs):
        if fmt is not None or not output:
            return show(db, names, fmt=fmt, output=output, **kwargs)
        # Written at the end, so a refusal leaves the old file alone.
        validate_output_file(output, db.db_path, create_parent=False)
        text = io.StringIO()
        with contextlib.redirect_stdout(text):
            code = show(db, names, **kwargs)
        if code == 0 or text.getvalue():
            with open_output(output, db.db_path) as (stream, _):
                stream.write(text.getvalue())
        return code

    return run


def _books(db, ids, limit=None, **order) -> list[dict]:
    return [
        {
            "id": row["id"],
            "title": row["title"],
            "authors": row["authors"] or [],
            "timestamp": row["timestamp"],
        }
        for row in db.list_books(ids=list(ids), limit=limit, **order)
    ]


def _print_books(rows, total) -> None:
    for row in rows:
        author = normalize_author_display(row["authors"]) if row["authors"] else "?"
        print(f"  #{row['id']}  {row['title']} by {author}")
    if total > len(rows):
        print(color(f"  ... {total - len(rows)} more", C_DIM))


def _refs(refs) -> list[dict]:
    return [{"kind": ref.kind, "name": ref.name} for ref in refs]


def _summary(rollup) -> dict | None:
    if rollup is None:
        return None
    return {
        "formats": dict(rollup.formats),
        "format_bytes": rollup.format_bytes,
        "tags": dict(rollup.tags),
        "authors": dict(rollup.authors),
        "series": dict(rollup.series),
        "additions_by_month": dict(rollup.additions_by_month),
        "findings": {key: len(ids) for key, ids in rollup.integrity},
    }


def _print_summary(summary, indent="  ") -> None:
    def top(counts, limit=5):
        ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        text = ", ".join(f"{name} ({count})" for name, count in ranked[:limit])
        more = len(ranked) - limit
        return (text or "none") + (f", {more} more" if more > 0 else "")

    months = sorted(summary["additions_by_month"].items(), reverse=True)[:6]
    findings = {key: n for key, n in summary["findings"].items() if n}
    for label, text in (
        ("Formats", top(summary["formats"])),
        ("Size", f"{summary['format_bytes'] / 1024**2:.1f} MiB"),
        ("Tags", top(summary["tags"])),
        ("Authors", top(summary["authors"])),
        ("Series", top(summary["series"])),
        ("Added", ", ".join(f"{month}: {n}" for month, n in months) or "none"),
        ("Findings", ", ".join(f"{k} {n}" for k, n in findings.items()) or "none"),
    ):
        print(f"{indent}{label + ':':<10}{text}")


def show_vl_info(
    db: CalibreDB,
    name: str,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
    summary: bool = False,
) -> int:
    """One virtual library: definition, references, members, recent additions."""
    vls = db.get_virtual_libraries()
    name = _resolve(vls, [name])[0]
    analysis = _analyze(db, [name], include_rollups=summary)
    wing = analysis.wings[0]
    status = next(
        item
        for item in inspect_definitions(_scope(db)[0], safe_regex=False)
        if item.reference.kind == "vl" and item.reference.name == name
    )
    error = wing.error or status.error
    order, hidden, startup = layout_state(db)
    ids = list(wing.book_ids or ())
    recent = _books(db, ids, _RECENT, sort="timestamp", descending=True) if ids else []
    payload = {
        "name": name,
        "expression": vls[name],
        "search": vl_search(name),
        "status": _status(wing.count, error),
        "error": error,
        "hidden": fold_name(name) in hidden,
        "startup": fold_name(name) == startup,
        "position": order.index(name) + 1,
        "references": _refs(status.direct),
        "transitive_references": _refs(status.transitive),
        "used_by": _refs(status.dependents),
        "missing": _refs(status.missing),
        "cycle": _refs(status.cycle),
        "book_count": wing.count,
        "scope_books": len(analysis.universe),
        "book_ids": ids if wing.book_ids is not None else None,
        "recent_additions": recent,
    }
    if summary:
        payload["summary"] = _summary(wing.rollup)
    code = 1 if error else 0
    if fmt == "json":
        emit_json(payload, output, db.db_path, quiet=quiet)
        return code

    marks = [m for m in ("hidden", "startup") if payload[m]]
    if not quiet:
        print(color(f"=== Virtual library: {name} ===", C_HEADER))
    print(f"  Definition: {vls[name]}")
    print(
        f"  Sidebar:    position {payload['position']} of {len(order)}"
        + (f", {', '.join(marks)}" if marks else "")
    )
    for label, key in (
        ("Uses", "references"),
        ("Used by", "used_by"),
        ("Missing", "missing"),
        ("Cycle", "cycle"),
    ):
        if payload[key]:
            refs = ", ".join(f"{r['kind']}:{r['name']}" for r in payload[key])
            print(f"  {label + ':':<12}{refs}")
    if error:
        print(color(f"  Invalid:    {error}", C_WARN))
        return code
    print(
        f"  Books:      {wing.count} of {len(analysis.universe)}"
        f" ({_percent(wing.count, len(analysis.universe))})"
    )
    if summary:
        _print_summary(payload["summary"])
    if recent:
        print(color("Recently added:", C_HEADER))
        _print_books(recent, wing.count)
    if not quiet:
        scope = shlex.quote(vl_search(name))
        print(color(f"\nScope any report with --restrict {scope}", C_DIM))
    return code


def _pair_row(pair) -> dict:
    shared, left, right = map(len, (pair.intersection, pair.left_only, pair.right_only))
    return {
        "left": pair.left,
        "right": pair.right,
        "shared": shared,
        "left_only": left,
        "right_only": right,
        "union": shared + left + right,
        "jaccard": pair.jaccard,
    }


def _relations(rows) -> tuple[list[dict], list[dict]]:
    """Identical pairs, and pairs where one holds the other. An empty library
    is inside every other one, so it's left out."""
    identical, contained = [], []
    for row in rows:
        if not row["shared"]:
            continue
        if not row["left_only"] and not row["right_only"]:
            identical.append({"names": [row["left"], row["right"]]})
        elif not row["left_only"]:
            contained.append({"inner": row["left"], "outer": row["right"]})
        elif not row["right_only"]:
            contained.append({"inner": row["right"], "outer": row["left"]})
    return identical, contained


def _group_search(members, selected) -> str:
    return " and ".join(
        ("" if name in members else "not ") + vl_search(name) for name in selected
    )


@_text_to_file
def show_vl_report(
    db: CalibreDB,
    names: list[str],
    *,
    exclude: list[str] | None = None,
    group: list[str] | None = None,
    max_pairs: int | None = None,
    summary: bool = False,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
) -> int:
    """Coverage, combinations and pairwise overlap of the chosen libraries.

    Returns 1 when a chosen definition is invalid: the counts that need
    every definition are then absent rather than wrong.
    """
    vls = db.get_virtual_libraries()
    excluded = _resolve(vls, exclude or [])
    selected = _resolve(vls, names) if names else sorted(vls)
    selected = [name for name in selected if name not in excluded]
    limit = DEFAULT_MAX_PAIRS if max_pairs is None else max_pairs
    pairs_total = len(selected) * (len(selected) - 1) // 2
    with_pairs = group is None and pairs_total <= limit
    analysis = _analyze(
        db,
        selected,
        max_pairs=pairs_total if with_pairs else 0,
        include_rollups=summary and group is None,
    )
    invalid = [wing for wing in analysis.wings if wing.error]
    if group is not None:
        return _show_group(db, analysis, selected, group, invalid, quiet, fmt, output)

    scope = len(analysis.universe)
    histogram = dict(analysis.histogram or ())
    multiple = sum(books for count, books in histogram.items() if count > 1)
    pairs = [_pair_row(pair) for pair in analysis.pairs] if with_pairs else None
    identical, contained = _relations(pairs) if with_pairs else (None, None)
    complete = analysis.complete
    wings = []
    for wing in analysis.wings:
        entry = {
            "name": wing.name,
            "expression": vls[wing.name],
            "status": _status(wing.count, wing.error),
            "error": wing.error,
            "book_count": wing.count,
            "fraction": wing.fraction,
            "exclusive_count": len(wing.exclusive_ids) if complete else None,
            "book_ids": list(wing.book_ids) if wing.book_ids is not None else None,
        }
        if summary:
            entry["summary"] = _summary(wing.rollup)
        wings.append(entry)
    groups = (
        [
            {
                "names": list(item.names),
                "book_count": len(item.book_ids),
                "book_ids": list(item.book_ids),
            }
            for item in analysis.groups
        ]
        if complete
        else None
    )
    code = 0 if complete else 1

    if fmt == "json":
        payload = {
            "schema_version": 1,
            "complete": complete,
            "scope_books": scope,
            "library_books": _scope(db)[0].count_books(),
            "selected": selected,
            "excluded": excluded,
            "coverage": {
                "covered": len(analysis.covered_ids),
                "fraction": analysis.coverage,
                "lower_bound": not complete,
                "unassigned": histogram.get(0, 0) if complete else None,
                "exactly_one": histogram.get(1, 0) if complete else None,
                "multiple": multiple if complete else None,
            },
            "unassigned_ids": list(analysis.unassigned_ids) if complete else None,
            "wings": wings,
            "groups": groups,
            "pairs": pairs,
            "pairs_total": pairs_total,
            "pairs_limit": limit,
            "identical": identical,
            "contained": contained,
        }
        emit_json(payload, output, db.db_path, quiet=quiet)
        return code
    if fmt == "csv":
        columns = ("name", "status", "book_count", "fraction", "exclusive_count")
        with open_output(output, db.db_path) as (stream, _):
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow((*columns, "scope_books", "error"))
            for entry in wings:
                writer.writerow([*(entry[c] for c in columns), scope, entry["error"]])
        if invalid:
            _warn_invalid(invalid)
        return code

    if not vls:
        print("No virtual libraries defined.")
        return 0
    if not quiet:
        print(color(f"=== Virtual libraries: {len(selected)} selected ===", C_HEADER))
        library = _scope(db)[0].count_books()
        print(
            f"  Scope: {scope} of {library} books, limited by --restrict"
            if _scope(db)[1] is not None
            else f"  Scope: the whole library, {scope} books"
        )
        if excluded:
            print(f"  Left out: {', '.join(excluded)}")
        print()
    covered = len(analysis.covered_ids)
    print(
        f"  Covered: {'' if complete else 'at least '}{covered}"
        f" ({_percent(covered, scope)})"
    )
    if complete:
        print(f"  In none: {histogram.get(0, 0)}")
        print(f"  In exactly one: {histogram.get(1, 0)}")
        print(f"  In several: {multiple}")
    else:
        print("  In none, in exactly one, in several: unknown, see Invalid below")
    print()
    width = max((len(entry["name"]) for entry in wings), default=4)
    print(color(f"  {'Name':<{width}}  Books  Share of scope  Only here", C_HEADER))
    for entry in wings:
        if entry["status"] == "invalid":
            print(f"  {entry['name']:<{width}}  invalid")
            continue
        only = entry["exclusive_count"] if complete else "?"
        print(
            f"  {entry['name']:<{width}}  {entry['book_count']:>5}"
            f"  {_percent(entry['book_count'], scope):>14}  {only:>9}"
        )
        if summary:
            _print_summary(entry["summary"], indent=" " * 6)
    if invalid:
        print(color("\nInvalid:", C_WARN))
        for wing in invalid:
            print(f"  {wing.name}: {wing.error}")
    if with_pairs:
        if identical or contained:
            print()
        for row in identical:
            print(f"  Same books: {' and '.join(row['names'])}")
        for row in contained:
            print(f"  {row['inner']} is entirely inside {row['outer']}")
        _print_pairs([row for row in pairs if row["shared"]])
    elif pairs_total:
        print(
            f"\n  Pairs not compared: {pairs_total} is over the limit of {limit}."
            f" Use --vl-max-pairs {pairs_total}, or choose fewer."
        )
    if complete:
        shared = sorted(
            (item for item in groups if len(item["names"]) > 1),
            key=lambda item: (-item["book_count"], item["names"]),
        )
        if shared:
            print(
                color("\nExact combinations (books in these and no other):", C_HEADER)
            )
            for item in shared[:_TEXT_ROWS]:
                print(f"  {item['book_count']:>5}  {' + '.join(item['names'])}")
            _print_more(len(shared))
    return code


def _print_more(total: int) -> None:
    if total > _TEXT_ROWS:
        print(color(f"  ... {total - _TEXT_ROWS} more in --format json", C_DIM))


def _print_pairs(rows) -> None:
    if not rows:
        return
    rows = sorted(rows, key=lambda r: (-r["shared"], r["left"], r["right"]))
    print(color("\nPairs that share books:", C_HEADER))
    for row in rows[:_TEXT_ROWS]:
        left = _percent(row["shared"], row["shared"] + row["left_only"])
        right = _percent(row["shared"], row["shared"] + row["right_only"])
        print(
            f"  {row['shared']:>5}  {row['left']} / {row['right']}: {left} of the"
            f" first, {right} of the second, {_percent(row['shared'], row['union'])}"
            " of both together"
        )
    _print_more(len(rows))


def _warn_invalid(invalid) -> None:
    for wing in invalid:
        print(f"ERROR: virtual library {wing.name!r}: {wing.error}", file=sys.stderr)


def _show_group(db, analysis, selected, names, invalid, quiet, fmt, output) -> int:
    members = _resolve(selected, names)
    if not analysis.complete:
        _warn_invalid(invalid)
        print("ERROR: exact combinations need every definition.", file=sys.stderr)
        return 1
    ids = next(
        (list(g.book_ids) for g in analysis.groups if set(g.names) == set(members)), []
    )
    search = _group_search(members, selected)
    if fmt == "json":
        payload = {
            "names": members,
            "selected": selected,
            "search": search,
            "book_count": len(ids),
            "book_ids": ids,
        }
        emit_json(payload, output, db.db_path, quiet=quiet)
        return 0
    rows = _books(db, ids) if ids else []
    if fmt == "csv":
        with open_output(output, db.db_path) as (stream, _):
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(("id", "title", "authors"))
            for row in rows:
                writer.writerow((row["id"], row["title"], " & ".join(row["authors"])))
        return 0
    if not quiet:
        label = " + ".join(members) if members else "none of the selection"
        print(color(f"=== Only in {label}: {len(ids)} books ===", C_HEADER))
    _print_books(rows, len(ids))
    if not quiet:
        print(color(f"\nSearch: {search}", C_DIM))
    return 0


@_text_to_file
def show_vl_compare(
    db: CalibreDB,
    names: list[str],
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
) -> int:
    """The books two virtual libraries share, and those only one holds."""
    selected = _resolve(db.get_virtual_libraries(), names)
    if len(selected) != 2:
        print("ERROR: --vl-compare needs two different libraries.", file=sys.stderr)
        return 2
    analysis = _analyze(db, selected, max_pairs=1)
    invalid = [wing for wing in analysis.wings if wing.error]
    if invalid:
        _warn_invalid(invalid)
        return 1
    pair = analysis.pairs[0]
    left, right = (vl_search(name) for name in selected)
    regions = (
        ("both", pair.intersection, f"{left} and {right}"),
        ("left_only", pair.left_only, f"{left} and not {right}"),
        ("right_only", pair.right_only, f"{right} and not {left}"),
    )
    if fmt == "json":
        payload = _pair_row(pair) | {
            "scope_books": len(analysis.universe),
            "book_ids": {key: list(ids) for key, ids, _ in regions},
            "searches": {key: search for key, _, search in regions},
        }
        emit_json(payload, output, db.db_path, quiet=quiet)
        return 0
    if fmt == "csv":
        with open_output(output, db.db_path) as (stream, _):
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(("id", "region"))
            for key, ids, _ in regions:
                writer.writerows((book_id, key) for book_id in ids)
        return 0
    row = _pair_row(pair)
    if not quiet:
        print(color(f"=== {pair.left} compared with {pair.right} ===", C_HEADER))
    print(f"  {pair.left}: {analysis.wings[0].count} books")
    print(f"  {pair.right}: {analysis.wings[1].count} books")
    print(
        f"  Together: {row['union']} books, {row['shared']} shared"
        f" ({_percent(row['shared'], row['union'])})"
    )
    for (_, ids, _), label in zip(
        regions, ("In both", f"Only in {pair.left}", f"Only in {pair.right}")
    ):
        print(color(f"\n{label} ({len(ids)}):", C_HEADER))
        if ids:
            _print_books(_books(db, ids, _RECENT), len(ids))
    return 0


def export_vls(db: CalibreDB, output: str | None, *, quiet: bool = False) -> int:
    """Definitions and sidebar layout, in the form --vl-import reads."""
    payload = export_definitions(db, include_layout=True).to_dict()
    count = len(payload["definitions"])
    emit_json(
        payload,
        output,
        db.db_path,
        quiet=quiet,
        status=f"Exported {count} virtual libraries to {{dest}}" if output else None,
    )
    return 0
