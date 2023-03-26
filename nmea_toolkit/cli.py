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


def _write_issues(analysis: Analysis, style: Style) -> None:
    """Print the audit findings under a report."""
    if not analysis.issues:
        _write(style.good("audit: no issues found"))
        return
    lines = [style.warn("audit:")] + [f"  - {issue}" for issue in analysis.issues]
    _write("\n".join(lines))


# ---------------------------------------------------------------------------
# summary
# ---------------------------------------------------------------------------


def _time_span(analysis: Analysis) -> tuple[float | None, float | None]:
    """First and last epoch time present anywhere in the log."""
    stamps: list[float] = []
    for fix in analysis.gga:
        if fix.seconds_of_day is not None:
            stamps.append(fix.seconds_of_day)
    for fix in analysis.rmc:
        if fix.seconds_of_day is not None:
            stamps.append(fix.seconds_of_day)
    if not stamps:
        return None, None
    return min(stamps), max(stamps)


def _clock_text(seconds: float | None) -> str:
    """Format seconds since midnight as ``hh:mm:ss``."""
    if seconds is None:
        return "-"
    total = int(round(seconds)) % 86_400
    return f"{total // 3600:02d}:{(total % 3600) // 60:02d}:{total % 60:02d}"


def summary_payload(analysis: Analysis) -> dict:
    """The machine-readable summary used by ``--json``."""
    summary = analysis.summary
    distribution = fix_distribution(analysis.gga)
    start, end = _time_span(analysis)
    points = analysis.points
    track = track_summary(points, gap_threshold_s=GAP_THRESHOLD_S)
    scores = [score_gga(fix).total for fix in analysis.gga if fix.has_fix]
    return {
        "file": analysis.path,
        "lines": analysis.lines,
        "sentences": summary.sentences,
        "decoded": summary.decoded,
        "non_nmea_lines": summary.non_nmea_lines,
        "malformed": analysis.malformed,
        "invalid_checksums": summary.invalid_checksums,
        "unchecked": summary.unchecked,
        "by_kind": summary.by_kind,
        "by_talker": summary.by_talker,
        "first_epoch": start,
        "last_epoch": end,
        "fix_distribution": {str(code): count for code, count in distribution.items()},
        "rtk_epochs": sum(1 for fix in analysis.gga if fix.fix_quality in (4, 5)),
        "time_to_first_fix_s": time_to_first_fix(analysis.gga),
        "mean_hdop": _mean([fix.hdop for fix in analysis.gga if fix.hdop is not None]),
        "mean_sats": _mean([float(fix.num_sats) for fix in analysis.gga]) if analysis.gga else None,
        "distance_m": track["distance_m"],
        "points": track["points"],
        "gaps": track["gaps"],
        "jitter_windows": track["jitter_windows"],
        "mean_score": _mean([float(score) for score in scores]),
        "issues": analysis.issues,
    }


def _mean(values: Sequence[float]) -> float | None:
    """Arithmetic mean, ``None`` for an empty sample."""
    return None if not values else round(sum(values) / len(values), 2)


