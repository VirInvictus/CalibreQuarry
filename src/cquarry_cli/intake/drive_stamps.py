"""drive_stamps: the wave stamp driver (issue #29's tool-owned shape).

Loads a researched stamps map (filename basename -> {title, authors,
publisher, isbn, cut, notes}), coverage-asserts it against one target
directory (map keys minus discards == ebook files on disk, the diff
named both ways, the loaded size printed before anything runs), then
dispatches each file to stamp_epub.py or stamp_pdf.py by extension with
--apply --backup-dir, continuing past failures and naming the remainder.
Results land in stamp_results.json beside the stamps file (the
association the oct-15 hand-rolled driver got wrong when it wrote the
oct-14 wave's directory instead).

Retires the five hand-rolled per-wave drivers (oct11 through oct15):
adapting a prior wave's copy by string-replace silently no-op'd twice on
2026-10-15 and the adapted driver ran twice against the WRONG WAVE's
stamp table; only its hand-written coverage assert kept both runs
harmless. This driver runs that assert every time, against the ACTUAL
target directory passed, before any spawn -- pointing it at the wrong
table kills the run before any write, by construction.

Field contract (the shape the five copies converged on):
- "NONE" (or empty/absent) means the flag is OMITTED -- the stamp tools
  write exactly what they are passed, so a literal-NONE publisher would
  be a phase-3 defect;
- authors is a list, passed as repeated --author flags (the tools join
  with " & ");
- cut and notes are carried for the record and never stamped (cut names
  the byline entries removed at research time; stamp --author REPLACES
  the author list, so the cut is already applied in the authors list);
- a row with NO stampable field is a research-product bug and refuses
  the whole run (exit 2) before anything runs.

Stamps EPUBs and PDFs only. MOBI/AZW3/DJVU entries ride in the map for
the coverage assert but are NOT stamped here (the phase-1 skill routes
them by hand: ebook-meta --authors for MOBI, djvused + the filename
rename for DJVU); they are named skipped in the report and the summary.

Dry-run by default: the stamp tools run without --apply and one line
per file prints what would be dispatched; no stamp is written (the
results record still lands, so a dry review leaves its own trail).
Exit codes: 0 = every dispatched file clean, 1 = any stamp failed (the
remainder named), 2 = usage trouble (bad stamps table, coverage assert
fired, backup dir inside the target, results path inside the target).
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import NamedTuple

from cquarry.helpers import isbn_check_digit_is_valid

from cquarry_cli.intake import stamp_epub, stamp_pdf
from cquarry_cli.intake.stage import staged_target
from cquarry_cli.intake.common import (
    capture,
    check_backup_arg,
    file_operand,
    report_db_path,
)
from cquarry_cli.output import OutputRefusedError, open_output


#: Ext -> the stamp tool that owns it. Everything else in the map is a
#: named skip, never a silent one.
_STAMP_TOOLS = {".epub": stamp_epub, ".pdf": stamp_pdf}

#: The on-disk enumeration set (the hand-rolled drivers' set: the screen's
#: EBOOK_EXTENSIONS plus DJVU). Top-level files only, like every wave
#: surface: a recursive walk would sweep a prior phase's _quarantine/ in.
_EBOOK_EXTS = (".epub", ".pdf", ".mobi", ".azw3", ".djvu")

#: The known stamp-row fields. title/authors/publisher/isbn stamp; cut and
#: notes ride for the record. An unknown field is a warning, never a
#: silent drop.
_KNOWN_FIELDS = frozenset({"title", "authors", "publisher", "isbn", "cut", "notes"})


class StampRow(NamedTuple):
    fields: dict
    skip_reason: str = ""
    error: str = ""
    finding: str = ""
    input_stat: os.stat_result | None = None


def _file_changed(path: Path, original: os.stat_result) -> bool:
    try:
        current = path.stat(follow_symlinks=False)
    except OSError:
        return True
    return not os.path.samestat(original, current) or (
        original.st_size,
        original.st_mtime_ns,
        original.st_ctime_ns,
    ) != (current.st_size, current.st_mtime_ns, current.st_ctime_ns)


def _absent(value: object) -> bool:
    """The NONE family: a stamp value that means the flag is omitted.
    Case-insensitive on the word, so a Python-flavored "None" or a
    lowercase "none" in a hand-edited table cannot stamp as a literal
    title or publisher (the phase-3 defect class)."""
    return value is None or (
        isinstance(value, str) and value.strip().casefold() in ("", "none")
    )


def _load_stamps(path: Path) -> dict:
    """Read the stamps map. Anything but a JSON object of objects is a
    usage error (exit 2): a wrong-shaped table must stop before the
    coverage assert can even be computed."""
    try:
        stamps = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"ERROR: stamps file unreadable: {e}", file=sys.stderr)
        raise SystemExit(2)
    if not isinstance(stamps, dict):
        print(
            f"ERROR: stamps file is {type(stamps).__name__}, not an object of "
            "filename -> stamp rows.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return stamps


def _row_problems(fname: str, row: object) -> list[str]:
    """The plan-time validation of one stamp row. Strictness here is the
    incident protection: a malformed research product stops the run
    before any spawn, naming the rows."""
    problems: list[str] = []
    if not isinstance(row, dict):
        return [f"{fname}: row is {type(row).__name__}, not an object"]
    unknown = sorted(set(row) - _KNOWN_FIELDS)
    if unknown:
        print(
            f"WARNING: {fname}: unknown stamp field(s) ignored: {', '.join(unknown)}",
            file=sys.stderr,
        )
    present = [f for f in ("title", "publisher", "isbn") if not _absent(row.get(f))]
    authors = row.get("authors")
    if isinstance(authors, list) and authors:
        present.append("authors")
    if not present:
        return [
            f"{fname}: no stampable field (title/authors/publisher/isbn all "
            "NONE, empty, or absent)"
        ]
    if authors is not None and not _absent(authors):
        if not isinstance(authors, list) or not all(
            isinstance(a, str) and a.strip() for a in authors
        ):
            problems.append(f"{fname}: authors must be a list of non-empty strings")
    for field in ("title", "publisher", "isbn"):
        value = row.get(field)
        if value is not None and not _absent(value) and not isinstance(value, str):
            problems.append(f"{fname}: {field} must be a string")
    isbn = row.get("isbn")
    if (
        isinstance(isbn, str)
        and not _absent(isbn)
        and not isbn_check_digit_is_valid(isbn)
    ):
        problems.append(f"{fname}: isbn {isbn!r} fails its check digit")
    return problems


def _stamp_args(row: dict) -> list[str]:
    """The flag set for one row: NONE-family values OMIT the flag (the
    tools write exactly what they are passed)."""

    def option(flag: str, value: str) -> list[str]:
        return [f"{flag}={value}"] if value.startswith("-") else [flag, value]

    args: list[str] = []
    if not _absent(row.get("title")):
        args += option("--title", str(row["title"]))
    for a in row.get("authors") or []:
        args += option("--author", str(a))
    if not _absent(row.get("publisher")):
        args += option("--publisher", str(row["publisher"]))
    if not _absent(row.get("isbn")):
        args += option("--isbn", str(row["isbn"]))
    return args


def _on_disk(target: Path) -> set[str]:
    """The target directory's top-level ebook files, by basename."""
    return {
        f
        for f in os.listdir(target)
        if f.lower().endswith(_EBOOK_EXTS) and (target / f).is_file()
    }


