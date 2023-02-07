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

## Install

```console
$ pip install nmea-toolkit
```

From a clone:

```console
$ git clone https://github.com/ShonjoyAZ/nmea-toolkit.git
$ cd nmea-toolkit
$ pip install -e .
```

No install needed either:

```console
$ python3 -m nmea_toolkit.cli summary --file capture.nmea
```

## Usage

### `summary` - what the log contains

```console
$ nmea-toolkit summary --file tests/data/clean_fix.nmea --width 100 --no-color
nmea-toolkit 1.5.0  summary  tests/data/clean_fix.nmea

Log
--------------------
Lines read          102
NMEA sentences      102
Decoded             102
Non-NMEA lines      0
Unparseable fields  0
Bad checksums       0
Without checksum    0
Talkers             GN, GP, GL, GA, GB
Time span           08:15:00 .. 08:15:05

Motion
-----------------
Track points     6
Distance         16.8 m
Duration         5.0 s
Mean step speed  12.07 km/h
Max step speed   12.21 km/h
Gaps             0
Jitter windows   0

Fix
-------------------
GGA epochs         6
Epochs with a fix  6
RTK epochs         6 (100%)
Time to first fix  0.0 s
Median HDOP        0.68
Dilution           ideal
Mean satellites    32.0
Mean score         100.0 / 100

Fix-quality distribution
Quality    Epochs  Share
------------------------
RTK fixed       6   100%

Trend (one cell per epoch unless --width is small)
  speed km/h  :* @+
  hdop        ======
  satellites  ======
              low .. high, left to right
audit: no issues found
```

### `quality` - why the position is not trusted

A machine under a shovel writes GGA with an empty latitude, fix quality 0 and the
`99.99` DOP sentinel. The score is capped at 10 and the report says which
component is losing the points:

```console
$ nmea-toolkit quality --file tests/data/no_fix.nmea --width 100 --no-color
nmea-toolkit 1.5.0  quality  tests/data/no_fix.nmea

Position quality
--------------------
Epochs scored       4
Mean score          8.0 / 100
Median score        8.0 / 100
Best epoch          #1 at 8 (unusable)
Worst epoch         #1 at 8 (unusable)
Verdict             no dependable position
Median HDOP         99.99
Dilution            poor
Estimated accuracy  unknown (DOP sentinel or missing field)

Score breakdown for the worst epoch
component   weight  earned  points
----------------------------------
fix             40    0.00     0.0
dilution        25    0.00     0.0
satellites      20    0.00     0.0
integrity       15    0.50     7.5
total          100               8

  fix 40 + dilution 25 + satellites 20 + integrity 15 = 100; weakest link: fix

Dilution reference (UERE 2 m)
band            HDOP  horiz  vert                               meaning
-----------------------------------------------------------------------
ideal        0.0-1.0    2 m   3 m                 survey-grade geometry
excellent    1.0-2.0    4 m   6 m          open sky, full constellation
good         2.0-5.0   10 m  14 m                 normal field geometry
moderate    5.0-10.0   20 m  28 m  obstructed sky, pit wall or cab roof
fair       10.0-20.0   40 m  56 m   few satellites, position will drift
poor        20.0-inf   60 m  84 m                       treat as no fix

Per-epoch score
epoch   hdop  sats     fix  score     grade
-------------------------------------------
1      99.99     0  no fix      8  unusable
2      99.99     0  no fix      8  unusable
3      99.99     0  no fix      8  unusable
4      99.99     0  no fix      8  unusable

Score trend  ====
audit:
  - no usable fix in the whole log
```

The exit code is `1` because a log with no fix at all needs somebody to look at
the antenna.

### `track` - parked, but the odometer moves

The fixture is a truck that never moves: 35 epochs of RTK fixed, max step speed
2.54 km/h derived entirely from noise, and a 13-second dropout in the middle.

