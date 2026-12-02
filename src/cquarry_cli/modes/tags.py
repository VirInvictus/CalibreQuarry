from cquarry.db import CalibreDB

from cquarry_cli.modes.common import emit_json
from cquarry_cli.style import C_TITLE, color


def show_tag_dump(
    db: CalibreDB,
    *,
    quiet: bool = False,
    fmt: str | None = None,
    output: str | None = None,
) -> None:
    """Print every tag in the library with its book count, alphabetically."""
    rows = db.get_tag_counts()
    if fmt == "json":
        payload = [{"tag": name, "count": count} for name, count in rows]
        emit_json(payload, output, db.db_path, quiet=quiet, indent=2)
        return

    if not rows:
        print("No tags in this library.")
        return

    if not quiet:
        print(color(f"=== Library Tags ({len(rows)} total) ===", C_TITLE))
        print()

    width = max(len(name) for name, _ in rows)
    total_links = 0
    for name, count in rows:
        total_links += count
        print(f"  {name:<{width}}  {count}")

    if not quiet:
        print()
        print(f"  {len(rows)} tags, {total_links} tagged book-instances")
