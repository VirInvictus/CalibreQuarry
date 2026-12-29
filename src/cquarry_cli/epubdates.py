"""EPUB post-embed normalization, shared by
scripts/reconcile_file_metadata.py and the `run flush` verb (every path that
embeds EPUB metadata via calibredb). Three passes share the same machinery
(locate the OPF through container.xml, whole-archive rewrite through a temp
file + os.replace):

* dc:date canonicalization (normalize_epub_dates): calibredb's EPUB2 writer
  (the path any version="2.0" package takes) rewrites only the EARLIEST
  dc:date element in place and leaves every other one standing, while
  calibre's EPUB2 reader reports the MINIMUM of the dates it finds. A file
  that ever carried a second date (a fetch-era run-clock value, the
  publisher original, the modification stamp) therefore kept all of them
  forever: the embed "converged" only while the minimum happened to equal
  the database date, and any leftover date older than it read back as
  permanent pubdate drift (the #9177/#9635 live class; both files are EPUB2
  packages carrying three dc:date elements). Every embed therefore ends
  with this pass: the OPF is forced to exactly one canonical dc:date built
  by canonical_date_target from the database pubdate.

* identifier-set normalization (normalize_epub_identifiers): calibre's
  embed writer preserves the package's unique-identifier dc:identifier
  element VERBATIM (set_identifiers only reuses its text when the element's
  own scheme names a database type) and never removes scheme-less
  identifier elements, so a deleted type sitting in the package slot
  survives every embed and reads back as permanent identifier drift
  (issue #11's reopen: the OPF ends up carrying both the new type and the
  deleted one, and repeated --apply passes oscillate instead of
  converging; live-verified on calibre 9.15/9.16). This pass forces the
  file's identifier set to the database's by the same two-directional rule
  the read-back diff applies: keep elements matching a database entry
  (first match wins, later duplicates go), keep the file-only extras and
  the writer's own invisible schemes (calibre/uuid, which the read seam
  never surfaces), remove everything else, insert unsatisfied database
  entries, and rewrite a stale package unique-identifier element IN PLACE
  (id attribute and position stay; scheme and text become the book uuid
  under the writer's own calibre scheme) so the package reference never
  dangles — the writer-scheme keep for calibre/uuid elements never shields
  the package slot itself, whose value must be the book uuid (issue #31's
  foreign uuid-typed slot). On an EPUB 3 package (version="3") the
  opf:scheme attribute is ILLEGAL on dc:identifier — EPUBCheck RSC-005s
  every one — so the pass spells identifiers as VALUE PREFIXES instead:
  the spec's urn:isbn: form for isbn, scheme:value for every other type
  (the two spellings calibre's reader parses back there, probe-verified
  2026-11-30), and the package slot goes scheme-less bare uuid
  (issue #78). A default-namespace EPUB3 package — EPUB 3's alternate form,
  the OPF namespace bound as the default on <package> and dc bound there
  too, no OPF-prefix binding anywhere — is handled in place: when the
  surgery must name the OPF namespace it synthesizes the binding as a
  declaration on the <metadata> opening tag (issue #16's live class)
  instead of refusing the pass.

* NCX dtb:uid sync (normalize_epub_ncx): calibre's embed writer updates the
  OPF's unique-identifier element but never the EPUB2 NCX's dtb:uid meta,
  so every embedded EPUB whose NCX carries a producer uid (an ISBN, an
  old uuid) fails epubcheck NCX-001 from that day on ("dtb:uid" content
  does not match the OPF unique-identifier; 1,133 books on the
  2026-10-25 structural apply, issue #37). This pass reads the freshly
  embedded (and freshly normalized) OPF's unique-identifier element and
  rewrites every NCX dtb:uid meta to that value, so the two artifacts
  can no longer disagree. Like the two OPF passes it is regex surgery,
  not an XML rewrite: a scarred OPF (an unbound ns0 attribute prefix,
  the same embed's other product) must stay rewriteable, and the
  well-formedness of the result is the scar scan's job, not this pass's.

and the scar scan (epub_parse_errors) closes the loop: the OPF and the
NCX of one EPUB are parsed strictly and every well-formedness refusal
comes back as an (entry, error) row, because an embed can converge the
metadata diff while leaving the file structurally unparseable (the
unbound ns0/dc:date prefix fatals calibre 9.7.0's writer produced on 27
books that entered the day clean) and no field diff ever reads the NCX.
The passes are deliberately tolerant of exactly what the scan reports."""

import os
import posixpath
import re
import tempfile
import zipfile
import zlib
import xml.etree.ElementTree as ET
from html import unescape
from pathlib import Path
from typing import NamedTuple
from urllib.parse import unquote
from xml.sax.saxutils import escape as xml_escape

from cquarry.helpers import SENTINEL_DATE_PREFIXES

from cquarry_cli.epub_archive import (
    archive_members,
    open_archive,
    package_member,
    read_xml,
    refuse_protected_members,
)

# File-side identifier types that are not drift when the database lacks
# them: every calibredb embed re-adds the book uuid (ebook-meta surfaces it
# as a `uri` id), and some publisher files keep an `ean` the library does
# not track. Anything else file-side that the DB lacks IS drift (issue #11):
# DB-is-source-of-truth runs both directions. Single source shared by the
# identifier diff (scripts/reconcile_file_metadata.py) and the identifier
# normalization pass below.
FILE_ONLY_IDENTIFIERS = frozenset({"uri", "ean"})

# Schemes calibre's own embed writer manages (application_id/uuid re-adds
# them on every embed) and the read seam never surfaces as an identifier
# type, so they can neither drift nor converge and the pass leaves them
# standing wherever it finds them.
_WRITER_SCHEMES = frozenset({"calibre", "uuid"})

_XML_PREFIX = r"(?:[A-Za-z_][\w.-]*:)?"
_XML_TAG_TAIL = r"""(?:[^<>"']|"[^"]*"|'[^']*')*"""
_XML_OPENING_TAG = re.compile(rf"<[A-Za-z_][\w.:-]*(?=[\s/>]){_XML_TAG_TAIL}>")
_XML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_XML_ATTRIBUTE = re.compile(
    r"""\s+(?P<name>[A-Za-z_][\w.:-]*)\s*=\s*(?P<value>"[^"]*"|'[^']*')"""
)


