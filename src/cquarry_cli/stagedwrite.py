"""Change book files on copies, prove the result, then install it (#386).

External metadata writers edit files in place. :class:`StagedWrite` never
points them at the library. It copies the wanted files into a small stand-in
library outside the real one, lets the writer work there, compares each copy
with its original (``content_proof``), and installs only proven copies through
cquarry's guarded replacement, which refuses a file that changed meanwhile.

Every file ends with one outcome: ``changed``, ``unchanged``, ``held`` (the
result couldn't be proven, so the library file was left alone) or ``failed``
(the writer or the install failed; the library file was left alone). The
originals of changed files and a JSON receipt stay in the backup directory.

Write-path code; read modes never import it.
"""

import errno
import os
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from cquarry_cli import acquisition, content_proof, guards
from cquarry_cli.epubdates import _read_archive, _rewrite_archive

SCHEMA = "file-write/1"
# One staging pass holds at most this much of the library at a time.
MAX_STAGED_BYTES = 2 * 1024**3
#: The staging copies each file twice (kept original + mirror copy), and
#: the writer may grow a copy, so the free-space preflight demands the
#: doubled estimate plus this much slack (issue #547).
STAGING_SLACK_BYTES = 64 * 1024**2


#: The staging filesystem cannot hold the batch: a size-capped backup
#: directory (tmpfs, a quota) used to surface only as per-copy Errno 122
#: rows and unrelated tracebacks from the writer (issue #547). Refusing
#: before anything is staged names the filesystem and the shortfall.
class StagingSpaceError(ValueError):
    pass


@dataclass
class FileOutcome:
    book_id: int
    format: str
    path: str
    result: str = "failed"
    code: str = ""
    detail: str = ""
    before: dict | None = None
    after: dict | None = None
    original: str | None = None
    cover: str = ""
    proof: dict | None = None

    def settle(self, result: str, code: str = "", detail: str = "") -> None:
        self.result, self.code, self.detail = result, code, detail

    @property
    def clean(self) -> bool:
        return self.result in ("changed", "unchanged")

    def line(self) -> str:
        code = f" [{self.code}]" if self.code else ""
        return (
            f"#{self.book_id} [{self.format}] {Path(self.path).name}: "
            f"{self.result}{code}: {self.detail}"
        )


