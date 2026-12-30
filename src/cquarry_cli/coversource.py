"""`run cover-source`: source covers for coverless books (issue #45).

The 2026-10-31 TTRPG and 2026-11-01 CofD waves arrived as PDFs with no
catalogued cover (issue #34's extractor is EPUB-only by design) and were
fixed by an agent-side pipeline proven across both waves. This verb is
that pipeline: it walks every coverless book and applies one ladder, in
the issue's order, until a rung yields cover bytes:

1. **declared-epub** -- `coverfind.declared_epub_cover()` over the book's
   EPUB (its own declared cover; catches pre-3.72.0 verb imports that
   predate the phase-2 cover pass).
2. **own-file** -- the book's own MOBI-family format file (AZW3, MOBI,
   AZW, PRC, in that order) carries the publisher's embedded cover:
   `ebook-meta <file> --get-cover` extracts it read-only and the payload
   must sniff as JPEG/PNG (issue #61: three azw3 imports the ladder used
   to decline while their own files held 100-125 KB covers).
3. **page1-render** -- PDFs: `pdftoppm -f 1 -l 1 -r 150 -png -cropbox
   -singlefile`, then the gates. The -cropbox renders the CropBox, not
   the whole sheet: an oversized printer MediaBox around an inset page
   used to come out a thumbnail cover in white margins (issue #76). A
   render is catalogued only when it survives BOTH:
   the blank gate (stdlib PNG decode; a page whose modal quantized color
   covers 95%+ of the sampled grid is an empty or near-empty sheet or a
   sparse half-title, not cover art; a fully typeset title page still
   passes, the gate's named residual) and the wrapper-marker gate
   (pdftotext page 1 over the curated document-mill host list). A
   landscape render is declined as a
   likely front/back cover spread unless --spread-crop, which takes the
   right half by a SECOND render cropped in RENDER pixels measured from
   the PNG's IHDR -- the manual pipeline's recorded lesson ("measure the
   render, not the points": a points-based crop landed on the wrong half).
   When page 1 is declined by the BLANK gate exactly (issue #69: indie
   RPG PDFs whose page 1 is blank by design), ONE page-2 render runs
   through the same gates before the ladder falls on -- a wrapper or
   landscape decline, or a render failure, never re-tries, and a page-2
   win reports the `page2-render` rung.
4. **djvu-render** -- DJVUs: `ddjvu -page=1 -scale=150 -format=ppm`,
   re-encoded to PNG in stdlib (the blank gate only reads PNGs; no
   ImageMagick dependency), then the blank and landscape gates (issue
   #67). No wrapper gate (pdftotext cannot read the format) and no
   page-2 arm yet -- a blank-page-1 DJVU is a named deferred shape.
5. **sibling** -- exactly one other book sharing a case-folded author
   whose has_cover is truthy donates its catalogued cover (the indie
   two-volume shape: rules volume + art volume, the art volume's true
   cover living on the sibling's page 1). Zero covered siblings is a
   silent miss; two or more is a declined ambiguity.
6. **url** -- an explicit --url ID=URL overrides the ladder for that
   book (news's explicit-over-curated rule): the URL is fetched (network
   at --apply ONLY; the dry run plans it), direct image bytes are
   sniffed, and an HTML product page has its og:image/twitter:image
   extracted and fetched in a second request. No search API, no
   scraping beyond the one URL supplied.

Recorded trades: the ladder is render-first, so a busy art-volume page 1
that survives the gates beats the sibling rung -- every row names its
rung and source, a unique covered sibling is noted beside the render
candidate, and a wrong write is one `run cover --remove-cover` away.
The gates fail toward skipping (a declined book joins the report's
worklist), never toward writing a suspected junk cover.

The rails are the integration verbs': dry run by default (the offline
ladder is fully EVALUATED -- the renders are read-only spawns over the
files, the phase-1 ebook-meta precedent -- so the plan shows what would
be written, not what might), --apply demands a closed Calibre and a
--backup-dir outside the library, targets resolve read-only first,
usage problems exit 2, a live Calibre exits 1, and failed rows exit 1.
Declines are never failures: they are the worklist the report names.
"""

from __future__ import annotations

import http.client
import html
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import zlib

from cquarry.helpers import sniff_image_format
from cquarry.write import WritableCalibreDB

from cquarry_cli import guards, httpfetch
from cquarry_cli.coverfind import declared_epub_cover
from cquarry_cli.style import progress_bar

#: The page-1 render resolution (the manual pipeline's proven value).
_RENDER_DPI = 150

#: A page whose modal quantized color covers at least this share of the
#: sampled grid is an empty or near-empty sheet (or a sparse half-title),
#: not cover art. The code-review pass measured real renders: a dense
#: body-text page scores ~0.87 and a 12-line typeset title page ~0.985,
#: so 0.95 declines the sparse shapes while a fully typeset or dense page
#: still passes (the gate's named residual: the dry run is where a human
#: sees it). A 0.99 cut kept title pages; below ~0.9 the gate starts
#: eating legitimately flat cover art.
_BLANK_MODAL_SHARE = 0.95

