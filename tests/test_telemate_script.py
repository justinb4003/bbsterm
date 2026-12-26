"""Comprehensive unit and integration tests for the Telemate TMScript engine."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from bbsterm.scripting.base import TELEMATE_BINARY_MAGIC, FakeScriptHost
from bbsterm.scripting.telemate import (
    TelemateRunner,
    check_telemate_script,
    check_telemate_source,
)


def _run_to_completion(
    source: str,
    host: FakeScriptHost | None = None,
    strict: bool = False,
    search_dirs: list[Path] | None = None,
) -> tuple[TelemateRunner, FakeScriptHost]:
    host = host or FakeScriptHost()
    runner = TelemateRunner.from_source(
        host, source, strict=strict, search_dirs=search_dirs
    )
    runner.start()
    return runner, host


class TestTelemateAutoLoginAndCom(unittest.TestCase):
    def test_autologin_when_whenidle_waitfor_switch_put_macros_and_ansi(self) -> None:
        script = """
; Auto-login with ANSI prompts, WHEN, WHENIDLE, WAITFOR, SWITCH, PUT macros
STRING UserID
UserID = "SysopHandle"

SET AutoStop, On
WAITFOR 30

WHEN "More [Y/n]", "N^M"
WHENIDLE 8, "^M"

; Wait for banner or login prompt (multi-pattern)
WAITFOR "Press ESC twice", "User-ID:", "Login:"
SWITCH FOUND
    CASE 1: PUT "^[^[",
    CASE 2, 3:
        DELAY 3
        PUT UserID
    OTHERWISE:
        PRINT "Unexpected"
        STOP
ENDSWITCH

WAITFOR "Password:", 15
IF FOUND
    PUT "^&"
ENDIF

WHENIDLE 0, ""
WAITFOR "Main Menu", 60
IF FOUND
    WHEN "More [Y/n]", ""
    PUT "MEMO:^$",
    PUT "~OK^^^~^@^%"
ENDIF
"""
        host = FakeScriptHost(
            conn_info={"password": "hunter2", "memo": "my-memo"},
            start_time=100.0,
        )
        runner = TelemateRunner.from_source(host, script)
        req = runner.start()
        self.assertFalse(runner.finished)
        self.assertEqual(req.kind, "remote")
        # Effective deadline should be min(waitfor=130, whenidle=108) == 108.0
        self.assertEqual(req.deadline, 108.0)

        # Advance 8s without remote traffic -> WHENIDLE fires "^M"
        host.advance_time(8.0)
        runner.on_tick(host.now())
        self.assertEqual(bytes(host.sent_remote), b"\r")

        # Remote sends ANSI-colored "More [Y/n]" followed by reset SGR -> WHEN fires ONCE
        host.feed_remote_and_pump(
            runner, b"\x1b[1;33mMore \x1b[0;37m[Y/n]\x1b[0m"
        )
        self.assertEqual(bytes(host.sent_remote), b"\rN\r")

        # Remote sends ANSI-colored "User-ID:" -> matches pattern 2 -> enters DELAY 3 (0.3s)
        req = host.feed_remote_and_pump(
            runner, b"\r\n\x1b[1;36mUser-\x1b[32mID:\x1b[0m "
        )
        self.assertEqual(req.kind, "delay")
        self.assertAlmostEqual(req.deadline or 0.0, host.now() + 0.3, places=5)

        # Advance 0.3s -> sends UserID + CR, now waits for Password:
        host.advance_time(0.3)
        req = runner.on_tick(host.now())
        self.assertEqual(bytes(host.sent_remote), b"\rN\rSysopHandle\r")
        self.assertEqual(req.kind, "remote")

        # Send "Password:" -> sends bookmark password "^&" + CR
        host.feed_remote_and_pump(runner, b"Password: ")
        self.assertEqual(bytes(host.sent_remote), b"\rN\rSysopHandle\rhunter2\r")

        # Verify WHENIDLE was disabled (advancing 20s sends nothing)
        host.advance_time(20.0)
        runner.on_tick(host.now())
        self.assertEqual(bytes(host.sent_remote), b"\rN\rSysopHandle\rhunter2\r")

        # Send "Main Menu" -> cancels WHEN, sends "MEMO:my-memo" (no CR), pauses 0.5s for '~'
        req = host.feed_remote_and_pump(runner, b"Welcome to Main Menu>")
        self.assertEqual(req.kind, "delay")
        self.assertTrue(bytes(host.sent_remote).endswith(b"MEMO:my-memo"))

        # Complete the 0.5s '~' pause -> sends OK^~\x00 + BREAK + CR
        host.advance_time(0.5)
        req = runner.on_tick(host.now())
        self.assertTrue(runner.finished)
        self.assertIsNone(runner.error_message)
        self.assertEqual(req.kind, "done")
        self.assertEqual(host.breaks, 1)
        self.assertTrue(bytes(host.sent_remote).endswith(b"MEMO:my-memoOK^~\x00\r"))

    def test_put_hangup_and_noop_macros(self) -> None:
        script = """