def _markup_view(text: str) -> str:
    """Skip commented markup without shifting offsets into the original."""
    return _XML_COMMENT.sub(lambda m: re.sub(r"[^\r\n]", " ", m.group()), text)


def _element_span(tag: str, flags: re.RegexFlag = re.NOFLAG) -> re.Pattern:
    """Match the self-closing form before looking for a closing element."""
    opening = rf"<{tag}(?=[\s/>]){_XML_TAG_TAIL}"
    return re.compile(rf"{opening}/>|{opening}>.*?</{tag}\s*>", flags | re.DOTALL)


_DC_DATE_SPAN = _element_span("dc:date")
_METADATA_TAG = rf"{_XML_PREFIX}metadata"
_METADATA_BLOCK = re.compile(
    rf"<(?P<tag>{_METADATA_TAG})(?=[\s>]){_XML_TAG_TAIL}>.*?</(?P=tag)\s*>",
    re.DOTALL | re.IGNORECASE,
)
_METADATA_OPEN = re.compile(
    rf"<{_METADATA_TAG}(?=[\s>]){_XML_TAG_TAIL}>", re.IGNORECASE
)
_PACKAGE_TAG = re.compile(
    rf"<{_XML_PREFIX}package(?=[\s>]){_XML_TAG_TAIL}>", re.IGNORECASE
)
_DC_NS_BINDING = re.compile(
    r"""\sxmlns:dc\s*=\s*(["'])http://purl\.org/dc/elements/1\.1/\1"""
)
# The OPF-namespace declaration the identifier surgery synthesizes on the
# <metadata> opening tag when the document binds no prefix for it (a
# default-namespace EPUB3 package, issue #16's live class) and must name
# the namespace anyway: for the scheme attribute it adds to a rewritten
# package slot or to a freshly inserted identifier.
_OPF_NS_BINDING = 'xmlns:opf="http://www.idpf.org/2007/opf"'
# OPF 2.0 DTD order: title, creator*, subject*, description?, publisher?,
# contributor*, date*, ... identifier+. A freshly inserted date goes after the
# last of the elements that precede date in that order.
_DATE_PREDECESSORS = (
    "dc:title",
    "dc:creator",
    "dc:subject",
    "dc:description",
    "dc:publisher",
    "dc:contributor",
)

_DATE_ONLY = re.compile(r"(\d{4}-\d{2}-\d{2})")

_DC_IDENTIFIER_SPAN = _element_span("dc:identifier")
_DC_IDENTIFIER_BODY = re.compile(
    rf"<dc:identifier(?=[\s>]){_XML_TAG_TAIL}>(.*)</dc:identifier\s*>",
    re.DOTALL,
)
_OPF_PREFIX = re.compile(
    r"xmlns:([A-Za-z_][\w.-]*)\s*=\s*[\"']http://www\.idpf\.org/2007/opf[\"']"
)
_URN_ISBN_PREFIX = "urn:isbn:"

# NCX (dtb:uid sync) patterns. The NCX element names may carry any prefix
# (the house specimen binds `ncx:` on its root), so the meta pattern
# accepts namespace prefixes and requires a complete element name.
_META_SPAN = _element_span(rf"{_XML_PREFIX}meta", re.IGNORECASE)
_MANIFEST_ITEM_TAG = re.compile(
    rf"<{_XML_PREFIX}item(?=[\s/>]){_XML_TAG_TAIL}>", re.IGNORECASE
)
_SPINE_TAG = re.compile(
    rf"<{_XML_PREFIX}spine(?=[\s/>]){_XML_TAG_TAIL}>", re.IGNORECASE
)
_NCX_MEDIA_TYPE = "application/x-dtbncx+xml"


def norm_date(value: str | None) -> str:
    """Reduce a date/timestamp to YYYY-MM-DD; '' for the sentinel/empty.
    The same reduction the file-metadata diff uses, so a normalization
    target always matches what the read-back compares."""
    s = re.sub(r"\s+", " ", (value or "")).strip()
    m = _DATE_ONLY.match(s)
    if not m:
        return ""
    d = m.group(1)
    return "" if d.startswith(SENTINEL_DATE_PREFIXES) else d


def canonical_date_target(pubdate: str | None) -> str:
    """The dc:date value a normalized EPUB carries: the database pubdate's
    date at UTC midnight as a full ISO instant; '' for the sentinel/empty
    (the zero-dates case, matching how the diff compares). Full ISO, not
    date-only, because calibre's EPUB3 reader nudges a date-only value off
    month boundaries (fix_only_date: day 1 becomes day 2, a month's last
    day is pulled back one), so the date-only canonical read back one day
    off through ebook-meta for every day-1 pubdate and the read-back
    re-diff never converged (issue #4, the five-book live case; the EPUB2
    reader uses the general parser and never nudges, which is why the
    EPUB2 class converged). A full ISO instant round-trips exactly under
    both readers, the same shape calibre's own EPUB3 writer emits."""
    d = norm_date(pubdate)
    return f"{d}T00:00:00Z" if d else ""


