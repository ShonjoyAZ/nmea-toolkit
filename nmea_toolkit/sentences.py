"""NMEA 0183 framing and sentence decoding.

A receiver on a machine streams plain text over a serial port::

    $GNGGA,081500.00,2241.59801,S,11747.29802,E,4,18,0.68,712.401,M,32.118,M,,0042*6B

Everything here follows from three properties of that line:

* the address field carries a two character talker (``GN``, ``GP``, ``GL``, ...)
  followed by the three character sentence identifier (``GGA``, ``RMC``, ...);
* latitude and longitude are ``ddmm.mmmm`` / ``dddmm.mmmm``, *not* decimal
  degrees, and the hemisphere sits in the next field;
* the trailing ``*hh`` is the XOR of every character between ``$`` and ``*``.

Field logs are never as clean as the standard.  :func:`parse_sentence` therefore
tolerates a timestamp or log-level prefix in front of ``$``, ``\\r``-only line
endings, blank lines, unterminated lines without a checksum, receiver banner
lines and interleaved proprietary sentences (``$PGRME``, ``$PUBX,00``).  Lines
that are not NMEA at all come back as ``None`` and are counted by the caller.

:func:`decode` turns a :class:`Sentence` into one of the sentence dataclasses.
Latitude and longitude reach those dataclasses as signed decimal degrees, so a
southern or western fix is negative by the time any other module sees it.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

__all__ = [
    "MAX_SENTENCE_LENGTH",
    "TALKER_NAMES",
    "Decoded",
    "GGA",
    "GLL",
    "GSA",
    "GSV",
    "RMC",
    "Satellite",
    "Sentence",
    "VTG",
    "ZDA",
    "build_sentence",
    "checksum",
    "decode",
    "elapsed_seconds",
    "iter_sentences",
    "parse_coordinate",
    "parse_sentence",
    "split_address",
]

#: NMEA 0183 caps a standard sentence at 82 characters; proprietary payloads
#: such as u-blox ``$PUBX,00`` run longer, so the accepted ceiling is generous.
MAX_SENTENCE_LENGTH = 200

#: Talker identifiers seen on multi-constellation receivers.
TALKER_NAMES: dict[str, str] = {
    "GP": "GPS",
    "GL": "GLONASS",
    "GA": "Galileo",
    "GB": "BeiDou",
    "BD": "BeiDou",
    "GQ": "QZSS",
    "GI": "NavIC",
    "GN": "GNSS",
    "P": "proprietary",
}

_HEX = frozenset("0123456789abcdefABCDEF")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def checksum(body: str) -> int:
    """Return the NMEA XOR checksum of ``body`` (the text between ``$`` and ``*``).

    >>> checksum("GPGLL,4916.45,N,12311.12,W,225444,A")
    49
    """
    value = 0
    for char in body:
        value ^= ord(char)
    return value


def build_sentence(body: str) -> str:
    """Assemble ``body`` into a complete, correctly checksummed sentence.

    ``body`` excludes the leading ``$`` and the trailing ``*hh``.

    >>> build_sentence("GPGLL,4916.45,N,12311.12,W,225444,A")
    '$GPGLL,4916.45,N,12311.12,W,225444,A*31'
    """
    return f"${body}*{checksum(body):02X}"


def split_address(body: str) -> tuple[str, str, tuple[str, ...]]:
    """Split a sentence body into ``(talker, identifier, data fields)``.

    A proprietary address (``PGRME``, ``PUBX``) reports talker ``P`` and the
    remaining characters as the identifier, because the two-character talker
    convention does not apply to them.

    >>> split_address("GNGGA,081500.00,2241.59801,S")
    ('GN', 'GGA', ('081500.00', '2241.59801', 'S'))
    >>> split_address("PUBX,00,081500.00")
    ('P', 'UBX', ('00', '081500.00'))
    """
    address, _, rest = body.partition(",")
    fields = tuple(rest.split(",")) if rest else ()
    # Proprietary first: "$P" + a three or four character manufacturer code, and
    # no standard talker begins with P.
    if address[:1].upper() == "P" and len(address) in (4, 5):
        return "P", address[1:].upper(), fields
    if len(address) == 5:
        return address[:2].upper(), address[2:].upper(), fields
    return "", address.upper(), fields


@dataclass(frozen=True, slots=True)
class Sentence:
    """One framed NMEA line, before any interpretation of its fields."""

    raw: str
    address: str
    talker: str
    identifier: str
    fields: tuple[str, ...]
    checksum: int | None
    checksum_ok: bool

    @property
    def kind(self) -> str:
        """Short sentence identifier, e.g. ``GGA``."""
        return self.identifier

    @property
    def is_proprietary(self) -> bool:
        """True for vendor sentences such as ``$PGRME`` or ``$PUBX,00``."""
        return self.talker == "P"

    @property
    def talker_name(self) -> str:
        """Human name of the talker, e.g. ``GLONASS`` for ``GL``."""
        return TALKER_NAMES.get(self.talker, self.talker or "unknown")

    @property
    def has_checksum(self) -> bool:
        """True when the line carried a ``*hh`` suffix at all."""
        return self.checksum is not None

    @property
    def status(self) -> str:
        """``ok``, ``bad checksum`` or ``unchecked`` for rendering."""
        if self.checksum is None:
            return "unchecked"
        return "ok" if self.checksum_ok else "bad checksum"

    def field(self, index: int) -> str:
        """Field ``index`` or an empty string when the sentence is shorter."""
        return self.fields[index] if index < len(self.fields) else ""


def parse_sentence(line: str) -> Sentence | None:
    """Frame one log line, or return ``None`` when it is not NMEA.

    Anything before the first ``$`` or ``!`` is discarded, which covers loggers
    that prefix each sentence with a wall-clock timestamp.  A missing checksum is
    not fatal: the sentence is returned with ``checksum`` set to ``None`` so a
    caller can tell "not verifiable" from "verifiably wrong".
    """
    text = line.strip(" \t\r\n\x00")
    if not text:
        return None
    starts = [index for index in (text.find("$"), text.find("!")) if index >= 0]
    if not starts:
        return None
    text = text[min(starts) :].strip()
    if len(text) > MAX_SENTENCE_LENGTH or _CONTROL.search(text):
        return None
    sentinel = text[0]
    body, star, trailer = text[1:].partition("*")
    if not body or sentinel not in "$!":
        return None
    computed = checksum(body)
    value: int | None = None
    if star:
        digits = trailer[:2]
        if len(digits) == 2 and all(char in _HEX for char in digits):
            value = int(digits, 16)
    talker, identifier, fields = split_address(body)
    if not identifier:
        return None
    return Sentence(
        raw=text,
        address=body.partition(",")[0].upper(),
        talker=talker,
        identifier=identifier,
        fields=fields,
        checksum=value,
        checksum_ok=value is not None and value == computed,
    )


def iter_sentences(lines: Iterable[str]) -> Iterator[Sentence]:
    """Yield every sentence that frames correctly, skipping everything else."""
    for line in lines:
        sentence = parse_sentence(line)
        if sentence is not None:
            yield sentence


def parse_coordinate(value: str, hemisphere: str) -> float | None:
    """Convert a NMEA ``ddmm.mmmm`` field to signed decimal degrees.

    An empty field means the receiver has no position, so ``None`` comes back.
    ``S`` and ``W`` negate the result.  A field whose minutes exceed 60 is
    corrupt rather than empty, and raises :class:`ValueError` so a caller can
    count it instead of silently plotting a point in the wrong place.

    >>> parse_coordinate("2241.59801", "S")
    -22.69330016666667
    >>> parse_coordinate("", "") is None
    True
    """
    if not value or not hemisphere:
        return None
    hem = hemisphere.strip().upper()
    if hem not in {"N", "S", "E", "W"}:
        raise ValueError(f"bad hemisphere {hemisphere!r}")
    if hem in {"E", "W"} and len(value.split(".")[0]) > 5:
        raise ValueError(f"bad longitude field {value!r}")
    try:
        raw = float(value)
    except ValueError:
        return None
    if raw < 0:
        raise ValueError(f"bad coordinate field {value!r}")
    degrees = int(raw // 100)
    minutes = raw - degrees * 100.0
    if minutes >= 60.0:
        raise ValueError(f"minutes out of range in {value!r}")
    decimal = degrees + minutes / 60.0
    return -decimal if hem in {"S", "W"} else decimal


def _text(fields: tuple[str, ...], index: int) -> str:
    """Field ``index`` of ``fields``, or ``""`` when absent."""
    return fields[index] if index < len(fields) else ""


def _float(fields: tuple[str, ...], index: int) -> float | None:
    """Parse a float field, returning ``None`` for empty or unparseable text."""
    value = _text(fields, index).strip()
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _int(fields: tuple[str, ...], index: int) -> int | None:
    """Parse an integer field, tolerating a trailing ``.0``."""
    value = _float(fields, index)
    return None if value is None else int(value)


def _time(fields: tuple[str, ...], index: int) -> dt.time | None:
    """Parse ``hhmmss.ss`` UTC into a :class:`datetime.time`."""
    value = _text(fields, index).strip()
    if not value:
        return None
    whole, _, fraction = value.partition(".")
    if not whole.isdigit() or len(whole) < 4:
        return None
    hours, minutes = int(whole[:2]), int(whole[2:4])
    seconds = int(whole[4:6]) if len(whole) >= 6 else 0
    micro = 0
    if fraction:
        digits = (fraction + "000000")[:6]
        if digits.isdigit():
            micro = int(digits)
    if hours > 23 or minutes > 59 or seconds > 60:
        return None
    return dt.time(hours, minutes, min(seconds, 59), micro)


def _date(fields: tuple[str, ...], index: int) -> dt.date | None:
    """Parse ``ddmmyy`` UTC into a :class:`datetime.date`, century resolved."""
    value = _text(fields, index).strip()
    if len(value) != 6 or not value.isdigit():
        return None
    day, month, year = int(value[:2]), int(value[2:4]), int(value[4:])
    full_year = 1900 + year if year >= 80 else 2000 + year
    try:
        return dt.date(full_year, month, day)
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class GGA:
    """Fix data: ``$--GGA``.

    Empty ``lat``/``lon`` is how a receiver says "no position", and
    ``fix_quality`` 0 says the same thing in the fix field.
    """

    time: dt.time | None
    lat: float | None
    lon: float | None
    fix_quality: int
    num_sats: int
    hdop: float | None
    altitude: float | None
    geoid_separation: float | None
    station_id: str = ""
    talker: str = ""

    @property
    def has_fix(self) -> bool:
        """True when the receiver reports a usable position."""
        return self.fix_quality > 0 and self.lat is not None and self.lon is not None

    @property
    def seconds_of_day(self) -> float | None:
        """UTC seconds since midnight, or ``None`` when the time was absent."""
        return None if self.time is None else seconds_of_day(self.time)


@dataclass(frozen=True, slots=True)
class RMC:
    """Recommended minimum data: ``$--RMC``.

    ``status`` is ``A`` (valid) or ``V`` (void).  ``mode`` is the NMEA 2.3+
    navigation mode: ``N`` no fix, ``A`` autonomous, ``D`` differential,
    ``P`` precise, ``R`` RTK fixed, ``F`` RTK float, ``E`` estimated.
    """

    time: dt.time | None
    status: str
    lat: float | None
    lon: float | None
    speed_kn: float | None
    course: float | None
    date: dt.date | None
    mode: str = ""
    talker: str = ""

    @property
    def is_valid(self) -> bool:
        """True when the RMC status field is ``A``."""
        return self.status.upper() == "A"

    @property
    def seconds_of_day(self) -> float | None:
        """UTC seconds since midnight, or ``None`` when the time was absent."""
        return None if self.time is None else seconds_of_day(self.time)

    @property
    def timestamp(self) -> dt.datetime | None:
        """Combined UTC date and time, when both fields were present."""
        if self.date is None or self.time is None:
            return None
        return dt.datetime.combine(self.date, self.time)


@dataclass(frozen=True, slots=True)
class GSA:
    """DOP and active satellites: ``$--GSA``.

    ``fix_type`` is 1 (no fix), 2 (2D) or 3 (3D).
    """

    mode: str
    fix_type: int
    satellites: tuple[int, ...]
    pdop: float | None
    hdop: float | None
    vdop: float | None
    system_id: int | None = None
    talker: str = ""

    @property
    def is_3d(self) -> bool:
        """True when the receiver reports a 3D fix."""
        return self.fix_type == 3


@dataclass(frozen=True, slots=True)
class Satellite:
    """One satellite as reported in a GSV block."""

    prn: int
    elevation: int | None
    azimuth: int | None
    snr: int | None


@dataclass(frozen=True, slots=True)
class GSV:
    """Satellites in view: ``$--GSV``.

    A constellation is spread over ``num_messages`` GSV sentences, each carrying
    up to four satellites, so ``msg_num`` and ``num_messages`` are what makes a
    block of GSV lines into one snapshot.
    """

    talker: str
    num_messages: int
    msg_num: int
    sats_in_view: int
    satellites: tuple[Satellite, ...]
    signal_id: int | None = None

    @property
    def payload_count(self) -> int:
        """Number of satellites actually described in this sentence."""
        return len(self.satellites)


@dataclass(frozen=True, slots=True)
class VTG:
    """Course and speed over ground: ``$--VTG``."""

    course: float | None
    speed_kn: float | None
    speed_kmh: float | None
    mode: str = ""
    talker: str = ""


@dataclass(frozen=True, slots=True)
class ZDA:
    """UTC date and time plus the receiver's local zone offset: ``$--ZDA``."""

    time: dt.time | None
    date: dt.date | None
    local_hour_offset: int | None
    local_minute_offset: int | None
    talker: str = ""

    @property
    def timestamp(self) -> dt.datetime | None:
        """Combined UTC date and time, when both fields were present."""
        if self.date is None or self.time is None:
            return None
        return dt.datetime.combine(self.date, self.time)


