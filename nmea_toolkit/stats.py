"""Distributions and derived statistics over a decoded log.

Nothing here draws: the functions return numbers and the renderer decides how to
show them.  Percentiles are computed directly on the sorted sample with linear
interpolation between ranks (the same definition as NumPy's default), which is a
dozen lines and keeps the toolkit standard-library only.

The two figures a site engineer asks for first:

* **time to first fix** - how long the receiver took from power-on (or from the
  start of the log) to report a usable position;
* **SNR distribution** - whether a weak constellation is a cabling problem (all
  satellites weak) or a masking problem (only the low-elevation ones weak).
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from .sentences import GGA, GSV, Sentence, decode

__all__ = [
    "WEAK_SNR_DB_HZ",
    "SnrStats",
    "Summary",
    "fix_distribution",
    "percentile",
    "percentile_summary",
    "satellites_over_time",
    "sats_by_constellation",
    "sentence_counts",
    "snr_distribution",
    "summarize",
    "talker_counts",
    "time_to_first_fix",
    "build_summary",
]

#: Below this carrier-to-noise ratio a satellite is contributing little; 30 dBHz
#: is the usual field threshold for "weak" on a geodetic receiver.
WEAK_SNR_DB_HZ = 30


def percentile(values: Sequence[float], p: float) -> float:
    """Linear-interpolated percentile of ``values`` for ``p`` in 0-100.

    >>> percentile([1, 2, 3, 4], 50)
    2.5
    >>> percentile([1, 2, 3, 4], 0)
    1.0
    >>> percentile([1, 2, 3, 4], 100)
    4.0
    """
    if not values:
        raise ValueError("percentile of an empty sample")
    if not 0.0 <= p <= 100.0:
        raise ValueError(f"percentile out of range: {p!r}")
    data = sorted(float(value) for value in values)
    if len(data) == 1:
        return data[0]
    rank = (len(data) - 1) * p / 100.0
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return data[low]
    fraction = rank - low
    return data[low] + (data[high] - data[low]) * fraction


def percentile_summary(values: Sequence[float], points: Sequence[float] = (5, 50, 95)) -> dict[str, float]:
    """Percentiles keyed as ``p05``, ``p50``, ``p95`` for rendering.

    >>> percentile_summary([1, 2, 3, 4])
    {'p05': 1.15, 'p50': 2.5, 'p95': 3.85}
    """
    if not values:
        return {f"p{int(point):02d}": float("nan") for point in points}
    return {f"p{int(point):02d}": round(percentile(values, point), 2) for point in points}


@dataclass(frozen=True, slots=True)
class SnrStats:
    """Summary of the carrier-to-noise ratios reported for one constellation."""

    constellation: str
    count: int
    minimum: int
    maximum: int
    mean: float
    median: float
    p10: float
    p90: float
    weak_count: int = 0

    @property
    def weak_share(self) -> float:
        """Share of satellites below :data:`WEAK_SNR_DB_HZ`."""
        return 0.0 if self.count == 0 else self.weak_count / self.count