#: The document-mill hosts whose download banners render on page 1 (the
#: ilide/pdfcoffee shapes the issue names, plus the siblings the same
#: rips surface). Grows as shapes do (the _IMPRINT_TAG precedent). A hit
#: declines the render rung: the cost of a false positive is one skipped
#: auto-cover, never a wrong one.
_WRAPPER_MARKERS: tuple[str, ...] = (
    "ilide",
    "pdfcoffee",
    "vdoc.pub",
    "dokumen.pub",
    "idoc.pub",
    "pdfslide",
    "123docz",
    "kipdf",
    "docplayer",
    "studylib",
)

#: The per-URL ceiling. A cover image is kilobytes; a product page plus
#: its og:image is a handful of requests. --timeout overrides (shared
#: with news, whose default is much larger because editions are huge).
_DEFAULT_URL_TIMEOUT = 60

#: A fetched body larger than this is not a cover (a wrong URL that
#: downloaded an album or a full edition is cut off, not stored).
_MAX_FETCH_BYTES = 32 * 1024 * 1024

#: Retail and publisher sites 403 the default Python-urllib agent;
#: calibre's own recipes carry browser user-agents for the same reason.
_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "cquarry cover-source"
)

_OG_IMAGE_RE = re.compile(
    r"<meta[^>]+(?:property|name)=[\"'](?:og:image|twitter:image)[\"'][^>]+"
    r"content=[\"']([^\"']+)[\"']",
    re.IGNORECASE,
)
# The attribute order is sometimes reversed (content before property).
_OG_IMAGE_ALT_RE = re.compile(
    r"<meta[^>]+content=[\"']([^\"']+)[\"'][^>]+"
    r"(?:property|name)=[\"'](?:og:image|twitter:image)[\"']",
    re.IGNORECASE,
)


class _FetchError(Exception):
    """One URL rung failure (a report row's detail, never a traceback)."""


# --- the page-1 render (PDF rung) -----------------------------------

#: The spawns are module seams: the tests mock these two, the live class
#: exercises the real binaries (skipUnless they are installed; CI has no
#: poppler).


def _run_pdftoppm(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, capture_output=True, text=True, errors="replace", timeout=300
    )


def _run_pdftotext(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, capture_output=True, text=True, errors="replace", timeout=120
    )


def _render_pdf_page(
    pdf: str, page: int, workdir: str, crop: tuple[int, int] | None = None
):
    """One pdftoppm render of `page`; (bytes, detail) where bytes is None
    on any failure and detail names it. `crop` is (x_offset, width) in
    RENDER pixels -- the spread-crop's second pass, measured from the
    first render's IHDR (the manual pipeline's recorded lesson: never
    from the PDF's points)."""
    prefix = f"{workdir}/page{page}"
    cmd = [
        "pdftoppm",
        "-f",
        str(page),
        "-l",
        str(page),
        "-r",
        str(_RENDER_DPI),
        "-png",
        # Render the CropBox, not the full MediaBox sheet (issue #76):
        # the flag rides the base cmd so the spread-crop's second pass
        # shares the first render's geometry and its IHDR coordinates.
        "-cropbox",
        "-singlefile",
    ]
    if crop is not None:
        cmd += ["-x", str(crop[0]), "-W", str(crop[1])]
    cmd += [pdf, prefix]
    try:
        proc = _run_pdftoppm(cmd)
    except subprocess.TimeoutExpired:
        return None, "pdftoppm timed out"
    except OSError as e:
        return None, f"pdftoppm failed: {e}"
    out = f"{prefix}.png"
    if proc.returncode != 0:
        # Squashed: poppler's syntax errors are multi-line and the row
        # layout is one line per book.
        return None, " ".join((proc.stderr or "pdftoppm failed").split())[:160]
    try:
        with open(out, "rb") as f:
            return f.read(), ""
    except OSError as e:
        return None, f"render unreadable: {e}"


# --- the own-file extract (MOBI-family rung) --------------------------

#: The spawns are module seams: the tests mock this one (CI has no
#: calibre binaries, and the spawn itself is the only binary check --
#: the render rung's shape; a missing ebook-meta is a decline detail,
#: never a crash).

#: The MOBI-family containers whose embedded cover IS the declared art
#: (the publisher put it there), most-specific first (issue #61).
_OWN_FILE_FORMATS = ("AZW3", "MOBI", "AZW", "PRC")


def _run_ebook_meta(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, capture_output=True, text=True, errors="replace", timeout=120
    )


