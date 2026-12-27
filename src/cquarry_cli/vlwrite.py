"""Virtual-library changes for the schema-write door (issue #371).

Lifecycle and layout verbs go through the engine's
``plan_virtual_library_changes`` / ``apply_virtual_library_plan`` pair: a
rename rewrites every reference to the old name, a deletion something still
refers to is refused, and the plan is revalidated inside the write.
``--vl-add`` and ``--vl-edit`` stay on the engine's one-definition writer,
because a definition plan validates the whole set and one broken library
would then block repairing another.

Write-path code: read modes never import it.
"""

import hashlib
import json
import sys

from cquarry.db import CalibreDB
from cquarry.search import ParseException
from cquarry.virtual_libraries import (
    StaleVirtualLibraryPlan,
    VirtualLibraryDefinitions,
    VirtualLibraryLayout,
    inspect_definitions,
)

from cquarry_cli.modes.virtual import fold_name

_LAYOUT_LABELS = {
    "virt_libs_order": "sidebar order",
    "virt_libs_hidden": "hidden",
    "virtual_lib_on_startup": "startup",
}


def _members(before, after) -> dict:
    known = before is not None and after is not None
    return {
        "before": len(before) if before is not None else None,
        "after": len(after) if after is not None else None,
        "added_ids": sorted(after - before) if known else None,
        "removed_ids": sorted(before - after) if known else None,
    }


def _stamp(payload: dict) -> dict:
    """Give a change set the id ``--vl-expect`` compares."""
    text = json.dumps(payload, sort_keys=True, ensure_ascii=True)
    return {"plan_id": hashlib.sha256(text.encode()).hexdigest()[:16]} | payload


def plan_payload(plan) -> dict:
    """The JSON form of an engine plan."""
    definitions, layout, searches = [], [], []
    renamed = {
        item.previous_name: item.name
        for item in plan.membership
        if item.previous_name not in (None, item.name)
    }
    for change in plan.preferences:
        before = json.loads(change.before_json) if change.before_json else None
        after = json.loads(change.after_json)
        if change.key in _LAYOUT_LABELS:
            layout.append({"key": change.key, "before": before, "after": after})
            continue
        before = before or {}
        target = definitions if change.key == "virtual_libraries" else searches
        moved = renamed if change.key == "virtual_libraries" else {}
        seen = set()
        for name, expression in before.items():
            new = moved.get(name, name)
            seen.add(new)
            if new != name or after.get(new) != expression:
                target.append(
                    {
                        "name": name,
                        "new_name": new if new in after else None,
                        "before": expression,
                        "after": after.get(new),
                    }
                )
        target.extend(
            {"name": None, "new_name": name, "before": None, "after": expression}
            for name, expression in after.items()
            if name not in seen
        )
    return _stamp(
        {
            "definitions": definitions,
            "saved_searches": searches,
            "layout": layout,
            "membership": [
                {"name": item.name, "previous_name": item.previous_name}
                | _members(item.before, item.after)
                for item in plan.membership
            ],
        }
    )


def _definition_payload(db, name, expression) -> dict:
    """What storing one definition changes, read before the write."""
    stored = next((n for n in db.get_virtual_libraries() if n == name), None) or next(
        (n for n in db.get_virtual_libraries() if fold_name(n) == fold_name(name)), None
    )
    before = after = None
    used_by = []
    if stored is not None:
        try:
            before = db.resolve_vl(stored)
        except ParseException, ValueError:
            pass
        used_by = [
            f"{ref.kind}:{ref.name}"
            for item in inspect_definitions(db, safe_regex=False)
            if item.reference.kind == "vl" and item.reference.name == stored
            for ref in item.dependents
        ]
    try:
        after = set(db.compile_search(expression).evaluate())
    except ParseException, ValueError:
        pass
    old = db.get_virtual_libraries().get(stored)
    changed = stored != name or old != expression
    return _stamp(
        {
            "definitions": [
                {"name": stored, "new_name": name, "before": old, "after": expression}
            ]
            if changed
            else [],
            "saved_searches": [],
            "layout": [],
            "membership": [
                {"name": name, "previous_name": stored} | _members(before, after)
            ],
            "used_by": used_by,
        }
    )


