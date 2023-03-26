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


def quality_payload(analysis: Analysis) -> dict:
    """The machine-readable quality report."""
    scored = [score_gga(fix, rmc_status=_rmc_status_at(analysis, index)) for index, fix in enumerate(analysis.gga)]
    totals = [score.total for score in scored]
    hdops = [fix.hdop for fix in analysis.gga if fix.hdop is not None]
    worst = min(range(len(scored)), key=lambda index: totals[index]) if totals else None
    return {
        "file": analysis.path,
        "epochs": len(analysis.gga),
        "scores": totals,
        "mean_score": _mean([float(value) for value in totals]),
        "median_score": percentile(totals, 50) if totals else None,
        "grade": position_grade(int(round(_mean([float(value) for value in totals]) or 0)))[0]
        if totals
        else None,
        "worst_epoch": worst,
        "worst_score": totals[worst] if worst is not None else None,
        "mean_hdop": _mean(hdops),
        "dilution": dilution_category(percentile(hdops, 50) if hdops else None),
        "accuracy": {
            "horizontal_m": estimated_accuracy(percentile(hdops, 50) if hdops else None)[0],
        },
        "weights": {item.name: item.weight for item in scored[0].components} if scored else {},
        "issues": analysis.issues,
    }


def _rmc_status_at(analysis: Analysis, index: int) -> str | None:
    """RMC status paired with GGA epoch ``index``, when the log has both.

    Receivers emit GGA and RMC once per epoch in that order, so pairing by
    position is what a log parser can honestly do.
    """
    if index < len(analysis.rmc):
        return analysis.rmc[index].status
    return None


def _accuracy_text(hdop: float | None) -> str:
    """Describe the accuracy a DOP implies, without inventing a number."""
    horizontal, _ = estimated_accuracy(hdop)
    if horizontal is None:
        return "unknown (DOP sentinel or missing field)"
    return f"{horizontal:.2f} m horizontal at UERE {ACCURACY_UERE_M:.0f} m"


def render_quality(analysis: Analysis, *, width: int, style: Style) -> str:
    """Quality report: the 0-100 score, its components and the DOP reference."""
    hdops = [fix.hdop for fix in analysis.gga if fix.hdop is not None]
    median_hdop = percentile(hdops, 50) if hdops else None
    scored = [score_gga(fix, rmc_status=_rmc_status_at(analysis, index)) for index, fix in enumerate(analysis.gga)]
    lines = [_heading("quality", analysis.path, style, width), ""]
    if not scored:
        lines.append("No GGA epochs: nothing to score.")
        return "\n".join(lines)
    totals = [score.total for score in scored]
    worst = min(range(len(scored)), key=lambda index: totals[index])
    best = max(range(len(scored)), key=lambda index: totals[index])
    lines.append(
        summary_block(
            "Position quality",
            [
                ("Epochs scored", str(len(scored))),
                ("Mean score", f"{_mean([float(value) for value in totals])} / 100"),
                ("Median score", f"{percentile(totals, 50):.1f} / 100"),
                ("Best epoch", f"#{best + 1} at {totals[best]} ({scored[best].grade})"),
                ("Worst epoch", f"#{worst + 1} at {totals[worst]} ({scored[worst].grade})"),
                ("Verdict", scored[best].meaning),
                ("Median HDOP", _pair(median_hdop, 2)),
                ("Dilution", dilution_category(median_hdop)),
                ("Estimated accuracy", _accuracy_text(median_hdop)),
            ],
        )
    )
    lines.append("")
    lines.append("Score breakdown for the worst epoch")
    worst_score = scored[worst]
    rows = [
        [component.name, f"{component.weight:.0f}", f"{component.fraction:.2f}", f"{component.points:.1f}"]
        for component in worst_score.components
    ]
    rows.append(["total", "100", "", f"{worst_score.total}"])
    lines.append(table(["component", "weight", "earned", "points"], rows, max_width=width))
    lines.append("")
    lines.append(
        style.dim(
            "  fix 40 + dilution 25 + satellites 20 + integrity 15 = 100; "
            f"weakest link: {worst_score.weakest.name}"
        )
    )
    lines.append("")
    lines.append("Dilution reference (UERE 2 m)")
    rows = [
        [
            band.category,
            f"{band.lower:.1f}-{'inf' if math.isinf(band.upper) else format(band.upper, '.1f')}",
            f"{band.horizontal_m:.0f} m",
            f"{band.vertical_m:.0f} m",
            band.meaning,
        ]
        for band in dop_accuracy_table()
    ]
    lines.append(table(["band", "HDOP", "horiz", "vert", "meaning"], rows, max_width=width))
    lines.append("")
    lines.append("Per-epoch score")
    rows = [
        [
            str(index + 1),
            _pair(fix.hdop, 2),
            str(fix.num_sats),
            fix_label(fix.fix_quality),
            str(score.total),
            score.grade,
        ]
        for index, (fix, score) in enumerate(zip(analysis.gga, scored))
        if index < 20
    ]
    lines.append(
        table(
            ["epoch", "hdop", "sats", "fix", "score", "grade"],
            rows,
            max_width=width,
        )
    )
    lines.append("")
    lines.append("Score trend  " + sparkline([float(value) for value in totals], width=min(72, max(20, width - 14))))
    return "\n".join(lines)