PUT "^(^)bye^#",
"""
        runner, host = _run_to_completion(script)
        self.assertTrue(runner.finished)
        self.assertEqual(bytes(host.sent_remote), b"bye")
        self.assertEqual(host.hangups, 1)
        self.assertFalse(host.online)

    def test_waitfor_minus_one_key_abort(self) -> None:
        script = """
WAITFOR "never-matches", -1
IF NOT FOUND
    PRINT "KEY_ABORTED"
ENDIF
"""
        host = FakeScriptHost()
        runner = TelemateRunner.from_source(host, script)
        req = runner.start()
        self.assertEqual(req.kind, "remote_or_key")
        self.assertTrue(req.capture_keys)
        self.assertTrue(host.keyboard_captured)

        # Pressing any key aborts WAITFOR with FOUND = 0 and releases keyboard capture
        req = runner.on_key_byte(ord(" "))
        self.assertTrue(runner.finished)
        self.assertFalse(host.keyboard_captured)
        self.assertIn("KEY_ABORTED\n", host.local_output)

    def test_waitfor_timeout_and_default_persistence(self) -> None:
        script = """
WAITFOR 5
WAITFOR "hello"
PRINT "F1=", FOUND
"""
        host = FakeScriptHost(start_time=50.0)
        runner = TelemateRunner.from_source(host, script)
        req = runner.start()
        self.assertEqual(req.deadline, 55.0)

        host.advance_time(5.0)
        runner.on_tick(host.now())
        self.assertTrue(runner.finished)
        self.assertIn("F1=0\n", host.local_output)

    def test_autostop_on_disconnect_and_script_echo_reset(self) -> None:
        script = """
SET AutoStop, On
SET ScriptEcho, Off
WAITFOR "never", 0
PRINT "SHOULD_NOT_RUN"
"""
        host = FakeScriptHost()
        runner = TelemateRunner.from_source(host, script)
        req = runner.start()
        self.assertFalse(req.render_remote)
        self.assertFalse(host.get_option("script_echo"))

        # Disconnect triggers AutoStop and restores ScriptEcho = On
        req = runner.on_disconnect()
        self.assertTrue(runner.finished)
        self.assertEqual(req.kind, "done")
        self.assertTrue(host.get_option("script_echo"))
        self.assertEqual(host.local_output, [])

    def test_disconnect_without_autostop_updates_connected(self) -> None:
        script = """
WAITFOR "go", 10
PRINT "CONN=", CONNECTED
"""
        host = FakeScriptHost(start_time=10.0)
        runner = TelemateRunner.from_source(host, script)
        runner.start()
        runner.on_disconnect()
        self.assertFalse(runner.finished)
        host.advance_time(10.0)
        runner.on_tick(host.now())
        self.assertTrue(runner.finished)
        self.assertIn("CONN=0\n", host.local_output)


class TestTelemateExpressionsAndSemantics(unittest.TestCase):
    def test_string_date_time_relational_semantics(self) -> None:
        script = """
STRING s
s = "hello ^[ world"
PRINT "1:", "bye" < "goodbye"
PRINT "2:", "goodbye" > "bye"
PRINT "3:", "" <> "a"
PRINT "4:", "hello" = "Hello"
PRINT "5:", "abc" < "xyz"
PRINT "6:", "abc" >= "xyz"
PRINT "7:", "^[" <= s
PRINT "8:", " 1-05-96" = "01-05-96"
PRINT "9:", "12-31-89" < "01-01-90"
PRINT "10:", "09:00:00" < "14:30:00"
PRINT "11:", "14:30:00" < "09:00:00"
PRINT "12:", "02-06-96" > " 2-05-96"
"""
        runner, host = _run_to_completion(script)
        self.assertTrue(runner.finished)
        self.assertIsNone(runner.error_message)
        self.assertEqual(
            "".join(host.local_output),
            "1:1\n2:1\n3:1\n4:1\n5:0\n6:0\n7:1\n8:1\n9:1\n10:1\n11:0\n12:1\n",
        )

    def test_operator_precedence_and_truncating_division(self) -> None:
        script = """
