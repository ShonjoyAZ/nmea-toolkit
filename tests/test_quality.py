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


