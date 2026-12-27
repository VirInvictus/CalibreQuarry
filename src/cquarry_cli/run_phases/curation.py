"""Curation plans for phase 3 (#378): decide, preview, then apply a batch.

``run phase3 --export-plan`` writes the imported books' current values.
In the exported file each book gets explicit decisions (``set``, ``clear``,
``keep`` or ``defer``), and ``rest`` settles every field that has none.
``run phase3 --plan`` checks the file against the import receipt and the
library and previews it. ``--apply --expect ID`` runs exactly that preview,
then the mechanical stages, and records every decision in the receipt.
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from cquarry.helpers import SENTINEL_DATE_PREFIXES

from cquarry_cli import acquisition, manifest, writeops
from cquarry_cli.db_ops_common import emit_verb_json, verb_format
from cquarry_cli.intake.common import is_placeholder_isbn10
from cquarry_cli.run_edit import _EDITABLE_FIELDS, _validate, build_actions
from cquarry_cli.run_editplan import (
    PlanError,
    _check_values,
    _listed,
    _load,
    _preview,
)

SCHEMA = "curation-plan/1"
ACTIONS = ("set", "clear", "keep", "defer")

_KEYS = {"schema", "approval", "library", "columns", "original", "books"}
_BOOK_KEYS = {"title", "decisions", "rest"}
_FIELDS = (*_EDITABLE_FIELDS, "comments", "identifiers", "cover")
_REQUIRED = ("title", "authors", "series_index")

#: The catalogue fields each decision may change; anything else fails the
#: receipt's evidence check and rolls the batch back.
_CATALOGUE = {
    "title": ("book.title", "book.sort", "book.path", "formats"),
    "authors": ("authors", "book.author_sort", "book.path", "formats"),
    "publisher": ("publishers",),
    "pubdate": ("book.pubdate",),
    "series": ("series", "book.series_index"),
    "series_index": ("book.series_index",),
    "tags": ("tags",),
    "languages": ("languages",),
    "comments": ("comments",),
    "identifiers": ("identifiers",),
    "cover": ("book.has_cover",),
}


@dataclass
class Curation:
    """A plan that was checked against the receipt and the library."""

    rows: list[dict]
    actions: list[tuple]
    allowed: dict[int, frozenset[str]]
    original: dict[int, dict]
    columns: dict[str, str]
    covers: dict[int, dict | None]
    preview: dict = field(default_factory=dict)
    plan_id: str = ""
    statuses: dict[tuple[int, str], str] = field(default_factory=dict)
    observed: dict[tuple[int, str], object] = field(default_factory=dict)
    report: dict = field(default_factory=dict)

    def batch_actions(self) -> list[tuple]:
        """The actions for the write batch, each recording its outcome."""

        def recorded(book_id, fields, action):
            def run(wdb):
                rc, status = action(wdb)
                self.statuses.update(
                    {(book_id, name): status or "applied" for name in fields}
                )
                return rc, status

            return run

        return [
            (label, recorded(book_id, fields, action))
            for book_id, fields, label, action in self.actions
        ]

    def decisions(self) -> dict:
        """What the receipt keeps, by book and field."""
        found: dict[str, dict] = {}
        for row in self.rows:
            entry = {"action": row["action"]}
            if row["note"] is not None:
                entry["note"] = row["note"]
            if row["action"] in ("set", "clear"):
                key = row["book_id"], row["field"]
                entry |= {
                    "before": row["before"],
                    "after": row["after"],
                    "status": self.statuses.get(key, "planned"),
                }
            found.setdefault(str(row["book_id"]), {})[row["field"]] = entry
        return found


# --- reading the library ---------------------------------------------------------


def _columns(db) -> dict[str, str]:
    """The custom columns a plan may change: label to a type name."""
    found = {}
    for column in db.get_custom_columns().values():
        kind = str(column["datatype"]).lower()
        label = "#" + column["label"]
        if (
            kind == "composite"
            or not column["editable"]
            or column.get("mark_for_delete")
            or writeops.is_forbidden_column(label)
        ):
            continue
        found[label] = "list" if column["is_multiple"] else kind
    return dict(sorted(found.items()))


def _values(db, book_id: int, columns: dict[str, str]) -> dict:
    """One book's current values as JSON reads them back."""
    dossier = db.get_book_dossier(book_id, include_comments=True)
    book = dossier["book"]
    row = {}
    for name in _EDITABLE_FIELDS:
        value = book.get(name)
        if name in ("authors", "tags", "languages"):
            value = list(value or ())
        row[name] = value
    if str(row["pubdate"] or "").startswith(SENTINEL_DATE_PREFIXES):
        row["pubdate"] = None  # Calibre's way to store "no date"
    row["comments"] = dossier["comments"]["html"] or None
    row["identifiers"] = dict(db.get_identifiers(book_id))
    cover = acquisition.book_artifacts(db, book_id).get("@cover")
    row["cover"] = acquisition.content(cover) if cover else None
    for label, kind in columns.items():
        value = dossier["custom_columns"][label]["value"]
        if kind == "list":
            value = list(value or ())
        elif kind == "series" and value:
            value = {"name": value, "index": db.field(book_id, label + "_index")}
        elif value == "":
            value = None
        row[label] = value
    return json.loads(json.dumps(row, default=str))


