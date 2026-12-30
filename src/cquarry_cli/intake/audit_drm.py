"""
audit_drm.py: scan ebook files for DRM, across every format the library holds.

The metadata and structural audits never look at encryption: a DRM-locked file
can pass epubcheck, read its page count, and even import, yet refuse to let its
embedded metadata be rewritten (the canonical case was a z-library PDF carrying
a residual Adobe ADEPT EBX_HANDLER dictionary that qpdf and pdfinfo both called
"not encrypted", while exiftool choked on it). This tool fills that gap. It
reads only enough of each file to classify it and changes nothing.

The hard part is NOT detecting encryption; it is NOT crying wolf. Two benign
things look like DRM to a crude check and are explicitly cleared here:

  * font obfuscation  An EPUB may carry META-INF/encryption.xml that scrambles
                      ONLY its embedded fonts (the IDPF or Adobe font-mangling
                      algorithms). That is not DRM; the book is unprotected.
  * permission flags  A PDF may be "encrypted" with the Standard handler and an
                      empty user password: it opens with no password and is only
                      flagged against printing/copying. That is not a lock.

Per format:

  EPUB   META-INF/rights.xml (Adobe ADEPT) or sinf.xml (Apple FairPlay) => DRM.
         META-INF/encryption.xml => DRM only if it encrypts content (XHTML/CSS/
         OPF) or uses a non-font algorithm; font-only obfuscation is BENIGN.
  PDF    A non-Standard security handler (EBX_HANDLER, FOPN_foweb/fLock, the
         ADEPT namespace) found by a streaming byte scan => DRM when the
         trailer still carries /Encrypt (the handler dict is live), and
         DRM_RESIDUE when it does not: an encrypted PDF always references its
         encryption dictionary from the trailer, so a signature with no
         /Encrypt is the orphaned corpse of a past decryption (issue #53) --
         not a lock, but residue that can still confuse metadata writers, so
         the verdict names the one-shot qpdf heal instead of quarantining.
         An active Standard-handler encryption is classed with qpdf: requires
         a password => DRM; opens without one => PERMISSIONS (benign). qpdf is
         optional; without it, Standard encryption is reported as
         ENCRYPTED-UNCLASSIFIED rather than guessed.
  MOBI   The PalmDOC/MOBI record-0 encryption-type field (0 none, 1/2
  /AZW3   Mobipocket DRM). Pure stdlib.
  DJVU   No DRM scheme in practice => reported N/A.

Companion to validate_metadata.py (catalogue);
like them it has a library mode (formats and paths from metadata.db, opened
strictly mode=ro) and a directory mode (recursive scan of loose files before
import), and the same exit codes.

Run from the library directory:
    cquarry audit drm                  # scan every file in the library
    cquarry audit drm ~/Downloads      # vet loose files before import
    cquarry audit drm --csv drm.csv    # also write a CSV audit

Exit codes:
    0 = clean (no DRM; font obfuscation and permission flags are not DRM)
    1 = DRM found, DRM residue found (already decrypted; the verdict's
        detail names the one-shot heal), or a scan error
    2 = setup error (missing DB / library, or no ebook files in directory)
"""

import argparse
import sys
from pathlib import Path

import csv
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import zipfile
from cquarry.db import CalibreDB
from cquarry.helpers import is_safe_book_path, is_safe_file_name
from cquarry_cli.epub_archive import (
    ENCRYPTION_PATH,
    ZIP_ENCRYPTED,
    archive_members,
    open_archive,
    package_member,
    read_xml,
    resource_path,
)
from cquarry_cli.intake.common import (
    file_operand,
    invoke,
    report_db_path,
    resolve_db_path,
)
from cquarry_cli.output import open_output
from xml.etree import ElementTree as ET


from vir_tui import core as ui

# ANSI color codes delegated to vir_tui.core (honors NO_COLOR, TTY, themes).
RED = ui.RED
YELLOW = ui.YELLOW
GREEN = ui.GREEN
BOLD = ui.BOLD

SUPPORTED_EXT = (".epub", ".pdf", ".azw3", ".mobi", ".azw", ".prc", ".djvu")

