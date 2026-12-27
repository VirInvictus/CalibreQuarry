"""Build a stamp plan from the file's own metadata and run the shared driver."""

import argparse
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path

from cquarry.helpers import isbn_check_digit_is_valid, to_isbn13
from cquarry_cli.intake import drive_stamps, extract_stamp_evidence, stamp_pdf
from cquarry_cli.intake.common import check_backup_arg, is_placeholder_isbn10
from cquarry_cli.intake.stage import staged_target

_TITLE_SENTINELS = {"", "none", "unknown", "unknown title", "untitled"}
_AUTHOR_SENTINELS = {"", "none", "unknown", "unknown author"}
_ISBN_SHAPE = re.compile(r"(?:[0-9]{9}[0-9X]|97[89][0-9]{10})")
_ISBN_SCHEMES = {"isbn", "isbn10", "isbn13", "isbn-10", "isbn-13"}
_PDF_TAGS = ("PDF:Title", "XMP-dc:Title", "PDF:Author", "XMP-dc:Creator")
_DC = "{http://purl.org/dc/elements/1.1/}"


def _usable(value: str, sentinels: set[str]) -> bool:
    return value.strip().strip("'\"").strip().casefold() not in sentinels


def _embedded_opf_fields(path: Path) -> tuple[dict[str, list[str]], list[str]]:
    with zipfile.ZipFile(path) as archive:
        _, package = extract_stamp_evidence.read_epub_opf(archive)
    fields: dict[str, list[str]] = {"title": [], "author": []}
    identifiers: list[str] = []
    for metadata in package:
        if extract_stamp_evidence.local_name(metadata) != "metadata":
            continue
        for node in metadata:
            value = "".join(node.itertext()).strip()
            if node.tag == _DC + "title":
                fields["title"].append(value)
            elif node.tag == _DC + "creator":
                # #314: only author and unroled creators corroborate an
                # author seed; an illustrator or editor creator must not
                # vouch for the filename guess (same rule as the host's
                # opf_apply.opf_author_names).
                role = (
                    next(
                        (
                            v
                            for k, v in node.attrib.items()
                            if k.split("}")[-1] == "role"
                        ),
                        "",
                    )
                    .strip()
                    .lower()
                )
                if role in ("", "aut"):
                    fields["author"].append(value)
            elif node.tag == _DC + "identifier":
                scheme = next(
                    (v for k, v in node.attrib.items() if k.split("}")[-1] == "scheme"),
                    "",
                )
                if not scheme or scheme.strip().casefold() in _ISBN_SCHEMES:
                    identifiers.append(value)
    return fields, identifiers


def _isbn_stamp(identifiers: list[str]) -> tuple[str | None, str]:
    editions: dict[str, str] = {}
    for raw in identifiers:
        raw = re.sub(r"^\s*(?:urn:)?isbn:", "", raw, flags=re.IGNORECASE)
        digits = re.sub(r"[-\s]", "", raw).upper()
        if (
            not _ISBN_SHAPE.fullmatch(digits)
            or is_placeholder_isbn10(digits)
            or not isbn_check_digit_is_valid(digits)
        ):
            continue
        canonical = to_isbn13(digits)
        if canonical is not None and (canonical not in editions or len(digits) == 13):
            editions[canonical] = digits
    if len(editions) > 1:
        return None, "ISBN omitted (distinct embedded editions): " + ", ".join(
            sorted(editions.values())
        )
    return next(iter(editions.values()), None), ""