```console
$ nmea-toolkit track --file tests/data/jitter_stationary.nmea --width 100 --no-color
nmea-toolkit 1.5.0  track  tests/data/jitter_stationary.nmea

Track
------------------
Points            35
Distance          12.5 m
Duration          46.0 s
Mean step speed   1.48 km/h
Max step speed    2.54 km/h
Speed p50 / p95   1.29 / 2.26 km/h
Net displacement  0.3 m

Speed (km/h) and course per step, first 20
step  km/h  course  distance      dt
------------------------------------
1     1.27     317    0.35 m   1.0 s
2     1.13     260    0.31 m   1.0 s
3     1.40      45    0.39 m   1.0 s
4     0.87     261    0.24 m   1.0 s
5     1.94     108    0.54 m   1.0 s
6     0.82      13    0.23 m   1.0 s
7     2.35     195    0.65 m   1.0 s
8     2.09     352    0.58 m   1.0 s
9     1.63     160    0.45 m   1.0 s
10    2.10     320    0.58 m   1.0 s
11    0.32     145    0.09 m   1.0 s
12    0.42     343    0.12 m   1.0 s
13    1.93     143    0.54 m   1.0 s
14    1.37     296    0.38 m   1.0 s
15    1.71     120    0.48 m   1.0 s
16    1.28     305    0.36 m   1.0 s
17    0.31     270    0.09 m   1.0 s
18    1.21      21    0.34 m   1.0 s
19    1.12      83    0.31 m   1.0 s
20    0.12     173    0.45 m  13.0 s
... 14 more step(s)

Speed profile
  ==+-#-%#*#..#+*=.== =@%%.++:..*:*:

Gaps over the threshold
points  duration   jump
-----------------------
19->20    13.0 s  0.4 m

Stationary jitter
points   n  duration     path     rms
-------------------------------------
0-34    35    46.0 s  12.45 m  0.29 m
  positions wander while the machine is parked; the receiver is not moving it
audit:
  - 1 gap(s) over 5 s, longest 13.0 s
  - 1 stationary-jitter window(s) detected
```

12.45 m of path with 0.3 m of net displacement is the signature: real movement
would put those two numbers in the same order of magnitude.

### `sats` - which constellation is weak

```console
$ nmea-toolkit sats --file tests/data/clean_fix.nmea --width 100 --no-color
nmea-toolkit 1.5.0  sats  tests/data/clean_fix.nmea

Satellites in view (GSV)
constellation  talker  in view
------------------------------
GPS                GP       11
GLONASS            GL        8
Galileo            GA        7
BeiDou             GB        6
total                       32

Carrier-to-noise ratio per constellation (dBHz)
constellation  talker  samples  p10  median  p90  max  weak
-----------------------------------------------------------
Galileo            GA       42   30      43   48   48    0%
BeiDou             GB       36   25      38   45   45   33%
GLONASS            GL       48   24      38   45   45   25%
GPS                GP       66   29      44   48   50   18%

SNR spread (p10 to p90, one cell per dBHz step from 15 to 55)
talker                                    spread
------------------------------------------------
GA                    -------------|-----
GB               ------------|--------
GL              --------------|-------
GP                   ---------------|----

  weakest constellation: BeiDou (median 38 dBHz, 33% below 30 dBHz)

Used in the solution
--------------------
GGA epochs       6
Mean satellites  32.0
Min / max        32 / 32
Median           32
Assessment       excellent

GSA satellite sets
constellation  system   n                              PRNs
-----------------------------------------------------------
GPS                 1  11  05 12 15 18 24 29 31 02 06 09 17
GLONASS             2   8           68 69 70 71 72 73 74 75
Galileo             3   7              01 03 07 11 21 25 33
BeiDou              4   6                 06 13 20 26 31 38

Satellites used over time
  ======
audit: no issues found
```

### `parse` - sentence inventory, including the noise

