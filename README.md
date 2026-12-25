# bbsterm

A minimal, zero-dependency, **terminal-native** BBS Telnet client for Linux and macOS.

Runs directly inside your existing terminal (WezTerm, Ghostty, Kitty, Alacritty, tmux, SSH, etc.)—no external GUI window—while translating CP437 art and authentic IBM PC CGA/VGA 16-color ANSI-BBS graphics into 24-bit Truecolor RGB so your terminal's color scheme doesn't warp BBS art.

## Features

- **In-terminal native:** No SDL/X11 window; works over SSH and inside `tmux`.
- **Authentic IBM CGA/VGA 24-bit RGB palette:** Overrides modern terminal themes (Cyberpunk, Solarized, Catppuccin, etc.) with exact DOS colors—including true `#000000` black backgrounds, `#AA5500` DOS brown vs `#FFFF55` bright yellow, `#555555` dark gray, and proper DOS `1m` intensity without fattening box-drawing glyphs. Restores your terminal theme cleanly on exit.
- **Full CP437 ↔ UTF-8 translation:** Converts high bytes (`0x80–0xFF`) and printable DOS low glyphs (`☺☻♥♦♣♠►◄…`), handles DOS form-feed (`0x0C`) screen clears, and prevents `0x0E` (SO) from corrupting VT100 terminal charsets.
- **BBS-grade Telnet negotiation:** Proactively negotiates `BINARY`, `ECHO`, `SGA`, `NAWS` (with live `SIGWINCH` window resize updates), and `TTYPE` (`ANSI-BBS` / `ANSI` / `XTERM`) so BBSes like MajorBBS/MBBSEmu, Synchronet, and Mystic operate in true character mode without double-echo.
- **Backspace fix:** Remaps modern terminal `0x7F` (DEL) to `0x08` (BS) by default so Backspace works cleanly on DOS/MajorBBS systems.
- **Bookmarks & inline escape menu:** Save BBSes in `~/.config/bbs/bookmarks.json` (`$XDG_CONFIG_HOME/bbs/bookmarks.json`) and press `Ctrl-]` anytime to disconnect or toggle settings live.
- **Zero runtime dependencies:** Pure Python 3.10+ standard library.

## Install

Using [uv](https://docs.astral.sh/uv/) (recommended):

```bash
uv tool install git+https://github.com/justinb4003/bbsterm
```

Using `pipx`:

```bash
pipx install git+https://github.com/justinb4003/bbsterm
```

Using `pip`:

```bash
pip install git+https://github.com/justinb4003/bbsterm
```

Both `bbs` and `bbsterm` commands are installed.

## Usage

```bash
# Connect directly to any BBS
bbs bbs.example.com 23
bbs bbs.example.com:4003

# Save and use bookmarks
bbs --add mybbs bbs.example.com 4003
bbs --default mybbs
bbs --list
bbs                # connects to your default bookmark
bbs mybbs          # connects to a named bookmark
bbs --remove mybbs
```

### Options

| Flag | Description |
| --- | --- |
| `--utf8` | Pass UTF-8 straight through instead of CP437 translation |
| `--no-vga` | Use your terminal's own ANSI color scheme instead of IBM VGA RGB |
| `--ice` | Enable iCE colors (SGR `5` = bright background instead of blink) |
| `--no-bs-fix` | Send raw `0x7F` (DEL) on Backspace instead of `0x08` (BS) |
| `--raw` | Disable Telnet IAC negotiation (raw TCP) |
| `--size WxH` | Override NAWS window size sent to the server (e.g. `80x25`) |
| `--log FILE` | Capture raw session bytes to a file |

### In-Session Menu (`Ctrl-]`)

Press **`Ctrl-]`** during a session for a compact inline menu:

- `q` — Disconnect cleanly and restore terminal state
- `]` — Send a literal `Ctrl-]` to the remote BBS
- `e` — Toggle CP437 / UTF-8 encoding
- `v` — Toggle IBM VGA RGB / host terminal color theme
- `i` — Toggle iCE colors (bright background vs blink)
- `b` — Toggle Backspace (`0x08` BS vs `0x7F` DEL)
- `n` — Resend window size (NAWS)
- `Enter` — Resume session

## Development

```bash
git clone https://github.com/justinb4003/bbsterm.git
cd bbsterm
python3 -m unittest discover -s tests -v
uv tool install --editable .
```

## License

MIT — see [LICENSE](LICENSE).