def print_changes(payload: dict) -> None:
    """The change set as text, one line per definition, count and setting."""
    for key, kind in (
        ("definitions", "virtual library"),
        ("saved_searches", "saved search"),
    ):
        for row in payload[key]:
            old, new = row["name"], row["new_name"]
            if new is None:
                print(f"  remove {kind} {old!r}: {row['before']}")
            elif old is None:
                print(f"  new {kind} {new!r}: {row['after']}")
            else:
                name = repr(old) if old == new else f"{old!r} -> {new!r}"
                print(f"  {kind} {name}")
                if row["before"] != row["after"]:
                    print(f"    before: {row['before']}")
                    print(f"    after:  {row['after']}")
    for row in payload["membership"]:
        before, after = (
            "?" if row[key] is None else row[key] for key in ("before", "after")
        )
        if row["previous_name"] is None:
            print(f"  books in {row['name']!r}: {after}")
        else:
            moved = ""
            if row["added_ids"] or row["removed_ids"]:
                moved = f" (+{len(row['added_ids'])}, -{len(row['removed_ids'])})"
            print(f"  books in {row['name']!r}: {before} -> {after}{moved}")
    if payload.get("used_by"):
        print(f"  also changes what uses it: {', '.join(payload['used_by'])}")
    for row in payload["layout"]:
        names = [
            ", ".join(map(str, value)) if isinstance(value, (list, dict)) else value
            for value in (row["before"], row["after"])
        ]
        print(
            f"  {_LAYOUT_LABELS[row['key']]}: "
            f"{names[0] or '(none)'} -> {names[1] or '(none)'}"
        )
    print(f"  plan id: {payload['plan_id']}")


def read_change_file(path: str) -> tuple[VirtualLibraryDefinitions | None, dict, list]:
    """``--vl-import``'s file: an exported definition set, optionally with
    ``rename`` (old to new) and ``delete`` (names) for a batch edit."""
    try:
        if path == "-":
            data = json.load(sys.stdin)
        else:
            with open(path, encoding="utf-8") as stream:
                data = json.load(stream)
    except RecursionError:
        raise ValueError("the JSON is nested too deeply") from None
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    data = dict(data)
    rename, delete = data.pop("rename", {}), data.pop("delete", [])
    if not isinstance(rename, dict) or not all(
        isinstance(new, str) for new in rename.values()
    ):
        raise ValueError("'rename' must map old names to new names")
    if not isinstance(delete, list) or not all(isinstance(n, str) for n in delete):
        raise ValueError("'delete' must be a list of names")
    if data.keys() == {"schema_version"} and (rename or delete):
        if data["schema_version"] != 1 or data["schema_version"] is True:
            raise ValueError(f"unsupported schema: {data['schema_version']!r}")
        return None, rename, delete
    return VirtualLibraryDefinitions.from_dict(data), rename, delete


def _removal_payload(name, new_name, expression) -> dict:
    row = {"name": name, "new_name": new_name, "before": expression}
    return _stamp(
        {
            "definitions": [row | {"after": expression if new_name else None}],
            "saved_searches": [],
            "layout": [],
            "membership": [],
        }
    )


def plannable(name: str) -> bool:
    """Whether the engine's planner accepts this name. It refuses the ones an
    edge quote makes ambiguous; the one-definition writer takes them."""
    return name.strip('"') == name and not name.startswith("*")


