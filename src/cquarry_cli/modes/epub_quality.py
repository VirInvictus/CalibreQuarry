"""The EPUB technical-quality report (#374): per-book grades surfaced
from Bindery's versioned quality rubric (bindery >= 1.43.0's
``audit quality``), for stewardship -- locating the worst reading
copies and distinguishing repairable issues from re-source candidates.

Contract shape: CalibreQuarry is the stewardship surface ONLY -- it
resolves scoped books and their EPUB format paths through cquarry's
read-only APIs, shells out to the ``bindery`` CLI (the public verb,
never its code, never a mandatory dependency), and reports the
verdicts. Bindery owns the analyzers, the rubric, and the split
operation; this module never re-grades, never repairs, and never
touches ratings/tags/metadata.db.

Honesty rules: a missing ``bindery`` binary degrades every row to an
explicit ``unavailable (bindery not on PATH)`` -- it never becomes a
clean grade. Report artifacts are cached OUTSIDE the book tree,
keyed by the EPUB's content SHA-256, so a changed file is graded again
(mtime alone is never proof). A Bindery upgrade or a new rubric is not
noticed: ``--epub-quality-refresh`` grades those books again. A missing or unparseable report is ``unknown``, never zero
findings. Nothing here writes metadata.db, EPUBs, or sidecars. The
review queue (``--epub-quality-plan``) drafts Bindery's UNAPPROVED
split plan for one book and prints the reviewed handoff -- ``bindery
plan check`` and ``bindery split`` stay the human's own commands, the
candidate lands outside the book tree, and this module never checks,
approves, splits, or installs anything itself.
"""

from __future__ import annotations

import csv
import json
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from cquarry.db import CalibreDB
from cquarry.helpers import unpipe_author

from cquarry_cli.epub_archive import EpubInspectionError, member_name, read_package
from cquarry_cli.modes.common import emit_json
from cquarry_cli.output import (
    OutputRefusedError,
    open_output,
    outside_library_target,
    validate_output_file,
)
from cquarry_cli.streams import sha256_file

CACHE_DIR = ".cq-quality-cache"
CACHE_SCHEMA_VERSION = 1
_CACHE_MISS = object()
# The review queue's workspace (#374 slice 2): drafted plans and split
# candidates live OUTSIDE the book tree, beside the report cache, and
# nothing in the library itself is ever touched.
WORK_DIR = ".cq-quality-work"
PLAN_DRAFT_TIMEOUT = 120


def _cache_lookup(
    cache_dir: Path, digest: str, rubric_version: int | None
) -> dict[str, Any] | None:
    """The cached report for this exact content digest + rubric, or None."""
    cache_file = cache_dir / f"{digest}.json"
    if not cache_file.is_file():
        return None
    try:
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
    # ValueError covers both a torn JSON line and a non-UTF-8 cache file
    # (UnicodeDecodeError is its subclass): damaged cache entries are
    # cache misses, never a crashed report (#523).
    except ValueError, OSError:
        return None
    if not isinstance(cached, dict):
        return None
    if cached.get("cache_schema_version") != CACHE_SCHEMA_VERSION:
        return None
    if cached.get("content_sha256") != digest:
        return None
    if rubric_version is not None and cached.get("rubric_version") != rubric_version:
        return None
    return cached


def _cache_store(cache_dir: Path, digest: str, report: dict[str, Any]) -> None:
    """Persist one report keyed by content digest. A failure to cache is
    advisory (the report still answers); it must never fail the mode."""
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        entry = {
            "cache_schema_version": CACHE_SCHEMA_VERSION,
            "content_sha256": digest,
            **report,
        }
        (cache_dir / f"{digest}.json").write_text(
            json.dumps(entry, indent=1), encoding="utf-8"
        )
    except OSError:
        pass


