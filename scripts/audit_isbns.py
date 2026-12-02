#!/usr/bin/env python3
"""
audit_isbns.py: check each book's stored ISBN against the ISBN it prints itself.

Every other audit here asks whether the catalogue is internally consistent.
This one asks something no tool in the Calibre ecosystem asks: does the ISBN
recorded against a book actually identify THAT book? Calibre downloads metadata
but never re-examines what it stored, so a wrong ISBN is invisible forever. It
matters because an ISBN is what other systems key on: hand a catalogue to a
library service and the ISBN, not the title, decides which book you get.

The failure is real and it is quiet. A sweep of a 6,786-ISBN library that was
already validator-clean found 51 identifiers pointing at something else, most
often a SIBLING of the right book: the same publisher's next title, so the
number looks plausible and the checksum passes. Programming Clojure carried
tmux 2's ISBN; Spelunky carried Super Mario Bros. 3's; A Book on C carried
9782147483649, which is the 2147483649 integer-overflow constant wearing an
ISBN's clothes.

For books no bibliographic database has heard of (small-press RPGs, indie
ebooks, print-on-demand reprints) the publisher's own copyright page is the
best authority there is, and it is sitting on disk. This script reads it.

CIRCULARITY, the one trap that would make this whole tool a lie: it reads
BODY TEXT only, never a file's embedded metadata. reconcile_file_metadata.py
exists to write the database's values INTO those metadata blocks, so comparing
against them would be comparing the database with itself and would confirm
every error it was built to find. Rendered page text is the publisher's.

The hard part is NOT finding printed ISBNs; it is NOT crying wolf. Three benign
things look like a mismatch to a crude check and are classified apart here:

  * bibliographies   A book that cites other books prints their ISBNs. The Art
                     of UNIX Programming prints 49. Above --max-printed
                     distinct ISBNs a file is read as a citing work and its
                     numbers are not evidence about itself.
  * bundles/series   A boxed set or omnibus legitimately prints each component's
                     ISBN, and a series volume may print its siblings'. Several
                     printed ISBNs, none of them the stored one, is reported
                     AMBIGUOUS: a human picks, the script does not guess.
  * format variants  Print and ebook editions of one book get different ISBNs
                     that differ only in the last digits. Sharing a publisher
                     prefix makes a disagreement a VARIANT (probably another
                     binding) rather than a MISMATCH (a different publisher
                     block, which is where a genuinely wrong ISBN sits).

A MISMATCH is NOT a claim that the ISBN is wrong. On a real library the
commonest cause by far is that the FILE is a different edition than the
catalogue records, which is worth knowing but is a different problem from a
wrong book; an ISBN alone cannot tell the two apart, and saying otherwise would
be crying exactly the wolf this tool is careful about. Deciding needs a
bibliographic lookup, or a human.

THE PRINTED ISBN CAN ITSELF BE WRONG, which is the limit of this tool's whole
premise and the reason it only ever reports. Two real cases, both caught by a
VARIANT verdict and both resolved in favour of the DATABASE:

  * publisher misprint  The TSR Forgotten Realms Campaign Setting boxed set
                        prints 1-56076-605-0, which belongs to The Jungles of
                        Chult. A documented typo, in the book, forever.
  * copied front matter A small press reusing its last book's copyright page.
                        Night Witches (Bully Pulpit, 2014) prints Durance's
                        ISBN because the template was not updated.

Both are same-publisher cases, so both land as VARIANT. That is exactly why
VARIANT exists: the shape "same publisher block, different number" covers
innocent format variants AND publisher mistakes, and no rule separates them
without a human.

Nothing is written, ever, and there is deliberately no --apply. Across the
sweep that motivated this tool, single-source verdicts were wrong often enough
to matter: an auto-fixer would have "corrected" Curse of Strahd, Cold Mountain,
Kitchen and The Master and Margarita, all of which were right. Findings are for
a human to judge.

Text comes from EPUB spine documents (stdlib zipfile), PDF via pdftotext, and
DJVU via djvutxt; the external binaries are optional and their absence is
reported, not fatal. MOBI/AZW3 are skipped: extracting their text needs more
machinery than a check like this earns. The first read is a front/back window;
a book whose window yields nothing self-identified is rescanned whole before
the verdict, because the copyright page can sort mid-book and a false
NO_ISBN_PRINTED is a lost confirmation (issue #43).

Run from the library directory:
    python3 audit_isbns.py                        # every book with an ISBN
    python3 audit_isbns.py --tag NonFic.Tech      # one branch of the taxonomy
    python3 audit_isbns.py --id 1969,3189         # specific books
    python3 audit_isbns.py --format tsv > out.tsv # machine-readable
    python3 audit_isbns.py --format json          # stdout json.loads, no offset
    python3 audit_isbns.py --json out.json        # human report + machine file

Machine formats (--format tsv, --format json) keep stdout to the payload
alone: the banner and setup prose ride stderr, so json.load on captured
output works without offset hacks and a tsv redirect is a clean table.
--json FILE writes the same payload --format json prints, beside any
format's output (the check_pdf.py --json FILE shape). Text mode output is
unchanged.

Exit codes:
    0 = no disagreement found
    1 = at least one MISMATCH/VARIANT/AMBIGUOUS finding (the advisory
        YEAR_MISMATCH rows ride this contract too, per the 3.38 B.8
        rider), or an unreadable file
    2 = setup error (missing DB, bad arguments)
"""

