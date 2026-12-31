"""The `run versions` verb (#389 consumer): the opt-in version
repository surface over ``cquarry.versionrepo`` -- retained masters,
accepted reading copies, derived alternatives, held/rejected
candidates, dry-run retention, and restore into new copies.

Contract shape: the repository ROOT is always an explicit
``--versions-root DIR`` (no config-file default; local-first, nothing
implicit). The library is only ever READ -- book identity, format
paths and UUIDs come through cquarry's read-only APIs -- and every
write lands in the versions root, never in the library tree; Calibre
may stay open. Every refusal is exit 2 with a stated reason; a verify
with defect-class findings is exit 1; retention is a dry run that
never deletes (prune execution is not this verb's job); restore writes
new files into an empty caller-named directory and making one the
live representation is a separate, gated decision outside this verb.
"""

from __future__ import annotations

import sys
from typing import Any

from cquarry.versionrepo import (
    ROLES,
    VersionRepo,
    VersionRepoError,
    initialize_repository,
)

from cquarry_cli.targets import parse_book_id

_ROLES = tuple(ROLES)
_ALL = "__all__"
_DEFECT_CODES = (
    "OBJECT-MISSING",
    "OBJECT-CORRUPT",
    "OBJECT-UNREADABLE",
    "MANIFEST-UNREADABLE",
    "MANIFEST-FOREIGN",
    # cquarry 3.14.0's manifest digest sidecars (#419): a missing or
    # mismatched sidecar digest is silent editing or bit-rot, the same
    # class as the manifest defects above (#519).
    "MANIFEST-DIGEST-MISSING",
    "MANIFEST-DIGEST-MISMATCH",
)


class _Refused(ValueError):
    """A usage refusal raised below an action."""


def _book_id(raw: str, flag: str) -> int:
    try:
        return parse_book_id(raw, flag)
    except ValueError as e:
        raise _Refused(str(e)) from None


def _refuse(reason: str) -> int:
    print(f"ERROR: {reason}", file=sys.stderr)
    return 2


def _repo_from(args) -> VersionRepo | None:
    root = getattr(args, "versions_root", None)
    if not root:
        _refuse(
            "run versions needs --versions-root DIR (the repository root; "
            "it is created by --init and never guessed)"
        )
        return None
    return VersionRepo(root)


def _check_output(args) -> None:
    """Refuse a report over a library's database before any action runs.
    --output is documented for both formats, so the guard runs whenever
    it is set (#521), and the text write still goes through the same
    output guard. The actions that open no library still know which one
    ``--db`` names."""
    output = getattr(args, "output", None)
    if output:
        from cquarry_cli.intake.common import report_db_path, resolve_db_path

        report_db_path(output, resolve_db_path(getattr(args, "db", None)))


def _finish(payload: dict[str, Any], args, db=None) -> int:
    """Print the result. ``_lines`` is what the action was asked to show;
    ``_summary`` only says what it did, so ``--quiet`` drops it."""
    lines = payload.pop("_lines", [])
    summary = payload.pop("_summary", [])
    if getattr(args, "format", None) == "json":
        from cquarry_cli.modes.common import emit_json

        emit_json(payload, getattr(args, "output", None), db.db_path if db else None)
        return 0
    if not getattr(args, "quiet", False):
        lines = [*summary, *lines]
    if getattr(args, "output", None):
        # Text mode honors --output too (#521, Option A): same guarded
        # file write as the JSON path, never a library file.
        from cquarry_cli.output import open_output

        with open_output(args.output, db.db_path if db else None) as (
            stream,
            _path,
        ):
            for line in lines:
                print(line, file=stream)
        return 0
    for line in lines:
        print(line)
    return 0


def _find_db(args):
    """The read-only library handle (Calibre may stay open: nothing
    here writes metadata.db)."""
    from cquarry.db import CalibreDB
    from cquarry.helpers import find_db

    return CalibreDB(find_db(getattr(args, "db", None)))


def _resolve_book(db, book_id: int) -> dict[str, Any] | None:
    books = db.get_all_books()
    by_id = {b["id"]: b for b in books}
    return by_id.get(book_id)


def dispatch_versions(args) -> int:
    """Route one `run versions` action. The library resolves only for
    the actions that read it; --init, --verify, --retention, --diff,
    --set-role and --restore run without one."""
    try:
        return _dispatch(args)
    except _Refused as e:
        return _refuse(str(e))


