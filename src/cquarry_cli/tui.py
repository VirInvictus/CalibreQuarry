"""The curses TUI: the menu over the CLI's read modes and write ops.

Rendering goes through vir_tui's primitives (``tui_select``,
``run_with_capture``); writes call writeops' ``op_*`` executors, and
a database that goes away mid-session degrades to the re-prompt, not
a traceback. Main menu and Edit Book menus dispatch from declarative
``(label, handler)`` tables rather than hardcoded coordinate tuples (#103).
"""

from collections.abc import Callable
from types import SimpleNamespace
import math
import os
import sqlite3
import sys

from cquarry.config import get_db_path, set_db_path
from cquarry.db import CalibreDB
from cquarry.search import ParseException
from vir_tui import (
    INVALID,
    CancelledError,
    ask,
    ask_yn,
    confirm,
    flash,
    interactive_session,
    notify,
    prompt_float,
    prompt_int,
    prompt_out,
    prompt_path,
    reset_terminal,
    run_with_capture,
    session_screen,
    text_mode,
    tui_select,
)

from cquarry_cli import tui_batches, tui_plugins, writeops
from cquarry_cli.output import OutputRefusedError
from cquarry_cli.picker import pick_books
from cquarry_cli.modes.analytics import (
    show_author_stats,
    show_genre_breakdown,
    show_pace_stats,
    show_reading_stats,
    show_tag_tree,
    show_wing_overlap,
)
from cquarry_cli.modes.audit import DUPLICATE_RULES, run_audit, show_health
from cquarry_cli.modes.catalog import (
    run_all_saved_searches,
    write_all_wings,
    write_catalog,
)
from cquarry_cli.modes.detail import show_book
from cquarry_cli.modes.display import (
    show_entities,
    show_identifierless,
    show_reading_progress,
    show_recent,
    show_series,
    show_wings,
)
from cquarry_cli.modes.export import (
    run_annotations_export,
    run_export,
    run_search_export,
)
from cquarry_cli.modes.facets import show_categories, show_facets
from cquarry_cli.modes.fts import run_fts_search, run_fts_status
from cquarry_cli.modes.info import show_columns, show_info
from cquarry_cli.modes.librarything import run_librarything_export
from cquarry_cli.modes.annotations import run_annotations_search
from cquarry_cli.modes.notes import run_notes_list, run_notes_search, run_notes_show
from cquarry_cli.modes.stats import show_format_stats, show_stats
from cquarry_cli.modes.tags import show_tag_dump
from cquarry_cli.modes.trash import show_trash
from cquarry_cli.modes.virtual import (
    fold_name,
    layout_state,
    show_vl_compare,
    show_vl_info,
    show_vl_report,
    vl_search,
)
from cquarry_cli.restrict import RestrictedView


def _notify(msg: str) -> None:
    """Display a notice through vir_tui.notify() (paged in curses, printed in text)."""
    notify(msg)


def _safe_entities(db, kind: str) -> None:
    """The Entity Browser's kinds come from the same menu as the CLI, but
    a stored kind can still be unknown: say so instead of paging a
    traceback."""
    try:
        show_entities(db, kind)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)


def _resolve_db_input(raw_path: str) -> str | None:
    path = os.path.abspath(raw_path)
    if os.path.exists(path):
        if os.path.isdir(path):
            file_path = os.path.join(path, "metadata.db")
            if os.path.exists(file_path):
                return file_path
        else:
            if path.endswith("metadata.db"):
                return path
    return None


def _db_opens(db_path: str) -> bool:
    """Probe-open the database. False for a corrupt or foreign sqlite file:
    CalibreDB's constructor runs a real statement (`SELECT 1 FROM books`)
    and re-raises what it cannot satisfy, so this is a true open test."""
    try:
        with CalibreDB(db_path):
            return True
    except sqlite3.Error:
        return False


def _restricted(db: CalibreDB) -> CalibreDB:
    """The Phase 19 scope prompt, shared by the read entries that gained
    restriction in the CLI: blank keeps the whole library; an expression
    resolves once through the CLI's RestrictedView. A parse failure
    notifies and stays unrestricted."""
    expr = ask("Restrict to a search expression (blank = whole library)", "")
    if not expr.strip():
        return db
    try:
        query = db.compile_search(expr)
        return RestrictedView(db, set(query.evaluate()), query=query)
    except (ParseException, ValueError) as e:
        _notify(f"Could not parse the expression ({e}); using the whole library.")
        return db


# ---------------------------------------------------------------------------
# Declarative Edit-Book handlers: each takes (db_path, bid)
# ---------------------------------------------------------------------------


def _ask_text(prompt: str) -> str:
    """One text prompt where blank input, spaces included, cancels."""
    raw = ask(prompt, "")
    return raw if raw.strip() else ""


def _ask_list(prompt: str, separator: str = ",") -> list[str]:
    """A separated list; input that names nothing reads as no answer."""
    return [part.strip() for part in ask(prompt, "").split(separator) if part.strip()]


def _edit_set_title(db_path: str, bid: int) -> None:
    title = _ask_text("New title")
    if title:
        run_with_capture(
            "Set Title", lambda t=title: writeops.op_set_title(db_path, bid, t)
        )


def _edit_set_authors(db_path: str, bid: int) -> None:
    parsed = _ask_list("Authors ('; '-separated)", ";")
    if parsed:
        run_with_capture(
            "Set Authors", lambda p=parsed: writeops.op_set_authors(db_path, bid, p)
        )


def _edit_set_author_sort(db_path: str, bid: int) -> None:
    val = ask("Author sort (blank cancels)", "")
    if val:
        run_with_capture(
            "Set Author Sort",
            lambda v=val: writeops.op_set_author_sort(db_path, bid, v),
        )


