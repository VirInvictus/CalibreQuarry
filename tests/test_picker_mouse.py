"""The book picker with the mouse (#571). The screen is a grid the test reads,
so a click goes where the text really is."""

import curses
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cquarry.db import CalibreDB
from vir_tui import MouseEvent

from cquarry_cli import picker

from _fixtures import build_library


class _Screen:
    """Feeds the picker its input; a callable looks at the screen first."""

    def __init__(self, steps, height=12, width=90):
        self.steps, self.size = list(steps), (height, width)
        self.rows = {}
        self.event = None

    def getmaxyx(self):
        return self.size

    def erase(self):
        self.rows = {}

    def refresh(self):
        pass

    def get_wch(self):
        step = self.steps.pop(0)
        if not callable(step):
            return step
        self.event = step(self)
        return curses.KEY_MOUSE


def at(text, action="click", *, offset=0, button=1):
    """A mouse event on the first cell of ``text``, wherever it is drawn."""

    def find(screen):
        for y, row in sorted(screen.rows.items()):
            if text in row:
                x = row.index(text) + offset
                return MouseEvent(y=y, x=x, action=action, button=button)
        raise AssertionError(f"{text!r} isn't on the screen: {screen.rows}")

    return find


def wheel(action):
    return lambda _screen: MouseEvent(y=0, x=0, action=action, button=0)


class TestPickerMouse(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp(prefix="cquarry_pickm_"))
        self.addCleanup(shutil.rmtree, tmp, True)
        books = [
            {"book_id": i, "title": f"Book {i:02d}", "path": f"A/B ({i})"}
            for i in range(1, 31)
        ]
        self.db = CalibreDB(str(build_library(tmp / "metadata.db", books)))
        self.addCleanup(self.db.close)

    def pick(self, *steps, multiple=False):
        screen = _Screen(steps)

        def draw(_screen, y, x, text, _attr):
            screen.rows[y] = " " * x + text

        with (
            mock.patch.object(picker, "safe_addstr", draw),
            mock.patch.object(picker, "read_mouse", lambda: screen.event),
            mock.patch("curses.color_pair", return_value=0),
        ):
            chosen = picker.pick_books(screen, self.db, multiple=multiple)
        self.assertEqual(screen.steps, [], "the picker closed early")
        return [book["id"] for book in chosen]

    def test_a_click_moves_the_cursor(self):
        self.assertEqual(self.pick(at("Book 05"), "\n"), [5])
        self.assertEqual(self.pick(at("Book 05"), "\n", multiple=True), [5])

    def test_a_double_click_picks_one_book(self):
        self.assertEqual(self.pick(at("Book 05", "double")), [5])

    def test_a_double_click_does_not_finish_a_multiple_pick(self):
        self.assertEqual(
            self.pick(at("Book 05", "double"), at("Book 06"), "\n", multiple=True), [6]
        )

    def test_a_click_on_the_box_marks_the_row(self):
        box = at("[ ] #3 "), at("[ ] #7 ", offset=2)
        self.assertEqual(self.pick(*box, "\n", multiple=True), [3, 7])
        self.assertEqual(
            self.pick(*box, at("[x] #3 "), "\n", multiple=True),
            [7],
        )

    def test_clicks_match_the_rows_after_scrolling_and_filtering(self):
        end = curses.KEY_END
        self.assertEqual(self.pick(end, at("Book 25"), "\n"), [25])
        self.assertEqual(self.pick(end, "2", at("[ ] #12 "), "\n", multiple=True), [12])

    def test_the_wheel_moves_the_list(self):
        down, up = wheel("wheel_down"), wheel("wheel_up")
        self.assertEqual(self.pick(up, down, down, down, up, "\n"), [3])
        self.assertEqual(self.pick(*[down] * 15, at("Book 16"), "\n"), [16])

    def test_the_hints_are_buttons(self):
        self.assertEqual(self.pick(at("Book 04"), at("Enter")), [4])
        self.assertEqual(self.pick(at("Esc")), [])
        self.assertEqual(
            self.pick(at("Tab mark"), at("Tab mark"), at("Enter"), multiple=True),
            [1, 2],
        )
        self.assertEqual(
            self.pick("2", "9", at("Ctrl+A"), at("Enter"), multiple=True), [29]
        )

    def test_other_mouse_input_does_nothing(self):
        ignored = (
            at("Book 05", "press"),
            at("Book 05", "release"),
            at("Book 05", button=3),
            at("Filter:"),
            at("Type to filter"),
            lambda _screen: None,
        )
        self.assertEqual(self.pick(*ignored, "\n"), [1])

    def test_an_empty_list_takes_clicks(self):
        gone = lambda _screen: MouseEvent(y=2, x=1, action="double")  # noqa: E731
        self.assertEqual(self.pick("~", gone, wheel("wheel_down"), "\n"), [])


if __name__ == "__main__":
    unittest.main()
