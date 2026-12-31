"""Tests for the book card's terminal cover (#362, #554): the cover setting
parses and refuses, the adapter converts or falls back quietly, and
placement only ever happens through vir_tui.graphics' own gates. The real
command runs in a pseudo-terminal; nothing here draws an image."""

import contextlib
import fcntl
import io
import os
import pty
import re
import select
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from pathlib import Path
from unittest import mock

from _fixtures import build_library
from PIL import Image

from cquarry_cli.modes import card
from cquarry_cli.modes.card import (
    CardError,
    _cover_png_bytes,
    choose_fields,
    read_settings,
)


class TestCoverSetting(unittest.TestCase):
    def test_defaults_to_auto_and_accepts_off(self):
        self.assertEqual(read_settings({}).cover, "auto")
        self.assertEqual(read_settings({"book_card": {"cover": "off"}}).cover, "off")
        self.assertEqual(read_settings({"book_card": {"cover": "auto"}}).cover, "auto")

    def test_unknown_cover_value_is_refused(self):
        with self.assertRaises(CardError) as caught:
            read_settings({"book_card": {"cover": "beside"}})
        self.assertIn('cover must be "auto" or "off"', str(caught.exception))

    def test_choose_fields_preserves_the_cover_choice(self):
        settings = read_settings({"book_card": {"cover": "off"}})
        self.assertEqual(choose_fields(settings, "publisher").cover, "off")


