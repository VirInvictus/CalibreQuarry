"""Read-only title filtering and terminal selection for CLI and TUI callers."""

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, suppress
import os
import sys

from cquarry.db import CalibreDB
from cquarry.helpers import find_db
from cquarry.search import ParseException
from vir_tui import (
    CP_HINT,
    CP_ITEM,
    CP_SELECTED,
    CP_TITLE,
    interactive_session,
    safe_addstr,
)

from cquarry_cli.restrict import RestrictedView


def _book_label(book: dict) -> str:
    fields = [f"#{book['id']}  {book['title']}", ", ".join(book["authors"] or ())]
    if book["series"]:
        fields.append(book["series"])
    if book["formats"]:
        fields.append(", ".join(book["formats"]))
    return " | ".join(
        "".join(char if char.isprintable() else " " for char in field)
        for field in fields
        if field
    )


def pick_books(screen, db: CalibreDB, *, multiple: bool = False) -> list[dict]:
    """Return the chosen book rows in library sort order, or [] on cancel."""
    import curses

    books = db.list_books(sort=["title_sort", "id"])
    labels = [_book_label(book) for book in books]
    folded = [label.casefold() for label in labels]
    visible = list(range(len(books)))
    marked: set[int] = set()
    query = ""
    cursor = first = 0
    hints = "Type to filter / Up Down / Enter / Esc"
    if multiple:
        hints = (
            "Type to filter / Up Down / Tab mark / Ctrl+A mark visible / Enter / Esc"
        )
    while True:
        height, width = screen.getmaxyx()
        page = max(1, height - 3)
        first = min(first, cursor)
        first = max(first, cursor - page + 1)
        screen.erase()
        safe_addstr(
            screen,
            0,
            0,
            "Pick books" if multiple else "Pick a book",
            curses.color_pair(CP_TITLE),
        )
        status = f"Filter: {query}  ({len(visible)} matching)"
        if multiple:
            status += f"  {len(marked)} marked"
        safe_addstr(
            screen, 1, 0, status[: max(0, width - 1)], curses.color_pair(CP_HINT)
        )
        for pos, index in enumerate(visible[first : first + page], first):
            prefix = ("[x] " if index in marked else "[ ] ") if multiple else ""
            line = (prefix + labels[index])[: max(0, width - 1)]
            pair = CP_SELECTED if pos == cursor else CP_ITEM
            safe_addstr(screen, 2 + pos - first, 0, line, curses.color_pair(pair))
        safe_addstr(
            screen,
            height - 1,
            0,
            hints[: max(0, width - 1)],
            curses.color_pair(CP_HINT),
        )
        screen.refresh()

        key = screen.get_wch()
        if key == "\x1b":
            return []
        if key in ("\n", "\r", curses.KEY_ENTER):
            chosen = sorted(marked) if marked else visible[cursor : cursor + 1]
            return [books[index] for index in chosen]
        if key == curses.KEY_UP:
            cursor = max(0, cursor - 1)
        elif key == curses.KEY_DOWN:
            cursor = min(max(0, len(visible) - 1), cursor + 1)
        elif key == curses.KEY_PPAGE:
            cursor = max(0, cursor - page)
        elif key == curses.KEY_NPAGE:
            cursor = min(max(0, len(visible) - 1), cursor + page)
        elif key == curses.KEY_HOME:
            cursor = 0
        elif key == curses.KEY_END:
            cursor = max(0, len(visible) - 1)
        elif key == "\t" and multiple and visible:
            marked.symmetric_difference_update([visible[cursor]])
            cursor = min(len(visible) - 1, cursor + 1)
        elif key == "\x01" and multiple:
            if all(index in marked for index in visible):
                marked.difference_update(visible)
            else:
                marked.update(visible)
        else:
            if key in ("\b", "\x7f", curses.KEY_BACKSPACE):
                query = query[:-1]
            elif isinstance(key, str) and key.isprintable():
                query += key
            else:
                continue
            terms = query.casefold().split()
            visible = [
                index
                for index, label in enumerate(folded)
                if all(term in label for term in terms)
            ]
            cursor = first = 0


@contextmanager
def _terminal_stdio(tty: int) -> Iterator[None]:
    """Bind curses' real descriptors to the terminal for the screen lifetime."""
    with ExitStack() as restore:
        for fd in (0, 1):
            saved = os.dup(fd)
            restore.callback(os.close, saved)
            restore.callback(os.dup2, saved, fd, inheritable=os.get_inheritable(fd))
            os.dup2(tty, fd)
        yield


def _format_paths(db: CalibreDB, selected: list[dict]) -> list[str]:
    paths = []
    for book in selected:
        book_id = book["id"]
        for fmt in sorted(book["formats"] or (), key=lambda fmt: (fmt != "EPUB", fmt)):
            try:
                path = db.get_format_path(book_id, fmt)
            except FileNotFoundError, ValueError:
                continue
            if path and "\n" not in path and "\r" not in path:
                paths.append(path)
                break
        else:
            raise ValueError(
                f"book #{book_id} has no format file that can be emitted as a line"
            )
    return paths


def run_picker(db_arg: str | None, restrict: str | None, field: str) -> int:
    try:
        import curses

        tty = os.open("/dev/tty", os.O_RDWR)
    except (ImportError, OSError) as exc:
        print(f"ERROR: --pick needs an interactive terminal: {exc}", file=sys.stderr)
        return 2

    try:
        # Validate terminfo before initscr, which may terminate on an
        # unsupported TERM instead of raising to Python.
        curses.setupterm(fd=tty)
        with CalibreDB(find_db(db_arg)) as db:
            if restrict:
                query = db.compile_search(restrict)
                view = RestrictedView(db, query.evaluate(), query=query)
            else:
                view = db
            with _terminal_stdio(tty), interactive_session() as screen:
                if screen is not None:
                    selected = pick_books(screen, view, multiple=True)
            if screen is None:
                print(
                    "ERROR: --pick cannot open a curses screen on this terminal.",
                    file=sys.stderr,
                )
                return 2
            values = (
                _format_paths(view, selected)
                if field == "path"
                else [str(book["id"]) for book in selected]
            )
    except curses.error as exc:
        print(f"ERROR: --pick cannot use the terminal: {exc}", file=sys.stderr)
        return 2
    except (ParseException, ValueError) as exc:
        print(f"ERROR: --pick: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    finally:
        os.close(tty)

    if values:
        try:
            sys.stdout.write("\n".join(values) + "\n")
            sys.stdout.flush()
        except BrokenPipeError:
            # Discard any buffered bytes so interpreter shutdown cannot
            # replace the clean exit with another failed flush.
            with suppress(OSError, AttributeError):
                with open(os.devnull, "wb") as sink:
                    os.dup2(sink.fileno(), sys.stdout.fileno())
    return 0
