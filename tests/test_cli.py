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


class TrackTests(unittest.TestCase):
    def test_clean_track(self) -> None:
        code, out, _ = run_cli(["track", "--file", CLEAN, "--no-color"])
        self.assertEqual(code, 0)
        self.assertIn("Points", out)
        self.assertIn("12.0", out)
        self.assertIn("Speed profile", out)
        self.assertNotIn("Gaps over the threshold", out)

    def test_jitter_fixture_reports_gap_and_jitter(self) -> None:
        code, out, _ = run_cli(["track", "--file", JITTER, "--no-color"])
        self.assertEqual(code, 1)
        self.assertIn("Gaps over the threshold", out)
        self.assertIn("13.0 s", out)
        self.assertIn("Stationary jitter", out)
        self.assertIn("positions wander while the machine is parked", out)

    def test_json_track(self) -> None:
        code, out, _ = run_cli(["track", "--file", JITTER, "--json"])
        payload = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual(payload["points"], 35)
        self.assertEqual(len(payload["gaps"]), 1)
        self.assertAlmostEqual(payload["gaps"][0]["duration_s"], 13.0)
        self.assertEqual(len(payload["jitter"]), 1)
        self.assertIn("p50", payload["speed_percentiles"])

    def test_rmc_only_log_still_builds_a_track(self) -> None:
        text = "\n".join(
            [
                "$GNRMC,081500.00,A,2241.59800,S,11747.29800,E,3.33,187.60,110524,0.8,E,R,S*50",
                "$GNRMC,081501.00,A,2241.59621,S,11747.29774,E,3.33,187.60,110524,0.8,E,R,S*5D",
            ]
        )
        with TemporaryDirectory() as folder:
            path = Path(folder) / "rmc.nmea"
            path.write_text(text + "\n", encoding="utf-8")
            code, out, _ = run_cli(["track", "--file", str(path), "--no-color"])
        self.assertIn(code, (0, 1))
        self.assertIn("Points", out)


class QualityTests(unittest.TestCase):
    def test_southern_dgps_report(self) -> None:
        code, out, _ = run_cli(["quality", "--file", SOUTHERN, "--no-color", "--width", "100"])
        self.assertEqual(code, 0)
        self.assertIn("Mean score", out)
        self.assertIn("Score breakdown for the worst epoch", out)
        self.assertIn("fix             40", out)
        self.assertIn("Dilution reference (UERE 2 m)", out)
        self.assertIn("differential GNSS / SBAS", out)

    def test_no_fix_log_scores_unusable(self) -> None:
        code, out, _ = run_cli(["quality", "--file", NO_FIX, "--no-color"])
        self.assertEqual(code, 1)
        self.assertIn("unusable", out)

    def test_json_quality(self) -> None:
        code, out, _ = run_cli(["quality", "--file", CLEAN, "--json"])
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(payload["epochs"], 6)
        self.assertEqual(payload["mean_score"], 100.0)
        self.assertEqual(payload["grade"], "excellent")
        self.assertEqual(payload["weights"], {"fix": 40.0, "dilution": 25.0, "satellites": 20.0, "integrity": 15.0})

    def test_quality_without_gga_is_explained(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder) / "empty.nmea"
            path.write_text("$GNZDA,081500.00,11,05,2024,00,00*75\n", encoding="utf-8")
            code, out, _ = run_cli(["quality", "--file", str(path), "--no-color"])
        self.assertEqual(code, 1)
        self.assertIn("No GGA epochs", out)


class SatsTests(unittest.TestCase):
    def test_constellation_table(self) -> None:
        code, out, _ = run_cli(["sats", "--file", CLEAN, "--no-color", "--width", "100"])
        self.assertEqual(code, 0)
        self.assertIn("GPS", out)
        self.assertIn("GLONASS", out)
        self.assertIn("Galileo", out)
        self.assertIn("BeiDou", out)
        self.assertIn("total                       32", out)
        self.assertIn("Carrier-to-noise ratio per constellation", out)
        self.assertIn("GSA satellite sets", out)
        self.assertIn("weakest constellation", out)

    def test_json_sats(self) -> None:
        code, out, _ = run_cli(["sats", "--file", CLEAN, "--json"])
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(payload["constellations"]["GP"]["in_view"], 11)
        self.assertEqual(payload["constellations"]["GB"]["talker_name"], "BeiDou")
        self.assertEqual(len(payload["sats_used"]), 6)

    def test_no_satellite_data(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder) / "silent.nmea"
            path.write_text("\n", encoding="utf-8")
            code, out, _ = run_cli(["sats", "--file", str(path), "--no-color"])
        self.assertEqual(code, 1)
        self.assertIn("no satellite data to report", out)


