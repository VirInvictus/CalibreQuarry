"""Consolidated write-rail guards shared by every mutating door.

All four write surfaces (single/schema writes, set mode, acquisition run
phases, integration/headless verbs, and plugin apply passes) share one
closed-Calibre probe (anchored ``pgrep ^calibre``, fail-closed on timeout
or missing binary), one preflight rail order (usage checks -> exit 2,
live-Calibre check -> exit 1, out-of-tree backup -> exit 2), and one
SQLite lock-error message. Read modes never import this module.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass

# cquarry documents this refusal but no public module exports it yet.
from cquarry._write_recovery import RecoveryPendingError as RecoveryPendingError

from cquarry_cli.backups import make_backup, validate_backup_dir

#: Unified pgrep ceiling across every write door (previously drifted
#: between 10s in integrate.py and 15s elsewhere).
_PGREP_TIMEOUT = 15


@dataclass(frozen=True)
class CalibreProbeFailure:
    """A failed probe is truthy so every guard continues to refuse writes."""

    detail: str


def calibre_running(*, timeout: int = _PGREP_TIMEOUT) -> bool | CalibreProbeFailure:
    """True when any ``calibre*`` process is running (anchored NAME match).

    Never uses ``pgrep -f`` so unrelated command lines cannot trip the
    guard. A timeout or unrunnable ``pgrep`` fails CLOSED (assumes
    running): refusing costs a re-run, guessing wrong writes to a live
    database.
    """
    try:
        code = subprocess.run(
            ["pgrep", "^calibre"], capture_output=True, timeout=timeout
        ).returncode
    except subprocess.TimeoutExpired:
        return CalibreProbeFailure(f"pgrep timed out after {timeout} seconds")
    except OSError as e:
        return CalibreProbeFailure(f"could not run pgrep: {e}")
    if code in (0, 1):
        return code == 0
    return CalibreProbeFailure(f"pgrep exited {code}")


def format_lock_error(exc: Exception) -> str:
    """Standard stderr line for sqlite3.OperationalError write-lock failures."""
    return (
        f"ERROR: could not acquire the database write lock ({exc}). "
        "Is Calibre running? Close it first."
    )


def format_recovery_error(exc: Exception) -> str:
    """Name the command that resolves an interrupted write (cquarry 3.3+)."""
    # cquarry's advice after the ";" names its Python calls.
    what = str(exc).partition(";")[0]
    return (
        f"an earlier write was interrupted ({what}). Run `cquarry run recover` "
        "to see it. --apply settles a clear record; one that needs your decision "
        "is retired with --acknowledge TX."
    )


def write_error(exc: Exception, limit: int = 200) -> str:
    """A failed write's message, for a row that carries it."""
    if isinstance(exc, RecoveryPendingError):
        return format_recovery_error(exc)
    return str(exc)[:limit]


def preflight_write_rails(
    db_path: str | None,
    *,
    backup_dir: str | None = None,
    require_backup: bool = False,
    check_calibre: bool = True,
    make_backup_now: bool = True,
    calibre_probe: Callable[[], bool | CalibreProbeFailure] | None = None,
    context_label: str = "--apply",
    missing_backup_message: str | None = None,
) -> tuple[int, str | None]:
    """Run the standard pre-write rails in deterministic order.

    1. Argument validation first: a missing ``--backup-dir`` exits 2
       without depending on whether Calibre happens to be running.
    2. Closed-Calibre check: an open Calibre exits 1 before any backup
       snapshot is created.
    3. Out-of-tree backup (when ``require_backup`` and ``make_backup_now``):
       a backup inside the library or an unwritable target exits 2.

    Returns ``(exit_code, backup_path)``; ``exit_code == 0`` means every
    requested rail passed.
    """
    if require_backup and not backup_dir:
        msg = (
            missing_backup_message
            or f"ERROR: {context_label} requires --backup-dir (outside the library)."
        )
        print(msg, file=sys.stderr)
        return 2, None

    if require_backup and backup_dir and db_path:
        # #308: argument validation stays in step 1. Blank/whitespace and
        # in-tree destinations are usage problems (exit 2) whether or not
        # a backup is taken now, and before the Calibre probe, so a
        # running Calibre cannot mask the cheaper refusal.
        try:
            validate_backup_dir(db_path, str(backup_dir))
        except ValueError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 2, None

    if check_calibre:
        probe = calibre_probe or calibre_running
        status = probe()
        if isinstance(status, CalibreProbeFailure):
            print(
                f"ERROR: could not check whether Calibre is closed before "
                f"{context_label} ({status.detail}).",
                file=sys.stderr,
            )
            return 1, None
        if status:
            print(
                f"ERROR: Calibre is running; close it before {context_label}.",
                file=sys.stderr,
            )
            return 1, None

    if require_backup and make_backup_now and db_path:
        try:
            backup_path = make_backup(db_path, str(backup_dir))
        except ValueError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 2, None
        return 0, backup_path

    return 0, None
