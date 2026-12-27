"""Inventory download folders and copy the books into one checked batch (#377).

``stage plan`` reads the folders you name and writes a plan: every book file
with its digest, the files that aren't ready, and the name each copy will get.
``stage apply`` copies exactly the planned files into a new dated folder and
keeps a receipt that maps each copy to its original. ``run phase1`` and the
stampers take that receipt with ``--staged``, so they only ever work on the
reviewed set. ``stage archive`` moves the originals into the batch.

Nothing here deletes or overwrites a file. Every step can be run again after
an interruption: the receipt records what is done, and a file that is already
in place is recognized by its digest.
"""

import argparse
import hmac
import json
import os
import shlex
import shutil
import stat
import sys
import time
import unicodedata
import zipfile
from collections import Counter
from collections.abc import Iterable, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from vir_tui import core as ui

from cquarry_cli import acquisition
from cquarry_cli.intake.common import report_db_path
from cquarry_cli.output import open_output

PLAN_SCHEMA = "intake-plan/1"
RECEIPT_SCHEMA = "intake-receipt/1"
RECEIPT_NAME = "receipt.json"
FILES_DIR = "files"
ORIGINALS_DIR = "originals"

#: Names download programs give an unfinished file.
_PARTIAL_SUFFIXES = (
    ".!qb",
    ".!ut",
    ".aria2",
    ".crdownload",
    ".download",
    ".opdownload",
    ".part",
    ".partial",
    ".tmp",
)
# One fixed name: a book's own name may already be as long as names can get.
_COPYING = ".cquarry-copying"
_MAX_NAME = 255
_COPY_KEYS = ("sha256", "size")

#: Why a file is held, for the report.
HOLD_REASONS = {
    "partial": "an unfinished download",
    "active": "still being written",
    "empty": "empty",
    "incomplete": "a damaged or unfinished EPUB",
    "symlink": "a symbolic link; it is not followed",
    "unreadable": "unreadable",
    "name": "its name isn't valid UTF-8; rename it first",
}


class StageError(ValueError):
    """A plan, receipt or folder that can't be used."""


def _printable(name: str) -> str:
    """The name with any undecodable bytes escaped, so it can be saved."""
    return os.fsencode(name).decode("utf-8", "backslashreplace")


# --- inventory -------------------------------------------------------------------


def _ebook_name(name: str) -> str | None:
    """The book name behind a file name, also for an unfinished download."""
    from cquarry_cli.run_phases.phase1 import _EBOOK_EXTS

    lowered = name.lower()
    for suffix in _PARTIAL_SUFFIXES:
        if lowered.endswith(suffix):
            name = name[: -len(suffix)]
            break
    return name if os.path.splitext(name)[1].lower() in _EBOOK_EXTS else None


def _open_for_writing(files: Iterable[tuple[int, int]]) -> set[tuple[int, int]]:
    """Which of these (device, inode) pairs a running program is writing.

    Reads /proc, so it sees this user's programs on Linux. Elsewhere the
    modification time is the only sign."""
    wanted, found = set(files), set()
    if not wanted:
        return found
    for process in Path("/proc").glob("[0-9]*"):
        try:
            handles = list(os.scandir(process / "fd"))
        except OSError:
            continue
        for handle in handles:
            try:
                info = os.stat(handle.path)
                if (key := (info.st_dev, info.st_ino)) not in wanted:
                    continue
                flags = (process / "fdinfo" / handle.name).read_text()
            except OSError:
                continue
            mode = next((x for x in flags.splitlines() if x.startswith("flags:")), "")
            if mode and int(mode.split()[1], 8) & (os.O_WRONLY | os.O_RDWR):
                found.add(key)
    return found


