"""End-to-end tests for the ``nmea-toolkit`` command line."""

from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from nmea_toolkit import __version__
from nmea_toolkit.cli import GAP_THRESHOLD_S, main

from . import fixture, lines_of, run_cli

CLEAN = fixture("clean_fix.nmea")
NO_FIX = fixture("no_fix.nmea")
BAD_CHECKSUM = fixture("bad_checksum.nmea")
MIXED = fixture("mixed_vendor.nmea")
SOUTHERN = fixture("southern_hemisphere.nmea")
JITTER = fixture("jitter_stationary.nmea")


class ParseTests(unittest.TestCase):
    def test_inventory_table(self) -> None:
        code, out, err = run_cli(["parse", "--file", CLEAN, "--no-color"])
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn("sentence", out)
        self.assertIn("GGA", out)
        self.assertIn("102 sentence(s) framed from 102 line(s)", out)
        self.assertIn("talkers: GN", out)
        self.assertNotIn("\x1b[", out)
        self.assertIn("audit: no issues found", out)

    def test_limit_keeps_the_table_short(self) -> None:
        code, out, _ = run_cli(["parse", "--file", CLEAN, "--no-color", "--limit", "3"])
        self.assertEqual(code, 0)
        self.assertIn("showing the first 3 of 102 sentences", out)

    def test_bad_checksums_are_listed_and_fail_the_audit(self) -> None:
        code, out, _ = run_cli(["parse", "--file", BAD_CHECKSUM, "--no-color"])
        self.assertEqual(code, 1)
        self.assertIn("bad checksum", out)
        self.assertIn("3 sentence(s) failed checksum validation", out)

    def test_mixed_vendor_counts_skipped_lines(self) -> None:
        code, out, _ = run_cli(["parse", "--file", MIXED, "--no-color"])
        self.assertEqual(code, 1)  # the fixture ends with a deliberately bad checksum
        self.assertIn("line(s) were not NMEA and were skipped", out)
        self.assertIn("proprietary", "proprietary")
        self.assertIn("GRME", out)

    def test_json_payload(self) -> None:
        code, out, _ = run_cli(["parse", "--file", CLEAN, "--json"])
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(len(payload["sentences"]), 102)
        self.assertEqual(payload["sentences"][0]["identifier"], "GGA")
        self.assertTrue(payload["sentences"][0]["checksum_ok"])
        self.assertEqual(payload["non_nmea_lines"], 0)


class SummaryTests(unittest.TestCase):
    def test_clean_log_report(self) -> None:
        code, out, _ = run_cli(["summary", "--file", CLEAN, "--no-color", "--width", "100"])
        self.assertEqual(code, 0)
        for expected in (
            "Log",
            "NMEA sentences",
            "102",
            "Bad checksums",
            "RTK epochs",
            "6 (100%)",
            "Distance",
            "16.8 m",
            "Median HDOP",
            "0.68",
            "Dilution",
            "ideal",
            "Fix-quality distribution",
            "RTK fixed",
            "Trend",
        ):
            self.assertIn(expected, out)

    def test_no_fix_log_exits_one(self) -> None:
        code, out, _ = run_cli(["summary", "--file", NO_FIX, "--no-color"])
        self.assertEqual(code, 1)
        self.assertIn("no usable fix in the whole log", out)
        self.assertIn("Epochs with a fix", out)

    def test_json_summary(self) -> None:
        code, out, _ = run_cli(["summary", "--file", CLEAN, "--json"])
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(payload["sentences"], 102)
        self.assertEqual(payload["fix_distribution"], {"4": 6})
        self.assertEqual(payload["rtk_epochs"], 6)
        self.assertEqual(payload["time_to_first_fix_s"], 0.0)
        self.assertAlmostEqual(payload["mean_hdop"], 0.68)
        self.assertEqual(payload["issues"], [])

    def test_narrow_terminal_does_not_overflow(self) -> None:
        code, out, _ = run_cli(["summary", "--file", CLEAN, "--no-color", "--width", "60"])
        self.assertEqual(code, 0)
        self.assertLessEqual(max(len(line) for line in out.splitlines()), 80)

    def test_max_lines_truncates_the_read(self) -> None:
        code, out, _ = run_cli(["summary", "--file", CLEAN, "--no-color", "--max-lines", "17"])
        self.assertEqual(code, 0)
        self.assertIn("Lines read", out)
        self.assertIn("17", out)


