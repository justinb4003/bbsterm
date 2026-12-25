"""CP437 character translation and streaming IBM CGA/VGA 24-bit RGB SGR filter."""

from __future__ import annotations

# Authentic IBM PC CGA/EGA/VGA 16-color palette (indices 0-7 normal, 8-15 bright).
# Note: index 3 is authentic DOS brown (#AA5500), index 11 is bright yellow (#FFFF55).
VGA_PALETTE: tuple[tuple[int, int, int], ...] = (
    (0x00, 0x00, 0x00),  # 0: Black
    (0xAA, 0x00, 0x00),  # 1: Red
    (0x00, 0xAA, 0x00),  # 2: Green
    (0xAA, 0x55, 0x00),  # 3: Brown (DOS dark yellow)
    (0x00, 0x00, 0xAA),  # 4: Blue
    (0xAA, 0x00, 0xAA),  # 5: Magenta
    (0x00, 0xAA, 0xAA),  # 6: Cyan
    (0xAA, 0xAA, 0xAA),  # 7: Light Gray
    (0x55, 0x55, 0x55),  # 8: Dark Gray (Bright Black)
    (0xFF, 0x55, 0x55),  # 9: Bright Red
    (0x55, 0xFF, 0x55),  # 10: Bright Green
    (0xFF, 0xFF, 0x55),  # 11: Bright Yellow
    (0x55, 0x55, 0xFF),  # 12: Bright Blue
    (0xFF, 0x55, 0xFF),  # 13: Bright Magenta
    (0x55, 0xFF, 0xFF),  # 14: Bright Cyan
    (0xFF, 0xFF, 0xFF),  # 15: Bright White
)

# CP437 printable glyphs for low bytes that are NOT ANSI-BBS control codes.
# Keeps BEL(7), BS(8), TAB(9), LF(10), FF(12), CR(13), ESC(27) as controls
# and prevents 0x0E (SO) from switching modern terminals into DEC graphics mode.
CP437_LOW_GLYPHS: dict[int, str] = {
    0x01: "☺", 0x02: "☻", 0x03: "♥", 0x04: "♦", 0x05: "♣", 0x06: "♠",
    0x0B: "♂",
    0x0E: "♫", 0x0F: "☼", 0x10: "►", 0x11: "◄", 0x12: "↕", 0x13: "‼",
    0x14: "¶", 0x15: "§", 0x16: "▬", 0x17: "↨", 0x18: "↑", 0x19: "↓",
    0x1A: "→", 0x1C: "∟", 0x1D: "↔", 0x1E: "▲", 0x1F: "▼",
}


def _build_cp437_table() -> list[bytes]:
    table: list[bytes] = [b""] * 256
    for b in range(256):
        if b == 0x00:
            table[b] = b""  # Strip Telnet NUL (e.g., CR NUL)
        elif b == 0x0C:
            table[b] = b"\x1b[2J\x1b[H"  # DOS/ANSI-BBS form-feed clears screen
        elif b in CP437_LOW_GLYPHS:
            table[b] = CP437_LOW_GLYPHS[b].encode("utf-8")
        elif b < 0x80:
            table[b] = bytes((b,))
        else:
            table[b] = bytes((b,)).decode("cp437").encode("utf-8")
    return table


CP437_TO_UTF8: list[bytes] = _build_cp437_table()


