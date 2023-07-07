"""Terminal output: aligned tables, ASCII charts and summary blocks.

Every renderer here takes plain numbers and strings - no dataclasses from the
other modules leak in - so the same functions serve a table of sentences, a
table of fix-quality buckets and a table of gaps.  Output is pure ASCII apart
from the sparkline ramp, which uses printable ASCII too, so a report survives a
redirect, a `less` pipe and a pasted email.

Two width rules keep reports readable on an 80-column terminal:

* a table shrinks by dropping trailing columns when the terminal is narrow, and
  never wraps a cell;
* every chart scales to the width it is given, so the same data reads correctly
  at 40 or 160 columns.
"""

from __future__ import annotations

import shutil
from collections.abc import Sequence

__all__ = [
    "BAR_CHAR",
    "SPARK_RAMP",
    "Style",
    "bar",
    "bar_rows",
    "format_bytes",
    "format_duration",
    "format_metres",
    "histogram",
    "rule",
    "sparkline",
    "summary_block",
    "table",
    "visible_width",
]

#: Sparkline levels, lowest first.  Ten printable ASCII steps.
SPARK_RAMP = " .:-=+*#%@"

#: Character used for bar charts.
BAR_CHAR = "#"

RESET = "\x1b[0m"


class Style:
    """Minimal ANSI helper; ``Style(False)`` produces pure text."""

    def __init__(self, enabled: bool = False) -> None:
        self.enabled = enabled

    def paint(self, code: str, text: str) -> str:
        """Wrap ``text`` in ANSI ``code`` when colour is on."""
        return f"\x1b[{code}m{text}{RESET}" if self.enabled and code else text

    def bold(self, text: str) -> str:
        """Bold text."""
        return self.paint("1", text)

    def dim(self, text: str) -> str:
        """Dim text."""
        return self.paint("2", text)

    def good(self, text: str) -> str:
        """Green text."""
        return self.paint("32", text)

    def warn(self, text: str) -> str:
        """Yellow text."""
        return self.paint("33", text)

    def bad(self, text: str) -> str:
        """Red text."""
        return self.paint("31", text)


def visible_width(text: str) -> int:
    """Length of ``text`` ignoring ANSI escape sequences."""
    width = 0
    index = 0
    while index < len(text):
        if text[index] == "\x1b":
            while index < len(text) and text[index] != "m":
                index += 1
            index += 1
            continue
        width += 1
        index += 1
    return width


def rule(width: int, char: str = "-") -> str:
    """A horizontal rule of ``width`` characters."""
    return char * max(0, width)


