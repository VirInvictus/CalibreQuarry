"""``--search QUERY --summarize``: what the matched books agree on (#513).

One entry per field: the value every book shares, or how many different values
there are, and how many books have none.
"""

from __future__ import annotations

import math
import sys
from collections import Counter
from collections.abc import Callable

from cquarry.db import CalibreDB
from cquarry.helpers import (
    SENTINEL_DATE_PREFIXES,
    normalize_rating,
    unpipe_author,
)

from cquarry_cli.modes.common import (
    emit_json,
    load_custom_maps,
    normalize_custom_columns,
)
from cquarry_cli.output import open_output
from cquarry_cli.restrict import evaluate_search
from cquarry_cli.style import C_HEADER, C_TITLE, color

#: How many of a mixed field's values are listed, commonest first.
TOP_VALUES = 5
_TEXT_WIDTH = 60


def _day(value) -> str | None:
    text = str(value or "")
    return None if text.startswith(SENTINEL_DATE_PREFIXES) else text[:10] or None


#: Each built-in field, how a book row gives its value, and whether the field
#: is a quantity, which has a lowest and a highest value.
_FIELDS: dict[str, tuple[Callable[[dict], object], bool]] = {
    "authors": (
        lambda b: [unpipe_author(a) for a in (b["authors"] or [])],
        False,
    ),
    "series": (lambda b: b["series"], False),
    "publisher": (lambda b: b["publisher"], False),
    "languages": (lambda b: b["languages"], False),
    "tags": (lambda b: b["tags"], False),
    "formats": (lambda b: b["formats"], False),
    "pubdate": (lambda b: _day(b["pubdate"]), True),
    "rating": (lambda b: normalize_rating(b["rating"]), True),
    "pages": (lambda b: b.get("pages") or None, True),
    "has_cover": (lambda b: bool(b["has_cover"]), False),
}

#: The other options that decide what --search prints, or which matches.
_REPLACED = (
    ("count_only", "--count"),
    ("ids_only", "--ids-only"),
    ("fields", "--fields"),
    ("sort_by", "--sort-by"),
    ("desc", "--desc"),
    ("limit", "--limit"),
    ("offset", "--offset"),
    ("show_id", "--show-id"),
    ("show_tags", "--show-tags"),
    ("show_author_details", "--show-author-details"),
    ("plugin_data", "--plugin-data"),
)


def conflict(args) -> str | None:
    """Why these arguments can't go with --summarize, or None."""
    for dest, flag in _REPLACED:
        value = getattr(args, dest, None)
        # Checked by identity, not set membership (#531): 0 == False, so
        # `value not in (None, False, [])` waved --limit 0 through as a
        # default. --offset 0 IS the parser's default; --limit 0 is a
        # real choice and conflicts like any other window.
        if value is None or value is False or value == []:
            continue
        if dest == "offset" and value == 0:
            continue
        return f"--summarize covers every match, so leave out {flag}."
    if args.format not in (None, "json"):
        return "--summarize supports --format json only."
    return None


def _empty(value) -> bool:
    # A NaN from a float column is a missing value (#531): it must not
    # reach min/max (order-dependent) or the JSON payload (invalid JSON).
    if isinstance(value, float) and not math.isfinite(value):
        return True
    return value is None or value == "" or value == []


def summarize_field(values: list, *, ranged: bool = False) -> dict:
    """What a list of one field's values, one per book, have in common."""
    present = [value for value in values if not _empty(value)]
    entry: dict = {"books": len(present), "missing": len(values) - len(present)}
    if not present:
        return {"state": "empty", **entry}
    # A list is one value here: books that share some of their tags differ.
    whole = {tuple(v) if isinstance(v, list) else v for v in present}
    if len(whole) == 1:
        return {"state": "uniform", **entry, "value": present[0]}
    counts = Counter(
        item
        for value in present
        for item in (dict.fromkeys(value) if isinstance(value, list) else (value,))
    )
    entry["distinct"] = len(counts)
    if ranged:
        entry["min"], entry["max"] = min(present), max(present)
    top = sorted(counts.items(), key=lambda pair: (-pair[1], str(pair[0])))
    entry["top"] = [
        {"value": value, "books": books} for value, books in top[:TOP_VALUES]
    ]
    return {"state": "mixed", **entry}


