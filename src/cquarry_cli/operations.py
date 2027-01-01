"""Typed descriptions of what ``cquarry`` can do (#402, #404).

``cquarry --help operations`` prints them. The command-line entries are read
from the parsers and tables that dispatch the commands, so only what those
don't know is written down here: what a command can touch. The scoped entries
are the table that :mod:`cquarry_cli.scoped` dispatches from.

Describing something opens no library, loads no plugin and offers no way to run
it. An agent may only ever get the scoped operations; the ``cli`` entries are
for people and their scripts.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterable
from typing import Any

from cquarry_cli import __version__, helpcli
from cquarry_cli.contract import check, not_together
from cquarry_cli.dests import (
    BATCH_BOOL_DESTS,
    BATCH_VALUE_DESTS,
    SCHEMA_WRITE_DESTS,
    SET_MODE_SOURCES,
    SINGLE_BOOK_DESTS,
)
from cquarry_cli.scoped import OPERATIONS as SCOPED
from cquarry_cli.scoped import OUTCOME

SCHEMA = "cquarry-operations/1"

#: What an operation can touch.
EFFECTS = {
    "library_read": "reads the library or book files",
    "library_write": "changes the library or its book files",
    "file_write": "writes files outside the library, backups aside",
    "config_write": "changes settings of cquarry or Calibre",
    "network": "uses the network",
    "interactive": "can ask questions on a terminal",
}

#: How an outcome can end. The scoped operations say it in ``status``.
STATUSES = {
    "clean": "done, nothing to report",
    "finding": "done, and it found something that needs attention",
    "partial": "done for some of it; the rest is counted",
    "not-found": "nothing matched, or the thing named doesn't exist",
    "refused": "not allowed or not valid; nothing was done",
    "stale": "what it was based on has changed; start again",
    "failed": "started and didn't finish",
    "unknown": "it can't be told whether it was done",
}

_R, _W, _F, _C, _N, _I = EFFECTS

#: Machine-readable facts that are not per-command operations (issue
#: #543): vocabulary and constants a consumer (a lane seat, a script, a
#: standing pre-authorization) binds to by name. Each names the surface
#: that owns it and the floor that pins it, so a consumer can tell when
#: its copy has gone stale instead of silently decaying.
FACTS = (
    {
        "id": "lossy-repair-markers",
        "version": 1,
        "summary": (
            "The bindery repair keys whose fire makes a repair lossy "
            "(content a strip) and consent-gated in phase 2. Every other "
            "repair key bindery reports is structural and never blocks a "
            "consent that names these families."
        ),
        "owner": "cquarry_cli.run_phases.phase1.LOSSY_REPAIR_MARKERS",
        "mirrors": "bindery-cli's LOSSY_FIX_MARKERS, held 1-to-1 by test",
        "floor": "bindery-cli >= 1.47.0",
    },
)
#: Everything each run verb can do with some set of options.
RUN_EFFECTS = {
    "phase1": (_R, _F),
    "sign": (_F,),
    "approve": (_F,),
    "verify-seal": (_R,),
    "status": (_R, _F),
    "phase2": (_R, _W, _F, _N),
    "phase3": (_R, _W, _F, _I),
    "add": (_R, _W),
    "edit": (_R, _W, _F, _I),
    "convert": (_R, _W),
    "polish": (_R, _W),
    "cover": (_R, _W),
    "cover-source": (_R, _W, _N),
    "cover-duplicates": (_R,),
    "export": (_R, _F),
    "merge": (_R, _W),
    "flush": (_R, _W),
    "backfill": (_R, _W, _N),
    "trash": (_R, _W, _F),
    "data-files": (_R, _W, _F),
    "maintain": (_R, _W),
    "refresh-sizes": (_R, _W),
    "recover": (_R, _W),
    "annotations": (_R, _W),
    "notes": (_R, _W),
    "versions": (_R, _F),
    "backup-metadata": (_R, _W),
    "restore-database": (_R, _W),
    "clone": (_R, _F),
    "create-library": (_F,),
    "fts-index": (_R, _W),
    "catalog-epub": (_R, _F),
    "catalog-bibtex": (_R, _F),
    "customize": (_C,),
    "debug-tools": (_R, _F),
    "device": (_F,),
    "config": (_R,),
    "completion": (_R,),
    "news": (_N, _F),
}
INTAKE_EFFECTS = {
    "audit drm": (_R, _F),
    "check pdf": (_R, _F),
    "check pdf-pair": (_R, _F),
    "screen": (_R,),
    "reconcile": (_R, _W),
    "validate": (_R, _F),
    "stage plan": (_R, _F),
    "stage apply": (_R, _F),
    "stage check": (_R, _F),
    "stage archive": (_R, _F),
    "stamp evidence": (_R, _F),
    "stamp epub": (_F,),
    "stamp pdf": (_F,),
    "stamp drive": (_F,),
    "stamp intake": (_F,),
}


def _value(action: argparse.Action) -> dict[str, Any]:
    """The JSON Schema of one option's value."""
    if action.nargs == 0:
        return {"type": "boolean", "default": False}
    kind = {int: "integer", float: "number"}.get(action.type, "string")
    one: dict[str, Any] = {"type": kind}
    if action.choices:
        one = {"type": kind, "enum": list(action.choices)}
    if isinstance(action.nargs, int):
        one = {
            "type": "array",
            "items": one,
            "minItems": action.nargs,
            "maxItems": action.nargs,
        }
        if isinstance(action.metavar, tuple):
            one["x-items"] = list(action.metavar)
    elif action.nargs in ("*", "+"):
        least = 1 if action.nargs == "+" else 0
        one = {"type": "array", "items": one, "minItems": least}
    elif action.nargs == "?" and action.option_strings:
        one = {**one, "type": [kind, "null"]}  # null: the flag alone
        if "enum" in one:
            one["enum"] = [*one["enum"], None]
    if isinstance(action, argparse._AppendAction):
        one = {"type": "array", "items": one, "minItems": 1}
    default = action.default
    if (
        isinstance(default, str | int | float)
        and default != argparse.SUPPRESS
        and not check(one, default)
    ):
        one["default"] = default
    return one


