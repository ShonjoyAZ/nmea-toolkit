"""Tests for nmea_toolkit.stats: percentiles, distributions and first fix."""

from __future__ import annotations

import unittest

from nmea_toolkit.sentences import GGA, GSV, build_sentence, decode, parse_sentence
from nmea_toolkit.stats import (
    WEAK_SNR_DB_HZ,
    SnrStats,
    build_summary,
    fix_distribution,
    percentile,
    percentile_summary,
    satellites_over_time,
    sats_by_constellation,
    sentence_counts,
    snr_distribution,
    talker_counts,
    time_to_first_fix,
)

from . import decoded_of, sentences_of


def gsv_from(body: str) -> GSV:
    """Decode a GSV sentence built from ``body``."""
    sentence = parse_sentence(build_sentence(body))
    assert sentence is not None
    value = decode(sentence)
    assert isinstance(value, GSV)
    return value


class PercentileTests(unittest.TestCase):
    def test_median_of_even_sample_interpolates(self) -> None:
        self.assertEqual(percentile([1, 2, 3, 4], 50), 2.5)

    def test_extremes(self) -> None:
        self.assertEqual(percentile([5, 1, 9], 0), 1.0)
        self.assertEqual(percentile([5, 1, 9], 100), 9.0)

    def test_single_value(self) -> None:
        self.assertEqual(percentile([7.5], 42), 7.5)

    def test_unsorted_input_is_sorted(self) -> None:
        self.assertEqual(percentile([9, 1, 5], 50), 5.0)

    def test_empty_sample_raises(self) -> None:
        with self.assertRaises(ValueError):
            percentile([], 50)

    def test_out_of_range_percentile_raises(self) -> None:
        with self.assertRaises(ValueError):
            percentile([1, 2], 101)

    def test_known_quantile(self) -> None:
        values = list(range(1, 101))
        self.assertAlmostEqual(percentile(values, 90), 90.1, places=6)

    def test_percentile_summary_keys(self) -> None:
        summary = percentile_summary([1, 2, 3, 4])
        self.assertEqual(sorted(summary), ["p05", "p50", "p95"])
        self.assertEqual(summary["p50"], 2.5)

    def test_percentile_summary_of_nothing_is_nan(self) -> None:
        summary = percentile_summary([])
        self.assertEqual(len(summary), 3)
        self.assertTrue(all(value != value for value in summary.values()))


class CountTests(unittest.TestCase):
    def test_sentence_counts_are_ordered_by_frequency(self) -> None:
        counts = sentence_counts(sentences_of("clean_fix.nmea"))
        self.assertEqual(counts["GSV"], 54)
        self.assertEqual(counts["GGA"], 6)
        self.assertEqual(list(counts)[0], "GSV")

    def test_talker_counts(self) -> None:
        counts = talker_counts(sentences_of("clean_fix.nmea"))
        self.assertEqual(counts["GN"], 24)
        self.assertEqual(counts["GB"], 18)

    def test_fix_distribution(self) -> None:
        fixes = [item for item in decoded_of("clean_fix.nmea") if isinstance(item, GGA)]
        self.assertEqual(fix_distribution(fixes), {4: 6})

    def test_fix_distribution_is_sorted_by_code(self) -> None:
        fixes = [
            decode(parse_sentence(build_sentence("GNGGA,0,,,,,4,18,0.7,700.0,M,30.0,M,,"))),
            decode(parse_sentence(build_sentence("GNGGA,1,,,,,0,00,99.9,,,,,,"))),
        ]
        self.assertEqual(list(fix_distribution(fixes)), [0, 4])


class FirstFixTests(unittest.TestCase):
    def test_first_epoch_is_already_a_fix(self) -> None:
        fixes = [item for item in decoded_of("clean_fix.nmea") if isinstance(item, GGA)]
        self.assertEqual(time_to_first_fix(fixes), 0.0)

    def test_acquisition_delay_is_measured(self) -> None:
        no_fix = "$GNGGA,081500.00,,,,,0,00,99.99,,,,,,*74"
        fixed = "$GNGGA,081512.50,2241.59800,S,11747.29800,E,4,32,0.68,712.401,M,32.118,M,,0042*5B"
        fixes = [decode(parse_sentence(line)) for line in (no_fix, fixed)]
        self.assertAlmostEqual(time_to_first_fix(fixes) or 0.0, 12.5)

    def test_never_fixed_is_unknown(self) -> None:
        fixes = [item for item in decoded_of("no_fix.nmea") if isinstance(item, GGA)]
        self.assertIsNone(time_to_first_fix(fixes))

    def test_no_epochs_is_unknown(self) -> None:
        self.assertIsNone(time_to_first_fix([]))

    def test_midnight_rollover_is_handled(self) -> None:
        before = build_sentence("GNGGA,235959.00,,,,,0,00,99.9,,,,,,")
        after = build_sentence("GNGGA,000002.00,2241.59800,S,11747.29800,E,4,32,0.68,712.4,M,32.1,M,,0042")
        fixes = [decode(parse_sentence(before)), decode(parse_sentence(after))]
        self.assertAlmostEqual(time_to_first_fix(fixes) or 0.0, 3.0)