def _outside(child: Path, parent: Path) -> bool:
    """True when child is not parent or inside it (the backup-dir rule).
    Fail-closed: a path that cannot resolve is treated as inside."""
    try:
        child_resolved = child.resolve()
        parent_resolved = parent.resolve()
    except OSError:
        return False
    return (
        parent_resolved not in child_resolved.parents
        and child_resolved != parent_resolved
    )


def add_staged_argument(parser) -> None:
    parser.add_argument(
        "--staged",
        metavar="RECEIPT",
        help="stamp the batch that `cquarry stage apply` made, instead of a "
        "directory; refused if its files no longer match the receipt",
    )


def build_parser(*, add_help=True, prog="cquarry stamp drive"):
    parser = argparse.ArgumentParser(
        add_help=add_help,
        prog=prog,
        allow_abbrev=False,
        description="Drive stamp_epub/stamp_pdf over a researched stamps map "
        "(coverage-asserted against the target directory first; dry-run by "
        "default). Mechanics only: choosing the values is the research step "
        "per the phase-1 skill.",
    )
    parser.add_argument("stamps", help="the stamps JSON map (filename -> stamp row)")
    parser.add_argument(
        "target", nargs="?", help="the directory holding the files it names"
    )
    add_staged_argument(parser)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="write the stamps (default: dry-run preview)",
    )
    parser.add_argument(
        "--backup-dir",
        help="REQUIRED with --apply: copy each file here before writing; must "
        "be OUTSIDE the target directory (the stamp tools' rule)",
    )
    parser.add_argument(
        "--format",
        choices=("epub", "pdf"),
        default="",
        help="dispatch only this format (the pdf/epub split); the coverage "
        "assert still covers the whole map and directory",
    )
    parser.add_argument(
        "--discard",
        action="append",
        default=[],
        metavar="NAME",
        help="map key excluded from the coverage (a quarantined or deleted "
        "file); repeatable, and a discarded name still on disk is an error",
    )
    parser.add_argument(
        "--results",
        default="",
        help="the results JSON path (default: stamp_results.json beside the "
        "stamps file; refused inside the target directory)",
    )
    return parser