# Verdict status values.
CLEAN = "CLEAN"
DRM = "DRM"
DRM_RESIDUE = "DRM_RESIDUE"  # orphaned handler dict: already decrypted, not a lock
BENIGN = "BENIGN"  # font obfuscation / permission flags: looks encrypted, isn't a lock
NA = "N/A"  # format that does not carry DRM (DJVU)
ERROR = "ERROR"
UNVERIFIED = "UNVERIFIED"  # encryption or a declaration needs review

# EPUB font-obfuscation algorithms: encryption of fonts ONLY, not a content lock.
FONT_OBFUSCATION_ALGOS = {
    "http://www.idpf.org/2008/embedding",
    "http://ns.adobe.com/pdf/enc#rc",
}
FONT_MEDIA_TYPES = {
    "font/ttf",
    "font/otf",
    "font/sfnt",
    "font/woff",
    "font/woff2",
    "font/collection",
    "application/font-sfnt",
    "application/font-woff",
    "application/vnd.ms-opentype",
    "application/x-font-ttf",
    "application/x-font-truetype",
    "application/x-font-opentype",
}
CONTENT_ENCRYPTION_ALGORITHMS = {
    f"http://www.w3.org/2001/04/xmlenc#{cipher}-cbc"
    for cipher in ("aes128", "aes192", "aes256", "tripledes")
}

# PDF third-party security-handler signatures (bytes). Their presence anywhere
# in the file, active or residual, means the file was DRM'd.
PDF_DRM_SIGNATURES = (
    b"EBX_HANDLER",  # Adobe ADEPT (Digital Editions)
    b"FOPN_foweb",  # FileOpen
    b"FOPN_fLock",  # FileOpen
    b"ns.adobe.com/adept",  # ADEPT rights namespace
)
_SIG_OVERLAP = max(len(s) for s in PDF_DRM_SIGNATURES) - 1


class Verdict:
    """One file's classification: a status, a short kind, and a detail line."""

    __slots__ = ("detail", "kind", "status")

    def __init__(self, status: str, kind: str = "", detail: str = ""):
        self.status = status
        self.kind = kind
        self.detail = detail

    @property
    def is_drm(self) -> bool:
        return self.status in (DRM, ERROR)


# --------------------------------------------------------------------------- #
# EPUB
# --------------------------------------------------------------------------- #
def _local(tag: str) -> str:
    """Strip an XML namespace: '{ns}EncryptedData' -> 'EncryptedData'."""
    return tag.rsplit("}", 1)[-1]


def classify_epub(path: Path) -> Verdict:
    try:
        with open_archive(path) as archive:
            members = archive_members(archive)
            if any(member.flag_bits & ZIP_ENCRYPTED for member in members.values()):
                return Verdict(
                    DRM, "ZIP encryption", "EPUB contains ZIP-encrypted members"
                )
            has_rights = "META-INF/rights.xml" in members
            has_sinf = any(name.lower().endswith("sinf.xml") for name in members)
            if (declaration := members.get(ENCRYPTION_PATH)) is not None:
                enc = _classify_encryption_xml(
                    read_xml(archive, declaration), archive, members
                )
                if enc.status == DRM:
                    kind = (
                        "Adobe ADEPT"
                        if has_rights
                        else "Apple FairPlay"
                        if has_sinf
                        else enc.kind
                    )
                    return Verdict(DRM, kind, enc.detail)
                if enc.status == UNVERIFIED or enc.kind == "font obfuscation":
                    return enc
                if not (has_rights or has_sinf):
                    return enc
            if has_rights or has_sinf:
                marker = "Adobe ADEPT" if has_rights else "Apple FairPlay"
                return Verdict(
                    BENIGN,
                    "residual DRM marker",
                    f"{marker} marker present, content not encrypted",
                )
            return Verdict(CLEAN)
    except zipfile.BadZipFile as exc:
        return Verdict(ERROR, "unreadable", f"bad zip: {exc}")
    except Exception as exc:
        return Verdict(ERROR, "unreadable", f"{type(exc).__name__}: {exc}")


