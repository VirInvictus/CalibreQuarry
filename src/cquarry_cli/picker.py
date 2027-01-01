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
    HitMap,
    interactive_session,
    read_mouse,
    safe_addstr,
)

from cquarry_cli.modes.template import BookTemplate, TemplateError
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
    # Each hint and the key a click on it stands for.
    hints = [("Type to filter", None), ("Up Down", None)]
    if multiple:
        hints += [("Tab mark", "\t"), ("Ctrl+A mark visible", "\x01")]
    hints += [("Enter", "\n"), ("Esc", "\x1b")]
    while True:
        height, width = screen.getmaxyx()
        page = max(1, height - 3)
        first = min(first, cursor)
        first = max(first, cursor - page + 1)
        screen.erase()
        # A hit is a key, or the row under the pointer and whether it is its box.
        hits: HitMap[str | tuple[int, bool]] = HitMap(height, width)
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
            y = 2 + pos - first
            safe_addstr(screen, y, 0, line, curses.color_pair(pair))
            hits.add(y, 0, 1, width, (pos, False))
            if multiple:
                hits.add(y, 0, 1, 3, (pos, True))
        safe_addstr(
            screen,
            height - 1,
            0,
            " / ".join(label for label, _key in hints)[: max(0, width - 1)],
            curses.color_pair(CP_HINT),
        )
        x = 0
        for label, hint_key in hints:
            if hint_key is not None:
                hits.add(height - 1, x, 1, len(label), hint_key)
            x += len(label) + 3
        screen.refresh()

        key = screen.get_wch()
        if key == curses.KEY_MOUSE:
            if (event := read_mouse()) is None:
                continue
            hit = hits.at(event.y, event.x) if event.activates else None
            if event.action in ("wheel_up", "wheel_down"):
                key = curses.KEY_UP if event.action == "wheel_up" else curses.KEY_DOWN
            elif isinstance(hit, str):
                key = hit
            elif hit is None:
                continue
            else:
                cursor, box = hit
                if box:
                    marked.symmetric_difference_update([visible[cursor]])
                elif event.action == "double" and not multiple:
                    return [books[visible[cursor]]]
                continue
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


class PickerError(Exception):
    """The picker can't open here; the message says why."""


@contextmanager
def _terminal() -> Iterator[int]:
    """The controlling terminal, checked for curses. It works in a pipe, whose
    own ends are standard input and output."""
    try:
        import curses

        tty = os.open("/dev/tty", os.O_RDWR)
    except (ImportError, OSError) as exc:
        raise PickerError(f"needs an interactive terminal: {exc}") from None
    try:
        # Validate terminfo before initscr, which may terminate on an
        # unsupported TERM instead of raising to Python.
        curses.setupterm(fd=tty)
        yield tty
    except curses.error as exc:
        raise PickerError(f"cannot use the terminal: {exc}") from None
    finally:
        os.close(tty)


def _choose(tty: int, view: CalibreDB) -> list[dict]:
    with _terminal_stdio(tty), interactive_session() as screen:
        if screen is not None:
            return pick_books(screen, view, multiple=True)
    raise PickerError("cannot open a curses screen on this terminal.")


def choose_ids(db: CalibreDB) -> list[int]:
    """The books picked for another command, or [] when Esc cancels (#454)."""
    with _terminal() as tty:
        return [book["id"] for book in _choose(tty, db)]


def run_picker(
    db_arg: str | None,
    restrict: str | None,
    field: str,
    template: BookTemplate | None = None,
) -> int:
    try:
        with _terminal() as tty, CalibreDB(find_db(db_arg)) as db:
            if template is not None:
                template.bind(db)
            if restrict:
                query = db.compile_search(restrict)
                view = RestrictedView(db, query.evaluate(), query=query)
            else:
                view = db
            selected = _choose(tty, view)
            if template is not None:
                values = [template.render(book) for book in selected]
            elif field == "path":
                values = _format_paths(view, selected)
            else:
                values = [str(book["id"]) for book in selected]
    except PickerError as exc:
        print(f"ERROR: --pick {exc}", file=sys.stderr)
        return 2
    except TemplateError as exc:
        print(f"ERROR: --template: {exc}.", file=sys.stderr)
        return 2
    except (ParseException, ValueError) as exc:
        print(f"ERROR: --pick: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130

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
