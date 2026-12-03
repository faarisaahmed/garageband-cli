"""Terminal output helpers: colour, tables and messages."""

from __future__ import annotations

import os
import sys

_CODES = {"bold": "1", "dim": "2", "red": "31", "green": "32", "yellow": "33", "blue": "34",
          "magenta": "35", "cyan": "36"}

_force: bool | None = None


def set_color(enabled: bool | None) -> None:
    """Force colour on or off (None = decide from the terminal)."""
    global _force
    _force = enabled


def _use_color(stream) -> bool:
    if _force is not None:
        return _force
    if os.environ.get("NO_COLOR"):
        return False
    return hasattr(stream, "isatty") and stream.isatty()


def style(text: str, *names: str, stream=None) -> str:
    stream = stream or sys.stdout
    if not names or not _use_color(stream):
        return text
    codes = ";".join(_CODES[n] for n in names)
    return f"\033[{codes}m{text}\033[0m"


def out(text: str = "") -> None:
    print(text)


def info(text: str = "") -> None:
    """Progress and status messages go to stderr so stdout stays pipeable."""
    print(text, file=sys.stderr)


def ok(text: str) -> None:
    info(f"{style('✓', 'green', stream=sys.stderr)} {text}")


def warn(text: str) -> None:
    info(f"{style('warning:', 'yellow', 'bold', stream=sys.stderr)} {text}")


def error(text: str, hint: str | None = None) -> None:
    info(f"{style('error:', 'red', 'bold', stream=sys.stderr)} {text}")
    if hint:
        info(f"{style(' hint:', 'cyan', stream=sys.stderr)} {hint}")


def table(headers: list[str], rows: list[list[str]], right: tuple[int, ...] = ()) -> str:
    """Format a plain-text table. ``right`` lists column indexes to right-align."""
    if not rows:
        return ""
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))

    def fmt(cells: list[str], header: bool = False) -> str:
        parts = []
        for i, cell in enumerate(cells):
            padded = cell.rjust(widths[i]) if i in right else cell.ljust(widths[i])
            parts.append(style(padded, "bold") if header else padded)
        return "  ".join(parts).rstrip()

    lines = [fmt(headers, header=True)]
    lines.extend(fmt(row) for row in rows)
    return "\n".join(lines)


def duration(seconds: float) -> str:
    minutes, secs = divmod(int(round(seconds)), 60)
    return f"{minutes}:{secs:02d}"
