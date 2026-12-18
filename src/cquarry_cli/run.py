"""The acquisition run verbs: ``cquarry run phase1|phase2|phase3``.

Phase 17 (roadmap): Brandon's three-phase acquisition pathway as commands
a user or an AI agent can run, surfacing judgment calls as structured
manifest decisions instead of re-reading prose. The manifest
(``acquisition-manifest/1``, :mod:`cquarry_cli.manifest`) is the hand-off;
the installed intake commands and ``bindery run`` provide the checks.
The 2026-09-06 decisions are encoded here:

- phase 1 is READ-ONLY against ``metadata.db`` and dry against book files
  unless ``--stamp`` (PDF stamping), ``--apply-lossy`` (bindery's gated
  content repairs), or ``--quarantine`` (moving true DRM hits aside) are
  passed; all three are file-side consents.
- phase 2 refuses to start unless the manifest is signed (the signature is
  the standing lossy consent for exactly the files the report listed),
  ``decisions_needed`` is empty, and Calibre is closed; it backs
  ``metadata.db`` up first (``--backup-dir``, outside the library) and
  commits the whole import as ONE ``batch()``. ``#source`` is stamped from
  manifest provenance and verified in-batch (a stamp that writes no state
  rolls the batch back), ``#audience`` unconditionally, tags and rating are
  cleared on the imported ids only. A file the library already has is
  refused and flagged, never imported twice. Metadata downloads run after
  the DB pass; a failure or ambiguity is a decision, never a guess.
- phase 3 consumes the manifest, curates via prompts on a TTY or an
  ``--answer-file``, commits its fixes as ONE ``batch()``, then drives
  ``bindery run phase3`` and ``cquarry reconcile`` and re-validates
  to 0 errors before emitting the prose batch record.

Intake commands run in-process. External tools such as Bindery and
Calibre run as subprocesses.
"""

from __future__ import annotations

import csv
import filecmp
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

from cquarry_cli import guards, manifest, opf_apply, writeops
from cquarry_cli.intake import (
    audit_drm,
    check_pdf,
    reconcile_file_metadata,
    screen_duplicate,
    stamp_pdf,
    validate_metadata,
)
from cquarry_cli.intake.common import capture
from cquarry_cli.coverfind import declared_epub_cover
from cquarry_cli.manifest import DEFAULT_AUDIENCE
from cquarry_cli.output import OutputRefusedError, open_output, validate_output_file

#: The library NON-NEGOTIABLES columns (single source of truth in writeops).
_BANNED_ANSWER_FIELDS = writeops.FORBIDDEN_COLUMNS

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


def _run(
    cmd: list[str], *, cwd: str | None = None, timeout: int = 600
) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, capture_output=True, text=True, errors="replace", timeout=timeout, cwd=cwd
    )


def _now_stamp() -> str:
    return datetime.now().strftime("%Y-%m-%d")


# ---------------------------------------------------------------------------
# phase 1: vet a downloads directory, emit the manifest + report
# ---------------------------------------------------------------------------


#: Directory names the intake walk always prunes. A batch rooted in one
#: of these directories still vets its own files.
_RESERVED_DIRS = frozenset({"_quarantine", "_stamp_backups", "completed"})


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
    excluded_names = {str(name) for name in exclude_dirs}
    patterns = [str(pattern).lower() for pattern in exclude_globs]
    for dirpath, dirnames, filenames in os.walk(downloads_dir):
        # Prune reserved children. A batch rooted in one of these
        # directories still vets its own files.
        dirnames[:] = [name for name in dirnames if name not in _RESERVED_DIRS]
        relative = os.path.relpath(dirpath, downloads_dir)
        parts = [] if relative == os.curdir else relative.split(os.sep)
        under_excluded = any(part in excluded_names for part in parts)
        for name in sorted(filenames):
            if os.path.splitext(name)[1].lower() not in _EBOOK_EXTS:
                continue
            path = os.path.join(dirpath, name)
            if under_excluded or any(
                fnmatch.fnmatchcase(name.lower(), pattern) for pattern in patterns
            ):
                dropped.append(path)
            else:
                files.append(path)
    return sorted(files), sorted(dropped)


def _inventory(
    downloads_dir: str,
    exclude_dirs: Sequence[str] = (),
    exclude_globs: Sequence[str] = (),
) -> list[str]:
    return _walk(downloads_dir, exclude_dirs, exclude_globs)[0]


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
    """The file's embedded metadata as seed stamps, read through the
    ebook-meta seam (the 2026-09-18 roadmap box: z-library parenthetical
    filenames seeded whole-filename stamps and made the review pass the
    pipeline's highest-risk human step, while the skill's deep-stamp pass
    has usually already written verified metadata into the file).

    Non-empty embedded fields win over the filename parse (the merge is
    the caller's); ISBN is deliberately never seeded -- embedded
    identifiers are misidentification-prone, and the filename never
    seeded one either. ``pubdate`` is carried only when it parses as ISO:
    a bare year is unstoreable (cquarry's add_book raises on it) and a
    wrong-format seed must not fail phase 2. Returns None when ebook-meta
    is missing or the file cannot be read; an empty dict means the read
    succeeded and carried nothing usable. Authors arrive joined with
    " & " (calibre's ebook-meta display form), with the whole line cut at
    the FIRST " [" before the split: calibre wraps the sort forms for the
    WHOLE list in one trailing bracket (`A & B [SortA & SortB]`), and
    splitting first leaked them as phantom authors."""
    try:
        proc = _run(["ebook-meta", path], timeout=120)
    except OSError, subprocess.TimeoutExpired:
        return None
    if proc.returncode != 0:
        return None
    # A file calibre cannot parse still exits 0, prints ITS OWN
    # filename-derived guess (the opposite "Title - Author" reading this
    # pipeline deliberately rejects) and a traceback on stderr. That
    # guess must never beat the filename parse, so a traceback disables
    # the read, and calibre's "Unknown" placeholders are dropped.
    if "traceback" in (proc.stderr or "").lower():
        return None
    fields: dict[str, str] = {}
    for line in (proc.stdout or "").splitlines():
        if " : " not in line:
            continue
        label, value = line.split(" : ", 1)
        fields[label.strip()] = value.strip()
    stamps: dict[str, Any] = {}
    title = fields.get("Title") or ""
    if title and title != "Unknown":
        stamps["title"] = title
    # The bracket cut comes BEFORE the " & " split: the bracket wraps the
    # whole author LIST, so splitting first landed the sort forms inside it
    # in the seeds (2026-09-26: a correct 4-author stamp seeded 7). Same
    # display-segment shape stamp_epub's _display_author compares.
    author_line = (fields.get("Author(s)") or "").partition(" [")[0]
    authors = [a.strip() for a in author_line.split(" & ") if a.strip()]
    if authors and authors != ["Unknown"]:
        stamps["authors"] = authors
    if fields.get("Publisher"):
        stamps["publisher"] = fields["Publisher"]
    if fields.get("Languages"):
        stamps["language"] = fields["Languages"].split(",")[0].strip()
    published = fields.get("Published") or ""
    if published:
        try:
            datetime.fromisoformat(published)
        except ValueError:
            published = ""
    if published:
        stamps["pubdate"] = published
    return stamps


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
    proc = capture(screen_duplicate.main, [*files, "--db", db_path, "--format", "json"])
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
        proc = capture(audit_drm.main, [downloads_dir, "--csv", str(csv_path)])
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
        proc = capture(check_pdf.main, [*targets, "--json", out])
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
        proc = _run([bindery, "--version"], timeout=30)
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
_BINDERY_MIN_VERSION = (1, 9, 8)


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
            f"{_BINDERY_MIN_VERSION[2]}+ (the structured fix records and the "
            "accepted-repair residual reporting); "
            "upgrade it (uv tool upgrade bindery-cli)"
        )
    fd, report = tempfile.mkstemp(prefix="bindery-phase1-", suffix=".json")
    os.close(fd)
    try:
        cmd = [bindery, "run", "phase1", downloads_dir, "--json", report]
        proc = _run(cmd + (["--apply-lossy"] if apply_lossy else []), timeout=3600)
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
                    f"{proc.stderr.strip() or proc.stdout.strip()}"
                )
            return {}
        if proc.returncode not in (0, 2):
            raise RuntimeError(f"bindery run phase1 failed: {proc.stderr.strip()}")
        try:
            with open(report, encoding="utf-8") as f:
                return json.load(f)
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
    downloads_dir: str, files: list[str], *, apply_lossy: bool
) -> dict[str, Any]:
    epubs = [Path(path) for path in files if Path(path).suffix.lower() == ".epub"]
    if not epubs:
        return {}
    with tempfile.TemporaryDirectory(prefix="cquarry-vet-") as stage:
        staged = {}
        for path in epubs:
            staged_path = Path(stage) / path.relative_to(downloads_dir)
            staged_path.parent.mkdir(parents=True, exist_ok=True)
            if apply_lossy:
                destination = path.resolve(strict=True)
                original = destination.stat()
                shutil.copy2(destination, staged_path)
                staged[str(staged_path)] = (path, destination, original)
            else:
                # Bindery's dry run only reads the input EPUBs. Stage links
                # to avoid copying every book just to prune reserved folders.
                staged_path.symlink_to(path)

        shape = _bindery_phase1(stage, apply_lossy=apply_lossy)
        if apply_lossy:
            for book in shape.get("books", []):
                if not isinstance(book, dict):
                    continue
                record = staged.get(book.get("path"))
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
        return _remap_bindery_report(shape, stage, downloads_dir)


