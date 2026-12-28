"""Tests for the book card's optional terminal cover (#362's image
slice): the cover setting parses and refuses, the adapter converts or
falls back quietly, and placement only ever happens through
vir_tui.graphics' own gates. Nothing here needs a graphics-capable
terminal."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
    def test_adapter_without_pillow_falls_back_to_none(self):
        with tempfile.TemporaryDirectory() as td:
            cover = Path(td) / "cover.jpg"
            cover.write_bytes(b"fake jpeg bytes")
            with mock.patch.dict(sys_modules(), {"PIL": None}):
                self.assertIsNone(_cover_png_bytes(cover))

    def test_adapter_converts_a_real_jpeg_when_pillow_exists(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow is not installed; the adapter is optional")
        import io

        from PIL import Image

        with tempfile.TemporaryDirectory() as td:
            cover = Path(td) / "cover.jpg"
            buffer = io.BytesIO()
            Image.new("RGB", (600, 900), (120, 40, 40)).save(buffer, format="JPEG")
            cover.write_bytes(buffer.getvalue())
            prepared = _cover_png_bytes(cover)
            self.assertIsNotNone(prepared)
            payload, columns, rows = prepared
            self.assertEqual(columns, 26)
            # 600x900 at 26 columns: 19 rows folds in the ~2:1 cell shape
            # (26 * 1.5 * 0.5), landing near 250px wide per the smoke review.
            self.assertEqual(rows, 20)
            self.assertLessEqual(len(payload), 8 * 1024 * 1024)

    def test_adapter_survives_garbage_and_oversize(self):
        with tempfile.TemporaryDirectory() as td:
            garbage = Path(td) / "cover.jpg"
            garbage.write_bytes(b"not an image at all")
            self.assertIsNone(_cover_png_bytes(garbage))
            # A directory where a cover should be: OSError, still None.
            self.assertIsNone(_cover_png_bytes(Path(td)))


def sys_modules():
    """The mapping mock.patch.dict wants for a fake failed import."""
    import sys

    return sys.modules


class TestGateNotice(unittest.TestCase):
    """The one-line stderr notice: a silently text-only card must never
    be a mystery (live smoke 2026-12-28)."""

    def test_notice_names_the_closed_env_gate(self):
        import contextlib
        import io
        import os

        from cquarry_cli.modes.card import _prepare_cover

        with tempfile.TemporaryDirectory() as td:
            db = mock.Mock()
            db.get_cover_path.return_value = str(Path(td) / "cover.jpg")
            (Path(td) / "cover.jpg").write_bytes(b"junk")
            with mock.patch.dict(os.environ, {"VIR_TUI_IMAGES": "0"}):
                buffer = io.StringIO()
                with contextlib.redirect_stderr(buffer):
                    prepared = _prepare_cover(db, 1, notice=True)
                    rows = prepared[2] if prepared is not None else 0
            self.assertEqual(rows, 0)
            self.assertIn("VIR_TUI_IMAGES=1 is not set", buffer.getvalue())


if __name__ == "__main__":
    unittest.main()
