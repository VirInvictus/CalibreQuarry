"""Read-only reports over cquarry's Calibre trash inventory."""

from __future__ import annotations

import os
import time
from datetime import UTC, datetime

from cquarry.db import CalibreDB

from cquarry_cli.modes.common import emit_json
from cquarry_cli.style import C_TITLE, color


def trash_entries(db: CalibreDB) -> list[dict]:
    """Keep the frontend's age and ordering alongside the native inventory."""
    now = time.time()
    result = [
        {
            **entry,
            "age_days": max(0.0, (now - entry["mtime"]) / 86400),
            "removed": datetime.fromtimestamp(entry["mtime"], UTC).isoformat(),
        }
        for entry in db.list_trash()
    ]
    return sorted(result, key=lambda e: (e["category"], str(e["book_id"])))


def collect_trash_entries(library_dir: str) -> list[dict]:
    """Inventory a standard Calibre library directory."""
    with CalibreDB(os.path.join(library_dir, "metadata.db")) as db:
        return trash_entries(db)


def show_trash(
    db: CalibreDB,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
) -> None:
    """Render the library-wide trash listing."""
    library_dir = os.path.dirname(os.path.abspath(db.db_path))
    entries = trash_entries(db)
    if fmt == "json":
        payload = {"library_dir": library_dir, "entries": entries}
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return
    if not entries:
        print(f"No trash under {library_dir} (nothing merged away yet).")
        return
    if not quiet:
        print(color(f"=== Trash ({len(entries)} entries) ===", C_TITLE))
        print()
    for entry in entries:
        print(
            f"  [{entry['category']}] book {entry['book_id']}: "
            f"{len(entry['files'])} file(s), {entry['age_days']:.1f} days old"
        )
        print(
            f"      {entry['title'] or 'Unknown title'} | {entry['author'] or 'Unknown author'}"
            f" | {', '.join(entry['formats']) or 'no formats'}"
        )
        print(
            f"      Removed {entry['removed']} | "
            f"{'restorable' if entry['restorable'] else 'unavailable for restore'}"
        )
        for name in entry["files"]:
            print(f"      {name}")
    print()
    total = sum(len(entry["files"]) for entry in entries)
    print(
        f"{len(entries)} entries, {total} files. "
        "Use `cquarry run trash --copy-to DIR` to preview an export."
    )
