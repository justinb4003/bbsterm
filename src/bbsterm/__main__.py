"""Allow running via `python -m bbsterm`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