def _content_problem(path: Path) -> tuple[str, str]:
    """(hold reason, warning) from the first look inside a book file."""
    suffix = path.suffix.lower()
    if suffix == ".epub":
        return ("", "") if zipfile.is_zipfile(path) else ("incomplete", "")
    with path.open("rb") as stream:
        head = stream.read(1024)
        size = stream.seek(0, os.SEEK_END)
        stream.seek(max(0, size - 2048))
        tail = stream.read()
    if suffix == ".pdf":
        if b"%PDF-" not in head:
            return "", "it doesn't start like a PDF"
        return "", "" if b"%%EOF" in tail else "the PDF has no end marker"
    if suffix == ".djvu":
        return "", "" if head.startswith(b"AT&T") else "it doesn't start like a DjVu"
    known = head[60:68] in (b"BOOKMOBI", b"TEXtREAd")
    return "", "" if known else "it doesn't start like a MOBI or AZW3 file"


def _walk(root: Path, exclude_dirs: Sequence[str], exclude_globs: Sequence[str]):
    """Yield ``(path, book name, how)``: how is "", "symlink" or "excluded"."""
    from cquarry_cli.run_phases.phase1 import _RESERVED_DIRS, _excluded

    def failed(error: OSError) -> None:
        raise StageError(f"could not read {error.filename}: {error.strerror}")

    for folder, folders, names in os.walk(root, onerror=failed):
        folders[:] = sorted(name for name in folders if name not in _RESERVED_DIRS)
        parts = Path(folder).relative_to(root).parts
        for name in folders:
            link = Path(folder) / name
            if link.is_symlink() and name not in exclude_dirs:
                yield link, None, "symlink"
        for name in sorted(names):
            if (book := _ebook_name(name)) is None:
                continue
            path = Path(folder) / name
            if _excluded(parts, name, exclude_dirs, exclude_globs):
                yield path, book, "excluded"
            else:
                yield path, book, "symlink" if path.is_symlink() else ""


def inventory(
    roots: Sequence[Path],
    *,
    exclude_dirs: Sequence[str] = (),
    exclude_globs: Sequence[str] = (),
    settle: float = 30,
) -> tuple[list[dict], list[dict], list[str]]:
    """(ready files, held files, excluded paths) under ``roots``."""
    ready, held, excluded, found = [], [], [], []
    for root in roots:
        for path, book, how in _walk(root, exclude_dirs, exclude_globs):
            shown = _printable(str(path))
            row = {"path": shown, "root": str(root)}
            if how == "excluded":
                excluded.append(shown)
            elif how:
                held.append(row | {"reason": how})
            elif shown != str(path):
                held.append(row | {"reason": "name"})
            else:
                found.append((path, book, row))
    # A finished name beside its own marker (book.epub + book.epub.aria2) is
    # still being fetched.
    marked = {path.with_name(book) for path, book, _ in found if path.name != book}
    stats = {}
    for path, _book, _row in found:
        try:
            stats[path] = path.stat(follow_symlinks=False)
        except OSError:
            continue
    writing = _open_for_writing((s.st_dev, s.st_ino) for s in stats.values())
    now = time.time()
    for path, book, row in found:
        info = stats.get(path)
        row["size"] = info.st_size if info else None
        reason = warning = detail = ""
        evidence = None
        if path.name != book or path in marked:
            reason = "partial"
        elif info is None or not stat.S_ISREG(info.st_mode):
            reason = "unreadable"
        elif not info.st_size:
            reason = "empty"
        elif (info.st_dev, info.st_ino) in writing or 0 <= now - info.st_mtime < settle:
            reason = "active"
        else:
            try:
                reason, warning = _content_problem(path)
                evidence = None if reason else acquisition.fingerprint(path)
            except (OSError, ValueError) as exc:
                reason, detail = "unreadable", str(exc)
        if reason:
            held.append(
                row | {"reason": reason} | ({"detail": detail} if detail else {})
            )
            continue
        row |= {"format": path.suffix[1:].upper(), "source": evidence}
        if warning:
            row["warning"] = warning
        ready.append(row)
    return ready, held, excluded


