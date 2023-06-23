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


class SatelliteTests(unittest.TestCase):
    def test_no_satellites(self) -> None:
        label, detail = satellite_assessment(0)
        self.assertEqual(label, "none")
        self.assertIn("no satellites", detail)

    def test_insufficient_and_minimum(self) -> None:
        self.assertEqual(satellite_assessment(3)[0], "insufficient")
        self.assertEqual(satellite_assessment(4)[0], "minimum")

    def test_rising_quality(self) -> None:
        labels = [satellite_assessment(count)[0] for count in (5, 8, 11, 18)]
        self.assertEqual(labels, ["marginal", "good", "very good", "excellent"])

    def test_extra_constellations_improve_the_judgement(self) -> None:
        single = satellite_assessment(5, 1)[0]
        multi = satellite_assessment(5, 2)[0]
        self.assertEqual(single, "marginal")
        self.assertEqual(multi, "good")
        self.assertIn("effective", satellite_assessment(5, 2)[1])


class ScoreTests(unittest.TestCase):
    def test_weights_sum_to_one_hundred(self) -> None:
        self.assertEqual(sum(WEIGHTS.values()), 100.0)

    def test_rtk_fixed_clean_epoch_scores_full_marks(self) -> None:
        score = score_gga(gga_from(RTK_FIXED), rmc_status="A")
        self.assertIsInstance(score, QualityScore)
        self.assertEqual(score.total, 100)
        self.assertEqual(score.grade, "excellent")
        self.assertEqual([item.name for item in score.components], ["fix", "dilution", "satellites", "integrity"])

    def test_autonomous_poor_geometry_scores_low(self) -> None:
        score = quality_score(fix_quality=1, num_sats=5, hdop=9.8)
        self.assertLess(score.total, 55)
        self.assertIn(score.grade, {"poor", "fair"})
        self.assertGreater(score.component("dilution").lost, 15.0)

    def test_no_fix_is_capped(self) -> None:
        score = score_gga(gga_from(NO_FIX))
        self.assertEqual(score.total, NO_FIX_SCORE_CAP)
        self.assertEqual(score.grade, "unusable")

    def test_weakest_component_is_the_biggest_loss(self) -> None:
        score = quality_score(fix_quality=4, num_sats=32, hdop=0.68, rmc_status="V")
        self.assertEqual(score.weakest.name, "integrity")

    def test_void_status_costs_integrity_points(self) -> None:
        active = quality_score(fix_quality=2, num_sats=12, hdop=1.2, rmc_status="A")
        void = quality_score(fix_quality=2, num_sats=12, hdop=1.2, rmc_status="V")
        self.assertGreater(active.total, void.total)

    def test_unknown_rmc_status_is_not_penalised(self) -> None:
        without = quality_score(fix_quality=2, num_sats=12, hdop=1.2)
        with_active = quality_score(fix_quality=2, num_sats=12, hdop=1.2, rmc_status="A")
        self.assertEqual(without.total, with_active.total)

    def test_failed_checksum_costs_integrity_points(self) -> None:
        good = quality_score(fix_quality=4, num_sats=20, hdop=0.9)
        bad = quality_score(fix_quality=4, num_sats=20, hdop=0.9, checksum_ok=False)
        self.assertLess(bad.total, good.total)
        self.assertAlmostEqual(good.total - bad.total, 7.5, places=0)

    def test_missing_hdop_is_scored_as_the_worst_dilution(self) -> None:
        unknown = quality_score(fix_quality=1, num_sats=8, hdop=None)
        terrible = quality_score(fix_quality=1, num_sats=8, hdop=40.0)
        self.assertEqual(unknown.component("dilution").fraction, terrible.component("dilution").fraction)

    def test_total_matches_component_sum(self) -> None:
        score = quality_score(fix_quality=5, num_sats=14, hdop=1.4, rmc_status="A")
        self.assertEqual(score.total, round(sum(item.points for item in score.components)))

    def test_component_lookup_raises_for_a_missing_name(self) -> None:
        score = quality_score(fix_quality=1, num_sats=8, hdop=2.0)
        with self.assertRaises(KeyError):
            score.component("elevation")

    def test_grades_are_ordered(self) -> None:
        thresholds = [threshold for threshold, _, _ in GRADES]
        self.assertEqual(thresholds, sorted(thresholds, reverse=True))
        self.assertEqual(position_grade(100)[0], "excellent")
        self.assertEqual(position_grade(60)[0], "fair")
        self.assertEqual(position_grade(0)[0], "unusable")

    def test_fixture_epochs_score_differently_by_quality(self) -> None:
        clean = [score_gga(fix).total for fix in decoded_of("clean_fix.nmea") if isinstance(fix, GGA)]
        dgps = [score_gga(fix).total for fix in decoded_of("southern_hemisphere.nmea") if isinstance(fix, GGA)]
        self.assertTrue(clean and dgps)
        self.assertGreater(min(clean), max(dgps))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
