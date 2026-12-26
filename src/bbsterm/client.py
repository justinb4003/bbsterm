"""Interactive terminal session loop for bbsterm."""

from __future__ import annotations

import codecs
import fcntl
import os
from pathlib import Path
import select
import signal
import socket
import struct
import sys
import termios
import tty
from typing import Any

from .ansi import AnsiVgaFilter
from .scripting import (
    ScriptRunner,
    create_runner,
    get_scripts_dir,
)
from .scripting.menu import run_script_menu
from .scripting.session import TerminalScriptHost
from .telnet import TelnetProcessor, escape_iac


def get_term_size(fd: int, override: tuple[int, int] | None = None) -> tuple[int, int]:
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


def encode_input_chunk(
    chunk: bytes,
    utf8_decoder: codecs.IncrementalDecoder,
    cp437_mode: bool,
    bs_fix: bool,
    raw_tcp: bool,
) -> bytes:
    out = bytearray()
    for b in chunk:
        if b < 0x80:
            if b == 0x7F and bs_fix:
                out.append(0x08)
            else:
                out.append(b)
        else:
            if cp437_mode:
                text = utf8_decoder.decode(bytes((b,)), final=False)
                if text:
                    out.extend(text.encode("cp437", errors="replace"))
            else:
                out.append(b)
    raw = bytes(out)
    return raw if raw_tcp else escape_iac(raw)


def write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


def run_escape_menu(
    stdin_fd: int,
    stdout_fd: int,
    sock: socket.socket | None,
    telnet: TelnetProcessor | None,
    ansi_filter: AnsiVgaFilter,
    state: dict[str, Any],
    script_running: bool = False,
    prefetched_ch: bytes | None = None,
) -> str:
    """Show a compact inline escape menu.

    Returns an action string: ``"resume"``, ``"quit"``, ``"script"``, or ``"abort_script"``.
    """
    enc = "CP437" if ansi_filter.cp437 else "UTF-8"
    vga = "VGA" if ansi_filter.vga_colors else "term"
    ice = "on" if ansi_filter.ice_colors else "off"
    bs = "0x08" if state["bs_fix"] else "0x7F"
    script_item = "(a)bort-script" if script_running else "(s)cript"
    menu = (
        f"\r\n\x1b[0;38;2;255;255;85;48;2;0;0;170m[bbs]\x1b[0m "
        f"(q)uit (])^] {script_item} (e)nc:{enc} (v)ga:{vga} (i)ce:{ice} "
        f"(b)s:{bs} (n)aws (Enter)resume > "
    ).encode("utf-8")
    write_all(stdout_fd, menu)
    if prefetched_ch:
        ch = prefetched_ch[:1]
    else:
        try:
            ch = os.read(stdin_fd, 1)
        except OSError:
            return "quit"
    if not ch or ch in (b"q", b"Q", b"\x03", b"\x04"):
        write_all(stdout_fd, b"disconnecting...\r\n")
        return "quit"
    if ch == b"]":
        if sock is not None:
            try:
                sock.sendall(b"\x1d")
            except OSError:
                return "quit"
            write_all(stdout_fd, b"sent ^]\r\n")
        else:
            write_all(stdout_fd, b"offline\r\n")
    elif ch in (b"s", b"S") and not script_running:
        return "script"
    elif ch in (b"a", b"A") and script_running:
        write_all(stdout_fd, b"aborting script...\r\n")
        return "abort_script"
    elif ch in (b"e", b"E"):
        ansi_filter.cp437 = not ansi_filter.cp437
        enc = "CP437" if ansi_filter.cp437 else "UTF-8"
        write_all(stdout_fd, f"encoding -> {enc}\r\n".encode("utf-8"))
    elif ch in (b"v", b"V"):
        ansi_filter.vga_colors = not ansi_filter.vga_colors
        vga = "VGA RGB" if ansi_filter.vga_colors else "terminal theme"
        write_all(stdout_fd, f"colors -> {vga}\r\n".encode("utf-8"))
    elif ch in (b"i", b"I"):
        ansi_filter.ice_colors = not ansi_filter.ice_colors
        ice = "on (bright bg)" if ansi_filter.ice_colors else "off (blink)"
        write_all(stdout_fd, f"iCE colors -> {ice}\r\n".encode("utf-8"))
    elif ch in (b"b", b"B"):
        state["bs_fix"] = not state["bs_fix"]
        bs = "0x08 (BS)" if state["bs_fix"] else "0x7F (DEL)"
        write_all(stdout_fd, f"backspace -> {bs}\r\n".encode("utf-8"))
    elif ch in (b"n", b"N"):
        if telnet is not None:
            try:
                telnet.send_naws()
            except OSError:
                return "quit"
            write_all(stdout_fd, b"sent window size\r\n")
        else:
            write_all(stdout_fd, b"NAWS disabled in raw/offline mode\r\n")
    else:
        write_all(stdout_fd, b"resumed\r\n")

    if ansi_filter.vga_colors:
        write_all(stdout_fd, ansi_filter.render_current_sgr())
    return "resume"


