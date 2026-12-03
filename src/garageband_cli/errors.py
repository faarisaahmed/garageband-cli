"""Error types shared across the package."""

from __future__ import annotations


class GBError(Exception):
    """A user-facing error. The CLI prints the message without a traceback."""

    def __init__(self, message: str, hint: str | None = None):
        super().__init__(message)
        self.message = message
        self.hint = hint


class SongError(GBError):
    """A problem in a song file, with its location."""

    def __init__(
        self,
        message: str,
        *,
        path: str | None = None,
        line: int | None = None,
        col: int | None = None,
        source: str | None = None,
        hint: str | None = None,
    ):
        super().__init__(message, hint)
        self.path = path
        self.line = line
        self.col = col
        self.source = source

    def location(self) -> str:
        parts = [self.path or "<song>"]
        if self.line is not None:
            parts.append(str(self.line))
            if self.col is not None:
                parts.append(str(self.col))
        return ":".join(parts)
