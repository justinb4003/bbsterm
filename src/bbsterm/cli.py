"""Command-line entry point for bbsterm (`bbs` / `bbsterm`)."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path
import sys

from . import __version__
from .bookmarks import load_bookmarks, save_bookmarks
from .client import connect_bbs
from .scripting import (
    check_script,
    discover_scripts,
    get_scripts_dir,
    resolve_script_path,
)


def parse_size(s: str) -> tuple[int, int]:
    parts = s.lower().split("x")
    if len(parts) != 2:
        raise argparse.ArgumentTypeError("size must be WxH (e.g. 80x25)")
    w, h = int(parts[0]), int(parts[1])
    if w <= 0 or h <= 0 or w > 65535 or h > 65535:
        raise argparse.ArgumentTypeError("size out of range")
    return w, h


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bbs",
        description=(
            "Terminal-native BBS Telnet client (CP437 + IBM VGA ANSI-BBS) "
            "with QModem and Telemate scripting support."
        ),
    )
    parser.add_argument(
        "target",
        nargs="?",
        help="Bookmark name, hostname, or host:port (defaults to default bookmark)",
    )
    parser.add_argument(
        "port",
        nargs="?",
        type=int,
        help="Port number (default: 23, or bookmark port)",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    parser.add_argument(
        "--utf8",
        action="store_true",
        help="Use UTF-8 instead of CP437 translation",
    )
    parser.add_argument(
        "--no-vga",
        action="store_true",
        help="Use host terminal's own ANSI color theme instead of IBM VGA RGB palette",
    )
    parser.add_argument(
        "--ice",
        action="store_true",
        help="Enable iCE colors (SGR 5 = bright background instead of blink)",
    )
    parser.add_argument(
        "--no-bs-fix",
        action="store_true",
        help="Do not remap Backspace (0x7F -> 0x08)",
    )
    parser.add_argument(
        "--raw",
        action="store_true",
        help="Raw TCP mode (disable Telnet IAC negotiation)",
    )
    parser.add_argument(
        "--size",
        type=parse_size,
        default=None,
        help="Override NAWS terminal size, e.g. 80x25",
    )
    parser.add_argument(
        "--log",
        default=None,
        help="Capture raw session output to a file",
    )

    # Scripting & compiler/checker flags
    script_group = parser.add_argument_group("scripting (QModem & Telemate)")
    script_group.add_argument(
        "-s",
        "--script",
        metavar="FILE",
        default=None,
        help="Run a QModem or Telemate script on connect (or standalone if no target)",
    )
    script_group.add_argument(
        "--no-script",
        action="store_true",
        help="Do not auto-run a bookmark's linked script",
    )
    script_group.add_argument(
        "--script-lang",
        choices=("auto", "qmodem", "telemate"),
        default="auto",
        help="Force script language instead of auto-detecting (default: auto)",
    )
    script_group.add_argument(
        "--script-arg",
        action="append",
        default=[],
        metavar="ARG",
        help="Positional script argument for QModem $0-$9 (may be repeated)",
    )
    script_group.add_argument(
        "--script-dir",
        metavar="DIR",
        default=None,
        help="Directory searched for scripts and #include files (default: ~/.config/bbs/scripts)",
    )
    script_group.add_argument(
        "--script-password",
        metavar="SECRET",
        default=None,
        help="Password exposed to $PASSWORD (QModem) / ^& and QUERY Password (Telemate)",
    )
    script_group.add_argument(
        "--check-script",
        "--compile",
        dest="check_script",
        metavar="FILE",
        default=None,
        help="Compile / statically check a QModem or Telemate script and exit",
    )
    script_group.add_argument(
        "--strict",
        action="store_true",
        help="Strict checking (Telemate TMS /d undeclared vars; QModem warnings as errors)",
    )
    script_group.add_argument(
        "--list-scripts",
        action="store_true",
        help="List discovered scripts in the script directory and current directory",
    )
    script_group.add_argument(
        "--allow-shell",
        action="store_true",
        help="Allow scripts to execute local shell commands via DOS/BIGDOS (disabled by default)",
    )
    script_group.add_argument(
        "--no-alt-keys",
        action="store_true",
        help="Do not intercept Alt-F / Alt-S script hotkeys (use Ctrl-] then s instead)",
    )

    # Bookmark flags
    bm_group = parser.add_argument_group("bookmarks")
    bm_group.add_argument(
        "--list",
        action="store_true",
        help="List saved bookmarks",
    )
    bm_group.add_argument(
        "--add",
        nargs="+",
        metavar="ARG",
        help="Save a bookmark: --add NAME HOST [PORT] (combine with --script to link a script)",
    )
    bm_group.add_argument(
        "--remove",
        metavar="NAME",
        help="Remove a saved bookmark",
    )
    bm_group.add_argument(
        "--default",
        metavar="NAME",
        help="Set the default bookmark",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    script_dir = get_scripts_dir(args.script_dir)

    # Static compiler / checker mode
    if args.check_script:
        resolved = resolve_script_path(args.check_script, [script_dir])
        target_path = resolved if resolved is not None else Path(args.check_script)
        result = check_script(
            target_path,
            dialect=args.script_lang,
            strict=args.strict,
            search_dirs=[script_dir, target_path.parent],
        )
        for diag in result.diagnostics:
            stream = sys.stderr if diag.severity == "error" else sys.stdout
            print(diag.format(), file=stream)
        if result.ok:
            warn_note = f" ({len(result.warnings)} warning(s))" if result.warnings else ""
            print(f"OK [{result.dialect}]: {target_path} — no error found{warn_note}.")
            return 0
        print(
            f"FAILED [{result.dialect}]: {len(result.errors)} error(s), "
            f"{len(result.warnings)} warning(s).",
            file=sys.stderr,
        )
        return 1

    if args.list_scripts:
        scripts = discover_scripts(script_dir, include_cwd=True)
        if not scripts:
            print(f"No scripts found in {script_dir} or current directory.")
            return 0
        print(f"Scripts (script dir: {script_dir}):")
        for path, dialect in scripts:
            print(f"  {path.name} [{dialect}] -> {path}")
        return 0

    cfg = load_bookmarks()
    bookmarks: dict = cfg.setdefault("bookmarks", {})

    if args.add:
        if len(args.add) not in (2, 3):
            parser.error("--add expects: NAME HOST [PORT]")
        name, host = args.add[0], args.add[1]
        port = int(args.add[2]) if len(args.add) == 3 else 23
        if ":" in host and len(args.add) == 2:
            h, p = host.rsplit(":", 1)
            host, port = h, int(p)
        entry: dict = {
            "host": host,
            "port": port,
            "encoding": "utf8" if args.utf8 else "cp437",
        }
        if args.script:
            entry["script"] = args.script
        bookmarks[name] = entry
        if not cfg.get("default"):
            cfg["default"] = name
        save_bookmarks(cfg)
        extra = f" (script: {args.script})" if args.script else ""
        print(f"Saved bookmark '{name}' -> {host}:{port}{extra}")
        return 0

    if args.remove:
        if args.remove not in bookmarks:
            parser.error(f"Bookmark '{args.remove}' not found.")
        del bookmarks[args.remove]
        if cfg.get("default") == args.remove:
            cfg["default"] = next(iter(bookmarks), None)
        save_bookmarks(cfg)
        print(f"Removed bookmark '{args.remove}'")
        return 0

    if args.default:
        if args.default not in bookmarks:
            parser.error(f"Bookmark '{args.default}' not found.")
        cfg["default"] = args.default
        save_bookmarks(cfg)
        print(f"Default bookmark set to '{args.default}'")
        return 0

    if args.list:
        default_name = cfg.get("default")
        if not bookmarks:
            print("No bookmarks saved.")
            return 0
        for name, entry in bookmarks.items():
            mark = " (default)" if name == default_name else ""
            enc = entry.get("encoding", "cp437")
            scr = f" script={entry['script']}" if entry.get("script") else ""
            print(f"  {name}: {entry['host']}:{entry.get('port', 23)} [{enc}]{scr}{mark}")
        return 0

    cp437_mode = not args.utf8
    bookmark_meta: dict | None = None
    linked_script: str | None = None
    host: str | None = None
    port: int = 23

    if args.target is None:
        default_name = cfg.get("default")
        if default_name and default_name in bookmarks:
            entry = bookmarks[default_name]
            host = entry["host"]
            port = entry.get("port", 23)
            if not args.utf8 and entry.get("encoding") == "utf8":
                cp437_mode = False
            idx = list(bookmarks.keys()).index(default_name) + 1
            bookmark_meta = {
                "board": default_name,
                "password": entry.get("password"),
                "memo": entry.get("memo", ""),
                "script": entry.get("script", ""),
                "entry_index": idx,
            }
            linked_script = entry.get("script")
        elif args.script:
            # Allow standalone offline launch when a script (e.g. using DIAL) is supplied
            host = None
        else:
            parser.error("No target specified and no default bookmark configured.")
    elif args.target in bookmarks and args.port is None:
        entry = bookmarks[args.target]
        host = entry["host"]
        port = entry.get("port", 23)
        if not args.utf8 and entry.get("encoding") == "utf8":
            cp437_mode = False
        idx = list(bookmarks.keys()).index(args.target) + 1
        bookmark_meta = {
            "board": args.target,
            "password": entry.get("password"),
            "memo": entry.get("memo", ""),
            "script": entry.get("script", ""),
            "entry_index": idx,
        }
        linked_script = entry.get("script")
    else:
        host = args.target
        port = args.port if args.port is not None else 23
        if ":" in host and args.port is None:
            h, p = host.rsplit(":", 1)
            if p.isdigit():
                host, port = h, int(p)

    # Resolve script to run on connect
    effective_script: Path | None = None
    requested_script = args.script or (None if args.no_script else linked_script)
    if requested_script:
        resolved = resolve_script_path(requested_script, [script_dir])
        if resolved is None:
            parser.error(f"Script file not found: {requested_script}")
        effective_script = resolved

    return connect_bbs(
        host=host,
        port=port,
        cp437_mode=cp437_mode,
        vga_colors=not args.no_vga,
        ice_colors=args.ice,
        bs_fix=not args.no_bs_fix,
        raw_tcp=args.raw,
        size_override=args.size,
        log_path=args.log,
        script_path=effective_script,
        script_dialect=args.script_lang,
        script_args=args.script_arg,
        script_dir=script_dir,
        script_password=args.script_password,
        allow_shell=args.allow_shell,
        alt_keys=not args.no_alt_keys,
        bookmark_meta=bookmark_meta,
    )