INTEGER a, b, c
a = -7 / 2
b = 7 / -2
c = -7 / -2
PRINT a, ",", b, ",", c
PRINT 2 + 3 * 4, ",", (2 + 3) * 4
; Precedence: relational > NOT > AND/OR/XOR
a = 1
b = 0
IF a = 1 AND NOT b = 1
    PRINT "PREC_OK"
ENDIF
IF (1 XOR 1) = 0 AND (1 XOR 0) = 1
    PRINT "XOR_OK"
ENDIF
; Minimum 32-bit signed integer literal
c = -2147483648
PRINT c
"""
        runner, host = _run_to_completion(script)
        self.assertTrue(runner.finished)
        self.assertIsNone(runner.error_message)
        self.assertEqual(
            "".join(host.local_output),
            "-3,-3,3\n14,20\nPREC_OK\nXOR_OK\n-2147483648\n",
        )

    def test_division_by_zero_runtime_error(self) -> None:
        runner, _ = _run_to_completion("INTEGER x\nx = 10 / 0\n")
        self.assertTrue(runner.finished)
        self.assertIsNotNone(runner.error_message)
        self.assertIn("Division by zero", runner.error_message or "")

    def test_control_flow_while_repeat_exit_switch(self) -> None:
        script = """
INTEGER i, sum
i = 0
sum = 0
WHILE i < 10
    i = i + 1
    IF i = 5
        EXIT
    ENDIF
    sum = sum + i
ENDWHILE
PRINT "SUM=", sum

i = 0
REPEAT
    i = i + 1
UNTIL i >= 3
PRINT "REP=", i

STRING cmd
cmd = "yes"
SWITCH cmd
    CASE "NO": PRINT "N"
    CASE "Y", "YES":
        PRINT "MATCH_YES"
    OTHERWISE: PRINT "OTHER"
ENDSWITCH
"""
        runner, host = _run_to_completion(script)
        self.assertTrue(runner.finished)
        self.assertIsNone(runner.error_message)
        self.assertEqual("".join(host.local_output), "SUM=10\nREP=3\nMATCH_YES\n")


class TestTelemateProceduresAndScoping(unittest.TestCase):
    def test_pass_by_ref_vs_value_nesting_and_recursion(self) -> None:
        script = """
INTEGER a, b, x, r

PROCEDURE swap INTEGER v1, v2
    INTEGER tmp
    tmp = v1
    v1 = v2
    v2 = tmp
ENDPROC

PROCEDURE inc INTEGER n
    n = n + 1
ENDPROC

PROCEDURE fact INTEGER n, res
    INTEGER sub
    IF n <= 1
        res = 1
        RETURN
    ENDIF
    fact n - 1, sub
    res = n * sub
ENDPROC

PROCEDURE outer INTEGER base, outVal
    PROCEDURE inner INTEGER delta
        outVal = base + delta
    ENDPROC
    inner 7
ENDPROC

a = 10
b = 20
swap a, b
PRINT "SWAP:", a, ",", b

x = 5
inc (x)
PRINT "VAL:", x
inc x
PRINT "REF:", x

fact 5, r
PRINT "FACT:", r

outer 100, r
PRINT "NEST:", r
"""
        runner, host = _run_to_completion(script)
        self.assertTrue(runner.finished)
        self.assertIsNone(runner.error_message)
        self.assertEqual(
            "".join(host.local_output),
            "SWAP:20,10\nVAL:5\nREF:6\nFACT:120\nNEST:107\n",
        )

    def test_shadowing_predefined_global(self) -> None:
        script = """
PROCEDURE checkLocal
    INTEGER found
    found = 99
    PRINT "LOCAL:", found
ENDPROC

FOUND = 2
checkLocal
PRINT "GLOBAL:", FOUND
"""
        runner, host = _run_to_completion(script)
        self.assertTrue(runner.finished)
        self.assertEqual("".join(host.local_output), "LOCAL:99\nGLOBAL:2\n")

    def test_infinite_recursion_stack_overflow(self) -> None:
        script = """
PROCEDURE boom
    boom
