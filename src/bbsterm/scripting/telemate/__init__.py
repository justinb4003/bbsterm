"""Telemate TMScript (.SCR/.TMS) compiler, static checker, and cooperative runtime."""

from __future__ import annotations

from pathlib import Path

from ..base import TELEMATE_BINARY_MAGIC, CheckResult, Diagnostic
from .checker import check_program
from .lexer import decode_script_bytes, lex_source
from .parser import parse_tokens
from .runtime import TelemateRunner

__all__ = [
    "TelemateRunner",
    "check_telemate_script",
    "check_telemate_source",
]


def check_telemate_source(
    source: str,
    filename: str = "<script>",
    strict: bool = False,
    search_dirs: list[Path] | None = None,
) -> CheckResult:
    """Lex, parse, and statically validate Telemate TMScript source text."""
    tokens, lex_diags = lex_source(source, filename=filename, search_dirs=search_dirs)
    program, parse_diags = parse_tokens(tokens, filename=filename)
    check_diags = check_program(program, strict=strict)

    all_diags = [*lex_diags, *parse_diags, *check_diags]
    result = CheckResult(
        dialect="telemate",
        path=filename,
        diagnostics=all_diags,
        compiled=program if not any(d.severity == "error" for d in all_diags) else None,
    )
    return result


def check_telemate_script(
    path: str | Path,
    strict: bool = False,
    search_dirs: list[Path] | None = None,
) -> CheckResult:
    """Read, compile, and statically check a Telemate `.SCR`/`.TMS` script file."""
    p = Path(path)
    if not p.is_file():
        return CheckResult(
            dialect="telemate",
            path=str(p),
            diagnostics=[
                Diagnostic(
                    file=str(p),
                    line=1,
                    severity="error",
                    message=f"Script file not found: {p}",
                    code="FILE_NOT_FOUND",
                )
            ],
        )

    try:
        raw = p.read_bytes()
    except OSError as exc:
        return CheckResult(
            dialect="telemate",
            path=str(p),
            diagnostics=[
                Diagnostic(
                    file=str(p),
                    line=1,
                    severity="error",
                    message=f"Cannot read script file: {exc}",
                    code="FILE_READ_ERROR",
                )
            ],
        )

    if raw.startswith(TELEMATE_BINARY_MAGIC):
        return CheckResult(
            dialect="telemate",
            path=str(p),
            diagnostics=[
                Diagnostic(
                    file=str(p),
                    line=1,
                    severity="error",
                    message=(
                        "Compiled DOS Telemate bytecode (.TMS with 'TMScript 3.01' header) "
                        "cannot be executed directly; please supply the .SCR source file."
                    ),
                    code="COMPILED_TMS_BINARY",
                )
            ],
        )

    source = decode_script_bytes(raw)
    return check_telemate_source(
        source,
        filename=str(p),
        strict=strict,
        search_dirs=search_dirs,
    )
