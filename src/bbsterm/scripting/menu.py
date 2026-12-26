"""Interactive in-terminal script launcher and checker menu for bbsterm."""

from __future__ import annotations

import os
from pathlib import Path
import shlex

from ..ansi import AnsiVgaFilter
from . import check_script, discover_scripts, resolve_script_path


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


def _read_line_raw(stdin_fd: int, stdout_fd: int) -> str | None:
    """Read a line in raw TTY mode with basic backspace and ESC/Ctrl-C cancel."""
    buf: list[str] = []
    while True:
        try:
            ch = os.read(stdin_fd, 1)
        except OSError:
            return None
        if not ch:
            return None
        if ch in (b"\r", b"\n"):
            _write_all(stdout_fd, b"\r\n")
            return "".join(buf)
        if ch in (b"\x03", b"\x04", b"\x1b"):
            _write_all(stdout_fd, b"\r\n")
            return None
        if ch in (b"\x08", b"\x7f"):
            if buf:
                buf.pop()
                _write_all(stdout_fd, b"\x08 \x08")
            continue
        try:
            s = ch.decode("utf-8", errors="ignore")
        except Exception:
            continue
        if s and ord(s[0]) >= 0x20:
            buf.append(s)
            _write_all(stdout_fd, ch)


def run_script_menu(
    stdin_fd: int,
    stdout_fd: int,
    ansi_filter: AnsiVgaFilter,
    script_dir: Path,
    forced_dialect: str = "auto",
) -> tuple[Path, list[str], str] | None:
    """Display interactive script picker.

    Returns ``(script_path, args, dialect)`` to launch, or ``None`` if cancelled.
    """
    scripts = discover_scripts(script_dir, include_cwd=True)

    lines = [
        "\r\n\x1b[0;38;2;255;255;85;48;2;0;0;170m[bbs scripts]\x1b[0m "
        f"dir: {script_dir}"
    ]
    if scripts:
        for idx, (path, dialect) in enumerate(scripts[:15], 1):
            tag = "TM" if dialect == "telemate" else ("BIN" if dialect == "telemate-binary" else "QM")
            lines.append(f"  [{idx}] {path.name} ({tag})")
        if len(scripts) > 15:
            lines.append(f"  ... ({len(scripts) - 15} more)")
    else:
        lines.append("  (no .scr/.tms scripts found in script dir or current directory)")

    lines.append(
        "Enter # or path [args], 'check <file>', or Enter to cancel > "
    )
    _write_all(stdout_fd, ("\r\n".join(lines)).encode("utf-8", errors="replace"))

    raw = _read_line_raw(stdin_fd, stdout_fd)
    if raw is None or not raw.strip():
        _write_all(stdout_fd, b"cancelled\r\n")
        if ansi_filter.vga_colors:
            _write_all(stdout_fd, ansi_filter.render_current_sgr())
        return None

    try:
        parts = shlex.split(raw.strip())
    except ValueError:
        parts = raw.strip().split()
    if not parts:
        return None

    # Optional inline check: `check <file>` or `c <file>`
    if parts[0].lower() in ("check", "c") and len(parts) >= 2:
        target = parts[1]
        if target.isdigit() and 1 <= int(target) <= len(scripts):
            target_path = scripts[int(target) - 1][0]
        else:
            target_path = resolve_script_path(target, [script_dir])
        if target_path is None:
            _write_all(stdout_fd, f"Script not found: {target}\r\n".encode("utf-8"))
        else:
            res = check_script(target_path, dialect=forced_dialect, search_dirs=[script_dir])
            if res.ok and not res.warnings:
                _write_all(
                    stdout_fd,
                    f"OK ({res.dialect}): {target_path.name} — no errors found.\r\n".encode("utf-8"),
                )
            else:
                for d in res.diagnostics[:20]:
                    _write_all(stdout_fd, (d.format() + "\r\n").encode("utf-8", errors="replace"))
                summary = (
                    f"Checked ({res.dialect}): {len(res.errors)} error(s), "
                    f"{len(res.warnings)} warning(s).\r\n"
                )
                _write_all(stdout_fd, summary.encode("utf-8"))
        if ansi_filter.vga_colors:
            _write_all(stdout_fd, ansi_filter.render_current_sgr())
        return None

    first = parts[0]
    args = parts[1:]
    if first.isdigit():
        idx = int(first)
        if 1 <= idx <= len(scripts):
            chosen = scripts[idx - 1][0]
            return chosen, args, forced_dialect
        _write_all(stdout_fd, f"Invalid selection: {first}\r\n".encode("utf-8"))
        if ansi_filter.vga_colors:
            _write_all(stdout_fd, ansi_filter.render_current_sgr())
        return None

    resolved = resolve_script_path(first, [script_dir])
    if resolved is None:
        _write_all(stdout_fd, f"Script not found: {first}\r\n".encode("utf-8"))
        if ansi_filter.vga_colors:
            _write_all(stdout_fd, ansi_filter.render_current_sgr())
        return None

    return resolved, args, forced_dialect
