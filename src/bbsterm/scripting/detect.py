"""Script dialect auto-detection and script file discovery."""

from __future__ import annotations

import os
import re
from pathlib import Path

from .base import TELEMATE_BINARY_MAGIC

# Strong, unambiguous Telemate statement/directive openers
_TELEMATE_STRONG_RE = re.compile(
    r"^\s*(?:"
    r"#include\b|"
    r"PROCEDURE\b|ENDPROC\b|"
    r"WHILE\b|ENDWHILE\b|"
    r"REPEAT\b|UNTIL\b|"
    r"SWITCH\b|ENDSWITCH\b|OTHERWISE\s*:|"
    r"ELSEIF\b|ENDIF\b|"
    r"WHENIDLE\b|"
    r"PUT(?:\s|$)|"
    r"PRINT(?:\s|$)|"
    r"SET\s+[A-Za-z][A-Za-z0-9]*\s*,|"
    r"QUERY\s+[A-Za-z][A-Za-z0-9]*\s*,|"
    r"INTEGER\b|"
    r"STOP\s*(?:;.*)?$|"
    r"EXITTELEMATE\b|"
    r"LOGON\b|LOGOFF\b|LOGPAUSE\b|LOGRESUME\b|"
    r"CONCAT\b|SUBSTR\b|STRPOS\b|STRDEL\b|STRINS\b|STRSET\b|ATOI\b|ITOA\b|"
    r"INPUTCH\b|GETCH\b|COMINCOUNT\b|COMOUTCOUNT\b|"
    r"FILEEXIST\b|FILESIZE\b|WHEREX\b|WHEREY\b|"
    r"CLEAR\s+(?:TEXT|KEY|COM)\b|"
    r"WAITFOR\s+.*,.*"
    r")",
    re.IGNORECASE,
)

# Telemate assignment syntax: `ident = expr`
_TELEMATE_ASSIGN_RE = re.compile(
    r"^\s*[A-Za-z][A-Za-z0-9]*\s*=\s*.+",
)

# Strong, unambiguous QModem statement openers
_QMODEM_STRONG_RE = re.compile(
    r"^\s*(?:"
    r"ASSIGN\b|"
    r"GOTO\b|GOSUB\b|"
    r"DISPLAY\b|DISPLAYLN\b|"
    r"CLRSCR\b|GOTOXY\b|ATWRITE\b|"
    r"COLOR\b|COLORFG\b|COLORBG\b|WINDOW\b|BOX\b|"
    r"GETSCR\b|PUTSCR\b|"
    r"TURNON\b|TURNOFF\b|"
    r"TIMEOUT\b|"
    r"INCR\b|DECR\b|"
    r"PUSH\b|POP\b|"
    r"OPENFILE\b|READFILE\b|WRITEFILE\b|CLOSEFILE\b|"
    r"EXIST\b|NOTE\b|STAMP\b|CAPTURE\b|"
    r"GETR\b|GETN\b|GETNR\b|GETX\b|INKEY\b|"
    r"FLUSH\s+(?:KBD|COM|ALL)\b|"
    r"PAUSE\b|BEEP\b|SETCOMM\b|GRAPHICS\b|PORT\b|EGA\b|FKEY\b|SYSTEM\s+[XY]\b|"
    r"SEND\s+[\"']|"
    r"WHEN\s*(?:;.*)?$|"
    r"IF\s+\$(?:ONLINE|OFFLINE|SUCCESS|FAIL|INKEY)\b"
    r")",
    re.IGNORECASE,
)

# QModem standalone LABEL: line (excluding Telemate CASE/OTHERWISE labels)
_QMODEM_LABEL_RE = re.compile(
    r"^\s*(?!CASE\b)(?!OTHERWISE\b)([A-Za-z_][A-Za-z0-9_.-]*)\s*:\s*(?:;.*)?$",
    re.IGNORECASE,
)

# QModem $VAR references (outside quotes or inside quotes)
_QMODEM_VAR_RE = re.compile(r"\$(?:[0-9]|ONLINE|OFFLINE|SUCCESS|FAIL|BOARD|NUMBER|PASSWORD|TIME|DATE)\b", re.IGNORECASE)