def canonical_dc_dates(opf_text: str, target: str) -> str | None:
    """Rewrite the OPF so its metadata block carries exactly one dc:date with
    `target` as its element text, or none when target is '' (the unset/sentinel
    case, matching how the diff compares; callers build the target with
    canonical_date_target). Returns byte-identical text when the
    file is already canonical, or None when no safe insertion point exists
    or the candidate fails XML parsing. A date without an ancestor binding
    carries its own Dublin Core namespace declaration. The edit is confined
    to dc:date elements. EPUB3 dcterms:modified metadata is unaffected."""
    markup = _markup_view(opf_text)
    block_m = _METADATA_BLOCK.search(markup)
    if block_m is None:
        return None
    block = opf_text[block_m.start() : block_m.end()]
    active_block = block_m.group()
    opening = _METADATA_OPEN.match(active_block)
    package = _PACKAGE_TAG.search(markup, 0, block_m.start())
    assert opening is not None
    binding = _attribute_value(opening.group(), "xmlns:dc")
    if binding is None and package is not None:
        binding = _attribute_value(package.group(), "xmlns:dc")
    dc_uri = "http://purl.org/dc/elements/1.1/"
    namespace = "" if binding == dc_uri else f' xmlns:dc="{dc_uri}"'
    canonical = f"<dc:date{namespace}>{xml_escape(target)}</dc:date>"
    spans = list(_DC_DATE_SPAN.finditer(active_block))
    if not spans and not target:
        return opf_text
    if (
        len(spans) == 1
        and target
        and block[spans[0].start() : spans[0].end()] == canonical
    ):
        return opf_text
    if not spans:
        anchor = None
        for tag in _DATE_PREDECESSORS:
            for m in _element_span(tag).finditer(active_block):
                if anchor is None or m.start() > anchor.start():
                    anchor = m
        if anchor is None:
            return None
        line_start = block.rfind("\n", 0, anchor.start()) + 1
        indent = block[line_start : anchor.start()]
        if indent.strip():  # anchor shares a line with something else
            indent = ""
        return _well_formed(
            opf_text[: block_m.start()]
            + block[: anchor.end()]
            + "\n"
            + indent
            + canonical
            + block[anchor.end() :]
            + opf_text[block_m.end() :]
        )
    out: list[str] = []
    pos = 0
    for i, span in enumerate(spans):
        if i == 0 and target:
            out.append(block[pos : span.start()])
            out.append(canonical)
            pos = span.end()
            continue
        start = span.start()
        while start > pos and block[start - 1] in " \t":
            start -= 1
        if start > pos and block[start - 1] == "\n":
            start -= 1
            if start > pos and block[start - 1] == "\r":
                start -= 1
        out.append(block[pos:start])
        pos = span.end()
    out.append(block[pos:])
    return _well_formed(
        opf_text[: block_m.start()] + "".join(out) + opf_text[block_m.end() :]
    )


def _well_formed(text: str) -> str | None:
    try:
        ET.fromstring(text)
    except ET.ParseError:
        return None
    return text


def _norm_ident(value: str | None) -> str:
    """The comparison form for one identifier type or value: XML entities
    decoded, whitespace collapsed, case-folded. The same shape the read-back
    diff compares (it lowercases ebook-meta's line and the database rows)."""
    return _fold_ident(unescape(value or ""))


def _fold_ident(value: str | None) -> str:
    """The comparison form of an identifier the database holds. It is plain
    text, so an "&amp;" in it is part of the value (#502)."""
    return re.sub(r"\s+", " ", value or "").strip().lower()


def _opening_tag(span_text: str) -> str:
    """Return the opening tag, including any quoted attribute values."""
    opening = _XML_OPENING_TAG.match(span_text)
    assert opening is not None
    return opening.group()


def _scheme_attr(opening: str) -> re.Match | None:
    return next(
        (
            attr
            for attr in _XML_ATTRIBUTE.finditer(opening)
            if attr.group("name").rpartition(":")[2] == "scheme"
        ),
        None,
    )


def _attribute(opening: str, name: str) -> re.Match | None:
    return next(
        (
            attr
            for attr in _XML_ATTRIBUTE.finditer(opening)
            if attr.group("name").lower() == name
        ),
        None,
    )


def _attribute_value(opening: str, name: str) -> str | None:
    attr = _attribute(opening, name)
    return attr.group("value")[1:-1] if attr else None


def _package_attr(opf_view: str, name: str) -> str | None:
    package = _PACKAGE_TAG.search(opf_view)
    return _attribute_value(package.group(), name) if package else None


def _identifier_parts(
    span_text: str, epub3: bool = False
) -> tuple[str | None, str, str | None]:
    """(scheme, value, id) for one dc:identifier span, read the way calibre's
    OPF reader reads them: the plain or namespaced 'scheme' attribute names
    the type (calibre/uuid included; the caller decides what those mean), the
    element text is the value, and an isbn element's urn:isbn: value prefix
    is spelling, not content. A scheme-less element comes back with scheme
    None and its raw text — the reader derives an isbn only from the
    urn:isbn: form there, which the caller checks itself. On an EPUB 3
    package (issue #78) the scheme-less text may carry the type as a
    PREFIX instead — the urn:isbn: form or any token:value colon form,
    the spellings calibre's reader parses back there — and the prefix
    derives the scheme the attribute would name. The gate matters: on
    EPUB 2 the attribute is legal and canonical, and a prefix-derived
    scheme would satisfy entries the attr-form surgery exists to
    rewrite."""
    opening = _opening_tag(span_text)
    scheme = None
    scheme_m = _scheme_attr(opening)
    if scheme_m:
        scheme = _norm_ident(scheme_m.group("value")[1:-1]) or None
    span_id = _attribute_value(opening, "id")
    body = _DC_IDENTIFIER_BODY.fullmatch(span_text)
    value = _norm_ident(_XML_COMMENT.sub("", body.group(1))) if body else ""
    if scheme is None and epub3 and value:
        urn_m = re.fullmatch(r"urn:([^:]+):(.+)", value)
        if urn_m:
            scheme, value = _norm_ident(urn_m.group(1)), urn_m.group(2)
        else:
            colon_m = re.fullmatch(r"([a-z][\w-]*):(.+)", value)
            if colon_m:
                scheme, value = _norm_ident(colon_m.group(1)), colon_m.group(2)
    if scheme == "isbn" and value.startswith(_URN_ISBN_PREFIX):
        value = value[len(_URN_ISBN_PREFIX) :]
    return scheme, value, span_id


def _is_epub3_package(opf_text: str) -> bool:
    """True when the package declares an EPUB 3 version (version="3.x").
    opf:scheme attributes are illegal on dc:identifier elements there
    (EPUBCheck RSC-005, issue #78), so the surgery spells identifiers as
    value prefixes instead of attributes."""
    version = _package_attr(opf_text, "version") or ""
    return re.fullmatch(r"3(?:\.\d+)*", version) is not None


def _slot_is_canonical(
    epub3: bool, span_text: str, scheme: str | None, value: str, slot_uuid: str
) -> bool:
    """Whether the package slot already holds the book uuid in the
    package's own canonical form: EPUB 2 spells it calibre:<uuid> through
    the scheme attribute; EPUB 3's attribute is illegal (issue #78), so
    the canonical slot is scheme-less bare uuid text."""
    if not epub3:
        return scheme == "calibre" and value == slot_uuid
    return (
        scheme is None
        and value == slot_uuid
        and _scheme_attr(_opening_tag(span_text)) is None
    )