def command_quality(args: argparse.Namespace) -> int:
    """``quality``: score the fix and explain the score."""
    analysis = analyse(args.file, args.max_lines)
    if args.json:
        _emit_json(quality_payload(analysis))
        return EXIT_ISSUES if analysis.issues else EXIT_OK
    style = Style(not args.no_color)
    _write(render_quality(analysis, width=resolve_width(args.width), style=style))
    _write_issues(analysis, style)
    return EXIT_ISSUES if analysis.issues else EXIT_OK


# ---------------------------------------------------------------------------
# sats
# ---------------------------------------------------------------------------


def sats_payload(analysis: Analysis) -> dict:
    """The machine-readable satellite report."""
    snr = snr_distribution(analysis.gsv)
    return {
        "file": analysis.path,
        "gsv_blocks": len(analysis.gsv),
        "constellations": {
            talker: {"in_view": count, "talker_name": _talker_name(talker)}
            for talker, count in sats_by_constellation(analysis.gsv).items()
        },
        "snr": {
            talker: {
                "count": stats.count,
                "mean": stats.mean,
                "median": stats.median,
                "min": stats.minimum,
                "max": stats.maximum,
                "weak": stats.weak_count,
            }
            for talker, stats in snr.items()
        },
        "sats_used": [fix.num_sats for fix in analysis.gga],
        "issues": analysis.issues,
    }


def _talker_name(talker: str) -> str:
    """Readable constellation name for a talker id."""
    return TALKER_NAMES.get(talker, talker)