def _text(value) -> str:
    if isinstance(value, list):
        return ", ".join(_text(item) for item in value)
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:g}"
    text = " ".join(str(value).split())
    return text if len(text) <= _TEXT_WIDTH else text[: _TEXT_WIDTH - 3] + "..."


def _line(entry: dict, total: int) -> str:
    if entry["state"] == "empty":
        return "(none)"
    if entry["state"] == "uniform":
        text = _text(entry["value"])
    elif "min" in entry:
        text = (
            f"[various] ({entry['distinct']} distinct) "
            f"{_text(entry['min'])} to {_text(entry['max'])}"
        )
    else:
        listed = ", ".join(f"{_text(t['value'])} ({t['books']})" for t in entry["top"])
        more = ", ..." if entry["distinct"] > len(entry["top"]) else ""
        text = f"[various] ({entry['distinct']} distinct) {listed}{more}"
    if entry["missing"]:
        text += f" [missing: {entry['missing']}/{total}]"
    return text


def _custom_fields(db: CalibreDB, show_custom) -> dict[str, tuple[dict, bool]] | None:
    columns = normalize_custom_columns(show_custom)
    maps = load_custom_maps(db, columns)
    if maps is None:
        return None
    found = {}
    for column in columns:
        meta = db.find_custom_column(column)
        values, kind = maps[column], meta["datatype"]
        if kind == "datetime":
            values = {book: _day(value) for book, value in values.items()}
        elif kind == "bool":
            values = {
                book: None if value is None else bool(value)
                for book, value in values.items()
            }
        elif kind == "rating":
            values = {book: normalize_rating(value) for book, value in values.items()}
        ranged = kind in ("int", "float", "rating", "datetime")
        found[f"#{meta['label']}"] = (values, ranged)
    return found


def show_summary(
    db: CalibreDB,
    query: str,
    *,
    show_custom=None,
    fmt: str | None = None,
    output: str | None = None,
    quiet: bool = False,
) -> int:
    from cquarry.search import ParseException

    try:
        ids = evaluate_search(db, query)
    except ParseException as e:
        print(f"ERROR: could not parse the search query: {e}", file=sys.stderr)
        return 1
    custom = _custom_fields(db, show_custom)
    if custom is None:
        return 1
    books = [b for b in db.get_all_books() if b["id"] in ids]
    fields = {}
    if books:
        fields = {
            name: summarize_field([read(b) for b in books], ranged=ranged)
            for name, (read, ranged) in _FIELDS.items()
        }
        for name, (values, ranged) in custom.items():
            fields[name] = summarize_field(
                [values.get(b["id"]) for b in books], ranged=ranged
            )
    if fmt == "json":
        payload = {"query": query, "books": len(books), "fields": fields}
        emit_json(payload, output, db.db_path, quiet=quiet)
        return 0
    if not books and not output:
        if not quiet:
            print(f"No books matched the query: '{query}'.", file=sys.stderr)
        return 0
    width = max(map(len, fields), default=0)
    with open_output(output, db.db_path) as (stream, out_path):
        styled = out_path is None
        if not quiet:
            header = f"=== Summary for {query!r} ({len(books)} books) ==="
            stream.write((color(header, C_TITLE) if styled else header) + "\n\n")
        for name, entry in fields.items():
            label = name.ljust(width)
            stream.write(
                f"{color(label, C_HEADER) if styled else label}  "
                f"{_line(entry, len(books))}\n"
            )
    if not quiet and out_path:
        print(f"Exported the summary to: {out_path}")
    return 0
