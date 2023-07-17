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


def table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    *,
    align: Sequence[str] | None = None,
    indent: str = "",
    max_width: int | None = None,
) -> str:
    """Render an aligned text table.

    ``align`` holds ``"<"`` or ``">"`` per column; the default is left for the
    first column and right for the rest, which is what makes a numeric table
    readable.  Columns are dropped from the right when ``max_width`` would be
    exceeded, so a wide report degrades instead of wrapping.
    """
    if not headers:
        return ""
    widths = [visible_width(header) for header in headers]
    body = [[str(cell) for cell in row] for row in rows]
    for row in body:
        for index, cell in enumerate(row[: len(widths)]):
            widths[index] = max(widths[index], visible_width(cell))
    aligns = list(align or ["<"] + [">"] * (len(widths) - 1))
    while len(aligns) < len(widths):
        aligns.append(">")

    def line(cells: Sequence[str]) -> str:
        parts = [
            cell.ljust(widths[index]) if aligns[index] == "<" else cell.rjust(widths[index])
            for index, cell in enumerate(cells[: len(widths)])
        ]
        return indent + "  ".join(parts).rstrip()

    keep = len(widths)
    if max_width is not None:
        while keep > 1:
            total = sum(widths[:keep]) + 2 * (keep - 1) + len(indent)
            if total <= max_width:
                break
            keep -= 1
    headers_out = line([str(header) for header in headers[:keep]])
    lines = [headers_out, indent + rule(visible_width(headers_out) - len(indent))]
    for row in body:
        lines.append(line(row[:keep]))
    return "\n".join(lines)


def summary_block(
    title: str,
    rows: Sequence[tuple[str, str]],
    *,
    indent: str = "",
    separator: str = "-",
) -> str:
    """A titled block of ``label: value`` pairs, labels aligned."""
    if not rows:
        return f"{indent}{title}"
    key_width = max(visible_width(str(key)) for key, _ in rows)
    lines = [f"{indent}{title}", indent + separator * max(len(title), key_width + 2)]
    for key, value in rows:
        lines.append(f"{indent}{str(key).ljust(key_width)}  {value}")
    return "\n".join(lines)


def bar(value: float, maximum: float, width: int = 30, char: str = BAR_CHAR) -> str:
    """A proportional bar of at most ``width`` characters.

    >>> bar(5, 10, width=10)
    '#####'
    >>> bar(0, 10, width=10)
    ''
    """
    if maximum <= 0 or value <= 0 or width <= 0:
        return ""
    filled = int(round(value / maximum * width))
    return char * max(0, min(width, filled))


def bar_rows(
    rows: Sequence[tuple[str, float, str]],
    *,
    width: int = 30,
    label_width: int | None = None,
    indent: str = "",
) -> str:
    """Bars with a left label and a right annotation.

    Each row is ``(label, value, annotation)``; the longest value sets the scale.
    """
    if not rows:
        return ""
    keys = max((visible_width(str(label)) for label, _, _ in rows), default=0)
    if label_width is not None:
        keys = label_width
    maximum = max((value for _, value, _ in rows), default=0.0)
    lines: list[str] = []
    for label, value, annotation in rows:
        lines.append(
            f"{indent}{str(label).ljust(keys)}  {bar(value, maximum, width).ljust(width)}  {annotation}"
        )
    return "\n".join(lines)


def sparkline(values: Sequence[float | None], *, width: int | None = None) -> str:
    """A one-line ASCII sparkline; ``None`` values become the blank level.

    >>> sparkline([0, 1, 2, 3])
    ' -*@'
    >>> sparkline([5, 5, 5])
    '==='
    """
    if not values:
        return ""
    series = list(values)
    if width is not None and width > 0 and len(series) > width:
        series = _resample(series, width)
    known = [value for value in series if value is not None]
    if not known:
        return " " * len(series)
    low, high = min(known), max(known)
    span = high - low
    top = len(SPARK_RAMP) - 1
    chars: list[str] = []
    for value in series:
        if value is None:
            chars.append(" ")
            continue
        if span <= 0:
            # A flat series is a fact worth seeing: draw a level line, not blanks.
            chars.append(SPARK_RAMP[top // 2])
            continue
        level = int(round((value - low) / span * top))
        chars.append(SPARK_RAMP[max(0, min(top, level))])
    return "".join(chars)


def _resample(values: Sequence[float | None], width: int) -> list[float | None]:
    """Reduce ``values`` to ``width`` samples by averaging each bucket."""
    if width >= len(values):
        return list(values)
    buckets: list[float | None] = []
    step = len(values) / width
    for index in range(width):
        start = int(index * step)
        end = max(start + 1, int((index + 1) * step))
        window = [value for value in values[start:end] if value is not None]
        buckets.append(sum(window) / len(window) if window else None)
    return buckets


def histogram(
    values: Sequence[float],
    *,
    bins: int = 10,
    width: int = 30,
    char: str = BAR_CHAR,
    digits: int = 0,
) -> str:
    """A vertical-count ASCII histogram of ``values``.

    Each line is ``lower-upper  bar  count``; the bars scale to the fullest bin.
    """
    if not values or bins <= 0:
        return ""
    low = min(values)
    high = max(values)
    if high == low:
        high = low + 1.0
    span = (high - low) / bins
    counts = [0] * bins
    for value in values:
        index = min(bins - 1, int((value - low) / span))
        counts[index] += 1
    peak = max(counts)
    lines: list[str] = []
    for index, count in enumerate(counts):
        lower = low + index * span
        upper = lower + span
        label = f"{lower:.{digits}f}-{upper:.{digits}f}"
        lines.append(f"{label}  {bar(count, peak, width, char).ljust(width)}  {count}")
    return "\n".join(lines)


def format_duration(seconds: float | None) -> str:
    """Human duration: ``0.5 s``, ``12.3 s``, ``2 m 05 s``, ``1 h 04 m``."""
    if seconds is None:
        return "-"
    if seconds < 0:
        return f"-{format_duration(-seconds)}"
    if seconds < 60:
        return f"{seconds:.1f} s"
    if seconds < 3600:
        minutes, rest = divmod(int(round(seconds)), 60)
        return f"{minutes} m {rest:02d} s"
    hours, rest = divmod(int(round(seconds)), 3600)
    minutes = rest // 60
    return f"{hours} h {minutes:02d} m"


def format_metres(value: float | None, *, digits: int = 1) -> str:
    """Distance in metres, switching to kilometres above 1 km."""
    if value is None:
        return "-"
    if abs(value) >= 1000.0:
        return f"{value / 1000.0:.2f} km"
    return f"{value:.{digits}f} m"


def format_bytes(value: int) -> str:
    """Byte count with a unit suffix."""
    size = float(value)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if size < 1024.0 or unit == "GiB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} GiB"


def resolve_width(requested: int | None, *, fallback: int = 100) -> int:
    """Terminal width to render at: the flag, else the terminal, else ``fallback``."""
    if requested and requested > 0:
        return requested
    try:
        return shutil.get_terminal_size((fallback, 24)).columns
    except OSError:  # pragma: no cover - only when stdout is closed
        return fallback
