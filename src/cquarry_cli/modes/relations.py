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
        uuid_row = db.conn.execute(
            "SELECT uuid FROM books WHERE id = ?", (book_id,)
        ).fetchone()
        if uuid_row is None or not uuid_row["uuid"]:
            print(f"error: book {book_id} has no catalogued UUID.", file=sys.stderr)
            return 2
        payload["book_id"] = book_id
        payload["book_uuid"] = uuid_row["uuid"]
        if present:
            with RelationStore(str(Path(db.db_path).parent)) as store:
                payload["dossier"] = store.dossier(uuid_row["uuid"])
        else:
            payload["dossier"] = None
    elif present:
        with RelationStore(str(Path(db.db_path).parent)) as store:
            payload["identity"] = store.store_identity()
            payload["graph"] = store.graph()
    else:
        payload["identity"] = None
        payload["graph"] = None
    payload = _jsonable(payload)
    if fmt == "json":
        emit_json(payload, output, db.db_path)
        return 0
    # Text: the bounded human view.
    if not present:
        print(
            f"relations: no catalogue sidecar at {sidecar} (opt-in; "
            "write reviewed relationships with cquarry's own verbs)"
        )
        return 0
    graph = payload.get("graph") or {}
    counts = graph.get("counts") or {}
    print(
        f"relations: {counts.get('entities', '?')} entities, "
        f"{counts.get('relationships', '?')} relationships, "
        f"{counts.get('candidates', '?')} candidates "
        f"({counts.get('bindings', '?')} bindings)"
    )
    if payload.get("dossier") is not None:
        dossier = payload["dossier"]
        coverage = dossier.get("coverage") or {}
        print(
            f"book {payload['book_id']} ({payload['book_uuid'][:12]}...): "
            f"{coverage.get('entities_bound', 0)} bound entit(ies), "
            f"{coverage.get('relationships_within_one_hop', 0)} relationship(s), "
            f"{coverage.get('candidates_touching', 0)} candidate(s)"
        )
        for entity in dossier.get("entities") or []:
            print(f"  {entity['entity_id']}: {entity['level']}")
    elif graph:
        for entity in (graph.get("entities") or [])[:20]:
            print(f"  {entity['entity_id']}: {entity['level']}")
    return 0