def _bindery_quality(
    epub_path: Path, bindery: str
) -> tuple[dict[str, Any] | None, str | None]:
    """Run `bindery audit quality PATH --json TMP` and return
    (report, None) or (None, unavailable-reason). One EPUB per call;
    the subprocess carries no library state and writes nothing."""
    with tempfile.TemporaryDirectory() as td:
        out_file = Path(td) / "quality.json"
        try:
            proc = subprocess.run(
                [
                    bindery,
                    "audit",
                    "quality",
                    str(epub_path),
                    "--json",
                    str(out_file),
                ],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=120,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            return None, f"unavailable ({type(e).__name__})"
        if proc.returncode not in (0, 1):
            return None, f"unavailable (bindery exit {proc.returncode})"
        try:
            envelope = json.loads(out_file.read_text(encoding="utf-8"))
        # ValueError covers a torn line and a non-UTF-8 file alike, the
        # same guard _cache_lookup carries (#523): bindery writes this
        # file itself, but a torn envelope degrades, never crashes.
        except ValueError, OSError:
            return None, "unavailable (unreadable quality report)"
        grade = envelope.get("grade")
        if not isinstance(grade, dict):
            return None, "unavailable (malformed quality report)"
        return grade | {"bindery_version": envelope.get("version")}, None


def _version_output(bindery: str) -> str | None:
    """What ``bindery --version`` prints, or None when it can't run."""
    try:
        probe = subprocess.run(
            [bindery, "--version"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=60,
            check=False,
        )
    except OSError, subprocess.TimeoutExpired:
        return None
    return (probe.stdout or probe.stderr or "").strip()


def _installed_version(bindery: str) -> str | None:
    found = re.search(r"\d+\.\d+\.\d+\S*", _version_output(bindery) or "")
    return found[0] if found else None


def _monolith_keys(report: dict[str, Any]) -> list[str]:
    """The structure-dimension evidence keys that mark a monolith
    candidate (#292's restructuring evidence). Surfaced for a human or
    agent to author a plan against -- never an automatic split."""
    dims = report.get("dimensions") or {}
    structure = dims.get("structure") or {}
    evidence = structure.get("evidence") or []
    return [
        key
        for key in evidence
        if isinstance(key, str)
        and (key.startswith("monolithic") or key == "multi-chapter-docs")
    ]


def _number(value: Any, places: int) -> str:
    """A rubric number for text output; Bindery may leave one out."""
    return f"{value:.{places}f}" if isinstance(value, (int, float)) else "unknown"


def _spine_docs(epub_path: Path) -> list[str]:
    """The spine document archive paths, in spine order. Path listing
    only -- Bindery owns every analyzer; this never reads document
    content, never grades, never judges which document to split."""
    try:
        with zipfile.ZipFile(epub_path) as archive:
            opf_path, opf = read_package(archive)
    except OSError, EpubInspectionError, zipfile.BadZipFile:
        return []
    hrefs = {
        item.get("id"): item.get("href") or "" for item in opf.iterfind(".//{*}item")
    }
    base = posixpath.dirname(opf_path)
    docs: list[str] = []
    for itemref in opf.iterfind(".//{*}itemref"):
        if doc := member_name(hrefs.get(itemref.get("idref") or "", ""), base):
            docs.append(doc)
    return docs


def plan_epub_split(
    db: CalibreDB,
    *,
    book_id: int,
    doc: str | None = None,
    reviewer: str = "",
    fmt: str | None = None,
    output: str | None = None,
    bindery_binary: str | None = None,
    quiet: bool = False,
) -> int:
    """The review queue (#374): draft Bindery's UNAPPROVED split plan
    for one book and print the reviewed handoff. Refusal is exit 2 with
    a stated reason; a drafted plan is exit 0. ``quiet`` prints only the
    plan's path, and a refusal goes to stderr. This verb never checks a
    plan, never approves a boundary, and never splits anything."""
    bindery = bindery_binary or shutil.which("bindery")

    def refuse(reason: str, *, spine: list[str] | None = None) -> int:
        payload: dict[str, Any] = {
            "tool": "calibrequarry",
            "mode": "epub-quality-plan",
            "book_id": book_id,
            "refused": reason,
            "notes": [
                "a refusal never grades, splits, or writes anything",
            ],
        }
        if spine is not None:
            payload["spine_docs"] = spine
        if fmt == "json":
            emit_json(payload, output, db.db_path)
        else:
            stream = sys.stderr if quiet else sys.stdout
            print(f"epub quality plan: refused -- {reason}", file=stream)
            if spine:
                for name in spine:
                    print(f"  {name}", file=stream)
        return 2

    book = db.get_book(book_id)
    if book is None:
        return refuse(f"book {book_id} is not in this library")
    if "EPUB" not in (book["formats"] or []):
        return refuse(f"book {book_id} has no EPUB format to plan against")
    try:
        epub_path = Path(db.get_format_path(book_id, "EPUB", verify=True))
    except OSError, ValueError:
        epub_path = None
    if epub_path is None or not epub_path.is_file():
        return refuse("the catalogued EPUB file is missing on disk")
    try:
        digest = sha256_file(epub_path)
    except OSError as e:
        return refuse(f"could not read the catalogued EPUB: {e}")
    spine = _spine_docs(epub_path)
    if not spine:
        return refuse(
            "the EPUB's spine could not be read (container or OPF unreadable)"
        )
    if doc is None and len(spine) > 1:
        return refuse(
            "this EPUB carries several spine documents; name one with "
            "--epub-quality-plan-doc (the quality report's monolith "
            "evidence points at the culprit)",
            spine=spine,
        )
    if doc is None:
        doc = spine[0]
    if doc not in spine:
        return refuse(f"{doc} is not a spine document of this EPUB", spine=spine)
    if bindery is None:
        return refuse("unavailable (bindery not on PATH); install bindery-cli")

    library_dir = Path(db.db_path).resolve().parent
    plans_dir = library_dir / WORK_DIR / "plans"
    candidates_dir = library_dir / WORK_DIR / "candidates"
    short = digest[:8]
    plan_file = plans_dir / f"book{book_id}-{short}.plan.json"
    if plan_file.is_file():
        return refuse(
            f"{plan_file} already exists and may carry human boundary "
            "edits; move or delete it before redrafting"
        )
    try:
        plans_dir.mkdir(parents=True, exist_ok=True)
        candidates_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return refuse(f"the workspace under {WORK_DIR}/ could not be created ({e})")
    # The split-plan floor (#545) sits here, after every pure refusal:
    # a stale plan file or an unnamed document refuses without probing
    # bindery at all.
    floor_refusal = _plan_floor_refusal(bindery)
    if floor_refusal:
        return refuse(floor_refusal)
    command = [bindery, "plan", "draft", str(epub_path), "--doc", doc]
    if reviewer:
        command += ["--reviewer", reviewer]
    command += ["--json", str(plan_file)]
    candidate = candidates_dir / f"book{book_id}-{short}-split.epub"
    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=PLAN_DRAFT_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        return refuse(f"unavailable ({type(e).__name__} from bindery plan draft)")
    if proc.returncode != 0 or not plan_file.is_file():
        lines = (proc.stderr or proc.stdout or "").strip().splitlines()
        tail = lines[-1] if lines else f"bindery exit {proc.returncode}"
        return refuse(f"bindery plan draft failed: {tail}")
    try:
        with open(plan_file, encoding="utf-8") as plan_stream:
            drafted = json.load(plan_stream)
    except OSError, ValueError:
        drafted = {}
    # Bindery 1.47.7's draft (bindery-cli #368): headings too nested to
    # split at are LEFT OUT, not broken at, and the count rides the plan.
    # Older plans carry neither field; the counts read as unknown-zero
    # there, which the floor refusal above makes unreachable in practice.
    boundaries = sum(
        len(split.get("boundaries") or []) for split in drafted.get("splits") or []
    )
    skipped = drafted.get("nested_headings_skipped", 0)

    check_command = (
        f"bindery plan check {shlex.quote(str(plan_file))} "
        f"{shlex.quote(str(epub_path))}"
    )
    split_command = (
        f"bindery split --plan {shlex.quote(str(plan_file))} "
        f"{shlex.quote(str(epub_path))} --output {shlex.quote(str(candidate))}"
    )
    payload = {
        "tool": "calibrequarry",
        "mode": "epub-quality-plan",
        "book_id": book_id,
        "title": book["title"],
        "epub_sha256": digest,
        "doc": doc,
        "reviewer": reviewer or None,
        "plan_path": str(plan_file),
        "candidate_path": str(candidate),
        "boundaries": boundaries,
        "nested_headings_skipped": skipped,
        "runbook": [check_command, split_command],
        "notes": [
            "the draft plan is UNAPPROVED: review every boundary and set "
            "each boundary's approved flag and approver by hand",
            "bindery split writes a NEW candidate EPUB and never touches "
            "the library; installing a candidate is a separate, gated "
            "decision outside this verb",
            "re-grade afterwards with cquarry --epub-quality --epub-quality-refresh",
        ],
    }
    if fmt == "json":
        emit_json(payload, output, db.db_path)
        return 0
    if quiet:
        print(plan_file)
        return 0
    print(
        f'review queue: book {book_id} "{book["title"][:60]}" '
        f"(epub {short}, spine doc {doc})"
    )
    print(f"  plan drafted: {plan_file}")
    if boundaries == 0:
        # The plain none-case (#545): no review steps for an empty plan.
        print(
            "  the draft holds no boundaries: nothing in this document "
            "splits cleanly, so there is nothing to review; a split plan "
            "is not the fix for this book."
        )
        if skipped:
            print(
                f"  {skipped} heading(s) were left out because they nest "
                "inside elements a split would cut."
            )
        return 0
    print(
        f"  {boundaries} boundary(ies) drafted"
        + (
            f"; {skipped} heading(s) left out (nested inside elements a "
            "split would cut)"
            if skipped
            else ""
        )
    )
    print("  the draft is UNAPPROVED: review every boundary and set each")
    print("  boundary's approved flag and approver by hand, then run, yourself:")
    print(f"    {check_command}")
    print(f"    {split_command}")
    print(f"  the candidate lands beside this plan under {WORK_DIR}/; nothing")
    print("  in the library changes until you install it through the")
    print("  library's own gated write path, then re-grade with")
    print("  --epub-quality-refresh")
    return 0


#: The split-plan floor (#545): bindery-cli #368 fixed the split losing
#: links between new files, breaking markup at headings inside a <div>,
#: and dropping the opf: prefix from author roles and identifier types.
#: A plan drafted before 1.47.7 bakes those losses into the handoff.
_PLAN_FLOOR = (1, 47, 7)


def _plan_floor_refusal(bindery: str) -> str | None:
    """Why ``bindery plan draft`` must not run, or None (#545)."""
    text = _version_output(bindery)
    if text is None:
        return "unavailable (bindery --version failed)"
    found = re.search(r"(\d+)\.(\d+)\.(\d+)", text)
    if found is None:
        return "unavailable (bindery --version was unreadable)"
    version = tuple(int(part) for part in found.groups())
    if version < _PLAN_FLOOR:
        named = ".".join(str(part) for part in version)
        return (
            f"bindery on PATH is {named}, but --epub-quality-plan needs "
            "1.47.7+ (the split that keeps links between the new files, "
            "splits inside <div> headings, and keeps the opf: prefix on "
            "author roles and identifier types); upgrade it "
            "(uv tool upgrade bindery-cli)"
        )
    return None


def _check_csv_target(csv_path: str, output: str | None, db_path: str | None) -> str:
    """Refuse a CSV destination in the library or on top of ``--output``,
    before the sweep runs (#491)."""
    target = outside_library_target(csv_path, db_path)
    if output and os.path.realpath(target) == os.path.realpath(
        os.path.expanduser(output)
    ):
        raise OutputRefusedError(f"{csv_path} is also the --output file")
    if not Path(target).parent.is_dir():
        raise OutputRefusedError(f"the folder of {csv_path} does not exist")
    return validate_output_file(target, db_path, create_parent=False)


def show_epub_quality(
    db: CalibreDB,
    *,
    book_ids: list[int] | None = None,
    fmt: str | None = None,
    output: str | None = None,
    force_refresh: bool = False,
    bindery_binary: str | None = None,
    details: bool = False,
    status_filter: str = "all",
    csv_path: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    quiet: bool = False,
) -> int:
    """Report scoped books' EPUB technical quality, worst first.

    ``csv_path`` exports the full filtered row set as CSV (pagination is
    display-only: the export is the artifact, the window is the view);
    ``limit``/``offset`` page the worst-first order for text and JSON
    rows while every count and the grade distribution stay whole-sweep.
    """
    # Refused before the sweep: a negative window is a usage error, and
    # the old order graded the whole library first (#523).
    if limit is not None and limit < 0:
        print("ERROR: --epub-quality-limit must be >= 0.", file=sys.stderr)
        return 2
    if offset < 0:
        print("ERROR: --epub-quality-offset must be >= 0.", file=sys.stderr)
        return 2
    if csv_path:
        try:
            csv_path = _check_csv_target(csv_path, output, db.db_path)
        except OutputRefusedError as e:
            print(f"ERROR: --epub-quality-csv: {e}", file=sys.stderr)
            return 2
    bindery = bindery_binary or shutil.which("bindery")
    bindery_missing = bindery is None
    books = db.get_all_books()
    by_id = {b["id"]: b for b in books}
    if book_ids is not None:
        if unknown := [i for i in book_ids if i not in by_id]:
            print(f"ERROR: book {unknown[0]} is not in this library.", file=sys.stderr)
            return 2
        scoped = [by_id[i] for i in book_ids]
    else:
        scoped = books

    # Bindery can grade the same file differently after an update, without a
    # new rubric version, so a saved grade is compared by Bindery's own (#575).
    # Asked for at the first saved grade; a fresh one already names it.
    installed: str | None = None
    asked = bindery_missing
    outdated = 0
    rows: list[dict[str, Any]] = []
    counts = {"graded": 0, "non_epub": 0, "cached": 0, "unavailable": 0, "unknown": 0}
    cache_dir: Path | None = None
    db_file = getattr(db, "db_path", None)
    if db_file:
        cache_dir = Path(db_file).resolve().parent / CACHE_DIR
    # The digest finds or stores a grade. With no Bindery and no cache to
    # look in, reading every file would answer nothing.
    hash_files = not bindery_missing or (
        not force_refresh and cache_dir is not None and cache_dir.is_dir()
    )
    paths = db.get_formats_bulk([b["id"] for b in scoped])

    for book in scoped:
        book_id = book["id"]
        row: dict[str, Any] = {
            "id": book_id,
            "title": book["title"],
            "authors": [unpipe_author(a) for a in (book["authors"] or [])],
        }
        if "EPUB" not in (book["formats"] or []):
            row["status"] = "non-epub"
            counts["non_epub"] += 1
            rows.append(row)
            continue
        entry = paths.get(book_id, {}).get("EPUB")
        epub_path = Path(entry["path"]) if entry else None
        if epub_path is None or not epub_path.is_file():
            row["status"] = "unknown"
            row["reason"] = "the catalogued EPUB file is missing on disk"
            counts["unknown"] += 1
            rows.append(row)
            continue
        if not hash_files:
            row["epub_sha256"] = None
            row["status"] = "unavailable"
            row["reason"] = "unavailable (bindery not on PATH)"
            counts["unavailable"] += 1
            rows.append(row)
            continue
        try:
            digest = sha256_file(epub_path)
        except OSError as e:
            row["status"] = "unknown"
            row["reason"] = f"could not read EPUB: {e}"
            counts["unknown"] += 1
            rows.append(row)
            continue
        row["epub_sha256"] = digest

        cached = (
            cache_dir and not force_refresh and _cache_lookup(cache_dir, digest, None)
        )
        # `cached` is False (not None) under --epub-quality-refresh: a
        # forced refresh must re-grade, never grade the bool
        if cached:
            report = cached
            counts["cached"] += 1
            if not asked:
                installed, asked = _installed_version(bindery), True
            # Without Bindery there is nothing to compare with.
            if installed and report.get("bindery_version") != installed:
                row["outdated"] = True
                outdated += 1
        elif bindery_missing:
            row["status"] = "unavailable"
            row["reason"] = "unavailable (bindery not on PATH)"
            counts["unavailable"] += 1
            rows.append(row)
            continue
        else:
            report, reason = _bindery_quality(epub_path, bindery)
            if report is None:
                row["status"] = "unavailable"
                row["reason"] = reason
                counts["unavailable"] += 1
                rows.append(row)
                continue
            if cache_dir is not None:
                _cache_store(cache_dir, digest, report)
            counts["graded"] += 1

        row["status"] = "graded"
        row["grade"] = report.get("grade")
        row["score"] = report.get("score")
        row["confidence"] = report.get("confidence")
        row["profile"] = report.get("profile")
        row["rubric_version"] = report.get("rubric_version")
        row["bindery_version"] = report.get("bindery_version")
        dims = report.get("dimensions") or {}
        row["dimensions"] = {
            name: {
                "score": d.get("score"),
                "known": d.get("known"),
                "evidence": d.get("evidence"),
                "reasons": d.get("reasons"),
                "fatal": d.get("fatal"),
            }
            for name, d in dims.items()
        }
        row["recommendations"] = report.get("recommendations")
        monolith = _monolith_keys(report)
        if monolith:
            row["suspected_monolith"] = True
            row["monolith_evidence"] = monolith
        rows.append(row)

    scoped_total = len(rows)
    if status_filter != "all":
        rows = [r for r in rows if r.get("status") == status_filter]
    graded_rows = [r for r in rows if r.get("grade")]
    graded_rows.sort(
        key=lambda r: r.get("score") if r.get("score") is not None else 101
    )
    rows = graded_rows + [r for r in rows if not r.get("grade")]
    distribution: dict[str, int] = {}
    for row in graded_rows:
        grade = row.get("grade")
        if isinstance(grade, str):
            distribution[grade] = distribution.get(grade, 0) + 1

    # Pagination (display-only) with the house refusal contract: the
    # window rides the worst-first order, every count above stays
    # whole-sweep (#374).
    if limit is not None and limit < 0:
        print("error: --epub-quality-limit must be >= 0.", file=sys.stderr)
        return 2
    if offset < 0:
        print("error: --epub-quality-offset must be >= 0.", file=sys.stderr)
        return 2
    total_filtered = len(rows)
    window = rows[offset:] if offset else list(rows)
    if limit is not None:
        window = window[:limit]

    # The CSV export always covers the FULL filtered set -- pagination
    # is the view, the export is the artifact (#374).
    csv_block: dict[str, Any] | None = None
    if csv_path:
        try:
            with open_output(csv_path, db.db_path) as (handle, _):
                writer = csv.writer(handle)
                writer.writerow(
                    [
                        "id",
                        "title",
                        "authors",
                        "status",
                        "grade",
                        "score",
                        "confidence",
                        "profile",
                        "epub_sha256",
                        "suspected_monolith",
                        "reason",
                        "bindery_version",
                        "outdated",
                    ]
                )
                for row in rows:
                    writer.writerow(
                        [
                            row["id"],
                            row["title"],
                            "; ".join(row.get("authors") or []),
                            row.get("status", ""),
                            row.get("grade") or "",
                            "" if row.get("score") is None else row["score"],
                            "" if row.get("confidence") is None else row["confidence"],
                            row.get("profile") or "",
                            row.get("epub_sha256") or "",
                            "yes" if row.get("suspected_monolith") else "",
                            row.get("reason") or "",
                            row.get("bindery_version") or "",
                            "yes" if row.get("outdated") else "",
                        ]
                    )
        except OSError as exc:
            print(f"ERROR: cannot write {csv_path}: {exc}", file=sys.stderr)
            return 2
        csv_block = {"path": csv_path, "rows_written": len(rows)}

    payload = {
        "tool": "calibrequarry",
        "mode": "epub-quality",
        "counts": counts,
        "grade_distribution": distribution,
        "bindery_available": not bindery_missing,
        "outdated_grades": outdated,
        "books": window,
        "pagination": {
            "offset": offset,
            "limit": limit,
            "total_after_filter": total_filtered,
            "returned": len(window),
        },
        "notes": [
            "grades come from Bindery's rubric and are not EPUBCheck "
            "certification or literary judgment",
            "a missing grade is unknown or unavailable, never clean",
        ],
    }
    if csv_block is not None:
        payload["csv"] = csv_block
    if fmt == "json":
        emit_json(payload, output, db.db_path)
        return 0
    if not quiet:
        print(
            f"epub quality: {counts['graded']} graded, {counts['cached']} cached, "
            f"{counts['non_epub']} non-epub, {counts['unknown']} unknown, "
            f"{counts['unavailable']} unavailable"
        )
        if status_filter != "all":
            print(
                f"  showing {len(rows)} of {scoped_total} rows (status={status_filter})"
            )
        if limit is not None or offset:
            print(
                f"  rows {offset + 1}-{offset + len(window)} of {total_filtered}"
                if window
                else f"  rows beyond {offset} of {total_filtered} (empty window)"
            )
        if csv_block is not None:
            print(f"  csv: {csv_block['path']} ({csv_block['rows_written']} rows)")
        if distribution:
            histogram = ", ".join(f"{g}: {n}" for g, n in sorted(distribution.items()))
            print(f"  grades: {histogram}")
        if outdated:
            print(
                f"  {outdated} saved grade(s) come from another Bindery than the "
                f"installed {installed}; --epub-quality-refresh grades again"
            )
        if bindery_missing:
            print(
                "  bindery is not on PATH: grades are unavailable (install "
                "bindery-cli, or check PATH)"
            )
    for row in window:
        if row.get("grade"):
            line = (
                f"  [{row['id']}] {row['title'][:50]}: grade {row['grade']} "
                f"({_number(row['score'], 1)}, {row['profile']}, "
                f"confidence {_number(row['confidence'], 2)})"
            )
            if row.get("suspected_monolith"):
                line += " [monolith candidate]"
            if row.get("outdated"):
                line += f" [Bindery {row['bindery_version'] or 'version not saved'}]"
            print(line)
            if details:
                for name, d in (row.get("dimensions") or {}).items():
                    for reason in d.get("reasons") or []:
                        print(f"    {name}: {reason}")
                for rec in row.get("recommendations") or []:
                    print(f"    recommendation: {rec}")
        else:
            print(
                f"  [{row['id']}] {row['title'][:50]}: {row['status']}"
                + (f" ({row.get('reason')})" if row.get("reason") else "")
            )
    return 0
