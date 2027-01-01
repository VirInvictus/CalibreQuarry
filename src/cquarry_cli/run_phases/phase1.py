"""Phase 1: vet a downloads directory into an acquisition manifest.

The bodies here were ``cquarry_cli.run``'s until the #153 split; the
run module stays the import and patch surface. The seam rule: every
name tests patch on ``cquarry_cli.run`` is referenced through the
facade (``run.<name>``) at call time, so
``mock.patch("cquarry_cli.run.<name>")`` keeps intercepting. Never
import those helpers directly here.
"""

from __future__ import annotations

import csv
import fnmatch
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from datetime import datetime
from itertools import count
from pathlib import Path
from typing import Any

from cquarry_cli import VERSION, manifest, run
from cquarry_cli.acquisition import fingerprint, json_digest
from cquarry_cli.intake import (
    audit_drm,
    check_pdf,
    screen_duplicate,
    stamp_pdf,
)
from cquarry_cli.intake.common import file_operand
from cquarry_cli.intake.extract_stamp_evidence import printed_isbns
from cquarry_cli.output import OutputRefusedError, open_output, validate_output_file

_EBOOK_EXTS = (".epub", ".pdf", ".mobi", ".azw3", ".djvu")

#: screen_duplicate.py's own screenable set (its EBOOK_EXTENSIONS). run.py
#: pre-filters the inventory with it so the screener only ever sees files it
#: screens: a djvu-only tree is a clean screen, not the script's exit-2
#: "no ebook files to screen" error. Keep the two sets in step.
_SCREEN_EXTS = (".epub", ".pdf", ".mobi", ".azw3")

#: The stamping path's filename convention, decided 2026-09-10 (roadmap
#: :902): "Author - Title". The stamp writer (_drive_stamp) emits exactly
#: these values and the observed corpus confirms the direction (libgen.li
#: names its files "[Series] Author - Title (year, publisher) - site").
#: Calibre's own filename fallback guesses the OPPOSITE order ("Title -
#: Author"; probed 2026-09-10: a metadata-less "Brian Jacques -
#: Mossflower.pdf" imports as Title "Brian Jacques"), and stamp_pdf's
#: preview deliberately mirrors that opposite guess because it previews
#: what an unstamped import would do. The seeds are mechanical and the
#: manifest review corrects them before signing either way.
_FILENAME_STAMP = re.compile(r"^(?P<author>.+?)\s+-\s+(?P<title>.+?)$")


def _now_stamp() -> str:
    return datetime.now().strftime("%Y-%m-%d")


# ---------------------------------------------------------------------------
# phase 1: vet a downloads directory, emit the manifest + report
# ---------------------------------------------------------------------------


#: Directory names the intake walk always prunes. A batch rooted in one
#: of these directories still vets its own files.
_RESERVED_DIRS = frozenset({"_quarantine", "_stamp_backups", "completed"})


def _excluded(parts, name: str, exclude_dirs, exclude_globs) -> bool:
    """Whether the exclusions drop this file; ``parts`` are its folders."""
    return any(part in exclude_dirs for part in parts) or any(
        fnmatch.fnmatchcase(name.lower(), str(pattern).lower())
        for pattern in exclude_globs
    )


def _walk(
    downloads_dir: str,
    exclude_dirs: Sequence[str] = (),
    exclude_globs: Sequence[str] = (),
) -> tuple[list[str], list[str]]:
    """(kept, dropped) ebook files under a downloads directory.

    ``exclude_dirs`` matches a directory NAME at any depth below the root:
    every ebook beneath one is dropped (issue #230: a homework folder
    inside the batch root no longer lands in the vetting manifest).
    ``exclude_globs`` drops files by a case-insensitive glob on the file
    name. The reserved directories are pruned outright, as before; the
    dropped list is what the exclusions removed, for the verb's summary."""
    files: list[str] = []
    dropped: list[str] = []
    for dirpath, dirnames, filenames in os.walk(downloads_dir):
        # Prune reserved children. A batch rooted in one of these
        # directories still vets its own files.
        dirnames[:] = [name for name in dirnames if name not in _RESERVED_DIRS]
        relative = os.path.relpath(dirpath, downloads_dir)
        parts = [] if relative == os.curdir else relative.split(os.sep)
        for name in sorted(filenames):
            if os.path.splitext(name)[1].lower() not in _EBOOK_EXTS:
                continue
            path = os.path.join(dirpath, name)
            if _excluded(parts, name, exclude_dirs, exclude_globs):
                dropped.append(path)
            else:
                files.append(path)
    return sorted(files), sorted(dropped)


def _inventory(
    downloads_dir: str,
    exclude_dirs: Sequence[str] = (),
    exclude_globs: Sequence[str] = (),
) -> list[str]:
    return run._walk(downloads_dir, exclude_dirs, exclude_globs)[0]


def _exclusion_refusal(
    exclude_dirs: Sequence[str], exclude_globs: Sequence[str]
) -> str | None:
    """The usage message for an exclusion value that can never match, or
    None. ``--exclude-dir`` is compared against whole directory names and
    ``--exclude`` against the bare file name, so a path, ``.`` or ``..``,
    an empty value, or one padded with whitespace would exclude nothing;
    the door refuses it instead of a run that lists zero exclusions."""

    def never_matches(value: object) -> str | None:
        text = str(value)
        if (
            not text.strip()
            or text != text.strip()
            or os.sep in text
            or (os.altsep and os.altsep in text)
            or text in (os.curdir, os.pardir)
        ):
            return text
        return None

    for name in exclude_dirs:
        bad = never_matches(name)
        if bad is not None:
            return (
                "--exclude-dir takes a directory name, not a path, and "
                f"refuses an empty or whitespace-padded value (got {bad!r})"
            )
    for pattern in exclude_globs:
        bad = never_matches(pattern)
        if bad is not None:
            return (
                "--exclude is matched against the file name alone, so it "
                "takes a glob with no path separator and no padding "
                f"whitespace (got {bad!r})"
            )
    return None


def _stamps_from_filename(path: str) -> dict[str, Any]:
    """Filename-derived seed stamps (mechanical fixes only; the manifest is
    editable before signing, and phase 3 curates the real metadata).

    Reads "Author - Title" (the stamping path's convention; see
    _FILENAME_STAMP), never Calibre's opposite "Title - Author" import
    guess."""
    stem = os.path.splitext(os.path.basename(path))[0]
    stamp: dict[str, Any] = {"title": stem, "authors": []}
    m = _FILENAME_STAMP.match(stem)
    if m:
        author = m.group("author").replace("_", " ").strip()
        title = m.group("title").replace("_", " ").strip()
        if author and title:
            stamp = {
                "title": title,
                "authors": [a.strip() for a in author.split(",") if a.strip()],
            }
    return stamp


def _stamps_from_embedded(path: str) -> dict[str, Any] | None:
    """The file's embedded metadata as seed stamps, through the shared
    parser (#327). Non-empty embedded fields win over the filename parse
    (the merge is the caller's); ISBN is deliberately never seeded --
    embedded identifiers are misidentification-prone, and the filename
    never seeded one either. Returns None when ebook-meta is missing or
    the file cannot be read; an empty dict means the read succeeded and
    carried nothing usable. See ``intake.common.ebook_meta_seed`` for
    the display rules and the ``run._run`` patch seam."""
    from cquarry_cli.intake.common import ebook_meta_seed

    return ebook_meta_seed(path, include_tags=False)


