"""Lexer and #include preprocessor for Telemate TMScript (.SCR/.TMS)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..base import TELEMATE_BINARY_MAGIC, Diagnostic

# Maximum #include nesting depth in TMS.EXE
MAX_INCLUDE_DEPTH = 10

# 32-bit signed integer limits
INT32_MIN = -2147483648
INT32_MAX = 2147483647


def norm_ident(name: str) -> str:
    """Normalize a TMScript identifier/keyword using 8-character uppercase truncation."""
    return name[:8].upper()


# Exhaustive set of 86 reserved keywords verified from TMS.EXE (offset 0x82A2).
# Maps 8-character normalized key -> canonical full keyword name.
KEYWORDS: dict[str, str] = {
    # Declarations (4)
    "INTEGER": "INTEGER",
    "STRING": "STRING",
    "PROCEDUR": "PROCEDURE",
    "ENDPROC": "ENDPROC",
    # Operators (4)
    "AND": "AND",
    "OR": "OR",
    "XOR": "XOR",
    "NOT": "NOT",
    # Control Flow (15)
    "IF": "IF",
    "ELSE": "ELSE",
    "ELSEIF": "ELSEIF",
    "ENDIF": "ENDIF",
    "SWITCH": "SWITCH",
    "CASE": "CASE",
    "OTHERWIS": "OTHERWISE",
    "ENDSWITC": "ENDSWITCH",
    "WHILE": "WHILE",
    "ENDWHILE": "ENDWHILE",
    "REPEAT": "REPEAT",
    "UNTIL": "UNTIL",
    "EXIT": "EXIT",
    "RETURN": "RETURN",
    "STOP": "STOP",
    # Console I/O (7)
    "INPUT": "INPUT",
    "INPUTCH": "INPUTCH",
    "PRINT": "PRINT",
    "AT": "AT",
    "CLEAR": "CLEAR",
    "WHEREX": "WHEREX",
    "WHEREY": "WHEREY",
    # COM I/O (12)
    "GET": "GET",
    "GETCH": "GETCH",
    "PUT": "PUT",
    "COMINCOU": "COMINCOUNT",
    "COMOUTCO": "COMOUTCOUNT",
    "HANGUP": "HANGUP",
    "DIAL": "DIAL",
    "SEND": "SEND",
    "RECEIVE": "RECEIVE",
    "WAITFOR": "WAITFOR",
    "WHEN": "WHEN",
    "WHENIDLE": "WHENIDLE",
    # File I/O (14)
    "OPEN": "OPEN",
    "CREATE": "CREATE",
    "APPEND": "APPEND",
    "CLOSE": "CLOSE",
    "READ": "READ",
    "READCH": "READCH",
    "WRITE": "WRITE",
    "TELL": "TELL",
    "SEEK": "SEEK",
    "FILESIZE": "FILESIZE",
    "FILEEXIS": "FILEEXIST",
    "DELETE": "DELETE",
    "RENAME": "RENAME",
    "CHDIR": "CHDIR",
    # String / Conv (9)
    "ATOI": "ATOI",
    "ITOA": "ITOA",
    "CONCAT": "CONCAT",
    "LENGTH": "LENGTH",
    "SUBSTR": "SUBSTR",
    "STRPOS": "STRPOS",
    "STRDEL": "STRDEL",
    "STRINS": "STRINS",
    "STRSET": "STRSET",
    # System / Config (21)
    "SET": "SET",
    "QUERY": "QUERY",
    "ALARM": "ALARM",
    "DOS": "DOS",
    "DELAY": "DELAY",
    "LOGON": "LOGON",
    "LOGOFF": "LOGOFF",
    "LOGPAUSE": "LOGPAUSE",
    "LOGRESUM": "LOGRESUME",
    "IMAGE": "IMAGE",
    "USAGE": "USAGE",
    "EXITTELE": "EXITTELEMATE",
    "SCRIPT": "SCRIPT",
    "DATE": "DATE",
    "TIME": "TIME",
    "WAITUNTI": "WAITUNTIL",
    "LOADFON": "LOADFON",
    "LOADMAC": "LOADMAC",
    "LOADPAD": "LOADPAD",
    "LOADKEY": "LOADKEY",
    "KEYSTROK": "KEYSTROKE",
}


@dataclass(frozen=True)
class Token:
    """A single lexical token with original source location."""

    kind: str  # KEYWORD, IDENT, INT, STRING, OP, COMMA, COLON, LPAREN, RPAREN, EOL, EOF
    value: Any
    raw: str
    file: str
    line: int
    column: int

    @property
    def norm(self) -> str:
        return norm_ident(self.raw)


def decode_script_bytes(raw: bytes) -> str:
    """Decode script bytes preferring UTF-8 when valid, falling back to CP437."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp437", errors="replace")