ENDPROC
boom
"""
        runner, _ = _run_to_completion(script)
        self.assertTrue(runner.finished)
        self.assertIn("Stack overflow", runner.error_message or "")

    def test_eight_char_identifier_and_context_sensitive_options(self) -> None:
        # Mirrors TOOLBOX3.SCR (LeftJustify/LeftJustfiy) and HCONFIG.SCR (INTEGER baud + QUERY baud)
        script = """
INTEGER LeftJustify, baud, stopbits, totalCalls
STRING boardName, phoneNum, pw, memoStr, lastStr

LeftJustify = 42
PRINT "LJ=", LeftJustfiy

SET Baud, 38400
QUERY Baud, baud
SET Stop, 2
QUERY Stop, stopbits
SET Terminal, VT102
QUERY Board, boardName
QUERY Phone, phoneNum
QUERY Password, pw
QUERY Memo, memoStr
QUERY Total, totalCalls
QUERY LastCall, lastStr

PRINT baud, ",", stopbits, ",", boardName, ",", phoneNum, ",", pw, ",", memoStr, ",", totalCalls, ",", lastStr
"""
        res = check_telemate_source(script, strict=True)
        self.assertTrue(res.ok, [d.format() for d in res.errors])
        # Should emit an 8-char collision warning for LeftJustify vs LeftJustfiy
        self.assertTrue(any(d.code == "W_IDENT_COLLISION" for d in res.warnings))

        runner, host = _run_to_completion(script, strict=True)
        self.assertTrue(runner.finished)
        self.assertEqual(
            "".join(host.local_output),
            "LJ=42\n38400,2,Test BBS,bbs.example.org:23,secret,test-memo,5, 2-05-96\n",
        )


class TestTelemateIncludeAndChaining(unittest.TestCase):
    def test_include_directive_and_script_chaining(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            (tmp / "LIB.SCR").write_text(
                """
PROCEDURE doubleVal INTEGER n
    n = n * 2
ENDPROC
""",
                encoding="utf-8",
            )
            (tmp / "NEXT.SCR").write_text(
                """
PRINT "CHAINED_OK"
""",
                encoding="utf-8",
            )
            main_scr = tmp / "MAIN.SCR"
            main_scr.write_text(
                """
#include "lib.scr"
INTEGER v
v = 21
doubleVal v
PRINT "V=", v
SCRIPT "NEXT"
PRINT "NEVER_REACHED"
""",
                encoding="utf-8",
            )

            host = FakeScriptHost()
            runner = TelemateRunner(host, main_scr, search_dirs=[tmp])
            runner.start()
            self.assertTrue(runner.finished)
            self.assertIsNone(runner.error_message)
            self.assertEqual("".join(host.local_output), "V=42\nCHAINED_OK\n")

    def test_include_depth_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            loop_file = tmp / "loop.scr"
            loop_file.write_text('#include "loop.scr"\n', encoding="utf-8")
            res = check_telemate_script(loop_file)
            self.assertFalse(res.ok)
            self.assertTrue(any("Too many include scripts" in d.message for d in res.errors))


class TestTelemateBuiltins(unittest.TestCase):
    def test_string_builtins_and_concat_backspace_erasure(self) -> None:
        script = """
STRING s, sub, out
INTEGER n, pos

s = "Hello"
LENGTH s, n
PRINT "LEN=", n

; CONCAT ^H backspace erasure
s = ""
CONCAT s, "abx^Hcdy^H"
PRINT "CONCAT=", s

SUBSTR "Telemate 4.21", 10, 4, sub
PRINT "SUB=", sub

STRPOS "Hello World", "WORLD", pos
PRINT "POS=", pos
STRPOS "Hello World", "nope", pos
PRINT "POS0=", pos

s = "abcdef"
STRDEL s, 2, 3
PRINT "DEL=", s

s = "ab"
STRINS s, "XY", 5
PRINT "INS=[", s, "]"

s = "ab"
STRSET s, "*", 5, 3
PRINT "SET=[", s, "]"