#: Filename-evidence provenance seeds, mapped onto the library's #source
#: vocabulary (the 2026-09-06 decision binds phase 2's cc6 stamp to the
#: manifest's provenance). Observed download naming, 2026-09-08 and
#: 2026-09-10 runs: "(z-library.sk, 1lib.sk, z-lib.sk)" site suffixes, the
#: "-- Anna's Archive" trailer, and libgen.li. The trailer names its source
#: outright; libgen.* is the enum's "Library Genesis". The Z-Library enum
#: decision landed 2026-09-12, and the value was renamed to Brandon's
#: entry spelling `Z-Lib` on 2026-09-13 (observed in the library 2026-09-14:
#: the enum no longer carries the old 3.40-era "Z-Library" string), so the
#: seeder tracks `Z-Lib` -- the value must exist in the library's #source
#: enum BEFORE phase 2 stamps it (enum validation refuses unknown values,
#: deliberately loudly). A name carrying no marker seeds `Z-Lib` too, per
#: the standing 2026-10-12 ruling: the corpus arrives via Z-Lib whatever
#: its naming, so the ruling leaves no None case -- marker files seed
#: their site, bare names seed Z-Lib, and the review step verifies the
#: seed instead of hand-writing it (the old None made every wave carry
#: the same hand correction into the mint pass; issue #23).
_PROVENANCE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"anna[’']s\s+archive", re.IGNORECASE), "Anna's Archive"),
    (re.compile(r"\b(?:z[\s_-]?lib(?:rary)?|1lib)\b", re.IGNORECASE), "Z-Lib"),
    (re.compile(r"\blibgen\b", re.IGNORECASE), "Library Genesis"),
    (re.compile(r"\bwelib\.(?:gl|org)\b(?!\.\w)", re.IGNORECASE), "Z-Lib"),
)

_PROVENANCE_BARE_DEFAULT = "Z-Lib"


def _provenance_from_filename(path: str) -> str:
    """Filename-derived seed provenance (always a #source value; the
    standing 2026-10-12 ruling leaves no None case), surfaced in the
    manifest for the review step to verify exactly like the stamps;
    phase 2 stamps cc6 from the reviewed value."""
    stem = os.path.splitext(os.path.basename(path))[0]
    for pattern, source in _PROVENANCE_PATTERNS:
        if pattern.search(stem):
            return source
    return _PROVENANCE_BARE_DEFAULT


def _duplicate_of(refusals: dict[str, dict[str, object]] | None):
    """The machine-readable duplicate anchor behind the refused file
    (issue #74): the matched library book's id when the hit is a library
    hit, the matched sibling's path when the hit is within-batch, and
    None when the seam carried no breakdown (a mocked screen or a future
    shape change) — the detail prose stays the full story either way."""
    if not refusals:
        return None
    hits = refusals.get("library") or []
    if hits:
        try:
            return int(hits[0].get("id"))
        except TypeError, ValueError:
            return None
    batch = refusals.get("batch") or []
    if batch:
        return str(batch[0])
    return None


def _duplicate_detail(refusals: dict[str, dict[str, object]] | None) -> str:
    """The duplicate decision's detail, split by the screen's two refusal
    classes (issue #18). The JSON report always carried the split; the
    single hard-coded string ("matches an existing library book") sent
    triage hunting through the library for a hit that was actually the
    other file in the same batch. Library hits name the held book; batch
    hits name the sibling file; when both fire the detail says both.
    Since issue #30 (3.68.0) each named match also quotes its BASIS when
    the screen reported one: "on isbn <value>" / "on asin <value>" /
    "on title+author (...)" for library hits, and the batch sibling's
    entry from the report's `batch_duplicate_basis` map as a parenthesized
    suffix — the binding evidence that made the CQ#28 junk-identifier pair
    and the seven-volume stamp collapse diagnosable from the decision
    alone. A refusal without the basis (a mocked seam) renders exactly as
    before."""
    if not refusals:
        # A mocked seam (or a future shape change) that records a refusal
        # without the breakdown: neutral, never a guess about which class.
        return "duplicate detected by the screen (class breakdown unavailable)"
    bits = []
    hits = refusals.get("library") or []
    if hits:
        named = "; ".join(
            f"#{h.get('id')} {h.get('title') or ''}".strip()
            + (f" (matched on {h['basis']})" if h.get("basis") else "")
            for h in hits
        )
        bits.append(f"matches an existing library book: {named}")
    batch = refusals.get("batch") or []
    if batch:
        basis = refusals.get("basis") or {}
        named = ", ".join(
            os.path.basename(str(p))
            + (
                f" ({basis[str(p)]})"
                if isinstance(basis, dict) and str(p) in basis
                else ""
            )
            for p in batch
        )
        bits.append(f"matches another file in this batch: {named}")
    return (
        "; ".join(bits)
        if bits
        else ("duplicate detected by the screen (class breakdown unavailable)")
    )


def _screen_duplicates(
    files: list[str],
    db_path: str,
    notes: dict[str, dict[str, list]] | None = None,
    refusals: dict[str, dict[str, object]] | None = None,
) -> set[str]:
    """screen_duplicate.py --format json over the inventoried files: the
    paths with a library or within-batch duplicate hit.

    The JSON report is a bare list holding EVERY screened file, so only
    records with hits count as duplicates. An unparseable report is a hard
    error: silence here would approve files the screen never judged.
    When `notes` is given it receives the screen's advisory pairs per path
    (related containment candidates and multi-volume set siblings): these
    are never refusals, but the manifest records them so the review pass
    sees what the screen saw. Related notes carry the screen's `basis`
    when the descriptor or the report's `batch_related_basis` map named
    one (issue #48's title-only lane), absent for the older author-gated
    pairs, whose shape stays byte-identical. When `refusals` is given it
    receives the
    screen's refusal evidence per path (the library_hits descriptors and
    the batch_duplicates paths), the split the duplicate decision's detail
    quotes (issue #18), plus the report's `batch_duplicate_basis` map as
    `basis` when present — the match evidence the detail suffixes (issue
    #30)."""
    if not files:
        return set()
    proc = run.capture(
        screen_duplicate.main, [*files, "--db", db_path, "--format", "json"]
    )
    if proc.returncode not in (0, 1):
        raise RuntimeError(f"screen_duplicate failed: {proc.stderr.strip()}")
    try:
        records = json.loads(proc.stdout)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"screen_duplicate report unreadable: {e}") from e
    if not isinstance(records, list):
        raise RuntimeError(
            "screen_duplicate report is not the documented list shape: "
            f"{type(records).__name__}"
        )
    if notes is not None:
        titles = {
            r["file"]: r.get("title") or ""
            for r in records
            if isinstance(r, dict) and isinstance(r.get("file"), str)
        }
        for record in records:
            if not isinstance(record, dict) or not isinstance(record.get("file"), str):
                continue
            entry: dict[str, list] = {}
            for hit in record.get("related_hits") or []:
                if isinstance(hit, dict):
                    note = {
                        "with": f"#{hit.get('id')}",
                        "title": hit.get("title") or "",
                    }
                    if hit.get("basis"):
                        note["basis"] = hit["basis"]
                    entry.setdefault("related", []).append(note)
            rel_basis = record.get("batch_related_basis")
            for other in record.get("batch_related") or []:
                note = {"with": other, "title": titles.get(other, "")}
                if isinstance(rel_basis, dict) and other in rel_basis:
                    note["basis"] = rel_basis[other]
                entry.setdefault("related", []).append(note)
            for other in record.get("batch_volumes") or []:
                entry.setdefault("volumes", []).append(
                    {"with": other, "title": titles.get(other, "")}
                )
            if entry:
                notes[record["file"]] = entry
    if refusals is not None:
        for record in records:
            if not isinstance(record, dict) or not isinstance(record.get("file"), str):
                continue
            refusal: dict[str, object] = {}
            hits = record.get("library_hits")
            if isinstance(hits, list) and hits:
                refusal["library"] = [h for h in hits if isinstance(h, dict)]
            batch = record.get("batch_duplicates")
            if isinstance(batch, list) and batch:
                refusal["batch"] = batch
            if refusal:
                basis = record.get("batch_duplicate_basis")
                if isinstance(basis, dict) and basis:
                    refusal["basis"] = basis
                refusals[record["file"]] = refusal
    return {
        record["file"]
        for record in records
        if isinstance(record, dict)
        and isinstance(record.get("file"), str)
        and (record.get("library_hits") or record.get("batch_duplicates"))
    }


