"""Compare two copies of a PDF page by page (``cquarry check pdf-pair``, #380).

``check pdf`` judges one file and ``reconcile`` compares metadata; neither
shows that a stamped or repaired PDF still holds the source's pages. This
command compares a source with a candidate and changes neither:

  structure  each page's objects (contents, resources, boxes, annotations),
             read through ``qpdf --json`` with stream bytes hashed after
             Flate decompression, so renumbering or recompressing objects
             is not a difference
  document   bookmarks, forms, page labels and the other catalog entries
  text       every page's extracted text (``pdftotext``)
  raster     rendered pages at a stated resolution (``pdftoppm``), a sample
             by default. Equal rasters are supporting evidence only

Metadata (the Info dictionary and XMP) is reported apart from the pages.
The result is ``identical`` (same bytes), ``preserved`` (the structure of
every page and the document entries match), ``changed``, or ``unproven``
when the structure could not be compared and nothing else differed. Only
the first two exit 0. ``--json FILE`` writes the receipt, which is bound to
both files' SHA-256 digests.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zlib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from cquarry_cli import acquisition
from cquarry_cli.intake.check_pdf import sniff_header
from cquarry_cli.intake.common import (
    file_operand,
    invoke,
    report_db_path,
    resolve_db_path,
)
from cquarry_cli.output import open_output

SCHEMA = "pdf-comparison/1"

#: The results that prove the candidate kept the source's pages.
PROVEN = ("identical", "preserved")

DEFAULT_DPI = 40
DEFAULT_TIMEOUT = 600
RASTER_SAMPLE = 12

_REF = re.compile(r"\d+ \d+ R\Z")
_INHERITED = ("/Resources", "/MediaBox", "/CropBox", "/Rotate")
#: Page entries that point back into the document or carry editor data.
#: They are named in the coverage when present, never silently dropped.
_PAGE_SKIPPED = ("/B", "/LastModified", "/Metadata", "/PieceInfo", "/StructParents")
#: Catalog entries compared elsewhere, or that describe the file itself.
_CATALOG_SKIPPED = ("/Type", "/Pages", "/Metadata", "/Version", "/Extensions")
#: A traversal this long means a pathological object graph.
_MAX_NODES = 2_000_000


class Unavailable(Exception):
    """A comparison method could not produce evidence for a file."""


def _tool_version(command: list[str]) -> str | None:
    try:
        proc = subprocess.run(
            command, capture_output=True, text=True, errors="replace", timeout=20
        )
    except OSError, subprocess.TimeoutExpired:
        return None
    lines = (proc.stdout or proc.stderr).strip().splitlines()
    return lines[0].strip() if lines else None


def _capture(command: list[str], timeout: int, ok=(0,)) -> bytes:
    try:
        proc = subprocess.run(command, capture_output=True, timeout=timeout)
    except FileNotFoundError:
        raise Unavailable(f"{command[0]} is not installed") from None
    except subprocess.TimeoutExpired:
        raise Unavailable(f"{command[0]} timed out after {timeout} s") from None
    except OSError as exc:
        raise Unavailable(f"{command[0]} failed: {exc}") from exc
    if proc.returncode not in ok:
        detail = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        reason = detail[-1] if detail else f"exit {proc.returncode}"
        raise Unavailable(f"{command[0]} failed: {reason}")
    return proc.stdout


# --- structure ---------------------------------------------------------------


def _stream_digest(entry: dict) -> str:
    """Hash a stream's content. A plain Flate stream is hashed decompressed,
    so it equals the same bytes stored uncompressed; every other filter is
    hashed as stored, with its filter chain."""
    info = entry.get("dict") or {}
    filters = info.get("/Filter")
    if isinstance(filters, str):
        filters = [filters]
    filters = list(filters or [])
    raw, plain = hashlib.sha256(), hashlib.sha256()
    inflate = zlib.decompressobj() if filters == ["/FlateDecode"] else None
    try:
        with open(entry["datafile"], "rb") as stream:
            while chunk := stream.read(1024 * 1024):
                raw.update(chunk)
                if inflate is not None:
                    try:
                        # Bounded, so a hostile stream can't fill memory.
                        while chunk:
                            plain.update(inflate.decompress(chunk, 1024 * 1024))
                            chunk = inflate.unconsumed_tail
                    except zlib.error:
                        inflate = None
    except (OSError, KeyError) as exc:
        raise Unavailable(f"stream data is missing: {exc}") from exc
    if inflate is not None and inflate.eof:
        return f"data:{plain.hexdigest()}"
    if not filters:
        return f"data:{raw.hexdigest()}"
    return f"{'+'.join(map(str, filters))}:{raw.hexdigest()}"


class _Document:
    """One PDF's object graph, as qpdf reports it."""

    def __init__(self, objects: dict):
        self.trailer = (objects.get("trailer") or {}).get("value") or {}
        self.objects = {
            key.removeprefix("obj:"): value
            for key, value in objects.items()
            if key != "trailer"
        }
        self.streams = {
            key: _stream_digest(value["stream"])
            for key, value in self.objects.items()
            if "stream" in value
        }
        self.catalog = self.resolve(self.trailer.get("/Root"))
        if not isinstance(self.catalog, dict):
            raise Unavailable("the document catalog is unreadable")
        self.skipped: set[str] = set()
        self.pages: list[dict] = []
        self.page_numbers: dict[str, int] = {}
        self._walk_pages()

    def resolve(self, value):
        """The value behind a reference; a stream resolves to its dictionary."""
        for _ in range(32):
            if not (isinstance(value, str) and _REF.match(value)):
                return value
            entry = self.objects.get(value)
            if entry is None:
                return None
            value = entry["stream"].get("dict") if "stream" in entry else entry["value"]
        raise Unavailable("a chain of references does not end")

    def _walk_pages(self) -> None:
        pending = [(self.catalog.get("/Pages"), {})]
        seen = set()
        while pending:
            ref, inherited = pending.pop()
            node = self.resolve(ref)
            if not isinstance(node, dict) or (isinstance(ref, str) and ref in seen):
                raise Unavailable("the page tree is damaged")
            if isinstance(ref, str):
                seen.add(ref)
            values = inherited | {k: node[k] for k in _INHERITED if k in node}
            kids = self.resolve(node.get("/Kids"))
            if isinstance(kids, list):
                pending.extend((kid, values) for kid in reversed(kids))
                continue
            if isinstance(ref, str):
                self.page_numbers[ref] = len(self.pages)
            self.pages.append(values | node)

    def digest(self, value) -> str:
        """Hash a value and everything it refers to, without object numbers.

        Objects are numbered in the order this walk meets them, which keeps
        cycles finite. A page met on the way counts as its position, so a
        link target is compared without walking the whole document."""
        out = hashlib.sha256()
        met: dict[str, int] = {}
        stack = [value]
        for _ in range(_MAX_NODES):
            if not stack:
                return out.hexdigest()
            item = stack.pop()
            if isinstance(item, str) and _REF.match(item):
                if item in self.page_numbers:
                    out.update(b"page %d;" % self.page_numbers[item])
                elif item in met:
                    out.update(b"seen %d;" % met[item])
                elif item not in self.objects:
                    out.update(b"null;")
                else:
                    met[item] = len(met)
                    entry = self.objects[item]
                    if "stream" in entry:
                        out.update(f"stream {self.streams[item]};".encode())
                        info = dict(entry["stream"].get("dict") or {})
                        info.pop("/Length", None)
                        # An editor's date stamp on a form drawn by the page.
                        if info.pop("/LastModified", None) is not None:
                            self.skipped.add("/LastModified")
                        if self.streams[item].startswith("data:"):
                            info.pop("/Filter", None)
                        stack.append(info)
                    else:
                        stack.append(entry["value"])
            elif isinstance(item, dict):
                out.update(b"dict %d;" % len(item))
                for key in sorted(item, reverse=True):
                    stack.append(item[key])
                    stack.append(_Key(key))
            elif isinstance(item, list):
                out.update(b"list %d;" % len(item))
                stack.extend(reversed(item))
            else:
                kind = "key" if isinstance(item, _Key) else type(item).__name__
                if kind in ("int", "float"):
                    # Writers spell the same number as 1 or 1.0.
                    kind = "number"
                    item = int(item) if item == int(item) else item
                text = item.name if isinstance(item, _Key) else json.dumps(item)
                out.update(f"{kind} {len(text)} {text};".encode())
        raise Unavailable("the object graph is too large to compare")

    def page_parts(self, page: dict) -> dict[str, str]:
        return {
            key: self.digest(value)
            for key, value in page.items()
            if key not in ("/Parent", "/Type", *_PAGE_SKIPPED)
        }

    def document_parts(self) -> dict[str, str]:
        return {
            key: self.digest(value)
            for key, value in self.catalog.items()
            if key not in _CATALOG_SKIPPED
        }

    def metadata(self) -> dict[str, str]:
        found = {
            "info": self.trailer.get("/Info"),
            "xmp": self.catalog.get("/Metadata"),
        }
        return {key: self.digest(value) for key, value in found.items() if value}