class VLChange:
    """One virtual-library verb: its label, its preview and its action.

    ``build(writer)`` returns an engine plan. A verb on the one-definition
    writer gives ``direct`` instead: a function from an open library to the
    change set, and the write itself. ``pref(writer, key, captured)`` reads a
    preference on the writer's own connection. ``definition`` is an add or
    edit's ``(name, expression, replace)``, for the door's checks.
    """

    def __init__(
        self,
        db_path,
        label,
        *,
        build=None,
        direct=None,
        definition=None,
        pref=None,
        expect=None,
    ):
        if definition is not None:
            name, expression, replace = definition
            direct = (
                lambda db: _definition_payload(db, name, expression),
                lambda wdb: wdb.virtual_library_add(name, expression, replace=replace),
            )
        self.db_path = db_path
        self.label = label
        self.build = build
        self.direct = direct
        self.definition = definition
        self.pref = pref
        self.expect = expect
        self.payload = None
        self._stored = None

    def describe(self) -> dict:
        """The change set, computed without writing anything."""
        if self.direct is not None:
            with CalibreDB(self.db_path) as db:
                self._stored = db.get_preference("virtual_libraries")
                self.payload = self.direct[0](db)
        else:
            from cquarry.write import WritableCalibreDB

            # The planner lives on the write handle; query_only keeps a dry
            # run from writing through it.
            with WritableCalibreDB(self.db_path) as writer:
                writer.conn.execute("PRAGMA query_only = ON")
                self.payload = plan_payload(self.build(writer))
        self._check_expected()
        return self.payload

    def _check_expected(self) -> None:
        if self.expect is not None and self.payload["plan_id"] != self.expect:
            raise StaleVirtualLibraryPlan(
                f"the library or the request changed since plan {self.expect} "
                f"(now {self.payload['plan_id']}); review the dry run again"
            )

    def __call__(self, writer) -> bool:
        if self.direct is not None:
            if self.payload is None:
                self.describe()
            if self.pref(writer, "virtual_libraries", self._stored) != self._stored:
                raise StaleVirtualLibraryPlan(
                    "the virtual libraries changed while this was running"
                )
            return bool(self.direct[1](writer))
        plan = self.build(writer)
        self.payload = plan_payload(plan)
        self._check_expected()
        return writer.apply_virtual_library_plan(plan)


def odd_name_change(old: str, new: str | None):
    """Rename or, with no new name, delete a name the planner won't take."""

    def payload(db):
        vls = db.get_virtual_libraries()
        stored = next((n for n in vls if fold_name(n) == fold_name(old)), old)
        return _removal_payload(stored, new, vls.get(stored))

    def write(writer):
        if new is None:
            return writer.virtual_library_delete(old)
        return writer.virtual_library_rename(old, new)

    return payload, write


def hidden_change(names, *, hide: bool, pref, captured):
    """A plan builder that hides or shows ``names``, leaving the rest alone."""
    wanted = {fold_name(name) for name in names}

    def build(writer):
        vls = pref(writer, "virtual_libraries", captured["virtual_libraries"]) or {}
        hidden = pref(writer, "virt_libs_hidden", captured["virt_libs_hidden"])
        known = {fold_name(name): name for name in vls}
        now = [
            known[fold_name(name)]
            for name in (hidden if isinstance(hidden, list) else [])
            if isinstance(name, str) and fold_name(name) in known
        ]
        now = list(dict.fromkeys(now))
        if hide:
            now += [known[k] for k in known if k in wanted and known[k] not in now]
        else:
            now = [name for name in now if fold_name(name) not in wanted]
        return writer.plan_virtual_library_changes(
            layout=VirtualLibraryLayout(hidden=tuple(now))
        )

    return build


def layout_change(**layout):
    def build(writer):
        return writer.plan_virtual_library_changes(
            layout=VirtualLibraryLayout(**layout)
        )

    return build


def reset_change(*, pref, captured):
    """Everything visible, alphabetical order, no startup library."""

    def build(writer):
        vls = pref(writer, "virtual_libraries", captured["virtual_libraries"]) or {}
        return writer.plan_virtual_library_changes(
            layout=VirtualLibraryLayout(
                order=tuple(sorted(vls, key=str.casefold)), hidden=(), startup=""
            )
        )

    return build
