"""Tests for input encoding (Backspace fix, UTF-8 -> CP437, IAC escaping) and bookmarks."""

import codecs
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bbsterm.bookmarks import get_bookmarks_path, load_bookmarks, save_bookmarks
from bbsterm.cli import main
from bbsterm.client import encode_input_chunk


class TestInputEncoding(unittest.TestCase):
    def test_backspace_remapped_to_bs(self):
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        self.assertEqual(encode_input_chunk(b"a\x7fb", dec, True, True, False), b"a\x08b")
        self.assertEqual(encode_input_chunk(b"a\x7fb", dec, True, False, False), b"a\x7fb")

    def test_utf8_to_cp437_incremental(self):
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        # '█' in UTF-8 is E2 96 88 -> CP437 0xDB
        utf8_block = "█".encode("utf-8")
        out = b"".join(
            encode_input_chunk(bytes([b]), dec, True, True, False) for b in utf8_block
        )
        self.assertEqual(out, b"\xdb")

    def test_iac_escaped_unless_raw(self):
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        # CP437 0xFF is U+00A0 (NO-BREAK SPACE)
        nbsp = "\u00a0".encode("utf-8")
        self.assertEqual(encode_input_chunk(nbsp, dec, True, True, False), b"\xff\xff")
        dec2 = codecs.getincrementaldecoder("utf-8")("replace")
        self.assertEqual(encode_input_chunk(nbsp, dec2, True, True, True), b"\xff")


class TestBookmarks(unittest.TestCase):
    def test_xdg_config_home_and_cli_crud(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmpdir}):
                expected = Path(tmpdir) / "bbs" / "bookmarks.json"
                self.assertEqual(get_bookmarks_path(), expected)

                self.assertEqual(main(["--add", "alpha", "bbs.example.com", "2323"]), 0)
                self.assertEqual(main(["--add", "beta", "other.example.com:4003"]), 0)
                cfg = load_bookmarks()
                self.assertEqual(cfg["default"], "alpha")
                self.assertEqual(cfg["bookmarks"]["beta"]["port"], 4003)

                self.assertEqual(main(["--default", "beta"]), 0)
                self.assertEqual(load_bookmarks()["default"], "beta")

                self.assertEqual(main(["--remove", "beta"]), 0)
                cfg_after = load_bookmarks()
                self.assertNotIn("beta", cfg_after["bookmarks"])
                self.assertEqual(cfg_after["default"], "alpha")

                # Explicit save/load roundtrip
                save_bookmarks(cfg_after)
                self.assertEqual(load_bookmarks(), cfg_after)


if __name__ == "__main__":
    unittest.main()