ATOI "  -123abc", n
ITOA n, out
PRINT "CONV=", n, ":", out
ATOI "nonum", n
PRINT "ZERO=", n
"""
        runner, host = _run_to_completion(script)
        self.assertTrue(runner.finished)
        self.assertIsNone(runner.error_message)
        self.assertEqual(
            "".join(host.local_output),
            (
                "LEN=5\n"
                "CONCAT=abcd\n"
                "SUB=4.21\n"
                "POS=7\n"
                "POS0=0\n"
                "DEL=aef\n"
                "INS=[ab  XY]\n"
                "SET=[ab  ***]\n"
                "CONV=-123:-123\n"
                "ZERO=0\n"
            ),
        )

    def test_file_io_builtins(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            f1 = os.path.join(tmpdir, "data.txt")
            f2 = os.path.join(tmpdir, "renamed.txt")
            wild = os.path.join(tmpdir, "*.txt")

            # Verify DOS 0x1A EOF marker stripping on OPEN/APPEND
            eof_file = os.path.join(tmpdir, "doseof.txt")
            Path(eof_file).write_bytes(b"line1\r\n\x1a")

            script = f"""
STRING line, ch
INTEGER pos, sz, ex

CREATE "{f1}"
WRITE "Hello", " ", 42
WRITE "Second",
CLOSE

FILESIZE "{f1}", sz
FILEEXIST "{wild}", ex
PRINT "SZ=", sz, " EX=", ex

OPEN "{f1}"
READ line
PRINT "L1=", line
TELL pos
PRINT "POS=", pos
READCH ch
PRINT "CH=", ch
SEEK -1
TELL pos
PRINT "EOF=", pos
CLOSE

APPEND "{f1}"
WRITE "!"
CLOSE

OPEN "{f1}"
READ line
READ line
PRINT "L2=", line
CLOSE

OPEN "{eof_file}"
READ line
PRINT "DOS1=", line
READ line
PRINT "DOS_EOF_SUC=", SUCCESS
CLOSE

RENAME "{f1}", "{f2}"
FILEEXIST "{f2}", ex
PRINT "REN_EX=", ex
DELETE "{f2}"
FILEEXIST "{f2}", ex
PRINT "DEL_EX=", ex
"""
            runner, host = _run_to_completion(script)
            self.assertTrue(runner.finished)
            self.assertIsNone(runner.error_message)
            out = "".join(host.local_output)
            self.assertIn("SZ=16 EX=1\n", out)
            self.assertIn("L1=Hello 42\n", out)
            self.assertIn("POS=10\n", out)
            self.assertIn("CH=S\n", out)
            self.assertIn("EOF=16\n", out)
            self.assertIn("L2=Second!\n", out)
            self.assertIn("DOS1=line1\n", out)
            self.assertIn("DOS_EOF_SUC=0\n", out)
            self.assertIn("REN_EX=1\n", out)
            self.assertIn("DEL_EX=0\n", out)

    def test_console_input_get_logging_and_system_builtins(self) -> None:
        script = """
STRING raw, clean, ch, d, t
INTEGER x, y, cnt

CLEAR TEXT
AT 10, 4
WHEREX x
WHEREY y
PRINT "XY=", x, ",", y

INPUT raw
clean = ""
CONCAT clean, raw
PRINT "IN=", clean

DELAY 1
INPUTCH ch
PRINT "ICH=", SUCCESS, ":", ch
CLEAR KEY

GET raw
PRINT "GET=", raw
DELAY 1
GETCH ch
PRINT "GCH=", SUCCESS, ":", ch
COMINCOUNT cnt
PRINT "CNT=", cnt
CLEAR COM
COMINCOUNT cnt
PRINT "CNT0=", cnt

LOGON "session.log"
PRINT "LOG1=", SUCCESS, ":", LOGGING
LOGPAUSE
PRINT "LOG2=", LOGGING
LOGRESUME
PRINT "LOG3=", LOGGING
LOGOFF
PRINT "LOG4=", LOGGING

DATE d
TIME t
PRINT "DT=", d, " ", t

ALARM "Wake up!"
PRINT "ALM=", SUCCESS