def is_telemate_compiled_binary(data: bytes) -> bool:
    """Return True if ``data`` begins with the compiled DOS TMScript .TMS magic header."""
    return data.startswith(TELEMATE_BINARY_MAGIC)


def detect_script_dialect_from_text(text: str, filename: str = "") -> str:
    """Heuristically classify a script's source text as ``'qmodem'`` or ``'telemate'``."""
    q_score = 0
    t_score = 0

    ext = Path(filename).suffix.lower() if filename else ""
    if ext in (".tms", ".tm"):
        t_score += 4
    elif ext in (".qms", ".qm", ".qmd"):
        q_score += 4

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(";"):
            continue
        if _TELEMATE_STRONG_RE.match(line):
            t_score += 3
        if _TELEMATE_ASSIGN_RE.match(line):
            t_score += 2
        if _QMODEM_STRONG_RE.match(line):
            q_score += 3
        if _QMODEM_LABEL_RE.match(line):
            q_score += 3
        if _QMODEM_VAR_RE.search(line):
            q_score += 1

    if t_score > q_score:
        return "telemate"
    if q_score > t_score:
        return "qmodem"
    # Tie-breaker: .tms defaults to telemate, otherwise qmodem
    return "telemate" if ext in (".tms", ".tm") else "qmodem"


def detect_script_dialect(path: str | Path, forced: str = "auto") -> str:
    """Detect dialect for a file path: ``'qmodem'``, ``'telemate'``, or ``'telemate-binary'``."""
    if forced in ("qmodem", "telemate"):
        p = Path(path)
        if p.exists():
            head = p.read_bytes()[:32]
            if is_telemate_compiled_binary(head):
                return "telemate-binary"
        return forced

    p = Path(path)
    raw = p.read_bytes()
    if is_telemate_compiled_binary(raw[:32]):
        return "telemate-binary"
    text = raw.decode("cp437", errors="replace")
    return detect_script_dialect_from_text(text, str(p))


def get_scripts_dir(override: str | Path | None = None) -> Path:
    """Return the default scripts directory (``~/.config/bbs/scripts``)."""
    if override:
        return Path(override).expanduser()
    env_dir = os.environ.get("BBSTERM_SCRIPT_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else (Path.home() / ".config")
    return base / "bbs" / "scripts"


def resolve_script_path(
    name: str,
    search_dirs: list[Path] | None = None,
    default_exts: tuple[str, ...] = (".scr", ".tms"),
) -> Path | None:
    """Resolve a script path directly or across ``search_dirs``, appending default extensions."""
    raw = Path(name).expanduser()
    candidates: list[Path] = []
    if raw.is_absolute() or raw.parent != Path("."):
        candidates.append(raw)
        if not raw.suffix:
            for ext in default_exts:
                candidates.append(raw.with_suffix(ext))
                candidates.append(raw.with_suffix(ext.upper()))
    else:
        dirs = [Path.cwd()]
        if search_dirs:
            for d in search_dirs:
                if d not in dirs:
                    dirs.append(d)
        for d in dirs:
            p = d / raw
            candidates.append(p)
            if not raw.suffix:
                for ext in default_exts:
                    candidates.append(d / f"{name}{ext}")
                    candidates.append(d / f"{name}{ext.upper()}")

    for c in candidates:
        if c.is_file():
            return c
    return None


def discover_scripts(script_dir: Path | None = None, include_cwd: bool = True) -> list[tuple[Path, str]]:
    """Return sorted list of ``(path, dialect)`` for scripts in ``script_dir`` (and optionally CWD)."""
    found: dict[Path, str] = {}
    valid_exts = {".scr", ".tms", ".qms"}
    dirs: list[Path] = []
    if script_dir is not None and script_dir.is_dir():
        dirs.append(script_dir)
    if include_cwd:
        cwd = Path.cwd()
        if cwd not in dirs:
            dirs.append(cwd)

    for d in dirs:
        try:
            entries = sorted(d.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_file():
                continue
            if entry.suffix.lower() not in valid_exts:
                continue
            resolved = entry.resolve()
            if resolved in found:
                continue
            try:
                dialect = detect_script_dialect(entry)
            except OSError:
                continue
            found[resolved] = dialect

    return sorted(((p, d) for p, d in found.items()), key=lambda item: item[0].name.lower())
