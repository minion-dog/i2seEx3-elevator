# M0 plan: Ground and spec

- **Status, 1 Dec 2026:** built on 1 Dec (ahead of approval, while Maor was away for an hour), then pushed to `minion-dog/i2seEx3-elevator` on his go. Maor answered the 7 questions below: OK to all (D19 to D22 in `docs/DECISIONS.md`). **Still open for M0:** `setup-report.txt` from his PC, his read of the Hebrew spec, and a look at the three diagrams on GitHub.
- **Source:** `plans/PLAN.md` v1.1 §10 (M0) and `plans/KICKOFF_M0.md`.
- If Maor changes something after reading the spec, the documents are fixed first, then the code.

## The 7 questions, answered by Maor on 1 Dec: OK to all

| # | Question | Answer (proposed by Claude, accepted by Maor) |
|---|---|---|
| 1 | Where does the build run: this cloud session, or your PC? | Cloud. You only double-click the `.bat` files |
| 2 | Which ESP32 board do you have? | "Not found yet" is fine until M4 |
| 3 | D17: firmware with the Arduino core through PlatformIO? | Yes |
| 4 | The repo | GitHub did not let Claude create it. Maor created `minion-dog/i2seEx3-elevator` (public) himself and chose to push to `main` right away (D22) |
| 5 | D19, tie rule: "earliest pickup" and "earliest arrival at the source" are the same moment (doors fully open at the source on a pass going the passenger's way). **Note:** the prototype does it differently when no elevator has room: it uses the passenger's own pickup, which is "never" for a left-behind passenger, so the tie falls to config order. The plan wins over the prototype, so D19 follows the plan's words | Accepted: D19 |
| 6 | D20: at a departure report, boarded = reported `persons` minus the riders who stayed; the first that many in line boarded | Accepted: D20 |
| 7 | The Hebrew glossary: מקצה (allocator), מחליף (stand-in), מעבר (sweep), נשאר בחוץ (left behind), בקשה חוזרת (retry), דיווח יציאה (departure report), נסיעה פתוחה (open trip), דף צפייה (replay page) | Accepted (D21) |

Smaller points the plan did not answer. They are still proposals, to settle in the milestone that needs them (the spec lists them by description only, nothing was invented):
- What "reported full" means for Nearest elevator. Proposal: `persons` equals `max_persons`, or `load_kg` plus 80 is above `max_weight_kg`.
- The key names of our scenario file (weight, outages, traffic). They are fixed in M2b, with a schema.
- The stand-in's TCP port. Proposal: any free port, printed by the stand-in (as the echo server does now).
- The method names in `docs/03_DESIGN.md` beyond PLAN §9 (for example `Building.serving`, `ElevatorModel.serves`, `Trip.total_time`) are a first proposal; M1 refines them and M5 checks them against the code.

## What `Setup.bat` installs (your OK on this plan covers it)

Everything goes into the folder `.venv` inside the project. Nothing system-wide, no admin rights.
1. The Python packages of `requirements-dev.txt`: `jsonschema`, `pytest`, `ruff`, `mypy`, `types-jsonschema`.
2. Only if no C compiler is found: the pip package `ziglang` (Zig's C compiler, about 80 MB).
It needs Python itself to be installed first. If it is missing, it says how to get it from the Microsoft Store and stops.

## Tasks

### A. Ground

| # | Task | Files | Proof | State |
|---|---|---|---|---|
| A1 | Folder layout of PLAN §8 | one-line `README.md` in `sim/`, `web/`, `scenarios/`, `allocator/core`, `allocator/host`, `allocator/esp32`, `allocator/tests` | folders exist | done |
| A2 | Project settings | `pyproject.toml`, `requirements.txt`, `requirements-dev.txt`, `.gitignore` (+ `setup-report.txt`) | ruff and mypy read them | done |
| A3 | Contract tests | `tests/test_contract_files.py` | TC-CON-1 hashes (3 files), TC-CON-2 example passes the schema, TC-CON-3 extra key rejected | green |
| A4 | C echo server over local TCP, the seed of the stand-in | `allocator/host/echo_server.c`, `tools/c_build.py`, `tests/test_echo_server.py` | TC-NET-1 answers one line, TC-NET-2 lines in order, TC-NET-3 over-long line gets `error` | green on Linux with gcc, clang and Zig, also under the sanitizers. The Windows build compiles (cross-compiled with Zig); it has not run on Windows yet |
| A5 | Word count, prose only | `tools/word_count.py`, `tests/test_word_count.py` | TC-DOC-1 to 4 | green |
| A6 | Right-to-left check, 8 rules | `tools/rtl_check.py`, `tests/test_rtl_check.py` | TC-DOC-5 to 11 | green |
| A7 | Planted bugs, stub with 2 bugs | `tools/planted_bugs.py`, `tests/test_planted_bugs.py` | TC-TOOL-5, 6; PB-1 caught by TC-CON-1, PB-2 by TC-DOC-2 | green |
| A8 | Test report, old runs kept | `tools/test_report.py`, `tests/test_test_report.py`, `docs/test-reports/` | TC-TOOL-1 to 4; `./run_tests.sh` | green |
| A9 | Tool check | `tools/tool_check.py` writes `setup-report.txt` | run here: Python, packages, compilers, echo answered | done on Linux |
| A10 | Starters | `Setup.bat`, `Run Tests.bat`, twins `setup.sh`, `run_tests.sh` | `setup.sh` ran in a clean copy: exit 0. **The `.bat` files have not run anywhere yet** | needs Maor's double-click |
| A11 | CI | `.github/workflows/tests.yml` (Linux, sanitizers) | runs on GitHub on every push | first run: see the Actions tab of the repo |
| A12 | Reviewer questions | `tests/spec_questions.md` | used by check 4 below | done |

### B. The Hebrew spec (drafts)

| # | File | Prose words |
|---|---|---|
| B1 | `docs/01_SOW.md` | 326 |
| B2 | `docs/02_PROBLEM.md` | 610 |
| B3 | `docs/03_DESIGN.md` (block, class and sequence diagrams in Mermaid) | 681 |
| B4 | `docs/04_USE_CASES_SRS.md` | 342 |
| B5 | `docs/05_TESTING.md` | 263 |
| B6 | `docs/DECISIONS.md` (D1 to D18, D12b, D18b, plan v1.1, proposals D19 and D20) | not counted |
| B7 | `docs/AI_USAGE.md` (rows 1 to 7) | not counted |

Total: 2,222 prose words (limit 3,300). The three Mermaid diagrams were proofread but not drawn by Claude: Maor looks at them on GitHub (`docs/03_DESIGN.md`).

### C. The class message

`docs/CLASS_MESSAGE_DRAFT.md`: a short Hebrew draft with the 5 questions. Maor decides whether to send it. Nobody else posts it.

## M0 checks (PLAN §10)

| # | Check | Result on 1 Dec |
|---|---|---|
| 1 | `Run Tests` green with the M0 tests | `./run_tests.sh` with sanitizers: GREEN, also in a fresh unzipped copy after `./setup.sh`. 25 tests, ruff, mypy, word count, right-to-left 0 problems in 9 documents, 2 of 2 planted bugs caught |
| 2 | `setup-report.txt` from Maor's PC | **open:** Maor double-clicks `Setup.bat` and sends the file |
| 3 | Word count at or under 3,300; right-to-left 0 errors | 2,222; 0 |
| 4 | A fresh reviewer who saw only `docs/` answers the 5 questions | 5 of 5: every expected point of `tests/spec_questions.md` was in its answers. It also found 7 mismatches between the files (for example: the 0.01 s check did not say "with fixed boarding times"; the list of M0 tests was short); these were fixed. Its list of wording nits (one Hebrew word used for two things, a few hard sentences) is left for Maor's read |
| 5 | Maor read the spec and approves it | **open** |

## Not part of M0, noted for later

- `requirements.lock.txt` is written by `Setup.bat` on Maor's PC (the pins of PLAN §3). CI switches to it once it exists.
- CI's firmware compile (PLAN §3) starts in M4, when there is firmware.
