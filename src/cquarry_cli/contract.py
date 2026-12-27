"""A small JSON Schema checker for the typed operations (#402, #404).

It knows the keywords that this project's schemas use and refuses the others,
so a schema can't promise a rule that nobody checks. ``$ref`` is not one of
them: a schema is complete by itself and nothing is fetched.
"""

from __future__ import annotations

import json
import math
from typing import Any

_TYPES = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: (
        isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)
    ),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
    "null": lambda v: v is None,
}
_NOTES = {"title", "description", "default"}
_COUNTS = ("minLength", "maxLength", "minItems", "maxItems")
_SCHEMAS = {"items": dict, "not": dict, "allOf": list, "oneOf": list}
KEYWORDS = {
    "type",
    "enum",
    "minimum",
    "maximum",
    "uniqueItems",
    "properties",
    "required",
    "additionalProperties",
    *_NOTES,
    *_COUNTS,
    *_SCHEMAS,
}


def schema_problems(schema: Any, where: str = "schema") -> list[str]:
    """What stops ``schema`` from being used; keys starting with ``x-`` are
    notes for the reader."""
    if not isinstance(schema, dict):
        return [f"{where} must be a table"]
    found = [
        f"{where} has the unsupported keyword {key}"
        for key in schema
        if key not in KEYWORDS and not key.startswith("x-")
    ]
    kinds = schema.get("type", [])
    kinds = kinds if isinstance(kinds, list) else [kinds]
    if any(not isinstance(kind, str) or kind not in _TYPES for kind in kinds):
        found.append(f"{where}.type is unknown")
    if "enum" in schema and not (isinstance(schema["enum"], list) and schema["enum"]):
        found.append(f"{where}.enum must be a list with values")
    for key in ("minimum", "maximum"):
        if key in schema and not _TYPES["number"](schema[key]):
            found.append(f"{where}.{key} must be a number")
    for key in _COUNTS:
        if key in schema and not (_TYPES["integer"](schema[key]) and schema[key] >= 0):
            found.append(f"{where}.{key} must be a whole number")
    for key in ("uniqueItems", "additionalProperties"):
        if not isinstance(schema.get(key, False), bool):
            found.append(f"{where}.{key} must be true or false")
    properties = schema.get("properties", {})
    if not isinstance(properties, dict):
        found.append(f"{where}.properties must be a table")
        properties = {}
    required = schema.get("required", [])
    if not isinstance(required, list) or any(not isinstance(r, str) for r in required):
        found.append(f"{where}.required must list names")
    parts = [(f"{where}.{name}", part) for name, part in properties.items()]
    for key, kind in _SCHEMAS.items():
        if key not in schema:
            continue
        if not isinstance(schema[key], kind):
            found.append(f"{where}.{key} has the wrong type")
        elif kind is list:
            parts += [(f"{where}.{key}[{i}]", p) for i, p in enumerate(schema[key])]
        else:
            parts.append((f"{where}.{key}", schema[key]))
    for name, part in parts:
        found += schema_problems(part, name)
    return found


def _same(one: Any, two: Any) -> bool:
    """JSON equality: true isn't 1."""
    return json.dumps(one, sort_keys=True) == json.dumps(two, sort_keys=True)


def check(schema: dict, value: Any, where: str = "input") -> list[str]:
    """Why ``value`` doesn't fit ``schema``. The messages name the place and
    the rule, never the value."""
    kinds = schema.get("type")
    if kinds is not None:
        kinds = kinds if isinstance(kinds, list) else [kinds]
        if not any(_TYPES[kind](value) for kind in kinds):
            return [f"{where} must be of type {' or '.join(kinds)}"]
    found = []
    if "enum" in schema and not any(_same(value, item) for item in schema["enum"]):
        allowed = ", ".join(json.dumps(item) for item in schema["enum"])
        found.append(f"{where} must be one of {allowed}")
    if _TYPES["number"](value):
        if value < schema.get("minimum", value):
            found.append(f"{where} must be at least {schema['minimum']}")
        if value > schema.get("maximum", value):
            found.append(f"{where} must be at most {schema['maximum']}")
    if isinstance(value, str | list):
        unit, least, most = (
            ("characters", "minLength", "maxLength")
            if isinstance(value, str)
            else ("items", "minItems", "maxItems")
        )
        if len(value) < schema.get(least, 0):
            found.append(f"{where} needs at least {schema[least]} {unit}")
        if len(value) > schema.get(most, len(value)):
            found.append(f"{where} allows at most {schema[most]} {unit}")
    if isinstance(value, list):
        if schema.get("uniqueItems") and len(
            {json.dumps(item, sort_keys=True) for item in value}
        ) < len(value):
            found.append(f"{where} has the same item twice")
        if "items" in schema:
            for index, item in enumerate(value):
                found += check(schema["items"], item, f"{where}[{index}]")
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        found += [
            f"{where}.{name} is required"
            for name in schema.get("required", ())
            if name not in value
        ]
        if schema.get("additionalProperties") is False and value.keys() - properties:
            found.append(f"{where} has an unknown field")
        for name, part in properties.items():
            if name in value:
                found += check(part, value[name], f"{where}.{name}")
    for part in schema.get("allOf", ()):
        found += check(part, value, where)
    if "not" in schema and not check(schema["not"], value, where):
        found.append(f"{where}: {schema['not'].get('description') or 'not allowed'}")
    if "oneOf" in schema:
        fits = sum(not check(part, value, where) for part in schema["oneOf"])
        if fits != 1:
            found.append(
                f"{where}: {schema.get('description') or 'exactly one form must fit'}"
            )
    return found


def not_together(*names: str) -> dict:
    """The rule that these fields can't be given together."""
    return {
        "not": {
            "required": list(names),
            "description": f"{' and '.join(names)} can't be used together",
        }
    }
