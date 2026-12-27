"""What the menu's longer sessions share: running a command, showing what it
printed, and asking before anything is written (#381, #382)."""

from __future__ import annotations

import shlex
import sys
import traceback
from collections.abc import Callable, Sequence

from vir_tui import (
    CancelledError,
    ReviewItem,
    capture_output,
    confirm,
    notify,
    open_screen,
    prompt_path,
    review_queue,
    session_screen,
    text_mode,
    tui_page,
    tui_select,
)

from cquarry_cli.output import OutputRefusedError
from cquarry_cli.style import cell_width


def run_command(title: str, argv: Sequence[str]) -> tuple[int, str]:
    """Run one ``cquarry`` command line in this process, then page its output.

    The menu starts commands the way a shell would, so it can't do anything
    that the command line refuses."""
    from cquarry_cli.cli import main

    _running(title)
    with capture_output() as (out, err):
        try:
            code = main(list(argv))
        except SystemExit as stop:  # argparse, here or in a plugin
            code = stop.code if isinstance(stop.code, int) else 2 if stop.code else 0
        except KeyboardInterrupt:
            code = 130
        except Exception:
            traceback.print_exc(file=sys.stderr)
            code = 1
    text = out.getvalue().strip("\n")
    parts = [f"$ {shlex.join(['cquarry', *argv])}", text]
    if notes := err.getvalue().strip("\n"):
        parts.append(f"[Messages]\n{notes}")
    if code == 130:
        parts.append("Cancelled.")
    elif code:
        parts.append(f"Exit code {code}")
    tui_page(title, "\n\n".join(part for part in parts if part))
    return code, text


def _running(title: str) -> None:
    """A command's output is shown when it ends, so say that it has started."""
    line = f"{title}: running. This can take a few minutes."
    if text_mode():
        print(f"\n  {line}")
    elif (screen := session_screen()) is not None:
        screen.erase()
        screen.addnstr(1, 2, line, max(1, screen.getmaxyx()[1] - 3))
        screen.refresh()


def shorten(text: str, width: int) -> str:
    """One line of at most ``width`` columns."""
    text = " ".join(text.split())
    if cell_width(text) <= width:
        return text
    while cell_width(text) > width - 3:
        text = text[:-1]
    return text.rstrip() + "..."


def choose(
    title: str, rows: Sequence[str], default: int = 0, hint: str = ""
) -> int | None:
    """One pick from a flat list, or None. vir-tui's menu box is narrow, so
    ``hint`` is where a full sentence belongs."""
    if not rows:
        return None
    if hint and text_mode():
        print(f"\n  {hint}")
    width = 33 if text_mode() else 40
    found = tui_select(
        shorten(title, 40),
        [("", [shorten(row, width) for row in rows])],
        default=(0, min(default, len(rows) - 1)),
        **({"hints": f"{hint}  (q: back)"} if hint else {}),
    )
    return found[1] if isinstance(found, tuple) else None


def menu(
    title: Callable[[], str],
    actions: Callable[[], list[tuple]],
    hint: Callable[[], str] = str,
) -> None:
    """Offer ``(label, action)`` rows until the user leaves. Both are asked
    again each round, because an action can change what is possible next."""
    last = ""
    while True:
        rows = actions()
        labels = [label for label, _action in rows]
        start = labels.index(last) if last in labels else 0
        if (pick := choose(title(), labels, start, hint())) is None:
            return
        last, action = rows[pick]
        try:
            action()
        except CancelledError:
            notify("Cancelled. Nothing was changed.")
        except (OutputRefusedError, OSError, ValueError) as exc:
            notify(f"That didn't work: {exc}")


def run_review(title: str, items: Sequence[ReviewItem], **options) -> list | None:
    """``review_queue`` inside the menu. It runs its own curses session and
    leaves the terminal in line mode, so the menu's screen is opened again."""
    session = session_screen() is not None
    try:
        return review_queue(title, items, **options)
    finally:
        if session:
            open_screen()


def authorize(title: str, facts: Sequence[str], question: str) -> bool:
    """Show exactly what will happen, then ask for a plain yes."""
    tui_page(title, "\n".join(facts))
    return confirm(question, danger=True)


_backup_dir = ""


def ask_backup_dir() -> str:
    """Offers the folder that was used last in this session."""
    global _backup_dir
    _backup_dir = prompt_path(
        "Backup folder, outside the library", _backup_dir, must_exist=False
    )
    return _backup_dir
