# bbsterm

A minimal, zero-dependency, **terminal-native** BBS Telnet client for Linux and macOS, with built-in **QModem** and **Telemate** classic DOS scripting support.

Runs directly inside your existing terminal (WezTerm, Ghostty, Kitty, Alacritty, tmux, SSH, etc.)—no external GUI window—while translating CP437 art and authentic IBM PC CGA/VGA 16-color ANSI-BBS graphics into 24-bit Truecolor RGB so your terminal's color scheme doesn't warp BBS art.

## Features

- **In-terminal native:** No SDL/X11 window; works over SSH and inside `tmux`.
- **Authentic IBM CGA/VGA 24-bit RGB palette:** Overrides modern terminal themes (Cyberpunk, Solarized, Catppuccin, etc.) with exact DOS colors—including true `#000000` black backgrounds, `#AA5500` DOS brown vs `#FFFF55` bright yellow, `#555555` dark gray, and proper DOS `1m` intensity without fattening box-drawing glyphs. Restores your terminal theme cleanly on exit.
- **Full CP437 ↔ UTF-8 translation:** Converts high bytes (`0x80–0xFF`) and printable DOS low glyphs (`☺☻♥♦♣♠►◄…`), handles DOS form-feed (`0x0C`) screen clears, and prevents `0x0E` (SO) from corrupting VT100 terminal charsets.
- **BBS-grade Telnet negotiation:** Proactively negotiates `BINARY`, `ECHO`, `SGA`, `NAWS` (with live `SIGWINCH` window resize updates), and `TTYPE` (`ANSI-BBS` / `ANSI` / `XTERM`) so BBSes like MajorBBS/MBBSEmu, Synchronet, and Mystic operate in true character mode without double-echo.
- **Classic DOS BBS Scripting (QModem & Telemate):**
  - Run **QModem 4.5x / QmodemPro DOS (`.SCR`)** and **Telemate 4.21 TMScript (`.SCR` / `.TMS`)** scripts directly from source without compiling, with automatic dialect detection.
  - Built-in CLI static checker / compiler (`--check-script` / `--compile`, including `--strict` mirroring Telemate's `TMS /d`).
  - Interactive script launcher & abort hotkeys (`Alt-F`, `Alt-S`, `Ctrl-]` → `s`/`a`).
  - Cooperative non-blocking execution with ANSI-aware `WAITFOR` / `WHEN` prompt matching.
- **Backspace fix:** Remaps modern terminal `0x7F` (DEL) to `0x08` (BS) by default so Backspace works cleanly on DOS/MajorBBS systems.
- **Bookmarks & inline escape menu:** Save BBSes (with optional linked auto-login scripts) in `~/.config/bbs/bookmarks.json` (`$XDG_CONFIG_HOME/bbs/bookmarks.json`).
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

# Save and use bookmarks (optionally with an auto-run script)
bbs --add mybbs bbs.example.com 4003
bbs --add mybbs bbs.example.com 4003 --script login.scr
bbs --default mybbs
bbs --list
bbs                # connects to your default bookmark
bbs mybbs          # connects to a named bookmark
bbs --remove mybbs
```

## Scripting (QModem & Telemate)

Full language specifications and command references verified against primary DOS manuals and sources:

- **[QModem `.SCR` Scripting Reference](docs/qmodem-scripting.md)** — QModem 4.5x / QmodemPro DOS (`.SCR`: `WAITFOR`, `SEND`, `WHEN`, `TIMEOUT`, `IF`, `GOTO`, `GOSUB`, `STRING`, `ASSIGN`, `GET*`, `BOX`, `OPENFILE`, etc.)
- **[Telemate TMScript Reference](docs/telemate-scripting.md)** — Telemate 4.21 (`.SCR` / `TMS.EXE`: `PROCEDURE`/`ENDPROC`, `IF`/`ELSEIF`/`ENDIF`, `SWITCH`/`CASE`, `WHILE`, `REPEAT`/`UNTIL`, `WAITFOR`, `PUT`, `WHEN`, `WHENIDLE`, `SET`/`QUERY`, `#include`, etc.)

### Running & Checking Scripts

```bash
# Run a script automatically on connect (dialect auto-detected)
bbs mybbs --script login.scr
bbs mybbs --script login.scr --script-arg MyHandle --script-password secret

# Standalone script that calls DIAL itself
bbs --script dial_and_login.scr

# Compile / error-check a script from the command line (no connection needed)
bbs --check-script login.scr
bbs --compile --strict login.scr         # Telemate TMS /d mode / QModem strict mode
bbs --check-script --script-lang qmodem myscript.scr

# List discovered scripts (~/.config/bbs/scripts and current directory)
bbs --list-scripts
```

### Script Hotkeys

- **`Alt-F`** (QModem classic) — Open the in-terminal script launcher menu
- **`Alt-S`** (Telemate classic) — Open the script launcher menu, or **abort** a currently running script without disconnecting
- **`Ctrl-]` → `s`** — Open the script launcher menu (works even if your terminal intercepts `Alt` keys)
- **`Ctrl-]` → `a`** — Abort a currently running script

Inside the script launcher menu you can enter a numbered script, type a path with optional arguments (e.g. `login.scr MyHandle`), or run `check <file>` inline.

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
| `-s`, `--script FILE` | Run a QModem or Telemate script on connect (or standalone if no target) |
| `--no-script` | Skip a bookmark's linked auto-run script |
| `--script-lang {auto,qmodem,telemate}` | Force script dialect instead of auto-detecting |
| `--script-arg ARG` | Positional argument for QModem `$0`–`$9` (repeatable) |
| `--script-dir DIR` | Script & `#include` search directory (default: `~/.config/bbs/scripts`) |
| `--script-password SECRET` | Password exposed to `$PASSWORD` / `^&` / `QUERY Password` (or env `BBSTERM_PASSWORD`) |
| `--check-script`, `--compile FILE` | Statically compile / error-check a script and exit |
| `--strict` | Strict static checking (`TMS /d` undeclared vars; QModem warnings as errors) |
| `--list-scripts` | List discovered scripts and their detected dialects |
| `--allow-shell` | Opt-in to allow `DOS` / `BIGDOS` shell commands in scripts (disabled by default) |
| `--no-alt-keys` | Pass `Alt-F` / `Alt-S` straight through to the remote BBS |

### In-Session Menu (`Ctrl-]`)

Press **`Ctrl-]`** during a session for a compact inline menu:

- `q` — Disconnect cleanly and restore terminal state
- `]` — Send a literal `Ctrl-]` to the remote BBS
- `s` — Open the script launcher menu (when idle)
- `a` — Abort the currently running script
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
PYTHONPATH=src python3 -m unittest discover -s tests -v
uv tool install --editable .
```

## License

MIT — see [LICENSE](LICENSE).
