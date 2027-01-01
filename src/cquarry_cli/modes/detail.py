"""Single-book dossier (--book ID).

A renderer over cquarry 1.8's `get_book_dossier()` — the composed deep fetch
lives in the library now; this module only prints it: the hydrated row,
identifiers, per-format files (path + catalogued size), cover, pages,
pubdate, comments (HTML stripped for the terminal), custom columns, e-reader
annotations, reading positions, plugin data, and conversion overrides.
"""

import json
import os
import sys
import textwrap

from cquarry.db import CalibreDB
from cquarry.helpers import (
    SENTINEL_DATE_PREFIXES,
    normalize_rating,
    format_stars,
    normalize_author_display,
    to_isbn13,
    unpipe_author,
)
from cquarry.opf import parse_opf

from cquarry_cli.modes.common import series_index_value
from cquarry_cli.modes.common import emit_json
from cquarry_cli.restrict import stored_size
from cquarry_cli.style import C_DIM, C_HEADER, C_WARN, color

_ANNOT_PREVIEW = 8
_TEXT_WIDTH = 78


def opf_drift_compare(raw: bytes | None, book: dict) -> list[dict[str, object]]:
    """Compare sidecar OPF bytes against a book's DB row.

    The bytes half of :func:`opf_drift_for_book`, shared with the audit
    lane's bulk path (#248): the caller streams the sidecar bytes and the
    compare never touches the catalogue. ``None`` (no sidecar OPF present)
    compares to ``[]``, zero false positives on libraries without OPF
    backups. The OPF half reads through the engine's own ``parse_opf``
    (the bindery sweep's fold into #283 item 4): one sidecar grammar,
    one maintenance point, and the stamped Calibre book id on the read
    side — a sidecar whose stamp names another book is a copied-sidecar
    drift finding, the read-side mirror of the recovery scan.
    """
    if raw is None:
        return []
    try:
        meta = parse_opf(raw)
    except ValueError:
        # parse_opf wraps ET.ParseError and the structural refusals
        # (no metadata element) in ValueError; either shape is an
        # invalid sidecar, never a comparable one.
        return [{"field": "opf", "db": "valid", "opf": "invalid OPF"}]

    drift: list[dict[str, object]] = []
    stamped = str(meta.get("calibre_book_id") or "").strip()
    db_id = str(book.get("id") or "").strip()
    if stamped and db_id and stamped != db_id:
        drift.append({"field": "calibre_id", "db": db_id, "opf": stamped})

    opf_title = (meta.get("title") or "").strip()
    db_title = (book.get("title") or "").strip()
    if opf_title and db_title and opf_title != db_title:
        drift.append({"field": "title", "db": db_title, "opf": opf_title})

    opf_authors = [a.strip() for a in (meta.get("authors") or []) if a and a.strip()]
    db_authors = [unpipe_author(a).strip() for a in (book.get("authors") or []) if a]
    if opf_authors and db_authors and opf_authors != db_authors:
        drift.append({"field": "authors", "db": db_authors, "opf": opf_authors})

    opf_pub = (meta.get("publisher") or "").strip()
    db_pub = (book.get("publisher") or "").strip()
    if (opf_pub or db_pub) and opf_pub != db_pub:
        drift.append({"field": "publisher", "db": db_pub, "opf": opf_pub})

    opf_identifiers = meta.get("identifiers") or {}
    opf_isbn_raw = (opf_identifiers.get("isbn") or "").strip()
    opf_isbn_val = (to_isbn13(opf_isbn_raw) or opf_isbn_raw) if opf_isbn_raw else ""
    db_isbn_raw = ((book.get("identifiers") or {}).get("isbn") or "").strip()
    db_isbn_val = (to_isbn13(db_isbn_raw) or db_isbn_raw) if db_isbn_raw else ""
    if opf_isbn_val and db_isbn_val and opf_isbn_val != db_isbn_val:
        drift.append({"field": "isbn", "db": db_isbn_val, "opf": opf_isbn_val})

    # #334: the engine's lossless OPF diagnostics (cquarry 2.20.0). A
    # tag parse_opf did not consume is metadata a restore will not
    # carry, so the sidecar row surfaces it with an empty db side.
    unrecognized = [t for t in (meta.get("unrecognized") or []) if t]
    if unrecognized:
        drift.append({"field": "unrecognized", "db": "", "opf": unrecognized})

    return drift