class _Key:
    __slots__ = ("name",)

    def __init__(self, name: str):
        self.name = name


def read_structure(path: str, timeout: int) -> dict:
    """The page, document and metadata digests of one PDF."""
    needed = Path(path).stat().st_size
    with tempfile.TemporaryDirectory(prefix="cquarry-pdf-") as work:
        if shutil.disk_usage(work).free < needed + needed // 4:
            raise Unavailable("not enough temporary space to read the PDF's streams")
        # 3 is qpdf's "succeeded with warnings" exit.
        raw = _capture(
            [
                "qpdf",
                "--json=2",
                "--json-key=qpdf",
                "--decode-level=none",
                "--json-stream-data=file",
                f"--json-stream-prefix={Path(work) / 'stream'}",
                file_operand(path),
            ],
            timeout,
            ok=(0, 3),
        )
        try:
            document = _Document(json.loads(raw)["qpdf"][1])
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            raise Unavailable(f"qpdf's report is unreadable: {exc}") from exc
        return {
            "pages": [document.page_parts(page) for page in document.pages],
            "document": document.document_parts(),
            "metadata": document.metadata(),
            "encrypted": "/Encrypt" in document.trailer,
            "skipped": sorted(
                {k for page in document.pages for k in page if k in _PAGE_SKIPPED}
                | document.skipped
            ),
        }


