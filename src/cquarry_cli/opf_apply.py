"""Shared OPF-to-WritableCalibreDB metadata applier.

Used by both ``run.py`` (phase-2 metadata downloads) and ``integrate.py``
(``run backfill``) so XML parsing, day-precision pubdate normalization,
ISBN selection, and single-batch database writes live in one place.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Collection, Iterable

from cquarry.helpers import to_isbn13

_OPF_NS = "{http://www.idpf.org/2007/opf}"
_OPF_DATE = re.compile(r"^\s*(\d{4})-(\d{1,2})-(\d{1,2})")
_NS_MAP = {
    "o": "http://www.idpf.org/2007/opf",
    "dc": "http://purl.org/dc/elements/1.1/",
}


def date_only(value: str) -> str:
    """Return the calendar date (YYYY-MM-DD) carried by an OPF date string.

    Downloaded metadata has no trustworthy time-of-day. Bare years and
    non-ISO forms pass through unchanged so ``set_pubdate`` validates them
    the same way as before.
    """
    m = _OPF_DATE.match(value)
    if m is None:
        return value
    year, month, day = (int(part) for part in m.groups())
    return f"{year:04d}-{month:02d}-{day:02d}"


def opf_isbn(meta, ns: dict[str, str] | None = None) -> str | None:
    """Extract the fetched record's canonical ISBN-13 from an OPF metadata node.

    An identifier tagged ``opf:scheme=ISBN`` wins; otherwise the first
    identifier whose value parses as an ISBN-10 or ISBN-13 wins. A
    malformed schemed ISBN is skipped, not final (#311): a later valid
    identifier still wins.
    """
    ns = ns or _NS_MAP
    fallback = None
    schemed = None
    for el in meta.findall("dc:identifier", ns):
        value = (el.text or "").strip()
        if not value:
            continue
        scheme = (el.get(f"{{{ns['o']}}}scheme") or el.get("scheme") or "").strip()
        if scheme.lower() == "isbn":
            if schemed is None:
                schemed = to_isbn13(value)
            continue
        if fallback is None and to_isbn13(value) is not None:
            fallback = value
    if schemed is not None:
        return schemed
    return to_isbn13(fallback) if fallback else None


def _local(el) -> str:
    return el.tag.rsplit("}", 1)[-1]


def opf_author_names(elements: Iterable[ET.Element]) -> list[str]:
    """Read explicit authors and unroled creators from an OPF creator list."""
    names = []
    for element in elements:
        role = element.get(f"{_OPF_NS}role") or element.get("role") or ""
        name = (element.text or "").strip()
        if name and role.strip().lower() in ("", "aut"):
            names.append(name)
    return names


def apply_opf_metadata(
    db_path: str,
    book_id: int,
    opf_path: str,
    *,
    fields: Collection[str] | None = None,
    require_metadata_elem: bool = False,
    writer_cls=None,
) -> tuple[bool, str]:
    """Apply fields from an OPF file to one book in a single ``batch()``.

    When ``fields`` is ``None``, applies phase-2's full download set
    (title, authors, publisher, date at day precision, description, and
    every schemed identifier). When ``fields`` is provided (e.g.
    ``run backfill``), applies only the named subset from
    ``{title, authors, publisher, isbn}``; an ``isbn`` request always
    resolves the canonical ISBN-13 (#311 -- the old normalize_isbn flag
    default dropped the field it was asked for).

    Returns ``(ok, detail)``; never raises on malformed XML or write errors.
    """
    try:
        tree = ET.parse(opf_path)
    except OSError, ET.ParseError:
        return False, "OPF unreadable"

    root = tree.getroot()
    if require_metadata_elem:
        meta = root.find("o:metadata", _NS_MAP)
        if meta is None:
            return False, "OPF without metadata"
        scope = meta
    else:
        meta = root.find("o:metadata", _NS_MAP)
        scope = root

    def first_text(tag: str) -> str | None:
        if require_metadata_elem:
            el = scope.find(f"dc:{tag}", _NS_MAP)
            return el.text.strip() if el is not None and el.text else None
        for el in scope.iter():
            if _local(el) == tag and (el.text or "").strip():
                return (el.text or "").strip()
        return None

    def author_creators() -> list[str]:
        if require_metadata_elem:
            elements = scope.findall("dc:creator", _NS_MAP)
        else:
            elements = (el for el in scope.iter() if _local(el) == "creator")
        return opf_author_names(elements)

    if writer_cls is None:
        from cquarry.write import WritableCalibreDB

        writer_cls = WritableCalibreDB

    wanted = set(fields) if fields is not None else None
    try:
        with writer_cls(db_path) as wdb:
            with wdb.batch():
                if wanted is None or "title" in wanted:
                    title = first_text("title")
                    if title:
                        wdb.update_title(book_id, title)
                if wanted is None or "authors" in wanted:
                    creators = author_creators()
                    if creators:
                        wdb.set_authors(book_id, creators)
                if wanted is None or "publisher" in wanted:
                    publisher = first_text("publisher")
                    if publisher:
                        wdb.set_publisher(book_id, publisher)
                if wanted is None:
                    pubdate = first_text("date")
                    if pubdate:
                        wdb.set_pubdate(book_id, date_only(pubdate))
                    description = first_text("description")
                    if description:
                        wdb.set_comments(book_id, description)
                    for el in scope.iter():
                        if _local(el) != "identifier":
                            continue
                        scheme = (
                            el.get(f"{_OPF_NS}scheme") or el.get("scheme") or ""
                        ).strip()
                        # #311: uuid and calibre are identity, not
                        # identifiers (books.uuid and books.id; the
                        # engine's parse_opf skips them too); writing
                        # them polluted the identifiers table on every
                        # phase-2 download.
                        if scheme.lower() in ("uuid", "calibre"):
                            continue
                        value = (el.text or "").strip()
                        if scheme and value:
                            wdb.set_identifier(book_id, scheme.lower(), value)
                elif "isbn" in wanted:
                    isbn_node = meta if meta is not None else scope
                    # #311: an isbn request always resolves the ISBN;
                    # the old normalize_isbn flag (removed with this fix,
                    # its only caller passed True) used to drop the field
                    # it was asked for on the default.
                    isbn = opf_isbn(isbn_node, _NS_MAP)
                    if isbn:
                        wdb.set_identifier(book_id, "isbn", isbn)
        return True, ""
    except Exception as e:
        return False, str(e)[:200]
