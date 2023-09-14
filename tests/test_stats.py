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