def _font_targets(archive, members):
    opf = package_member(archive, members)
    package = ET.fromstring(read_xml(archive, opf))
    base = opf.filename.rpartition("/")[0]
    targets = {}
    for item in package.findall("./{*}manifest/{*}item"):
        href = item.get("href", "")
        try:
            target = resource_path(href, base=base)
        except ValueError:
            # Other manifest items may refer to resources outside the ZIP.
            continue
        targets.setdefault(target, []).append(item.get("media-type", "").lower())
    return targets


def _classify_encryption_xml(raw: bytes, archive, members) -> Verdict:
    """Corroborate declared font obfuscation against the package and ZIP."""
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return Verdict(UNVERIFIED, "malformed encryption", "unparseable encryption.xml")
    if _local(root.tag) != "encryption":
        return Verdict(
            UNVERIFIED, "malformed encryption", "wrong encryption.xml root element"
        )

    records = [node for node in root.iter() if _local(node.tag) == "EncryptedData"]
    if not records:
        if len(root):
            return Verdict(
                UNVERIFIED,
                "malformed encryption",
                "encryption.xml has no valid records",
            )
        return Verdict(BENIGN, "empty", "encryption.xml lists nothing")

    fonts = None
    font_names = set()
    encrypted = []
    uncertain = []
    seen = set()
    for record in records:
        methods = record.findall("./{*}EncryptionMethod")
        references = record.findall("./{*}CipherData/{*}CipherReference")
        if len(methods) != 1 or len(references) != 1:
            uncertain.append("malformed encryption record")
            continue
        algorithm = methods[0].get("Algorithm", "").strip().lower()
        uri = references[0].get("URI", "").strip()
        try:
            target = resource_path(uri)
        except ValueError:
            uncertain.append(f"unresolved reference {uri!r}")
            continue
        member = members.get(target)
        if member is None or member.is_dir() or not member.file_size:
            uncertain.append(f"missing or empty resource {uri!r}")
            continue
        if target in seen:
            uncertain.append(f"repeated encryption reference {uri!r}")
            continue
        seen.add(target)
        if algorithm in CONTENT_ENCRYPTION_ALGORITHMS:
            encrypted.append(uri)
            continue
        if algorithm not in FONT_OBFUSCATION_ALGOS:
            uncertain.append(f"unknown encryption scheme for {uri!r}")
            continue
        if fonts is None:
            try:
                fonts = _font_targets(archive, members)
            except ET.ParseError, ValueError:
                fonts = {}
        types = fonts.get(target, [])
        if len(types) != 1 or types[0] not in FONT_MEDIA_TYPES:
            uncertain.append(
                f"font scheme has no matching font declaration for {uri!r}"
            )
            continue
        with archive.open(member) as file:
            prefix = file.read(64).lstrip().lower()
        if prefix.startswith((b"<?xml", b"<html", b"<!doctype", b"%pdf-", b"\x89png")):
            uncertain.append(
                f"font declaration contradicts the member content for {uri!r}"
            )
            continue
        font_names.add(target)

    if encrypted:
        detail = f"{len(encrypted)} encrypted resource(s): {', '.join(encrypted[:3])}"
        if uncertain:
            detail += f"; {len(uncertain)} declaration(s) need review: {', '.join(uncertain[:3])}"
        return Verdict(DRM, "encrypted content", detail)
    if uncertain:
        detail = (
            f"{len(uncertain)} declaration(s) need review: {', '.join(uncertain[:3])}"
        )
        if font_names:
            detail += f"; {len(font_names)} declared font resource(s) found"
        return Verdict(UNVERIFIED, "unverified encryption", detail)
    return Verdict(
        BENIGN,
        "font obfuscation",
        f"{len(font_names)} declared font resource(s) found, no content lock",
    )


# --------------------------------------------------------------------------- #
# PDF
# --------------------------------------------------------------------------- #
def _scan_pdf_signatures(path: Path) -> bytes | None:
    """Stream the file; return the first DRM handler signature found, or None."""
    try:
        with path.open("rb") as f:
            tail = b""
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                window = tail + chunk
                for sig in PDF_DRM_SIGNATURES:
                    if sig in window:
                        return sig
                tail = window[-_SIG_OVERLAP:]
    except OSError:
        return None
    return None