def render_summary(analysis: Analysis, *, width: int, style: Style) -> str:
    """The front page of a log: what is in it and how good the fix is."""
    summary = analysis.summary
    start, end = _time_span(analysis)
    points = analysis.points
    track = track_summary(points, gap_threshold_s=GAP_THRESHOLD_S)
    distribution = fix_distribution(analysis.gga)
    lines = [
        _heading("summary", analysis.path, style, width),
        "",
    ]
    lines.append(
        summary_block(
            "Log",
            [
                ("Lines read", str(analysis.lines)),
                ("NMEA sentences", str(summary.sentences)),
                ("Decoded", str(summary.decoded)),
                ("Non-NMEA lines", str(summary.non_nmea_lines)),
                ("Unparseable fields", str(analysis.malformed)),
                ("Bad checksums", str(summary.invalid_checksums)),
                ("Without checksum", str(summary.unchecked)),
                ("Talkers", ", ".join(summary.by_talker) or "-"),
                ("Time span", f"{_clock_text(start)} .. {_clock_text(end)}"),
            ],
        )
    )
    lines.append("")
    lines.append(
        summary_block(
            "Motion",
            [
                ("Track points", str(track["points"])),
                ("Distance", format_metres(track["distance_m"])),
                ("Duration", format_duration(track["duration_s"])),
                ("Mean step speed", _pair(track["moving_speed_kmh"], 2, " km/h")),
                ("Max step speed", _pair(track["max_speed_kmh"], 2, " km/h")),
                ("Gaps", str(track["gaps"])),
                ("Jitter windows", str(track["jitter_windows"])),
            ],
        )
    )
    if analysis.gga:
        lines.append("")
        rtk = sum(1 for fix in analysis.gga if fix.fix_quality in (4, 5))
        hdops = [fix.hdop for fix in analysis.gga if fix.hdop is not None]
        sats = [fix.num_sats for fix in analysis.gga]
        scores = [score_gga(fix).total for fix in analysis.gga if fix.has_fix]
        lines.append(
            summary_block(
                "Fix",
                [
                    ("GGA epochs", str(len(analysis.gga))),
                    ("Epochs with a fix", str(sum(1 for fix in analysis.gga if fix.has_fix))),
                    ("RTK epochs", f"{rtk} ({rtk / len(analysis.gga):.0%})"),
                    ("Time to first fix", format_duration(time_to_first_fix(analysis.gga))),
                    ("Median HDOP", _pair(percentile(hdops, 50) if hdops else None, 2)),
                    ("Dilution", dilution_category(percentile(hdops, 50) if hdops else None)),
                    ("Mean satellites", _pair(_mean([float(value) for value in sats]), 1)),
                    ("Mean score", f"{_pair(_mean([float(v) for v in scores]), 1)} / 100"),
                ],
            )
        )
        lines.append("")
        rows = [
            [fix_label(code), str(count), f"{count / len(analysis.gga):.0%}"]
            for code, count in distribution.items()
        ]
        lines.append("Fix-quality distribution")
        lines.append(table(["Quality", "Epochs", "Share"], rows, max_width=width))
    if analysis.gga:
        lines.append("")
        speed = [None if step.speed_kmh is None else step.speed_kmh for step in steps(points)]
        hdop_series = [fix.hdop for fix in analysis.gga]
        sat_series = [fix.num_sats for fix in analysis.gga]
        lines.append("Trend (one cell per epoch unless --width is small)")
        trend_rows = [
            ("speed km/h", sparkline(speed, width=min(60, max(20, width - 24)))),
            ("hdop", sparkline(hdop_series, width=min(60, max(20, width - 24)))),
            ("satellites", sparkline(sat_series, width=min(60, max(20, width - 24)))),
        ]
        label = max(len(name) for name, _ in trend_rows)
        for name, chart in trend_rows:
            lines.append(f"  {name.ljust(label)}  {chart}")
        lines.append(f"  {'':<{label}}  {style.dim('low .. high, left to right')}")
    return "\n".join(lines)


def command_summary(args: argparse.Namespace) -> int:
    """``summary``: the front-page report."""
    analysis = analyse(args.file, args.max_lines)
    if args.json:
        _emit_json(summary_payload(analysis))
        return EXIT_ISSUES if analysis.issues else EXIT_OK
    style = Style(not args.no_color)
    _write(render_summary(analysis, width=resolve_width(args.width), style=style))
    _write_issues(analysis, style)
    return EXIT_ISSUES if analysis.issues else EXIT_OK


# ---------------------------------------------------------------------------
# track
# ---------------------------------------------------------------------------


def track_payload(analysis: Analysis) -> dict:
    """The machine-readable track report."""
    points = analysis.points
    derived = steps(points)
    gaps = find_gaps(points, GAP_THRESHOLD_S)
    jitter = stationary_jitter(points)
    summary = track_summary(points, gap_threshold_s=GAP_THRESHOLD_S)
    speeds = [step.speed_kmh for step in derived if step.speed_kmh is not None]
    return {
        "file": analysis.path,
        "points": summary["points"],
        "distance_m": round(summary["distance_m"] or 0.0, 2),
        "duration_s": summary["duration_s"],
        "mean_moving_speed_kmh": summary["moving_speed_kmh"],
        "max_speed_kmh": summary["max_speed_kmh"],
        "speed_percentiles": percentile_summary(speeds),
        "gaps": [
            {
                "from_index": gap.start_index,
                "to_index": gap.end_index,
                "duration_s": round(gap.duration_s, 3),
                "distance_m": round(gap.distance_m, 2),
            }
            for gap in gaps
        ],
        "jitter": [
            {
                "start_index": window.start_index,
                "end_index": window.end_index,
                "count": window.count,
                "path_m": round(window.path_m, 3),
                "rms_m": round(window.rms_m, 3),
                "duration_s": None if window.duration_s is None else round(window.duration_s, 3),
            }
            for window in jitter
        ],
        "issues": analysis.issues,
    }