def _dispatch(args) -> int:
    _check_output(args)
    # is not None, never truthiness (#521): a blank flag value like
    # `--acquire ""` must reach the action's own validator instead of
    # silently skipping to the needs-one-action refusal.
    if getattr(args, "versions_init", False):
        return _init(args)
    if getattr(args, "versions_acquire", None) is not None:
        return _acquire(args)
    if getattr(args, "versions_history", None) is not None:
        return _history(args)
    if getattr(args, "versions_verify", None) is not None:
        return _verify(args)
    if getattr(args, "versions_retention", None) is not None:
        return _retention(args)
    if getattr(args, "versions_diff", None) is not None:
        return _diff(args)
    if getattr(args, "versions_set_role", None) is not None:
        return _set_role(args)
    if getattr(args, "versions_restore", None) is not None:
        return _restore(args)
    return _refuse(
        "run versions needs one action: --init, --acquire BOOK_ID, "
        "--history BOOK_ID, --verify [BOOK_ID], --retention [BOOK_ID], "
        "--diff A B, --set-role VERSION ROLE, or --restore VERSION --into DIR"
    )


def _init(args) -> int:
    root = getattr(args, "versions_root", None)
    if not root:
        return _refuse(
            "--init needs --versions-root DIR (where the repository "
            "lives; never inside the library)"
        )
    try:
        initialize_repository(root)
    except VersionRepoError as e:
        return _refuse(str(e))
    repo = VersionRepo(root)
    return _finish(
        {
            "tool": "calibrequarry",
            "verb": "run versions init",
            "root": str(root),
            "repository_uuid": repo.repository_uuid,
            "_summary": [f"version repository initialized at {root}"],
        },
        args,
    )


def _acquire(args) -> int:
    repo = _repo_from(args)
    if repo is None:
        return 2
    book_id = _book_id(args.versions_acquire, "--acquire")
    with _find_db(args) as db:
        book = _resolve_book(db, book_id)
        if book is None:
            return _refuse(f"book {book_id} is not in this library")
        raw = getattr(args, "object_format", None)
        fmt = "EPUB" if raw is None else raw.strip().upper()
        if not fmt:
            return _refuse("--object-format is blank")
        if fmt not in (book["formats"] or []):
            return _refuse(f"book {book_id} has no {fmt} format")
        try:
            source = db.get_format_path(book_id, fmt, verify=True)
        except (OSError, ValueError) as e:
            return _refuse(f"the catalogued {fmt} file is unavailable ({e})")
        role = getattr(args, "role", None) or "master"
        try:
            manifest = repo.acquire(
                book_uuid=book["uuid"],
                fmt=fmt,
                source_path=source,
                role=role,
                library_uuid=db.get_library_uuid(),
                note=getattr(args, "note", "") or "",
            )
        except VersionRepoError as e:
            return _refuse(str(e))
        obj = manifest["objects"][0]
        return _finish(
            {
                "tool": "calibrequarry",
                "verb": "run versions acquire",
                "book_id": book_id,
                "title": book["title"],
                "book_uuid": book["uuid"],
                "version_id": manifest["version_id"],
                "role": manifest["role"],
                "format": obj["format"],
                "digest": obj["digest"],
                "size": obj["size"],
                "_summary": [
                    f'book {book_id} "{book["title"][:60]}": {manifest["role"]} '
                    f"version {manifest['version_id'][:12]} ({obj['format']}, "
                    f"{obj['digest'][:12]}, {obj['size']} bytes)",
                    f"  bound to book uuid {book['uuid']}",
                ],
            },
            args,
            db,
        )


def _history(args) -> int:
    repo = _repo_from(args)
    if repo is None:
        return 2
    book_id = _book_id(args.versions_history, "--history")
    with _find_db(args) as db:
        book = _resolve_book(db, book_id)
        if book is None:
            return _refuse(f"book {book_id} is not in this library")
        try:
            versions = repo.history(book["uuid"])
        except VersionRepoError as e:
            return _refuse(str(e))
        lines = []
        for manifest in versions:
            obj = (manifest.get("objects") or [{}])[0]
            lines.append(
                f"  {manifest['version_id'][:12]}  {manifest['role']:<8}  "
                f"{obj.get('format', '?')} {obj.get('digest', '?')[:12]} "
                f"({manifest.get('created', '?')})"
            )
        return _finish(
            {
                "tool": "calibrequarry",
                "verb": "run versions history",
                "book_id": book_id,
                "book_uuid": book["uuid"],
                "count": len(versions),
                "versions": versions,
                "_summary": [f"book {book_id}: {len(versions)} retained version(s)"],
                "_lines": lines,
            },
            args,
            db,
        )


def _scoped_uuid(args, attr: str, flag: str) -> str | None:
    """The book uuid for a [BOOK_ID]-optional scope, _ALL, or None on
    refusal (the caller returns 2)."""
    scope = getattr(args, attr, None) or _ALL
    if scope == _ALL:
        return _ALL
    book_id = _book_id(scope, flag)
    with _find_db(args) as db:
        book = _resolve_book(db, book_id)
    if book is None:
        _refuse(f"book {scope} is not in this library")
        return None
    return book["uuid"]


