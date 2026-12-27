"""Terminal styling and session-aware progress over ``vir_tui.core``.

All CLI presentation color flows through ``vir_tui.core`` so ``NO_COLOR``
(no-color.org semantics: non-empty disables, empty keeps color), TTY
detection, ``vir_tui.tui_active()``, and ``--theme`` / ``VIR_TUI_THEME``
behave consistently across read modes, help pages, and the interactive TUI.
No raw ANSI escape sequences are defined in ``cquarry_cli``.
"""

from __future__ import annotations

import sys
from contextlib import contextmanager
from typing import Iterator

import vir_tui
from vir_tui import core as ui
from vir_tui import menu

# Semantic presentation roles (drop-in replacements for cquarry.helpers.C_*).
C_HEADER = "header"
C_TITLE = "title"
C_ERR = "err"
C_WARN = "warn"
C_DIM = "dim"
C_OK = "ok"

# Help-page token roles.
C_HEADING = "heading"
C_PROG = "prog"
C_LONG_OPT = "long_option"
C_SHORT_OPT = "short_option"
C_LABEL = "label"

_DEFAULT_ROLES: dict[str, str] = {
    C_HEADER: ui.BOLD + ui.YELLOW,
    C_TITLE: ui.BOLD + ui.CYAN,
    C_ERR: ui.BOLD + ui.RED,
    C_WARN: ui.BOLD + ui.YELLOW,
    C_DIM: ui.CYAN,
    C_OK: ui.GREEN,
    C_HEADING: ui.BOLD + ui.CYAN,
    C_PROG: ui.BOLD + ui.GREEN,
    C_LONG_OPT: ui.BOLD + ui.CYAN,
    C_SHORT_OPT: ui.BOLD + ui.GREEN,
    C_LABEL: ui.BOLD + ui.YELLOW,
}

_HACKER_ROLES: dict[str, str] = {
    C_HEADER: ui.BOLD + ui.GREEN_BRIGHT,
    C_TITLE: ui.BOLD + ui.GREEN_BRIGHT,
    C_ERR: ui.BOLD + ui.RED_BRIGHT,
    C_WARN: ui.BOLD + ui.YELLOW_BRIGHT,
    C_DIM: ui.GREEN_DIM,
    C_OK: ui.GREEN_BRIGHT,
    C_HEADING: ui.BOLD + ui.GREEN_BRIGHT,
    C_PROG: ui.BOLD + ui.GREEN_BRIGHT,
    C_LONG_OPT: ui.GREEN_BRIGHT,
    C_SHORT_OPT: ui.GREEN,
    C_LABEL: ui.BOLD + ui.YELLOW_BRIGHT,
}


def use_color() -> bool:
    """Whether stdout takes color now (terminal, ``NO_COLOR``, curses)."""
    return ui._use_color()


def cell_width(text: str) -> int:
    """How many terminal cells ``text`` takes; wide characters take two."""
    return ui._cell_width(text)


def glyph(name: str) -> str:
    """A frame character of the active theme, ASCII where Unicode can't show."""
    return menu._glyph(name)


def active_theme() -> str:
    """Return the active vir-tui theme preset name ('default' or 'hacker')."""
    return ui._active_theme()


def role_code(role: str) -> str:
    """Resolve a semantic role (or a vir_tui.core ANSI constant) to its code."""
    table = _HACKER_ROLES if active_theme() == "hacker" else _DEFAULT_ROLES
    return table.get(role, role)


def color(text: str, role: str, *, force: bool = False) -> str:
    """Colorize ``text`` through ``vir_tui.core``.

    When ``force`` is False (the normal CLI path), delegates directly to
    ``vir_tui.core.color`` so ``NO_COLOR``, non-TTY stdout, and an active
    curses session automatically suppress ANSI. ``force=True`` is reserved
    for callers that already gated styling (such as ``helpcli.paint`` with
    ``FORCE_COLOR=1``).
    """
    code = role_code(role)
    if not code:
        return text
    if force:
        return f"{code}{text}{ui.RESET}"
    return ui.color(text, code)


class _NullProgress:
    """No-op progress bar when quiet or non-interactive outside a TUI."""

    def update(self, n: int = 1) -> None:
        pass

    def set_description(self, _desc: str) -> None:
        pass


@contextmanager
def progress_bar(
    total: int, desc: str = "", *, quiet: bool = False
) -> Iterator[object]:
    """Session-aware progress bar backed by ``vir_tui.progress``.

    Draws a curses ``ProgressBox`` inside an active TUI session, a ``tqdm``
    bar on an interactive stderr TTY in CLI mode, and stays completely silent
    when ``quiet`` is set or stderr is piped (keeping JSON/CSV/test runs clean).
    """
    if quiet or total <= 0 or (not vir_tui.tui_active() and not sys.stderr.isatty()):
        yield _NullProgress()
        return
    with vir_tui.progress(total, desc) as bar:
        yield bar
