"""Shared scripting runtime abstractions, diagnostics, and stream matching."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from ..ansi import VGA_PALETTE

# IBM CGA hardware color index (BGR: 0=Black,1=Blue,2=Green,3=Cyan,4=Red,5=Mag,6=Brown,7=Gray)
# mapped to ANSI SGR index (RGB: 0=Black,1=Red,2=Green,3=Brown,4=Blue,5=Mag,6=Cyan,7=Gray).
CGA_TO_ANSI: tuple[int, ...] = (0, 4, 2, 6, 1, 5, 3, 7)

TELEMATE_BINARY_MAGIC = b"TMScript 3.01\x1a"


def cga_attr_to_sgr(attr: int, vga_colors: bool = True, ice_colors: bool = False) -> bytes:
    """Convert an IBM DOS CGA/VGA 8-bit attribute (0-255) to an ANSI SGR sequence."""
    attr &= 0xFF
    fg_cga = attr & 0x0F
    bg_cga = (attr >> 4) & 0x07
    blink = bool(attr & 0x80)

    fg_ansi = CGA_TO_ANSI[fg_cga & 0x07] + (8 if (fg_cga & 0x08) else 0)
    bg_ansi = CGA_TO_ANSI[bg_cga] + (8 if (blink and ice_colors) else 0)

    if vga_colors:
        fr, fg, fb = VGA_PALETTE[fg_ansi]
        br, bg, bb = VGA_PALETTE[bg_ansi]
        parts = [b"0"]
        if blink and not ice_colors:
            parts.append(b"5")
        parts.append(f"38;2;{fr};{fg};{fb}".encode("ascii"))
        parts.append(f"48;2;{br};{bg};{bb}".encode("ascii"))
        return b"\x1b[" + b";".join(parts) + b"m"

    parts_16 = ["0"]
    if fg_cga & 0x08:
        parts_16.append("1")
    if blink:
        parts_16.append("5")
    parts_16.append(str(30 + CGA_TO_ANSI[fg_cga & 0x07]))
    parts_16.append(str(40 + CGA_TO_ANSI[bg_cga]))
    return ("\x1b[" + ";".join(parts_16) + "m").encode("ascii")


@dataclass(frozen=True)
class Diagnostic:
    """A single compiler/validator diagnostic message."""

    file: str
    line: int
    severity: Literal["error", "warning", "info"]
    message: str
    column: int | None = None
    code: str | None = None

    def format(self) -> str:
        loc = f"{self.file}:{self.line}"
        if self.column is not None:
            loc += f":{self.column}"
        code_part = f" [{self.code}]" if self.code else ""
        return f"{loc}: {self.severity}{code_part}: {self.message}"


@dataclass
class CheckResult:
    """Result of statically checking/compiling a script."""

    dialect: str
    path: str
    diagnostics: list[Diagnostic] = field(default_factory=list)
    compiled: Any = None

    @property
    def errors(self) -> list[Diagnostic]:
        return [d for d in self.diagnostics if d.severity == "error"]

    @property
    def warnings(self) -> list[Diagnostic]:
        return [d for d in self.diagnostics if d.severity == "warning"]

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0


@dataclass
class WaitRequest:
    """Cooperative wait instruction yielded by a ScriptRunner to the host loop."""

    kind: Literal["none", "remote", "key", "remote_or_key", "delay", "done"] = "none"
    deadline: float | None = None
    render_remote: bool = True
    forward_keys: bool = False
    capture_keys: bool = False


class StreamMatcher:
    """Rolling dual-stream matcher (raw bytes + ANSI-CSI-stripped text).

    Patterns containing ESC (0x1B) match against the raw stream so scripts
    explicitly matching ANSI codes continue to work; plain patterns match
    against both the ANSI-stripped stream (handling colored prompts like
    ``\\x1b[1;33mPass\\x1b[0mword:``) and the raw stream.
    """

    _NORMAL = 0
    _ESC = 1
    _CSI = 2

    def __init__(self, max_len: int = 512) -> None:
        self.max_len = max_len
        self.raw_buf = bytearray()
        self.clean_buf = bytearray()
        self._ansi_state = self._NORMAL
        self._csi_len = 0
        self.bytes_since_reset = 0
        self.clean_since_reset = 0

    def reset(self) -> None:
        """Reset match counters so only bytes arriving *after* this call match."""
        self.bytes_since_reset = 0
        self.clean_since_reset = 0

    def clear(self) -> None:
        """Clear both buffers and ANSI parser state completely."""
        self.raw_buf.clear()
        self.clean_buf.clear()
        self._ansi_state = self._NORMAL
        self._csi_len = 0
        self.bytes_since_reset = 0
        self.clean_since_reset = 0

    def feed_byte(self, b: int, mask_7bit: bool = False) -> None:
        if mask_7bit:
            b &= 0x7F
        self.raw_buf.append(b)
        if len(self.raw_buf) > self.max_len:
            del self.raw_buf[: len(self.raw_buf) - self.max_len]
        self.bytes_since_reset = min(self.bytes_since_reset + 1, self.max_len)

        st = self._ansi_state
        if st == self._NORMAL:
            if b == 0x1B:
                self._ansi_state = self._ESC
            elif b != 0x00:
                self._append_clean(b)
        elif st == self._ESC:
            if b == 0x5B:  # '['
                self._ansi_state = self._CSI
                self._csi_len = 0
            elif b == 0x1B:
                pass
            else:
                self._ansi_state = self._NORMAL
        elif st == self._CSI:
            if 0x20 <= b <= 0x3F and self._csi_len < 64:
                self._csi_len += 1
            elif 0x40 <= b <= 0x7E:
                self._ansi_state = self._NORMAL
            else:
                self._ansi_state = self._NORMAL
                if b == 0x1B:
                    self._ansi_state = self._ESC
                elif b != 0x00:
                    self._append_clean(b)

    def _append_clean(self, b: int) -> None:
        self.clean_buf.append(b)
        if len(self.clean_buf) > self.max_len:
            del self.clean_buf[: len(self.clean_buf) - self.max_len]
        self.clean_since_reset = min(self.clean_since_reset + 1, self.max_len)

    def matches_suffix(
        self,
        pattern: bytes,
        case_sensitive: bool = False,
        respect_reset: bool = True,
    ) -> bool:
        """Check whether the stream currently ends with ``pattern``."""
        if not pattern:
            return False
        plen = len(pattern)
        if b"\x1b" in pattern:
            avail = self.bytes_since_reset if respect_reset else len(self.raw_buf)
            if avail < plen or len(self.raw_buf) < plen:
                return False
            tail = bytes(self.raw_buf[-plen:])
            return tail == pattern if case_sensitive else tail.lower() == pattern.lower()

        # Check ANSI-stripped buffer first (handles ANSI color codes inside prompts)
        clean_avail = self.clean_since_reset if respect_reset else len(self.clean_buf)
        if clean_avail >= plen and len(self.clean_buf) >= plen:
            tail = bytes(self.clean_buf[-plen:])
            if tail == pattern if case_sensitive else tail.lower() == pattern.lower():
                return True

        # Fallback to raw buffer (e.g., if pattern contains NUL or raw bytes)
        raw_avail = self.bytes_since_reset if respect_reset else len(self.raw_buf)
        if raw_avail >= plen and len(self.raw_buf) >= plen:
            tail = bytes(self.raw_buf[-plen:])
            if tail == pattern if case_sensitive else tail.lower() == pattern.lower():
                return True
        return False


class ScriptHost(ABC):
    """Host environment interface provided by bbsterm to any script runner."""

    allow_shell: bool = False

    # --- Clock (injectable for deterministic tests) ---
    @abstractmethod
    def now(self) -> float: ...

    @abstractmethod
    def wall_clock(self) -> datetime: ...

    # --- Connection & Remote I/O ---
    @abstractmethod
    def is_online(self) -> bool: ...

    @abstractmethod
    def send_remote(self, data: bytes) -> None: ...

    @abstractmethod
    def send_text(self, text: str) -> None: ...

    @abstractmethod
    def send_break(self) -> None: ...

    @abstractmethod
    def dial(self, target: str) -> bool: ...

    @abstractmethod
    def hangup(self) -> bool: ...

    @abstractmethod
    def flush_remote(self) -> None: ...

    @abstractmethod
    def flush_keyboard(self) -> None: ...

    @abstractmethod
    def remote_in_count(self) -> int: ...

    @abstractmethod
    def remote_out_count(self) -> int: ...

    @abstractmethod
    def pop_remote_byte(self) -> int | None: ...

    @abstractmethod
    def pop_key_byte(self) -> int | None: ...

    @abstractmethod
    def has_key_waiting(self) -> bool: ...

    @abstractmethod
    def set_keyboard_capture(self, captured: bool) -> None: ...

    # --- Local Terminal Display ---
    @abstractmethod
    def write_local(self, text: str) -> None: ...

    @abstractmethod
    def write_local_raw(self, data: bytes) -> None: ...

    @abstractmethod
    def clear_screen(self) -> None: ...

    @abstractmethod
    def goto_xy(self, col_1based: int, row_1based: int) -> None: ...

    @abstractmethod
    def get_cursor_xy(self) -> tuple[int, int]: ...

    @abstractmethod
    def get_term_size(self) -> tuple[int, int]: ...

    @abstractmethod
    def set_color_attr(self, attr: int) -> None: ...

    @abstractmethod
    def get_color_attr(self) -> int: ...

    @abstractmethod
    def set_window(self, c1: int, r1: int, c2: int, r2: int) -> None: ...

    @abstractmethod
    def draw_box(self, c1: int, r1: int, c2: int, r2: int) -> None: ...

    @abstractmethod
    def at_write(self, col_1based: int, row_1based: int, attr: int, text: str) -> None: ...

    @abstractmethod
    def push_screen(self) -> bool: ...

    @abstractmethod
    def pop_screen(self) -> bool: ...

    @abstractmethod
    def beep(self, freq: int = 800, duration_ms: int = 150) -> None: ...

    @abstractmethod
    def status_message(self, msg: str) -> None: ...

    @abstractmethod
    def alarm(self, msg: str = "") -> bool: ...

    # --- Logging, Capture & Session Options ---
    @abstractmethod
    def open_capture(self, filename: str) -> bool: ...

    @abstractmethod
    def close_capture(self) -> bool: ...

    @abstractmethod
    def pause_capture(self) -> None: ...

    @abstractmethod
    def resume_capture(self) -> None: ...

    @abstractmethod
    def get_logging_state(self) -> int: ...

    @abstractmethod
    def write_capture_note(self, text: str) -> None: ...

    @abstractmethod
    def open_activity_log(self, filename: str) -> bool: ...

    @abstractmethod
    def close_activity_log(self) -> None: ...

    @abstractmethod
    def stamp_activity_log(self, text: str) -> None: ...

    @abstractmethod
    def set_option(self, name: str, value: Any) -> None: ...

    @abstractmethod
    def get_option(self, name: str, default: Any = None) -> Any: ...

    # --- Metadata & Control ---
    @abstractmethod
    def get_connection_info(self) -> dict[str, Any]: ...

    @abstractmethod
    def run_shell(self, cmd: str) -> bool: ...

    @abstractmethod
    def request_exit_app(self, code: int = 0, hangup: bool = True) -> None: ...


class ScriptRunner(ABC):
    """Cooperative script runner driven by bbsterm's select() loop."""

    dialect: str = ""
    script_path: str = ""
    finished: bool = False
    aborted: bool = False
    error_message: str | None = None
    current_wait: WaitRequest

    @abstractmethod
    def start(self) -> WaitRequest:
        """Initialize and execute until the first wait condition or completion."""

    @abstractmethod
    def on_remote_byte(self, b: int) -> WaitRequest:
        """Deliver one decoded incoming remote byte to the running script."""

    @abstractmethod
    def on_key_byte(self, b: int) -> WaitRequest:
        """Deliver one local keyboard byte to the running script."""

    @abstractmethod
    def on_tick(self, now: float) -> WaitRequest:
        """Advance timers (timeouts, delays, WAITUNTIL, WHENIDLE)."""

    @abstractmethod
    def on_disconnect(self) -> WaitRequest:
        """Notify the script that the remote connection dropped."""

    @abstractmethod
    def abort(self, reason: str = "Aborted by operator") -> None:
        """Cleanly abort execution and release script-owned resources."""

    def cleanup(self) -> None:
        """Release files, screen stacks, keyboard capture, etc."""


class FakeScriptHost(ScriptHost):
    """Deterministic in-memory ScriptHost for unit and integration tests."""

    def __init__(
        self,
        online: bool = True,
        term_size: tuple[int, int] = (80, 25),
        conn_info: dict[str, Any] | None = None,
        allow_shell: bool = False,
        start_time: float = 1000.0,
        wall_time: datetime | None = None,
    ) -> None:
        self.online = online
        self.term_size = term_size
        self.allow_shell = allow_shell
        self._now = start_time
        self._wall = wall_time or datetime(1996, 2, 6, 14, 30, 5)
        self.conn_info: dict[str, Any] = {
            "board": "Test BBS",
            "host": "bbs.example.org",
            "port": 23,
            "number": "bbs.example.org:23",
            "password": "secret",
            "memo": "test-memo",
            "script": "",
            "protocol": "",
            "speed": "TELNET",
            "com": "8-N-1",
            "notefile": "",
            "entry_index": 1,
            "total_calls": 5,
            "last_call": " 2-05-96",
            "script_dir": "",
            "download_dir": "",
            "upload_dir": "",
            "log_dir": "",
        }
        if conn_info:
            self.conn_info.update(conn_info)

        self.sent_remote = bytearray()
        self.local_output: list[str] = []
        self.local_raw = bytearray()
        self.status_messages: list[str] = []
        self.rx_queue: deque[int] = deque()
        self.kbd_queue: deque[int] = deque()
        self.keyboard_captured = False
        self.cursor_x = 1
        self.cursor_y = 1
        self.color_attr = 7
        self.window = (1, 1, term_size[0], term_size[1])
        self.screen_depth = 0
        self.beeps: list[tuple[int, int]] = []
        self.alarms: list[str] = []
        self.alarm_result = True
        self.breaks = 0
        self.dialed: list[str] = []
        self.dial_result = True
        self.hangups = 0
        self.capture_file: str | None = None
        self.capture_data: list[str] = []
        self.logging_state = 0
        self.activity_log_file: str | None = None
        self.activity_log_entries: list[str] = []
        self.options: dict[str, Any] = {
            "script_echo": True,
            "local_echo": False,
            "bs_fix": True,
            "eight_bit": True,
            "add_lf": False,
            "vga_colors": True,
            "cp437": True,
            "bell": True,
        }
        self.shell_commands: list[str] = []
        self.exit_requested: tuple[int, bool] | None = None

    def advance_time(self, seconds: float) -> float:
        self._now += seconds
        return self._now

    def now(self) -> float:
        return self._now

    def wall_clock(self) -> datetime:
        return self._wall

    def is_online(self) -> bool:
        return self.online

    def send_remote(self, data: bytes) -> None:
        self.sent_remote.extend(data)

    def send_text(self, text: str) -> None:
        enc = "cp437" if self.options.get("cp437", True) else "utf-8"
        self.send_remote(text.encode(enc, errors="replace"))

    def send_break(self) -> None:
        self.breaks += 1

    def dial(self, target: str) -> bool:
        self.dialed.append(target)
        if self.dial_result:
            self.online = True
            self.conn_info["board"] = target
            self.conn_info["number"] = target
            return True
        return False

    def hangup(self) -> bool:
        self.hangups += 1
        self.online = False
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

    def write_local(self, text: str) -> None:
        self.local_output.append(text)
        for ch in text:
            if ch == "\n":
                self.cursor_y += 1
                self.cursor_x = 1
            elif ch == "\r":
                self.cursor_x = 1
            else:
                self.cursor_x += 1

    def write_local_raw(self, data: bytes) -> None:
        self.local_raw.extend(data)

    def clear_screen(self) -> None:
        self.cursor_x = 1
        self.cursor_y = 1
        self.local_raw.extend(b"\x1b[2J\x1b[H")

    def goto_xy(self, col_1based: int, row_1based: int) -> None:
        self.cursor_x = max(1, col_1based)
        self.cursor_y = max(1, row_1based)

    def get_cursor_xy(self) -> tuple[int, int]:
        return self.cursor_x, self.cursor_y

    def get_term_size(self) -> tuple[int, int]:
        return self.term_size

    def set_color_attr(self, attr: int) -> None:
        self.color_attr = attr & 0xFF

    def get_color_attr(self) -> int:
        return self.color_attr

    def set_window(self, c1: int, r1: int, c2: int, r2: int) -> None:
        self.window = (c1, r1, c2, r2)
        self.cursor_x = 1
        self.cursor_y = 1

    def draw_box(self, c1: int, r1: int, c2: int, r2: int) -> None:
        self.window = (c1 + 1, r1 + 1, max(c1 + 1, c2 - 1), max(r1 + 1, r2 - 1))
        self.cursor_x = 1
        self.cursor_y = 1

    def at_write(self, col_1based: int, row_1based: int, attr: int, text: str) -> None:
        self.local_output.append(text)

    def push_screen(self) -> bool:
        if self.screen_depth >= 3:
            return False
        self.screen_depth += 1
        return True

    def pop_screen(self) -> bool:
        if self.screen_depth <= 0:
            return False
        self.screen_depth -= 1
        return True

    def beep(self, freq: int = 800, duration_ms: int = 150) -> None:
        self.beeps.append((freq, duration_ms))

    def status_message(self, msg: str) -> None:
        self.status_messages.append(msg)

    def alarm(self, msg: str = "") -> bool:
        self.alarms.append(msg)
        return self.alarm_result

    def open_capture(self, filename: str) -> bool:
        self.capture_file = filename
        self.logging_state = 1
        return True

    def close_capture(self) -> bool:
        self.capture_file = None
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
        if self.capture_file is not None and self.logging_state == 1:
            self.capture_data.append(text)

    def open_activity_log(self, filename: str) -> bool:
        self.activity_log_file = filename
        return True

    def close_activity_log(self) -> None:
        self.activity_log_file = None

    def stamp_activity_log(self, text: str) -> None:
        if self.activity_log_file is not None:
            self.activity_log_entries.append(text)

    def set_option(self, name: str, value: Any) -> None:
        self.options[name] = value

    def get_option(self, name: str, default: Any = None) -> Any:
        return self.options.get(name, default)

    def get_connection_info(self) -> dict[str, Any]:
        return dict(self.conn_info)

    def run_shell(self, cmd: str) -> bool:
        if not self.allow_shell:
            self.status_message(f"Shell execution disabled (--allow-shell required): {cmd}")
            return False
        self.shell_commands.append(cmd)
        return True

    def request_exit_app(self, code: int = 0, hangup: bool = True) -> None:
        self.exit_requested = (code, hangup)
        if hangup:
            self.online = False

    def feed_remote_and_pump(self, runner: ScriptRunner, data: bytes) -> WaitRequest:
        """Test helper: deliver incoming remote bytes one by one to ``runner``."""
        req = runner.current_wait
        for b in data:
            if runner.finished:
                break
            req = runner.on_remote_byte(b)
        return req

    def feed_keys_and_pump(self, runner: ScriptRunner, data: bytes) -> WaitRequest:
        """Test helper: deliver local keystrokes one by one to ``runner``."""
        req = runner.current_wait
        for b in data:
            if runner.finished:
                break
            req = runner.on_key_byte(b)
        return req