def _drm_verdicts(downloads_dir: str) -> dict[str, str]:
    """audit_drm.py over the directory, as path -> verdict class. ERROR
    rows carry the audit's own parse failure after the class
    (`ERROR: bad zip: File is not a zip file`) so the quarantine reason
    can name the cause; issue #15's live class was a 0-byte download
    whose dead-file truth was dropped here and the file surfaced as the
    misleading `DRM: ERROR`. Every other status stays the bare class."""
    verdicts: dict[str, str] = {}
    with tempfile.TemporaryDirectory(prefix="cquarry-drm-") as scratch:
        csv_path = Path(scratch) / "audit.csv"
        proc = run.capture(audit_drm.main, [downloads_dir, "--csv", str(csv_path)])
        if proc.returncode not in (0, 1):
            raise RuntimeError(f"audit_drm failed: {proc.stderr.strip()}")
        if csv_path.exists():
            with csv_path.open(newline="", encoding="utf-8") as stream:
                for row in csv.DictReader(stream):
                    status = row.get("status") or row.get("kind") or "scan"
                    if (
                        status in (audit_drm.ERROR, audit_drm.UNVERIFIED)
                        and (row.get("detail") or "").strip()
                    ):
                        status = f"{status}: {row['detail'].strip()}"
                    verdicts[row["path"]] = status
    return verdicts


