"""Recursive-descent parser and AST definitions for Telemate TMScript."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from ..base import Diagnostic
from .lexer import INT32_MAX, Token

VarType = Literal["INTEGER", "STRING"]

# Built-in procedure keywords that parse as generic comma-separated argument calls
_STD_BUILTIN_KEYWORDS: frozenset[str] = frozenset(
    {
        # Console I/O
        "INPUT",
        "INPUTCH",
        "AT",
        "WHEREX",
        "WHEREY",
        # COM I/O
        "GET",
        "GETCH",
        "COMINCOUNT",
        "COMOUTCOUNT",
        "HANGUP",
        "DIAL",
        "SEND",
        "RECEIVE",
        "WAITFOR",
        "WHEN",
        "WHENIDLE",
        # File I/O
        "OPEN",
        "CREATE",
        "APPEND",
        "CLOSE",
        "READ",
        "READCH",
        "TELL",
        "SEEK",
        "FILESIZE",
        "FILEEXIST",
        "DELETE",
        "RENAME",
        "CHDIR",
        # String / Conv
        "ATOI",
        "ITOA",
        "CONCAT",
        "LENGTH",
        "SUBSTR",
        "STRPOS",
        "STRDEL",
        "STRINS",
        "STRSET",
        # System / Config
        "ALARM",
        "DOS",
        "DELAY",
        "LOGON",
        "LOGOFF",
        "LOGPAUSE",
        "LOGRESUME",
        "IMAGE",
        "USAGE",
        "EXITTELEMATE",
        "SCRIPT",
        "DATE",
        "TIME",
        "WAITUNTIL",
        "LOADFON",
        "LOADMAC",
        "LOADPAD",
        "LOADKEY",
        "KEYSTROKE",
    }
)

# Built-ins with optional trailing comma (suppressing newline/CR/CRLF)
_TRAILING_COMMA_BUILTINS: frozenset[str] = frozenset({"PRINT", "PUT", "WRITE"})

# Valid CLEAR targets (context-sensitive)
_CLEAR_TARGETS: frozenset[str] = frozenset({"TEXT", "KEY", "COM"})


# ---------------------------------------------------------------------------
# AST Nodes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Expr:
    file: str
    line: int
    column: int


@dataclass(frozen=True)
class IntLit(Expr):
    value: int


@dataclass(frozen=True)
class StrLit(Expr):
    value: str


@dataclass(frozen=True)
class IdentExpr(Expr):
    name: str
    norm: str


@dataclass(frozen=True)
class ParenExpr(Expr):
    """Explicit parenthesized expression (forces pass-by-value on bare variables)."""

    inner: Expr


@dataclass(frozen=True)
class UnaryExpr(Expr):
    op: str  # "-" or "NOT"
    operand: Expr


@dataclass(frozen=True)
class BinaryExpr(Expr):
    op: str  # "*", "/", "+", "-", "=", "<>", "<", "<=", ">", ">=", "AND", "OR", "XOR"
    left: Expr
    right: Expr


@dataclass(frozen=True)
class Stmt:
    file: str
    line: int
    column: int


@dataclass(frozen=True)
class VarDeclItem:
    name: str
    norm: str
    file: str
    line: int
    column: int


@dataclass(frozen=True)
class VarDeclStmt(Stmt):
    var_type: VarType
    items: tuple[VarDeclItem, ...]


@dataclass(frozen=True)
class ParamDecl:
    name: str
    norm: str
    var_type: VarType
    file: str
    line: int
    column: int


@dataclass(frozen=True)
class ProcDeclStmt(Stmt):
    name: str
    norm: str
    params: tuple[ParamDecl, ...]
    body: tuple[Stmt, ...]


@dataclass(frozen=True)
class AssignStmt(Stmt):
    target_name: str
    target_norm: str
    value: Expr


@dataclass(frozen=True)
class ProcCallStmt(Stmt):
    name: str
    norm: str
    args: tuple[Expr, ...]


@dataclass(frozen=True)
class BuiltinCallStmt(Stmt):
    name: str  # canonical uppercase keyword name
    args: tuple[Expr, ...]
    trailing_comma: bool = False


@dataclass(frozen=True)
class ClearStmt(Stmt):
    target: str  # "TEXT", "KEY", or "COM"


@dataclass(frozen=True)
class SetStmt(Stmt):
    option_raw: str
    option_norm: str
    value: Expr


@dataclass(frozen=True)
class QueryStmt(Stmt):
    option_raw: str
    option_norm: str
    target: Expr


@dataclass(frozen=True)
class IfBranch:
    cond: Expr
    body: tuple[Stmt, ...]
    file: str
    line: int
    column: int


@dataclass(frozen=True)
class IfStmt(Stmt):
    branches: tuple[IfBranch, ...]
    else_body: tuple[Stmt, ...] | None


@dataclass(frozen=True)
class CaseClause:
    values: tuple[Expr, ...]
    body: tuple[Stmt, ...]
    file: str
    line: int
    column: int


@dataclass(frozen=True)
class SwitchStmt(Stmt):
    expr: Expr
    cases: tuple[CaseClause, ...]
    otherwise: tuple[Stmt, ...] | None


@dataclass(frozen=True)
class WhileStmt(Stmt):
    cond: Expr
    body: tuple[Stmt, ...]


@dataclass(frozen=True)
class RepeatStmt(Stmt):
    body: tuple[Stmt, ...]
    cond: Expr


@dataclass(frozen=True)
class ExitStmt(Stmt):
    pass


@dataclass(frozen=True)
class ReturnStmt(Stmt):
    pass


@dataclass(frozen=True)
class StopStmt(Stmt):
    pass


@dataclass(frozen=True)
class Program:
    filename: str
    statements: tuple[Stmt, ...]


# ---------------------------------------------------------------------------
# Recursive-Descent Parser
# ---------------------------------------------------------------------------


class Parser:
    def __init__(self, tokens: list[Token], filename: str = "<script>") -> None:
        self.tokens = tokens
        self.filename = filename
        self.pos = 0
        self.diagnostics: list[Diagnostic] = []

    def _cur(self) -> Token:
        return self.tokens[self.pos]

    def _peek(self, offset: int = 1) -> Token:
        idx = self.pos + offset
        if idx >= len(self.tokens):
            return self.tokens[-1]
        return self.tokens[idx]

    def _advance(self) -> Token:
        tok = self.tokens[self.pos]
        if self.pos < len(self.tokens) - 1:
            self.pos += 1
        return tok

    def _is_kw(self, kw: str) -> bool:
        t = self._cur()
        return t.kind == "KEYWORD" and t.value == kw

    def _is_eol_or_eof(self) -> bool:
        return self._cur().kind in ("EOL", "EOF")

    def _skip_eols(self) -> None:
        while self._cur().kind == "EOL":
            self._advance()

    def _sync_to_eol(self) -> None:
        while self._cur().kind not in ("EOL", "EOF"):
            self._advance()
        if self._cur().kind == "EOL":
            self._advance()

    def _error(self, tok: Token, message: str, code: str = "E_SYNTAX") -> None:
        self.diagnostics.append(
            Diagnostic(
                file=tok.file,
                line=tok.line,
                column=tok.column,
                severity="error",
                message=message,
                code=code,
            )
        )

    def _expect_eol(self) -> None:
        t = self._cur()
        if t.kind == "EOL":
            self._advance()
            return
        if t.kind == "EOF":
            return
        self._error(t, f"new line expected at line {t.line}", "E_NEWLINE_EXPECTED")
        self._sync_to_eol()

    def parse_program(self) -> Program:
        stmts: list[Stmt] = []
        self._skip_eols()
        while self._cur().kind != "EOF":
            stmt = self._parse_line_stmt(allow_decls=True)
            if stmt is not None:
                stmts.append(stmt)
            self._skip_eols()
        return Program(filename=self.filename, statements=tuple(stmts))

    def _parse_block(
        self,
        stop_keywords: frozenset[str],
        allow_decls: bool = False,
    ) -> list[Stmt]:
        stmts: list[Stmt] = []
        self._skip_eols()
        while self._cur().kind != "EOF":
            t = self._cur()
            if t.kind == "KEYWORD" and t.value in stop_keywords:
                break
            stmt = self._parse_line_stmt(allow_decls=allow_decls)
            if stmt is not None:
                stmts.append(stmt)
            self._skip_eols()
        return stmts

    def _parse_line_stmt(self, allow_decls: bool) -> Stmt | None:
        t = self._cur()

        # Declarations and procedure definitions
        if t.kind == "KEYWORD" and t.value in ("INTEGER", "STRING"):
            if not allow_decls:
                self._error(
                    t,
                    f"Declaration error at line {t.line}: variable declarations are only allowed at top level or inside PROCEDURE",
                    "E_DECLARATION",
                )
            stmt = self._parse_var_decl()
            self._expect_eol()
            return stmt

        if t.kind == "KEYWORD" and t.value == "PROCEDURE":
            if not allow_decls:
                self._error(
                    t,
                    f"Declaration error at line {t.line}: PROCEDURE cannot be nested inside control blocks",
                    "E_DECLARATION",
                )
            return self._parse_proc_decl()

        # Compound control-flow statements consume their own closing line
        if t.kind == "KEYWORD" and t.value == "IF":
            return self._parse_if()
        if t.kind == "KEYWORD" and t.value == "SWITCH":
            return self._parse_switch()
        if t.kind == "KEYWORD" and t.value == "WHILE":
            return self._parse_while()
        if t.kind == "KEYWORD" and t.value == "REPEAT":
            return self._parse_repeat()

        # Single-line statements
        stmt = self._parse_simple_stmt()
        self._expect_eol()
        return stmt

    def _parse_simple_stmt(self) -> Stmt | None:
        """Parse a single statement without consuming its trailing EOL."""
        t = self._cur()

        if t.kind == "KEYWORD":
            kw = t.value
            if kw == "EXIT":
                self._advance()
                return ExitStmt(t.file, t.line, t.column)
            if kw == "RETURN":
                self._advance()
                return ReturnStmt(t.file, t.line, t.column)
            if kw == "STOP":
                self._advance()
                return StopStmt(t.file, t.line, t.column)
            if kw == "CLEAR":
                return self._parse_clear()
            if kw == "SET":
                return self._parse_set()
            if kw == "QUERY":
                return self._parse_query()
            if kw in _TRAILING_COMMA_BUILTINS:
                return self._parse_trailing_comma_builtin()
            if kw in _STD_BUILTIN_KEYWORDS:
                return self._parse_std_builtin()

            # Block-closing keywords encountered out of place
            self._error(t, f"Invalid sequence at line {t.line}: unexpected '{t.raw}'", "E_INVALID_SEQUENCE")
            self._advance()
            return None

        if t.kind == "IDENT":
            # Look ahead 1 token: '=' -> assignment, else procedure call
            if self._peek().kind == "OP" and self._peek().value == "=":
                return self._parse_assign()
            return self._parse_proc_call()

        self._error(t, f"Invalid sequence at line {t.line}: unexpected '{t.raw}'", "E_INVALID_SEQUENCE")
        self._advance()
        return None

    def _parse_var_decl(self) -> VarDeclStmt:
        type_tok = self._advance()
        var_type: VarType = type_tok.value
        items: list[VarDeclItem] = []

        if self._is_eol_or_eof():
            self._error(type_tok, f"Identifier expected at line {type_tok.line}", "E_IDENT_EXPECTED")
            return VarDeclStmt(type_tok.file, type_tok.line, type_tok.column, var_type, ())

        while True:
            t = self._cur()
            if t.kind != "IDENT":
                self._error(t, f"Identifier expected at line {t.line}", "E_IDENT_EXPECTED")
                break
            self._advance()
            items.append(VarDeclItem(t.raw, t.norm, t.file, t.line, t.column))
            if self._cur().kind == "COMMA":
                self._advance()
                continue
            break

        return VarDeclStmt(type_tok.file, type_tok.line, type_tok.column, var_type, tuple(items))

    def _parse_proc_decl(self) -> ProcDeclStmt:
        proc_tok = self._advance()  # consume PROCEDURE
        name_tok = self._cur()
        if name_tok.kind != "IDENT":
            self._error(name_tok, f"Identifier expected at line {name_tok.line}", "E_IDENT_EXPECTED")
            proc_name = "<anonymous>"
            proc_norm = "<ANON>"
        else:
            self._advance()
            proc_name = name_tok.raw
            proc_norm = name_tok.norm

        params: list[ParamDecl] = []
        if not self._is_eol_or_eof():
            current_type: VarType | None = None
            while not self._is_eol_or_eof():
                t = self._cur()
                if t.kind == "KEYWORD" and t.value in ("INTEGER", "STRING"):
                    current_type = t.value
                    self._advance()
                    t = self._cur()
                elif current_type is None:
                    self._error(
                        t,
                        f"Declaration error at line {t.line}: parameter type INTEGER or STRING expected",
                        "E_DECLARATION",
                    )
                    self._sync_to_eol()
                    break

                if t.kind != "IDENT":
                    self._error(t, f"Identifier expected at line {t.line}", "E_IDENT_EXPECTED")
                    self._sync_to_eol()
                    break
                self._advance()
                params.append(ParamDecl(t.raw, t.norm, current_type, t.file, t.line, t.column))

                if self._cur().kind == "COMMA":
                    self._advance()
                    if self._is_eol_or_eof():
                        self._error(
                            self._cur(),
                            f"Identifier expected at line {self._cur().line}",
                            "E_IDENT_EXPECTED",
                        )
                        break
                    continue
                break

        self._expect_eol()
        body = self._parse_block(frozenset({"ENDPROC"}), allow_decls=True)
        if self._is_kw("ENDPROC"):
            self._advance()
            self._expect_eol()
        else:
            self._error(
                self._cur(),
                f"'ENDPROC' expected at line {self._cur().line}",
                "E_ENDPROC_EXPECTED",
            )
        return ProcDeclStmt(
            proc_tok.file,
            proc_tok.line,
            proc_tok.column,
            proc_name,
            proc_norm,
            tuple(params),
            tuple(body),
        )

    def _parse_assign(self) -> AssignStmt:
        id_tok = self._advance()
        self._advance()  # consume '='
        val = self._parse_expr()
        return AssignStmt(id_tok.file, id_tok.line, id_tok.column, id_tok.raw, id_tok.norm, val)

    def _parse_proc_call(self) -> ProcCallStmt:
        id_tok = self._advance()
        args = self._parse_arg_list()
        return ProcCallStmt(id_tok.file, id_tok.line, id_tok.column, id_tok.raw, id_tok.norm, tuple(args))

    def _parse_arg_list(self) -> list[Expr]:
        args: list[Expr] = []
        if self._is_eol_or_eof():
            return args
        args.append(self._parse_expr())
        while self._cur().kind == "COMMA":
            self._advance()
            args.append(self._parse_expr())
        return args

    def _parse_std_builtin(self) -> BuiltinCallStmt:
        kw_tok = self._advance()
        args = self._parse_arg_list()
        return BuiltinCallStmt(kw_tok.file, kw_tok.line, kw_tok.column, kw_tok.value, tuple(args), False)

    def _parse_trailing_comma_builtin(self) -> BuiltinCallStmt:
        kw_tok = self._advance()
        args: list[Expr] = []
        trailing_comma = False
        if not self._is_eol_or_eof():
            args.append(self._parse_expr())
            while self._cur().kind == "COMMA":
                self._advance()
                if self._is_eol_or_eof():
                    trailing_comma = True
                    break
                args.append(self._parse_expr())
        return BuiltinCallStmt(
            kw_tok.file, kw_tok.line, kw_tok.column, kw_tok.value, tuple(args), trailing_comma
        )

    def _parse_clear(self) -> ClearStmt:
        kw_tok = self._advance()  # CLEAR
        t = self._cur()
        if t.kind == "IDENT" and t.raw.upper() in _CLEAR_TARGETS:
            self._advance()
            return ClearStmt(kw_tok.file, kw_tok.line, kw_tok.column, t.raw.upper())
        self._error(
            t,
            f"Invalid parameter at line {t.line}: CLEAR requires TEXT, KEY, or COM",
            "E_INVALID_PARAM",
        )
        if not self._is_eol_or_eof():
            self._advance()
        return ClearStmt(kw_tok.file, kw_tok.line, kw_tok.column, "")

    def _parse_set(self) -> SetStmt:
        kw_tok = self._advance()  # SET
        opt_tok = self._cur()
        if opt_tok.kind in ("IDENT", "KEYWORD"):
            self._advance()
            opt_raw = opt_tok.raw
            opt_norm = opt_tok.norm
        else:
            self._error(opt_tok, f"Invalid option at line {opt_tok.line}", "E_INVALID_OPTION")
            opt_raw = ""
            opt_norm = ""

        if self._cur().kind == "COMMA":
            self._advance()
        else:
            self._error(self._cur(), f"',' expected at line {self._cur().line}", "E_COMMA_EXPECTED")

        val_expr = self._parse_expr()
        return SetStmt(kw_tok.file, kw_tok.line, kw_tok.column, opt_raw, opt_norm, val_expr)

    def _parse_query(self) -> QueryStmt:
        kw_tok = self._advance()  # QUERY
        opt_tok = self._cur()
        if opt_tok.kind in ("IDENT", "KEYWORD"):
            self._advance()
            opt_raw = opt_tok.raw
            opt_norm = opt_tok.norm
        else:
            self._error(opt_tok, f"Invalid option at line {opt_tok.line}", "E_INVALID_OPTION")
            opt_raw = ""
            opt_norm = ""

        if self._cur().kind == "COMMA":
            self._advance()
        else:
            self._error(self._cur(), f"',' expected at line {self._cur().line}", "E_COMMA_EXPECTED")

        target_expr = self._parse_expr()
        return QueryStmt(kw_tok.file, kw_tok.line, kw_tok.column, opt_raw, opt_norm, target_expr)

    def _parse_if(self) -> IfStmt:
        if_tok = self._advance()  # IF
        cond = self._parse_expr()
        self._expect_eol()

        stop_set = frozenset({"ELSEIF", "ELSE", "ENDIF"})
        first_body = self._parse_block(stop_set)
        branches: list[IfBranch] = [
            IfBranch(cond, tuple(first_body), if_tok.file, if_tok.line, if_tok.column)
        ]

        while self._is_kw("ELSEIF"):
            ef_tok = self._advance()
            ef_cond = self._parse_expr()
            self._expect_eol()
            ef_body = self._parse_block(stop_set)
            branches.append(IfBranch(ef_cond, tuple(ef_body), ef_tok.file, ef_tok.line, ef_tok.column))

        else_body: tuple[Stmt, ...] | None = None
        if self._is_kw("ELSE"):
            self._advance()
            self._expect_eol()
            else_body = tuple(self._parse_block(frozenset({"ENDIF"})))

        if self._is_kw("ENDIF"):
            self._advance()
            self._expect_eol()
        else:
            self._error(
                self._cur(),
                f"'ENDIF' expected at line {self._cur().line}",
                "E_ENDIF_EXPECTED",
            )

        return IfStmt(if_tok.file, if_tok.line, if_tok.column, tuple(branches), else_body)

    def _parse_switch(self) -> SwitchStmt:
        sw_tok = self._advance()  # SWITCH
        sw_expr = self._parse_expr()
        self._expect_eol()

        cases: list[CaseClause] = []
        otherwise: tuple[Stmt, ...] | None = None
        stop_set = frozenset({"CASE", "OTHERWISE", "ENDSWITCH"})

        self._skip_eols()
        # Any statements before the first CASE/OTHERWISE/ENDSWITCH are an error
        while self._cur().kind != "EOF" and not (
            self._cur().kind == "KEYWORD" and self._cur().value in stop_set
        ):
            t = self._cur()
            self._error(t, f"'CASE' expected at line {t.line}", "E_CASE_EXPECTED")
            self._sync_to_eol()
            self._skip_eols()

        while self._is_kw("CASE"):
            case_tok = self._advance()
            values: list[Expr] = [self._parse_expr()]
            while self._cur().kind == "COMMA":
                self._advance()
                values.append(self._parse_expr())

            if self._cur().kind == "COLON":
                self._advance()
            else:
                self._error(self._cur(), f"':' expected at line {self._cur().line}", "E_COLON_EXPECTED")

            body: list[Stmt] = []
            # Optional inline statement right after ':'
            if not self._is_eol_or_eof():
                inline = self._parse_simple_stmt()
                if inline is not None:
                    body.append(inline)
            self._expect_eol()

            body.extend(self._parse_block(stop_set))
            cases.append(
                CaseClause(tuple(values), tuple(body), case_tok.file, case_tok.line, case_tok.column)
            )

        if self._is_kw("OTHERWISE"):
            self._advance()
            if self._cur().kind == "COLON":
                self._advance()
            else:
                self._error(self._cur(), f"':' expected at line {self._cur().line}", "E_COLON_EXPECTED")

            ow_body: list[Stmt] = []
            if not self._is_eol_or_eof():
                inline = self._parse_simple_stmt()
                if inline is not None:
                    ow_body.append(inline)
            self._expect_eol()

            ow_body.extend(self._parse_block(frozenset({"ENDSWITCH"})))
            otherwise = tuple(ow_body)

        if self._is_kw("ENDSWITCH"):
            self._advance()
            self._expect_eol()
        else:
            self._error(
                self._cur(),
                f"'ENDSWITCH' expected at line {self._cur().line}",
                "E_ENDSWITCH_EXPECTED",
            )

        return SwitchStmt(sw_tok.file, sw_tok.line, sw_tok.column, sw_expr, tuple(cases), otherwise)

    def _parse_while(self) -> WhileStmt:
        wh_tok = self._advance()  # WHILE
        cond = self._parse_expr()
        self._expect_eol()

        body = self._parse_block(frozenset({"ENDWHILE"}))
        if self._is_kw("ENDWHILE"):
            self._advance()
            self._expect_eol()
        else:
            self._error(
                self._cur(),
                f"'ENDWHILE' expected at line {self._cur().line}",
                "E_ENDWHILE_EXPECTED",
            )
        return WhileStmt(wh_tok.file, wh_tok.line, wh_tok.column, cond, tuple(body))

    def _parse_repeat(self) -> RepeatStmt:
        rep_tok = self._advance()  # REPEAT
        self._expect_eol()

        body = self._parse_block(frozenset({"UNTIL"}))
        if self._is_kw("UNTIL"):
            self._advance()
            cond = self._parse_expr()
            self._expect_eol()
        else:
            self._error(
                self._cur(),
                f"'UNTIL' expected at line {self._cur().line}",
                "E_UNTIL_EXPECTED",
            )
            cond = IntLit(rep_tok.file, rep_tok.line, rep_tok.column, 1)
        return RepeatStmt(rep_tok.file, rep_tok.line, rep_tok.column, tuple(body), cond)

    # ------------------------------------------------------------------
    # Expression Parser (lowest -> highest precedence)
    # ------------------------------------------------------------------

    def _parse_expr(self) -> Expr:
        return self._parse_logic()

    def _parse_logic(self) -> Expr:
        left = self._parse_not()
        while self._cur().kind == "KEYWORD" and self._cur().value in ("AND", "OR", "XOR"):
            op_tok = self._advance()
            right = self._parse_not()
            left = BinaryExpr(op_tok.file, op_tok.line, op_tok.column, op_tok.value, left, right)
        return left

    def _parse_not(self) -> Expr:
        if self._is_kw("NOT"):
            op_tok = self._advance()
            operand = self._parse_not()
            return UnaryExpr(op_tok.file, op_tok.line, op_tok.column, "NOT", operand)
        return self._parse_rel()

    def _parse_rel(self) -> Expr:
        left = self._parse_add()
        t = self._cur()
        if t.kind == "OP" and t.value in ("=", "<>", "<", "<=", ">", ">="):
            op_tok = self._advance()
            right = self._parse_add()
            return BinaryExpr(op_tok.file, op_tok.line, op_tok.column, op_tok.value, left, right)
        return left

    def _parse_add(self) -> Expr:
        left = self._parse_mul()
        while self._cur().kind == "OP" and self._cur().value in ("+", "-"):
            op_tok = self._advance()
            right = self._parse_mul()
            left = BinaryExpr(op_tok.file, op_tok.line, op_tok.column, op_tok.value, left, right)
        return left

    def _parse_mul(self) -> Expr:
        left = self._parse_unary()
        while self._cur().kind == "OP" and self._cur().value in ("*", "/"):
            op_tok = self._advance()
            right = self._parse_unary()
            left = BinaryExpr(op_tok.file, op_tok.line, op_tok.column, op_tok.value, left, right)
        return left

    def _parse_unary(self) -> Expr:
        if self._cur().kind == "OP" and self._cur().value == "-":
            op_tok = self._advance()
            # Special case: -2147483648 (exact 32-bit signed minimum)
            if self._cur().kind == "INT" and self._cur().value == INT32_MAX + 1:
                num_tok = self._advance()
                return IntLit(op_tok.file, op_tok.line, op_tok.column, -num_tok.value)
            operand = self._parse_unary()
            return UnaryExpr(op_tok.file, op_tok.line, op_tok.column, "-", operand)
        return self._parse_primary()

    def _parse_primary(self) -> Expr:
        t = self._cur()
        if t.kind == "INT":
            self._advance()
            if t.value > INT32_MAX:
                self._error(t, f"Number out of range at line {t.line}: {t.raw}", "E_NUMBER_RANGE")
            return IntLit(t.file, t.line, t.column, t.value)

        if t.kind == "STRING":
            self._advance()
            return StrLit(t.file, t.line, t.column, t.value)

        if t.kind == "IDENT":
            self._advance()
            return IdentExpr(t.file, t.line, t.column, t.raw, t.norm)

        if t.kind == "LPAREN":
            lp = self._advance()
            inner = self._parse_expr()
            if self._cur().kind == "RPAREN":
                self._advance()
            else:
                self._error(self._cur(), f"')' expected at line {self._cur().line}", "E_RPAREN_EXPECTED")
            return ParenExpr(lp.file, lp.line, lp.column, inner)

        self._error(t, f"Invalid expression at line {t.line}", "E_INVALID_EXPR")
        if t.kind not in ("EOL", "EOF", "COMMA", "COLON", "RPAREN"):
            self._advance()
        return IntLit(t.file, t.line, t.column, 0)


def parse_tokens(tokens: list[Token], filename: str = "<script>") -> tuple[Program, list[Diagnostic]]:
    """Parse a token stream into a TMScript ``Program`` AST and diagnostics."""
    parser = Parser(tokens, filename=filename)
    program = parser.parse_program()
    return program, parser.diagnostics
