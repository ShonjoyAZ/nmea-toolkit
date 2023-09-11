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


@dataclass(frozen=True, slots=True)
class Summary:
    """Headline numbers for a whole log, independent of rendering."""

    sentences: int
    decoded: int
    invalid_checksums: int
    unchecked: int
    non_nmea_lines: int
    by_kind: dict[str, int] = field(default_factory=dict)
    by_talker: dict[str, int] = field(default_factory=dict)


def sentence_counts(sentences: Iterable[Sentence]) -> dict[str, int]:
    """Count sentences by identifier, most frequent first.

    >>> from nmea_toolkit.sentences import parse_sentence
    >>> lines = ["$GPGGA,1,2,3,4,5,6,7,8,9,10,11,12,13,14", "$GPRMC,1,2,3,4,5,6,7"]
    >>> list(sentence_counts(parse_sentence(line) for line in lines).items())
    [('GGA', 1), ('RMC', 1)]
    """
    counter = Counter(sentence.identifier for sentence in sentences)
    return dict(counter.most_common())


def talker_counts(sentences: Iterable[Sentence]) -> dict[str, int]:
    """Count sentences by talker, most frequent first."""
    counter = Counter(sentence.talker or "??" for sentence in sentences)
    return dict(counter.most_common())


def fix_distribution(fixes: Iterable[GGA]) -> dict[int, int]:
    """Count epochs per GGA fix-quality code, in code order.

    >>> from nmea_toolkit.sentences import decode, parse_sentence
    >>> fixes = [decode(parse_sentence("$GNGGA,0,2241.0,S,11747.0,E,4,18,0.7,700,M,30,M,,"))]
    >>> fix_distribution(fixes)
    {4: 1}
    """
    counter = Counter(fix.fix_quality for fix in fixes)
    return dict(sorted(counter.items()))


def time_to_first_fix(fixes: Sequence[GGA]) -> float | None:
    """Seconds from the first timestamped epoch to the first usable fix.

    A log that opens with a no-fix epoch measures how long the receiver spent
    acquiring; a log that opens with a good fix returns ``0.0``.  Without at
    least two timestamps there is nothing to measure and ``None`` comes back.
    """
    first: float | None = None
    for fix in fixes:
        stamp = fix.seconds_of_day
        if stamp is None:
            continue
        if first is None:
            first = stamp
        if fix.has_fix:
            if first == stamp:
                return 0.0
            delta = stamp - first
            if delta < 0:
                delta += 86_400.0
            return round(delta, 3)
    return None


def snr_distribution(blocks: Iterable[GSV]) -> dict[str, SnrStats]:
    """Summarise SNR per constellation across every GSV sentence in the log.

    Satellites without an SNR field (some receivers omit it while searching) are
    excluded from the statistics but still counted by GSV's own satellite count.

    >>> from nmea_toolkit.sentences import decode, parse_sentence
    >>> gsv = decode(parse_sentence("$GPGSV,1,1,02,05,42,081,45,12,31,132,*7A"))
    >>> snr_distribution([gsv])["GP"].count
    1
    """
    samples: dict[str, list[int]] = {}
    for block in blocks:
        name = block.talker or "??"
        bucket = samples.setdefault(name, [])
        for satellite in block.satellites:
            if satellite.snr is not None:
                bucket.append(satellite.snr)
    result: dict[str, SnrStats] = {}
    for name, values in samples.items():
        if not values:
            continue
        ordered = sorted(values)
        result[name] = SnrStats(
            constellation=name,
            count=len(values),
            minimum=ordered[0],
            maximum=ordered[-1],
            mean=round(sum(values) / len(values), 1),
            median=round(percentile(values, 50), 1),
            p10=round(percentile(values, 10), 1),
            p90=round(percentile(values, 90), 1),
            weak_count=sum(1 for value in values if value < WEAK_SNR_DB_HZ),
        )
    return result


def satellites_over_time(fixes: Iterable[GGA]) -> list[tuple[float | None, int]]:
    """``(seconds of day, satellites used)`` for each epoch, in log order."""
    return [(fix.seconds_of_day, fix.num_sats) for fix in fixes]


def sats_by_constellation(blocks: Iterable[GSV]) -> dict[str, int]:
    """Highest satellites-in-view reported per talker, in first-seen order.

    GSV splits a constellation across several sentences that all repeat the same
    ``sats_in_view``; taking the maximum avoids double counting.

    >>> from nmea_toolkit.sentences import decode, parse_sentence
    >>> a = decode(parse_sentence("$GPGSV,3,1,11,05,42,081,45,12,31,132,44,15,20,300,30,18,11,210,25"))
    >>> b = decode(parse_sentence("$GPGSV,3,3,11,24,05,055,21"))
    >>> sats_by_constellation([a, b])
    {'GP': 11}
    """
    result: dict[str, int] = {}
    for block in blocks:
        name = block.talker or "??"
        result[name] = max(result.get(name, 0), block.sats_in_view)
    return result


def build_summary(sentences: Sequence[Sentence], *, non_nmea_lines: int = 0) -> Summary:
    """Count frames, checksum verdicts and the sentence/talker mix in one pass.

    ``non_nmea_lines`` is the number of raw lines the framer rejected, which only
    the caller knows because it holds the unframed input.
    """
    return Summary(
        sentences=len(sentences),
        decoded=sum(1 for sentence in sentences if decode(sentence) is not None),
        invalid_checksums=sum(1 for sentence in sentences if sentence.has_checksum and not sentence.checksum_ok),
        unchecked=sum(1 for sentence in sentences if not sentence.has_checksum),
        non_nmea_lines=non_nmea_lines,
        by_kind=sentence_counts(sentences),
        by_talker=talker_counts(sentences),
    )