@dataclass(frozen=True, slots=True)
class GLL:
    """Geographic position, latitude/longitude: ``$--GLL``."""

    lat: float | None
    lon: float | None
    time: dt.time | None
    status: str
    mode: str = ""
    talker: str = ""

    @property
    def is_valid(self) -> bool:
        """True when the status field is ``A``."""
        return self.status.upper() == "A"


Decoded = GGA | RMC | GSA | GSV | VTG | ZDA | GLL


def seconds_of_day(value: dt.time) -> float:
    """``value`` as seconds since midnight, keeping microseconds."""
    return (
        value.hour * 3600.0
        + value.minute * 60.0
        + value.second
        + value.microsecond / 1_000_000.0
    )


def decode_gga(sentence: Sentence) -> GGA | None:
    """Decode a GGA sentence; ``None`` when it is too short to be one."""
    fields = sentence.fields
    if len(fields) < 6:
        return None
    lat = parse_coordinate(_text(fields, 1), _text(fields, 2)) if _text(fields, 1) else None
    lon = parse_coordinate(_text(fields, 3), _text(fields, 4)) if _text(fields, 3) else None
    return GGA(
        time=_time(fields, 0),
        lat=lat,
        lon=lon,
        fix_quality=_int(fields, 5) or 0,
        num_sats=_int(fields, 6) or 0,
        hdop=_float(fields, 7),
        altitude=_float(fields, 8),
        geoid_separation=_float(fields, 10),
        station_id=_text(fields, 13).strip(),
        talker=sentence.talker,
    )