# --- text and raster ---------------------------------------------------------


def read_text(path: str, timeout: int) -> list[str | None]:
    """One digest per page of extracted text; None for a page without any."""
    raw = _capture(["pdftotext", "-enc", "UTF-8", file_operand(path), "-"], timeout)
    pages = raw.split(b"\f")
    if pages and not pages[-1].strip():
        pages.pop()
    return [
        hashlib.sha256(page).hexdigest() if page.strip() else None for page in pages
    ]


def _read_pixels(path: str, page: int, dpi: int, timeout: int) -> str:
    number = str(page + 1)
    raw = _capture(
        ["pdftoppm", "-r", str(dpi), "-f", number, "-l", number, file_operand(path)],
        timeout,
    )
    if not raw.startswith(b"P6"):
        raise Unavailable(f"pdftoppm rendered nothing for page {number}")
    return hashlib.sha256(raw).hexdigest()


def raster_pages(mode: str, count: int) -> list[int]:
    if mode == "none" or count == 0:
        return []
    if mode == "all" or count <= RASTER_SAMPLE:
        return list(range(count))
    last = RASTER_SAMPLE - 1
    return sorted({round(i * (count - 1) / last) for i in range(RASTER_SAMPLE)})


# --- comparison --------------------------------------------------------------


def _digest_of(parts: dict[str, str]) -> str:
    return acquisition.json_digest(parts)


def _differing(before: dict[str, str], after: dict[str, str]) -> list[str]:
    return sorted(
        k for k in before.keys() | after.keys() if before.get(k) != after.get(k)
    )