```console
$ nmea-toolkit parse --file tests/data/mixed_vendor.nmea --limit 7 --width 100 --no-color
nmea-toolkit 1.5.0  parse  tests/data/mixed_vendor.nmea

#  talker  sentence  checksum  fields  first fields
---------------------------------------------------
1  P       UBX       ok            20  00,081500.00,2241.59801,S,11747.29802,E,724.126,G3,2.1...
2  P       GRME      ok             6  1.5,M,2.0,M,2.5,M
3  P       GRMZ      ok             3  2337,f,3
4  GN      GGA       ok            14  081500.00,2241.59800,S,11747.29800,E,2,32,1.10,712.395...
5  GN      RMC       ok            13  081500.00,A,2241.59800,S,11747.29800,E,0.00,0.00,11052...
6  GP      GSA       ok            18  A,3,05,12,15,18,24,29,31,02,06,09,17,,1.82,1.10,1.45,1
7  GL      GSA       ok            18  A,3,68,69,70,71,72,73,74,75,,,,,2.00,1.21,1.59,2

58 sentence(s) framed from 66 line(s);
kinds: GSV 27, GSA 12, GRME 4, GGA 4, RMC 3, VTG 3, ZDA 3, UBX 1, GRMZ 1
talkers: GP 13, GN 12, GL 9, GA 9, GB 9, P 6
5 line(s) were not NMEA and were skipped
showing the first 7 of 58 sentences (--limit)
audit:
  - 1 sentence(s) failed checksum validation
```

### `decode` - every field, one sentence at a time

Coordinates land in decimal degrees, and southern/western hemispheres are signed:

```console
$ nmea-toolkit decode --sentence '$GNGGA,081500.00,2241.59800,S,11747.29800,E,4,32,0.68,712.401,M,32.118,M,,0042*51' --no-color
nmea-toolkit 1.5.0  decode  <argument>

[1] GGA
  field             value
  -----------------------
  time              08:15:00
  lat               -22.6933
  lon               117.7883
  fix_quality       4
  num_sats          32
  hdop              0.68
  altitude          712.401
  geoid_separation  32.118
  station_id        0042
  talker            GN
```

### `--json` for the fleet backend

```console
$ nmea-toolkit quality --file tests/data/southern_hemisphere.nmea --json
{
  "file": "tests/data/southern_hemisphere.nmea",
  "epochs": 5,
  "scores": [
    87,
    87,
    87,
    87,
    87
  ],
  "mean_score": 87.0,
  "median_score": 87.0,
  "grade": "good",
  "worst_epoch": 0,
  "worst_score": 87,
  "mean_hdop": 1.85,
  "dilution": "excellent",
  "accuracy": {
    "horizontal_m": 3.7
  },
  "weights": {
    "fix": 40.0,
    ...
```

### Flags