def _property(action: argparse.Action) -> dict[str, Any]:
    # No prose: `--help json` has each flag's help.
    flag = action.option_strings[0] if action.option_strings else None
    return {**_value(action), "x-flag": flag}


def _input(
    actions: Iterable[argparse.Action],
    required: Iterable[str] = (),
    rules: Iterable[dict] = (),
) -> dict[str, Any]:
    actions = [a for a in actions if a.dest != "help" and a.help != argparse.SUPPRESS]
    needed = {a.dest for a in actions if a.required and a.option_strings}
    needed |= {
        a.dest
        for a in actions
        if not a.option_strings and a.nargs not in ("*", "?", argparse.REMAINDER)
    }
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {a.dest: _property(a) for a in actions},
        "required": sorted(needed | set(required)),
        "additionalProperties": False,
    }
    if rules := list(rules):
        schema["allOf"] = rules
    return schema


def _pairs(parser: argparse.ArgumentParser) -> list[dict]:
    """argparse's own either-or groups."""
    found = []
    for group in parser._mutually_exclusive_groups:
        names = [action.dest for action in group._group_actions]
        found += [
            not_together(one, two)
            for index, one in enumerate(names)
            for two in names[index + 1 :]
        ]
    return found


def _cli(name, command, summary, effects, schema, exits, **more) -> dict[str, Any]:
    return {
        "id": name,
        "version": 1,
        "surface": "cli",
        "command": command,
        "summary": summary,
        "effects": list(effects),
        "input": schema,
        "result": {"exits": exits},
        **more,
    }


_APPLY = "Nothing is written without --apply"
_LIBRARY = "Library writes need --backup-dir outside the library and Calibre closed"