import argparse
import contextlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import json
import os
import random
import re

from cquarry.helpers import isbn_check_digit_is_valid, to_isbn13
import sqlite3
import subprocess
import sys
import unicodedata
import zipfile
from urllib.parse import quote

from db_util import cleanup_tmp, connect_ro, resolve_db_path

try:
    from version_guard import announce
except ImportError:  # a lone deployed copy: no siblings beside it

    def announce(stream=None):
        pass


from vir_tui import core as ui

# A number only counts when the book introduces it as an ISBN. Bare 10-13 digit
# runs are everywhere in printed matter (dates, part numbers, phone numbers).
# Separators are the ASCII hyphen and whitespace this pattern always knew plus
# the typographic dashes publishers' ebooks actually set between the digits:
# the Pushkin Press copyright pages print the whole number in EN DASHES
# ("ISBN 13: 978-1-78227-833-7"), which [-\s] could never cross (issue #43).
SEP = r"[-\s\u2010-\u2015]"
ISBN_LABELLED_RE = re.compile(
    rf"ISBN(?:{SEP}?1[03])?[^0-9]{{0,24}}"
    rf"((?:97[89]{SEP}?)?(?:\d{SEP}?){{9}}[\dXx])",
    re.IGNORECASE,
)
# The label-free shape (issue #43, the audit-side twin of
# extract_stamp_evidence.py's issue #41 fix): Vellum-style copyright pages
# print the number with no "ISBN" label at all ("978-1-63893-180-5 (ebook)"),
# which a labelled pattern can never see. Exactly 13 digits on a 978/979
# prefix, separators optional and single-character, so the match ends at the
# check digit instead of eating a trailing hyphen run, and digit-run
# boundaries on both ends keep a longer numeric token from donating a
# checksum-valid phantom. A bare run only counts with copyright furniture
# nearby (the SELF_ID window below): unlabelled 13-digit numbers are still
# dates, part numbers, and phone numbers everywhere else in a book.
ISBN_BARE_RE = re.compile(rf"(?<![0-9])97[89](?:{SEP}?[0-9]){{10}}(?![0-9])")
# An ISBN counts as the book's own only when one of these sits near it. They
# are the furniture of a copyright page (or a CIP block) and are exactly what a
# citation, an advertisement, or a joke list lacks. The binding vocabulary is
# curated and grows as rips surface new shapes; the ebook-block forms (issue
# #47, live 11536 A Christmas of Chaos) are the modern self-contained page:
# the classic rights lines sit hundreds of characters above the numbers, past
# the window, and the page corroborates instead with the label "Ebook ISBN:"
# and per-binding tags ("978-1-7374559-3-6 (Kindle)"), so the binding words
# count on BOTH shapes -- as a parenthetical after the number and as a label
# before it.
SELF_ID_RE = re.compile(
    r"copyright\s*(?:©|\(c\)|\d{4})"
    r"|all\s+rights\s+reserved"
    r"|cataloging[- ]in[- ]publication|cataloguing[- ]in[- ]publication"
    r"|first\s+(?:published|printing|edition)"
    r"|printed\s+(?:and\s+bound\s+)?in\b"
    r"|\(\s*(?:pbk|paperback|hardback|hardcover|cloth|e-?book|ebook|alk|epub|kindle)"
    r"|\b(?:paperback|hardcover|hardback|e-?book|epub|kindle)\s+(?:edition|isbn)"
    r"|in\s+(?:\w+\s+){1,3}format"  # "in Adobe Digital Editions format"
    r"|written\s+permission",
    re.IGNORECASE,
)
SELF_ID_WINDOW = 260

