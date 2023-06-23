"""Tests for nmea_toolkit.quality: labels, dilution, heuristics and the score."""

from __future__ import annotations

import unittest

from nmea_toolkit.quality import (
    ACCURACY_UERE_M,
    DOP_BANDS,
    FIX_QUALITY_LABELS,
    GRADES,
    NO_FIX_SCORE_CAP,
    WEIGHTS,
    QualityScore,
    dilution_category,
    dop_accuracy_table,
    estimated_accuracy,
    fix_label,
    fix_rating,
    is_rtk,
    position_grade,
    quality_score,
    satellite_assessment,
    score_gga,
)
from nmea_toolkit.sentences import GGA, decode, parse_sentence

from . import decoded_of


def gga_from(line: str) -> GGA:
    """Decode one raw GGA line for scoring."""
    sentence = parse_sentence(line)
    assert sentence is not None
    value = decode(sentence)
    assert isinstance(value, GGA)
    return value


RTK_FIXED = "$GNGGA,081500.00,2241.59800,S,11747.29800,E,4,32,0.68,712.401,M,32.118,M,,0042*51"
AUTONOMOUS_POOR = "$GNGGA,091530.00,3044.94000,S,12127.96000,E,1,05,9.80,384.770,M,29.500,M,,*4B"
NO_FIX = "$GNGGA,081500.00,,,,,0,00,99.99,,,,,,*74"


class FixLabelTests(unittest.TestCase):
    def test_known_codes(self) -> None:
        self.assertEqual(fix_label(0), "no fix")
        self.assertEqual(fix_label(4), "RTK fixed")
        self.assertEqual(fix_label(5), "RTK float")
        self.assertEqual(fix_label(2), "differential GNSS / SBAS")

    def test_reserved_code_is_named_as_such(self) -> None:
        self.assertEqual(fix_label(42), "reserved (42)")

    def test_every_documented_code_has_a_label_and_rating(self) -> None:
        self.assertEqual(sorted(FIX_QUALITY_LABELS), list(range(9)))
        for code in FIX_QUALITY_LABELS:
            self.assertGreaterEqual(fix_rating(code), 0.0)
            self.assertLessEqual(fix_rating(code), 1.0)

    def test_only_fixed_and_float_are_rtk(self) -> None:
        self.assertTrue(is_rtk(4))
        self.assertTrue(is_rtk(5))
        self.assertFalse(is_rtk(2))
        self.assertFalse(is_rtk(0))


class DilutionTests(unittest.TestCase):
    def test_categories(self) -> None:
        cases = {
            0.7: "ideal",
            1.0: "ideal",
            1.9: "excellent",
            4.0: "good",
            8.0: "moderate",
            15.0: "fair",
            30.0: "poor",
        }
        for value, expected in cases.items():
            self.assertEqual(dilution_category(value), expected, value)

    def test_unknown_when_missing(self) -> None:
        self.assertEqual(dilution_category(None), "unknown")

    def test_bands_are_ordered_and_contiguous(self) -> None:
        lowers = [band.lower for band in DOP_BANDS]
        self.assertEqual(lowers, sorted(lowers))
        for earlier, later in zip(DOP_BANDS, DOP_BANDS[1:]):
            self.assertEqual(earlier.upper, later.lower)

    def test_accuracy_from_dop(self) -> None:
        horizontal, vertical = estimated_accuracy(2.0)
        self.assertAlmostEqual(horizontal or 0.0, 2 * ACCURACY_UERE_M)
        self.assertIsNone(vertical)
        horizontal, vertical = estimated_accuracy(1.5, vdop=2.0)
        self.assertAlmostEqual(horizontal or 0.0, 3.0)
        self.assertAlmostEqual(vertical or 0.0, 5.6)

    def test_accuracy_of_missing_dop_is_unknown(self) -> None:
        self.assertEqual(estimated_accuracy(None), (None, None))

    def test_dop_sentinel_is_not_a_real_error_budget(self) -> None:
        self.assertEqual(estimated_accuracy(99.99), (None, None))
        self.assertEqual(estimated_accuracy(1.0, vdop=99.99), (2.0, None))

    def test_accuracy_table_uses_the_supplied_uere(self) -> None:
        default = dop_accuracy_table()
        quarter = dop_accuracy_table(0.5)
        self.assertEqual([band.category for band in default], [band.category for band in DOP_BANDS])
        self.assertLess(quarter[0].horizontal_m, default[0].horizontal_m)
        self.assertGreater(default[-1].horizontal_m, default[0].horizontal_m)


