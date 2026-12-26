"""Cooperative runtime interpreter for Telemate TMScript (.SCR/.TMS)."""

from __future__ import annotations

import glob
import os
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Generator

from ..base import (
    CheckResult,
    ScriptHost,
    ScriptRunner,
    StreamMatcher,
    WaitRequest,
)
from ..detect import resolve_script_path
from .checker import OPTIONS, PREDEFINED_GLOBALS
from .lexer import norm_ident
from .parser import (
    AssignStmt,
    BinaryExpr,
    BuiltinCallStmt,
    ClearStmt,
    ExitStmt,
    Expr,
    IdentExpr,
    IfStmt,
    IntLit,
    ParenExpr,
    ProcCallStmt,
    ProcDeclStmt,
    Program,
    QueryStmt,
    RepeatStmt,
    ReturnStmt,
    SetStmt,
    Stmt,
    StopStmt,
    StrLit,
    SwitchStmt,
    UnaryExpr,
    VarDeclStmt,
    WhileStmt,
)

MAX_STRING_LEN = 512
MAX_CALL_DEPTH = 100
MAX_RX_BUFFER = 8000
MAX_STEPS_PER_PUMP = 50_000


# ---------------------------------------------------------------------------
# Internal Control-Flow & Error Exceptions
# ---------------------------------------------------------------------------


class _ExitLoop(Exception):
    pass


class _ReturnProc(Exception):
    pass


class _StopScript(Exception):
    pass


class _ChainScript(Exception):
    def __init__(self, target_name: str) -> None:
        self.target_name = target_name


class TelemateRuntimeError(Exception):
    pass


# ---------------------------------------------------------------------------
# Runtime Storage (Cells & Lexical Environments)
# ---------------------------------------------------------------------------


class Cell:
    """Mutable typed variable storage cell enabling pass-by-reference."""

    __slots__ = ("var_type", "value")

    def __init__(self, var_type: str, value: int | str) -> None:
        self.var_type = var_type
        self.value = value


@dataclass(frozen=True)
class Closure:
    decl: ProcDeclStmt
    env: Env


class Env:
    """Lexically scoped runtime frame."""

    __slots__ = ("parent", "vars", "procs")

    def __init__(self, parent: Env | None = None) -> None:
        self.parent = parent
        self.vars: dict[str, Cell] = {}
        self.procs: dict[str, Closure] = {}

    def lookup_var(self, norm: str) -> Cell | None:
        e: Env | None = self
        while e is not None:
            cell = e.vars.get(norm)
            if cell is not None:
                return cell
            e = e.parent
        return None

    def lookup_proc(self, norm: str) -> Closure | None:
        e: Env | None = self
        while e is not None:
            proc = e.procs.get(norm)
            if proc is not None:
                return proc
            e = e.parent
        return None


# ---------------------------------------------------------------------------
# Authentic 3-Step String / Date / Time Relational Semantics (TM.EXE)
# ---------------------------------------------------------------------------


def _is_ascii_digit(ch: str) -> bool:
    return "0" <= ch <= "9"


def _is_date_str(s: str) -> bool:
    if len(s) != 8 or s[2] != "-" or s[5] != "-":
        return False
    if not (s[0] == " " or _is_ascii_digit(s[0])):
        return False
    return (
        _is_ascii_digit(s[1])
        and _is_ascii_digit(s[3])
        and _is_ascii_digit(s[4])
        and _is_ascii_digit(s[6])
        and _is_ascii_digit(s[7])
    )


def _date_key(s: str) -> tuple[int, int, int]:
    mm = int(("0" if s[0] == " " else s[0]) + s[1])
    dd = int(s[3:5])
    yy = int(s[6:8])
    return (yy, mm, dd)


def _is_time_str(s: str) -> bool:
    if len(s) != 8 or s[2] != ":" or s[5] != ":":
        return False
    return (
        _is_ascii_digit(s[0])
        and _is_ascii_digit(s[1])
        and _is_ascii_digit(s[3])
        and _is_ascii_digit(s[4])
        and _is_ascii_digit(s[6])
        and _is_ascii_digit(s[7])
    )


def compare_telemate_strings(lhs: str, op: str, rhs: str) -> int:
    """Evaluate TMScript string relational comparison (verified from TM.EXE)."""
    # Step 1: Automatic MM-DD-YY chronological date comparison
    if _is_date_str(lhs) and _is_date_str(rhs):
        ka = _date_key(lhs)
        kb = _date_key(rhs)
        if op == "=":
            return int(ka == kb)
        if op == "<>":
            return int(ka != kb)
        if op == "<":
            return int(ka < kb)
        if op == "<=":
            return int(ka <= kb)
        if op == ">":
            return int(ka > kb)
        if op == ">=":
            return int(ka >= kb)

    # Step 2: Automatic HH:MM:SS chronological time comparison
    if _is_time_str(lhs) and _is_time_str(rhs):
        if op == "=":
            return int(lhs == rhs)
        if op == "<>":
            return int(lhs != rhs)
        if op == "<":
            return int(lhs < rhs)
        if op == "<=":
            return int(lhs <= rhs)
        if op == ">":
            return int(lhs > rhs)
        if op == ">=":
            return int(lhs >= rhs)

    # Step 3: Case-insensitive equality & substring comparison
    a = lhs.upper()
    b = rhs.upper()
    if a == b:
        cmp_code = 0
    elif a in b:
        cmp_code = -1
    elif b in a:
        cmp_code = 1
    else:
        cmp_code = 9999

    if op == "=":
        return int(cmp_code == 0)
    if op == "<>":
        return int(cmp_code != 0)
    if op == "<":
        return int(cmp_code < 0 and cmp_code != 9999)
    if op == "<=":
        return int(cmp_code <= 0 and cmp_code != 9999)
    if op == ">":
        return int(cmp_code > 0 and cmp_code != 9999)
    if op == ">=":
        return int(cmp_code >= 0 and cmp_code != 9999)
    raise TelemateRuntimeError(f"Unknown comparison operator: {op}")


def _c_atoi(s: str) -> int:
    """Parse decimal integer matching C atol() semantics."""
    i = 0
    n = len(s)
    while i < n and s[i] in (" ", "\t", "\r", "\n"):
        i += 1
    if i >= n:
        return 0
    sign = 1
    if s[i] == "-":
        sign = -1
        i += 1
    elif s[i] == "+":
        i += 1
    j = i
    while j < n and _is_ascii_digit(s[j]):
        j += 1
    if j == i:
        return 0
    return sign * int(s[i:j])


# ---------------------------------------------------------------------------
# Internal Cooperative Wait States
# ---------------------------------------------------------------------------


@dataclass
class _WaitState:
    kind: str  # "delay", "waitfor", "get_line", "input_line", "waituntil", "yield"
    deadline: float | None = None
    patterns: list[bytes] | None = None
    abort_on_key: bool = False
    target_cell: Cell | None = None
    line_buf: list[str] | None = None
    target_time_str: str | None = None


# ---------------------------------------------------------------------------
# TelemateRunner
# ---------------------------------------------------------------------------