def _pdf_battery(files: list[str]) -> dict[str, Any]:
    """check_pdf.py over the inventory's PDF/DJVU files (the phase-1
    battery: header, pages, qpdf real-vs-benign, fonts, text layer). The
    targets come from the same recursive inventory everything else uses,
    not a top-level re-scan that misses nested files."""
    targets = [f for f in files if os.path.splitext(f)[1].lower() in (".pdf", ".djvu")]
    if not targets:
        return {}
    fd, out = tempfile.mkstemp(prefix="cq-pdf-battery-", suffix=".json")
    os.close(fd)
    try:
        proc = run.capture(check_pdf.main, [*targets, "--json", out])
        # Exit codes are check_pdf's: 0 clean, 1 structural findings (the
        # normal trouble outcome, report still written), 2 a file it
        # could not read at all.
        if proc.returncode not in (0, 1):
            raise RuntimeError(f"check_pdf failed: {proc.stderr.strip()}")
        try:
            with open(out, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            raise RuntimeError(f"check_pdf report unreadable: {e}") from e
    finally:
        os.unlink(out)
    return {r["path"]: r for r in data.get("files", []) if isinstance(r, dict)}


def _bindery_version(bindery: str) -> tuple[int, ...] | None:
    """Parse `bindery --version` (it prints ``bindery 0.45.0``) into a
    comparable tuple, or None when it cannot be run or parsed."""
    try:
        proc = run._run([bindery, "--version"], timeout=30)
    except OSError, subprocess.TimeoutExpired:
        return None
    text = (proc.stdout or proc.stderr).strip()
    m = re.search(r"(\d+(?:\.\d+)*)", text)
    if not m:
        return None
    return tuple(int(part) for part in m.group(1).split("."))


#: The oldest bindery whose phase-1 report this code trusts: every repair
#: record must carry the structured fix breakdown (v0.45.0), the decision
#: split and per-book ``applied`` field (v1.3.0), measured-residual
#: ``nochange`` semantics (v1.3.2, bindery issue #62: a ``nochange`` book
#: carrying residual epubcheck errors/fatals reclassifies its top-level
#: status to ``problem`` instead of ``clean``), and the accepted-repair
#: residual rollup (v1.9.8, bindery PR #152, issue #222: an ``accept``
#: repair that still leaves validation errors is a ``problem`` book too).
#: Against an older PATH binary either class reads ``clean`` and is
#: auto-approved for import, so too old is a hard error, not a downgrade.
#: v1.26.1 adds the candidate digest that phase 2 compares (issue #413).
#: v1.36.1 pins the expanded opt-in repair set the intake and
#: post-import sweeps exercise: v1.33.0-v1.36.0 added fourteen
#: deterministic flags, and ``run phase1``/``run phase3`` invoke them
#: through bindery's ``--all`` (issue #423).
#: v1.47.0 pins the lossy-marker vocabulary the public
#: LOSSY_REPAIR_MARKERS surface publishes (issue #543): the 1.47.x line
#: reclassified ``missing_file_hrefs_stripped`` structural and grew the
#: structural repair set whose members the phase-2 consent drive now
#: names per record.
_BINDERY_MIN_VERSION = (1, 47, 0)


def _bindery_phase1(downloads_dir: str, *, apply_lossy: bool) -> dict[str, Any]:
    """bindery run phase1 --json FILE (the EPUB slice). Read-only unless the
    signed-consent flag is passed (phase 2's repair step uses that).

    Exit codes are bindery's library contract: 0 all-clean, 2 trouble found
    (the normal outcome over a directory holding any problem book; the
    report is still written), 1 an epub-less tree (no report; the slice
    is simply unavailable) or -- with EPUBs present anywhere under the
    tree -- a real invocation failure, which raises (issue #83). Any
    other code, or a missing report behind 0/2 -- an entry point too
    old to know the run verb -- is a hard error."""
    bindery = shutil.which("bindery")
    if bindery is None:
        return {}
    version = _bindery_version(bindery)
    if version is None or version < _BINDERY_MIN_VERSION:
        found = ".".join(str(part) for part in version) if version else "unreadable"
        raise RuntimeError(
            f"bindery on PATH is {found}, but the lossy-consent mirror needs "
            f"{_BINDERY_MIN_VERSION[0]}.{_BINDERY_MIN_VERSION[1]}."
            f"{_BINDERY_MIN_VERSION[2]}+ (the expanded opt-in repair set the "
            "intake and post-import sweeps exercise, the structured fix "
            "records, the accepted-repair residual reporting and the "
            "candidate digests); upgrade it (uv tool upgrade bindery-cli)"
        )
    fd, report = tempfile.mkstemp(prefix="bindery-phase1-", suffix=".json")
    os.close(fd)
    try:
        cmd = [bindery, "run", "phase1", downloads_dir, "--json", report]
        # Streamed (issue #544): the sweep is the one 10-15 minute window
        # with no heartbeat of its own, so bindery's own progress bars go
        # straight through to the caller's stderr and the run log never
        # goes silent. Failure detail below reads `or ""` for that.
        proc = run._run(
            cmd + (["--apply-lossy"] if apply_lossy else []),
            timeout=3600,
            stream=True,
        )
        if proc.returncode == 1:
            # Bindery's 1 covers BOTH "no EPUBs in the tree" (a vacuous
            # slice, the historical shape this mirror treated as
            # unavailable) and a real invocation failure (epubcheck
            # missing from PATH, bad arguments, an unreadable directory)
            # -- conflating them approved every EPUB unvetted (issue
            # #83). EPUBs present + exit 1 is a hard error now. The
            # probe walks RECURSIVELY (bindery's own epub-less test and
            # this repo's inventory are both recursive; a flat os.listdir
            # re-opened the hole for every batch staged in subdirs).
            has_epubs = False
            if os.path.isdir(downloads_dir):
                for root, _dirs, names in os.walk(downloads_dir):
                    if any(n.lower().endswith(".epub") for n in names):
                        has_epubs = True
                        break
            if has_epubs:
                raise RuntimeError(
                    "bindery run phase1 exited 1 (an invocation error: "
                    "epubcheck missing from PATH, bad arguments, or an "
                    "unreadable directory) with EPUBs present; fix the "
                    "environment before vetting: "
                    f"{(proc.stderr or '').strip() or (proc.stdout or '').strip()}"
                )
            return {}
        if proc.returncode not in (0, 2):
            raise RuntimeError(
                f"bindery run phase1 failed: {(proc.stderr or '').strip()}"
            )
        try:
            with open(report, encoding="utf-8") as f:
                shape = json.load(f)
            if isinstance(shape, dict):
                shape["bindery_version"] = ".".join(str(part) for part in version)
            return shape
        except (OSError, json.JSONDecodeError) as e:
            raise RuntimeError(
                f"bindery run phase1 ended {proc.returncode} but wrote no "
                f"readable report (is the bindery on PATH run-verb capable?): {e}"
            ) from e
    finally:
        os.unlink(report)


def _replace_repaired_epub(staged: Path, destination: Path) -> None:
    with tempfile.TemporaryDirectory(
        prefix=".cquarry-repair-", dir=destination.parent
    ) as temp_dir:
        temp_file = Path(temp_dir) / destination.name
        shutil.copy2(staged, temp_file)
        os.replace(temp_file, destination)


def _remap_bindery_report(value: Any, stage: str, downloads: str) -> Any:
    """Translate nested report paths, including decision text, to the input tree."""
    if isinstance(value, dict):
        return {
            key: _remap_bindery_report(item, stage, downloads)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_remap_bindery_report(item, stage, downloads) for item in value]
    if isinstance(value, str):
        if value == stage:
            return downloads
        return value.replace(f"{stage}{os.sep}", os.path.join(downloads, ""))
    return value


def _vet_bindery_inventory(
    downloads_dir: str,
    files: list[str],
    *,
    apply_lossy: bool,
    reviewed_sources: dict | None = None,
) -> dict[str, Any]:
    epubs = [Path(path) for path in files if Path(path).suffix.lower() == ".epub"]
    if not epubs:
        return {}
    with tempfile.TemporaryDirectory(prefix="cquarry-vet-") as staging_dir:
        # Bindery reports the canonical staging root even when TMPDIR is a link.
        stage = os.path.realpath(staging_dir)
        staged = {}
        for path in epubs:
            staged_path = Path(stage) / path.relative_to(downloads_dir)
            staged_path.parent.mkdir(parents=True, exist_ok=True)
            if apply_lossy:
                destination = path.resolve(strict=True)
                original = destination.stat()
                if reviewed_sources is None:
                    shutil.copy2(destination, staged_path)
                elif (
                    fingerprint(path, copy_to=staged_path)
                    != reviewed_sources[str(path)]
                ):
                    raise ValueError(f"input changed before Bindery review: {path}")
                # realpath on both sides (#320): bindery reports resolved
                # paths, and a symlinked TMPDIR ancestor otherwise makes
                # the staged.get lookup miss and silently skip the
                # copy-back of a repaired EPUB.
                staged[os.path.realpath(staged_path)] = (path, destination, original)
            else:
                # Bindery's dry run only reads the input EPUBs. Stage links
                # to avoid copying every book just to prune reserved folders.
                staged_path.symlink_to(path)

        shape = run._bindery_phase1(stage, apply_lossy=apply_lossy)
        if apply_lossy:
            for book in shape.get("books", []):
                if not isinstance(book, dict):
                    continue
                record = staged.get(os.path.realpath(book.get("path") or ""))
                if record is None or not (book.get("repair") or {}).get("applied"):
                    continue
                path, destination, original = record
                current = destination.stat()
                if (
                    path.resolve() != destination
                    or not os.path.samestat(original, current)
                    or original.st_mtime_ns != current.st_mtime_ns
                    or original.st_size != current.st_size
                ):
                    raise RuntimeError(f"input EPUB changed during vetting: {path}")
                _replace_repaired_epub(Path(book["path"]), destination)
                if reviewed_sources is not None:
                    reviewed_sources[str(path)] = fingerprint(path)
        return _remap_bindery_report(shape, stage, downloads_dir)


#: The fix keys that mark a bindery repair as LOSSY (a content strip),
#: exactly bindery's own LOSSY_FIX_MARKERS frozenset (_repair_options.py
#: since bindery #69 moved it out of cli.py; born of the decision split
#: of bindery 1.3.0): stripped_pagination, stripped_broken_tags,
#: stripped_watermarks, dropped_marker, stub_docs_dropped,
#: dead_font_faces_stripped (the v1.2.0 strip the mirror predates;
#: issue #80). The mirror-exact ruling is recorded (Brandon, 2026-12-01,
#: on #80's open question): stripped_presentational_attrs stays OUT --
#: bindery deliberately excludes it and the strip's acceptance bar is
#: no_worse, not the consent question. A gate-accepted repair without a
#: marker is structural (alt text, invalid values, NCX fixes) and
#: consent-free to APPLY (phase 2 drives it), consent-gated only when a
#: marker fires. bindery 1.35.0's ``inline_dead_font_faces_stripped``
#: (under --fix-css-images) stays OUT by the same ruling (issue #423):
#: upstream classes it lossy=False -- only provably dead ``@font-face``
#: blocks inside inline ``<style>`` elements strip, live assets are
#: untouched. ``missing_file_hrefs_stripped`` was reclassified the same
#: way upstream during the 1.47.x line (lossy=FALSE; the strips ride
#: phase 2 structurally), so it stays OUT even though it is a strip.
#: Every OTHER repair key bindery may report (``doctype_normalized``,
#: ``fix_id_colons``, ``guide_fragments_stripped``,
#: ``nonfile_scheme_hrefs_stripped``, ...) is structural by this same
#: rule and never blocks a consent that names the lossy families --
#: only a lossy marker fires the flag (issue #543).
#:
#: This tuple is a PUBLIC surface since 5.27.0 (issue #543): lane
#: pre-authorizations bind to it by name, ``--help operations`` carries
#: it as a fact block, and it is judged against the record's structured
#: ``fixes`` dict (bindery-cli >= 0.45.0), never against the rendered
#: summary string. ``_BINDERY_MIN_VERSION`` (now 1.47.0) enforces the
#: report shape, the per-book applied field, measured-residual nochange
#: semantics, and the vocabulary this tuple publishes; the 1-to-1 test
#: against the installed bindery's own LOSSY_FIX_MARKERS holds the
#: mirror exact. When bindery adds, reclassifies, or renames a marker,
#: update this tuple, its floor, and the phase-1 skill's vocabulary in
#: the same release (the contract note the mirror lives by).
LOSSY_REPAIR_MARKERS = (
    "stripped_pagination",
    "stripped_broken_tags",
    "stripped_watermarks",
    "dropped_marker",
    "stub_docs_dropped",
    "dead_font_faces_stripped",
)


def _repair_is_lossy(fixes: dict[str, int]) -> bool:
    return any(fixes.get(marker) for marker in LOSSY_REPAIR_MARKERS)


def _mirror_lossy(man: dict[str, Any], bindery_shape: dict[str, Any]) -> None:
    """Bindery's gate-accepted EPUB repairs become per-file ``lossy``
    records: the field the seal binds, so the signature consents to (and
    the batch record retains) exactly the repairs the report listed. The
    2026-09-14 hole: bindery carried an ``apply_lossy`` decision with
    gate-accepted repairs, and every lossy record stayed
    ``{flagged: false, repairs: []}`` -- sign consented to nothing.

    Every gate-accepted repair is recorded (with its lossy/structural
    class named), but only repairs carrying a lossy marker set the file's
    ``flagged`` -- the flag the consent gate and the seal's consent scope
    key off. Structural-only files keep their record and never block
    phase 2 on a vacuous consent."""
    if not bindery_shape:
        return
    applied = bool(bindery_shape.get("apply_lossy"))
    by_path = {os.path.abspath(f["path"]): f for f in man["files"]}
    for book in bindery_shape.get("books", []):
        repair = book.get("repair") if isinstance(book, dict) else None
        if not isinstance(repair, dict) or repair.get("status") not in (
            "accept",
            "partial",
        ):
            continue
        fixes = repair.get("fixes") or {}
        summary = (repair.get("summary") or "").strip()
        if not fixes and not summary:
            continue
        entry = by_path.get(os.path.abspath(str(book.get("path") or "")))
        if entry is None:
            continue
        entry["checks"]["bindery_operation"] = json_digest(fixes)
        if not applied and repair.get("candidate_sha256"):
            entry["checks"]["bindery_candidate"] = repair["candidate_sha256"]
            entry["checks"]["bindery_version"] = bindery_shape.get("bindery_version")
        # The class comes from the data; the summary rides along as the
        # human-readable audit line the decision detail quotes. The
        # marker names ride too since 5.27.0 (issue #543): a lane
        # pre-authorization binds to LOSSY_REPAIR_MARKERS by name, and a
        # file that mixes a lossy family with structural repairs
        # (`dead_font_faces_stripped` + `doctype_normalized`) names both
        # classes per record instead of hiding the vocabulary behind a
        # summary string.
        lossy = _repair_is_lossy(fixes)
        entry["lossy"]["repairs"].append(
            {
                "tool": "bindery",
                "summary": summary,
                "applied": applied,
                "lossy": lossy,
                "markers": {
                    marker: {
                        "count": count,
                        "lossy": marker in LOSSY_REPAIR_MARKERS,
                    }
                    for marker, count in sorted(fixes.items())
                },
            }
        )
        if lossy:
            entry["lossy"]["flagged"] = True


def _mirror_bindery_decisions(
    man: dict[str, Any], bindery_shape: dict[str, Any], *, apply_lossy: bool
) -> None:
    """Bindery's run-report decisions become decisions_needed entries, the
    durable record the seal binds and phase 2 blocks on.

    Two mirrors land here. manual_watermark_repair becomes manual_repair
    per book (the sibling gap of the 3.43.0 lossy mirror: books bindery
    refuses to auto-strip used to vanish from the record entirely). And a
    dry pass (apply_lossy False) emits lossy_consent for every
    lossy-flagged file, the designed home for an in-manifest resolution:
    the reviewer sets the decision's "resolution" to "apply" and re-signs
    instead of re-running phase 1 with --apply-lossy (the re-run used to
    mint a second manifest under the unique-name rule and orphan the
    first). phase 2 consumes the resolution and drives the strips itself;
    an unresolved lossy_consent still blocks the import like any other
    open decision."""
    if not bindery_shape:
        return
    by_path = {os.path.abspath(f["path"]): f for f in man["files"]}
    for decision in bindery_shape.get("decisions_needed", []):
        if not isinstance(decision, dict):
            continue
        if decision.get("decision") != "manual_watermark_repair":
            continue
        for path in decision.get("books", []):
            if by_path.get(os.path.abspath(str(path))) is None:
                continue
            manifest.add_decision(
                man,
                "manual_repair",
                file=str(path),
                detail=(
                    "bindery refused the watermark strip (too large to "
                    "remove safely); remove the stamp by hand"
                ),
            )
    if apply_lossy:
        return
    for entry in man["files"]:
        if entry["lossy"]["flagged"]:
            lossy_bits = "; ".join(
                record["summary"]
                for record in entry["lossy"]["repairs"]
                if record.get("lossy")
            )
            manifest.add_decision(
                man,
                "lossy_consent",
                file=entry["path"],
                detail=(
                    f"lossy repairs pending ({lossy_bits}; this phase-1 "
                    "run was read-only): re-run phase 1 with "
                    "--apply-lossy, or set this decision's "
                    '"resolution" to "apply" and re-sign'
                ),
            )


def _note_preempted_lossy(
    man: dict[str, Any], library_dir: str, bindery_shape: dict[str, Any]
) -> int:
    """The consent gate is order-dependent when a same-day repair sweep
    ran with `--all` (issue #19): the sweep applies the lossy strips
    along with the structural set, so a file an earlier vetting manifest
    recorded as lossy-pending can read clean in this mint and the
    lossy_consent decision never fires -- the consent architecture never
    got its decision. This mirror keeps the durable record honest: for
    every file the earlier SAME-DAY manifests flagged with unapplied
    lossy repairs that THIS mint reads as not lossy-flagged (a fresh
    battery ran; without one there is no evidence either way), the file's
    `repairs` note names the earlier manifest, the pending strips, and
    why the consent was preempted. A same-day manifest recording the
    path's lossy repairs as ALREADY APPLIED suppresses the note: the
    consent path ran there (an --apply-lossy mint, or phase 2 consuming
    an in-manifest resolution) and its own record is the history, so a
    clean read now is expected and claiming the sweep did it would be a
    false WHY. Informational by design: the strips already happened, so
    a blocking decision would gate the import on a consent that is
    moot. The match keys on the recorded abspath first; the pipeline's
    staging move (the vetting tree vs the completed tree) changes a
    file's abspath between same-day mints, so a moved file matches on
    its basename instead, and only when the basename is unambiguous on
    both sides and no consented record claims it -- a guess would write
    a false WHY into the durable record (issue #260). Returns the number
    of notes written."""
    if not bindery_shape:
        return 0
    today = run._now_stamp()
    mdir = manifest.manifests_dir(library_dir)
    try:
        names = sorted(os.listdir(mdir))
    except OSError:
        return 0
    pending: dict[str, tuple[str, str]] = {}
    consented: set[str] = set()
    for name in names:
        if not name.startswith(f"{today}-batch") or not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(mdir, name), encoding="utf-8") as f:
                earlier = json.load(f)
        except OSError, json.JSONDecodeError, UnicodeDecodeError:
            continue
        if not isinstance(earlier, dict):
            continue
        for entry in earlier.get("files") or []:
            if not isinstance(entry, dict) or not entry.get("path"):
                continue
            lossy = entry.get("lossy")
            if not isinstance(lossy, dict) or not lossy.get("flagged"):
                continue
            abspath = os.path.abspath(str(entry["path"]))
            if any(
                isinstance(record, dict)
                and record.get("lossy")
                and record.get("applied")
                for record in lossy.get("repairs") or []
            ):
                consented.add(abspath)
                continue
            bits = "; ".join(
                str(record.get("summary") or "")
                for record in lossy.get("repairs") or []
                if isinstance(record, dict)
                and record.get("lossy")
                and not record.get("applied")
            )
            if bits:
                pending[abspath] = (name, bits)
    if not pending:
        return 0
    fresh = {os.path.abspath(f["path"]): f for f in man["files"]}
    # The staging move (vetting tree -> completed/, the pipeline's own
    # step 5b) changes a file's abspath between same-day mints, so the
    # direct match misses exactly the common deep-stamp shape (issue
    # #260). Basename carries identity across the move, but only when it
    # is unambiguous on both sides and no consented record claims it.
    pending_bases: dict[str, list[str]] = {}
    for abspath in pending:
        pending_bases.setdefault(os.path.basename(abspath), []).append(abspath)
    fresh_bases: dict[str, list[str]] = {}
    for abspath in fresh:
        fresh_bases.setdefault(os.path.basename(abspath), []).append(abspath)
    consented_bases = {os.path.basename(c) for c in consented}
    noted = 0
    for path in sorted(pending):
        # The consent path already covered this file today: its own
        # manifest is the record, and the preemption claim would be a lie.
        if path in consented:
            continue
        entry = fresh.get(path)
        if entry is None:
            base = os.path.basename(path)
            if (
                len(pending_bases[base]) == 1
                and len(fresh_bases.get(base, [])) == 1
                and base not in consented_bases
            ):
                entry = fresh[fresh_bases[base][0]]
        # Not in this batch, or this mint still reads it lossy-flagged
        # (the pending state stands; the fresh decision covers it).
        if entry is None or entry["lossy"]["flagged"]:
            continue
        name, bits = pending[path]
        note = (
            f"lossy repairs recorded pending in {name} ({bits}) read clean "
            "in this mint: a repair sweep's --all applies the lossy strips "
            "with the structural set, so they were applied outside the "
            "consent gate and this mint's lossy_consent decision did not "
            "fire"
        )
        fresh_abspath = os.path.abspath(entry["path"])
        if fresh_abspath != path:
            note += (
                f" (the file moved from the earlier mint's {path} to this "
                f"mint's {fresh_abspath} between mints; this note matched "
                "by basename)"
            )
        entry["repairs"].append(note)
        noted += 1
    return noted


