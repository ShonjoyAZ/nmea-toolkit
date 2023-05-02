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


@dataclass(frozen=True, slots=True)
class DopBand:
    """One row of the dilution-of-precision reference table."""

    lower: float
    upper: float
    category: str
    horizontal_m: float
    vertical_m: float
    meaning: str


def _interpolate(
    value: float, points: tuple[tuple[float, float], ...]
) -> float:
    """Piecewise-linear lookup; clamps outside the first and last breakpoint."""
    if value <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if value <= x1:
            if x1 == x0:
                return y1
            return y0 + (y1 - y0) * (value - x0) / (x1 - x0)
    return points[-1][1]


def dilution_category(hdop: float | None) -> str:
    """Name the dilution band a DOP value falls in.

    >>> dilution_category(0.8)
    'ideal'
    >>> dilution_category(12.5)
    'fair'
    >>> dilution_category(None)
    'unknown'
    """
    if hdop is None:
        return "unknown"
    if hdop <= 1.0:
        return "ideal"
    if hdop <= 2.0:
        return "excellent"
    if hdop <= 5.0:
        return "good"
    if hdop <= 10.0:
        return "moderate"
    if hdop <= 20.0:
        return "fair"
    return "poor"


#: Standard dilution bands, with the accuracy each implies at
#: :data:`ACCURACY_UERE_M`.
DOP_BANDS: tuple[DopBand, ...] = (
    DopBand(0.0, 1.0, "ideal", 2.0, 2.8, "survey-grade geometry"),
    DopBand(1.0, 2.0, "excellent", 4.0, 5.6, "open sky, full constellation"),
    DopBand(2.0, 5.0, "good", 10.0, 14.0, "normal field geometry"),
    DopBand(5.0, 10.0, "moderate", 20.0, 28.0, "obstructed sky, pit wall or cab roof"),
    DopBand(10.0, 20.0, "fair", 40.0, 56.0, "few satellites, position will drift"),
    DopBand(20.0, float("inf"), "poor", 200.0, 280.0, "treat as no fix"),
)


def estimated_accuracy(
    hdop: float | None,
    *,
    vdop: float | None = None,
    uere_m: float = ACCURACY_UERE_M,
) -> tuple[float | None, float | None]:
    """Estimate ``(horizontal, vertical)`` error in metres from DOP values.

    Horizontal error is ``HDOP * UERE``.  Vertical error is ``VDOP * UERE``
    scaled by 1.4, because a satellite constellation is always thinner near the
    horizon than overhead - the same reason GPS vertical error is roughly 1.5x
    its horizontal error in practice.

    A DOP of 50 or more is the NMEA "no value" sentinel - receivers emit 99.99
    while they have no solution - so it returns ``(None, None)`` rather than a
    four-kilometre error bar.

    >>> estimated_accuracy(0.9)
    (1.8, None)
    >>> estimated_accuracy(0.9, vdop=1.6)
    (1.8, 4.48)
    """
    if hdop is None or hdop >= NO_VALUE_DOP:
        hdop = None
    if vdop is not None and vdop >= NO_VALUE_DOP:
        vdop = None
    horizontal = None if hdop is None else round(hdop * uere_m, 2)
    vertical = None if vdop is None else round(vdop * uere_m * 1.4, 2)
    return horizontal, vertical


def dop_accuracy_table(uere_m: float = ACCURACY_UERE_M) -> list[DopBand]:
    """The dilution reference table, recomputed for a given UERE.

    >>> [band.category for band in dop_accuracy_table()]
    ['ideal', 'excellent', 'good', 'moderate', 'fair', 'poor']
    """
    rows: list[DopBand] = []
    for band in DOP_BANDS:
        # Report the error at the top of the band, capped at the point where the
        # band has already stopped being useful.
        probe = min(band.upper, 30.0)
        rows.append(
            DopBand(
                lower=band.lower,
                upper=band.upper,
                category=band.category,
                horizontal_m=round(probe * uere_m, 1),
                vertical_m=round(probe * uere_m * 1.4, 1),
                meaning=band.meaning,
            )
        )
    return rows