def main(argv=None) -> int:
    return execute(build_parser().parse_args(argv))


def execute(args) -> int:
    if rc := check_backup_arg(args.backup_dir):
        return rc

    try:
        with staged_target(args) as (target, record):
            return _execute(args, target, record)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


def _execute(args, target: Path, record) -> int:
    stamps_path = Path(args.stamps).expanduser()
    if not target.is_dir():
        print(f"ERROR: target directory not found: {target}", file=sys.stderr)
        return 2
    stamps = _load_stamps(stamps_path)

    problems: list[str] = []
    for fname, row in stamps.items():
        problems.extend(_row_problems(str(fname), row))
    if problems:
        print(
            "ERROR: bad stamp rows (fix the research product, then re-run):",
            file=sys.stderr,
        )
        for p in problems:
            print(f"  {p}", file=sys.stderr)
        return 2

    discards = set(args.discard)
    for name in sorted(discards - set(stamps)):
        print(f"WARNING: --discard {name!r} is not in the stamps map", file=sys.stderr)
    planned = {
        name: StampRow(row) for name, row in stamps.items() if name not in discards
    }
    return drive_plan(
        args,
        target,
        planned,
        stamps_path=stamps_path,
        discarded=len(discards),
        record=record,
    )


def _plan_rails(args, target: Path, stamps_path: Path | None):
    """The apply/backup/results rail validation and derivation, shared
    by drive_plan and stamp intake's pre-scan door (#322): stamp intake
    validates BEFORE the minutes-long metadata scan, so a typo'd flag is
    an immediate exit 2. Returns ``(error, backup_dir, results_path)``;
    the paths are meaningful only when ``error`` is None."""
    backup_dir: Path | None = None
    if args.apply:
        if not args.backup_dir:
            return (
                "--apply requires --backup-dir (back up originals OUTSIDE "
                "the target directory).",
                None,
                None,
            )
        backup_dir = Path(args.backup_dir).expanduser()
        if not _outside(backup_dir, target):
            return (
                "--backup-dir must sit OUTSIDE the target directory "
                "(the stamp tools' rule).",
                None,
                None,
            )
        backup_dir.mkdir(parents=True, exist_ok=True)
    elif args.backup_dir:
        # A dry preview with a backup dir shows the command the apply
        # run would carry, not a literal "None".
        backup_dir = Path(args.backup_dir).expanduser()

    if args.results:
        results_path = Path(args.results).expanduser()
    elif stamps_path is not None:
        results_path = stamps_path.resolve().parent / "stamp_results.json"
    else:
        results_path = target.parent / f"{target.name}-stamp-results.json"
    if not _outside(results_path, target):
        return (
            "the results file must not land inside the target directory "
            "(nothing writes into the wave tree).",
            None,
            None,
        )
    if stamps_path is not None and results_path.resolve() == stamps_path.resolve():
        return ("the results file must not be the stamps file itself.", None, None)
    if results_path.is_dir():
        return (f"--results needs a file path: {results_path}", None, None)
    try:
        report_db_path(str(results_path), None)
    except OutputRefusedError as e:
        return (str(e), None, None)
    return None, backup_dir, results_path


