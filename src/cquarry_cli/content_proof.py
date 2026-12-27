"""Prove that a metadata edit left a book's reading content alone.

``prove(original, candidate, fmt)`` compares two copies of one book file and
returns the evidence, or raises :class:`Unproven` with a stable reason code.
Each format has one place where its metadata lives; everything outside that
place must be unchanged. The cover is reported separately because a metadata
writer may replace it on purpose. A format without a comparison here is
``unsupported_format``: the caller holds the file instead of guessing.

Read-only, and no ``cquarry.write`` import.
"""

import hashlib
import posixpath
import re
import struct
import subprocess
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path

from cquarry_cli.coverfind import _candidate_names, _opf_items, _resolve_name
from cquarry_cli.epub_archive import (
    archive_members,
    open_archive,
    package_member,
    read_xml,
)
from cquarry_cli.epubdates import (
    _ncx_entry_name,
    _ncx_with_synced_uid,
    _opf_unique_identifier_value,
)

EPUB_FORMATS = frozenset({"EPUB", "KEPUB"})
MOBI_FORMATS = frozenset({"MOBI", "AZW", "AZW3", "AZW4", "PRC"})
# The members that hold each ZIP format's metadata.
ZIP_METADATA = {
    "DOCX": frozenset({"docProps/core.xml", "docProps/app.xml"}),
    "HTMLZ": frozenset({"metadata.opf"}),
    "ODT": frozenset({"meta.xml"}),
    "TXTZ": frozenset({"metadata.opf"}),
}
PROVABLE_FORMATS = (
    EPUB_FORMATS | MOBI_FORMATS | frozenset(ZIP_METADATA) | {"PDF", "DJVU"}
)

_TOOL_TIMEOUT = 600


