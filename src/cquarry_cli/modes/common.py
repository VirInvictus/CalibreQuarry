"""Shared read-mode helpers: JSON emission and custom/plugin data loaders.

Centralizes the ``open_output`` + ``json.dump`` + stderr-when-stdout status
pattern and the custom-column / plugin-data map loaders previously duplicated
across ``modes/catalog.py``, ``modes/export.py``, ``modes/display.py``,
``modes/detail.py``, ``modes/audit.py``, and ``modes/fts.py``.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from typing import Any

from cquarry.db import CalibreDB

from cquarry_cli.output import open_output


def emit_json(
    payload: Any,
    output: str | None,
    db_path: str | None,
    *,
    quiet: bool = False,
    status: str | None = None,
    indent: int | None = 2,
    ensure_ascii: bool = False,
    separators: tuple[str, str] | None = None,
    default=str,
) -> str | None:
    """Write ``payload`` as JSON through :func:`open_output`.

    When ``status`` is provided and ``not quiet``, formats ``status`` with
    ``dest=(out_path or "stdout")`` and writes it to ``sys.stdout`` when
    emitting to a file or ``sys.stderr`` when emitting to stdout (so piped
    JSON consumers never see trailing status text on stdout).

    Returns the resolved output file path, or ``None`` when written to stdout.
    """
    kwargs: dict[str, Any] = {
        "indent": indent,
        "ensure_ascii": ensure_ascii,
        "default": default,
    }
    if separators is not None:
        kwargs["separators"] = separators
    with open_output(output, db_path) as (stream, out_path):
        json.dump(payload, stream, **kwargs)
        stream.write("\n")
    if status and not quiet:
        dest = out_path or "stdout"
        print(
            status.format(dest=dest),
            file=sys.stdout if out_path else sys.stderr,
        )
    return out_path


def load_custom_map(db: CalibreDB, show_custom: str | None) -> dict | None:
    """Load a custom column map, or ``{}`` when omitted.

    Prints an error to ``sys.stderr`` and returns ``None`` when the column
    does not exist or cannot be loaded.
    """
    if not show_custom:
        return {}
    try:
        return db.load_custom_column(show_custom)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return None


def normalize_custom_columns(show_custom: str | Sequence[str] | None) -> list[str]:
    """The ``--show-custom`` columns in flag order.

    ``--show-custom`` is repeatable since issue #239 (the single-string
    argparse default silently kept only the last flag); a plain string is
    the one-column spelling older callers still pass.
    """
    if show_custom is None:
        return []
    items = [show_custom] if isinstance(show_custom, str) else list(show_custom)
    columns: list[str] = []
    for item in items:
        raw = str(item)
        name = raw.strip() or raw
        # "" is the omitted spelling (the TUI passes it for a cancelled
        # prompt). A whitespace-only name is kept as given, so the loader
        # refuses it with exit 1 as the single-flag loader did, never a
        # silent read without the column.
        if raw and name not in columns:
            columns.append(name)
    return columns


def load_custom_maps(db: CalibreDB, columns: Sequence[str]) -> dict[str, dict] | None:
    """Load every requested custom column: ``{column: {book_id: value}}``.

    Prints the first failure to ``sys.stderr`` and returns ``None``, the
    single-column loader's contract.
    """
    maps: dict[str, dict] = {}
    for column in columns:
        try:
            maps[column] = db.load_custom_column(column)
        except ValueError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return None
    return maps


def format_gap_runs(runs: list[tuple[int, int]]) -> str:
    """The engine's missing-index runs as display text: ``2-9, 15``
    (single indices stay bare; the compact form
    ``detect_series_gap_runs`` carries, with no 1000-entry cap)."""
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


def custom_segments(
    custom_maps: dict[str, dict], columns: Sequence[str], book_id: int
) -> str:
    """One book's ``<column: value>`` segments, in column order (the
    catalog, search, and AI listing shape)."""
    parts: list[str] = []
    for column in columns:
        val = (custom_maps.get(column) or {}).get(book_id)
        if isinstance(val, list):
            # cquarry 1.16 native lists; listings use the historical
            # comma form.
            val = ", ".join(str(v) for v in val)
        if val:
            parts.append(f" <{column}: {val}>")
    return "".join(parts)


def load_plugin_map(db: CalibreDB, plugin_data: str | None) -> dict[int, str]:
    """Load ``{book_id: val}`` from ``books_plugin_data`` for ``plugin_data``."""
    if not plugin_data:
        return {}
    return {
        row["book"]: row["val"]
        for row in db.get_plugin_data(name=plugin_data)
        if row.get("val")
    }


def series_index_value(index: int | float | None) -> int | float | None:
    """Use whole numbers for integral series positions."""
    return int(index) if index is not None and float(index).is_integer() else index