def opf_drift_for_book(db: CalibreDB, book: dict) -> list[dict[str, object]]:
    """Compare a book's stored sidecar ``metadata.opf`` against its DB row.

    Single-book convenience over :func:`opf_drift_compare`: reads the
    sidecar through ``db.read_backup(book_id)``. Whole-library lanes read
    the engine's bulk ``backup_path_index()`` and stream into the compare
    instead of paying one catalogue query per book (#248).
    """
    return opf_drift_compare(db.read_backup(book["id"]), book)


def show_book_opf(db: CalibreDB, book_id: int, output: str | None) -> int:
    from cquarry_cli.output import open_output

    try:
        opf = db.book_to_opf(book_id)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    with open_output(output, db.db_path) as (stream, _):
        stream.write(opf)
    return 0


def verify_formats_for_book(
    db: CalibreDB, book_id: int, formats: dict, *, include_hash: bool = True
) -> dict[str, dict]:
    """Verify each catalogued format file against on-disk metadata/hash."""
    verified: dict[str, dict] = {}
    for fmt, info in sorted(formats.items()):
        path = info.get("path") or ""
        stored_size = info.get("size_bytes")
        entry: dict = {
            "stored_size": stored_size,
            "exists": bool(path and os.path.isfile(path)),
        }
        if entry["exists"]:
            try:
                meta = db.format_metadata(book_id, fmt)
                entry["disk_size"] = meta.get("size")
                entry["mtime"] = meta.get("mtime")
                entry["size_matches"] = (
                    stored_size is None or meta.get("size") == stored_size
                )
            except FileNotFoundError, KeyError, OSError, ValueError:
                entry["size_matches"] = None
            if include_hash:
                try:
                    entry["sha256"] = db.format_hash(book_id, fmt)
                except FileNotFoundError, KeyError, OSError, ValueError:
                    entry["sha256"] = None
        verified[fmt] = entry
    return verified


def _human_size(n) -> str:
    if n is None:
        return "?"
    size = float(n)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if size < 1024 or unit == "GiB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GiB"


def _fmt_custom(value) -> str:
    if isinstance(value, (list, tuple, set)):
        return ", ".join(str(v) for v in value)
    return str(value)


def _show_identifiers(b) -> None:
    idents = b.get("identifiers") or {}
    if not idents:
        return
    print(color("Identifiers:", C_HEADER))
    for id_type, val in sorted(idents.items()):
        print(f"  {id_type}: {val}")


def _show_formats(d, verification: dict[str, dict] | None = None) -> None:
    fmts = d["formats"]
    if not fmts:
        return
    verification = verification or {}
    print(color("Formats:", C_HEADER))
    for fmt in sorted(fmts):
        info = fmts[fmt]
        size = _human_size(stored_size(info))
        ver = verification.get(fmt) or {}
        if not os.path.exists(info.get("path") or ""):
            note = color("  [file missing on disk]", C_WARN)
        elif ver.get("size_matches") is False:
            disk_sz = _human_size(ver.get("disk_size"))
            note = color(f"  [size drift: disk {disk_sz}]", C_WARN)
        else:
            note = ""
        print(f"  {fmt:<6} {info.get('name')}.{fmt.lower()} ({size}){note}")
        print(color(f"         {info['path']}", C_DIM))
        if ver.get("sha256"):
            print(color(f"         sha256: {ver['sha256'][:16]}...", C_DIM))


def _show_data_files(data_files: list[dict]) -> None:
    if not data_files:
        return
    print(color(f"Data files ({len(data_files)}):", C_HEADER))
    for item in data_files:
        print(f"  {item['relpath']} ({_human_size(item.get('size'))})")


def _show_page_metadata(page_meta: dict | None) -> None:
    if not page_meta:
        return
    parts = []
    if page_meta.get("pages") is not None:
        parts.append(f"pages={page_meta['pages']}")
    if page_meta.get("algorithm") is not None:
        parts.append(f"algorithm={page_meta['algorithm']}")
    if page_meta.get("format"):
        parts.append(f"format={page_meta['format']}")
    if page_meta.get("format_size") is not None:
        parts.append(f"format_size={_human_size(page_meta['format_size'])}")
    if page_meta.get("needs_scan"):
        parts.append("needs_scan=yes")
    if parts:
        print(color("Page metadata:", C_HEADER))
        print("  " + ", ".join(parts))