class TelemateRunner(ScriptRunner):
    """Cooperative TMScript interpreter implementing ``ScriptRunner``."""

    dialect = "telemate"

    def __init__(
        self,
        host: ScriptHost,
        script_path: str | Path,
        search_dirs: list[Path] | None = None,
        strict: bool = False,
        _prechecked: CheckResult | None = None,
    ) -> None:
        from . import check_telemate_script

        self.host = host
        self.script_path = str(script_path)
        self.search_dirs = list(search_dirs) if search_dirs else []
        self.strict = strict

        self.finished = False
        self.aborted = False
        self.error_message: str | None = None
        self.current_wait = WaitRequest(kind="none")

        if _prechecked is not None:
            self.check_result = _prechecked
        else:
            self.check_result = check_telemate_script(
                script_path, strict=strict, search_dirs=self.search_dirs
            )

        self._program: Program | None = (
            self.check_result.compiled if self.check_result.ok else None
        )

        # Persistent session options across script chains
        self._options: dict[str, int | str] = {
            norm: spec.default for norm, spec in OPTIONS.items() if not spec.read_only
        }
        self._sync_initial_options_from_host()

        # Per-script execution state (initialized in _init_script_state)
        self._global_env: Env = Env()
        self._env: Env = self._global_env
        self._g_connected = Cell("INTEGER", 0)
        self._g_found = Cell("INTEGER", 0)
        self._g_success = Cell("INTEGER", 0)
        self._g_logging = Cell("INTEGER", 0)
        self._g_width = Cell("INTEGER", 80)
        self._g_height = Cell("INTEGER", 25)

        self._call_depth = 0
        self._steps_this_pump = 0
        self._gen: Generator[_WaitState, None, None] | None = None
        self._wait_state: _WaitState | None = None

        self._auto_stop = False
        self._script_echo = True
        self._strip_high_bit = False
        self._default_waitfor_timeout = 0

        self._when_rules: dict[str, tuple[bytes, str]] = {}
        self._when_matcher = StreamMatcher(max_len=MAX_STRING_LEN)
        self._waitfor_matcher = StreamMatcher(max_len=MAX_STRING_LEN)
        self._whenidle: tuple[float, str] | None = None
        self._last_io_time: float = self.host.now()

        # Queued async macro chunks from WHEN/WHENIDLE (supports ~ 0.5s pauses)
        self._bg_macro_queue: deque[tuple[str, Any]] = deque()
        self._bg_macro_deadline: float | None = None

        self._rx_buf: deque[int] = deque()
        self._kbd_buf: deque[int] = deque()
        self._kbd_captured = False

        self._file: Any | None = None
        self._last_log_file: str | None = None
        self._last_image_file: str = "TM.IMG"

    @classmethod
    def from_source(
        cls,
        host: ScriptHost,
        source: str,
        filename: str = "<script>",
        search_dirs: list[Path] | None = None,
        strict: bool = False,
    ) -> TelemateRunner:
        """Convenience factory to instantiate a runner directly from TMScript source text."""
        from . import check_telemate_source

        res = check_telemate_source(
            source, filename=filename, strict=strict, search_dirs=search_dirs
        )
        return cls(
            host=host,
            script_path=filename,
            search_dirs=search_dirs,
            strict=strict,
            _prechecked=res,
        )

    def _sync_initial_options_from_host(self) -> None:
        info = self.host.get_connection_info()
        if info.get("script_dir"):
            self._options["DIRSCRIP"] = str(info["script_dir"])
        if info.get("download_dir"):
            self._options["DIRDOWNL"] = str(info["download_dir"])
        if info.get("upload_dir"):
            self._options["DIRUPLOA"] = str(info["upload_dir"])
        if info.get("log_dir"):
            self._options["DIRLOG"] = str(info["log_dir"])

        self._options["LOCALECH"] = 1 if self.host.get_option("local_echo", False) else 0
        self._options["ADDLINEF"] = 1 if self.host.get_option("add_lf", False) else 0
        self._options["BELL"] = 1 if self.host.get_option("bell", True) else 0
        self._options["STRIPHIG"] = 0 if self.host.get_option("eight_bit", True) else 1

    def _init_script_state(self, program: Program) -> None:
        """Reset per-script state (called on start and on SCRIPT chaining)."""
        self._close_file()
        self._global_env = Env()
        self._env = self._global_env

        info = self.host.get_connection_info()
        entry_idx = int(info.get("entry_index", 1) or 1)
        w, h = self.host.get_term_size()

        self._g_connected = Cell("INTEGER", entry_idx if self.host.is_online() else 0)
        self._g_found = Cell("INTEGER", 0)
        self._g_success = Cell("INTEGER", 0)
        self._g_logging = Cell("INTEGER", self.host.get_logging_state())
        self._g_width = Cell("INTEGER", w)
        self._g_height = Cell("INTEGER", h)

        self._global_env.vars["CONNECTE"] = self._g_connected
        self._global_env.vars["FOUND"] = self._g_found
        self._global_env.vars["SUCCESS"] = self._g_success
        self._global_env.vars["LOGGING"] = self._g_logging
        self._global_env.vars["WIDTH"] = self._g_width
        self._global_env.vars["HEIGHT"] = self._g_height

        # Telemate spec: AutoStop reset to 0 at start; ScriptEcho & AltKeys reset to 1
        self._auto_stop = False
        self._script_echo = True
        self._options["AUTOSTOP"] = 0
        self._options["SCRIPTEC"] = 1
        self._options["ALTKEYS"] = 1
        self.host.set_option("script_echo", True)

        self._default_waitfor_timeout = 0
        self._when_rules.clear()
        self._when_matcher.clear()
        self._waitfor_matcher.clear()
        self._whenidle = None
        self._last_io_time = self.host.now()
        self._bg_macro_queue.clear()
        self._bg_macro_deadline = None

        self._call_depth = 0
        self._wait_state = None
        self._program = program
        self._gen = self._run_program(program)

    def _close_file(self) -> bool:
        if self._file is not None:
            try:
                self._file.close()
                self._file = None
                return True
            except OSError:
                self._file = None
                return False
        return False

    # ------------------------------------------------------------------
    # Public ScriptRunner Lifecycle
    # ------------------------------------------------------------------

    def start(self) -> WaitRequest:
        if not self.check_result.ok or self._program is None:
            msgs = "; ".join(d.format() for d in self.check_result.errors)
            self.error_message = msgs or "Script compilation failed"
            self.finished = True
            self.current_wait = WaitRequest(kind="done")
            return self.current_wait

        self._init_script_state(self._program)
        return self._pump()

    def on_remote_byte(self, b: int) -> WaitRequest:
        if self.finished:
            return self.current_wait

        if self._strip_high_bit:
            b &= 0x7F

        self._last_io_time = self.host.now()

        # Feed WHEN matcher and check triggers
        self._when_matcher.feed_byte(b, mask_7bit=self._strip_high_bit)
        self._check_when_triggers()

        ws = self._wait_state
        if ws is not None and ws.kind == "waitfor":
            self._waitfor_matcher.feed_byte(b, mask_7bit=self._strip_high_bit)
            matched = self._match_waitfor_patterns(ws.patterns or [])
            if matched > 0:
                self._g_found.value = matched
                if ws.abort_on_key and not self._kbd_captured:
                    self.host.set_keyboard_capture(False)
                self._wait_state = None
                return self._pump()
            return self._build_wait_request()

        if ws is not None and ws.kind == "get_line":
            assert ws.line_buf is not None and ws.target_cell is not None
            if b == 0x0D:  # CR terminates GET (discarded)
                ws.target_cell.value = "".join(ws.line_buf)[:MAX_STRING_LEN]
                self._wait_state = None
                return self._pump()
            if len(ws.line_buf) < MAX_STRING_LEN:
                ws.line_buf.append(bytes([b]).decode("cp437"))
            return self._build_wait_request()

        # Otherwise buffer in COM incoming buffer (capped at 8000 bytes)
        if len(self._rx_buf) >= MAX_RX_BUFFER:
            self._rx_buf.popleft()
        self._rx_buf.append(b)
        return self._build_wait_request()

    def on_key_byte(self, b: int) -> WaitRequest:
        if self.finished:
            return self.current_wait

        ws = self._wait_state
        if ws is not None and ws.kind == "waitfor" and ws.abort_on_key:
            # WAITFOR -1 aborts immediately on any keypress with FOUND = 0
            self._g_found.value = 0
            if not self._kbd_captured:
                self.host.set_keyboard_capture(False)
            self._wait_state = None
            return self._pump()

        if ws is not None and ws.kind == "input_line":
            assert ws.line_buf is not None and ws.target_cell is not None
            if b in (0x0D, 0x0A):
                ws.target_cell.value = "".join(ws.line_buf)[:MAX_STRING_LEN]
                self._wait_state = None
                return self._pump()
            if len(ws.line_buf) < MAX_STRING_LEN:
                ws.line_buf.append(bytes([b]).decode("cp437"))
            return self._build_wait_request()

        self._kbd_buf.append(b)
        return self._build_wait_request()

    def on_tick(self, now: float) -> WaitRequest:
        if self.finished:
            return self.current_wait

        # Process any pending background macro pauses from WHEN/WHENIDLE
        self._pump_bg_macros(now)

        # Check WHENIDLE trigger
        if self._whenidle is not None:
            idle_secs, send_str = self._whenidle
            if now - self._last_io_time >= idle_secs:
                self._last_io_time = now
                self._enqueue_bg_macro(send_str)
                self._pump_bg_macros(now)

        ws = self._wait_state
        if ws is None:
            return self._pump()

        if ws.kind == "yield":
            self._wait_state = None
            return self._pump()

        if ws.kind == "delay":
            if ws.deadline is not None and now >= ws.deadline:
                self._wait_state = None
                return self._pump()
            return self._build_wait_request()

        if ws.kind == "waitfor":
            if ws.deadline is not None and now >= ws.deadline:
                self._g_found.value = 0
                if ws.abort_on_key and not self._kbd_captured:
                    self.host.set_keyboard_capture(False)
                self._wait_state = None
                return self._pump()
            return self._build_wait_request()

        if ws.kind == "waituntil":
            assert ws.target_time_str is not None
            cur_time = self._format_time()
            if cur_time >= ws.target_time_str:
                self._wait_state = None
                return self._pump()
            ws.deadline = now + 0.5
            return self._build_wait_request()

        return self._build_wait_request()

    def on_disconnect(self) -> WaitRequest:
        self._g_connected.value = 0
        if self._auto_stop and not self.finished:
            self.finished = True
            self.cleanup()
            self.current_wait = WaitRequest(kind="done")
            return self.current_wait
        return self.current_wait

    def abort(self, reason: str = "Abort by operator") -> None:
        if not self.finished:
            self.aborted = True
            self.error_message = reason
            self.finished = True
            self.cleanup()
            self.current_wait = WaitRequest(kind="done")

    def cleanup(self) -> None:
        self._close_file()
        self._script_echo = True
        self._options["SCRIPTEC"] = 1
        self._options["ALTKEYS"] = 1
        self.host.set_option("script_echo", True)
        if self._kbd_captured or (
            self._wait_state is not None and self._wait_state.abort_on_key
        ):
            self._kbd_captured = False
            self.host.set_keyboard_capture(False)
        self._wait_state = None
        self._gen = None

    # ------------------------------------------------------------------
    # Cooperative Pumping & WaitRequest Construction
    # ------------------------------------------------------------------

    def _pump(self) -> WaitRequest:
        if self.finished or self._gen is None:
            self.current_wait = WaitRequest(kind="done")
            return self.current_wait

        self._steps_this_pump = 0
        while not self.finished and self._gen is not None:
            try:
                ws = next(self._gen)
                self._wait_state = ws
                return self._build_wait_request()
            except StopIteration:
                self.finished = True
                self.cleanup()
                self.current_wait = WaitRequest(kind="done")
                return self.current_wait
            except _ChainScript as chain:
                if not self._perform_chain(chain.target_name):
                    self.finished = True
                    self.cleanup()
                    self.current_wait = WaitRequest(kind="done")
                    return self.current_wait
                # Continue pumping the newly chained script immediately
                continue
            except TelemateRuntimeError as exc:
                self.error_message = str(exc)
                self.finished = True
                self.cleanup()
                self.current_wait = WaitRequest(kind="done")
                return self.current_wait

        self.current_wait = WaitRequest(kind="done")
        return self.current_wait

    def _perform_chain(self, target_name: str) -> bool:
        from . import check_telemate_script

        dirs: list[Path] = []
        if self.script_path and not (
            self.script_path.startswith("<") and self.script_path.endswith(">")
        ):
            cur_dir = Path(self.script_path).parent
            dirs.append(cur_dir)
        dir_script = str(self._options.get("DIRSCRIP", "") or "")
        if dir_script:
            p = Path(dir_script).expanduser()
            if p not in dirs:
                dirs.append(p)
        for d in self.search_dirs:
            if d not in dirs:
                dirs.append(d)

        resolved = resolve_script_path(target_name, search_dirs=dirs)
        if resolved is None:
            self.error_message = f"Script file not found: {target_name}"
            return False

        res = check_telemate_script(resolved, strict=self.strict, search_dirs=dirs)
        if not res.ok or res.compiled is None:
            self.error_message = "; ".join(d.format() for d in res.errors)
            return False

        self.script_path = str(resolved)
        self.check_result = res
        self._init_script_state(res.compiled)
        return True

    def _build_wait_request(self) -> WaitRequest:
        if self.finished:
            self.current_wait = WaitRequest(kind="done")
            return self.current_wait

        ws = self._wait_state
        deadlines: list[float] = []
        if ws is not None and ws.deadline is not None:
            deadlines.append(ws.deadline)
        if self._whenidle is not None:
            deadlines.append(self._last_io_time + self._whenidle[0])
        if self._bg_macro_deadline is not None:
            deadlines.append(self._bg_macro_deadline)

        effective_deadline = min(deadlines) if deadlines else None

        if ws is None or ws.kind == "yield":
            req = WaitRequest(
                kind="delay",
                deadline=self.host.now(),
                render_remote=self._script_echo,
                forward_keys=not self._kbd_captured,
                capture_keys=self._kbd_captured,
            )
        elif ws.kind == "delay" or ws.kind == "waituntil":
            req = WaitRequest(
                kind="delay",
                deadline=effective_deadline,
                render_remote=self._script_echo,
                forward_keys=not self._kbd_captured,
                capture_keys=self._kbd_captured,
            )
        elif ws.kind == "waitfor":
            if ws.abort_on_key:
                req = WaitRequest(
                    kind="remote_or_key",
                    deadline=effective_deadline,
                    render_remote=self._script_echo,
                    forward_keys=False,
                    capture_keys=True,
                )
            else:
                req = WaitRequest(
                    kind="remote",
                    deadline=effective_deadline,
                    render_remote=self._script_echo,
                    forward_keys=not self._kbd_captured,
                    capture_keys=self._kbd_captured,
                )
        elif ws.kind == "get_line":
            req = WaitRequest(
                kind="remote",
                deadline=effective_deadline,
                render_remote=self._script_echo,
                forward_keys=not self._kbd_captured,
                capture_keys=self._kbd_captured,
            )
        elif ws.kind == "input_line":
            req = WaitRequest(
                kind="key",
                deadline=effective_deadline,
                render_remote=self._script_echo,
                forward_keys=False,
                capture_keys=True,
            )
        else:
            req = WaitRequest(kind="none", deadline=effective_deadline, render_remote=self._script_echo)

        self.current_wait = req
        return req

    # ------------------------------------------------------------------
    # WHEN / WHENIDLE & PUT Macro Expansion
    # ------------------------------------------------------------------

    def _check_when_triggers(self) -> None:
        if not self._when_rules:
            return
        for pat_bytes, response_str in list(self._when_rules.values()):
            if self._when_matcher.matches_suffix(pat_bytes, case_sensitive=False, respect_reset=True):
                self._when_matcher.reset()
                self._enqueue_bg_macro(response_str)
                self._pump_bg_macros(self.host.now())
                break

    def _match_waitfor_patterns(self, patterns: list[bytes]) -> int:
        for idx, pat in enumerate(patterns, start=1):
            if self._waitfor_matcher.matches_suffix(pat, case_sensitive=False, respect_reset=True):
                return idx
        return 0

    def _parse_put_actions(self, text: str) -> list[tuple[str, Any]]:
        """Parse PUT / WHEN / WHENIDLE text into executable macro actions."""
        actions: list[tuple[str, Any]] = []
        buf = bytearray()
        enc = "cp437" if self.host.get_option("cp437", True) else "utf-8"

        def flush_buf() -> None:
            if buf:
                actions.append(("bytes", bytes(buf)))
                buf.clear()

        i = 0
        n = len(text)
        while i < n:
            ch = text[i]
            if ch == "~":
                flush_buf()
                actions.append(("pause", 0.5))
                i += 1
                continue

            if ch == "^" and i + 1 < n:
                nxt = text[i + 1]
                if nxt == "@":
                    buf.append(0x00)
                    i += 2
                    continue
                if nxt == "^":
                    buf.append(ord("^"))
                    i += 2
                    continue
                if nxt == "~":
                    buf.append(ord("~"))
                    i += 2
                    continue
                if nxt in ("#", "*"):
                    flush_buf()
                    actions.append(("hangup", None))
                    i += 2
                    continue
                if nxt == "%":
                    flush_buf()
                    actions.append(("break", None))
                    i += 2
                    continue
                if nxt == "$":
                    info = self.host.get_connection_info()
                    memo = str(info.get("memo", ""))
                    buf.extend(memo.encode(enc, errors="replace"))
                    i += 2
                    continue
                if nxt == "&":
                    info = self.host.get_connection_info()
                    pw = str(info.get("password", ""))
                    buf.extend(pw.encode(enc, errors="replace"))
                    i += 2
                    continue
                if nxt in ("(", ")"):
                    # Modem init / answer string: harmless no-op in TCP/Telnet mode
                    i += 2
                    continue
                if ("A" <= nxt <= "Z") or ("a" <= nxt <= "z"):
                    buf.append(ord(nxt.upper()) - 0x40)
                    i += 2
                    continue
                if nxt == "[":
                    buf.append(0x1B)
                    i += 2
                    continue

            buf.extend(ch.encode(enc, errors="replace"))
            i += 1

        flush_buf()
        return actions

    def _exec_single_macro_action(self, kind: str, payload: Any) -> None:
        if kind == "bytes":
            self.host.send_remote(payload)
            self._last_io_time = self.host.now()
            if self._options.get("LOCALECH", 0):
                self.host.write_local(payload.decode("cp437", errors="replace"))
        elif kind == "hangup":
            self.host.hangup()
            self._g_connected.value = 0
        elif kind == "break":
            self.host.send_break()
            self._last_io_time = self.host.now()

    def _enqueue_bg_macro(self, text: str) -> None:
        for action in self._parse_put_actions(text):
            self._bg_macro_queue.append(action)

    def _pump_bg_macros(self, now: float) -> None:
        while self._bg_macro_queue:
            if self._bg_macro_deadline is not None:
                if now < self._bg_macro_deadline:
                    return
                self._bg_macro_deadline = None
            kind, payload = self._bg_macro_queue.popleft()
            if kind == "pause":
                self._bg_macro_deadline = now + float(payload)
                return
            self._exec_single_macro_action(kind, payload)

    def _exec_put_text(self, text: str) -> Generator[_WaitState, None, None]:
        pacing_tenths = int(self._options.get("EXTENDED", 0) or 0)
        actions = self._parse_put_actions(text)
        for kind, payload in actions:
            if kind == "pause":
                yield _WaitState(kind="delay", deadline=self.host.now() + float(payload))
            elif kind == "bytes" and pacing_tenths > 0:
                for b in payload:
                    self._exec_single_macro_action("bytes", bytes([b]))
                    yield _WaitState(
                        kind="delay", deadline=self.host.now() + pacing_tenths * 0.1
                    )
            else:
                self._exec_single_macro_action(kind, payload)

    # ------------------------------------------------------------------
    # Generator Interpreter Core
    # ------------------------------------------------------------------

    def _run_program(self, program: Program) -> Generator[_WaitState, None, None]:
        try:
            yield from self._exec_stmts(program.statements)
        except (_StopScript, _ReturnProc):
            return

    def _exec_stmts(self, stmts: tuple[Stmt, ...]) -> Generator[_WaitState, None, None]:
        for stmt in stmts:
            self._steps_this_pump += 1
            if self._steps_this_pump >= MAX_STEPS_PER_PUMP:
                self._steps_this_pump = 0
                yield _WaitState(kind="yield", deadline=self.host.now())
            yield from self._exec_stmt(stmt)

    def _exec_stmt(self, stmt: Stmt) -> Generator[_WaitState, None, None]:
        if isinstance(stmt, VarDeclStmt):
            for item in stmt.items:
                if stmt.var_type == "INTEGER":
                    # Avoid overwriting predefined globals at top level if redundantly declared
                    if self._env is self._global_env and item.norm in PREDEFINED_GLOBALS:
                        continue
                    self._env.vars[item.norm] = Cell("INTEGER", 0)
                else:
                    self._env.vars[item.norm] = Cell("STRING", "")
            return

        if isinstance(stmt, ProcDeclStmt):
            self._env.procs[stmt.norm] = Closure(decl=stmt, env=self._env)
            return

        if isinstance(stmt, AssignStmt):
            val = self._eval_expr(stmt.value)
            cell = self._env.lookup_var(stmt.target_norm)
            if cell is None:
                vtype = "STRING" if isinstance(val, str) else "INTEGER"
                cell = Cell(vtype, val)
                self._env.vars[stmt.target_norm] = cell
            else:
                if isinstance(val, str):
                    cell.value = val[:MAX_STRING_LEN]
                else:
                    cell.value = int(val)
            return

        if isinstance(stmt, ProcCallStmt):
            yield from self._exec_proc_call(stmt)
            return

        if isinstance(stmt, BuiltinCallStmt):
            yield from self._exec_builtin(stmt)
            return

        if isinstance(stmt, ClearStmt):
            if stmt.target == "TEXT":
                self.host.clear_screen()
            elif stmt.target == "KEY":
                self._kbd_buf.clear()
                self.host.flush_keyboard()
                self._kbd_captured = False
                self.host.set_keyboard_capture(False)
            elif stmt.target == "COM":
                self._rx_buf.clear()
                self._waitfor_matcher.clear()
                self.host.flush_remote()
            return

        if isinstance(stmt, SetStmt):
            self._exec_set(stmt)
            return

        if isinstance(stmt, QueryStmt):
            self._exec_query(stmt)
            return

        if isinstance(stmt, IfStmt):
            for branch in stmt.branches:
                if self._eval_int(branch.cond) != 0:
                    yield from self._exec_stmts(branch.body)
                    return
            if stmt.else_body is not None:
                yield from self._exec_stmts(stmt.else_body)
            return

        if isinstance(stmt, SwitchStmt):
            target_val = self._eval_expr(stmt.expr)
            for clause in stmt.cases:
                matched = False
                for vexpr in clause.values:
                    cv = self._eval_expr(vexpr)
                    if isinstance(target_val, str) and isinstance(cv, str):
                        if compare_telemate_strings(target_val, "=", cv) != 0:
                            matched = True
                            break
                    elif target_val == cv:
                        matched = True
                        break
                if matched:
                    yield from self._exec_stmts(clause.body)
                    return
            if stmt.otherwise is not None:
                yield from self._exec_stmts(stmt.otherwise)
            return

        if isinstance(stmt, WhileStmt):
            try:
                while self._eval_int(stmt.cond) != 0:
                    yield from self._exec_stmts(stmt.body)
            except _ExitLoop:
                pass
            return

        if isinstance(stmt, RepeatStmt):
            try:
                while True:
                    yield from self._exec_stmts(stmt.body)
                    if self._eval_int(stmt.cond) != 0:
                        break
            except _ExitLoop:
                pass
            return

        if isinstance(stmt, ExitStmt):
            raise _ExitLoop()

        if isinstance(stmt, ReturnStmt):
            raise _ReturnProc()

        if isinstance(stmt, StopStmt):
            raise _StopScript()

    def _exec_proc_call(self, stmt: ProcCallStmt) -> Generator[_WaitState, None, None]:
        closure = self._env.lookup_proc(stmt.norm)
        if closure is None:
            raise TelemateRuntimeError(f"Undeclared procedure: {stmt.name}")

        if self._call_depth >= MAX_CALL_DEPTH:
            raise TelemateRuntimeError("Script run time error: Stack overflow")

        callee_env = Env(parent=closure.env)
        for param, arg_expr in zip(closure.decl.params, stmt.args):
            if isinstance(arg_expr, IdentExpr):
                # Bare variable -> pass by reference
                caller_cell = self._get_or_create_cell(arg_expr.norm, param.var_type)
                callee_env.vars[param.norm] = caller_cell
            else:
                # Literal, compound expression, or parenthesized (var) -> pass by value
                val = self._eval_expr(arg_expr)
                if param.var_type == "STRING":
                    callee_env.vars[param.norm] = Cell("STRING", str(val)[:MAX_STRING_LEN])
                else:
                    callee_env.vars[param.norm] = Cell("INTEGER", int(val))

        prev_env = self._env
        self._env = callee_env
        self._call_depth += 1
        try:
            yield from self._exec_stmts(closure.decl.body)
        except _ReturnProc:
            pass
        finally:
            self._call_depth -= 1
            self._env = prev_env

    # ------------------------------------------------------------------
    # Expressions
    # ------------------------------------------------------------------

    def _get_or_create_cell(self, norm: str, var_type: str = "INTEGER") -> Cell:
        cell = self._env.lookup_var(norm)
        if cell is not None:
            return cell
        default: int | str = "" if var_type == "STRING" else 0
        cell = Cell(var_type, default)
        self._env.vars[norm] = cell
        return cell

    def _eval_expr(self, expr: Expr) -> int | str:
        if isinstance(expr, IntLit):
            return expr.value
        if isinstance(expr, StrLit):
            return expr.value[:MAX_STRING_LEN]
        if isinstance(expr, ParenExpr):
            return self._eval_expr(expr.inner)
        if isinstance(expr, IdentExpr):
            cell = self._env.lookup_var(expr.norm)
            if cell is None:
                return 0
            return cell.value
        if isinstance(expr, UnaryExpr):
            val = self._eval_int(expr.operand)
            if expr.op == "-":
                return -val
            if expr.op == "NOT":
                return 1 if val == 0 else 0
            return val
        if isinstance(expr, BinaryExpr):
            op = expr.op
            if op in ("AND", "OR", "XOR"):
                lv = self._eval_int(expr.left) != 0
                rv = self._eval_int(expr.right) != 0
                if op == "AND":
                    return int(lv and rv)
                if op == "OR":
                    return int(lv or rv)
                return int(lv ^ rv)

            lv_any = self._eval_expr(expr.left)
            rv_any = self._eval_expr(expr.right)

            if op in ("+", "-", "*", "/"):
                li = int(lv_any)
                ri = int(rv_any)
                if op == "+":
                    return li + ri
                if op == "-":
                    return li - ri
                if op == "*":
                    return li * ri
                if ri == 0:
                    raise TelemateRuntimeError("Script run time error: Division by zero")
                # C/DOS integer division truncates toward zero
                q = abs(li) // abs(ri)
                return -q if (li < 0) ^ (ri < 0) else q

            if op in ("=", "<>", "<", "<=", ">", ">="):
                if isinstance(lv_any, str) and isinstance(rv_any, str):
                    return compare_telemate_strings(lv_any, op, rv_any)
                li = int(lv_any)
                ri = int(rv_any)
                if op == "=":
                    return int(li == ri)
                if op == "<>":
                    return int(li != ri)
                if op == "<":
                    return int(li < ri)
                if op == "<=":
                    return int(li <= ri)
                if op == ">":
                    return int(li > ri)
                if op == ">=":
                    return int(li >= ri)

        raise TelemateRuntimeError(f"Cannot evaluate expression: {expr}")

    def _eval_int(self, expr: Expr) -> int:
        return int(self._eval_expr(expr))

    def _eval_str(self, expr: Expr) -> str:
        val = self._eval_expr(expr)
        return val if isinstance(val, str) else str(val)

    def _resolve_out_cell(self, expr: Expr, var_type: str) -> Cell:
        if not isinstance(expr, IdentExpr):
            raise TelemateRuntimeError("Assignable variable required")
        return self._get_or_create_cell(expr.norm, var_type)

    # ------------------------------------------------------------------
    # SET / QUERY
    # ------------------------------------------------------------------

    def _exec_set(self, stmt: SetStmt) -> None:
        spec = OPTIONS.get(stmt.option_norm)
        if spec is None or spec.read_only:
            return

        if (
            spec.tokens is not None
            and isinstance(stmt.value, IdentExpr)
            and stmt.value.norm in spec.tokens
        ):
            val: int | str = spec.tokens[stmt.value.norm]
        else:
            val = self._eval_expr(stmt.value)

        self._options[stmt.option_norm] = val

        norm = stmt.option_norm
        if norm == "AUTOSTOP":
            self._auto_stop = bool(val)
        elif norm == "SCRIPTEC":
            self._script_echo = bool(val)
            self.host.set_option("script_echo", bool(val))
        elif norm == "LOCALECH":
            self.host.set_option("local_echo", bool(val))
        elif norm == "ADDLINEF":
            self.host.set_option("add_lf", bool(val))
        elif norm == "BELL":
            self.host.set_option("bell", bool(val))
        elif norm == "STRIPHIG":
            self._strip_high_bit = bool(val)
            self.host.set_option("eight_bit", not bool(val))

    def _exec_query(self, stmt: QueryStmt) -> None:
        spec = OPTIONS.get(stmt.option_norm)
        if spec is None:
            return
        cell = self._resolve_out_cell(stmt.target, spec.var_type)
        norm = stmt.option_norm

        if spec.read_only:
            info = self.host.get_connection_info()
            if norm == "BOARD":
                cell.value = str(info.get("board", ""))[:MAX_STRING_LEN]
            elif norm == "PHONE":
                cell.value = str(info.get("number", info.get("host", "")))[:MAX_STRING_LEN]
            elif norm == "PASSWORD":
                cell.value = str(info.get("password", ""))[:MAX_STRING_LEN]
            elif norm == "MEMO":
                cell.value = str(info.get("memo", ""))[:MAX_STRING_LEN]
            elif norm == "TOTAL":
                cell.value = int(info.get("total_calls", 0) or 0)
            elif norm == "LASTCALL":
                cell.value = str(info.get("last_call", ""))[:MAX_STRING_LEN]
            return

        val = self._options.get(norm, spec.default)
        if spec.var_type == "STRING":
            cell.value = str(val)[:MAX_STRING_LEN]
        else:
            cell.value = int(val)

    # ------------------------------------------------------------------
    # Built-in Procedures (All 64)
    # ------------------------------------------------------------------

    def _pop_next_rx_byte(self) -> int | None:
        if self._rx_buf:
            return self._rx_buf.popleft()
        return self.host.pop_remote_byte()

    def _pop_next_key_byte(self) -> int | None:
        if self._kbd_buf:
            return self._kbd_buf.popleft()
        return self.host.pop_key_byte()

    def _format_time(self) -> str:
        dt = self.host.wall_clock()
        return f"{dt.hour:02d}:{dt.minute:02d}:{dt.second:02d}"

    def _format_date(self) -> str:
        dt = self.host.wall_clock()
        return f"{dt.month:2d}-{dt.day:02d}-{dt.year % 100:02d}"

    def _exec_builtin(self, stmt: BuiltinCallStmt) -> Generator[_WaitState, None, None]:
        name = stmt.name
        args = stmt.args

        # ---- COM I/O ----
        if name == "PUT":
            parts = [str(self._eval_expr(a)) for a in args]
            text = "".join(parts)
            if not stmt.trailing_comma:
                text += "\r"
            yield from self._exec_put_text(text)
            return

        if name == "WAITFOR":
            yield from self._builtin_waitfor(args)
            return

        if name == "WHEN":
            wait_str = self._eval_str(args[0])
            resp_str = self._eval_str(args[1])
            key = wait_str.lower()
            if resp_str == "":
                self._when_rules.pop(key, None)
            elif wait_str:
                self._when_rules[key] = (wait_str.encode("cp437", errors="replace"), resp_str)
            return

        if name == "WHENIDLE":
            secs = self._eval_int(args[0])
            send_str = self._eval_str(args[1])
            if secs <= 0 or send_str == "":
                self._whenidle = None
            else:
                self._whenidle = (float(secs), send_str)
                self._last_io_time = self.host.now()
            return

        if name == "GET":
            cell = self._resolve_out_cell(args[0], "STRING")
            buf: list[str] = []
            while True:
                b = self._pop_next_rx_byte()
                if b is None:
                    break
                if b == 0x0D:
                    cell.value = "".join(buf)[:MAX_STRING_LEN]
                    return
                if len(buf) < MAX_STRING_LEN:
                    buf.append(bytes([b]).decode("cp437"))
            yield _WaitState(kind="get_line", target_cell=cell, line_buf=buf)
            return

        if name == "GETCH":
            cell = self._resolve_out_cell(args[0], "STRING")
            b = self._pop_next_rx_byte()
            if b is None:
                self._g_success.value = 0
            else:
                cell.value = bytes([b]).decode("cp437")
                self._g_success.value = 1
            return

        if name == "COMINCOUNT":
            cell = self._resolve_out_cell(args[0], "INTEGER")
            cell.value = len(self._rx_buf) + self.host.remote_in_count()
            return

        if name == "COMOUTCOUNT":
            cell = self._resolve_out_cell(args[0], "INTEGER")
            cell.value = self.host.remote_out_count()
            return

        if name == "DIAL":
            if args:
                target = self._eval_str(args[0])
            else:
                target = str(self._options.get("DIALLIST", "") or "")
            ok = self.host.dial(target)
            if ok:
                info = self.host.get_connection_info()
                self._g_connected.value = int(info.get("entry_index", 1) or 1)
            else:
                self._g_connected.value = 0
            return

        if name == "HANGUP":
            self.host.hangup()
            self._g_connected.value = 0
            return

        if name in ("SEND", "RECEIVE"):
            self.host.status_message(
                f"Telemate '{name}' file transfer is not natively supported in bbsterm."
            )
            self._g_success.value = 0
            return

        # ---- Console / Terminal I/O ----
        if name == "PRINT":
            parts = [str(self._eval_expr(a)) for a in args]
            text = "".join(parts)
            if not stmt.trailing_comma:
                text += "\n"
            self.host.write_local(text)
            return

        if name == "AT":
            col = self._eval_int(args[0])
            row = self._eval_int(args[1])
            # Telemate is 0-based; ScriptHost.goto_xy is 1-based
            self.host.goto_xy(max(1, col + 1), max(1, row + 1))
            return

        if name == "WHEREX":
            cell = self._resolve_out_cell(args[0], "INTEGER")
            cx, _ = self.host.get_cursor_xy()
            cell.value = max(0, cx - 1)
            return

        if name == "WHEREY":
            cell = self._resolve_out_cell(args[0], "INTEGER")
            _, cy = self.host.get_cursor_xy()
            cell.value = max(0, cy - 1)
            return

        if name == "INPUT":
            cell = self._resolve_out_cell(args[0], "STRING")
            if not self._kbd_captured:
                self._kbd_captured = True
                self.host.set_keyboard_capture(True)
            buf = []
            while True:
                b = self._pop_next_key_byte()
                if b is None:
                    break
                if b in (0x0D, 0x0A):
                    cell.value = "".join(buf)[:MAX_STRING_LEN]
                    return
                if len(buf) < MAX_STRING_LEN:
                    buf.append(bytes([b]).decode("cp437"))
            yield _WaitState(kind="input_line", target_cell=cell, line_buf=buf)
            return

        if name == "INPUTCH":
            cell = self._resolve_out_cell(args[0], "STRING")
            if not self._kbd_captured:
                self._kbd_captured = True
                self.host.set_keyboard_capture(True)
            b = self._pop_next_key_byte()
            if b is None:
                self._g_success.value = 0
            else:
                cell.value = bytes([b]).decode("cp437")
                self._g_success.value = 1
            return

        # ---- String Manipulation & Conversion ----
        if name == "LENGTH":
            s = self._eval_str(args[0])
            cell = self._resolve_out_cell(args[1], "INTEGER")
            cell.value = len(s)
            return

        if name == "CONCAT":
            dest_cell = self._resolve_out_cell(args[0], "STRING")
            src = self._eval_str(args[1])
            chars = list(str(dest_cell.value))
            for ch in src:
                if ch == "\x08":  # ^H erases last character
                    if chars:
                        chars.pop()
                else:
                    if len(chars) < MAX_STRING_LEN:
                        chars.append(ch)
            dest_cell.value = "".join(chars)
            return

        if name == "SUBSTR":
            src = self._eval_str(args[0])
            pos = self._eval_int(args[1])
            count = self._eval_int(args[2])
            dest_cell = self._resolve_out_cell(args[3], "STRING")
            if pos < 1 or count <= 0 or pos > len(src):
                dest_cell.value = ""
            else:
                dest_cell.value = src[pos - 1 : pos - 1 + count][:MAX_STRING_LEN]
            return

        if name == "STRPOS":
            s = self._eval_str(args[0])
            sub = self._eval_str(args[1])
            pos_cell = self._resolve_out_cell(args[2], "INTEGER")
            if not sub:
                pos_cell.value = 0
            else:
                idx = s.upper().find(sub.upper())
                pos_cell.value = idx + 1 if idx >= 0 else 0
            return

        if name == "STRDEL":
            s_cell = self._resolve_out_cell(args[0], "STRING")
            pos = self._eval_int(args[1])
            count = self._eval_int(args[2])
            s = str(s_cell.value)
            if pos >= 1 and count > 0 and pos <= len(s):
                s_cell.value = s[: pos - 1] + s[pos - 1 + count :]
            return

        if name == "STRINS":
            s_cell = self._resolve_out_cell(args[0], "STRING")
            sub = self._eval_str(args[1])
            pos = self._eval_int(args[2])
            s = str(s_cell.value)
            if pos < 1:
                pos = 1
            start = pos - 1
            if start > len(s):
                s = s + (" " * (start - len(s)))
            s_cell.value = (s[:start] + sub + s[start:])[:MAX_STRING_LEN]
            return

        if name == "STRSET":
            s_cell = self._resolve_out_cell(args[0], "STRING")
            ch_str = self._eval_str(args[1])
            pos = self._eval_int(args[2])
            count = self._eval_int(args[3])
            if count <= 0 or not ch_str:
                return
            fill = ch_str[0]
            if pos < 1:
                pos = 1
            start = pos - 1
            end = start + count
            s = str(s_cell.value)
            if len(s) < start:
                s = s + (" " * (start - len(s)))
            prefix = s[:start]
            suffix = s[end:] if len(s) > end else ""
            s_cell.value = (prefix + (fill * count) + suffix)[:MAX_STRING_LEN]
            return

        if name == "ATOI":
            s = self._eval_str(args[0])
            cell = self._resolve_out_cell(args[1], "INTEGER")
            cell.value = _c_atoi(s)
            return

        if name == "ITOA":
            n = self._eval_int(args[0])
            cell = self._resolve_out_cell(args[1], "STRING")
            cell.value = str(n)
            return

        # ---- File I/O ----
        if name in (
            "OPEN",
            "CREATE",
            "APPEND",
            "CLOSE",
            "READ",
            "READCH",
            "WRITE",
            "SEEK",
            "TELL",
            "FILEEXIST",
            "FILESIZE",
            "DELETE",
            "RENAME",
            "CHDIR",
        ):
            self._builtin_file_io(stmt)
            return

        # ---- Logging / System / Misc ----
        if name == "DELAY":
            tenths = self._eval_int(args[0])
            if tenths > 0:
                yield _WaitState(kind="delay", deadline=self.host.now() + tenths * 0.1)
            return

        if name == "DATE":
            cell = self._resolve_out_cell(args[0], "STRING")
            cell.value = self._format_date()
            return

        if name == "TIME":
            cell = self._resolve_out_cell(args[0], "STRING")
            cell.value = self._format_time()
            return

        if name == "WAITUNTIL":
            target = self._eval_str(args[0])
            if self._format_time() < target:
                yield _WaitState(
                    kind="waituntil",
                    deadline=self.host.now() + 0.5,
                    target_time_str=target,
                )
            return

        if name == "LOGON":
            if args:
                fname = self._eval_str(args[0])
            elif self._last_log_file:
                fname = self._last_log_file
            else:
                info = self.host.get_connection_info()
                fname = str(info.get("notefile") or "TM.LOG")
            self._last_log_file = fname
            ok = self.host.open_capture(fname)
            self._g_success.value = 1 if ok else 0
            self._g_logging.value = self.host.get_logging_state()
            return

        if name == "LOGOFF":
            self.host.close_capture()
            self._g_logging.value = self.host.get_logging_state()
            return

        if name == "LOGPAUSE":
            self.host.pause_capture()
            self._g_logging.value = self.host.get_logging_state()
            return

        if name == "LOGRESUME":
            self.host.resume_capture()
            self._g_logging.value = self.host.get_logging_state()
            return

        if name == "IMAGE":
            if args:
                self._last_image_file = self._eval_str(args[0])
            self.host.status_message(f"IMAGE snapshot noted ({self._last_image_file})")
            return

        if name == "USAGE":
            msg = self._eval_str(args[0])
            self.host.stamp_activity_log(msg)
            return

        if name == "ALARM":
            msg = self._eval_str(args[0]) if args else ""
            ok = self.host.alarm(msg)
            self._g_success.value = 1 if ok else 0
            return

        if name == "DOS":
            cmd = self._eval_str(args[0]) if args else ""
            ok = self.host.run_shell(cmd)
            self._g_success.value = 1 if ok else 0
            return

        if name == "SCRIPT":
            target = self._eval_str(args[0])
            raise _ChainScript(target)

        if name == "EXITTELEMATE":
            code = self._eval_int(args[0]) if args else 0
            self.host.request_exit_app(code=code, hangup=True)
            self._g_connected.value = 0
            raise _StopScript()

        if name in ("LOADFON", "LOADKEY", "LOADMAC", "LOADPAD"):
            fname = self._eval_str(args[0])
            self.host.status_message(
                f"Telemate '{name} {fname}' is a DOS-only resource loader and has no effect."
            )
            self._g_success.value = 0
            return

        if name == "KEYSTROKE":
            keys = self._eval_str(args[0])
            self._builtin_keystroke(keys)
            return

    def _builtin_waitfor(self, args: tuple[Expr, ...]) -> Generator[_WaitState, None, None]:
        vals = [self._eval_expr(a) for a in args]
        # Single integer argument: set persistent default timeout without waiting
        if len(vals) == 1 and isinstance(vals[0], int):
            self._default_waitfor_timeout = vals[0]
            return

        if isinstance(vals[-1], int):
            self._default_waitfor_timeout = vals[-1]
            str_vals = [str(v) for v in vals[:-1]]
        else:
            str_vals = [str(v) for v in vals]

        patterns = [s.encode("cp437", errors="replace") for s in str_vals]
        timeout = self._default_waitfor_timeout

        self._waitfor_matcher.reset()

        # Drain any already-buffered incoming bytes before blocking
        while True:
            b = self._pop_next_rx_byte()
            if b is None:
                break
            if self._strip_high_bit:
                b &= 0x7F
            self._waitfor_matcher.feed_byte(b, mask_7bit=self._strip_high_bit)
            matched = self._match_waitfor_patterns(patterns)
            if matched > 0:
                self._g_found.value = matched
                return

        if timeout == -1:
            # Abort immediately if a keypress is already queued
            if self._kbd_buf or self.host.has_key_waiting():
                self._pop_next_key_byte()
                self._g_found.value = 0
                return
            self.host.set_keyboard_capture(True)
            yield _WaitState(kind="waitfor", deadline=None, patterns=patterns, abort_on_key=True)
            return

        deadline = (self.host.now() + timeout) if timeout > 0 else None
        yield _WaitState(kind="waitfor", deadline=deadline, patterns=patterns, abort_on_key=False)

    def _strip_dos_eof(self, fp: Any) -> None:
        """Strip a trailing DOS EOF (0x1A / Ctrl-Z) marker from an open writable file."""
        try:
            fp.seek(0, os.SEEK_END)
            size = fp.tell()
            if size > 0:
                fp.seek(size - 1, os.SEEK_SET)
                if fp.read(1) == b"\x1a":
                    fp.truncate(size - 1)
        except OSError:
            pass

    def _builtin_file_io(self, stmt: BuiltinCallStmt) -> None:
        name = stmt.name
        args = stmt.args

        if name == "OPEN":
            fname = self._eval_str(args[0])
            self._close_file()
            try:
                fp = open(fname, "r+b")
                self._strip_dos_eof(fp)
                fp.seek(0, os.SEEK_SET)
                self._file = fp
                self._g_success.value = 1
            except PermissionError:
                try:
                    self._file = open(fname, "rb")
                    self._g_success.value = 1
                except OSError:
                    self._g_success.value = 0
            except OSError:
                self._g_success.value = 0
            return

        if name == "CREATE":
            fname = self._eval_str(args[0])
            self._close_file()
            try:
                self._file = open(fname, "w+b")
                self._g_success.value = 1
            except OSError:
                self._g_success.value = 0
            return

        if name == "APPEND":
            fname = self._eval_str(args[0])
            self._close_file()
            try:
                if os.path.exists(fname):
                    fp = open(fname, "r+b")
                    self._strip_dos_eof(fp)
                    fp.seek(0, os.SEEK_END)
                else:
                    fp = open(fname, "w+b")
                self._file = fp
                self._g_success.value = 1
            except OSError:
                self._g_success.value = 0
            return

        if name == "CLOSE":
            self._g_success.value = 1 if self._close_file() else 0
            return

        if name == "READ":
            cell = self._resolve_out_cell(args[0], "STRING")
            if self._file is None:
                self._g_success.value = 0
                return
            try:
                raw = self._file.readline()
            except OSError:
                self._g_success.value = 0
                return
            if not raw:
                self._g_success.value = 0
                return
            if raw.endswith(b"\r\n"):
                raw = raw[:-2]
            elif raw.endswith(b"\n") or raw.endswith(b"\r"):
                raw = raw[:-1]
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                text = raw.decode("cp437", errors="replace")
            cell.value = text[:MAX_STRING_LEN]
            self._g_success.value = 1
            return

        if name == "READCH":
            cell = self._resolve_out_cell(args[0], "STRING")
            if self._file is None:
                self._g_success.value = 0
                return
            try:
                raw = self._file.read(1)
            except OSError:
                self._g_success.value = 0
                return
            if not raw:
                self._g_success.value = 0
                return
            cell.value = raw.decode("cp437")
            self._g_success.value = 1
            return

        if name == "WRITE":
            if self._file is None:
                self._g_success.value = 0
                return
            parts = [str(self._eval_expr(a)) for a in args]
            text = "".join(parts)
            if not stmt.trailing_comma:
                text += "\r\n"
            try:
                self._file.write(text.encode("cp437", errors="replace"))
                self._file.flush()
                self._g_success.value = 1
            except OSError:
                self._g_success.value = 0
            return

        if name == "SEEK":
            pos = self._eval_int(args[0])
            if self._file is None:
                self._g_success.value = 0
                return
            try:
                if pos == -1:
                    self._file.seek(0, os.SEEK_END)
                elif pos >= 0:
                    self._file.seek(pos, os.SEEK_SET)
                else:
                    self._g_success.value = 0
                    return
                self._g_success.value = 1
            except OSError:
                self._g_success.value = 0
            return

        if name == "TELL":
            cell = self._resolve_out_cell(args[0], "INTEGER")
            if self._file is None:
                self._g_success.value = 0
                return
            try:
                cell.value = self._file.tell()
                self._g_success.value = 1
            except OSError:
                self._g_success.value = 0
            return

        if name == "FILEEXIST":
            pattern = self._eval_str(args[0])
            cell = self._resolve_out_cell(args[1], "INTEGER")
            if "*" in pattern or "?" in pattern:
                cell.value = 1 if glob.glob(pattern) else 0
            else:
                cell.value = 1 if os.path.exists(pattern) else 0
            return

        if name == "FILESIZE":
            fname = self._eval_str(args[0])
            cell = self._resolve_out_cell(args[1], "INTEGER")
            try:
                cell.value = os.path.getsize(fname)
                self._g_success.value = 1
            except OSError:
                self._g_success.value = 0
            return

        if name == "DELETE":
            pattern = self._eval_str(args[0])
            if "*" in pattern or "?" in pattern:
                matches = glob.glob(pattern)
                if not matches:
                    self._g_success.value = 0
                    return
                ok = True
                for m in matches:
                    try:
                        os.remove(m)
                    except OSError:
                        ok = False
                self._g_success.value = 1 if ok else 0
            else:
                try:
                    os.remove(pattern)
                    self._g_success.value = 1
                except OSError:
                    self._g_success.value = 0
            return

        if name == "RENAME":
            old_name = self._eval_str(args[0])
            new_name = self._eval_str(args[1])
            try:
                os.rename(old_name, new_name)
                self._g_success.value = 1
            except OSError:
                self._g_success.value = 0
            return

        if name == "CHDIR":
            path = self._eval_str(args[0])
            try:
                os.chdir(path)
                self._g_success.value = 1
            except OSError:
                self._g_success.value = 0
            return

    def _builtin_keystroke(self, keys: str) -> None:
        """Best-effort KEYSTROKE injection into keyboard queue."""
        i = 0
        n = len(keys)
        while i < n:
            ch = keys[i]
            if ch == "`" and i + 1 < n:
                if keys[i + 1] == "`":
                    self._kbd_buf.append(ord("`"))
                    i += 2
                    continue
                # PC scan code `XXXX — skip gracefully
                i += min(5, n - i)
                continue
            if ch == "^" and i + 1 < n:
                nxt = keys[i + 1]
                if nxt == "^":
                    self._kbd_buf.append(ord("^"))
                    i += 2
                    continue
                if ("A" <= nxt <= "Z") or ("a" <= nxt <= "z"):
                    self._kbd_buf.append(ord(nxt.upper()) - 0x40)
                    i += 2
                    continue
                if nxt == "[":
                    self._kbd_buf.append(0x1B)
                    i += 2
                    continue
            for b in ch.encode("cp437", errors="replace"):
                self._kbd_buf.append(b)
            i += 1