def render_sats(analysis: Analysis, *, width: int, style: Style) -> str:
    """Satellite report: in view per constellation, SNR spread, count trend."""
    in_view = sats_by_constellation(analysis.gsv)
    snr = snr_distribution(analysis.gsv)
    lines = [_heading("sats", analysis.path, style, width), ""]
    if not in_view and not analysis.gga:
        lines.append("No GSV or GGA sentences: no satellite data to report.")
        return "\n".join(lines)
    if in_view:
        lines.append("Satellites in view (GSV)")
        rows = [
            [_talker_name(talker), talker, str(count)]
            for talker, count in in_view.items()
        ]
        rows.append(["total", "", str(sum(in_view.values()))])
        lines.append(table(["constellation", "talker", "in view"], rows, max_width=width))
        lines.append("")
    if snr:
        lines.append("Carrier-to-noise ratio per constellation (dBHz)")
        rows = [
            [
                _talker_name(talker),
                stats.constellation,
                str(stats.count),
                f"{stats.p10:.0f}",
                f"{stats.median:.0f}",
                f"{stats.p90:.0f}",
                f"{stats.maximum}",
                f"{stats.weak_share:.0%}",
            ]
            for talker, stats in sorted(snr.items())
        ]
        lines.append(
            table(
                ["constellation", "talker", "samples", "p10", "median", "p90", "max", "weak"],
                rows,
                max_width=width,
            )
        )
        lines.append("")
        lines.append("SNR spread (p10 to p90, one cell per dBHz step from 15 to 55)")
        rows = [
            [talker, _snr_bar(stats, width=min(40, max(12, width - 34)))]
            for talker, stats in sorted(snr.items())
        ]
        lines.append(table(["talker", "spread"], rows, max_width=width))
        weakest = min(snr.values(), key=lambda item: item.median)
        lines.append("")
        lines.append(
            style.dim(
                f"  weakest constellation: {_talker_name(weakest.constellation)} "
                f"(median {weakest.median:.0f} dBHz, {weakest.weak_share:.0%} below 30 dBHz)"
            )
        )
    if analysis.gga:
        series = [fix.num_sats for fix in analysis.gga]
        per_constellation = _gsa_sets(analysis)
        lines.append("")
        lines.append(
            summary_block(
                "Used in the solution",
                [
                    ("GGA epochs", str(len(analysis.gga))),
                    ("Mean satellites", _pair(_mean([float(value) for value in series]), 1)),
                    ("Min / max", f"{min(series)} / {max(series)}"),
                    ("Median", f"{percentile(series, 50):.0f}"),
                    ("Assessment", satellite_assessment(int(percentile(series, 50)), max(1, len(in_view)))[0]),
                ],
            )
        )
        if per_constellation:
            lines.append("")
            lines.append("GSA satellite sets")
            rows = [
                [_talker_name(talker), str(system), str(len(sats)), " ".join(f"{prn:02d}" for prn in sats)]
                for talker, system, sats in per_constellation
            ]
            lines.append(table(["constellation", "system", "n", "PRNs"], rows, max_width=width))
        lines.append("")
        lines.append("Satellites used over time")
        lines.append("  " + sparkline(series, width=min(72, max(20, width - 4))))
    return "\n".join(lines)


def _gsa_sets(analysis: Analysis) -> list[tuple[str, int, tuple[int, ...]]]:
    """The first GSA satellite set per talker, with its GNSS system id."""
    seen: dict[str, tuple[str, int, tuple[int, ...]]] = {}
    for gsa in analysis.gsa:
        if gsa.talker in seen:
            continue
        seen[gsa.talker] = (gsa.talker, gsa.system_id or 0, gsa.satellites)
    return list(seen.values())


def _snr_bar(stats: SnrStats, *, width: int) -> str:
    """A tiny inline bar showing where the SNR distribution sits, 15-55 dBHz."""
    low, high, span = 15.0, 55.0, 40.0
    cells = [" "] * width
    start = int(max(0.0, min(1.0, (stats.p10 - low) / span)) * (width - 1))
    end = int(max(0.0, min(1.0, (stats.p90 - low) / span)) * (width - 1))
    for index in range(start, end + 1):
        cells[index] = "-"
    median = int(max(0.0, min(1.0, (stats.median - low) / span)) * (width - 1))
    cells[median] = "|"
    return "".join(cells)


def command_sats(args: argparse.Namespace) -> int:
    """``sats``: satellites in view, SNR spread and the count trend."""
    analysis = analyse(args.file, args.max_lines)
    if args.json:
        _emit_json(sats_payload(analysis))
        return EXIT_ISSUES if analysis.issues else EXIT_OK
    style = Style(not args.no_color)
    _write(render_sats(analysis, width=resolve_width(args.width), style=style))
    _write_issues(analysis, style)
    return EXIT_ISSUES if analysis.issues else EXIT_OK


# ---------------------------------------------------------------------------
# decode
# ---------------------------------------------------------------------------