def _embedded_cover(fmt_path: str, workdir: str) -> tuple[bytes | None, str]:
    """One own-file extraction: `ebook-meta <file> --get-cover` into the
    workdir, read back and sniffed (issue #61). (bytes, "") on success;
    (None, detail) on any miss -- a failed spawn (a missing binary lands
    here, the render rung's shape), a file with no embedded cover, or a
    payload that is not a JPEG/PNG. Read-only over the book's format
    file; the ladder continues on a miss."""
    target = os.path.join(workdir, "owncover")
    try:
        os.unlink(target)
    except OSError:
        pass
    try:
        proc = _run_ebook_meta(["ebook-meta", fmt_path, "--get-cover", target])
    except subprocess.TimeoutExpired:
        return None, "ebook-meta timed out"
    except OSError as e:
        return None, f"ebook-meta failed: {e}"
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()
        detail = tail[-1] if tail else f"exit {proc.returncode}"
        return None, f"ebook-meta failed: {' '.join(detail.split())[:160]}"
    try:
        with open(target, "rb") as f:
            data = f.read()
    except OSError:
        return None, "no embedded cover in the file"
    if not data or sniff_image_format(data) is None:
        return None, "extracted payload is not a JPEG/PNG"
    return data, ""


# --- the DJVU render rung (issue #67) ---------------------------------


def _run_ddjvu(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, capture_output=True, text=True, errors="replace", timeout=300
    )


def _parse_ppm(data: bytes) -> tuple[int, int, bytes] | None:
    """(width, height, raw RGB rows) from a binary PPM (P6, maxval 255),
    or None when the bytes are not one the rung can use (16-bit, truncated,
    garbage): the rung declines, never a crash. The header grammar allows
    whitespace runs and `#` comments between the fields, and exactly one
    whitespace byte before the raster."""
    if data[:2] != b"P6":
        return None
    pos = 2
    values: list[int] = []
    while len(values) < 3:
        while pos < len(data) and data[pos : pos + 1].isspace():
            pos += 1
        if pos < len(data) and data[pos : pos + 1] == b"#":
            while pos < len(data) and data[pos : pos + 1] not in (b"\n", b"\r"):
                pos += 1
            continue
        start = pos
        while pos < len(data) and data[pos : pos + 1].isdigit():
            pos += 1
        if pos == start:
            return None
        values.append(int(data[start:pos]))
    if pos >= len(data) or not data[pos : pos + 1].isspace():
        return None
    pos += 1
    width, height, maxval = values
    if width <= 0 or height <= 0 or maxval == 0 or maxval > 255:
        return None
    need = width * height * 3
    raw = data[pos : pos + need]
    if len(raw) < need:
        return None
    return width, height, raw


def _encode_png(width: int, height: int, raw: bytes) -> bytes:
    """An 8-bit RGB PNG from raw rows, filter type 0 (the stdlib twin of
    the blank gate's decoder: ddjvu writes PPM, and every gate and the
    sniff below read PNG, so the rung re-encodes in stdlib rather than
    growing an ImageMagick dependency)."""
    stride = width * 3

    def chunk(ctype: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body))
            + ctype
            + body
            + struct.pack(">I", zlib.crc32(ctype + body) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(
        b"".join(b"\x00" + raw[y * stride : (y + 1) * stride] for y in range(height))
    )
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", idat)
        + chunk(b"IEND", b"")
    )


def _render_djvu_page1(djvu: str, workdir: str, crop: tuple[int, int] | None = None):
    """One ddjvu page-1 render (150% scale, the issue's hand recipe) as
    PPM, re-encoded to PNG; (bytes, detail) where bytes is None on any
    failure. `crop` is (x_offset, width) in RENDER pixels, sliced from
    the PPM raster before the encode -- the --spread-crop second pass,
    measured from the first render ("measure the render, not the
    points", the PDF rung's recorded lesson)."""
    out = f"{workdir}/djvu1.ppm"
    cmd = [
        "ddjvu",
        "-page=1",
        "-scale=150",
        "-format=ppm",
        djvu,
        out,
    ]
    try:
        proc = _run_ddjvu(cmd)
    except subprocess.TimeoutExpired:
        return None, "ddjvu timed out"
    except OSError as e:
        return None, f"ddjvu failed: {e}"
    if proc.returncode != 0:
        # Squashed like the poppler detail: multi-line stderr, one-line rows.
        return None, " ".join((proc.stderr or "ddjvu failed").split())[:160]
    try:
        with open(out, "rb") as f:
            ppm = f.read()
    except OSError as e:
        return None, f"render unreadable: {e}"
    parsed = _parse_ppm(ppm)
    if parsed is None:
        return None, "djvu render is not a readable PPM"
    width, height, raw = parsed
    if crop is not None:
        x, w = crop
        x = max(0, min(x, width))
        w = max(1, min(w, width - x))
        stride = width * 3
        raw = b"".join(
            raw[y * stride + x * 3 : y * stride + (x + w) * 3] for y in range(height)
        )
        return _encode_png(w, height, raw), ""
    return _encode_png(width, height, raw), ""


# --- the blank gate (stdlib PNG walk) --------------------------------