def _qpdf_classify_standard(path: Path) -> Verdict | None:
    """For active Standard-handler encryption: password-locked (DRM) vs
    permission-flags-only (benign). Returns None if qpdf can't be used."""
    qpdf = shutil.which("qpdf")
    if not qpdf:
        return None
    operand = file_operand(path)
    try:
        enc = subprocess.run(
            [qpdf, "--is-encrypted", operand], capture_output=True, timeout=60
        )
    except OSError, subprocess.TimeoutExpired:
        return None
    # qpdf can also exit 2 on a parse error. Only a silent 2 confirms clean.
    if enc.returncode == 2 and not enc.stderr:
        return Verdict(CLEAN)
    if enc.returncode != 0:
        # qpdf could not parse the file at all: report "can't classify" so the
        # caller falls back to the trailer /Encrypt scan instead of a false CLEAN.
        return None
    try:
        needs = subprocess.run(
            [qpdf, "--requires-password", operand], capture_output=True, timeout=60
        )
    except OSError, subprocess.TimeoutExpired:
        return None
    # 3 confirms encryption with a usable password (the empty default).
    if needs.returncode == 0:
        return Verdict(DRM, "password-locked", "PDF requires a password to open")
    if needs.returncode == 3:
        return Verdict(
            BENIGN, "permissions", "Standard encryption, opens without a password"
        )
    return None


_REACH_MAX_BYTES = 256 * (1 << 20)


def _handler_object_referenced(path: Path, sig: bytes) -> bool | None:
    """Whether the PDF object whose body carries the handler signature is
    reachable from an indirect reference (issue #71). False: no
    ``N 0 R`` pointer to it exists anywhere -- the dict is the inert
    corpse of a past decryption or heal, and the verdict may say so.
    True: something still points at it. None: the signature lives
    outside any ``N 0 obj`` body (a stream's payload, a stray string), or
    the file is too big to scan -- the conservative answer that keeps the
    residue verdict. The proof is byte-level: a reference compressed
    inside an object stream is invisible here, so this can only downgrade
    a corpse the raw bytes prove unreferenced, never wave through a live
    one (a live lock still short-circuits on the trailer /Encrypt read
    before this runs)."""
    try:
        if path.stat().st_size > _REACH_MAX_BYTES:
            return None
        raw = path.read_bytes()
    except OSError:
        return None
    nums: list[bytes] = []
    for sm in re.finditer(re.escape(sig), raw):
        head = raw.rfind(b" 0 obj", 0, sm.start())
        if head == -1:
            continue
        i = head - 1
        while i >= 0 and raw[i : i + 1].isdigit():
            i -= 1
        num = raw[i + 1 : head]
        if not num or num in nums:
            continue
        body_end = raw.find(b"endobj", head, head + (1 << 20))
        if body_end == -1 or sm.start() > body_end:
            # The signature sits past this object's end (a later object
            # or the trailer): not this object's body.
            continue
        nums.append(num)
    if not nums:
        return None
    for num in nums:
        if re.search(rb"(?<!\d)" + re.escape(num) + rb"\s+0\s+R", raw):
            return True
    return False


