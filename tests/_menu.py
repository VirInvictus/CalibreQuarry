"""Drive the menu in its text mode with scripted answers."""

import contextlib
import io
import re
from unittest import mock

from vir_tui import menu


class Script:
    """Answers for ``input``. ``("pick", "Label")`` finds that row's number in
    the menu printed last; plain text is typed as it is."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.out = io.StringIO()
        self.seen = 0

    def __call__(self, prompt=""):
        shown = self.out.getvalue()[self.seen :]
        self.out.write(prompt + "\n")
        self.seen = len(self.out.getvalue())
        if "Press Enter" in prompt:
            return ""
        if not self.answers:
            raise AssertionError(f"nothing left to answer {prompt!r}:\n{shown[-2000:]}")
        answer = self.answers.pop(0)
        if isinstance(answer, tuple):
            found = re.search(rf"^\W*(\d+)\) {re.escape(answer[1])}", shown, re.M)
            if not found:
                raise AssertionError(f"no row {answer[1]!r} in:\n{shown[-2000:]}")
            return found[1]
        return answer

    def run(self, function, *args, **kwargs):
        with (
            mock.patch.object(menu, "_USE_CURSES", False),
            mock.patch("builtins.input", self),
            contextlib.redirect_stdout(self.out),
            contextlib.redirect_stderr(self.out),
        ):
            function(*args, **kwargs)
        if self.answers:
            raise AssertionError(f"unused answers: {self.answers}")
        return self.out.getvalue()


def pick(label):
    return ("pick", label)