class StagedWrite:
    """One command's file changes. Use it as a context manager.

    ``backup_dir`` must already have passed the out-of-tree check."""

    def __init__(self, db, backup_dir: str | Path, verb: str) -> None:
        self.db = db
        self.root = Path(db.db_path).absolute().parent
        self.verb = verb
        self.outcomes: list[FileOutcome] = []
        self._backup_dir = Path(backup_dir)
        self._stamp = datetime.now().astimezone()
        self._library: Path | None = None
        self._stopped = ""

    def __enter__(self):
        self._backup_dir.mkdir(parents=True, exist_ok=True)
        name = f"{self.verb}-files-{self._stamp:%Y%m%d-%H%M%S}-"
        self.directory = Path(tempfile.mkdtemp(prefix=name, dir=self._backup_dir))
        self.receipt = self.directory / "receipt.json"
        self._staging = tempfile.TemporaryDirectory(
            prefix="staging-", dir=self.directory
        )
        return self

    def __exit__(self, *_exc) -> None:
        self._staging.cleanup()
        if self.outcomes:
            self._save()
        else:
            shutil.rmtree(self.directory, ignore_errors=True)

    # --- the three ways to change a file -------------------------------------

    def hold(self, book_id: int, fmt: str, path: Path, code: str, detail: str):
        """Record a file that is refused before anything is staged."""
        outcome = FileOutcome(book_id, fmt, str(path))
        outcome.settle("held", code, detail)
        self.outcomes.append(outcome)
        return outcome

    def embed(
        self,
        targets: dict[int, dict[str, Path]],
        run: Callable[[list[int], Path], str | None],
        *,
        finish: Callable[[int, str, Path, FileOutcome], str | None] | None = None,
        chunk: int = 100,
    ) -> list[FileOutcome]:
        """Let ``run(book_ids, library_directory)`` edit staged copies.

        ``run`` returns None on success or the reason it failed; no file of a
        failed group is installed. ``finish`` may edit one staged copy further
        and returns a reason to refuse it."""
        done: list[FileOutcome] = []
        self._check_space(
            sum(
                p.stat().st_size
                for files in targets.values()
                for p in files.values()
                if p.is_file()
            )
        )
        for group in self._groups(targets, chunk):
            staged = []
            for book_id, files in group.items():
                for fmt, path in files.items():
                    outcome, copy = self._stage(book_id, fmt, path)
                    done.append(outcome)
                    if copy is not None:
                        staged.append((outcome, copy))
            ids = sorted({outcome.book_id for outcome, _copy in staged})
            if ids:
                problem = run(ids, self._library)
                for outcome, copy in staged:
                    if problem is None:
                        self._settle(outcome, copy, finish)
                    else:
                        self._refuse(outcome, "failed", "writer_failed", problem)
            self._clear_staged()
            self._save()
        return done

    def edit(
        self,
        book_id: int,
        fmt: str,
        path: Path,
        writer: Callable[[Path], str | None],
    ) -> FileOutcome:
        """Let ``writer(copy)`` edit one staged copy; it returns a failure."""
        self._check_space(path.stat().st_size if path.is_file() else 0)
        outcome, copy = self._stage(book_id, fmt, path)
        if copy is not None:
            if problem := writer(copy):
                self._refuse(outcome, "failed", "writer_failed", problem)
            else:
                self._settle(outcome, copy, None)
        self._clear_staged()
        self._save()
        return outcome

    # --- staging ---------------------------------------------------------------

    def _check_space(self, needed: int) -> None:
        """Refuse before staging when the backup directory's filesystem
        cannot hold the batch (issue #547): a size-capped directory used
        to fail every copy with Errno 122 and present as unrelated
        writer tracebacks, while the disk holding the library had
        plenty."""
        if needed <= 0 or not hasattr(os, "statvfs"):
            return
        required = 2 * needed + STAGING_SLACK_BYTES
        try:
            free = (
                os.statvfs(self._backup_dir).f_bavail
                * os.statvfs(self._backup_dir).f_frsize
            )
        except OSError:
            return
        if free < required:
            raise StagingSpaceError(
                f"the backup directory's filesystem cannot hold this "
                f"batch: {self._backup_dir} has {free} bytes free but "
                f"staging needs about {required} (two copies of "
                f"{needed} staged byte(s) plus slack). Point --backup-dir "
                "at a directory with room, then rerun."
            )

    def _groups(self, targets, chunk: int) -> Iterable[dict[int, dict[str, Path]]]:
        group: dict[int, dict[str, Path]] = {}
        size = 0
        for book_id, files in targets.items():
            need = sum(p.stat().st_size for p in files.values() if p.is_file())
            if group and (len(group) >= chunk or size + need > MAX_STAGED_BYTES):
                yield group
                group, size = {}, 0
            group[book_id] = files
            size += need
        if group:
            yield group

    def _open_library(self) -> Path:
        """The stand-in library: a catalogue snapshot and no book files."""
        if self._library is None:
            library = Path(self._staging.name) / "library"
            library.mkdir()
            self.db.backup_to(library / "metadata.db")
            self._library = library
        return self._library

    def _clear_staged(self) -> None:
        if self._library is not None:
            for entry in self._library.iterdir():
                if entry.is_dir():
                    shutil.rmtree(entry)

    def _stage(self, book_id: int, fmt: str, path: Path):
        outcome = FileOutcome(book_id, fmt, str(path))
        self.outcomes.append(outcome)
        if self._stopped:
            outcome.settle("failed", "stopped", self._stopped)
            return outcome, None
        try:
            relative = path.absolute().relative_to(self.root)
            copy = self._open_library() / relative
            copy.parent.mkdir(parents=True, exist_ok=True)
            # Keep the original outside the library before any writer runs.
            original = self.directory / str(book_id) / path.name
            original.parent.mkdir(exist_ok=True)
            outcome.original = str(original)
            evidence = acquisition.fingerprint(path, copy_to=original)
            outcome.before = {k: evidence[k] for k in ("sha256", "size")}
            shutil.copyfile(original, copy)
            cover = path.parent / "cover.jpg"
            if cover.is_file() and not (copy.parent / "cover.jpg").exists():
                shutil.copyfile(cover, copy.parent / "cover.jpg")
        except (OSError, ValueError, sqlite3.Error) as exc:
            # The named class (issue #547): a full or quota-capped
            # staging filesystem is its own failure, with the free space
            # named, instead of a bare copy error the reader cannot tell
            # from a corrupt file.
            if isinstance(exc, OSError) and getattr(exc, "errno", None) in (
                errno.EDQUOT,
                errno.ENOSPC,
            ):
                try:
                    free = os.statvfs(self.directory)
                    note = f" ({free.f_bavail * free.f_frsize} bytes free)"
                except OSError:
                    note = ""
                self._refuse(
                    outcome,
                    "failed",
                    "staging_failed",
                    f"backup_fs_full: could not copy: {exc}{note}",
                )
            else:
                self._refuse(
                    outcome, "failed", "staging_failed", f"could not copy: {exc}"
                )
            return outcome, None
        return outcome, copy

    def _refuse(self, outcome: FileOutcome, result, code, detail) -> None:
        """Settle without a library change; the kept original isn't needed."""
        outcome.settle(result, code, detail)
        if outcome.original is not None:
            original = Path(outcome.original)
            original.unlink(missing_ok=True)
            if original.parent.is_dir() and not any(original.parent.iterdir()):
                original.parent.rmdir()
            outcome.original = None

    # --- proof and install -------------------------------------------------------

    def _settle(self, outcome: FileOutcome, copy: Path, finish) -> None:
        original = Path(outcome.original)
        try:
            if finish is not None and (
                problem := finish(outcome.book_id, outcome.format, copy, outcome)
            ):
                self._refuse(outcome, "failed", "normalization_failed", problem)
                return
            after = acquisition.content(copy)
            if after == outcome.before:
                self._refuse(outcome, "unchanged", "", "")
                outcome.after = after
                return
            proof = content_proof.prove(original, copy, outcome.format)
            if proof["cover"] and keep_better_cover(
                original, copy, outcome.format, proof, copy.parent / "cover.jpg"
            ):
                outcome.cover = "kept the file's own cover"
                proof = content_proof.prove(original, copy, outcome.format)
                after = acquisition.content(copy)
            outcome.proof = proof
            if proof["same"]:
                # The writer only repacked the file, so there is nothing to install.
                self._refuse(outcome, "unchanged", "", "")
                outcome.after = outcome.before
                return
        except content_proof.Unproven as exc:
            self._refuse(outcome, "held", exc.code, str(exc))
            return
        except (OSError, ValueError) as exc:
            self._refuse(outcome, "failed", "staging_failed", str(exc))
            return
        outcome.after = after
        self._install(outcome, copy)

    def _install(self, outcome: FileOutcome, copy: Path) -> None:
        from cquarry.write import WritableCalibreDB

        if problem := self._calibre_open():
            self._stopped = problem
            self._refuse(outcome, "failed", "stopped", problem)
            return
        try:
            with WritableCalibreDB(str(self.db.db_path)) as wdb:
                wdb.replace_format_file(
                    outcome.book_id,
                    outcome.format,
                    copy,
                    expected_digest=outcome.before["sha256"],
                    expected_source_digest=outcome.after["sha256"],
                )
        except guards.RecoveryPendingError as exc:
            code, detail = "recovery_pending", guards.format_recovery_error(exc)
        except sqlite3.OperationalError as exc:
            code, detail = "database_locked", guards.format_lock_error(exc)
        except (OSError, ValueError, sqlite3.Error) as exc:
            code, detail = "install_failed", str(exc)
        else:
            outcome.settle("changed")
            return
        try:
            now = acquisition.content(outcome.path)
        except (OSError, ValueError) as exc:
            now = None
            detail += f"; the library file could not be read afterwards: {exc}"
        if now == outcome.before:
            self._refuse(outcome, "failed", code, detail)
            return
        # Keep the original: the library no longer holds those bytes.
        if now is not None:
            detail += "; the library file changed during the run"
        outcome.settle("failed", "changed_since_staging", detail)

    @staticmethod
    def _calibre_open() -> str:
        status = guards.calibre_running()
        if isinstance(status, guards.CalibreProbeFailure):
            return f"could not check whether Calibre is closed ({status.detail})"
        if status:
            return "Calibre opened during the run; close it and run the command again"
        return ""

    # --- the receipt ---------------------------------------------------------------

    def _save(self) -> None:
        payload = {
            "schema": SCHEMA,
            "command": self.verb,
            "started": self._stamp.isoformat(timespec="seconds"),
            "library": str(self.root),
            "files": [asdict(outcome) for outcome in self.outcomes],
        }
        try:
            acquisition.atomic_json(self.receipt, payload)
        except OSError as exc:
            print(f"ERROR: could not save the file receipt: {exc}", file=sys.stderr)