def _assign_names(ready: list[dict], *, skip_identical: bool) -> None:
    """Give every copy its own name and mark files with the same content."""
    first: dict[str, str] = {}

    def key(name: str) -> str:
        # Two names that some file systems treat as one count as the same.
        return unicodedata.normalize("NFC", name).casefold()

    counts = Counter(key(Path(row["path"]).name) for row in ready)
    taken: set[str] = set()
    for row in ready:
        name = Path(row["path"]).name
        digest = row["source"]["sha256"]
        if digest in first:
            row["identical_to"] = first[digest]
            if skip_identical:
                row["name"] = None
                continue
        else:
            first[digest] = row["path"]
        if counts[key(name)] > 1:
            row["same_name"] = True
        stem, suffix = os.path.splitext(name)
        number = 1
        while key(name) in taken:
            number += 1
            ending = f" ({number}){suffix}"
            while len(os.fsencode(stem + ending)) > _MAX_NAME:
                stem = stem[:-1]
            name = stem + ending
        taken.add(key(name))
        row["name"] = name


# --- plans and receipts ------------------------------------------------------------


def _sealed(body: dict) -> dict:
    body = {key: value for key, value in body.items() if key != "digest"}
    return {**body, "digest": acquisition.json_digest(body)}


def _load(path: str | Path, schema: str, what: str) -> dict:
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
    except (OSError, ValueError) as exc:
        raise StageError(f"cannot read the {what} {path}: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema") != schema:
        raise StageError(f"{path} is not a {what} ({schema})")
    digest = data.get("digest")
    if not isinstance(digest, str) or not hmac.compare_digest(
        digest, _sealed(data)["digest"]
    ):
        raise StageError(f"{path} was edited after it was written")
    for row in data["files"]:
        if (name := row["name"]) is not None and Path(name).name != name:
            raise StageError(f"{path} names a file outside its batch: {name}")
    return data


def _library_above(path: Path) -> Path | None:
    for folder in (path, *path.parents):
        if (folder / "metadata.db").is_file():
            return folder
    return None


def _check_folders(roots: list[Path], workspace: Path) -> None:
    for path in (*roots, workspace):
        if library := _library_above(path):
            raise StageError(f"{path} is inside the Calibre library {library}")
    for index, root in enumerate(roots):
        if workspace.is_relative_to(root):
            raise StageError(f"the workspace {workspace} is inside {root}")
        for other in roots[:index]:
            if root.is_relative_to(other) or other.is_relative_to(root):
                raise StageError(f"{other} and {root} overlap; name only one of them")


def make_plan(
    folders: Sequence[str],
    workspace: str,
    *,
    exclude_dirs: Sequence[str] = (),
    exclude_globs: Sequence[str] = (),
    settle: float = 30,
    skip_identical: bool = False,
) -> dict:
    roots = [Path(folder).expanduser().resolve() for folder in folders]
    base = Path(workspace).expanduser().resolve()
    for root in roots:
        if not root.is_dir():
            raise StageError(f"no such folder: {root}")
    _check_folders(roots, base)
    ready, held, excluded = inventory(
        roots, exclude_dirs=exclude_dirs, exclude_globs=exclude_globs, settle=settle
    )
    _assign_names(ready, skip_identical=skip_identical)
    now = datetime.now().astimezone()
    number, batch = 1, base / f"{now:%Y-%m-%d}-intake"
    while batch.exists():
        number += 1
        batch = base / f"{now:%Y-%m-%d}-intake-{number}"
    return _sealed(
        {
            "schema": PLAN_SCHEMA,
            "created": now.isoformat(timespec="seconds"),
            "roots": [str(root) for root in roots],
            "batch": str(batch),
            "files": ready,
            "held": held,
            "excluded": excluded,
        }
    )


