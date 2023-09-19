"""Motion between consecutive fixes: distance, speed, climb, gaps and jitter.

A receiver reports a position, not a track, so everything here is derived from
the step between two fixes:

* **distance** with the haversine formula on a spherical earth of radius
  6 371 008.8 m (the IUGG mean radius), accurate to about 0.5 % - far below the
  noise of a 1 Hz SPS fix;
* **bearing** as the initial great-circle course, which is what a machine's
  heading should be compared against;
* **speed** from distance over elapsed time, never from the receiver's own
  velocity fields, because a lying velocity field is exactly the failure a site
  engineer is chasing;
* **climb** from consecutive altitude fields.

Two field problems get first-class treatment.  A *gap* is any interval between
fixes longer than a threshold: the receiver lost lock, the cable was kicked, or
the machine went behind a pit wall.  *Stationary jitter* is the opposite - the
machine is parked, but the fixes wander by a metre and the log looks like slow
movement.  :func:`stationary_jitter` finds those windows by comparing path
length against net displacement.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from .sentences import GGA, RMC, elapsed_seconds

__all__ = [
    "EARTH_RADIUS_M",
    "Climb",
    "Gap",
    "JitterWindow",
    "Point",
    "Step",
    "bearing",
    "climb_profile",
    "elevation_range",
    "find_gaps",
    "haversine",
    "points_from_gga",
    "points_from_rmc",
    "speed_profile",
    "stationary_jitter",
    "steps",
    "total_distance",
    "track_summary",
]

#: IUGG mean earth radius, metres.
EARTH_RADIUS_M = 6_371_008.8


@dataclass(frozen=True, slots=True)
class Point:
    """One position on the track, in decimal degrees and metres."""

    lat: float
    lon: float
    time_s: float | None = None
    altitude: float | None = None
    hdop: float | None = None
    num_sats: int = 0
    fix_quality: int = 1
    source: str = "GGA"


def points_from_gga(fixes: Iterable[GGA]) -> list[Point]:
    """Build points from GGA sentences that carry a position.

    Epochs with an empty latitude are skipped: that is how a receiver says it
    has no fix, and inventing a point at (0, 0) would corrupt every distance
    downstream.
    """
    points: list[Point] = []
    for fix in fixes:
        if fix.lat is None or fix.lon is None or fix.fix_quality <= 0:
            continue
        points.append(
            Point(
                lat=fix.lat,
                lon=fix.lon,
                time_s=fix.seconds_of_day,
                altitude=fix.altitude,
                hdop=fix.hdop,
                num_sats=fix.num_sats,
                fix_quality=fix.fix_quality,
                source="GGA",
            )
        )
    return points


def points_from_rmc(fixes: Iterable[RMC]) -> list[Point]:
    """Build points from RMC sentences with status ``A`` and a position."""
    points: list[Point] = []
    for fix in fixes:
        if not fix.is_valid or fix.lat is None or fix.lon is None:
            continue
        points.append(
            Point(
                lat=fix.lat,
                lon=fix.lon,
                time_s=fix.seconds_of_day,
                altitude=None,
                hdop=None,
                num_sats=0,
                fix_quality=1,
                source="RMC",
            )
        )
    return points


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two WGS-84 points, metres.

    >>> round(haversine(-22.6933, 117.7883, -22.6933, 117.7883), 3)
    0.0
    >>> round(haversine(0.0, 0.0, 0.0, 0.001), 2)
    111.2
    """
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = phi2 - phi1
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial great-circle course from point 1 to point 2, degrees clockwise.

    >>> round(bearing(0.0, 0.0, 1.0, 0.0))
    0
    >>> round(bearing(0.0, 0.0, 0.0, 1.0))
    90
    """
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dlambda = math.radians(lon2 - lon1)
    y = math.sin(dlambda) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlambda)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


@dataclass(frozen=True, slots=True)
class Step:
    """The move from ``points[index - 1]`` to ``points[index]``."""

    index: int
    distance_m: float
    duration_s: float | None
    speed_mps: float | None
    bearing_deg: float

    @property
    def speed_kmh(self) -> float | None:
        """Speed in km/h, or ``None`` when the timestamps were unusable."""
        return None if self.speed_mps is None else self.speed_mps * 3.6

    @property
    def speed_kn(self) -> float | None:
        """Speed in knots, or ``None`` when the timestamps were unusable."""
        return None if self.speed_mps is None else self.speed_mps * 1.943844


@dataclass(frozen=True, slots=True)
class Gap:
    """An interval between consecutive fixes longer than the threshold."""

    start_index: int
    end_index: int
    start_s: float
    end_s: float
    duration_s: float
    distance_m: float


@dataclass(frozen=True, slots=True)
class JitterWindow:
    """A run of fixes that wanders without going anywhere."""

    start_index: int
    end_index: int
    count: int
    radius_m: float
    path_m: float
    rms_m: float
    duration_s: float | None

    @property
    def wander_ratio(self) -> float:
        """Path length divided by net displacement; high means pure noise."""
        if self.radius_m <= 0:
            return float("inf")
        return self.path_m / self.radius_m


@dataclass(frozen=True, slots=True)
class Climb:
    """Altitude change between consecutive fixes."""

    index: int
    altitude: float
    delta_m: float | None


def _timeline(points: Sequence[Point]) -> list[float | None]:
    """Elapsed seconds for the points, unwrapped across midnight."""
    return elapsed_seconds(point.time_s for point in points)


def steps(points: Sequence[Point]) -> list[Step]:
    """Derive one :class:`Step` per consecutive pair of points."""
    times = _timeline(points)
    result: list[Step] = []
    for index in range(1, len(points)):
        previous, current = points[index - 1], points[index]
        distance = haversine(previous.lat, previous.lon, current.lat, current.lon)
        start, end = times[index - 1], times[index]
        duration: float | None = None
        speed: float | None = None
        if start is not None and end is not None:
            duration = end - start
            if duration > 0:
                speed = distance / duration
        result.append(
            Step(
                index=index,
                distance_m=distance,
                duration_s=duration,
                speed_mps=speed,
                bearing_deg=bearing(previous.lat, previous.lon, current.lat, current.lon),
            )
        )
    return result


def total_distance(points: Sequence[Point]) -> float:
    """Sum of the straight-line distance between consecutive fixes, metres.

    This is the path actually reported, so jitter inflates it the same way it
    inflates an odometer derived from raw positions.
    """
    return sum(step.distance_m for step in steps(points))


def speed_profile(points: Sequence[Point]) -> list[float | None]:
    """Speed in km/h after each point, parallel to :func:`steps` output."""
    return [step.speed_kmh for step in steps(points)]


def climb_profile(points: Sequence[Point]) -> list[Climb]:
    """Altitude and vertical change for every point that has an altitude."""
    previous: float | None = None
    result: list[Climb] = []
    for index, point in enumerate(points):
        if point.altitude is None:
            previous = None
            continue
        delta = None if previous is None else point.altitude - previous
        result.append(Climb(index=index, altitude=point.altitude, delta_m=delta))
        previous = point.altitude
    return result