class SnrTests(unittest.TestCase):
    def test_known_values(self) -> None:
        gsv = gsv_from("GPGSV,1,1,04,05,42,081,45,12,31,132,44,15,20,300,38,18,11,210,29,1")
        stats = snr_distribution([gsv])["GP"]
        self.assertEqual(stats.count, 4)
        self.assertEqual(stats.minimum, 29)
        self.assertEqual(stats.maximum, 45)
        self.assertAlmostEqual(stats.mean, 39.0)
        self.assertAlmostEqual(stats.median, 41.0)

    def test_missing_snr_is_excluded(self) -> None:
        gsv = gsv_from("GPGSV,1,1,02,05,42,081,45,12,31,132,")
        stats = snr_distribution([gsv])["GP"]
        self.assertEqual(stats.count, 1)
        self.assertEqual(stats.minimum, 45)

    def test_weak_share(self) -> None:
        gsv = gsv_from("GPGSV,1,1,02,05,42,081,20,12,31,132,45")
        stats = snr_distribution([gsv])["GP"]
        self.assertEqual(stats.weak_count, 1)
        self.assertAlmostEqual(stats.weak_share, 0.5)
        self.assertLess(20, WEAK_SNR_DB_HZ)

    def test_weak_share_of_empty_stats_is_zero(self) -> None:
        stats = SnrStats("GP", 0, 0, 0, 0.0, 0.0, 0.0, 0.0)
        self.assertEqual(stats.weak_share, 0.0)

    def test_constellations_are_separate(self) -> None:
        blocks = decoded_of("clean_fix.nmea")
        stats = snr_distribution([item for item in blocks if isinstance(item, GSV)])
        self.assertEqual(sorted(stats), ["GA", "GB", "GL", "GP"])
        self.assertGreater(stats["GP"].count, stats["GB"].count)

    def test_no_gsv_is_an_empty_mapping(self) -> None:
        self.assertEqual(snr_distribution([]), {})

    def test_sats_by_constellation_uses_maximum(self) -> None:
        first = gsv_from("GPGSV,3,1,11,05,42,081,45,12,31,132,44,15,20,300,38,18,11,210,29")
        third = gsv_from("GPGSV,3,3,11,24,05,055,21")
        self.assertEqual(sats_by_constellation([first, third]), {"GP": 11})

    def test_sats_by_constellation_of_fixture(self) -> None:
        blocks = [item for item in decoded_of("clean_fix.nmea") if isinstance(item, GSV)]
        found = sats_by_constellation(blocks)
        self.assertEqual(found, {"GP": 11, "GL": 8, "GA": 7, "GB": 6})


class SatellitesOverTimeTests(unittest.TestCase):
    def test_series_pairs_time_with_count(self) -> None:
        fixes = [item for item in decoded_of("clean_fix.nmea") if isinstance(item, GGA)]
        series = satellites_over_time(fixes)
        self.assertEqual(len(series), 6)
        self.assertEqual(series[0], (29700.0, 32))
        self.assertEqual(series[1][1], 32)


class SummaryTests(unittest.TestCase):
    def test_summary_counts_and_mixes(self) -> None:
        sentences = sentences_of("clean_fix.nmea")
        summary = build_summary(sentences, non_nmea_lines=1)
        self.assertEqual(summary.sentences, 102)
        self.assertEqual(summary.decoded, 102)
        self.assertEqual(summary.invalid_checksums, 0)
        self.assertEqual(summary.unchecked, 0)
        self.assertEqual(summary.non_nmea_lines, 1)
        self.assertEqual(summary.by_kind["GGA"], 6)
        self.assertIn("GN", summary.by_talker)

    def test_summary_counts_bad_checksums(self) -> None:
        summary = build_summary(sentences_of("bad_checksum.nmea"))
        self.assertEqual(summary.invalid_checksums, 3)
        self.assertEqual(summary.unchecked, 1)

    def test_empty_summary(self) -> None:
        summary = build_summary([])
        self.assertEqual(summary.sentences, 0)
        self.assertEqual(summary.by_kind, {})


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