def decode_rmc(sentence: Sentence) -> RMC | None:
    """Decode an RMC sentence; ``None`` when it is too short to be one."""
    fields = sentence.fields
    if len(fields) < 7:
        return None
    lat = parse_coordinate(_text(fields, 2), _text(fields, 3)) if _text(fields, 2) else None
    lon = parse_coordinate(_text(fields, 4), _text(fields, 5)) if _text(fields, 4) else None
    return RMC(
        time=_time(fields, 0),
        status=_text(fields, 1).strip().upper(),
        lat=lat,
        lon=lon,
        speed_kn=_float(fields, 6),
        course=_float(fields, 7),
        date=_date(fields, 8),
        mode=_text(fields, 11).strip().upper(),
        talker=sentence.talker,
    )


def decode_gsa(sentence: Sentence) -> GSA | None:
    """Decode a GSA sentence; ``None`` when it is too short to be one."""
    fields = sentence.fields
    if len(fields) < 3:
        return None
    satellites: list[int] = []
    for index in range(2, 14):
        prn = _int(fields, index)
        if prn:
            satellites.append(prn)
    return GSA(
        mode=_text(fields, 0).strip().upper(),
        fix_type=_int(fields, 1) or 1,
        satellites=tuple(satellites),
        pdop=_float(fields, 14),
        hdop=_float(fields, 15),
        vdop=_float(fields, 16),
        system_id=_int(fields, 17),
        talker=sentence.talker,
    )


