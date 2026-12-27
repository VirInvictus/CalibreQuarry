"""What a plugin's manifest may say about its verbs (#382).

``[verbs.NAME]`` is optional. It names a verb's summary, its effects and its
options as a small JSON Schema, so that the host can offer a form and check
values without loading the plugin's code.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from cquarry_cli.contract import not_together, schema_problems

#: Each effect, and the capability the plugin needs for it.
EFFECTS = {
    "library_read": "read",
    "library_write": "write",
    "network": "network",
    "file_write": None,
    "config_write": None,
}
SCOPES = ("none", "optional", "required")
_TYPES = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "array": list,
}
_VERB_KEYS = {"version", "summary", "effects", "scope", "input", "output"}
_OPTION_KEYS = {
    "type",
    "description",
    "default",
    "enum",
    "minimum",
    "maximum",
    "items",
    "flag",
    "selects",
    "separator",
}
_NAME = re.compile(r"[a-z][a-z0-9_-]*")
_FLAG = re.compile(r"--[a-z][a-z0-9-]*")


@dataclass(frozen=True)
class Verb:
    name: str
    summary: str
    effects: tuple[str, ...]
    scope: str = "none"
    options: Mapping[str, dict] = field(default_factory=dict)
    required: tuple[str, ...] = ()
    output: dict | None = None
    version: int = 1

    @property
    def writes(self) -> bool:
        return "library_write" in self.effects

    @property
    def networks(self) -> bool:
        return "network" in self.effects

    @property
    def capabilities(self) -> tuple[str, ...]:
        """What the verb may use; less than what the plugin may use."""
        return tuple(EFFECTS[effect] for effect in self.effects if EFFECTS[effect])

    def input_schema(self) -> dict:
        """The options as one JSON Schema."""
        properties = {}
        for name, option in self.options.items():
            part = {
                ("x-" + key if key in ("flag", "selects", "separator") else key): value
                for key, value in option.items()
            }
            if option["type"] == "array":
                items = option.get("items", {"type": "string"})
                if "enum" in part:
                    items = {**items, "enum": part.pop("enum")}
                part |= {"items": items, "minItems": 1}
            elif option["type"] == "string":
                part["minLength"] = 1
            properties[name] = part
        schema = {
            "type": "object",
            "properties": properties,
            "required": list(self.required),
            "additionalProperties": False,
        }
        chosen = list(self.selectors().values())
        if self.scope == "required":
            schema["oneOf"] = [{"required": [name]} for name in chosen]
        elif len(chosen) > 1:
            schema["allOf"] = [not_together(*chosen)]
        return schema

    def selectors(self) -> dict[str, str]:
        """``ids`` and ``search`` mapped to the options that take them."""
        return {
            option["selects"]: name
            for name, option in self.options.items()
            if "selects" in option
        }

    def problems(self, values: Mapping[str, Any]) -> list[str]:
        """Why these option values can't be used; empty when they can."""
        found = [
            f"unknown option {name}" for name in values if name not in self.options
        ]
        found += [f"{name} is required" for name in self.required if name not in values]
        for name, value in values.items():
            if name in self.options and (why := _refuse(self.options[name], value)):
                found.append(f"{name} {why}")
        chosen = [name for name in self.selectors().values() if name in values]
        if len(chosen) > 1:
            found.append(f"use only one of {' and '.join(chosen)}")
        if self.scope == "required" and not chosen:
            found.append("choose the books first")
        return found

    def argv(self, values: Mapping[str, Any]) -> list[str]:
        """The plugin's command line for checked values."""
        if problems := self.problems(values):
            raise ValueError("; ".join(problems))
        line = [self.name]
        for name, option in self.options.items():
            if name not in values:
                continue
            value = values[name]
            flag = option.get("flag") or "--" + name.replace("_", "-")
            if option["type"] == "boolean":
                line += [flag] if value else []
            elif option["type"] == "array":
                if separator := option.get("separator"):
                    line.append(f"{flag}={separator.join(map(str, value))}")
                else:
                    line += [f"{flag}={item}" for item in value]
            else:
                line.append(f"{flag}={value}")
        return line


def _refuse(option: Mapping[str, Any], value: Any) -> str | None:
    """Why ``value`` doesn't fit ``option``."""
    kind = option["type"]
    if (
        not isinstance(value, _TYPES[kind])
        or (isinstance(value, bool) and kind != "boolean")
        or (isinstance(value, float) and not math.isfinite(value))
    ):
        return f"must be of type {kind}"
    if kind == "array":
        if not value:
            return "is empty"
        for item in value:
            if why := _refuse(
                {"type": option.get("items", {}).get("type", "string")}, item
            ):
                return f"items: {why}"
        separator = option.get("separator")
        if separator and any(separator in str(item) for item in value):
            return f"items can't contain {separator!r}"
        allowed = option.get("enum")
        if allowed and any(item not in allowed for item in value):
            return f"must be chosen from {', '.join(map(str, allowed))}"
        return None
    if kind == "string" and not value.strip():
        return "is blank"
    if "enum" in option and value not in option["enum"]:
        return f"must be one of {', '.join(map(str, option['enum']))}"
    if "minimum" in option and value < option["minimum"]:
        return f"must be at least {option['minimum']}"
    if "maximum" in option and value > option["maximum"]:
        return f"must be at most {option['maximum']}"
    return None


