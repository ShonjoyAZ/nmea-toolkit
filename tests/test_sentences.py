"""Tests for nmea_toolkit.sentences: framing, checksums and decoding."""

from __future__ import annotations

import datetime as dt
import unittest

from nmea_toolkit.sentences import (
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
    elapsed_seconds,
    iter_sentences,
    parse_coordinate,
    parse_sentence,
    split_address,
)

from . import decoded_of, lines_of, sentences_of

GGA_LINE = "$GNGGA,081500.00,2241.59800,S,11747.29800,E,4,32,0.68,712.401,M,32.118,M,,0042*51"


def decode_one(line: str):
    """Frame and decode a single line, asserting it was not rejected."""
    sentence = parse_sentence(line)
    assert sentence is not None, line
    return decode(sentence)


class ChecksumTests(unittest.TestCase):
    def test_known_sentence_checksum(self) -> None:
        self.assertEqual(checksum("GPGLL,4916.45,N,12311.12,W,225444,A"), 0x31)

    def test_build_sentence_round_trips(self) -> None:
        line = build_sentence("GNGGA,081500.00,2241.59800,S,11747.29800,E,4,32,0.68,712.401,M,32.118,M,,0042")
        self.assertTrue(line.startswith("$"))
        self.assertTrue(line.endswith("*51"))
        sentence = parse_sentence(line)
        assert sentence is not None
        self.assertTrue(sentence.checksum_ok)

    def test_checksum_is_xor_of_body(self) -> None:
        body = "GPRMC,081500.00,A"
        expected = 0
        for char in body:
            expected ^= ord(char)
        self.assertEqual(checksum(body), expected)


class SplitAddressTests(unittest.TestCase):
    def test_five_character_address(self) -> None:
        talker, identifier, fields = split_address("GNGGA,081500.00,2241.59800,S")
        self.assertEqual((talker, identifier), ("GN", "GGA"))
        self.assertEqual(fields, ("081500.00", "2241.59800", "S"))

    def test_proprietary_four_character_address(self) -> None:
        talker, identifier, fields = split_address("PUBX,00,081500.00")
        self.assertEqual((talker, identifier), ("P", "UBX"))
        self.assertEqual(fields, ("00", "081500.00"))

    def test_proprietary_five_character_address(self) -> None:
        talker, identifier, _ = split_address("PGRME,1.5,M,2.0,M,2.5,M")
        self.assertEqual((talker, identifier), ("P", "GRME"))

    def test_three_character_address_has_no_talker(self) -> None:
        talker, identifier, fields = split_address("GGA,1,2,3")
        self.assertEqual((talker, identifier), ("", "GGA"))
        self.assertEqual(fields, ("1", "2", "3"))

    def test_address_without_fields(self) -> None:
        self.assertEqual(split_address("GPGLL"), ("GP", "GLL", ()))