def _open_batch(manifest_path: str, db, reviewed_associations):
    from cquarry_cli.run_phases.phase3 import _reviewed_receipt

    man = manifest.load(manifest_path)
    if not man["signed"]:
        raise ValueError("phase 3 requires a signed approval")
    receipt = _reviewed_receipt(man, manifest_path, reviewed_associations)
    settle(db, receipt)
    return man, receipt, acquisition.check_receipt(man, db, receipt)


# --- the receipt's side ------------------------------------------------------------


def settle(db, receipt: dict) -> bool:
    """Finish or drop a curation that stopped around its commit.

    The batch saves what it is about to commit before the transaction ends.
    The catalogue's digest then shows which side of the commit it reached.
    Returns whether the receipt changed."""
    from cquarry.catalogue import capture_catalogue

    if (pending := receipt.get("pending")) is None:
        return False
    entry = pending["entry"]
    digest = capture_catalogue(db).digest
    if digest == entry["before"]:
        del receipt["pending"]
        return True
    if digest != entry["after"]:
        # The library moved on, so the outcome can't be proven either way.
        pending["entry"] = {"phase": "curation-interrupted", "plan": entry}
        print(
            "NOTE: an earlier curation was interrupted and the library has changed "
            "since. Its decisions are not counted; check those books again.",
            file=sys.stderr,
        )
    commit(db, receipt)
    return True


def prepare(receipt: dict, entry: dict, covers: dict[int, dict | None]) -> None:
    receipt["pending"] = {
        "entry": entry,
        "covers": {str(book_id): value for book_id, value in covers.items()},
    }


def commit(db, receipt: dict) -> None:
    """Move a committed curation from ``pending`` to the history, with the
    values the library now holds."""
    pending = receipt["pending"]
    entry = pending["entry"]
    for row in receipt["books"].values():
        key = str(row["book_id"])
        if key not in pending["covers"]:
            continue
        want = pending["covers"][key]
        path = acquisition.book_artifacts(db, row["book_id"]).get("@cover")
        have = acquisition.content(path) if path and path.is_file() else None
        if have == want:
            row["artifacts"].pop("@cover", None)
            if want is not None:
                row["artifacts"]["@cover"] = want
        elif entry["phase"] == "curation":
            raise ValueError(
                f"the new cover of book #{key} was not written. Copy the planned "
                f"image (SHA-256 {want and want['sha256']}) to {path}, then run "
                "phase 3 again"
            )
    if entry["phase"] == "curation" and "decisions" in entry:
        columns = _columns(db)
        for key, fields in entry["decisions"].items():
            values = _values(db, int(key), columns)
            for name, decision in fields.items():
                if decision["action"] in ("set", "clear"):
                    decision["observed"] = values.get(name)
    del receipt["pending"]
    receipt["history"].append(entry)


