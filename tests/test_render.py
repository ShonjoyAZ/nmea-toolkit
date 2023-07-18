"""Tests for nmea_toolkit.render: tables, ASCII charts and formatting."""

from __future__ import annotations

import unittest

from nmea_toolkit.render import (
    BAR_CHAR,
    SPARK_RAMP,
    Style,
    bar,
    bar_rows,
    format_bytes,
    format_duration,
    format_metres,
    histogram,
    resolve_width,
    rule,
    sparkline,
    summary_block,
    table,
    visible_width,
)


class StyleTests(unittest.TestCase):
    def test_colour_off_is_pure_text(self) -> None:
        style = Style(False)
        self.assertEqual(style.bold("x"), "x")
        self.assertEqual(style.good("x"), "x")

    def test_colour_on_wraps_in_ansi(self) -> None:
        style = Style(True)
        self.assertTrue(style.bold("x").startswith("\x1b[1m"))
        self.assertTrue(style.bold("x").endswith("\x1b[0m"))

    def test_paint_with_empty_code_is_a_no_op(self) -> None:
        self.assertEqual(Style(True).paint("", "x"), "x")


class VisibleWidthTests(unittest.TestCase):
    def test_plain_text(self) -> None:
        self.assertEqual(visible_width("abc"), 3)

    def test_ansi_sequences_are_ignored(self) -> None:
        self.assertEqual(visible_width("\x1b[32mabc\x1b[0m"), 3)

    def test_empty(self) -> None:
        self.assertEqual(visible_width(""), 0)


