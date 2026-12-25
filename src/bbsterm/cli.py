"""Command-line entry point for bbsterm (`bbs` / `bbsterm`)."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from . import __version__
from .bookmarks import load_bookmarks, save_bookmarks
from .client import connect_bbs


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
        description="Terminal-native BBS Telnet client (CP437 + IBM VGA ANSI-BBS).",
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
    parser.add_argument(
        "--list",
        action="store_true",
        help="List saved bookmarks",
    )
    parser.add_argument(
        "--add",
        nargs="+",
        metavar="ARG",
        help="Save a bookmark: --add NAME HOST [PORT]",
    )
    parser.add_argument(
        "--remove",
        metavar="NAME",
        help="Remove a saved bookmark",
    )
    parser.add_argument(
        "--default",
        metavar="NAME",
        help="Set the default bookmark",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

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
        bookmarks[name] = {
            "host": host,
            "port": port,
            "encoding": "utf8" if args.utf8 else "cp437",
        }
        if not cfg.get("default"):
            cfg["default"] = name
        save_bookmarks(cfg)
        print(f"Saved bookmark '{name}' -> {host}:{port}")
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
            print(f"  {name}: {entry['host']}:{entry.get('port', 23)} [{enc}]{mark}")
        return 0

    cp437_mode = not args.utf8

    if args.target is None:
        default_name = cfg.get("default")
        if default_name and default_name in bookmarks:
            entry = bookmarks[default_name]
            host = entry["host"]
            port = entry.get("port", 23)
            if not args.utf8 and entry.get("encoding") == "utf8":
                cp437_mode = False
        else:
            parser.error("No target specified and no default bookmark configured.")
    elif args.target in bookmarks and args.port is None:
        entry = bookmarks[args.target]
        host = entry["host"]
        port = entry.get("port", 23)
        if not args.utf8 and entry.get("encoding") == "utf8":
            cp437_mode = False
    else:
        host = args.target
        port = args.port if args.port is not None else 23
        if ":" in host and args.port is None:
            h, p = host.rsplit(":", 1)
            if p.isdigit():
                host, port = h, int(p)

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
    )
