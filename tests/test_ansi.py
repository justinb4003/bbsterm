"""Tests for CP437 translation and IBM VGA 24-bit RGB SGR filtering."""

import unittest

from bbsterm.ansi import AnsiVgaFilter, CP437_TO_UTF8


class TestAnsiVgaFilter(unittest.TestCase):
    def test_cp437_high_and_low_glyphs(self):
        f = AnsiVgaFilter(cp437=True, vga_colors=True)
        # 0xDB = █, 0xFE = ■, 0x03 = ♥, 0x0E = ♫ (never leaks raw SO), 0x00 stripped
        out = f.feed(b"\xdb\xfe\x03\x0e\x00")
        self.assertEqual(out, "█■♥♫".encode("utf-8"))

    def test_dos_form_feed_clears_screen(self):
        self.assertEqual(CP437_TO_UTF8[0x0C], b"\x1b[2J\x1b[H")

    def test_vga_colors_brown_vs_bright_yellow(self):
        f = AnsiVgaFilter(cp437=True, vga_colors=True)
        out = f.feed(b"\x1b[33mBrown\x1b[1mYellow\x1b[0mReset")
        self.assertIn(b"\x1b[0;38;2;170;85;0;48;2;0;0;0mBrown", out)
        self.assertIn(b"\x1b[0;38;2;255;255;85;48;2;0;0;0mYellow", out)
        self.assertIn(b"\x1b[0;38;2;170;170;170;48;2;0;0;0mReset", out)

    def test_vga_dark_gray_and_bright_white_on_red(self):
        f = AnsiVgaFilter()
        out = f.feed(b"\x1b[0;1;37;41mKFC\x1b[0m\x1b[1;30mFooter")
        self.assertIn(b"38;2;255;255;255;48;2;170;0;0mKFC", out)
        self.assertIn(b"38;2;85;85;85;48;2;0;0;0mFooter", out)

    def test_streaming_byte_by_byte_matches_whole_chunk(self):
        sample = b"\x1b[2J\x1b[H\x1b[0;1;37;41m\xdb\x1b[33mX\x1b[0m\x1b[1;30mY"
        whole = AnsiVgaFilter().feed(sample)
        f_stream = AnsiVgaFilter()
        streamed = b"".join(f_stream.feed(bytes([b])) for b in sample)
        self.assertEqual(whole, streamed)

    def test_ice_colors_vs_blink(self):
        f_blink = AnsiVgaFilter(ice_colors=False)
        out_blink = f_blink.feed(b"\x1b[5;41mA")
        self.assertIn(b"\x1b[0;5;38;2;170;170;170;48;2;170;0;0mA", out_blink)

        f_ice = AnsiVgaFilter(ice_colors=True)
        out_ice = f_ice.feed(b"\x1b[5;41mA")
        self.assertIn(b"\x1b[0;38;2;170;170;170;48;2;255;85;85mA", out_ice)

    def test_reverse_and_conceal(self):
        f = AnsiVgaFilter()
        out_rev = f.feed(b"\x1b[32;44;7mR")
        self.assertIn(b"38;2;0;0;170;48;2;0;170;0mR", out_rev)
        out_con = f.feed(b"\x1b[0;37;41;8mH")
        self.assertIn(b"38;2;170;0;0;48;2;170;0;0mH", out_con)

    def test_custom_truecolor_passthrough(self):
        f = AnsiVgaFilter()
        out = f.feed(b"\x1b[38;2;12;34;56mHi")
        self.assertIn(b"38;2;12;34;56;48;2;0;0;0mHi", out)

    def test_non_sgr_csi_preserved(self):
        f = AnsiVgaFilter()
        self.assertEqual(f.feed(b"\x1b[10;20H\x1b[6n"), b"\x1b[10;20H\x1b[6n")

    def test_no_vga_mode_passes_sgr_through(self):
        f = AnsiVgaFilter(cp437=True, vga_colors=False)
        self.assertEqual(f.feed(b"\x1b[1;33mHi"), b"\x1b[1;33mHi")


if __name__ == "__main__":
    unittest.main()