| Flag | Meaning |
| --- | --- |
| `--file PATH` / `-f` | NMEA log to read; `-` reads standard input |
| `--max-lines N` | Stop reading after N raw lines (tail a growing capture) |
| `--limit N` | Rows to print in long tables (default 20 for `track`, 10 for `decode`) |
| `--json` | Emit one JSON document instead of the report |
| `--no-color` | Disable ANSI colour |
| `--width N` | Render width (default: the terminal's, or 100 when there is no terminal) |
| `--type GGA` | `decode` only: restrict to one sentence type |
| `--sentence NMEA` | `decode` only: decode one raw sentence instead of a file |

Global flags work before or after the subcommand: `nmea-toolkit --json summary
--file capture.nmea` and `nmea-toolkit summary --file capture.nmea --json` are
the same command.

Exit codes: `0` the audit found nothing to fix, `1` something needs attention
(failed checksum, no usable fix, a gap longer than 5 s, or stationary jitter),
`2` a usage or I/O error.

## Field reference

### Sentences decoded

| Sentence | Fields this toolkit reads | Notes |
| --- | --- | --- |
| `GGA` | time, lat, lat hemisphere, lon, lon hemisphere, fix quality, satellites, HDOP, altitude, geoid separation, station ID | empty latitude means no position; fix quality 0 means the same thing |
| `RMC` | time, status, lat, lon, speed (knots), course, date, mode | status `A` valid, `V` void; mode `R` RTK fixed, `F` float, `D` differential |
| `GSA` | mode, fix type (1/2/3), 12 PRNs, PDOP, HDOP, VDOP, system ID | one GSA per constellation on multi-GNSS receivers |
| `GSV` | number of messages, message number, satellites in view, then PRN/elevation/azimuth/SNR groups of four | up to four satellites per sentence, up to nine sentences per constellation |
| `VTG` | course, speed in knots, speed in km/h, mode | magnetic course is left unset on machines without a compass |
| `ZDA` | UTC time, day, month, year, local zone hours, local zone minutes | the only sentence that carries a full date and time together |
| `GLL` | lat, lon, time, status, mode | position only; useful when RMC is disabled |

### Coordinate format

`GGA`/`RMC`/`GLL` carry latitude as `ddmm.mmmm` and longitude as `dddmm.mmmm`,
with the hemisphere in the following field. `2241.59800,S` is 22°41.598′ south,
i.e. −22.69330°. The parser rejects minutes ≥ 60 instead of silently producing a
point in the wrong place.

### GGA fix quality

| Code | Meaning | Score weight earned |
| --- | --- | --- |
| 0 | no fix | 0.00 |
| 1 | autonomous GNSS | 0.55 |
| 2 | differential GNSS / SBAS | 0.75 |
| 3 | PPS | 0.70 |
| 4 | RTK fixed | 1.00 |
| 5 | RTK float | 0.90 |
| 6 | dead reckoning | 0.25 |
| 7 | manual input | 0.15 |
| 8 | simulation | 0.15 |

### Position-quality score

| Component | Weight | Breakpoints |
| --- | --- | --- |
| fix | 40 | the fix-quality table above |
| dilution | 25 | HDOP 1.0 → full, 2.0 → 0.85, 5.0 → 0.55, 10 → 0.25, 20 → 0.05, 30 → 0 (linear between) |
| satellites | 20 | 4 sats → 0.10, 6 → 0.45, 9 → 0.75, 12 → 0.95, 16 → 1.0 |
| integrity | 15 | half for a verified checksum, half for RMC status `A` (an unknown status is not penalised) |

Grades: ≥ 90 excellent, ≥ 75 good, ≥ 55 fair, ≥ 30 poor, otherwise unusable.
Fix quality 0 caps the total at 10.

## Project structure

```text
nmea-toolkit/
├── pyproject.toml
├── README.md
├── CHANGELOG.md
├── LICENSE
├── .gitignore
├── nmea_toolkit/
│   ├── __init__.py      # __version__, re-exports
│   ├── sentences.py     # framing, XOR checksum, GGA/RMC/GSA/GSV/VTG/ZDA/GLL, ddmm.mmmm
│   ├── quality.py       # fix labels, DOP bands, satellite heuristics, 0-100 score
│   ├── track.py         # haversine, bearing, speed/climb profiles, gaps, jitter
│   ├── stats.py         # percentiles, fix distribution, time to first fix, SNR
│   ├── render.py        # aligned tables, ASCII bars, sparklines, summary blocks
│   └── cli.py           # parse / summary / track / quality / sats / decode
└── tests/
    ├── __init__.py
    ├── test_sentences.py
    ├── test_quality.py
    ├── test_track.py
    ├── test_stats.py
    ├── test_render.py
    ├── test_cli.py
    └── data/
        ├── clean_fix.nmea            # multi-constellation GGA/RMC/GSA/GSV/VTG/ZDA, RTK fixed
        ├── no_fix.nmea               # fix quality 0, empty coordinate fields, 99.99 DOP
        ├── bad_checksum.nmea         # three corrupted checksums, one unterminated sentence
        ├── mixed_vendor.nmea         # banners, $PGRME, $PUBX,00, log noise, one bad checksum
        ├── southern_hemisphere.nmea  # S/E coordinates, DGPS, slow grader
        └── jitter_stationary.nmea    # parked truck, 0.4 m wander, 13 s dropout
```

## Tests

```console
$ python3 -m unittest discover -s tests -t .
```

One test module per package module plus end-to-end CLI tests, run against the
fixtures above.

## License

MIT - see [LICENSE](LICENSE). Copyright (c) 2026 Shonjoy Chatterjee.