class TestCoverAdapter(unittest.TestCase):
    def setUp(self):
        self.cover = Path(self.enterContext(tempfile.TemporaryDirectory()), "cover.jpg")

    def prepare(self, size, format="JPEG", mode="RGB"):
        Image.new(mode, size).save(self.cover, format=format)
        return _cover_png_bytes(self.cover)

    def test_without_pillow_there_is_no_cover(self):
        self.cover.write_bytes(b"fake jpeg bytes")
        with mock.patch.dict(sys.modules, {"PIL": None}):
            self.assertIsNone(_cover_png_bytes(self.cover))

    def test_covers_become_png_at_the_reviewed_size(self):
        for format, mode in (
            *(("JPEG", "RGB"), ("JPEG", "CMYK"), ("JPEG", "L"), ("PNG", "RGBA")),
            *(("PNG", "P"), ("WEBP", "RGB"), ("GIF", "P")),
        ):
            with self.subTest(format=format, mode=mode):
                payload, columns, rows = self.prepare((600, 900), format, mode)
                # 26 columns at 2:3 is 20 rows, because a cell is about twice
                # as tall as it is wide.
                self.assertEqual((columns, rows), (26, 20))
                with Image.open(io.BytesIO(payload)) as image:
                    self.assertEqual((image.format, image.size), ("PNG", (600, 900)))

    def test_a_large_cover_is_scaled_down_and_keeps_its_place(self):
        noise = Image.effect_noise((2400, 3600), 90).convert("RGB")
        noise.save(self.cover, format="JPEG")
        payload, columns, rows = _cover_png_bytes(self.cover)
        self.assertEqual((columns, rows), (26, 20))
        self.assertLess(len(payload), 8 * 1024 * 1024)
        with Image.open(io.BytesIO(payload)) as image:
            self.assertLessEqual(image.size[0], 800)

    def test_odd_shapes_stay_in_bounds(self):
        for size in ((1, 1), (10, 5000), (5000, 10), (3, 900)):
            with self.subTest(size=size):
                _payload, columns, rows = self.prepare(size, "PNG")
                self.assertTrue(1 <= columns <= 26 and 1 <= rows <= 60)

    def test_an_enormous_image_is_refused_before_decoding(self):
        self.prepare((60, 90), "PNG")
        with (
            mock.patch.object(card, "_MAX_COVER_PIXELS", 60 * 90 - 1),
            mock.patch.object(Image.Image, "convert", side_effect=AssertionError),
        ):
            self.assertIsNone(_cover_png_bytes(self.cover))
        # Pillow's own size warning must not reach the terminal.
        errors = io.StringIO()
        with (
            mock.patch.object(Image, "MAX_IMAGE_PIXELS", 60 * 90 - 1),
            contextlib.redirect_stderr(errors),
        ):
            self.assertIsNotNone(_cover_png_bytes(self.cover))
        self.assertEqual(errors.getvalue(), "")

    def test_bad_files(self):
        self.cover.write_bytes(b"not an image at all")
        self.assertIsNone(_cover_png_bytes(self.cover))
        self.prepare((600, 900))
        self.cover.write_bytes(self.cover.read_bytes()[:400])
        self.assertIsNone(_cover_png_bytes(self.cover))
        # Pillow would hand this one to Ghostscript.
        self.cover.write_bytes(b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 9 9\n")
        self.assertIsNone(_cover_png_bytes(self.cover))
        # A directory where a cover should be.
        self.assertIsNone(_cover_png_bytes(self.cover.parent))


class TestInATerminal(unittest.TestCase):
    """The real command, with stdout on a pseudo-terminal."""

    GRAPHICS = "\x1b_G"
    CELL = "\U0010eeee"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = self.root / "library" / "Ann" / "One (1)"
        folder.mkdir(parents=True)
        self.db = self.root / "library" / "metadata.db"
        self.cover = folder / "cover.jpg"
        book = {"book_id": 1, "title": "One", "path": "Ann/One (1)", "has_cover": 1}
        build_library(str(self.db), [book])
        Image.new("RGB", (600, 900), (120, 40, 40)).save(self.cover)

    def environment(self, extra):
        # Nothing from the shell or the CI service decides the result.
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.root),
            "PYTHONPATH": str(Path(card.__file__).parents[2]),
            "PYTHONDONTWRITEBYTECODE": "1",
            "TERM": "xterm-kitty",
            "LANG": "C.UTF-8",
        }
        env.update(extra)
        return {name: value for name, value in env.items() if value is not None}

    def show(self, *args, columns=120, **env):
        command = [sys.executable, "-m", "cquarry_cli", "--db", str(self.db)]
        main, side = pty.openpty()
        try:
            size = struct.pack("HHHH", 50, columns, 0, 0)
            fcntl.ioctl(side, termios.TIOCSWINSZ, size)
            process = subprocess.Popen(
                [*command, "--show-card", "1", *args],
                stdin=side,
                stdout=side,
                stderr=subprocess.PIPE,
                env=self.environment(env),
            )
            os.close(side)
            shown = b""
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if not select.select([main], [], [], 1)[0]:
                    continue
                try:
                    data = os.read(main, 65536)
                except OSError:
                    break
                if not data:
                    break
                shown += data
            errors = process.communicate(timeout=30)[1].decode(errors="replace")
        finally:
            os.close(main)
        self.assertEqual(process.returncode, 0, errors)
        return shown.decode(errors="replace").replace("\r\n", "\n"), errors

    def test_known_terminals_show_the_cover_with_nothing_set(self):
        for term in ("xterm-kitty", "xterm-ghostty"):
            with self.subTest(term=term):
                shown, errors = self.show(TERM=term)
                self.assertEqual(errors, "")
                self.assertEqual(shown.count(f"{self.GRAPHICS}a=T,U=1,"), 1)
                rows = [line for line in shown.split("\n") if self.CELL in line]
                self.assertEqual(len(rows), 20)
                self.assertEqual({row.count(self.CELL) for row in rows}, {26})

    def test_every_other_place_gets_the_plain_card(self):
        plain, errors = self.show(VIR_TUI_IMAGES="0")
        self.assertIn("One", plain)
        self.assertEqual(errors, "")
        cases = {
            "unknown terminal": {"TERM": "xterm-256color"},
            "tmux": {"TMUX": "/tmp/tmux-1/default,1,0"},
            "ssh": {"SSH_CONNECTION": "192.0.2.1 1 192.0.2.2 22"},
            "ci": {"CI": "true"},
            "a value that isn't one": {"VIR_TUI_IMAGES": "maybe"},
        }
        for name, env in cases.items():
            with self.subTest(name):
                shown, errors = self.show(**env)
                self.assertEqual(shown, plain)
                self.assertIn("note: cover not rendered", errors)

    def test_one_line_says_why(self):
        self.assertIn("VIR_TUI_IMAGES=1 shows", self.show(TERM="xterm-256color")[1])
        self.assertIn("must be 1", self.show(VIR_TUI_IMAGES="maybe")[1])
        shown, errors = self.show(PYTHONIOENCODING="latin-1")
        self.assertNotIn(self.GRAPHICS, shown)
        self.assertIn("text encoding", errors)
        self.cover.write_bytes(b"junk")
        shown, errors = self.show()
        self.assertNotIn(self.GRAPHICS, shown)
        self.assertRegex(errors, r"^note: cover not rendered: .*too large\n$")

    def test_asking_for_it_works_in_any_terminal(self):
        shown, errors = self.show(TERM="xterm-256color", VIR_TUI_IMAGES="1")
        self.assertIn(self.GRAPHICS, shown)
        self.assertEqual(errors, "")

    def test_off_and_too_narrow_are_silent(self):
        shown, errors = self.show(columns=90)
        self.assertNotIn(self.GRAPHICS, shown)
        self.assertEqual(errors, "")
        settings = self.root / ".config" / "cquarry" / "config.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text('{"book_card": {"cover": "off"}}')
        shown, errors = self.show(VIR_TUI_IMAGES="1")
        self.assertNotIn(self.GRAPHICS, shown)
        self.assertEqual(errors, "")

    def test_files_and_pipes_never_get_image_bytes(self):
        target = self.root / "card.txt"
        shown, _errors = self.show("--output", str(target), VIR_TUI_IMAGES="1")
        saved = target.read_text(encoding="utf-8")
        piped = subprocess.run(
            [sys.executable, "-m", "cquarry_cli", "--db", str(self.db)]
            + ["--show-card", "1"],
            capture_output=True,
            text=True,
            errors="replace",
            env=self.environment({"VIR_TUI_IMAGES": "1"}),
            timeout=60,
        )
        for text in (shown, saved, piped.stdout, piped.stderr):
            self.assertIsNone(re.search(f"{self.GRAPHICS}|{self.CELL}", text))
        self.assertIn("One", saved)
        self.assertIn("One", piped.stdout)


if __name__ == "__main__":
    unittest.main()
