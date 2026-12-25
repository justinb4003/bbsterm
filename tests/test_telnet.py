"""Tests for Telnet IAC parsing and option negotiation."""

import struct
import unittest

from bbsterm.telnet import (
    DO,
    DONT,
    IAC,
    OPT_BINARY,
    OPT_ECHO,
    OPT_NAWS,
    OPT_SGA,
    OPT_TTYPE,
    SB,
    SE,
    TTYPE_IS,
    TTYPE_SEND,
    WILL,
    WONT,
    TelnetProcessor,
    escape_iac,
)


class _DummySock:
    def __init__(self) -> None:
        self.sent = bytearray()

    def sendall(self, data: bytes) -> None:
        self.sent.extend(data)


class TestTelnetProcessor(unittest.TestCase):
    def test_escape_iac(self):
        self.assertEqual(escape_iac(b"a\xffb\xff"), b"a\xff\xffb\xff\xff")

    def test_initial_negotiation_and_no_loop(self):
        sock = _DummySock()
        tp = TelnetProcessor(sock, lambda: (80, 25))
        tp.send_initial_negotiation()
        initial_len = len(sock.sent)
        self.assertIn(bytes((IAC, WILL, OPT_BINARY)), sock.sent)
        self.assertIn(bytes((IAC, DO, OPT_ECHO)), sock.sent)
        self.assertIn(bytes((IAC, DO, OPT_SGA)), sock.sent)

        # Server acknowledging already-negotiated options should NOT re-send
        sock.sent.clear()
        payload = tp.feed(
            bytes((IAC, WILL, OPT_BINARY, IAC, DO, OPT_BINARY, IAC, WILL, OPT_ECHO, IAC, WILL, OPT_SGA))
        )
        self.assertEqual(payload, b"")
        self.assertEqual(bytes(sock.sent), b"")
        self.assertGreater(initial_len, 0)

    def test_naws_sent_on_do_naws_and_escapes_255(self):
        sock = _DummySock()
        tp = TelnetProcessor(sock, lambda: (255, 40))
        tp.feed(bytes((IAC, DO, OPT_NAWS)))
        self.assertTrue(tp.naws_enabled)
        expected_body = escape_iac(struct.pack("!HH", 255, 40))
        self.assertIn(
            bytes((IAC, SB, OPT_NAWS)) + expected_body + bytes((IAC, SE)),
            bytes(sock.sent),
        )

    def test_ttype_subnegotiation_cycles(self):
        sock = _DummySock()
        tp = TelnetProcessor(sock, lambda: (80, 25))
        req = bytes((IAC, SB, OPT_TTYPE, TTYPE_SEND, IAC, SE))

        tp.feed(req)
        self.assertIn(bytes((IAC, SB, OPT_TTYPE, TTYPE_IS)) + b"ANSI-BBS" + bytes((IAC, SE)), sock.sent)
        sock.sent.clear()

        tp.feed(req)
        self.assertIn(bytes((IAC, SB, OPT_TTYPE, TTYPE_IS)) + b"ANSI" + bytes((IAC, SE)), sock.sent)
        sock.sent.clear()

        tp.feed(req)
        self.assertIn(bytes((IAC, SB, OPT_TTYPE, TTYPE_IS)) + b"XTERM" + bytes((IAC, SE)), sock.sent)

    def test_iac_iac_yields_literal_255_and_handles_split_chunks(self):
        sock = _DummySock()
        tp = TelnetProcessor(sock, lambda: (80, 25))
        stream = b"hi" + bytes((IAC, IAC)) + bytes((IAC, DO, 99)) + b"!"
        out = b"".join(tp.feed(bytes([b])) for b in stream)
        self.assertEqual(out, b"hi\xff!")
        self.assertEqual(bytes(sock.sent), bytes((IAC, WONT, 99)))

    def test_unknown_will_refused_with_dont(self):
        sock = _DummySock()
        tp = TelnetProcessor(sock, lambda: (80, 25))
        tp.feed(bytes((IAC, WILL, 99)))
        self.assertEqual(bytes(sock.sent), bytes((IAC, DONT, 99)))


if __name__ == "__main__":
    unittest.main()