def _align(source: list[dict], candidate: list[dict]) -> dict[str, list]:
    """Say which pages changed in place, moved, appeared or went missing."""
    before = [_digest_of(parts) for parts in source]
    after = [_digest_of(parts) for parts in candidate]
    changed, removed, added = [], [], []
    matcher = difflib.SequenceMatcher(None, before, after, autojunk=False)
    for kind, a0, a1, b0, b1 in matcher.get_opcodes():
        if kind == "equal":
            continue
        if kind == "replace" and a1 - a0 == b1 - b0:
            changed.extend(zip(range(a0, a1), range(b0, b1), strict=True))
            continue
        removed.extend(range(a0, a1))
        added.extend(range(b0, b1))
    # A swap reads as two in-place changes; the content decides instead.
    source_digests, candidate_digests = set(before), set(after)
    for pair in list(changed):
        if after[pair[1]] in source_digests or before[pair[0]] in candidate_digests:
            changed.remove(pair)
            removed.append(pair[0])
            added.append(pair[1])
    left = {}
    for index in sorted(removed, reverse=True):
        left.setdefault(before[index], []).append(index)
    moved, repeated, new = [], [], []
    for index in sorted(added):
        if left.get(after[index]):
            moved.append({"from": left[after[index]].pop() + 1, "to": index + 1})
        elif after[index] in source_digests:
            repeated.append({"of": before.index(after[index]) + 1, "at": index + 1})
        else:
            new.append(index + 1)
    return {
        "changed": [
            {
                "page": a + 1,
                "candidate_page": b + 1,
                "parts": _differing(source[a], candidate[b]),
            }
            for a, b in changed
        ],
        "moved": moved,
        "repeated": repeated,
        "added": new,
        "removed": sorted(i + 1 for indexes in left.values() for i in indexes),
    }


def _attempt(read, *args):
    try:
        return read(*args), None
    except Unavailable as exc:
        return None, str(exc)


def compare(
    source: str,
    candidate: str,
    *,
    raster: str = "sample",
    dpi: int = DEFAULT_DPI,
    timeout: int = DEFAULT_TIMEOUT,
    expected_pages: frozenset[int] = frozenset(),
) -> dict:
    """Compare two PDFs. Raises OSError or ValueError for unusable inputs."""
    given = {name: str(Path(p).absolute()) for name, p in _named(source, candidate)}
    # A link is followed once, so every step reads the same file (#441).
    source, candidate = (str(Path(p).resolve(strict=True)) for p in (source, candidate))
    before = {name: acquisition.content(p) for name, p in _named(source, candidate)}
    for name, path in _named(source, candidate):
        if sniff_header(path) != "pdf":
            raise ValueError(f"{path}: not a PDF")
    report: dict = {
        "schema": SCHEMA,
        "source": {"path": given["source"], **before["source"]},
        "candidate": {"path": given["candidate"], **before["candidate"]},
        "result": "identical",
        "metadata_changed": [],
        "document_changed": [],
        "pages": None,
        "text": None,
        "raster": None,
        "expected_pages": sorted(expected_pages),
        "limits": [],
        "tools": {},
    }
    if before["source"] != before["candidate"]:
        _compare_content(report, source, candidate, raster, dpi, timeout)
        after = {name: acquisition.content(p) for name, p in _named(source, candidate)}
        if after != before:
            raise ValueError("a file changed while it was being compared")
    report["receipt_sha256"] = acquisition.json_digest(report)
    return report


def _named(source: str, candidate: str):
    return ("source", source), ("candidate", candidate)


def _compare_content(report, source, candidate, raster, dpi, timeout) -> None:
    limits = report["limits"]
    report["tools"] = {
        "qpdf": _tool_version(["qpdf", "--version"]),
        "pdftotext": _tool_version(["pdftotext", "-v"]),
        "pdftoppm": _tool_version(["pdftoppm", "-v"]) if raster != "none" else None,
    }
    differs = False

    # One file at a time: both extractions together can need twice the space.
    structures = {}
    for name, path in _named(source, candidate):
        structures[name], problem = _attempt(read_structure, path, timeout)
        if problem:
            limits.append(f"structure of the {name}: {problem}")
    first, second = structures["source"], structures["candidate"]
    proven = first is not None and second is not None
    changed_pages: set[int] = set()
    if proven:
        pages = _align(first["pages"], second["pages"])
        pages |= {"source": len(first["pages"]), "candidate": len(second["pages"])}
        report["pages"] = pages
        expected = set(report["expected_pages"])
        for row in pages["changed"]:
            row["expected"] = (
                row["page"] == row["candidate_page"] and row["page"] in expected
            )
        changed_pages = {row["candidate_page"] - 1 for row in pages["changed"]}
        report["document_changed"] = _differing(first["document"], second["document"])
        report["metadata_changed"] = _differing(first["metadata"], second["metadata"])
        differs = bool(
            report["document_changed"]
            or any(not row["expected"] for row in pages["changed"])
            or any(pages[k] for k in ("moved", "repeated", "added", "removed"))
        )
        if first["encrypted"] != second["encrypted"]:
            report["document_changed"].append("encryption")
            differs = True
        if skipped := sorted({*first["skipped"], *second["skipped"]}):
            limits.append(f"page entries not compared: {', '.join(skipped)}")

    differs |= _compare_text(report, source, candidate, timeout)
    if raster != "none":
        count = report["pages"]["source"] if proven else None
        differs |= _compare_raster(
            report, source, candidate, raster, dpi, timeout, count, changed_pages
        )
    report["result"] = "changed" if differs else "preserved" if proven else "unproven"


