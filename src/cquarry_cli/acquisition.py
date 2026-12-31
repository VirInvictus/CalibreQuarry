"""Acquisition input and import evidence, shared across the three phases."""

from contextlib import contextmanager
import fcntl
import hashlib
import hmac
import json
import math
import os
import sqlite3
import stat
import tempfile
import time
from pathlib import Path

from cquarry_cli.streams import sha256_stream


RECEIPT_SCHEMA = "acquisition-receipt/1"
_HEX = frozenset("0123456789abcdef")


def is_digest(value) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value) <= _HEX


def encodable(text: str, what: str = "payload") -> str:
    """The text unchanged, or a ValueError naming the problem (#532):
    surrogate-escaped names HMAC fine but no UTF-8 writer can save them,
    so every manifest/evidence writer refuses through ValueError (an
    EVIDENCE_ERRORS member) instead of an uncaught UnicodeEncodeError."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as e:
        raise ValueError(
            f"{what} carries text that is not valid Unicode ({e.reason}); "
            "rename or repair the file before this step"
        ) from None
    return text


def json_digest(value) -> str:
    data = encodable(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")),
        "payload",
    )
    return hashlib.sha256(data.encode()).hexdigest()


def _file_state(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def fingerprint(path: str | Path, *, copy_to: Path | None = None) -> dict:
    """Hash a stable regular file, optionally copying the exact inspected bytes."""
    source = Path(path).absolute()
    resolved = source.resolve(strict=True)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(source, flags), "rb") as stream:
        initial = os.fstat(stream.fileno())
        if not stat.S_ISREG(initial.st_mode):
            raise ValueError(f"not a regular input file: {source}")
        if copy_to is None:
            digest = sha256_stream(stream)
        else:
            with copy_to.open("xb") as candidate:
                digest = sha256_stream(stream, candidate.write)
        if (
            _file_state(initial) != _file_state(os.fstat(stream.fileno()))
            or _file_state(initial) != _file_state(source.stat(follow_symlinks=False))
            or resolved != source.resolve(strict=True)
        ):
            raise ValueError(f"input changed while reading it: {source}")
    return {
        "resolved": str(resolved),
        "device": initial.st_dev,
        "inode": initial.st_ino,
        "size": initial.st_size,
        "sha256": digest,
    }


def content(path: str | Path) -> dict:
    evidence = fingerprint(path)
    return {key: evidence[key] for key in ("sha256", "size")}


def valid_fingerprint(value) -> bool:
    return (
        isinstance(value, dict)
        and isinstance(value.get("resolved"), str)
        and Path(value["resolved"]).is_absolute()
        and is_digest(value.get("sha256"))
        and all(
            type(value.get(key)) is int and value[key] >= 0
            for key in ("device", "inode", "size")
        )
    )


def stage_approved(man: dict, directory: Path) -> dict[str, Path]:
    """Verify the complete pending set before external repairs or library writes."""
    entries = {entry["path"]: entry for entry in man["files"]}
    staged = {}
    seen = set()
    for path in man["approved_for_import"]:
        entry = entries[path]
        reviewed = entry.get("source")
        if Path(path).suffix[1:].upper() != entry["format"]:
            raise ValueError(
                f"{path}: file extension disagrees with the approved format"
            )
        if not valid_fingerprint(reviewed) or entry["size"] != reviewed["size"]:
            raise ValueError(
                f"{path}: no reviewed input bytes. Re-run phase 1 and review again"
            )
        identity = reviewed["device"], reviewed["inode"]
        if identity in seen:
            raise ValueError(
                f"{path}: input file occurs more than once in the approved set"
            )
        seen.add(identity)
        slot = directory / str(len(staged))
        slot.mkdir()
        candidate = slot / Path(path).name
        if fingerprint(path, copy_to=candidate) != reviewed:
            raise ValueError(
                f"{path}: source changed since review. Re-run phase 1 and review again"
            )
        staged[path] = candidate
    return staged


def atomic_json(path: Path, payload: dict) -> None:
    """Publish local evidence only after the entire JSON record is durable."""
    text = encodable(json.dumps(payload, indent=1, ensure_ascii=False), "record")
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def batch_lock(manifest_path: str):
    """Serialize Phase 2 and Phase 3 for the same local manifest."""
    manifest = Path(manifest_path).resolve(strict=True)
    lock = manifest.with_name(f".{manifest.name}.cq-lock")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "rb"):
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(
                "another acquisition command is using this manifest"
            ) from exc
        yield


def receipt_path(path: str) -> Path:
    return Path(f"{path}.receipt.json")


def last_catalogue(receipt) -> str | None:
    """The catalogue digest a receipt ends at: its last recorded stage's, or
    the import's when no stage has recorded one (#501)."""
    return next(
        (e["after"] for e in reversed(receipt["history"]) if "after" in e),
        (receipt.get("catalogue") or {}).get("after"),
    )