def _png_dimensions(data: bytes) -> tuple[int, int] | None:
    """(width, height) from a PNG's IHDR, or None. This is "measure the
    render, not the points": the spread crop's geometry comes from the
    rendered bytes themselves (cquarry's get_image_size is the same
    answer for a path; the render is already in memory here)."""
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    try:
        width, height = struct.unpack(">II", data[16:24])
    except struct.error:
        return None
    return width, height


def _png_samples(data: bytes) -> list[tuple[int, int, int]] | None:
    """A grid of RGB samples from an 8-bit non-interlaced PNG (palette
    and gray expanded, alpha dropped). None when the bytes are not a PNG
    this walker understands (16-bit, interlaced, truncated, not a PNG):
    the blank gate then stands down rather than guessing."""
    if len(data) < 8 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    width = height = None
    palette: list[tuple[int, int, int]] = []
    idat: list[bytes] = []
    pos = 8
    try:
        while pos + 8 <= len(data):
            (length,) = struct.unpack(">I", data[pos : pos + 4])
            ctype = data[pos + 4 : pos + 8]
            body = data[pos + 8 : pos + 8 + length]
            pos += 12 + length
            if ctype == b"IHDR":
                width, height, depth, color, _comp, _filt, interlace = struct.unpack(
                    ">IIBBBBB", body
                )
                if depth != 8 or interlace != 0 or color not in (0, 2, 3, 4, 6):
                    return None
            elif ctype == b"PLTE":
                palette = [
                    (body[i], body[i + 1], body[i + 2])
                    for i in range(0, len(body) - 2, 3)
                ]
            elif ctype == b"IDAT":
                idat.append(body)
            elif ctype == b"IEND":
                break
        if not width or not height or not idat:
            return None
        raw = zlib.decompress(b"".join(idat))
    except struct.error, zlib.error, ValueError:
        return None

    bpp = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color]
    stride = width * bpp

    def _paeth(a: int, b: int, c: int) -> int:
        p = a + b - c
        pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
        if pa <= pb and pa <= pc:
            return a
        if pb <= pc:
            return b
        return c

    # Unfilter in place, row by row (filters: None, Sub, Up, Average,
    # Paeth). The full walk is required -- Sub/Average mix leftward
    # bytes, so the sampled grid cannot skip the sequential repair.
    expected = (stride + 1) * height
    if len(raw) < expected:
        return None
    prior = bytearray(stride)
    step = max(1, min(width, height) // 64)
    samples: list[tuple[int, int, int]] = []
    off = 0
    for y in range(height):
        ftype = raw[off]
        row = bytearray(raw[off + 1 : off + 1 + stride])
        off += 1 + stride
        if ftype == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                row[i] = (row[i] + prior[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + prior[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                upleft = prior[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + _paeth(left, prior[i], upleft)) & 0xFF
        if y % step == 0:
            for x in range(0, width, step):
                px = x * bpp
                if color == 2:
                    samples.append((row[px], row[px + 1], row[px + 2]))
                elif color == 0:
                    g = row[px]
                    samples.append((g, g, g))
                elif color == 3:
                    samples.append(
                        palette[row[px]] if row[px] < len(palette) else (0, 0, 0)
                    )
                elif color == 4:
                    g = row[px]
                    samples.append((g, g, g))
                else:
                    samples.append((row[px], row[px + 1], row[px + 2]))
        prior = row
    return samples


def _is_blank_render(data: bytes) -> bool | None:
    """The blank gate: True when the render's modal quantized color
    covers the grid (a text page or an empty sheet), False when real art
    is present, None when the bytes are not a PNG we can walk (the gate
    stands down; the marker gate still applies)."""
    samples = _png_samples(data)
    if samples is None:
        return None
    counts: dict[tuple[int, int, int], int] = {}
    for rgb in samples:
        key = (rgb[0] >> 3, rgb[1] >> 3, rgb[2] >> 3)
        counts[key] = counts.get(key, 0) + 1
    return max(counts.values()) / len(samples) >= _BLANK_MODAL_SHARE


def _page_markers(pdf: str, page: int) -> str:
    """The first wrapper-host marker on one page's text layer, or ""."""
    try:
        proc = _run_pdftotext(["pdftotext", "-f", str(page), "-l", str(page), pdf, "-"])
    except subprocess.TimeoutExpired, OSError:
        return ""
    if proc.returncode != 0:
        return ""
    text = (proc.stdout or "").casefold()
    for marker in _WRAPPER_MARKERS:
        if marker in text:
            return marker
    return ""


# --- the sibling rung -------------------------------------------------


def _fold(name: str) -> str:
    return (name or "").strip().casefold()


def _sibling_index(all_books: list[dict]) -> dict:
    """One walk of the library, shaped for the sibling rung: the covered
    books in library order plus a folded-author -> covered-id sets map.
    The plan builds this once instead of rescanning every book per
    coverless target (#87: the old shape was O(N^2) over the library)."""
    covered = [b for b in all_books if b["has_cover"]]
    by_author: dict[str, set[int]] = {}
    for other in covered:
        for a in other["authors"] or []:
            key = _fold(a)
            if key:
                by_author.setdefault(key, set()).add(other["id"])
    return {"covered": covered, "by_author": by_author}


def _covered_siblings(index: dict, book: dict) -> list[dict]:
    """Other books sharing at least one case-folded author whose
    has_cover is truthy (the engine's any-author matching semantics);
    answered from the plan's prebuilt index, library order preserved."""
    mine = {_fold(a) for a in (book["authors"] or [])} - {""}
    if not mine:
        return []
    matched: set[int] = set()
    for key in mine:
        matched |= index["by_author"].get(key, set())
    matched.discard(book["id"])
    if not matched:
        return []
    return [b for b in index["covered"] if b["id"] in matched]


# --- the url rung -----------------------------------------------------


def _fetch_url(url: str, timeout: int) -> bytes:
    """One URL rung: direct image bytes when the body sniffs as JPEG/PNG;
    an HTML product page's og:image/twitter:image fetched in a second
    request otherwise. Raises _FetchError with a row-detail reason. The
    internal-address policy follows the chain's own origin (#535): a
    chain the caller started at an explicit internal URL may stay
    internal; a public origin's hops never reach one."""
    origin_internal = httpfetch.internal_literal(urllib.parse.urlsplit(url).hostname)
    data, ctype = _http_get(url, timeout, internal_origin=origin_internal)
    if sniff_image_format(data) is not None:
        return data
    head = data[:256].lstrip()
    looks_html = ctype.startswith("text/html") or head.startswith(b"<")
    if not looks_html:
        raise _FetchError(f"not an image ({ctype or 'unknown type'}); and not HTML")
    page = data[: 2 * 1024 * 1024].decode("latin-1", "replace")
    match = _OG_IMAGE_RE.search(page) or _OG_IMAGE_ALT_RE.search(page)
    if match is None:
        raise _FetchError("page carries no og:image/twitter:image")
    # Signed CDN URLs carry &amp; in the raw markup; the attribute value
    # is HTML, the fetch URL is not.
    raw = html.unescape(match.group(1).strip())
    try:
        image_url = urllib.parse.urljoin(url, raw)
    except ValueError as e:
        raise _FetchError(f"unusable og:image url {raw[:120]!r}: {e}") from None
    data, _ = _http_get(
        image_url, timeout, internal_origin=origin_internal, untrusted=True
    )
    if sniff_image_format(data) is None:
        raise _FetchError(f"og:image is not a JPEG/PNG ({image_url[:120]})")
    return data


def _http_get(
    url: str,
    timeout: int,
    *,
    internal_origin: bool = False,
    untrusted: bool = False,
) -> tuple[bytes, str]:
    try:
        scheme = urllib.parse.urlsplit(url).scheme.lower()
    except ValueError as e:
        # A URL that breaks urlsplit itself (unbalanced brackets, a
        # non-normalizing netloc) is a row detail, never a traceback.
        raise _FetchError(f"only http/https fetches are allowed: {e}") from None
    if scheme not in ("http", "https"):
        # The url rung fetches untrusted content -- a --url argument and
        # whatever og:image an HTML product page names -- so a file://
        # (or any non-web scheme) is a local-file read, not a fetch
        # (#87; the plugin gate's twin shipped in 3.98.1).
        raise _FetchError(
            f"only http/https fetches are allowed (got {scheme or 'no'} scheme)"
        )
    if untrusted and not internal_origin:
        # An og:image extracted from a remote page names its own target
        # (#535): an internal one is refused before any connection.
        reason = httpfetch.internal_host_reason(urllib.parse.urlsplit(url).hostname)
        if reason:
            raise _FetchError(f"fetch refused: {reason}")
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    try:
        with httpfetch.open_http(
            request, timeout=timeout, internal_origin=internal_origin
        ) as resp:
            ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip()
            data = resp.read(_MAX_FETCH_BYTES + 1)
    except (
        urllib.error.URLError,
        http.client.HTTPException,
        OSError,
        ValueError,
    ) as e:
        # HTTPException is the truncated-chunked-body class (IncompleteRead)
        # and the malformed-status class (BadStatusLine): neither is an
        # OSError, and both are row details, never tracebacks.
        raise _FetchError(f"fetch failed: {e}") from None
    if len(data) > _MAX_FETCH_BYTES:
        raise _FetchError(f"body over {_MAX_FETCH_BYTES >> 20} MB; not a cover")
    return data, ctype


def _parse_urls(raw_urls: list[str], db) -> dict[int, str]:
    """--url ID=URL entries as {book_id: url}; unknown ids refuse here
    (read-only, before anything opens writable)."""
    known = set(db.all_ids())
    out: dict[int, str] = {}
    for raw in raw_urls:
        bid, sep, url = raw.partition("=")
        if not sep or not bid.strip().isdigit() or not url.strip():
            raise ValueError(f"--url wants ID=URL, got {raw!r}")
        book = int(bid)
        if book not in known:
            raise ValueError(f"unknown book id {book} (--url {raw!r})")
        try:
            parts = urllib.parse.urlsplit(url.strip())
            usable = parts.scheme.lower() in ("http", "https") and parts.hostname
        except ValueError:
            usable = False
        if not usable:
            raise ValueError(f"--url wants an http or https address, got {raw!r}")
        out[book] = url.strip()
    return out


# --- the ladder -------------------------------------------------------


def plan_cover_source(db, args) -> list[dict]:
    """The full ladder, evaluated. Every offline rung runs here (the
    renders are read-only spawns; the phase-1 ebook-meta precedent), so
    the dry run shows the cover each book WOULD get; the url rung is
    planned only (network at --apply). Raises ValueError on usage
    problems (bad --url entries, unknown ids, a bad search expression)."""
    from cquarry_cli.targets import resolve_targets

    url_overrides = _parse_urls(getattr(args, "url", None) or [], db)

    # One walk feeds the coverless target list AND the sibling index;
    # the rungs answer from the index, never from a fresh scan (#87).
    all_books = db.get_all_books()
    coverless = [b for b in all_books if not b["has_cover"]]
    index = _sibling_index(all_books)
    if getattr(args, "search", None) or getattr(args, "ids", None):
        wanted = set(resolve_targets(db, args))
        books = [b for b in coverless if b["id"] in wanted]
    else:
        books = coverless

    spread = bool(getattr(args, "spread_crop", False))
    rows: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="cquarry_covers_") as workdir:
        quiet_bar = bool(
            getattr(args, "quiet", False) or getattr(args, "format", None) == "json"
        )
        with progress_bar(len(books), "Sourcing covers", quiet=quiet_bar) as bar:
            for book in books:
                rows.append(_plan_one(db, book, spread, workdir, index))
                bar.update(1)
    # The url overrides join last (they may name covered books too) and
    # win over whatever the ladder found for their book.
    by_id = {r["book"]: r for r in rows}
    for bid, url in url_overrides.items():
        row = {
            "book": bid,
            "title": (db.get_book(bid) or {}).get("title", ""),
            "action": "fetch_url",
            "rung": "url",
            "detail": url,
            "data": None,
        }
        if bid in by_id:
            row["ladder"] = {k: by_id[bid].get(k) for k in ("action", "rung", "detail")}
            rows[rows.index(by_id[bid])] = row
        else:
            rows.append(row)
    return rows


def _plan_one(db, book: dict, spread: bool, workdir: str, index: dict) -> dict:
    """One book's ladder evaluation. `data` rides the row when a rung
    produced cover bytes (the apply pass writes it; the dry run never
    does). Rungs run in the issue's order (declared-epub, own-file,
    page1-render with the page-2 arm, djvu-render, sibling, url) and the
    first one yielding bytes wins; a rung with nothing contributes its
    reason to `notes` and the ladder CONTINUES (the sibling rung rescues
    what the gates skip). Row actions: set_cover (a sourced cover) or
    declined (every rung missed, or none applied -- either way the
    worklist)."""
    row = {
        "book": book["id"],
        "title": book["title"],
        "action": "declined",
        "rung": None,
        "detail": "",
        "notes": [],
        "data": None,
    }

    # Rung 1: the EPUB's own declared cover (free, deterministic).
    formats = db.get_formats(book["id"]) or {}
    epub = formats.get("EPUB")
    if epub is not None:
        data = declared_epub_cover(epub["path"])
        if data is not None:
            row.update(
                action="set_cover",
                rung="declared-epub",
                detail=f"{len(data) >> 10} KB from the EPUB's declared cover",
                data=data,
            )
            return row
        row["notes"].append("no declared EPUB cover")

    # Rung 2: the book's own MOBI-family file carries the publisher's
    # embedded cover (issue #61); every family format present is tried,
    # first extraction that sniffs clean wins.
    for fmt in _OWN_FILE_FORMATS:
        own = formats.get(fmt)
        if own is None:
            continue
        data, detail = _embedded_cover(own["path"], workdir)
        if data is not None:
            after = f" (after: {'; '.join(row['notes'])})" if row["notes"] else ""
            row.update(
                action="set_cover",
                rung="own-file",
                detail=(
                    f"{len(data) >> 10} KB from the {fmt} file's embedded cover{after}"
                ),
                data=data,
            )
            return row
        row["notes"].append(f"{fmt}: {detail}")

    # Rung 3: the PDF render behind the blank, wrapper, and landscape
    # gates; a page-1 BLANK decline arms the issue-#69 page-2 render.
    pdf = formats.get("PDF")
    if pdf is not None:
        data, detail, rung = _plan_render(pdf["path"], spread, workdir)
        if data is not None:
            siblings = _covered_siblings(index, book)
            note = ""
            if len(siblings) == 1:
                note = f"; sibling cover also available: #{siblings[0]['id']}"
            after = f" (after: {'; '.join(row['notes'])})" if row["notes"] else ""
            row.update(
                action="set_cover",
                rung=rung,
                detail=detail + note + after,
                data=data,
            )
            return row
        if detail:
            row["notes"].append(detail)

    # Rung 4: the DJVU page-1 render behind the blank and landscape
    # gates (issue #67). No wrapper gate (pdftotext cannot read the
    # format) and no page-2 arm -- a blank-page-1 DJVU is the named
    # deferred shape; the ladder continues to the sibling rung.
    djvu = formats.get("DJVU")
    if djvu is not None:
        data, detail = _plan_djvu(djvu["path"], spread, workdir)
        if data is not None:
            siblings = _covered_siblings(index, book)
            note = ""
            if len(siblings) == 1:
                note = f"; sibling cover also available: #{siblings[0]['id']}"
            after = f" (after: {'; '.join(row['notes'])})" if row["notes"] else ""
            row.update(
                action="set_cover",
                rung="djvu-render",
                detail=detail + note + after,
                data=data,
            )
            return row
        if detail:
            row["notes"].append(detail)

    # Rung 5: the unique covered sibling donates its cover.
    siblings = _covered_siblings(index, book)
    if len(siblings) == 1:
        data = db.get_cover_bytes(siblings[0]["id"])
        if data is not None:
            after = f" (after: {'; '.join(row['notes'])})" if row["notes"] else ""
            row.update(
                action="set_cover",
                rung="sibling",
                detail=(
                    f"#{siblings[0]['id']} {siblings[0]['title']}"
                    f" ({len(data) >> 10} KB){after}"
                ),
                data=data,
            )
            return row
        row["notes"].append(f"covered sibling #{siblings[0]['id']} has no cover file")
    elif len(siblings) > 1:
        ids = ", ".join(f"#{s['id']}" for s in siblings[:6])
        row["notes"].append(
            f"{len(siblings)} covered siblings share the author ({ids}); ambiguous"
        )

    row["action"] = "declined"
    row["rung"] = "ladder"
    row["detail"] = "; ".join(row["notes"]) or (
        "no declared EPUB cover, no PDF/DJVU to render, no covered sibling"
    )
    return row


def _gated_render(
    pdf_path: str, page: int, spread: bool, workdir: str
) -> tuple[bytes | None, str, bool]:
    """One gated render of `page`. (bytes, detail, False) when a render
    survived the gates; (None, reason, blank) when declined or failed,
    where blank is True only for the blank-gate decline -- the one class
    the issue-#69 page-2 arm retries. The other declines (a wrapper
    banner, a landscape spread, an unreadable render, a spawn failure)
    are terminal for the rung."""
    data, detail = _render_pdf_page(pdf_path, page, workdir)
    if data is None:
        return None, detail, False
    size = _png_dimensions(data)
    if size is None:
        return None, "render is not a readable PNG", False
    width, height = size
    if _is_blank_render(data):
        return None, f"page-{page} is blank (modal color over the grid)", True
    marker = _page_markers(pdf_path, page)
    if marker:
        return None, f"wrapper banner on page {page}: {marker}", False
    if width > height and not spread:
        return (
            None,
            f"page-{page} is landscape ({width}x{height}; likely a cover "
            "spread): re-run with --spread-crop to take the right half",
            False,
        )
    if width > height:
        half = width // 2
        data, detail = _render_pdf_page(
            pdf_path, page, workdir, crop=(half, width - half)
        )
        if data is None:
            return None, detail, False
        return (
            data,
            f"page-{page} spread crop, right half "
            f"({width - half}x{height} of {width}x{height}, "
            f"{len(data) >> 10} KB)",
            False,
        )
    return data, f"page-{page} render ({width}x{height}, {len(data) >> 10} KB)", False


def _plan_render(
    pdf_path: str, spread: bool, workdir: str
) -> tuple[bytes | None, str, str]:
    """The gated PDF render rung (issue #69's page-2 arm included).
    Returns (bytes, detail, rung) on a pass -- `page1-render`, or
    `page2-render` when the page-1 blank decline armed the retry -- and
    (None, reason, "page1-render") when declined or failed, with both
    reasons composed when the page-2 retry also missed."""
    data, detail, blank = _gated_render(pdf_path, 1, spread, workdir)
    if data is not None:
        return data, detail, "page1-render"
    if blank:
        data2, detail2, _ = _gated_render(pdf_path, 2, spread, workdir)
        if data2 is not None:
            return data2, f"{detail2} (page-1 was blank)", "page2-render"
        tail = detail2.removeprefix("page-2 ")
        return None, f"{detail}; page-2 {tail}", "page1-render"
    return None, detail, "page1-render"


def _plan_djvu(djvu_path: str, spread: bool, workdir: str) -> tuple[bytes, str]:
    """The gated DJVU page-1 render (issue #67). The blank and landscape
    gates run exactly as the PDF rung's; there is no wrapper gate
    (pdftotext cannot read the format) and no page-2 arm (a blank-page-1
    DJVU is the named deferred shape)."""
    data, detail = _render_djvu_page1(djvu_path, workdir)
    if data is None:
        return None, detail
    size = _png_dimensions(data)
    if size is None:
        return None, "djvu render is not a readable PNG"
    width, height = size
    if _is_blank_render(data):
        return None, "djvu page-1 is blank (modal color over the grid)"
    if width > height and not spread:
        return (
            None,
            f"djvu page-1 is landscape ({width}x{height}; likely a cover "
            "spread): re-run with --spread-crop to take the right half",
        )
    if width > height:
        half = width // 2
        data, detail = _render_djvu_page1(djvu_path, workdir, crop=(half, width - half))
        if data is None:
            return None, detail
        return data, (
            f"djvu page-1 spread crop, right half "
            f"({width - half}x{height} of {width}x{height}, "
            f"{len(data) >> 10} KB)"
        )
    return data, f"djvu page-1 render ({width}x{height}, {len(data) >> 10} KB)"


# --- the verb ---------------------------------------------------------


def _print_plan(rows: list[dict], args) -> None:
    counts = _counts(rows)
    if getattr(args, "format", None) == "json":
        print(
            json.dumps(
                {"plan": {"rows": [_public(r) for r in rows], "counts": counts}},
                indent=2,
                ensure_ascii=False,
            )
        )
        return
    if getattr(args, "quiet", False):
        return
    print(
        f"cover-source plan ({len(rows)} coverless/override book(s), "
        f"{counts['set_cover']} sourced):"
    )
    for r in rows:
        line = f"  #{r['book']} {r['action']}"
        if r.get("rung"):
            line += f" [{r['rung']}]"
        if r.get("detail"):
            line += f" {r['detail']}"
        if r.get("ladder"):
            line += f" (ladder said: {r['ladder']['action']})"
        print(line)
    print(
        "\nDry run: the ladder is evaluated (read-only), nothing written. "
        "Pass --apply to write the sourced covers (Calibre closed, "
        "--backup-dir outside the library)."
    )


def _counts(rows: list[dict]) -> dict[str, int]:
    counts = {"set_cover": 0, "declined": 0, "fetch_url": 0, "failed": 0}
    for r in rows:
        counts[r["action"]] = counts.get(r["action"], 0) + 1
    return counts


def _public(row: dict) -> dict:
    """The JSON row: everything but the cover bytes."""
    return {k: v for k, v in row.items() if k != "data"}


def run_cover_source(db, args, *, apply: bool, before_apply=None) -> int:
    # #315: a non-positive --timeout is usage (exit 2, news.py's door);
    # 0 used to fall through to the default and a negative value failed
    # per row only after the backup existed.
    timeout = getattr(args, "timeout", None)
    if timeout is not None and timeout <= 0:
        print("ERROR: --timeout must be positive.", file=sys.stderr)
        return 2
    try:
        rows = plan_cover_source(db, args)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if not apply:
        _print_plan(rows, args)
        return 0
    if before_apply and (rc := before_apply()):
        return rc
    timeout = getattr(args, "timeout", None) or _DEFAULT_URL_TIMEOUT
    # The door above has already refused <= 0; None rides the default.
    applied = failed = 0
    for row in rows:
        if row["action"] == "fetch_url":
            try:
                row["data"] = _fetch_url(row["detail"], timeout)
                row["detail"] += f" ({len(row['data']) >> 10} KB fetched)"
            except _FetchError as e:
                row["action"] = "failed"
                row["detail"] = f"{row['detail']}: {e}"
                failed += 1
                continue
            # Fetched bytes write exactly like a ladder-sourced cover.
            row["action"] = "set_cover"
        if row["action"] != "set_cover" or row["data"] is None:
            continue
        try:
            with WritableCalibreDB(db.db_path) as wdb:
                with wdb.batch():
                    wdb.set_cover(row["book"], row["data"])
        except Exception as e:
            row["action"] = "failed"
            row["detail"] = f"write failed: {guards.write_error(e)}"
            failed += 1
            continue
        applied += 1
    counts = _counts(rows)
    if getattr(args, "format", None) == "json":
        print(
            json.dumps(
                {
                    "results": [_public(r) for r in rows],
                    "applied": applied,
                    "declined": counts["declined"],
                    "failed": failed,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    elif getattr(args, "quiet", False):
        for r in rows:
            if r["action"] == "failed":
                print(
                    f"ERROR: #{r['book']} [{r['rung']}]: {r['detail']}", file=sys.stderr
                )
    else:
        print(
            f"Cover-source: {applied} applied, {counts['declined']} declined, "
            f"{failed} failed."
        )
        for r in rows:
            if r["action"] in ("declined", "failed"):
                print(f"  #{r['book']} {r['action']} [{r['rung']}]: {r['detail']}")
        if counts["declined"] and not failed:
            print(
                "The declined books are the worklist: source them by hand "
                "(run cover --cover FILE) or with --url ID=URL."
            )
    return 1 if failed else 0