def _verify(args) -> int:
    repo = _repo_from(args)
    if repo is None:
        return 2
    scoped = _scoped_uuid(args, "versions_verify", "--verify")
    if scoped is None:
        return 2
    book_uuid = None if scoped == _ALL else scoped
    try:
        report = repo.verify(book_uuid=book_uuid)
    except VersionRepoError as e:
        return _refuse(str(e))
    defects = [f for f in report["findings"] if f["code"] in _DEFECT_CODES]
    summary = [
        f"verify [{report['scope']}]: {report['versions_scanned']} version(s), "
        f"{len(defects)} defect(s), "
        f"{sum(1 for f in report['findings'] if f['code'] == 'OBJECT-UNREFERENCED')} "
        "unreferenced object(s) (prune candidates, not defects)"
    ]
    lines = [
        f"  {finding['code']}: {finding.get('storage_ref') or finding.get('path')}"
        for finding in report["findings"]
    ]
    payload = report | {
        "tool": "calibrequarry",
        "verb": "run versions verify",
        "_summary": summary,
        "_lines": lines,
    }
    # A book-scoped verify with an --output opens the library so the
    # report write guards against the database and its sidecars (#521):
    # refused_target's cover, not the whole tree. Without an --output
    # there is nothing to guard, and no second open.
    db = _find_db(args) if scoped != _ALL and getattr(args, "output", None) else None
    try:
        return _finish(payload, args, db) or (1 if defects else 0)
    finally:
        if db is not None:
            db.close()


def _retention(args) -> int:
    repo = _repo_from(args)
    if repo is None:
        return 2
    scoped = _scoped_uuid(args, "versions_retention", "--retention")
    if scoped is None:
        return 2
    book_uuid = None if scoped == _ALL else scoped
    try:
        plan = repo.retention_plan(book_uuid=book_uuid)
    except VersionRepoError as e:
        return _refuse(str(e))
    summary = [
        f"retention dry run [{plan['scope']}]: {len(plan['versions'])} version(s), "
        f"{plan['reclaimable_bytes_if_pruned']} bytes uniquely reclaimable "
        "IF pruning were authorized -- this verb never deletes"
    ]
    lines = []
    for row in plan["versions"]:
        lines.append(
            f"  {row['version_id'][:12]}  {row['role']:<8}  shared with "
            f"{len(row['shared_with_versions'])} other version(s)"
        )
    payload = plan | {
        "tool": "calibrequarry",
        "verb": "run versions retention",
        "_summary": summary,
        "_lines": lines,
    }
    return _finish(payload, args)


def _diff(args) -> int:
    repo = _repo_from(args)
    if repo is None:
        return 2
    version_a, version_b = args.versions_diff
    try:
        report = repo.diff(version_a, version_b)
    except VersionRepoError as e:
        return _refuse(str(e))
    summary = [
        f"diff {version_a[:12]} -> {version_b[:12]} "
        f"({report['role_a']} -> {report['role_b']})"
    ]
    lines = []
    for row in report["objects"]:
        change = (
            (
                f"{row['status']}: {row.get('previous_digest', '')[:12]} -> "
                f"{row.get('digest', '')[:12]}"
            )
            if row["status"] == "CHANGED-BYTES"
            else f"{row['status']}: {row.get('digest', '')[:12]}"
        )
        lines.append(f"  {row['format']}: {change}")
    payload = report | {
        "tool": "calibrequarry",
        "verb": "run versions diff",
        "_summary": summary,
        "_lines": lines,
    }
    return _finish(payload, args)


def _set_role(args) -> int:
    repo = _repo_from(args)
    if repo is None:
        return 2
    version_id, role = args.versions_set_role
    if role not in _ROLES:
        return _refuse(f"role {role!r} is not one of {', '.join(_ROLES)}")
    try:
        manifest = repo.set_role(version_id, role, note=getattr(args, "note", "") or "")
    except VersionRepoError as e:
        return _refuse(str(e))
    return _finish(
        {
            "tool": "calibrequarry",
            "verb": "run versions set-role",
            "version_id": manifest["version_id"],
            "role": manifest["role"],
            "role_history": manifest.get("role_history") or [],
            "_summary": [f"{manifest['version_id'][:12]} is now {manifest['role']}"],
        },
        args,
    )


def _restore(args) -> int:
    repo = _repo_from(args)
    if repo is None:
        return 2
    target = getattr(args, "into", None)
    if not target:
        return _refuse(
            "--restore needs --into DIR (an empty target directory; the "
            "library is never touched)"
        )
    try:
        written = repo.restore(args.versions_restore, target)
    except VersionRepoError as e:
        return _refuse(str(e))
    lines = [
        f"restored {args.versions_restore[:12]} into {target}:",
        *(f"  {path}" for path in written),
        "  this is a NEW copy; making it the live representation is a "
        "separate, gated decision",
    ]
    return _finish(
        {
            "tool": "calibrequarry",
            "verb": "run versions restore",
            "version_id": args.versions_restore,
            "target": str(target),
            "written": [str(p) for p in written],
            "_summary": lines,
        },
        args,
    )