# (c)-years on the copyright page (Phase 19 B.8): the classic shapes are
# "(c) 2019", "(c) 2019 by Someone", "Copyright (c) 1985, 2001 Acme".
COPYRIGHT_MARKER_RE = re.compile(r"\(c\)|©|copyright", re.IGNORECASE)
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
# A reprint legitimately prints the ORIGINAL copyright year, so the
# comparison uses the earliest captured year against the pubdate year,
# and only a gap of this many years or more is a finding: one or two
# years off is a normal paperback-original / UK-US lag.
YEAR_GAP_TOLERANCE = 2

TAG_RE = re.compile(r"<[^>]+>")
XHTML_SUFFIXES = (".xhtml", ".html", ".htm")


def _opf_declared_docs(zf) -> set[str]:
    """Archive paths the OPF manifest declares as XHTML/HTML content
    (#110): valid EPUBs legitimately carry extensionless spine docs
    (the Ice Hunt build names all 39 of them Text/html_split_NNN), and
    a suffix filter alone skips every one of them."""
    import posixpath
    from urllib.parse import unquote

    opf_names = [n for n in zf.namelist() if n.lower().endswith(".opf")]
    if not opf_names:
        return set()
    opf_dir = posixpath.dirname(opf_names[0])
    try:
        text = zf.read(opf_names[0]).decode("utf-8", "replace")
    except OSError, KeyError:
        return set()
    declared: set[str] = set()
    for tag in re.findall(r"<item\b[^>]*>", text):
        mhref = re.search(r'href\s*=\s*["\']([^"\']+)["\']', tag)
        mtype = re.search(r'media-type\s*=\s*["\']([^"\']+)["\']', tag)
        if not mhref or not mtype:
            continue
        if mtype.group(1).strip().lower() not in (
            "application/xhtml+xml",
            "text/html",
        ):
            continue
        href = unquote(mhref.group(1))
        full = posixpath.normpath(posixpath.join(opf_dir, href) if opf_dir else href)
        declared.add(full)
    return declared


def _is_epub_content_doc(name: str, declared: set[str] | None = None) -> bool:
    """A prose-bearing EPUB archive member (issue #77): the XHTML
    suffixes, plus .xml documents valid EPUBs legitimately carry as spine
    content (declared application/xhtml+xml; the Border Cookbook build
    names all 339 of them .xml), plus any OPF-declared XHTML/HTML path
    (#110 -- extensionless spine docs). The packaging XMLs stay excluded
    so the OPF's own values can never make the check circular."""
    low = name.lower()
    if low.endswith(XHTML_SUFFIXES):
        return True
    if declared and name in declared:
        return True
    return (
        low.endswith(".xml")
        and not low.startswith("meta-inf/")
        and not low.endswith((".opf", ".ncx"))
    )


# Front matter holds the copyright page; back matter holds RPG credits pages.
EPUB_HEAD_DOCS = 8
EPUB_TAIL_DOCS = 3
PDF_HEAD_PAGES = 14
PDF_TAIL_PAGES = 3
DJVU_PAGES = 12
# Formats whose default read is a subset of the file, and so are owed the
# full-file rescan when that subset finds no printed ISBN (issue #43). djvu
# is already front-matter-bounded and stays out.
PARTIAL_WINDOW_FORMATS = ("epub", "pdf")

MAX_TEXT_BYTES = 4 * 1024 * 1024
SUBPROCESS_TIMEOUT = 90

# Above this many distinct printed ISBNs, treat the file as citing other works.
DEFAULT_MAX_PRINTED = 6

# Shared leading digits that imply one publisher: EAN prefix + group + the
# first two registrant digits. A registrant is 2-7 digits and INVERSELY sized
# with the publisher (Penguin is 0-14, a one-book press is 0-9883909), so no
# fixed length is right for everyone; six is chosen to catch the big houses,
# whose short registrants otherwise made two HarperCollins ISBNs look like
# rival publishers. Deliberately coarse: it only downgrades a finding's
# severity, never suppresses one.
REGISTRANT_PREFIX_LEN = 6