# --- covers --------------------------------------------------------------------


def keep_better_cover(
    original: Path, candidate: Path, fmt: str, proof: dict, library_cover: Path
) -> bool:
    """Put the file's own cover back when the writer's version is worse."""
    cover = library_cover.read_bytes() if library_cover.is_file() else None
    if fmt in content_proof.EPUB_FORMATS:
        return _keep_epub_cover(original, candidate, proof["cover"], cover)
    if fmt in content_proof.MOBI_FORMATS:
        return _keep_mobi_cover(original, candidate, cover)
    return False


def _keep_epub_cover(original: Path, candidate: Path, names, library_cover) -> bool:
    before = {info.filename: data for info, data in _read_archive(original)[1].items()}
    infos, payloads, _opf, _text, comment = _read_archive(candidate)
    restored = False
    for info in infos:
        old = before.get(info.filename)
        if (
            info.filename in names
            and old is not None
            and content_proof.cover_regressed(old, payloads[info], library_cover)
        ):
            payloads[info] = old
            restored = True
    return restored and _rewrite_archive(candidate, infos, payloads, comment)


def _keep_mobi_cover(original: Path, candidate: Path, library_cover) -> bool:
    before, after = original.read_bytes(), bytearray(candidate.read_bytes())
    old = content_proof.mobi_records(before)[1]
    new = content_proof.mobi_records(bytes(after))[1]
    numbers = content_proof.mobi_cover_records(before, old)
    images = {n: before[slice(*old[n])] for n in numbers}
    first = numbers[0]
    # The writer pads its images to the old record size, so the originals fit.
    if any(
        new[n][1] - new[n][0] != len(images[n]) for n in numbers
    ) or not content_proof.cover_regressed(
        images[first], bytes(after[slice(*new[first])]), library_cover
    ):
        return False
    for n in numbers:
        after[slice(*new[n])] = images[n]
    candidate.write_bytes(after)
    return True
