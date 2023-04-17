"""Turning a fix into a judgement: quality codes, dilution and a single score.

Three numbers from a receiver decide whether a position is worth trusting:
the GGA fix quality code, the dilution of precision, and how many satellites
the solution is built from.  They overlap, so :func:`score_position` combines
them into one 0-100 number with the weights spelled out in :data:`WEIGHTS`:

============  ======  =========================================================
component     weight  what it measures
============  ======  =========================================================
fix             40    the receiver's own fix-quality code (RTK fixed vs none)
dilution        25    HDOP, i.e. how much satellite geometry amplifies error
satellites      20    satellites in the solution, adjusted for constellations
integrity       15    checksum validity and the RMC ``A``/``V`` status
============  ======  =========================================================

Each component is normalised to 0-1 through the breakpoint tables below, then
multiplied by its weight.  The score is rounded, so an RTK fixed solution with
good geometry reaches 100.  An epoch with fix quality 0 is capped at 10: the
sentence may be perfectly intact, but a receiver that says it has no position
must never score like one that does.

The DOP-to-metres conversion uses a user equivalent range error (UERE) of 2 m
by default, which is the honest figure for a single-frequency SPS solution in
open sky.  :func:`dop_accuracy_table` shows the result for each dilution band
so a report can be read without trusting a single number.
"""

from __future__ import annotations

from dataclasses import dataclass

from .sentences import GGA

__all__ = [
    "ACCURACY_UERE_M",
    "DOP_BANDS",
    "DOP_BREAKPOINTS",
    "FIX_QUALITY_LABELS",
    "FIX_QUALITY_RATINGS",
    "GRADES",
    "NO_FIX_SCORE_CAP",
    "NO_VALUE_DOP",
    "SAT_BREAKPOINTS",
    "WEIGHTS",
    "DopBand",
    "QualityScore",
    "ScoreComponent",
    "dilution_category",
    "dop_accuracy_table",
    "estimated_accuracy",
    "fix_label",
    "fix_rating",
    "is_rtk",
    "position_grade",
    "quality_score",
    "satellite_assessment",
]

#: GGA fix quality codes, NMEA 0183 2.3 and later.
FIX_QUALITY_LABELS: dict[int, str] = {
    0: "no fix",
    1: "autonomous GNSS",
    2: "differential GNSS / SBAS",
    3: "PPS",
    4: "RTK fixed",
    5: "RTK float",
    6: "dead reckoning",
    7: "manual input",
    8: "simulation",
}

#: Fraction of the fix-quality weight each code earns.
FIX_QUALITY_RATINGS: dict[int, float] = {
    0: 0.00,
    1: 0.55,
    2: 0.75,
    3: 0.70,
    4: 1.00,
    5: 0.90,
    6: 0.25,
    7: 0.15,
    8: 0.15,
}

#: Default user equivalent range error, metres, for an SPS solution.
ACCURACY_UERE_M = 2.0

#: Score weights.  They sum to 100, so the weighted score is already 0-100.
WEIGHTS: dict[str, float] = {
    "fix": 40.0,
    "dilution": 25.0,
    "satellites": 20.0,
    "integrity": 15.0,
}

#: ``(upper HDOP, fraction of the dilution weight)``; interpolated in between.
DOP_BREAKPOINTS: tuple[tuple[float, float], ...] = (
    (0.7, 1.00),
    (1.0, 1.00),
    (2.0, 0.85),
    (5.0, 0.55),
    (10.0, 0.25),
    (20.0, 0.05),
    (30.0, 0.00),
)

#: ``(upper satellite count, fraction of the satellite weight)``.
SAT_BREAKPOINTS: tuple[tuple[float, float], ...] = (
    (0.0, 0.00),
    (3.0, 0.00),
    (4.0, 0.10),
    (6.0, 0.45),
    (9.0, 0.75),
    (12.0, 0.95),
    (16.0, 1.00),
)

#: Receivers emit 99.99 in the DOP fields while they have no solution; anything
#: at or above this is the "no value" sentinel rather than a real dilution.
NO_VALUE_DOP = 50.0

#: Ceiling applied to an epoch whose GGA fix quality is 0.
NO_FIX_SCORE_CAP = 10

#: ``(minimum score, grade, one-line meaning)``.
GRADES: tuple[tuple[int, str, str], ...] = (
    (90, "excellent", "centimetre or better, suitable for machine control"),
    (75, "good", "decimetre to metre class, usable for tracking"),
    (55, "fair", "metre class, expect drift between epochs"),
    (30, "poor", "tens of metres, do not use for guidance"),
    (0, "unusable", "no dependable position"),
)


def fix_label(code: int) -> str:
    """Readable label for a GGA fix quality code.

    >>> fix_label(4)
    'RTK fixed'
    >>> fix_label(0)
    'no fix'
    """
    return FIX_QUALITY_LABELS.get(code, f"reserved ({code})")


def fix_rating(code: int) -> float:
    """Fraction of the fix-quality weight earned by ``code`` (0.0-1.0)."""
    return FIX_QUALITY_RATINGS.get(code, 0.0)


def is_rtk(code: int) -> bool:
    """True for the two RTK codes: 4 (fixed) and 5 (float)."""
    return code in (4, 5)