VERDICT_ORDER = [
    "MISMATCH",
    "AMBIGUOUS",
    "VARIANT",
    "CONFIRMED",
    "NO_ISBN_PRINTED",
    "UNREADABLE",
    "SKIPPED",
]

FINDINGS = ("MISMATCH", "AMBIGUOUS", "VARIANT")


# --------------------------------------------------------------------------- #
# ISBN arithmetic
# --------------------------------------------------------------------------- #
# The ISBN arithmetic lives in cquarry.helpers now (1.8.0) — one family
# across the ecosystem instead of three divergent copies. checksum_ok is
# kept as the local name for isbn_check_digit_is_valid; to_isbn13 returns
# None where the old local copy passed normalized garbage through, which
# only ever mattered for junk stored identifiers (they matched nothing
# anyway; the JSON now reports null instead of the junk).
def checksum_ok(raw: str) -> bool:
    return isbn_check_digit_is_valid(raw)


def same_registrant(a: str, b: str) -> bool:
    """Do two ISBN-13s come from the same publisher's number block?"""
    if len(a) != 13 or len(b) != 13:
        return False
    return a[:REGISTRANT_PREFIX_LEN] == b[:REGISTRANT_PREFIX_LEN]


def printed_isbns(text: str) -> list[str]:
    """ISBNs the book states about ITSELF.

    A label alone is not enough. Books quote other books' ISBNs constantly, and
    one citation is indistinguishable from a self-identification if you only
    count numbers: The Atrocity Archives names The New Hacker's Dictionary's
    ISBN in a glossary entry, Metamagical Themas lists one among Hofstadter's
    self-referential joke titles, and C++ Primer Plus advertises six other Sams
    books on its back matter.

    What separates them is corroboration. A copyright-page number sits with a
    copyright line, a rights reservation, a binding, a printing statement, or a
    CIP block; a citation carries none of that. Labelled ISBNs always count
    (the positive direction needs no corroboration: a citation coinciding with
    our own value does not happen). A BARE number counts only when such a
    marker appears near it: on the copyright page itself an unlabelled
    13-digit run is the book's own (the Vellum builds), anywhere else it is a
    date, a phone number, or a part number.
    """
    return sorted(_scan(text)[0])


def self_identified_isbns(text: str) -> list[str]:
    """The subset a book states about ITSELF, judged by nearby corroboration."""
    return sorted(_scan(text)[1])


def _scan(text: str) -> tuple[set[str], set[str]]:
    """Every labelled, checksum-valid ISBN, and the self-identifying subset.

    Bare 978/979 runs join both sets only under corroboration; labelled
    finds take the original two-tier path (everything counts as printed,
    only corroborated ones as self-identification).
    """
    text = text or ""
    every: set[str] = set()
    mine: set[str] = set()
    for match in ISBN_LABELLED_RE.finditer(text):
        if not checksum_ok(match.group(1)):
            continue
        isbn = to_isbn13(match.group(1))
        every.add(isbn)
        window = text[
            max(0, match.start() - SELF_ID_WINDOW) : match.end() + SELF_ID_WINDOW
        ]
        if SELF_ID_RE.search(window):
            mine.add(isbn)
    for match in ISBN_BARE_RE.finditer(text):
        if not checksum_ok(match.group()):
            continue
        isbn = to_isbn13(match.group())
        window = text[
            max(0, match.start() - SELF_ID_WINDOW) : match.end() + SELF_ID_WINDOW
        ]
        if SELF_ID_RE.search(window):
            every.add(isbn)
            mine.add(isbn)
    return every, mine