def _option(where: str, option: Any) -> dict:
    if not isinstance(option, dict) or option.get("type") not in _TYPES:
        raise ValueError(f"{where} needs a type: {', '.join(_TYPES)}")
    if odd := sorted(option.keys() - _OPTION_KEYS):
        raise ValueError(f"{where} has unknown key(s) {', '.join(odd)}")
    kind = option["type"]
    if not _FLAG.fullmatch(option.get("flag", "--x")):
        raise ValueError(f"{where}.flag must look like --name")
    items = option.get("items", {"type": "string"})
    if (
        ("items" in option and kind != "array")
        or not isinstance(items, dict)
        or items.keys() != {"type"}
        or items["type"] not in ("string", "integer")
    ):
        raise ValueError(f'{where}.items must be {{type = "string"}} or integer')
    if "separator" in option and (
        kind != "array"
        or not isinstance(option["separator"], str)
        or not option["separator"]
    ):
        raise ValueError(f"{where}.separator needs an array and some text")
    for key in ("minimum", "maximum"):
        if key in option and (
            kind not in ("integer", "number")
            or _refuse({"type": "number"}, option[key])
        ):
            raise ValueError(f"{where}.{key} needs a numeric option and a number")
    selects = option.get("selects")
    if selects is not None and (selects, kind, items["type"]) not in (
        ("ids", "array", "integer"),
        ("search", "string", "string"),
    ):
        raise ValueError(
            f"{where}.selects must be ids on an array of integers, or search on a string"
        )
    allowed = option.get("enum")
    if allowed is not None and (
        not isinstance(allowed, list)
        or not allowed
        or any(
            _refuse({"type": items["type"] if kind == "array" else kind}, item)
            for item in allowed
        )
    ):
        raise ValueError(f"{where}.enum must list values of its type")
    if not isinstance(option.get("description", ""), str):
        raise ValueError(f"{where}.description must be text")
    if "default" in option and (why := _refuse(option, option["default"])):
        raise ValueError(f"{where}.default {why}")
    return dict(option)


def parse_verbs(data: Any, capabilities) -> dict[str, Verb]:
    """Check the manifest's ``verbs`` table. Raises ValueError."""
    if not isinstance(data, dict):
        raise ValueError("'verbs' must be a table")
    found = {}
    for name, table in data.items():
        where = f"verbs.{name}"
        if not _NAME.fullmatch(name) or not isinstance(table, dict):
            raise ValueError(f"{where} must be a table with a plain lower-case name")
        if odd := sorted(table.keys() - _VERB_KEYS):
            raise ValueError(f"{where} has unknown key(s) {', '.join(odd)}")
        summary = table.get("summary")
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError(f"{where} needs a summary")
        effects = table.get("effects")
        if (
            not isinstance(effects, list)
            or not effects
            or any(effect not in EFFECTS for effect in effects)
        ):
            raise ValueError(f"{where}.effects must list some of {', '.join(EFFECTS)}")
        for effect in effects:
            if EFFECTS[effect] and EFFECTS[effect] not in capabilities:
                raise ValueError(
                    f"{where} has the effect {effect}, but the plugin doesn't "
                    f"declare the capability {EFFECTS[effect]}"
                )
        version = table.get("version", 1)
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise ValueError(f"{where}.version must be a whole number from 1")
        output = table.get("output")
        if output is not None and (
            problems := schema_problems(output, f"{where}.output")
        ):
            raise ValueError("; ".join(problems))
        inputs = table.get("input", {})
        if (
            not isinstance(inputs, dict)
            or inputs.keys() - {"type", "properties", "required"}
            or inputs.get("type", "object") != "object"
            or not isinstance(inputs.get("properties", {}), dict)
        ):
            raise ValueError(f"{where}.input must be an object schema")
        options = {
            key: _option(f"{where}.input.{key}", value)
            for key, value in inputs.get("properties", {}).items()
        }
        required = inputs.get("required", [])
        if not isinstance(required, list) or any(
            key not in options for key in required
        ):
            raise ValueError(f"{where}.input.required must list its options")
        verb = Verb(
            name,
            summary.strip(),
            tuple(effects),
            table.get("scope", "none"),
            options,
            tuple(required),
            output,
            version,
        )
        selectors = [o["selects"] for o in options.values() if "selects" in o]
        if verb.scope not in SCOPES or (verb.scope == "none") != (not selectors):
            raise ValueError(
                f"{where}.scope must be optional or required when an option selects "
                "books, and none otherwise"
            )
        if len(set(selectors)) != len(selectors):
            raise ValueError(f"{where} has two options that select books the same way")
        found[name] = verb
    return found