def _quarantine(downloads_dir: str, path: str, reason: str) -> str:
    """Move one problem file into _quarantine/, never onto an existing
    file: a basename collision gets a numbered sibling, so two same-named
    files in different subdirs cannot destroy each other."""
    dest_dir = os.path.join(downloads_dir, "_quarantine")
    os.makedirs(dest_dir, exist_ok=True)
    base = os.path.basename(path)
    dest = os.path.join(dest_dir, base)
    if os.path.exists(dest):
        stem, ext = os.path.splitext(base)
        n = 2
        while os.path.exists(os.path.join(dest_dir, f"{stem}-{n}{ext}")):
            n += 1
        dest = os.path.join(dest_dir, f"{stem}-{n}{ext}")
    shutil.move(path, dest)
    return f"{reason}; moved to {dest}"


def _drive_stamp(files: list[str], backups: str) -> list[str]:
    """stamp_pdf.py --apply for PDFs whose filename parsed into stamps.
    File-side consent (--stamp): the caller opted in; originals backed up
    outside the downloads tree first (the stamp_pdf.py precedent)."""
    stamped = []
    for path in files:
        if os.path.splitext(path)[1].lower() != ".pdf":
            continue
        stamps = run._stamps_from_filename(path)
        if not stamps.get("authors"):
            continue
        argv = [
            file_operand(path),
            f"--title={stamps['title']}",
            "--apply",
            "--backup-dir",
            backups,
        ]
        for author in stamps["authors"]:
            argv.append(f"--author={author}")
        proc = run.capture(stamp_pdf.main, argv)
        if proc.returncode == 0:
            stamped.append(path)
        else:
            # A failed stamp must not be a silent no-op: the file ships
            # with the wrong metadata and phase 3 needs to know why.
            print(
                f"WARNING: stamp_pdf failed on {os.path.basename(path)}: "
                f"{proc.stderr.strip() or proc.stdout.strip()}",
                file=sys.stderr,
            )
    return stamped