class Batch:
    """A staged batch: its folder, its receipt, and what is in it now."""

    def __init__(self, receipt: Path, data: dict) -> None:
        self.receipt = receipt
        self.root = receipt.parent
        self.directory = self.root / FILES_DIR
        self.data = data
        self.rows = {row["name"]: row for row in data["files"]}

    @classmethod
    def open(cls, path: str | Path) -> Batch:
        receipt = Path(path).expanduser().absolute()
        if receipt.is_dir():
            receipt /= RECEIPT_NAME
        data = _load(receipt, RECEIPT_SCHEMA, "staging receipt")
        return cls(receipt, data)

    @classmethod
    @contextmanager
    def locked(cls, path: str | Path):
        """The batch, held so that no other cquarry command changes it."""
        lock = acquisition.batch_lock(str(cls.open(path).receipt))
        try:
            lock.__enter__()
        except ValueError:
            raise StageError("another cquarry command is using this batch") from None
        try:
            yield cls.open(path)
        finally:
            lock.__exit__(None, None, None)

    def save(self) -> None:
        self.data = _sealed(self.data)
        acquisition.atomic_json(self.receipt, self.data)

    def path(self, row: dict) -> Path:
        return self.directory / row["name"]

    def note(self, step: str, **detail) -> None:
        when = datetime.now().astimezone().isoformat(timespec="seconds")
        self.data["history"].append({"step": step, "when": when, **detail})

    def differences(self) -> list[dict]:
        """Every way the folder no longer matches the receipt."""
        found = []
        for name, row in self.rows.items():
            if row["state"] != "staged":
                found.append({"file": name, "problem": "not staged yet"})
                continue
            try:
                now = acquisition.content(self.path(row))
            except FileNotFoundError:
                found.append({"file": name, "problem": "missing"})
            except (OSError, ValueError) as exc:
                found.append({"file": name, "problem": f"unreadable: {exc}"})
            else:
                if now != row["current"]:
                    found.append({"file": name, "problem": "changed", "now": now})
        for folder, _folders, names in os.walk(self.directory):
            for name in sorted(names):
                relative = str((Path(folder) / name).relative_to(self.directory))
                if relative not in self.rows:
                    found.append({"file": relative, "problem": "not in the receipt"})
        return found

    def require_exact(self) -> None:
        if found := self.differences():
            lines = "\n".join(f"  {row['file']}: {row['problem']}" for row in found)
            raise StageError(
                f"the staged files don't match {self.receipt}:\n{lines}\n"
                "Run `cquarry stage check` on the receipt; add --accept if you "
                "changed those files on purpose."
            )

    def advance(self, step: str, names: Iterable[str]) -> list[str]:
        """Record the new content of files that ``step`` changed."""
        changed = []
        for name in names:
            row = self.rows[name]
            now = acquisition.content(self.path(row))
            if now != row["current"]:
                changed.append({"file": name, "before": row["current"], "after": now})
                row["current"] = now
        if changed:
            self.note(step, files=changed)
            self.save()
        return [row["file"] for row in changed]


@contextmanager
def staged_target(args):
    """The folder a stamp command works on, from DIR or ``--staged``.

    Yields ``(folder, record)``; ``record(names)`` updates the receipt after
    the command changed those files."""
    receipt = getattr(args, "staged", None)
    if (receipt is None) == (args.target is None):
        raise StageError("name either a target folder or --staged RECEIPT")
    if receipt is None:
        yield Path(args.target).expanduser(), lambda _names: None
        return
    with Batch.locked(receipt) as batch:
        batch.require_exact()
        yield batch.directory, lambda names: batch.advance("stamp", names)


# --- copying and moving --------------------------------------------------------------


def _same(path: Path, expected: dict) -> bool:
    try:
        now = acquisition.content(path)
    except OSError, ValueError:
        return False
    return all(now[key] == expected[key] for key in _COPY_KEYS)