def _launch_script(
    host: TerminalScriptHost,
    path: Path,
    dialect: str,
    args: list[str],
    script_dir: Path,
    strict: bool = False,
) -> ScriptRunner | None:
    runner, res = create_runner(
        host=host,
        path=path,
        dialect=dialect,
        args=args,
        search_dirs=[script_dir, path.parent],
        strict=strict,
    )
    if runner is None:
        for d in res.diagnostics[:15]:
            host.status_message(d.format())
        return None
    host.status_message(f"Running {res.dialect} script: {path.name} (Alt-S or Ctrl-] to abort)")
    runner.start()
    if runner.finished:
        if runner.error_message:
            host.status_message(f"Script error: {runner.error_message}")
        else:
            host.status_message(f"Script finished: {path.name}")
        runner.cleanup()
        return None
    return runner


def _drain_rx_queue_to_terminal(
    host: TerminalScriptHost,
    stdout_fd: int,
    ansi_filter: AnsiVgaFilter,
) -> None:
    if not host.rx_queue:
        return
    raw = bytes(host.rx_queue)
    host.rx_queue.clear()
    rendered = ansi_filter.feed(raw)
    if rendered:
        write_all(stdout_fd, rendered)


def connect_bbs(
    host: str | None,
    port: int = 23,
    cp437_mode: bool = True,
    vga_colors: bool = True,
    ice_colors: bool = False,
    bs_fix: bool = True,
    raw_tcp: bool = False,
    size_override: tuple[int, int] | None = None,
    log_path: str | None = None,
    script_path: str | Path | None = None,
    script_dialect: str = "auto",
    script_args: list[str] | None = None,
    script_dir: str | Path | None = None,
    script_password: str | None = None,
    allow_shell: bool = False,
    alt_keys: bool = True,
    bookmark_meta: dict[str, Any] | None = None,
) -> int:
    stdin_fd = sys.stdin.fileno()
    stdout_fd = sys.stdout.fileno()
    is_tty = os.isatty(stdin_fd)
    resolved_script_dir = get_scripts_dir(script_dir)

    sock: socket.socket | None = None
    telnet: TelnetProcessor | None = None

    if host is not None:
        sys.stderr.write(f"Connecting to {host}:{port}...\n")
        sys.stderr.flush()
        try:
            sock = socket.create_connection((host, port), timeout=15)
        except OSError as exc:
            sys.stderr.write(f"Connection failed: {exc}\n")
            return 1

        sock.settimeout(None)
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

        color_label = "VGA-RGB" if vga_colors else "term"
        hotkey_hint = "escape: Ctrl-] | scripts: Alt-F/Alt-S" if alt_keys else "escape: Ctrl-]"
        sys.stderr.write(
            f"Connected to {host}:{port} "
            f"[{'CP437' if cp437_mode else 'UTF-8'} | {color_label} | {hotkey_hint}]\n"
        )
        sys.stderr.flush()

        if not raw_tcp:
            telnet = TelnetProcessor(sock, lambda: get_term_size(stdout_fd, size_override))
            telnet.send_initial_negotiation()
    else:
        sys.stderr.write("Starting bbsterm offline for standalone script execution...\n")
        sys.stderr.flush()

    log_fp = open(log_path, "ab") if log_path else None

    ansi_filter = AnsiVgaFilter(
        cp437=cp437_mode,
        vga_colors=vga_colors,
        ice_colors=ice_colors,
    )

    winch_r, winch_w = os.pipe()
    os.set_blocking(winch_r, False)
    os.set_blocking(winch_w, False)

    def _on_winch(_signum, _frame) -> None:
        try:
            os.write(winch_w, b"w")
        except OSError:
            pass

    old_winch = signal.signal(signal.SIGWINCH, _on_winch)
    old_termios = termios.tcgetattr(stdin_fd) if is_tty else None

    state: dict[str, Any] = {"bs_fix": bs_fix}
    utf8_decoder = codecs.getincrementaldecoder("utf-8")("replace")

    conn_info: dict[str, Any] = {
        "board": (bookmark_meta or {}).get("board") or (host or ""),
        "host": host or "",
        "port": port,
        "number": f"{host}:{port}" if host else "",
        "password": (
            script_password
            if script_password is not None
            else (bookmark_meta or {}).get("password")
            or os.environ.get("BBSTERM_PASSWORD", "")
        ),
        "memo": (bookmark_meta or {}).get("memo", ""),
        "script": str(script_path) if script_path else (bookmark_meta or {}).get("script", ""),
        "entry_index": (bookmark_meta or {}).get("entry_index", 1 if sock is not None else 0),
        "script_dir": str(resolved_script_dir),
    }

    script_host = TerminalScriptHost(
        stdin_fd=stdin_fd,
        stdout_fd=stdout_fd,
        ansi_filter=ansi_filter,
        sock=sock,
        telnet=telnet,
        raw_tcp=raw_tcp,
        bs_fix=bs_fix,
        size_override=size_override,
        log_fp=log_fp,
        conn_info=conn_info,
        allow_shell=allow_shell,
        old_termios=old_termios,
        is_tty=is_tty,
    )

    runner: ScriptRunner | None = None
    exit_code = 0

    def _finish_runner_if_done() -> None:
        nonlocal runner
        if runner is not None and runner.finished:
            if runner.error_message:
                script_host.status_message(f"Script error: {runner.error_message}")
            elif not runner.aborted:
                script_host.status_message(f"Script finished: {Path(runner.script_path).name}")
            runner.cleanup()
            runner = None
            _drain_rx_queue_to_terminal(script_host, stdout_fd, ansi_filter)

    try:
        if is_tty:
            tty.setraw(stdin_fd)
        if vga_colors:
            write_all(stdout_fd, ansi_filter.render_current_sgr())

        if script_path is not None:
            runner = _launch_script(
                host=script_host,
                path=Path(script_path),
                dialect=script_dialect,
                args=list(script_args or ()),
                script_dir=resolved_script_dir,
            )

        while True:
            if script_host.exit_requested is not None:
                exit_code = script_host.exit_requested[0]
                break

            # Sync bs_fix both ways in case script toggled TURNON/TURNOFF BS_DEL
            state["bs_fix"] = bool(script_host.get_option("bs_fix", state["bs_fix"]))

            # If started offline with a standalone script and it ended without connecting, exit
            if script_host.sock is None and runner is None and host is None:
                break

            rlist: list[Any] = [stdin_fd, winch_r]
            if script_host.sock is not None:
                rlist.insert(0, script_host.sock)

            timeout: float | None = None
            if runner is not None:
                now = script_host.now()
                dl = runner.current_wait.deadline
                if dl is not None:
                    timeout = max(0.0, min(0.1, dl - now))
                else:
                    timeout = 0.1

            try:
                ready, _, _ = select.select(rlist, [], [], timeout)
            except InterruptedError:
                continue

            if winch_r in ready:
                try:
                    os.read(winch_r, 64)
                except OSError:
                    pass
                if script_host.telnet is not None and size_override is None:
                    try:
                        script_host.telnet.send_naws()
                    except OSError:
                        script_host.hangup()
                        if runner is not None:
                            runner.on_disconnect()
                            _finish_runner_if_done()
                        else:
                            break

            if script_host.sock is not None and script_host.sock in ready:
                try:
                    data = script_host.sock.recv(4096)
                except OSError:
                    data = b""
                if not data:
                    script_host._drop_socket()
                    if runner is not None:
                        runner.on_disconnect()
                        _finish_runner_if_done()
                        if script_host.sock is None and runner is None:
                            break
                    else:
                        break
                else:
                    payload = (
                        data
                        if script_host.telnet is None
                        else script_host.telnet.feed(data)
                    )
                    if payload:
                        if script_host.log_fp is not None and script_host.logging_state == 1:
                            try:
                                script_host.log_fp.write(payload)
                                script_host.log_fp.flush()
                            except OSError:
                                pass
                        if runner is None:
                            rendered = ansi_filter.feed(payload)
                            if rendered:
                                write_all(stdout_fd, rendered)
                        else:
                            script_host.rx_queue.extend(payload)

            # Pump queued remote bytes one byte at a time into the active script
            while runner is not None and script_host.rx_queue:
                wait = runner.current_wait
                if wait.kind == "delay" and not wait.render_remote:
                    # Blocking DELAY: keep bytes buffered until delay completes
                    break
                b = script_host.rx_queue.popleft()
                if wait.render_remote and script_host.get_option("script_echo", True):
                    rendered = ansi_filter.feed(bytes((b,)))
                    if rendered:
                        write_all(stdout_fd, rendered)
                runner.on_remote_byte(b)
                _finish_runner_if_done()
                if script_host.exit_requested is not None:
                    break

            if script_host.exit_requested is not None:
                exit_code = script_host.exit_requested[0]
                break

            if stdin_fd in ready:
                try:
                    user_bytes = os.read(stdin_fd, 1024)
                except OSError:
                    break
                if not user_bytes:
                    break

                alt_enabled = alt_keys and bool(script_host.get_option("alt_keys", True))

                # Alt-S: abort active script, or launch script menu if idle
                if alt_enabled and user_bytes in (b"\x1bs", b"\x1bS"):
                    if runner is not None:
                        runner.abort("Aborted by operator (Alt-S)")
                        script_host.status_message("Script aborted by operator (Alt-S).")
                        runner.cleanup()
                        runner = None
                        _drain_rx_queue_to_terminal(script_host, stdout_fd, ansi_filter)
                    else:
                        chosen = run_script_menu(
                            stdin_fd, stdout_fd, ansi_filter, resolved_script_dir, script_dialect
                        )
                        if chosen is not None:
                            c_path, c_args, c_dialect = chosen
                            runner = _launch_script(
                                script_host, c_path, c_dialect, c_args, resolved_script_dir
                            )
                    continue

                # Alt-F: launch script menu (when no script is running)
                if alt_enabled and user_bytes in (b"\x1bf", b"\x1bF") and runner is None:
                    chosen = run_script_menu(
                        stdin_fd, stdout_fd, ansi_filter, resolved_script_dir, script_dialect
                    )
                    if chosen is not None:
                        c_path, c_args, c_dialect = chosen
                        runner = _launch_script(
                            script_host, c_path, c_dialect, c_args, resolved_script_dir
                        )
                    continue

                # Ctrl-] escape menu
                if b"\x1d" in user_bytes:
                    idx = user_bytes.index(b"\x1d")
                    before = user_bytes[:idx]
                    if before and runner is None and script_host.sock is not None:
                        to_send = encode_input_chunk(
                            before, utf8_decoder, ansi_filter.cp437, state["bs_fix"], raw_tcp
                        )
                        if to_send:
                            try:
                                script_host.sock.sendall(to_send)
                            except OSError:
                                break
                    prefetched = user_bytes[idx + 1 : idx + 2] or None
                    action = run_escape_menu(
                        stdin_fd,
                        stdout_fd,
                        script_host.sock,
                        script_host.telnet,
                        ansi_filter,
                        state,
                        script_running=runner is not None,
                        prefetched_ch=prefetched,
                    )
                    script_host.set_option("bs_fix", state["bs_fix"])
                    if action == "quit":
                        if runner is not None:
                            runner.abort("Disconnected by user")
                            runner.cleanup()
                            runner = None
                        break
                    if action == "abort_script" and runner is not None:
                        runner.abort("Aborted by operator (Ctrl-])")
                        script_host.status_message("Script aborted by operator.")
                        runner.cleanup()
                        runner = None
                        _drain_rx_queue_to_terminal(script_host, stdout_fd, ansi_filter)
                        continue
                    if action == "script" and runner is None:
                        chosen = run_script_menu(
                            stdin_fd, stdout_fd, ansi_filter, resolved_script_dir, script_dialect
                        )
                        if chosen is not None:
                            c_path, c_args, c_dialect = chosen
                            runner = _launch_script(
                                script_host, c_path, c_dialect, c_args, resolved_script_dir
                            )
                        continue
                    after_start = idx + 2 if prefetched else idx + 1
                    after = user_bytes[after_start:]
                    if after and runner is None and script_host.sock is not None:
                        to_send = encode_input_chunk(
                            after, utf8_decoder, ansi_filter.cp437, state["bs_fix"], raw_tcp
                        )
                        if to_send:
                            try:
                                script_host.sock.sendall(to_send)
                            except OSError:
                                break
                    continue

                if runner is not None:
                    wait = runner.current_wait
                    if wait.capture_keys or script_host.keyboard_captured or wait.kind in ("key", "remote_or_key"):
                        for kb in user_bytes:
                            if runner is None:
                                break
                            runner.on_key_byte(kb)
                            _finish_runner_if_done()
                    elif wait.forward_keys and script_host.sock is not None:
                        to_send = encode_input_chunk(
                            user_bytes, utf8_decoder, ansi_filter.cp437, state["bs_fix"], raw_tcp
                        )
                        if to_send:
                            try:
                                script_host.sock.sendall(to_send)
                            except OSError:
                                script_host._drop_socket()
                                runner.on_disconnect()
                                _finish_runner_if_done()
                    else:
                        # Queue as type-ahead for $INKEY / GET / INPUTCH
                        script_host.kbd_queue.extend(user_bytes)
                elif script_host.sock is not None:
                    to_send = encode_input_chunk(
                        user_bytes, utf8_decoder, ansi_filter.cp437, state["bs_fix"], raw_tcp
                    )
                    if to_send:
                        try:
                            script_host.sock.sendall(to_send)
                        except OSError:
                            break

            # Advance timers (WAITFOR timeout, DELAY/PAUSE, WAITUNTIL, WHENIDLE)
            if runner is not None:
                runner.on_tick(script_host.now())
                _finish_runner_if_done()

            # Flush any buffered remote bytes if blocking DELAY just completed or script finished
            while runner is not None and script_host.rx_queue:
                wait = runner.current_wait
                if wait.kind == "delay" and not wait.render_remote:
                    break
                b = script_host.rx_queue.popleft()
                if wait.render_remote and script_host.get_option("script_echo", True):
                    rendered = ansi_filter.feed(bytes((b,)))
                    if rendered:
                        write_all(stdout_fd, rendered)
                runner.on_remote_byte(b)
                _finish_runner_if_done()
    finally:
        if runner is not None:
            runner.cleanup()
        if old_termios is not None:
            termios.tcsetattr(stdin_fd, termios.TCSADRAIN, old_termios)
        if os.isatty(stdout_fd):
            try:
                write_all(stdout_fd, b"\x1b[0m\n")
            except OSError:
                pass
        signal.signal(signal.SIGWINCH, old_winch)
        os.close(winch_r)
        os.close(winch_w)
        script_host._drop_socket()
        script_host.close_owned_logs()
        if log_fp is not None:
            try:
                log_fp.close()
            except OSError:
                pass

    sys.stderr.write("Connection closed.\n")
    return exit_code
