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

from cquarry_cli.backups import make_backup

#: Unified pgrep ceiling across every write door (previously drifted
#: between 10s in integrate.py and 15s elsewhere).
_PGREP_TIMEOUT = 15


def calibre_running(*, timeout: int = _PGREP_TIMEOUT) -> bool:
    """True when any ``calibre*`` process is running (anchored NAME match).

    Never uses ``pgrep -f`` so unrelated command lines cannot trip the
    guard. A timeout or unrunnable ``pgrep`` fails CLOSED (assumes
    running): refusing costs a re-run, guessing wrong writes to a live
    database.
    """
    try:
        return (
            subprocess.run(
                ["pgrep", "^calibre"],
                capture_output=True,
                timeout=timeout,
            ).returncode
            == 0
        )
    except subprocess.TimeoutExpired:
        return True
    except OSError:
        return True


def format_lock_error(exc: Exception) -> str:
    """Standard stderr line for sqlite3.OperationalError write-lock failures."""
    return (
        f"ERROR: could not acquire the database write lock ({exc}). "
        "Is Calibre running? Close it first."
    )


def preflight_write_rails(
    db_path: str | None,
    *,
    backup_dir: str | None = None,
    require_backup: bool = False,
    check_calibre: bool = True,
    make_backup_now: bool = True,
    calibre_probe: Callable[[], bool] | None = None,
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

    if check_calibre:
        probe = calibre_probe or calibre_running
        if probe():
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