def satellite_assessment(num_sats: int, constellations: int = 1) -> tuple[str, str]:
    """Judge a satellite count, allowing for how many constellations it spans.

    Two constellations at eight satellites each give a better geometry than one
    constellation with sixteen, because the extra satellites spread across the
    sky rather than clustering.  Each extra constellation is therefore worth
    about two satellites for the purposes of the label.

    >>> satellite_assessment(18, 4)
    ('excellent', '24.0 effective satellites across 4 constellations')
    >>> satellite_assessment(3)
    ('insufficient', '3 satellites, no 3D fix possible')
    """
    if num_sats <= 0:
        return "none", "no satellites reported"
    effective = num_sats + 2.0 * max(0, constellations - 1)
    detail = f"{num_sats} satellites"
    if constellations > 1:
        detail = f"{effective:.1f} effective satellites across {constellations} constellations"
    if num_sats < 4:
        return "insufficient", f"{num_sats} satellites, no 3D fix possible"
    if num_sats == 4:
        return "minimum", f"{detail}; a single dropout will break the fix"
    if effective < 7:
        return "marginal", detail
    if effective < 10:
        return "good", detail
    if effective < 14:
        return "very good", detail
    return "excellent", detail


@dataclass(frozen=True, slots=True)
class ScoreComponent:
    """One weighted slice of the position-quality score."""

    name: str
    weight: float
    fraction: float

    @property
    def points(self) -> float:
        """Weighted contribution to the 0-100 score."""
        return self.weight * self.fraction

    @property
    def lost(self) -> float:
        """Points this component gave away, i.e. ``weight - points``."""
        return self.weight - self.points


@dataclass(frozen=True, slots=True)
class QualityScore:
    """A 0-100 position-quality score with its components and grade."""

    total: int
    grade: str
    meaning: str
    components: tuple[ScoreComponent, ...]

    def component(self, name: str) -> ScoreComponent:
        """Look one component up by name."""
        for item in self.components:
            if item.name == name:
                return item
        raise KeyError(name)

    @property
    def weakest(self) -> ScoreComponent:
        """The component losing the most points, i.e. the fix to chase first."""
        return max(self.components, key=lambda item: item.lost)


def position_grade(total: int) -> tuple[str, str]:
    """Map a 0-100 score onto ``(grade, meaning)``.

    >>> position_grade(96)
    ('excellent', 'centimetre or better, suitable for machine control')
    """
    for threshold, grade, meaning in GRADES:
        if total >= threshold:
            return grade, meaning
    return GRADES[-1][1], GRADES[-1][2]


def quality_score(
    *,
    fix_quality: int,
    num_sats: int,
    hdop: float | None,
    rmc_status: str | None = None,
    checksum_ok: bool = True,
) -> QualityScore:
    """Score one epoch from 0 to 100.

    ``rmc_status`` is optional because a log may hold GGA alone; an unknown
    status is not penalised, only a reported ``V``.  ``checksum_ok`` is the
    caller's verdict on the sentence that carried the fix.
    """
    dilution = _interpolate(hdop if hdop is not None else 99.0, DOP_BREAKPOINTS)
    satellites = _interpolate(float(num_sats), SAT_BREAKPOINTS)
    status_ok = rmc_status is None or rmc_status.upper() == "A"
    integrity = 0.5 * (1.0 if checksum_ok else 0.0) + 0.5 * (1.0 if status_ok else 0.0)
    components = (
        ScoreComponent("fix", WEIGHTS["fix"], fix_rating(fix_quality)),
        ScoreComponent("dilution", WEIGHTS["dilution"], dilution),
        ScoreComponent("satellites", WEIGHTS["satellites"], satellites),
        ScoreComponent("integrity", WEIGHTS["integrity"], integrity),
    )
    total = int(round(sum(item.points for item in components)))
    if fix_quality == 0:
        total = min(total, NO_FIX_SCORE_CAP)
    grade, meaning = position_grade(total)
    return QualityScore(total=total, grade=grade, meaning=meaning, components=components)


def score_gga(
    gga: GGA, *, rmc_status: str | None = None, checksum_ok: bool = True
) -> QualityScore:
    """Score a decoded :class:`~nmea_toolkit.sentences.GGA` epoch."""
    return quality_score(
        fix_quality=gga.fix_quality,
        num_sats=gga.num_sats,
        hdop=gga.hdop,
        rmc_status=rmc_status,
        checksum_ok=checksum_ok,
    )
