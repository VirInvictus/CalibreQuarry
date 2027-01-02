"""extract_stamp_evidence: the stamp-research pass's evidence feeder.

One JSON row per wave file (field set fixed 2026-10-14, issue #24, after
four waves hand-rolled the same extractor and the copies diverged;
isbn_snips widened and copyright_snips added 3.76.0, issue #41;
labeled_isbns added 4.28.0, issue #298; front_alts and
copyright_scan_docs added 5.1.0, issues #343 and #361):

  file, path, fmt        -- what was scanned
  seed                   -- the embedded-metadata seed via `ebook-meta`
                            (title, author(s), publisher, published,
                            languages, isbn, identifiers; a read calibre
                            itself refuses is seed=None + an error)
  opf_ids                -- the EPUB OPF's dc:identifier values (<= 8)
  front                  -- the first pages' text: the first 4 spine
                            documents for an EPUB, `pdftotext` pages 1-4
                            for a PDF -- widened to pages 1-12 when that
                            window carries no ISBN and no copyright
                            evidence (issue #70: a print-scan's copyright
                            leaf sorts at pages 5-10); the capped sample
                            can use tail text when the front is blank
  front_alts             -- the alt text of the images in an EPUB's front
                            documents (<= 12): a title page set as an image
                            has no other text
  isbn_snips             -- ISBN-shaped snippets, labeled and bare,
                            from the full sampled text (<= 6), excluding
                            known placeholder ISBN-10s
  labeled_isbns          -- pairs of printed labels and ISBN spellings
                            from the same scanned text, in scan order
  copyright_snips        -- the copyright page's edition lines and LCCN
                            from the same full text (<= 6). Both snippet
                            fields include the last two unread pages or
                            spine documents if the front yields no ISBN,
                            and a PDF's last six when those carry no
                            evidence either
  copyright_scan_docs    -- the EPUB documents a last whole-archive scan
                            recognized as copyright pages by their text,
                            read only when every earlier window came up
                            empty
  provenance             -- the filename marker's #source seed (the same
                            seeder phase 1 uses; since the standing
                            2026-10-12 ruling a bare name seeds Z-Lib)
  error                  -- everything that went wrong for THIS file,
                            None when nothing did

The rows feed the research briefs; choosing the stamp VALUES stays the
research pass's job (the phase-1 skill). Reads only: directory inputs are
listed non-recursively (top-level files only), nothing is ever written
into an input directory, and `--out` is refused when it would land inside
one -- a wave's evidence belongs in the wave's working dir, never the
library root.

OPF parsing is attribute-order-independent BY CONSTRUCTION (ElementTree,
id and href read as separate attributes of each <item>): the 2026-10-14
wave's hand-rolled copy used an id-first regex, this wave's OPFs put href
first, and the front field went silently empty for 87 of 111 EPUBs --
caught only by a thin-front census. That census is built in here as the
extraction's own quality gate: rows whose front came back shorter than
--thin-chars (default 200) are listed in a THIN FRONT block and the run
exits 1, because evidence this thin must be looked at, never trusted.

Exit codes: 0 = rows written, every extracted front above threshold,
1 = thin-front rows found (the census names them), 2 = usage/setup error.
"""

import argparse
import json
import posixpath
import re
import shutil
import subprocess
import sys
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
import zlib
from html import unescape
from pathlib import Path

from cquarry.helpers import isbn_check_digit_is_valid
from cquarry_cli.epub_archive import (
    CONTAINER_PATH,
    EpubInspectionError,
    declared_package,
    parse_xml,
    read_member,
)
from cquarry_cli.intake.common import (
    file_operand,
    invoke,
    is_placeholder_isbn10,
    parse_ebook_meta,
    report_db_path,
    resolve_db_path,
)
from cquarry_cli.output import open_output


def _provenance_from_filename(path: str) -> str:
    from cquarry_cli.run import _provenance_from_filename as provenance

    return provenance(path)


#: The scanned extensions: run.py's _EBOOK_EXTS. Keep the two in step.
EVIDENCE_EXTENSIONS = (".epub", ".pdf", ".mobi", ".azw3", ".djvu")

#: Formats with a front extractor; the thin-front census judges only these
#: (a mobi row with empty front is "no extractor", not "extraction broke").
FRONT_FORMATS = (".epub", ".pdf")

