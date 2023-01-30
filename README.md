# nmea-toolkit

Audit NMEA 0183 receiver logs from a Linux IoT box or a Windows service VM - framing, checksums, fix quality, track, gaps and satellites in one pass.

[![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13%20%7C%203.14-blue)](https://www.python.org)
[![Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)](pyproject.toml)
[![Tests](https://img.shields.io/badge/tests-224%20passing-brightgreen)](tests)
[![License](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![Version](https://img.shields.io/badge/version-1.5.0-informational)](CHANGELOG.md)

## Why

A haul truck reports its position to the fleet system, and the dispatcher says it
is "wrong" - but wrong is not a bug report. The receiver on that machine writes a
plain-text NMEA stream to a serial port all day, and the answer is in there: an
RTK fixed solution that silently fell back to a DGPS one when the NTRIP link
stalled, an HDOP that climbed to 9.8 because the truck parked under a shovel, a
stationary machine whose fixes wander by half a metre and make the odometer tick
over overnight, or a log where three sentences per minute fail checksum because
the RS-422 pair runs beside the alternator cable.

The receiver's own screen shows one number and no history. `nmea-toolkit` reads
the captured log and answers the questions that actually get asked: what fix
quality did we have and when, how far did the machine travel, where did the log
go blank, which constellation is weak, and what single 0-100 number describes the
position quality so two logs can be compared without arguing. Everything is
standard library only, so it runs on the same constrained Linux image that
captures the log in the first place.

## Features

- **Framing that survives real logs** - talker/sentence split (`GP`, `GL`, `GA`,
  `GB`, `GQ`, `GN`), XOR checksum validation, and tolerance for `\r`-only line
  endings, blank lines, logger timestamps before `$`, receiver banners,
  proprietary sentences (`$PGRME`, `$PUBX,00`) and `ddmm.mmmm` coordinates in
  both hemispheres.
- **Every sentence type that matters** - GGA, RMC, GSA, GSV, VTG, ZDA and GLL
  decoded into typed dataclasses, with empty coordinate fields and `RMC` status
  `V` treated as "no position" rather than as zero.
- **A position-quality score you can defend** - 0-100 from four weighted
  components (fix quality 40, dilution 25, satellites 20, integrity 15), with the
  weights and breakpoints in the source and printed in the report.
- **Motion from first principles** - haversine distance, initial bearing, speed
  from distance over elapsed time (never from the receiver's velocity field),
  climb from altitudes, gap detection and stationary-jitter detection that
  compares path length with net displacement.
- **Satellite evidence** - satellites in view per constellation, SNR percentiles
  and the share below 30 dBHz, so a weak constellation is visible as a number
  rather than a hunch.
- **Renders anywhere** - aligned ASCII tables, bar charts and a ten-level
  sparkline, `--width` for narrow serial consoles, `--no-color` for logs,
  `--json` for the fleet backend.
- **Honest exit codes** - `1` when the audit finds something to fix, so it can
  gate a nightly cron job over a day's captures.