def classify_pdf(path: Path) -> Verdict:
    sig = _scan_pdf_signatures(path)
    if sig is not None:
        name = sig.decode("ascii", "replace")
        handler = {
            "EBX_HANDLER": "Adobe ADEPT",
            "ns.adobe.com/adept": "Adobe ADEPT",
            "FOPN_foweb": "FileOpen",
            "FOPN_fLock": "FileOpen",
        }.get(name, name)
        # A live encryption dictionary is referenced from the trailer: an
        # encrypted PDF always carries /Encrypt there (that is how a reader
        # finds the dict), so signature + /Encrypt is a lock. Issue #53's
        # live shape is the opposite: the trailer has zero /Encrypt
        # references and only the dict survives in the xref space -- the
        # orphaned corpse of a past decryption (the Tea book, 2026-11-11).
        # qpdf --check calls it "not encrypted" and exiftool writes and
        # reads back fine, so it is not a lock and never quarantines; the
        # residue can still confuse a metadata writer (the 2026-09-17
        # z-library class choked exiftool on exactly this shape), so the
        # verdict names the one-shot heal instead of claiming CLEAN.
        if _pdf_has_encrypt_dict(path):
            return Verdict(DRM, handler, f"security handler signature {name!r}")
        refs = _handler_object_referenced(path, sig)
        if refs is False:
            # Issue #71's post-heal class (the 2026-11-24 wave): the
            # heal's rewrite dropped the lock and the trailer /Encrypt
            # with it, and the handler dict it left behind is now an
            # UNREFERENCED corpse -- zero `N 0 R` pointers from anywhere
            # in the file. The old verdict kept every healed file in
            # DRM_RESIDUE forever, sending each future phase 1 to re-heal
            # an already-healed file and giving the phase-3 watchlist a
            # permanent false entry. The report still names the leftover.
            return Verdict(
                CLEAN,
                handler,
                f"leftover handler {name!r} (unreferenced corpse of a past "
                "decryption or heal: no lock, nothing to do)",
            )
        return Verdict(
            DRM_RESIDUE,
            handler,
            f"orphaned security handler {name!r} (no /Encrypt in trailer: "
            "already decrypted). Heal: qpdf --replace-input drops the "
            "orphan; verify the page count is preserved.",
        )
    verdict = _qpdf_classify_standard(path)
    if verdict is not None:
        return verdict
    # qpdf unavailable (or unable to parse the file): fall back to a trailer
    # /Encrypt check so we don't claim clean on a standard-encrypted file we
    # couldn't classify.
    if _pdf_has_encrypt_dict(path):
        return Verdict(
            UNVERIFIED,
            "encrypted-unclassified",
            "/Encrypt present; qpdf could not confirm that the PDF opens without a password",
        )
    return Verdict(CLEAN)


