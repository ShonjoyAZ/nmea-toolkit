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


class ParseSentenceTests(unittest.TestCase):
    def test_valid_sentence(self) -> None:
        sentence = parse_sentence(GGA_LINE)
        assert sentence is not None
        self.assertEqual(sentence.talker, "GN")
        self.assertEqual(sentence.identifier, "GGA")
        self.assertTrue(sentence.checksum_ok)
        self.assertEqual(sentence.status, "ok")
        self.assertEqual(sentence.talker_name, "GNSS")
        self.assertEqual(len(sentence.fields), 14)

    def test_trailing_carriage_return_is_stripped(self) -> None:
        sentence = parse_sentence(GGA_LINE + "\r")
        assert sentence is not None
        self.assertTrue(sentence.checksum_ok)
        self.assertEqual(sentence.raw, GGA_LINE)

    def test_logger_timestamp_prefix_is_discarded(self) -> None:
        sentence = parse_sentence("2024-05-11T08:15:00Z " + GGA_LINE)
        assert sentence is not None
        self.assertTrue(sentence.checksum_ok)

    def test_bad_checksum_is_reported_not_hidden(self) -> None:
        sentence = parse_sentence(GGA_LINE[:-2] + "00")
        assert sentence is not None
        self.assertFalse(sentence.checksum_ok)
        self.assertEqual(sentence.status, "bad checksum")

    def test_missing_checksum_is_unchecked(self) -> None:
        sentence = parse_sentence(GGA_LINE.split("*")[0])
        assert sentence is not None
        self.assertIsNone(sentence.checksum)
        self.assertFalse(sentence.has_checksum)
        self.assertEqual(sentence.status, "unchecked")

    def test_blank_and_noise_lines_are_rejected(self) -> None:
        for line in ("", "   ", "\r", "# a log comment", "u-blox ZED-F9P SW 1.32", "$"):
            self.assertIsNone(parse_sentence(line), line)

    def test_vendor_sentence_is_flagged_proprietary(self) -> None:
        sentence = parse_sentence(build_sentence("PGRME,1.5,M,2.0,M,2.5,M"))
        assert sentence is not None
        self.assertTrue(sentence.is_proprietary)
        self.assertEqual(sentence.identifier, "GRME")

    def test_control_characters_reject_the_line(self) -> None:
        self.assertIsNone(parse_sentence("$GPGGA,0815\x0100.00*3F"))

    def test_over_long_line_is_rejected(self) -> None:
        self.assertIsNone(parse_sentence("$" + "G" * 400))

    def test_field_helper_is_safe_past_the_end(self) -> None:
        sentence = parse_sentence(build_sentence("GPGLL,1,2"))
        assert sentence is not None
        self.assertEqual(sentence.field(1), "2")
        self.assertEqual(sentence.field(9), "")

    def test_iter_sentences_skips_junk(self) -> None:
        lines = ["banner", "", GGA_LINE, "noise"]
        found = list(iter_sentences(lines))
        self.assertEqual(len(found), 1)
        self.assertIsInstance(found[0], Sentence)


class CoordinateTests(unittest.TestCase):
    def test_northern_eastern(self) -> None:
        self.assertAlmostEqual(parse_coordinate("4916.45", "N"), 49.2741666667, places=6)
        self.assertAlmostEqual(parse_coordinate("12311.12", "E"), 123.1853333333, places=6)

    def test_southern_western_are_negative(self) -> None:
        self.assertAlmostEqual(parse_coordinate("2241.59800", "S"), -22.6933, places=4)
        self.assertAlmostEqual(parse_coordinate("11747.29800", "W"), -117.7883, places=4)

    def test_empty_field_means_no_fix(self) -> None:
        self.assertIsNone(parse_coordinate("", "S"))
        self.assertIsNone(parse_coordinate("2241.59800", ""))

    def test_unparseable_text_returns_none(self) -> None:
        self.assertIsNone(parse_coordinate("abc", "N"))

    def test_bad_hemisphere_raises(self) -> None:
        with self.assertRaises(ValueError):
            parse_coordinate("2241.59800", "Q")

    def test_minutes_out_of_range_raises(self) -> None:
        with self.assertRaises(ValueError):
            parse_coordinate("2275.00000", "S")

    def test_impossible_longitude_raises(self) -> None:
        with self.assertRaises(ValueError):
            parse_coordinate("117475.00000", "E")


