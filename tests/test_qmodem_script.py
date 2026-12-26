"""Comprehensive unit tests for the QModem 4.5x (.SCR) scripting engine."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from bbsterm.scripting.base import FakeScriptHost
from bbsterm.scripting.qmodem import (
    QModemRunner,
    check_qmodem_script,
    check_qmodem_source,
)


class QModemRuntimeTests(unittest.TestCase):
    """Runtime interpreter tests using deterministic FakeScriptHost."""

    def test_autologin_when_type1_type2_waitfor_ansi_and_timeout(self) -> None:
        src = """
        TURNON 8_BIT
        TURNOFF CASE
        STRING HANDLE
        ASSIGN HANDLE "SysopUser"
        TIMEOUT 30 LOGIN_TIMEOUT
        WHEN
        WHEN "ANSI graphics" "Y^M"
        WHEN "Password:" "$PASSWORD^M"
        WHEN "NO CARRIER" DISCONNECTED
        WAITFOR "Main Menu"
        WHEN
        SEND "DONE^M"
        EXIT

        LOGIN_TIMEOUT:
        SEND "TIMEDOUT^M"
        EXIT

        DISCONNECTED:
        WHEN
        SEND "DROPPED^M"
        EXIT
        """
        host = FakeScriptHost(conn_info={"password": "MySecret"})
        runner = QModemRunner.from_source(host, src)
        req = runner.start()
        self.assertEqual(req.kind, "remote")
        self.assertEqual(req.deadline, 1030.0)
        self.assertTrue(req.forward_keys)

        # Feed ANSI-colored prompts matching Type 1 WHENs
        req = host.feed_remote_and_pump(
            runner, b"\x1b[1;36mWant ANSI graphics?\x1b[0m "
        )
        self.assertEqual(bytes(host.sent_remote), b"Y\r")
        self.assertFalse(runner.finished)
        # Type 1 WHEN must NOT reset the WAITFOR timeout deadline
        self.assertEqual(req.deadline, 1030.0)

        host.advance_time(10.0)
        req = host.feed_remote_and_pump(
            runner, b"\x1b[1;33mPass\x1b[0mword: "
        )
        self.assertEqual(bytes(host.sent_remote), b"Y\rMySecret\r")
        self.assertEqual(req.deadline, 1030.0)

        # Feed final WAITFOR target with ANSI codes
        req = host.feed_remote_and_pump(
            runner, b"Welcome to \x1b[32mMain Menu\x1b[0m\r\n"
        )
        self.assertTrue(runner.finished)
        self.assertEqual(req.kind, "done")
        self.assertEqual(bytes(host.sent_remote), b"Y\rMySecret\rDONE\r")

        # Now verify Type 2 WHEN branch on NO CARRIER
        host2 = FakeScriptHost()
        runner2 = QModemRunner.from_source(host2, src)
        runner2.start()
        host2.feed_remote_and_pump(runner2, b"\r\nNO CARRIER\r\n")
        self.assertTrue(runner2.finished)
        self.assertEqual(bytes(host2.sent_remote), b"DROPPED\r")

        # Verify TIMEOUT label branch
        host3 = FakeScriptHost()
        runner3 = QModemRunner.from_source(host3, src)
        runner3.start()
        host3.advance_time(29.9)
        runner3.on_tick(host3.now())
        self.assertFalse(runner3.finished)
        host3.advance_time(0.2)
        runner3.on_tick(host3.now())
        self.assertTrue(runner3.finished)
        self.assertEqual(bytes(host3.sent_remote), b"TIMEDOUT\r")

    def test_waitfor_timeout_without_label_halts_with_error(self) -> None:
        src = """
        TIMEOUT 5
        WAITFOR "NEVER"
        SEND "SHOULD_NOT_RUN"
        """
        host = FakeScriptHost()
        runner = QModemRunner.from_source(host, src)
        req = runner.start()
        self.assertEqual(req.kind, "remote")
        host.advance_time(5.0)
        req = runner.on_tick(host.now())
        self.assertTrue(runner.finished)
        self.assertEqual(req.kind, "done")
        self.assertEqual(runner.error_message, "Script Timeout")
        self.assertEqual(bytes(host.sent_remote), b"")

    def test_waitfor_case_and_when_cached_case_and_7bit_mask(self) -> None:
        # WHEN caches case_sensitive at registration time!
        src = """
        TURNON CASE
        WHEN "Exact" "HIT^M"
        TURNOFF CASE
        TURNOFF 8_BIT
        WAITFOR "done"
        SEND "OK"
        """
        host = FakeScriptHost()
        runner = QModemRunner.from_source(host, src)
        runner.start()

        # Lowercase 'exact' must NOT fire the WHEN registered while CASE was ON
        host.feed_remote_and_pump(runner, b"exact")
        self.assertEqual(bytes(host.sent_remote), b"")

        # Exact case fires WHEN
        host.feed_remote_and_pump(runner, b"Exact")
        self.assertEqual(bytes(host.sent_remote), b"HIT\r")

        # High-bit-set 'DONE' matches case-insensitively with TURNOFF 8_BIT
        masked = bytes(b | 0x80 for b in b"DONE")
        host.feed_remote_and_pump(runner, masked)
        self.assertTrue(runner.finished)
        self.assertEqual(bytes(host.sent_remote), b"HIT\rOK")

    def test_send_escapes_caret_tilde_and_pace(self) -> None:
        src = """
        TURNON ECHO
        SEND "A^^B^@^m^~C"
        SEND "XY" PACE=20
        """
        host = FakeScriptHost(start_time=100.0)
        runner = QModemRunner.from_source(host, src)

        # First SEND emits up to ^~, then yields 600ms delay
        req = runner.start()
        self.assertEqual(bytes(host.sent_remote), b"A^B\x00\r")
        self.assertEqual(req.kind, "delay")
        self.assertAlmostEqual(req.deadline or 0.0, 100.6, places=6)

        # Advance 0.6s -> emits 'C', starts PACE=20 delay before 'X'
        host.advance_time(0.6)
        req = runner.on_tick(host.now())
        self.assertEqual(bytes(host.sent_remote), b"A^B\x00\rC")
        self.assertEqual(req.kind, "delay")
        self.assertAlmostEqual(req.deadline or 0.0, 100.62, places=6)

        # Advance 20ms -> sends 'X', yields 20ms
        host.advance_time(0.02)
        req = runner.on_tick(host.now())
        self.assertEqual(bytes(host.sent_remote), b"A^B\x00\rCX")
        self.assertEqual(req.kind, "delay")

        # Advance 20ms -> sends 'Y', yields final 20ms
        host.advance_time(0.02)
        req = runner.on_tick(host.now())
        self.assertEqual(bytes(host.sent_remote), b"A^B\x00\rCXY")
        self.assertEqual(req.kind, "delay")

        # Advance final 20ms -> finished
        host.advance_time(0.02)
        req = runner.on_tick(host.now())
        self.assertTrue(runner.finished)
        self.assertEqual(req.kind, "done")
        # Local echo was turned on
        self.assertIn("XY", "".join(host.local_output))

    def test_variable_substitution_prefix_order_dollar_and_quote_safety(self) -> None:
        src = """
        ; Declare longer variable before shorter prefix vs shorter before longer
        STRING AA A
        STRING B BB
        STRING TRICKY CMD
        ASSIGN AA "DOUBLE"
        ASSIGN A "SINGLE"
        ASSIGN B "SHORT"
        ASSIGN BB "LONG"
        ASSIGN TRICKY 'He said "hi" $$0'
        ASSIGN CMD "SEND"

        SEND "$0-$1-$$-$AA-$A-$BB-$B^M"
        SEND "$TRICKY^M"
        $CMD "DYN^M"
        """
        host = FakeScriptHost()
        runner = QModemRunner.from_source(host, src, args=["arg0", "arg1"])
        runner.start()
        self.assertTrue(runner.finished)
        self.assertIsNone(runner.error_message)
        # Note: $BB expands $B ("SHORT") + "B" because B was declared before BB!
        # And $TRICKY holds literal quotes and literal $0 without re-expanding $0!
        expected = b'arg0-arg1-$-DOUBLE-SINGLE-SHORTB-SHORT\rHe said "hi" $0\rDYN\r'
        self.assertEqual(bytes(host.sent_remote), expected)

    def test_system_variables(self) -> None:
        src = """
        GOTOXY 12 7
        COLOR 30
        SEND "$DATE|$TIME|$ATTR|$WHEREX|$WHEREY|$LAST_ROW|$LAST_COL|"
        SEND "$BOARD|$NUMBER|$PASSWORD|$SPEED|$COM|$DLPATH|$ULPATH|$SCPATH|$MEMO|$USERID"
        """
        host = FakeScriptHost(
            term_size=(80, 25),
            wall_time=datetime(1996, 2, 6, 14, 30, 5),
            conn_info={
                "board": "Mustang HQ",
                "number": "bbs.example.org:23",
                "password": "pw",
                "speed": "TELNET",
                "com": "8-N-1",
                "download_dir": "/dl",
                "upload_dir": "/ul",
                "script_dir": "/sc",
                "memo": "my-memo",
                "userid": "alice",
            },
        )
        runner = QModemRunner.from_source(host, src)
        runner.start()
        self.assertTrue(runner.finished)
        self.assertEqual(
            bytes(host.sent_remote).decode("ascii"),
            "02-06-96|14:30:05|30|12|7|24|80|Mustang HQ|bbs.example.org:23|pw|TELNET|8-N-1|/dl|/ul|/sc|my-memo|alice",
        )

    def test_if_numeric_string_and_condition_macros(self) -> None:
        src = """
        STRING OUT
        ASSIGN OUT ""
        IF "10" > "2" N1
        GOTO FAIL
        N1:
        IF "05" = "5" N2
        GOTO FAIL
        N2:
        IF "-3" < "2" N3
        GOTO FAIL
        N3:
        IF "5" <= "5" N4
        GOTO FAIL
        N4:
        IF "6" >= "5" N5
        GOTO FAIL
        N5:
        IF "abc" = "ABC" S1
        GOTO FAIL
        S1:
        IF "beta" <> "ALPHA" S2
        GOTO FAIL
        S2:
        IF $ONLINE C1
        GOTO FAIL
        C1:
        IF $OFFLINE FAIL
        IF $SUCCESS C2
        GOTO FAIL
        C2:
        IF $INKEY C3
        GOTO FAIL
        C3:
        DOWNLOAD Z test.zip
        IF $FAIL PASS
        GOTO FAIL

        PASS:
        SEND "ALL_PASS"
        EXIT
        FAIL:
        SEND "FAILED"
        EXIT
        """
        host = FakeScriptHost(online=True)
        host.kbd_queue.append(ord("x"))  # Make $INKEY true
        runner = QModemRunner.from_source(host, src)
        runner.start()
        self.assertTrue(runner.finished)
        self.assertEqual(bytes(host.sent_remote), b"ALL_PASS")

    def test_gosub_return_nested_script_push_pop_incr_decr(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            child = tmp_path / "child.scr"
            child.write_text(
                """
                SEND "CHILD:$0:$1|"
                GOSUB SUB1
                RETURN
                SUB1:
                SEND "SUB1|"
                RETURN
                """,
                encoding="utf-8",
            )
            parent = tmp_path / "parent.scr"
            parent.write_text(
                """
                STRING N V1 V2
                ASSIGN N 32767
                INCR N
                SEND "WRAP_UP=$N|"
                DECR N
                SEND "WRAP_DN=$N|"
                PUSH "first"
                PUSH "second"
                POP V1
                POP V2
                SEND "STACK=$V1,$V2|"
                POP V1
                IF "$V1" = "" EMPTY_OK
                SEND "NOT_EMPTY|"
                EMPTY_OK:
                SCRIPT child "alpha beta"
                SEND "BACK:$0"
                EXIT
                """,
                encoding="utf-8",
            )
            host = FakeScriptHost()
            runner = QModemRunner(host, parent)
            runner.start()
            self.assertTrue(runner.finished)
            self.assertIsNone(runner.error_message)
            self.assertEqual(
                bytes(host.sent_remote).decode("ascii"),
                "WRAP_UP=0|WRAP_DN=32767|STACK=second,first|CHILD:alpha:beta|SUB1|BACK:alpha",
            )

    def test_input_commands_editing_and_online_disconnect(self) -> None:
        src = """
        STRING A B C D
        GET A 5
        GETR B 10
        GETX C 10 ")"
        INKEY D
        SEND "RES=$A|$B|$C|$D"
        """
        host = FakeScriptHost(online=True)
        runner = QModemRunner.from_source(host, src)
        req = runner.start()
        self.assertEqual(req.kind, "key")
        self.assertTrue(host.keyboard_captured)

        # GET A 5: type 'abx' + Backspace + 'cdefgh' (clamped to 5 -> 'abcde') + Enter
        req = host.feed_keys_and_pump(runner, b"abx\x08cdefgh\r")
        self.assertEqual(req.kind, "remote_or_key")

        # GETR B 10: feed from remote; GETR echoes back to remote + CRLF
        req = host.feed_remote_and_pump(runner, b"hi\r")
        self.assertEqual(bytes(host.sent_remote), b"hi\r\n")
        self.assertEqual(req.kind, "remote_or_key")

        # GETX C 10 ")": stops at ')' without storing ')'
        req = host.feed_remote_and_pump(runner, b"sec42)")
        self.assertEqual(req.kind, "remote_or_key")

        # INKEY D: single key, no echo
        req = host.feed_keys_and_pump(runner, b"Q")
        self.assertTrue(runner.finished)
        self.assertFalse(host.keyboard_captured)
        self.assertEqual(
            bytes(host.sent_remote),
            b"hi\r\nRES=abcde|hi|sec42|Q",
        )

        # Now test TURNON ONLINE -> _OFFLINE_ on disconnect during GET
        src_disc = """
        STRING X
        TURNON ONLINE
        GET X 10
        SEND "GOT=$X"
        """
        host2 = FakeScriptHost(online=True)
        runner2 = QModemRunner.from_source(host2, src_disc)
        req2 = runner2.start()
        self.assertEqual(req2.kind, "key")
        host2.online = False
        req2 = runner2.on_disconnect()
        self.assertTrue(runner2.finished)
        self.assertFalse(host2.keyboard_captured)
        self.assertEqual(bytes(host2.sent_remote), b"GOT=_OFFLINE_")

    def test_file_io_exist_and_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fpath = Path(tmp) / "data.txt"
            glob_pat = str(Path(tmp) / "*.txt")
            src = f"""
            STRING L1 L2 L3
            OPENFILE {fpath} REWRITE
            WRITEFILE "line one"
            WRITEFILE "line two"
            CLOSEFILE
            OPENFILE {fpath} APPEND
            WRITEFILE "line three"
            CLOSEFILE
            EXIST {glob_pat} FOUND
            SEND "MISSING"
            EXIT
            FOUND:
            OPENFILE {fpath} READ
            READFILE L1
            READFILE L2
            READFILE L3
            SEND "$L1|$L2|$L3|"
            READFILE L1
            SEND "$L1"
            CLOSEFILE
            """
            host = FakeScriptHost()
            runner = QModemRunner.from_source(host, src)
            runner.start()
            self.assertTrue(runner.finished)
            self.assertIsNone(runner.error_message)
            self.assertEqual(
                bytes(host.sent_remote).decode("ascii"),
                "line one|line two|line three|_EOF_",
            )

            # Verify auto-close of open file on EXIT without CLOSEFILE
            src_unclosed = f"""
            OPENFILE {fpath} READ
            EXIT
            """
            runner2 = QModemRunner.from_source(host, src_unclosed)
            runner2.start()
            self.assertTrue(runner2.finished)
            self.assertIsNone(runner2._open_file)

    def test_ui_logging_timing_and_screen_stack_cleanup(self) -> None:
        src = """
        GETSCR
        BOX 10 5 50 15
        COLORFG 14
        COLORBG 1
        CLRSCR
        DISPLAY "Hello"
        DISPLAYLN " World"
        ATWRITE 2 2 15 "Banner"
        CAPTURE sess.cap
        NOTE Hello capture!
        TURNOFF CAPTURE
        LOG act.log
        STAMP Session started
        TURNOFF LOG
        BEEP 880
        DELAY 200
        PAUSE 300
        WAITUNTIL 14:30:10
        WINDOW 1 1 80 24
        ; Intentionally omit PUTSCR to verify auto-restore on EXIT
        EXIT
        """
        host = FakeScriptHost(
            start_time=50.0,
            wall_time=datetime(1996, 2, 6, 14, 30, 5),
        )
        runner = QModemRunner.from_source(host, src)

        # Stops at DELAY 200 (render_remote=False)
        req = runner.start()
        self.assertEqual(req.kind, "delay")
        self.assertFalse(req.render_remote)
        self.assertAlmostEqual(req.deadline or 0.0, 50.2, places=6)
        self.assertEqual(host.screen_depth, 1)
        self.assertEqual(host.color_attr, 14 | (1 << 4))
        self.assertEqual(host.beeps, [(880, 150)])
        self.assertIn("Hello capture!", "".join(host.capture_data))
        self.assertEqual(host.activity_log_entries, ["Session started"])

        # Advance past DELAY -> hits PAUSE 300 (render_remote=True)
        host.advance_time(0.2)
        req = runner.on_tick(host.now())
        self.assertEqual(req.kind, "delay")
        self.assertTrue(req.render_remote)
        self.assertAlmostEqual(req.deadline or 0.0, 50.5, places=6)

        # Advance past PAUSE -> hits WAITUNTIL 14:30:10
        host.advance_time(0.3)
        req = runner.on_tick(host.now())
        self.assertEqual(req.kind, "delay")
        self.assertFalse(runner.finished)

        # Tick while clock still 14:30:05 -> still waiting
        host.advance_time(0.2)
        req = runner.on_tick(host.now())
        self.assertFalse(runner.finished)

        # Advance wall clock to 14:30:10 -> completes and auto-restores GETSCR!
        host._wall = datetime(1996, 2, 6, 14, 30, 10)
        host.advance_time(0.2)
        req = runner.on_tick(host.now())
        self.assertTrue(runner.finished)
        self.assertEqual(req.kind, "done")
        self.assertEqual(host.screen_depth, 0)
        self.assertEqual(host.window, (1, 1, 80, 24))

    def test_dos_security_gate_and_system_and_stubs(self) -> None:
        src = """
        SETCOMM 19200 8 NONE 1
        PORT COM1
        BREAK
        DOWNLOAD Z file.zip
        IF $FAIL NEXT1
        SEND "UNEXPECTED"
        NEXT1:
        DOS "echo hi"
        DRIVE C
        IF $FAIL NEXT2
        SEND "UNEXPECTED2"
        NEXT2:
        SYSTEM X
        """
        # Default: allow_shell=False
        host1 = FakeScriptHost(allow_shell=False)
        r1 = QModemRunner.from_source(host1, src)
        r1.start()
        self.assertTrue(r1.finished)
        self.assertEqual(host1.shell_commands, [])
        self.assertEqual(host1.breaks, 1)
        self.assertEqual(host1.exit_requested, (0, False))
        self.assertTrue(any("allow-shell" in m for m in host1.status_messages))

        # Opt-in: allow_shell=True
        host2 = FakeScriptHost(allow_shell=True)
        r2 = QModemRunner.from_source(host2, src)
        r2.start()
        self.assertTrue(r2.finished)
        self.assertEqual(host2.shell_commands, ["echo hi"])

    def test_infinite_loop_yields_cooperatively_and_aborts(self) -> None:
        src = """
        LOOP:
        GOTO LOOP
        """
        host = FakeScriptHost()
        runner = QModemRunner.from_source(host, src)
        req = runner.start()
        self.assertFalse(runner.finished)
        self.assertEqual(req.kind, "delay")
        runner.abort("User hit Ctrl-]")
        self.assertTrue(runner.finished)
        self.assertTrue(runner.aborted)
        self.assertEqual(runner.current_wait.kind, "done")

    def test_turnon_bs_del_and_graphics_and_qmodempro_file_ops(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p1 = Path(tmp) / "a.txt"
            p2 = Path(tmp) / "b.txt"
            p1.write_text("hi", encoding="utf-8")
            src = f"""
            TURNON BS_DEL LINEFEED
            GRAPHICS VT100
            RENAMEF {p1} {p2}
            IF $SUCCESS REN_OK
            SEND "FAIL1"
            REN_OK:
            DELETEF {p2}
            IF $SUCCESS DEL_OK
            SEND "FAIL2"
            DEL_OK:
            SEND "OK"
            """
            host = FakeScriptHost()
            runner = QModemRunner.from_source(host, src)
            runner.start()
            self.assertTrue(runner.finished)
            self.assertFalse(host.options["bs_fix"])
            self.assertTrue(host.options["add_lf"])
            self.assertFalse(host.options["vga_colors"])
            self.assertEqual(bytes(host.sent_remote), b"OK")
            self.assertFalse(p2.exists())

    def test_when_type1_caret_tilde_consecutive_waitfor_and_raw_ansi(self) -> None:
        src = """
        TIMEOUT 10
        WHEN "slow" "A^~B"
        WAITFOR "FIRST:"
        SEND "U^M"
        WAITFOR "^[[0;35m)?"
        SEND "OK"
        """
        host = FakeScriptHost(start_time=200.0)
        runner = QModemRunner.from_source(host, src)
        req = runner.start()
        self.assertEqual(req.kind, "remote")

        # Trigger Type 1 WHEN with ^~ (600 ms cooperative delay)
        req = host.feed_remote_and_pump(runner, b"slow")
        self.assertEqual(bytes(host.sent_remote), b"A")
        self.assertEqual(req.kind, "delay")
        self.assertAlmostEqual(req.deadline or 0.0, 200.6, places=6)

        # Complete ^~ delay -> emits 'B' and returns to WAITFOR with original deadline 210.0
        host.advance_time(0.6)
        req = runner.on_tick(host.now())
        self.assertEqual(bytes(host.sent_remote), b"AB")
        self.assertEqual(req.kind, "remote")
        self.assertAlmostEqual(req.deadline or 0.0, 210.0, places=6)

        # Deliver BOTH prompts in a single chunk (fed byte-by-byte by feed_remote_and_pump)
        req = host.feed_remote_and_pump(runner, b"FIRST: \x1b[0;35m)?")
        self.assertTrue(runner.finished)
        self.assertEqual(bytes(host.sent_remote), b"ABU\rOK")

    def test_write_writeln_dial_hangup_flush_and_runtime_limits(self) -> None:
        src = """
        DIAL "mybbs"
        IF $ONLINE ON_OK
        EXIT
        ON_OK:
        WRITE "Prompt: "
        WRITELN "Ready"
        FLUSH ALL
        HANGUP
        IF $OFFLINE OFF_OK
        EXIT
        OFF_OK:
        IF $SUCCESS DONE
        EXIT
        DONE:
        SEND "FINISHED"
        """
        host = FakeScriptHost(online=False)
        host.kbd_queue.append(ord("a"))
        host.rx_queue.append(ord("b"))
        runner = QModemRunner.from_source(host, src)
        runner.start()
        self.assertTrue(runner.finished)
        self.assertEqual(host.dialed, ["mybbs"])
        self.assertEqual(host.hangups, 1)
        self.assertEqual(len(host.kbd_queue), 0)
        self.assertEqual(len(host.rx_queue), 0)
        self.assertIn("Prompt: Ready\r\n", "".join(host.local_output))
        self.assertEqual(bytes(host.sent_remote), b"Prompt: Ready\r\nFINISHED")

        # Runtime limit checks: Error 90 (>30 WHEN), Error 185 (>40 PUSH), Error 180 (>3 GETSCR)
        too_many_whens = "\n".join(f'WHEN "p{i}" "r{i}"' for i in range(31))
        r_when = QModemRunner.from_source(FakeScriptHost(), too_many_whens)
        r_when.start()
        self.assertIn("Error 90", r_when.error_message or "")

        too_many_pushes = "\n".join(f'PUSH "{i}"' for i in range(41))
        r_push = QModemRunner.from_source(FakeScriptHost(), too_many_pushes)
        r_push.start()
        self.assertIn("Error 185", r_push.error_message or "")

        too_many_scr = "GETSCR\nGETSCR\nGETSCR\nGETSCR\n"
        h_scr = FakeScriptHost()
        r_scr = QModemRunner.from_source(h_scr, too_many_scr)
        r_scr.start()
        self.assertIn("Error 180", r_scr.error_message or "")
        # Cleanup must restore the 3 pushed screens even after error
        self.assertEqual(h_scr.screen_depth, 0)

        offscreen = 'ATWRITE 99 1 7 "x"'
        r_at = QModemRunner.from_source(FakeScriptHost(), offscreen)
        r_at.start()
        self.assertIn("Error 13", r_at.error_message or "")


class QModemValidatorTests(unittest.TestCase):
    """Static validator (check_qmodem_source / check_qmodem_script) tests."""

    def test_valid_script_passes_cleanly(self) -> None:
        src = """
        ; Clean auto-login script
        STRING HANDLE
        ASSIGN HANDLE "Alice"
        TIMEOUT 30 TIMED_OUT
        WHEN
        WHEN "Login:" "$HANDLE^M"
        WHEN "NO CARRIER" DONE
        WAITFOR "Main Menu"
        WHEN
        EXIT

        TIMED_OUT:
        DISPLAYLN "Timed out"
        DONE:
        EXIT
        """
        res = check_qmodem_source(src)
        self.assertTrue(res.ok)
        self.assertEqual(res.errors, [])
        self.assertEqual(res.warnings, [])

    def test_errors_caught_by_validator(self) -> None:
        long_line = "; " + ("x" * 260)
        src = "\n".join(
            [
                long_line,
                'SEND "unterminated',
                ":",
                "EXIT:",
                "STRING SEND",
                "BOGUSCMD 123",
                'SEND ""',
                "GOTO NO_SUCH_LABEL",
                "STRING FOO",
                'ASSIGN $FOO "bar"',
                'ASSIGN BOARD "readonly"',
                'ASSIGN UNDECLARED "x"',
                'SEND "$NO_SUCH_VAR"',
                'IF "$FOO" == "bar" NO_SUCH_LABEL',
                "TURNON CAPTURE",
                "FLUSH INVALID",
                "DEBUG MAYBE",
                "SYSTEM Z",
                "HOST FOREVER",
                "EGA 99",
                "OPENFILE foo.txt INVALID",
                "SETCOMM 99999",
                "GRAPHICS NOPE",
                "PORT 1",
                'SEND "hi" BADOPT=1',
            ]
        )
        res = check_qmodem_source(src)
        self.assertFalse(res.ok)
        codes = {d.code for d in res.errors}
        expected_codes = {
            "QM254",  # line > 254
            "QM004",  # unterminated string
            "QM255",  # bare colon
            "QM016",  # keyword as label/var
            "QM000",  # unknown command
            "QM003",  # empty string
            "QM020",  # undefined label
            "QM_DOLLAR_TARGET",  # ASSIGN $FOO
            "QM_READONLY_VAR",  # ASSIGN BOARD
            "QM131",  # undeclared write target
            "QM252",  # undeclared $VAR
            "QM170",  # invalid IF opcode
            "QM030",  # TURNON CAPTURE
            "QM080",  # bad FLUSH
            "QM070",  # bad DEBUG
            "QM110",  # bad SYSTEM
            "QM182",  # bad HOST
            "QM200",  # bad EGA
            "QM210",  # bad OPENFILE mode
            "QM009",  # bad SETCOMM
            "QM031",  # bad GRAPHICS
            "QM160",  # bad PORT
            "QM054",  # bad SEND PACE=
        }
        self.assertTrue(expected_codes.issubset(codes), f"Missing codes: {expected_codes - codes}")

    def test_warnings_and_strict_mode_promotion(self) -> None:
        src = """
        ; Comment mentioning $PRICE triggers warning
        STRING A AA
        DUP: SEND "trailing on label"
        DUP:
        SEND "hello^m"
        WAITFOR "prompt" EXTRA_TOKEN
        IF "$A" = BARE DUP
        OPENFILE test.txt READ
        DOWNLOAD Z foo.zip
        """
        res = check_qmodem_source(src, strict=False)
        self.assertTrue(res.ok, f"Unexpected errors: {res.errors}")
        warn_codes = {d.code for d in res.warnings}
        self.assertIn("QM_COMMENT_VAR", warn_codes)
        self.assertIn("QM_PREFIX_SHADOW", warn_codes)
        self.assertIn("QM_LABEL_TRAILING", warn_codes)
        self.assertIn("QM_DUP_LABEL", warn_codes)
        self.assertIn("QM_LOWERCASE_CTRL", warn_codes)
        self.assertIn("QM_TRAILING_TOKENS", warn_codes)
        self.assertIn("QM_IF_MIXED_QUOTE", warn_codes)
        self.assertIn("QM_UNCLOSED_FILE", warn_codes)

        # Portability notice stays 'info'
        info_codes = {d.code for d in res.diagnostics if d.severity == "info"}
        self.assertIn("QM_PORTABILITY", info_codes)

        # strict=True promotes warnings to errors while keeping info as info
        res_strict = check_qmodem_source(src, strict=True)
        self.assertFalse(res_strict.ok)
        self.assertEqual(res_strict.warnings, [])
        self.assertGreaterEqual(len(res_strict.errors), len(res.warnings))
        strict_infos = [d for d in res_strict.diagnostics if d.severity == "info"]
        self.assertTrue(any(d.code == "QM_PORTABILITY" for d in strict_infos))

    def test_check_qmodem_script_file_and_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "ok.scr"
            p.write_text('SEND "hello^M"\nEXIT\n', encoding="utf-8")
            res = check_qmodem_script(p)
            self.assertTrue(res.ok)
            self.assertEqual(res.dialect, "qmodem")

            missing = check_qmodem_script(Path(tmp) / "does_not_exist.scr")
            self.assertFalse(missing.ok)
            self.assertEqual(missing.errors[0].code, "QM230")

    def test_validator_resource_limits(self) -> None:
        many_vars = "\n".join(f"STRING V{i:03d}" for i in range(61))
        many_whens = "\n".join(f'WHEN "p{i}" "r{i}"' for i in range(31))
        src = f"{many_vars}\n{many_whens}\nGETSCR\nGETSCR\nGETSCR\nGETSCR\n"
        res = check_qmodem_source(src)
        self.assertTrue(res.ok)
        warn_codes = {d.code for d in res.warnings}
        self.assertIn("QM_TOO_MANY_VARS", warn_codes)
        self.assertIn("QM090", warn_codes)
        self.assertIn("QM180", warn_codes)


if __name__ == "__main__":
    unittest.main()