# --------------------------------------------------------------------------- #
# text extraction (body text only -- never embedded metadata)
# --------------------------------------------------------------------------- #
def epub_text(path: str, full: bool = False) -> str | None:
    try:
        with zipfile.ZipFile(path) as z:
            declared = _opf_declared_docs(z)
            names = [n for n in z.namelist() if _is_epub_content_doc(n, declared)]
            if not names:
                return None
            names.sort()
            # full=True (issue #43): the copyright page can sort mid-book
            # (a 94-doc Vellum build files it after forty lowercase
            # chapter-*.xhtml docs), outside any head/tail window. The
            # window stays the default; the fallback scan asks for the
            # whole spine explicitly, same byte cap.
            chosen = names if full else names[:EPUB_HEAD_DOCS] + names[-EPUB_TAIL_DOCS:]
            out: list[str] = []
            size = 0
            for name in dict.fromkeys(chosen):
                try:
                    raw = z.read(name)
                except KeyError, RuntimeError, zipfile.BadZipFile:
                    continue
                chunk = TAG_RE.sub(" ", raw.decode("utf-8", "replace"))
                out.append(chunk)
                size += len(chunk)
                if size > MAX_TEXT_BYTES:
                    break
            return "\n".join(out) if out else None
    except zipfile.BadZipFile, OSError:
        return None


def _run(cmd: list[str]) -> str | None:
    try:
        proc = subprocess.run(
            cmd, capture_output=True, timeout=SUBPROCESS_TIMEOUT, check=False
        )
    except FileNotFoundError, subprocess.TimeoutExpired, OSError:
        return None
    if proc.returncode != 0 and not proc.stdout:
        return None
    return proc.stdout[:MAX_TEXT_BYTES].decode("utf-8", "replace")


def pdf_page_count(path: str) -> int | None:
    out = _run(["pdfinfo", path])
    if not out:
        return None
    m = re.search(r"Pages:\s+(\d+)", out)
    return int(m.group(1)) if m else None


def pdf_text(path: str, full: bool = False) -> str | None:
    if full:
        return _run(["pdftotext", path, "-"])
    chunks = []
    head = _run(["pdftotext", "-f", "1", "-l", str(PDF_HEAD_PAGES), path, "-"])
    if head:
        chunks.append(head)
    total = pdf_page_count(path)
    if total and total > PDF_HEAD_PAGES:
        first = max(total - PDF_TAIL_PAGES + 1, 1)
        tail = _run(["pdftotext", "-f", str(first), "-l", str(total), path, "-"])
        if tail:
            chunks.append(tail)
    return "\n".join(chunks) if chunks else None


def djvu_text(path: str, full: bool = False) -> str | None:
    # No full mode: the 12-page read is already front-matter-bounded, and an
    # unbounded djvutxt pass over an OCR-heavy scan is cost without a case.
    return _run(["djvutxt", f"--page=1-{DJVU_PAGES}", path])


EXTRACTORS = {".epub": epub_text, ".pdf": pdf_text, ".djvu": djvu_text}


def book_text(book_dir: str, full: bool = False) -> tuple[str | None, str | None]:
    """Body text of the first readable file, with the format that supplied it.

    The returned format distinguishes two failures that look alike in a report
    but mean opposite things: a book held only as MOBI/AZW3 was SKIPPED by
    design (no extractor exists here), while a supported format that yielded
    nothing is genuinely UNREADABLE and may be a damaged file.
    """
    try:
        entries = sorted(os.listdir(book_dir))
    except OSError:
        return None, None
    attempted: str | None = None
    for entry in entries:
        ext = os.path.splitext(entry)[1].lower()
        extractor = EXTRACTORS.get(ext)
        if not extractor:
            continue
        attempted = ext.lstrip(".")
        text = extractor(os.path.join(book_dir, entry), full)
        if text:
            return text, attempted
    return None, attempted


# --------------------------------------------------------------------------- #
# verdict
# --------------------------------------------------------------------------- #
def classify(
    stored: str,
    printed: list[str],
    max_printed: int,
    self_printed: list[str] | None = None,
) -> str:
    """Judge a stored ISBN against what its book prints.

    The two directions need different evidence, and conflating them was a real
    bug. A book printing the SAME number we store is conclusive whatever the
    surrounding text says: a citation coinciding with our own value is not a
    thing that happens. But a DIFFERENT number only counts against us if the
    book was claiming it for itself, which is why the negative direction is
    restricted to self-identifying ISBNs and the positive direction is not.
    Applying the restriction to both cost 639 confirmations on a real library
    while removing only 25 false findings.
    """
    if stored in printed:
        return "CONFIRMED"
    claimed = printed if self_printed is None else self_printed
    if not claimed:
        return "NO_ISBN_PRINTED"
    if len(claimed) > max_printed:
        # a citing work: its ISBNs describe other books, not this one
        return "NO_ISBN_PRINTED"
    if len(claimed) > 1:
        return "AMBIGUOUS"
    if same_registrant(stored, claimed[0]):
        return "VARIANT"
    return "MISMATCH"


