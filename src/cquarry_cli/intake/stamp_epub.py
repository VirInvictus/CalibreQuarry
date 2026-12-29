"""stamp_epub: pre-stamp EPUB metadata so phase 2 imports real titles.

The EPUB sibling of stamp_pdf.py: the pre-stamp ritual is mandatory for ALL
filetypes (Brandon, 2026-09-22), and until now the EPUB half ran on a
one-off batch driver. Publishers' EPUBs carry metadata that is often
filename-grade, wrong-edition, or someone else's entirely (the 2026-09-22
Mandeville file carried "A Life in Letters" by Mozart wholesale and passed
every screen until it was stamped with its real identity). Stamping first
makes phase 3 start from real metadata.

MECHANICS ONLY. Choosing the VALUES is the agent's informed-judgment step
per the phase-1 skill: read the file's own copyright pages, research
online, triple-check every value against two independent sources. A wrong
embedded ISBN actively pulls the WRONG book's metadata wholesale during
import — this script deliberately offers no web lookup, and none should be
bolted on. One mechanical guard does live here: an --isbn failing its
check digit is refused outright (exit 2), in dry-run and apply alike, so
the guard sits where the write happens instead of in every caller's batch
script.

Field set is FIXED: `--title`, `--authors`, `--publisher`, `--isbn`, all
written by one `ebook-meta` invocation (Calibre's own writer; it rewrites
the OPF in place and REPLACES any existing isbn identifier — that replace
is the correction mechanism for wrong embedded ISBNs, so dc: metadata is
never hand-edited here). Multiple --author flags join with " & "
(ebook-meta's own multi-author separator; note `cquarry --set-authors`
splits on `;` instead — both are documented). Tags/series/comments stay
phase 3.

Verification is where EPUB differs from PDF (learned over three verifier
iterations on live files, 2026-09-22):
  - Title/authors/publisher verify from the `ebook-meta` read-back. The
    author line may render `Name [Sort, Form]`; only the display segment
    before the ` [` bracket is compared against the stamp.
  - ebook-meta's read-back NEVER displays ISBN, so the ISBN verifies by
    reading the OPF directly (zipfile -> the .opf entry -> dc:identifier
    elements) under VALUE EQUALITY: each identifier's value (and its id
    attribute) is normalized by stripping an optional leading
    urn:/isbn: prefix and then every non-alphanumeric character, and the
    stamp verifies when any normalized candidate equals the normalized
    stamp. Live shapes in the wild, all must verify: bare `isbn:978...`,
    `opf:scheme="ISBN"`, namespaced `ns2:scheme="ISBN"`, dashed values,
    and the ISBN carried in the element id. A file that ALREADY carried
    the right ISBN makes --isbn an honest no-op (the writer keeps the
    producer's spelling) — that verifies, never fails. When no --isbn was
    requested, the ISBN check is skipped entirely.

The target list is an exact-path mapping with bijection asserts: every
target must exist on disk, a target named twice is refused, and a stamp
that fails STOPS the run with every not-yet-stamped remainder named (no
staged file is ever left unstamped silently). Originals are copied to the
backup directory. The writer operates on a temporary copy, which replaces
the input only after archive inspection and metadata read-back pass.
Calibre's writer also recompresses the embedded cover, capping it at 2200
pixels, so every file except the OPF gets its original bytes back first
(issue #366).

Dry-run by default; `--apply` writes and REQUIRES `--backup-dir`, which is
refused when it resolves inside the directory holding any target file (a
stray backup beside the file gets imported — the phase-1 cardinal sin).

Exit codes: 0 = dry-run or all stamps verified, 1 = STAMP_FAILED,
2 = setup error.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path


from cquarry_cli.epub_archive import inspect_metadata_edit
from cquarry_cli.epubdates import restore_resources
from cquarry_cli.intake.common import (
    stamp_derive_from_filename as _derive_from_filename,
)
from cquarry_cli.intake.common import blank_stamp_option
from cquarry_cli.intake.common import stamp_check_isbn as _check_isbn
from cquarry_cli.intake.common import stamp_validate_backup_dir as _validate_backup_dir
from cquarry_cli.intake.common import (
    backup_original,
    check_backup_arg,
    file_operand,
    invoke,
    parse_ebook_meta,
    report_db_path,
    resolve_db_path,
)
from cquarry_cli.output import open_output
from vir_tui import core as ui

YELLOW = ui.BOLD + ui.YELLOW
RED = ui.BOLD + ui.RED
GREEN = ui.BOLD + ui.GREEN
DIM = getattr(ui, "GREEN_DIM", ui.CYAN)


def _run_ebook_meta(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        args, capture_output=True, text=True, errors="replace", timeout=300
    )


def _read_ebook_meta(path: Path) -> dict[str, str]:
    """ebook-meta read-back, parsed the same tolerant way for verification."""
    proc = subprocess.run(
        ["ebook-meta", file_operand(path)],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=120,
    )
    return parse_ebook_meta(proc.stdout)


def _display_author(rendered: str) -> str:
    """ebook-meta may render the author as `Display [Sort, Form]`; the stamp
    comparison targets only the display segment before the ` [` bracket."""
    return (rendered or "").partition(" [")[0].strip()


def _normalize_identifier(raw: str) -> str:
    """VALUE EQUALITY form for dc:identifier candidates: drop an optional
    leading urn:/isbn: (also the isbn_... element-id spelling), then every
    non-alphanumeric character, case-folded. Dashed values, `isbn:978...`
    values and `id="isbn_978..."` attributes all collapse onto the bare
    number."""
    s = (raw or "").strip().lower()
    s = re.sub(r"^(urn:)?isbn[:_ -]?", "", s)
    return re.sub(r"[^0-9a-z]", "", s).upper()


def _opf_identifier_candidates(path: Path) -> list[str]:
    """Every dc:identifier candidate string in the EPUB's OPF: the element
    text of each identifier plus its id attribute (the `id="isbn_978..."`
    live shape carries the ISBN there, not in the text). Raises on a
    missing container/OPF entry or malformed XML; the caller treats that
    as an unverifiable ISBN."""
    with zipfile.ZipFile(path) as z:
        container = ET.fromstring(z.read("META-INF/container.xml"))
        opf_name = None
        for el in container.iter():
            if el.tag.split("}")[-1] == "rootfile" and el.get("full-path"):
                opf_name = el.get("full-path")
                break
        if opf_name is None:
            raise ValueError(f"no rootfile in {path}/META-INF/container.xml")
        opf = ET.fromstring(z.read(opf_name))
    candidates: list[str] = []
    for el in opf.iter():
        if el.tag.split("}")[-1] != "identifier":
            continue
        if el.text and el.text.strip():
            candidates.append(el.text.strip())
        if el.get("id"):
            candidates.append(el.get("id"))
    return candidates


def _check_files(files: list[Path]) -> int | None:
    seen: set[str] = set()
    for f in files:
        if not f.is_file():
            print(f"ERROR: no such file: {f}", file=sys.stderr)
            return 2
        if f.suffix.lower() != ".epub":
            print(
                f"ERROR: not an EPUB: {f} (stamp_pdf.py owns PDFs)",
                file=sys.stderr,
            )
            return 2
        key = str(f.resolve())
        if key in seen:
            # Bijection: one file, one stamp. A repeated target would
            # double-stamp and lie about how many files the batch holds.
            print(f"ERROR: target named twice: {f}", file=sys.stderr)
            return 2
        seen.add(key)
    return None


def _check_tools() -> int | None:
    # Only the write path needs the external CLI: a dry-run previews from
    # arguments alone and must work on machines without calibre.
    if shutil.which("ebook-meta") is None:
        print("ERROR: ebook-meta not found on PATH.", file=sys.stderr)
        return 2
    return None


def _build_ebook_meta_args(
    title: str, authors: list[str], publisher: str, isbn: str
) -> list[str]:
    """The fixed field set, one ebook-meta invocation. Joining multi-authors
    with ' & ' (ebook-meta's own separator — the OPPOSITE of `cquarry
    --set-authors`, which splits on ';'). A field the caller leaves off is
    not passed at all, so the writer leaves it alone."""
    args = ["ebook-meta"]
    if title:
        args.append(f"--title={title}")
    if authors:
        args.append(f"--authors={' & '.join(authors)}")
    if publisher:
        args.append(f"--publisher={publisher}")
    if isbn:
        args.append(f"--isbn={isbn}")
    return args


def _verify(
    readback: dict[str, str],
    opf_candidates: list[str],
    title: str,
    authors: list[str],
    publisher: str,
    isbn: str,
) -> list[str]:
    """Requested values vs the written file. Title/authors/publisher come
    from Calibre's own reader (author compared as the display segment); the
    ISBN comes from the OPF's dc:identifier elements under VALUE EQUALITY.
    Returns the failed fields."""
    failed: list[str] = []
    joined = " & ".join(authors)
    if title and readback.get("title") != title:
        failed.append("title")
    if authors and _display_author(readback.get("author(s)", "")) != joined:
        failed.append("author")
    if publisher and readback.get("publisher") != publisher:
        failed.append("publisher")
    if isbn:
        want = _normalize_identifier(isbn)
        if not any(_normalize_identifier(c) == want for c in opf_candidates):
            failed.append("isbn")
    return failed


def build_parser(*, add_help=True, prog="cquarry stamp epub"):
    parser = argparse.ArgumentParser(
        add_help=add_help,
        prog=prog,
        allow_abbrev=False,
        description="Pre-stamp EPUB metadata via ebook-meta (dry-run by "
        "default). Mechanics only: choosing the values is the agent's "
        "research step per the phase-1 skill.",
    )
    parser.add_argument("files", nargs="+", help="EPUB files to stamp")
    parser.add_argument("--title", default="", help="embedded title (OPF dc:title)")
    parser.add_argument(
        "--author",
        action="append",
        default=[],
        help="author; repeat for multiple, joined with ' & ' (ebook-meta's "
        "separator; note `cquarry --set-authors` splits on ';' instead)",
    )
    parser.add_argument(
        "--publisher", default="", help="OPF dc:publisher (read by Calibre on import)"
    )
    parser.add_argument(
        "--isbn",
        default="",
        help="REPLACES any existing isbn identifier in the OPF — the "
        "correction mechanism for a wrong embedded ISBN. Leave OFF unless "
        "confirmed (a wrong ISBN pulls in the wrong book's metadata on import).",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="write the stamp (default: dry-run preview)",
    )
    parser.add_argument(
        "--backup-dir",
        help="REQUIRED with --apply: copy each file here before writing; must be "
        "OUTSIDE every target file's directory",
    )
    parser.add_argument(
        "--json",
        metavar="FILE",
        default="",
        help="also write the machine report ({files: [{file, status, ...}]})",
    )
    return parser


def main(argv=None) -> int:
    return invoke(execute, build_parser().parse_args(argv))


def _stage_and_verify(
    path: Path, destination: Path, original, backup: Path, args, report: dict
) -> bool:
    with tempfile.TemporaryDirectory(prefix=".stamp-", dir=destination.parent) as stage:
        candidate = Path(stage) / destination.name
        shutil.copy2(backup, candidate)
        if refusal := inspect_metadata_edit(candidate):
            print(f"  STAMP_HELD [{refusal.code}]: {refusal}", file=sys.stderr)
            report.update(
                status="stamp_failed", error=str(refusal), reason=refusal.code
            )
            return False
        write_args = _build_ebook_meta_args(
            args.title, args.author, args.publisher, args.isbn
        )
        proc = _run_ebook_meta([*write_args, file_operand(candidate)])
        if proc.returncode != 0:
            error = proc.stderr.strip()
            print(f"  STAMP_FAILED (ebook-meta exited {proc.returncode}): {error}")
            report.update(status="stamp_failed", error=error)
            return False
        if not restore_resources(candidate, backup):
            error = "could not restore the EPUB's own files after the metadata write"
            print(f"  STAMP_FAILED: {error}", file=sys.stderr)
            report.update(status="stamp_failed", error=error)
            return False
        if refusal := inspect_metadata_edit(candidate):
            print(f"  STAMP_FAILED [{refusal.code}]: {refusal}", file=sys.stderr)
            report.update(
                status="stamp_failed", error=str(refusal), reason=refusal.code
            )
            return False
        readback = _read_ebook_meta(candidate)
        try:
            identifiers = _opf_identifier_candidates(candidate) if args.isbn else ()
        except (
            OSError,
            LookupError,
            RuntimeError,
            ValueError,
            EOFError,
            zlib.error,
            zipfile.BadZipFile,
            ET.ParseError,
        ) as e:
            error = f"could not read the ISBN back from the stamped file: {e}"
            print(f"  STAMP_FAILED: {error}", file=sys.stderr)
            report.update(status="stamp_failed", error=error, failed_fields=["isbn"])
            return False
        failed_fields = _verify(
            readback, identifiers, args.title, args.author, args.publisher, args.isbn
        )
        if failed_fields:
            print(f"  STAMP_FAILED: read-back disagrees on: {', '.join(failed_fields)}")
            report.update(status="stamp_failed", failed_fields=failed_fields)
            return False
        current = destination.stat()
        if (
            path.resolve(strict=True) != destination
            or not os.path.samestat(original, current)
            or original.st_size != current.st_size
            or original.st_mtime_ns != current.st_mtime_ns
        ):
            raise OSError("input EPUB changed during stamping")
        os.replace(candidate, destination)
    return True


def execute(args) -> int:
    if rc := check_backup_arg(args.backup_dir):
        return rc
    files = [Path(f).expanduser() for f in args.files]
    if rc := _check_files(files):
        return rc
    if rc := blank_stamp_option(args):
        return rc
    if rc := _check_isbn(args.isbn):
        return rc
    if not (args.title or args.author or args.publisher or args.isbn):
        print(
            "ERROR: nothing to stamp (no --title/--author/--publisher/--isbn).",
            file=sys.stderr,
        )
        return 2

    db_path = (
        report_db_path(args.json, resolve_db_path(getattr(args, "db", None)))
        if args.json
        else None
    )
    stamp = {
        "Title": args.title,
        "Author": " & ".join(args.author),
        "Publisher": args.publisher,
        "ISBN": args.isbn,
    }

    backup_dir: Path | None = None
    if args.apply:
        if not args.backup_dir:
            print(
                "ERROR: --apply requires --backup-dir (back up originals OUTSIDE the batch).",
                file=sys.stderr,
            )
            return 2
        backup_dir = Path(args.backup_dir).expanduser()
        if rc := _validate_backup_dir(backup_dir, files):
            return rc
        if rc := _check_tools():
            return rc
        backup_dir.mkdir(parents=True, exist_ok=True)

    reports: list[dict] = []
    failed_any = False
    for index, f in enumerate(files):
        guess_title, guess_author = _derive_from_filename(f)
        print(f"{f.name}")
        print(
            "  "
            + ui.color(
                f"filename import would be: Title {guess_title!r}, Author {guess_author!r}",
                DIM,
            )
        )
        for label, value in stamp.items():
            print(f"  {label:10}: {'(unchanged)' if not value else value!r}")

        report: dict = {
            "file": str(f),
            "status": "dry_run",
            "failed_fields": [],
            "error": None,
        }
        reports.append(report)

        if not args.apply:
            print("  " + ui.color("dry run — nothing written", DIM))
            continue

        if refusal := inspect_metadata_edit(f):
            print(f"  STAMP_HELD [{refusal.code}]: {refusal}", file=sys.stderr)
            report.update(
                status="stamp_failed", error=str(refusal), reason=refusal.code
            )
            failed_any = True
            break

        try:
            destination = f.resolve(strict=True)
            original = destination.stat()
            backup = backup_original(f, backup_dir)
        except OSError as e:
            print(f"  STAMP_FAILED (backup): {e}", file=sys.stderr)
            report.update(status="stamp_failed", error=str(e))
            failed_any = True
            break
        try:
            if not _stage_and_verify(f, destination, original, backup, args, report):
                failed_any = True
                break
        except (OSError, subprocess.TimeoutExpired) as exc:
            error = (
                "ebook-meta timed out. Original untouched."
                if isinstance(exc, subprocess.TimeoutExpired)
                else str(exc)
            )
            print(f"  STAMP_FAILED: {error}", file=sys.stderr)
            report.update(status="stamp_failed", error=error)
            failed_any = True
            break
        report["status"] = "stamped_verified"
        print(f"  {ui.color('stamped and verified', GREEN)} (backup: {backup})")

    if failed_any:
        rest = files[index + 1 :]
        if rest:
            print("\n" + ui.color(f"Stopped: {len(rest)} file(s) left UNSTAMPED:", RED))
            for f in rest:
                print("  " + ui.color(f"left unstamped: {f}", RED))
                reports.append(
                    {
                        "file": str(f),
                        "status": "left_unstamped",
                        "failed_fields": [],
                        "error": None,
                    }
                )
        print(
            "\n"
            + ui.color(
                "One or more stamps FAILED verification; do not re-fight — "
                "note the file and let phase 3 fix the field in SQL.",
                RED,
            )
        )
    elif not args.apply:
        print(
            "\n" + ui.color("Dry run: pass --apply --backup-dir DIR to write.", YELLOW)
        )

    if args.json:
        payload = {
            "apply": args.apply,
            "backup_dir": str(backup_dir) if backup_dir else None,
            "files": reports,
        }
        with open_output(args.json, db_path) as (fh, _):
            json.dump(payload, fh, indent=1)
    return 1 if failed_any else 0


if __name__ == "__main__":
    sys.exit(main())