DOS "echo hi"
PRINT "DOS=", SUCCESS
"""
        host = FakeScriptHost(
            wall_time=datetime(1996, 2, 6, 14, 30, 5),
            allow_shell=False,
        )
        runner = TelemateRunner.from_source(host, script)
        req = runner.start()
        self.assertEqual(req.kind, "key")
        self.assertTrue(host.keyboard_captured)

        # Feed INPUT line with backspace -> advances to DELAY 1
        req = host.feed_keys_and_pump(runner, b"abx\x08c\r")
        self.assertEqual(req.kind, "delay")
        # Key arriving while waiting is buffered for non-blocking INPUTCH
        host.feed_keys_and_pump(runner, b"Z")
        host.advance_time(0.1)
        req = runner.on_tick(host.now())
        # After CLEAR KEY, keyboard capture is released and script waits on GET
        self.assertFalse(host.keyboard_captured)
        self.assertEqual(req.kind, "remote")

        # Feed remote line for GET -> advances to DELAY 1
        req = host.feed_remote_and_pump(runner, b"remote-line\r")
        self.assertEqual(req.kind, "delay")
        # Remote bytes arriving during DELAY are buffered for GETCH + COMINCOUNT
        host.feed_remote_and_pump(runner, b"QXY")
        host.advance_time(0.1)
        req = runner.on_tick(host.now())
        self.assertTrue(runner.finished)
        self.assertIsNone(runner.error_message)

        out = "".join(host.local_output)
        self.assertIn("XY=10,4\n", out)
        self.assertIn("IN=abc\n", out)
        self.assertIn("ICH=1:Z\n", out)
        self.assertIn("GET=remote-line\n", out)
        self.assertIn("GCH=1:Q\n", out)
        self.assertIn("CNT=2\n", out)
        self.assertIn("CNT0=0\n", out)
        self.assertIn("LOG1=1:1\n", out)
        self.assertIn("LOG2=2\n", out)
        self.assertIn("LOG3=1\n", out)
        self.assertIn("LOG4=0\n", out)
        self.assertIn("DT= 2-06-96 14:30:05\n", out)
        self.assertIn("ALM=1\n", out)
        self.assertIn("DOS=0\n", out)

    def test_dos_allowed_and_exittelemate(self) -> None:
        script = """
DOS "ls -la"
PRINT "DOS=", SUCCESS
EXITTELEMATE 7
PRINT "AFTER"
"""
        host = FakeScriptHost(allow_shell=True)
        runner, host = _run_to_completion(script, host=host)
        self.assertTrue(runner.finished)
        self.assertEqual(host.shell_commands, ["ls -la"])
        self.assertEqual(host.exit_requested, (7, True))
        self.assertEqual("".join(host.local_output), "DOS=1\n")

    def test_infinite_loop_can_be_aborted_cooperatively(self) -> None:
        script = """
INTEGER i
WHILE 1
    i = i + 1