def _copyright_years(text: str) -> list[int]:
    """Distinct (c)-years in copyright-page shapes, ascending.

    Each copyright marker opens a window over the rest of its line (a
    real page lists "Copyright (c) 1985, 2001 by ..."; every year in
    the window is a claimed copyright year). Bare years elsewhere
    (dates, phone fragments) have no marker and stay out.
    """
    years: set[int] = set()
    for m in COPYRIGHT_MARKER_RE.finditer(text or ""):
        window = (text or "")[m.end() : m.end() + 60].splitlines()[0]
        for ym in _YEAR_RE.finditer(window):
            # A year the word "Act" immediately precedes names the
            # legislation, never a claim (#105): the UK statutory
            # boilerplate ("...Patents Act 1988") sat on the same line
            # as a real (c) marker and read as copyright year 1988.
            before = window[max(0, ym.start() - 12) : ym.start()].lower()
            if before.rstrip().endswith("act"):
                continue
            years.add(int(ym.group()))
    return sorted(years)


def _year_disagrees(years: list[int], pub_year: int | None) -> bool:
    """True when the earliest (c)-year and the pubdate year disagree by
    more than YEAR_GAP_TOLERANCE. An old (c)-year with a recent pubdate
    is usually a legitimate reprint; the advisory asks whether the
    pubdate describes THIS edition."""
    if not years or pub_year is None:
        return False
    return abs(years[0] - pub_year) > YEAR_GAP_TOLERANCE


# --------------------------------------------------------------------------- #
# database (read-only) and scoping
# --------------------------------------------------------------------------- #
def db_uri_ro(path: str) -> str:
    """Read-only SQLite URI for a path. The path must be percent-encoded: '?'
    and '#' are URI syntax, so a library at "Books #2/metadata.db" interpolated
    raw opens some other file and fails with "no such table: books"."""
    return f"file:{quote(path)}?mode=ro"


def find_db(explicit: str | None) -> str:
    if explicit:
        # An explicit --db takes the library-directory shape too (issue
        # #75); a path nothing resolves passes through unchanged so
        # sqlite's own error names it.
        p = resolve_db_path(explicit)
        return str(p) if p else explicit
    env = os.environ.get("CALIBRE_LIBRARY_PATH")
    if env:
        p = resolve_db_path(env)
        return str(p) if p else os.path.join(env, "metadata.db")
    p = resolve_db_path(os.getcwd())
    return str(p) if p else os.path.join(os.getcwd(), "metadata.db")


def tag_matches(tags: list[str], prefixes: list[str]) -> bool:
    """Anchored-hierarchical match over ALL of a book's tags, the rule cquarry's
    `tags:` search uses: 'NonFic' matches 'NonFic' and anything under 'NonFic.',
    but never 'NonFiction'.

    Matching every tag is the point. This used to read a single tag pulled by a
    `LIMIT 1` subquery with no ORDER BY, so which tag a book was filtered on was
    whichever one SQLite happened to return: a book tagged both Fic.Fantasy and
    NonFic.Tech was invisible to `--tag NonFic.Tech` about half the time.
    """
    return any(t == p or t.startswith(p + ".") for t in tags for p in prefixes)


def display_tag(tags: list[str], prefixes: list[str] | None) -> str:
    """The tag to show for a book. Under a --tag filter, show one the filter
    actually selected on, so the report agrees with the scoping."""
    if prefixes:
        for t in tags:
            if tag_matches([t], prefixes):
                return t
    return tags[0] if tags else ""