def _epub3_identifier_text(scheme: str, value: str) -> str:
    """The EPUB 3 spelling of one identifier: the scheme rides the VALUE
    as a prefix. The two forms calibre's reader parses back on a
    version="3" package (probe-verified 2026-11-30 against calibre
    9.18): the spec's urn:isbn: form for isbn, and scheme:value for
    every other type; bare values read as nothing."""
    if scheme == "isbn":
        return _URN_ISBN_PREFIX + value
    return f"{scheme}:{value}"


def _epub3_element_needs_migration(span_text: str, scheme: str, value: str) -> bool:
    """True when a satisfying element still wears the EPUB 2 shape (a
    scheme attribute, or text that is not the prefix spelling): the EPUB 3
    canonical form is the prefix spelling, and the pass migrates in place
    rather than leaving RSC-005s behind."""
    if _scheme_attr(_opening_tag(span_text)):
        return True
    body = _DC_IDENTIFIER_BODY.fullmatch(span_text)
    text = _norm_ident(_XML_COMMENT.sub("", body.group(1))) if body else ""
    return text != _epub3_identifier_text(scheme, value)


def _migrate_identifier_element(span_text: str, scheme: str, value: str) -> str:
    """One element's EPUB 3 canonical form: the opening tag keeps its id
    attribute and drops any scheme attribute (illegal on EPUB 3,
    RSC-005), and the body becomes the prefix spelling calibre's reader
    parses back. A self-closing span gains a body."""
    opening = _opening_tag(span_text)
    scheme_m = _scheme_attr(opening)
    if scheme_m:
        opening = opening[: scheme_m.start()] + opening[scheme_m.end() :]
    if opening.endswith("/>"):
        opening = opening[:-2].rstrip() + ">"
    body = xml_escape(_epub3_identifier_text(scheme, value))
    closing_m = re.search(r"</dc:identifier\s*>\s*$", span_text)
    if closing_m is None:
        return opening + body + "</dc:identifier>"
    return opening + body + span_text[closing_m.start() :]


def _rewrite_package_identifier(
    span_text: str, uuid: str, opf_prefix: str | None, epub3: bool = False
) -> str | None:
    """The stale package unique-identifier element, rewritten in place: the
    element name, its id attribute, and its position stay; the scheme value
    becomes `calibre` (the writer's own scheme, invisible to the read seam)
    and the text the book uuid. On an EPUB 3 package the scheme attribute
    is illegal (issue #78), so the uuid rides bare — equally invisible to
    the read seam, and equally EPUB-valid. Returns None when the rewrite
    cannot be named (no uuid, or a scheme attribute must be added and the
    caller passed no prefix — with the synthesis above the caller, that
    refuses only shapes this module never produces)."""
    if not uuid:
        return None
    opening = _opening_tag(span_text)[:-1].rstrip()
    if opening.endswith("/"):
        # a self-closing span: drop the slash so the rewritten element can
        # carry text
        opening = opening[:-1].rstrip()
    if epub3:
        scheme_m = _scheme_attr(opening)
        if scheme_m:
            opening = opening[: scheme_m.start()] + opening[scheme_m.end() :]
        closing_m = re.search(r"</dc:identifier\s*>\s*$", span_text)
        if closing_m is None:  # a self-closing span gains its body
            return opening + ">" + xml_escape(uuid) + "</dc:identifier>"
        return opening + ">" + xml_escape(uuid) + span_text[closing_m.start() :]
    scheme_m = _scheme_attr(opening)
    if scheme_m:
        opening = (
            opening[: scheme_m.start("value")]
            + '"calibre"'
            + opening[scheme_m.end("value") :]
        )
    elif opf_prefix:
        opening = opening + f' {opf_prefix}:scheme="calibre"'
    else:
        return None
    closing_m = re.search(r"</dc:identifier\s*>\s*$", span_text)
    if closing_m is None:  # a self-closing span gains its body
        return opening + ">" + xml_escape(uuid) + "</dc:identifier>"
    return opening + ">" + xml_escape(uuid) + span_text[closing_m.start() :]


def _declare_namespaces(block: str, bindings: list[str]) -> str:
    """Add namespace declarations to the <metadata> opening tag of a block:
    in scope for everything the surgery writes inside it, on an element no
    identifier span can be, and idempotent (the next pass finds the binding
    and synthesizes nothing). The self-closing shape has nothing to rewrite
    and never reaches here with bindings, but still comes out well-formed."""
    m = _METADATA_OPEN.match(block)
    if m is None:  # unreachable: the block came from _METADATA_BLOCK
        return block
    core = m.group(0)[:-1].rstrip()
    tail = ">"
    if core.endswith("/"):
        core = core[:-1].rstrip()
        tail = "/>"
    return block[: m.start()] + f"{core} {' '.join(bindings)}{tail}" + block[m.end() :]


