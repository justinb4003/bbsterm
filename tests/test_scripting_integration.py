"""End-to-end integration tests for scripting CLI, dialect detection, hotkeys, and PTY sessions."""

from __future__ import annotations

import os
from pathlib import Path
import pty
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from bbsterm.cli import main
from bbsterm.scripting import (
    TELEMATE_BINARY_MAGIC,
    check_script,
    detect_script_dialect,
    detect_script_dialect_from_text,
)


def _start_mock_bbs(handler):
    """Start a local TCP mock BBS server on an ephemeral port. Returns (port, stop_fn)."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    srv.listen(4)
    srv.settimeout(0.5)
    stop_event = threading.Event()
    received_log: list[bytes] = []

    def _serve():
        while not stop_event.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            t = threading.Thread(
                target=handler, args=(conn, received_log), daemon=True
            )
            t.start()
        srv.close()

    thread = threading.Thread(target=_serve, daemon=True)
    thread.start()

    def _stop():
        stop_event.set()
        thread.join(timeout=2)

    return port, received_log, _stop


def _strip_telnet_iac(data: bytes) -> bytes:
    """Minimal helper to strip Telnet IAC commands from client bytes in mock server."""
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        if data[i] == 0xFF and i + 1 < n:
            cmd = data[i + 1]
            if cmd == 0xFF:
                out.append(0xFF)
                i += 2
            elif cmd in (251, 252, 253, 254):  # WILL/WONT/DO/DONT
                i += 3
            elif cmd == 250:  # SB ... IAC SE
                j = i + 2
                while j + 1 < n and not (data[j] == 0xFF and data[j + 1] == 0xF0):
                    j += 1
                i = j + 2
            else:
                i += 2
        else:
            out.append(data[i])
            i += 1
    return bytes(out)


def _run_bbs_in_pty(args: list[str], script_actions, timeout: float = 8.0) -> tuple[int, bytes]:
    """Run `python -m bbsterm <args>` inside a real PTY and execute timed input actions."""
    master_fd, slave_fd = pty.openpty()
    env = os.environ.copy()
    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = src_dir + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")

    proc = subprocess.Popen(
        [sys.executable, "-m", "bbsterm", *args],
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        env=env,
        close_fds=True,
    )
    os.close(slave_fd)

    output = bytearray()
    start = time.monotonic()
    action_idx = 0

    try:
        while True:
            now = time.monotonic()
            if now - start > timeout:
                proc.kill()
                break

            # Trigger scripted user inputs when predicates match
            while action_idx < len(script_actions):
                pred, payload = script_actions[action_idx]
                if pred(bytes(output), now - start):
                    os.write(master_fd, payload)
                    action_idx += 1
                else:
                    break

            r, _, _ = select.select([master_fd], [], [], 0.05)
            if master_fd in r:
                try:
                    chunk = os.read(master_fd, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                output.extend(chunk)

            if proc.poll() is not None:
                # Drain any remaining PTY output
                while True:
                    r2, _, _ = select.select([master_fd], [], [], 0.05)
                    if master_fd not in r2:
                        break
                    try:
                        chunk = os.read(master_fd, 4096)
                    except OSError:
                        break
                    if not chunk:
                        break
                    output.extend(chunk)
                break
    finally:
        os.close(master_fd)
        proc.wait(timeout=2)

    return proc.returncode, bytes(output)


class TestDialectDetectionAndCLI(unittest.TestCase):
    def test_detect_qmodem_vs_telemate(self):
        q_src = """
        ; QModem login
        STRING USER
        ASSIGN USER "Alice"
        TIMEOUT 30 FAIL
        WHEN "Press Enter" "^M"
        WAITFOR "Login:"
        SEND "$USER^M"
        EXIT
        FAIL:
        DISPLAYLN "Timed out"
        EXIT
        """
        t_src = """
        ; Telemate login
        STRING User
        User = "Alice"
        SET AutoStop, On
        WAITFOR "Login:", "Name:", 30
        IF FOUND
            PUT User
        ENDIF
        STOP
        """
        self.assertEqual(detect_script_dialect_from_text(q_src, "login.scr"), "qmodem")
        self.assertEqual(detect_script_dialect_from_text(t_src, "login.scr"), "telemate")

    def test_binary_tms_detection_and_cli_check(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            bin_path = Path(tmpdir) / "OLD.TMS"
            bin_path.write_bytes(TELEMATE_BINARY_MAGIC + b"  \x00\x00\x01\x02")
            self.assertEqual(detect_script_dialect(bin_path), "telemate-binary")
            res = check_script(bin_path)
            self.assertFalse(res.ok)
            self.assertEqual(res.errors[0].code, "COMPILED_TMS_BINARY")
            self.assertEqual(main(["--check-script", str(bin_path)]), 1)

    def test_cli_check_compile_and_list_scripts(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            q_ok = Path(tmpdir) / "good_q.scr"
            q_ok.write_text('TIMEOUT 10\nWAITFOR "Ready"\nSEND "HI^M"\nEXIT\n', encoding="utf-8")

            q_bad = Path(tmpdir) / "bad_q.scr"
            q_bad.write_text('GOTO NOWHERE\nEXIT\n', encoding="utf-8")

            t_ok = Path(tmpdir) / "good_t.scr"
            t_ok.write_text(
                'INTEGER n\nn = 1\nIF n = 1\n  PRINT "ok"\nENDIF\nSTOP\n',
                encoding="utf-8",
            )

            t_undecl = Path(tmpdir) / "undecl_t.scr"
            t_undecl.write_text('x = 5\nPRINT x\nSTOP\n', encoding="utf-8")

            self.assertEqual(main(["--check-script", str(q_ok)]), 0)
            self.assertEqual(main(["--compile", str(q_bad)]), 1)
            self.assertEqual(main(["--compile", str(t_ok), "--strict"]), 0)
            # Without --strict, implicit vars pass; with --strict (TMS /d), they fail
            self.assertEqual(main(["--check-script", str(t_undecl)]), 0)
            self.assertEqual(main(["--check-script", str(t_undecl), "--strict"]), 1)
            self.assertEqual(main(["--list-scripts", "--script-dir", tmpdir]), 0)

    def test_bookmark_add_with_linked_script(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmpdir}):
                rc = main(["--add", "mybbs", "bbs.example.org", "4003", "--script", "login.scr"])
                self.assertEqual(rc, 0)
                self.assertEqual(main(["--list"]), 0)


class TestLivePTYScripting(unittest.TestCase):
    def test_qmodem_autologin_over_real_telnet_and_pty(self):
        def _bbs_handler(conn: socket.socket, log: list[bytes]):
            try:
                conn.settimeout(3.0)
                conn.sendall(b"\x1b[1;33mPress [Enter]\x1b[0m to continue")
                buf = b""
                while b"\r" not in buf:
                    chunk = conn.recv(1024)
                    if not chunk:
                        return
                    buf += _strip_telnet_iac(chunk)
                log.append(buf)
                conn.sendall(b"\r\n\x1b[1;36mUser-ID:\x1b[0m ")
                buf = b""
                while b"\r" not in buf:
                    chunk = conn.recv(1024)
                    if not chunk:
                        return
                    buf += _strip_telnet_iac(chunk)
                log.append(buf)
                conn.sendall(b"\r\nPassword: ")
                buf = b""
                while b"\r" not in buf:
                    chunk = conn.recv(1024)
                    if not chunk:
                        return
                    buf += _strip_telnet_iac(chunk)
                log.append(buf)
                conn.sendall(b"\r\nWelcome to Main Menu!\r\n")
                time.sleep(0.5)
            except OSError:
                pass
            finally:
                conn.close()

        port, received, stop = _start_mock_bbs(_bbs_handler)
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                scr = Path(tmpdir) / "qlogin.scr"
                scr.write_text(
                    'TIMEOUT 10\n'
                    'WHEN "Press [Enter]" "^M"\n'
                    'WHEN "User-ID:" "$0^M"\n'
                    'WHEN "Password:" "$PASSWORD^M"\n'
                    'WAITFOR "Main Menu"\n'
                    'WHEN\n'
                    'DISPLAYLN "QMODEM_LOGIN_OK"\n'
                    'EXIT\n',
                    encoding="utf-8",
                )
                rc, out = _run_bbs_in_pty(
                    [
                        f"127.0.0.1:{port}",
                        "--script",
                        str(scr),
                        "--script-arg",
                        "Justin",
                        "--script-password",
                        "hunter2",
                    ],
                    script_actions=[
                        (lambda buf, _t: b"QMODEM_LOGIN_OK" in buf, b"\x1dq"),
                    ],
                )
                self.assertEqual(rc, 0)
                self.assertIn(b"QMODEM_LOGIN_OK", out)
                joined = b"".join(received)
                self.assertIn(b"Justin\r", joined)
                self.assertIn(b"hunter2\r", joined)
        finally:
            stop()

    def test_telemate_autologin_over_real_telnet_and_pty(self):
        def _bbs_handler(conn: socket.socket, log: list[bytes]):
            try:
                conn.settimeout(3.0)
                conn.sendall(b"ANSI graphics? ")
                buf = b""
                while b"\r" not in buf:
                    chunk = conn.recv(1024)
                    if not chunk:
                        return
                    buf += _strip_telnet_iac(chunk)
                log.append(buf)
                conn.sendall(b"\r\nPassword: ")
                buf = b""
                while b"\r" not in buf:
                    chunk = conn.recv(1024)
                    if not chunk:
                        return
                    buf += _strip_telnet_iac(chunk)
                log.append(buf)
                conn.sendall(b"\r\nMain Menu>\r\n")
                time.sleep(0.5)
            except OSError:
                pass
            finally:
                conn.close()

        port, received, stop = _start_mock_bbs(_bbs_handler)
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                scr = Path(tmpdir) / "tlogin.scr"
                scr.write_text(
                    'SET AutoStop, On\n'
                    'WAITFOR "ANSI graphics?", "Password:", 10\n'
                    'IF FOUND = 1\n'
                    '    PUT "Y"\n'
                    'ENDIF\n'
                    'WAITFOR "Password:", 10\n'
                    'IF FOUND\n'
                    '    PUT "^&"\n'
                    'ENDIF\n'
                    'WAITFOR "Main Menu>", 10\n'
                    'IF FOUND\n'
                    '    PRINT "TELEMATE_LOGIN_OK"\n'
                    'ENDIF\n'
                    'STOP\n',
                    encoding="utf-8",
                )
                rc, out = _run_bbs_in_pty(
                    [
                        f"127.0.0.1:{port}",
                        "--script",
                        str(scr),
                        "--script-password",
                        "swordfish",
                    ],
                    script_actions=[
                        (lambda buf, _t: b"TELEMATE_LOGIN_OK" in buf, b"\x1dq"),
                    ],
                )
                self.assertEqual(rc, 0)
                self.assertIn(b"TELEMATE_LOGIN_OK", out)
                joined = b"".join(received)
                self.assertIn(b"Y\r", joined)
                self.assertIn(b"swordfish\r", joined)
        finally:
            stop()

    def test_alt_f_menu_launch_and_alt_s_abort_in_pty(self):
        def _bbs_handler(conn: socket.socket, log: list[bytes]):
            try:
                conn.settimeout(5.0)
                conn.sendall(b"BBS READY\r\n")
                while True:
                    chunk = conn.recv(1024)
                    if not chunk:
                        break
                    clean = _strip_telnet_iac(chunk)
                    if clean:
                        log.append(clean)
                        conn.sendall(b"ECHO:" + clean)
            except OSError:
                pass
            finally:
                conn.close()

        port, received, stop = _start_mock_bbs(_bbs_handler)
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                # Script 1: waits forever for a prompt that never comes (to test Alt-S abort)
                wait_scr = Path(tmpdir) / "01_wait.scr"
                wait_scr.write_text(
                    'SEND "HELLO_FROM_MENU^M"\n'
                    'TIMEOUT 60\n'
                    'WAITFOR "NEVER_APPEARS"\n'
                    'EXIT\n',
                    encoding="utf-8",
                )
                rc, out = _run_bbs_in_pty(
                    [f"127.0.0.1:{port}", "--script-dir", tmpdir],
                    script_actions=[
                        # Wait for BBS banner, press Alt-F to open script launcher
                        (lambda buf, _t: b"BBS READY" in buf, b"\x1bf"),
                        # Once menu appears, pick [1] + Enter
                        (lambda buf, _t: b"[bbs scripts]" in buf, b"1\r"),
                        # Once script sent HELLO_FROM_MENU and server echoed it, press Alt-S to abort
                        (lambda buf, _t: b"ECHO:HELLO_FROM_MENU" in buf, b"\x1bs"),
                        # After abort message appears, confirm session is still alive and quit via Ctrl-] q
                        (lambda buf, _t: b"Script aborted" in buf, b"\x1dq"),
                    ],
                )
                self.assertEqual(rc, 0)
                self.assertIn(b"[bbs scripts]", out)
                self.assertIn(b"ECHO:HELLO_FROM_MENU", out)
                self.assertIn(b"Script aborted", out)
        finally:
            stop()


if __name__ == "__main__":
    unittest.main()
