"""Live terminal ScriptHost bridging bbsterm's socket, ANSI filter, and TTY."""

from __future__ import annotations

from collections import deque
from datetime import datetime
import fcntl
import os
from pathlib import Path
import socket
import struct
import subprocess
import termios
import time
import tty
from typing import Any, Callable

from ..ansi import AnsiVgaFilter
from ..bookmarks import load_bookmarks
from ..telnet import IAC, TelnetProcessor, escape_iac
from .base import ScriptHost, cga_attr_to_sgr

TELNET_BRK = 243


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


def _configure_keepalive(sock: socket.socket) -> None:
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        if hasattr(socket, "TCP_KEEPIDLE"):
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 60)
        if hasattr(socket, "TCP_KEEPINTVL"):
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 15)
        if hasattr(socket, "TCP_KEEPCNT"):
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 4)
    except OSError:
        pass


def _term_size(fd: int, override: tuple[int, int] | None = None) -> tuple[int, int]:
    if override is not None:
        return override
    try:
        packed = fcntl.ioctl(fd, termios.TIOCGWINSZ, b"\x00" * 8)
        rows, cols, _, _ = struct.unpack("HHHH", packed)
        if cols > 0 and rows > 0:
            return cols, rows
    except OSError:
        pass
    return 80, 25