class GgaTests(unittest.TestCase):
    def test_decode_clean_fix(self) -> None:
        gga = decode_one(GGA_LINE)
        self.assertIsInstance(gga, GGA)
        assert isinstance(gga, GGA)
        self.assertEqual(gga.time, dt.time(8, 15, 0))
        self.assertAlmostEqual(gga.lat or 0.0, -22.6933, places=4)
        self.assertAlmostEqual(gga.lon or 0.0, 117.7883, places=4)
        self.assertEqual(gga.fix_quality, 4)
        self.assertEqual(gga.num_sats, 32)
        self.assertAlmostEqual(gga.hdop or 0.0, 0.68)
        self.assertAlmostEqual(gga.altitude or 0.0, 712.401)
        self.assertAlmostEqual(gga.geoid_separation or 0.0, 32.118)
        self.assertEqual(gga.station_id, "0042")
        self.assertTrue(gga.has_fix)
        self.assertAlmostEqual(gga.seconds_of_day or 0.0, 29700.0)

    def test_no_fix_has_no_position(self) -> None:
        gga = decode_one("$GNGGA,081500.00,,,,,0,00,99.99,,,,,,*74")
        assert isinstance(gga, GGA)
        self.assertIsNone(gga.lat)
        self.assertIsNone(gga.lon)
        self.assertEqual(gga.fix_quality, 0)
        self.assertFalse(gga.has_fix)

    def test_short_sentence_is_not_decoded(self) -> None:
        sentence = parse_sentence(build_sentence("GPGGA,1,2"))
        assert sentence is not None
        self.assertIsNone(decode(sentence))


class RmcTests(unittest.TestCase):
    def test_active_status(self) -> None:
        rmc = decode_one("$GNRMC,081500.00,A,2241.59800,S,11747.29800,E,3.33,187.60,110524,0.8,E,R,S*50")
        assert isinstance(rmc, RMC)
        self.assertTrue(rmc.is_valid)
        self.assertEqual(rmc.status, "A")
        self.assertEqual(rmc.mode, "R")
        self.assertAlmostEqual(rmc.speed_kn or 0.0, 3.33)
        self.assertAlmostEqual(rmc.course or 0.0, 187.60)
        self.assertEqual(rmc.date, dt.date(2024, 5, 11))
        self.assertEqual(rmc.timestamp, dt.datetime(2024, 5, 11, 8, 15, 0))

    def test_void_status_is_not_valid(self) -> None:
        rmc = decode_one("$GNRMC,081500.00,V,,,,,0.00,0.00,110524,,N,V*3A")
        assert isinstance(rmc, RMC)
        self.assertFalse(rmc.is_valid)
        self.assertIsNone(rmc.lat)
        # The date and time are still present; only the position is void.
        self.assertIsNotNone(rmc.timestamp)

    def test_two_digit_year_century_rule(self) -> None:
        rmc = decode_one(build_sentence("GPRMC,120000.00,A,4916.45,N,12311.12,W,0.00,0.00,010199,0.0,E,A,S"))
        assert isinstance(rmc, RMC)
        self.assertEqual(rmc.date, dt.date(1999, 1, 1))

    def test_unparseable_date_is_none(self) -> None:
        rmc = decode_one(build_sentence("GPRMC,120000.00,A,4916.45,N,12311.12,W,0.00,0.00,311399,0.0,E,A,S"))
        assert isinstance(rmc, RMC)
        self.assertIsNone(rmc.date)


class GsaTests(unittest.TestCase):
    def test_multi_constellation_active_set(self) -> None:
        gsa = decode_one("$GPGSA,A,3,05,12,15,18,24,29,31,02,06,09,17,,0.95,0.68,0.66,1*12")
        assert isinstance(gsa, GSA)
        self.assertEqual(gsa.mode, "A")
        self.assertEqual(gsa.fix_type, 3)
        self.assertTrue(gsa.is_3d)
        self.assertEqual(gsa.satellites, (5, 12, 15, 18, 24, 29, 31, 2, 6, 9, 17))
        self.assertAlmostEqual(gsa.hdop or 0.0, 0.68)
        self.assertAlmostEqual(gsa.vdop or 0.0, 0.66)
        self.assertEqual(gsa.system_id, 1)

    def test_no_fix_gsa(self) -> None:
        gsa = decode_one("$GNGSA,A,1,,,,,,,,,,,,,99.99,99.99,99.99,1*33")
        assert isinstance(gsa, GSA)
        self.assertEqual(gsa.fix_type, 1)
        self.assertEqual(gsa.satellites, ())
        self.assertAlmostEqual(gsa.pdop or 0.0, 99.99)


class GsvTests(unittest.TestCase):
    def test_four_satellite_block(self) -> None:
        gsv = decode_one("$GPGSV,3,1,11,05,42,081,45,12,31,132,44,15,20,300,38,18,11,210,29,1*63")
        assert isinstance(gsv, GSV)
        self.assertEqual(gsv.talker, "GP")
        self.assertEqual(gsv.num_messages, 3)
        self.assertEqual(gsv.msg_num, 1)
        self.assertEqual(gsv.sats_in_view, 11)
        self.assertEqual(gsv.payload_count, 4)
        self.assertEqual(gsv.signal_id, 1)
        self.assertEqual(gsv.satellites[0], Satellite(prn=5, elevation=42, azimuth=81, snr=45))
        self.assertEqual(gsv.satellites[3].snr, 29)

    def test_partial_block_and_missing_snr(self) -> None:
        gsv = decode_one("$GPGSV,1,1,04,05,42,081,45,12,31,132,44,15,20,300,38,18,11,210,,1*6E")
        assert isinstance(gsv, GSV)
        self.assertEqual(gsv.payload_count, 4)
        self.assertIsNone(gsv.satellites[3].snr)

    def test_short_block(self) -> None:
        gsv = decode_one(build_sentence("GPGSV,1,1,02,05,42,081,45"))
        assert isinstance(gsv, GSV)
        self.assertEqual(gsv.payload_count, 1)