def _record(decoded: Decoded) -> dict:
    """A decoded sentence as plain JSON-able data."""
    record = dataclasses.asdict(decoded)
    record["kind"] = type(decoded).__name__.lower()
    return record


def render_decode(analysis: Analysis, *, width: int, style: Style, limit: int, kind: str | None) -> str:
    """Field-by-field decode of the sentences in a log."""
    lines = [_heading("decode", analysis.path, style, width), ""]
    selected = [
        decoded
        for decoded in analysis.decoded
        if kind is None or type(decoded).__name__.upper() == kind.upper()
    ]
    if not selected:
        lines.append("Nothing decoded for that filter.")
        return "\n".join(lines)
    for index, decoded in enumerate(selected[:limit], start=1):
        name = type(decoded).__name__
        lines.append(style.bold(f"[{index}] {name}"))
        budget = max(20, width - 26)
        rows = []
        for item in dataclasses.fields(decoded):
            text = _field_text(getattr(decoded, item.name))
            if len(text) > budget:
                text = text[: budget - 3] + "..."
            rows.append([item.name, text])
        lines.append(table(["field", "value"], rows, align=["<", "<"], indent="  ", max_width=width))
    if len(selected) > limit:
        lines.append(style.dim(f"... {len(selected) - limit} more decoded sentence(s)"))
    return "\n".join(lines)


def _field_text(value: object) -> str:
    """Render one decoded field for the decode report."""
    if value is None:
        return "-"
    if isinstance(value, tuple):
        if not value:
            return "()"
        parts = []
        for item in value:
            if dataclasses.is_dataclass(item):
                parts.append(",".join(f"{key}={val}" for key, val in dataclasses.asdict(item).items()))
            else:
                parts.append(str(item))
        return "; ".join(parts)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def decode_payload(analysis: Analysis, kind: str | None) -> dict:
    """The machine-readable decode report."""
    selected = [
        _record(decoded)
        for decoded in analysis.decoded
        if kind is None or type(decoded).__name__.upper() == kind.upper()
    ]
    return {"file": analysis.path, "records": selected, "issues": analysis.issues}


def command_decode(args: argparse.Namespace) -> int:
    """``decode``: dump every field of every sentence, or of one raw sentence."""
    style = Style(not args.no_color)
    if args.sentence:
        sentence = parse_sentence(args.sentence)
        if sentence is None:
            print(f"{PROG}: not an NMEA sentence: {args.sentence!r}", file=sys.stderr)
            return EXIT_ERROR
        try:
            decoded = decode(sentence)
        except ValueError as error:
            print(f"{PROG}: {error}", file=sys.stderr)
            return EXIT_ERROR
        analysis = Analysis(path="<argument>")
        analysis.sentences.append(sentence)
        if decoded is not None:
            analysis.decoded.append(decoded)
        if args.json:
            _emit_json(
                {
                    "file": "<argument>",
                    "talker": sentence.talker,
                    "identifier": sentence.identifier,
                    "checksum": sentence.checksum,
                    "checksum_ok": sentence.checksum_ok,
                    "records": [_record(decoded)] if decoded is not None else [],
                }
            )
            return EXIT_OK if decoded is not None else EXIT_ISSUES
        _write(render_decode(analysis, width=resolve_width(args.width), style=style, limit=1, kind=None))
        return EXIT_OK if decoded is not None else EXIT_ISSUES
    analysis = analyse(args.file, args.max_lines)
    if args.json:
        _emit_json(decode_payload(analysis, args.type))
        return EXIT_ISSUES if analysis.issues else EXIT_OK
    limit = args.limit if args.limit > 0 else 10
    _write(render_decode(analysis, width=resolve_width(args.width), style=style, limit=limit, kind=args.type))
    _write_issues(analysis, style)
    return EXIT_ISSUES if analysis.issues else EXIT_OK


# ---------------------------------------------------------------------------
# wiring
# ---------------------------------------------------------------------------