class Unproven(ValueError):
    """The candidate changed something it shouldn't, or nothing can tell."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code


def prove(original: Path, candidate: Path, fmt: str) -> dict:
    """The evidence that only metadata (and maybe the cover) changed."""
    fmt = fmt.upper()
    if fmt not in PROVABLE_FORMATS:
        raise Unproven("unsupported_format", f"no content comparison for {fmt} files")
    try:
        if fmt in EPUB_FORMATS:
            return _prove_epub(original, candidate)
        if fmt in MOBI_FORMATS:
            return _prove_mobi(original, candidate)
        if fmt in ZIP_METADATA:
            return _prove_zip(original, candidate, ZIP_METADATA[fmt])
        if fmt == "PDF":
            return _prove_pdf(original, candidate)
        return _prove_djvu(original, candidate)
    except Unproven:
        raise
    except (
        OSError,
        ValueError,
        KeyError,
        IndexError,
        RuntimeError,
        NotImplementedError,
        EOFError,
        ET.ParseError,
        struct.error,
        zipfile.BadZipFile,
        zlib.error,
    ) as exc:
        raise Unproven("unreadable", f"could not compare the files: {exc}") from exc


def _changed(detail: str) -> Unproven:
    return Unproven("content_changed", detail)


def _some(names) -> str:
    names = sorted(names)
    more = f" and {len(names) - 3} more" if len(names) > 3 else ""
    return ", ".join(names[:3]) + more


# --- images ------------------------------------------------------------------


def image_size(data: bytes) -> tuple[int, int] | None:
    """Pixel width and height of a PNG, GIF or JPEG; None when unreadable."""
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
        return struct.unpack(">II", data[16:24])
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        return struct.unpack("<HH", data[6:10])
    if not data.startswith(b"\xff\xd8"):
        return None
    at = 2
    while at + 9 <= len(data) and data[at] == 0xFF:
        marker = data[at + 1]
        if marker == 0xFF:
            at += 1
            continue
        # The start-of-frame markers; C4, C8 and CC are other segments.
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack(">HH", data[at + 5 : at + 9])
            return width, height
        at += 2 + struct.unpack(">H", data[at + 2 : at + 4])[0]
    return None


def cover_regressed(old: bytes, new: bytes, library_cover: bytes | None) -> bool:
    """Is replacing a file's cover ``old`` with ``new`` a loss?

    It is when the new image has fewer pixels, when either image can't be
    measured, or when the library's cover is the file's own image, so that
    the writer only recompressed it."""
    if library_cover is not None and old.rstrip(b"\0") == library_cover.rstrip(b"\0"):
        return True
    before, after = image_size(old), image_size(new)
    if before is None or after is None:
        return True
    return after[0] * after[1] < before[0] * before[1]


# --- ZIP containers ------------------------------------------------------------


def _member_digests(archive: zipfile.ZipFile, members) -> dict[str, str]:
    digests = {}
    for name, info in members.items():
        digest = hashlib.sha256()
        with archive.open(info) as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
        digests[name] = digest.hexdigest()
    return digests


def _differences(before: dict, after: dict) -> tuple[set, set, set]:
    changed = {n for n in before.keys() & after.keys() if before[n] != after[n]}
    return changed, after.keys() - before.keys(), before.keys() - after.keys()


def _prove_zip(original: Path, candidate: Path, metadata: frozenset) -> dict:
    with open_archive(original) as first, open_archive(candidate) as second:
        before_members = archive_members(first)
        before = _member_digests(first, before_members)
        after = _member_digests(second, archive_members(second))
    changed, added, removed = _differences(before, after)
    same = not (changed or added or removed)
    covers = {"cover.jpg", "cover.jpeg", "cover.png"}
    if removed or (added - metadata - covers) or (changed - metadata - covers):
        raise _changed(
            f"members changed: {_some(removed | (added | changed) - metadata - covers)}"
        )
    return {
        "method": "members",
        "same": same,
        "compared": len(before),
        "cover": sorted((changed | added) & covers),
    }


def _package_view(root: ET.Element, opf_dir: str) -> dict:
    """The manifest, reading order and guide, without the cover markers."""
    manifest = {}
    for item in root.iterfind("./{*}manifest/{*}item"):
        attributes = dict(item.attrib)
        attributes["href"] = _resolve_name(attributes.get("href", ""), opf_dir)
        attributes["properties"] = " ".join(
            sorted(set(attributes.get("properties", "").split()) - {"cover-image"})
        )
        manifest[(item.get("id"), attributes["href"])] = sorted(attributes.items())
    spine = root.find("./{*}spine")
    return {
        "version": root.get("version"),
        "manifest": manifest,
        "spine": []
        if spine is None
        else [
            sorted(spine.attrib.items()),
            *(sorted(ref.attrib.items()) for ref in spine.iterfind("./{*}itemref")),
        ],
        "guide": [
            sorted(ref.attrib.items())
            for ref in root.iterfind("./{*}guide/{*}reference")
        ],
    }


def _read_package(archive: zipfile.ZipFile, members) -> tuple[str, str, ET.Element]:
    info = package_member(archive, members)
    raw = read_xml(archive, info)
    return info.filename, raw.decode("utf-8-sig"), ET.fromstring(raw)


def _covers(root: ET.Element, opf_dir: str) -> set[str]:
    names = _candidate_names(root, _opf_items(root))
    return {_resolve_name(name, opf_dir) for name in names}


def _prove_epub(original: Path, candidate: Path) -> dict:
    with open_archive(original) as first, open_archive(candidate) as second:
        before_members, after_members = archive_members(first), archive_members(second)
        before_name, before_text, before_root = _read_package(first, before_members)
        after_name, after_text, after_root = _read_package(second, after_members)
        if before_name != after_name:
            raise _changed("the package document moved")
        opf_dir = posixpath.dirname(before_name)
        before = _member_digests(first, before_members)
        after = _member_digests(second, after_members)
        changed, added, removed = _differences(before, after)
        same = not (changed or added or removed)
        changed.discard(before_name)
        covers = _covers(after_root, opf_dir)

        ncx = _ncx_entry_name(before_text, before_name, before_members)
        if ncx in changed and _same_navigation(
            read_xml(first, before_members[ncx]),
            read_xml(second, after_members[ncx]),
            _opf_unique_identifier_value(after_text),
        ):
            changed.discard(ncx)
    if removed or (added - covers) or (changed - covers):
        raise _changed(
            f"members changed: {_some(removed | (added | changed) - covers)}"
        )

    old, new = _package_view(before_root, opf_dir), _package_view(after_root, opf_dir)
    for key in [k for k in new["manifest"] if k not in old["manifest"]]:
        # Calibre adds a manifest entry only when it adds a missing cover.
        if key[1] in covers and key[1] in added:
            del new["manifest"][key]
    if parts := [name for name in old if old[name] != new[name]]:
        raise _changed(f"the package {' and '.join(parts)} changed")
    return {
        "method": "members",
        "same": same,
        "compared": len(before),
        "cover": sorted((changed | added) & covers),
    }


def _same_navigation(before: bytes, after: bytes, uid: str | None) -> bool:
    """True when the table of contents differs only in its book identifier."""
    if uid is None:
        return False
    return _ncx_with_synced_uid(before.decode("utf-8-sig"), uid) == after.decode(
        "utf-8-sig"
    )


# --- MOBI ----------------------------------------------------------------------

# EXTH records that point into the book or describe its layout.
_EXTH_STRUCTURE = frozenset(
    {116, 121, 122, 123, 124, 125, 126, 127, 128, 129, 131, 132, 201, 202, 203, 300}
)
_NO_RECORD = 0xFFFFFFFF


def mobi_records(data: bytes) -> tuple[bytes, list[tuple[int, int]]]:
    """The PalmDB header (without offsets) and each record's start and end."""
    if data[60:68] not in (b"BOOKMOBI", b"TEXtREAd"):
        raise Unproven("unsupported_format", "not a MOBI database")
    (count,) = struct.unpack(">H", data[76:78])
    entries = [data[78 + 8 * i : 86 + 8 * i] for i in range(count)]
    starts = [struct.unpack(">I", entry[:4])[0] for entry in entries]
    ends = [*starts[1:], len(data)]
    if (
        not count
        or starts[0] < 78 + 8 * count
        or any(a > b for a, b in zip(starts, ends, strict=True))
    ):
        raise ValueError("the MOBI record table is damaged")
    header = data[:78] + b"".join(entry[4:] for entry in entries)
    return header, list(zip(starts, ends, strict=True))