def _sync_folder(folder: Path) -> None:
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _install_copy(source: Path, expected: dict, destination: Path) -> None:
    """Copy ``source`` to a name that must not exist yet, and verify it."""
    if destination.exists():
        # An earlier run stopped after the copy and before the receipt.
        if _same(destination, expected):
            return
        raise StageError(f"{destination} already exists with other content")
    temporary = destination.with_name(_COPYING)
    temporary.unlink(missing_ok=True)
    try:
        now = acquisition.fingerprint(source, copy_to=temporary)
        if any(now[key] != expected[key] for key in _COPY_KEYS):
            raise StageError("the file changed since the plan was made")
        info = source.stat()
        os.utime(temporary, ns=(info.st_atime_ns, info.st_mtime_ns))
        with temporary.open("rb") as stream:
            os.fsync(stream.fileno())
        if not _same(temporary, expected):
            raise StageError("the copy doesn't match the original")
        try:
            os.link(temporary, destination)
        except FileExistsError:
            raise StageError(f"{destination} already exists") from None
        except OSError:
            # No hard links on this file system. Holding the name first keeps
            # the replacement from landing on someone else's file.
            os.close(os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            os.replace(temporary, destination)
        _sync_folder(destination.parent)
    finally:
        temporary.unlink(missing_ok=True)


def _archive_original(batch: Batch, row: dict) -> None:
    """Move one original into the batch, verified on both sides."""
    source, expected = Path(row["original"]["path"]), row["original"]
    folder = batch.root / ORIGINALS_DIR / str(row["number"])
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / source.name
    if not os.path.lexists(source):
        if _same(destination, expected):
            row["archived"] = str(destination)
            return
        raise StageError("the original is gone")
    if source.is_symlink() or not _same(source, expected):
        raise StageError("the original changed since it was staged")
    if not destination.exists() and source.stat().st_dev == folder.stat().st_dev:
        # The numbered folder is this file's own, so the name is free.
        os.rename(source, destination)
        _sync_folder(folder)
    else:
        _install_copy(source, expected, destination)
        # The archived copy is verified and on disk; this completes the move.
        source.unlink()
    if not _same(destination, expected):
        raise StageError(f"the archived copy at {destination} doesn't match")
    row["archived"] = str(destination)


def _new_batch(plan: dict) -> Batch:
    root = Path(plan["batch"])
    rows = [
        {
            "number": number,
            "name": row["name"],
            "format": row["format"],
            "original": {
                "path": row["path"],
                "root": row["root"],
                **{key: row["source"][key] for key in _COPY_KEYS},
            },
            "state": "pending",
            "current": None,
            "archived": None,
        }
        for number, row in enumerate(plan["files"], 1)
        if row["name"] is not None
    ]
    if not rows:
        raise StageError("the plan has no files that are ready to stage")
    need = sum(row["original"]["size"] for row in rows)
    existing = next(p for p in (root, *root.parents) if p.exists())
    if (free := shutil.disk_usage(existing).free) < need:
        raise StageError(
            f"not enough space for the copies: {need / 1e6:.0f} MB needed, "
            f"{free / 1e6:.0f} MB free at {existing}"
        )
    root.mkdir(parents=True)
    (root / FILES_DIR).mkdir()
    batch = Batch(
        root / RECEIPT_NAME,
        {
            "schema": RECEIPT_SCHEMA,
            "created": datetime.now().astimezone().isoformat(timespec="seconds"),
            "plan": plan["digest"],
            "roots": plan["roots"],
            "files": rows,
            "held": plan["held"],
            "history": [],
        },
    )
    batch.save()
    return batch


def apply_plan(plan: dict) -> tuple[Batch, list[dict]]:
    """Copy the planned files; returns the batch and the files that failed."""
    root = Path(plan["batch"])
    _check_folders([Path(r) for r in plan["roots"]], root.parent)
    if (root / RECEIPT_NAME).exists():
        batch = Batch.open(root)
        if batch.data["plan"] != plan["digest"]:
            raise StageError(f"{root} belongs to another plan; make a new plan")
    elif root.exists():
        raise StageError(f"{root} already exists and has no receipt; make a new plan")
    else:
        batch = _new_batch(plan)
    failed = []
    with Batch.locked(batch.receipt) as batch:
        copied = 0
        for row in batch.rows.values():
            if row["state"] == "staged":
                continue
            original = row["original"]
            try:
                _install_copy(Path(original["path"]), original, batch.path(row))
            except (OSError, ValueError) as exc:
                failed.append({"file": original["path"], "problem": str(exc)})
                continue
            row["state"] = "staged"
            row["current"] = {key: original[key] for key in _COPY_KEYS}
            copied += 1
            batch.save()
        if copied:
            batch.note("stage", copied=copied)
            batch.save()
    return batch, failed


# --- commands ------------------------------------------------------------------------


def _print_json(payload: dict) -> None:
    print(json.dumps(payload, indent=1, ensure_ascii=False))


def _print_plan(plan: dict, saved: str | None) -> None:
    ready = [row for row in plan["files"] if row["name"] is not None]
    size = sum(row["source"]["size"] for row in ready)
    print(f"{len(ready)} file(s) ready to stage ({size / 1e6:.1f} MB)")
    print(f"Batch folder: {plan['batch']}")
    for row in ready:
        original = Path(row["path"])
        print(f"  {original.relative_to(row['root'])}")
        if row["name"] != original.name:
            print(f"      staged as {row['name']} (another file has this name)")
        if row.get("identical_to"):
            print(f"      same content as {row['identical_to']}")
        if row.get("warning"):
            print(f"      check this file: {row['warning']}")
    skipped = [row for row in plan["files"] if row["name"] is None]
    if skipped:
        print(f"\n{len(skipped)} identical file(s) not staged (--skip-identical):")
        for row in skipped:
            print(f"  {row['path']}\n      same content as {row['identical_to']}")
    if plan["held"]:
        print(ui.color(f"\n{len(plan['held'])} file(s) held:", ui.YELLOW))
        for row in plan["held"]:
            why = row.get("detail") or HOLD_REASONS[row["reason"]]
            print(f"  {row['path']}: {why}")
    if plan["excluded"]:
        print(f"\n{len(plan['excluded'])} file(s) excluded.")
    if not ready:
        return
    if saved:
        print(f"\nTo copy these files: cquarry stage apply {shlex.quote(saved)}")
    else:
        print("\nNothing was written. Add --output PLAN.json to save this plan.")


def plan_parser(*, add_help=True, prog="cquarry stage plan"):
    parser = argparse.ArgumentParser(
        prog=prog,
        add_help=add_help,
        allow_abbrev=False,
        description="List the book files in download folders and plan checked "
        "copies of them. Reads only.",
    )
    parser.add_argument(
        "folders", nargs="+", metavar="DIR", help="folders to search, with subfolders"
    )
    parser.add_argument(
        "--workspace",
        required=True,
        metavar="DIR",
        help="where the dated batch folder will go; outside the searched folders",
    )
    parser.add_argument(
        "--output", metavar="PLAN", help="save the plan here for `stage apply`"
    )
    parser.add_argument(
        "--exclude-dir",
        dest="exclude_dirs",
        action="append",
        default=[],
        metavar="NAME",
        help="skip every folder with this name (repeatable)",
    )
    parser.add_argument(
        "--exclude",
        dest="exclude_globs",
        action="append",
        default=[],
        metavar="GLOB",
        help="skip files whose name matches this pattern (repeatable)",
    )
    parser.add_argument(
        "--settle",
        type=float,
        default=30,
        metavar="SECONDS",
        help="hold files changed more recently than this (default: 30)",
    )
    parser.add_argument(
        "--skip-identical",
        action="store_true",
        help="stage one copy of files with the same content (default: stage all)",
    )
    parser.add_argument("--format", choices=("text", "json"), default="text")
    return parser


def execute_plan(args) -> int:
    from cquarry_cli.run_phases.phase1 import _exclusion_refusal

    if refusal := _exclusion_refusal(args.exclude_dirs, args.exclude_globs):
        raise StageError(refusal)
    if args.settle < 0:
        raise StageError("--settle needs zero or more seconds")
    output = None
    if args.output is not None:
        output = Path(args.output).expanduser().absolute()
        for folder in args.folders:
            if output.resolve().is_relative_to(Path(folder).expanduser().resolve()):
                raise StageError(f"--output must be outside {folder}")
        report_db_path(str(output), None)
    plan = make_plan(
        args.folders,
        args.workspace,
        exclude_dirs=args.exclude_dirs,
        exclude_globs=args.exclude_globs,
        settle=args.settle,
        skip_identical=args.skip_identical,
    )
    if output is not None:
        with open_output(str(output), None) as (stream, _path):
            json.dump(plan, stream, indent=1, ensure_ascii=False)
            stream.write("\n")
    if args.format == "json":
        _print_json(plan)
    else:
        _print_plan(plan, str(output) if output is not None else None)
    return 1 if plan["held"] else 0


def apply_parser(*, add_help=True, prog="cquarry stage apply"):
    parser = argparse.ArgumentParser(
        prog=prog,
        add_help=add_help,
        allow_abbrev=False,
        description="Copy a plan's files into its batch folder and write a receipt. "
        "Run it again to continue after an interruption.",
    )
    parser.add_argument("plan", metavar="PLAN", help="the file `stage plan` saved")
    parser.add_argument(
        "--relocate",
        action="store_true",
        help="also move the originals into the batch, as `stage archive` does",
    )
    parser.add_argument("--format", choices=("text", "json"), default="text")
    return parser


def execute_apply(args) -> int:
    batch, failed = apply_plan(_load(args.plan, PLAN_SCHEMA, "staging plan"))
    if args.relocate and not failed:
        failed = archive(batch.receipt)[1]
    batch = Batch.open(batch.receipt)
    staged = sum(row["state"] == "staged" for row in batch.rows.values())
    if args.format == "json":
        _print_json(
            {
                "receipt": str(batch.receipt),
                "files": batch.data["files"],
                "failed": failed,
            }
        )
    else:
        for row in failed:
            print(f"FAILED {row['file']}: {row['problem']}")
        print(f"Staged {staged} of {len(batch.rows)} file(s) in {batch.directory}")
        print(f"Receipt: {batch.receipt}")
        if not failed:
            print(
                f"Next: cquarry run phase1 --staged {shlex.quote(str(batch.receipt))}"
            )
    return 1 if failed else 0


def check_parser(*, add_help=True, prog="cquarry stage check"):
    parser = argparse.ArgumentParser(
        prog=prog,
        add_help=add_help,
        allow_abbrev=False,
        description="Compare a batch folder with its receipt.",
    )
    parser.add_argument("receipt", metavar="RECEIPT", help="the batch's receipt.json")
    parser.add_argument(
        "--accept",
        action="store_true",
        help="record files you changed on purpose; missing or added files stay an error",
    )
    parser.add_argument("--format", choices=("text", "json"), default="text")
    return parser


def execute_check(args) -> int:
    batch = Batch.open(args.receipt)
    accepted: list[str] = []
    if args.accept:
        with Batch.locked(batch.receipt) as batch:
            changed = [
                r["file"] for r in batch.differences() if r["problem"] == "changed"
            ]
            accepted = batch.advance("accept", changed)
    found = batch.differences()
    archived = sum(row["archived"] is not None for row in batch.rows.values())
    if args.format == "json":
        _print_json(
            {
                "receipt": str(batch.receipt),
                "files": batch.data["files"],
                "accepted": accepted,
                "differences": found,
            }
        )
    else:
        for name in accepted:
            print(f"Recorded the change to {name}")
        for row in found:
            print(f"  {row['file']}: {row['problem']}")
        good = len(batch.rows) - len({row["file"] for row in found} & set(batch.rows))
        print(
            f"{good} of {len(batch.rows)} staged file(s) match the receipt; "
            f"{archived} original(s) archived."
        )
    return 1 if found else 0


def archive(
    receipt: str | Path, *, manifest: str | None = None, apply: bool = True
) -> tuple[list[dict], list[dict]]:
    """Move originals into the batch; returns the wanted rows and failures."""
    with Batch.locked(receipt) as batch:
        rows = [row for row in batch.rows.values() if row["archived"] is None]
        if manifest is not None:
            imported = _imported_paths(manifest)
            rows = [
                row for row in rows if os.path.realpath(batch.path(row)) in imported
            ]
        failed = [
            {"file": row["original"]["path"], "problem": "not staged yet"}
            for row in rows
            if row["state"] != "staged"
        ]
        rows = [row for row in rows if row["state"] == "staged"]
        if apply:
            for row in rows:
                try:
                    _archive_original(batch, row)
                except (OSError, ValueError) as exc:
                    problem = {"file": row["original"]["path"], "problem": str(exc)}
                    failed.append(problem)
                else:
                    batch.save()
            if moved := sum(row["archived"] is not None for row in rows):
                batch.note("archive", moved=moved)
                batch.save()
    return rows, failed


def _imported_paths(manifest_path: str) -> set[str]:
    """The staged files a phase-2 receipt proves were imported."""
    from cquarry_cli import manifest

    path = str(Path(manifest_path).expanduser().resolve())
    receipt = acquisition.load_receipt(acquisition.receipt_path(path))
    if receipt.get("approval") != manifest.review_identity(manifest.load(path)):
        raise StageError("the import receipt belongs to a different approval")
    return {os.path.realpath(name) for name in receipt["books"]}


def archive_parser(*, add_help=True, prog="cquarry stage archive"):
    parser = argparse.ArgumentParser(
        prog=prog,
        add_help=add_help,
        allow_abbrev=False,
        description="Move a batch's original files out of the download folders and "
        "into the batch. Previews unless --apply is given.",
    )
    parser.add_argument("receipt", metavar="RECEIPT", help="the batch's receipt.json")
    parser.add_argument(
        "--manifest",
        metavar="FILE",
        help="only files that this phase-1 manifest's import receipt covers",
    )
    parser.add_argument("--apply", action="store_true", help="move the files")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    return parser


def execute_archive(args) -> int:
    rows, failed = archive(args.receipt, manifest=args.manifest, apply=args.apply)
    moved = [row for row in rows if row["archived"] is not None]
    if args.format == "json":
        _print_json(
            {
                "applied": args.apply,
                "originals": [row["original"]["path"] for row in rows],
                "moved": [
                    {"from": row["original"]["path"], "to": row["archived"]}
                    for row in moved
                ],
                "failed": failed,
            }
        )
    else:
        for row in failed:
            print(f"FAILED {row['file']}: {row['problem']}")
        if args.apply:
            print(f"Moved {len(moved)} original(s) into the batch.")
        else:
            for row in rows:
                print(f"  {row['original']['path']}")
            print(f"{len(rows)} original(s) would move into the batch. Add --apply.")
    return 1 if failed else 0


def _command(parser, execute):
    def run(args) -> int:
        try:
            return execute(args)
        except (ValueError, OSError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

    return SimpleNamespace(build_parser=parser, execute=run)


PLAN = _command(plan_parser, execute_plan)
APPLY = _command(apply_parser, execute_apply)
CHECK = _command(check_parser, execute_check)
ARCHIVE = _command(archive_parser, execute_archive)