def save_receipt(path: Path, receipt: dict) -> None:
    body = {key: value for key, value in receipt.items() if key != "digest"}
    atomic_json(path, {**body, "digest": json_digest(body)})


def load_receipt(path: Path) -> dict:
    with path.open(encoding="utf-8") as stream:
        receipt = json.load(stream)
    if not isinstance(receipt, dict) or receipt.get("schema") != RECEIPT_SCHEMA:
        raise ValueError(f"{path}: invalid acquisition receipt schema")
    digest = receipt.pop("digest", None)
    if not is_digest(digest) or not hmac.compare_digest(digest, json_digest(receipt)):
        raise ValueError(f"{path}: acquisition receipt integrity check failed")
    if not isinstance(receipt.get("books"), dict) or any(
        not isinstance(book, dict) for book in receipt["books"].values()
    ):
        raise ValueError(f"{path}: acquisition receipt book map is invalid")
    if not all(
        isinstance(receipt.get(key), kind)
        for key, kind in (("catalogue", dict), ("library", dict), ("history", list))
    ):
        raise ValueError(f"{path}: acquisition receipt evidence is incomplete")
    return receipt


def library_identity(db) -> dict:
    uuid = db.get_library_uuid()
    if not isinstance(uuid, str) or not uuid.strip():
        raise ValueError("library has no unique Calibre UUID")
    return {"uuid": uuid, "path": str(Path(db.db_path).resolve(strict=True))}


_TRASH_EXPIRY = "last_expired_trash_at"


def trash_expiry(db) -> float | None:
    """The stored expiry clock, or None when it is not a plain timestamp.

    Calibre defaults an absent key to 0.0."""
    value = db.get_preference(_TRASH_EXPIRY, 0.0)
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        return None
    return float(value)


def trash_expiry_change(before: float | None, db) -> dict | None:
    """The one preference calibredb may move while it runs a command.

    Calibre stamps the current time when it expires old trash. Accept only
    a clock that moved forward and is not ahead of now."""
    after = trash_expiry(db)
    if before is None or after is None or not before < after <= time.time():
        return None
    return {"preference": _TRASH_EXPIRY, "before": before, "after": after}


def catalogue_change(before, after, *, added=(), updates=(), expiry_change=None):
    """Validate the known catalogue changes in the same scope on both sides."""
    from cquarry.catalogue import (
        CatalogueDiffPolicy,
        catalogue_field,
        diff_catalogues,
    )

    expected = (
        frozenset({catalogue_field("preference", _TRASH_EXPIRY)})
        if expiry_change
        else frozenset()
    )
    diff = diff_catalogues(
        before,
        after,
        policy=CatalogueDiffPolicy(
            added=frozenset(added),
            updates=tuple(updates),
            catalogue_fields=expected,
        ),
    )
    if (
        diff.unexpected_book_ids
        or diff.cascade_book_ids
        or diff.missing_add_ids
        or any(item.disposition == "unexpected" for item in diff.catalogue)
    ):
        raise ValueError(
            f"unexpected catalogue changes: books {list(diff.unexpected_book_ids)}, "
            f"cascade IDs {list(diff.cascade_book_ids)}, "
            f"missing additions {list(diff.missing_add_ids)}, fields "
            f"{[item.field for item in diff.catalogue if item.disposition == 'unexpected']}"
        )
    changes = {
        "before": before.digest,
        "after": after.digest,
        "unknown_coverage": list(diff.unknown_coverage),
        "cascade_book_ids": list(diff.cascade_book_ids),
    }
    if expiry_change:
        changes["calibre_bookkeeping"] = [expiry_change]
    return changes