def canonical_dc_identifiers(
    opf_text: str,
    identifiers: dict[str, str] | None,
    uuid: str,
) -> str | None:
    """Rewrite the OPF so its metadata block's identifier set is the
    database's: keep elements matching a database entry (the first wins;
    later duplicates go), keep the file-only extras (FILE_ONLY_IDENTIFIERS
    the database does not track) and the writer's own calibre/uuid schemes,
    remove every other element — scheme-less ones included, which the embed
    writer itself never removes — insert unsatisfied database entries after
    the last identifier, and rewrite a stale package unique-identifier
    element in place (its id attribute and position stay; scheme and text
    become the book uuid under the writer's own calibre scheme, which the
    read seam never surfaces) so the package reference never dangles. The
    stale-slot rule covers a slot typed uuid or calibre carrying a foreign
    value: only a slot already in the canonical calibre form keeps (issue
    #31), and the writer-scheme keep never applies to the package slot.

    Returns byte-identical text when the file is already canonical, or None
    when the shape cannot be safely rewritten: no metadata block, no uuid
    for a package rewrite, a dc binding nowhere in scope for an insertion
    (neither in the metadata block nor on an ancestor of it — malformed XML
    no embed could have produced), or no anchor for an insertion. A missing
    OPF-namespace prefix never refuses: when the surgery must name one (a
    scheme-less package slot to rewrite, any insertion), it synthesizes the
    binding as a declaration on the <metadata> opening tag — in scope for
    the whole surgery and discovered by the next pass, so a converged file
    stays byte-identical (issue #16's default-namespace EPUB3 class). The
    read-back re-diff stays the arbiter.
    On an EPUB 3 package (version="3") none of that machinery is needed:
    the opf:scheme attribute is illegal there (EPUBCheck RSC-005),
    so every identifier the surgery touches comes out in the EPUB 3
    spellings — the satisfiers migrate to value prefixes in place, the
    insertions carry no attribute, the slot holds the uuid bare, and the
    writer's own scheme'd extras (calibre/uuid-typed elements outside the
    slot) go, once, since prefix-spelling them would surface them to the
    read seam (issue #78).
    Surgery is confined to the metadata block."""
    markup = _markup_view(opf_text)
    block_m = _METADATA_BLOCK.search(markup)
    if block_m is None:
        return None
    block = opf_text[block_m.start() : block_m.end()]
    active_block = block_m.group()
    target = {
        _fold_ident(k): _fold_ident(v)
        for k, v in (identifiers or {}).items()
        if _fold_ident(k) and _fold_ident(v)
    }
    uuid = (uuid or "").strip()
    slot_uuid = _fold_ident(uuid)
    unique_id = _package_attr(markup, "unique-identifier")
    spans = list(_DC_IDENTIFIER_SPAN.finditer(active_block))
    epub3 = _is_epub3_package(markup)
    satisfied: set[str] = set()
    actions: list[tuple[re.Match, str]] = []
    changed = False
    for span in spans:
        original_span = block[span.start() : span.end()]
        scheme, value, span_id = _identifier_parts(original_span, epub3)
        is_pkg = unique_id is not None and span_id is not None and span_id == unique_id
        if (
            scheme is not None
            and scheme in target
            and value == target[scheme]
            and (is_pkg or scheme not in satisfied)
        ):
            # A database entry satisfied by its element. First, because the
            # reader's identifiers dict is last-wins and later duplicates
            # must go. Every scheme'd shape counts, calibre/uuid-typed
            # database rows included: they are invisible to the read seam,
            # but treating them as unsatisfiable grew the file by one
            # inserted duplicate on every pass. On EPUB 3 a satisfier
            # still wearing the attr form migrates to the prefix spelling
            # instead (issue #78: the attribute is RSC-005 there).
            satisfied.add(scheme)
            if epub3 and _epub3_element_needs_migration(original_span, scheme, value):
                actions.append((span, "migrate"))
                changed = True
            else:
                actions.append((span, "keep"))
        elif is_pkg and _slot_is_canonical(
            epub3, original_span, scheme, value, slot_uuid
        ):
            # The canonical slot keeps. Its EPUB 2 twin (calibre:<uuid>)
            # would keep through the writer-scheme branch below anyway;
            # the EPUB 3 form is scheme-less, so without this branch it
            # would fall through to the remover and un-carriage the uuid
            # on the very next pass.
            actions.append((span, "keep"))
        elif is_pkg and not _slot_is_canonical(
            epub3, original_span, scheme, value, slot_uuid
        ):
            # Stale or junk content in the package slot, checked before the
            # writer-scheme keep below: the slot's one job is to carry the
            # book uuid under the writer's own invisible scheme, so a slot
            # typed `uuid` (or `calibre`) holding a FOREIGN uuid is exactly
            # the stale shape this pass exists for, not a keeper (issue #31:
            # the keep used to shield it and the foreign value stood
            # forever). Only a slot already in the canonical calibre form
            # keeps. Every scheme-less element lands here too. None of them
            # may satisfy a database entry, because calibre's reader runs
            # scheme-less urn:isbn values through check_isbn (dash-stripped,
            # check-digit validated) while the diff compares the raw stored
            # form — an element kept as a satisfier there could read back a
            # different value than it stores and the book would never
            # converge. The entry is inserted fresh in its scheme'd form
            # instead, which round-trips raw. Without a uuid there is
            # nothing to rewrite the slot to: a writer-scheme slot keeps
            # standing (the read seam never surfaces it), anything else
            # reaches _rewrite_package_identifier and refuses the pass.
            if uuid or scheme not in _WRITER_SCHEMES:
                actions.append((span, "rewrite"))
                changed = True
            else:
                actions.append((span, "keep"))
        elif scheme in _WRITER_SCHEMES:
            # EPUB 3: the attribute cannot survive there, and prefix-
            # spelling a writer scheme would surface it to the read seam
            # (the uuid lives in the slot). The extra goes, once, and the
            # pass converges (issue #78).
            if epub3:
                actions.append((span, "remove"))
                changed = True
            else:
                actions.append((span, "keep"))
        elif (
            scheme is not None
            and scheme in FILE_ONLY_IDENTIFIERS
            and scheme not in target
        ):
            if epub3 and not value:
                # An empty-valued extra cannot spell a prefix (it would
                # migrate to a bare "uri:" and only clean up on the next
                # pass); it goes now, once (review finding, 3.96.5).
                actions.append((span, "remove"))
                changed = True
            elif epub3 and _epub3_element_needs_migration(original_span, scheme, value):
                actions.append((span, "migrate"))
                changed = True
            else:
                actions.append((span, "keep"))
        else:
            actions.append((span, "remove"))
            changed = True
    missing = [k for k in target if k not in satisfied]
    if missing:
        changed = True
    if not changed:
        return opf_text

    # What the rebuilt block must be able to name: a bound OPF prefix for
    # every scheme attribute the surgery adds (a scheme-less package slot
    # being rewritten, any insertion) and the dc binding in scope for the
    # elements it inserts. A default-namespace EPUB3 package (the EPUB 3
    # alternate form: xmlns on <package>, dc bound there too, no OPF-prefix
    # binding anywhere) is well-formed and calibre-readable, so the pass
    # may not refuse it (issue #16's live class: 13 books); it synthesizes
    # the missing OPF binding as a declaration on the <metadata> opening
    # tag instead, in scope for the whole surgery. Removals that name no
    # new element add no declaration: the byte-exact no-churn contract.
    needs_opf_prefix = (
        False
        if epub3
        else bool(missing)
        or any(
            action == "rewrite"
            and _scheme_attr(_opening_tag(block[span.start() : span.end()])) is None
            for span, action in actions
        )
    )
    prefix = _opf_prefix_of(markup)
    synthetic: list[str] = []
    if needs_opf_prefix and prefix is None:
        prefix = "opf"
        synthetic.append(_OPF_NS_BINDING)
    if (
        missing
        and not _DC_NS_BINDING.search(active_block)
        and not _DC_NS_BINDING.search(markup, 0, block_m.start())
    ):
        return None

    out: list[str] = []
    pos = 0
    for span, action in actions:
        original_span = block[span.start() : span.end()]
        if action == "keep":
            out.append(block[pos : span.end()])
            pos = span.end()
            continue
        if action == "rewrite":
            new_span = _rewrite_package_identifier(original_span, uuid, prefix, epub3)
            if new_span is None:
                return None
            out.append(block[pos : span.start()])
            out.append(new_span)
            pos = span.end()
            continue
        if action == "migrate":
            s2, v2, _ = _identifier_parts(original_span, epub3)
            new_span = _migrate_identifier_element(original_span, s2, v2)
            out.append(block[pos : span.start()])
            out.append(new_span)
            pos = span.end()
            continue
        start = span.start()
        while start > pos and block[start - 1] in " \t":
            start -= 1
        if start > pos and block[start - 1] == "\n":
            start -= 1
            if start > pos and block[start - 1] == "\r":
                start -= 1
        out.append(block[pos:start])
        pos = span.end()
    new_block = "".join(out) + block[pos:]
    if synthetic:
        new_block = _declare_namespaces(new_block, synthetic)

    if not missing:
        return opf_text[: block_m.start()] + new_block + opf_text[block_m.end() :]
    # The dc and OPF-prefix preconditions were checked above; what is left
    # is the anchor: the last identifier, or the last DTD-predecessor when
    # the block carries no identifiers at all.
    anchor = None
    active_block = _markup_view(new_block)
    for m in _DC_IDENTIFIER_SPAN.finditer(active_block):
        anchor = m
    if anchor is None:
        for tag in (*_DATE_PREDECESSORS, "dc:date"):
            for m in _element_span(tag).finditer(active_block):
                if anchor is None or m.end() > anchor.end():
                    anchor = m
    if anchor is None:
        return None
    line_start = new_block.rfind("\n", 0, anchor.start()) + 1
    indent = new_block[line_start : anchor.start()]
    if indent.strip():  # anchor shares a line with something else
        indent = ""
    if epub3:
        # The EPUB 3 spelling needs no OPF prefix at all: the scheme
        # rides the value (issue #78).
        insertions = "".join(
            f"\n{indent}<dc:identifier>"
            f"{xml_escape(_epub3_identifier_text(k, target[k]))}</dc:identifier>"
            for k in missing
        )
    else:
        quote_entities = {'"': "&quot;"}
        insertions = "".join(
            f'\n{indent}<dc:identifier {prefix}:scheme="{xml_escape(k, quote_entities)}">'
            f"{xml_escape(target[k])}</dc:identifier>"
            for k in missing
        )
    return (
        opf_text[: block_m.start()]
        + new_block[: anchor.end()]
        + insertions
        + new_block[anchor.end() :]
        + opf_text[block_m.end() :]
    )