def _show_opf_drift(drift: list[dict]) -> None:
    if not drift:
        return
    print(color("OPF drift (metadata.opf vs DB):", C_WARN))
    for item in drift:
        print(f"  {item['field']}: db={item['db']!r} vs opf={item['opf']!r}")


def _show_comments(d) -> None:
    # plain is strip_html() of the stored HTML, done inside the dossier.
    text = (d.get("comments") or {}).get("plain") or ""
    if not text.strip():
        return
    print(color("Comments:", C_HEADER))
    for para in text.splitlines() or [text]:
        para = para.strip()
        if para:
            print(
                textwrap.fill(
                    para,
                    width=_TEXT_WIDTH,
                    initial_indent="  ",
                    subsequent_indent="  ",
                )
            )


def _show_custom(d) -> None:
    cols = d["custom_columns"]
    if not cols:
        return
    rows = []
    for label, meta in cols.items():
        value = meta["value"]
        if value is None or value == "" or value == []:
            continue
        rows.append((label.lstrip("#"), meta["name"], value))
    if not rows:
        return
    print(color("Custom columns:", C_HEADER))
    for label, name, value in sorted(rows):
        print(f"  {name} (#{label}): {_fmt_custom(value)}")


def _show_annotations(d) -> None:
    annots = d["annotations"]
    if not annots:
        return
    print(color(f"Annotations ({len(annots)}):", C_HEADER))
    for row in annots[:_ANNOT_PREVIEW]:
        ts = (str(row.get("timestamp") or ""))[:10] or "?"
        kind = row.get("annot_type") or "note"
        data = row.get("annot_data")
        if isinstance(data, dict):
            snippet = data.get("text") or data.get("note") or json.dumps(data)
        else:
            snippet = str(data or "")
        snippet = " ".join(str(snippet).split())[:100]
        suffix = f": {snippet}" if snippet else ""
        print(f"  [{ts}] {kind}{suffix}")
    if len(annots) > _ANNOT_PREVIEW:
        print(color(f"  … {len(annots) - _ANNOT_PREVIEW} more", C_DIM))


def _show_progress(d) -> None:
    positions = d["reading_positions"]
    if not positions:
        return
    print(color("Reading progress:", C_HEADER))
    for row in positions:
        frac = row.get("pos_frac")
        pct = f"{frac * 100:.0f}%" if isinstance(frac, (int, float)) else "?"
        epoch = row.get("epoch")
        when = ""
        if epoch:
            from datetime import datetime

            try:
                when = f" at {datetime.fromtimestamp(epoch):%Y-%m-%d}"
            except OverflowError, OSError, ValueError:
                when = f" at epoch {epoch}?"
        who = row.get("device") or row.get("user") or "?"
        print(f"  {who} ({row.get('format') or '?'}): {pct}{when}")


def _show_extras(d) -> None:
    plugin_rows = d["plugin_data"]
    if plugin_rows:
        print(color("Plugin data:", C_HEADER))
        for row in plugin_rows:
            val = " ".join(str(row.get("val") or "").split())[:80]
            print(f"  {row['name']}: {val}")

    overrides = d["conversion_overrides"]
    if overrides:
        print(color("Conversion overrides:", C_HEADER))
        for row in overrides:
            print(
                f"  {row['format']}: manual override "
                f"({row.get('data_size', 0)} bytes of recipe data)"
            )