class TerminalScriptHost(ScriptHost):
    """Concrete ScriptHost connected to a live bbsterm terminal session."""

    def __init__(
        self,
        stdin_fd: int,
        stdout_fd: int,
        ansi_filter: AnsiVgaFilter,
        sock: socket.socket | None = None,
        telnet: TelnetProcessor | None = None,
        raw_tcp: bool = False,
        bs_fix: bool = True,
        size_override: tuple[int, int] | None = None,
        log_fp: Any = None,
        conn_info: dict[str, Any] | None = None,
        allow_shell: bool = False,
        old_termios: list[Any] | None = None,
        is_tty: bool = True,
        on_socket_changed: Callable[[socket.socket | None, TelnetProcessor | None], None] | None = None,
    ) -> None:
        self.stdin_fd = stdin_fd
        self.stdout_fd = stdout_fd
        self.ansi_filter = ansi_filter
        self.sock = sock
        self.telnet = telnet
        self.raw_tcp = raw_tcp
        self.size_override = size_override
        self.log_fp = log_fp
        self._owns_log_fp = False
        self.logging_state = 1 if log_fp is not None else 0
        self.activity_log_fp: Any = None
        self.allow_shell = allow_shell
        self.old_termios = old_termios
        self.is_tty = is_tty
        self._on_socket_changed = on_socket_changed

        self.rx_queue: deque[int] = deque()
        self.kbd_queue: deque[int] = deque()
        self.keyboard_captured = False

        cols, rows = self.get_term_size()
        self.cursor_x = 1
        self.cursor_y = 1
        self.color_attr = 7
        self.window = (1, 1, cols, rows)
        self.screen_depth = 0

        self.options: dict[str, Any] = {
            "script_echo": True,
            "local_echo": False,
            "bs_fix": bs_fix,
            "eight_bit": True,
            "add_lf": False,
            "vga_colors": ansi_filter.vga_colors,
            "cp437": ansi_filter.cp437,
            "bell": True,
            "alt_keys": True,
        }

        self.conn_info: dict[str, Any] = {
            "board": "",
            "host": "",
            "port": 23,
            "number": "",
            "password": os.environ.get("BBSTERM_PASSWORD", ""),
            "memo": "",
            "script": "",
            "protocol": "",
            "speed": "TELNET",
            "com": "8-N-1",
            "notefile": "",
            "entry_index": 1 if sock is not None else 0,
            "total_calls": 1 if sock is not None else 0,
            "last_call": "",
            "script_dir": "",
            "download_dir": str(Path.cwd()),
            "upload_dir": str(Path.cwd()),
            "log_dir": str(Path.cwd()),
        }
        if conn_info:
            self.conn_info.update({k: v for k, v in conn_info.items() if v is not None})

        self.exit_requested: tuple[int, bool] | None = None

    # --- Clock ---
    def now(self) -> float:
        return time.monotonic()

    def wall_clock(self) -> datetime:
        return datetime.now()

    # --- Connection & Remote I/O ---
    def is_online(self) -> bool:
        return self.sock is not None

    def send_remote(self, data: bytes) -> None:
        if not data or self.sock is None:
            return
        wire = data if self.raw_tcp else escape_iac(data)
        try:
            self.sock.sendall(wire)
        except OSError:
            self._drop_socket()
            return
        if self.options.get("local_echo", False):
            rendered = self.ansi_filter.feed(data)
            if rendered:
                try:
                    _write_all(self.stdout_fd, rendered)
                except OSError:
                    pass

    def send_text(self, text: str) -> None:
        enc = "cp437" if self.ansi_filter.cp437 else "utf-8"
        self.send_remote(text.encode(enc, errors="replace"))

    def send_break(self) -> None:
        if self.sock is None or self.raw_tcp:
            return
        try:
            self.sock.sendall(bytes((IAC, TELNET_BRK)))
        except OSError:
            self._drop_socket()

    def _drop_socket(self) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
            self.telnet = None
            if self._on_socket_changed is not None:
                self._on_socket_changed(None, None)

    def _resolve_dial_target(self, target: str) -> tuple[str, int, dict[str, Any]]:
        cfg = load_bookmarks()
        bookmarks: dict[str, dict[str, Any]] = cfg.get("bookmarks", {})
        names = list(bookmarks.keys())
        cleaned = target.strip()

        # First token if space-separated dial list
        first_tok = cleaned.split()[0] if cleaned else ""

        # 1. Exact bookmark name (case-insensitive)
        for idx, name in enumerate(names, 1):
            if name.lower() == cleaned.lower() or name.lower() == first_tok.lower():
                entry = bookmarks[name]
                return (
                    entry["host"],
                    int(entry.get("port", 23)),
                    {
                        "board": name,
                        "password": entry.get("password", self.conn_info.get("password", "")),
                        "memo": entry.get("memo", ""),
                        "script": entry.get("script", ""),
                        "entry_index": idx,
                        "encoding": entry.get("encoding", "cp437"),
                    },
                )

        # 2. 1-based numeric bookmark index
        if first_tok.isdigit():
            idx = int(first_tok)
            if 1 <= idx <= len(names):
                name = names[idx - 1]
                entry = bookmarks[name]
                return (
                    entry["host"],
                    int(entry.get("port", 23)),
                    {
                        "board": name,
                        "password": entry.get("password", self.conn_info.get("password", "")),
                        "memo": entry.get("memo", ""),
                        "script": entry.get("script", ""),
                        "entry_index": idx,
                        "encoding": entry.get("encoding", "cp437"),
                    },
                )

        # 3. QModem Tag Multiple text search: T<substring>
        if len(first_tok) > 1 and first_tok[0] in ("T", "t"):
            needle = first_tok[1:].lower()
            for idx, name in enumerate(names, 1):
                entry = bookmarks[name]
                haystack = f"{name} {entry.get('host', '')} {entry.get('memo', '')}".lower()
                if needle in haystack:
                    return (
                        entry["host"],
                        int(entry.get("port", 23)),
                        {
                            "board": name,
                            "password": entry.get("password", self.conn_info.get("password", "")),
                            "memo": entry.get("memo", ""),
                            "script": entry.get("script", ""),
                            "entry_index": idx,
                            "encoding": entry.get("encoding", "cp437"),
                        },
                    )

        # 4. Direct host[:port]
        host = first_tok or cleaned
        port = 23
        if ":" in host:
            h, p = host.rsplit(":", 1)
            if p.isdigit():
                host, port = h, int(p)
        return host, port, {"board": host, "entry_index": 1}

    def dial(self, target: str) -> bool:
        target = target.strip()
        if not target:
            self.status_message("DIAL: empty target")
            return False

        host, port, meta = self._resolve_dial_target(target)
        if not host:
            self.status_message(f"DIAL: could not resolve '{target}'")
            return False

        if self.sock is not None:
            self._drop_socket()

        self.status_message(f"Dialing {host}:{port}...")
        try:
            sock = socket.create_connection((host, port), timeout=15)
        except OSError as exc:
            self.status_message(f"Dial failed ({host}:{port}): {exc}")
            return False

        sock.settimeout(None)
        _configure_keepalive(sock)

        telnet: TelnetProcessor | None = None
        if not self.raw_tcp:
            telnet = TelnetProcessor(sock, lambda: self.get_term_size())
            telnet.send_initial_negotiation()

        self.sock = sock
        self.telnet = telnet
        if meta.get("encoding") == "utf8":
            self.ansi_filter.cp437 = False
        elif meta.get("encoding") == "cp437":
            self.ansi_filter.cp437 = True

        self.conn_info["board"] = meta.get("board", host)
        self.conn_info["host"] = host
        self.conn_info["port"] = port
        self.conn_info["number"] = f"{host}:{port}"
        if meta.get("password"):
            self.conn_info["password"] = meta["password"]
        if meta.get("memo"):
            self.conn_info["memo"] = meta["memo"]
        if meta.get("script"):
            self.conn_info["script"] = meta["script"]
        self.conn_info["entry_index"] = meta.get("entry_index", 1)

        if self._on_socket_changed is not None:
            self._on_socket_changed(sock, telnet)

        self.status_message(f"Connected to {host}:{port}")
        return True

    def hangup(self) -> bool:
        self._drop_socket()
        self.status_message("Disconnected (HANGUP)")
        return True

    def flush_remote(self) -> None:
        self.rx_queue.clear()

    def flush_keyboard(self) -> None:
        self.kbd_queue.clear()

    def remote_in_count(self) -> int:
        return len(self.rx_queue)

    def remote_out_count(self) -> int:
        return 0

    def pop_remote_byte(self) -> int | None:
        return self.rx_queue.popleft() if self.rx_queue else None

    def pop_key_byte(self) -> int | None:
        return self.kbd_queue.popleft() if self.kbd_queue else None

    def has_key_waiting(self) -> bool:
        return bool(self.kbd_queue)

    def set_keyboard_capture(self, captured: bool) -> None:
        self.keyboard_captured = captured

    # --- Local Terminal Display ---
    def write_local(self, text: str) -> None:
        if not text:
            return
        display_text = text
        if self.is_tty and "\n" in display_text:
            display_text = display_text.replace("\r\n", "\n").replace("\n", "\r\n")
        enc = "cp437" if self.ansi_filter.cp437 else "utf-8"
        raw = display_text.encode(enc, errors="replace")
        rendered = self.ansi_filter.feed(raw)
        if rendered:
            try:
                _write_all(self.stdout_fd, rendered)
            except OSError:
                pass
        cols = max(1, self.window[2] - self.window[0] + 1)
        for ch in text:
            if ch == "\n":
                self.cursor_y += 1
                self.cursor_x = 1
            elif ch == "\r":
                self.cursor_x = 1
            elif ch == "\x08":
                self.cursor_x = max(1, self.cursor_x - 1)
            elif ord(ch) >= 0x20:
                self.cursor_x += 1
                if self.cursor_x > cols:
                    self.cursor_x = 1
                    self.cursor_y += 1

    def write_local_raw(self, data: bytes) -> None:
        if not data:
            return
        try:
            _write_all(self.stdout_fd, data)
        except OSError:
            pass

    def clear_screen(self) -> None:
        cols, rows = self.get_term_size()
        c1, r1, c2, r2 = self.window
        self.cursor_x = 1
        self.cursor_y = 1
        if (c1, r1, c2, r2) == (1, 1, cols, rows):
            sgr = cga_attr_to_sgr(
                self.color_attr,
                vga_colors=self.ansi_filter.vga_colors,
                ice_colors=self.ansi_filter.ice_colors,
            )
            self.write_local_raw(sgr + b"\x1b[2J\x1b[H")
        else:
            sgr = cga_attr_to_sgr(
                self.color_attr,
                vga_colors=self.ansi_filter.vga_colors,
                ice_colors=self.ansi_filter.ice_colors,
            )
            blank = " " * max(1, c2 - c1 + 1)
            out = bytearray(sgr)
            for row in range(r1, r2 + 1):
                out.extend(f"\x1b[{row};{c1}H{blank}".encode("ascii"))
            out.extend(f"\x1b[{r1};{c1}H".encode("ascii"))
            self.write_local_raw(bytes(out))

    def goto_xy(self, col_1based: int, row_1based: int) -> None:
        c1, r1, c2, r2 = self.window
        self.cursor_x = max(1, col_1based)
        self.cursor_y = max(1, row_1based)
        abs_col = min(c2, c1 + self.cursor_x - 1)
        abs_row = min(r2, r1 + self.cursor_y - 1)
        self.write_local_raw(f"\x1b[{abs_row};{abs_col}H".encode("ascii"))

    def get_cursor_xy(self) -> tuple[int, int]:
        return self.cursor_x, self.cursor_y

    def get_term_size(self) -> tuple[int, int]:
        return _term_size(self.stdout_fd, self.size_override)

    def set_color_attr(self, attr: int) -> None:
        self.color_attr = attr & 0xFF
        sgr = cga_attr_to_sgr(
            self.color_attr,
            vga_colors=self.ansi_filter.vga_colors,
            ice_colors=self.ansi_filter.ice_colors,
        )
        self.write_local_raw(sgr)

    def get_color_attr(self) -> int:
        return self.color_attr

    def set_window(self, c1: int, r1: int, c2: int, r2: int) -> None:
        cols, rows = self.get_term_size()
        c1 = max(1, min(c1, cols))
        r1 = max(1, min(r1, rows))
        c2 = max(c1, min(c2, cols))
        r2 = max(r1, min(r2, rows))
        self.window = (c1, r1, c2, r2)
        self.goto_xy(1, 1)

    def draw_box(self, c1: int, r1: int, c2: int, r2: int) -> None:
        width = max(2, c2 - c1 + 1)
        height = max(2, r2 - r1 + 1)
        sgr = cga_attr_to_sgr(
            self.color_attr,
            vga_colors=self.ansi_filter.vga_colors,
            ice_colors=self.ansi_filter.ice_colors,
        )
        top = "┌" + ("─" * (width - 2)) + "┐"
        mid = "│" + (" " * (width - 2)) + "│"
        bot = "└" + ("─" * (width - 2)) + "┘"
        out = bytearray(sgr)
        out.extend(f"\x1b[{r1};{c1}H".encode("ascii") + top.encode("utf-8"))
        for row in range(r1 + 1, r1 + height - 1):
            out.extend(f"\x1b[{row};{c1}H".encode("ascii") + mid.encode("utf-8"))
        out.extend(f"\x1b[{r1 + height - 1};{c1}H".encode("ascii") + bot.encode("utf-8"))
        self.write_local_raw(bytes(out))
        if width > 2 and height > 2:
            self.set_window(c1 + 1, r1 + 1, c2 - 1, r2 - 1)
        else:
            self.set_window(c1, r1, c2, r2)

    def at_write(self, col_1based: int, row_1based: int, attr: int, text: str) -> None:
        sgr = cga_attr_to_sgr(
            attr,
            vga_colors=self.ansi_filter.vga_colors,
            ice_colors=self.ansi_filter.ice_colors,
        )
        restore_sgr = cga_attr_to_sgr(
            self.color_attr,
            vga_colors=self.ansi_filter.vga_colors,
            ice_colors=self.ansi_filter.ice_colors,
        )
        c1, r1, _, _ = self.window
        abs_col = c1 + self.cursor_x - 1
        abs_row = r1 + self.cursor_y - 1
        out = bytearray()
        out.extend(f"\x1b[{row_1based};{col_1based}H".encode("ascii"))
        out.extend(sgr)
        out.extend(text.encode("utf-8", errors="replace"))
        out.extend(restore_sgr)
        out.extend(f"\x1b[{abs_row};{abs_col}H".encode("ascii"))
        self.write_local_raw(bytes(out))

    def push_screen(self) -> bool:
        if self.screen_depth >= 3:
            return False
        if self.screen_depth == 0:
            self.write_local_raw(b"\x1b[?1049h\x1b[H")
        self.screen_depth += 1
        return True

    def pop_screen(self) -> bool:
        if self.screen_depth <= 0:
            return False
        self.screen_depth -= 1
        if self.screen_depth == 0:
            self.write_local_raw(b"\x1b[?1049l")
            if self.ansi_filter.vga_colors:
                self.write_local_raw(self.ansi_filter.render_current_sgr())
        return True

    def beep(self, freq: int = 800, duration_ms: int = 150) -> None:
        if self.options.get("bell", True):
            self.write_local_raw(b"\x07")

    def status_message(self, msg: str) -> None:
        banner = (
            f"\r\n\x1b[0;38;2;85;255;255;48;2;0;0;170m[script]\x1b[0m {msg}\r\n"
        ).encode("utf-8", errors="replace")
        self.write_local_raw(banner)
        if self.ansi_filter.vga_colors:
            self.write_local_raw(self.ansi_filter.render_current_sgr())

    def alarm(self, msg: str = "") -> bool:
        self.beep()
        if msg:
            self.status_message(f"ALARM: {msg.replace(chr(10), ' | ')}")
        else:
            self.status_message("ALARM")
        return True

    # --- Logging, Capture & Session Options ---
    def open_capture(self, filename: str) -> bool:
        self.close_capture()
        try:
            self.log_fp = open(filename, "ab")
            self._owns_log_fp = True
            self.logging_state = 1
            return True
        except OSError as exc:
            self.status_message(f"Capture open failed ({filename}): {exc}")
            return False

    def close_capture(self) -> bool:
        if self.log_fp is not None:
            if self._owns_log_fp:
                try:
                    self.log_fp.close()
                except OSError:
                    pass
            self.log_fp = None
            self._owns_log_fp = False
        self.logging_state = 0
        return True

    def pause_capture(self) -> None:
        if self.logging_state == 1:
            self.logging_state = 2

    def resume_capture(self) -> None:
        if self.logging_state == 2:
            self.logging_state = 1

    def get_logging_state(self) -> int:
        return self.logging_state

    def write_capture_note(self, text: str) -> None:
        if self.log_fp is not None and self.logging_state == 1:
            try:
                self.log_fp.write((text + "\r\n").encode("utf-8", errors="replace"))
                self.log_fp.flush()
            except OSError:
                pass

    def open_activity_log(self, filename: str) -> bool:
        self.close_activity_log()
        try:
            self.activity_log_fp = open(filename, "a", encoding="utf-8")
            return True
        except OSError as exc:
            self.status_message(f"Activity log open failed ({filename}): {exc}")
            return False

    def close_activity_log(self) -> None:
        if self.activity_log_fp is not None:
            try:
                self.activity_log_fp.close()
            except OSError:
                pass
            self.activity_log_fp = None

    def stamp_activity_log(self, text: str) -> None:
        if self.activity_log_fp is not None:
            now = self.wall_clock()
            stamp = f"{now:%H:%M:%S}  {now:%m-%d-%y}  STAMP {text}\n"
            try:
                self.activity_log_fp.write(stamp)
                self.activity_log_fp.flush()
            except OSError:
                pass

    def set_option(self, name: str, value: Any) -> None:
        self.options[name] = value
        if name == "vga_colors":
            self.ansi_filter.vga_colors = bool(value)
        elif name == "cp437":
            self.ansi_filter.cp437 = bool(value)

    def get_option(self, name: str, default: Any = None) -> Any:
        if name == "vga_colors":
            return self.ansi_filter.vga_colors
        if name == "cp437":
            return self.ansi_filter.cp437
        return self.options.get(name, default)

    # --- Metadata & Control ---
    def get_connection_info(self) -> dict[str, Any]:
        return dict(self.conn_info)

    def run_shell(self, cmd: str) -> bool:
        if not self.allow_shell:
            self.status_message(
                f"Shell command blocked (pass --allow-shell to permit DOS commands): {cmd}"
            )
            return False
        if self.is_tty and self.old_termios is not None:
            termios.tcsetattr(self.stdin_fd, termios.TCSADRAIN, self.old_termios)
        try:
            res = subprocess.run(cmd, shell=True)
            return res.returncode == 0
        except OSError as exc:
            self.status_message(f"Shell command failed: {exc}")
            return False
        finally:
            if self.is_tty:
                tty.setraw(self.stdin_fd)
            if self.ansi_filter.vga_colors:
                self.write_local_raw(self.ansi_filter.render_current_sgr())

    def request_exit_app(self, code: int = 0, hangup: bool = True) -> None:
        self.exit_requested = (code, hangup)
        if hangup:
            self._drop_socket()

    def close_owned_logs(self) -> None:
        if self._owns_log_fp and self.log_fp is not None:
            try:
                self.log_fp.close()
            except OSError:
                pass
            self.log_fp = None
            self._owns_log_fp = False
        self.close_activity_log()
