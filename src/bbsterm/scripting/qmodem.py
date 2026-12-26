"""QModem 4.5x (.SCR) scripting lexer, static validator, and cooperative runner.

Implements the classic DOS QModem 4.5/4.51/4.52 scripting language (with
QmodemPro 1.5x DOS extension recognition) using Python stdlib only.
"""

from __future__ import annotations

import glob
import os
import re
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, TextIO

from .base import (
    CheckResult,
    Diagnostic,
    ScriptHost,
    ScriptRunner,
    StreamMatcher,
    WaitRequest,
)
from .detect import resolve_script_path

# ---------------------------------------------------------------------------
# Language Tables & Constants (QModem 4.51/4.52 + QmodemPro 1.5x DOS)
# ---------------------------------------------------------------------------

MAX_LINE_LEN = 254
MAX_USER_VARS = 60
MAX_WHENS = 30
MAX_CALL_STACK = 20
MAX_PUSH_STACK = 40
MAX_SCREEN_STACK = 3
DEFAULT_TIMEOUT_SECS = 60
CARET_TILDE_DELAY_SECS = 0.6
MAX_STEPS_PER_PUMP = 2000

# Internal Unicode Private Use sentinel for ExpandScr quote/'$' protection.
_SENTINEL = "\ue000"

# All 88 canonical QModem 4.51/4.52 reserved keywords.
KEYWORDS: frozenset[str] = frozenset(
    {
        "8_BIT",
        "ASSIGN",
        "ATWRITE",
        "BEEP",
        "BIGDOS",
        "BOX",
        "BREAK",
        "BS_DEL",
        "CAPTURE",
        "CASE",
        "CHDIR",
        "CLOSEFILE",
        "CLRSCR",
        "COLOR",
        "COLORBG",
        "COLORFG",
        "DEBUG",
        "DECR",
        "DELAY",
        "DIAL",
        "DISPLAY",
        "DISPLAYLN",
        "DOORWAY",
        "DOS",
        "DOWNLD",
        "DOWNLOAD",
        "DRIVE",
        "ECHO",
        "EDIT",
        "EGA",
        "EXIST",
        "EXIT",
        "FKEY",
        "FLUSH",
        "GET",
        "GETN",
        "GETNR",
        "GETR",
        "GETSCR",
        "GETX",
        "GOSUB",
        "GOTO",
        "GOTOXY",
        "GRAPHICS",
        "HANGUP",
        "HOST",
        "IF",
        "INCR",
        "INKEY",
        "LINEFEED",
        "LOADFON",
        "LOADKEY",
        "LOG",
        "MUSIC",
        "NOISE",
        "NOTE",
        "ONLINE",
        "OPENFILE",
        "PAUSE",
        "POP",
        "PORT",
        "PRINT",
        "PUSH",
        "PUTSCR",
        "READFILE",
        "RETURN",
        "SCRIPT",
        "SCROLL",
        "SEND",
        "SETCOMM",
        "SPLIT",
        "STAMP",
        "STATUSLN",
        "STRING",
        "SYSTEM",
        "TIMEOUT",
        "TURNOFF",
        "TURNON",
        "UPLD",
        "UPLOAD",
        "WAITFOR",
        "WAITUNTIL",
        "WHEN",
        "WINDOW",
        "WRITE",
        "WRITEFILE",
        "WRITELN",
        "XON/XOFF",
    }
)

# 14 keywords valid ONLY as TURNON/TURNOFF flags (not standalone statements).
FLAG_ONLY_KEYWORDS: frozenset[str] = frozenset(
    {
        "8_BIT",
        "BS_DEL",
        "CASE",
        "DOORWAY",
        "ECHO",
        "LINEFEED",
        "MUSIC",
        "NOISE",
        "ONLINE",
        "PRINT",
        "SCROLL",
        "SPLIT",
        "STATUSLN",
        "XON/XOFF",
    }
)

TURNON_FLAGS: frozenset[str] = FLAG_ONLY_KEYWORDS
TURNOFF_FLAGS: frozenset[str] = FLAG_ONLY_KEYWORDS | frozenset({"CAPTURE", "LOG"})

STATEMENT_KEYWORDS: frozenset[str] = KEYWORDS - FLAG_ONLY_KEYWORDS

# 6 QmodemPro 1.5x DOS extension keywords.
QMODEMPRO_KEYWORDS: frozenset[str] = frozenset(
    {
        "DELETEF",
        "DEVICE",
        "RENAMEF",
        "RIPKEY",
        "RIPMOUSE",
        "VIDEO",
    }
)

CONDITION_VARS: frozenset[str] = frozenset(
    {"ONLINE", "OFFLINE", "SUCCESS", "FAIL", "INKEY"}
)

CORE_SYSTEM_VARS: tuple[str, ...] = (
    # Condition macros
    "ONLINE",
    "OFFLINE",
    "SUCCESS",
    "FAIL",
    "INKEY",
    # Environment & screen
    "DATE",
    "TIME",
    "ATTR",
    "WHEREX",
    "WHEREY",
    "LAST_ROW",
    "LAST_COL",
    "DLPATH",
    "ULPATH",
    "SCPATH",
    # Connection / phonebook
    "BOARD",
    "NUMBER",
    "PASSWORD",
    "SCRIPT",
    "PROTOCOL",
    "SPEED",
    "COM",
    "NOTEFILE",
)

QMODEMPRO_SYSTEM_VARS: tuple[str, ...] = (
    "GETMAIL",
    "SENDMAIL",
    "QWKPATH",
    "REPPATH",
    "USERID",
    "MEMO",
    "KEYFILE",
    "PACKET",
)

ALL_SYSTEM_VARS: tuple[str, ...] = tuple(
    sorted(CORE_SYSTEM_VARS + QMODEMPRO_SYSTEM_VARS, key=len, reverse=True)
)
CORE_SYSTEM_VAR_SET: frozenset[str] = frozenset(CORE_SYSTEM_VARS)
ALL_SYSTEM_VAR_SET: frozenset[str] = frozenset(ALL_SYSTEM_VARS)
QMODEMPRO_SYSTEM_VAR_SET: frozenset[str] = frozenset(QMODEMPRO_SYSTEM_VARS)

DIGIT_VARS: frozenset[str] = frozenset(str(i) for i in range(10))

SETCOMM_VALID: frozenset[str] = frozenset(
    {
        "110",
        "300",
        "1200",
        "2400",
        "4800",
        "9600",
        "19200",
        "38400",
        "57600",
        "115200",
        "NONE",
        "EVEN",
        "ODD",
        "MARK",
        "SPACE",
        "7",
        "8",
        "1",
        "2",
    }
)

GRAPHICS_MODES: frozenset[str] = frozenset(
    {"TTY", "ANSI", "VT100", "TVI925", "DEBUG_A", "DEBUG_H", "AVATAR"}
)
SUPPORTED_GRAPHICS: frozenset[str] = frozenset({"TTY", "ANSI", "VT100"})
OPENFILE_MODES: frozenset[str] = frozenset({"READ", "REWRITE", "APPEND"})
FLUSH_TARGETS: frozenset[str] = frozenset({"KBD", "COM", "ALL"})
IF_OPS: frozenset[str] = frozenset({"=", "<>", "<", ">", "<=", ">="})
PORT_VALID: frozenset[str] = frozenset(
    {f"COM{i}" for i in range(1, 9)} | {f"ISI{i}" for i in range(1, 9)}
)
EGA_VALID: frozenset[int] = frozenset({25, 43, 50})

DOWNLOAD_ASCII_OPTS: dict[str, frozenset[str]] = {
    "XLATE": frozenset({"ON", "OFF"}),
    "CR": frozenset({"NONE", "STRIP", "ADDLF"}),
    "LF": frozenset({"NONE", "STRIP", "ADDCR"}),
}
UPLOAD_ASCII_OPTS: dict[str, frozenset[str] | None] = {
    "XLATE": frozenset({"ON", "OFF"}),
    "CR": frozenset({"NONE", "STRIP", "ADDLF"}),
    "LF": frozenset({"NONE", "STRIP", "ADDCR"}),
    "EXPAND": frozenset({"ON", "OFF"}),
    "PACECH": None,  # NONE or single char
    "PACESPEED": None,  # integer ms
    "EOLCH": None,  # integer ascii code
}

_INT_RE = re.compile(r"^[+-]?[0-9]+$")


# ---------------------------------------------------------------------------
# Exceptions & Lexical Types
# ---------------------------------------------------------------------------


class QModemError(Exception):
    """Runtime or lexical error with canonical QModem error code."""

    def __init__(self, code: int, message: str, line: int | None = None) -> None:
        self.code = code
        self.message = message
        self.line = line
        prefix = f"Line {line}: " if line is not None else ""
        super().__init__(f"{prefix}Error {code}: {message}")


TokenKind = Literal["KEYWORD", "LABEL", "STRING", "WORD"]


@dataclass(frozen=True)
class Token:
    """Single tokenized element from a QModem script line."""

    kind: TokenKind
    value: str
    column: int  # 1-based column
    quote: str | None = None  # '"' or "'" for STRING tokens


@dataclass
class _ScriptUnit:
    """Loaded script file with pre-indexed labels."""

    path: str
    directory: Path | None
    lines: list[str]
    labels: dict[str, int]  # UPPER_LABEL -> 0-based line index


@dataclass
class _WhenEntry:
    """Active WHEN background trigger."""

    pattern_bytes: bytes
    case_sensitive: bool
    send_text: str | None = None  # Type 1
    label: str | None = None  # Type 2


@dataclass
class _InputState:
    """Active cooperative state for GET/GETN/GETR/GETNR/GETX/INKEY."""

    mode: Literal["GET", "GETN", "GETR", "GETNR", "GETX", "INKEY"]
    target_var: str
    max_len: int = 1
    delim_char: str | None = None
    allow_remote: bool = False
    echo_local: bool = True
    echo_remote: bool = False
    buf: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Lexical Core (4-Stage QModem Pipeline)
# ---------------------------------------------------------------------------


def _strip_dos_eof(text: str) -> str:
    """Truncate at DOS Ctrl-Z (0x1A) end-of-file marker if present."""
    eof_idx = text.find("\x1a")
    return text[:eof_idx] if eof_idx != -1 else text


def _read_script_text(path: Path) -> str:
    raw = path.read_bytes()
    eof_idx = raw.find(b"\x1a")
    if eof_idx != -1:
        raw = raw[:eof_idx]
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp437", errors="replace")


def _detab(line: str) -> str:
    """Stage 1 helper: replace tabs with single spaces and strip CR/LF."""
    return line.rstrip("\r\n").replace("\t", " ")


def _protect_value(val: str) -> str:
    """ExpandScr protection: prefix sentinel, quotes, and '$' with sentinel."""
    if not val:
        return ""
    out: list[str] = []
    for ch in val:
        if ch in (_SENTINEL, '"', "'", "$"):
            out.append(_SENTINEL)
        out.append(ch)
    return "".join(out)


def _strip_sentinels(text: str) -> str:
    """Remove internal ExpandScr sentinel prefixes, preserving escaped chars."""
    if _SENTINEL not in text:
        return text
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == _SENTINEL and i + 1 < n:
            out.append(text[i + 1])
            i += 2
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def _split_comment_raw(line: str) -> tuple[str, str]:
    """Split a line into (code_part, comment_part) respecting quotes & sentinels."""
    in_quote: str | None = None
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == _SENTINEL and i + 1 < n:
            i += 2
            continue
        if in_quote is not None:
            if ch == in_quote:
                in_quote = None
        else:
            if ch in ('"', "'"):
                in_quote = ch
            elif ch == ";":
                return line[:i], line[i:]
        i += 1
    return line, ""


def _control_substitute(text: str) -> str:
    """Stage 3: expand ^A..^_ (case-insensitive) to 0x01..0x1F.

    Preserves '^^', '^@', and '^~' for output routines (PW_ / Parse_String).
    """
    if "^" not in text:
        return text
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == _SENTINEL and i + 1 < n:
            out.append(ch)
            out.append(text[i + 1])
            i += 2
            continue
        if ch == "^" and i + 1 < n:
            nxt = text[i + 1]
            if nxt in ("^", "@", "~"):
                out.append("^")
                out.append(nxt)
                i += 2
                continue
            up = nxt.upper()
            if "A" <= up <= "_" and up != "^":
                out.append(chr(ord(up) - 64))
                i += 2
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _expand_output_chunks(text: str) -> list[tuple[str, Any]]:
    """PW_ output expansion: returns list of ('text', str) and ('delay', float)."""
    chunks: list[tuple[str, Any]] = []
    buf: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "^" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "^":
                buf.append("^")
                i += 2
                continue
            if nxt == "@":
                buf.append("\x00")
                i += 2
                continue
            if nxt == "~":
                if buf:
                    chunks.append(("text", "".join(buf)))
                    buf.clear()
                chunks.append(("delay", CARET_TILDE_DELAY_SECS))
                i += 2
                continue
            up = nxt.upper()
            if "A" <= up <= "_" and up != "^":
                buf.append(chr(ord(up) - 64))
                i += 2
                continue
        buf.append(ch)
        i += 1
    if buf:
        chunks.append(("text", "".join(buf)))
    return chunks


