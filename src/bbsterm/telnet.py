"""Incremental Telnet IAC parser and BBS option negotiator."""

from __future__ import annotations

import struct
from typing import Callable, Protocol

# Telnet protocol bytes (RFC 854 / 856 / 857 / 858 / 1073 / 1091)
IAC = 255
DONT = 254
DO = 253
WONT = 252
WILL = 251
SB = 250
SE = 240

OPT_BINARY = 0
OPT_ECHO = 1
OPT_SGA = 3
OPT_TTYPE = 24
OPT_NAWS = 31

TTYPE_IS = 0
TTYPE_SEND = 1


class _Sendable(Protocol):
    def sendall(self, data: bytes) -> None: ...


def escape_iac(data: bytes) -> bytes:
    """Double literal 0xFF bytes for Telnet transmission."""
    return data.replace(b"\xff", b"\xff\xff")


class TelnetProcessor:
    """Incremental Telnet IAC parser and option negotiator."""

    DATA = 0
    IAC_STATE = 1
    DO_STATE = 2
    DONT_STATE = 3
    WILL_STATE = 4
    WONT_STATE = 5
    SB_STATE = 6
    SB_IAC_STATE = 7

    def __init__(
        self,
        sock: _Sendable,
        get_size_fn: Callable[[], tuple[int, int]],
    ) -> None:
        self.sock = sock
        self.get_size_fn = get_size_fn
        self.state = self.DATA
        self.sb_buf = bytearray()
        self.sent_will: set[int] = set()
        self.sent_do: set[int] = set()
        self.naws_enabled = False
        self.ttype_list = [b"ANSI-BBS", b"ANSI", b"XTERM"]
        self.ttype_idx = 0

    def _send(self, data: bytes) -> None:
        self.sock.sendall(data)

    def send_will(self, opt: int) -> None:
        if opt not in self.sent_will:
            self.sent_will.add(opt)
            self._send(bytes((IAC, WILL, opt)))

    def send_do(self, opt: int) -> None:
        if opt not in self.sent_do:
            self.sent_do.add(opt)
            self._send(bytes((IAC, DO, opt)))

    def send_initial_negotiation(self) -> None:
        self.send_will(OPT_BINARY)
        self.send_do(OPT_BINARY)
        self.send_do(OPT_ECHO)
        self.send_do(OPT_SGA)
        self.send_will(OPT_NAWS)
        self.send_will(OPT_TTYPE)

    def send_naws(self) -> None:
        if not self.naws_enabled:
            return
        cols, rows = self.get_size_fn()
        payload = escape_iac(struct.pack("!HH", cols, rows))
        self._send(bytes((IAC, SB, OPT_NAWS)) + payload + bytes((IAC, SE)))

    def _handle_do(self, opt: int) -> None:
        if opt in (OPT_BINARY, OPT_NAWS, OPT_TTYPE, OPT_SGA):
            self.send_will(opt)
            if opt == OPT_NAWS:
                self.naws_enabled = True
                self.send_naws()
        else:
            self._send(bytes((IAC, WONT, opt)))

    def _handle_dont(self, opt: int) -> None:
        if opt == OPT_NAWS:
            self.naws_enabled = False
        if opt in self.sent_will:
            self.sent_will.discard(opt)
            self._send(bytes((IAC, WONT, opt)))

    def _handle_will(self, opt: int) -> None:
        if opt in (OPT_BINARY, OPT_ECHO, OPT_SGA):
            self.send_do(opt)
        else:
            self._send(bytes((IAC, DONT, opt)))

    def _handle_wont(self, opt: int) -> None:
        if opt in self.sent_do:
            self.sent_do.discard(opt)
            self._send(bytes((IAC, DONT, opt)))

    def _handle_subneg(self, buf: bytes) -> None:
        if len(buf) >= 2 and buf[0] == OPT_TTYPE and buf[1] == TTYPE_SEND:
            term = self.ttype_list[min(self.ttype_idx, len(self.ttype_list) - 1)]
            self.ttype_idx += 1
            self._send(
                bytes((IAC, SB, OPT_TTYPE, TTYPE_IS))
                + escape_iac(term)
                + bytes((IAC, SE))
            )

    def feed(self, data: bytes) -> bytes:
        out = bytearray()
        for b in data:
            st = self.state
            if st == self.DATA:
                if b == IAC:
                    self.state = self.IAC_STATE
                else:
                    out.append(b)
            elif st == self.IAC_STATE:
                if b == IAC:
                    out.append(IAC)
                    self.state = self.DATA
                elif b == DO:
                    self.state = self.DO_STATE
                elif b == DONT:
                    self.state = self.DONT_STATE
                elif b == WILL:
                    self.state = self.WILL_STATE
                elif b == WONT:
                    self.state = self.WONT_STATE
                elif b == SB:
                    self.sb_buf.clear()
                    self.state = self.SB_STATE
                else:
                    # NOP, GA, AYT, etc.
                    self.state = self.DATA
            elif st == self.DO_STATE:
                self._handle_do(b)
                self.state = self.DATA
            elif st == self.DONT_STATE:
                self._handle_dont(b)
                self.state = self.DATA
            elif st == self.WILL_STATE:
                self._handle_will(b)
                self.state = self.DATA
            elif st == self.WONT_STATE:
                self._handle_wont(b)
                self.state = self.DATA
            elif st == self.SB_STATE:
                if b == IAC:
                    self.state = self.SB_IAC_STATE
                else:
                    self.sb_buf.append(b)
            elif st == self.SB_IAC_STATE:
                if b == SE:
                    self._handle_subneg(bytes(self.sb_buf))
                    self.sb_buf.clear()
                    self.state = self.DATA
                elif b == IAC:
                    self.sb_buf.append(IAC)
                    self.state = self.SB_STATE
                else:
                    self.sb_buf.clear()
                    self.state = self.DATA
        return bytes(out)