def _edit_set_title_sort(db_path: str, bid: int) -> None:
    val = ask("Title sort (blank cancels)", "")
    if val:
        run_with_capture(
            "Set Title Sort",
            lambda v=val: writeops.op_set_title_sort(db_path, bid, v),
        )


def _edit_set_rating(db_path: str, bid: int) -> None:
    stars = prompt_float("Rating 0-5 (halves ok; 0 clears)", 0.0, 0.0, 5.0)
    run_with_capture(
        "Set Rating", lambda s=stars: writeops.op_set_rating(db_path, bid, s)
    )


def _edit_set_pubdate(db_path: str, bid: int) -> None:
    raw = ask("Pubdate (YYYY-MM-DD, blank cancels)", "")
    if raw:
        run_with_capture(
            "Set Pubdate", lambda d=raw: writeops.op_set_pubdate(db_path, bid, d)
        )


def _edit_clear_pubdate(db_path: str, bid: int) -> None:
    run_with_capture("Clear Pubdate", lambda: writeops.op_clear_pubdate(db_path, bid))


def _edit_add_tag(db_path: str, bid: int) -> None:
    tag = ask("Tag to add", "")
    if tag:
        run_with_capture(
            "Add Tag", lambda t=tag: writeops.op_add_tag(db_path, bid, [t])
        )


def _edit_remove_tag(db_path: str, bid: int) -> None:
    tag = ask("Tag to remove", "")
    if tag:
        run_with_capture(
            "Remove Tag", lambda t=tag: writeops.op_remove_tag(db_path, bid, [t])
        )


def _edit_set_series(db_path: str, bid: int) -> None:
    name = _ask_text("Series name")
    if not name:
        return
    raw = ask("Series index", "1")
    try:
        index = float(raw) if raw.strip() else None
    except ValueError:
        _notify(f"Not a number: {raw!r}")
        return
    if index is not None and not math.isfinite(index):
        # #319: nan/inf parse fine but no series index is a finite
        # number; the CLI door has refused them since #275.
        _notify(f"Not a finite number: {raw!r}")
        return
    run_with_capture(
        "Set Series",
        lambda n=name, i=index: writeops.op_set_series(db_path, bid, n, i),
    )


def _edit_clear_series(db_path: str, bid: int) -> None:
    run_with_capture("Clear Series", lambda: writeops.op_clear_series(db_path, bid))


def _edit_set_publisher(db_path: str, bid: int) -> None:
    name = _ask_text("Publisher (blank cancels)")
    if name:
        run_with_capture(
            "Set Publisher", lambda n=name: writeops.op_set_publisher(db_path, bid, n)
        )


def _edit_clear_publisher(db_path: str, bid: int) -> None:
    run_with_capture(
        "Clear Publisher", lambda: writeops.op_clear_publisher(db_path, bid)
    )


def _edit_set_languages(db_path: str, bid: int) -> None:
    langs = ",".join(_ask_list("Languages (comma-separated, blank cancels)"))
    if langs:
        run_with_capture(
            "Set Languages",
            lambda lg=langs: writeops.op_set_languages(db_path, bid, lg),
        )


def _edit_clear_languages(db_path: str, bid: int) -> None:
    run_with_capture(
        "Clear Languages", lambda: writeops.op_clear_languages(db_path, bid)
    )


def _edit_set_identifier(db_path: str, bid: int) -> None:
    id_type = ask("Identifier type (isbn, goodreads, ...)", "isbn")
    if not id_type:
        return
    value = ask("Value (blank deletes the identifier)", "")
    run_with_capture(
        "Set Identifier",
        lambda t=id_type, v=value: writeops.op_set_identifier(db_path, bid, t, v),
    )


def _edit_clear_identifier(db_path: str, bid: int) -> None:
    id_type = ask("Identifier type to delete", "isbn")
    if id_type:
        run_with_capture(
            "Clear Identifier",
            lambda t=id_type: writeops.op_clear_identifier(db_path, bid, t),
        )


def _edit_set_comments(db_path: str, bid: int) -> None:
    text = _ask_text("Comments (HTML, blank cancels)")
    if text:
        run_with_capture(
            "Set Comments", lambda t=text: writeops.op_set_comments(db_path, bid, t)
        )


def _edit_clear_comments(db_path: str, bid: int) -> None:
    run_with_capture("Clear Comments", lambda: writeops.op_clear_comments(db_path, bid))


def _edit_set_custom_column(db_path: str, bid: int) -> None:
    label = ask("Column label (without #)", "")
    if not label:
        return
    value = ask("Value", "")
    if not value:
        return
    run_with_capture(
        "Set Custom Column",
        lambda lb=label, v=value: writeops.op_set_column(db_path, bid, lb, v),
    )


def _edit_clear_custom_column(db_path: str, bid: int) -> None:
    label = ask("Column label to clear (without #)", "")
    if label:
        run_with_capture(
            "Clear Custom Column",
            lambda lb=label: writeops.op_clear_column(db_path, bid, lb),
        )


def _edit_set_cover(db_path: str, bid: int) -> None:
    has = ask_yn("Catalogued as having a cover? (y/N)")
    run_with_capture(
        "Set Cover Flag", lambda h=has: writeops.op_set_cover(db_path, bid, h)
    )


def _edit_add_format(db_path: str, bid: int) -> None:
    fmt = ask("Format (e.g. EPUB)", "")
    if not fmt:
        return
    name = ask("Filename stem (data.name)", "")
    raw = ask("Uncompressed size in bytes", "0")
    try:
        size = int(raw)
    except ValueError:
        _notify(f"Not an integer: {raw!r}")
        return
    run_with_capture(
        "Add Format",
        lambda f=fmt, n=name, s=size: writeops.op_add_format(db_path, bid, f, n, s),
    )


