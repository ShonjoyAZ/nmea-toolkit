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


class RuleTests(unittest.TestCase):
    def test_length(self) -> None:
        self.assertEqual(rule(5), "-----")
        self.assertEqual(rule(3, "="), "===")

    def test_negative_is_empty(self) -> None:
        self.assertEqual(rule(-2), "")


class TableTests(unittest.TestCase):
    def test_alignment_and_separator(self) -> None:
        rendered = table(["name", "n"], [["a", "1"], ["bbb", "22"]])
        lines = rendered.splitlines()
        self.assertEqual(lines[0], "name   n")
        self.assertEqual(lines[1], "--------")  # separator spans the header row
        self.assertTrue(lines[2].startswith("a"))
        self.assertTrue(lines[2].endswith("1"))

    def test_numeric_columns_are_right_aligned(self) -> None:
        rendered = table(["label", "value"], [["x", "7"], ["y", "100"]])
        self.assertIn("  100", rendered)
        self.assertIn("    7", rendered)

    def test_custom_alignment(self) -> None:
        rendered = table(["l", "r"], [["x", "y"]], align=["<", "<"])
        self.assertIn("x  y", rendered)

    def test_indent_is_applied(self) -> None:
        rendered = table(["a"], [["1"]], indent="  ")
        self.assertTrue(all(line.startswith("  ") for line in rendered.splitlines()))

    def test_narrow_width_drops_columns(self) -> None:
        rendered = table(["first", "second", "third"], [["aaaa", "bbbb", "cccc"]], max_width=12)
        self.assertIn("first", rendered)
        self.assertNotIn("third", rendered)
        self.assertLessEqual(max(len(line) for line in rendered.splitlines()), 20)

    def test_empty_headers(self) -> None:
        self.assertEqual(table([], []), "")

    def test_no_rows_still_prints_header_and_rule(self) -> None:
        rendered = table(["a", "b"], []).splitlines()
        self.assertEqual(len(rendered), 2)

    def test_ansi_cells_do_not_break_the_layout(self) -> None:
        rendered = table(["state"], [[Style(True).bad("bad checksum")]])
        self.assertEqual(len(rendered.splitlines()), 3)


class SummaryBlockTests(unittest.TestCase):
    def test_title_and_rows(self) -> None:
        rendered = summary_block("Log", [("Lines", "102"), ("Bad checksums", "0")])
        lines = rendered.splitlines()
        self.assertEqual(lines[0], "Log")
        self.assertEqual(lines[1], "-" * 15)  # widest label plus two spaces
        self.assertIn("Lines", lines[2])
        self.assertTrue(lines[2].endswith("102"))

    def test_labels_are_aligned(self) -> None:
        rendered = summary_block("T", [("a", "1"), ("bbbb", "2")]).splitlines()
        self.assertTrue(rendered[2].startswith("a   "))
        self.assertTrue(rendered[3].startswith("bbbb"))

    def test_indent_and_separator(self) -> None:
        rendered = summary_block("T", [("a", "1")], indent="  ", separator="=")
        self.assertTrue(rendered.splitlines()[1].startswith("  ="))

    def test_empty_rows_prints_title_only(self) -> None:
        self.assertEqual(summary_block("T", []), "T")


class BarTests(unittest.TestCase):
    def test_proportional_length(self) -> None:
        self.assertEqual(bar(5, 10, width=10), BAR_CHAR * 5)
        self.assertEqual(bar(10, 10, width=10), BAR_CHAR * 10)

    def test_zero_and_negative(self) -> None:
        self.assertEqual(bar(0, 10, width=10), "")
        self.assertEqual(bar(-1, 10, width=10), "")

    def test_zero_maximum(self) -> None:
        self.assertEqual(bar(5, 0, width=10), "")

    def test_never_exceeds_width(self) -> None:
        self.assertEqual(len(bar(1000, 10, width=7)), 7)

    def test_alternate_character(self) -> None:
        self.assertEqual(bar(2, 4, width=4, char="="), "==")


class BarRowsTests(unittest.TestCase):
    def test_rows_align_labels(self) -> None:
        rendered = bar_rows([("GPS", 10, "10"), ("GLONASS", 5, "5")])
        lines = rendered.splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("GPS      "))
        self.assertIn("GLONASS", lines[1])

    def test_annotation_is_kept(self) -> None:
        self.assertIn("42%", bar_rows([("a", 1, "42%")]))

    def test_empty(self) -> None:
        self.assertEqual(bar_rows([]), "")


class SparklineTests(unittest.TestCase):
    def test_ramp_matches_a_monotonic_series(self) -> None:
        self.assertEqual(sparkline([0, 1, 2, 3]), " -*@")

    def test_flat_series_draws_a_level_line(self) -> None:
        self.assertEqual(sparkline([5, 5, 5]), SPARK_RAMP[4] * 3)

    def test_missing_values_become_blanks(self) -> None:
        # A single known value is a flat series, so it draws the level character.
        self.assertEqual(sparkline([None, 1]), " " + SPARK_RAMP[4])

    def test_all_missing(self) -> None:
        self.assertEqual(sparkline([None, None]), "  ")

    def test_empty(self) -> None:
        self.assertEqual(sparkline([]), "")

    def test_width_resamples(self) -> None:
        self.assertEqual(len(sparkline([1, 2, 3, 4, 5, 6, 7, 8], width=4)), 4)

    def test_width_larger_than_series_is_ignored(self) -> None:
        self.assertEqual(len(sparkline([1, 2, 3], width=9)), 3)


class HistogramTests(unittest.TestCase):
    def test_bins_and_counts(self) -> None:
        rendered = histogram([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], bins=5, width=10)
        lines = rendered.splitlines()
        self.assertEqual(len(lines), 5)
        self.assertTrue(lines[-1].rstrip().endswith("2"))

    def test_constant_series(self) -> None:
        lines = histogram([3, 3, 3], bins=2).splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].rstrip().endswith("3"))

    def test_empty(self) -> None:
        self.assertEqual(histogram([], bins=4), "")
        self.assertEqual(histogram([1, 2], bins=0), "")

    def test_labels_can_carry_decimals(self) -> None:
        rendered = histogram([0.1, 0.2, 0.3], bins=2, digits=1)
        self.assertIn("0.1-0.2", rendered)


class FormatTests(unittest.TestCase):
    def test_durations(self) -> None:
        self.assertEqual(format_duration(None), "-")
        self.assertEqual(format_duration(0.0), "0.0 s")
        self.assertEqual(format_duration(12.34), "12.3 s")
        self.assertEqual(format_duration(65), "1 m 05 s")
        self.assertEqual(format_duration(3900), "1 h 05 m")
        self.assertEqual(format_duration(-1.5), "-1.5 s")

    def test_metres(self) -> None:
        self.assertEqual(format_metres(None), "-")
        self.assertEqual(format_metres(16.75, digits=2), "16.75 m")
        self.assertEqual(format_metres(1234.0), "1.23 km")

    def test_bytes(self) -> None:
        self.assertEqual(format_bytes(512), "512 B")
        self.assertEqual(format_bytes(2048), "2.0 KiB")
        self.assertEqual(format_bytes(5 * 1024 * 1024), "5.0 MiB")

    def test_resolve_width(self) -> None:
        self.assertEqual(resolve_width(42), 42)
        self.assertGreater(resolve_width(None, fallback=90), 0)
        self.assertEqual(resolve_width(0, fallback=77), 77)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
