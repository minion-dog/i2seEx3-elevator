# Smart elevator

Maor and Noam, Ariel University, Introduction to Software Engineering, Ex3

[![tests](https://github.com/minion-dog/i2seex3-elevator/actions/workflows/tests.yml/badge.svg)](https://github.com/minion-dog/i2seex3-elevator/actions/workflows/tests.yml)
[![windows](https://github.com/minion-dog/i2seex3-elevator/actions/workflows/windows.yml/badge.svg)](https://github.com/minion-dog/i2seex3-elevator/actions/workflows/windows.yml)
[![firmware](https://github.com/minion-dog/i2seex3-elevator/actions/workflows/firmware.yml/badge.svg)](https://github.com/minion-dog/i2seex3-elevator/actions/workflows/firmware.yml)

![The race page: the same 200 requests of an office morning, Nearest elevator on the left, Least added time on the right, and the costs behind request R41](docs/images/race-page.jpg)

The race page at 8:30 into the demo scenario `office_morning`: both methods get the same requests. Selecting R41 shows why Least added time sent it to E2.

## Try it

1. Download the ZIP (Code, Download ZIP) and unzip it.
2. Double-click `Run Demo.bat`. It needs only Python 3.10 or newer, installs nothing, and opens the race page. Without Python it opens the recorded page.
3. For the tests: double-click `Setup.bat` once, then `Run Tests.bat`.

The board: `Flash Board.bat` writes the firmware to an ESP32 on USB. It waits for a real board; none has run it yet.

On Linux: `./run_demo.sh`, `./setup.sh`, `./run_tests.sh`. There is no live link yet: the recorded page is `docs/demo/index.html`, open it from the ZIP.

## What it is

- A simulator on the PC (Python, standard library only): elevators, doors, passengers and time.
- One allocator, written in C, answers one question for each request: which elevator takes it. One JSON line in, one line out.
- The same C runs on the PC as a stand-in process and on an ESP32, over the USB cable or Wi-Fi. A Python twin answers the same lines: it is the test oracle, and the fallback on a PC without a C compiler.
- Two methods: Nearest elevator (the simple one) and Least added time (ours: the new passenger's own time plus the time added to everyone already assigned to that elevator).
- The race page replays both methods on the same requests, side by side. It is one offline HTML file.
- Input and output follow the class's shared JSON and CSV contract, kept unchanged in `contract/` (by Raz Maliah and Shirel).

## Result

Mean total time of a passenger, from the request to the doors opening at the destination, in seconds. The comparison set: 40 scenarios fixed by seed and pinned by a SHA-256, 5 per row, 200 requests each, run with both methods through the C allocator (`python -m sim compare`).

| Building | Traffic | Nearest elevator | Least added time |
|---|---|---|---|
| `ariel_tower` | morning | 117.6 | 73.7 |
| `ariel_tower` | lunch | 101.9 | 50.9 |
| `ariel_tower` | afternoon | 130.4 | 76.7 |
| `ariel_tower` | mixed | 115.4 | 90.8 |
| `tower_20_floors` | morning | 89.2 | 42.4 |
| `tower_20_floors` | lunch | 70.7 | 37.8 |
| `tower_20_floors` | afternoon | 99.8 | 43.5 |
| `tower_20_floors` | mixed | 63.1 | 37.6 |

On the comparison set, Least added time is lower in every row and left nobody behind (Nearest elevator: 116 passengers over the 40 scenarios). Under overload both methods leave passengers behind (demo scenario `tower_overload`). The baseline is simple on purpose, so this does not show that the method beats real elevator systems. The same numbers, with the 90th percentile, the mean wait and the worst scenario of each row, are written by a tool from a fresh run in `docs/06_CONCLUSION.md`.

The race of the picture is a different run: the demo scenario `office_morning`, one seed, 200 requests. There the mean total is 111.7 s with Nearest elevator and 66.4 s with Least added time.

## What makes it more than the assignment asks

| What | Where to see it |
|---|---|
| The same C gives the same answers on the PC, in the Python twin and on a 32-bit CPU without floating point, checked bit for bit | `tests/test_parity.py`, `tools/riscv_check.py` |
| "Why this elevator?": for every request, each candidate's own time, added time and cost | The race page: click a request |
| The load rule of the comparison set was fixed before the method existed; the requests were pinned by a SHA-256 before the methods were compared | `scenarios/comparison_set.json`, TC-GEN-30 |
| 27 planted bugs, and 10 more planted blind by a fresh agent: all caught | `tools/planted_bugs.py`, `plans/BUILD_LOG.md` |
| Runs on a PC with nothing but Python; `Setup.bat` fetches a private Python, pinned by hash, when there is none | `Setup.bat`, the `windows` workflow |

## The assignment sheet

`python tools/sheet_check.py` prints this table and runs the tests it names.

| Item | Sheet | Covered by |
|---|---|---|
| 1 | Repo | this README, the four starters, TC-BAT-4 |
| 2 | Optimization problem | `docs/02_PROBLEM.md`, TC-MET-1 |
| 3 | High-level design | `docs/03_DESIGN.md`, TC-DOC-26, TC-CON-27 |
| 4 | Low-level design | `docs/03_DESIGN.md` (class and sequence diagrams), TC-DOC-25, TC-X-40 |
| 5 | Allocation method | `allocator/core/methods.c`, TC-LAT-2, TC-LAT-13 |
| 6 | Simulation parameters, JSON | `sim/contract_io.py`, TC-CON-3b, TC-GEN-2 |
| 7 | Request list and generator | `sim/generator.py`, TC-CON-12, TC-GEN-14 |
| 8 | Simulation and GUI | `web/app.js`, `docs/demo/index.html`, TC-ENG-1, TC-WEB-4 |
| 9 | Testing strategy | `docs/05_TESTING.md`, the last saved test report `docs/test-reports/README.md`, TC-TOOL-31, TC-TOOL-13 |
| 10 | Output format | `sim/recording.py`, TC-REC-1, TC-REC-2 |
| 11 | ESP over BLE or Wi-Fi | `allocator/esp32/`, TC-BRD-11. OPEN: builds for ESP32, S3 and C3 in CI, but no real board has run it (`board-report.txt` closes it) |
| 12 | Conclusion | `docs/06_CONCLUSION.md`, `tools/make_conclusion.py`, TC-DOC-22, TC-DOC-23 |

## Documents

| Path | What |
|---|---|
| `docs/01_SOW.md` to `docs/05_TESTING.md` | The spec in Hebrew: scope, the problem, the design, use cases, testing |
| `docs/06_CONCLUSION.md`, `docs/07_BY_HAND.md` | The conclusion, and the 4-floor scenario worked out by hand |
| `docs/DECISIONS.md`, `docs/AI_USAGE.md` | Every decision with its reason; what the AI assistant did and how it was checked |
| `plans/` | The plan, the build spec and the build diary |