def _edit_remove_format(db_path: str, bid: int) -> None:
    fmt = ask("Format to remove", "")
    if fmt:
        run_with_capture(
            "Remove Format", lambda f=fmt: writeops.op_remove_format(db_path, bid, f)
        )


def _change_cover_image(db_path: str, bid: int, *, image: str | None) -> None:
    from cquarry_cli.cli import main

    verb = "Replace cover image" if image is not None else "Remove cover image"
    if not confirm(f"{verb} for book #{bid}?"):
        return
    backups = prompt_path("Backup directory outside the library", must_exist=False)
    argv = [
        "--db",
        db_path,
        "run",
        "cover",
        "--ids",
        str(bid),
        "--apply",
        "--backup-dir",
        backups,
    ]
    argv += ["--cover", image] if image is not None else ["--remove-cover"]
    _capture_report(verb, lambda: main(argv))


def _edit_replace_cover_image(db_path: str, bid: int) -> None:
    image = prompt_path("Cover image")
    _change_cover_image(db_path, bid, image=image)


def _edit_remove_cover_image(db_path: str, bid: int) -> None:
    _change_cover_image(db_path, bid, image=None)


def _edit_set_tags(db_path: str, bid: int) -> None:
    tags = _ask_list("Tags (', '-separated; blank cancels)")
    if not tags:
        return
    run_with_capture("Set Tags", lambda t=tags: writeops.op_set_tags(db_path, bid, t))


def _edit_set_timestamp(db_path: str, bid: int) -> None:
    val = ask("Timestamp (ISO, blank cancels)", "")
    if val:
        run_with_capture(
            "Set Timestamp", lambda v=val: writeops.op_set_timestamp(db_path, bid, v)
        )


def _edit_set_series_index(db_path: str, bid: int) -> None:
    raw = ask("Series index (blank cancels)", "")
    if not raw:
        return
    try:
        index = float(raw)
    except ValueError:
        _notify(f"Not a number: {raw!r}")
        return
    if not math.isfinite(index):
        _notify(f"Not a finite number: {raw!r}")
        return
    run_with_capture(
        "Set Series Index",
        lambda i=index: writeops.op_set_series_index(db_path, bid, i),
    )


def _edit_set_custom_series_index(db_path: str, bid: int) -> None:
    label = ask("Custom series column label (without #)", "")
    if not label:
        return
    raw = ask("Series index (blank cancels)", "")
    if not raw:
        return
    try:
        index = float(raw)
    except ValueError:
        _notify(f"Not a number: {raw!r}")
        return
    if not math.isfinite(index):
        _notify(f"Not a finite number: {raw!r}")
        return
    run_with_capture(
        "Set Custom Series Index",
        lambda lb=label, i=index: writeops.op_set_custom_series_index(
            db_path, bid, lb, i
        ),
    )


def _edit_add_format_file(db_path: str, bid: int) -> None:
    fmt = ask("Format name (e.g. EPUB)", "")
    if not fmt:
        return
    source = prompt_path("Source file path")
    replace = ask_yn("Replace the existing format? (y/N)")
    run_with_capture(
        "Add Format File",
        lambda f=fmt, s=source, r=replace: writeops.op_add_format_file(
            db_path, bid, f, s, replace=r
        ),
    )


def _action_set_author_sort_name(_db: CalibreDB, db_path: str) -> None:
    # entity-scoped: the author NAME's sort, not one book's field
    name = ask("Author name", "")
    if not name:
        return
    sort = ask("Author sort (blank cancels)", "")
    if not sort:
        return
    run_with_capture(
        "Set Author Sort",
        lambda n=name, s=sort: writeops.op_set_author_sort_name(db_path, n, s),
    )


def _action_set_link_map(_db: CalibreDB, db_path: str) -> None:
    # entity-scoped: link values on a column, not one book's field
    kind = ask("Column or entity kind (e.g. authors, #genre)", "")
    if not kind:
        return
    pairs = ask("VALUE=LINK pairs (', '-separated, LINK empty clears)", "")
    if not pairs:
        return
    run_with_capture(
        "Set Link Map",
        lambda k=kind, p=pairs: writeops.op_set_link_map(db_path, k, p),
    )


def _action_remove_entity(_db: CalibreDB, db_path: str) -> None:
    # entity-scoped: remove an entity everywhere (writeops refuses the
    # protected labels; the op asks for confirmation through its rails)
    kind = ask("Entity kind (authors/tags/series/publishers)", "")
    if not kind:
        return
    name = ask("Entity name", "")
    if not name:
        return
    if not confirm(f"Remove {kind} {name!r} everywhere?", False):
        return
    run_with_capture(
        "Remove Entity",
        lambda k=kind, n=name: writeops.op_remove_entity(db_path, k, n),
    )


