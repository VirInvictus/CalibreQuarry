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


_ANNOTATION_REASONS = {
    "no_format": "the keeper doesn't have that format",
    "file_missing": "one of the two files is missing",
    "file_differs": "the keeper's file is a different one",
    "unreadable": "they can't be read",
}


def _loss_line(problem: dict, annotations: dict) -> str:
    """One thing a merge can't carry over, in words."""
    name, reason = problem["name"], problem["reason"]
    if problem["kind"] != "annotations":
        return f"{name}: {reason}"
    counts = [
        row
        for row in annotations["uncarried"]
        if (row["format"], row["reason"]) == (name, reason)
    ]
    found = {
        what: sum(row.get(key, 0) for row in counts)
        for what, key in (
            ("highlight(s)", "highlights"),
            ("bookmark(s)", "bookmarks"),
            ("unreadable annotation(s)", "count"),
        )
    }
    marks = " and ".join(f"{n} {what}" for what, n in found.items() if n)
    return f"{name}: {marks}, and {_ANNOTATION_REASONS.get(reason, reason)}"


def _carry_lines(plan: dict) -> list[str]:
    """The files, highlights and bookmarks a merge copies, refuses or loses."""
    lines = [
        f"copy {row['path']}"
        + (f" as {row['written_as']}" if row["written_as"] != row["path"] else "")
        for row in plan["files"]
    ]
    annotations = plan["annotations"]
    if annotations["written"]:
        lines.append(f"copy {annotations['written']} highlight(s) and bookmark(s)")
    for word, key in (("can't merge", "problems"), ("lost", "lost")):
        # Two readers' marks in one format make the same line twice.
        lines += dict.fromkeys(
            f"{word}: {_loss_line(problem, annotations)}" for problem in plan[key]
        )
    return lines


def _print_plan(plans: list[dict], args, title: str, *, refusal_hint: str = "") -> int:
    """Print a plan. Exit 1 when it has ``problems`` that stop an apply."""
    refused = any(p.get("problems") for p in plans)
    if getattr(args, "format", None) == "json":
        emit_verb_json({"plan": plans})
        return int(refused)
    if getattr(args, "quiet", False):
        for p in plans:
            for problem in p.get("problems", ()):
                line = _loss_line(problem, p["annotations"])
                print(f"  #{p['book']}: {line}", file=sys.stderr)
        return int(refused)
    print(f"{title} ({len(plans)}):")
    for p in plans:
        detail = p.get("detail") or p.get("source") or ""
        if p.get("moves"):
            detail += " moves: " + ", ".join(m["fmt"] for m in p["moves"])
        line = f"  #{p['book']} {p['action']}"
        if detail:
            line += f" {detail}"
        print(line)
        if "files" in p:
            for extra in _carry_lines(p):
                print(f"    {extra}")
        if "metadata" in p:
            for extra in _metadata_lines(p["metadata"]):
                print(f"    {extra}")
    if refused:
        print(f"\nDry run: --apply would refuse this. {refusal_hint}".rstrip())
        return 1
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
