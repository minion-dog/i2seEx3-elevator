# Test reports

Written by `tools/test_report.py` (double-click `Run Tests.bat`). Do not edit by hand.
Every run adds a row; old rows are kept in `history.json`.

## Last run: GREEN

2026-12-02 17:41 UTC, commit `ceed057`, mode `all`.

| Suite | Result | Passed | Failed | Skipped | Seconds | Note |
|---|---|---|---|---|---|---|
| python tests | pass | 1038 | 0 | 0 | 520.6 | stress run 9.7 s; page frame 16.7 ms |
| lint (ruff) | pass | 1 | 0 | 0 | 0.0 |  |
| types (mypy) | pass | 1 | 0 | 0 | 5.8 |  |
| docs: word count | pass | 1 | 0 | 0 | 0.0 | 3296 of 3300 prose words in 6 spec files |
| docs: right-to-left | pass | 11 | 0 | 0 | 0.0 | 0 problems in 11 documents |
| code-line budgets | pass | 6 | 0 | 0 | 0.1 | sim/ 3249/3500, allocator/core + host 3819/4200, allocator/twin/ 1057/1100, web/ 1692/1700, allocator/esp32/ 199/200, tools/ 2867/2900 |
| planted bugs | pass | 27 | 0 | 0 | 33.5 | 27 of 27 planted bugs caught |

## Compared with the run before

- python tests: slower, 1.4 s before and 520.6 s now
- planted bugs: slower, 0.7 s before and 33.5 s now

## All runs, newest first

| When | Commit | Mode | Result | Passed | Failed | Seconds |
|---|---|---|---|---|---|---|
| 2026-12-02 17:41 UTC | `ceed057` | all | GREEN | 1085 | 0 | 560.1 |
| 2026-12-01 13:45 UTC | `9d07521` | all | GREEN | 39 | 0 | 8.3 |
| 2026-12-01 12:32 UTC | `none` | all | GREEN | 39 | 0 | 7.0 |
| 2026-12-01 12:27 UTC | `none` | all | GREEN | 39 | 0 | 1.9 |
| 2026-12-01 12:26 UTC | `none` | all | GREEN | 39 | 0 | 1.7 |
| 2026-12-01 12:25 UTC | `none` | all | GREEN | 39 | 0 | 1.8 |
| 2026-12-01 12:25 UTC | `none` | all | RED | 38 | 1 | 6.3 |