def _resolve_include_file(
    include_name: str,
    current_file: str,
    search_dirs: list[Path] | None,
) -> Path | None:
    """Resolve an #include target relative to current file, search_dirs, and CWD."""
    raw = Path(include_name).expanduser()
    candidates: list[Path] = []

    if raw.is_absolute():
        candidates.append(raw)
    else:
        dirs: list[Path] = []
        if current_file and not (current_file.startswith("<") and current_file.endswith(">")):
            cur_dir = Path(current_file).parent
            if cur_dir not in dirs:
                dirs.append(cur_dir)
        if search_dirs:
            for d in search_dirs:
                if d not in dirs:
                    dirs.append(d)
        cwd = Path.cwd()
        if cwd not in dirs:
            dirs.append(cwd)

        for d in dirs:
            candidates.append(d / raw)

    # Exact match first
    for c in candidates:
        if c.is_file():
            return c

    # Case-insensitive fallback for classic DOS uppercase names on POSIX filesystems
    target_lower = raw.name.lower()
    if raw.parent == Path("."):
        for c in candidates:
            parent = c.parent
            if not parent.is_dir():
                continue
            try:
                for entry in parent.iterdir():
                    if entry.is_file() and entry.name.lower() == target_lower:
                        return entry
            except OSError:
                continue
    return None


def _is_ascii_letter(ch: str) -> bool:
    return ("A" <= ch <= "Z") or ("a" <= ch <= "z")


def _is_ascii_alnum(ch: str) -> bool:
    return _is_ascii_letter(ch) or ("0" <= ch <= "9")


def _lex_string(
    line_text: str,
    start_idx: int,
    file: str,
    line_no: int,
    diagnostics: list[Diagnostic],
) -> tuple[str, str, int]:
    """Scan a double-quoted string literal starting at ``start_idx`` (the opening ``"``).

    Implements authentic TMS.EXE compile-time escaping:
    - ``""`` -> ``"``
    - ``^A``..``^Z``, ``^a``..``^z`` -> ASCII 0x01..0x1A
    - ``^[`` -> ASCII 0x1B (ESC)
    - Any other ``^x`` (e.g. ``^@``, ``^&``, ``^$``, ``^#``, ``^%``, ``^*``, ``^(``,
      ``^)``, ``^^``, ``^~``) is preserved literally as the two-char sequence ``^x``
      for runtime expansion by PUT/WHEN/WHENIDLE.
    """
    n = len(line_text)
    i = start_idx + 1
    out: list[str] = []

    while i < n:
        ch = line_text[i]
        if ch == '"':
            if i + 1 < n and line_text[i + 1] == '"':
                out.append('"')
                i += 2
                continue
            raw = line_text[start_idx : i + 1]
            return "".join(out), raw, i + 1

        if ch == "^":
            if i + 1 < n:
                nxt = line_text[i + 1]
                if nxt == '"':
                    # Literal caret immediately before closing quote (or "" escape)
                    out.append("^")
                    i += 1
                    continue
                if _is_ascii_letter(nxt):
                    out.append(chr(ord(nxt.upper()) - 0x40))
                    i += 2
                    continue
                if nxt == "[":
                    out.append("\x1b")
                    i += 2
                    continue
                # Preserve ^x literally as two chars (including ^^, ^~, ^&, ^$, ^@, etc.)
                out.append("^")
                out.append(nxt)
                i += 2
                continue
            out.append("^")
            i += 1
            continue

        out.append(ch)
        i += 1

    diagnostics.append(
        Diagnostic(
            file=file,
            line=line_no,
            column=start_idx + 1,
            severity="error",
            message=f"String incomplete at line {line_no}",
            code="E_STRING_INCOMPLETE",
        )
    )
    return "".join(out), line_text[start_idx:], n