#: The fix keys that mark a bindery repair as LOSSY (a content strip),
#: exactly bindery's own _LOSSY_FIX_MARKERS set (cli.py, the decision
#: split of bindery 1.3.0): stripped_pagination, stripped_broken_tags,
#: stripped_watermarks, dropped_marker, stub_docs_dropped,
#: dead_font_faces_stripped (the v1.2.0 strip the mirror predates;
#: issue #80). The mirror-exact ruling is recorded (Brandon, 2026-12-01,
#: on #80's open question): stripped_presentational_attrs stays OUT --
#: bindery deliberately excludes it and the strip's acceptance bar is
#: no_worse, not the consent question. A gate-accepted repair without a
#: marker is structural (alt text, invalid values, NCX fixes) and
#: consent-free to APPLY (phase 2 drives it), consent-gated only when a
#: marker fires. Judged against the record's structured ``fixes`` dict
#: (bindery-cli >= 0.45.0), never against the rendered summary string,
#: with _BINDERY_MIN_VERSION (now 1.9.8) enforcing the report shape, the
#: per-book applied field, and measured-residual nochange semantics.
_LOSSY_REPAIR_MARKERS = (
    "stripped_pagination",
    "stripped_broken_tags",
    "stripped_watermarks",
    "dropped_marker",
    "stub_docs_dropped",
    "dead_font_faces_stripped",
)