def recorded_decisions(receipt: dict) -> dict[str, dict[str, dict]]:
    """The latest decision for each book and field."""
    found: dict[str, dict[str, dict]] = {}
    for entry in receipt["history"]:
        if entry.get("phase") == "curation":
            for book_id, fields in entry.get("decisions", {}).items():
                found.setdefault(book_id, {}).update(fields)
    return found


# --- export --------------------------------------------------------------------------


def export_plan(manifest_path, db_path, target, *, reviewed_associations=None):
    """Write the plan to fill in; returns ``(path, number of books)``."""
    from cquarry.db import CalibreDB

    from cquarry_cli.output import open_output

    with CalibreDB(db_path) as db:
        man, receipt, ids = _open_batch(manifest_path, db, reviewed_associations)
        columns = _columns(db)
        uuids = {row["book_id"]: row["uuid"] for row in receipt["books"].values()}
        sources = {row["book_id"]: path for path, row in receipt["books"].items()}
        earlier = recorded_decisions(receipt)
        original, books = {}, {}
        for book_id in ids:
            key = str(book_id)
            values = _values(db, book_id, columns)
            original[key] = {
                "uuid": uuids[book_id],
                "source": sources[book_id],
                "values": values,
            }
            decided = earlier.get(key, {})
            books[key] = {
                "title": values["title"],
                "decisions": {
                    name: {
                        k: v
                        for k, v in decided[name].items()
                        if k in ("action", "note")
                    }
                    for name in values
                    if decided.get(name, {}).get("action") == "defer"
                },
                "rest": "keep" if values.keys() <= decided.keys() else None,
            }
    plan = {
        "schema": SCHEMA,
        "approval": receipt["approval"],
        "library": receipt["library"]["uuid"],
        "columns": columns,
        "original": original,
        "books": books,
    }
    with open_output(None if target == "-" else target, db_path) as (stream, path):
        json.dump(plan, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
    return path, len(books)


# --- checking a plan -------------------------------------------------------------------


def _bad(book_id, name, problem, code="invalid_value") -> PlanError:
    return PlanError(code, f"book {book_id}: {name} {problem}", books=[int(book_id)])


def _number(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _custom_value(book_id: int, label: str, kind: str, value):
    """Refuse a value whose JSON type doesn't fit the column."""
    ok, want = {
        "list": (
            isinstance(value, list)
            and bool(value)
            and all(isinstance(v, str) and v.strip() for v in value),
            "a list of names",
        ),
        "bool": (isinstance(value, bool), "true or false"),
        "int": (type(value) is int, "a whole number"),
        "float": (_number(value), "a number"),
        "rating": (_number(value) and 0 < value <= 5, "a number of stars up to 5"),
        "datetime": (isinstance(value, str) and _is_date(value), "an ISO date"),
        "series": (
            isinstance(value, dict)
            and value.keys() == {"name", "index"}
            and isinstance(value["name"], str)
            and bool(value["name"].strip())
            and _number(value["index"]),
            'an object like {"name": "Series", "index": 2}',
        ),
    }.get(kind, (isinstance(value, str) and bool(value.strip()), "text"))
    if not ok:
        raise _bad(book_id, label, f"needs {want}")
    return value


def _is_date(value: str) -> bool:
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _identifiers(book_id: int, value) -> dict[str, str]:
    from cquarry.helpers import isbn_check_digit_is_valid

    if not isinstance(value, dict) or not value:
        raise _bad(book_id, "identifiers", 'needs an object like {"isbn": "978..."}')
    for kind, text in value.items():
        if not kind or kind != kind.strip().lower() or ":" in kind or "," in kind:
            raise _bad(book_id, "identifiers", f"has a bad type name {kind!r}")
        if not isinstance(text, str) or not text or text != text.strip():
            raise _bad(book_id, "identifiers", f"has no usable value for {kind!r}")
        if kind == "isbn" and (
            not isbn_check_digit_is_valid(text) or is_placeholder_isbn10(text)
        ):
            raise _bad(book_id, "identifiers", f"has an invalid ISBN {text!r}")
    return value


def _cover(book_id: int, value) -> tuple[bytes, dict]:
    if (
        not isinstance(value, dict)
        or value.keys() != {"path", "sha256"}
        or not isinstance(value["path"], str)
        or not acquisition.is_digest(value["sha256"])
    ):
        raise _bad(book_id, "cover", 'needs {"path": "/file.jpg", "sha256": "..."}')
    path = Path(value["path"]).expanduser()
    if not path.is_absolute():
        raise _bad(book_id, "cover", "needs an absolute path")
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise _bad(book_id, "cover", f"can't be read: {exc}") from None
    digest = hashlib.sha256(data).hexdigest()
    if digest != value["sha256"]:
        raise _bad(
            book_id,
            "cover",
            f"file {path} doesn't have the planned SHA-256 (it is {digest})",
            code="cover_mismatch",
        )
    return data, {"sha256": digest, "size": len(data)}


def _read(data, receipt: dict, ids: list[int], columns) -> tuple[dict, dict]:
    """The plan's baseline and decisions, once its shape and scope fit."""
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise PlanError("invalid_plan", f"--plan: not a {SCHEMA} file")
    if odd := sorted(data.keys() ^ _KEYS):
        raise PlanError("invalid_plan", f"missing or unknown key(s): {', '.join(odd)}")
    if (
        data["approval"] != receipt["approval"]
        or data["library"] != receipt["library"]["uuid"]
    ):
        raise PlanError("wrong_batch", "the plan belongs to another batch or library")
    if data["columns"] != columns:
        raise PlanError(
            "stale", "the custom columns changed since the export; export again", rc=1
        )
    want = {str(book_id) for book_id in ids}
    for name in ("original", "books"):
        if not isinstance(data[name], dict) or not all(
            isinstance(row, dict) for row in data[name].values()
        ):
            raise PlanError("invalid_plan", f"{name!r} must be an object of books")
        if extra := sorted(data[name].keys() - want):
            raise PlanError(
                "extra_ids", f"{name!r}: not in this batch: book(s) {', '.join(extra)}"
            )
        if missing := sorted(int(key) for key in want - data[name].keys()):
            raise PlanError(
                "missing_ids",
                f"{name!r}: missing book(s) {_listed(missing)}",
                books=missing,
            )
    return data["original"], data["books"]


def _book_decisions(book_id: int, row: dict, names) -> list[tuple]:
    """``(field, action, value, note)`` for every field of one book."""
    if odd := sorted(row.keys() ^ _BOOK_KEYS):
        raise _bad(
            book_id,
            "has",
            f"missing or unknown key(s): {', '.join(odd)}",
            "invalid_plan",
        )
    decisions, rest = row["decisions"], row["rest"]
    if not isinstance(decisions, dict):
        raise _bad(book_id, "decisions", "must be an object", "invalid_plan")
    for name in decisions:
        if writeops.is_forbidden_column(name):
            raise _bad(book_id, name, "is never written by tools", "forbidden_field")
    if unknown := sorted(decisions.keys() - set(names)):
        raise _bad(
            book_id,
            "has",
            f"unknown or read-only field(s): {', '.join(unknown)}",
            "unknown_field",
        )
    if rest not in (None, "keep", "defer"):
        raise _bad(book_id, "rest", "must be keep or defer", "invalid_plan")
    undecided = [name for name in names if name not in decisions]
    if rest is None and undecided:
        raise _bad(
            book_id,
            "has",
            f'no decision for {", ".join(undecided)}; decide them or set "rest" '
            'to "keep" or "defer"',
            "undecided",
        )
    found = []
    for name in names:
        decision = decisions.get(name, {"action": rest})
        if not isinstance(decision, dict) or decision.get("action") not in ACTIONS:
            raise _bad(
                book_id, name, f"needs an action: {', '.join(ACTIONS)}", "invalid_plan"
            )
        action = decision["action"]
        allowed = {"action", "note"} | ({"value"} if action == "set" else set())
        if odd := sorted(decision.keys() - allowed):
            raise _bad(
                book_id,
                name,
                f"({action}) doesn't take {', '.join(odd)}",
                "invalid_plan",
            )
        if action == "set" and decision.get("value") is None:
            raise _bad(book_id, name, "(set) needs a value; use clear to empty it")
        if action == "clear" and name in _REQUIRED:
            raise _bad(book_id, name, "can't be cleared")
        note = decision.get("note")
        if note is not None and not isinstance(note, str):
            raise _bad(book_id, name, "note must be text", "invalid_plan")
        found.append((name, action, decision.get("value"), note))
    return found


def _clear(book_id: int, name: str, kind: str | None):
    if kind is not None:
        return writeops.action_clear_column(book_id, name, quiet=True)
    if name == "identifiers":
        return _set_identifiers(book_id, {})
    if name == "pubdate":
        return writeops.action_set_pubdate(book_id, None, quiet=True)
    return {
        "publisher": writeops.action_clear_publisher,
        "series": writeops.action_clear_series,
        "tags": writeops.action_clear_tags,
        "languages": writeops.action_clear_languages,
        "comments": writeops.action_clear_comments,
        "cover": writeops.action_remove_cover,
    }[name](book_id, quiet=True)


def _set_identifiers(book_id: int, value: dict[str, str]):
    def action(wdb):
        changed = wdb.set_identifiers(book_id, value, replace=True)
        return 0, "applied" if changed else "already-so"

    return action


def _plan(db, receipt, ids, data) -> Curation:
    from cquarry.catalogue import catalogue_field

    columns = _columns(db)
    original, books = _read(data, receipt, ids, columns)
    uuids = {str(row["book_id"]): row["uuid"] for row in receipt["books"].values()}
    now = {book_id: _values(db, book_id, columns) for book_id in ids}
    stale = [
        book_id
        for book_id in ids
        if original[str(book_id)].get("uuid") != uuids[str(book_id)]
        or original[str(book_id)].get("values") != now[book_id]
    ]
    if stale:
        raise PlanError(
            "stale",
            f"changed since the export: book(s) {_listed(stale)}; export again",
            rc=1,
            books=stale,
        )
    names = (*_FIELDS, *columns)
    rows, actions, allowed, covers, plain = [], [], {}, {}, []
    for book_id in ids:
        fields: set[str] = set()
        for name, action, value, note in _book_decisions(
            book_id, books[str(book_id)], names
        ):
            before, kind = now[book_id][name], columns.get(name)
            after = before
            label = f"{action} {name} on book {book_id}"
            if action == "clear":
                after = [] if isinstance(before, list) else None
                if name == "identifiers":
                    after = {}
                actions.append((book_id, (name,), label, _clear(book_id, name, kind)))
                if name == "cover":
                    covers[book_id] = None
            elif action == "set":
                after = value
                if kind is not None:
                    _custom_value(book_id, name, kind, value)
                    write = (
                        writeops.action_set_custom_series(
                            book_id, name, value["name"], value["index"], quiet=True
                        )
                        if kind == "series"
                        else writeops.action_set_column(
                            book_id, name, value, quiet=True
                        )
                    )
                    actions.append((book_id, (name,), label, write))
                elif name == "identifiers":
                    write = _set_identifiers(book_id, _identifiers(book_id, value))
                    actions.append((book_id, (name,), label, write))
                elif name == "comments":
                    if not isinstance(value, str) or not value.strip():
                        raise _bad(book_id, name, "needs text or HTML")
                    write = writeops.action_set_comments(book_id, value, quiet=True)
                    actions.append((book_id, (name,), label, write))
                elif name == "cover":
                    image, after = _cover(book_id, value)
                    write = writeops.action_set_cover_image(book_id, image, quiet=True)
                    actions.append((book_id, (name,), label, write))
                    covers[book_id] = after
                else:
                    if value in ("", []):
                        raise _bad(book_id, name, "is empty; use clear")
                    plain.append({"id": book_id, name: value})
            if action in ("set", "clear"):
                fields.update(
                    (catalogue_field("custom", name.lstrip("#")),)
                    if kind is not None
                    else _CATALOGUE[name]
                )
            rows.append(
                {
                    "book_id": book_id,
                    "title": now[book_id]["title"],
                    "field": name,
                    "action": action,
                    "before": before,
                    "after": after,
                    "note": note,
                }
            )
        if fields:
            allowed[book_id] = frozenset(fields)
    actions += _plain_actions(plain, now)
    return Curation(rows, actions, allowed, now, columns, covers)


def _plain_actions(plain: list[dict], now: dict[int, dict]) -> list[tuple]:
    """The fields ``run edit`` also writes, through its checks and builder."""
    merged: dict[int, dict] = {}
    for row in plain:
        merged.setdefault(row["id"], {}).update(row)
    try:
        changes, _notes = _validate(list(merged.values()), now, list(_EDITABLE_FIELDS))
    except (ValueError, OverflowError) as exc:
        raise PlanError("invalid_value", str(exc)) from None
    _check_values(changes)
    return build_actions(changes, now)


def _check_preview(curation: Curation) -> None:
    """Refuse a plan that would change anything it doesn't decide."""
    preview = curation.preview
    if others := preview["cascade_book_ids"]:
        raise PlanError(
            "cascade",
            f"the plan also re-spells a shared name on book(s) {_listed(others)}; "
            "use the library's spelling, or change it with --rename-entity first",
            books=others,
        )
    decided = {
        (row["book_id"], row["field"])
        for row in curation.rows
        if row["action"] in ("set", "clear")
    }
    for key, changes in preview["books"].items():
        for name in changes:
            if name in curation.original[int(key)] and (int(key), name) not in decided:
                if name == "series_index" and (int(key), "series") in decided:
                    continue
                raise _bad(
                    key,
                    name,
                    "would change because another book in the plan re-spells its "
                    "value; decide it there too",
                    "cascade",
                )


def check_plan(manifest_path, db_path, path, *, expect=None, reviewed=None):
    """Load, check and preview a plan. Reads only."""
    from cquarry.db import CalibreDB

    data = _load(path)
    with CalibreDB(db_path) as db:
        _man, receipt, ids = _open_batch(manifest_path, db, reviewed)
        curation = _plan(db, receipt, ids, data)
    curation.preview = (
        _preview(db_path, curation.actions)
        if curation.actions
        else {"books": {}, "file_ops": [], "cascade_book_ids": []}
    )
    _check_preview(curation)
    text = json.dumps(
        [receipt["approval"], curation.rows, curation.preview], sort_keys=True
    )
    curation.plan_id = hashlib.sha256(text.encode()).hexdigest()[:16]
    if expect is not None and expect != curation.plan_id:
        raise PlanError(
            "plan_id_mismatch",
            f"the library or the plan changed since plan {expect} (now "
            f"{curation.plan_id}); review the preview again",
            rc=1,
        )
    return curation


# --- reporting ----------------------------------------------------------------------------


def report(curation: Curation, *, applied: bool) -> dict:
    counts = dict.fromkeys(ACTIONS, 0)
    for row in curation.rows:
        counts[row["action"]] += 1
    changes = []
    for row in curation.rows:
        if row["action"] not in ("set", "clear"):
            continue
        key = row["book_id"], row["field"]
        done = {"status": curation.statuses.get(key, "already-so")}
        if key in curation.observed:
            done["observed"] = curation.observed[key]
        changes.append(row | (done if applied else {"status": "planned"}))
    return {
        "verb": "phase3",
        "mode": "apply" if applied else "dry-run",
        "status": "applied" if applied else "planned",
        "plan_id": curation.plan_id,
        "books": len(curation.original),
        "counts": counts,
        "changes": changes,
        "deferred": [
            {key: row[key] for key in ("book_id", "title", "field", "note")}
            for row in curation.rows
            if row["action"] == "defer"
        ],
        "preview": {key: curation.preview[key] for key in ("books", "file_ops")},
        "error": None,
    } | curation.report


def _short(value) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = " ".join(text.split())
    return text if len(text) <= 70 else text[:67] + "..."


def print_report(data: dict) -> None:
    """The review table: changes book by book, then what was put off."""
    counts = data["counts"]
    print(
        f"{data['books']} book(s): {counts['set']} to set, {counts['clear']} to "
        f"clear, {counts['keep']} kept, {counts['defer']} deferred"
    )
    heading = None
    for row in data["changes"]:
        if row["book_id"] != heading:
            heading = row["book_id"]
            print(f"\n  book {heading} ({row['title']})")
        same = row["before"] == row["after"] or row["status"] == "already-so"
        mark = " (no change)" if same else ""
        print(f"    {row['field']}{mark}")
        print(f"      now: {_short(row['before'])}")
        print(f"      new: {_short(row['after'])}")
        if row["note"]:
            print(f"      why: {_short(row['note'])}")
    if data["deferred"]:
        fields: dict[int, list[str]] = {}
        for row in data["deferred"]:
            fields.setdefault(row["book_id"], []).append(row["field"])
        print("\n  Deferred:")
        for book_id, names in fields.items():
            print(f"    book {book_id}: {', '.join(names)}")
    moves = [op for op in data["preview"]["file_ops"] if op.get("destination")]
    if moves:
        print(f"\n  Files that move with a new title or author: {len(moves)}")
    print(f"\n  plan id: {data['plan_id']}")


def _usage(args) -> None:
    export, plan = args.export_plan is not None, args.plan is not None
    if export and plan:
        raise PlanError("usage", "--export-plan and --plan can't be used together")
    for flag in ("answer_file", "recover_reconcile"):
        if getattr(args, flag, None) is not None:
            name = flag.replace("_", "-")
            raise PlanError("usage", f"a curation plan doesn't combine with --{name}")
    apply = bool(getattr(args, "apply", False))
    if export and (apply or args.expect is not None or args.backup_dir):
        raise PlanError(
            "usage", "--export-plan doesn't take --apply, --expect or --backup-dir"
        )
    if apply and args.expect is None:
        raise PlanError(
            "usage", "--apply needs --expect with the plan id that the preview showed"
        )


def dispatch(args, db_path: str, *, quiet: bool = False) -> int:
    """``run phase3`` with ``--export-plan`` or ``--plan``."""
    from cquarry_cli.output import OutputRefusedError
    from cquarry_cli.run_phases.phase3 import run_phase3

    as_json = verb_format(args) == "json"
    apply = bool(getattr(args, "apply", False))
    reviewed = args.reviewed_associations
    try:
        try:
            _usage(args)
            if args.export_plan is not None:
                path, count = export_plan(
                    args.manifest,
                    db_path,
                    args.export_plan,
                    reviewed_associations=reviewed,
                )
                if path and not quiet:
                    print(
                        f"Exported {count} book(s) to {path}. Fill in the decisions, "
                        "then preview them with --plan.",
                        file=sys.stderr,
                    )
                return 0
            if not apply:
                curation = check_plan(
                    args.manifest,
                    db_path,
                    args.plan,
                    expect=args.expect,
                    reviewed=reviewed,
                )
                rc = 0
            else:
                done: list[Curation] = []
                rc = run_phase3(
                    args.manifest,
                    db_path,
                    backup_dir=args.backup_dir,
                    reviewed_associations=reviewed,
                    plan=(args.plan, args.expect, done),
                    quiet=quiet or as_json,
                )
                if not done:
                    raise PlanError(
                        "refused", "phase 3 stopped before or while writing", rc=rc
                    )
                curation = done[0]
        except OutputRefusedError as exc:
            raise PlanError("usage", str(exc)) from None
        except acquisition.EVIDENCE_ERRORS as exc:
            raise PlanError("evidence", str(exc)) from None
    except PlanError as exc:
        if not getattr(exc, "printed", False) and exc.code != "refused":
            print(f"ERROR: run phase3: {exc}; nothing written.", file=sys.stderr)
        if as_json and args.export_plan != "-":
            emit_verb_json(
                {
                    "verb": "phase3",
                    "mode": "apply" if apply else "dry-run",
                    "status": "error",
                    "error": {
                        "code": exc.code,
                        "message": str(exc),
                        "books": exc.books,
                    },
                }
            )
        return exc.rc
    data = report(curation, applied=apply)
    if as_json:
        emit_verb_json(data)
    elif not quiet:
        if not apply:
            print_report(data)
            print("Dry run: nothing written. To apply exactly this preview, add")
            print(f"  --apply --expect {data['plan_id']} --backup-dir DIR")
    return rc
