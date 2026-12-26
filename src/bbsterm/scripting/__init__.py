"""QModem and Telemate scripting support for bbsterm."""

from __future__ import annotations

from pathlib import Path

from .base import (
    CGA_TO_ANSI,
    TELEMATE_BINARY_MAGIC,
    CheckResult,
    Diagnostic,
    FakeScriptHost,
    ScriptHost,
    ScriptRunner,
    StreamMatcher,
    WaitRequest,
    cga_attr_to_sgr,
)
from .detect import (
    detect_script_dialect,
    detect_script_dialect_from_text,
    discover_scripts,
    get_scripts_dir,
    is_telemate_compiled_binary,
    resolve_script_path,
)

__all__ = [
    "CGA_TO_ANSI",
    "TELEMATE_BINARY_MAGIC",
    "CheckResult",
    "Diagnostic",
    "FakeScriptHost",
    "ScriptHost",
    "ScriptRunner",
    "StreamMatcher",
    "WaitRequest",
    "cga_attr_to_sgr",
    "check_script",
    "create_runner",
    "detect_script_dialect",
    "detect_script_dialect_from_text",
    "discover_scripts",
    "get_scripts_dir",
    "is_telemate_compiled_binary",
    "resolve_script_path",
]


def check_script(
    path: str | Path,
    dialect: str = "auto",
    strict: bool = False,
    search_dirs: list[Path] | None = None,
) -> CheckResult:
    """Parse and statically validate/compile a QModem or Telemate script."""
    p = Path(path)
    if not p.is_file():
        return CheckResult(
            dialect=dialect,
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

    resolved_dialect = detect_script_dialect(p, forced=dialect)
    if resolved_dialect == "telemate-binary":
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

    if resolved_dialect == "telemate":
        from .telemate import check_telemate_script

        return check_telemate_script(p, strict=strict, search_dirs=search_dirs)

    from .qmodem import check_qmodem_script

    return check_qmodem_script(p, strict=strict, search_dirs=search_dirs)


def create_runner(
    host: ScriptHost,
    path: str | Path,
    dialect: str = "auto",
    args: list[str] | None = None,
    search_dirs: list[Path] | None = None,
    strict: bool = False,
) -> tuple[ScriptRunner | None, CheckResult]:
    """Validate and instantiate a cooperative ScriptRunner for ``path``."""
    p = Path(path)
    if not p.is_file():
        res = CheckResult(
            dialect=dialect,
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
        return None, res

    resolved_dialect = detect_script_dialect(p, forced=dialect)
    if resolved_dialect == "telemate-binary":
        res = check_script(p, dialect=dialect, strict=strict, search_dirs=search_dirs)
        return None, res

    if resolved_dialect == "telemate":
        from .telemate import TelemateRunner, check_telemate_script

        res = check_telemate_script(p, strict=strict, search_dirs=search_dirs)
        if not res.ok:
            return None, res
        runner = TelemateRunner(host, p, search_dirs=search_dirs, strict=strict)
        return runner, res

    from .qmodem import QModemRunner, check_qmodem_script

    res = check_qmodem_script(p, strict=False, search_dirs=search_dirs)
    # QModem is dynamically interpreted (allows dynamic $var expansion),
    # so only hard file/read errors block launch; static errors are checked on --check-script.
    runner = QModemRunner(host, p, args=args, search_dirs=search_dirs)
    return runner, res