def _pdf_has_encrypt_dict(path: Path) -> bool:
    """Cheap check for a trailer /Encrypt reference at the xref the file
    actually ends on (issue #56).

    The previous check was a whole-tail substring over the last 64 KiB,
    and an INCREMENTALLY-decrypted file defeats it: the decryption
    appended a small update (new xref, new trailer without /Encrypt), so
    the OLD trailer -- which still carries /Encrypt -- sits mid-file
    inside the window and the decrypted file read as a live lock. The
    anchored read parses the file's LAST ``startxref``, reads the window
    AT that offset, and judges /Encrypt membership in the dict that
    lives there: the classic shape's ``trailer`` dict, or the xref
    stream object's own dict when no ``trailer`` keyword exists. Any
    unparseable shape (no startxref, garbage offset, offset outside the
    file, no dict found) falls back to the whole-tail substring, the
    answer the pre-#56 code always gave, so a damaged file never
    classifies differently than it did before."""
    try:
        with path.open("rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - (64 << 10)))
            tail = f.read()
    except OSError:
        return False
    verdict = _encrypt_at_live_trailer(path, size, tail)
    if verdict is not None:
        return verdict
    return b"/Encrypt" in tail


def _encrypt_at_live_trailer(path: Path, size: int, tail: bytes) -> bool | None:
    """/Encrypt at the dict the last ``startxref`` names: True, False, or
    None when the shape defeats the parse (the caller falls back to the
    whole-tail substring)."""
    idx = tail.rfind(b"startxref")
    if idx < 0:
        return None
    m = re.match(rb"\s*(\d+)", tail[idx + len(b"startxref") :])
    if not m:
        return None
    try:
        offset = int(m.group(1))
    except ValueError:
        return None
    if not 0 <= offset < size:
        return None
    try:
        with path.open("rb") as f:
            f.seek(offset)
            window = f.read(64 << 10)
    except OSError:
        return None
    # Classic shape: the xref table is followed by the trailer dict.
    # Xref-stream shape: no ``trailer`` keyword exists; the dict belongs
    # to the stream object whose header sits at the offset.
    for marker in (b"trailer", b"obj"):
        pos = window.find(marker)
        if pos >= 0:
            span = _first_dict_span(window[pos + len(marker) :])
            if span:
                return b"/Encrypt" in span
    return None


def _first_dict_span(data: bytes) -> bytes:
    """The first balanced ``<< ... >>`` dictionary span (nested dicts
    tracked), or b"" when the data carries none."""
    start = data.find(b"<<")
    if start < 0:
        return b""
    depth = 0
    i = start
    while i + 1 < len(data):
        pair = data[i : i + 2]
        if pair == b"<<":
            depth += 1
            i += 2
        elif pair == b">>":
            depth -= 1
            i += 2
            if depth == 0:
                return data[start:i]
        else:
            i += 1
    return b""


# --------------------------------------------------------------------------- #
# Kindle (MOBI / AZW3 / AZW / PRC) - PalmDB container
# --------------------------------------------------------------------------- #
def classify_mobi(path: Path) -> Verdict:
    try:
        with path.open("rb") as f:
            header = f.read(78)
            if len(header) < 78:
                return Verdict(ERROR, "unreadable", "truncated PalmDB header")
            (num_records,) = struct.unpack(">H", header[76:78])
            if num_records < 1:
                return Verdict(ERROR, "unreadable", "no PalmDB records")
            # First record-info entry (8 bytes) starts at offset 78; its first
            # uint32 is the byte offset of record 0.
            entry = f.read(8)
            if len(entry) < 4:
                return Verdict(ERROR, "unreadable", "truncated record list")
            (rec0_off,) = struct.unpack(">I", entry[:4])
            f.seek(rec0_off)
            rec0 = f.read(16)
            if len(rec0) < 14:
                return Verdict(ERROR, "unreadable", "truncated record 0")
            (enc_type,) = struct.unpack(">H", rec0[12:14])
    except OSError as e:
        return Verdict(ERROR, "unreadable", str(e))
    if enc_type == 0:
        return Verdict(CLEAN)
    if enc_type == 1:
        return Verdict(DRM, "Mobipocket", "legacy Mobipocket encryption (type 1)")
    if enc_type == 2:
        return Verdict(DRM, "Mobipocket", "Mobipocket DRM (type 2)")
    return Verdict(DRM, "Mobipocket", f"unknown encryption type {enc_type}")


# --------------------------------------------------------------------------- #
# Dispatch
# --------------------------------------------------------------------------- #
def classify_file(path: Path) -> Verdict:
    ext = path.suffix.lower()
    if ext == ".epub":
        return classify_epub(path)
    if ext == ".pdf":
        return classify_pdf(path)
    if ext in (".azw3", ".mobi", ".azw", ".prc"):
        return classify_mobi(path)
    if ext == ".djvu":
        return Verdict(NA, "djvu", "DJVU has no DRM scheme")
    return Verdict(NA, "unsupported", f"no DRM check for {ext}")


# --------------------------------------------------------------------------- #
# Reporting
# --------------------------------------------------------------------------- #
def _color(status: str) -> str:
    return {
        DRM: RED,
        ERROR: RED,
        UNVERIFIED: RED,
        DRM_RESIDUE: YELLOW,
        BENIGN: YELLOW,
        CLEAN: GREEN,
        NA: GREEN,
    }.get(status, "")


def _print_row(label: str, verdict: Verdict) -> None:
    c = _color(verdict.status)
    kind = (
        f" [{verdict.kind}]"
        if verdict.kind
        and verdict.status in (DRM, DRM_RESIDUE, BENIGN, ERROR, UNVERIFIED)
        # The issue-#71 downgrade: a CLEAN row that names its leftover
        # handler keeps the note visible in text mode too.
        or (verdict.kind and verdict.status == CLEAN)
        else ""
    )
    status_cell = ui.color(f"{verdict.status:<12}", c) if c else f"{verdict.status:<12}"
    ui.tqdm.write(f"  {status_cell}{kind} {label}")
    if verdict.detail and (
        verdict.status in (DRM, DRM_RESIDUE, ERROR, UNVERIFIED)
        or (verdict.status == CLEAN and verdict.kind)
    ):
        ui.tqdm.write(f"      {verdict.detail}")


def _summary(drm, residue, benign, errors, scanned) -> int:
    print()
    if drm or residue or errors:
        print(
            f"{ui.color('FOUND', RED + BOLD)}: {drm} DRM-locked file(s), "
            f"{residue} DRM-residue file(s) (already decrypted; heal before "
            f"stamping), {errors} scan error(s); {benign} benign-encrypted, "
            f"{scanned} scanned."
        )
        return 1
    note = f" ({benign} benign font/permission encryption)" if benign else ""
    print(f"{ui.color('CLEAN', GREEN + BOLD)}: no DRM in {scanned} file(s){note}.")
    return 0


def _write_csv(csv_path: Path, rows: list[tuple], db_path: Path | None = None) -> None:
    with open_output(str(csv_path), str(db_path) if db_path else None) as (fh, _):
        w = csv.writer(fh)
        w.writerow(("id", "status", "kind", "detail", "path"))
        for bid, status, kind, detail, p in rows:
            w.writerow((bid, status, kind, detail, p))


# --------------------------------------------------------------------------- #
# Modes
# --------------------------------------------------------------------------- #
def run_directory(
    directory: Path, csv_path: Path | None, db_path: Path | None = None
) -> int:
    if csv_path:
        report_db_path(str(csv_path), db_path)
    if not directory.is_dir():
        print(ui.error(f"{directory} is not a directory."))
        return 2
    files = sorted(
        p
        for p in directory.rglob("*")
        if p.suffix.lower() in SUPPORTED_EXT and p.is_file()
    )
    if not files:
        print(ui.warn(f"No ebook files found under {directory}"))
        return 2
    print(ui.info(f"Scanning {len(files)} file(s) in {directory} for DRM\n"))
    drm = residue = benign = errors = scanned = 0
    csv_rows = []
    for path in ui.tqdm(files, desc=ui.info("Scanning files")):
        verdict = classify_file(path)
        # N/A rows still reach the CSV: dropping them left the runner
        # recording "unscanned" for a format that WAS judged (the DJVU
        # box, 2026-09-17). They stay out of the counters and the print.
        csv_rows.append(("", verdict.status, verdict.kind, verdict.detail, str(path)))
        if verdict.status == NA:
            continue
        scanned += 1
        if verdict.status == DRM:
            drm += 1
        elif verdict.status == DRM_RESIDUE:
            residue += 1
        elif verdict.status == BENIGN:
            benign += 1
        elif verdict.status in (ERROR, UNVERIFIED):
            errors += 1
        if verdict.status in (DRM, DRM_RESIDUE, BENIGN, ERROR, UNVERIFIED) or (
            verdict.status == CLEAN and verdict.kind
        ):
            _print_row(path.name, verdict)
    if csv_path:
        _write_csv(csv_path, csv_rows, db_path)
        print(f"\nWrote {csv_path}")
    return _summary(drm, residue, benign, errors, scanned)


def _catalogue_refusal(
    root: Path, book_path: object, name: object, fmt: object
) -> str | None:
    """Why a catalogue row may not be read from disk (#529), or None. The
    raw join trusted ``books.path`` and ``data.name``, so an absolute or
    ``..`` spelling read files outside the library. Same component check
    the catalogue reader applies (``is_safe_book_path`` and
    ``is_safe_file_name``), plus a realpath containment that also catches
    a symlinked book directory pointing out of the tree."""
    if not is_safe_book_path(book_path):
        return f"unsafe catalogued book path {book_path!r}"
    if not is_safe_file_name(name):
        return f"unsafe catalogued file name {name!r}"
    if not (isinstance(fmt, str) and fmt.strip()):
        return f"unusable catalogued format {fmt!r}"
    joined = root / str(book_path) / f"{name}.{str(fmt).lower()}"
    if not Path(os.path.realpath(joined)).is_relative_to(root):
        return "resolves outside the library"
    return None


def _refused_row_path(
    library_root: Path, book_path: object, name: object, fmt: object
) -> str:
    """The display path for a refused row, joined from the raw spellings:
    evidence about a row the guard just refused, so it can never crash
    on the NULLs the guard exists to surface."""
    if isinstance(fmt, str) and fmt.strip():
        tail = f"{name}.{fmt.lower()}"
    else:
        tail = str(name)
    return "/".join(str(p) for p in (library_root, book_path, tail))


def run_library(csv_path: Path | None, path: str | None = None) -> int:
    db_path = resolve_db_path(path)
    if db_path is None:
        print(ui.error(f"no metadata.db found at {path or 'the current directory'}."))
        return 2
    if csv_path:
        report_db_path(str(csv_path), db_path)
    library_root = db_path.parent
    resolved_root = Path(os.path.realpath(library_root))
    try:
        db = CalibreDB(str(db_path))
    except (OSError, sqlite3.Error) as e:
        print(ui.error(f"cannot open {db_path}: {e}"))
        return 2
    try:
        rows = db.conn.execute(
            "SELECT b.id, b.title, b.path, d.name, d.format FROM data d "
            "JOIN books b ON b.id = d.book ORDER BY b.id"
        ).fetchall()
    finally:
        db.close()

    print(ui.info(f"Scanning {len(rows)} file(s) across the library for DRM\n"))
    drm = residue = benign = errors = scanned = 0
    csv_rows = []
    for book_id, title, path, name, fmt in ui.tqdm(
        rows, desc=ui.info("Scanning library")
    ):
        # A damaged or hostile catalogue row is reported, never followed
        # (#529): the refusal check runs before the file is even
        # stat'ed, let alone opened.
        reason = _catalogue_refusal(resolved_root, path, name, fmt)
        if reason:
            errors += 1
            v = Verdict(ERROR, "unsafe", reason)
            _print_row(f"#{book_id} {title}", v)
            csv_rows.append(
                (
                    book_id,
                    v.status,
                    v.kind,
                    v.detail,
                    _refused_row_path(library_root, path, name, fmt),
                )
            )
            continue
        full = library_root / path / f"{name}.{fmt.lower()}"
        if not full.is_file():
            errors += 1
            v = Verdict(ERROR, "missing", "file not found")
            _print_row(f"#{book_id} {title}", v)
            csv_rows.append((book_id, v.status, v.kind, v.detail, str(full)))
            continue
        verdict = classify_file(full)
        csv_rows.append(
            (book_id, verdict.status, verdict.kind, verdict.detail, str(full))
        )
        if verdict.status == NA:
            continue
        scanned += 1
        if verdict.status == DRM:
            drm += 1
        elif verdict.status == DRM_RESIDUE:
            residue += 1
        elif verdict.status == BENIGN:
            benign += 1
        elif verdict.status in (ERROR, UNVERIFIED):
            errors += 1
        if verdict.status in (DRM, DRM_RESIDUE, BENIGN, ERROR, UNVERIFIED) or (
            verdict.status == CLEAN and verdict.kind
        ):
            _print_row(f"#{book_id} [{fmt}] {title}", verdict)
    if csv_path:
        _write_csv(csv_path, csv_rows, db_path)
        print(f"\nWrote {csv_path}")
    return _summary(drm, residue, benign, errors, scanned)


def build_parser(*, add_help=True, prog="cquarry audit drm"):
    parser = argparse.ArgumentParser(
        add_help=add_help,
        prog=prog,
        allow_abbrev=False,
        description="Scan ebook files (EPUB/PDF/MOBI/AZW3) for DRM, clearing "
        "benign font obfuscation and permission flags.",
    )
    parser.add_argument(
        "directory",
        nargs="?",
        help="scan loose files under this directory instead of the library",
    )
    parser.add_argument(
        "--csv",
        metavar="PATH",
        help="also write a CSV audit (id,status,kind,detail,path)",
    )
    parser.add_argument(
        "--db", default=argparse.SUPPRESS, help="library directory or metadata.db"
    )
    return parser


def main(argv=None) -> int:
    return invoke(execute, build_parser().parse_args(argv))


def execute(args) -> int:
    ui.print_header("cquarry audit drm")
    csv_path = Path(args.csv).expanduser() if args.csv else None
    if args.directory:
        return run_directory(
            Path(args.directory).expanduser(),
            csv_path,
            resolve_db_path(getattr(args, "db", None)),
        )
    return run_library(csv_path, getattr(args, "db", None))


if __name__ == "__main__":
    sys.exit(main())
