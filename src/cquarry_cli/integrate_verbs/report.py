"""The plan and result reports the integration verbs share."""

from __future__ import annotations

import sys

from cquarry_cli.db_ops_common import emit_verb_json


def _shown(field: str, value) -> str:
    if field == "series":
        index = value["index"]
        if index is None:
            # A series without an index is a real catalogue state (#530):
            # the plan renders the name alone instead of crashing on
            # the None.
            return str(value["name"])
        return f"{value['name']} #{index:g}"
    if field == "languages":
        return ", ".join(value)
    if field == "pubdate":
        return value[:10]
    if field == "comments":
        return f"{len(value)} characters"
    return str(value)


def _metadata_lines(metadata: dict) -> list[str]:
    """What a merge does with the duplicate's metadata, one line each."""
    lines = [
        f"set {field}: {_shown(field, value)}"
        for field, value in metadata["fill"].items()
    ]
    if metadata["tags"]:
        lines.append("add tags: " + ", ".join(metadata["tags"]))
    lines += [
        f"add identifier {kind}: {value}"
        for kind, value in metadata["identifiers"].items()
    ]
    if metadata["cover"]:
        lines.append("copy the cover")
    lines += [
        f"keep {c['field']}: {_shown(c['field'], c['keeper'])} "
        f"(the duplicate has {_shown(c['field'], c['duplicate'])})"
        for c in metadata["conflicts"]
    ]
    if metadata["not_copied"]:
        lines.append("not copied: " + ", ".join(metadata["not_copied"]))
    return lines or ["no metadata to copy"]


def _print_plan(plans: list[dict], args, title: str) -> int:
    if getattr(args, "format", None) == "json":
        emit_verb_json({"plan": plans})
        return 0
    if getattr(args, "quiet", False):
        return 0
    print(f"{title} ({len(plans)}):")
    for p in plans:
        detail = p.get("detail") or p.get("source") or ""
        if p.get("moves"):
            detail += " moves: " + ", ".join(m["fmt"] for m in p["moves"])
        line = f"  #{p['book']} {p['action']}"
        if detail:
            line += f" {detail}"
        print(line)
        if "metadata" in p:
            for extra in _metadata_lines(p["metadata"]):
                print(f"    {extra}")
    print(
        "\nDry run: nothing executed. Pass --apply to run it "
        "(Calibre closed, --backup-dir outside the library)."
    )
    return 0


def _print_results(plans: list[dict], args, applied: int, failed: int) -> int:
    if getattr(args, "format", None) == "json":
        emit_verb_json({"results": plans, "applied": applied, "failed": failed})
    else:
        quiet = getattr(args, "quiet", False)
        if not quiet:
            print(f"Applied {applied}, failed/skipped {failed}.")
        for p in plans:
            if p.get("result") not in ("applied", "already-so"):
                print(
                    f"  #{p['book']}: {p.get('result')} {p.get('detail', '')}",
                    file=sys.stderr if quiet else sys.stdout,
                )
    return 1 if failed else 0
