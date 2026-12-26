"""Static compiler/checker for Telemate TMScript (mirrors TMS.EXE [/d])."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from ..base import Diagnostic
from .lexer import norm_ident
from .parser import (
    AssignStmt,
    BinaryExpr,
    BuiltinCallStmt,
    ClearStmt,
    ExitStmt,
    Expr,
    IdentExpr,
    IfStmt,
    IntLit,
    ParamDecl,
    ParenExpr,
    ProcCallStmt,
    ProcDeclStmt,
    Program,
    QueryStmt,
    RepeatStmt,
    ReturnStmt,
    SetStmt,
    Stmt,
    StopStmt,
    StrLit,
    SwitchStmt,
    UnaryExpr,
    VarDeclStmt,
    VarType,
    WhileStmt,
)

# Maximum PROCEDURE nesting depth in TMS.EXE
MAX_PROC_NESTING = 10

# Predefined global integer variables (8-char normalized keys)
PREDEFINED_GLOBALS: dict[str, str] = {
    "CONNECTE": "CONNECTED",
    "FOUND": "FOUND",
    "SUCCESS": "SUCCESS",
    "LOGGING": "LOGGING",
    "WIDTH": "WIDTH",
    "HEIGHT": "HEIGHT",
}


# ---------------------------------------------------------------------------
# All 71 SET / QUERY Options (verified from TMS.EXE 0x881A-0x8A5B)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OptionSpec:
    canonical: str
    var_type: VarType
    read_only: bool = False
    tokens: dict[str, int] | None = None
    default: int | str = 0


_BOOL_TOKENS: dict[str, int] = {"OFF": 0, "ON": 1}
_TERMINAL_TOKENS: dict[str, int] = {
    "TTY": 0,
    "ANSI": 1,
    "VT52": 2,
    "VT102": 3,
    "AVATAR": 4,
    "PRISM": 5,
}
_CONNECTION_TOKENS: dict[str, int] = {
    "MODEM": 0,
    "COMPUTER": 1,
    "FOSSIL": 2,
    "BIOS": 3,
}
_PARITY_TOKENS: dict[str, int] = {
    "NONE": 0,
    "ODD": 1,
    "EVEN": 2,
    "SPACE": 3,
    "MARK": 4,
}
_TAG_TOKENS: dict[str, int] = {
    "SPACE": 0,
    "CRLF": 1,
    "COMMA": 2,
}


def _build_options() -> dict[str, OptionSpec]:
    specs: list[OptionSpec] = [
        # 8.1 Script-Session & Terminal Options (17)
        OptionSpec("AutoStop", "INTEGER", tokens=_BOOL_TOKENS, default=0),
        OptionSpec("ScriptEcho", "INTEGER", tokens=_BOOL_TOKENS, default=1),
        OptionSpec("AltKeys", "INTEGER", tokens=_BOOL_TOKENS, default=1),
        OptionSpec("Terminal", "INTEGER", tokens=_TERMINAL_TOKENS, default=1),
        OptionSpec("LocalEcho", "INTEGER", tokens=_BOOL_TOKENS, default=0),
        OptionSpec("AddLineFeed", "INTEGER", tokens=_BOOL_TOKENS, default=0),
        OptionSpec("AddReturn", "INTEGER", tokens=_BOOL_TOKENS, default=0),
        OptionSpec("AutoWrap", "INTEGER", tokens=_BOOL_TOKENS, default=1),
        OptionSpec("DestBs", "INTEGER", tokens=_BOOL_TOKENS, default=1),
        OptionSpec("StripHighBit", "INTEGER", tokens=_BOOL_TOKENS, default=0),
        OptionSpec("Incoming", "INTEGER", tokens=_BOOL_TOKENS, default=0),
        OptionSpec("Outgoing", "INTEGER", tokens=_BOOL_TOKENS, default=0),
        OptionSpec("Bell", "INTEGER", tokens=_BOOL_TOKENS, default=1),
        OptionSpec("Music", "INTEGER", tokens=_BOOL_TOKENS, default=0),
        OptionSpec("Capture", "INTEGER", tokens=_BOOL_TOKENS, default=1),
        OptionSpec("ScreenSaver", "INTEGER", default=0),
        OptionSpec("Printer", "INTEGER", tokens=_BOOL_TOKENS, default=0),
        # 8.2 Communications, Dialing, Pacing & Transfer Options (29)
        OptionSpec("Connection", "INTEGER", tokens=_CONNECTION_TOKENS, default=0),
        OptionSpec("Port", "INTEGER", default=1),
        OptionSpec("Baud", "INTEGER", default=19200),
        OptionSpec("Data", "INTEGER", default=8),
        OptionSpec("Parity", "INTEGER", tokens=_PARITY_TOKENS, default=0),
        OptionSpec("Stop", "INTEGER", default=1),
        OptionSpec("RtsCts", "INTEGER", tokens=_BOOL_TOKENS, default=1),
        OptionSpec("XonXoff", "INTEGER", tokens=_BOOL_TOKENS, default=0),
        OptionSpec("DialList", "STRING", default=""),
        OptionSpec("DialAttempt", "INTEGER", default=0),
        OptionSpec("DialPause", "INTEGER", default=5),
        OptionSpec("DialTime", "INTEGER", default=45),
        OptionSpec("AutoRedial", "INTEGER", tokens=_BOOL_TOKENS, default=0),
        OptionSpec("MultiLine", "INTEGER", tokens=_BOOL_TOKENS, default=0),
        OptionSpec("Prefix", "INTEGER", default=1),
        OptionSpec("Suffix", "INTEGER", default=1),
        OptionSpec("ConfirmHangUp", "INTEGER", tokens=_BOOL_TOKENS, default=1),
        OptionSpec("CharPacing", "INTEGER", default=0),
        OptionSpec("LinePacing", "INTEGER", default=0),
        OptionSpec("ExtendedPacing", "INTEGER", default=0),
        OptionSpec("PaceChar", "INTEGER", default=0),
        OptionSpec("ExpandBlankLine", "INTEGER", tokens=_BOOL_TOKENS, default=0),
        OptionSpec("zASCII", "INTEGER", tokens=_BOOL_TOKENS, default=0),
        OptionSpec("zAutoDownload", "INTEGER", tokens=_BOOL_TOKENS, default=1),
        OptionSpec("zRecovery", "INTEGER", tokens=_BOOL_TOKENS, default=1),
        OptionSpec("GuessFile", "INTEGER", tokens=_BOOL_TOKENS, default=1),
        OptionSpec("GuessInitial", "INTEGER", tokens=_BOOL_TOKENS, default=1),
        OptionSpec("QuoteString", "STRING", default="> "),
        OptionSpec("Tag", "INTEGER", tokens=_TAG_TOKENS, default=0),
        # 8.3 Directories, Logging, Alarm & DOS Shell Options (19)
        OptionSpec("DirTelemate", "STRING", default=""),
        OptionSpec("DirDownload", "STRING", default=""),
        OptionSpec("DirUpload", "STRING", default=""),
        OptionSpec("DirScript", "STRING", default=""),
        OptionSpec("DirLog", "STRING", default=""),
        OptionSpec("DirImage", "STRING", default=""),
        OptionSpec("DirEdit", "STRING", default=""),
        OptionSpec("DirView", "STRING", default=""),
        OptionSpec("DirWrite", "STRING", default=""),
        OptionSpec("LogFilter", "INTEGER", tokens=_BOOL_TOKENS, default=0),
        OptionSpec("LogHeading", "INTEGER", tokens=_BOOL_TOKENS, default=1),
        OptionSpec("UsageLog", "INTEGER", tokens=_BOOL_TOKENS, default=0),
        OptionSpec("AlarmTime", "INTEGER", default=30),
        OptionSpec("AlarmSound", "INTEGER", default=5),
        OptionSpec("ExtAlarm", "INTEGER", tokens=_BOOL_TOKENS, default=0),
        OptionSpec("DateFormat", "INTEGER", default=0),
        OptionSpec("SwapToEms", "INTEGER", tokens=_BOOL_TOKENS, default=1),
        OptionSpec("SwapToDisk", "INTEGER", tokens=_BOOL_TOKENS, default=1),
        OptionSpec("MaxDosShell", "INTEGER", tokens=_BOOL_TOKENS, default=0),
        # 8.4 Read-Only QUERY Connection-Entry Options (6)
        OptionSpec("Board", "STRING", read_only=True, default=""),
        OptionSpec("Phone", "STRING", read_only=True, default=""),
        OptionSpec("Password", "STRING", read_only=True, default=""),
        OptionSpec("Memo", "STRING", read_only=True, default=""),
        OptionSpec("Total", "INTEGER", read_only=True, default=0),
        OptionSpec("LastCall", "STRING", read_only=True, default=""),
    ]
    return {norm_ident(s.canonical): s for s in specs}


OPTIONS: dict[str, OptionSpec] = _build_options()


# ---------------------------------------------------------------------------
# Built-in Procedure Signatures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ArgSpec:
    var_type: Literal["INTEGER", "STRING", "ANY"]
    mode: Literal["in", "out", "inout"] = "in"
    optional: bool = False


BUILTIN_SIGNATURES: dict[str, tuple[ArgSpec, ...]] = {
    # COM I/O
    "WHEN": (ArgSpec("STRING"), ArgSpec("STRING")),
    "WHENIDLE": (ArgSpec("INTEGER"), ArgSpec("STRING")),
    "GET": (ArgSpec("STRING", "out"),),
    "GETCH": (ArgSpec("STRING", "out"),),
    "COMINCOUNT": (ArgSpec("INTEGER", "out"),),
    "COMOUTCOUNT": (ArgSpec("INTEGER", "out"),),
    "DIAL": (ArgSpec("STRING", "in", optional=True),),
    "HANGUP": (),
    "RECEIVE": (ArgSpec("STRING"), ArgSpec("STRING", "in", optional=True)),
    "SEND": (ArgSpec("STRING"), ArgSpec("STRING")),
    # Console I/O
    "AT": (ArgSpec("INTEGER"), ArgSpec("INTEGER")),
    "WHEREX": (ArgSpec("INTEGER", "out"),),
    "WHEREY": (ArgSpec("INTEGER", "out"),),
    "INPUT": (ArgSpec("STRING", "out"),),
    "INPUTCH": (ArgSpec("STRING", "out"),),
    # String / Conv
    "LENGTH": (ArgSpec("STRING"), ArgSpec("INTEGER", "out")),
    "CONCAT": (ArgSpec("STRING", "inout"), ArgSpec("STRING")),
    "SUBSTR": (ArgSpec("STRING"), ArgSpec("INTEGER"), ArgSpec("INTEGER"), ArgSpec("STRING", "out")),
    "STRPOS": (ArgSpec("STRING"), ArgSpec("STRING"), ArgSpec("INTEGER", "out")),
    "STRDEL": (ArgSpec("STRING", "inout"), ArgSpec("INTEGER"), ArgSpec("INTEGER")),
    "STRINS": (ArgSpec("STRING", "inout"), ArgSpec("STRING"), ArgSpec("INTEGER")),
    "STRSET": (ArgSpec("STRING", "inout"), ArgSpec("STRING"), ArgSpec("INTEGER"), ArgSpec("INTEGER")),
    "ATOI": (ArgSpec("STRING"), ArgSpec("INTEGER", "out")),
    "ITOA": (ArgSpec("INTEGER"), ArgSpec("STRING", "out")),
    # File I/O
    "OPEN": (ArgSpec("STRING"),),
    "CREATE": (ArgSpec("STRING"),),
    "APPEND": (ArgSpec("STRING"),),
    "CLOSE": (),
    "READ": (ArgSpec("STRING", "out"),),
    "READCH": (ArgSpec("STRING", "out"),),
    "SEEK": (ArgSpec("INTEGER"),),
    "TELL": (ArgSpec("INTEGER", "out"),),
    "FILEEXIST": (ArgSpec("STRING"), ArgSpec("INTEGER", "out")),
    "FILESIZE": (ArgSpec("STRING"), ArgSpec("INTEGER", "out")),
    "DELETE": (ArgSpec("STRING"),),
    "RENAME": (ArgSpec("STRING"), ArgSpec("STRING")),
    "CHDIR": (ArgSpec("STRING"),),
    # Logging / System / Misc
    "LOGON": (ArgSpec("STRING", "in", optional=True),),
    "LOGOFF": (),
    "LOGPAUSE": (),
    "LOGRESUME": (),
    "IMAGE": (ArgSpec("STRING", "in", optional=True),),
    "USAGE": (ArgSpec("STRING"),),
    "DELAY": (ArgSpec("INTEGER"),),
    "DATE": (ArgSpec("STRING", "out"),),
    "TIME": (ArgSpec("STRING", "out"),),
    "WAITUNTIL": (ArgSpec("STRING"),),
    "ALARM": (ArgSpec("STRING", "in", optional=True),),
    "KEYSTROKE": (ArgSpec("STRING"),),
    "DOS": (ArgSpec("STRING", "in", optional=True),),
    "SCRIPT": (ArgSpec("STRING"),),
    "EXITTELEMATE": (ArgSpec("INTEGER", "in", optional=True),),
    "LOADFON": (ArgSpec("STRING"),),
    "LOADKEY": (ArgSpec("STRING"),),
    "LOADMAC": (ArgSpec("STRING"),),
    "LOADPAD": (ArgSpec("STRING"),),
}


# ---------------------------------------------------------------------------
# Static Scope & Checker
# ---------------------------------------------------------------------------


@dataclass
class VarSymbol:
    name: str
    norm: str
    var_type: VarType
    explicit: bool
    file: str
    line: int


@dataclass
class ProcSymbol:
    name: str
    norm: str
    params: tuple[ParamDecl, ...]
    file: str
    line: int


class Scope:
    def __init__(self, parent: Scope | None = None, depth: int = 0) -> None:
        self.parent = parent
        self.depth = depth
        self.vars: dict[str, VarSymbol] = {}
        self.procs: dict[str, ProcSymbol] = {}

    def lookup_var(self, norm: str) -> VarSymbol | None:
        s: Scope | None = self
        while s is not None:
            if norm in s.vars:
                return s.vars[norm]
            s = s.parent
        return None

    def lookup_proc(self, norm: str) -> ProcSymbol | None:
        s: Scope | None = self
        while s is not None:
            if norm in s.procs:
                return s.procs[norm]
            s = s.parent
        return None


class StaticChecker:
    def __init__(self, strict: bool = False) -> None:
        self.strict = strict
        self.diagnostics: list[Diagnostic] = []
        self.global_scope = Scope(parent=None, depth=0)
        for norm, raw in PREDEFINED_GLOBALS.items():
            self.global_scope.vars[norm] = VarSymbol(raw, norm, "INTEGER", True, "<builtin>", 0)
        self.scope = self.global_scope
        self.loop_depth = 0
        # Track 8-char identifier spellings across script to warn on collisions
        self._seen_spellings: dict[str, tuple[str, str, int]] = {}
        self._warned_collisions: set[tuple[str, str]] = set()

    def _diag(
        self,
        severity: Literal["error", "warning", "info"],
        file: str,
        line: int,
        column: int | None,
        message: str,
        code: str,
    ) -> None:
        self.diagnostics.append(
            Diagnostic(
                file=file,
                line=line,
                column=column,
                severity=severity,
                message=message,
                code=code,
            )
        )

    def _record_spelling(self, raw: str, norm: str, file: str, line: int, col: int) -> None:
        lower = raw.lower()
        if norm not in self._seen_spellings:
            self._seen_spellings[norm] = (lower, file, line)
            return
        prev_lower, prev_file, prev_line = self._seen_spellings[norm]
        if prev_lower != lower:
            key = (norm, lower)
            if key not in self._warned_collisions:
                self._warned_collisions.add(key)
                self._diag(
                    "warning",
                    file,
                    line,
                    col,
                    (
                        f"8-character identifier collision: '{raw}' and '{prev_lower}' "
                        f"(first seen at {prev_file}:{prev_line}) both normalize to '{norm}'"
                    ),
                    "W_IDENT_COLLISION",
                )

    def check(self, program: Program) -> list[Diagnostic]:
        for stmt in program.statements:
            self._check_stmt(stmt)
        return self.diagnostics

    def _check_stmt(self, stmt: Stmt) -> None:
        if isinstance(stmt, VarDeclStmt):
            self._check_var_decl(stmt)
        elif isinstance(stmt, ProcDeclStmt):
            self._check_proc_decl(stmt)
        elif isinstance(stmt, AssignStmt):
            self._check_assign(stmt)
        elif isinstance(stmt, ProcCallStmt):
            self._check_proc_call(stmt)
        elif isinstance(stmt, BuiltinCallStmt):
            self._check_builtin(stmt)
        elif isinstance(stmt, ClearStmt):
            pass  # already validated in parser
        elif isinstance(stmt, SetStmt):
            self._check_set(stmt)
        elif isinstance(stmt, QueryStmt):
            self._check_query(stmt)
        elif isinstance(stmt, IfStmt):
            self._check_if(stmt)
        elif isinstance(stmt, SwitchStmt):
            self._check_switch(stmt)
        elif isinstance(stmt, WhileStmt):
            self._check_while(stmt)
        elif isinstance(stmt, RepeatStmt):
            self._check_repeat(stmt)
        elif isinstance(stmt, ExitStmt):
            if self.loop_depth <= 0:
                self._diag(
                    "error",
                    stmt.file,
                    stmt.line,
                    stmt.column,
                    f"Misplacing Exit statement at line {stmt.line}",
                    "E_MISPLACED_EXIT",
                )
        elif isinstance(stmt, (ReturnStmt, StopStmt)):
            pass

    def _check_var_decl(self, stmt: VarDeclStmt) -> None:
        for item in stmt.items:
            self._record_spelling(item.name, item.norm, item.file, item.line, item.column)
            if item.norm in self.scope.procs:
                self._diag(
                    "error",
                    item.file,
                    item.line,
                    item.column,
                    f"Declaration error at line {item.line}: '{item.name}' already declared as a procedure",
                    "E_DECLARATION",
                )
                continue
            existing = self.scope.vars.get(item.norm)
            if existing is not None:
                # Allow shadowing predefined globals at top-level? No, redefining global
                # with a different type is an error; same-scope redeclaration is an error.
                if existing.file == "<builtin>" and existing.var_type == stmt.var_type:
                    continue
                if existing.var_type != stmt.var_type:
                    self._diag(
                        "error",
                        item.file,
                        item.line,
                        item.column,
                        f"Declaration error at line {item.line}: '{item.name}' redeclared with incompatible type",
                        "E_DECLARATION",
                    )
                else:
                    self._diag(
                        "error",
                        item.file,
                        item.line,
                        item.column,
                        f"Declaration error at line {item.line}: duplicate declaration of '{item.name}'",
                        "E_DECLARATION",
                    )
                continue
            self.scope.vars[item.norm] = VarSymbol(
                item.name, item.norm, stmt.var_type, True, item.file, item.line
            )

    def _check_proc_decl(self, stmt: ProcDeclStmt) -> None:
        self._record_spelling(stmt.name, stmt.norm, stmt.file, stmt.line, stmt.column)
        new_depth = self.scope.depth + 1
        if new_depth > MAX_PROC_NESTING:
            self._diag(
                "error",
                stmt.file,
                stmt.line,
                stmt.column,
                "Nested too deep",
                "E_NESTED_TOO_DEEP",
            )

        if stmt.norm in self.scope.procs or stmt.norm in self.scope.vars:
            self._diag(
                "error",
                stmt.file,
                stmt.line,
                stmt.column,
                f"Declaration error at line {stmt.line}: '{stmt.name}' already declared in this scope",
                "E_DECLARATION",
            )
        else:
            self.scope.procs[stmt.norm] = ProcSymbol(
                stmt.name, stmt.norm, stmt.params, stmt.file, stmt.line
            )

        proc_scope = Scope(parent=self.scope, depth=new_depth)
        for p in stmt.params:
            self._record_spelling(p.name, p.norm, p.file, p.line, p.column)
            if p.norm in proc_scope.vars:
                self._diag(
                    "error",
                    p.file,
                    p.line,
                    p.column,
                    f"Declaration error at line {p.line}: duplicate parameter '{p.name}'",
                    "E_DECLARATION",
                )
            else:
                proc_scope.vars[p.norm] = VarSymbol(
                    p.name, p.norm, p.var_type, True, p.file, p.line
                )

        prev_scope = self.scope
        prev_loop_depth = self.loop_depth
        self.scope = proc_scope
        self.loop_depth = 0
        for s in stmt.body:
            self._check_stmt(s)
        self.scope = prev_scope
        self.loop_depth = prev_loop_depth

    def _resolve_or_declare_var(
        self,
        name: str,
        norm: str,
        expected: VarType | None,
        file: str,
        line: int,
        col: int,
    ) -> VarType:
        self._record_spelling(name, norm, file, line, col)
        sym = self.scope.lookup_var(norm)
        if sym is not None:
            return sym.var_type

        inferred: VarType = expected if expected is not None else "INTEGER"
        if self.strict:
            self._diag(
                "error",
                file,
                line,
                col,
                f"Undeclared variable at line {line}: '{name}'",
                "E_UNDECLARED_VAR",
            )
        # Register so subsequent references don't cascade with duplicate errors
        self.scope.vars[norm] = VarSymbol(name, norm, inferred, False, file, line)
        return inferred

    def _check_assign(self, stmt: AssignStmt) -> None:
        rhs_type = self._check_expr(stmt.value, expected=None)
        lhs_sym = self.scope.lookup_var(stmt.target_norm)
        if lhs_sym is None:
            lhs_type = self._resolve_or_declare_var(
                stmt.target_name,
                stmt.target_norm,
                expected=rhs_type,
                file=stmt.file,
                line=stmt.line,
                col=stmt.column,
            )
        else:
            self._record_spelling(
                stmt.target_name, stmt.target_norm, stmt.file, stmt.line, stmt.column
            )
            lhs_type = lhs_sym.var_type

        if rhs_type is not None and lhs_type != rhs_type:
            self._diag(
                "error",
                stmt.file,
                stmt.line,
                stmt.column,
                f"Type mismatch at line {stmt.line}: cannot assign {rhs_type} to {lhs_type} '{stmt.target_name}'",
                "E_TYPE_MISMATCH",
            )

    def _check_proc_call(self, stmt: ProcCallStmt) -> None:
        self._record_spelling(stmt.name, stmt.norm, stmt.file, stmt.line, stmt.column)
        proc = self.scope.lookup_proc(stmt.norm)
        if proc is None:
            if self.scope.lookup_var(stmt.norm) is not None:
                self._diag(
                    "error",
                    stmt.file,
                    stmt.line,
                    stmt.column,
                    f"'=' expected at line {stmt.line}",
                    "E_EQ_EXPECTED",
                )
            else:
                self._diag(
                    "error",
                    stmt.file,
                    stmt.line,
                    stmt.column,
                    f"Undeclared procedure '{stmt.name}' at line {stmt.line}",
                    "E_UNDECLARED_PROC",
                )
            return

        if len(stmt.args) != len(proc.params):
            self._diag(
                "error",
                stmt.file,
                stmt.line,
                stmt.column,
                (
                    f"Invalid parameter at line {stmt.line}: '{stmt.name}' expects "
                    f"{len(proc.params)} argument(s), got {len(stmt.args)}"
                ),
                "E_INVALID_PARAM",
            )
            return

        for arg, param in zip(stmt.args, proc.params):
            arg_type = self._check_expr(arg, expected=param.var_type)
            if arg_type is not None and arg_type != param.var_type:
                self._diag(
                    "error",
                    arg.file,
                    arg.line,
                    arg.column,
                    f"Type mismatch at line {arg.line}: parameter '{param.name}' expects {param.var_type}, got {arg_type}",
                    "E_TYPE_MISMATCH",
                )

    def _check_builtin(self, stmt: BuiltinCallStmt) -> None:
        name = stmt.name

        # Warnings / info for DOS-only or host-gated commands
        if name in ("SEND", "RECEIVE"):
            self._diag(
                "warning",
                stmt.file,
                stmt.line,
                stmt.column,
                f"File transfer command '{name}' is not natively implemented in bbsterm (will set SUCCESS = 0)",
                "W_UNSUPPORTED_CMD",
            )
        elif name == "DOS":
            self._diag(
                "info",
                stmt.file,
                stmt.line,
                stmt.column,
                "DOS shell command requires --allow-shell at runtime",
                "I_DOS_SHELL",
            )
        elif name in ("LOADFON", "LOADKEY", "LOADMAC", "LOADPAD"):
            self._diag(
                "warning",
                stmt.file,
                stmt.line,
                stmt.column,
                f"DOS resource command '{name}' is not supported in bbsterm (will set SUCCESS = 0)",
                "W_UNSUPPORTED_CMD",
            )

        # Variadic PRINT / PUT / WRITE
        if name in ("PRINT", "PUT", "WRITE"):
            for arg in stmt.args:
                self._check_expr(arg, expected=None)
            return

        # Special WAITFOR: 1 int, or 1+ strings [+ 1 int]
        if name == "WAITFOR":
            if len(stmt.args) == 0:
                self._diag(
                    "error",
                    stmt.file,
                    stmt.line,
                    stmt.column,
                    f"Invalid parameter at line {stmt.line}: WAITFOR requires at least 1 argument",
                    "E_INVALID_PARAM",
                )
                return
            if len(stmt.args) == 1:
                self._check_expr(stmt.args[0], expected=None)
                return
            # Multiple args: 0..N-2 must be STRING, last may be STRING or INTEGER
            for arg in stmt.args[:-1]:
                t = self._check_expr(arg, expected="STRING")
                if t is not None and t != "STRING":
                    self._diag(
                        "error",
                        arg.file,
                        arg.line,
                        arg.column,
                        f"STRING expression expected at line {arg.line}",
                        "E_STRING_EXPECTED",
                    )
            self._check_expr(stmt.args[-1], expected=None)
            return

        sig = BUILTIN_SIGNATURES.get(name)
        if sig is None:
            return

        min_args = sum(1 for s in sig if not s.optional)
        max_args = len(sig)
        if not (min_args <= len(stmt.args) <= max_args):
            self._diag(
                "error",
                stmt.file,
                stmt.line,
                stmt.column,
                (
                    f"Invalid parameter at line {stmt.line}: {name} expects "
                    f"{min_args}..{max_args} argument(s), got {len(stmt.args)}"
                ),
                "E_INVALID_PARAM",
            )
            return

        for arg, spec in zip(stmt.args, sig):
            expected: VarType | None = None if spec.var_type == "ANY" else spec.var_type
            if spec.mode in ("out", "inout"):
                if not isinstance(arg, IdentExpr):
                    self._diag(
                        "error",
                        arg.file,
                        arg.line,
                        arg.column,
                        f"Invalid parameter at line {arg.line}: assignable variable required for {name}",
                        "E_INVALID_PARAM",
                    )
                    continue
                actual = self._resolve_or_declare_var(
                    arg.name, arg.norm, expected, arg.file, arg.line, arg.column
                )
            else:
                actual = self._check_expr(arg, expected=expected)

            if expected is not None and actual is not None and actual != expected:
                if expected == "INTEGER":
                    self._diag(
                        "error",
                        arg.file,
                        arg.line,
                        arg.column,
                        f"NUMERIC expression expected at line {arg.line}",
                        "E_NUMERIC_EXPECTED",
                    )
                else:
                    self._diag(
                        "error",
                        arg.file,
                        arg.line,
                        arg.column,
                        f"STRING expression expected at line {arg.line}",
                        "E_STRING_EXPECTED",
                    )

    def _check_set(self, stmt: SetStmt) -> None:
        opt = OPTIONS.get(stmt.option_norm)
        if opt is None:
            self._diag(
                "error",
                stmt.file,
                stmt.line,
                stmt.column,
                f"Invalid option at line {stmt.line}: unknown option '{stmt.option_raw}'",
                "E_INVALID_OPTION",
            )
            return

        if opt.read_only:
            self._diag(
                "error",
                stmt.file,
                stmt.line,
                stmt.column,
                f"Invalid option at line {stmt.line}: '{opt.canonical}' is read-only (QUERY only)",
                "E_READONLY_OPTION",
            )
            return

        # Symbolic option token (e.g., On/Off/ANSI/TTY/Modem/None/Space/Comma/Crlf)
        if (
            opt.tokens is not None
            and isinstance(stmt.value, IdentExpr)
            and stmt.value.norm in opt.tokens
        ):
            return

        val_type = self._check_expr(stmt.value, expected=opt.var_type)
        if val_type is not None and val_type != opt.var_type:
            self._diag(
                "error",
                stmt.value.file,
                stmt.value.line,
                stmt.value.column,
                f"Invalid option at line {stmt.value.line}: '{opt.canonical}' requires {opt.var_type}",
                "E_INVALID_OPTION",
            )

    def _check_query(self, stmt: QueryStmt) -> None:
        opt = OPTIONS.get(stmt.option_norm)
        if opt is None:
            self._diag(
                "error",
                stmt.file,
                stmt.line,
                stmt.column,
                f"Invalid option at line {stmt.line}: unknown option '{stmt.option_raw}'",
                "E_INVALID_OPTION",
            )
            return

        if not isinstance(stmt.target, IdentExpr):
            self._diag(
                "error",
                stmt.target.file,
                stmt.target.line,
                stmt.target.column,
                f"Invalid parameter at line {stmt.target.line}: QUERY requires an assignable variable",
                "E_INVALID_PARAM",
            )
            return

        var_type = self._resolve_or_declare_var(
            stmt.target.name,
            stmt.target.norm,
            expected=opt.var_type,
            file=stmt.target.file,
            line=stmt.target.line,
            col=stmt.target.column,
        )
        if var_type != opt.var_type:
            self._diag(
                "error",
                stmt.target.file,
                stmt.target.line,
                stmt.target.column,
                f"Type mismatch at line {stmt.target.line}: QUERY '{opt.canonical}' requires {opt.var_type} variable",
                "E_TYPE_MISMATCH",
            )

    def _check_bool_cond(self, expr: Expr) -> None:
        t = self._check_expr(expr, expected="INTEGER")
        if t is not None and t != "INTEGER":
            self._diag(
                "error",
                expr.file,
                expr.line,
                expr.column,
                f"BOOLEAN expression expected at line {expr.line}",
                "E_BOOL_EXPECTED",
            )

    def _check_if(self, stmt: IfStmt) -> None:
        for branch in stmt.branches:
            self._check_bool_cond(branch.cond)
            for s in branch.body:
                self._check_stmt(s)
        if stmt.else_body is not None:
            for s in stmt.else_body:
                self._check_stmt(s)

    def _check_switch(self, stmt: SwitchStmt) -> None:
        sw_type = self._check_expr(stmt.expr, expected=None)
        for clause in stmt.cases:
            for val in clause.values:
                vt = self._check_expr(val, expected=sw_type)
                if sw_type is not None and vt is not None and vt != sw_type:
                    self._diag(
                        "error",
                        val.file,
                        val.line,
                        val.column,
                        f"Type mismatch at line {val.line}: CASE value must be {sw_type}",
                        "E_TYPE_MISMATCH",
                    )
            for s in clause.body:
                self._check_stmt(s)
        if stmt.otherwise is not None:
            for s in stmt.otherwise:
                self._check_stmt(s)

    def _check_while(self, stmt: WhileStmt) -> None:
        self._check_bool_cond(stmt.cond)
        self.loop_depth += 1
        for s in stmt.body:
            self._check_stmt(s)
        self.loop_depth -= 1

    def _check_repeat(self, stmt: RepeatStmt) -> None:
        self.loop_depth += 1
        for s in stmt.body:
            self._check_stmt(s)
        self.loop_depth -= 1
        self._check_bool_cond(stmt.cond)

    def _check_expr(self, expr: Expr, expected: VarType | None) -> VarType | None:
        if isinstance(expr, IntLit):
            return "INTEGER"
        if isinstance(expr, StrLit):
            return "STRING"
        if isinstance(expr, ParenExpr):
            return self._check_expr(expr.inner, expected=expected)
        if isinstance(expr, IdentExpr):
            return self._resolve_or_declare_var(
                expr.name, expr.norm, expected, expr.file, expr.line, expr.column
            )
        if isinstance(expr, UnaryExpr):
            if expr.op == "-":
                t = self._check_expr(expr.operand, expected="INTEGER")
                if t == "STRING":
                    self._diag(
                        "error",
                        expr.file,
                        expr.line,
                        expr.column,
                        f"Invalid string operation at line {expr.line}",
                        "E_INVALID_STRING_OP",
                    )
                return "INTEGER"
            if expr.op == "NOT":
                t = self._check_expr(expr.operand, expected="INTEGER")
                if t is not None and t != "INTEGER":
                    self._diag(
                        "error",
                        expr.file,
                        expr.line,
                        expr.column,
                        f"BOOLEAN expression expected at line {expr.line}",
                        "E_BOOL_EXPECTED",
                    )
                return "INTEGER"
            return "INTEGER"

        if isinstance(expr, BinaryExpr):
            op = expr.op
            if op in ("+", "-", "*", "/"):
                lt = self._check_expr(expr.left, expected="INTEGER")
                rt = self._check_expr(expr.right, expected="INTEGER")
                if lt == "STRING" or rt == "STRING":
                    self._diag(
                        "error",
                        expr.file,
                        expr.line,
                        expr.column,
                        f"Invalid string operation at line {expr.line}",
                        "E_INVALID_STRING_OP",
                    )
                return "INTEGER"

            if op in ("=", "<>", "<", "<=", ">", ">="):
                lt = self._check_expr(expr.left, expected=None)
                rt = self._check_expr(expr.right, expected=lt)
                if lt is not None and rt is not None and lt != rt:
                    self._diag(
                        "error",
                        expr.file,
                        expr.line,
                        expr.column,
                        f"Type mismatch at line {expr.line}: cannot compare {lt} and {rt}",
                        "E_TYPE_MISMATCH",
                    )
                return "INTEGER"

            if op in ("AND", "OR", "XOR"):
                lt = self._check_expr(expr.left, expected="INTEGER")
                rt = self._check_expr(expr.right, expected="INTEGER")
                if (lt is not None and lt != "INTEGER") or (rt is not None and rt != "INTEGER"):
                    self._diag(
                        "error",
                        expr.file,
                        expr.line,
                        expr.column,
                        f"BOOLEAN expression expected at line {expr.line}",
                        "E_BOOL_EXPECTED",
                    )
                return "INTEGER"

        return None


def check_program(program: Program, strict: bool = False) -> list[Diagnostic]:
    """Run static type, scope, and option checking on a parsed TMScript ``Program``."""
    checker = StaticChecker(strict=strict)
    return checker.check(program)