_EDIT_BOOK_SPECS: list[tuple[str, Callable[[str, int], None]]] = [
    ("Set Title", _edit_set_title),
    ("Set Authors", _edit_set_authors),
    ("Set Author Sort", _edit_set_author_sort),
    ("Set Title Sort", _edit_set_title_sort),
    ("Set Rating", _edit_set_rating),
    ("Set Pubdate", _edit_set_pubdate),
    ("Clear Pubdate", _edit_clear_pubdate),
    ("Add Tag", _edit_add_tag),
    ("Remove Tag", _edit_remove_tag),
    ("Set Series", _edit_set_series),
    ("Clear Series", _edit_clear_series),
    ("Set Series Index", _edit_set_series_index),
    ("Set Custom Series Index", _edit_set_custom_series_index),
    ("Set Tags", _edit_set_tags),
    ("Set Timestamp", _edit_set_timestamp),
    ("Add Format From File", _edit_add_format_file),
    ("Set Publisher", _edit_set_publisher),
    ("Clear Publisher", _edit_clear_publisher),
    ("Set Languages", _edit_set_languages),
    ("Clear Languages", _edit_clear_languages),
    ("Set Identifier", _edit_set_identifier),
    ("Clear Identifier", _edit_clear_identifier),
    ("Set Comments", _edit_set_comments),
    ("Clear Comments", _edit_clear_comments),
    ("Set Custom Column", _edit_set_custom_column),
    ("Clear Custom Column", _edit_clear_custom_column),
    ("Set Cover Flag", _edit_set_cover),
    ("Add Format (metadata)", _edit_add_format),
    ("Remove Format", _edit_remove_format),
    ("Replace Cover Image", _edit_replace_cover_image),
    ("Remove Cover Image", _edit_remove_cover_image),
]


def _pick_one_book(db: CalibreDB, prompt: str) -> int | None:
    screen = session_screen()
    if screen is not None:
        selected = pick_books(screen, db)
        return selected[0]["id"] if selected else None
    bid = prompt_int(prompt, 1)
    if bid <= 0 or db.get_book(bid) is None:
        _notify(f"No book with ID {bid}.")
        return None
    return bid


def _edit_book_session(db_path: str, db: CalibreDB) -> None:
    """Nested menu that applies one cquarry write verb to one book id."""
    bid = _pick_one_book(db, "Book ID to edit")
    if bid is None:
        return
    labels = [label for label, _handler in _EDIT_BOOK_SPECS]
    while True:
        reset_terminal()
        pick = tui_select(
            f"Edit book {bid}  (d = done)",
            [("", labels)],
            aliases={"d": None, "done": None},
        )
        if not isinstance(pick, tuple):
            return
        idx = pick[-1]
        if 0 <= idx < len(_EDIT_BOOK_SPECS):
            try:
                _EDIT_BOOK_SPECS[idx][1](db_path, bid)
            except CancelledError:
                continue


def _remove_book_session(db_path: str) -> None:
    """Dry-run first, then a double-confirmed delete."""
    bid = prompt_int("Book ID to remove", 1)
    reset_terminal()
    dry_run_status = None

    def preview_removal():
        nonlocal dry_run_status
        dry_run_status = writeops.op_remove_book(db_path, bid, confirm=False)

    run_with_capture("Dry Run", preview_removal)
    if dry_run_status != 0:
        return
    if confirm(f"Permanently delete book {bid}? This cannot be undone", danger=True):
        if confirm("Really delete"):
            run_with_capture(
                "Remove Book",
                lambda b=bid: writeops.op_remove_book(db_path, b, confirm=True),
            )


def _rename_entity_session(db_path: str) -> None:
    """Rename an author, series, publisher, or tag across the library."""
    kind = (
        ask("Entity kind (authors/series/publishers/tags)", "authors").strip().lower()
    )
    if not kind:
        return
    old = ask(f"Existing {kind} name", "")
    if not old:
        return
    new = ask(f"New {kind} name", "")
    if not new:
        return
    reset_terminal()
    run_with_capture(
        f"Rename {kind}",
        lambda k=kind, o=old, n=new: writeops.op_rename_entity(db_path, k, o, n),
    )


# ---------------------------------------------------------------------------
# Declarative main-menu handlers: each takes (db, db_path)
# ---------------------------------------------------------------------------


def _capture_report(title, action):
    def report():
        try:
            return action()
        except OutputRefusedError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 2

    run_with_capture(title, report)


def _action_catalog(db: CalibreDB, _db_path: str) -> None:
    wing = ask("Wing name (blank for all)", "") or None
    primary = ask_yn("Primary author only? (y/N)")
    tags = ask_yn("Show tags instead of ratings? (y/N)")
    ids = ask_yn("Show book IDs? (y/N)")
    show_custom = _ask_list("Custom columns (', '-separated, blank = none)") or None
    plugin_data = ask("Plugin data key to show (blank = none)", "") or None
    md = ask_yn("Markdown format? (y/N)")
    output = ask("Output file (blank for pager)", "").strip() or None
    reset_terminal()
    _capture_report(
        "Catalog",
        lambda o=output, w=wing, p=primary, t=tags, i=ids, sc=show_custom, pd=plugin_data, m=md: (
            write_catalog(
                db,
                o,
                wing=w,
                primary_only=p,
                show_tags=t,
                show_id=i,
                show_custom=sc,
                plugin_data=pd,
                fmt="md" if m else None,
            )
        ),
    )


def _action_all_wings(db: CalibreDB, _db_path: str) -> None:
    outdir = prompt_out("Output directory", "catalogs")
    primary = ask_yn("Primary author only? (y/N)")
    tags = ask_yn("Show tags instead of ratings? (y/N)")
    ids = ask_yn("Show book IDs? (y/N)")
    md = ask_yn("Markdown format? (y/N)")
    reset_terminal()
    _capture_report(
        "Generate Wings",
        lambda o=outdir, p=primary, t=tags, i=ids, m=md: write_all_wings(
            db, o, primary_only=p, show_tags=t, show_id=i, fmt="md" if m else None
        ),
    )


def _action_stats(db: CalibreDB, _db_path: str) -> None:
    reset_terminal()
    run_with_capture("Statistics", lambda: show_stats(db))