def _opf_prefix_of(opf_text: str) -> str | None:
    """The bound OPF namespace prefix, read from the <package> and
    <metadata> opening tags only (#313): a declaration on some removed
    child element (a <dc:identifier xmlns:opf=...>) is out of scope for
    the surgery and must not suppress synthesizing the binding where the
    new elements can actually see it. Prefixed tags match too: a fully
    prefixed package declares (or needs) its binding on <opf:package>
    or <opf:metadata>, never on a bare tag."""
    opening = re.compile(
        rf"<(?:[A-Za-z_][\w.-]*:)?(?:package|metadata)\b(?=[\s/>]){_XML_TAG_TAIL}>"
    )
    for m in opening.finditer(opf_text):
        bound = _OPF_PREFIX.search(m.group())
        if bound:
            return bound.group(1)
    return None


def _container_opf_name(container: str) -> str | None:
    rootfile = ET.fromstring(container).find("./{*}rootfiles/{*}rootfile")
    return rootfile.get("full-path") if rootfile is not None else None


def _rewrite_archive(path: Path, infos, payloads, comment: bytes) -> bool:
    """Write the whole archive back through a temp file + os.replace, entry
    order and per-entry zip metadata preserved, so a crash never leaves a
    half-written EPUB behind. The tail both pass rewrites share."""
    mode = path.stat().st_mode & 0o777
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with (
            os.fdopen(fd, "wb") as tf,
            zipfile.ZipFile(tf, "w", strict_timestamps=False) as zout,
        ):
            zout.comment = comment
            for info in infos:
                zout.writestr(info, payloads[info])
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return True


def _read_archive(path: Path):
    with open_archive(path) as archive:
        members = archive_members(archive)
        refuse_protected_members(members)
        opf = package_member(archive, members)
        opf_text = read_xml(archive, opf).decode("utf-8-sig")
        infos = archive.infolist()
        payloads = {info: archive.read(info) for info in infos}
        return infos, payloads, opf, opf_text, archive.comment


def restore_resources(path: Path, original: Path) -> bool:
    """Give every member except the package document its bytes from
    ``original`` back. Calibre's metadata writer recompresses the cover
    even when only the title changes (issue #366). False when either
    archive can't be read; members the writer added are kept."""
    try:
        with open_archive(original) as archive:
            source = {info.filename: archive.read(info) for info in archive.infolist()}
        infos, payloads, opf, _text, comment = _read_archive(path)
        changed = [
            info
            for info in infos
            if info is not opf
            and info.filename in source
            and payloads[info] != source[info.filename]
        ]
        if not changed:
            return True
        for info in changed:
            payloads[info] = source[info.filename]
        return _rewrite_archive(path, infos, payloads, comment)
    except Exception:
        return False


def _rewrite_opf(path: Path, surgery) -> bool:
    """Run one OPF surgery over an EPUB and rewrite the archive when it
    changes anything. True when the file ends canonical (including when it
    already was: no rewrite then); False on any failure — a file that cannot
    be opened, an OPF the surgery refuses, a zip that cannot be rebuilt. The
    archive is rewritten whole through a temp file + os.replace, entry order
    and per-entry zip metadata preserved, so a crash never leaves a
    half-written EPUB behind."""
    try:
        infos, payloads, opf_info, opf_text, comment = _read_archive(path)
        new_text = surgery(opf_text)
        if new_text is None:
            return False
        if new_text == opf_text:
            return True
        if _well_formed(new_text) is None:
            return False
        payloads[opf_info] = new_text.encode("utf-8")
        return _rewrite_archive(path, infos, payloads, comment)
    except Exception:
        return False