def _lex_source_recursive(
    source: str,
    filename: str,
    search_dirs: list[Path] | None,
    depth: int,
    tokens: list[Token],
    diagnostics: list[Diagnostic],
) -> None:
    """Tokenize ``source`` and recursively expand ``#include`` directives."""
    lines = source.splitlines()
    for line_no, raw_line in enumerate(lines, start=1):
        # Strip trailing \r if any survived
        line_text = raw_line.rstrip("\r")
        n = len(line_text)
        i = 0

        # Skip leading spaces/tabs
        while i < n and line_text[i] in (" ", "\t"):
            i += 1

        # Empty or comment-only line
        if i >= n or line_text[i] == ";":
            continue

        # Handle #include preprocessor directive
        if line_text[i] == "#":
            dir_start = i
            j = i + 1
            while j < n and _is_ascii_letter(line_text[j]):
                j += 1
            directive = line_text[i:j].lower()
            if directive != "#include":
                diagnostics.append(
                    Diagnostic(
                        file=filename,
                        line=line_no,
                        column=dir_start + 1,
                        severity="error",
                        message=f"Syntax error at line {line_no}: unknown directive '{line_text[i:j]}'",
                        code="E_SYNTAX",
                    )
                )
                continue

            i = j
            while i < n and line_text[i] in (" ", "\t"):
                i += 1

            if i >= n or line_text[i] != '"':
                diagnostics.append(
                    Diagnostic(
                        file=filename,
                        line=line_no,
                        column=i + 1,
                        severity="error",
                        message=f"'\"' expected at line {line_no}",
                        code="E_INCLUDE_SYNTAX",
                    )
                )
                continue

            # Parse raw filename inside quotes (no ^ escapes on include paths)
            i += 1
            path_start = i
            while i < n and line_text[i] != '"':
                i += 1
            if i >= n or line_text[i] != '"':
                diagnostics.append(
                    Diagnostic(
                        file=filename,
                        line=line_no,
                        column=path_start,
                        severity="error",
                        message=f"'\"' expected at line {line_no}",
                        code="E_INCLUDE_SYNTAX",
                    )
                )
                continue

            include_name = line_text[path_start:i]
            i += 1  # consume closing quote

            # Check for trailing non-comment garbage
            while i < n and line_text[i] in (" ", "\t"):
                i += 1
            if i < n and line_text[i] != ";":
                diagnostics.append(
                    Diagnostic(
                        file=filename,
                        line=line_no,
                        column=i + 1,
                        severity="error",
                        message=f"new line expected at line {line_no}",
                        code="E_NEWLINE_EXPECTED",
                    )
                )

            if depth >= MAX_INCLUDE_DEPTH:
                diagnostics.append(
                    Diagnostic(
                        file=filename,
                        line=line_no,
                        column=dir_start + 1,
                        severity="error",
                        message="Too many include scripts",
                        code="E_INCLUDE_DEPTH",
                    )
                )
                continue

            inc_path = _resolve_include_file(include_name, filename, search_dirs)
            if inc_path is None:
                diagnostics.append(
                    Diagnostic(
                        file=filename,
                        line=line_no,
                        column=path_start + 1,
                        severity="error",
                        message=f"Script file not found at line {line_no}: {include_name}",
                        code="E_INCLUDE_NOT_FOUND",
                    )
                )
                continue

            try:
                raw_bytes = inc_path.read_bytes()
            except OSError as exc:
                diagnostics.append(
                    Diagnostic(
                        file=filename,
                        line=line_no,
                        column=path_start + 1,
                        severity="error",
                        message=f"Script file not found at line {line_no}: {exc}",
                        code="E_INCLUDE_NOT_FOUND",
                    )
                )
                continue

            if raw_bytes.startswith(TELEMATE_BINARY_MAGIC):
                diagnostics.append(
                    Diagnostic(
                        file=str(inc_path),
                        line=1,
                        severity="error",
                        message=(
                            "Compiled DOS Telemate bytecode (.TMS with 'TMScript 3.01' header) "
                            "cannot be included directly; please supply the .SCR source file."
                        ),
                        code="COMPILED_TMS_BINARY",
                    )
                )
                continue

            inc_source = decode_script_bytes(raw_bytes)
            _lex_source_recursive(
                inc_source,
                str(inc_path),
                search_dirs,
                depth + 1,
                tokens,
                diagnostics,
            )
            continue

        # Normal line tokenization
        line_had_tokens = False
        while i < n:
            ch = line_text[i]
            if ch in (" ", "\t"):
                i += 1
                continue

            if ch == ";":
                break

            col = i + 1

            # String literal
            if ch == '"':
                val, raw_str, next_i = _lex_string(line_text, i, filename, line_no, diagnostics)
                tokens.append(Token("STRING", val, raw_str, filename, line_no, col))
                line_had_tokens = True
                i = next_i
                continue

            # Integer literal
            if "0" <= ch <= "9":
                j = i
                while j < n and ("0" <= line_text[j] <= "9"):
                    j += 1
                raw_num = line_text[i:j]
                num_val = int(raw_num)
                # Allow 2147483648 here so unary '-' can fold to -2147483648 in parser;
                # positive 2147483648 without unary '-' is rejected in parser.
                if num_val > INT32_MAX + 1:
                    diagnostics.append(
                        Diagnostic(
                            file=filename,
                            line=line_no,
                            column=col,
                            severity="error",
                            message=f"Number out of range at line {line_no}: {raw_num}",
                            code="E_NUMBER_RANGE",
                        )
                    )
                tokens.append(Token("INT", num_val, raw_num, filename, line_no, col))
                line_had_tokens = True
                i = j
                continue

            # Identifier or keyword
            if _is_ascii_letter(ch):
                j = i + 1
                while j < n and _is_ascii_alnum(line_text[j]):
                    j += 1
                raw_id = line_text[i:j]
                norm = norm_ident(raw_id)
                if norm in KEYWORDS:
                    tokens.append(Token("KEYWORD", KEYWORDS[norm], raw_id, filename, line_no, col))
                else:
                    tokens.append(Token("IDENT", raw_id, raw_id, filename, line_no, col))
                line_had_tokens = True
                i = j
                continue

            # Two-character relational operators
            two = line_text[i : i + 2]
            if two in ("<>", "<=", ">="):
                tokens.append(Token("OP", two, two, filename, line_no, col))
                line_had_tokens = True
                i += 2
                continue

            # Single-character operators
            if ch in ("=", "<", ">", "+", "-", "*", "/"):
                tokens.append(Token("OP", ch, ch, filename, line_no, col))
                line_had_tokens = True
                i += 1
                continue

            # Punctuation
            if ch == ",":
                tokens.append(Token("COMMA", ",", ",", filename, line_no, col))
                line_had_tokens = True
                i += 1
                continue
            if ch == ":":
                tokens.append(Token("COLON", ":", ":", filename, line_no, col))
                line_had_tokens = True
                i += 1
                continue
            if ch == "(":
                tokens.append(Token("LPAREN", "(", "(", filename, line_no, col))
                line_had_tokens = True
                i += 1
                continue
            if ch == ")":
                tokens.append(Token("RPAREN", ")", ")", filename, line_no, col))
                line_had_tokens = True
                i += 1
                continue

            # Illegal character
            diagnostics.append(
                Diagnostic(
                    file=filename,
                    line=line_no,
                    column=col,
                    severity="error",
                    message=f"Syntax error at line {line_no}: unexpected character {ch!r}",
                    code="E_SYNTAX",
                )
            )
            i += 1

        if line_had_tokens:
            tokens.append(Token("EOL", "\n", "\n", filename, line_no, n + 1))


def lex_source(
    source: str,
    filename: str = "<script>",
    search_dirs: list[Path] | None = None,
) -> tuple[list[Token], list[Diagnostic]]:
    """Lex a TMScript source string (with ``#include`` expansion) into tokens and diagnostics."""
    tokens: list[Token] = []
    diagnostics: list[Diagnostic] = []
    _lex_source_recursive(source, filename, search_dirs, 0, tokens, diagnostics)
    last_line = tokens[-1].line if tokens else 1
    tokens.append(Token("EOF", "", "", filename, last_line, 1))
    return tokens, diagnostics