def _action_audit(db: CalibreDB, _db_path: str) -> None:
    output = prompt_out("Output CSV", "audit.csv")
    keys = _ask_list("Duplicate rules (', '-separated, blank = default)") or None
    unknown = [key for key in keys or () if key not in DUPLICATE_RULES]
    if unknown:
        _notify(
            f"Unknown duplicate rule(s): {', '.join(unknown)}. "
            f"Choose from {', '.join(DUPLICATE_RULES)}."
        )
        return
    reset_terminal()
    _capture_report(
        "Audit", lambda o=output, k=keys: run_audit(db, o, duplicate_keys=k)
    )


def _action_search(db: CalibreDB, _db_path: str) -> None:
    query = ask("Search query (Calibre format)", "")
    if not query:
        return
    show_custom = _ask_list("Custom columns (', '-separated, blank = none)") or None
    plugin_data = ask("Plugin data key to show (blank = none)", "") or None
    output = ask("Output file (blank for pager)", "").strip() or None
    reset_terminal()
    _capture_report(
        "Search Results",
        lambda q=query, o=output, sc=show_custom, pd=plugin_data: run_search_export(
            db, q, o, show_custom=sc, plugin_data=pd
        ),
    )


def _action_fts_search(db: CalibreDB, _db_path: str) -> None:
    query = ask("Content query (full-text over extracted text)", "")
    if not query.strip():
        _notify("Content search needs a non-empty query.")
        return
    output = ask("Output file (blank for pager)", "").strip() or None
    restricted = _restricted(db)
    # #319: the y/N prompt is still curses work; resetting the terminal
    # before it blanked the prompt. Reset only once every prompt is done,
    # immediately before the report capture.
    snippets = ask_yn("Show matching excerpts? (y/N)")
    reset_terminal()
    _capture_report(
        "FTS Content Search",
        lambda: run_fts_search(restricted, query, output, snippets=snippets),
    )


def _action_saved_searches(db: CalibreDB, _db_path: str) -> None:
    outdir = prompt_out("Output directory", "saved_search_catalogs")
    md = ask_yn("Markdown format? (y/N)")
    restricted = _restricted(db)
    reset_terminal()
    _capture_report(
        "Saved Search Catalogs",
        lambda o=outdir, m=md, v=restricted: run_all_saved_searches(
            v, o, fmt="md" if m else None
        ),
    )


def _action_health(db: CalibreDB, _db_path: str) -> None:
    restricted = _restricted(db)
    suggest = ask_yn("Include fix suggestions? (y/N)")
    reset_terminal()
    run_with_capture(
        "Library Health", lambda v=restricted, s=suggest: show_health(v, suggest=s)
    )


def _action_format_stats(db: CalibreDB, _db_path: str) -> None:
    reset_terminal()
    run_with_capture("Format Stats", lambda v=db: show_format_stats(v))


def _action_trash(db: CalibreDB, _db_path: str) -> None:
    reset_terminal()
    run_with_capture("Trash Listing", lambda v=db: show_trash(v))


def _action_author_stats(db: CalibreDB, _db_path: str) -> None:
    reset_terminal()
    run_with_capture("Author Stats", lambda: show_author_stats(db))


def _action_pace_stats(db: CalibreDB, _db_path: str) -> None:
    raw = ask("Granularity (month/year, blank = month)", "")
    granularity = raw.strip().lower() or "month"
    if granularity not in ("month", "year"):
        # the CLI door enforces the choices; the prompt pre-validates so
        # a typo pages a notice, not a traceback
        _notify(f"Granularity is month or year, got {granularity!r}.")
        return
    reset_terminal()
    run_with_capture(
        "Reading Pace", lambda g=granularity: show_pace_stats(db, granularity=g)
    )


def _action_tag_tree(db: CalibreDB, _db_path: str) -> None:
    reset_terminal()
    run_with_capture("Tag Tree", lambda: show_tag_tree(db))


def _action_genre_breakdown(db: CalibreDB, _db_path: str) -> None:
    depth = prompt_int("Levels of the tag hierarchy (1 = genres)", 1)
    reset_terminal()
    run_with_capture(
        "Genre Breakdown",
        lambda d=max(1, depth): show_genre_breakdown(db, depth=d),
    )


def _action_wing_overlap(db: CalibreDB, _db_path: str) -> None:
    reset_terminal()
    run_with_capture("Wing Overlap", lambda: show_wing_overlap(db))


def _action_reading_stats(db: CalibreDB, _db_path: str) -> None:
    restricted = _restricted(db)
    reset_terminal()
    run_with_capture("Reading Analytics", lambda v=restricted: show_reading_stats(v))


def _action_fts_status(db: CalibreDB, _db_path: str) -> None:
    restricted = _restricted(db)
    reset_terminal()
    run_with_capture("FTS Index Status", lambda v=restricted: run_fts_status(v))


def _action_recent(db: CalibreDB, _db_path: str) -> None:
    count = prompt_int("How many", 20)
    if count <= 0:
        _notify("Enter a positive book count.")
        return
    ids = ask_yn("Show book IDs? (y/N)")
    tags = ask_yn("Show tags? (y/N)")
    show_custom = _ask_list("Custom columns (', '-separated, blank = none)") or None
    reset_terminal()
    run_with_capture(
        "Recently Added",
        lambda c=count, i=ids, t=tags, sc=show_custom: show_recent(
            db, c, show_id=i, show_tags=t, show_custom=sc
        ),
    )


def _action_series(db: CalibreDB, _db_path: str) -> None:
    reset_terminal()
    run_with_capture("Series List", lambda: show_series(db))