def book_artifacts(db, book_id: int) -> dict[str, Path]:
    book = db.get_book(book_id)
    if not book:
        raise ValueError(f"book #{book_id} is absent from the library")
    paths = {fmt: Path(row["path"]) for fmt, row in db.get_formats(book_id).items()}
    if book.get("has_cover"):
        directory = next(iter(paths.values())).parent if paths else None
        if directory is None:
            raise ValueError(f"book #{book_id} has a cover but no format path")
        paths["@cover"] = directory / "cover.jpg"
    return paths


def artifact_contents(db, book_id: int) -> dict:
    return {fmt: content(path) for fmt, path in book_artifacts(db, book_id).items()}


def check_receipt(man: dict, db, receipt: dict, *, match_files=True) -> list[int]:
    from cquarry_cli.manifest import review_identity

    if receipt.get("approval") != review_identity(man):
        raise ValueError("receipt belongs to a different reviewed approval")
    if receipt.get("library") != library_identity(db):
        raise ValueError("receipt belongs to a different Calibre library")
    books = receipt["books"]
    if not books or set(books) != set(man["approved_for_import"]):
        raise ValueError("receipt does not cover the entire approved set")
    ids = []
    for entry in man["files"]:
        path = entry["path"]
        reported = entry["import"]["imported_id"]
        if path not in books:
            if reported is not None:
                raise ValueError(f"{path}: an unapproved entry records an import")
            continue
        row = books[path]
        if not isinstance(row, dict):
            raise ValueError(f"{path}: malformed receipt entry")
        book_id = row.get("book_id")
        if type(book_id) is not int or book_id < 1 or book_id in ids:
            raise ValueError(f"{path}: invalid or repeated receipt book ID")
        if reported is not None and (type(reported) is not int or reported != book_id):
            raise ValueError(f"{path}: manifest import ID disagrees with the receipt")
        book = db.get_book(book_id)
        if not book or not row.get("uuid") or row["uuid"] != book.get("uuid"):
            raise ValueError(f"{path}: UUID check failed for book #{book_id}")
        files = row.get("artifacts")
        if not isinstance(files, dict) or entry["format"] not in files:
            raise ValueError(f"{path}: installed format is missing from the receipt")
        if not receipt.get("legacy") and row.get("reviewed") != entry.get("source"):
            raise ValueError(
                f"{path}: receipt does not carry the reviewed source identity"
            )
        if match_files:
            current = artifact_contents(db, book_id)
            if current != files:
                raise ValueError(
                    f"{path}: format or cover changed for book #{book_id}: "
                    f"{artifact_drift(current, files)}"
                )
        ids.append(book_id)
    return ids


def artifact_drift(current: dict, recorded: dict) -> str:
    """One line naming what changed between the receipt's recorded
    artifacts and the library's (issue #546: a bare "format or cover
    changed" sent the operator hunting without a single fact)."""
    drift = []
    for name in sorted(set(recorded) - set(current)):
        drift.append(f"{name} is gone")
    for name in sorted(set(current) - set(recorded)):
        drift.append(f"{name} was added")
    for name in sorted(set(current) & set(recorded)):
        if current[name] != recorded[name]:
            drift.append(
                f"{name} content changed "
                f"({(recorded[name] or {}).get('sha256', '?')[:12]} -> "
                f"{(current[name] or {}).get('sha256', '?')[:12]})"
            )
    return "; ".join(drift) or "unspecified difference"


def recorded_decisions(receipt: dict) -> dict[str, dict[str, dict]]:
    """The latest decision for each book and field."""
    found: dict[str, dict[str, dict]] = {}
    for entry in receipt["history"]:
        if entry.get("phase") == "curation":
            for book_id, fields in entry.get("decisions", {}).items():
                found.setdefault(book_id, {}).update(fields)
    return found


EVIDENCE_ERRORS = (OSError, ValueError, sqlite3.Error)