def _unexpected(report, pages) -> bool:
    return any(page not in report["expected_pages"] for page in pages)


def _compare_text(report, source, candidate, timeout) -> bool:
    texts = []
    for name, path in _named(source, candidate):
        pages, problem = _attempt(read_text, path, timeout)
        if problem:
            report["limits"].append(f"text of the {name}: {problem}")
            return False
        texts.append(pages)
    first, second = texts
    length = max(len(first), len(second))
    first = first + [None] * (length - len(first))
    second = second + [None] * (length - len(second))
    changed = [i + 1 for i in range(length) if first[i] != second[i]]
    report["text"] = {
        "pages": length,
        "without_text": sum(1 for page in first if page is None),
        "changed": changed,
    }
    if length and all(page is None for page in first + second):
        report["limits"].append("neither file has extractable text")
    return _unexpected(report, changed)


def _compare_raster(
    report, source, candidate, mode, dpi, timeout, count, changed_pages
) -> bool:
    if count is None:
        count = (report["text"] or {}).get("pages") or 0
    if not count:
        report["limits"].append("raster: the page count is unknown")
        return False
    candidate_count = (report["pages"] or {}).get("candidate", count)
    wanted = [
        page
        for page in sorted({*raster_pages(mode, count), *changed_pages})
        if page < min(count, candidate_count)
    ]

    def render(job):
        name, path, page = job
        return name, page, *_attempt(_read_pixels, path, page, dpi, timeout)

    jobs = [(n, p, page) for page in wanted for n, p in _named(source, candidate)]
    pixels: dict[int, list[str]] = {}
    problems: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for name, page, found, problem in pool.map(render, jobs):
            if problem:
                problems.setdefault(name, problem)
            else:
                pixels.setdefault(page + 1, []).append(found)
    for name, problem in problems.items():
        report["limits"].append(f"raster of the {name}: {problem}")
    compared = [page for page, found in pixels.items() if len(found) == 2]
    changed = [page for page in compared if pixels[page][0] != pixels[page][1]]
    report["raster"] = {
        "dpi": dpi,
        "mode": mode,
        "compared": compared,
        "changed": changed,
    }
    return _unexpected(report, changed)


# --- command -----------------------------------------------------------------