def _read_modes(parser: argparse.ArgumentParser) -> list[dict]:
    from cquarry_cli.cli import _READ_MODE_SPECS, read_mode_contracts

    contracts = read_mode_contracts(parser)
    by_flag = {f: a for a in parser._actions for f in a.option_strings}
    found = []
    for spec in _READ_MODE_SPECS:
        contract = contracts[spec.key]
        selector = by_flag[contract["flag"]]
        flags = [m["flag"] for m in contract["modifiers"]] + ["--quiet", "--db"]
        flags += ["--output"] if contract["output"] != "never" else []
        flags += ["--restrict"] if contract["restrict"]["accepted"] else []
        schema = _input(
            [selector, *(by_flag[flag] for flag in flags)],
            [selector.dest],
            [
                not_together(by_flag[m["flag"]].dest, "format")
                for m in contract["modifiers"]
                if m.get("excludes")
            ],
        )
        properties = schema["properties"]
        if selector.nargs == 0:
            properties[selector.dest]["enum"] = [True]
            properties[selector.dest].pop("default")
        for modifier in contract["modifiers"]:
            if only := modifier.get("only_with"):
                properties[by_flag[modifier["flag"]].dest]["x-only-with"] = only
        if contract["formats"]:
            properties["format"] = {
                "type": "string",
                "enum": contract["formats"],
                "x-flag": "--format",
            }
        writes = contract["output"] != "never" or contract["default_output"] != "stdout"
        effects = [_R, *([_F] if writes else [])]
        effects += [_I] if spec.key == "pick" else []
        summary = " ".join((selector.help or "").split())
        found.append(
            _cli(
                f"read.{spec.key}",
                f"cquarry {contract['flag']}",
                summary,
                effects,
                schema,
                contract["exits"],
            )
        )
    return found


def _writes(parser: argparse.ArgumentParser) -> list[dict]:
    actions = {action.dest: action for action in parser._actions}
    details = helpcli.TOPIC_DETAILS
    found = []
    for dest in SINGLE_BOOK_DESTS:
        action = actions[dest]
        found.append(
            _cli(
                f"write.{dest}",
                f"cquarry {action.option_strings[0]}",
                " ".join((action.help or "").split()),
                (_R, _W),
                _input([action, actions["db"]], [dest]),
                details["write"]["exits"],
                needs=["It writes at once, and Calibre must be closed"],
            )
        )
    shared = [actions[name] for name in ("db", "apply", "backup_dir")]
    batch = [actions[dest] for dest in (*BATCH_VALUE_DESTS, *BATCH_BOOL_DESTS)]
    schema = _input(
        [
            *(actions[dest] for dest in SET_MODE_SOURCES),
            *batch,
            *shared,
            actions["commit_per_book"],
            actions["preview"],
            actions["select"],
        ]
    )
    schema["allOf"] = [
        {
            "oneOf": [{"required": [dest]} for dest in SET_MODE_SOURCES],
            "description": "choose the books in exactly one way",
        }
    ]
    found.append(
        _cli(
            "write.set",
            "cquarry",
            "Edit a set of books",
            (_R, _W, _I),
            schema,
            details["set"]["exits"],
            needs=[_APPLY, _LIBRARY],
        )
    )
    for dest in SCHEMA_WRITE_DESTS:
        action = actions[dest]
        found.append(
            _cli(
                f"schema.{dest}",
                f"cquarry {action.option_strings[0]}",
                " ".join((action.help or "").split()),
                (_R, _W),
                _input([action, *shared], [dest]),
                details["set"]["exits"],
                needs=[_APPLY, _LIBRARY],
            )
        )
    return found