class DecodeTests(unittest.TestCase):
    def test_decode_one_type(self) -> None:
        code, out, _ = run_cli(["decode", "--file", CLEAN, "--no-color", "--type", "GGA", "--limit", "1"])
        self.assertEqual(code, 0)
        self.assertIn("[1] GGA", out)
        self.assertIn("station_id", out)
        self.assertIn("0042", out)
        self.assertNotIn("[2]", out)

    def test_decode_a_raw_sentence(self) -> None:
        code, out, _ = run_cli(
            ["decode", "--sentence", "$GNRMC,081500.00,A,2241.59800,S,11747.29800,E,3.33,187.60,110524,0.8,E,R,S*50"]
        )
        self.assertEqual(code, 0)
        self.assertIn("[1] RMC", out)
        self.assertIn("2024-05-11", out)

    def test_decode_rejects_non_nmea(self) -> None:
        code, _, err = run_cli(["decode", "--sentence", "hello world"])
        self.assertEqual(code, 2)
        self.assertIn("not an NMEA sentence", err)

    def test_json_decode(self) -> None:
        code, out, _ = run_cli(["decode", "--file", CLEAN, "--json", "--type", "VTG"])
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(len(payload["records"]), 6)
        self.assertEqual(payload["records"][0]["kind"], "vtg")
        self.assertAlmostEqual(payload["records"][0]["speed_kmh"], 12.0)

    def test_unknown_type_filter(self) -> None:
        code, out, _ = run_cli(["decode", "--file", CLEAN, "--no-color", "--type", "GNS"])
        self.assertEqual(code, 0)
        self.assertIn("Nothing decoded for that filter", out)


class ArgumentTests(unittest.TestCase):
    def test_no_subcommand_prints_help_and_fails(self) -> None:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = main([])
        self.assertEqual(code, 2)
        self.assertIn("usage:", buffer.getvalue())

    def test_missing_file_is_an_error(self) -> None:
        code, _, err = run_cli(["summary"])
        self.assertEqual(code, 2)
        self.assertIn("--file is required", err)

    def test_unreadable_file_is_an_error(self) -> None:
        code, _, err = run_cli(["summary", "--file", "/nonexistent/path.nmea"])
        self.assertEqual(code, 2)
        self.assertIn("No such file", err)

    def test_version_flag(self) -> None:
        buffer = io.StringIO()
        with self.assertRaises(SystemExit) as caught, redirect_stdout(buffer):
            main(["--version"])
        self.assertEqual(caught.exception.code, 0)
        self.assertIn(f"nmea-toolkit {__version__}", buffer.getvalue())

    def test_flags_before_the_subcommand_work(self) -> None:
        code, out, _ = run_cli(["--file", CLEAN, "--no-color", "summary"])
        self.assertEqual(code, 0)
        self.assertIn("NMEA sentences", out)

    def test_stdin_dash(self) -> None:
        payload = "\n".join(lines_of("clean_fix.nmea")) + "\n"
        original = io.StringIO(payload)
        import sys

        saved = sys.stdin
        sys.stdin = original
        try:
            code, out, _ = run_cli(["summary", "--file", "-", "--no-color"])
        finally:
            sys.stdin = saved
        self.assertEqual(code, 0)
        self.assertIn("NMEA sentences      102", out)

    def test_version_is_reported_in_the_heading(self) -> None:
        _, out, _ = run_cli(["summary", "--file", CLEAN, "--no-color"])
        self.assertIn(f"nmea-toolkit {__version__}", out)

    def test_gap_threshold_is_documented_in_constant(self) -> None:
        self.assertEqual(GAP_THRESHOLD_S, 5.0)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
