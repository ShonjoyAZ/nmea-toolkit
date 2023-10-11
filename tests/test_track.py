"""Tests for nmea_toolkit.track: distance, speed, climb, gaps and jitter."""

from __future__ import annotations

import math
import unittest

from nmea_toolkit.sentences import GGA, RMC, decode, parse_sentence
from nmea_toolkit.track import (
    EARTH_RADIUS_M,
    Point,
    bearing,
    climb_profile,
    elevation_range,
    find_gaps,
    haversine,
    points_from_gga,
    points_from_rmc,
    speed_profile,
    stationary_jitter,
    steps,
    total_distance,
    track_summary,
)

from . import decoded_of


def gga_points(name: str) -> list[Point]:
    """Track points from the GGA sentences of a fixture."""
    fixes = [item for item in decoded_of(name) if isinstance(item, GGA)]
    return points_from_gga(fixes)


class HaversineTests(unittest.TestCase):
    def test_same_point_is_zero(self) -> None:
        self.assertEqual(haversine(-22.6933, 117.7883, -22.6933, 117.7883), 0.0)

    def test_one_degree_of_latitude(self) -> None:
        self.assertAlmostEqual(haversine(0.0, 0.0, 1.0, 0.0), EARTH_RADIUS_M * math.pi / 180.0, places=3)

    def test_one_degree_of_longitude_at_the_equator(self) -> None:
        self.assertAlmostEqual(
            haversine(0.0, 0.0, 0.0, 1.0), EARTH_RADIUS_M * math.pi / 180.0, places=3
        )

    def test_longitude_shrinks_with_latitude(self) -> None:
        equator = haversine(0.0, 0.0, 0.0, 0.01)
        polar = haversine(60.0, 0.0, 60.0, 0.01)
        self.assertAlmostEqual(polar / equator, 0.5, places=3)

    def test_symmetric(self) -> None:
        forward = haversine(-22.69, 117.78, -22.70, 117.79)
        backward = haversine(-22.70, 117.79, -22.69, 117.78)
        self.assertAlmostEqual(forward, backward, places=9)


class BearingTests(unittest.TestCase):
    def test_cardinal_directions(self) -> None:
        self.assertAlmostEqual(bearing(0.0, 0.0, 1.0, 0.0), 0.0, places=6)
        self.assertAlmostEqual(bearing(0.0, 0.0, 0.0, 1.0), 90.0, places=6)
        self.assertAlmostEqual(bearing(1.0, 0.0, 0.0, 0.0), 180.0, places=6)
        self.assertAlmostEqual(bearing(0.0, 1.0, 0.0, 0.0), 270.0, places=6)

    def test_result_is_in_range(self) -> None:
        for lat2, lon2 in ((10.0, 10.0), (-10.0, -10.0), (10.0, -10.0), (-10.0, 10.0)):
            self.assertGreaterEqual(bearing(0.0, 0.0, lat2, lon2), 0.0)
            self.assertLess(bearing(0.0, 0.0, lat2, lon2), 360.0)


class PointBuildingTests(unittest.TestCase):
    def test_gga_points_skip_epochs_without_a_fix(self) -> None:
        fixes = [item for item in decoded_of("no_fix.nmea") if isinstance(item, GGA)]
        self.assertTrue(fixes)
        self.assertEqual(points_from_gga(fixes), [])

    def test_gga_points_keep_altitude_and_dilution(self) -> None:
        points = gga_points("clean_fix.nmea")
        self.assertEqual(len(points), 6)
        self.assertAlmostEqual(points[0].altitude or 0.0, 712.401)
        self.assertAlmostEqual(points[0].hdop or 0.0, 0.68)
        self.assertEqual(points[0].source, "GGA")

    def test_rmc_points_skip_void_status(self) -> None:
        fixes = [item for item in decoded_of("no_fix.nmea") if isinstance(item, RMC)]
        self.assertTrue(fixes)
        self.assertEqual(points_from_rmc(fixes), [])

    def test_rmc_points_are_kept_when_valid(self) -> None:
        fixes = [item for item in decoded_of("clean_fix.nmea") if isinstance(item, RMC)]
        points = points_from_rmc(fixes)
        self.assertEqual(len(points), 6)
        self.assertEqual(points[0].source, "RMC")
        self.assertIsNone(points[0].altitude)


class StepTests(unittest.TestCase):
    def setUp(self) -> None:
        self.points = [
            Point(lat=0.0, lon=0.0, time_s=0.0, altitude=100.0),
            Point(lat=0.0, lon=0.001, time_s=10.0, altitude=103.0),
            Point(lat=0.0, lon=0.002, time_s=20.0, altitude=101.0),
        ]

    def test_one_step_per_pair(self) -> None:
        result = steps(self.points)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0].index, 1)

    def test_distance_and_bearing(self) -> None:
        first = steps(self.points)[0]
        self.assertAlmostEqual(first.distance_m, 111.19, places=1)
        self.assertAlmostEqual(first.bearing_deg, 90.0, places=3)

    def test_speed_from_distance_over_time(self) -> None:
        first = steps(self.points)[0]
        self.assertAlmostEqual(first.speed_mps or 0.0, first.distance_m / 10.0)
        self.assertAlmostEqual(first.speed_kmh or 0.0, (first.distance_m / 10.0) * 3.6)
        self.assertAlmostEqual(first.speed_kn or 0.0, (first.distance_m / 10.0) * 1.943844)

    def test_missing_timestamps_give_no_speed(self) -> None:
        points = [Point(lat=0.0, lon=0.0), Point(lat=0.0, lon=0.001)]
        step = steps(points)[0]
        self.assertIsNone(step.duration_s)
        self.assertIsNone(step.speed_mps)
        self.assertIsNone(step.speed_kmh)

    def test_zero_duration_gives_no_speed(self) -> None:
        points = [Point(lat=0.0, lon=0.0, time_s=5.0), Point(lat=0.0, lon=0.001, time_s=5.0)]
        step = steps(points)[0]
        self.assertEqual(step.duration_s, 0.0)
        self.assertIsNone(step.speed_mps)

    def test_speed_profile_matches_steps(self) -> None:
        self.assertEqual(speed_profile(self.points), [step.speed_kmh for step in steps(self.points)])

    def test_total_distance(self) -> None:
        self.assertAlmostEqual(total_distance(self.points), 222.39, places=1)

    def test_total_distance_of_one_point(self) -> None:
        self.assertEqual(total_distance([Point(lat=0.0, lon=0.0)]), 0.0)