def _plan_row(path: Path) -> drive_stamps.StampRow:
    if path.is_symlink():
        return drive_stamps.StampRow({}, skip_reason="symbolic link")
    if path.suffix.lower() not in drive_stamps.STAMP_TOOLS:
        # The driver records formats it does not stamp as skips.
        return drive_stamps.StampRow({})
    try:
        input_stat = path.stat(follow_symlinks=False)
    except OSError as exc:
        return drive_stamps.StampRow({}, error=f"input file: {exc}")
    seed, error = extract_stamp_evidence.ebook_meta_evidence_seed(path)
    if seed is None:
        return drive_stamps.StampRow({}, error=error or "no metadata read")

    authors = [
        author
        for part in seed.get("author(s)", "").partition(" [")[0].split(" & ")
        if _usable(author := part.strip(), _AUTHOR_SENTINELS)
    ]
    title = seed.get("title", "").strip()
    identifiers: list[str] = []
    try:
        if path.suffix.lower() == ".epub":
            embedded, identifiers = _embedded_opf_fields(path)
        else:
            embedded = stamp_pdf.exiftool_arbitration_readback(
                path, tags=_PDF_TAGS, raise_on_error=True
            )
    except (
        OSError,
        KeyError,
        RuntimeError,
        NotImplementedError,
        subprocess.TimeoutExpired,
        ValueError,
        ET.ParseError,
        EOFError,
        zlib.error,
        zipfile.BadZipFile,
    ) as exc:
        # #302: a corrupt DEFLATE member raises zlib.error/EOFError,
        # neither a BadZipFile; a failed seed read is a failed row, never
        # a crashed batch.
        return drive_stamps.StampRow({}, error=f"embedded metadata: {exc}")

    fields = {}
    # ebook-meta can supply the filename as a title even on a clean read.
    # Confirm the field actually exists in the file before using the seed.
    if _usable(title, _TITLE_SENTINELS) and any(
        value.split() == title.split() for value in embedded.get("title", ())
    ):
        fields["title"] = title
    # #314: the same corroboration for authors -- every seeded author
    # must appear among the embedded author/creator tokens (split on the
    # " & " join the seeds derive from), so a filename guess never rides
    # an unrelated or non-author creator value into a stamp.
    embedded_authors = {
        " ".join(token.split()).casefold()
        for key in ("author", "creator")
        for value in embedded.get(key, ())
        for token in value.split(" & ")
        if _usable(token, _AUTHOR_SENTINELS)
    }
    if authors and all(
        " ".join(author.split()).casefold() in embedded_authors for author in authors
    ):
        fields["authors"] = authors
    isbn, finding = _isbn_stamp(identifiers)
    if isbn:
        fields["isbn"] = isbn
    return drive_stamps.StampRow(
        fields,
        skip_reason="" if fields else "no usable embedded stamp fields",
        finding=finding,
        input_stat=input_stat if fields else None,
    )


def build_parser(*, add_help=True, prog="cquarry stamp intake"):
    parser = argparse.ArgumentParser(
        prog=prog,
        add_help=add_help,
        allow_abbrev=False,
        description="Preview stamps from embedded EPUB and PDF metadata. "
        "Requires ebook-meta and, for PDFs, ExifTool.",
    )
    parser.add_argument(
        "target", nargs="?", metavar="DIR", help="directory of incoming ebooks"
    )
    drive_stamps.add_staged_argument(parser)
    parser.add_argument(
        "--apply", action="store_true", help="write the previewed stamps"
    )
    parser.add_argument(
        "--backup-dir",
        help="required with --apply, outside the input directory",
    )
    parser.add_argument(
        "--results",
        default="",
        help="out-of-tree result ledger (default: DIR-stamp-results.json beside DIR)",
    )
    parser.set_defaults(format="")
    return parser


def execute(args) -> int:
    if rc := check_backup_arg(args.backup_dir):
        return rc
    try:
        with staged_target(args) as (target, record):
            return _execute(args, target.resolve(), record)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


def _execute(args, target: Path, record) -> int:
    if not target.is_dir():
        print(f"ERROR: target directory not found: {target}", file=sys.stderr)
        return 2
    names = sorted(drive_stamps.on_disk_ebooks(target))
    # #322: the setup doors run BEFORE the scan. The rails are
    # drive_plan's own validation (a typo'd --backup-dir is an immediate
    # exit 2, not minutes of spawns later), and the tools mirror the
    # stamp_pdf/stamp_epub checks: ebook-meta always, exiftool when the
    # batch carries PDFs. A missing tool is a setup error (exit 2),
    # never a directory of per-file error rows (exit 1).
    error, _backup_dir, _results = drive_stamps._plan_rails(args, target, None)
    if error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    if shutil.which("ebook-meta") is None:
        print(
            "ERROR: ebook-meta is not on PATH: the embedded stamp seeds need it.",
            file=sys.stderr,
        )
        return 2
    if (
        any(Path(name).suffix.lower() == ".pdf" for name in names)
        and shutil.which("exiftool") is None
    ):
        print(
            "ERROR: exiftool is not on PATH: stamping PDF seeds needs it.",
            file=sys.stderr,
        )
        return 2
    planned: dict = {}
    total = len(names)
    for index, name in enumerate(names, 1):
        if not getattr(args, "quiet", False):
            # [i/N] scan progress on stderr, evidence's shape: stdout
            # stays the report's alone.
            print(f"[{index}/{total}] scanning {name}", file=sys.stderr, flush=True)
        planned[name] = _plan_row(target / name)
    return drive_stamps.drive_plan(args, target, planned, record=record)
