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
keyed by the EPUB's content SHA-256 plus the rubric/tool versions the
report carries, so a changed file, a rubric bump, or a bindery
upgrade invalidates stale results by key (mtime alone is never
proof). A missing or unparseable report is ``unknown``, never zero
findings. Nothing here writes metadata.db, EPUBs, or sidecars; the
review queue's split handoff is a later slice (bindery's own
plan/check/split verbs are the reviewed path, already shipped).
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from cquarry.db import CalibreDB

from cquarry_cli.modes.common import emit_json

CACHE_DIR = ".cq-quality-cache"
CACHE_SCHEMA_VERSION = 1
_CACHE_MISS = object()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _cache_lookup(
    cache_dir: Path, digest: str, rubric_version: int | None
) -> dict[str, Any] | None:
    """The cached report for this exact content digest + rubric, or None."""
    cache_file = cache_dir / f"{digest}.json"
    if not cache_file.is_file():
        return None
    try:
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
    except json.JSONDecodeError, OSError:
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
        except json.JSONDecodeError, OSError:
            return None, "unavailable (unreadable quality report)"
        grade = envelope.get("grade")
        if not isinstance(grade, dict):
            return None, "unavailable (malformed quality report)"
        return grade, None


def show_epub_quality(
    db: CalibreDB,
    *,
    book_ids: list[int] | None = None,
    fmt: str | None = None,
    output: str | None = None,
    force_refresh: bool = False,
    bindery_binary: str | None = None,
) -> int:
    """Report scoped books' EPUB technical quality, worst first."""
    bindery = bindery_binary or shutil.which("bindery")
    bindery_missing = bindery is None
    books = db.get_all_books()
    by_id = {b["id"]: b for b in books}
    if book_ids:
        scoped = [by_id[i] for i in book_ids if i in by_id]
    else:
        scoped = books

    rows: list[dict[str, Any]] = []
    counts = {"graded": 0, "non_epub": 0, "cached": 0, "unavailable": 0, "unknown": 0}
    cache_dir: Path | None = None
    db_file = getattr(db, "db_path", None)
    if db_file:
        cache_dir = Path(db_file).resolve().parent / CACHE_DIR

    for book in scoped:
        book_id = book["id"]
        row: dict[str, Any] = {
            "id": book_id,
            "title": book["title"],
            "authors": [
                a.split("|")[-1] if "|" in str(a) else str(a)
                for a in (book["authors"] or [])
            ],
        }
        if "EPUB" not in (book["formats"] or []):
            row["status"] = "non-epub"
            counts["non_epub"] += 1
            rows.append(row)
            continue
        try:
            epub_path = Path(db.get_format_path(book_id, "EPUB", verify=True))
        except OSError, ValueError:
            epub_path = None
        if epub_path is None or not epub_path.is_file():
            row["status"] = "unknown"
            row["reason"] = "the catalogued EPUB file is missing on disk"
            counts["unknown"] += 1
            rows.append(row)
            continue
        digest = _sha256_file(epub_path)
        row["epub_sha256"] = digest

        cached = (
            cache_dir and not force_refresh and _cache_lookup(cache_dir, digest, None)
        )
        if cached is not None:
            report = cached
            counts["cached"] += 1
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
        dims = report.get("dimensions") or {}
        row["dimensions"] = {
            name: {
                "score": d.get("score"),
                "known": d.get("known"),
                "evidence": d.get("evidence"),
            }
            for name, d in dims.items()
        }
        row["recommendations"] = report.get("recommendations")
        rows.append(row)

    graded_rows = [r for r in rows if r.get("grade")]
    graded_rows.sort(
        key=lambda r: r.get("score") if r.get("score") is not None else 101
    )
    rows = graded_rows + [r for r in rows if not r.get("grade")]

    payload = {
        "tool": "calibrequarry",
        "mode": "epub-quality",
        "counts": counts,
        "bindery_available": not bindery_missing,
        "books": rows,
        "notes": [
            "grades come from Bindery's rubric and are not EPUBCheck "
            "certification or literary judgment",
            "a missing grade is unknown or unavailable, never clean",
        ],
    }
    if fmt == "json":
        emit_json(payload, output, db.db_path)
        return 0
    print(
        f"epub quality: {counts['graded']} graded, {counts['cached']} cached, "
        f"{counts['non_epub']} non-epub, {counts['unknown']} unknown, "
        f"{counts['unavailable']} unavailable"
    )
    if bindery_missing:
        print(
            "  bindery is not on PATH: grades are unavailable (install "
            "bindery-cli, or check PATH)"
        )
    for row in rows:
        if row.get("grade"):
            print(
                f"  [{row['id']}] {row['title'][:50]}: grade {row['grade']} "
                f"({row['score']:.1f}, {row['profile']}, "
                f"confidence {row['confidence']:.2f})"
            )
        else:
            print(
                f"  [{row['id']}] {row['title'][:50]}: {row['status']}"
                + (f" ({row.get('reason')})" if row.get("reason") else "")
            )
    return 0