def drive_plan(
    args,
    target: Path,
    planned: dict[str, StampRow],
    *,
    stamps_path: Path | None = None,
    discarded: int = 0,
    record=None,
) -> int:
    """Check coverage, run the file stampers, and save the shared result ledger."""
    on_disk = _on_disk(target)
    missing = set(planned) - on_disk
    extra = on_disk - set(planned)
    if missing or extra:
        print("ERROR: coverage assert FAILED:", file=sys.stderr)
        if missing:
            print(
                f"  stamp map names {len(missing)} file(s) not on disk:",
                file=sys.stderr,
            )
            for f in sorted(missing):
                print(f"    {f}", file=sys.stderr)
        if extra:
            print(
                f"  {len(extra)} file(s) on disk with no stamp:",
                file=sys.stderr,
            )
            for f in sorted(extra):
                print(f"    {f}", file=sys.stderr)
        return 2
    discard_note = f", {discarded} discarded" if discarded else ""
    label = "stamps" if stamps_path is not None else "intake rows"
    print(
        f"coverage assert OK: {len(planned)} {label}{discard_note} "
        f"== {len(on_disk)} files on disk",
        flush=True,
    )

    error, backup_dir, results_path = _plan_rails(args, target, stamps_path)
    if error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2

    done: list[str] = []
    failed: list[dict] = []
    skipped: list[dict] = []
    findings: list[dict] = []
    total = len(planned)
    for index, fname in enumerate(sorted(planned), 1):
        row = planned[fname]
        ext = os.path.splitext(fname)[1].lower()
        tool = _STAMP_TOOLS.get(ext)
        path = target / fname
        if row.finding:
            findings.append({"file": fname, "detail": row.finding})
            print(f"  {fname}: {row.finding}", flush=True)
        error = row.error
        if row.input_stat is not None and _file_changed(path, row.input_stat):
            error = "file changed after reading embedded metadata"
        if error:
            failed.append({"file": fname, "detail": error})
            print(f"[{index}/{total}] FAIL {fname[:56]} :: {error}", flush=True)
            continue
        reason = row.skip_reason
        if stamps_path is None and path.is_symlink():
            reason = "symbolic link"
        if reason:
            skipped.append({"file": fname, "reason": reason})
            print(f"[{index}/{total}] SKIP ({reason}) {fname[:56]}", flush=True)
            continue
        if tool is None:
            skipped.append(
                {
                    "file": fname,
                    "reason": f"unstampable format ({ext}; the phase-1 skill "
                    "routes it by hand)",
                }
            )
            print(
                f"[{index}/{total}] SKIP (unstampable format {ext}) {fname[:56]}",
                flush=True,
            )
            continue
        if args.format and ext != f".{args.format}":
            skipped.append({"file": fname, "reason": f"outside --format {args.format}"})
            print(
                f"[{index}/{total}] SKIP (outside --format {args.format}) {fname[:56]}",
                flush=True,
            )
            continue
        flags = _stamp_args(row.fields)
        argv = [file_operand(path), *flags]
        if backup_dir is not None:
            argv += ["--backup-dir", file_operand(backup_dir)]
        if args.apply:
            argv.append("--apply")
        mode = "APPLY" if args.apply else "DRY"
        print(f"[{index}/{total}] {mode} stamp {ext[1:]} {fname[:56]}", flush=True)
        print(f"    {' '.join(flags)}", flush=True)
        result = capture(tool.main, argv)
        rc = result.returncode
        if rc == 0:
            done.append(fname)
        else:
            stderr = result.stderr.strip().splitlines()
            stdout = result.stdout.strip().splitlines()
            failure = next(
                (
                    re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
                    for line in [*stderr, *stdout]
                    if "STAMP_FAILED" in line
                ),
                None,
            )
            lines = stderr or stdout
            detail = (failure or (lines[0] if lines else ""))[:160]
            failed.append({"file": fname, "detail": detail})
            print(
                f"[{index}/{total}] FAIL (stamp {ext[1:]} rc {rc}) {fname[:56]} :: {detail}",
                flush=True,
            )

    if record is not None:
        record(done)
    report = {
        "stamps_file": str(stamps_path) if stamps_path is not None else None,
        "target_dir": str(target),
        "backup_dir": str(backup_dir) if backup_dir else None,
        "apply": bool(args.apply),
        "format_filter": args.format or None,
        "loaded": total,
        "done": done,
        "failed": failed,
        "skipped": skipped,
    }
    if stamps_path is None:
        report["findings"] = findings
    results_written = False
    try:
        with open_output(str(results_path), None) as (stream, _):
            json.dump(report, stream, indent=1, ensure_ascii=False)
        results_written = True
    except (OSError, OutputRefusedError) as e:
        print(f"ERROR: could not write the results file: {e}", file=sys.stderr)
    suffix = f", {len(skipped)} skipped" if skipped else ""
    results_note = f"; results: {results_path}" if results_written else ""
    print(
        f"\n{'stamped' if args.apply else 'previewed'} "
        f"{len(done)}, FAILED {len(failed)}{suffix}{results_note}",
        flush=True,
    )
    for entry in failed:
        print(f"  REMAINDER: {entry['file']}", flush=True)
    return 1 if failed or not results_written else 0


if __name__ == "__main__":
    sys.exit(main())

STAMP_TOOLS = _STAMP_TOOLS  # the #327 public name

on_disk_ebooks = _on_disk  # the #327 public name