def _exth(record0: bytes) -> dict[int, list[bytes]]:
    if record0[16:20] != b"MOBI" or not record0[128:132] or not record0[131] & 0x40:
        return {}
    at = 16 + struct.unpack(">I", record0[20:24])[0]
    if record0[at : at + 4] != b"EXTH":
        return {}
    (count,) = struct.unpack(">I", record0[at + 8 : at + 12])
    fields: dict[int, list[bytes]] = {}
    at += 12
    for _ in range(count):
        kind, size = struct.unpack(">II", record0[at : at + 8])
        if size < 8:
            raise ValueError("the MOBI metadata block is damaged")
        fields.setdefault(kind, []).append(record0[at + 8 : at + size])
        at += size
    return fields


def mobi_cover_records(data: bytes, records) -> list[int]:
    """The record numbers of the cover and its thumbnail."""
    record0 = data[slice(*records[0])]
    fields = _exth(record0)
    if len(record0) < 112:
        return []
    (first_image,) = struct.unpack(">I", record0[108:112])
    found = []
    for kind in (201, 202):
        for value in fields.get(kind, [])[:1]:
            (offset,) = struct.unpack(">I", value[:4])
            if offset != _NO_RECORD and first_image + offset < len(records):
                found.append(first_image + offset)
    return found


def _prove_mobi(original: Path, candidate: Path) -> dict:
    before, after = original.read_bytes(), candidate.read_bytes()
    (first, old), (second, new) = mobi_records(before), mobi_records(after)
    if first != second:
        raise _changed("the MOBI record table changed")
    zero_before, zero_after = before[slice(*old[0])], after[slice(*new[0])]
    # Bytes 84-91 locate the full title; 128-131 say whether metadata exists.
    for span in (slice(0, 84), slice(92, 128)):
        if zero_before[span] != zero_after[span]:
            raise _changed("the MOBI text header changed")
    fields_before, fields_after = _exth(zero_before), _exth(zero_after)
    for kind in _EXTH_STRUCTURE:
        if fields_before.get(kind) != fields_after.get(kind):
            raise _changed(f"MOBI layout record {kind} changed")
    covers = mobi_cover_records(before, old)
    changed = [
        n for n in range(1, len(old)) if before[slice(*old[n])] != after[slice(*new[n])]
    ]
    if other := [str(n) for n in changed if n not in covers]:
        raise _changed(f"MOBI records changed: {_some(other)}")
    return {
        "method": "records",
        "same": before == after,
        "compared": len(old),
        "cover": [f"record {n}" for n in changed],
    }


# --- PDF -------------------------------------------------------------------------