def _repair_is_lossy(fixes: dict[str, int]) -> bool:
    return any(fixes.get(marker) for marker in _LOSSY_REPAIR_MARKERS)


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
        # The class comes from the data; the summary rides along as the
        # human-readable audit line the decision detail quotes.
        lossy = _repair_is_lossy(fixes)
        entry["lossy"]["repairs"].append(
            {"tool": "bindery", "summary": summary, "applied": applied, "lossy": lossy}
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
    moot. Returns the number of notes written."""
    if not bindery_shape:
        return 0
    today = _now_stamp()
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
    noted = 0
    for path in sorted(pending):
        # The consent path already covered this file today: its own
        # manifest is the record, and the preemption claim would be a lie.
        if path in consented:
            continue
        entry = fresh.get(path)
        # Not in this batch, or this mint still reads it lossy-flagged
        # (the pending state stands; the fresh decision covers it).
        if entry is None or entry["lossy"]["flagged"]:
            continue
        name, bits = pending[path]
        entry["repairs"].append(
            f"lossy repairs recorded pending in {name} ({bits}) read clean "
            "in this mint: a repair sweep's --all applies the lossy strips "
            "with the structural set, so they were applied outside the "
            "consent gate and this mint's lossy_consent decision did not "
            "fire"
        )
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
        stamps = _stamps_from_filename(path)
        if not stamps.get("authors"):
            continue
        argv = [
            path,
            "--title",
            stamps["title"],
            "--apply",
            "--backup-dir",
            backups,
        ]
        for author in stamps["authors"]:
            argv += ["--author", author]
        proc = capture(stamp_pdf.main, argv)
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
    files, dropped = _walk(downloads_dir, exclude_dirs, exclude_globs)
    if dropped and not quiet:
        print(
            f"Excluded {len(dropped)} file(s) by --exclude-dir/--exclude: "
            + ", ".join(os.path.relpath(p, downloads_dir) for p in dropped),
            file=sys.stderr,
        )
    if not files:
        print(f"No ebook files under {downloads_dir}.")
        return 0

    # stamp_pdf refuses a backup dir inside the tree it stamps, which made
    # --stamp a silent no-op; the backups belong outside the vetted tree
    # (the stamp_pdf.py precedent), where a rerun cannot sweep them either.
    stamp_backups = os.path.join(
        tempfile.gettempdir(), f"cquarry-stamp-backups-{_now_stamp()}"
    )
    stamped_files = _drive_stamp(files, stamp_backups) if stamp else []

    drm = _drm_verdicts(downloads_dir)
    battery = _pdf_battery(files)
    # The advisories (related containment candidates, multi-volume set
    # siblings) ride out of the same subprocess call; the refused set keeps
    # its own contract, and the refusal evidence (library hit vs in-batch
    # sibling) feeds the duplicate decision's detail (issue #18).
    screen_notes: dict[str, dict[str, list]] = {}
    screen_refusals: dict[str, dict[str, object]] = {}
    dup_paths = _screen_duplicates(
        [f for f in files if os.path.splitext(f)[1].lower() in _SCREEN_EXTS],
        db_path,
        screen_notes,
        screen_refusals,
    )

    man = manifest.new_manifest(downloads_dir)
    ebook_meta = shutil.which("ebook-meta")
    if ebook_meta is None:
        print(
            "WARNING: ebook-meta not found; stamp seeds fall back to the "
            "filename parse alone (embedded metadata unread).",
            file=sys.stderr,
        )
    for path in files:
        entry = manifest.new_file_entry(path)
        entry["size"] = os.path.getsize(path)
        entry["stamps"] = _stamps_from_filename(path)
        if ebook_meta is not None:
            embedded = _stamps_from_embedded(path)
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

    bindery_shape = _vet_bindery_inventory(
        downloads_dir,
        [
            entry["path"]
            for entry in man["files"]
            if not (quarantine and entry["verdict"] == "quarantined")
        ],
        apply_lossy=apply_lossy,
    )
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
    for book in bindery_shape.get("books", []):
        if isinstance(book, dict) and book.get("status") in ("problem", "error"):
            trouble[os.path.abspath(str(book.get("path") or ""))] = book
    for entry in man["files"]:
        book = trouble.get(os.path.abspath(entry["path"]))
        # An entry with a FINAL verdict (a duplicate refusal) never
        # imports anyway; a bindery trouble decision on top of it would
        # be one more gate to clear for a file already refused.
        if book is not None and entry["verdict"] != "duplicate_refused":
            bits = []
            audit = book.get("audit") or {}
            repair = book.get("repair") or {}
            if audit.get("status") and audit.get("status") != "clean":
                bits.append(f"audit {audit['status']}")
            if repair.get("status"):
                bits.append(f"repair {repair['status']}")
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
        if entry["verdict"] == "needs_decision":
            entry["verdict"] = "approved_for_import"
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
    stamp = _now_stamp()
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


def _fetch_metadata(isbn: str, opf_path: str) -> str:
    """fetch-ebook-metadata for one ISBN. Returns ok / no_result /
    ambiguous / failed (the timeout the manifest schema records).

    -o/--opf is a store flag: the OPF arrives on STDOUT, never at a
    path. The old cut passed opf_path after -o, a silently-ignored
    stray positional, so the file never existed, the success gate
    always failed, and the ok branch, _apply_opf, and the clobber
    watch were dead code (every import queued a bogus
    metadata_download decision). The stdout is staged to opf_path,
    exactly like run_backfill stages its own fetch."""
    try:
        proc = _run(
            ["fetch-ebook-metadata", "--identifier", f"isbn:{isbn}", "-o"],
            timeout=120,
        )
    except subprocess.TimeoutExpired:
        # A hung lookup is a failure, not an ambiguity: there is nothing
        # to disambiguate.
        return "failed"
    if proc.returncode != 0 or not proc.stdout.strip():
        # "multiple" only: the no-result output also says "No matches
        # found", so the bare word "matches" classified every empty
        # lookup as ambiguous.
        text = (proc.stdout + proc.stderr).lower()
        if "multiple" in text:
            return "ambiguous"
        return "no_result"
    with open(opf_path, "w", encoding="utf-8") as f:
        f.write(proc.stdout)
    return "ok"


def _date_only(value: str) -> str:
    return opf_apply.date_only(value)


def _apply_opf(book_id: int, opf_path: str, db_path: str) -> bool:
    """Apply a downloaded OPF through the shared applier."""
    ok, _detail = opf_apply.apply_opf_metadata(db_path, book_id, opf_path)
    return ok


def _recover_committed_ids(man, db_path: str, files: list[str]) -> int:
    """The #91 recovery pass: for each pending journal file, the book
    whose format is byte-identical AND whose #source, title, and authors
    all agree with the manifest's own record is the interrupted pass's
    commit; its id returns to the manifest. Anything less agreeing stays
    untouched -- the byte-identity floor refuses it on the retry, the
    same honest wall as before."""
    from cquarry.db import CalibreDB
    from cquarry.helpers import unpipe_author

    journal_paths = {os.path.abspath(p) for p in files}
    pending = {}
    for p in man["approved_for_import"]:
        entry = manifest.file_by_path(man, p)
        if (
            entry is not None
            and not entry["import"]["imported_id"]
            and os.path.abspath(p) in journal_paths
        ):
            pending[p] = entry
    if not pending:
        return 0
    db = CalibreDB(db_path)
    try:
        try:
            sources = db.load_custom_column("#source") or {}
        except ValueError:
            # A library without the #source column: the stamp half of
            # the check degenerates; bytes + title + authors still bind.
            sources = {}
        books = {book["id"]: book for book in db.get_all_books()}
        by_format: dict[str, list[tuple[str, int]]] = {}
        for candidate, book_id in db.format_path_index().items():
            fmt = Path(candidate).suffix.lstrip(".").upper()
            if book_id in books:
                by_format.setdefault(fmt, []).append((candidate, book_id))
        recovered = 0
        for path, entry in pending.items():
            fmt = entry["format"]
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            stamps = entry.get("stamps") or {}
            provenance = entry.get("provenance") or ""
            title = (stamps.get("title") or "").strip() or "Unknown"
            authors = {
                unpipe_author(author.strip()).lower()
                for author in (stamps.get("authors") or [])
                if author.strip()
            }
            for candidate, book_id in by_format.get(fmt, []):
                book = books[book_id]
                if book.get("title") != title:
                    continue
                if {
                    unpipe_author(author).lower()
                    for author in (book.get("authors") or [])
                } != authors:
                    continue
                if (sources.get(book_id) or "") != provenance:
                    continue
                try:
                    candidate_size = os.path.getsize(candidate)
                except OSError:
                    continue
                if candidate_size != size or not filecmp.cmp(
                    path, candidate, shallow=False
                ):
                    continue
                entry["import"]["imported_id"] = book_id
                recovered += 1
                break
        return recovered
    finally:
        db.close()


def run_phase2(
    manifest_path: str,
    db_path: str,
    *,
    backup_dir: str | None = None,
    audience: str = DEFAULT_AUDIENCE,
    quiet: bool = False,
) -> int:
    """Import the manifest's approved files. Guards first: signed,
    decisions_needed empty, Calibre closed; --backup-dir mandatory."""
    try:
        man = manifest.load(manifest_path)
    except (OSError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if not man["signed"]:
        print(
            "ERROR: the manifest is not signed; sign the phase-1 report "
            "(the signature is the standing lossy consent) before phase 2.",
            file=sys.stderr,
        )
        return 2
    # metadata_download entries are phase 2's own product (phase 3's
    # input); every other kind predates the import and blocks it. Two
    # exceptions. A lossy_consent the reviewer resolved in-manifest
    # ("resolution": "apply"): that resolution IS the consent, and the
    # strips are driven below instead of blocking the import. And a
    # duplicate decision on a file the mint already refused (issue #60):
    # the verdict IS the resolution -- duplicate_refused plus the match
    # named in the decision's detail is the durable record, and the
    # approved list already excludes the file -- so it is not open work.
    # A duplicate decision pointing at any other verdict (a stale or
    # hand-edited pairing) still blocks, fail-closed.
    dup_refused = {
        f.get("path") for f in man["files"] if f.get("verdict") == "duplicate_refused"
    }
    blockers = [
        d
        for d in man["decisions_needed"]
        if d["kind"] != "metadata_download"
        and not (d["kind"] == "lossy_consent" and d.get("resolution") == "apply")
        and not (d["kind"] == "duplicate" and d.get("file") in dup_refused)
    ]
    if blockers:
        print(
            f"ERROR: {len(blockers)} decision(s) still open; "
            "resolve them before importing.",
            file=sys.stderr,
        )
        return 2
    rc, backup = guards.preflight_write_rails(
        db_path,
        backup_dir=backup_dir,
        require_backup=True,
        check_calibre=True,
        context_label="phase 2",
        missing_backup_message=(
            "ERROR: phase 2 requires --backup-dir (outside the library)."
        ),
    )
    if rc:
        return rc

    # The file-side repair step: bindery's gate-accepted repairs apply
    # NOW, before anything is imported. Two triggers: the in-manifest
    # lossy consent (see _mirror_bindery_decisions) and any signed
    # pending repair record on an approved file -- bindery 1.3.0's
    # decision split moved gate-accepted NON-lossy repairs to an "apply"
    # decision needing no consent, but phase 1 is read-only, so phase 2
    # owns the application (issue #97: the old trigger keyed only on
    # lossy consent, so a wave with only structural repairs imported
    # unrepaired EPUBs). Consent is all-or-nothing (bindery's re-drive
    # applies every gate-accepted repair in the tree), so lossy consent
    # must cover every flagged file before anything runs.
    flagged = {f["path"] for f in man["files"] if f["lossy"]["flagged"]}
    lossy_consents = {
        d["file"]
        for d in man["decisions_needed"]
        if d["kind"] == "lossy_consent" and d.get("resolution") == "apply"
    }
    approved = set(man["approved_for_import"])
    pending = {
        f["path"]
        for f in man["files"]
        if f["lossy"]["repairs"]
        and f["path"] in approved
        and any(not r.get("applied") for r in f["lossy"]["repairs"])
    }
    # All-or-nothing, keyed on what can still be stripped: an
    # --apply-lossy mint carries flagged records that are already
    # applied and deliberately NO lossy_consent decisions (the flag
    # carried the consent), so flagging on `flagged` alone would
    # dead-end that documented path. What needs consent is a flagged
    # file still PENDING: if any re-drive trigger exists while an
    # unconsented pending flagged file exists, refuse -- the re-drive
    # would strip it without consent (and hand-deleted decisions on a
    # dry mint hit exactly this shape).
    pending_flagged = {p for p in pending if p in flagged}
    if (
        (pending or lossy_consents)
        and pending_flagged
        and not pending_flagged <= lossy_consents
    ):
        print(
            "ERROR: lossy consent is all-or-nothing: "
            f"{len(pending_flagged - lossy_consents)} lossy-flagged "
            "file(s) still pending consent while repairs are ready to "
            "apply; resolve every lossy_consent (or none), then re-sign.",
            file=sys.stderr,
        )
        return 2
    if pending or lossy_consents:
        # The re-drive is scoped to THIS manifest's files (#108): bindery's
        # sweep walks whatever tree it is handed, so handing it the
        # downloads root let one trigger apply repairs -- lossy strips
        # included -- to every EPUB under it, including other mints'
        # completed/ staging trees and _quarantine/ refusals whose consent
        # records never covered this pass. The trigger files stage into a
        # temp slice (one file per subdir, so repeated basenames cannot
        # collide), bindery drives that slice only, and the repaired bytes
        # copy back onto the real files before the flip gate judges them.
        staged: dict[str, str] = {}
        copy_failed: set[str] = set()
        flip_set = pending | (lossy_consents & approved)
        with tempfile.TemporaryDirectory(prefix="cquarry-redrive-") as stage:
            for i, path in enumerate(sorted(flip_set)):
                sub = os.path.join(stage, str(i))
                os.makedirs(sub, exist_ok=True)
                staged_path = os.path.join(sub, os.path.basename(path))
                shutil.copy2(path, staged_path)
                staged[os.path.abspath(staged_path)] = os.path.abspath(path)
            shape = _bindery_phase1(stage, apply_lossy=True)
            for b in shape.get("books", []):
                if isinstance(b, dict):
                    real = staged.get(os.path.abspath(str(b.get("path") or "")))
                    if real is not None:
                        # The records ride the REAL paths from here on;
                        # the flip gate reads manifest paths.
                        b["path"] = real
            # A staged repair lands only when it copies back: a failed
            # copy joins the flip pass's failures below, whatever its
            # record says.
            for staged_path, real in staged.items():
                try:
                    _replace_repaired_epub(Path(staged_path), Path(real).resolve())
                except OSError as e:
                    copy_failed.add(real)
                    print(
                        f"ERROR: could not copy the repaired file back to "
                        f"{os.path.basename(real)}: {e}",
                        file=sys.stderr,
                    )
        books_by_path = {
            os.path.abspath(str(b.get("path") or "")): b
            for b in shape.get("books", [])
            if isinstance(b, dict)
        }
        # The refuse/flip pass judges the per-book record bindery's
        # re-drive wrote: `applied` true with an accept/partial status
        # and a summary means the strips landed (a still-fatal partial
        # is never applied; stamping it applied would import an
        # unrepaired file, issue #84). A book the re-drive reads CLEAN
        # -- audit clean, no repair record at all, or an explicit
        # nochange -- is satisfied, not refused: the preemption class
        # (#19, a same-day sweep got there first) and this pass's own
        # retry after a sibling failed both land here, which is what
        # breaks the old retry deadlock. An `equal` verdict is NOT
        # satisfied: bindery's equal branch SKIPS the apply (its bar
        # said no change was warranted, which for the dead-font strip
        # means the consented strip never landed), so it refuses like
        # any other unapplied repair.
        failed: list[str] = []
        # The nochange-with-measured-errors class (issue #233): the
        # re-drive changed nothing and bindery still reports the book as
        # less than clean, so the refusal is named apart from the
        # unapplied repairs instead of sending the operator probing.
        # Path -> the book status bindery reported.
        nochange_residual: dict[str, str] = {}
        for path in sorted(flip_set):
            absolute = os.path.abspath(path)
            if absolute in copy_failed:
                failed.append(path)
                continue
            book = books_by_path.get(absolute)
            repair = book.get("repair") if isinstance(book, dict) else None
            book_clean = isinstance(book, dict) and book.get("status") == "clean"
            nochange = isinstance(repair, dict) and repair.get("status") == "nochange"
            already_clean = book_clean and (repair is None or nochange)
            if not already_clean and (
                not isinstance(repair, dict)
                or not repair.get("applied")
                or repair.get("status") not in ("accept", "partial")
                or not (repair.get("summary") or "").strip()
            ):
                failed.append(path)
                if nochange and isinstance(book, dict):
                    nochange_residual[path] = str(book.get("status") or "unknown")
                continue
            entry = manifest.file_by_path(man, path)
            for record in entry["lossy"]["repairs"]:
                record["applied"] = True
        if failed:
            # Durable before the exit: the succeeded files' strips
            # already happened on disk, so their flips record, and each
            # failure carries its own manual_repair decision the
            # blockers filter enforces on the retry (the old shape
            # returned WITHOUT saving; the retry's nochange reports then
            # deadlocked the batch forever, issue #84).
            for path in failed:
                if not any(
                    d["kind"] == "manual_repair" and d.get("file") == path
                    for d in man["decisions_needed"]
                ):
                    if path in nochange_residual:
                        detail = (
                            "bindery's re-drive made no change and still reports "
                            f"the book as {nochange_residual[path]} (repair "
                            "nochange): the consented strip leaves errors bindery "
                            "will not clear; fix the file by hand or exclude it "
                            "from the batch"
                        )
                    else:
                        detail = (
                            "bindery could not apply the pending repair "
                            "(still-fatal, refused, or bindery's equal "
                            "bar skipped it): fix the file by hand or "
                            "exclude it from the batch"
                        )
                    manifest.add_decision(
                        man, "manual_repair", file=path, detail=detail
                    )
            manifest.save(man, manifest_path)
            print(
                "ERROR: bindery could not apply the pending repairs to "
                f"{len(failed)} file(s) "
                f"({', '.join(os.path.basename(p) for p in failed)}); "
                "nothing was imported. The pass recorded what it did; "
                "resolve the manual_repair decision(s), then re-sign.",
                file=sys.stderr,
            )
            if nochange_residual:
                statuses = ", ".join(sorted(set(nochange_residual.values())))
                print(
                    f"  {len(nochange_residual)} of those made no change and "
                    f"still measure errors (repair nochange, book {statuses}): "
                    + ", ".join(os.path.basename(p) for p in nochange_residual),
                    file=sys.stderr,
                )
            return 1
        man["decisions_needed"] = [
            d for d in man["decisions_needed"] if d["kind"] != "lossy_consent"
        ]
        # Durable before the import: a crash after this point must not
        # re-drive the strips on a resume (save re-seals the signed
        # manifest).
        manifest.save(man, manifest_path)

    # #91: the recovery pass rides a journal written just before the
    # batch. A crash (or a failed save) between the import commit and
    # the manifest save used to strand the committed books without
    # their ids: the retry refused on the byte-identity floor and phase
    # 3 refused for lack of ids. On a retry, a byte-identical library
    # match whose #source, title, and authors all agree with the
    # manifest's own record restores the id instead of refusing.
    journal_path = f"{manifest_path}.import-journal.json"
    journal = None
    try:
        with open(journal_path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("manifest") == os.path.abspath(
            manifest_path
        ):
            journal = data
    except OSError, json.JSONDecodeError:
        journal = None
    if journal:
        recovered = _recover_committed_ids(man, db_path, journal.get("files") or [])
        if recovered:
            print(
                f"Recovered {recovered} committed import(s) from the "
                "interrupted pass's journal; the manifest carries their "
                "ids again.",
                file=sys.stderr,
            )
            manifest.save(man, manifest_path)
    # The fresh journal for THIS attempt: a fault before the commit
    # leaves a journal whose files recover nothing, and the next attempt
    # overwrites it; the durable save after the batch is what removes it.
    with open(journal_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "manifest": os.path.abspath(manifest_path),
                "files": [os.path.abspath(p) for p in man["approved_for_import"]],
            },
            f,
        )

    from cquarry.write import WritableCalibreDB

    imported: list[tuple[str, int]] = []
    try:
        with WritableCalibreDB(db_path) as wdb:
            with wdb.batch():
                for path in man["approved_for_import"]:
                    entry = manifest.file_by_path(man, path)
                    if entry is None or entry["import"]["imported_id"]:
                        continue  # resumable: already imported
                    if not os.path.exists(path):
                        manifest.add_decision(
                            man,
                            "manual_repair",
                            file=path,
                            detail="approved file vanished since phase 1",
                        )
                        continue
                    stamps = entry["stamps"] or {}
                    # The GUI add door catalogues a declared EPUB cover on
                    # import; the verb door owns the same extraction now
                    # (issue #34). A file with no declared cover imports
                    # uncovered exactly as before (has_cover=0; the library
                    # linter's EVERY_BOOK_COVER check is the surfacing
                    # mechanism), and the extractor never raises.
                    cover = (
                        declared_epub_cover(path) if entry["format"] == "EPUB" else None
                    )
                    if cover is not None:
                        entry["import"]["fixes"].append("declared EPUB cover applied")
                    book_id = wdb.add_book(
                        stamps.get("title") or "Unknown",
                        stamps.get("authors") or [],
                        formats=[path],
                        cover=cover,
                        identifiers=(
                            {"isbn": stamps["isbn"]} if stamps.get("isbn") else None
                        ),
                        language=stamps.get("language"),
                        pubdate=stamps.get("pubdate"),
                        publisher=stamps.get("publisher"),
                    )
                    entry["import"]["imported_id"] = book_id
                    imported.append((path, book_id))
                    # The pathway's reset, scoped to the ids this run imported.
                    entry["import"]["clears"]["tags_removed"] = wdb.clear_tags(book_id)
                    entry["import"]["clears"]["rating_cleared"] = wdb.clear_rating(
                        book_id
                    )
                    provenance = entry.get("provenance")
                    if provenance:
                        changed = wdb.set_custom_column(book_id, "#source", provenance)
                        if not changed:
                            # A matching add-book default is already in this
                            # transaction. Clear just that value and require a
                            # real write to prove the stamp landed.
                            changed = wdb.set_custom_column(
                                book_id, "#source", None
                            ) and (
                                wdb.set_custom_column(book_id, "#source", provenance)
                            )
                        if not changed:
                            raise RuntimeError(
                                f"#source stamp {provenance!r} for book "
                                f"{book_id} ({os.path.basename(path)}) "
                                "wrote no state; the import batch rolls "
                                "back"
                            )
                    wdb.add_custom_column_values(book_id, "#audience", [audience])
                    entry["import"]["fixes"].append("filename-derived stamps applied")
    except Exception as e:
        # The batch rolled back, so the library was never modified (and
        # since cquarry 1.15 no orphaned book directories survive it
        # either). The backup is the belt-and-braces restore point.
        print(
            f"ERROR: import failed; the batch rolled back and nothing was "
            f"written ({e}). Pre-run backup: {backup}.",
            file=sys.stderr,
        )
        return 1

    # The resume record goes to disk BEFORE the download segment: the
    # downloads are unguarded subprocess work, and a crash there must not
    # cost the imported ids (a rerun would re-import or refuse on the
    # byte-identity floor).
    manifest.save(man, manifest_path)
    # The batch is durable in the manifest now; the #91 journal's job is
    # done. A crash before this line left it in place for the retry's
    # recovery pass.
    try:
        os.unlink(journal_path)
    except OSError:
        pass

    # The download segment: per-book, Calibre-open-safe, never a guess.
    # Include journal-recovered imports and any earlier imports whose
    # metadata outcome was never saved. If Calibre opened since commit,
    # defer the downloads to phase 3.
    from cquarry.db import CalibreDB

    live_after_commit = guards.calibre_running()
    for path in man["approved_for_import"]:
        entry = manifest.file_by_path(man, path)
        if entry is None or entry["import"]["download_outcome"] is not None:
            continue
        book_id = entry["import"]["imported_id"]
        if not book_id:
            continue
        isbn = (entry["stamps"] or {}).get("isbn")
        outcome = "deferred_to_phase3"
        if not live_after_commit and isbn:
            opf_dir = manifest.manifests_dir(os.path.dirname(db_path))
            os.makedirs(opf_dir, exist_ok=True)
            opf_path = os.path.join(opf_dir, f"_download_{book_id}.opf")
            outcome = _fetch_metadata(isbn, opf_path)
            if outcome == "ok" and not _apply_opf(book_id, opf_path, db_path):
                outcome = "failed"
            Path(opf_path).unlink(missing_ok=True)
        entry["import"]["download_outcome"] = outcome
        if outcome != "ok":
            manifest.add_decision(
                man,
                "metadata_download",
                file=path,
                book_id=book_id,
                detail=outcome,
            )
        else:
            db = CalibreDB(db_path)
            try:
                book = db.get_book(book_id)
                downloaded_authors = (book or {}).get("authors") or []
                stamped = (entry["stamps"] or {}).get("authors") or []
                if downloaded_authors != stamped:
                    entry["import"]["clobber_watch"] = {
                        "stamped": stamped,
                        "post_download": downloaded_authors,
                    }
            finally:
                db.close()
        manifest.save(man, manifest_path)

    if not quiet:
        print(f"Phase 2: imported {len(imported)} book(s); backup {backup}.")
        for path, book_id in imported:
            print(f"  {os.path.basename(path)} -> book {book_id}")
        pending = len(man["decisions_needed"])
        if pending:
            print(f"{pending} decision(s) queued for phase 3.")
    return 0


# ---------------------------------------------------------------------------
# phase 3: curation, then the mechanical pass
# ---------------------------------------------------------------------------


def _precedent_tags(db_path: str, authors: list[str]) -> list[str]:
    """Tags shared by the same author's other books (tag-by-precedent).

    The four-table JOIN is cquarry's since 1.22 (CalibreDB.precedent_tags;
    the frontend-only split owns every SQL read, and this was the last
    unrecorded raw-SQL read in the tier). This wrapper only opens the
    read-only connection."""
    from cquarry.db import CalibreDB

    db = CalibreDB(db_path)
    try:
        return db.precedent_tags(authors)
    finally:
        db.close()


def _prompt_answers(db_path: str, dossiers: list[dict]) -> dict[int, dict]:
    """Interactive decision gates (tag-by-precedent, description rewrite,
    field fixes). Only used on a TTY; scripts pass --answer-file."""
    answers: dict[int, dict] = {}
    for d in dossiers:
        b = d["book"]
        print(f"\n=== {b['id']}: {b['title']} ===")
        suggestions = _precedent_tags(db_path, b["authors"])
        if suggestions:
            print(f"  precedent tags: {', '.join(suggestions)}")
        raw = input("tags (comma-separated, empty to skip): ").strip()
        entry: dict[str, Any] = {}
        if raw:
            entry["tags"] = [t.strip() for t in raw.split(",") if t.strip()]
        raw = input("replace description with pasted HTML? (empty = keep): ").strip()
        if raw:
            entry["comments_html"] = raw
        answers[b["id"]] = entry
    return answers


def run_phase3(
    manifest_path: str,
    db_path: str,
    *,
    answer_file: str | None = None,
    quiet: bool = False,
) -> int:
    """Curate the phase-2 imports (one batch for the decided fixes), then
    the mechanical pass: bindery phase3, file reconciliation, re-validate,
    and the prose batch record."""
    try:
        man = manifest.load(manifest_path)
    except (OSError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    imported_ids = [
        f["import"]["imported_id"] for f in man["files"] if f["import"]["imported_id"]
    ]
    if not imported_ids:
        print(
            "ERROR: the manifest records no imported ids; run phase 2 first.",
            file=sys.stderr,
        )
        return 2

    from cquarry.integrity import find_untagged

    from cquarry.db import CalibreDB

    db = CalibreDB(db_path)
    try:
        untagged = set(find_untagged(db))
        batch_set = [i for i in imported_ids if i in untagged]
        already = [i for i in imported_ids if i not in untagged]
        dossiers = [
            d
            for d in (db.get_book_dossier(i, include_comments=True) for i in batch_set)
            if d is not None
        ]
    finally:
        db.close()
    if already and not quiet:
        print(f"{len(already)} imported book(s) already tagged; skipping them.")

    # The same rail as phase 2 and set mode: no writable open against a
    # live Calibre. It sits before the answer gates so a refused run
    # never prompts.
    rc, _ = guards.preflight_write_rails(
        None,
        require_backup=False,
        check_calibre=True,
        context_label="phase 3",
    )
    if rc:
        return rc

    if imported_ids and shutil.which("bindery") is None:
        # The mechanical pass (bindery run phase3 + reconcile) runs later;
        # a missing bindery used to raise FileNotFoundError AFTER the
        # curation batch had already committed (issue #84). The check is
        # the phase-3 gate, and it sits with the other pre-answer gates
        # so a refused run never prompts the reviewer through the
        # dossiers first.
        print(
            "ERROR: bindery is not on PATH; phase 3's mechanical pass "
            "cannot run. Install it (uv tool install bindery-cli) and "
            "re-run.",
            file=sys.stderr,
        )
        return 1

    if answer_file:
        try:
            with open(answer_file, encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            print(f"ERROR: cannot read the answer file: {e}", file=sys.stderr)
            return 2
        if not isinstance(raw, dict):
            print(
                "ERROR: the answer file must be a JSON object keyed by book id.",
                file=sys.stderr,
            )
            return 2
        try:
            answers = {int(k): v for k, v in raw.items()}
        except ValueError, TypeError:
            print(
                "ERROR: every answer-file key must be an integer book id.",
                file=sys.stderr,
            )
            return 2
        known = set(imported_ids)
        unknown = sorted(set(answers) - known)
        if unknown:
            # Extra answers are never silently dropped: they name books
            # this manifest did not import, which is usually a mistake.
            print(
                f"WARNING: answer file names ids this manifest did not "
                f"import (ignored): {unknown}",
                file=sys.stderr,
            )
        # The whole file is validated BEFORE the writer opens (#98): a
        # string where the tag list belongs used to commit one tag per
        # character at exit 0, and a non-object answer or fixes died
        # inside the batch. One malformed answer refuses the file, so a
        # valid first answer never half-applies around a bad second one.
        for book_id, answer in answers.items():
            if not isinstance(answer, dict):
                print(
                    f"ERROR: answer for book {book_id} must be a JSON object "
                    f"(got {type(answer).__name__}).",
                    file=sys.stderr,
                )
                return 2
            tags = answer.get("tags")
            if tags is not None and (
                not isinstance(tags, list) or not all(isinstance(t, str) for t in tags)
            ):
                print(
                    f"ERROR: answer for book {book_id}: 'tags' must be a "
                    "list of strings (a bare string would commit one tag "
                    "per character).",
                    file=sys.stderr,
                )
                return 2
            comments = answer.get("comments_html")
            if comments is not None and not isinstance(comments, str):
                print(
                    f"ERROR: answer for book {book_id}: 'comments_html' "
                    "must be a string.",
                    file=sys.stderr,
                )
                return 2
            fixes = answer.get("fixes")
            if fixes is not None and not isinstance(fixes, dict):
                print(
                    f"ERROR: answer for book {book_id}: 'fixes' must be a "
                    "JSON object of field -> value.",
                    file=sys.stderr,
                )
                return 2
            for field, value in (fixes or {}).items():
                if writeops.is_forbidden_column(field):
                    print(
                        f"ERROR: answer file for book {book_id} names {field!r}: "
                        f"{'/'.join(_BANNED_ANSWER_FIELDS)} are never written "
                        "by tools (library NON-NEGOTIABLES).",
                        file=sys.stderr,
                    )
                    return 2
                if field == "authors" and (
                    not isinstance(value, list)
                    or not value
                    or any(not isinstance(author, str) for author in value)
                ):
                    print(
                        f"ERROR: answer for book {book_id}: fixes.authors "
                        "must be a non-empty list of strings.",
                        file=sys.stderr,
                    )
                    return 2
                if (
                    field == "title"
                    or (field in ("publisher", "pubdate") and value is not None)
                ) and not isinstance(value, str):
                    print(
                        f"ERROR: answer for book {book_id}: fixes.{field} must be a string.",
                        file=sys.stderr,
                    )
                    return 2
    elif sys.stdin.isatty():
        try:
            answers = _prompt_answers(db_path, dossiers)
        except EOFError:
            print(
                "ERROR: input ended during phase 3 review. Use --answer-file to provide answers.",
                file=sys.stderr,
            )
            return 2
    else:
        print(
            "ERROR: no --answer-file and stdin is not a TTY; phase 3's "
            "decision gates need answers or a terminal.",
            file=sys.stderr,
        )
        return 2

    actions: list[tuple[str, Any]] = []
    curated = 0
    for d in dossiers:
        book_id = d["book"]["id"]
        answer = answers.get(book_id) or {}
        if not answer:
            continue
        if answer.get("tags") is not None:
            actions.append(
                (
                    f"clear tags on book {book_id}",
                    writeops.action_clear_tags(book_id, quiet=True),
                )
            )
            if answer["tags"]:
                actions.append(
                    (
                        f"add tags on book {book_id}",
                        writeops.action_add_tag(
                            book_id, list(answer["tags"]), quiet=True
                        ),
                    )
                )
        if answer.get("comments_html") is not None:
            actions.append(
                (
                    f"set comments on book {book_id}",
                    writeops.action_set_comments(
                        book_id, answer["comments_html"], quiet=True
                    ),
                )
            )
        for field, value in (answer.get("fixes") or {}).items():
            if field == "title":
                actions.append(
                    (
                        f"set title of book {book_id}",
                        writeops.action_set_title(book_id, value, quiet=True),
                    )
                )
            elif field == "authors":
                actions.append(
                    (
                        f"set authors of book {book_id}",
                        writeops.action_set_authors(book_id, value, quiet=True),
                    )
                )
            elif field == "publisher":
                if value:
                    actions.append(
                        (
                            f"set publisher of book {book_id}",
                            writeops.action_set_publisher(book_id, value, quiet=True),
                        )
                    )
                else:
                    actions.append(
                        (
                            f"clear publisher of book {book_id}",
                            writeops.action_clear_publisher(book_id, quiet=True),
                        )
                    )
            elif field == "pubdate":
                actions.append(
                    (
                        f"set pubdate of book {book_id}",
                        writeops.action_set_pubdate(book_id, value, quiet=True),
                    )
                )
            else:
                actions.append(
                    (
                        f"set #{str(field).lstrip('#')} on book {book_id}",
                        writeops.action_set_column(book_id, field, value, quiet=True),
                    )
                )
        curated += 1

    if actions:
        try:
            rc = writeops.run_write_batch(
                db_path, actions, quiet=True, check_calibre=False
            )
        except Exception as e:
            print(f"ERROR: curation batch failed and rolled back: {e}", file=sys.stderr)
            return 1
        if rc != 0:
            return rc

    library_dir = os.path.dirname(db_path)
    if imported_ids:
        ids_csv = ",".join(str(i) for i in imported_ids)
        bindery = _run(
            ["bindery", "run", "phase3", "--ids", ids_csv],
            cwd=library_dir,
            timeout=3600,
        )
        # Bindery's contract: 0 clean, 2 trouble, 1 an INVOCATION error
        # (epubcheck missing, bad args) -- the old "not in (0, 1)" read
        # that invocation failure as a clean pass (issue #84). Failure
        # detail survives --quiet: quiet suppresses decoration, never
        # trouble.
        if bindery.returncode == 1:
            print(
                f"bindery run phase3 failed to run: {bindery.stderr.strip()}",
                file=sys.stderr,
            )
        elif bindery.returncode == 2:
            print(
                f"bindery run phase3 reported: {bindery.stderr.strip()}",
                file=sys.stderr,
            )
        reconcile = capture(
            reconcile_file_metadata.main,
            [
                db_path,
                "--apply",
                "--repair-pdf",
                "--id",
                ids_csv,
            ],
        )
        # Detail survives for ANY nonzero reconcile exit: a COMPLETED
        # WITH ERRORS run (its 1) fails the verb below, so its captured
        # detail must reach the console too.
        if reconcile.returncode != 0:
            print(f"reconcile reported: {reconcile.stderr.strip()}", file=sys.stderr)
        validate = capture(validate_metadata.validate_library, [db_path])
        validator_clean = validate.returncode == 0
        if not validator_clean:
            print("validator NOT clean", file=sys.stderr)
            for detail in (validate.stdout, validate.stderr):
                if detail.strip():
                    print(detail.strip(), file=sys.stderr)
        # Any nonzero bindery exit is mechanical trouble: 2 is bindery's
        # own "trouble found", and 1 is an invocation error (epubcheck
        # missing, bad args), not a clean pass (issue #84: the old
        # "not in (0, 1)" read that invocation failure as success).
        # Reconcile's own 1 means failed operations or unresolved drift
        # (its COMPLETED WITH ERRORS contract) -- mechanical trouble too.
        mechanical_trouble = bindery.returncode != 0 or reconcile.returncode != 0
    else:
        validator_clean = True
        mechanical_trouble = False

    record_path = os.path.join(
        library_dir,
        ".claude",
        f"project_import_{datetime.now().strftime('%Y%m%d-%H%M%S')}.md",
    )
    os.makedirs(os.path.dirname(record_path), exist_ok=True)
    with open(record_path, "w", encoding="utf-8") as f:
        f.write(f"# Import batch {manifest_path}\n\n")
        f.write(f"- imported: {len(imported_ids)} book(s)\n")
        f.write(f"- curated this run: {curated}\n")
        f.write(f"- validator clean: {validator_clean}\n")
        f.write(
            f"- bindery/reconcile trouble: {'yes' if mechanical_trouble else 'no'}\n"
        )
        f.write(f"- decisions still open: {len(man['decisions_needed'])}\n\n")
        for entry in man["files"]:
            if entry["import"]["imported_id"]:
                f.write(
                    f"- #{entry['import']['imported_id']} "
                    f"{entry['stamps'].get('title', entry['path'])} "
                    f"(source: {entry.get('provenance') or 'unrecorded'})\n"
                )
    if not quiet:
        print(
            f"Phase 3: curated {curated} book(s); validator "
            f"{'clean' if validator_clean else 'NOT clean'}; record {record_path}."
        )
        print("Remember to declare any new taxonomy vocabulary.")
    return 0 if validator_clean and not mechanical_trouble else 1


def approve_manifest(manifest_path: str) -> int:
    """Re-derive the approved set from the per-file verdicts (``cquarry run
    approve``), the sanctioned propagation for a reviewer verdict flip.

    The 2026-09-19 hole: a flip required editing ``verdict`` AND rebuilding
    ``approved_for_import`` by hand -- two places, no warning on divergence,
    and sign sealed whatever the list said. The verdict field is the single
    source of truth; this verb re-derives the list from it (REPLACE, so a
    flip back to a refusal also propagates) and saves. Loads like sign
    (structure checks, no seal check) so a deliberate post-sign edit can be
    re-approved instead of dead-ending; save() re-seals a signed manifest
    over its new content."""
    try:
        with open(manifest_path, encoding="utf-8") as f:
            man = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        print(f"ERROR: cannot read the manifest: {e}", file=sys.stderr)
        return 2
    if not isinstance(man, dict):
        print("ERROR: the manifest is not a JSON object.", file=sys.stderr)
        return 2
    problems = manifest.validate(man, check_seal=False, check_approval_pairing=False)
    if problems:
        print("ERROR: invalid manifest: " + "; ".join(problems), file=sys.stderr)
        return 2
    added, removed = manifest.approve_from_verdicts(man)
    try:
        manifest.save(man, manifest_path)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    print(
        f"Approved set re-derived from the verdicts: "
        f"{len(man['approved_for_import'])} approved "
        f"(+{len(added)} / -{len(removed)})."
    )
    for path in added:
        print(f"  + {path}")
    for path in removed:
        print(f"  - {path}")
    if man.get("signed"):
        print(
            "The manifest was signed; the save re-sealed it over the new "
            "list. Re-run `cquarry run sign` to refresh the signature "
            "timestamp."
        )
    return 0


def sign_manifest(manifest_path: str) -> int:
    """Seal the reviewed manifest for phase 2 (``cquarry run sign``).

    Loads the raw JSON and checks structure but NOT the seal, so both the
    first sign and a re-sign after a deliberate post-sign edit work; the
    human re-signing IS the approval of the new content. One derivation is
    enforced at this door: the approved list must match what the per-file
    verdicts imply. A divergence is the 2026-09-19 flip-without-propagation
    hole -- sign refuses and names `run approve` as the fix, instead of
    sealing a list that disagrees with the verdicts it also seals."""
    try:
        with open(manifest_path, encoding="utf-8") as f:
            man = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        print(f"ERROR: cannot read the manifest: {e}", file=sys.stderr)
        return 2
    if not isinstance(man, dict):
        print("ERROR: the manifest is not a JSON object.", file=sys.stderr)
        return 2
    problems = manifest.validate(man, check_seal=False, check_approval_pairing=False)
    if problems:
        print("ERROR: invalid manifest: " + "; ".join(problems), file=sys.stderr)
        return 2
    # The pairing cross-check is replaced by this stronger derivation: it
    # covers BOTH divergence directions (over-listed and under-listed),
    # and the refusal names the verb that repairs it.
    derived = manifest.approved_from_verdicts(man)
    listed = sorted(man.get("approved_for_import") or [])
    if derived != listed:
        print(
            "ERROR: approved_for_import disagrees with the per-file verdicts "
            f"({len(derived)} file(s) carry the approved verdict, "
            f"{len(listed)} are listed). Verdicts are the single source of "
            "truth: re-derive the list with `cquarry run approve --manifest "
            "FILE`, then sign again.",
            file=sys.stderr,
        )
        return 2
    again = bool(man.get("signed"))
    manifest.sign(man)
    try:
        manifest.save(man, manifest_path)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    lossy = sum(1 for f in man["files"] if f["lossy"]["flagged"])
    print(
        f"{'Re-signed' if again else 'Signed'}: {manifest_path} "
        f"({len(man['approved_for_import'])} approved, {lossy} lossy-flagged)."
    )
    print("phase 2 recomputes the seal at load and refuses any later edit.")
    return 0


INTEGRATE_PHASES = (
    "convert",
    "polish",
    "cover",
    "cover-source",
    "export",
    "merge",
    "flush",
    "backfill",
    "trash",
    "backup-metadata",
    "restore-database",
    "create-library",
    "clone",
    "fts-index",
    "catalog-epub",
    "catalog-bibtex",
    "data-files",
)


def dispatch_run(args) -> int:
    """The `cquarry run` subcommand dispatch (the acquisition phases and
    the Phase 19 C integration verbs)."""
    from cquarry_cli.cli import find_db

    # --restrict scopes the read surface only (spec 3.4); the run verbs
    # take explicit targets. main() dispatches `run` before the
    # read-surface refusal gate, so `--restrict EXPR run ...` used to
    # silently ignore the modifier entirely.
    if getattr(args, "restrict", None):
        print(
            "ERROR: --restrict scopes read modes only; the run verbs "
            "take explicit targets (--ids/--search).",
            file=sys.stderr,
        )
        return 2

    try:
        if args.phase in ("customize", "debug-tools", "device", "news"):
            # The no-library verbs route before any database resolution.
            from cquarry_cli.headless import dispatch_headless

            return dispatch_headless(args)

        if args.phase in INTEGRATE_PHASES:
            from cquarry_cli.integrate import dispatch_integrate

            return dispatch_integrate(args)
    except subprocess.TimeoutExpired as e:
        executable = e.cmd[0] if isinstance(e.cmd, (list, tuple)) and e.cmd else e.cmd
        tool = Path(executable).name if isinstance(executable, str) else args.phase
        print(f"ERROR: {tool} timed out after {e.timeout:g} seconds.", file=sys.stderr)
        return 1

    quiet = bool(getattr(args, "quiet", False))
    # Usage guards precede the library resolution for every phase: a
    # missing argument must exit 2 whether or not a library is
    # discoverable, and the seal works on the manifest file alone.
    if args.phase == "sign":
        if not args.manifest:
            print("ERROR: run sign needs --manifest FILE.", file=sys.stderr)
            return 2
        return sign_manifest(args.manifest)
    if args.phase == "phase1" and not args.dir:
        print("ERROR: run phase1 needs the downloads directory.", file=sys.stderr)
        return 2
    if args.phase in ("approve", "phase2", "phase3") and not args.manifest:
        print(f"ERROR: run {args.phase} needs --manifest FILE.", file=sys.stderr)
        return 2
    if args.phase == "approve":
        return approve_manifest(args.manifest)
    db_path = find_db(getattr(args, "db", None))
    if args.phase == "phase1":
        return run_phase1(
            args.dir,
            db_path,
            bindery_report=args.bindery_report,
            stamp=args.stamp,
            apply_lossy=args.apply_lossy,
            quarantine=args.quarantine,
            quiet=quiet,
            exclude_dirs=args.exclude_dirs or (),
            exclude_globs=args.exclude_globs or (),
        )
    if args.phase == "phase2":
        return run_phase2(
            args.manifest,
            db_path,
            backup_dir=args.backup_dir,
            # No flag means the documented default, never the literal
            # string 'None' the old argparse None produced.
            audience=args.audience or DEFAULT_AUDIENCE,
            quiet=quiet,
        )
    return run_phase3(
        args.manifest,
        db_path,
        answer_file=args.answer_file,
        quiet=quiet,
    )