class VtgZdaGllTests(unittest.TestCase):
    def test_vtg(self) -> None:
        vtg = decode_one("$GNVTG,187.60,T,,M,6.48,N,12.00,K,A*12")
        assert isinstance(vtg, VTG)
        self.assertAlmostEqual(vtg.course or 0.0, 187.60)
        self.assertAlmostEqual(vtg.speed_kn or 0.0, 6.48)
        self.assertAlmostEqual(vtg.speed_kmh or 0.0, 12.00)
        self.assertEqual(vtg.mode, "A")

    def test_zda(self) -> None:
        zda = decode_one("$GNZDA,081500.00,11,05,2024,00,00*75")
        assert isinstance(zda, ZDA)
        self.assertEqual(zda.time, dt.time(8, 15, 0))
        self.assertEqual(zda.date, dt.date(2024, 5, 11))
        self.assertEqual(zda.local_hour_offset, 0)
        self.assertEqual(zda.timestamp, dt.datetime(2024, 5, 11, 8, 15, 0))

    def test_zda_rejects_impossible_date(self) -> None:
        zda = decode_one(build_sentence("GNZDA,081500.00,31,02,2024,00,00"))
        assert isinstance(zda, ZDA)
        self.assertIsNone(zda.date)
        self.assertIsNone(zda.timestamp)

    def test_gll(self) -> None:
        gll = decode_one("$GPGLL,2241.59800,S,11747.29800,E,081500.00,A,A*73")
        assert isinstance(gll, GLL)
        self.assertAlmostEqual(gll.lat or 0.0, -22.6933, places=4)
        self.assertTrue(gll.is_valid)
        self.assertEqual(gll.mode, "A")


class DispatchTests(unittest.TestCase):
    def test_unsupported_identifier_returns_none(self) -> None:
        sentence = parse_sentence(build_sentence("GNTXT,01,01,02,u-blox ag - www.u-blox.com"))
        assert sentence is not None
        self.assertIsNone(decode(sentence))


class ElapsedSecondsTests(unittest.TestCase):
    def test_monotonic_series_is_unchanged(self) -> None:
        self.assertEqual(elapsed_seconds([10.0, 11.0, 12.5]), [10.0, 11.0, 12.5])

    def test_midnight_rollover_adds_a_day(self) -> None:
        result = elapsed_seconds([86_399.0, 0.5, 1.5])
        self.assertEqual(result, [86_399.0, 86_400.5, 86_401.5])

    def test_none_values_pass_through(self) -> None:
        self.assertEqual(elapsed_seconds([None, 5.0]), [None, 5.0])


class FixtureDecodeTests(unittest.TestCase):
    def test_clean_fixture_has_every_sentence_type(self) -> None:
        decoded = decoded_of("clean_fix.nmea")
        kinds = {type(item).__name__ for item in decoded}
        self.assertEqual(kinds, {"GGA", "RMC", "GSA", "GSV", "VTG", "ZDA"})

    def test_no_fix_fixture_has_no_positions(self) -> None:
        fixes = [item for item in decoded_of("no_fix.nmea") if isinstance(item, GGA)]
        self.assertEqual(len(fixes), 4)
        self.assertFalse(any(fix.has_fix for fix in fixes))

    def test_southern_fixture_is_negative_latitude(self) -> None:
        fixes = [item for item in decoded_of("southern_hemisphere.nmea") if isinstance(item, GGA)]
        self.assertTrue(fixes)
        self.assertTrue(all((fix.lat or 0.0) < 0 for fix in fixes))
        self.assertTrue(all((fix.lon or 0.0) > 0 for fix in fixes))

    def test_bad_checksum_fixture_marks_three_sentences(self) -> None:
        sentences = sentences_of("bad_checksum.nmea")
        bad = [item for item in sentences if item.has_checksum and not item.checksum_ok]
        unchecked = [item for item in sentences if not item.has_checksum]
        self.assertEqual(len(bad), 3)
        self.assertEqual(len(unchecked), 1)

    def test_mixed_vendor_fixture_frames_only_nmea(self) -> None:
        lines = lines_of("mixed_vendor.nmea")
        sentences = sentences_of("mixed_vendor.nmea")
        self.assertLess(len(sentences), len(lines))
        self.assertTrue(any(item.is_proprietary for item in sentences))

    def test_jitter_fixture_is_one_hertz(self) -> None:
        fixes = [item for item in decoded_of("jitter_stationary.nmea") if isinstance(item, GGA)]
        times = [fix.seconds_of_day for fix in fixes]
        self.assertEqual(len(fixes), 35)
        self.assertEqual(times[1] - times[0], 1.0)  # type: ignore[operator]


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