def _prove_pdf(original: Path, candidate: Path) -> dict:
    from cquarry_cli.intake import compare_pdf

    report = compare_pdf.compare(str(original), str(candidate))
    if report["result"] == "unproven":
        raise Unproven(
            "comparison_unavailable",
            "; ".join(report["limits"]) or "the PDF comparison was incomplete",
        )
    if report["result"] not in compare_pdf.PROVEN:
        parts = list(report["document_changed"])
        pages = report["pages"] or {}
        parts += [k for k in ("changed", "moved", "added", "removed") if pages.get(k)]
        raise _changed(f"the PDF content changed: {', '.join(parts) or 'pages'}")
    return {
        "method": "pdf",
        "same": report["result"] == "identical",
        "compared": (report["pages"] or {}).get("source"),
        "cover": [],
        "limits": report["limits"],
        "receipt_sha256": report["receipt_sha256"],
    }


# --- DjVu --------------------------------------------------------------------------

# One (metadata ...) expression: quoted strings and one level of (Key "value").
_DJVU_STRING = rb'"(?:[^"\\]|\\.)*"'
_DJVU_METADATA = re.compile(
    rb"\(metadata(?:[^()\"]|"
    + _DJVU_STRING
    + rb"|\((?:[^()\"]|"
    + _DJVU_STRING
    + rb")*\))*\)",
    re.DOTALL,
)


def _iff_chunks(data: bytes, start: int, end: int):
    while start + 8 <= end:
        name, size = (
            data[start : start + 4],
            struct.unpack(">I", data[start + 4 : start + 8])[0],
        )
        if start + 8 + size > end:
            raise ValueError("a DjVu chunk runs past the end of the file")
        yield name, start + 8, start + 8 + size
        start += 8 + size + (size & 1)


def _djvu_forms(data: bytes) -> tuple[list, list]:
    """Digests of every page or shared component, and the outline chunks.

    Annotation chunks, the component directory, and references to
    annotation-only components are left out: that is where the metadata
    lives, and :func:`_djvu_annotations` compares the rest of it."""
    if data[:8] != b"AT&TFORM":
        raise ValueError("not a DjVu file")
    (size,) = struct.unpack(">I", data[8:12])
    kind = data[12:16]
    end = min(len(data), 12 + size)
    if kind == b"DJVM":
        forms, outline = [], []
        for name, a, b in _iff_chunks(data, 16, end):
            if name == b"FORM":
                forms.append((data[a : a + 4], a + 4, b))
            elif name != b"DIRM":
                outline.append((name, hashlib.sha256(data[a:b]).hexdigest()))
    else:
        forms, outline = [(kind, 16, end)], []
    components = []
    for kind, a, b in forms:
        chunks = [
            (name, hashlib.sha256(data[x:y]).hexdigest())
            for name, x, y in _iff_chunks(data, a, b)
            if name not in (b"ANTa", b"ANTz")
            and not (name == b"INCL" and b"shared_anno" in data[x:y])
        ]
        if chunks or kind != b"DJVI":
            components.append((kind, chunks))
    return components, outline


def _djvu_annotations(path: Path) -> bytes:
    from cquarry_cli.intake.common import file_operand

    try:
        # Bytes: the output is compared, never decoded.
        done = subprocess.run(
            ["djvused", file_operand(path), "-u", "-e", "output-ant"],
            capture_output=True,
            timeout=_TOOL_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Unproven("comparison_unavailable", f"djvused: {exc}") from exc
    if done.returncode:
        raise Unproven("comparison_unavailable", "djvused could not read annotations")
    return done.stdout


def _annotation_view(raw: bytes) -> list[bytes]:
    lines = [line.strip() for line in _DJVU_METADATA.sub(b"", raw).splitlines()]
    # djvused frames each component's annotations with these command lines;
    # only what they carry matters here.
    frame = (b"select", b"set-ant", b"create-shared-ant", b"#", b".")
    return [line for line in lines if line and not line.startswith(frame)]


def _prove_djvu(original: Path, candidate: Path) -> dict:
    before, after = (
        _djvu_forms(original.read_bytes()),
        _djvu_forms(candidate.read_bytes()),
    )
    if before != after:
        raise _changed("DjVu page data or the outline changed")
    if _annotation_view(_djvu_annotations(original)) != _annotation_view(
        _djvu_annotations(candidate)
    ):
        raise _changed("DjVu links or annotations changed")
    return {
        "method": "chunks",
        "same": False,
        "compared": len(before[0]),
        "cover": [],
    }