def _wing_rows(db: CalibreDB) -> list[tuple[str, set[int] | None, str]]:
    """Every virtual library in sidebar order: name, members (None when the
    definition is invalid), and its menu label."""
    order, hidden, startup = layout_state(db)
    rows = []
    for name in order:
        try:
            ids = db.resolve_vl(name)
            state = f"{len(ids)} books" if ids else "empty"
        except ParseException, ValueError:
            ids, state = None, "invalid definition"
        if fold_name(name) in hidden:
            state += ", hidden"
        if fold_name(name) == startup:
            state += ", startup"
        rows.append((name, ids, f"{name}  ({state})"))
    return rows


def _pick_wing(rows, title: str) -> str | None:
    pick = tui_select(title, [("", [label for _, _, label in rows])])
    return rows[pick[1]][0] if isinstance(pick, tuple) else None


def _action_wings(db: CalibreDB, _db_path: str) -> None:
    """Choose a virtual library and work inside it until the scope is cleared."""
    rows = _wing_rows(db)
    if not rows:
        _notify("No virtual libraries defined.")
        return
    total = db.count_books()
    reports = [
        (
            "List with Definitions",
            lambda: show_wings(db, counts=True, expressions=True),
        ),
        ("Coverage and Overlaps", lambda: show_vl_report(db, [])),
    ]
    chosen = item = None
    while True:
        reset_terminal()
        pick = tui_select(
            f"Virtual libraries  (whole library: {total} books)",
            [
                ("Work in", [label for _, _, label in rows]),
                ("Whole library", [label for label, _ in reports]),
            ],
            default=chosen,
        )
        if pick == INVALID:
            continue
        if not isinstance(pick, tuple):
            return
        chosen = pick
        if pick[0] == 1:
            title, report = reports[pick[1]]
            run_with_capture(title, report)
            continue
        name, ids, _label = rows[pick[1]]
        if ids is None:
            run_with_capture(
                f"{name}: invalid definition", lambda n=name: show_vl_info(db, n)
            )
            continue
        cleared, item = _wing_session(db, rows, name, ids, total, item)
        if cleared:
            return


def _wing_session(db, rows, name, ids, total, default):
    """The menu scoped to one virtual library. Returns whether the scope was
    cleared, and the last item, so the next library opens in the same place."""
    scope = f"{name}: {len(ids)} of {total} books"
    view = RestrictedView(db, ids, query=db.compile_search(vl_search(name)))

    def report(title, action):
        _capture_report(f"{title}  [{scope}]", action)

    def browse():
        if not ids:
            _notify(f"{name} is empty: its definition is valid but matches no book.")
            return
        while (bid := _pick_one_book(view, f"Book ID in {name}")) is not None:
            report("Book Detail", lambda b=bid: show_book(db, b))

    def search():
        query = _ask_text(f"Search within {name} (Calibre format)")
        if query:
            report("Search Results", lambda: run_search_export(view, query, None))

    def compare():
        others = [row for row in rows if row[0] != name and row[1] is not None]
        if not others:
            _notify("There is no other valid virtual library to compare with.")
            return
        other = _pick_wing(others, f"Compare {name} with")
        if other:
            run_with_capture(
                f"{name} and {other}", lambda: show_vl_compare(db, [name, other])
            )

    actions = [
        ("Browse Books", browse),
        ("Search Within", search),
        ("Recently Added", lambda: report("Recent", lambda: show_recent(view, 20))),
        ("Statistics", lambda: report("Statistics", lambda: show_stats(view))),
        ("Facets", lambda: report("Facets", lambda: show_facets(view, ""))),
        ("Series", lambda: report("Series", lambda: show_series(view))),
        ("Health", lambda: report("Health", lambda: show_health(view))),
        (
            "Definition and Summary",
            lambda: report("Definition", lambda: show_vl_info(db, name, summary=True)),
        ),
        ("Compare With Another", compare),
        ("Change Virtual Library", None),
        ("Clear Scope (whole library)", None),
    ]
    while True:
        reset_terminal()
        pick = tui_select(
            f"In virtual library {scope}",
            [("", [label for label, _ in actions])],
            default=default,
        )
        if pick == INVALID:
            continue
        if not isinstance(pick, tuple):
            return False, default
        label, action = actions[pick[1]]
        if action is None:
            return label.startswith("Clear"), default
        default = pick
        try:
            action()
        except CancelledError:
            continue


def _action_tag_dump(db: CalibreDB, _db_path: str) -> None:
    reset_terminal()
    run_with_capture("Tag Dump", lambda: show_tag_dump(db))


def _action_book_detail(db: CalibreDB, _db_path: str) -> None:
    bid = _pick_one_book(db, "Book ID")
    if bid is not None:
        reset_terminal()
        run_with_capture("Book Detail", lambda b=bid: show_book(db, b))


def _action_facets(db: CalibreDB, _db_path: str) -> None:
    query = ask("Search expression (blank for all books)", "")
    restricted = _restricted(db)
    reset_terminal()
    _capture_report("Facets", lambda: show_facets(restricted, query))


def _action_categories(db: CalibreDB, _db_path: str) -> None:
    restricted = _restricted(db)
    reset_terminal()
    _capture_report("Categories", lambda: show_categories(restricted))


def _action_data_files(db: CalibreDB, _db_path: str) -> None:
    from cquarry_cli.db_ops import run_data_files

    bid = _pick_one_book(db, "Book ID for data files")
    if bid is not None:
        reset_terminal()
        _capture_report(
            "Data Files",
            lambda: run_data_files(db, SimpleNamespace(book_id=bid), apply=False),
        )


def _action_reading_progress(db: CalibreDB, _db_path: str) -> None:
    reset_terminal()
    run_with_capture("Reading Progress", lambda: show_reading_progress(db))


def _action_columns(db: CalibreDB, _db_path: str) -> None:
    reset_terminal()
    run_with_capture("Custom Columns", lambda: show_columns(db))