def _run_verbs(parser: argparse.ArgumentParser) -> list[dict]:
    summaries = {v: text for _, verbs in helpcli.RUN_STAGES for v, text in verbs}
    exits = helpcli.TOPIC_DETAILS["run"]["exits"]
    found = []
    for verb, sub in helpcli._run_subparsers(parser).items():
        effects = RUN_EFFECTS[verb]
        applies = verb in helpcli.APPLY_VERBS
        actions = [a for a in sub._actions if applies or a.dest != "apply"]
        needs = [_APPLY] if applies else []
        needs += [_LIBRARY] if any(a.dest == "backup_dir" for a in actions) else []
        found.append(
            _cli(
                f"run.{verb}",
                f"cquarry run {verb}",
                summaries[verb],
                effects,
                _input(actions, rules=_pairs(sub)),
                exits,
                needs=needs,
            )
        )
    return found


def _intake() -> list[dict]:
    from cquarry_cli.intake.commands import COMMANDS

    found = []
    for route, module, exits in COMMANDS:
        parser = module.build_parser()
        found.append(
            _cli(
                f"intake.{route.replace(' ', '.')}",
                f"cquarry {route}",
                " ".join((parser.description or "").split()),
                INTAKE_EFFECTS[route],
                _input(parser._actions, rules=_pairs(parser)),
                exits,
            )
        )
    return found


def _scoped() -> list[dict]:
    return [
        {
            "id": name,
            "version": 1,
            "surface": "scoped",
            "summary": operation["summary"],
            "effects": [_R],
            "input": operation["input"],
            "output": operation["output"],
            "result": {"schema": OUTCOME, "statuses": operation["statuses"]},
        }
        for name, operation in SCOPED.items()
    ]


def catalogue() -> list[dict]:
    """Every operation, scoped ones first."""
    parser = helpcli._parser()
    return [
        *_scoped(),
        *_read_modes(parser),
        *_writes(parser),
        *_run_verbs(parser),
        *_intake(),
    ]


def describe() -> str:
    """The ``--help operations`` document."""
    return json.dumps(
        {
            "schema": SCHEMA,
            "tool": "cquarry",
            "version": __version__,
            "effects": EFFECTS,
            "statuses": STATUSES,
            "surfaces": {
                "scoped": "Typed reads of chosen books through "
                "cquarry_cli.scoped.ScopedLibrary; answers with a status",
                "cli": "Command lines. The command checks more rules when it runs, "
                "and its exit code is all it says about the result. Look each "
                "x-flag up in `cquarry --help json`",
            },
            "operations": catalogue(),
            "facts": [{**fact, **_fact_values(fact["id"])} for fact in FACTS],
        },
        separators=(",", ":"),
    )


def _fact_values(fact_id: str) -> dict:
    """The live values behind a fact, resolved at call time."""
    if fact_id == "lossy-repair-markers":
        from cquarry_cli import run

        return {"markers": list(run.LOSSY_REPAIR_MARKERS)}
    return {}


def plugin_operations(installed) -> tuple[list[dict], str | None]:
    """The described verbs of one installed plugin, or why there are none.

    Only the manifest is read. A plugin is left out unless this exact version
    was installed and, if it can write, approved, and unless its verbs say what
    they take, touch and return."""
    if installed.error is not None:
        return [], "its files can't be read"
    if installed.floor_error is not None:
        return [], "it needs another version of cquarry or CalibreQuarry"
    if installed.re_gated:
        return [], "this version isn't approved"
    approved = (installed.approval or {}).get("payload_sha256")
    if installed.payload not in (approved, installed.entry.get("payload_sha256")):
        return [], "its files changed since it was installed"
    verbs = installed.manifest.verbs
    if not verbs:
        return [], "its manifest doesn't describe its verbs"
    if untyped := [name for name, verb in verbs.items() if verb.output is None]:
        return [], f"no output is described for {', '.join(untyped)}"
    return [
        {
            "id": f"plugin.{installed.name}.{name}",
            "version": verb.version,
            "surface": "plugin",
            "summary": verb.summary,
            "effects": list(verb.effects),
            "scope": verb.scope,
            "input": verb.input_schema(),
            "output": verb.output,
            "payload_sha256": installed.payload,
        }
        for name, verb in verbs.items()
    ], None