def normalize_epub_dates(path: Path, target: str) -> bool:
    """Force one EPUB's OPF dc:date set to the canonical shape. True when the
    file ends canonical (including when it already was: no rewrite then);
    False on any failure — a file that cannot be opened, an OPF this cannot
    safely rewrite, a zip that cannot be rebuilt. The archive is rewritten
    whole through a temp file + os.replace, entry order and per-entry zip
    metadata preserved, so a crash never leaves a half-written EPUB behind."""
    return _rewrite_opf(path, lambda text: canonical_dc_dates(text, target))


def normalize_epub_identifiers(
    path: Path, identifiers: dict[str, str] | None, uuid: str
) -> bool:
    """Force one EPUB's OPF identifier set to the database's (the
    identifier-set half of the module docstring; the pass exists because the
    embed writer preserves the package unique-identifier element verbatim and
    never removes scheme-less elements, so a deleted identifier type in
    either shape survives every embed and the read-back re-diff never
    converges). Same contract as normalize_epub_dates: True when the file
    ends canonical, False on any failure, already-canonical files are not
    rewritten."""
    return _rewrite_opf(
        path, lambda text: canonical_dc_identifiers(text, identifiers, uuid)
    )


def _resolve_href_entry(href: str, opf_name: str, entry_names) -> str | None:
    """An OPF manifest href as an archive entry name: fragment-stripped,
    percent-decoded, resolved against the OPF's directory inside the zip
    (the house resolver coverfind uses). None when the entry does not
    exist — a manifest the archive does not back is a producer defect the
    passes leave alone."""
    rel = unquote(href.split("#")[0].strip())
    if not rel:
        return None
    name = posixpath.normpath(posixpath.join(posixpath.dirname(opf_name), rel))
    name = name.lstrip("/")
    return name if name in entry_names else None


def _ncx_entry_name(opf_text: str, opf_name: str, entry_names) -> str | None:
    """The NCX entry the OPF declares: the manifest item(s) typed
    application/x-dtbncx+xml, the spine's toc attribute naming THE one when
    it does, the first candidate otherwise. None when the package declares
    no NCX (an EPUB3 nav-only package: nothing to sync)."""
    markup = _markup_view(opf_text)
    candidates: list[tuple[str, str]] = []
    for m in _MANIFEST_ITEM_TAG.finditer(markup):
        tag = m.group(0)
        media = (_attribute_value(tag, "media-type") or "").strip().lower()
        if media != _NCX_MEDIA_TYPE:
            continue
        candidates.append(
            (
                _attribute_value(tag, "id") or "",
                _attribute_value(tag, "href") or "",
            )
        )
    if not candidates:
        return None
    spine = _SPINE_TAG.search(markup)
    toc_id = _attribute_value(spine.group(0), "toc") if spine else None
    chosen = next((c for c in candidates if toc_id and c[0] == toc_id), candidates[0])
    if not chosen[1]:
        return None
    return _resolve_href_entry(chosen[1], opf_name, entry_names)


def _opf_unique_identifier_value(opf_text: str) -> str | None:
    """The package unique-identifier element's text, entity-decoded and
    stripped: the value epubcheck's NCX-001 compares the NCX dtb:uid
    against, and the only honest sync target (the embed and the identifier
    pass may both have rewritten the slot moments before). None when the
    package names no unique-identifier, the named element is absent (the
    dangling OPF-030 shape, a producer defect), or its text is empty."""
    markup = _markup_view(opf_text)
    unique_id = _package_attr(markup, "unique-identifier")
    if unique_id is None:
        return None
    for m in _DC_IDENTIFIER_SPAN.finditer(markup):
        span = opf_text[m.start() : m.end()]
        if _attribute_value(_opening_tag(span), "id") != unique_id:
            continue
        body = _DC_IDENTIFIER_BODY.fullmatch(span)
        if body:
            value = unescape(_XML_COMMENT.sub("", body.group(1))).strip()
            return value or None
    return None


def _ncx_with_synced_uid(ncx_text: str, uid: str) -> str | None:
    """Every dtb:uid meta's content rewritten to `uid`, element and sibling
    markup otherwise byte-identical. None when the NCX carries no dtb:uid
    meta at all (nothing can mismatch); byte-identical text back when every
    dtb:uid already carries `uid` (the no-rewrite contract). A dtb:uid
    meta without a content attribute is left standing. Only the exact
    span of an existing content attribute is rewritten."""
    out: list[str] = []
    pos = 0
    found = False
    changed = False
    escaped = xml_escape(uid, {'"': "&quot;"})
    for m in _META_SPAN.finditer(_markup_view(ncx_text)):
        span = ncx_text[m.start() : m.end()]
        opening = _opening_tag(span)
        name = _attribute_value(opening, "name")
        if name is None or name.strip().lower() != "dtb:uid":
            continue
        found = True
        content_m = _attribute(opening, "content")
        # #313: compare entity-DECODED attribute text; the raw form
        # carries &amp; where uid has &, so a uid with XML entity
        # characters used to rewrite the archive on every pass and never
        # converge (the pass-1 write read back unequal to itself).
        if content_m is None or unescape(content_m.group("value")[1:-1]) == uid:
            continue
        new_opening = (
            opening[: content_m.start("value")]
            + '"'
            + escaped
            + '"'
            + opening[content_m.end("value") :]
        )
        out.append(ncx_text[pos : m.start()])
        out.append(new_opening + span[len(opening) :])
        pos = m.end()
        changed = True
    if not changed:
        return ncx_text if found else None
    return "".join(out) + ncx_text[pos:]


def normalize_epub_ncx(path: Path) -> bool:
    """Sync one EPUB's NCX dtb:uid meta(s) to the OPF's unique-identifier
    element (the NCX half of the module docstring; issue #37: the embed
    writer updates the OPF slot and never the NCX, so every embedded EPUB
    with a producer dtb:uid floods epubcheck NCX-001). True when the file
    ends with the two artifacts agreeing, including when they already did
    (no rewrite then) and when there is nothing to sync to (no
    unique-identifier element, no NCX declared or present, no dtb:uid
    meta, a dtb:uid with no content attribute): none of those states can
    mismatch. False on any failure — a file that cannot be opened, an OPF
    this cannot locate, a zip that cannot be rebuilt — the same refusal
    surface as the two OPF passes."""
    try:
        infos, payloads, opf_info, opf_text, comment = _read_archive(path)
        changed = _sync_ncx_payload(opf_text, opf_info.filename, payloads)
        if not changed:
            return True
        return _rewrite_archive(path, infos, payloads, comment)
    except Exception:
        return False


