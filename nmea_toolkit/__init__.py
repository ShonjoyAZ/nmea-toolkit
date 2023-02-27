"""nmea-toolkit - audit NMEA 0183 GNSS receiver logs from the command line.

Modules:

``sentences``  framing (talker/sentence split, XOR checksum) and the decoded
               GGA, RMC, GSA, GSV, VTG, ZDA and GLL dataclasses, including
               ``ddmm.mmmm`` to decimal-degree conversion
``quality``    fix-quality labels, dilution bands, satellite heuristics and the
               0-100 position-quality score
``track``      haversine distance, bearing, speed and climb profiles, gap and
               stationary-jitter detection
``stats``      percentiles, fix distribution, time to first fix, SNR spread
``render``     aligned tables, ASCII bars and sparklines, summary blocks
``cli``        the ``nmea-toolkit`` command line
"""

from __future__ import annotations

__version__ = "1.5.0"

PROG = "nmea-toolkit"

from .sentences import (  # noqa: E402
    GGA,
    GLL,
    GSA,
    GSV,
    RMC,
    Satellite,
    Sentence,
    VTG,
    ZDA,
    build_sentence,
    checksum,
    decode,
    parse_coordinate,
    parse_sentence,
)
from .quality import (  # noqa: E402
    QualityScore,
    dilution_category,
    dop_accuracy_table,
    estimated_accuracy,
    fix_label,
    quality_score,
    satellite_assessment,
    score_gga,
)
from .stats import (  # noqa: E402
    SnrStats,
    build_summary,
    fix_distribution,
    percentile,
    snr_distribution,
    time_to_first_fix,
)
from .track import (  # noqa: E402
    Point,
    bearing,
    find_gaps,
    haversine,
    points_from_gga,
    stationary_jitter,
    steps,
    total_distance,
)
from .render import (  # noqa: E402
    Style,
    sparkline,
    summary_block,
    table,
)

__all__ = [
    "PROG",
    "QualityScore",
    "SnrStats",
    "Style",
    "GGA",
    "GLL",
    "GSA",
    "GSV",
    "RMC",
    "Satellite",
    "Sentence",
    "VTG",
    "ZDA",
    "Point",
    "__version__",
    "bearing",
    "build_sentence",
    "build_summary",
    "checksum",
    "decode",
    "dilution_category",
    "dop_accuracy_table",
    "estimated_accuracy",
    "find_gaps",
    "fix_distribution",
    "fix_label",
    "haversine",
    "parse_coordinate",
    "parse_sentence",
    "percentile",
    "points_from_gga",
    "quality_score",
    "satellite_assessment",
    "score_gga",
    "snr_distribution",
    "sparkline",
    "stationary_jitter",
    "steps",
    "summary_block",
    "table",
    "time_to_first_fix",
    "total_distance",
]
