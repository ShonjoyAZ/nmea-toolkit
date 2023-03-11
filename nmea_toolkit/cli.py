"""The ``nmea-toolkit`` command line.

Six subcommands read the same way on purpose - file in, aligned report out::

    nmea-toolkit summary --file clean_fix.nmea      # what the log contains
    nmea-toolkit parse   --file clean_fix.nmea      # sentence-by-sentence inventory
    nmea-toolkit track   --file clean_fix.nmea      # distance, speed, gaps, jitter
    nmea-toolkit quality --file clean_fix.nmea      # 0-100 score and DOP table
    nmea-toolkit sats    --file clean_fix.nmea      # satellites in view and SNRs
    nmea-toolkit decode  --file clean_fix.nmea      # every field of every sentence

Exit codes: ``0`` the audit found nothing to fix, ``1`` something needs
attention (a failed checksum, no usable fix, a gap longer than the threshold, or
stationary jitter), ``2`` a usage or I/O error.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from . import PROG, __version__
from .quality import (
    ACCURACY_UERE_M,
    dilution_category,
    dop_accuracy_table,
    estimated_accuracy,
    fix_label,
    position_grade,
    score_gga,
    satellite_assessment,
)
from .render import (
    Style,
    format_duration,
    format_metres,
    resolve_width,
    sparkline,
    summary_block,
    table,
)
from .sentences import (
    GGA,
    GLL,
    GSA,
    GSV,
    RMC,
    TALKER_NAMES,
    VTG,
    ZDA,
    Decoded,
    Sentence,
    decode,
    parse_sentence,
)
from .stats import (
    SnrStats,
    build_summary,
    fix_distribution,
    percentile,
    percentile_summary,
    sats_by_constellation,
    sentence_counts,
    snr_distribution,
    talker_counts,
    time_to_first_fix,
)
from .track import (
    Point,
    find_gaps,
    haversine,
    points_from_gga,
    points_from_rmc,
    stationary_jitter,
    steps,
    track_summary,
)

EXIT_OK = 0
EXIT_ISSUES = 1
EXIT_ERROR = 2

#: Seconds between fixes above which the log is reported as having a gap.
GAP_THRESHOLD_S = 5.0


@dataclass
class Analysis:
    """Everything the reports need, derived once from one file."""

    path: str
    lines: int = 0
    sentences: list[Sentence] = field(default_factory=list)
    decoded: list[Decoded] = field(default_factory=list)
    gga: list[GGA] = field(default_factory=list)
    rmc: list[RMC] = field(default_factory=list)
    gsa: list[GSA] = field(default_factory=list)
    gsv: list[GSV] = field(default_factory=list)
    vtg: list[VTG] = field(default_factory=list)
    zda: list[ZDA] = field(default_factory=list)
    gll: list[GLL] = field(default_factory=list)
    non_nmea: int = 0
    malformed: int = 0
    issues: list[str] = field(default_factory=list)

    @property
    def points(self) -> list[Point]:
        """Track points from GGA, falling back to RMC when there is no GGA."""
        if self.gga:
            return points_from_gga(self.gga)
        return points_from_rmc(self.rmc)

    @property
    def summary(self):
        """Counters over the framed sentences."""
        return build_summary(self.sentences, non_nmea_lines=self.non_nmea)

    @property
    def checksum_ok(self) -> bool:
        """True when every checksum-carrying sentence verified."""
        return all(sentence.checksum_ok for sentence in self.sentences if sentence.has_checksum)


def read_lines(path: str, max_lines: int | None = None) -> list[str]:
    """Read a log file, or stdin when ``path`` is ``-``.

    Universal newlines are used so a capture that separates records with a bare
    ``\\r`` (common when a serial logger is copied off an embedded box) still
    yields one sentence per line.
    """
    if path == "-":
        stream = sys.stdin
        text = stream.read()
    else:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if max_lines is not None and max_lines > 0:
        lines = lines[: max_lines]
    return lines


def analyse(path: str, max_lines: int | None = None) -> Analysis:
    """Frame, decode and audit one log file."""
    analysis = Analysis(path=path)
    lines = read_lines(path, max_lines)
    analysis.lines = len(lines)
    for line in lines:
        sentence = parse_sentence(line)
        if sentence is None:
            if line.strip():
                analysis.non_nmea += 1
            continue
        analysis.sentences.append(sentence)
        try:
            decoded = decode(sentence)
        except ValueError:
            analysis.malformed += 1
            continue
        if decoded is None:
            continue
        analysis.decoded.append(decoded)
        if isinstance(decoded, GGA):
            analysis.gga.append(decoded)
        elif isinstance(decoded, RMC):
            analysis.rmc.append(decoded)
        elif isinstance(decoded, GSA):
            analysis.gsa.append(decoded)
        elif isinstance(decoded, GSV):
            analysis.gsv.append(decoded)
        elif isinstance(decoded, VTG):
            analysis.vtg.append(decoded)
        elif isinstance(decoded, ZDA):
            analysis.zda.append(decoded)
        elif isinstance(decoded, GLL):
            analysis.gll.append(decoded)
    analysis.issues = audit(analysis)
    return analysis


def audit(analysis: Analysis) -> list[str]:
    """Collect the findings that make the process exit non-zero."""
    issues: list[str] = []
    bad = [s for s in analysis.sentences if s.has_checksum and not s.checksum_ok]
    if bad:
        issues.append(f"{len(bad)} sentence(s) failed checksum validation")
    if analysis.malformed:
        issues.append(f"{analysis.malformed} sentence(s) had unparseable coordinates")
    if analysis.gga and not any(fix.has_fix for fix in analysis.gga):
        issues.append("no usable fix in the whole log")
    if not analysis.gga and not analysis.rmc:
        issues.append("no GGA or RMC sentences found")
    points = analysis.points
    if points:
        gaps = find_gaps(points, GAP_THRESHOLD_S)
        if gaps:
            longest = max(gap.duration_s for gap in gaps)
            issues.append(f"{len(gaps)} gap(s) over {GAP_THRESHOLD_S:.0f} s, longest {format_duration(longest)}")
        jitter = stationary_jitter(points)
        if jitter:
            issues.append(f"{len(jitter)} stationary-jitter window(s) detected")
    return issues


def _write(text: str) -> None:
    """Print a report, tolerating a closed pipe."""
    try:
        print(text)
    except BrokenPipeError:  # pragma: no cover - depends on the consumer
        pass


def _emit_json(payload: dict) -> None:
    """Print a JSON document with a stable key order."""
    _write(json.dumps(payload, indent=2, sort_keys=False, default=str))


def _heading(command: str, path: str, style: Style, width: int) -> str:
    """A bold report heading: program, version, subcommand and file.

    Only the path is shortened when the line would not fit, so the program name
    and the subcommand stay readable on a narrow terminal.
    """
    prefix = f"{PROG} {__version__}  {command}  "
    room = max(12, width - len(prefix))
    shown = path if len(path) <= room else "..." + path[-(room - 3) :]
    return style.bold(prefix + shown)


def _pair(value: float | None, digits: int = 2, suffix: str = "") -> str:
    """Format an optional float, or ``-`` when missing."""
    if value is None:
        return "-"
    return f"{value:.{digits}f}{suffix}"


# ---------------------------------------------------------------------------
# parse
# ---------------------------------------------------------------------------


def render_parse(analysis: Analysis, *, width: int, style: Style, limit: int) -> str:
    """Sentence inventory: one row per framed sentence, in log order."""
    rows: list[list[str]] = []
    for index, sentence in enumerate(analysis.sentences[:limit], start=1):
        preview = ",".join(sentence.fields)
        if len(preview) > max(12, width - 46):
            preview = preview[: max(12, width - 46)] + "..."
        status = style.good(sentence.status) if sentence.checksum_ok else (
            style.dim(sentence.status) if not sentence.has_checksum else style.bad(sentence.status)
        )
        rows.append(
            [
                str(index),
                sentence.talker or "--",
                sentence.identifier,
                status,
                str(len(sentence.fields)),
                preview,
            ]
        )
    lines = [
        _heading("parse", analysis.path, style, width),
        "",
        table(
            ["#", "talker", "sentence", "checksum", "fields", "first fields"],
            rows,
            align=["<", "<", "<", "<", ">", "<"],
            max_width=width,
        ),
        "",
        f"{len(analysis.sentences)} sentence(s) framed from {analysis.lines} line(s);",
    ]
    counts = sentence_counts(analysis.sentences)
    lines.append("kinds: " + ", ".join(f"{kind} {count}" for kind, count in counts.items()))
    talkers = talker_counts(analysis.sentences)
    lines.append("talkers: " + ", ".join(f"{talker} {count}" for talker, count in talkers.items()))
    if analysis.non_nmea:
        lines.append(style.dim(f"{analysis.non_nmea} line(s) were not NMEA and were skipped"))
    if len(analysis.sentences) > limit:
        lines.append(style.dim(f"showing the first {limit} of {len(analysis.sentences)} sentences (--limit)"))
    return "\n".join(lines)


def command_parse(args: argparse.Namespace) -> int:
    """``parse``: list the framed sentences."""
    analysis = analyse(args.file, args.max_lines)
    limit = args.limit if args.limit > 0 else len(analysis.sentences)
    if args.json:
        payload = {
            "file": analysis.path,
            "sentences": [
                {
                    "index": index,
                    "talker": sentence.talker,
                    "identifier": sentence.identifier,
                    "checksum": sentence.checksum,
                    "checksum_ok": sentence.checksum_ok,
                    "fields": list(sentence.fields),
                }
                for index, sentence in enumerate(analysis.sentences, start=1)
            ],
            "non_nmea_lines": analysis.non_nmea,
            "issues": analysis.issues,
        }
        _emit_json(payload)
        return EXIT_ISSUES if analysis.issues else EXIT_OK
    style = Style(not args.no_color)
    width = resolve_width(args.width)
    _write(render_parse(analysis, width=width, style=style, limit=limit))
    _write_issues(analysis, style)
    return EXIT_ISSUES if analysis.issues else EXIT_OK


