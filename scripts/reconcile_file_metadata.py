#!/usr/bin/env python3
"""
reconcile_file_metadata.py: compare a Calibre library's curated database
metadata against the metadata actually embedded in each book file, and
optionally push the database values into the files so the two agree.

The database is the source of truth. Calibre's `metadata.db` is where you curate
titles, authors, series, tags, publishers, dates, identifiers, and blurbs; the
copy embedded inside the EPUB/MOBI/AZW3/PDF/DJVU file is what travels with the
book when it leaves the library (a different reader, a phone, a backup). Those
two drift apart whenever you edit metadata in Calibre without re-exporting the
file. This script finds that drift and, with --apply, closes it. It never reads
file metadata back into the database; the flow is always database -> file.

What it does:
  * Reads the database read-only (handles a locked DB by copying it, like the
    cquarry package).
  * Reads each file's embedded metadata with `ebook-meta` (EPUB/MOBI/AZW3),
    `exiftool` (PDF; ebook-meta misreads some PDF XMP), or `djvused` (DJVU).
  * Diffs a per-format set of fields (see FORMAT_FIELDS) and reports, per book,
    which fields differ. Fields a format cannot reliably carry are not compared,
    to keep the noise down (a PDF is not faulted for lacking your tag tree).

With --apply (metadata embeds are scoped to drifted books):
  * Takes an out-of-library database backup before writes, then synchronizes
    stored byte counts with the files after all writers have finished.
  * EPUB/MOBI/AZW3: `calibredb embed_metadata`, which writes the full record
    (and the cover) straight from the database. For EPUB, the OPF is then
    normalized to exactly one dc:date: the database pubdate's date at UTC
    midnight, as a full ISO instant. calibredb's EPUB2 writer rewrites only
    the earliest dc:date and leaves every other one standing (a fetch-era
    run-clock value, the publisher original), and calibre's EPUB2 reader
    reports the minimum of the dates it finds, so such a file stayed
    multi-dated forever and read back as permanent pubdate drift (the
    #9177/#9635 class). The normalization deduplicates to the single
    canonical value; dcterms:modified and everything else in the package
    are untouched. The instant is full ISO, not date-only, because
    calibre's EPUB3 reader nudges a date-only value off month boundaries
    (day 1 becomes day 2), which read back one day off forever for every
    day-1 pubdate (issue #4). The embed is also followed by an identifier
    normalization (issue #11's reopen): calibre's embed writer preserves the
    package unique-identifier dc:identifier element VERBATIM and never
    removes scheme-less elements, so a deleted identifier type in either
    shape survives every re-embed and the read-back re-diff oscillates
    instead of converging. The pass rewrites the OPF's identifier set to
    exactly the database's (matching elements and file-only uri/ean extras
    stay, everything else goes, missing database entries are inserted, and a
    stale unique-identifier element is rewritten in place to the book uuid
    under calibre's own invisible scheme so the package reference never
    dangles). The embed is also followed by an NCX dtb:uid sync (issue
    #37): calibre's writer updates the OPF's unique-identifier element but
    never the EPUB2 NCX's dtb:uid meta, so every embedded EPUB with a
    producer uid there (an ISBN, an old uuid) fails epubcheck NCX-001 from
    that day on; the sync rewrites every NCX dtb:uid to the freshly
    embedded OPF identifier (1,133 books took that scar on one structural
    apply).
  * PDF: `exiftool` writes title/author/publisher/date to the Info dict and
    XMP. calibredb is skipped for PDF because it silently leaves some PDFs
    unchanged; exiftool wrote every PDF tested. A few PDFs have a damaged xref
    table that exiftool refuses; with `--repair-pdf` those are rebuilt in place
    by `qpdf --replace-input` (page count preserved) and the embed is retried.
    The `.~qpdf-orig` backup qpdf leaves beside the file is deleted on success,
    so these full-size copies do not accumulate in the (Calibre-scanned) tree.
  * DJVU: `djvused` sets the title and author (all DJVU's flat metadata holds);
    Calibre cannot embed DJVU.

Verify after embed (2026-09-16 lesson, the #9177 Discourses book): a writer
that exits 0 is not proof the file changed. `calibredb embed_metadata`
reported success while the book's EPUB kept its original EPUB3 `dc:date`, so
the file stayed drifted forever with nothing on the record. Every file an
embed claims is read back and re-diffed after the pass; files still drifted
are reported as RESIDUAL rows (and fail the run), converting the silent no-op
into an actionable finding.

The read-back grew a structural half after the 2026-10-25 structural apply
(issue #37): a file can converge the field diff while staying unparseable
(calibre 9.7.0's writer scarred 27 previously-clean books with unbound
ns0/dc:date XML prefixes), and no field diff ever reads the NCX. Every
embedded EPUB's OPF and NCX is parsed strictly after the passes; refusals
are reported as SCARS rows (and fail the run), with the exact scoped bindery
follow-up command printed beneath them, so the remediation that used to live
in session memory is on the record every time it is needed.

Failed operations (a calibredb chunk, an exiftool or djvused write, a dc:date
normalization) are also collected as they happen and printed as a FAILURES
block on stdout immediately before the summary, and the summary counts them
(issue #6): the inline failure lines ride stderr, so a capture that lost
stderr showed "COMPLETED WITH ERRORS (see above)" over an empty above.

A refused normalization is judged by the read-back re-diff, not by the
refusal itself (issue #20's secondary nit): on a file the read-back finds
in sync it is demoted to a NOTES line ("(already in sync)"), because no
drift remains for the refused pass to close, and only on a file still
drifted does it stay a failure. The failure count is work that remains,
not attempts that stumbled.

The script self-identifies its toolchain: one "toolchain:" line on stderr
names the cquarry / vir_tui / cquarry_cli versions this run sits on, and
the cquarry_cli module the import above resolved is floor-checked against
the release the identifier pass's behavior moved in (3.63.5), because the
scripts import the pip-installed module while the `cquarry` binary runs
from the uv tool's own venv and the two upgrade on different commands.

Usage:
    python3 reconcile_file_metadata.py                 # dry-run report, ./metadata.db
    python3 reconcile_file_metadata.py ~/Calibre       # a library directory
    python3 reconcile_file_metadata.py --sample 50     # random 50 books (quick look)
    python3 reconcile_file_metadata.py --id 6688,6690  # specific books
    python3 reconcile_file_metadata.py --format epub   # only EPUB files
    python3 reconcile_file_metadata.py --apply          # embed DB metadata into drifted files
    python3 reconcile_file_metadata.py --apply --repair-pdf  # also qpdf-fix broken-xref PDFs
    python3 reconcile_file_metadata.py --apply --backup-dir /path/to/backups

Reading every file spawns a subprocess per file, so a full-library dry run is
slow (tens of minutes for thousands of books). Scope with --sample / --id /
--format for a quick look; run unscoped once as a one-off reconcile.

Exit codes:
    0 = no actionable drift found (or --apply completed with no failures;
        the azw3/mobi identifiers/series class is format-limited, counted
        as documented, not actionable)
    1 = actionable drift found (dry run), or one or more apply/embed
        operations failed
    2 = setup error (metadata.db or a required external tool not found, or
        the imported cquarry_cli is older than the floor this script needs)

Stdlib plus vir_tui (the shared terminal helpers); shells out to `ebook-meta`,
`djvused`, and `exiftool` to read (all
required), `calibredb` to write EPUB/MOBI/AZW3 on `--apply`, and `qpdf` only
with `--repair-pdf`. Missing a needed tool exits 2.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import json
import os
import random
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote

try:
    from version_guard import announce, floor_refusal, imported_version
except ImportError:  # a lone deployed copy: no siblings beside it

    def announce(stream=None):
        pass

    def imported_version(module_name):
        return None

    def floor_refusal(found, floor, *, what, why, fix):
        print(
            "NOTE: version_guard.py is not beside this script; the "
            "cquarry_cli floor check was skipped.",
            file=sys.stderr,
        )
        return None


from vir_tui import core as ui

try:
    from cquarry_cli.epubdates import (
        FILE_ONLY_IDENTIFIERS,
        canonical_date_target,
        epub_parse_errors,
        norm_date,
        normalize_epub_dates,
        normalize_epub_identifiers,
        normalize_epub_ncx,
    )
except ImportError:  # a repo checkout run without the package importable
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
    # A stale installed copy can satisfy the first import yet lack the new
    # names, and the failed from-import leaves it in sys.modules: a bare
    # retry would return the cached module and fail identically, a raw
    # traceback in exactly the version-skew window the floor below exists
    # to make graceful (issue #20's shape). Evict before retrying so the
    # checkout's src/ actually serves it. A second failure means no
    # importable copy anywhere carries the names (a lone deployed script
    # over a stale package): the names stay unbound, imported_version()
    # reads None, and the floor refusal fires fail-closed instead.
    for _name in [
        m
        for m in list(sys.modules)
        if m == "cquarry_cli" or m.startswith("cquarry_cli.")
    ]:
        del sys.modules[_name]
    try:
        from cquarry_cli.epubdates import (
            FILE_ONLY_IDENTIFIERS,
            canonical_date_target,
            epub_parse_errors,
            norm_date,
            normalize_epub_dates,
            normalize_epub_identifiers,
            normalize_epub_ncx,
        )
    except ImportError:
        pass

# The behavior of the identifier pass below moved in 3.63.5 (the
# default-namespace EPUB3 synthesis) and the NCX dtb:uid sync plus the
# well-formedness scar scan moved in 3.75.0 (issue #37): on an older
# module --apply refuses files the current code handles silently, or
# cannot import these names at all, which is the version-skew symptom of
# issue #20. The version that counts is the imported module's own
# __version__ (the try/except above decided which copy runs, pip's or the
# checkout fallback's), never the distribution metadata, which can lag the
# checkout. Unreadable refuses too (fail-closed).
_CQUARRY_CLI_FLOOR = (3, 75, 0)
_CQUARRY_CLI_VERSION = imported_version("cquarry_cli")

# ANSI color codes delegated to vir_tui.core (honors NO_COLOR, TTY, themes).
RED = ui.RED
YELLOW = ui.YELLOW
GREEN = ui.GREEN
CYAN = ui.CYAN
BOLD = ui.BOLD

# Fields compared per format: only those the format reliably stores and
# `ebook-meta`/`djvused` reliably reports, so we do not flag a format for
# lacking something it was never going to hold.
ALL_FIELDS = (
    "title",
    "authors",
    "series",
    "publisher",
    "pubdate",
    "languages",
    "tags",
    "identifiers",
    "comments",
)
FORMAT_FIELDS: dict[str, tuple[str, ...]] = {
    "EPUB": ALL_FIELDS,
    "AZW3": ALL_FIELDS,
    # MOBI carries isbn/asin but not arbitrary identifier types (goodreads,
    # storygraph, ...), so identifiers are not compared for it.
    "MOBI": (
        "title",
        "authors",
        "publisher",
        "pubdate",
        "languages",
        "tags",
        "comments",
    ),
    # PDF carries title/author in its Info dict and publisher in XMP; all three
    # round-trip through exiftool. pubdate is embedded too but NOT compared: PDF
    # XMP dates are stored with a timezone, so a date-only compare false-flags
    # when the instant lands on a different calendar day in another zone.
    # Tags/series/comments/identifiers do not round-trip either.
    "PDF": ("title", "authors", "publisher"),
    "DJVU": ("title", "authors"),
}
# Each format's writer on --apply. EPUB/MOBI/AZW3 go through calibredb (it
# embeds the full record and the cover). PDF goes through exiftool instead:
# calibredb writes PDF metadata only ~80% of the time (some PDFs silently keep
# their old title/author), whereas exiftool writes the Info dict + XMP on every
# PDF tested. DJVU goes through djvused, which Calibre cannot drive.
CALIBREDB_FORMATS = {"EPUB", "AZW3", "MOBI"}
EXIFTOOL_FORMATS = {"PDF"}
DJVUSED_FORMATS = {"DJVU"}

# The azw3/mobi writer surface is limited (issue #62): calibredb embeds the
# record, but the format's metadata block carries only isbn/asin-typed
# identifiers and never the DB's series, so a read-back that still differs on
# exactly those fields is the documented permanent class, not actionable
# drift. The phase-3 skill names the same limitation; classifying it here
# keeps the summary's "run again with --apply" advice honest.
FORMAT_LIMITED_FORMATS = {"AZW3", "MOBI"}
FORMAT_LIMITED_FIELDS = {"identifiers", "series"}


def format_limited(fmt: str, drift: list[str]) -> bool:
    """True for a drifted file whose every differing field is one the
    azw3/mobi writer provably cannot carry (issue #62)."""
    return fmt in FORMAT_LIMITED_FORMATS and set(drift) <= FORMAT_LIMITED_FIELDS


# Every external call is bounded. A full run is thousands of subprocesses, and
# one wedged tool on one damaged file used to hang the whole pass with no way to
# tell which book it stopped on. Writes get more room than reads; a calibredb
# chunk re-embeds up to 100 books.
READ_TIMEOUT = 60
WRITE_TIMEOUT = 180
CALIBREDB_TIMEOUT = 900
PGREP_TIMEOUT = 10


# --- normalisation ---------------------------------------------------------


def norm_text(value: str | None) -> str:
    return re.sub(r"\s+", " ", (value or "")).strip()


def norm_set(values) -> frozenset[str]:
    return frozenset(norm_text(v).lower() for v in values if norm_text(v))


def norm_comment(html: str | None) -> str:
    """Compare blurbs by their visible text, ignoring HTML/whitespace."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html or "")).strip().lower()


def parse_series(value: str | None) -> tuple[str, str]:
    """'Card Mage #1' -> ('card mage', '1'); index normalised to drop '.0'."""
    s = norm_text(value)
    if not s:
        return "", ""
    m = re.match(r"^(.*?)(?:\s+#\s*([\d.]+))?$", s)
    if not m:
        return s.lower(), ""
    name = (m.group(1) or "").strip().lower()
    idx = (m.group(2) or "").strip()
    idx = idx.removesuffix(".0")
    return name, idx


def parse_identifiers(value: str | None) -> dict[str, str]:
    """'isbn:9780..., amazon:B0..' -> {'isbn': '9780...', 'amazon': 'b0..'}.

    Split on COMMAS ONLY. ebook-meta separates identifiers with ", ", and an
    identifier value may itself contain spaces: a Library of Congress call
    number is "BF637.S4 G63 2007". Splitting on whitespace as well truncated
    such a value at its first space, so the file was read as holding
    "bf637.s4", never matched the database, and the book was reported as
    permanently drifted no matter how many times it was re-embedded. Every
    other identifier type in use (isbn, goodreads, asin, google, oclc) is
    space-free, which is why this went unnoticed until lcc identifiers existed.
    """
    out: dict[str, str] = {}
    for part in norm_text(value).split(","):
        part = part.strip()
        if ":" in part:
            k, _, v = part.partition(":")
            if k.strip() and v.strip():
                out[k.strip().lower()] = v.strip().lower()
    return out


# FILE_ONLY_IDENTIFIERS (the file-side identifier types that are not drift
# when the database lacks them) lives in cquarry_cli.epubdates, single-sourced
# with the identifier normalization pass that removes everything else.


# --- database side ---------------------------------------------------------


def db_uri_ro(path: Path) -> str:
    """Read-only SQLite URI for a path. The path must be percent-encoded: '?'
    and '#' are URI syntax, so a library at "Books #2/metadata.db" interpolated
    raw opens some other file and fails with "no such table: books"."""
    return f"file:{quote(str(path))}?mode=ro"


def connect_ro(db_path: Path) -> tuple[sqlite3.Connection, str | None]:
    """Open read-only; if Calibre holds the lock, read a temp copy (returning
    the temp dir for cleanup). Mirrors scripts/validate_metadata.py."""
    con = sqlite3.connect(db_uri_ro(db_path), uri=True)
    con.row_factory = sqlite3.Row
    try:
        con.execute("SELECT 1 FROM books LIMIT 1")
        return con, None
    except sqlite3.OperationalError:
        con.close()
    tmpdir = tempfile.mkdtemp(prefix="cquarry-reconcile-")
    for suffix in ("", "-wal", "-shm"):
        src = Path(str(db_path) + suffix)
        if src.exists():
            shutil.copy2(src, Path(tmpdir) / ("metadata.db" + suffix))
    con = sqlite3.connect(db_uri_ro(Path(tmpdir) / "metadata.db"), uri=True)
    con.row_factory = sqlite3.Row
    return con, tmpdir


def _unpipe_author(name: str) -> str:
    """A piped-stored author row reads as its display comma form
    (#88): cquarry's unpipe_author when importable, the same comma
    swap when the script runs standalone. The literal pipe must never
    reach exiftool, the DJVU embed, or the drift diff."""
    try:
        from cquarry.helpers import unpipe_author
    except ImportError:
        return name.replace("|", ",")
    return unpipe_author(name)


def db_record(cur, book_id: int, library_root: Path) -> dict:
    """Curated metadata for one book, plus its on-disk format files."""
    b = cur.execute(
        "SELECT title, pubdate, series_index, path, uuid FROM books WHERE id=?",
        (book_id,),
    ).fetchone()
    authors = [
        _unpipe_author(r["name"])
        for r in cur.execute(
            "SELECT a.name FROM books_authors_link al JOIN authors a ON a.id=al.author "
            "WHERE al.book=? ORDER BY al.id",
            (book_id,),
        )
    ]
    tags = [
        r["name"]
        for r in cur.execute(
            "SELECT t.name FROM books_tags_link bl JOIN tags t ON t.id=bl.tag WHERE bl.book=?",
            (book_id,),
        )
    ]
    langs = [
        r["lang_code"]
        for r in cur.execute(
            "SELECT l.lang_code FROM books_languages_link bl "
            "JOIN languages l ON l.id=bl.lang_code WHERE bl.book=? ORDER BY bl.item_order",
            (book_id,),
        )
    ]
    pub = cur.execute(
        "SELECT p.name FROM books_publishers_link pl JOIN publishers p ON p.id=pl.publisher "
        "WHERE pl.book=?",
        (book_id,),
    ).fetchone()
    ser = cur.execute(
        "SELECT s.name FROM books_series_link bl JOIN series s ON s.id=bl.series WHERE bl.book=?",
        (book_id,),
    ).fetchone()
    # Identifier values compare whitespace-collapsed on both sides: the file
    # side collapses runs through norm_text (parse_identifiers over ebook-
    # meta's line) while calibre preserves the stored spelling verbatim in
    # the OPF, so a value carrying an internal multi-space run (the stored
    # LC call number 'PR6045.Y64 C48  1992', issue #31) read file-side
    # single-spaced and flagged identifiers drift no writer could close.
    idents = {
        r["type"].lower(): norm_text(r["val"]).lower()
        for r in cur.execute(
            "SELECT type, val FROM identifiers WHERE book=?", (book_id,)
        )
    }
    com = cur.execute("SELECT text FROM comments WHERE book=?", (book_id,)).fetchone()
    series_name = ser["name"] if ser else ""
    idx = b["series_index"]
    series_idx = ""
    if series_name and idx is not None:
        series_idx = str(int(idx)) if float(idx).is_integer() else str(idx)
    formats = {}
    for r in cur.execute("SELECT format, name FROM data WHERE book=?", (book_id,)):
        formats[r["format"].upper()] = (
            library_root / b["path"] / f"{r['name']}.{r['format'].lower()}"
        )
    return {
        "id": book_id,
        "title": b["title"],
        "uuid": b["uuid"] or "",
        "authors": authors,
        "series": series_name,
        "series_index": series_idx,
        "publisher": pub["name"] if pub else "",
        "pubdate": b["pubdate"],
        "languages": langs,
        "tags": tags,
        "identifiers": idents,
        "comments": com["text"] if com else "",
        "formats": formats,
    }


# --- file side -------------------------------------------------------------

_EBOOK_META_LINE = re.compile(r"^([A-Za-z][A-Za-z()/ ]*?)\s*:\s?(.*)$")


def read_ebook_meta(path: Path) -> dict[str, str] | None:
    """Parse `ebook-meta <file>` into a flat field dict. None on failure."""
    try:
        out = subprocess.run(
            ["ebook-meta", str(path)],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=READ_TIMEOUT,
        )
    except OSError, subprocess.TimeoutExpired:
        return None
    if out.returncode != 0:
        return None
    fields: dict[str, str] = {}
    current: str | None = None
    for line in out.stdout.splitlines():
        m = _EBOOK_META_LINE.match(line)
        if m and not line.startswith(" "):
            key = str(m.group(1)).strip().lower()
            current = key
            fields[key] = str(m.group(2)).strip()
        elif current == "comments":  # comments wrap across lines
            fields["comments"] += " " + line.strip()
    return fields


def djvused_unescape(value: str) -> str:
    """djvused `print-meta` renders non-ASCII as `\\ooo` octal byte escapes and
    backslash-escapes quotes. Decode back to UTF-8 so an author like
    `Gr\\303\\266tschel` compares as `Grötschel`."""
    value = value.replace('\\"', '"').replace("\\\\", "\\")
    if re.search(r"\\[0-7]{3}", value):
        value = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), value)
        value = value.encode("latin-1", "ignore").decode("utf-8", "ignore")
    return value


def read_djvu_meta(path: Path) -> dict[str, str] | None:
    """Read DJVU metadata via `djvused -e 'print-meta'` (key "value" lines)."""
    try:
        out = subprocess.run(
            ["djvused", str(path), "-e", "print-meta"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=READ_TIMEOUT,
        )
    except OSError, subprocess.TimeoutExpired:
        return None
    if out.returncode != 0:
        return None
    fields: dict[str, str] = {}
    for line in out.stdout.splitlines():
        m = re.match(r'^(\w+)\s+"?(.*?)"?\s*$', line.strip())
        if m:
            fields[m.group(1).lower()] = djvused_unescape(m.group(2))
    return fields


def read_pdf_meta(path: Path) -> dict[str, str] | None:
    """Read PDF metadata with exiftool, not ebook-meta: ebook-meta does not
    reliably surface the XMP dc:publisher / dc:date we embed there, so it would
    report false drift on PDFs that are correctly synced. Returns the same key
    shape as read_ebook_meta for the fields PDF carries."""
    try:
        out = subprocess.run(
            ["exiftool", "-j", "-Title", "-Author", "-Publisher", "-Date", str(path)],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=READ_TIMEOUT,
        )
    except OSError, subprocess.TimeoutExpired:
        return None
    if out.returncode != 0 or not out.stdout.strip():
        return None
    try:
        data = json.loads(out.stdout)[0]
    except json.JSONDecodeError, IndexError:
        return None
    return {
        "title": str(data.get("Title", "")),
        "author(s)": str(data.get("Author", "")),
        "publisher": str(data.get("Publisher", "")),
        # exiftool dates are 'YYYY:MM:DD ...'; norm_date wants 'YYYY-MM-DD'
        "published": str(data.get("Date", "")).replace(":", "-", 2),
    }


def file_metadata(path: Path, fmt: str) -> dict[str, str] | None:
    if fmt in DJVUSED_FORMATS:
        return read_djvu_meta(path)
    if fmt in EXIFTOOL_FORMATS:
        return read_pdf_meta(path)
    return read_ebook_meta(path)


# --- diff ------------------------------------------------------------------


def diff_fields(db: dict, fm: dict[str, str], fmt: str) -> list[str]:
    """Return the names of fields that differ for this format."""
    compare = FORMAT_FIELDS.get(fmt, ())
    drift: list[str] = []
    # ebook-meta keys: title, author(s), series, publisher, published, languages,
    # tags, identifiers, comments. djvused keys: title, author.
    for field in compare:
        if field == "title":
            if norm_text(db["title"]).lower() != norm_text(fm.get("title")).lower():
                drift.append("title")
        elif field == "authors":
            file_auth = fm.get("author(s)") or fm.get("author") or ""
            file_auth = re.sub(r"\s*\[[^\]]*\]", "", file_auth)  # drop "[sort]"
            # Split on the joiners ebook-meta/exiftool actually emit (" & ",
            # ";"), never on commas: a comma belongs to the name itself
            # ("Martin Luther King, Jr."), and splitting on it reported such
            # books as drifted forever, even after a successful re-embed.
            fset = norm_set(re.split(r"\s*[&;]\s*", file_auth))
            if norm_set(db["authors"]) != fset:
                drift.append("authors")
        elif field == "series":
            db_s = (norm_text(db["series"]).lower(), db["series_index"])
            fm_s = parse_series(fm.get("series"))
            if db_s != fm_s:
                drift.append("series")
        elif field == "publisher":
            if (
                norm_text(db["publisher"]).lower()
                != norm_text(fm.get("publisher")).lower()
            ):
                drift.append("publisher")
        elif field == "pubdate":
            if norm_date(db["pubdate"]) != norm_date(fm.get("published")):
                drift.append("pubdate")
        elif field == "languages":
            if norm_set(db["languages"]) != norm_set(
                re.split(r"[,\s]+", fm.get("languages", ""))
            ):
                drift.append("languages")
        elif field == "tags":
            if norm_set(db["tags"]) != norm_set(re.split(r",\s*", fm.get("tags", ""))):
                drift.append("tags")
        elif field == "identifiers":
            # Two-directional (issue #11): every curated identifier must be
            # embedded, and an identifier the file still carries after the DB
            # dropped it is drift too. The file may legitimately carry
            # FILE_ONLY_IDENTIFIERS the library does not track (the EPUB's
            # own urn:uuid surfaces as a `uri` id; some files keep an
            # `ean`), so those stay exempt; strict equality would false-flag
            # every freshly embedded book. The writer side is NOT the embed
            # alone: calibre's embed writer preserves the package
            # unique-identifier element verbatim and never removes
            # scheme-less elements, so deleted types in those shapes survive
            # every re-embed (the issue's reopen) and the
            # normalize_epub_identifiers pass after the embed is what makes
            # this diff converge.
            file_ids = parse_identifiers(fm.get("identifiers"))
            missing = any(file_ids.get(k) != v for k, v in db["identifiers"].items())
            extra = any(
                k not in db["identifiers"] and k not in FILE_ONLY_IDENTIFIERS
                for k in file_ids
            )
            if missing or extra:
                drift.append("identifiers")
        elif field == "comments":
            # ebook-meta truncates long comments in its readout, so a correctly
            # embedded blurb comes back as a prefix of the DB text. Accept a
            # non-empty file comment that is a prefix of (or equal to) the DB
            # comment; flag only an empty or genuinely divergent one.
            dn = norm_comment(db["comments"])
            fn = norm_comment(fm.get("comments"))
            if dn != fn and not (fn and dn.startswith(fn)):
                drift.append("comments")
    return drift


# --- apply -----------------------------------------------------------------


def calibre_running() -> bool:
    # The anchored prefix covers the GUI, calibre-debug, and the
    # calibre-parallel job workers, whose comm truncates to
    # "calibre-paralle" -- a full-name -x match cannot ever see them, so it
    # under-refused while a worker touched the DB (issue #65; this probe
    # was missed when the shape was standardized across the codebase).
    # Names only, never command lines (-f once false-positived on args).
    try:
        return (
            subprocess.run(
                ["pgrep", "^calibre"], capture_output=True, timeout=PGREP_TIMEOUT
            ).returncode
            == 0
        )
    except OSError:
        # An unrunnable pgrep is "can't tell" too. This gates --apply, so
        # the safe answer is "assume running" (the fail-closed shape the
        # integrate verbs document): this branch used to answer False and
        # let --apply proceed against a possibly-live Calibre.
        return True
    except subprocess.TimeoutExpired:
        # Probe timeout is the same closed-Calibre refusal as an OS error.
        return True


def embed_calibredb(ids: list[int], library_root: Path, failures: list[str]) -> bool:
    """`calibredb embed_metadata` for the given ids, in chunks. True on success.
    Every failed chunk is appended to `failures` naming its id range (issue #6:
    the summary said "see above" over an empty above whenever the inline stderr
    lines were lost to the capture), so the final report can list them."""
    ok = True
    for i in range(0, len(ids), 100):
        chunk = [str(x) for x in ids[i : i + 100]]
        cmd = [
            "calibredb",
            "embed_metadata",
            "--library-path",
            str(library_root),
            *chunk,
        ]
        span = f"#{chunk[0]}" if len(chunk) == 1 else f"#{chunk[0]}-#{chunk[-1]}"
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=CALIBREDB_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            line = (
                f"calibredb embed_metadata timed out after {CALIBREDB_TIMEOUT}s "
                f"on {span} ({len(chunk)} book(s))"
            )
            print(f"  {ui.color(line, RED)}", file=sys.stderr)
            failures.append(line)
            ok = False
            continue
        if res.returncode != 0:
            line = (
                f"calibredb embed_metadata failed on {span} "
                f"({len(chunk)} book(s)): {res.stderr.strip()[:200]}"
            )
            print(f"  {ui.color(line, RED)}", file=sys.stderr)
            failures.append(line)
            ok = False
    return ok


def embed_djvu(db: dict, path: Path, failures: list[str] | None = None) -> bool:
    """Set DJVU title/author via djvused (the only fields DJVU metadata holds).
    A failure is appended to `failures` when given (issue #6)."""

    def esc(v: str) -> str:
        return norm_text(v).replace("\\", "\\\\").replace('"', '\\"')

    lines = [f'Title\t"{esc(db["title"])}"']
    if db["authors"]:
        lines.append(f'Author\t"{esc(" & ".join(db["authors"]))}"')
    with tempfile.NamedTemporaryFile("w", suffix=".meta", delete=False) as tf:
        tf.write("\n".join(lines) + "\n")
        meta_file = tf.name
    try:
        try:
            res = subprocess.run(
                ["djvused", str(path), "-e", f'set-meta "{meta_file}"', "-s"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=WRITE_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            line = (
                f"#{db['id']} [DJVU] {path.name}: djvused timed out "
                f"after {WRITE_TIMEOUT}s"
            )
            print(f"  {ui.color(line, RED)}", file=sys.stderr)
            if failures is not None:
                failures.append(line)
            return False
        if res.returncode != 0:
            line = (
                f"#{db['id']} [DJVU] {path.name}: djvused failed: "
                f"{res.stderr.strip()[:160]}"
            )
            print(f"  {ui.color(line, RED)}", file=sys.stderr)
            if failures is not None:
                failures.append(line)
            return False
        return True
    finally:
        os.unlink(meta_file)


_PDF_REPAIRABLE = re.compile(r"xref|damaged|invalid", re.IGNORECASE)


def is_repairable_pdf_error(stderr: str) -> bool:
    """Does an exiftool failure look like a broken cross-reference table (which
    qpdf can rebuild), rather than something unrelated like a permission error?"""
    return bool(_PDF_REPAIRABLE.search(stderr))


def _run_exiftool(db: dict, path: Path) -> subprocess.CompletedProcess:
    """Write PDF metadata with exiftool (Info dict + XMP). Authors are joined
    with ' & ' to match Calibre's display so the diff round-trips; the single
    genre tag is written as a keyword for completeness (not compared)."""
    authors = " & ".join(db["authors"])
    args = [
        "exiftool",
        "-overwrite_original",
        # -m: without it exiftool refuses to rewrite XMP packets containing
        # duplicate properties (seen in the wild: doubled prism:doi) and exits 0
        # with "files unchanged", which reads as success.
        "-m",
        "-q",
        f"-Title={norm_text(db['title'])}",
        f"-XMP-dc:Title={norm_text(db['title'])}",
        f"-Author={authors}",
        f"-XMP-dc:Creator={authors}",
    ]
    if db["publisher"]:
        # exactly one assignment: on PDFs exiftool maps bare -Publisher to
        # XMP-dc:Publisher (a bag), so writing both tags appends two entries
        # and the value never round-trips
        args.append(f"-XMP-dc:Publisher={norm_text(db['publisher'])}")
    date = norm_date(db["pubdate"])
    if date:
        args.append(f"-XMP-dc:Date={date}")
    if db["tags"]:
        args.append(f"-Keywords={'; '.join(db['tags'])}")
        args.append(f"-XMP-dc:Subject={'; '.join(db['tags'])}")
    args.append(str(path))
    try:
        return subprocess.run(
            args,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=WRITE_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        # Synthesize the failure shape the callers already handle, so a hung
        # exiftool reads as "this one file failed" rather than killing the run.
        return subprocess.CompletedProcess(
            args, 1, "", f"exiftool timed out after {WRITE_TIMEOUT}s"
        )


def embed_pdf(
    db: dict, path: Path, repair: bool = False, failures: list[str] | None = None
) -> bool:
    """exiftool is more reliable than calibredb for PDF (calibredb silently
    leaves some PDFs unchanged). When `repair` is on and the write fails on a
    broken cross-reference table, rebuild it in place with `qpdf --replace-input`
    (page count preserved) and retry once. A final failure is appended to
    `failures` when given (issue #6).

    `qpdf --replace-input` leaves the pre-repair original beside the file as
    `<name>.~qpdf-orig`; we delete it once qpdf succeeds, otherwise these
    full-size copies accumulate in the library tree (Calibre scans that tree)."""
    res = _run_exiftool(db, path)
    if res.returncode == 0:
        return True
    if repair and is_repairable_pdf_error(res.stderr):
        try:
            qpdf = subprocess.run(
                ["qpdf", "--replace-input", str(path)],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=WRITE_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            qpdf = subprocess.CompletedProcess([], 1, "", "qpdf timed out")
        if qpdf.returncode in (0, 3):  # 0 = clean, 3 = rebuilt with warnings
            backup = path.with_name(path.name + ".~qpdf-orig")
            try:
                backup.unlink()
            except OSError:
                pass
            retry = _run_exiftool(db, path)
            if retry.returncode == 0:
                print(
                    f"  {ui.color('repaired xref', YELLOW)} on {path.name} (qpdf), embedded"
                )
                return True
            res = retry
    line = f"#{db['id']} [PDF] {path.name}: exiftool failed: {res.stderr.strip()[:160]}"
    print(f"  {ui.color(line, RED)}", file=sys.stderr)
    if failures is not None:
        failures.append(line)
    return False


# --- verify -----------------------------------------------------------------


def verify_embedded(
    written: list[tuple[dict, Path, str]],
) -> list[tuple[int, str, str, list[str]]]:
    """Post-embed read-back: re-diff every file a writer claimed.

    A zero exit is not proof of a write (the #9177 class: embed_metadata
    exited 0 while the EPUB kept its own dc:date). Each claimed file is read
    back and re-diffed against the same curated record; rows still drifted
    come back as (book_id, title, fmt, fields) residuals for the report. An
    unreadable read-back is itself a residual: silence would stand in for a
    file whose post-write state nobody saw."""
    residuals: list[tuple[int, str, str, list[str]]] = []
    for rec, fpath, fmt in written:
        fm = file_metadata(fpath, fmt)
        if fm is None:
            residuals.append(
                (rec["id"], rec["title"], fmt, ["<unreadable after embed>"])
            )
            continue
        drift = diff_fields(rec, fm, fmt)
        if drift:
            residuals.append((rec["id"], rec["title"], fmt, drift))
    return residuals


def format_size_actions(db_path: Path, targets: dict[int, set[str]], embedded_ids):
    """Plan updates from final disk lengths and current catalog rows."""
    from cquarry.db import CalibreDB

    from cquarry_cli.writeops import action_refresh_format_size

    actions = []
    embedded = set(embedded_ids)
    with CalibreDB(str(db_path)) as db:
        for book_id in sorted(targets.keys() | embedded):
            for fmt, entry in db.get_formats(book_id).items():
                # calibredb operates by book ID and can rewrite sibling formats.
                if book_id not in embedded and fmt not in targets[book_id]:
                    continue
                try:
                    size = Path(entry["path"]).stat().st_size
                except FileNotFoundError:
                    continue
                if size == entry["size_bytes"]:
                    continue
                actions.append(
                    (
                        f"refresh {fmt} size on book {book_id}",
                        action_refresh_format_size(
                            book_id, fmt, entry["name"], size, quiet=True
                        ),
                    )
                )
    return actions


# --- driver ----------------------------------------------------------------


def resolve_db_path(arg: str | None) -> Path | None:
    candidates: list[Path] = []
    if arg:
        p = Path(arg).expanduser()
        candidates.append(p if p.suffix == ".db" else p / "metadata.db")
    else:
        candidates.append(Path.cwd() / "metadata.db")
    for c in candidates:
        if c.exists():
            return c
    return None


def parse_id_list(arg: str) -> set[int] | None:
    """'6688, 6690' -> {6688, 6690}; None when a token is not an integer."""
    try:
        return {int(x) for x in re.split(r"[,\s]+", arg) if x.strip()}
    except ValueError:
        return None


def ids_from_flags(tokens: list[str] | None) -> set[int] | None:
    """The --id flags' ids: repeated flags accumulate (issue #75 -- the
    single-string argparse default silently dropped every flag but the
    last, so `--id 12311 --id 12312` processed one book in silence), and
    the old comma-separated spelling keeps working. Blank tokens only
    (`--id ""` from a wrapper's empty variable) mean no filter, the
    pre-append reading of the empty string."""
    if not tokens or not any(t.strip() for t in tokens):
        return None
    return parse_id_list(" ".join(tokens))


def select_ids(cur, args) -> list[int]:
    if args.id:
        wanted = ids_from_flags(args.id) or set()
        return [
            r[0]
            for r in cur.execute("SELECT id FROM books ORDER BY id")
            if r[0] in wanted
        ]
    ids = [r[0] for r in cur.execute("SELECT id FROM books ORDER BY id")]
    if args.sample and args.sample < len(ids):
        random.seed(args.seed)
        ids = sorted(random.sample(ids, args.sample))
    return ids


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Reconcile Calibre database metadata with the metadata embedded in book files.",
    )
    parser.add_argument(
        "path",
        nargs="?",
        help="library directory or metadata.db (default: ./metadata.db)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="embed DB metadata into drifted files (default: dry run)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="deprecated compatibility flag; apply requires Calibre closed",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        help="out-of-library database backups (default: XDG state directory)",
    )
    parser.add_argument(
        "--format", help="restrict to one format (epub, pdf, mobi, azw3, djvu)"
    )
    parser.add_argument(
        "--id",
        action="append",
        help="comma-separated book ids to check (repeatable)",
    )
    parser.add_argument(
        "--sample", type=int, help="check a random N books (quick look)"
    )
    parser.add_argument(
        "--seed", type=int, default=20260607, help="random seed for --sample"
    )
    parser.add_argument(
        "--repair-pdf",
        action="store_true",
        help="with --apply, rebuild a broken PDF xref with qpdf and retry the embed",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="print only drift, truncate long field lists",
    )
    args = parser.parse_args()
    ui.print_header("reconcile_file_metadata.py - Execution")
    announce()

    # The scripts import the pip-installed module, not the uv tool's copy,
    # so the skew between the two is invisible until behavior differs
    # (issue #20's live run). Refuse here, naming both versions.
    refusal = floor_refusal(
        _CQUARRY_CLI_VERSION,
        _CQUARRY_CLI_FLOOR,
        what="the cquarry_cli module this script imported",
        why="the EPUB passes that close the embed writer's scars (the NCX "
        "dtb:uid sync and the well-formedness scan; the identifier "
        "normalizer's default-namespace handling moved in 3.63.5); on an "
        "older module --apply refuses files the current code handles "
        "silently",
        fix="Fix with: pip install --user --upgrade calibrequarry",
    )
    if refusal:
        print(refusal, file=sys.stderr)
        return 2

    if args.id and ids_from_flags(args.id) is None:
        print(
            f"ERROR: --id expects comma-separated numeric book ids, got {args.id!r}.",
            file=sys.stderr,
        )
        return 2

    # exiftool reads (and writes) PDF; ebook-meta reads epub/mobi/azw3; djvused
    # reads/writes djvu. All three are needed just to scan.
    for tool in ("ebook-meta", "djvused", "exiftool"):
        if shutil.which(tool) is None:
            print(f"ERROR: required tool '{tool}' not found on PATH.", file=sys.stderr)
            return 2
    if args.apply:
        needed = ["calibredb"]
        if args.repair_pdf:
            needed.append("qpdf")
        for tool in needed:
            if shutil.which(tool) is None:
                print(f"ERROR: --apply needs '{tool}' on PATH.", file=sys.stderr)
                return 2

    db_path = resolve_db_path(args.path)
    if db_path is None:
        print(
            f"ERROR: no metadata.db found at {args.path or 'the current directory'}.",
            file=sys.stderr,
        )
        return 2
    library_root = db_path.parent
    fmt_filter = args.format.upper() if args.format else None

    if args.apply and calibre_running():
        print(
            f"{ui.color('REFUSING --apply', RED)}: Calibre is running. Close it before applying.",
            file=sys.stderr,
        )
        return 2

    con, tmpdir = connect_ro(db_path)
    try:
        cur = con.cursor()
        ids = select_ids(cur, args)
        records = [db_record(cur, i, library_root) for i in ids]
    finally:
        con.close()
        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)

    drifted_calibredb: list[int] = []
    calibredb_rows: list[tuple[dict, Path, str]] = []
    drifted_pdf: list[tuple[dict, Path]] = []
    drifted_djvu: list[tuple[dict, Path]] = []
    size_targets: dict[int, set[str]] = {}
    n_checked = n_insync = n_missing = 0
    drift_rows: list[tuple[int, str, str, list[str]]] = []

    for rec in records:
        for fmt, fpath in rec["formats"].items():
            if fmt_filter and fmt != fmt_filter:
                continue
            n_checked += 1
            if not fpath.exists():
                n_missing += 1
                continue
            fm = file_metadata(fpath, fmt)
            if fm is None:
                n_missing += 1
                continue
            if args.apply:
                size_targets.setdefault(rec["id"], set()).add(fmt)
            drift = diff_fields(rec, fm, fmt)
            if not drift:
                n_insync += 1
                continue
            drift_rows.append((rec["id"], rec["title"], fmt, drift))
            if fmt in CALIBREDB_FORMATS:
                drifted_calibredb.append(rec["id"])
                calibredb_rows.append((rec, fpath, fmt))
            elif fmt in EXIFTOOL_FORMATS:
                drifted_pdf.append((rec, fpath))
            elif fmt in DJVUSED_FORMATS:
                drifted_djvu.append((rec, fpath))

    # report
    if not args.quiet:
        scope = f"{len(records)} book(s)"
        if args.sample:
            scope += f" (random sample, seed {args.seed})"
        print(f"{ui.color('Reconciling', BOLD)} {db_path}  [{scope}]")
    n_drift = len(drift_rows)
    n_fl = sum(1 for _b, _t, fmt, drift in drift_rows if format_limited(fmt, drift))
    n_action = n_drift - n_fl
    if n_drift:
        print(f"\n{ui.color('DRIFT', BOLD)} ({n_drift} file(s))")
        shown = drift_rows if not args.quiet else drift_rows[:40]
        for bid, title, fmt, drift in shown:
            limited = " (format-limited)" if format_limited(fmt, drift) else ""
            print(f"  {ui.color(f'#{bid}', CYAN)} [{fmt}] {title[:48]}")
            print(f"      differs: {', '.join(drift)}{limited}")
        if args.quiet and n_drift > len(shown):
            print(f"  ... and {n_drift - len(shown)} more")
    checked = (
        f"\nchecked {n_checked} file(s): {ui.color(f'{n_insync} in sync', GREEN)}, "
        f"{ui.color(f'{n_action} drifted', YELLOW)}"
    )
    if n_fl:
        checked += (
            f", {ui.color(f'{n_fl} format-limited', YELLOW)} (azw3/mobi"
            " identifiers/series; documented, not actionable)"
        )
    checked += f", {n_missing} unreadable/missing."
    print(checked)

    if not args.apply:
        if n_action:
            print(
                f"\nRun again with {ui.color('--apply', BOLD)} to embed the database metadata into the drifted files."
            )
            return 1
        if n_fl:
            print(
                "\nNothing actionable: every drifted file is format-limited "
                "(azw3/mobi identifiers/series; documented, not fixable by --apply)."
            )
        return 0

    from cquarry_cli.backups import make_backup
    from cquarry_cli.writeops import run_write_batch

    unique_ids = sorted(set(drifted_calibredb))
    rewrites = bool(unique_ids or drifted_pdf or drifted_djvu)
    actions = []
    if not rewrites and size_targets:
        try:
            actions = format_size_actions(db_path, size_targets, ())
        except (OSError, sqlite3.Error, ValueError) as e:
            print(f"ERROR: could not check stored format sizes: {e}", file=sys.stderr)
            return 1
    if rewrites or actions:
        state_dir = Path(
            os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"
        )
        backup_dir = args.backup_dir or state_dir / "calibrequarry" / "backups"
        try:
            backup = make_backup(str(db_path), str(backup_dir))
        except ValueError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 2
        print(f"Database backup: {backup}")

    # apply (only drifted)
    print(f"\n{ui.color('Applying', BOLD)} (database -> file)...")
    ok = True
    # Files whose embed reported success get read back and re-diffed below;
    # a writer's rc 0 is not proof the file changed.
    verify_rows: list[tuple[dict, Path, str]] = []
    # Every failed operation collects here and is printed as a block before
    # the final summary (issue #6: the inline failure lines go to stderr as
    # they happen, so a capture that lost stderr showed "COMPLETED WITH
    # ERRORS (see above)" over an empty above).
    failures: list[str] = []
    # A normalization refusal is held per-file and arbitrated by the
    # read-back re-diff below (issue #20's secondary nit): on a file the
    # read-back finds in sync the refusal is a note, because there is no
    # drift left for the refused pass to close; on a residual file it is a
    # failure, a candidate cause of the drift that remains.
    normalization_failed: list[tuple[dict, Path, str]] = []
    if unique_ids:
        print(f"  embedding {len(unique_ids)} book(s) via calibredb...")
        ok = embed_calibredb(unique_ids, library_root, failures) and ok
        # Every attempted row verifies, not just the chunks that exited 0: a
        # failed chunk may still have embedded some of its books, and the
        # ones it missed are exactly the silent no-op class.
        verify_rows.extend(calibredb_rows)
        # The dc:date cleanup runs after the embed and before the read-back:
        # calibredb's EPUB2 writer rewrites only the earliest dc:date and
        # leaves the rest (a fetch-era run-clock value, the publisher
        # original) in place, so the file never converged to a clean state.
        epubs = [(rec, fpath) for rec, fpath, fmt in calibredb_rows if fmt == "EPUB"]
        if epubs:
            print(f"  normalizing dc:date in {len(epubs)} EPUB file(s)...")
            for rec, fpath in epubs:
                if not normalize_epub_dates(
                    fpath, canonical_date_target(rec["pubdate"])
                ):
                    line = (
                        f"#{rec['id']} [EPUB] {fpath.name}: "
                        "dc:date normalization failed"
                    )
                    normalization_failed.append((rec, fpath, line))
            # The identifier cleanup rides the same seam (issue #11's
            # reopen): the embed writer preserves the package
            # unique-identifier element verbatim and never removes
            # scheme-less elements, so a deleted type in either shape
            # survives every re-embed and the read-back re-diff oscillates
            # instead of converging. The pass rewrites the OPF's identifier
            # set to exactly the database's, by the same rule the diff
            # applies; the re-diff below stays the arbiter.
            print(f"  normalizing identifiers in {len(epubs)} EPUB file(s)...")
            for rec, fpath in epubs:
                if not normalize_epub_identifiers(
                    fpath, rec["identifiers"], rec["uuid"]
                ):
                    line = (
                        f"#{rec['id']} [EPUB] {fpath.name}: "
                        "identifier normalization failed"
                    )
                    normalization_failed.append((rec, fpath, line))
            # The NCX cleanup rides the same seam (issue #37): the embed
            # writes the database identifier into the OPF's
            # unique-identifier element while the EPUB2 NCX's dtb:uid meta
            # keeps the producer's old value, and every such file fails
            # epubcheck NCX-001 from that day on (1,133 books on the
            # 2026-10-25 structural apply). The pass reads the freshly
            # normalized OPF's unique-identifier element and rewrites every
            # NCX dtb:uid to it; refusals join the same arbitration.
            print(f"  syncing NCX dtb:uid in {len(epubs)} EPUB file(s)...")
            for rec, fpath in epubs:
                if not normalize_epub_ncx(fpath):
                    line = f"#{rec['id']} [EPUB] {fpath.name}: NCX dtb:uid sync failed"
                    normalization_failed.append((rec, fpath, line))
    if drifted_pdf:
        via = "exiftool, qpdf-repairing broken ones" if args.repair_pdf else "exiftool"
        print(f"  embedding {len(drifted_pdf)} PDF(s) via {via}...")
        for rec, fpath in drifted_pdf:
            if embed_pdf(rec, fpath, repair=args.repair_pdf, failures=failures):
                verify_rows.append((rec, fpath, "PDF"))
            else:
                ok = False
    for rec, fpath in drifted_djvu:
        print(f"  djvused #{rec['id']} {fpath.name}")
        if embed_djvu(rec, fpath, failures=failures):
            verify_rows.append((rec, fpath, "DJVU"))
        else:
            ok = False

    try:
        if rewrites:
            actions = format_size_actions(db_path, size_targets, unique_ids)
        if actions:
            if calibre_running():
                raise ValueError(
                    "Calibre opened during the pass; close it and rerun --apply"
                )
            if run_write_batch(str(db_path), actions, quiet=True):
                raise ValueError("the database update failed")
            print(f"Synchronized {len(actions)} stored format size(s).")
    except (OSError, sqlite3.Error, ValueError) as e:
        line = f"Could not synchronize stored format sizes: {e}"
        print(line, file=sys.stderr)
        failures.append(line)
        ok = False

    residuals = verify_embedded(verify_rows) if verify_rows else []
    # Arbitrate the held normalization refusals by the read-back (the
    # arbiter for the whole apply pass): a residual file keeps its refusal
    # as a failure; an in-sync one gets a note instead, so the failure
    # count names work that actually remains (issue #20's secondary nit).
    residual_keys = {(bid, fmt) for bid, _title, fmt, _drift in residuals}
    normalization_notes: list[str] = []
    for rec, fpath, line in normalization_failed:
        if (rec["id"], "EPUB") in residual_keys:
            print(f"  {ui.color(line, RED)}", file=sys.stderr)
            failures.append(line)
            ok = False
        else:
            normalization_notes.append(f"{line} (already in sync)")
    # The well-formedness scan (issue #37): a file can converge the
    # metadata diff and still be structurally scarred -- the embed writer's
    # unbound ns0 attribute / dc:date element prefixes make the OPF
    # unparseable while the fields inside still compare clean -- and no
    # field diff ever reads the NCX. Parse each embedded EPUB's OPF and
    # NCX strictly and report every refusal; unlike a normalization
    # refusal, a scar is never arbitrated away by an in-sync read-back
    # (the damage is structural, not drift).
    scars: list[tuple[dict, Path, list[tuple[str, str]]]] = []
    for rec, fpath, fmt in verify_rows:
        if fmt != "EPUB":
            continue
        rows = epub_parse_errors(fpath)
        if rows:
            scars.append((rec, fpath, rows))
    # Issue #62: the azw3/mobi writer cannot carry identifiers/series, so a
    # read-back that still differs on exactly those fields is the documented
    # permanent class. Split it out of the residuals before the failure
    # accounting: it is a named block and a summary clause, never "run again
    # with --apply", and it never fails the pass.
    fl_residuals = [r for r in residuals if format_limited(r[2], r[3])]
    residuals = [r for r in residuals if not format_limited(r[2], r[3])]
    if residuals:
        ok = False
        print(
            f"\n{ui.color(f'RESIDUAL ({len(residuals)})', YELLOW + BOLD)}: embed reported "
            "success, but the file still differs (read-back re-diff):"
        )
        shown = residuals if not args.quiet else residuals[:40]
        for bid, title, fmt, drift in shown:
            print(f"  {ui.color(f'#{bid}', CYAN)} [{fmt}] {title[:48]}")
            print(f"      still differs: {', '.join(drift)}")
        if args.quiet and len(residuals) > len(shown):
            print(f"  ... and {len(residuals) - len(shown)} more")

    if fl_residuals:
        print(
            f"\n{ui.color(f'FORMAT-LIMITED ({len(fl_residuals)})', YELLOW + BOLD)}: still "
            "differs on read-back, but the azw3/mobi writer cannot carry these "
            "fields (documented, not actionable):"
        )
        shown = fl_residuals if not args.quiet else fl_residuals[:40]
        for bid, title, fmt, drift in shown:
            print(f"  {ui.color(f'#{bid}', CYAN)} [{fmt}] {title[:48]}")
            print(f"      still differs: {', '.join(drift)}")
        if args.quiet and len(fl_residuals) > len(shown):
            print(f"  ... and {len(fl_residuals) - len(shown)} more")

    if scars:
        ok = False
        n_scarred_docs = sum(len(rows) for _rec, _fpath, rows in scars)
        scar_hdr = f"SCARS ({len(scars)} file(s), {n_scarred_docs} document(s))"
        print(
            f"\n{ui.color(scar_hdr, RED + BOLD)}: the embed left XML no parser accepts "
            "(the field read-back cannot see this damage):"
        )
        shown = scars if not args.quiet else scars[:40]
        for rec, fpath, rows in shown:
            rid = rec["id"]
            print(f"  {ui.color(f'#{rid}', CYAN)} [EPUB] {fpath.name}")
            for entry, err in rows:
                print(f"      {entry}: {err}")
        if args.quiet and len(scars) > len(shown):
            print(f"  ... and {len(scars) - len(shown)} more")
        scar_ids = ",".join(
            str(i) for i in sorted({rec["id"] for rec, _fpath, _rows in scars})
        )
        print(
            "\n  Follow-up (the pass that cleared the 2026-10-25 embed scars; "
            "dry run as printed, add --apply --backup-inplace to write):"
        )
        print(
            f"    bindery library {shlex.quote(str(library_root))} "
            f"--id {scar_ids} --fix-unbound-prefix"
        )
        print(
            "  (this script already synced the NCX dtb:uid; the flag binds an "
            "unbound attribute prefix. An unbound dc:date ELEMENT prefix has no "
            "bindery repair yet: bindery-cli#22.)"
        )

    if failures:
        print(f"\n{ui.color(f'FAILURES ({len(failures)})', RED + BOLD)}:")
        shown = failures if not args.quiet else failures[:40]
        for line in shown:
            print(f"  {line}")
        if len(failures) > len(shown):
            print(f"  ... and {len(failures) - len(shown)} more")
    if normalization_notes:
        print(
            f"\n{ui.color(f'NOTES ({len(normalization_notes)})', YELLOW + BOLD)}: "
            "a normalization pass refused, but the read-back found the file "
            "in sync, so no drift remains for it to close:"
        )
        shown = normalization_notes if not args.quiet else normalization_notes[:40]
        for line in shown:
            print(f"  {line}")
        if len(normalization_notes) > len(shown):
            print(f"  ... and {len(normalization_notes) - len(shown)} more")
    if ok:
        done = (
            f"\n{ui.color('DONE', GREEN)}: embedded {len(unique_ids)} via calibredb, "
            f"{len(drifted_pdf)} PDF via exiftool, {len(drifted_djvu)} DJVU via djvused; "
            f"{len(verify_rows)} file(s) verified by read-back."
        )
        if fl_residuals:
            done += (
                f" {len(fl_residuals)} file(s) format-limited (azw3/mobi "
                "identifiers/series; documented, not actionable)."
            )
        if normalization_notes:
            done += (
                f" {len(normalization_notes)} normalization pass(es) were "
                "refused on file(s) the read-back found in sync (noted above)."
            )
        print(done)
        return 0
    parts = []
    if failures:
        parts.append(f"{len(failures)} failed operation(s) (listed above)")
    if residuals:
        parts.append(f"{len(residuals)} file(s) still drifted on read-back")
    if scars:
        parts.append(
            f"{len(scars)} file(s) structurally scarred (unparseable OPF/NCX, "
            "follow-up above)"
        )
    print(f"\n{ui.color('COMPLETED WITH ERRORS', RED)}: " + "; ".join(parts) + ".")
    return 1


if __name__ == "__main__":
    sys.exit(main())