_FRONT_DOC_COUNT = 4
_FRONT_DOC_CHARS = 1500
_EPUB_FRONT_CHARS = 4000
_PDF_FRONT_CHARS = 3000
_PDF_FRONT_LAST_PAGE = 4

#: A spine document whose file name carries one of these is the copyright
#: page on most builds; --copyright-doc reads it into the evidence
#: (issue #231), because the four-document window often ends before it.
_COPYRIGHT_NAME = re.compile(r"copy|crt")

#: A spine document whose file name matches this is a split-numbered
#: fragment of a converted EPUB (the live shape: ``dummy_split_003``);
#: the widen-on-empty arm (#280) reads these when every named arm missed,
#: because a fragment like that can carry the copyright page's ISBN block
#: while sitting outside the front window, the last-two tail, and the
#: copyright-name filter.
_SPLIT_DOC_NAME = re.compile(r"(?:^|[_-])split[_-]?\d")

_IMG_TAG = re.compile(r"<img\b[^>]*>", re.IGNORECASE | re.DOTALL)
_ALT_ATTR = re.compile(r"""\balt\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE)
_ALT_CAP = 12

#: The whole-archive scan's extra signals (#361). A copyright notice or an
#: edition line also turns up in ordinary prose, so those count only in a
#: document short enough to be a copyright page.
_NOTICE_RE = re.compile(
    r"(?:©|\(c\)|\bcopyright\b)[^.]{0,80}?\b(?:1[89]|20)\d\d\b", re.IGNORECASE
)
_COPYRIGHT_PAGE_CHARS = 8000

#: The seed labels this script lifts from ebook-meta's display output
#: (lowercased). Deliberately the raw display fields: the research pass
#: wants the ISBN/identifiers lines phase 1's stamp seeding refuses.
_SEED_LABELS = (
    "title",
    "author(s)",
    "publisher",
    "published",
    "languages",
    "isbn",
    "identifiers",
)

#: Copyright-page ISBN shapes (the stabilized evidence shape). Snippets,
#: not verdicts: every candidate is checksum-validated by the research
#: pass before it becomes a stamp.
_ISBN_SNIP_RE = re.compile(
    r"(?:isbn(?:[^0-9]{0,3}1[03])?[^0-9]{0,12})"
    r"((?:97[89][ -]?)?(?:[0-9][0-9 -]{8,14}[0-9Xx]))",
    re.IGNORECASE,
)

#: The label-free ISBN-13 shape (issue #41): Vellum builds print the
#: number block with NO "ISBN" label at all ("978-1-63893-180-5
#: (ebook)"), which the labeled regex above can never see. Exactly 13
#: digits in a 978/979 prefix, separators optional and single-character,
#: so the match ends at the check digit instead of eating a trailing
#: hyphen run.
_ISBN_BARE_RE = re.compile(r"97[89](?:[ -]?[0-9]){10}")
_ISBN_BARE_10_RE = re.compile(
    r"(?<![0-9]-)(?<![0-9])(?:[0-9][ -]?){9}[0-9Xx](?![0-9]|-[0-9])"
)
_ISBN_SEPARATORS = str.maketrans(
    dict.fromkeys("\u00ad\u2010\u2011\u2012\u2013\u2212", "-")
    | dict.fromkeys("\u00a0\u2009\u200a\u200b\u202f", " ")
)

#: Preserve format-specific labels, including an EPUB edition line with
#: an optional copyright date before its ISBN (issue #298), and the
#: format-prefix and parenthetical-qualifier shapes (#322): "EPUB ISBN:",
#: "Print ISBN:", "Electronic ISBN:" keep their format word in the
#: label, and "ISBN (EPUB):", "ISBN (13):", "ISBN (pbk.):" keep the
#: qualifier inside it, so a rebuild can tell editions apart the way
#: the page prints them.
_LABELED_ISBN_RE = re.compile(
    r"\b(?:"
    r"(?P<edition>epub[ -]+edition)\b"
    r"(?:\s+(?:©\s*)?(?:[a-z]{3,9}\s+)?[12][0-9]{3}\b)?"
    r"(?:[ :;,=-]*isbn(?:[ -]?(?:10|13))?\b)?"
    r"|(?P<label>"
    r"(?:(?:trade[ -]paperback|electronic|hardcover|paperback|kindle|digital|epub|pdf|print|e[ -]?book)[ -]+)?"
    r"(?:e[ -]?isbn|e[ -]?book[ -]+isbn|isbn)"
    r"(?:[ -]?(?:10|13))?"
    r"(?:[ -]*\([a-z0-9][a-z0-9. /-]{0,20}\))?"
    r")(?![a-z0-9_])"
    r")[ :;,=()-]*"
    rf"(?P<raw>{_ISBN_BARE_RE.pattern}|{_ISBN_BARE_10_RE.pattern})(?![0-9Xx]|-[0-9Xx])",
    re.IGNORECASE,
)

# Edition qualifiers printed after an ISBN, often without an ISBN prefix.
_SUFFIX_ISBN_RE = re.compile(
    rf"(?<![0-9-])(?P<raw>{_ISBN_BARE_RE.pattern}|{_ISBN_BARE_10_RE.pattern})"
    r"[ \t]*\((?P<label>hbk\.?|hc|hardback|hardcover|pbk\.?|paperback|"
    r"print|ebk\.?|ebook|e-book|electronic|digital|epub|pdf|kindle)\)",
    re.IGNORECASE,
)

#: The copyright page's edition line ("First Edition: June 2024") with
#: the month/year tail when one rides the line.
_EDITION_SNIP_RE = re.compile(
    r"first editions?\b\s*[:;,]?\s*(?:[a-z]+\s+\d{4})?", re.IGNORECASE
)

#: The LCCN, in both of its printed spellings: the "LCCN" abbreviation
#: and the words the trade copyright pages actually spell out ("Library
#: of Congress Control Number: 2023948985").
_LCCN_SNIP_RE = re.compile(
    r"(?:lccn|library of congress control number)\s*:?\s*[0-9][0-9-]*",
    re.IGNORECASE,
)

#: Snippets per field: the display cap of the evidence row, not a
#: completeness claim (the research pass reads `front` too).
_SNIP_CAP = 6


def _snip_digits(value: str) -> str:
    """The digit form an ISBN snippet dedups through (issue #41: one
    number printed in two spellings lists once; the X check digit folds
    case so the X/x spellings merge too)."""
    return re.sub(r"[^0-9Xx]", "", value).upper()


def _run_ebook_meta(path: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["ebook-meta", file_operand(path)],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=120,
    )


def _run_pdftotext(
    path: Path, last: int = _PDF_FRONT_LAST_PAGE, *, first: int = 1
) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["pdftotext", "-f", str(first), "-l", str(last), file_operand(path), "-"],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=120,
    )


def _local_name(el: ET.Element) -> str:
    return el.tag.split("}")[-1]


def _read_epub_opf(archive: zipfile.ZipFile) -> tuple[str, ET.Element]:
    """Locate and parse the embedded package document without reading the spine."""
    try:
        opf_name = declared_package(archive)
    except EpubInspectionError as e:
        if e.code not in ("malformed_xml", "missing_package"):
            raise EpubInspectionError(e.code, f"{CONTAINER_PATH} {e}") from None
        opfs = [n for n in archive.namelist() if n.endswith(".opf")]
        if not opfs:
            raise ValueError(
                "no rootfile in container.xml and no .opf member"
            ) from None
        opf_name = opfs[0]
    try:
        return opf_name, parse_xml(read_member(archive, opf_name))
    except EpubInspectionError as e:
        raise EpubInspectionError(e.code, f"{opf_name}: {e}") from None


def _is_copyright_page(text: str) -> bool:
    if _isbn_snips(text) or _LCCN_SNIP_RE.search(unescape(text)):
        return True
    return len(text) <= _COPYRIGHT_PAGE_CHARS and bool(
        _copyright_snips(text) or _NOTICE_RE.search(unescape(text))
    )


def _front_alts(docs: list[str]) -> list[str]:
    """The distinct image alt texts of the raw documents, in page order."""
    found: dict[str, None] = {}
    for doc in docs:
        for tag in _IMG_TAG.findall(doc):
            if match := _ALT_ATTR.search(tag):
                text = " ".join(unescape(match[1] or match[2] or "").split())
                if text:
                    found[text] = None
    return list(found)[:_ALT_CAP]


def _epub_front(
    path: Path,
    *,
    tail_on_isbn_miss: bool = False,
    copyright_doc: bool = False,
    copyright_members: list[str] | None = None,
    split_on_empty: bool = False,
    split_members: list[str] | None = None,
    scan_members: list[str] | None = None,
    alts: list[str] | None = None,
) -> tuple[str, list[str], str]:
    """(front sample, opf identifier values, full front text). The OPF
    manifest and spine are parsed with ElementTree: id and href are read
    as separate attributes of each <item> element, so attribute ORDER
    never matters (the 2026-10-14 bug this script retires was an
    id-first regex that emptied the manifest for href-first OPFs). The
    sample is the size-capped display shape; the third element is the
    SAME documents uncapped, the text the snip scans run over (issue
    #41: a copyright page's ISBN block can ride the tail its sample
    truncates). An ISBN miss can extend the evidence with the last two
    spine documents while keeping the front display sample. With
    ``copyright_doc`` every spine document whose file name says it is
    the copyright page joins the evidence too (issue #231: on modern
    builds the labeled ISBN block often sits in a mid-archive
    copyright.xhtml the four-document window never reaches); the members
    read are appended to ``copyright_members``. When every window comes up
    empty and ``scan_members`` is given, the unread spine documents and then
    the rest of the archive's HTML are checked by their text (issue #361)."""
    with zipfile.ZipFile(path) as z:
        opf_name, opf = _read_epub_opf(z)
        manifest: dict[str, str] = {}
        spine: list[str] = []
        opf_ids: list[str] = []
        for el in opf.iter():
            local = _local_name(el)
            if local == "item":
                if el.get("id") and el.get("href"):
                    manifest[el.get("id")] = el.get("href")
            elif local == "itemref":
                if el.get("idref"):
                    spine.append(el.get("idref"))
            elif local == "identifier" and el.text and el.text.strip():
                opf_ids.append(el.text.strip())
        base = posixpath.dirname(opf_name)
        seen: set[str] = set()

        def read_docs(refs, *, skip_seen=False, raw=None):
            for ref in refs:
                href = manifest.get(ref)
                if not href:
                    continue
                member = posixpath.normpath(
                    posixpath.join(base, urllib.parse.unquote(href.partition("#")[0]))
                )
                if skip_seen and member in seen:
                    continue
                try:
                    doc = z.read(member).decode("utf-8", "replace")
                except KeyError:
                    continue
                except (
                    OSError,
                    RuntimeError,
                    NotImplementedError,
                    EOFError,
                    zlib.error,
                    zipfile.BadZipFile,
                ):
                    if not skip_seen:
                        raise
                    continue
                seen.add(member)
                if raw is not None:
                    raw.append(doc)
                yield re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", doc))

        raw_front: list[str] = []
        front_docs = list(read_docs(spine[:_FRONT_DOC_COUNT], raw=raw_front))
        if alts is not None:
            alts.extend(_front_alts(raw_front))
        sample = " | ".join(doc[:_FRONT_DOC_CHARS] for doc in front_docs)[
            :_EPUB_FRONT_CHARS
        ]
        evidence = " | ".join(front_docs)
        if tail_on_isbn_miss and not _isbn_snips(evidence):
            tail = " | ".join(read_docs(spine[-2:], skip_seen=True))
            if tail:
                evidence = f"{evidence} | {tail}" if evidence else tail
                if not sample.strip(" |"):
                    sample = tail[:_EPUB_FRONT_CHARS]
        if copyright_doc:
            reported: set[str] = set()
            for ref in spine:
                href = manifest.get(ref)
                if not href:
                    continue
                member = posixpath.normpath(
                    posixpath.join(base, urllib.parse.unquote(href.partition("#")[0]))
                )
                if member in reported or not _COPYRIGHT_NAME.search(
                    posixpath.basename(member).lower()
                ):
                    continue
                if member not in seen:
                    try:
                        doc = z.read(member).decode("utf-8", "replace")
                    except (
                        OSError,
                        RuntimeError,
                        NotImplementedError,
                        EOFError,
                        zlib.error,
                        zipfile.BadZipFile,
                        # A dangling spine href, the arm read_docs already
                        # has: a missing member must not blank the row.
                        KeyError,
                    ):
                        continue
                    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", doc))
                    if not text.strip():
                        continue
                    seen.add(member)
                    evidence = f"{evidence} | {text}" if evidence else text
                    if not sample.strip(" |"):
                        sample = text[:_EPUB_FRONT_CHARS]
                # Read here, or already inside the front window or the tail.
                reported.add(member)
                if copyright_members is not None:
                    copyright_members.append(member)
        if (
            split_on_empty
            and not _isbn_snips(evidence)
            and not _copyright_snips(evidence)
        ):
            # The widen-on-empty arm for split-numbered spine documents
            # (#280): the empty-evidence state is the signal, exactly
            # like the PDF widen arm — a converted EPUB's copyright page
            # can ride a dummy_split_NNN fragment that is neither
            # copyright-named nor inside the front/last-two windows.
            for ref in spine:
                href = manifest.get(ref)
                if not href:
                    continue
                member = posixpath.normpath(
                    posixpath.join(base, urllib.parse.unquote(href.partition("#")[0]))
                )
                if member in seen or not _SPLIT_DOC_NAME.search(
                    posixpath.basename(member).lower()
                ):
                    continue
                try:
                    doc = z.read(member).decode("utf-8", "replace")
                except (
                    OSError,
                    RuntimeError,
                    NotImplementedError,
                    EOFError,
                    zlib.error,
                    zipfile.BadZipFile,
                    # A dangling spine href must not blank the row.
                    KeyError,
                ):
                    continue
                text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", doc))
                if not text.strip():
                    continue
                seen.add(member)
                evidence = f"{evidence} | {text}" if evidence else text
                if not sample.strip(" |"):
                    sample = text[:_EPUB_FRONT_CHARS]
                if split_members is not None:
                    split_members.append(member)
        if (
            scan_members is not None
            and not _isbn_snips(evidence)
            and not _copyright_snips(evidence)
        ):
            in_spine = [
                posixpath.normpath(
                    posixpath.join(base, urllib.parse.unquote(href.partition("#")[0]))
                )
                for href in map(manifest.get, spine)
                if href
            ]
            off_spine = [
                name
                for name in z.namelist()
                if name.lower().endswith((".xhtml", ".html", ".htm"))
            ]
            for members in (in_spine, off_spine):
                for member in members:
                    if member in seen or len(scan_members) >= _SNIP_CAP:
                        continue
                    seen.add(member)
                    try:
                        doc = z.read(member).decode("utf-8", "replace")
                    except (
                        OSError,
                        RuntimeError,
                        NotImplementedError,
                        EOFError,
                        zlib.error,
                        zipfile.BadZipFile,
                        KeyError,
                    ):
                        continue
                    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", doc))
                    if not _is_copyright_page(text):
                        continue
                    evidence = f"{evidence} | {text}" if evidence else text
                    if not sample.strip(" |"):
                        sample = text[:_EPUB_FRONT_CHARS]
                    scan_members.append(member)
                if scan_members:
                    break
    return sample, opf_ids[:8], evidence


def _pdf_front(path: Path) -> str:
    """The full whitespace-collapsed text of pages 1-4, uncapped; the
    row builder takes the display sample from its head (issue #41: the
    snip scans run over the whole thing)."""
    proc = _run_pdftotext(path)
    if proc.returncode != 0:
        raise RuntimeError(
            f"pdftotext exited {proc.returncode}: {(proc.stderr or '').strip()[:120]}"
        )
    return re.sub(r"\s+", " ", proc.stdout)


#: The widen arm's window (issue #70): a print-scan's copyright leaf
#: sorts past the pages-1-4 window (live 2026-11-17: pages 5-10 in all
#: five scans of the batch), so the empty-evidence read re-asks for
#: pages 1-12. Poppler clamps a `-l` past the last page silently, so a
#: shorter PDF is simply read whole.
_PDF_WIDEN_LAST_PAGE = 12


def _widen_pdf_front(path: Path) -> tuple[str | None, str | None]:
    """(text, error) for the widen arm: pages 1-12's collapsed text, or
    (None, reason) when the spawn fails -- the caller keeps the 1-4
    window and names the reason in the row's error field."""
    try:
        proc = _run_pdftotext(path, _PDF_WIDEN_LAST_PAGE)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"pdftotext: {e}"
    if proc.returncode != 0:
        return None, (
            f"pdftotext exited {proc.returncode}: {(proc.stderr or '').strip()[:120]}"
        )
    return re.sub(r"\s+", " ", proc.stdout), None


#: Photo-heavy books print the copyright block several pages before the end
#: (issue #343), past the two-page tail.
_PDF_WIDE_TAIL = 6


def _pdf_tail(path: Path, first_unread_page: int, pages: int = 2) -> str:
    """Read the last unread pages using the installed PDF tools."""
    pdfinfo = shutil.which("pdfinfo")
    if not pdfinfo:
        return ""
    try:
        info = subprocess.run(
            [pdfinfo, file_operand(path)],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=30,
        )
        match = re.search(r"^Pages:\s*(\d+)\s*$", info.stdout, re.MULTILINE)
        if info.returncode or not match:
            return ""
        last = int(match.group(1))
        if last < first_unread_page:
            return ""
        proc = _run_pdftotext(
            path, last, first=max(first_unread_page, last - pages + 1)
        )
    except OSError, subprocess.TimeoutExpired:
        return ""
    return re.sub(r"\s+", " ", proc.stdout) if proc.returncode == 0 else ""


def _seed(path: Path) -> tuple[dict | None, str | None]:
    """The ebook-meta display fields as the research seed. A read calibre
    itself refuses (a nonzero exit, or its own filename guess plus a
    stderr traceback) is seed=None with the error on the record -- the
    same guard phase 1's embedded-metadata seeding uses."""
    try:
        proc = _run_ebook_meta(path)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"ebook-meta: {e}"
    if proc.returncode != 0:
        return None, f"ebook-meta: exited {proc.returncode}"
    if "traceback" in (proc.stderr or "").lower():
        return None, "ebook-meta: unparseable file (calibre printed its own guess)"
    fields = parse_ebook_meta(proc.stdout or "")
    seed = {k: fields[k] for k in _SEED_LABELS if fields.get(k)}
    return seed, None


def _isbn_snips(text: str) -> list[str]:
    """Labeled and bare ISBN shapes from the full front text (issue #41).
    One number printed in two spellings lists once (the digit-form dedup,
    the lexicographically first spelling winning); snippets, not
    verdicts: every candidate is checksum-validated by the research pass
    before it becomes a stamp."""
    # #314: HTML entities decode first, exactly like _labeled_isbns, so
    # an entity-split ISBN (978&#8209;0&#8209;...) lands in both scans.
    text = unescape(text)
    per_key: dict[str, set[str]] = {}
    normalized = text.translate(_ISBN_SEPARATORS)
    spans = []
    for regex, group in ((_ISBN_SNIP_RE, 1), (_ISBN_BARE_RE, 0)):
        for m in regex.finditer(normalized):
            value = m.group(group).strip()
            digits = _snip_digits(value)
            spans.append(m.span(group))
            if not is_placeholder_isbn10(digits):
                per_key.setdefault(digits, set()).add(value)
    if normalized != text:
        for m in _ISBN_BARE_10_RE.finditer(normalized):
            start, end = m.span()
            value = m.group()
            if value == text[start:end] or any(a < end and start < b for a, b in spans):
                continue
            digits = _snip_digits(value)
            if not is_placeholder_isbn10(digits) and isbn_check_digit_is_valid(digits):
                per_key.setdefault(digits, set()).add(value)
    return sorted(min(values) for values in per_key.values())[:_SNIP_CAP]


def _labeled_isbns(text: str) -> list[dict[str, str]]:
    """Capture printed ISBN labels without selecting an edition."""
    source = unescape(text)
    normalized = source.translate(_ISBN_SEPARATORS)
    evidence = {}
    for match in _LABELED_ISBN_RE.finditer(normalized):
        label_start, label_end = match.span("edition" if match["edition"] else "label")
        raw_start, raw_end = match.span("raw")
        raw = source[raw_start:raw_end]
        if not is_placeholder_isbn10(normalized[raw_start:raw_end]):
            evidence[raw_start] = (source[label_start:label_end], raw)
    for match in _SUFFIX_ISBN_RE.finditer(normalized):
        raw_start, raw_end = match.span("raw")
        label_start, label_end = match.span("label")
        digits = _snip_digits(match["raw"])
        if not is_placeholder_isbn10(digits) and isbn_check_digit_is_valid(digits):
            evidence[raw_start] = (
                source[label_start:label_end],
                source[raw_start:raw_end],
            )
    pairs = dict.fromkeys(evidence[key] for key in sorted(evidence))
    return [{"label": label, "raw": raw} for label, raw in pairs]


def _copyright_snips(text: str) -> list[str]:
    """The copyright page's edition lines and LCCNs from the full front
    text (issue #41). Snippets, not verdicts, like the ISBN shapes."""
    text = unescape(text)
    found = {m.group(0).strip(" :;,") for m in _EDITION_SNIP_RE.finditer(text)}
    found.update(m.group(0) for m in _LCCN_SNIP_RE.finditer(text))
    return sorted(found)[:_SNIP_CAP]


def printed_isbns(path: str | Path) -> list[dict[str, str]] | None:
    """The labeled ISBNs a file prints, by the same scan as ``stamp evidence
    --copyright-doc`` (#578). None when it couldn't be read well enough to
    say: another format, no ``pdftotext``, or a damaged file."""
    path = Path(path)
    if path.suffix.lower() not in FRONT_FORMATS:
        return None
    row = _row(path, copyright_doc=True, seed=False)
    return row["labeled_isbns"] or (None if row["error"] else [])


def _row(path: Path, *, copyright_doc: bool = False, seed: bool = True) -> dict:
    fmt = path.suffix[1:].lower()
    row: dict = {
        "file": path.name,
        "path": str(path),
        "fmt": fmt,
        "seed": None,
        "opf_ids": [],
        "front": "",
        "front_alts": [],
        "isbn_snips": [],
        "copyright_snips": [],
        "provenance": _provenance_from_filename(str(path)),
        "error": None,
    }
    if seed:
        row["seed"], row["error"] = _seed(path)
    full_front = ""
    copyright_members: list[str] = []
    split_members: list[str] = []
    scan_members: list[str] = []
    try:
        if fmt == "epub":
            row["front"], row["opf_ids"], full_front = _epub_front(
                path,
                tail_on_isbn_miss=True,
                copyright_doc=copyright_doc,
                copyright_members=copyright_members,
                split_on_empty=True,
                split_members=split_members,
                scan_members=scan_members,
                alts=row["front_alts"],
            )
        elif fmt == "pdf":
            full_front = _pdf_front(path)
            first_unread_page = _PDF_FRONT_LAST_PAGE + 1
            # Issue #70: a print-scan's copyright leaf sorts past the
            # 1-4 window. When that window carries no ISBN and no
            # copyright evidence, one widen spawn re-reads pages 1-12
            # and the scans below run over the wider text; a failed
            # widen keeps the 1-4 window and names itself in the error.
            if not _isbn_snips(full_front) and not _copyright_snips(full_front):
                widened, reason = _widen_pdf_front(path)
                if widened is None:
                    row["error"] = (
                        row["error"] + "; " if row["error"] else ""
                    ) + f"widen: {reason}"
                else:
                    full_front = widened
                    first_unread_page = _PDF_WIDEN_LAST_PAGE + 1
            row["front"] = full_front[:_PDF_FRONT_CHARS]
            if not _isbn_snips(full_front):
                tail = _pdf_tail(path, first_unread_page)
                if not any(
                    snips(text)
                    for snips in (_isbn_snips, _copyright_snips)
                    for text in (full_front, tail)
                ):
                    tail = _pdf_tail(path, first_unread_page, _PDF_WIDE_TAIL) or tail
                if tail:
                    if not row["front"].strip():
                        row["front"] = tail[:_PDF_FRONT_CHARS]
                    full_front += " | " + tail
    except Exception as e:  # one unreadable file never kills the run
        row["error"] = (row["error"] + "; " if row["error"] else "") + f"front: {e}"
    if copyright_doc:
        # The evidence basis for the research pass: which copyright-named
        # spine documents the scans below could read.
        row["copyright_docs"] = copyright_members
    # The widen arm's provenance (#280): the split-numbered fragments the
    # empty-evidence state pulled in (empty when the named arms hit).
    row["split_docs"] = split_members
    row["copyright_scan_docs"] = scan_members
    scan = full_front
    row["isbn_snips"] = _isbn_snips(scan)
    row["labeled_isbns"] = _labeled_isbns(scan)
    row["copyright_snips"] = _copyright_snips(scan)
    return row


def _collect_files(inputs: list[str]) -> tuple[list[Path], list[Path]]:
    """(files, dirs) from the positional inputs: a file joins the scan
    whatever its extension (the refusal below reports it), a directory
    contributes its TOP-LEVEL files only -- the waves' inputs are flat
    download dirs, and a recursive walk would sweep a prior phase's
    `_quarantine/` subtree into the evidence."""
    files: list[Path] = []
    dirs: list[Path] = []
    for raw in inputs:
        p = Path(raw).expanduser()
        if p.is_dir():
            dirs.append(p)
            files.extend(child for child in sorted(p.iterdir()) if child.is_file())
        elif p.is_file():
            files.append(p)
        else:
            raise FileNotFoundError(f"no such file or directory: {p}")
    seen: set[str] = set()
    unique: list[Path] = []
    for f in files:
        key = str(f.resolve())
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique, dirs


def _check_out_path(out: Path, files: list[Path], dirs: list[Path]) -> str | None:
    """The reads-only guard: the report never lands inside a scanned
    directory or on a scanned file."""
    try:
        resolved = out.expanduser().resolve()
    except OSError as e:
        return f"unusable --out: {e}"
    if resolved.is_dir():
        return f"--out is a directory: {resolved}"
    for d in dirs:
        r = d.resolve()
        if resolved == r or r in resolved.parents:
            return (
                f"--out ({resolved}) must be OUTSIDE the scanned directories "
                f"({r}); reads only, never write into an input tree"
            )
    for f in files:
        if resolved == f.resolve():
            return f"--out must not overwrite a scanned file ({f})"
    return None


def build_parser(*, add_help=True, prog="cquarry stamp evidence"):
    parser = argparse.ArgumentParser(
        add_help=add_help,
        prog=prog,
        allow_abbrev=False,
        description="Extract one JSON evidence row per file for the "
        "stamp-research pass, including labeled_isbns with each printed "
        "label and ISBN spelling (reads only; the thin-front census is the "
        "extraction's quality gate).",
    )
    parser.add_argument(
        "inputs",
        nargs="+",
        help="files and/or directories (top-level files only) to profile",
    )
    parser.add_argument(
        "--out",
        required=True,
        help="JSON report path (a bare list, one row per file); must sit "
        "OUTSIDE every scanned directory",
    )
    parser.add_argument(
        "--thin-chars",
        type=int,
        default=200,
        help="front shorter than this many characters is census-flagged "
        "(default: 200; exit 1)",
    )
    parser.add_argument(
        "--copyright-doc",
        dest="copyright_doc",
        action="store_true",
        help="also read every EPUB spine document whose file name says "
        "copyright (copy or crt) into the ISBN and copyright scans, and "
        "list them in each row's copyright_docs",
    )
    parser.add_argument(
        "--db",
        default=argparse.SUPPRESS,
        help="library directory or metadata.db (scopes the report's "
        "output guard like the sibling intake commands; the extraction "
        "itself stays library-free)",
    )
    return parser


def main(argv=None) -> int:
    return invoke(execute, build_parser().parse_args(argv))


def execute(args) -> int:

    try:
        files, dirs = _collect_files(args.inputs)
    except FileNotFoundError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    scanned = [f for f in files if f.suffix.lower() in EVIDENCE_EXTENSIONS]
    skipped = len(files) - len(scanned)
    if not scanned:
        print(
            "ERROR: no ebook files found (extensions: "
            f"{', '.join(EVIDENCE_EXTENSIONS)}).",
            file=sys.stderr,
        )
        return 2

    out = Path(args.out).expanduser()
    if problem := _check_out_path(out, files, dirs):
        print(f"ERROR: {problem}", file=sys.stderr)
        return 2

    db_path = report_db_path(str(out), resolve_db_path(getattr(args, "db", None)))
    rows: list[dict] = []
    for index, f in enumerate(scanned, 1):
        rows.append(_row(f, copyright_doc=args.copyright_doc))
        print(f"{index}/{len(scanned)} {f.name[:60]}")

    with open_output(str(out), db_path) as (fh, _):
        json.dump(rows, fh, ensure_ascii=False, indent=1)

    thin = [
        r
        for r in rows
        if ("." + r["fmt"]) in FRONT_FORMATS and len(r["front"]) < args.thin_chars
    ]
    print(f"saved {len(rows)} rows -> {out}")
    if skipped:
        print(f"(skipped {skipped} file(s) outside {', '.join(EVIDENCE_EXTENSIONS)})")
    print(f"THIN FRONT ({len(thin)} of {len(rows)}): threshold {args.thin_chars} chars")
    for r in thin:
        print(f"  thin: {r['file']}" + (f" ({r['error']})" if r["error"] else ""))
    if thin:
        print(
            "evidence this thin must be inspected, never trusted: check the "
            "rows (and the error fields) before dispatching the research wave."
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

read_epub_opf = _read_epub_opf  # the #327 public name

local_name = _local_name  # the #327 public name

ebook_meta_evidence_seed = _seed  # the #327 public name
