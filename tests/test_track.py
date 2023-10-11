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