ENDWHILE
"""
        host = FakeScriptHost()
        runner = TelemateRunner.from_source(host, script)
        req = runner.start()
        # Hit per-pump step budget and yielded cooperatively instead of hanging!
        self.assertFalse(runner.finished)
        self.assertEqual(req.kind, "delay")
        runner.abort("User aborted")
        self.assertTrue(runner.finished)
        self.assertTrue(runner.aborted)
        self.assertEqual(runner.error_message, "User aborted")


class TestTelemateStaticChecker(unittest.TestCase):
    def test_strict_mode_undeclared_variable(self) -> None:
        src = 'x = 10\nPRINT x\n'
        self.assertTrue(check_telemate_source(src, strict=False).ok)
        res = check_telemate_source(src, strict=True)
        self.assertFalse(res.ok)
        self.assertTrue(any("Undeclared variable" in d.message for d in res.errors))

    def test_type_mismatch_and_invalid_string_op(self) -> None:
        res1 = check_telemate_source('STRING s\ns = "a" + "b"\n')
        self.assertFalse(res1.ok)
        self.assertTrue(any("Invalid string operation" in d.message for d in res1.errors))

        res2 = check_telemate_source('INTEGER n\nn = "hello"\n')
        self.assertFalse(res2.ok)
        self.assertTrue(any("Type mismatch" in d.message for d in res2.errors))

        res3 = check_telemate_source('STRING s\nIF s\nPRINT "bad"\nENDIF\n')
        self.assertFalse(res3.ok)
        self.assertTrue(any("BOOLEAN expression expected" in d.message for d in res3.errors))

    def test_misplaced_exit_and_unclosed_blocks(self) -> None:
        res = check_telemate_source("EXIT\n")
        self.assertFalse(res.ok)
        self.assertTrue(any("Misplacing Exit statement" in d.message for d in res.errors))

        for src, expected_msg in [
            ("IF 1\nPRINT 1\n", "'ENDIF' expected"),
            ("WHILE 1\nPRINT 1\n", "'ENDWHILE' expected"),
            ("REPEAT\nPRINT 1\n", "'UNTIL' expected"),
            ("SWITCH 1\nCASE 1: PRINT 1\n", "'ENDSWITCH' expected"),
            ("SWITCH 1\nPRINT 1\nENDSWITCH\n", "'CASE' expected"),
            ("PROCEDURE p\nPRINT 1\n", "'ENDPROC' expected"),
        ]:
            r = check_telemate_source(src)
            self.assertFalse(r.ok, f"Expected error for: {src!r}")
            self.assertTrue(
                any(expected_msg in d.message for d in r.errors),
                f"Expected {expected_msg!r} in {[d.message for d in r.errors]}",
            )

    def test_non_variable_passed_to_out_param(self) -> None:
        for src in [
            'LENGTH "abc", 5\n',
            'INTEGER n\nLENGTH "abc", (n)\n',
            'CONCAT "lit", "x"\n',
        ]:
            res = check_telemate_source(src)
            self.assertFalse(res.ok, f"Expected error for: {src!r}")
            self.assertTrue(any("Invalid parameter" in d.message for d in res.errors))

    def test_invalid_and_readonly_options(self) -> None:
        res1 = check_telemate_source("SET NotARealOption, 1\n")
        self.assertFalse(res1.ok)
        self.assertTrue(any("Invalid option" in d.message for d in res1.errors))

        res2 = check_telemate_source('SET Board, "Hack"\n')
        self.assertFalse(res2.ok)
        self.assertTrue(any(d.code == "E_READONLY_OPTION" for d in res2.errors))

    def test_number_range_and_unterminated_string_and_deep_nesting(self) -> None:
        res_num = check_telemate_source("INTEGER n\nn = 2147483648\n")
        self.assertFalse(res_num.ok)
        self.assertTrue(any("Number out of range" in d.message for d in res_num.errors))

        res_str = check_telemate_source('PRINT "unterminated\n')
        self.assertFalse(res_str.ok)
        self.assertTrue(any("String incomplete" in d.message for d in res_str.errors))

        nested = ""
        for i in range(11):
            nested += f"PROCEDURE p{i}\n"
        for _ in range(11):
            nested += "ENDPROC\n"
        res_nest = check_telemate_source(nested)
        self.assertFalse(res_nest.ok)
        self.assertTrue(any("Nested too deep" in d.message for d in res_nest.errors))

    def test_legacy_compiled_tms_binary_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tms_path = Path(tmpdir) / "OLD.TMS"
            tms_path.write_bytes(TELEMATE_BINARY_MAGIC + b"  \x00\x01\x02\x03")
            res = check_telemate_script(tms_path)
            self.assertFalse(res.ok)
            self.assertEqual(res.errors[0].code, "COMPILED_TMS_BINARY")
            self.assertIn(".SCR", res.errors[0].message)

    def test_scripting_facade_interspersed_decls_quotes_dial_waituntil_and_stubs(self) -> None:
        from bbsterm.scripting import check_script, create_runner

        with tempfile.TemporaryDirectory() as tmpdir:
            scr = Path(tmpdir) / "demo.scr"
            scr.write_text(
                '''
; Interspersed declarations (like HCONFIG.SCR) and embedded "" quotes
PRINT "Say ""hi"""
STRING msg
msg = "ok"
HANGUP
PRINT "OFF=", CONNECTED
DIAL "MyBBS"
PRINT "ON=", CONNECTED
WAITUNTIL "14:30:05"
SEND "Z", "file.zip"
PRINT "SEND=", SUCCESS
RECEIVE "Z"
PRINT "RECV=", SUCCESS
LOADFON "TM.FON"
PRINT "FON=", SUCCESS
''',
                encoding="utf-8",
            )
            chk = check_script(scr)
            self.assertTrue(chk.ok, [d.format() for d in chk.errors])
            self.assertEqual(chk.dialect, "telemate")
            # SEND, RECEIVE, LOADFON should emit warnings
            self.assertGreaterEqual(len(chk.warnings), 3)

            host = FakeScriptHost(wall_time=datetime(1996, 2, 6, 14, 30, 5))
            runner, res = create_runner(host, scr)
            self.assertTrue(res.ok)
            self.assertIsNotNone(runner)
            assert runner is not None
            runner.start()
            self.assertTrue(runner.finished)
            self.assertIsNone(runner.error_message)
            self.assertEqual(host.dialed, ["MyBBS"])
            self.assertEqual(
                "".join(host.local_output),
                'Say "hi"\nOFF=0\nON=1\nSEND=0\nRECV=0\nFON=0\n',
            )


if __name__ == "__main__":
    unittest.main()