def load_targets(
    db_path: str, ids: set[int] | None, prefixes: list[str] | None
) -> list[dict]:
    con, tmp = connect_ro(db_path)
    try:
        try:
            rows = con.execute(
                """
                SELECT b.id, b.title, b.path, i.val, b.pubdate
                  FROM books b
                  JOIN identifiers i ON i.book = b.id AND i.type = 'isbn'
                 ORDER BY b.id
                """
            ).fetchall()
        except sqlite3.OperationalError:
            # Schema predates pubdate (or a synthetic fixture): the
            # copyright-year advisory simply has no pubdate half.
            rows = con.execute(
                """
                SELECT b.id, b.title, b.path, i.val, NULL
                  FROM books b
                  JOIN identifiers i ON i.book = b.id AND i.type = 'isbn'
                 ORDER BY b.id
                """
            ).fetchall()
        booktags: dict[int, list[str]] = {}
        for bid, tname in con.execute(
            "SELECT bt.book, t.name FROM books_tags_link bt JOIN tags t ON t.id = bt.tag"
        ):
            booktags.setdefault(bid, []).append(tname)
    finally:
        con.close()
        cleanup_tmp(tmp)

    wanted = set(ids) if ids else None
    out = []
    for r in rows:
        if wanted is not None and r[0] not in wanted:
            continue
        tags = sorted(booktags.get(r[0], []))
        if prefixes and not tag_matches(tags, prefixes):
            continue
        out.append(
            {
                "id": r[0],
                "title": r[1],
                "path": r[2],
                "isbn": to_isbn13(r[3]),
                "tag": display_tag(tags, prefixes),
                "tags": tags,
                "pubdate": r[4],
            }
        )
    return out


# --------------------------------------------------------------------------- #
# reporting
# --------------------------------------------------------------------------- #
def _plain(text: str) -> str:
    return unicodedata.normalize("NFC", text or "")


def report_text(results: list[dict], quiet: bool) -> None:
    counts: dict[str, int] = {}
    for r in results:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1

    # --quiet drops the decoration (headers, the summary table), never the
    # findings: they are the whole point of running this.
    findings = [r for r in results if r["verdict"] in FINDINGS]
    if findings:
        if not quiet:
            print("Disagreements between the catalogue and the books themselves:\n")
        for r in sorted(findings, key=lambda r: VERDICT_ORDER.index(r["verdict"])):
            print(f"  [{r['verdict']}] #{r['id']} {_plain(r['title'])[:60]}")
            print(f"      stored:  {r['isbn']}")
            print(f"      printed: {', '.join(r['printed']) or '-'}  ({r['format']})")
        print()

    year_hits = [r for r in results if r.get("year_mismatch")]
    if year_hits:
        print(f"Copyright year vs pubdate ({len(year_hits)} advisory gap(s)):")
        for r in year_hits:
            print(
                f"  #{r['id']} {_plain(r['title'])[:60]}  "
                f"(c) {r['copyright_year']} vs pubdate {r['pub_year']}"
            )
        print(
            "      A reprint prints the ORIGINAL copyright year; judge "
            "whether the pubdate describes this edition."
        )
        print()

    if not quiet:
        print("Summary")
        for verdict in VERDICT_ORDER:
            if counts.get(verdict):
                print(f"  {verdict:16} {counts[verdict]:5}")
        print(f"  {'TOTAL':16} {len(results):5}")


def report_tsv(results: list[dict]) -> None:
    print("id\tverdict\tstored\tprinted\tformat\ttitle")
    for r in results:
        print(
            f"{r['id']}\t{r['verdict']}\t{r['isbn']}\t{','.join(r['printed'])}\t"
            f"{r['format'] or ''}\t{_plain(r['title'])}"
        )