def show_book(db: CalibreDB, book_id: int, *, quiet: bool = False) -> bool:
    """Print the full record for one book. Returns False for unknown ids."""
    d = db.get_book_dossier(book_id, include_comments=True)
    if d is None:
        print(f"ERROR: no book with id {book_id} in this library.", file=sys.stderr)
        return False
    b = d["book"]

    authors = normalize_author_display(b["authors"]) if b["authors"] else "(no author)"
    series = ""
    if b["series"]:
        idx = b["series_index"]
        idx_str = f" #{series_index_value(idx):g}" if idx is not None else ""
        series = f" [{b['series']}{idx_str}]"

    if not quiet:
        print(color(f"=== Book {b['id']} ===", C_HEADER))
        print()
    print(f"{b['title']}{series}")
    print(color(f"by {authors}", C_DIM))

    print()
    facts = []
    stars = normalize_rating(b["rating"])
    if stars is not None:
        facts.append(f"rating {format_stars(stars)}")
    if b["publisher"]:
        facts.append(f"publisher {b['publisher']}")
    if b["languages"]:
        facts.append(f"languages {', '.join(b['languages'])}")
    if b.get("pages") is not None:
        facts.append(f"{b['pages']} pages")
    if b.get("size") is not None:
        facts.append(_human_size(b["size"]))
    pubdate = b.get("pubdate") or ""
    if pubdate and not pubdate.startswith(SENTINEL_DATE_PREFIXES):
        facts.append(f"published {pubdate[:10]}")
    facts.append(f"added {(b['timestamp'] or '?')[:10]}")
    facts.append(f"modified {(b['last_modified'] or '?')[:10]}")
    if b["has_cover"]:
        cover = d["cover_path"]
        facts.append("cover on disk" if cover else "cover catalogued (file missing)")
    else:
        facts.append("no cover")
    for line in textwrap.wrap(", ".join(facts), width=_TEXT_WIDTH):
        print(f"  {line}")

    if b["tags"]:
        print()
        print(f"  Tags: {', '.join(b['tags'])}")
    if vls := db.virtual_libraries_for_books([book_id])[book_id]:
        print()
        print(f"  Virtual libraries: {', '.join(vls)}")

    print()
    verification = verify_formats_for_book(db, book_id, d["formats"])
    data_files = db.list_data_files(book_id)
    page_meta = db.get_page_metadata(book_id).get(book_id)
    drift = opf_drift_for_book(db, b)
    _show_identifiers(b)
    _show_formats(d, verification)
    _show_data_files(data_files)
    _show_page_metadata(page_meta)
    _show_opf_drift(drift)
    _show_custom(d)
    _show_comments(d)
    _show_annotations(d)
    _show_progress(d)
    _show_extras(d)

    if not quiet:
        print()
        print(color("Provenance:", C_HEADER))
        print(f"  uuid: {b.get('uuid') or '?'}")
        print(f"  library: {db.db_path}")
    return True


def show_book_json(
    db: CalibreDB, ids, *, quiet: bool = False, output: str | None = None
) -> bool:
    """Emit dossiers as one JSON array (Phase 17: --book --format json).

    The machine-readable form of :func:`show_book` for phase 3's structured
    input: cquarry's ``get_book_dossier(include_comments=True)`` dicts
    verbatim (comments stay raw HTML; render through ``strip_html``), so
    the renderer adds nothing and cannot drift. Always an array, even for a
    single id, so callers never type-switch. Missing ids are reported on
    stderr and return False (the found dossiers still print), matching the
    text path's contract.
    """
    dossiers = []
    ok = True
    for book_id in ids:
        d = db.get_book_dossier(book_id, include_comments=True)
        if d is None:
            print(f"ERROR: no book with id {book_id} in this library.", file=sys.stderr)
            ok = False
            continue
        enriched = dict(d)
        enriched.setdefault("data_files", db.list_data_files(book_id))
        enriched.setdefault(
            "format_verification",
            verify_formats_for_book(db, book_id, d["formats"]),
        )
        enriched.setdefault("page_metadata", db.get_page_metadata(book_id).get(book_id))
        enriched.setdefault("opf_drift", opf_drift_for_book(db, d["book"]))
        dossiers.append(enriched)
    if dossiers:
        libraries = db.virtual_libraries_for_books([d["book"]["id"] for d in dossiers])
        for d in dossiers:
            d.setdefault("virtual_libraries", list(libraries[d["book"]["id"]]))
    # --output works on the JSON path (#102); stdout stays
    # byte-identical without it.
    emit_json(
        dossiers,
        output,
        db.db_path,
        quiet=quiet,
        indent=None if quiet else 1,
        separators=(",", ":") if quiet else None,
        ensure_ascii=True,
        default=str,
    )
    return ok