def _sync_ncx_payload(opf_text: str, opf_name: str, payloads) -> bool:
    """Update a stale NCX in the archive payloads and report the change."""
    uid = _opf_unique_identifier_value(opf_text)
    if uid is None:
        return False
    entries = {info.filename: info for info in payloads}
    name = _ncx_entry_name(opf_text, opf_name, entries)
    if name is None:
        return False
    entry = entries[name]
    old = payloads[entry].decode("utf-8-sig")
    new = _ncx_with_synced_uid(old, uid)
    if new is None or new == old:
        return False
    if _well_formed(new) is None:
        raise ValueError("NCX normalization produced invalid XML")
    payloads[entry] = new.encode("utf-8")
    return True


class EpubNormalization(NamedTuple):
    """Success of each normalization step, including already-canonical files."""

    dates: bool
    identifiers: bool
    ncx: bool


def normalize_epub(
    path: Path,
    *,
    date_target: str,
    identifiers: dict[str, str] | None,
    uuid: str,
    stop_on_failure: bool = False,
) -> EpubNormalization:
    """Read and normalize the OPF and NCX together, then replace the ZIP once.

    A refused edit leaves that part intact. Reconcile tries the other edits
    before its read-back check. Flush stops at the first refusal.
    """
    try:
        infos, payloads, opf, original, comment = _read_archive(path)
    except Exception:
        return EpubNormalization(False, False, False)
    try:
        dated = canonical_dc_dates(original, date_target)
    except Exception:
        dated = None
    dates_ok = dated is not None
    opf_text = dated if dates_ok else original
    dates_changed = opf_text != original

    normalized = None
    if dates_ok or not stop_on_failure:
        try:
            normalized = canonical_dc_identifiers(opf_text, identifiers, uuid)
        except Exception:
            pass
    ids_ok = normalized is not None and (
        normalized == opf_text or _well_formed(normalized) is not None
    )
    ids_changed = ids_ok and normalized != opf_text
    if ids_ok:
        opf_text = normalized

    ncx_ok = ncx_changed = False
    if (dates_ok and ids_ok) or not stop_on_failure:
        try:
            ncx_changed = _sync_ncx_payload(opf_text, opf.filename, payloads)
            ncx_ok = True
        except Exception:
            pass

    if opf_text == original and not ncx_changed:
        return EpubNormalization(dates_ok, ids_ok, ncx_ok)
    try:
        if opf_text != original:
            payloads[opf] = opf_text.encode("utf-8")
        saved = _rewrite_archive(path, infos, payloads, comment)
    except Exception:
        saved = False
    return EpubNormalization(
        dates_ok and (saved or not dates_changed),
        ids_ok and (saved or not ids_changed),
        ncx_ok and (saved or not ncx_changed),
    )


def _member_bytes(zin: zipfile.ZipFile, name: str) -> tuple[bytes | None, str | None]:
    """One member's bytes, or why it can't be read."""
    try:
        return zin.read(name), None
    except KeyError:
        return None, "absent from the archive"
    except (OSError, EOFError, RuntimeError, zipfile.BadZipFile, zlib.error) as e:
        return None, f"can't be read: {e or type(e).__name__}"


def epub_parse_errors(path: Path) -> list[tuple[str, str]]:
    """Strict well-formedness scan of one EPUB's embed-writable XML
    surfaces: the OPF and the NCX the embed writer (and the passes above)
    touch. One (entry, error) row per document a strict XML parser refuses
    — the unbound-prefix embed scars calibre's OPF writer leaves (an
    ns0:scheme attribute or a dc:date element whose prefix nothing binds),
    which no field diff ever sees because the metadata inside still
    compares clean. A document whose bytes can't be decompressed gets a row
    too (#502). Empty when every document parses. A file that is not a
    readable zip comes back empty too: the read-back re-diff already owns
    that class (its `<unreadable after embed>` residual), and the scanner
    never double-reports. Only the three entries it judges are read
    (container, OPF, NCX), never the whole archive decompressed. A strict
    parser stops at a document's first well-formedness error, so a
    multiply-scarred document reports one row here; the follow-up bindery
    probe enumerates the rest."""
    try:
        zin = zipfile.ZipFile(path, "r", strict_timestamps=False)
    except Exception:
        return []
    ncx_name = ncx_bytes = None
    with zin:
        names = {info.filename for info in zin.infolist()}
        container_bytes, problem = _member_bytes(zin, "META-INF/container.xml")
        if problem:
            return [("META-INF/container.xml", problem)]
        try:
            opf_name = _container_opf_name(container_bytes.decode("utf-8-sig"))
        except UnicodeDecodeError:
            return [("META-INF/container.xml", "is not valid UTF-8 text")]
        except ET.ParseError as e:
            return [("META-INF/container.xml", str(e))]
        if not opf_name:
            return [("META-INF/container.xml", "no rootfile entry")]
        if opf_name not in names and unquote(opf_name) in names:
            opf_name = unquote(opf_name)
        opf_bytes, problem = _member_bytes(zin, opf_name)
        if problem:
            return [(opf_name, problem)]
        # The decode only feeds the NCX locator; the parser reads the
        # bytes and honors the XML declaration itself, so a non-UTF-8
        # OPF is still scanned, it just names no NCX.
        try:
            opf_text = opf_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            opf_text = None
        if opf_text is not None:
            ncx_name = _ncx_entry_name(opf_text, opf_name, names)
        ncx_problem = None
        if ncx_name in names:  # declared but absent: nothing to parse
            ncx_bytes, ncx_problem = _member_bytes(zin, ncx_name)
    errors: list[tuple[str, str]] = []
    for name, payload in ((opf_name, opf_bytes), (ncx_name, ncx_bytes)):
        if payload is None:
            continue
        try:
            ET.fromstring(payload)
        except (ET.ParseError, LookupError, ValueError) as e:
            errors.append((name, str(e)))
    if ncx_problem:
        errors.append((ncx_name, ncx_problem))
    return errors
