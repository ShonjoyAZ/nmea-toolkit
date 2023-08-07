# Changelog

All notable changes to this project are documented here.

## [1.5.0] - 2023-08-07

- test: extend quality suite
- feat(render): add Style, visible_width, rule
- feat(render): add table, summary_block, bar
- feat(render): add sparkline, histogram, format_duration
- feat(render): add format_metres, format_bytes, resolve_width
- test: cover StyleTests, VisibleWidthTests
- test: cover RuleTests, TableTests, SummaryBlockTests
- test: cover BarTests, BarRowsTests, SparklineTests

## [1.4.0] - 2023-06-21

- test: cover TrackTests, QualityTests
- test: cover SatsTests, DecodeTests
- test: cover ArgumentTests
- feat(quality): add fix_label, fix_rating, is_rtk
- feat(quality): add DopBand, dilution_category, estimated_accuracy
- feat(quality): add dop_accuracy_table, satellite_assessment, ScoreComponent
- feat(quality): add position_grade, quality_score, score_gga
- test: cover gga_from

## [1.3.0] - 2023-03-03

- docs: expand tests
- chore: add MIT license
- chore: add .gitignore
- build: set up pyproject.toml
- feat(init): add __init__.py
- test: cover data_path
- test: cover fixture, lines_of
- test: cover sentences_of, decoded_of