# --------------------------------------------------------------------------- #
def main() -> int:
    ap = argparse.ArgumentParser(
        description="Check stored ISBNs against the ISBN each book prints itself.",
        epilog="Read-only by design: it reports disagreements and never writes.",
    )
    ap.add_argument("--db", help="path to metadata.db (default: ./metadata.db)")
    ap.add_argument(
        "--tag",
        metavar="PREFIX",
        help="comma-separated tag prefixes, anchored-hierarchical "
        "(e.g. 'NonFic' covers NonFic and every NonFic.* leaf)",
    )
    ap.add_argument(
        "--id",
        action="append",
        help="comma-separated book ids to restrict to (repeatable)",
    )
    ap.add_argument("--sample", type=int, metavar="N", help="random sample of N books")
    ap.add_argument(
        "--seed", type=int, default=None, help="seed for --sample (reproducible)"
    )
    ap.add_argument("--limit", type=int, help="stop after N books")
    ap.add_argument(
        "--max-printed",
        type=int,
        default=DEFAULT_MAX_PRINTED,
        help=f"above this many printed ISBNs a file is read as citing other "
        f"works (default {DEFAULT_MAX_PRINTED})",
    )
    ap.add_argument(
        "--format", choices=("text", "tsv", "json"), default="text", help="output form"
    )
    ap.add_argument(
        "--json",
        metavar="FILE",
        help="also write the machine report (the --format json payload) to FILE",
    )
    ap.add_argument("--quiet", action="store_true", help="suppress per-book lines")
    args = ap.parse_args()
    # Machine formats keep stdout to the payload alone (issue #27): the
    # banner rides stderr there, so json.load on captured output works
    # without offset hacks; text mode keeps it on stdout as before.
    machine = args.format in ("json", "tsv")
    prose = sys.stderr if machine else sys.stdout
    with contextlib.redirect_stdout(prose):
        ui.print_header("audit_isbns.py - Execution")
    announce()

    ids = None
    if args.id:
        try:
            ids = {int(x) for tok in args.id for x in tok.split(",") if x.strip()}
        except ValueError:
            print(
                ui.error("setup error: --id takes comma-separated integers"), file=prose
            )
            return 2

    prefixes = (
        [p.strip() for p in args.tag.split(",") if p.strip()] if args.tag else None
    )

    db_path = find_db(args.db)
    if not os.path.exists(db_path):
        print(ui.error(f"setup error: no metadata.db at {db_path}"), file=prose)
        return 2
    library_root = os.path.dirname(os.path.abspath(db_path))

    try:
        targets = load_targets(db_path, ids, prefixes)
    except sqlite3.Error as exc:
        print(ui.error(f"setup error: {exc}"), file=prose)
        return 2

    if args.sample and args.sample < len(targets):
        random.Random(args.seed).shuffle(targets)
        targets = targets[: args.sample]
        targets.sort(key=lambda t: t["id"])
    if args.limit:
        targets = targets[: args.limit]

    if not targets:
        print(ui.error("no books with an ISBN matched the selection"), file=prose)
        return 2

    if args.format == "text" and not args.quiet:
        print(ui.info(f"Reading {len(targets)} book(s) for a printed ISBN..."))

    results = []
    for target in ui.tqdm(targets, desc=ui.info("Checking books")):
        text, fmt = book_text(os.path.join(library_root, target["path"]))
        if text is None:
            # no supported format present at all vs one that yielded nothing
            verdict = "SKIPPED" if fmt is None else "UNREADABLE"
            printed = []
            years: list[int] = []
        else:
            printed = printed_isbns(text)
            claimed = self_identified_isbns(text)
            if not claimed and fmt in PARTIAL_WINDOW_FORMATS:
                # A window that produced no self-identified ISBN is the one
                # verdict the whole-file rescan can fix (issue #43): the
                # copyright page can sort mid-book, and a window whose only
                # finds are uncorroborated citations reads the same as an
                # empty one. The full text is a strict superset of the
                # window, so the second pass only ever adds evidence.
                full_text, _ = book_text(
                    os.path.join(library_root, target["path"]), full=True
                )
                if full_text:
                    text = full_text
                    printed = printed_isbns(text)
                    claimed = self_identified_isbns(text)
            verdict = classify(target["isbn"], printed, args.max_printed, claimed)
            years = _copyright_years(text)
        pub_year = None
        pubdate = target.get("pubdate") or ""
        if pubdate[:4].isdigit():
            pub_year = int(pubdate[:4])
        results.append(
            {
                **target,
                "verdict": verdict,
                "printed": printed,
                "format": fmt,
                "copyright_year": years[0] if years else None,
                "pub_year": pub_year,
                "year_mismatch": _year_disagrees(years, pub_year),
            }
        )

    if args.format == "json":
        json.dump(results, sys.stdout, indent=2, ensure_ascii=False)
        print()
    elif args.format == "tsv":
        report_tsv(results)
    else:
        report_text(results, args.quiet)
    if args.json:
        # The same payload --format json prints, beside any format's human
        # output (the check_pdf.py --json FILE shape; the exit contract is
        # unchanged either way).
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2, ensure_ascii=False)
            f.write("\n")

    flagged = any(
        r["verdict"] in (*FINDINGS, "UNREADABLE") or r.get("year_mismatch")
        for r in results
    )
    return 1 if flagged else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