def _page_list(value: str) -> frozenset[int]:
    try:
        pages = frozenset(int(part) for part in value.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError("use page numbers such as 1 or 1,2") from None
    if min(pages) < 1:
        raise argparse.ArgumentTypeError("page numbers start at 1")
    return pages


def _positive(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        number = 0
    if number < 1:
        raise argparse.ArgumentTypeError("use a whole number of 1 or more")
    return number


def build_parser(*, add_help=True, prog="cquarry check pdf-pair"):
    ap = argparse.ArgumentParser(
        add_help=add_help,
        prog=prog,
        allow_abbrev=False,
        description="Compare two copies of a PDF page by page: page objects, "
        "bookmarks and forms, text, and rendered pages. Metadata changes are "
        "listed separately. Read-only.",
    )
    ap.add_argument("source", metavar="SOURCE", help="the original PDF")
    ap.add_argument("candidate", metavar="CANDIDATE", help="the PDF to check")
    ap.add_argument(
        "--raster",
        choices=("none", "sample", "all"),
        default="sample",
        help=f"which pages to render and compare: none, up to {RASTER_SAMPLE} "
        "spread through the file plus every changed page (default), or all",
    )
    ap.add_argument(
        "--dpi",
        type=_positive,
        default=DEFAULT_DPI,
        help=f"resolution of the rendered pages (default {DEFAULT_DPI})",
    )
    ap.add_argument(
        "--expect-changed",
        type=_page_list,
        default=frozenset(),
        metavar="PAGES",
        help="pages you replaced on purpose, such as 1 for a new cover; their "
        "changes are listed but don't fail the comparison",
    )
    ap.add_argument(
        "--timeout",
        type=_positive,
        default=DEFAULT_TIMEOUT,
        metavar="SECONDS",
        help=f"time limit for each external tool run (default {DEFAULT_TIMEOUT})",
    )
    ap.add_argument("--json", metavar="FILE", help="also write the receipt")
    ap.add_argument("--quiet", action="store_true", help="print only the result line")
    return ap


def main(argv=None) -> int:
    return invoke(execute, build_parser().parse_args(argv))


def _listed(numbers, limit: int = 20) -> str:
    numbers = [str(n) for n in numbers]
    more = f" and {len(numbers) - limit} more" if len(numbers) > limit else ""
    return ", ".join(numbers[:limit]) + more


_SUMMARY = {
    "identical": "the files are the same, byte for byte",
    "preserved": "every page matches",
    "changed": "the candidate differs from the source",
    "unproven": "no difference found, but the pages could not be fully compared",
}


def _print_report(report: dict) -> None:
    pages = report["pages"]
    if pages:
        print(f"Pages: {pages['source']} in the source, {pages['candidate']} here.")
        grouped = Counter()
        for row in pages["changed"]:
            note = " (expected)" if row["expected"] else ""
            grouped[f"{', '.join(row['parts'])}{note}"] += 1
            if len(pages["changed"]) <= 20:
                print(f"  page {row['page']} changed{note}: {', '.join(row['parts'])}")
        if len(pages["changed"]) > 20:
            for parts, count in grouped.most_common():
                print(f"  {count} page(s) changed: {parts}")
        for row in pages["moved"][:20]:
            print(f"  source page {row['from']} is now page {row['to']}")
        if len(pages["moved"]) > 20:
            print(f"  and {len(pages['moved']) - 20} more moved")
        for row in pages["repeated"][:20]:
            print(f"  page {row['at']} repeats source page {row['of']}")
        for key, label in (("added", "not in the source"), ("removed", "missing")):
            if pages[key]:
                print(f"  {label}: {_listed(pages[key])}")
    if report["document_changed"]:
        print(f"Document entries changed: {', '.join(report['document_changed'])}")
    if report["metadata_changed"]:
        print(f"Metadata changed: {', '.join(report['metadata_changed'])}")
    if text := report["text"]:
        changed = (
            f"differs on {_listed(text['changed'])}" if text["changed"] else "same"
        )
        bare = f", {text['without_text']} page(s) without text"
        print(f"Text: {changed}{bare if text['without_text'] else ''}.")
    if (raster := report["raster"]) and raster["compared"]:
        differs = _listed(raster["changed"])
        same = f"differs on {differs}" if raster["changed"] else "same"
        print(
            f"Rendered pages: {same}, {len(raster['compared'])} compared at "
            f"{raster['dpi']} dpi."
        )
    for limit in report["limits"]:
        print(f"Not covered: {limit}")


def execute(args) -> int:
    if args.json is not None and not args.json.strip():
        print("ERROR: --json is blank; give it a file name.", file=sys.stderr)
        return 2
    db_path = (
        report_db_path(
            args.json, resolve_db_path(getattr(args, "db", None)), create_parent=False
        )
        if args.json
        else None
    )
    if args.json and Path(args.json).expanduser().resolve() in (
        Path(args.source).resolve(),
        Path(args.candidate).resolve(),
    ):
        print("ERROR: --json would replace one of the compared PDFs.", file=sys.stderr)
        return 2
    try:
        report = compare(
            args.source,
            args.candidate,
            raster=args.raster,
            dpi=args.dpi,
            timeout=args.timeout,
            expected_pages=args.expect_changed,
        )
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if not args.quiet:
        _print_report(report)
    summary = _SUMMARY[report["result"]]
    if report["result"] == "preserved" and report["pages"]["changed"]:
        summary = "every page matches except the ones you expected to change"
    print(f"{report['result']}: {summary}.")
    if args.json:
        with open_output(args.json, db_path) as (stream, _):
            json.dump(report, stream, indent=1, ensure_ascii=False)
            stream.write("\n")
    return 0 if report["result"] in PROVEN else 1


if __name__ == "__main__":
    sys.exit(main())