def decode_gsv(sentence: Sentence) -> GSV | None:
    """Decode a GSV sentence; ``None`` when it is too short to be one."""
    fields = sentence.fields
    if len(fields) < 3:
        return None
    satellites: list[Satellite] = []
    for slot in range(4):
        base = 3 + slot * 4
        prn = _int(fields, base)
        if not prn:
            continue
        satellites.append(
            Satellite(
                prn=prn,
                elevation=_int(fields, base + 1),
                azimuth=_int(fields, base + 2),
                snr=_int(fields, base + 3),
            )
        )
    signal = _int(fields, 19)
    return GSV(
        talker=sentence.talker,
        num_messages=_int(fields, 0) or 1,
        msg_num=_int(fields, 1) or 1,
        sats_in_view=_int(fields, 2) or 0,
        satellites=tuple(satellites),
        signal_id=signal,
    )


def decode_vtg(sentence: Sentence) -> VTG | None:
    """Decode a VTG sentence; ``None`` when it is too short to be one."""
    fields = sentence.fields
    if len(fields) < 3:
        return None
    return VTG(
        course=_float(fields, 0),
        speed_kn=_float(fields, 4),
        speed_kmh=_float(fields, 6),
        mode=_text(fields, 8).strip().upper(),
        talker=sentence.talker,
    )


