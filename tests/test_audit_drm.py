"""Tests for audit_drm.py's per-format DRM classification.

The script is standalone (not part of the cquarry package), so it is loaded by
path the same way test_scripts.py loads its siblings. Fixtures are built in a
temp dir with stdlib only: zip archives for EPUB, raw bytes for PDF, and a
hand-assembled PalmDB container for MOBI. The qpdf-backed Standard-encryption
branch is exercised against faked subprocess results (qpdf itself is never
invoked); every other case here is decided by the pure-Python logic.
"""

import contextlib
import io
import pathlib
import sqlite3
import struct
import tempfile
import unittest
import zipfile
from unittest import mock

from _fixtures import build_library

from cquarry_cli.intake import audit_drm as drm


# --------------------------------------------------------------------------- #
# fixture builders
# --------------------------------------------------------------------------- #
def _epub(tmp, name, extra_files):
    """Minimal EPUB whose encryption declarations can be checked against its OPF."""
    p = pathlib.Path(tmp) / name
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr(
            "META-INF/container.xml",
            '<container><rootfiles><rootfile full-path="content.opf"/></rootfiles></container>',
        )
        z.writestr("OEBPS/ch1.xhtml", b"content fixture")
        z.writestr(
            "content.opf",
            "<package><manifest>"
            '<item id="a" href="OEBPS/fonts/body.otf" media-type="font/otf"/>'
            '<item id="b" href="fonts/x.ttf" media-type="font/ttf"/>'
            '<item id="c" href="fonts/00002.dat" media-type="application/vnd.ms-opentype"/>'
            '<item id="d" href="fonts/space%20name" media-type="font/woff2"/>'
            '<item id="ch" href="OEBPS/ch1.xhtml" media-type="application/xhtml+xml"/>'
            "</manifest></package>",
        )
        z.writestr("OEBPS/fonts/body.otf", b"font fixture")
        z.writestr("fonts/x.ttf", b"font fixture")
        z.writestr("fonts/00002.dat", b"font fixture")
        z.writestr("fonts/space name", b"font fixture")
        for entry, data in extra_files.items():
            z.writestr(entry, data)
    return p


def _enc_xml(algorithm, uri):
    return (
        '<?xml version="1.0"?>'
        '<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<EncryptedData xmlns="http://www.w3.org/2001/04/xmlenc#">'
        f'<EncryptionMethod Algorithm="{algorithm}"/>'
        f'<CipherData><CipherReference URI="{uri}"/></CipherData>'
        "</EncryptedData></encryption>"
    )


def _palmdb(tmp, name, enc_type):
    """A 1-record PalmDB whose record 0 carries the given encryption type."""
    p = pathlib.Path(tmp) / name
    header = bytearray(78)
    header[60:64] = b"BOOK"
    header[64:68] = b"MOBI"
    struct.pack_into(">H", header, 76, 1)  # one record
    rec0_off = 78 + 8  # after the single record-info entry
    rec_info = struct.pack(">I", rec0_off) + struct.pack(">I", 0)
    rec0 = bytearray(16)
    struct.pack_into(">H", rec0, 0, 2)  # PalmDOC compression
    struct.pack_into(">H", rec0, 12, enc_type)  # encryption type
    p.write_bytes(bytes(header) + rec_info + bytes(rec0))
    return p


class EpubTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_clean_epub(self):
        p = _epub(self.tmp, "clean.epub", {})
        self.assertEqual(drm.classify_epub(p).status, drm.CLEAN)

    def test_font_obfuscation_is_benign(self):
        enc = _enc_xml("http://www.idpf.org/2008/embedding", "OEBPS/fonts/body.otf")
        p = _epub(self.tmp, "fonts.epub", {"META-INF/encryption.xml": enc})
        v = drm.classify_epub(p)
        self.assertEqual(v.status, drm.BENIGN)
        self.assertIn("font", v.kind)

    def test_adobe_font_algo_also_benign(self):
        enc = _enc_xml("http://ns.adobe.com/pdf/enc#RC", "fonts/x.ttf")
        p = _epub(self.tmp, "afont.epub", {"META-INF/encryption.xml": enc})
        self.assertEqual(drm.classify_epub(p).status, drm.BENIGN)

    def test_encrypted_content_is_drm(self):
        enc = _enc_xml("http://www.w3.org/2001/04/xmlenc#aes128-cbc", "OEBPS/ch1.xhtml")
        p = _epub(self.tmp, "drm.epub", {"META-INF/encryption.xml": enc})
        v = drm.classify_epub(p)
        self.assertEqual(v.status, drm.DRM)

    def test_dat_named_fonts_are_benign(self):
        # the Columbine case: Adobe #RC obfuscation of fonts/00002.dat, fonts
        # named with no font extension. Benign, must not read as content DRM.
        enc = _enc_xml("http://ns.adobe.com/pdf/enc#RC", "fonts/00002.dat")
        p = _epub(self.tmp, "datfonts.epub", {"META-INF/encryption.xml": enc})
        self.assertEqual(drm.classify_epub(p).status, drm.BENIGN)

    def test_aes_on_content_without_voucher_is_drm(self):
        # a real cipher on a content document, not a font: DRM.
        enc = _enc_xml("http://www.w3.org/2001/04/xmlenc#aes256-cbc", "OEBPS/ch1.xhtml")
        p = _epub(self.tmp, "aes.epub", {"META-INF/encryption.xml": enc})
        self.assertEqual(drm.classify_epub(p).status, drm.DRM)

    def test_residual_rights_marker_without_encryption_is_benign(self):
        # an ADEPT rights token left in an archive whose content is not
        # encrypted: the book was freed, reads and embeds fine. Not DRM.
        p = _epub(self.tmp, "adept-residual.epub", {"META-INF/rights.xml": "<adept/>"})
        v = drm.classify_epub(p)
        self.assertEqual(v.status, drm.BENIGN)
        self.assertEqual(v.kind, "residual DRM marker")

    def test_residual_sinf_marker_without_encryption_is_benign(self):
        # the Helsreach case: a FairPlay sinf with no encryption.xml, content
        # plain readable XHTML. Residual marker, not a lock.
        p = _epub(self.tmp, "fairplay-residual.epub", {"META-INF/sinf.xml": "<sinf/>"})
        self.assertEqual(drm.classify_epub(p).status, drm.BENIGN)

    def test_adept_with_encrypted_content_is_drm(self):
        enc = _enc_xml("http://www.w3.org/2001/04/xmlenc#aes128-cbc", "OEBPS/ch1.xhtml")
        p = _epub(
            self.tmp,
            "adept.epub",
            {"META-INF/rights.xml": "<adept/>", "META-INF/encryption.xml": enc},
        )
        v = drm.classify_epub(p)
        self.assertEqual(v.status, drm.DRM)
        self.assertEqual(v.kind, "Adobe ADEPT")

    def test_fairplay_with_encrypted_content_is_drm(self):
        enc = _enc_xml("http://www.w3.org/2001/04/xmlenc#aes256-cbc", "OEBPS/ch1.xhtml")
        p = _epub(
            self.tmp,
            "fairplay.epub",
            {"META-INF/sinf.xml": "<sinf/>", "META-INF/encryption.xml": enc},
        )
        v = drm.classify_epub(p)
        self.assertEqual(v.status, drm.DRM)
        self.assertEqual(v.kind, "Apple FairPlay")

    def test_unparseable_encryption_xml_needs_review(self):
        p = _epub(
            self.tmp, "broken.epub", {"META-INF/encryption.xml": "<broken ch1.xhtml"}
        )
        self.assertEqual(drm.classify_epub(p).status, drm.UNVERIFIED)

    def test_inconsistent_font_declarations_require_review(self):
        for algorithm, uri, reason in (
            (
                "http://www.idpf.org/2008/embedding",
                "OEBPS/ch1.xhtml",
                "no matching font",
            ),
            ("http://example.invalid/other", "fonts/x.ttf", "unknown encryption"),
            (
                "http://www.idpf.org/2008/embedding",
                "fonts/missing.ttf",
                "missing or empty",
            ),
        ):
            with self.subTest(algorithm=algorithm, uri=uri):
                p = _epub(
                    self.tmp,
                    "invalid.epub",
                    {
                        "META-INF/encryption.xml": _enc_xml(algorithm, uri),
                        "META-INF/rights.xml": "<rights/>",
                    },
                )
                result = drm.classify_epub(p)
                self.assertEqual(result.status, drm.UNVERIFIED)
                self.assertIn(reason, result.detail)

    def test_mixed_font_and_content_encryption_is_drm(self):
        xml = _enc_xml("http://www.idpf.org/2008/embedding", "fonts/x.ttf")
        content = _enc_xml(
            "http://www.w3.org/2001/04/xmlenc#aes128-cbc", "OEBPS/ch1.xhtml"
        )
        encrypted_record = content[
            content.index("<EncryptedData") : content.index("</encryption>")
        ]
        mixed = xml.replace("</encryption>", encrypted_record + "</encryption>")
        p = _epub(self.tmp, "mixed.epub", {"META-INF/encryption.xml": mixed})
        result = drm.classify_epub(p)
        self.assertEqual(result.status, drm.DRM)
        self.assertIn("1 encrypted resource", result.detail)

    def test_zip_encryption_indicator_is_reported(self):
        p = _epub(self.tmp, "encrypted-member.epub", {})
        raw = bytearray(p.read_bytes())
        entry_header = raw.index(b"PK\x01\x02")
        raw[entry_header + 8] |= 1
        p.write_bytes(raw)
        result = drm.classify_epub(p)
        self.assertEqual((result.status, result.kind), (drm.DRM, "ZIP encryption"))

    def test_percent_encoded_extensionless_font_resolves_to_zip_member(self):
        p = _epub(
            self.tmp,
            "space.epub",
            {
                "META-INF/encryption.xml": _enc_xml(
                    "http://www.idpf.org/2008/embedding", "fonts/space%20name"
                ),
            },
        )
        result = drm.classify_epub(p)
        self.assertEqual(result.status, drm.BENIGN)
        self.assertIn("1 declared font resource", result.detail)


class PdfTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def _pdf(self, name, body):
        p = pathlib.Path(self.tmp) / name
        p.write_bytes(body)
        return p

    def test_ebx_handler_with_encrypt_dict_is_drm(self):
        # A live lock: the handler dict is referenced from the trailer
        # (/Encrypt, which is how a reader finds it). Signature + trailer
        # reference = DRM.
        p = self._pdf(
            "adept.pdf",
            b"%PDF-1.6\n/Filter /EBX_HANDLER\ntrailer<< /Encrypt 5 0 R >>\n%%EOF",
        )
        v = drm.classify_pdf(p)
        self.assertEqual(v.status, drm.DRM)
        self.assertEqual(v.kind, "Adobe ADEPT")

    def _incrementally_decrypted(
        self, name="incr.pdf", encrypt_old=True, encrypt_new=False
    ):
        """The issue-#56 fixture: an encrypted-shape body (handler dict +
        trailer WITH /Encrypt) followed by a small appended update (new
        object, new xref, its own trailer, last startxref naming the
        NEW xref). pypdf-style script decryptors append like this;
        qpdf rewrites fully and is unaffected. The old trailer sits
        mid-file, inside any tail window; the NEW trailer's /Encrypt is
        what a live lock's reader would find."""
        part1 = (
            b"%PDF-1.6\n"
            b"5 0 obj<< /Filter /EBX_HANDLER /V 2 >>endobj\n"
            b"4 0 obj<< /Type /Catalog >>endobj\n"
        )
        xref1_off = len(part1)
        old_encrypt = b" /Encrypt 5 0 R" if encrypt_old else b""
        part2 = (
            b"xref\n0 5\n0000000000 65535 f \n"
            b"trailer<< /Size 5 /Root 4 0 R%s >>\n"
            % old_encrypt
            + b"startxref\n%d\n%%%%EOF\n" % xref1_off
        )
        part3 = b"6 0 obj<< /Type /Catalog >>endobj\n"
        xref2_off = len(part1) + len(part2) + len(part3)
        new_encrypt = b" /Encrypt 5 0 R" if encrypt_new else b""
        part4 = (
            b"xref\n0 6\n0000000000 65535 f \n"
            b"trailer<< /Size 6 /Root 6 0 R%s >>\n"
            % new_encrypt
            + b"startxref\n%d\n%%%%EOF\n" % xref2_off
        )
        return self._pdf(name, part1 + part2 + part3 + part4)

    def test_incrementally_decrypted_file_is_residue(self):
        # Issue #56's live shape: the file was decrypted by an appended
        # incremental update, so the OLD /Encrypt trailer survives
        # mid-file. The whole-tail window (the pre-#56 check) read the
        # stale reference and quarantined a healable file as a live
        # lock; the anchored read judges the dict the LAST startxref
        # names, which carries no /Encrypt, so the verdict is the
        # residue heal.
        p = self._incrementally_decrypted()
        v = drm.classify_pdf(p)
        self.assertEqual(v.status, drm.DRM_RESIDUE)
        self.assertFalse(v.is_drm)

    def test_appended_update_on_a_live_lock_stays_drm(self):
        # The conservative direction must not move: a real
        # encryption-aware writer keeps /Encrypt in the appended
        # update's own trailer (a reader finds the dict only from the
        # live trailer), and the anchored read still says DRM.
        p = self._incrementally_decrypted(encrypt_new=True, name="live.pdf")
        v = drm.classify_pdf(p)
        self.assertEqual(v.status, drm.DRM)

    def test_xref_stream_encrypt_is_drm(self):
        # The modern shape: no ``trailer`` keyword anywhere; the
        # encryption reference rides the xref STREAM object's own dict,
        # which is what the anchored read finds when ``trailer``
        # misses.
        body = (
            b"%PDF-1.7\n"
            b"5 0 obj<< /Filter /EBX_HANDLER >>endobj\n"
            b"4 0 obj<< /Type /Catalog >>endobj\n"
            b"7 0 obj<< /Type /XRef /Size 8 /Root 4 0 R /Encrypt 5 0 R"
            b" /W [1 1 1] /Length 12>>stream\n0000000000ff\n"
            b"endstream\nendobj\nstartxref\n118\n%%EOF\n"
        )
        # Point startxref at the real "7 0 obj" offset.
        off = body.index(b"7 0 obj")
        body = body.replace(b"startxref\n118", b"startxref\n%d" % off)
        p = self._pdf("xrefstream.pdf", body)
        v = drm.classify_pdf(p)
        self.assertEqual(v.status, drm.DRM)

    def test_xref_stream_decrypted_unreferenced_corpse_is_clean(self):
        # The same shape after a pypdf-style full decrypt: the handler
        # dict survives wrapped as a real object, the live xref stream's
        # dict carries no /Encrypt -- and (issue #71) no reference
        # reaches the dict, so the corpse is inert and the verdict is
        # CLEAN with the leftover named. The pre-#71 verdict here was
        # DRM_RESIDUE, which re-flagged every healed file forever.
        body = (
            b"%PDF-1.7\n"
            b"5 0 obj<< /Filter /EBX_HANDLER >>endobj\n"
            b"4 0 obj<< /Type /Catalog >>endobj\n"
            b"7 0 obj<< /Type /XRef /Size 8 /Root 4 0 R"
            b" /W [1 1 1] /Length 12>>stream\n0000000000ff\n"
            b"endstream\nendobj\nstartxref\n118\n%%EOF\n"
        )
        off = body.index(b"7 0 obj")
        body = body.replace(b"startxref\n118", b"startxref\n%d" % off)
        p = self._pdf("xrefstream2.pdf", body)
        v = drm.classify_pdf(p)
        self.assertEqual(v.status, drm.CLEAN)
        self.assertEqual(v.kind, "Adobe ADEPT")
        self.assertIn("unreferenced", v.detail)

    def test_damaged_startxref_falls_back_to_the_window(self):
        # A garbage startxref (offset outside the file) defeats the
        # anchored parse by contract: the whole-tail substring answers,
        # exactly what the pre-#56 code always said, so a damaged file
        # never changes class.
        p = self._pdf(
            "damaged.pdf",
            b"%PDF-1.6\n/Filter /EBX_HANDLER\ntrailer<< /Encrypt 5 0 R >>\n"
            b"startxref\n99999999\n%%EOF",
        )
        v = drm.classify_pdf(p)
        self.assertEqual(v.status, drm.DRM)

    def test_orphaned_adept_dict_is_residue(self):
        # Issue #53's live shape (the Tea book, 2026-11-11): a complete
        # ADEPT encryption dictionary survives in the xref space but the
        # trailer has zero /Encrypt references -- the file was already
        # decrypted and only the corpse remains. qpdf --check says "not
        # encrypted" and exiftool writes and reads back fine, so it is not
        # a lock and never quarantines; the verdict names the one-shot
        # heal because the residue can still confuse a metadata writer.
        p = self._pdf("tea.pdf", b"%PDF-1.6\n/Filter /EBX_HANDLER\n%%EOF")
        v = drm.classify_pdf(p)
        self.assertEqual(v.status, drm.DRM_RESIDUE)
        self.assertEqual(v.kind, "Adobe ADEPT")
        self.assertIn("no /Encrypt", v.detail)
        self.assertIn("qpdf --replace-input", v.detail)

    def test_residue_is_not_a_drm_verdict(self):
        p = self._pdf("tea.pdf", b"%PDF-1.6\n/Filter /EBX_HANDLER\n%%EOF")
        self.assertFalse(drm.classify_pdf(p).is_drm)

    def test_orphaned_fileopen_dict_is_residue(self):
        # Every third-party handler shares the rule: a signature without a
        # trailer /Encrypt reference is residue of a past decryption, not
        # a lock.
        p = self._pdf("fo.pdf", b"%PDF-1.6\n/Filter /FOPN_foweb\n%%EOF")
        v = drm.classify_pdf(p)
        self.assertEqual(v.status, drm.DRM_RESIDUE)
        self.assertEqual(v.kind, "FileOpen")

    def test_signature_across_chunk_boundary(self):
        # straddle the 1 MiB streaming boundary to exercise the tail
        # overlap; the verdict is residue because the trailer carries no
        # /Encrypt, but finding the far-away signature is what the test
        # pins.
        sig = b"EBX_HANDLER"
        pad = (1 << 20) - 5
        body = b"%PDF-1.6\n" + b"\x00" * pad + sig + b"\n%%EOF"
        p = self._pdf("straddle.pdf", body)
        self.assertEqual(drm.classify_pdf(p).status, drm.DRM_RESIDUE)

    def test_clean_pdf_no_signature_no_encrypt(self):
        # no DRM handler and no /Encrypt: clean regardless of qpdf availability.
        p = self._pdf("clean.pdf", b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF")
        self.assertEqual(drm.classify_pdf(p).status, drm.CLEAN)

    def test_unreferenced_handler_object_downgrades_to_clean(self):
        # Issue #71's post-heal class (the 2026-11-24 wave's Beyond the
        # North Wind and Pok Pok Noodles): the heal's rewrite dropped the
        # lock and the trailer /Encrypt with it, but the orphaned handler
        # dict -- a real `N 0 obj` body -- survived with ZERO references
        # from anywhere in the file. The old verdict kept every healed
        # file in DRM_RESIDUE forever, sending each future phase 1 to
        # re-heal an already-healed file and giving the phase-3 watchlist
        # a permanent false entry. An unreferenced corpse is inert: the
        # verdict is CLEAN and names the leftover.
        body = (
            b"%PDF-1.6\n"
            b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
            b"2824 0 obj<</ADEPT_ID(urn:uuid:x)/EBX_HANDLER(urn:uuid:y)>>endobj\n"
            b"trailer<</Size 3/Root 1 0 R>>\n%%EOF"
        )
        p = self._pdf("healed.pdf", body)
        v = drm.classify_pdf(p)
        self.assertEqual(v.status, drm.CLEAN)
        self.assertEqual(v.kind, "Adobe ADEPT")
        self.assertIn("unreferenced", v.detail)

    def test_referenced_handler_object_stays_residue(self):
        # A handler dict another object still points at is NOT proven
        # inert: the residue verdict and its heal advice stay. The bare
        # signature shapes (no `N 0 obj` wrapper at all) keep the
        # conservative verdict too -- reachability can only downgrade a
        # corpse the file itself proves unreferenced.
        body = (
            b"%PDF-1.6\n"
            b"1 0 obj<</Type/Catalog/Pages 2 0 R/Metadata 2824 0 R>>endobj\n"
            b"2824 0 obj<</Filter/EBX_HANDLER>>endobj\n"
            b"trailer<</Size 3/Root 1 0 R>>\n%%EOF"
        )
        p = self._pdf("bound_corpse.pdf", body)
        v = drm.classify_pdf(p)
        self.assertEqual(v.status, drm.DRM_RESIDUE)
        self.assertIn("qpdf --replace-input", v.detail)

    def test_leftover_note_prints_in_text_mode(self):
        # Review finding on the #71 fix: the run gates upstream of
        # _print_row never passed a CLEAN verdict, so the downgrade's
        # leftover note was dead code in exactly the output a human
        # reads.
        import io
        from contextlib import redirect_stdout

        body = (
            b"%PDF-1.6\n"
            b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
            b"2824 0 obj<</ADEPT_ID(urn:uuid:x)/EBX_HANDLER(urn:uuid:y)>>endobj\n"
            b"trailer<</Size 3/Root 1 0 R>>\n%%EOF"
        )
        self._pdf("healed.pdf", body)
        buf = io.StringIO()
        with redirect_stdout(buf):
            drm.run_directory(pathlib.Path(self.tmp), None)
        self.assertIn("leftover handler", buf.getvalue())


class MobiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_clean_mobi(self):
        p = _palmdb(self.tmp, "clean.azw3", 0)
        self.assertEqual(drm.classify_mobi(p).status, drm.CLEAN)

    def test_mobipocket_drm(self):
        p = _palmdb(self.tmp, "drm.azw3", 2)
        v = drm.classify_mobi(p)
        self.assertEqual(v.status, drm.DRM)
        self.assertEqual(v.kind, "Mobipocket")

    def test_legacy_mobi_drm(self):
        p = _palmdb(self.tmp, "old.mobi", 1)
        self.assertEqual(drm.classify_mobi(p).status, drm.DRM)

    def test_truncated_is_error(self):
        p = pathlib.Path(self.tmp) / "trunc.mobi"
        p.write_bytes(b"too short")
        self.assertEqual(drm.classify_mobi(p).status, drm.ERROR)


class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_djvu_is_na(self):
        p = pathlib.Path(self.tmp) / "x.djvu"
        p.write_bytes(b"AT&TFORM")
        self.assertEqual(drm.classify_file(p).status, drm.NA)

    def test_dispatch_by_extension(self):
        p = _palmdb(self.tmp, "book.mobi", 0)
        self.assertEqual(drm.classify_file(p).status, drm.CLEAN)


class _FakeProc:
    def __init__(self, returncode, stderr=b""):
        self.returncode = returncode
        self.stderr = stderr


class QpdfStandardTests(unittest.TestCase):
    """The qpdf Standard-encryption branch, driven by faked subprocess exit
    codes; qpdf itself is never invoked."""

    def _classify(self, codes):
        seq = iter(codes)
        with (
            mock.patch.object(drm.shutil, "which", return_value="/usr/bin/qpdf"),
            mock.patch.object(
                drm.subprocess,
                "run",
                side_effect=lambda *a, **k: _FakeProc(next(seq)),
            ),
        ):
            return drm._qpdf_classify_standard(pathlib.Path("x.pdf"))

    def test_not_encrypted_is_clean(self):
        self.assertEqual(self._classify([2]).status, drm.CLEAN)

    def test_unparseable_defers_to_fallback(self):
        # Regression: exit 3 (not a pdf / qpdf error) used to read as CLEAN,
        # skipping the trailer /Encrypt fallback built for exactly this case.
        self.assertIsNone(self._classify([3]))

    def test_exit_two_with_a_qpdf_error_defers_to_fallback(self):
        with (
            mock.patch.object(drm.shutil, "which", return_value="/usr/bin/qpdf"),
            mock.patch.object(
                drm.subprocess, "run", return_value=_FakeProc(2, b"parse error")
            ),
        ):
            self.assertIsNone(drm._qpdf_classify_standard(pathlib.Path("x.pdf")))

    def test_password_locked_is_drm(self):
        self.assertEqual(self._classify([0, 0]).status, drm.DRM)

    def test_permission_flags_are_benign(self):
        self.assertEqual(self._classify([0, 3]).status, drm.BENIGN)

    def test_unparseable_with_encrypt_dict_is_not_clean(self):
        # End-to-end: qpdf can't parse the file, but the trailer holds
        # /Encrypt; classify_pdf must report it, not claim CLEAN.
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp) / "broken.pdf"
            p.write_bytes(
                b"%PDF-1.4\ngarbage\ntrailer\n<< /Encrypt 5 0 R >>\nstartxref\n%%EOF\n"
            )
            with (
                mock.patch.object(drm.shutil, "which", return_value="/usr/bin/qpdf"),
                mock.patch.object(
                    drm.subprocess, "run", side_effect=lambda *a, **k: _FakeProc(3)
                ),
            ):
                verdict = drm.classify_pdf(p)
        self.assertEqual(verdict.status, "UNVERIFIED")
        self.assertEqual(verdict.kind, "encrypted-unclassified")

    def test_missing_or_timed_out_qpdf_exits_one_and_reports_unverified(self):
        for qpdf in (None, "/test/qpdf"):
            with self.subTest(qpdf=qpdf), tempfile.TemporaryDirectory() as tmp:
                path = pathlib.Path(tmp)
                (path / "encrypted.pdf").write_bytes(
                    b"%PDF-1.4\ntrailer\n<< /Encrypt 5 0 R >>\nstartxref\n%%EOF\n"
                )
                csv_path = path / "drm.csv"
                with (
                    mock.patch.object(drm.shutil, "which", return_value=qpdf),
                    mock.patch.object(
                        drm.subprocess,
                        "run",
                        side_effect=drm.subprocess.TimeoutExpired(qpdf, 60),
                    ),
                ):
                    self.assertEqual(drm.main([str(path), "--csv", str(csv_path)]), 1)
                self.assertIn(
                    ",UNVERIFIED,encrypted-unclassified,", csv_path.read_text()
                )