def _parse_string_escapes(text: str) -> str:
    """Parse_String expansion for WRITEFILE (no ^~ pause)."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "^" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "^":
                out.append("^")
                i += 2
                continue
            if nxt == "@":
                out.append("\x00")
                i += 2
                continue
            up = nxt.upper()
            if "A" <= up <= "_" and up != "^":
                out.append(chr(ord(up) - 64))
                i += 2
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def tokenize_line(
    line: str,
    *,
    is_upload: bool = False,
    allow_unterminated: bool = False,
) -> tuple[list[Token], bool]:
    """Stage 4 tokenizer.

    Returns ``(tokens, unterminated_string)``.
    Spaces and commas are delimiters outside quotes; ``;`` ends the line.
    """
    tokens: list[Token] = []
    unterminated = False
    i = 0
    n = len(line)

    while i < n:
        # Skip delimiters (space and comma)
        while i < n and line[i] in (" ", ","):
            i += 1
        if i >= n:
            break

        ch = line[i]
        if ch == ";":
            break

        col = i + 1

        # Quoted string
        if ch in ('"', "'"):
            quote = ch
            i += 1
            buf: list[str] = []
            closed = False
            while i < n:
                c = line[i]
                if c == _SENTINEL and i + 1 < n:
                    buf.append(line[i + 1])
                    i += 2
                    continue
                if c == quote:
                    closed = True
                    i += 1
                    break
                buf.append(c)
                i += 1
            if not closed:
                unterminated = True
                if not allow_unterminated:
                    raise QModemError(4, "Unterminated string literal")
            tokens.append(Token("STRING", "".join(buf), col, quote=quote))
            continue

        # Unquoted token (WORD, KEYWORD, or LABEL)
        buf_w: list[str] = []
        while i < n:
            c = line[i]
            if c == _SENTINEL and i + 1 < n:
                buf_w.append(line[i + 1])
                i += 2
                continue
            if c in (" ", ",", ";"):
                break
            buf_w.append(c)
            i += 1
        word = "".join(buf_w)
        if not word:
            continue

        if word == ":":
            if not allow_unterminated:
                raise QModemError(255, "Invalid LABEL or misplaced COLON")
            tokens.append(Token("LABEL", ":", col))
            continue

        upper = word.upper()
        if not is_upload and word.endswith(":"):
            tokens.append(Token("LABEL", word, col))
        elif upper in KEYWORDS:
            tokens.append(Token("KEYWORD", upper, col))
        else:
            tokens.append(Token("WORD", word, col))

    return tokens, unterminated


def _extract_free_text_after_cmd(line: str, cmd_token: Token) -> str:
    """Extract raw unquoted text after NOTE or STAMP up to unquoted ';' or EOL."""
    code_part, _ = _split_comment_raw(line)
    # cmd_token.column is 1-based start of keyword in code_part
    start = (cmd_token.column - 1) + len(cmd_token.value)
    rest = code_part[start:]
    return _strip_sentinels(rest).strip()


def _parse_int_strict(text: str) -> int | None:
    s = text.strip()
    if not _INT_RE.match(s):
        return None
    try:
        return int(s, 10)
    except ValueError:
        return None


def _parse_script_params(param_str: str) -> list[str]:
    """Parse SCRIPT optional parameter string into positional $0..$9 values."""
    params: list[str] = []
    i = 0
    n = len(param_str)
    while i < n and len(params) < 10:
        while i < n and param_str[i] in (" ", ",", "\t"):
            i += 1
        if i >= n:
            break
        if param_str[i] in ('"', "'"):
            q = param_str[i]
            start = i
            i += 1
            while i < n and param_str[i] != q:
                i += 1
            if i < n:
                i += 1
            params.append(param_str[start:i])
        else:
            start = i
            while i < n and param_str[i] not in (" ", ",", "\t"):
                i += 1
            params.append(param_str[start:i])
    return params


def _index_script_labels(lines: list[str]) -> dict[str, int]:
    """Pre-scan lines for LABEL: definitions (without $ or ^ substitution).

    If duplicate labels exist, first definition wins (matches QModem 4.51).
    """
    labels: dict[str, int] = {}
    for idx, raw in enumerate(lines):
        line = _detab(raw)
        tokens, _ = tokenize_line(line, allow_unterminated=True)
        if not tokens:
            continue
        first = tokens[0]
        if first.kind == "LABEL" and first.value != ":":
            name = first.value[:-1].upper()
            if name and name not in KEYWORDS and name not in labels:
                labels[name] = idx
    return labels


# ---------------------------------------------------------------------------
# Static Validator
# ---------------------------------------------------------------------------


def check_qmodem_script(
    path: str | Path,
    strict: bool = False,
    search_dirs: list[Path] | None = None,
) -> CheckResult:
    """Statically validate a QModem .SCR file on disk without executing it."""
    p = Path(path)
    try:
        source = _read_script_text(p)
    except OSError as exc:
        return CheckResult(
            dialect="qmodem",
            path=str(p),
            diagnostics=[
                Diagnostic(
                    file=str(p),
                    line=1,
                    severity="error",
                    message=f"Error opening script file: {exc}",
                    code="QM230",
                )
            ],
        )

    eff_dirs: list[Path] = []
    if p.parent.is_dir():
        eff_dirs.append(p.parent)
    if search_dirs:
        for d in search_dirs:
            if d not in eff_dirs:
                eff_dirs.append(d)
    return check_qmodem_source(
        source,
        filename=str(p),
        strict=strict,
        search_dirs=eff_dirs,
    )


def check_qmodem_source(
    source: str,
    filename: str = "<script>",
    strict: bool = False,
    search_dirs: list[Path] | None = None,
) -> CheckResult:
    """Statically validate QModem .SCR source text without executing it."""
    diags: list[Diagnostic] = []
    raw_lines = _strip_dos_eof(source).splitlines()

    def add(
        line_no: int,
        severity: Literal["error", "warning", "info"],
        message: str,
        *,
        column: int | None = None,
        code: str | None = None,
    ) -> None:
        diags.append(
            Diagnostic(
                file=filename,
                line=line_no,
                severity=severity,
                message=message,
                column=column,
                code=code,
            )
        )

    # Pass 1: Lexical scan, labels, STRING declarations, comments, control escapes.
    labels: dict[str, int] = {}
    declared_vars_order: list[str] = []
    declared_vars_set: set[str] = set()
    parsed_lines: list[tuple[int, str, list[Token], bool]] = []

    for idx, raw in enumerate(raw_lines):
        line_no = idx + 1
        raw_stripped = raw.rstrip("\r\n")
        if len(raw_stripped) > MAX_LINE_LEN:
            add(
                line_no,
                "error",
                f"Line length {len(raw_stripped)} exceeds maximum of {MAX_LINE_LEN} characters",
                column=MAX_LINE_LEN + 1,
                code="QM254",
            )

        line = _detab(raw_stripped)
        code_part, comment_part = _split_comment_raw(line)

        # Check '$' inside ';' comment
        if comment_part:
            ci = 0
            cn = len(comment_part)
            while ci < cn:
                if comment_part[ci] == "$":
                    if ci + 1 < cn and comment_part[ci + 1] == "$":
                        ci += 2
                        continue
                    add(
                        line_no,
                        "warning",
                        "'$' inside comment triggers Error 252 in DOS QModem because '$' substitution runs before comment stripping",
                        column=len(code_part) + ci + 1,
                        code="QM_COMMENT_VAR",
                    )
                    break
                ci += 1

        # Check lowercase control escapes ^a..^z in code_part
        ci = 0
        cn = len(code_part)
        while ci < cn:
            if code_part[ci] == "^" and ci + 1 < cn:
                nxt = code_part[ci + 1]
                if nxt == "^":
                    ci += 2
                    continue
                if "a" <= nxt <= "z":
                    add(
                        line_no,
                        "warning",
                        f"Lowercase control escape '^{nxt}' is broken in DOS QModem 4.51; use '^{nxt.upper()}'",
                        column=ci + 1,
                        code="QM_LOWERCASE_CTRL",
                    )
                ci += 2
                continue
            ci += 1

        tokens, unterminated = tokenize_line(line, allow_unterminated=True)
        if unterminated:
            add(
                line_no,
                "error",
                "Unterminated string literal",
                code="QM004",
            )

        # Check bare ':' anywhere on line
        for tok in tokens:
            if tok.kind == "LABEL" and tok.value == ":":
                add(
                    line_no,
                    "error",
                    "Invalid LABEL or misplaced COLON ':'",
                    column=tok.column,
                    code="QM255",
                )

        parsed_lines.append((line_no, line, tokens, unterminated))
        if not tokens:
            continue

        first = tokens[0]
        if first.kind == "LABEL" and first.value != ":":
            lname = first.value[:-1].upper()
            if lname in KEYWORDS:
                add(
                    line_no,
                    "error",
                    f"Label '{lname}' cannot be a reserved keyword",
                    column=first.column,
                    code="QM016",
                )
            elif lname in labels:
                add(
                    line_no,
                    "warning",
                    f"Duplicate label '{lname}' (first defined at line {labels[lname]}); DOS QModem jumps to the first definition",
                    column=first.column,
                    code="QM_DUP_LABEL",
                )
            else:
                labels[lname] = line_no
            if len(tokens) > 1:
                add(
                    line_no,
                    "warning",
                    f"Unexpected trailing token(s) after label '{first.value}' on the same line (ignored by DOS QModem)",
                    column=tokens[1].column,
                    code="QM_LABEL_TRAILING",
                )
        elif first.kind == "KEYWORD" and first.value == "STRING":
            if len(tokens) < 2:
                add(
                    line_no,
                    "error",
                    "STRING requires at least one variable name",
                    column=first.column,
                    code="QM005",
                )
            for tok in tokens[1:]:
                if tok.kind == "KEYWORD":
                    add(
                        line_no,
                        "error",
                        f"Variable name '{tok.value}' cannot be a reserved keyword",
                        column=tok.column,
                        code="QM016",
                    )
                    continue
                if tok.kind != "WORD":
                    add(
                        line_no,
                        "error",
                        f"Expected variable name word in STRING, got {tok.kind}",
                        column=tok.column,
                        code="QM005",
                    )
                    continue
                if tok.value.startswith("$"):
                    add(
                        line_no,
                        "error",
                        f"Omit '$' when declaring variable in STRING ('{tok.value[1:]}')",
                        column=tok.column,
                        code="QM_DOLLAR_TARGET",
                    )
                    continue
                vname = tok.value.upper()
                if vname in ALL_SYSTEM_VAR_SET:
                    add(
                        line_no,
                        "warning",
                        f"Variable '{vname}' is shadowed by built-in system variable '${vname}'",
                        column=tok.column,
                        code="QM_SHADOW_SYSVAR",
                    )
                elif vname and vname[0].isdigit():
                    add(
                        line_no,
                        "warning",
                        f"Variable '{vname}' starts with a digit and is shadowed by positional variable '${vname[0]}'",
                        column=tok.column,
                        code="QM_SHADOW_DIGIT",
                    )
                else:
                    for sysv in ALL_SYSTEM_VARS:
                        if vname.startswith(sysv) and vname != sysv:
                            add(
                                line_no,
                                "warning",
                                f"Variable '{vname}' is shadowed by built-in system variable '${sysv}' prefix match",
                                column=tok.column,
                                code="QM_SHADOW_SYSVAR",
                            )
                            break
                for prev in declared_vars_order:
                    if vname != prev and vname.startswith(prev):
                        add(
                            line_no,
                            "warning",
                            f"Prefix-shadowing hazard: '{vname}' is shadowed by earlier variable '{prev}'; declare '{vname}' before '{prev}'",
                            column=tok.column,
                            code="QM_PREFIX_SHADOW",
                        )
                        break
                if vname not in declared_vars_set:
                    declared_vars_set.add(vname)
                    declared_vars_order.append(vname)
                    if len(declared_vars_order) > MAX_USER_VARS:
                        add(
                            line_no,
                            "warning",
                            f"More than {MAX_USER_VARS} user STRING variables declared; DOS QModem silently ignores '{vname}'",
                            column=tok.column,
                            code="QM_TOO_MANY_VARS",
                        )

    # Pass 2: Validate $ references, commands, operands, and resource heuristics.
    active_whens = 0
    getscr_depth = 0
    saw_openfile = False
    saw_closefile = False
    in_upload_cont = False

    def check_dollar_refs(line_no: int, code_part: str) -> None:
        i = 0
        n = len(code_part)
        while i < n:
            if code_part[i] == "$":
                if i + 1 < n and code_part[i + 1] == "$":
                    i += 2
                    continue
                rest = code_part[i + 1 :]
                upper_rest = rest.upper()
                matched_len = 0
                matched_pro = False
                for sysv in ALL_SYSTEM_VARS:
                    if upper_rest.startswith(sysv):
                        matched_len = len(sysv)
                        matched_pro = sysv in QMODEMPRO_SYSTEM_VAR_SET
                        break
                if matched_len == 0 and rest and rest[0] in DIGIT_VARS:
                    matched_len = 1
                if matched_len == 0:
                    for uvar in declared_vars_order:
                        if upper_rest.startswith(uvar):
                            matched_len = len(uvar)
                            break
                if matched_len == 0:
                    # Extract candidate name for clearer error message
                    m = re.match(r"[A-Za-z0-9_]+", rest)
                    bad = m.group(0) if m else rest[:1]
                    add(
                        line_no,
                        "error",
                        f"Undeclared variable substitution '${bad}'",
                        column=i + 1,
                        code="QM252",
                    )
                    i += 1 + max(1, len(bad))
                else:
                    if matched_pro:
                        add(
                            line_no,
                            "info",
                            f"System variable '${upper_rest[:matched_len]}' is a QmodemPro 1.5x DOS extension",
                            column=i + 1,
                            code="QM_PRO_SYSVAR",
                        )
                    i += 1 + matched_len
                continue
            i += 1

    def check_trailing(line_no: int, tokens: list[Token], max_tokens: int, cmd: str) -> None:
        if len(tokens) > max_tokens:
            add(
                line_no,
                "warning",
                f"Unexpected trailing token(s) after {cmd} (silently ignored by DOS QModem)",
                column=tokens[max_tokens].column,
                code="QM_TRAILING_TOKENS",
            )

    def check_nonempty_string(line_no: int, tok: Token, cmd: str) -> None:
        if tok.kind != "STRING":
            add(
                line_no,
                "error",
                f"{cmd} expects a quoted string literal",
                column=tok.column,
                code="QM004",
            )
        elif tok.value == "":
            add(
                line_no,
                "error",
                f"{cmd} does not allow an empty string",
                column=tok.column,
                code="QM003",
            )

    def check_word_or_string(line_no: int, tok: Token, cmd: str) -> None:
        if tok.kind not in ("WORD", "STRING"):
            add(
                line_no,
                "error",
                f"{cmd} expects a WORD or STRING",
                column=tok.column,
                code="QM017",
            )

    def check_expnum(
        line_no: int,
        tok: Token,
        cmd: str,
        *,
        min_val: int = 0,
        max_val: int = 32767,
        range_sev: Literal["error", "warning"] = "error",
    ) -> int | None:
        if tok.kind != "WORD":
            add(
                line_no,
                "error",
                f"{cmd} expects an integer value",
                column=tok.column,
                code="QM007",
            )
            return None
        if "$" in tok.value:
            return None
        val = _parse_int_strict(tok.value)
        if val is None:
            add(
                line_no,
                "error",
                f"{cmd} expects an integer value, got '{tok.value}'",
                column=tok.column,
                code="QM007",
            )
            return None
        if val < min_val or val > max_val:
            add(
                line_no,
                range_sev,
                f"{cmd} integer {val} out of valid range {min_val}..{max_val}",
                column=tok.column,
                code="QM007",
            )
        return val

    def check_var_target(line_no: int, tok: Token, cmd: str, err_code: str = "QM131") -> None:
        if tok.kind == "KEYWORD":
            if tok.value in ALL_SYSTEM_VAR_SET:
                add(
                    line_no,
                    "error",
                    f"Cannot assign to read-only system variable '{tok.value}' in {cmd}",
                    column=tok.column,
                    code="QM_READONLY_VAR",
                )
            else:
                add(
                    line_no,
                    "error",
                    f"Variable target in {cmd} cannot be reserved keyword '{tok.value}'",
                    column=tok.column,
                    code="QM016",
                )
            return
        if tok.kind != "WORD":
            add(
                line_no,
                "error",
                f"{cmd} expects a variable name (unquoted WORD)",
                column=tok.column,
                code=err_code,
            )
            return
        if tok.value.startswith("$"):
            add(
                line_no,
                "error",
                f"Accidental '$' prefix on variable target '{tok.value}' in {cmd}; write '{tok.value[1:]}' instead",
                column=tok.column,
                code="QM_DOLLAR_TARGET",
            )
            return
        vname = tok.value.upper()
        if vname in CORE_SYSTEM_VAR_SET or (
            vname in QMODEMPRO_SYSTEM_VAR_SET and vname not in declared_vars_set
        ):
            add(
                line_no,
                "error",
                f"Cannot write to read-only system variable '{vname}' in {cmd}",
                column=tok.column,
                code="QM_READONLY_VAR",
            )
            return
        if vname not in DIGIT_VARS and vname not in declared_vars_set:
            add(
                line_no,
                "error",
                f"Undeclared variable '{vname}' in {cmd} (declare with STRING first)",
                column=tok.column,
                code=err_code,
            )

    def check_label_target(
        line_no: int, tok: Token, cmd: str, *, allow_colon: bool = True
    ) -> None:
        if tok.kind == "KEYWORD":
            add(
                line_no,
                "error",
                f"Target label in {cmd} cannot be reserved keyword '{tok.value}'",
                column=tok.column,
                code="QM016",
            )
            return
        if tok.kind == "LABEL" and not allow_colon:
            add(
                line_no,
                "error",
                f"Target label '{tok.value}' in {cmd} must not have a trailing colon",
                column=tok.column,
                code="QM002",
            )
            return
        if tok.kind not in ("WORD", "LABEL"):
            add(
                line_no,
                "error",
                f"{cmd} expects a target label name",
                column=tok.column,
                code="QM002",
            )
            return
        if "$" in tok.value:
            return
        lname = (tok.value[:-1] if tok.kind == "LABEL" else tok.value).upper()
        if lname in KEYWORDS:
            add(
                line_no,
                "error",
                f"Target label '{lname}' in {cmd} cannot be a reserved keyword",
                column=tok.column,
                code="QM016",
            )
            return
        if lname not in labels:
            add(
                line_no,
                "error",
                f"Undefined target label '{lname}' in {cmd}",
                column=tok.column,
                code="QM020",
            )

    for line_no, line, tokens, _unterm in parsed_lines:
        code_part, _ = _split_comment_raw(line)
        check_dollar_refs(line_no, code_part)

        if not tokens:
            in_upload_cont = False
            continue

        if in_upload_cont:
            in_upload_cont = tokens[-1].value == "_"
            continue

        first = tokens[0]
        if first.kind == "LABEL":
            continue

        if first.kind == "WORD" and first.value.startswith("$"):
            add(
                line_no,
                "warning",
                f"Dynamic command expansion '{first.value}'; arguments cannot be statically checked",
                column=first.column,
                code="QM_DYNAMIC_CMD",
            )
            continue

        cmd_upper = first.value.upper()

        if cmd_upper in QMODEMPRO_KEYWORDS:
            add(
                line_no,
                "info",
                f"'{cmd_upper}' is a QmodemPro 1.5x DOS extension",
                column=first.column,
                code="QM_PRO_KEYWORD",
            )
            if cmd_upper == "DELETEF" and len(tokens) < 2:
                add(line_no, "error", "DELETEF requires a filename", column=first.column, code="QM005")
            elif cmd_upper == "RENAMEF" and len(tokens) < 3:
                add(line_no, "error", "RENAMEF requires source and destination filenames", column=first.column, code="QM005")
            continue

        if first.kind != "KEYWORD" or cmd_upper not in STATEMENT_KEYWORDS:
            add(
                line_no,
                "error",
                f"Unknown or invalid command '{first.value}'",
                column=first.column,
                code="QM000",
            )
            continue

        cmd = cmd_upper

        if cmd == "STRING":
            # Validated in Pass 1
            continue

        elif cmd == "SEND":
            if len(tokens) < 2:
                add(line_no, "error", "SEND requires a string operand", column=first.column, code="QM004")
            else:
                check_nonempty_string(line_no, tokens[1], "SEND")
                if len(tokens) >= 3:
                    opt = tokens[2]
                    m = re.match(r"^PACE=([0-9]+)$", opt.value, re.IGNORECASE) if opt.kind == "WORD" else None
                    if m is None:
                        if opt.kind == "WORD" and opt.value.upper().startswith("PACE=") and "$" in opt.value:
                            pass
                        else:
                            add(
                                line_no,
                                "error",
                                f"Invalid SEND keyword '{opt.value}' (expected PACE=<ms>)",
                                column=opt.column,
                                code="QM054",
                            )
                    else:
                        if int(m.group(1)) > 65535:
                            add(
                                line_no,
                                "error",
                                f"SEND PACE value {m.group(1)} exceeds 65535 ms",
                                column=opt.column,
                                code="QM054",
                            )
                check_trailing(line_no, tokens, 3, "SEND")

        elif cmd in ("WAITFOR", "DISPLAY", "DISPLAYLN", "WRITE", "WRITELN", "DIAL"):
            if len(tokens) < 2:
                add(line_no, "error", f"{cmd} requires a string operand", column=first.column, code="QM004")
            else:
                check_nonempty_string(line_no, tokens[1], cmd)
                check_trailing(line_no, tokens, 2, cmd)

        elif cmd in ("DOS", "BIGDOS"):
            if len(tokens) < 2:
                add(line_no, "error", f"{cmd} requires a command string", column=first.column, code="QM004")
            else:
                check_nonempty_string(line_no, tokens[1], cmd)
                check_trailing(line_no, tokens, 2, cmd)
            add(
                line_no,
                "info",
                f"{cmd} is blocked by default in bbsterm unless --allow-shell is enabled",
                column=first.column,
                code="QM_PORTABILITY",
            )

        elif cmd == "TIMEOUT":
            if len(tokens) < 2:
                add(line_no, "error", "TIMEOUT requires an integer duration in seconds", column=first.column, code="QM007")
            else:
                check_expnum(line_no, tokens[1], "TIMEOUT")
                if len(tokens) >= 3:
                    check_label_target(line_no, tokens[2], "TIMEOUT")
                check_trailing(line_no, tokens, 3, "TIMEOUT")

        elif cmd == "WHEN":
            if len(tokens) == 1:
                active_whens = 0
            elif len(tokens) < 3:
                add(
                    line_no,
                    "error",
                    "WHEN requires either no arguments (clear) or two arguments (pattern and send-string/label)",
                    column=first.column,
                    code="QM004",
                )
            else:
                check_nonempty_string(line_no, tokens[1], "WHEN")
                if tokens[2].kind == "STRING":
                    check_nonempty_string(line_no, tokens[2], "WHEN")
                else:
                    check_label_target(line_no, tokens[2], "WHEN", allow_colon=False)
                check_trailing(line_no, tokens, 3, "WHEN")
                active_whens += 1
                if active_whens > MAX_WHENS:
                    add(
                        line_no,
                        "warning",
                        f"More than {MAX_WHENS} WHEN triggers registered without a clearing WHEN",
                        column=first.column,
                        code="QM090",
                    )

        elif cmd == "IF":
            if len(tokens) < 3:
                add(line_no, "error", "Incomplete IF statement", column=first.column, code="QM017")
            elif (
                tokens[1].kind == "WORD"
                and tokens[1].value.upper() in {f"${c}" for c in CONDITION_VARS}
            ):
                check_label_target(line_no, tokens[2], "IF")
                check_trailing(line_no, tokens, 3, "IF")
            else:
                if len(tokens) < 5:
                    add(
                        line_no,
                        "error",
                        "IF requires '<operand1> <op> <operand2> <label>' or '$CONDITION <label>'",
                        column=first.column,
                        code="QM170",
                    )
                else:
                    op1, op_tok, op2, lbl = tokens[1], tokens[2], tokens[3], tokens[4]
                    check_word_or_string(line_no, op1, "IF")
                    if op_tok.kind != "WORD" or op_tok.value not in IF_OPS:
                        add(
                            line_no,
                            "error",
                            f"Invalid IF operator '{op_tok.value}' (expected =, <>, <, >, <=, >=)",
                            column=op_tok.column,
                            code="QM170",
                        )
                    check_word_or_string(line_no, op2, "IF")
                    if op1.kind in ("WORD", "STRING") and op2.kind in ("WORD", "STRING") and op1.kind != op2.kind:
                        add(
                            line_no,
                            "warning",
                            "Mixed quoted and unquoted operands in IF; quote both operands consistently (QModem Pad_If quirk)",
                            column=op1.column,
                            code="QM_IF_MIXED_QUOTE",
                        )
                    check_label_target(line_no, lbl, "IF")
                    check_trailing(line_no, tokens, 5, "IF")

        elif cmd in ("GOTO", "GOSUB"):
            if len(tokens) < 2:
                add(line_no, "error", f"{cmd} requires a target label", column=first.column, code="QM002")
            else:
                check_label_target(line_no, tokens[1], cmd)
                check_trailing(line_no, tokens, 2, cmd)

        elif cmd == "EXIST":
            if len(tokens) < 3:
                add(line_no, "error", "EXIST requires a filename and target label", column=first.column, code="QM005")
            else:
                if tokens[1].kind != "WORD":
                    add(line_no, "error", "EXIST filename must be an unquoted WORD", column=tokens[1].column, code="QM005")
                check_label_target(line_no, tokens[2], "EXIST")
                check_trailing(line_no, tokens, 3, "EXIST")

        elif cmd == "SCRIPT":
            if len(tokens) < 2:
                add(line_no, "error", "SCRIPT requires a filename", column=first.column, code="QM005")
            else:
                if tokens[1].kind != "WORD":
                    add(line_no, "error", "SCRIPT filename must be an unquoted WORD", column=tokens[1].column, code="QM005")
                elif "$" not in tokens[1].value and search_dirs is not None:
                    resolved = resolve_script_path(tokens[1].value, search_dirs=search_dirs, default_exts=(".scr",))
                    if resolved is None:
                        add(
                            line_no,
                            "warning",
                            f"Referenced SCRIPT file '{tokens[1].value}' not found",
                            column=tokens[1].column,
                            code="QM010",
                        )
                if len(tokens) >= 3 and tokens[2].kind != "STRING":
                    add(line_no, "error", "SCRIPT parameter list must be a quoted STRING", column=tokens[2].column, code="QM004")
                check_trailing(line_no, tokens, 3, "SCRIPT")

        elif cmd in ("RETURN", "EXIT", "CLRSCR", "HANGUP"):
            check_trailing(line_no, tokens, 1, cmd)

        elif cmd == "BREAK":
            check_trailing(line_no, tokens, 1, cmd)
            add(line_no, "info", "BREAK is a serial UART signal (no-op over TCP/Telnet)", column=first.column, code="QM_PORTABILITY")

        elif cmd == "GETSCR":
            check_trailing(line_no, tokens, 1, cmd)
            getscr_depth += 1
            if getscr_depth > MAX_SCREEN_STACK:
                add(
                    line_no,
                    "warning",
                    f"GETSCR nesting depth exceeds {MAX_SCREEN_STACK} (Error 180 at runtime)",
                    column=first.column,
                    code="QM180",
                )

        elif cmd == "PUTSCR":
            check_trailing(line_no, tokens, 1, cmd)
            if getscr_depth > 0:
                getscr_depth -= 1

        elif cmd == "SYSTEM":
            if len(tokens) < 2:
                add(line_no, "error", "SYSTEM requires 'X' or 'Y'", column=first.column, code="QM005")
            else:
                if tokens[1].kind != "WORD" or tokens[1].value.upper() not in ("X", "Y"):
                    add(
                        line_no,
                        "error",
                        f"SYSTEM parameter must be 'X' or 'Y', got '{tokens[1].value}'",
                        column=tokens[1].column,
                        code="QM110",
                    )
                check_trailing(line_no, tokens, 2, "SYSTEM")

        elif cmd == "ASSIGN":
            if len(tokens) < 3:
                add(line_no, "error", "ASSIGN requires a variable name and a value", column=first.column, code="QM017")
            else:
                check_var_target(line_no, tokens[1], "ASSIGN", err_code="QM131")
                check_word_or_string(line_no, tokens[2], "ASSIGN")
                check_trailing(line_no, tokens, 3, "ASSIGN")

        elif cmd in ("INCR", "DECR"):
            if len(tokens) < 2:
                add(line_no, "error", f"{cmd} requires a variable name", column=first.column, code="QM005")
            else:
                check_var_target(line_no, tokens[1], cmd, err_code="QM131")
                check_trailing(line_no, tokens, 2, cmd)

        elif cmd in ("POP", "INKEY", "READFILE"):
            if len(tokens) < 2:
                add(line_no, "error", f"{cmd} requires a variable name", column=first.column, code="QM120")
            else:
                check_var_target(line_no, tokens[1], cmd, err_code="QM120" if cmd != "READFILE" else "QM131")
                check_trailing(line_no, tokens, 2, cmd)

        elif cmd in ("PUSH", "WRITEFILE"):
            if len(tokens) < 2:
                add(line_no, "error", f"{cmd} requires a WORD or STRING operand", column=first.column, code="QM017")
            else:
                check_word_or_string(line_no, tokens[1], cmd)
                check_trailing(line_no, tokens, 2, cmd)

        elif cmd in ("GET", "GETN", "GETR", "GETNR"):
            if len(tokens) < 3:
                add(line_no, "error", f"{cmd} requires a variable name and maximum length", column=first.column, code="QM120")
            else:
                check_var_target(line_no, tokens[1], cmd, err_code="QM120")
                check_expnum(line_no, tokens[2], cmd)
                check_trailing(line_no, tokens, 3, cmd)

        elif cmd == "GETX":
            if len(tokens) < 4:
                add(line_no, "error", "GETX requires a variable name, max length, and delimiter char", column=first.column, code="QM120")
            else:
                check_var_target(line_no, tokens[1], "GETX", err_code="QM120")
                check_expnum(line_no, tokens[2], "GETX")
                check_word_or_string(line_no, tokens[3], "GETX")
                if tokens[3].kind == "STRING" and tokens[3].value == "":
                    add(line_no, "error", "GETX delimiter cannot be empty", column=tokens[3].column, code="QM003")
                check_trailing(line_no, tokens, 4, "GETX")

        elif cmd in ("DELAY", "PAUSE", "BEEP"):
            if len(tokens) < 2:
                add(line_no, "error", f"{cmd} requires an integer operand", column=first.column, code="QM007")
            else:
                check_expnum(line_no, tokens[1], cmd)
                check_trailing(line_no, tokens, 2, cmd)

        elif cmd == "WAITUNTIL":
            if len(tokens) < 2:
                add(line_no, "error", "WAITUNTIL requires a time string word (e.g., 04:00:00)", column=first.column, code="QM005")
            else:
                if tokens[1].kind != "WORD":
                    add(line_no, "error", "WAITUNTIL expects an unquoted time WORD", column=tokens[1].column, code="QM005")
                check_trailing(line_no, tokens, 2, "WAITUNTIL")

        elif cmd == "GOTOXY":
            if len(tokens) < 3:
                add(line_no, "error", "GOTOXY requires COL and ROW integers", column=first.column, code="QM007")
            else:
                check_expnum(line_no, tokens[1], "GOTOXY")
                check_expnum(line_no, tokens[2], "GOTOXY")
                check_trailing(line_no, tokens, 3, "GOTOXY")

        elif cmd == "COLOR":
            if len(tokens) < 2:
                add(line_no, "error", "COLOR requires an attribute integer (0..255)", column=first.column, code="QM007")
            else:
                check_expnum(line_no, tokens[1], "COLOR", min_val=0, max_val=255, range_sev="warning")
                check_trailing(line_no, tokens, 2, "COLOR")

        elif cmd == "COLORFG":
            if len(tokens) < 2:
                add(line_no, "error", "COLORFG requires a foreground integer (0..31)", column=first.column, code="QM007")
            else:
                check_expnum(line_no, tokens[1], "COLORFG", min_val=0, max_val=31, range_sev="warning")
                check_trailing(line_no, tokens, 2, "COLORFG")

        elif cmd == "COLORBG":
            if len(tokens) < 2:
                add(line_no, "error", "COLORBG requires a background integer (0..7)", column=first.column, code="QM007")
            else:
                check_expnum(line_no, tokens[1], "COLORBG", min_val=0, max_val=7, range_sev="warning")
                check_trailing(line_no, tokens, 2, "COLORBG")

        elif cmd in ("WINDOW", "BOX"):
            if len(tokens) < 5:
                add(line_no, "error", f"{cmd} requires C1 R1 C2 R2 coordinates", column=first.column, code="QM007")
            else:
                c1 = check_expnum(line_no, tokens[1], cmd, min_val=1, max_val=80, range_sev="warning")
                r1 = check_expnum(line_no, tokens[2], cmd, min_val=1, max_val=60, range_sev="warning")
                c2 = check_expnum(line_no, tokens[3], cmd, min_val=1, max_val=80, range_sev="warning")
                r2 = check_expnum(line_no, tokens[4], cmd, min_val=1, max_val=60, range_sev="warning")
                if c1 is not None and c2 is not None and c1 >= c2:
                    add(line_no, "warning", f"{cmd} requires C1 < C2 (got {c1}, {c2})", column=tokens[1].column, code="QM013")
                if r1 is not None and r2 is not None and r1 >= r2:
                    add(line_no, "warning", f"{cmd} requires R1 < R2 (got {r1}, {r2})", column=tokens[2].column, code="QM013")
                check_trailing(line_no, tokens, 5, cmd)

        elif cmd == "ATWRITE":
            if len(tokens) < 5:
                add(line_no, "error", "ATWRITE requires COL ROW ATTR STRING", column=first.column, code="QM007")
            else:
                check_expnum(line_no, tokens[1], "ATWRITE", min_val=1, max_val=255)
                check_expnum(line_no, tokens[2], "ATWRITE", min_val=1, max_val=255)
                check_expnum(line_no, tokens[3], "ATWRITE", min_val=0, max_val=255, range_sev="warning")
                check_nonempty_string(line_no, tokens[4], "ATWRITE")
                check_trailing(line_no, tokens, 5, "ATWRITE")

        elif cmd == "TURNON":
            if len(tokens) < 2:
                add(line_no, "error", "TURNON requires at least one flag keyword", column=first.column, code="QM030")
            else:
                for tok in tokens[1:]:
                    fl = tok.value.upper()
                    if fl in ("CAPTURE", "LOG"):
                        add(
                            line_no,
                            "error",
                            f"TURNON {fl} is invalid (use '{fl} <filename>' to open and 'TURNOFF {fl}' to close)",
                            column=tok.column,
                            code="QM030",
                        )
                    elif fl not in TURNON_FLAGS:
                        add(
                            line_no,
                            "error",
                            f"Invalid TURNON flag '{tok.value}'",
                            column=tok.column,
                            code="QM030",
                        )

        elif cmd == "TURNOFF":
            if len(tokens) < 2:
                add(line_no, "error", "TURNOFF requires at least one flag keyword", column=first.column, code="QM040")
            else:
                for tok in tokens[1:]:
                    fl = tok.value.upper()
                    if fl not in TURNOFF_FLAGS:
                        add(
                            line_no,
                            "error",
                            f"Invalid TURNOFF flag '{tok.value}'",
                            column=tok.column,
                            code="QM040",
                        )

        elif cmd == "FLUSH":
            if len(tokens) < 2:
                add(line_no, "error", "FLUSH requires KBD, COM, or ALL", column=first.column, code="QM080")
            else:
                if tokens[1].kind != "WORD" or tokens[1].value.upper() not in FLUSH_TARGETS:
                    add(
                        line_no,
                        "error",
                        f"FLUSH parameter must be KBD, COM, or ALL, got '{tokens[1].value}'",
                        column=tokens[1].column,
                        code="QM080",
                    )
                check_trailing(line_no, tokens, 2, "FLUSH")

        elif cmd == "DEBUG":
            if len(tokens) < 2:
                add(line_no, "error", "DEBUG requires ON or OFF", column=first.column, code="QM070")
            else:
                if tokens[1].kind != "WORD" or tokens[1].value.upper() not in ("ON", "OFF"):
                    add(
                        line_no,
                        "error",
                        f"DEBUG parameter must be ON or OFF, got '{tokens[1].value}'",
                        column=tokens[1].column,
                        code="QM070",
                    )
                check_trailing(line_no, tokens, 2, "DEBUG")

        elif cmd == "HOST":
            if len(tokens) < 2:
                add(line_no, "error", "HOST requires SINGLE or REPEAT", column=first.column, code="QM182")
            else:
                if tokens[1].kind != "WORD" or tokens[1].value.upper() not in ("SINGLE", "REPEAT"):
                    add(
                        line_no,
                        "error",
                        f"HOST parameter must be SINGLE or REPEAT, got '{tokens[1].value}'",
                        column=tokens[1].column,
                        code="QM182",
                    )
                check_trailing(line_no, tokens, 2, "HOST")
            add(line_no, "info", "HOST mode is not supported in bbsterm (no-op)", column=first.column, code="QM_PORTABILITY")

        elif cmd == "EGA":
            if len(tokens) < 2:
                add(line_no, "error", "EGA requires 25, 43, or 50", column=first.column, code="QM200")
            else:
                val = _parse_int_strict(tokens[1].value) if tokens[1].kind == "WORD" else None
                if "$" not in tokens[1].value and val not in EGA_VALID:
                    add(
                        line_no,
                        "error",
                        f"EGA/VGA value must be 25, 43, or 50, got '{tokens[1].value}'",
                        column=tokens[1].column,
                        code="QM200",
                    )
                check_trailing(line_no, tokens, 2, "EGA")
            add(line_no, "info", "EGA video mode switching is a no-op in bbsterm", column=first.column, code="QM_PORTABILITY")

        elif cmd == "OPENFILE":
            saw_openfile = True
            if len(tokens) < 3:
                add(line_no, "error", "OPENFILE requires FILENAME and READ|REWRITE|APPEND", column=first.column, code="QM210")
            else:
                if tokens[1].kind != "WORD":
                    add(line_no, "error", "OPENFILE filename must be an unquoted WORD", column=tokens[1].column, code="QM005")
                if tokens[2].kind != "WORD" or tokens[2].value.upper() not in OPENFILE_MODES:
                    add(
                        line_no,
                        "error",
                        f"Invalid OPENFILE mode '{tokens[2].value}' (expected READ, REWRITE, or APPEND)",
                        column=tokens[2].column,
                        code="QM210",
                    )
                check_trailing(line_no, tokens, 3, "OPENFILE")

        elif cmd == "CLOSEFILE":
            saw_closefile = True
            check_trailing(line_no, tokens, 1, "CLOSEFILE")

        elif cmd == "SETCOMM":
            if len(tokens) < 2:
                add(line_no, "error", "SETCOMM requires at least one serial parameter", column=first.column, code="QM009")
            else:
                for tok in tokens[1:]:
                    if tok.kind != "WORD" or ("$" not in tok.value and tok.value.upper() not in SETCOMM_VALID):
                        add(
                            line_no,
                            "error",
                            f"Invalid SETCOMM parameter '{tok.value}'",
                            column=tok.column,
                            code="QM009",
                        )
            add(line_no, "info", "SETCOMM is a serial UART setting (no-op over TCP/Telnet)", column=first.column, code="QM_PORTABILITY")

        elif cmd == "GRAPHICS":
            if len(tokens) < 2:
                add(line_no, "error", "GRAPHICS requires an emulation mode", column=first.column, code="QM031")
            else:
                mode = tokens[1].value.upper()
                if tokens[1].kind != "WORD" or ("$" not in tokens[1].value and mode not in GRAPHICS_MODES):
                    add(
                        line_no,
                        "error",
                        f"Invalid GRAPHICS mode '{tokens[1].value}'",
                        column=tokens[1].column,
                        code="QM031",
                    )
                elif mode not in SUPPORTED_GRAPHICS:
                    add(
                        line_no,
                        "info",
                        f"GRAPHICS {mode} is not natively emulated in bbsterm",
                        column=tokens[1].column,
                        code="QM_PORTABILITY",
                    )
                check_trailing(line_no, tokens, 2, "GRAPHICS")

        elif cmd == "PORT":
            if len(tokens) < 2:
                add(line_no, "error", "PORT requires COM1..COM8 or ISI1..ISI8", column=first.column, code="QM160")
            else:
                val = tokens[1].value.upper()
                if tokens[1].kind != "WORD" or ("$" not in tokens[1].value and val not in PORT_VALID):
                    extra = " (note: QModem 4.51 requires COM1..COM8, not bare digits)" if val.isdigit() else ""
                    add(
                        line_no,
                        "error",
                        f"Invalid PORT selection '{tokens[1].value}'{extra}",
                        column=tokens[1].column,
                        code="QM160",
                    )
                check_trailing(line_no, tokens, 2, "PORT")
            add(line_no, "info", "PORT is a serial UART setting (no-op over TCP/Telnet)", column=first.column, code="QM_PORTABILITY")

        elif cmd in ("CAPTURE", "LOG"):
            code = "QM050" if cmd == "CAPTURE" else "QM053"
            if len(tokens) < 2 or tokens[1].kind != "WORD":
                add(line_no, "error", f"{cmd} requires an unquoted filename WORD", column=first.column, code=code)
            else:
                check_trailing(line_no, tokens, 2, cmd)

        elif cmd in ("LOADFON", "LOADKEY"):
            code = "QM051" if cmd == "LOADFON" else "QM052"
            if len(tokens) < 2 or tokens[1].kind != "WORD":
                add(line_no, "error", f"{cmd} requires an unquoted filename WORD", column=first.column, code=code)
            else:
                check_trailing(line_no, tokens, 2, cmd)
            add(line_no, "info", f"{cmd} is not supported in bbsterm (no-op)", column=first.column, code="QM_PORTABILITY")

        elif cmd == "FKEY":
            if len(tokens) < 2:
                add(line_no, "error", "FKEY requires an integer macro index (1..48)", column=first.column, code="QM007")
            else:
                check_expnum(line_no, tokens[1], "FKEY", min_val=1, max_val=48)
                check_trailing(line_no, tokens, 2, "FKEY")
            add(line_no, "info", "FKEY macro playback is not supported in bbsterm (no-op)", column=first.column, code="QM_PORTABILITY")

        elif cmd == "DRIVE":
            if len(tokens) < 2:
                add(line_no, "error", "DRIVE requires a drive letter A..Z", column=first.column, code="QM005")
            else:
                d = tokens[1].value.rstrip(":").upper()
                if "$" not in tokens[1].value and (len(d) != 1 or not ("A" <= d <= "Z")):
                    add(
                        line_no,
                        "error",
                        f"DRIVE letter A..Z expected, got '{tokens[1].value}'",
                        column=tokens[1].column,
                        code="QM008",
                    )
                check_trailing(line_no, tokens, 2, "DRIVE")
            add(line_no, "info", "DRIVE is DOS-specific and sets $FAIL in bbsterm", column=first.column, code="QM_PORTABILITY")

        elif cmd == "CHDIR":
            if len(tokens) < 2 or tokens[1].kind not in ("WORD", "LABEL"):
                add(line_no, "error", "CHDIR requires a directory path", column=first.column, code="QM005")
            else:
                check_trailing(line_no, tokens, 2, "CHDIR")

        elif cmd == "EDIT":
            check_trailing(line_no, tokens, 2, "EDIT")
            add(line_no, "info", "EDIT is not supported in bbsterm (no-op)", column=first.column, code="QM_PORTABILITY")

        elif cmd in ("DOWNLOAD", "DOWNLD", "UPLOAD", "UPLD"):
            is_up = cmd in ("UPLOAD", "UPLD")
            if len(tokens) < 2 or tokens[1].kind != "WORD":
                add(line_no, "error", f"{cmd} requires a protocol key", column=first.column, code="QM005")
            elif len(tokens) < 3 or tokens[2].kind not in ("WORD", "LABEL"):
                add(
                    line_no,
                    "error",
                    f"{cmd} requires a filename or path",
                    column=first.column,
                    code="QM006" if is_up else "QM001",
                )
            else:
                proto = tokens[1].value.upper()
                if proto == "A":
                    opts_spec = UPLOAD_ASCII_OPTS if is_up else DOWNLOAD_ASCII_OPTS
                    err_c = "QM014" if is_up else "QM015"
                    for opt in tokens[3:]:
                        if opt.kind != "WORD" or "=" not in opt.value:
                            add(line_no, "error", f"Invalid {cmd} ASCII option '{opt.value}'", column=opt.column, code=err_c)
                            continue
                        k, v = opt.value.split("=", 1)
                        ku, vu = k.upper(), v.upper()
                        if ku not in opts_spec:
                            add(line_no, "error", f"Unknown {cmd} ASCII option '{k}'", column=opt.column, code=err_c)
                        else:
                            allowed = opts_spec[ku]
                            if allowed is not None and "$" not in v and vu not in allowed:
                                add(
                                    line_no,
                                    "error",
                                    f"Invalid value '{v}' for {cmd} option {ku}",
                                    column=opt.column,
                                    code=err_c,
                                )
                            elif ku in ("PACESPEED", "EOLCH") and "$" not in v and _parse_int_strict(v) is None:
                                add(
                                    line_no,
                                    "error",
                                    f"Integer expected for {cmd} option {ku}",
                                    column=opt.column,
                                    code=err_c,
                                )
                elif is_up and tokens[-1].value == "_":
                    in_upload_cont = True
            add(
                line_no,
                "info",
                f"{cmd} file transfer is not supported in telnet-only bbsterm and will set $FAIL",
                column=first.column,
                code="QM_PORTABILITY",
            )

        elif cmd in ("NOTE", "STAMP"):
            # Free-form text after keyword
            pass

    if saw_openfile and not saw_closefile:
        add(
            max(1, len(raw_lines)),
            "warning",
            "OPENFILE is used without a matching CLOSEFILE (file will be auto-closed on script exit)",
            code="QM_UNCLOSED_FILE",
        )

    if strict:
        diags = [
            Diagnostic(
                file=d.file,
                line=d.line,
                severity="error" if d.severity == "warning" else d.severity,
                message=d.message,
                column=d.column,
                code=d.code,
            )
            for d in diags
        ]

    return CheckResult(dialect="qmodem", path=filename, diagnostics=diags)


# ---------------------------------------------------------------------------
# Cooperative Runtime Interpreter
# ---------------------------------------------------------------------------


class QModemRunner(ScriptRunner):
    """Cooperative QModem 4.5x (.SCR) interpreter driven by ScriptHost."""

    dialect = "qmodem"

    def __init__(
        self,
        host: ScriptHost,
        script_path: str | Path,
        args: list[str] | None = None,
        search_dirs: list[Path] | None = None,
        *,
        _source: str | None = None,
    ) -> None:
        self.host = host
        self.script_path = str(script_path)
        self._init_source = _source
        self._init_args = list(args) if args else []
        self._search_dirs = list(search_dirs) if search_dirs else []

        self.finished = False
        self.aborted = False
        self.error_message: str | None = None
        self.current_wait = WaitRequest(kind="none")

        # Variables: 0..9 + up to 60 user STRING variables (declaration order)
        self.vars: dict[str, str] = {str(i): "" for i in range(10)}
        for idx, val in enumerate(self._init_args[:10]):
            self.vars[str(idx)] = str(val)
        self.user_var_names: list[str] = []

        # Call stack (GOSUB + SCRIPT, max 20) & value stack (PUSH/POP, max 40)
        self._current_script: _ScriptUnit | None = None
        self._pc: int = 0
        self._call_stack: list[tuple[_ScriptUnit, int]] = []
        self._value_stack: list[str] = []

        # Active flags & settings
        self.case_sensitive: bool = False
        self.eight_bit: bool = bool(host.get_option("eight_bit", True))
        self.local_echo: bool = bool(host.get_option("local_echo", False))
        self.online_check: bool = False
        self.noise: bool = bool(host.get_option("bell", True))
        self.debug_mode: bool = False
        self.flags: dict[str, bool] = {}

        # Status & timing
        self.script_success: bool = True
        self.timeout_secs: int = DEFAULT_TIMEOUT_SECS
        self.timeout_label: str = ""

        # Matching & WHEN triggers
        self._matcher = StreamMatcher(max_len=512)
        self._whens: list[_WhenEntry] = []

        # Resources auto-cleaned on exit
        self._open_file: TextIO | None = None
        self._open_file_mode: str | None = None
        self._screen_depth: int = 0

        # Cooperative execution state
        self._state: Literal[
            "running", "pending_out", "waitfor", "delay", "waituntil", "input", "yield", "done"
        ] = "running"
        self._pending_out: deque[tuple[str, Any]] = deque()
        self._pending_out_deadline: float | None = None
        self._pending_out_return_waitfor: bool = False
        self._waitfor_pattern: bytes = b""
        self._waitfor_deadline: float | None = None
        self._delay_deadline: float | None = None
        self._delay_render_remote: bool = True
        self._waituntil_target: str = ""
        self._input_state: _InputState | None = None
        self._in_upload_cont: bool = False

    @classmethod
    def from_source(
        cls,
        host: ScriptHost,
        source: str,
        filename: str = "<script>",
        args: list[str] | None = None,
        search_dirs: list[Path] | None = None,
    ) -> QModemRunner:
        """Create a runner directly from in-memory QModem source text."""
        return cls(
            host=host,
            script_path=filename,
            args=args,
            search_dirs=search_dirs,
            _source=source,
        )

    # --- Public ScriptRunner lifecycle ---

    def start(self) -> WaitRequest:
        if self.finished:
            return self.current_wait
        try:
            if self._init_source is not None:
                lines = self._init_source.splitlines()
                unit = _ScriptUnit(
                    path=self.script_path,
                    directory=None,
                    lines=lines,
                    labels=_index_script_labels(lines),
                )
            else:
                unit = self._load_script_file(Path(self.script_path))
        except QModemError as exc:
            return self._fail(str(exc))

        self._current_script = unit
        self._pc = 0
        self._state = "running"
        return self._pump()

    def on_remote_byte(self, b: int) -> WaitRequest:
        if self.finished:
            return self.current_wait

        if self._state == "waitfor":
            return self._handle_waitfor_byte(b)

        if self._state == "input" and self._input_state is not None:
            if self._input_state.allow_remote:
                return self._handle_input_byte(b, from_remote=True)
            return self.current_wait

        # Keep rolling matcher fed during non-WAITFOR states if needed (reset on WAITFOR/SEND)
        return self.current_wait

    def on_key_byte(self, b: int) -> WaitRequest:
        if self.finished:
            return self.current_wait

        if self._state == "input" and self._input_state is not None:
            return self._handle_input_byte(b, from_remote=False)

        if self._state == "waitfor":
            # Forward local keystrokes to remote during WAITFOR
            if self.host.is_online():
                self.host.send_remote(bytes([b & 0xFF]))
            return self.current_wait

        return self.current_wait

    def on_tick(self, now: float) -> WaitRequest:
        if self.finished:
            return self.current_wait

        if self._state == "pending_out":
            # Check if an underlying WAITFOR timed out during a Type 1 WHEN ^~ pause
            if (
                self._pending_out_return_waitfor
                and self._waitfor_deadline is not None
                and now >= self._waitfor_deadline
            ):
                self._pending_out.clear()
                self._pending_out_deadline = None
                self._pending_out_return_waitfor = False
                return self._handle_waitfor_timeout()

            if self._pending_out_deadline is not None and now >= self._pending_out_deadline:
                self._pending_out_deadline = None
                return self._drain_pending_out()
            return self.current_wait

        if self._state == "waitfor":
            if self._waitfor_deadline is not None and now >= self._waitfor_deadline:
                return self._handle_waitfor_timeout()
            return self.current_wait

        if self._state == "delay":
            if self._delay_deadline is not None and now >= self._delay_deadline:
                self._delay_deadline = None
                self._state = "running"
                return self._pump()
            return self.current_wait

        if self._state == "waituntil":
            if self._format_time(self.host.wall_clock()) == self._waituntil_target:
                self._state = "running"
                return self._pump()
            self.current_wait = WaitRequest(
                kind="delay",
                deadline=now + 0.15,
                render_remote=True,
            )
            return self.current_wait

        if self._state == "yield":
            self._state = "running"
            return self._pump()

        return self.current_wait

    def on_disconnect(self) -> WaitRequest:
        if self.finished:
            return self.current_wait
        if self._state == "input" and self._input_state is not None and self.online_check:
            target = self._input_state.target_var
            self.vars[target] = "_OFFLINE_"
            self._input_state = None
            self.host.set_keyboard_capture(False)
            self._state = "running"
            return self._pump()
        return self.current_wait

    def abort(self, reason: str = "Aborted by operator") -> None:
        self.aborted = True
        self.error_message = reason
        self.finished = True
        self._state = "done"
        self.current_wait = WaitRequest(kind="done")
        self.cleanup()
        self.host.status_message(f"[qmodem] {reason}")

    def cleanup(self) -> None:
        self._close_open_file()
        while self._screen_depth > 0:
            self.host.pop_screen()
            self._screen_depth -= 1
        self.host.set_keyboard_capture(False)
        self._pending_out.clear()
        self._pending_out_deadline = None
        self._input_state = None

    # --- Internal helpers ---

    def _encoding(self) -> str:
        return "cp437" if self.host.get_option("cp437", True) else "utf-8"

    def _encode_bytes(self, text: str) -> bytes:
        return text.encode(self._encoding(), errors="replace")

    def _decode_byte(self, b: int) -> str:
        return bytes([b & 0xFF]).decode(self._encoding(), errors="replace")

    def _format_date(self, dt: datetime) -> str:
        return dt.strftime("%m-%d-%y")

    def _format_time(self, dt: datetime) -> str:
        return dt.strftime("%H:%M:%S")

    def _effective_search_dirs(self) -> list[Path]:
        dirs: list[Path] = []
        if self._current_script is not None and self._current_script.directory is not None:
            dirs.append(self._current_script.directory)
        info = self.host.get_connection_info()
        scpath = info.get("script_dir", "")
        if scpath:
            p = Path(str(scpath))
            if p not in dirs:
                dirs.append(p)
        for d in self._search_dirs:
            if d not in dirs:
                dirs.append(d)
        return dirs

    def _load_script_file(self, path: Path) -> _ScriptUnit:
        if not path.is_file():
            raise QModemError(10, f"SCRIPT Filename not found: {path}")
        try:
            text = _read_script_text(path)
        except OSError as exc:
            raise QModemError(230, f"ERROR Opening Script File '{path}': {exc}") from exc
        lines = text.splitlines()
        return _ScriptUnit(
            path=str(path),
            directory=path.parent,
            lines=lines,
            labels=_index_script_labels(lines),
        )

    def _finish(self, error: str | None = None) -> WaitRequest:
        self.finished = True
        self._state = "done"
        if error is not None:
            self.error_message = error
        self.cleanup()
        self.current_wait = WaitRequest(kind="done")
        return self.current_wait

    def _fail(self, message: str) -> WaitRequest:
        self.host.status_message(f"[qmodem] {message}")
        return self._finish(error=message)

    def _close_open_file(self) -> None:
        if self._open_file is not None:
            try:
                self._open_file.close()
            except OSError:
                pass
            self._open_file = None
            self._open_file_mode = None

    def _resolve_system_var(self, name: str) -> tuple[str, bool]:
        """Return (value, is_raw_unprotected)."""
        if name == "ONLINE":
            return ('"0" = "0"' if self.host.is_online() else '"0" = "1"'), True
        if name == "OFFLINE":
            return ('"0" = "0"' if not self.host.is_online() else '"0" = "1"'), True
        if name == "SUCCESS":
            return ('"0" = "0"' if self.script_success else '"0" = "1"'), True
        if name == "FAIL":
            return ('"0" = "0"' if not self.script_success else '"0" = "1"'), True
        if name == "INKEY":
            return ('"1" = "1"' if self.host.has_key_waiting() else '"1" = "0"'), True

        dt = self.host.wall_clock()
        if name == "DATE":
            return self._format_date(dt), False
        if name == "TIME":
            return self._format_time(dt), False
        if name == "ATTR":
            return str(self.host.get_color_attr()), False
        if name == "WHEREX":
            return str(self.host.get_cursor_xy()[0]), False
        if name == "WHEREY":
            return str(self.host.get_cursor_xy()[1]), False
        cols, rows = self.host.get_term_size()
        if name == "LAST_ROW":
            return str(max(1, rows - 1)), False
        if name == "LAST_COL":
            return str(cols), False

        info = self.host.get_connection_info()
        mapping = {
            "DLPATH": str(info.get("download_dir", "")),
            "ULPATH": str(info.get("upload_dir", "")),
            "SCPATH": str(info.get("script_dir", "")),
            "BOARD": str(info.get("board", "")),
            "NUMBER": str(info.get("number", "")),
            "PASSWORD": str(info.get("password", "")),
            "SCRIPT": str(info.get("script", "") or self.script_path),
            "PROTOCOL": str(info.get("protocol", "")),
            "SPEED": str(info.get("speed", "")),
            "COM": str(info.get("com", "8-N-1")),
            "NOTEFILE": str(info.get("notefile", "")),
            # QmodemPro 1.5x extensions
            "USERID": str(info.get("userid", info.get("user", ""))),
            "MEMO": str(info.get("memo", "")),
            "GETMAIL": str(info.get("getmail", "")),
            "SENDMAIL": str(info.get("sendmail", "")),
            "QWKPATH": str(info.get("qwk_dir", info.get("qwkpath", ""))),
            "REPPATH": str(info.get("rep_dir", info.get("reppath", ""))),
            "KEYFILE": str(info.get("keyfile", "")),
            "PACKET": str(info.get("packet", "")),
        }
        return mapping.get(name, ""), False

    def _substitute_vars(self, line: str) -> str:
        """Stage 2: '$' substitution with $$ literal, sysvars, $0..$9, user vars."""
        if "$" not in line:
            return line
        code_part, comment_part = _split_comment_raw(line)
        if "$" not in code_part:
            return line

        out: list[str] = []
        i = 0
        n = len(code_part)
        while i < n:
            ch = code_part[i]
            if ch != "$":
                out.append(ch)
                i += 1
                continue

            if i + 1 < n and code_part[i + 1] == "$":
                out.append(_SENTINEL)
                out.append("$")
                i += 2
                continue

            rest = code_part[i + 1 :]
            upper_rest = rest.upper()
            matched = False

            # 1. Core QModem 4.5x built-in system variables
            for sysv in sorted(CORE_SYSTEM_VARS, key=len, reverse=True):
                if upper_rest.startswith(sysv):
                    val, is_raw = self._resolve_system_var(sysv)
                    out.append(val if is_raw else _protect_value(val))
                    i += 1 + len(sysv)
                    matched = True
                    break
            if matched:
                continue

            # 2. Pre-defined positional variables $0..$9
            if rest and rest[0] in DIGIT_VARS:
                out.append(_protect_value(self.vars[rest[0]]))
                i += 2
                continue

            # 3. User STRING variables in declaration order by prefix match
            for uvar in self.user_var_names:
                if upper_rest.startswith(uvar):
                    out.append(_protect_value(self.vars[uvar]))
                    i += 1 + len(uvar)
                    matched = True
                    break
            if matched:
                continue

            # 4. QmodemPro 1.5x extension system variables (only when not shadowed by user STRING)
            for sysv in sorted(QMODEMPRO_SYSTEM_VARS, key=len, reverse=True):
                if upper_rest.startswith(sysv):
                    val, is_raw = self._resolve_system_var(sysv)
                    out.append(val if is_raw else _protect_value(val))
                    i += 1 + len(sysv)
                    matched = True
                    break
            if matched:
                continue

            raise QModemError(252, f"Invalid Substitute VARIABLE near '${rest[:16]}'")

        return "".join(out) + comment_part

    def _require_var(self, tok: Token, err_code: int = 131) -> str:
        if tok.kind != "WORD":
            raise QModemError(err_code, f"STRING VARIABLE expected, got {tok.kind}")
        name = tok.value.upper()
        if name in CORE_SYSTEM_VAR_SET or (
            name in QMODEMPRO_SYSTEM_VAR_SET and name not in self.vars
        ):
            raise QModemError(err_code, f"Cannot modify read-only system variable '{name}'")
        if name not in self.vars:
            raise QModemError(err_code, f"STRING not defined: '{name}'")
        return name

    def _require_expnum(self, tok: Token) -> int:
        if tok.kind != "WORD":
            raise QModemError(7, "INTEGER expected")
        val = _parse_int_strict(tok.value)
        if val is None or val < 0:
            raise QModemError(7, f"INTEGER expected, got '{tok.value}'")
        return val

    def _require_nonempty_string(self, tok: Token) -> str:
        if tok.kind != "STRING":
            raise QModemError(4, "STRING expected")
        if tok.value == "":
            raise QModemError(3, "STRING length 0")
        return tok.value

    def _require_label_name(self, tok: Token, *, allow_colon: bool = True) -> str:
        if tok.kind == "KEYWORD":
            raise QModemError(16, f"Target LABEL cannot be a KEYWORD: '{tok.value}'")
        if tok.kind == "LABEL":
            if not allow_colon:
                raise QModemError(2, "WORD or LABEL expected without colon")
            name = tok.value[:-1].upper()
        elif tok.kind == "WORD":
            name = tok.value.upper()
        else:
            raise QModemError(2, "WORD or LABEL expected")
        if name in KEYWORDS:
            raise QModemError(16, f"Target LABEL cannot be a KEYWORD: '{name}'")
        return name

    def _goto_label(self, label_name: str) -> None:
        assert self._current_script is not None
        target = self._current_script.labels.get(label_name.upper())
        if target is None:
            raise QModemError(20, f"LABEL not found: '{label_name}'")
        self._pc = target

    # --- Cooperative output queue (handles ^~ 600ms pauses and SEND PACE=ms) ---

    def _enqueue_send(
        self,
        text: str,
        *,
        pace_ms: int = 0,
        return_to_waitfor: bool = False,
    ) -> WaitRequest | None:
        chunks = _expand_output_chunks(text)
        self._pending_out_return_waitfor = return_to_waitfor

        if pace_ms > 0:
            pace_sec = pace_ms / 1000.0
            first_byte = True
            for kind, val in chunks:
                if kind == "delay":
                    self._pending_out.append(("delay", val))
                else:
                    data = self._encode_bytes(val)
                    for b in data:
                        if first_byte:
                            self._pending_out.append(("delay", pace_sec))
                            first_byte = False
                        self._pending_out.append(("send_remote_byte", bytes([b])))
                        self._pending_out.append(("delay", pace_sec))
        else:
            for kind, val in chunks:
                if kind == "delay":
                    self._pending_out.append(("delay", val))
                else:
                    self._pending_out.append(("send_remote_text", val))

        return self._drain_pending_out()

    def _enqueue_output(
        self,
        op: Literal["local", "both", "note", "atwrite"],
        text: str,
        *,
        append_crlf: bool = False,
        at_params: tuple[int, int, int] | None = None,
    ) -> WaitRequest | None:
        chunks = _expand_output_chunks(text)
        self._pending_out_return_waitfor = False
        for kind, val in chunks:
            if kind == "delay":
                self._pending_out.append(("delay", val))
            elif op == "local":
                self._pending_out.append(("write_local", val))
            elif op == "both":
                self._pending_out.append(("write_both", val))
            elif op == "note":
                self._pending_out.append(("write_note", val))
            elif op == "atwrite":
                assert at_params is not None
                col, row, attr = at_params
                self._pending_out.append(("atwrite", (col, row, attr, val)))
                at_params = (col + len(val), row, attr)
        if append_crlf:
            if op == "local":
                self._pending_out.append(("write_local", "\r\n"))
            elif op == "both":
                self._pending_out.append(("write_both", "\r\n"))
            elif op == "note":
                self._pending_out.append(("write_note", "\r\n"))
        return self._drain_pending_out()

    def _drain_pending_out(self) -> WaitRequest | None:
        """Process pending output actions until a cooperative delay or completion."""
        while self._pending_out:
            action, payload = self._pending_out.popleft()
            if action == "delay":
                delay_secs = float(payload)
                now = self.host.now()
                deadline = now + delay_secs
                self._pending_out_deadline = deadline
                self._state = "pending_out"
                effective_deadline = deadline
                if self._pending_out_return_waitfor and self._waitfor_deadline is not None:
                    effective_deadline = min(deadline, self._waitfor_deadline)
                self.current_wait = WaitRequest(
                    kind="delay",
                    deadline=effective_deadline,
                    render_remote=True,
                )
                return self.current_wait

            if action == "send_remote_text":
                data = self._encode_bytes(payload)
                self.host.send_remote(data)
                if self.local_echo:
                    self.host.write_local(payload)
            elif action == "send_remote_byte":
                self.host.send_remote(payload)
                if self.local_echo:
                    self.host.write_local(self._decode_byte(payload[0]))
            elif action == "write_local":
                self.host.write_local(payload)
            elif action == "write_both":
                if self.host.is_online():
                    self.host.send_remote(self._encode_bytes(payload))
                self.host.write_local(payload)
            elif action == "write_note":
                self.host.write_local(payload)
                self.host.write_capture_note(payload)
            elif action == "atwrite":
                col, row, attr, text_chunk = payload
                self.host.at_write(col, row, attr, text_chunk)

        # Output queue drained!
        if self._pending_out_return_waitfor:
            self._pending_out_return_waitfor = False
            self._state = "waitfor"
            self.current_wait = WaitRequest(
                kind="remote",
                deadline=self._waitfor_deadline,
                render_remote=True,
                forward_keys=True,
                capture_keys=False,
            )
            return self.current_wait

        if self._state == "pending_out":
            self._state = "running"
            return self._pump()
        return None

    # --- WAITFOR & WHEN byte handling ---

    def _handle_waitfor_byte(self, b: int) -> WaitRequest:
        self._matcher.feed_byte(b, mask_7bit=not self.eight_bit)

        # Evaluate WHEN triggers in registration order BEFORE WAITFOR
        for entry in self._whens:
            if self._matcher.matches_suffix(
                entry.pattern_bytes,
                case_sensitive=entry.case_sensitive,
                respect_reset=True,
            ):
                if entry.send_text is not None:
                    # Type 1: send string, reset matcher, keep waiting (do NOT reset timeout!)
                    self._matcher.reset()
                    req = self._enqueue_send(entry.send_text, return_to_waitfor=True)
                    assert req is not None
                    return req
                if entry.label is not None:
                    # Type 2: jump to label immediately (WHENs stay registered)
                    self._state = "running"
                    self._waitfor_deadline = None
                    try:
                        self._goto_label(entry.label)
                    except QModemError as exc:
                        return self._fail(str(exc))
                    return self._pump()

        # Check WAITFOR target pattern
        if self._matcher.matches_suffix(
            self._waitfor_pattern,
            case_sensitive=self.case_sensitive,
            respect_reset=True,
        ):
            self._state = "running"
            self._waitfor_deadline = None
            return self._pump()

        return self.current_wait

    def _handle_waitfor_timeout(self) -> WaitRequest:
        self._waitfor_deadline = None
        if self.timeout_label:
            self._state = "running"
            try:
                self._goto_label(self.timeout_label)
            except QModemError as exc:
                return self._fail(str(exc))
            return self._pump()
        self.host.status_message("Script Timeout")
        return self._finish(error="Script Timeout")

    # --- Cooperative GET / GETN / GETR / GETNR / GETX / INKEY ---

    def _start_input(self, state: _InputState) -> WaitRequest | None:
        if self.online_check and not self.host.is_online():
            self.vars[state.target_var] = "_OFFLINE_"
            return None

        if state.mode == "GETX" and state.max_len <= 0:
            self.vars[state.target_var] = ""
            return None

        self._input_state = state
        self._state = "input"
        self.host.set_keyboard_capture(True)

        # Drain any already-queued bytes from host buffers before yielding
        while self._state == "input":
            kb = self.host.pop_key_byte()
            if kb is not None:
                self._consume_input_byte(kb, from_remote=False)
                continue
            if state.allow_remote:
                rb = self.host.pop_remote_byte()
                if rb is not None:
                    self._consume_input_byte(rb, from_remote=True)
                    continue
            break

        if self._state != "input":
            return None

        self.current_wait = WaitRequest(
            kind="remote_or_key" if state.allow_remote else "key",
            deadline=None,
            render_remote=True,
            forward_keys=False,
            capture_keys=True,
        )
        return self.current_wait

    def _consume_input_byte(self, b: int, *, from_remote: bool) -> bool:
        """Process one input byte. Returns True if input completed."""
        st = self._input_state
        if st is None:
            return True

        b &= 0xFF
        if st.mode == "INKEY":
            if b == 0x00:
                return False
            self.vars[st.target_var] = self._decode_byte(b)
            self._finish_input()
            return True

        if st.mode == "GETX":
            if b == 0x00:
                return False
            ch = self._decode_byte(b)
            if b in (0x0D, 0x0A) or (st.delim_char is not None and ch == st.delim_char):
                self.vars[st.target_var] = "".join(st.buf)
                self._finish_input()
                return True
            if b in (0x08, 0x7F):
                if st.buf:
                    st.buf.pop()
                    if st.echo_local:
                        self.host.write_local("\x08 \x08")
                return False
            st.buf.append(ch)
            if st.echo_local:
                self.host.write_local(ch)
            if len(st.buf) >= st.max_len:
                self.vars[st.target_var] = "".join(st.buf)
                self._finish_input()
                return True
            return False

        # GET / GETN / GETR / GETNR
        if b in (0x0D, 0x0A):
            if st.echo_local:
                self.host.write_local("\r\n")
            if st.echo_remote and self.host.is_online():
                self.host.send_remote(b"\r\n")
            self.vars[st.target_var] = "".join(st.buf)
            self._finish_input()
            return True

        if b in (0x08, 0x7F):
            if st.buf:
                st.buf.pop()
                if st.echo_local:
                    self.host.write_local("\x08 \x08")
                if st.echo_remote and self.host.is_online():
                    self.host.send_remote(b"\x08 \x08")
            return False

        if b >= 0x20 and len(st.buf) < st.max_len:
            ch = self._decode_byte(b)
            st.buf.append(ch)
            if st.echo_local:
                self.host.write_local(ch)
            if st.echo_remote and self.host.is_online():
                self.host.send_remote(bytes([b]))
        return False

    def _finish_input(self) -> None:
        self._input_state = None
        self.host.set_keyboard_capture(False)
        self._state = "running"

    def _handle_input_byte(self, b: int, *, from_remote: bool) -> WaitRequest:
        if self._consume_input_byte(b, from_remote=from_remote):
            return self._pump()
        return self.current_wait

    # --- Main statement execution loop ---

    def _pump(self) -> WaitRequest:
        assert self._current_script is not None
        steps = 0

        while not self.finished:
            if steps >= MAX_STEPS_PER_PUMP:
                self._state = "yield"
                self.current_wait = WaitRequest(
                    kind="delay",
                    deadline=self.host.now(),
                    render_remote=True,
                )
                return self.current_wait

            unit = self._current_script
            if self._pc >= len(unit.lines):
                # Reached EOF (even inside a child SCRIPT without RETURN -> terminates)
                return self._finish()

            line_no = self._pc + 1
            raw_line = unit.lines[self._pc]
            self._pc += 1
            steps += 1

            try:
                wait_req = self._execute_line(raw_line, line_no)
            except QModemError as exc:
                if exc.line is None:
                    exc.line = line_no
                return self._fail(f"Line {exc.line}: Error {exc.code}: {exc.message}")

            if wait_req is not None:
                return wait_req

        return self.current_wait

    def _execute_line(self, raw_line: str, line_no: int) -> WaitRequest | None:
        line = _detab(raw_line)
        if not line.strip():
            self._in_upload_cont = False
            return None

        # Check quickly if this raw line is a pure label or comment before Stage 2
        stripped = line.lstrip(" ")
        if stripped.startswith(";"):
            return None

        # Pre-check standalone label line without running $ substitution (per spec §3)
        raw_tokens, _ = tokenize_line(line, allow_unterminated=True)
        if raw_tokens and raw_tokens[0].kind == "LABEL" and raw_tokens[0].value != ":":
            return None

        # Stage 2: '$' substitution
        sub_line = self._substitute_vars(line)
        # Stage 3: '^' control-character substitution
        ctrl_line = _control_substitute(sub_line)
        # Stage 4: Tokenization
        tokens, _ = tokenize_line(ctrl_line, is_upload=self._in_upload_cont)

        if self._in_upload_cont:
            self._in_upload_cont = bool(tokens) and tokens[-1].value == "_"
            return None

        if not tokens:
            return None

        first = tokens[0]
        if first.kind == "LABEL":
            return None

        cmd = first.value.upper()
        if cmd in QMODEMPRO_KEYWORDS:
            return self._exec_qmodempro(cmd, tokens)

        if first.kind != "KEYWORD" or cmd not in STATEMENT_KEYWORDS:
            raise QModemError(0, f"Invalid KEYWORD or TOKEN: '{first.value}'", line=line_no)

        return self._exec_command(cmd, tokens, ctrl_line)

    def _exec_qmodempro(self, cmd: str, tokens: list[Token]) -> WaitRequest | None:
        if cmd == "DELETEF":
            if len(tokens) < 2 or tokens[1].kind != "WORD":
                raise QModemError(5, "WORD expected")
            try:
                os.remove(tokens[1].value)
                self.script_success = True
            except OSError:
                self.script_success = False
            return None

        if cmd == "RENAMEF":
            if len(tokens) < 3 or tokens[1].kind != "WORD" or tokens[2].kind != "WORD":
                raise QModemError(5, "WORD expected")
            try:
                os.rename(tokens[1].value, tokens[2].value)
                self.script_success = True
            except OSError:
                self.script_success = False
            return None

        self.host.status_message(f"[qmodem] QmodemPro extension '{cmd}' not supported (no-op)")
        return None

    def _exec_command(
        self, cmd: str, tokens: list[Token], ctrl_line: str
    ) -> WaitRequest | None:
        # --- Remote I/O, Matching & WHEN ---
        if cmd == "SEND":
            if len(tokens) < 2:
                raise QModemError(4, "STRING expected")
            text = self._require_nonempty_string(tokens[1])
            pace_ms = 0
            if len(tokens) >= 3:
                opt = tokens[2]
                m = re.match(r"^PACE=([0-9]+)$", opt.value, re.IGNORECASE) if opt.kind == "WORD" else None
                if m is None:
                    raise QModemError(54, f"Invalid SEND keyword: '{opt.value}'")
                pace_ms = int(m.group(1))
                if pace_ms > 65535:
                    raise QModemError(54, f"Invalid SEND PACE value: {pace_ms}")
            self._matcher.reset()
            return self._enqueue_send(text, pace_ms=pace_ms)

        if cmd == "WAITFOR":
            if len(tokens) < 2:
                raise QModemError(4, "STRING expected")
            pattern = self._require_nonempty_string(tokens[1])
            self._matcher.reset()
            self._waitfor_pattern = self._encode_bytes(pattern)
            self._waitfor_deadline = self.host.now() + self.timeout_secs
            self._state = "waitfor"
            self.current_wait = WaitRequest(
                kind="remote",
                deadline=self._waitfor_deadline,
                render_remote=True,
                forward_keys=True,
                capture_keys=False,
            )
            return self.current_wait

        if cmd == "TIMEOUT":
            if len(tokens) < 2:
                raise QModemError(7, "INTEGER expected")
            self.timeout_secs = self._require_expnum(tokens[1])
            if len(tokens) >= 3:
                self.timeout_label = self._require_label_name(tokens[2])
            else:
                self.timeout_label = ""
            return None

        if cmd == "WHEN":
            if len(tokens) == 1:
                self._whens.clear()
                return None
            if len(tokens) < 3:
                raise QModemError(4, "STRING expected")
            recv_pat = self._require_nonempty_string(tokens[1])
            if len(self._whens) >= MAX_WHENS:
                raise QModemError(90, "Too many WHEN's defined")
            pat_bytes = self._encode_bytes(recv_pat)
            if tokens[2].kind == "STRING":
                send_str = self._require_nonempty_string(tokens[2])
                self._whens.append(
                    _WhenEntry(
                        pattern_bytes=pat_bytes,
                        case_sensitive=self.case_sensitive,
                        send_text=send_str,
                    )
                )
            else:
                lbl = self._require_label_name(tokens[2], allow_colon=False)
                self._whens.append(
                    _WhenEntry(
                        pattern_bytes=pat_bytes,
                        case_sensitive=self.case_sensitive,
                        label=lbl,
                    )
                )
            return None

        if cmd in ("WRITE", "WRITELN"):
            if len(tokens) < 2:
                raise QModemError(4, "STRING expected")
            text = self._require_nonempty_string(tokens[1])
            return self._enqueue_output("both", text, append_crlf=(cmd == "WRITELN"))

        if cmd == "FLUSH":
            if len(tokens) < 2 or tokens[1].kind != "WORD":
                raise QModemError(80, "FLUSH keyword not KBD, COM or ALL")
            target = tokens[1].value.upper()
            if target == "KBD":
                self.host.flush_keyboard()
            elif target == "COM":
                self.host.flush_remote()
                self._matcher.clear()
            elif target == "ALL":
                self.host.flush_keyboard()
                self.host.flush_remote()
                self._matcher.clear()
            else:
                raise QModemError(80, "FLUSH keyword not KBD, COM or ALL")
            return None

        if cmd == "BREAK":
            self.host.send_break()
            return None

        # --- Local & Remote Input ---
        if cmd in ("GET", "GETN", "GETR", "GETNR"):
            if len(tokens) < 2:
                raise QModemError(120, "STRING VARIABLE expected")
            var = self._require_var(tokens[1], err_code=120)
            if len(tokens) < 3:
                raise QModemError(7, "INTEGER expected")
            max_len = self._require_expnum(tokens[2])
            return self._start_input(
                _InputState(
                    mode=cmd,  # type: ignore[arg-type]
                    target_var=var,
                    max_len=max_len,
                    allow_remote=cmd in ("GETR", "GETNR"),
                    echo_local=True,
                    echo_remote=(cmd == "GETR"),
                )
            )

        if cmd == "GETX":
            if len(tokens) < 2:
                raise QModemError(120, "STRING VARIABLE expected")
            var = self._require_var(tokens[1], err_code=120)
            if len(tokens) < 3:
                raise QModemError(7, "INTEGER expected")
            max_len = self._require_expnum(tokens[2])
            if len(tokens) < 4 or tokens[3].kind not in ("WORD", "STRING"):
                raise QModemError(17, "WORD or STRING expected")
            if not tokens[3].value:
                raise QModemError(3, "STRING length 0")
            return self._start_input(
                _InputState(
                    mode="GETX",
                    target_var=var,
                    max_len=max_len,
                    delim_char=tokens[3].value[0],
                    allow_remote=True,
                    echo_local=True,
                    echo_remote=False,
                )
            )

        if cmd == "INKEY":
            if len(tokens) < 2:
                raise QModemError(120, "STRING VARIABLE expected")
            var = self._require_var(tokens[1], err_code=120)
            return self._start_input(
                _InputState(
                    mode="INKEY",
                    target_var=var,
                    max_len=1,
                    allow_remote=True,
                    echo_local=False,
                    echo_remote=False,
                )
            )

        # --- Control Flow ---
        if cmd == "GOTO":
            if len(tokens) < 2:
                raise QModemError(2, "WORD or LABEL expected")
            lbl = self._require_label_name(tokens[1])
            self._goto_label(lbl)
            return None

        if cmd == "GOSUB":
            if len(tokens) < 2:
                raise QModemError(2, "WORD or LABEL expected")
            lbl = self._require_label_name(tokens[1])
            if len(self._call_stack) >= MAX_CALL_STACK:
                raise QModemError(100, "SCRIPT/GOSUB nested too deep")
            assert self._current_script is not None
            self._call_stack.append((self._current_script, self._pc))
            self._goto_label(lbl)
            return None

        if cmd == "SCRIPT":
            if len(tokens) < 2 or tokens[1].kind != "WORD":
                raise QModemError(5, "WORD expected")
            if len(self._call_stack) >= MAX_CALL_STACK:
                raise QModemError(100, "SCRIPT/GOSUB nested too deep")
            target_name = tokens[1].value
            resolved = resolve_script_path(
                target_name,
                search_dirs=self._effective_search_dirs(),
                default_exts=(".scr",),
            )
            if resolved is None:
                raise QModemError(10, f"SCRIPT Filename not found: '{target_name}'")
            child = self._load_script_file(resolved)
            if len(tokens) >= 3:
                if tokens[2].kind != "STRING":
                    raise QModemError(4, "STRING expected")
                params = _parse_script_params(tokens[2].value)
                for i in range(10):
                    self.vars[str(i)] = params[i] if i < len(params) else ""
            assert self._current_script is not None
            self._call_stack.append((self._current_script, self._pc))
            self._current_script = child
            self._pc = 0
            return None

        if cmd == "RETURN":
            if not self._call_stack:
                return self._finish()
            unit, pc = self._call_stack.pop()
            self._current_script = unit
            self._pc = pc
            return None

        if cmd == "IF":
            if len(tokens) < 5:
                raise QModemError(17, "WORD or STRING expected")
            op1_tok, op_tok, op2_tok, lbl_tok = tokens[1], tokens[2], tokens[3], tokens[4]
            if op1_tok.kind not in ("WORD", "STRING") or op2_tok.kind not in ("WORD", "STRING"):
                raise QModemError(17, "WORD or STRING expected")
            if op_tok.kind != "WORD" or op_tok.value not in IF_OPS:
                raise QModemError(170, f"Invalid IF Opcode: '{op_tok.value}'")
            lbl = self._require_label_name(lbl_tok)
            if self._eval_if(op1_tok.value, op_tok.value, op2_tok.value):
                self._goto_label(lbl)
            return None

        if cmd == "EXIST":
            if len(tokens) < 2 or tokens[1].kind != "WORD":
                raise QModemError(5, "WORD expected")
            if len(tokens) < 3:
                raise QModemError(2, "WORD or LABEL expected")
            pattern = tokens[1].value
            lbl = self._require_label_name(tokens[2])
            if any(c in pattern for c in ("*", "?", "[")):
                exists = bool(glob.glob(pattern))
            else:
                exists = os.path.exists(pattern)
            if exists:
                self._goto_label(lbl)
            return None

        if cmd == "EXIT":
            return self._finish()

        if cmd == "SYSTEM":
            if len(tokens) < 2 or tokens[1].kind != "WORD":
                raise QModemError(5, "WORD expected")
            arg = tokens[1].value.upper()
            if arg not in ("X", "Y"):
                raise QModemError(110, 'SYSTEM parameter not "Y" or "X"')
            self.host.request_exit_app(code=0, hangup=(arg == "Y"))
            return self._finish()

        # --- Variables, Arithmetic & Stack ---
        if cmd == "STRING":
            for tok in tokens[1:]:
                if tok.kind == "KEYWORD":
                    raise QModemError(16, f"Target LABEL cannot be a KEYWORD: '{tok.value}'")
                if tok.kind != "WORD":
                    raise QModemError(5, "WORD expected")
                name = tok.value.upper()
                if name in DIGIT_VARS or name in self.vars:
                    continue
                if len(self.user_var_names) < MAX_USER_VARS:
                    self.user_var_names.append(name)
                    self.vars[name] = ""
            return None

        if cmd == "ASSIGN":
            if len(tokens) < 2:
                raise QModemError(5, "WORD expected")
            var = self._require_var(tokens[1], err_code=131)
            if len(tokens) < 3 or tokens[2].kind not in ("WORD", "STRING"):
                raise QModemError(17, "WORD or STRING expected")
            self.vars[var] = tokens[2].value
            return None

        if cmd in ("INCR", "DECR"):
            if len(tokens) < 2:
                raise QModemError(5, "WORD expected")
            var = self._require_var(tokens[1], err_code=131)
            cur = _parse_int_strict(self.vars[var])
            if cur is None:
                raise QModemError(190, "INTEGER value required for INCR or DECR")
            if cmd == "INCR":
                new_val = cur + 1 if cur < 32767 else 0
            else:
                new_val = cur - 1 if cur > 0 else 32767
            self.vars[var] = str(new_val)
            return None

        if cmd == "PUSH":
            if len(tokens) < 2 or tokens[1].kind not in ("WORD", "STRING"):
                raise QModemError(17, "WORD or STRING expected")
            if len(self._value_stack) >= MAX_PUSH_STACK:
                raise QModemError(185, "Too many PUSHes")
            self._value_stack.append(tokens[1].value)
            return None

        if cmd == "POP":
            if len(tokens) < 2:
                raise QModemError(5, "WORD expected")
            var = self._require_var(tokens[1], err_code=120)
            self.vars[var] = self._value_stack.pop() if self._value_stack else ""
            return None

        # --- Timing ---
        if cmd in ("DELAY", "PAUSE"):
            if len(tokens) < 2:
                raise QModemError(7, "INTEGER expected")
            ms = self._require_expnum(tokens[1])
            if ms <= 0:
                return None
            self._delay_deadline = self.host.now() + (ms / 1000.0)
            self._delay_render_remote = cmd == "PAUSE"
            self._state = "delay"
            self.current_wait = WaitRequest(
                kind="delay",
                deadline=self._delay_deadline,
                render_remote=self._delay_render_remote,
            )
            return self.current_wait

        if cmd == "WAITUNTIL":
            if len(tokens) < 2 or tokens[1].kind != "WORD":
                raise QModemError(5, "WORD expected")
            target = tokens[1].value
            if self._format_time(self.host.wall_clock()) == target:
                return None
            self._waituntil_target = target
            self._state = "waituntil"
            self.current_wait = WaitRequest(
                kind="delay",
                deadline=self.host.now() + 0.15,
                render_remote=True,
            )
            return self.current_wait

        # --- Display & UI ---
        if cmd in ("DISPLAY", "DISPLAYLN"):
            if len(tokens) < 2:
                raise QModemError(4, "STRING expected")
            text = self._require_nonempty_string(tokens[1])
            return self._enqueue_output("local", text, append_crlf=(cmd == "DISPLAYLN"))

        if cmd == "NOTE":
            note_text = _extract_free_text_after_cmd(ctrl_line, tokens[0])
            col, _row = self.host.get_cursor_xy()
            if col > 1:
                self.host.write_local("\r\n")
                self.host.write_capture_note("\r\n")
            return self._enqueue_output("note", note_text, append_crlf=True)

        if cmd == "ATWRITE":
            if len(tokens) < 5:
                raise QModemError(7, "INTEGER expected")
            col = self._require_expnum(tokens[1])
            row = self._require_expnum(tokens[2])
            attr = self._require_expnum(tokens[3])
            text = self._require_nonempty_string(tokens[4])
            max_cols, max_rows = self.host.get_term_size()
            if col < 1 or col > max_cols or row < 1 or row > max_rows:
                raise QModemError(13, "Off Screen Coordinates")
            return self._enqueue_output("atwrite", text, at_params=(col, row, attr & 0xFF))

        if cmd == "CLRSCR":
            self.host.clear_screen()
            return None

        if cmd == "GOTOXY":
            if len(tokens) < 3:
                raise QModemError(7, "INTEGER expected")
            col = self._require_expnum(tokens[1])
            row = self._require_expnum(tokens[2])
            self.host.goto_xy(col, row)
            return None

        if cmd == "COLOR":
            if len(tokens) < 2:
                raise QModemError(7, "INTEGER expected")
            attr = self._require_expnum(tokens[1])
            if 0 <= attr <= 255:
                self.host.set_color_attr(attr)
            return None

        if cmd == "COLORFG":
            if len(tokens) < 2:
                raise QModemError(7, "INTEGER expected")
            fg = self._require_expnum(tokens[1])
            if 0 <= fg <= 31:
                cur = self.host.get_color_attr()
                blink = 0x80 if (fg & 0x10) else 0
                self.host.set_color_attr((cur & 0x70) | (fg & 0x0F) | blink)
            return None

        if cmd == "COLORBG":
            if len(tokens) < 2:
                raise QModemError(7, "INTEGER expected")
            bg = self._require_expnum(tokens[1])
            if 0 <= bg <= 7:
                cur = self.host.get_color_attr()
                self.host.set_color_attr((cur & 0x8F) | (bg << 4))
            return None

        if cmd in ("WINDOW", "BOX"):
            if len(tokens) < 5:
                raise QModemError(7, "INTEGER expected")
            c1 = self._require_expnum(tokens[1])
            r1 = self._require_expnum(tokens[2])
            c2 = self._require_expnum(tokens[3])
            r2 = self._require_expnum(tokens[4])
            if c1 < c2 and r1 < r2:
                if cmd == "WINDOW":
                    self.host.set_window(c1, r1, c2, r2)
                else:
                    self.host.draw_box(c1, r1, c2, r2)
            return None

        if cmd == "GETSCR":
            if self._screen_depth >= MAX_SCREEN_STACK or not self.host.push_screen():
                raise QModemError(180, "GETSCR Nested too deep")
            self._screen_depth += 1
            return None

        if cmd == "PUTSCR":
            if self._screen_depth > 0:
                self.host.pop_screen()
                self._screen_depth -= 1
            return None

        if cmd == "BEEP":
            if len(tokens) < 2:
                raise QModemError(7, "INTEGER expected")
            freq = self._require_expnum(tokens[1])
            if self.noise:
                self.host.beep(freq, 150)
            return None

        # --- Connection & Settings ---
        if cmd == "DIAL":
            if len(tokens) < 2:
                raise QModemError(4, "STRING expected")
            target = self._require_nonempty_string(tokens[1])
            self.host.dial(target)
            return None

        if cmd == "HANGUP":
            self.host.hangup()
            self.script_success = not self.host.is_online()
            return None

        if cmd in ("TURNON", "TURNOFF"):
            on = cmd == "TURNON"
            allowed = TURNON_FLAGS if on else TURNOFF_FLAGS
            err_c = 30 if on else 40
            if len(tokens) < 2:
                raise QModemError(err_c, f"{cmd} Keyword(s) not found")
            for tok in tokens[1:]:
                fl = tok.value.upper()
                if fl not in allowed:
                    raise QModemError(err_c, f"{cmd} Keyword(s) not found: '{tok.value}'")
                self._apply_flag(fl, on)
            return None

        if cmd == "GRAPHICS":
            if len(tokens) < 2 or tokens[1].kind != "WORD":
                raise QModemError(31, "GRAPHICS Keyword not found")
            mode = tokens[1].value.upper()
            if mode not in GRAPHICS_MODES:
                raise QModemError(31, f"GRAPHICS Keyword not found: '{mode}'")
            if mode == "ANSI":
                self.host.set_option("vga_colors", True)
                self.host.set_option("graphics", "ANSI")
            elif mode in ("VT100", "TTY"):
                self.host.set_option("vga_colors", False)
                self.host.set_option("graphics", mode)
            else:
                self.host.status_message(f"[qmodem] GRAPHICS {mode} not supported; keeping current emulation")
            self.host.clear_screen()
            return None

        # --- Files & Logging ---
        if cmd == "CAPTURE":
            if len(tokens) < 2 or tokens[1].kind != "WORD":
                raise QModemError(50, "CAPTURE Filename not found")
            self.host.open_capture(tokens[1].value)
            return None

        if cmd == "LOG":
            if len(tokens) < 2 or tokens[1].kind != "WORD":
                raise QModemError(53, "LOG Filename not found")
            self.host.open_activity_log(tokens[1].value)
            return None

        if cmd == "STAMP":
            stamp_text = _extract_free_text_after_cmd(ctrl_line, tokens[0])
            self.host.stamp_activity_log(stamp_text)
            return None

        if cmd == "OPENFILE":
            if len(tokens) < 2 or tokens[1].kind != "WORD":
                raise QModemError(5, "WORD expected")
            if len(tokens) < 3 or tokens[2].kind != "WORD":
                raise QModemError(210, "Invalid OPENFILE mode")
            fname = tokens[1].value
            mode = tokens[2].value.upper()
            if mode not in OPENFILE_MODES:
                raise QModemError(210, f"Invalid OPENFILE mode: '{mode}'")
            if self._open_file is not None:
                raise QModemError(211, "FILE already open")
            py_mode = {"READ": "r", "REWRITE": "w", "APPEND": "a"}[mode]
            try:
                self._open_file = open(fname, py_mode, encoding="utf-8", errors="replace")
            except OSError as exc:
                raise QModemError(212, f"ERROR opening FILE '{fname}': {exc}") from exc
            self._open_file_mode = mode
            return None

        if cmd == "READFILE":
            if len(tokens) < 2:
                raise QModemError(5, "WORD expected")
            var = self._require_var(tokens[1], err_code=131)
            if self._open_file is None:
                raise QModemError(213, "FILE not open")
            if self._open_file_mode != "READ":
                raise QModemError(214, "FILE not open for READ")
            try:
                line = self._open_file.readline()
            except OSError as exc:
                raise QModemError(217, f"ERROR Reading from FILE: {exc}") from exc
            if line == "":
                self.vars[var] = "_EOF_"
            else:
                self.vars[var] = line.rstrip("\r\n")
            return None

        if cmd == "WRITEFILE":
            if len(tokens) < 2 or tokens[1].kind not in ("WORD", "STRING"):
                raise QModemError(17, "WORD or STRING expected")
            if self._open_file is None:
                raise QModemError(213, "FILE not open")
            if self._open_file_mode not in ("REWRITE", "APPEND"):
                raise QModemError(215, "FILE not open for WRITE/APPEND")
            out_str = _parse_string_escapes(tokens[1].value)
            try:
                self._open_file.write(out_str + "\n")
                self._open_file.flush()
            except OSError as exc:
                raise QModemError(216, f"ERROR Writing to FILE: {exc}") from exc
            return None

        if cmd == "CLOSEFILE":
            self._close_open_file()
            return None

        if cmd == "CHDIR":
            if len(tokens) < 2 or tokens[1].kind not in ("WORD", "LABEL"):
                raise QModemError(5, "WORD expected")
            try:
                os.chdir(tokens[1].value)
                self.script_success = True
            except OSError:
                self.script_success = False
            return None

        # --- File Transfers & Stubbed / Security Commands ---
        if cmd in ("DOWNLOAD", "DOWNLD", "UPLOAD", "UPLD"):
            is_up = cmd in ("UPLOAD", "UPLD")
            if len(tokens) < 2 or tokens[1].kind != "WORD":
                raise QModemError(5, "WORD expected")
            if len(tokens) < 3 or tokens[2].kind not in ("WORD", "LABEL"):
                raise QModemError(6 if is_up else 1, f"{cmd} Filename expected")
            if is_up and tokens[-1].value == "_":
                self._in_upload_cont = True
            self.host.status_message(f"[qmodem] {cmd} not supported in telnet-only bbsterm")
            self.script_success = False
            return None

        if cmd in ("DOS", "BIGDOS"):
            if len(tokens) < 2:
                raise QModemError(4, "STRING expected")
            shell_cmd = self._require_nonempty_string(tokens[1])
            self.host.run_shell(shell_cmd)
            return None

        if cmd == "SETCOMM":
            if len(tokens) < 2:
                raise QModemError(9, "SETCOMM Keyword(s) expected")
            for tok in tokens[1:]:
                if tok.kind != "WORD" or tok.value.upper() not in SETCOMM_VALID:
                    raise QModemError(9, f"SETCOMM Keyword(s) expected: '{tok.value}'")
            self.host.status_message("[qmodem] SETCOMM ignored over TCP/Telnet")
            return None

        if cmd == "PORT":
            if len(tokens) < 2 or tokens[1].kind != "WORD" or tokens[1].value.upper() not in PORT_VALID:
                raise QModemError(160, "PORT selection invalid")
            self.host.status_message(f"[qmodem] PORT {tokens[1].value.upper()} ignored over TCP/Telnet")
            return None

        if cmd == "EGA":
            if len(tokens) < 2:
                raise QModemError(200, "EGA/VGA value must be 25, 43 or 50")
            val = _parse_int_strict(tokens[1].value) if tokens[1].kind == "WORD" else None
            if val not in EGA_VALID:
                raise QModemError(200, "EGA/VGA value must be 25, 43 or 50")
            self.host.status_message(f"[qmodem] EGA {val} ignored")
            self.host.clear_screen()
            return None

        if cmd == "DRIVE":
            if len(tokens) < 2 or tokens[1].kind != "WORD":
                raise QModemError(5, "WORD expected")
            d = tokens[1].value.rstrip(":").upper()
            if len(d) != 1 or not ("A" <= d <= "Z"):
                raise QModemError(8, "DRIVE Letter A..Z expected")
            self.host.status_message(f"[qmodem] DRIVE {d}: not supported")
            self.script_success = False
            return None

        if cmd == "HOST":
            if len(tokens) < 2 or tokens[1].kind != "WORD":
                raise QModemError(5, "WORD expected")
            if tokens[1].value.upper() not in ("SINGLE", "REPEAT"):
                raise QModemError(182, "SINGLE or REPEAT parameter expected")
            self.host.status_message(f"[qmodem] HOST {tokens[1].value.upper()} not supported")
            return None

        if cmd in ("LOADFON", "LOADKEY"):
            err_c = 51 if cmd == "LOADFON" else 52
            if len(tokens) < 2 or tokens[1].kind != "WORD":
                raise QModemError(err_c, f"{cmd} Filename not found")
            self.host.status_message(f"[qmodem] {cmd} not supported")
            return None

        if cmd == "FKEY":
            if len(tokens) < 2:
                raise QModemError(7, "INTEGER expected")
            self._require_expnum(tokens[1])
            self.host.status_message("[qmodem] FKEY not supported")
            return None

        if cmd == "EDIT":
            self.host.status_message("[qmodem] EDIT not supported")
            return None

        if cmd == "DEBUG":
            if len(tokens) < 2 or tokens[1].kind != "WORD":
                raise QModemError(5, "WORD expected")
            arg = tokens[1].value.upper()
            if arg not in ("ON", "OFF"):
                raise QModemError(70, "ON or OFF parameter expected")
            self.debug_mode = arg == "ON"
            return None

        raise QModemError(0, f"Unhandled command '{cmd}'")

    def _apply_flag(self, flag: str, on: bool) -> None:
        self.flags[flag] = on
        if flag == "CASE":
            self.case_sensitive = on
        elif flag == "8_BIT":
            self.eight_bit = on
            self.host.set_option("eight_bit", on)
        elif flag == "ECHO":
            self.local_echo = on
            self.host.set_option("local_echo", on)
        elif flag == "BS_DEL":
            # QModem BS_DEL ON = send 0x7F; bbsterm bs_fix True = send 0x08
            self.host.set_option("bs_fix", not on)
        elif flag == "ONLINE":
            self.online_check = on
        elif flag == "LINEFEED":
            self.host.set_option("add_lf", on)
        elif flag == "NOISE":
            self.noise = on
            self.host.set_option("bell", on)
        elif flag == "CAPTURE" and not on:
            self.host.close_capture()
        elif flag == "LOG" and not on:
            self.host.close_activity_log()
        else:
            self.host.set_option(flag.lower(), on)

    @staticmethod
    def _eval_if(op1: str, op: str, op2: str) -> bool:
        n1 = _parse_int_strict(op1)
        n2 = _parse_int_strict(op2)
        if n1 is not None and n2 is not None:
            left: Any = n1
            right: Any = n2
        else:
            left = op1.upper()
            right = op2.upper()

        if op == "=":
            return left == right
        if op == "<>":
            return left != right
        if op == "<":
            return left < right
        if op == ">":
            return left > right
        if op == "<=":
            return left <= right
        if op == ">=":
            return left >= right
        return False
