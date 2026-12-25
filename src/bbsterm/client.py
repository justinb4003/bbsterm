"""Interactive terminal session loop for bbsterm."""

from __future__ import annotations

import codecs
import fcntl
import os
import select
import signal
import socket
import struct
import sys
import termios
import tty

from .ansi import AnsiVgaFilter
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
    sock: socket.socket,
    telnet: TelnetProcessor | None,
    ansi_filter: AnsiVgaFilter,
    state: dict,
) -> bool:
    """Show a compact inline escape menu. Returns True to disconnect."""
    enc = "CP437" if ansi_filter.cp437 else "UTF-8"
    vga = "VGA" if ansi_filter.vga_colors else "term"
    ice = "on" if ansi_filter.ice_colors else "off"
    bs = "0x08" if state["bs_fix"] else "0x7F"
    menu = (
        f"\r\n\x1b[0;38;2;255;255;85;48;2;0;0;170m[bbs]\x1b[0m "
        f"(q)uit (])^] (e)nc:{enc} (v)ga:{vga} (i)ce:{ice} (b)s:{bs} (n)aws (Enter)resume > "
    ).encode("utf-8")
    write_all(stdout_fd, menu)
    try:
        ch = os.read(stdin_fd, 1)
    except OSError:
        return True
    if not ch or ch in (b"q", b"Q", b"\x03", b"\x04"):
        write_all(stdout_fd, b"disconnecting...\r\n")
        return True
    if ch == b"]":
        try:
            sock.sendall(b"\x1d")
        except OSError:
            return True
        write_all(stdout_fd, b"sent ^]\r\n")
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
                return True
            write_all(stdout_fd, b"sent window size\r\n")
        else:
            write_all(stdout_fd, b"NAWS disabled in raw mode\r\n")
    else:
        write_all(stdout_fd, b"resumed\r\n")

    if ansi_filter.vga_colors:
        write_all(stdout_fd, ansi_filter.render_current_sgr())
    return False


def connect_bbs(
    host: str,
    port: int,
    cp437_mode: bool = True,
    vga_colors: bool = True,
    ice_colors: bool = False,
    bs_fix: bool = True,
    raw_tcp: bool = False,
    size_override: tuple[int, int] | None = None,
    log_path: str | None = None,
) -> int:
    stdin_fd = sys.stdin.fileno()
    stdout_fd = sys.stdout.fileno()
    is_tty = os.isatty(stdin_fd)

    sys.stderr.write(f"Connecting to {host}:{port}...\n")
    sys.stderr.flush()

    try:
        sock = socket.create_connection((host, port), timeout=15)
    except OSError as exc:
        sys.stderr.write(f"Connection failed: {exc}\n")
        return 1

    sock.settimeout(None)
    # Enable TCP keepalive so idle sessions survive NAT timeouts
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
    sys.stderr.write(
        f"Connected to {host}:{port} "
        f"[{'CP437' if cp437_mode else 'UTF-8'} | {color_label} | escape: Ctrl-]]\n"
    )
    sys.stderr.flush()

    log_fp = open(log_path, "ab") if log_path else None

    telnet: TelnetProcessor | None = None
    if not raw_tcp:
        telnet = TelnetProcessor(sock, lambda: get_term_size(stdout_fd, size_override))
        telnet.send_initial_negotiation()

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

    state = {"bs_fix": bs_fix}
    utf8_decoder = codecs.getincrementaldecoder("utf-8")("replace")

    try:
        if is_tty:
            tty.setraw(stdin_fd)
        # Prime terminal with authentic DOS light-gray on pure black so even
        # the very first \x1b[2J clears to pure VGA black instead of theme bg.
        if vga_colors:
            write_all(stdout_fd, ansi_filter.render_current_sgr())

        while True:
            rlist = [sock, stdin_fd, winch_r]
            try:
                ready, _, _ = select.select(rlist, [], [])
            except InterruptedError:
                continue

            if winch_r in ready:
                try:
                    os.read(winch_r, 64)
                except OSError:
                    pass
                if telnet is not None and size_override is None:
                    try:
                        telnet.send_naws()
                    except OSError:
                        break

            if sock in ready:
                try:
                    data = sock.recv(4096)
                except OSError:
                    break
                if not data:
                    break
                payload = data if telnet is None else telnet.feed(data)
                if payload:
                    if log_fp is not None:
                        log_fp.write(payload)
                        log_fp.flush()
                    rendered = ansi_filter.feed(payload)
                    if rendered:
                        write_all(stdout_fd, rendered)

            if stdin_fd in ready:
                try:
                    user_bytes = os.read(stdin_fd, 1024)
                except OSError:
                    break
                if not user_bytes:
                    break

                if b"\x1d" in user_bytes:
                    idx = user_bytes.index(b"\x1d")
                    before = user_bytes[:idx]
                    try:
                        if before:
                            to_send = encode_input_chunk(
                                before, utf8_decoder, ansi_filter.cp437, state["bs_fix"], raw_tcp
                            )
                            if to_send:
                                sock.sendall(to_send)
                        if run_escape_menu(stdin_fd, stdout_fd, sock, telnet, ansi_filter, state):
                            break
                        after = user_bytes[idx + 1 :]
                        if after:
                            to_send = encode_input_chunk(
                                after, utf8_decoder, ansi_filter.cp437, state["bs_fix"], raw_tcp
                            )
                            if to_send:
                                sock.sendall(to_send)
                    except OSError:
                        break
                else:
                    to_send = encode_input_chunk(
                        user_bytes, utf8_decoder, ansi_filter.cp437, state["bs_fix"], raw_tcp
                    )
                    if to_send:
                        try:
                            sock.sendall(to_send)
                        except OSError:
                            break
    finally:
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
        try:
            sock.close()
        except OSError:
            pass
        if log_fp is not None:
            log_fp.close()

    sys.stderr.write("Connection closed.\n")
    return 0
