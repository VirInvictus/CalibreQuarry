"""Shared plumbing for the db_ops domain modules (#327): the read-only
connection helper the maintain, refresh-sizes, and annotations/notes
verbs all open."""

from __future__ import annotations

import json

from pathlib import Path


def _readonly_connect(path: str):
    """A read-only SQLite connection over an encoded file URI (#266).

    A raw ``f"file:{path}?mode=ro"`` treats ordinary filename punctuation
    as URI syntax: ``#`` starts a fragment and ``%`` starts an escape, so
    the maintenance dry runs silently opened a different (empty)
    database for a library under ``Shelf #2``. ``Path.as_uri()`` is the
    encoding the sidecar backup already uses (``backups._backup_sidecar``).
    """
    import sqlite3 as _sqlite3

    return _sqlite3.connect(Path(path).absolute().as_uri() + "?mode=ro", uri=True)


def _parse_csv_ids(raw: str, flag: str) -> list[int]:
    ids: list[int] = []
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            ids.append(int(part))
        except ValueError:
            raise ValueError(f"{flag} expects integer book ids, got {part!r}") from None
    if not ids:
        raise ValueError(f"{flag} requires at least one book id")
    return list(dict.fromkeys(ids))


def emit_verb_json(payload: dict, *, indent: int = 2) -> None:
    """The run verbs' JSON emitter (#326): one place so stdout never
    mixes plain text with a JSON payload (the #307 contract)."""
    print(json.dumps(payload, indent=indent, ensure_ascii=False, default=str))


def verb_format(args) -> str | None:
    """The verb's --format value (None when unset or non-JSON): the run
    verbs accept only json, matching common_p's choices."""
    fmt = getattr(args, "format", None)
    return "json" if fmt == "json" else None