def _action_info(db: CalibreDB, _db_path: str) -> None:
    reset_terminal()
    run_with_capture("Library Info", lambda: show_info(db))


def _action_entities(db: CalibreDB, _db_path: str) -> None:
    kind = (
        ask("Kind (authors/series/publishers/tags/languages/ratings)", "authors")
        .strip()
        .lower()
    )
    if kind:
        reset_terminal()
        run_with_capture(f"Entities: {kind}", lambda k=kind: _safe_entities(db, k))


def _action_identifierless(db: CalibreDB, _db_path: str) -> None:
    reset_terminal()
    run_with_capture("Identifierless Books", lambda v=db: show_identifierless(v))


def _action_export_db(db: CalibreDB, _db_path: str) -> None:
    fmt = ask("Format (json/csv/ai)", "json").strip().lower()
    while fmt not in ("json", "csv", "ai"):
        fmt = ask("Format must be json, csv or ai", "json").strip().lower()
    output = prompt_out("Output file", f"library.{fmt}")
    reset_terminal()
    _capture_report(
        "Export",
        lambda o=output, f=fmt: run_export(db, o, f),
    )


def _action_annotations(db: CalibreDB, _db_path: str) -> None:
    bid = prompt_int("Book ID (0 for the whole library)", 0)
    output = ask("Output JSON file (blank for the text pager)", "").strip() or None
    reset_terminal()
    _capture_report(
        "Annotations",
        lambda: run_annotations_export(
            db, bid or None, output, fmt="text" if output is None else None
        ),
    )


def _action_annotation_search(db: CalibreDB, _db_path: str) -> None:
    query = ask("Annotation FTS5 query", "").strip()
    if not query:
        return
    snippets = ask("Attach snippets? [y/N]", "").strip().lower().startswith("y")
    reset_terminal()
    _capture_report(
        "Annotation Search",
        lambda: run_annotations_search(db, query, snippets=snippets),
    )


def _action_notes(db: CalibreDB, _db_path: str) -> None:
    mode = ask("Notes: (l)ist, (s)how, (f)ind [list]", "l").strip().lower()
    if mode.startswith("s"):
        field = ask("Field (e.g. tags, authors, publisher)", "").strip()
        if not field:
            # #319: a blank field cancels, like the find branch below;
            # passing "" on ran a note lookup for a nonexistent column.
            return
        item = prompt_int("Item id", 1)
        as_html = ask("Emit stored HTML? [y/N]", "").strip().lower().startswith("y")
        reset_terminal()
        _capture_report(
            "Entity Note",
            lambda: run_notes_show(db, field, item, as_html=as_html),
        )
    elif mode.startswith("f"):
        query = ask("Search text", "").strip()
        if not query:
            return
        field = ask("Field (blank for all)", "").strip() or None
        reset_terminal()
        _capture_report(
            "Notes Search", lambda: run_notes_search(db, query, colname=field)
        )
    else:
        field = ask("Field (blank for all)", "").strip() or None
        reset_terminal()
        _capture_report("Entity Notes", lambda: run_notes_list(db, field))


def _action_librarything(db: CalibreDB, _db_path: str) -> None:
    outdir = prompt_out("Output directory", "librarything")
    reset_terminal()
    _capture_report(
        "LibraryThing Export",
        lambda o=outdir: run_librarything_export(db, o),
    )


def _action_edit_book(db: CalibreDB, db_path: str) -> None:
    _edit_book_session(db_path, db)


def _action_remove_book(_db: CalibreDB, db_path: str) -> None:
    _remove_book_session(db_path)


def _action_rename_entity(_db: CalibreDB, db_path: str) -> None:
    _rename_entity_session(db_path)


_MenuHandler = Callable[[CalibreDB, str], None]

#: Declarative main menu: ``(section_title, [(label, handler), ...])``.
#: Settings stays last with Change Database first and Quit second so the
#: ``s``/``q`` letter aliases and ``_SEL_CHANGE_DB``/``_SEL_QUIT`` stay stable.
_MAIN_MENU_SPECS: list[tuple[str, list[tuple[str, _MenuHandler | None]]]] = [
    (
        "",
        [
            ("Catalog", _action_catalog),
            ("Catalog Wings", _action_all_wings),
            ("Statistics", _action_stats),
            ("Audit Database", _action_audit),
            ("Search & Export", _action_search),
            ("Content Search (FTS)", _action_fts_search),
            ("Saved Search Catalogs", _action_saved_searches),
            ("Library Health", _action_health),
            ("Format Stats", _action_format_stats),
            ("Trash Listing", _action_trash),
        ],
    ),
    (
        "Analytics",
        [
            ("Author Stats", _action_author_stats),
            ("Reading Pace", _action_pace_stats),
            ("Tag Tree", _action_tag_tree),
            ("Genre Breakdown", _action_genre_breakdown),
            ("Wing Overlap", _action_wing_overlap),
            ("Reading Analytics", _action_reading_stats),
            ("FTS Index Status", _action_fts_status),
        ],
    ),
    (
        "Display",
        [
            ("Recently Added", _action_recent),
            ("Series List", _action_series),
            ("Virtual Libraries", _action_wings),
            ("Tag Dump", _action_tag_dump),
            ("Book Detail", _action_book_detail),
            ("Reading Progress", _action_reading_progress),
            ("Custom Columns", _action_columns),
            ("Library Info", _action_info),
            ("Entity Browser", _action_entities),
            ("Identifierless Books", _action_identifierless),
            ("Entity Notes", _action_notes),
            ("Facets", _action_facets),
            ("Categories", _action_categories),
            ("Data Files", _action_data_files),
        ],
    ),
    (
        "Export",
        [
            ("Export Database (JSON/CSV/AI)", _action_export_db),
            # #319: the blank-output path is the text pager; JSON is what
            # a named file gets, so the label names both shapes.
            ("Annotations (pager text / JSON file)", _action_annotations),
            ("Annotation Search", _action_annotation_search),
            ("LibraryThing (CSV)", _action_librarything),
        ],
    ),
    (
        "Write (Calibre closed)",
        [
            ("Edit Book", _action_edit_book),
            ("Remove Book", _action_remove_book),
            ("Rename Entity", _action_rename_entity),
            ("Remove Entity", _action_remove_entity),
            ("Set Author Sort (entity)", _action_set_author_sort_name),
            ("Set Link Map", _action_set_link_map),
        ],
    ),
    (
        "Workflows",
        [
            ("Intake Batches", tui_batches.browse),
            ("Plugins", tui_plugins.browse),
        ],
    ),
    (
        "Settings",
        [
            ("Change Database", None),
            ("Quit", None),
        ],
    ),
]


