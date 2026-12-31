"""The read-only bibliographic relationship view (#388 consumer, v5.24.0).

`cquarry --relations` projects cquarry's opt-in relationship catalogue
(the v3.10.0 engine's sidecar) through CalibreQuarry's machine surface:
the store identity and coverage, the bounded graph, and per-book
dossiers. Read-only like every other mode -- the catalogue's writers
are cquarry's own reviewed verbs, and nothing here normalizes, merges,
or deletes. A missing sidecar is an explicit empty answer (the flag
and the coverage both say `absent`), never a crash and never a
fabricated graph.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path
from typing import Any

from cquarry.db import CalibreDB
from cquarry.relations import RelationStore, sidecar_path

from cquarry_cli.modes.common import emit_json


def _jsonable(value: Any) -> Any:
    """Dataclass records and their containers as JSON-compatible data."""
    if hasattr(value, "__dataclass_fields__"):
        return {k: _jsonable(v) for k, v in value.__dict__.items()}
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def show_relations(
    db: CalibreDB,
    *,
    fmt: str | None = None,
    output: str | None = None,
    book_id: int | None = None,
    quiet: bool = False,
) -> int:
    """Project the relationship catalogue read-only, worst-case absent."""
    sidecar = sidecar_path(Path(db.db_path).parent)
    present = sidecar.is_file()
    payload: dict[str, Any] = {
        "tool": "calibrequarry",
        "mode": "relations",
        "sidecar": {"path": str(sidecar), "present": present},
        "notes": [
            "read-only: reviewed relationships are written by cquarry's "
            "own verbs, never here",
            "absence from the catalogue means no claim exists -- it "
            "never means books are unrelated",
        ],
    }
    if book_id is not None:
        book = db.get_book(book_id)
        if book is None:
            print(f"ERROR: book {book_id} is not in this library.", file=sys.stderr)
            return 2
        if not book["uuid"]:
            print(f"ERROR: book {book_id} has no catalogued UUID.", file=sys.stderr)
            return 2
        payload["book_id"] = book_id
        payload["book_uuid"] = book["uuid"]
        payload["dossier"] = None
    else:
        payload["identity"] = None
        payload["graph"] = None
    if present:
        try:
            with RelationStore(str(Path(db.db_path).parent)) as store:
                if book_id is not None:
                    payload["dossier"] = store.dossier(payload["book_uuid"])
                else:
                    payload["identity"] = store.store_identity()
                    payload["graph"] = store.graph()
        except (OSError, ValueError, sqlite3.Error) as e:
            print(f"ERROR: could not read {sidecar}: {e}", file=sys.stderr)
            return 1
    payload = _jsonable(payload)
    if fmt == "json":
        emit_json(payload, output, db.db_path)
        return 0
    # Text: the bounded human view.
    if not present:
        if not quiet:
            print(
                f"relations: no catalogue sidecar at {sidecar} (opt-in; "
                "write reviewed relationships with cquarry's own verbs)"
            )
        return 0
    if payload.get("dossier") is not None:
        dossier = payload["dossier"]
        coverage = dossier.get("coverage") or {}
        if not quiet:
            print(
                f"book {payload['book_id']} ({payload['book_uuid'][:12]}...): "
                f"{coverage.get('entities_bound', 0)} bound entit(ies), "
                f"{coverage.get('relationships_within_one_hop', 0)} relationship(s), "
                f"{coverage.get('candidates_touching', 0)} candidate(s)"
            )
        for entity in dossier.get("entities") or []:
            print(f"  {entity['entity_id']}: {entity['level']}")
    else:
        graph = payload["graph"]
        counts = graph["counts"]
        if not quiet:
            print(
                f"relations: {counts['entities']} entities, "
                f"{counts['relationships']} relationships, "
                f"{counts['candidates']} candidates "
                f"({counts['bindings']} bindings)"
            )
        for entity in (graph.get("entities") or [])[:20]:
            print(f"  {entity['entity_id']}: {entity['level']}")
    return 0