class TestRunLibrary(unittest.TestCase):
    """#529: the library scan refuses a catalogue row that would leave
    the library instead of opening whatever it resolves to."""

    def setUp(self):
        self.root = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.library = self.root / "library"
        self.library.mkdir()
        self.db = str(self.library / "metadata.db")
        build_library(
            self.db,
            [
                {"book_id": 1, "title": "Safe", "formats": [("EPUB", "Safe", 7)]},
                {"book_id": 2, "title": "Absolute", "formats": [("EPUB", "Abs", 7)]},
                {"book_id": 3, "title": "Climber", "formats": [("EPUB", "Climb", 7)]},
                {"book_id": 4, "title": "Slasher", "formats": [("EPUB", "Slash", 7)]},
                {"book_id": 5, "title": "Linked", "formats": [("EPUB", "Link", 7)]},
            ],
        )
        # Book 1 is a real, safe book with a real (tiny) EPUB: the
        # positive control that still scans, cleanly.
        safe = self.library / "Safe" / "Safe (1)"
        safe.mkdir(parents=True)
        with zipfile.ZipFile(safe / "Safe.epub", "w") as z:
            z.writestr("mimetype", "application/epub+zip")
        con = sqlite3.connect(self.db)
        # An absolute books.path; the join once read /etc's twin directly.
        con.execute("UPDATE books SET path=? WHERE id=2", (str(self.root),))
        # A .. spelling that climbs out of the library.
        con.execute("UPDATE books SET path='../../outside' WHERE id=3")
        # A data.name carrying a separator.
        con.execute("UPDATE data SET name='../escape' WHERE book=4")
        con.commit()
        con.close()
        # A symlinked book directory pointing outside the tree: every
        # component is safe, so only the realpath containment sees it.
        outside = self.root / "outside" / "Linked (5)"
        outside.mkdir(parents=True)
        (outside / "Link.epub").write_bytes(b"outside bytes")
        (self.library / "Linked").symlink_to(self.root / "outside")
        con = sqlite3.connect(self.db)
        con.execute("UPDATE books SET path='Linked/Linked (5)' WHERE id=5")
        con.commit()
        con.close()

    def scan(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            drm.run_library(None, str(self.library))
        return out.getvalue()

    def test_the_safe_book_still_scans(self):
        # A clean verdict prints no row (only findings do), so the
        # positive control is the summary: book 1 was scanned, and only
        # the five unsafe rows errored.
        report = self.scan()
        self.assertNotIn("#1", report)
        self.assertIn("4 scan error(s); 0 benign-encrypted, 1 scanned", report)

    def test_an_absolute_book_path_is_refused(self):
        self.assertIn("unsafe catalogued book path", self.scan())

    def test_a_dotdot_book_path_is_refused(self):
        self.assertIn("unsafe catalogued book path", self.scan())

    def test_a_name_traversal_is_refused(self):
        self.assertIn("unsafe catalogued file name", self.scan())

    def test_a_symlink_escape_is_refused(self):
        self.assertIn("resolves outside the library", self.scan())

    def test_refused_rows_are_errors_not_scans(self):
        # Five books seeded, one scans clean, four refuse: the refused
        # rows never reach classify_file, so no outside file is opened.
        report = self.scan()
        self.assertEqual(report.count("ERROR"), 4)
        self.assertNotIn("#1", report)
        for row in ("#2 Absolute", "#3 Climber", "#4 Slasher", "#5 Linked"):
            self.assertIn(row, report)

    def test_the_row_display_path_survives_null_columns(self):
        # The real DDL declares every catalogued column NOT NULL, but the
        # guard exists for schema-tampered databases: the display path it
        # writes must carry the raw spellings, NULLs included, instead of
        # crashing the report that refused the row.
        root = pathlib.Path("/lib")
        self.assertEqual(
            drm._refused_row_path(root, None, "Book", None),
            "/lib/None/Book",
        )
        self.assertEqual(
            drm._refused_row_path(root, "../out", "Esc", ""),
            "/lib/../out/Esc",
        )
        self.assertEqual(
            drm._refused_row_path(root, "OK", "Book", "EPUB"),
            "/lib/OK/Book.epub",
        )


if __name__ == "__main__":
    unittest.main()