def _menu_sections() -> list[tuple[str, list[str]]]:
    """Derive section/label pairs for ``tui_select`` from ``_MAIN_MENU_SPECS``."""
    return [
        (title, [label for label, _handler in items])
        for title, items in _MAIN_MENU_SPECS
    ]


def _main_dispatch_table() -> dict[tuple[int, int], _MenuHandler]:
    """Build ``(section_idx, item_idx) -> handler`` from ``_MAIN_MENU_SPECS``."""
    return {
        (sec_i, item_i): handler
        for sec_i, (_title, items) in enumerate(_MAIN_MENU_SPECS)
        for item_i, (_label, handler) in enumerate(items)
        if handler is not None
    }


def _coord_for(label: str) -> tuple[int, int]:
    for sec_i, (_title, items) in enumerate(_MAIN_MENU_SPECS):
        for item_i, (item_label, _handler) in enumerate(items):
            if item_label == label:
                return (sec_i, item_i)
    raise LookupError(f"menu item not found: {label!r}")


_SEL_CHANGE_DB = _coord_for("Change Database")
_SEL_QUIT = _coord_for("Quit")


def _select_main(default: tuple[int, int] | None = None) -> tuple | str | None:
    letter_keys = {"Change Database": ("s", "self"), "Quit": ("q", None)}
    aliases = {"s": _SEL_CHANGE_DB, "q": None, "quit": None}
    return tui_select(
        "CalibreQuarry",
        _menu_sections(),
        aliases=aliases,
        letter_keys=letter_keys,
        default=default,
    )


def _resolve_db_for_tui() -> str | None:
    # The saved config wins, always, and existence alone is not enough (#92):
    # both fast paths and the first-run prompt demand a real open.
    saved = get_db_path()
    if saved and os.path.exists(saved) and _db_opens(saved):
        return saved
    DEFAULT_DB_PATHS = [
        "~/Calibre Library/metadata.db",
        "~/Documents/Calibre Library/metadata.db",
    ]
    DEFAULT_DB_PATHS = [os.path.expanduser(p) for p in DEFAULT_DB_PATHS]
    for p in DEFAULT_DB_PATHS:
        if os.path.exists(p) and _db_opens(p):
            path = os.path.abspath(p)
            set_db_path(path)
            return path
    while True:
        try:
            raw_path = prompt_path(
                "First run: path to Calibre metadata.db (or its library folder)"
            )
        except CancelledError:
            return None
        resolved = _resolve_db_input(raw_path)
        if resolved is not None and not _db_opens(resolved):
            _notify(f"Cannot open {resolved}: not a readable Calibre database.")
            continue
        if resolved is not None:
            set_db_path(resolved)
            return resolved
        _notify(f"Not a Calibre database: {raw_path}")


def interactive_menu() -> int:
    try:
        with interactive_session():
            return _menu_session()
    except KeyboardInterrupt:
        return 130


def _menu_session() -> int:
    db_path = _resolve_db_for_tui()
    if not db_path:
        return 1
    dispatch = _main_dispatch_table()
    last_choice: tuple[int, int] | None = None
    while True:
        db_path = get_db_path() or db_path
        if not os.path.exists(db_path):
            db_path = _resolve_db_for_tui()
            if not db_path:
                return 1
            continue
        if not _db_opens(db_path):
            _notify(
                f"Cannot open {db_path}: not a readable Calibre database. Pick another."
            )
            db_path = _resolve_db_for_tui()
            if not db_path:
                return 1
            continue
        reset_terminal()
        result = _select_main(last_choice)
        if isinstance(result, tuple):
            last_choice = result
        if result == INVALID:
            if text_mode():
                flash("Invalid selection.")
            continue
        if result is None or result == _SEL_QUIT:
            return 0
        if result == _SEL_CHANGE_DB:
            try:
                new_path = prompt_path(f"Change database (current: {db_path})", db_path)
            except CancelledError:
                continue
            resolved = _resolve_db_input(new_path)
            if resolved is None:
                _notify(f"Not a Calibre database: {new_path} (database unchanged)")
            elif not _db_opens(resolved):
                _notify(
                    f"Cannot open {new_path}: not a readable Calibre "
                    "database (database unchanged)"
                )
            else:
                set_db_path(resolved)
            continue
        handler = dispatch.get(result) if isinstance(result, tuple) else None
        if handler is None:
            continue
        try:
            with CalibreDB(db_path) as db:
                handler(db, db_path)
        except OutputRefusedError as e:
            _notify(str(e))
        except sqlite3.Error as e:
            _notify(f"Database error: {e}. Pick another database.")
            db_path = _resolve_db_for_tui()
            if not db_path:
                return 1
        except CancelledError:
            continue