def decode_zda(sentence: Sentence) -> ZDA | None:
    """Decode a ZDA sentence; ``None`` when the date fields are unusable."""
    fields = sentence.fields
    if len(fields) < 4:
        return None
    day, month, year = (_int(fields, 1), _int(fields, 2), _int(fields, 3))
    date: dt.date | None = None
    if day and month and year:
        try:
            date = dt.date(year, month, day)
        except ValueError:
            date = None
    return ZDA(
        time=_time(fields, 0),
        date=date,
        local_hour_offset=_int(fields, 4),
        local_minute_offset=_int(fields, 5),
        talker=sentence.talker,
    )


def decode_gll(sentence: Sentence) -> GLL | None:
    """Decode a GLL sentence; ``None`` when it is too short to be one."""
    fields = sentence.fields
    if len(fields) < 6:
        return None
    lat = parse_coordinate(_text(fields, 0), _text(fields, 1)) if _text(fields, 0) else None
    lon = parse_coordinate(_text(fields, 2), _text(fields, 3)) if _text(fields, 2) else None
    return GLL(
        lat=lat,
        lon=lon,
        time=_time(fields, 4),
        status=_text(fields, 5).strip().upper(),
        mode=_text(fields, 6).strip().upper(),
        talker=sentence.talker,
    )


_DECODERS = {
    "GGA": decode_gga,
    "RMC": decode_rmc,
    "GSA": decode_gsa,
    "GSV": decode_gsv,
    "VTG": decode_vtg,
    "ZDA": decode_zda,
    "GLL": decode_gll,
}


def decode(sentence: Sentence) -> Decoded | None:
    """Decode ``sentence`` according to its identifier.

    Sentences with a failed checksum are decoded anyway; the caller decides
    whether to trust them.  Identifiers this toolkit does not interpret (``GNS``,
    ``TXT``, vendor sentences) return ``None``.
    """
    decoder = _DECODERS.get(sentence.identifier)
    if decoder is None:
        return None
    return decoder(sentence)


def elapsed_seconds(times: Iterable[float | None]) -> list[float | None]:
    """Unwrap seconds-of-day into a monotonic series, handling midnight.

    A receiver that logs across 00:00 UTC reports times that jump backwards.
    Each backwards step larger than twelve hours is treated as a date roll-over
    and adds 86 400 s, so gap detection does not invent a 24-hour hole.
    """
    result: list[float | None] = []
    offset = 0.0
    previous: float | None = None
    for value in times:
        if value is None:
            result.append(None)
            continue
        current = value + offset
        if previous is not None and current < previous - 43_200.0:
            offset += 86_400.0
            current = value + offset
        result.append(current)
        previous = current
    return result