def run_staged(receipt: str, db_path: str, **options) -> int:
    """Phase 1 over a staged batch: exactly the files its receipt lists.

    The manifest records each file's original, and the receipt records the
    changes that ``--stamp`` and ``--apply-lossy`` make."""
    from cquarry_cli.intake.stage import Batch, StageError

    try:
        with Batch.locked(receipt) as batch:
            batch.require_exact()
            rc = run.run_phase1(str(batch.directory), db_path, staged=batch, **options)
            if rc == 0 and (options.get("stamp") or options.get("apply_lossy")):
                batch.advance("phase1", batch.rows)
            return rc
    except StageError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


def run_phase1(
    downloads_dir: str,
    db_path: str,
    *,
    bindery_report: str | None = None,
    stamp: bool = False,
    apply_lossy: bool = False,
    quarantine: bool = False,
    quiet: bool = False,
    exclude_dirs: Sequence[str] = (),
    exclude_globs: Sequence[str] = (),
    staged=None,
) -> int:
    """Vet a downloads directory and emit the batch manifest. Read-only
    against metadata.db; file-side writes only under --stamp (PDF
    stamping), --apply-lossy (bindery's gated repairs), or --quarantine
    (moving true DRM hits aside). Without --quarantine a DRM hit is
    recorded in the manifest and the file stays where it is.
    ``exclude_dirs`` and ``exclude_globs`` keep non-book content out of
    the manifest entirely (issue #230)."""
    downloads_dir = os.path.abspath(downloads_dir)
    if not os.path.isdir(downloads_dir):
        print(f"ERROR: no such directory: {downloads_dir}", file=sys.stderr)
        return 2
    refusal = _exclusion_refusal(exclude_dirs, exclude_globs)
    if refusal:
        print(f"ERROR: {refusal}.", file=sys.stderr)
        return 2
    if bindery_report:
        try:
            bindery_report = validate_output_file(bindery_report, db_path)
        except OutputRefusedError as exc:
            print(f"ERROR: cannot write the bindery report: {exc}", file=sys.stderr)
            return 2
    library_dir = os.path.dirname(db_path)
    files, dropped = run._walk(downloads_dir, exclude_dirs, exclude_globs)
    if dropped and not quiet:
        print(
            f"Excluded {len(dropped)} file(s) by --exclude-dir/--exclude: "
            + ", ".join(os.path.relpath(p, downloads_dir) for p in dropped),
            file=sys.stderr,
        )
    if not files:
        print(f"No ebook files under {downloads_dir}.")
        return 0

    # A name the filesystem only spells with surrogate escapes can never
    # reach a signed manifest (#532): the seal digests it but no UTF-8
    # writer can save it. Refuse the sweep naming the files, before any
    # stamping or review work.
    unsignable = []
    for path in files:
        try:
            str(path).encode("utf-8")
        except UnicodeEncodeError:
            unsignable.append(path)
    if unsignable:
        print(
            "ERROR: run phase1: these file names are not valid UTF-8 and "
            "can never be sealed into a manifest; rename them first:",
            file=sys.stderr,
        )
        for path in unsignable:
            print(f"  {path}", file=sys.stderr)
        return 2

    # stamp_pdf refuses a backup dir inside the tree it stamps, which made
    # --stamp a silent no-op; the backups belong outside the vetted tree
    # (the stamp_pdf.py precedent), where a rerun cannot sweep them either.
    stamp_backups = os.path.join(
        tempfile.gettempdir(), f"cquarry-stamp-backups-{run._now_stamp()}"
    )
    stamped_files = run._drive_stamp(files, stamp_backups) if stamp else []

    reviewed_sources = {}
    try:
        for path in files:
            reviewed_sources[path] = fingerprint(path)
    except (OSError, ValueError) as exc:
        print(f"ERROR: could not record input bytes: {exc}", file=sys.stderr)
        return 2

    if not quiet:
        print(
            f"phase1: vetting {len(files)} file(s): drm audit, pdf battery, "
            "duplicate screen, embedded stamps, bindery sweep",
            file=sys.stderr,
            flush=True,
        )
    drm = run._drm_verdicts(downloads_dir)
    battery = run._pdf_battery(files)
    # The advisories (related containment candidates, multi-volume set
    # siblings) ride out of the same subprocess call; the refused set keeps
    # its own contract, and the refusal evidence (library hit vs in-batch
    # sibling) feeds the duplicate decision's detail (issue #18).
    screen_notes: dict[str, dict[str, list]] = {}
    screen_refusals: dict[str, dict[str, object]] = {}
    dup_paths = run._screen_duplicates(
        [f for f in files if os.path.splitext(f)[1].lower() in _SCREEN_EXTS],
        db_path,
        screen_notes,
        screen_refusals,
    )

    man = manifest.new_manifest(downloads_dir)
    if staged is not None:
        man["intake"] = {
            "receipt": str(staged.receipt),
            "plan": staged.data["plan"],
        }
    ebook_meta = shutil.which("ebook-meta")
    if ebook_meta is None:
        print(
            "WARNING: ebook-meta not found; stamp seeds fall back to the "
            "filename parse alone (embedded metadata unread).",
            file=sys.stderr,
        )
    for index, path in enumerate(files, start=1):
        # The per-file heartbeat (issue #544): the entry pass spawns
        # ebook-meta once per file, so on a 50-book batch this is the
        # minutes-long stretch a tee'd log used to fill with nothing.
        # Matches stamp intake's [i/N] convention; --quiet suppresses it
        # like every other decoration.
        if not quiet:
            print(
                f"phase1: [{index}/{len(files)}] {os.path.basename(path)}",
                file=sys.stderr,
                flush=True,
            )
        entry = manifest.new_file_entry(path, source=reviewed_sources[path])
        if staged is not None:
            entry["origin"] = staged.rows[os.path.basename(path)]["original"]
        entry["stamps"] = _stamps_from_filename(path)
        if ebook_meta is not None:
            embedded = run._stamps_from_embedded(path)
            if embedded is None:
                # A file whose metadata cannot be read still ships, with
                # the filename seeds and the failure on the record for
                # the review pass to see.
                entry["repairs"].append(
                    "ebook-meta could not read embedded metadata; "
                    "stamps seeded from the filename"
                )
            else:
                for key, value in embedded.items():
                    if value:
                        entry["stamps"][key] = value
        entry["provenance"] = _provenance_from_filename(path)
        # Evidence for the review only: stamps.isbn is never filled in here,
        # because a printed ISBN can be another edition's (#578).
        printed = printed_isbns(path)
        if printed is not None:
            entry["checks"]["printed_isbns"] = printed
        if path in stamped_files:
            entry["repairs"].append("stamped via stamp_pdf (--stamp)")
        drm_status = drm.get(path, "unscanned")
        entry["checks"]["drm"] = drm_status
        batt = battery.get(path)
        if batt is not None:
            battery_entry = {
                "pages": batt.get("pages"),
                "qpdf_check": batt.get("qpdf_check"),
                # The findings ride verbatim (issue #73): a bare count
                # sent the review pass hunting through check_pdf's stdout
                # for the kinds and details behind the number.
                "findings": batt.get("findings", []),
            }
            if batt.get("avg_dpi") is not None:
                battery_entry["avg_dpi"] = batt["avg_dpi"]
            if batt.get("image_px") is not None:
                battery_entry["image_px"] = batt["image_px"]
            entry["checks"]["pdf_battery"] = battery_entry
        # The screen's advisories are recorded for the review pass but never
        # set a verdict: a related pair may be a masked duplicate or two
        # products of one series, and a volume set is approve-all by design.
        advisory = screen_notes.get(path)
        if advisory:
            if advisory.get("related"):
                entry["checks"]["related_works"] = advisory["related"]
            if advisory.get("volumes"):
                entry["checks"]["volume_siblings"] = advisory["volumes"]
        # Quarantine audit_drm's own problem set only (its is_problem:
        # DRM, plus ERROR, a scan that could not verify). BENIGN (font
        # obfuscation, permission flags), DRM_RESIDUE (an orphaned handler
        # dict: the file was already decrypted; issue #53), and N/A (DJVU)
        # are not locks and never move a file; the docs' dry promise is
        # for them too. The class is the first token: an ERROR row may
        # carry its parse failure after a colon (see _drm_verdicts).
        head, sep, tail = drm_status.partition(":")
        problem = head.strip().upper()
        if problem in (audit_drm.DRM, audit_drm.ERROR, audit_drm.UNVERIFIED):
            if problem == "ERROR":
                # Its own reason class, not "DRM: ERROR": a dead download
                # is not an encryption problem, and the flattened shape
                # sent triage looking for DRM in a file that is not a
                # zip (issue #15, The Truthful Art). The audit's detail
                # rides along verbatim.
                reason = "UNREADABLE:" + tail if sep else "UNREADABLE"
            elif problem == audit_drm.UNVERIFIED:
                reason = drm_status
            else:
                reason = f"DRM: {drm_status}"
            entry["verdict"] = "quarantined"
            if quarantine:
                entry["repairs"].append(_quarantine(downloads_dir, path, reason))
                moved_to = os.path.join(downloads_dir, "_quarantine")
            else:
                # Dry: the verdict and the decision are recorded, the
                # file stays where it is for Brandon to handle.
                moved_to = None
            man["quarantines"].append(
                {"path": path, "reason": reason, "moved_to": moved_to}
            )
            # The quarantined file gets a files[] entry too: the schema's
            # quarantined verdict was writer-dead while the writer skipped
            # exactly these files.
            manifest.add_file(man, entry)
            manifest.add_decision(man, "manual_repair", file=path, detail=reason)
            continue
        if path in dup_paths:
            entry["verdict"] = "duplicate_refused"
            entry["duplicate_of"] = _duplicate_of(screen_refusals.get(path))
            manifest.add_file(man, entry)
            manifest.add_decision(
                man,
                "duplicate",
                file=path,
                detail=_duplicate_detail(screen_refusals.get(path)),
            )
            continue
        entry["verdict"] = "needs_decision"
        manifest.add_file(man, entry)

    if not quiet:
        print(
            "phase1: bindery sweep starting (bindery's own progress "
            "streams here while it runs)",
            file=sys.stderr,
            flush=True,
        )
    try:
        bindery_shape = _vet_bindery_inventory(
            downloads_dir,
            [
                entry["path"]
                for entry in man["files"]
                if not (quarantine and entry["verdict"] == "quarantined")
            ],
            apply_lossy=apply_lossy,
            reviewed_sources=reviewed_sources,
        )
    except (OSError, ValueError) as exc:
        print(f"ERROR: could not verify Bindery's input files: {exc}", file=sys.stderr)
        return 2
    if bindery_report:
        with open_output(bindery_report, db_path) as (stream, _):
            json.dump(bindery_shape, stream, indent=1)

    # EPUB slice verdicts feed the checks; clean files become approved.
    # Bindery's own trouble rollup (status problem/error: corrupt
    # archive, EMPTY/PARTIAL stub, foreign content, a still-fatal or
    # rejected repair, unreadable) IS the EPUB vetting gate: such a file
    # is never auto-approved -- it keeps needs_decision and carries a
    # manual_repair decision naming what bindery saw (issue #83: the old
    # loop approved every needs_decision entry on a bare "see report"
    # check, silently green-lighting corrupt and still-fatal EPUBs).
    trouble: dict[str, dict] = {}
    evidence: dict[str, dict] = {}
    for book in bindery_shape.get("books", []):
        if isinstance(book, dict):
            evidence[str(book.get("path"))] = book
        if isinstance(book, dict) and book.get("status") in ("problem", "error"):
            trouble[os.path.abspath(str(book.get("path") or ""))] = book
    for entry in man["files"]:
        book = trouble.get(os.path.abspath(entry["path"]))
        # An entry with a FINAL verdict (a duplicate refusal) never
        # imports anyway; a bindery trouble decision on top of it would
        # be one more gate to clear for a file already refused.
        if book is not None:
            bits = []
            audit = book.get("audit") or {}
            repair = book.get("repair") or {}
            if audit.get("status") and audit.get("status") != "clean":
                bits.append(f"audit {audit['status']}")
            if repair.get("status"):
                bits.append(f"repair {repair['status']}")
            if entry["verdict"] == "duplicate_refused":
                # Kept for a reviewer who wants to import it anyway (#381).
                entry["checks"]["bindery"] = (
                    "trouble (" + (", ".join(bits) or str(book.get("status"))) + ")"
                )
                continue
            manifest.add_decision(
                man,
                "manual_repair",
                file=entry["path"],
                detail=(
                    f"bindery flagged this EPUB ({', '.join(bits) or book.get('status')}): "
                    "fix the file or exclude it from the batch"
                ),
            )
            entry["checks"]["bindery"] = "trouble (see decisions)"
            continue
        entry["checks"]["bindery"] = "see report" if bindery_shape else "unavailable"
        if book_evidence := evidence.get(entry["path"]):
            entry["checks"]["bindery_evidence"] = json_digest(book_evidence)
        if entry["verdict"] == "needs_decision":
            entry["verdict"] = "approved_for_import"
    try:
        for entry in man["files"]:
            if entry["verdict"] != "approved_for_import":
                continue
            path = entry["path"]
            recorded = reviewed_sources[path]
            if fingerprint(path) != recorded:
                raise ValueError(f"input changed while it was being reviewed: {path}")
            entry["source"] = recorded
            entry["size"] = recorded["size"]
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    man["tools"] = {
        "calibrequarry": VERSION,
        "bindery": (bindery_shape or {}).get("bindery_version"),
    }
    _mirror_lossy(man, bindery_shape)
    _mirror_bindery_decisions(man, bindery_shape, apply_lossy=apply_lossy)
    # The order-dependence note (issue #19): a same-day repair sweep's
    # --all applies the lossy strips ahead of the consent gate; when the
    # earlier manifest recorded them pending and this mint reads the file
    # clean, the record says so instead of the decision silently
    # vanishing.
    preempted = _note_preempted_lossy(man, library_dir, bindery_shape)
    manifest.approve(
        man,
        [f["path"] for f in man["files"] if f["verdict"] == "approved_for_import"],
    )

    # Reserve the retained batch name before saving, so two same-day
    # mints cannot pick the same slot and replace each other's record.
    manifests = Path(manifest.manifests_dir(library_dir))
    manifests.mkdir(parents=True, exist_ok=True)
    stamp = run._now_stamp()
    for number in count(1):
        suffix = f"-{number}" if number > 1 else ""
        destination = manifests / f"{stamp}-batch{suffix}.json"
        try:
            fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            continue
        os.close(fd)
        manifest_path = str(destination)
        try:
            manifest.save(man, manifest_path)
        except BaseException:
            destination.unlink(missing_ok=True)
            raise
        break

    if not quiet:
        print(f"Phase 1 over {downloads_dir}: {len(files)} file(s).")
        print(f"  approved: {len(man['approved_for_import'])}")
        print(
            f"  quarantined/duplicate: {len(man['quarantines']) + sum(1 for f in man['files'] if f['verdict'] == 'duplicate_refused')}"
        )
        related_count = sum(1 for f in man["files"] if f["checks"].get("related_works"))
        volume_count = sum(
            1 for f in man["files"] if f["checks"].get("volume_siblings")
        )
        if related_count or volume_count:
            print(
                f"  screen advisories: {related_count} related candidate(s), "
                f"{volume_count} multi-volume file(s) (see checks; judged, not refused)"
            )
        if preempted:
            print(
                f"  preempted consent: {preempted} file(s) whose pending "
                "lossy strips a repair sweep applied before this mint "
                "(see repairs; the lossy_consent decision did not fire)"
            )
        print(f"  decisions_needed: {len(man['decisions_needed'])}")
        print(f"Manifest: {manifest_path}")
        print(
            "Review, edit stamps and provenance, then SIGN the manifest "
            '("signed": true) to authorize phase 2:'
        )
        print(f"  cquarry run sign --manifest {shlex.quote(manifest_path)}")
    return 0


# ---------------------------------------------------------------------------
# phase 2: the automated import
# ---------------------------------------------------------------------------