def common_parser() -> argparse.ArgumentParser:
    """Flags every subcommand accepts, whether before or after the subcommand."""
    parser = argparse.ArgumentParser(add_help=False)
    # Defaults are SUPPRESS so a flag given before the subcommand is not reset by
    # the subparser's own default; ``_normalise`` fills the gaps afterwards.
    parser.add_argument(
        "--file", "-f", metavar="PATH", default=argparse.SUPPRESS, help="NMEA log to read, or - for stdin"
    )
    parser.add_argument(
        "--max-lines",
        type=int,
        metavar="N",
        default=argparse.SUPPRESS,
        help="stop reading after N lines",
    )
    parser.add_argument(
        "--json", action="store_true", default=argparse.SUPPRESS, help="emit JSON instead of a report"
    )
    parser.add_argument(
        "--no-color", action="store_true", default=argparse.SUPPRESS, help="disable ANSI colour"
    )
    parser.add_argument(
        "--width", type=int, metavar="N", default=argparse.SUPPRESS, help="render width (default: terminal width)"
    )
    parser.add_argument(
        "--limit", type=int, metavar="N", default=argparse.SUPPRESS, help="rows to print in long tables"
    )
    return parser


#: Defaults for flags that may be omitted entirely.
_DEFAULTS = {
    "file": None,
    "max_lines": None,
    "json": False,
    "no_color": False,
    "width": None,
    "limit": 0,
    "type": None,
    "sentence": None,
}


def _normalise(args: argparse.Namespace) -> argparse.Namespace:
    """Fill in the flags the parser was told to suppress."""
    for name, default in _DEFAULTS.items():
        if not hasattr(args, name):
            setattr(args, name, default)
    return args


def build_parser() -> argparse.ArgumentParser:
    """Build the parser with every subcommand attached."""
    common = common_parser()
    parser = argparse.ArgumentParser(
        prog=PROG,
        description="Audit NMEA 0183 GNSS receiver logs: framing, fix quality, track and satellites.",
        epilog=f"Example: {PROG} summary --file clean_fix.nmea",
        parents=[common],
    )
    parser.add_argument("--version", action="version", version=f"{PROG} {__version__}")
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")

    parse = subparsers.add_parser(
        "parse", help="list the sentences a log frames", parents=[common]
    )
    parse.set_defaults(func=command_parse)

    summary = subparsers.add_parser("summary", help="report log contents and fix quality", parents=[common])
    summary.set_defaults(func=command_summary)

    track = subparsers.add_parser("track", help="distance, speed, gaps and jitter", parents=[common])
    track.set_defaults(func=command_track)

    quality = subparsers.add_parser("quality", help="score the fix 0-100 and explain it", parents=[common])
    quality.set_defaults(func=command_quality)

    sats = subparsers.add_parser("sats", help="satellites in view and SNR spread", parents=[common])
    sats.set_defaults(func=command_sats)

    decode_cmd = subparsers.add_parser("decode", help="dump decoded fields", parents=[common])
    decode_cmd.add_argument(
        "--type",
        metavar="GGA",
        help="only sentences of this type (GGA, RMC, GSA, GSV, VTG, ZDA, GLL)",
    )
    decode_cmd.add_argument(
        "--sentence",
        metavar="NMEA",
        help="decode one raw sentence instead of a file",
    )
    decode_cmd.set_defaults(func=command_decode)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point; returns the process exit code."""
    parser = build_parser()
    args = _normalise(parser.parse_args(list(argv) if argv is not None else None))
    if not getattr(args, "command", None):
        parser.print_help()
        return EXIT_ERROR
    if not getattr(args, "file", None) and not getattr(args, "sentence", None):
        print(f"{PROG}: --file is required (or use decode --sentence)", file=sys.stderr)
        return EXIT_ERROR
    try:
        return int(args.func(args))
    except OSError as error:
        print(f"{PROG}: {error}", file=sys.stderr)
        return EXIT_ERROR
    except ValueError as error:
        print(f"{PROG}: {error}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover - exercised through the entry point
    raise SystemExit(main())