def render_track(analysis: Analysis, *, width: int, style: Style, limit: int) -> str:
    """Movement report: speed profile, gaps and stationary jitter."""
    points = analysis.points
    derived = steps(points)
    gaps = find_gaps(points, GAP_THRESHOLD_S)
    jitter = stationary_jitter(points)
    summary = track_summary(points, gap_threshold_s=GAP_THRESHOLD_S)
    speeds = [step.speed_kmh for step in derived if step.speed_kmh is not None]
    lines = [
        _heading("track", analysis.path, style, width),
        "",
        summary_block(
            "Track",
            [
                ("Points", str(summary["points"])),
                ("Distance", format_metres(summary["distance_m"])),
                ("Duration", format_duration(summary["duration_s"])),
                ("Mean step speed", _pair(summary["moving_speed_kmh"], 2, " km/h")),
                ("Max step speed", _pair(summary["max_speed_kmh"], 2, " km/h")),
                ("Speed p50 / p95", f"{_pair(percentile(speeds, 50) if speeds else None, 2)} / "
                                    f"{_pair(percentile(speeds, 95) if speeds else None, 2)} km/h"),
                ("Net displacement", format_metres(_net_displacement(points))),
            ],
        ),
    ]
    if derived:
        lines.append("")
        lines.append(f"Speed (km/h) and course per step, first {limit}")
        rows = [
            [
                str(step.index),
                _pair(step.speed_kmh, 2),
                f"{step.bearing_deg:.0f}",
                format_metres(step.distance_m, digits=2),
                format_duration(step.duration_s),
            ]
            for step in derived[:limit]
        ]
        lines.append(
            table(
                ["step", "km/h", "course", "distance", "dt"],
                rows,
                max_width=width,
            )
        )
        if len(derived) > limit:
            lines.append(style.dim(f"... {len(derived) - limit} more step(s)"))
        lines.append("")
        lines.append("Speed profile")
        lines.append("  " + sparkline(speeds, width=min(72, max(20, width - 4))))
    if gaps:
        lines.append("")
        lines.append("Gaps over the threshold")
        rows = [
            [
                f"{gap.start_index}->{gap.end_index}",
                format_duration(gap.duration_s),
                format_metres(gap.distance_m),
            ]
            for gap in gaps
        ]
        lines.append(table(["points", "duration", "jump"], rows, max_width=width))
    if jitter:
        lines.append("")
        lines.append("Stationary jitter")
        rows = [
            [
                f"{window.start_index}-{window.end_index}",
                str(window.count),
                format_duration(window.duration_s),
                format_metres(window.path_m, digits=2),
                format_metres(window.rms_m, digits=2),
            ]
            for window in jitter
        ]
        lines.append(table(["points", "n", "duration", "path", "rms"], rows, max_width=width))
        lines.append(
            style.dim("  positions wander while the machine is parked; the receiver is not moving it")
        )
    return "\n".join(lines)


def _net_displacement(points: Sequence[Point]) -> float | None:
    """Straight-line distance from the first to the last point."""
    if len(points) < 2:
        return None
    first, last = points[0], points[-1]
    return haversine(first.lat, first.lon, last.lat, last.lon)


def command_track(args: argparse.Namespace) -> int:
    """``track``: distance, speed, elevation, gaps and jitter."""
    analysis = analyse(args.file, args.max_lines)
    if args.json:
        _emit_json(track_payload(analysis))
        return EXIT_ISSUES if analysis.issues else EXIT_OK
    style = Style(not args.no_color)
    limit = args.limit if args.limit > 0 else 20
    _write(render_track(analysis, width=resolve_width(args.width), style=style, limit=limit))
    _write_issues(analysis, style)
    return EXIT_ISSUES if analysis.issues else EXIT_OK


# ---------------------------------------------------------------------------
# quality
# ---------------------------------------------------------------------------