class AnsiVgaFilter:
    """Streaming CP437 + IBM CGA/VGA 24-bit RGB SGR translator.

    Overrides the host terminal's color theme with authentic DOS 16-color VGA
    RGB values and proper DOS bold-brightens-color semantics while keeping all
    ANSI cursor/control sequences intact.
    """

    NORMAL = 0
    ESC = 1
    CSI = 2

    def __init__(
        self,
        cp437: bool = True,
        vga_colors: bool = True,
        ice_colors: bool = False,
    ) -> None:
        self.cp437 = cp437
        self.vga_colors = vga_colors
        self.ice_colors = ice_colors

        self.state = self.NORMAL
        self.csi_buf = bytearray()

        # Stateful DOS/VGA text attribute
        self.fg = 7
        self.bg = 0
        self.bold = False
        self.fg_hi = False
        self.bg_hi = False
        self.blink = False
        self.reverse = False
        self.conceal = False
        self.custom_fg: bytes | None = None
        self.custom_bg: bytes | None = None

    def reset_attrs(self) -> None:
        self.fg = 7
        self.bg = 0
        self.bold = False
        self.fg_hi = False
        self.bg_hi = False
        self.blink = False
        self.reverse = False
        self.conceal = False
        self.custom_fg = None
        self.custom_bg = None

    def render_current_sgr(self) -> bytes:
        """Emit 24-bit Truecolor SGR matching the current DOS VGA attribute."""
        if not self.vga_colors:
            return b""
        fg_idx = self.fg + (8 if (self.bold or self.fg_hi) else 0)
        bg_idx = self.bg + (8 if (self.bg_hi or (self.blink and self.ice_colors)) else 0)

        fg_part = self.custom_fg
        bg_part = self.custom_bg

        if self.reverse:
            fg_idx, bg_idx = bg_idx, fg_idx
            fg_part, bg_part = bg_part, fg_part

        if self.conceal:
            fg_idx = bg_idx
            fg_part = bg_part

        if fg_part is None:
            r, g, b = VGA_PALETTE[fg_idx]
            fg_part = f"38;2;{r};{g};{b}".encode("ascii")
        if bg_part is None:
            r, g, b = VGA_PALETTE[bg_idx]
            bg_part = f"48;2;{r};{g};{b}".encode("ascii")

        parts = [b"0"]
        if self.blink and not self.ice_colors:
            parts.append(b"5")
        parts.append(fg_part)
        parts.append(bg_part)
        return b"\x1b[" + b";".join(parts) + b"m"

    def _apply_sgr(self, param_bytes: bytes) -> bytes:
        if not param_bytes:
            self.reset_attrs()
            return self.render_current_sgr()

        if any(c not in b"0123456789;" for c in param_bytes):
            return b"\x1b[" + param_bytes + b"m"

        raw_params = [int(p) if p else 0 for p in param_bytes.split(b";")]
        i = 0
        n = len(raw_params)
        while i < n:
            p = raw_params[i]
            if p == 0:
                self.reset_attrs()
            elif p == 1:
                self.bold = True
            elif p == 2:
                self.bold = False
            elif p in (5, 6):
                self.blink = True
            elif p == 7:
                self.reverse = True
            elif p == 8:
                self.conceal = True
            elif p == 22:
                self.bold = False
                self.fg_hi = False
            elif p == 25:
                self.blink = False
            elif p == 27:
                self.reverse = False
            elif p == 28:
                self.conceal = False
            elif 30 <= p <= 37:
                self.fg = p - 30
                self.fg_hi = False
                self.custom_fg = None
            elif p == 39:
                self.fg = 7
                self.fg_hi = False
                self.custom_fg = None
            elif 40 <= p <= 47:
                self.bg = p - 40
                self.bg_hi = False
                self.custom_bg = None
            elif p == 49:
                self.bg = 0
                self.bg_hi = False
                self.custom_bg = None
            elif 90 <= p <= 97:
                self.fg = p - 90
                self.fg_hi = True
                self.custom_fg = None
            elif 100 <= p <= 107:
                self.bg = p - 100
                self.bg_hi = True
                self.custom_bg = None
            elif p in (38, 48) and i + 1 < n:
                mode = raw_params[i + 1]
                if mode == 5 and i + 2 < n:
                    code = f"{p};5;{raw_params[i + 2]}".encode("ascii")
                    if p == 38:
                        self.custom_fg = code
                    else:
                        self.custom_bg = code
                    i += 2
                elif mode == 2 and i + 4 < n:
                    r, g, b = raw_params[i + 2], raw_params[i + 3], raw_params[i + 4]
                    code = f"{p};2;{r};{g};{b}".encode("ascii")
                    if p == 38:
                        self.custom_fg = code
                    else:
                        self.custom_bg = code
                    i += 4
            i += 1

        return self.render_current_sgr()

    def _emit_data_byte(self, b: int, out: bytearray) -> None:
        if self.cp437:
            out.extend(CP437_TO_UTF8[b])
        else:
            out.append(b)

    def feed(self, data: bytes) -> bytes:
        out = bytearray()
        for b in data:
            st = self.state
            if st == self.NORMAL:
                if b == 0x1B:
                    self.state = self.ESC
                else:
                    self._emit_data_byte(b, out)
            elif st == self.ESC:
                if b == 0x5B:  # '['
                    self.csi_buf.clear()
                    self.state = self.CSI
                elif b == 0x1B:
                    out.append(0x1B)
                else:
                    out.append(0x1B)
                    out.append(b)
                    self.state = self.NORMAL
            elif st == self.CSI:
                if 0x20 <= b <= 0x3F and len(self.csi_buf) < 256:
                    self.csi_buf.append(b)
                elif 0x40 <= b <= 0x7E:
                    params = bytes(self.csi_buf)
                    self.csi_buf.clear()
                    self.state = self.NORMAL
                    if b == 0x6D and self.vga_colors:  # 'm' (SGR)
                        out.extend(self._apply_sgr(params))
                    else:
                        out.extend(b"\x1b[")
                        out.extend(params)
                        out.append(b)
                else:
                    out.extend(b"\x1b[")
                    out.extend(self.csi_buf)
                    self.csi_buf.clear()
                    self.state = self.NORMAL
                    if b == 0x1B:
                        self.state = self.ESC
                    else:
                        self._emit_data_byte(b, out)
        return bytes(out)
