# Smart elevator

Maor and Noam, Ariel University, Introduction to Software Engineering, Ex3

[![tests](https://github.com/minion-dog/i2seex3-elevator/actions/workflows/tests.yml/badge.svg)](https://github.com/minion-dog/i2seex3-elevator/actions/workflows/tests.yml)
[![windows](https://github.com/minion-dog/i2seex3-elevator/actions/workflows/windows.yml/badge.svg)](https://github.com/minion-dog/i2seex3-elevator/actions/workflows/windows.yml)
[![firmware](https://github.com/minion-dog/i2seex3-elevator/actions/workflows/firmware.yml/badge.svg)](https://github.com/minion-dog/i2seex3-elevator/actions/workflows/firmware.yml)

![The live page: an office tower at night, two elevators, and why passenger R8 got elevator E1](docs/images/live-page.jpg)

The live page, 1:52 into `office_morning`: the simulation runs in the browser, and the allocator is the same C code, compiled to WebAssembly. Tapping a person shows why they got their elevator.

## Try it

**Live, nothing to install:** https://minion-dog.github.io/i2seEx3-elevator/ (the QR code is under "Link & QR" in the page). Pick a scenario or drop your own `config.json` and `requests.csv`, add passengers, break an elevator, compare the three methods, download `output.csv`, `stops.csv` and the run log.

On the PC:

1. Download the ZIP (Code, Download ZIP) and unzip it.
2. Double-click `Run Demo.bat`. It needs only Python 3.10 or newer, installs nothing, and opens the race page. Without Python it opens the recorded page.
3. For the tests: double-click `Setup.bat` once, then `Run Tests.bat`.

The board: `Flash Board.bat` writes the firmware to an ESP32 on USB and checks it. On a real ESP32 (4 Dec 2026) all 262 answers equal the PC's, 9 ms each on average.

On Linux: `./run_demo.sh`, `./setup.sh`, `./run_tests.sh`. The older recorded race page is `docs/demo/index.html`.

## What it is

- A simulator on the PC (Python, standard library only): elevators, doors, passengers and time.
- One allocator, written in C, answers one question for each request: which elevator takes it. One JSON line in, one line out.
- The same C runs on the PC as a stand-in process and on an ESP32, over the USB cable or Wi-Fi. A Python twin answers the same lines: it is the test oracle, and the fallback on a PC without a C compiler.
- Three methods: Nearest elevator (the simple one), Least added time (ours: the new passenger's own time plus the time added to everyone already assigned to that elevator), and Least added time with parking (an idle elevator waits on the floor most recent requests came from).
- The live page runs the world rules in JavaScript and the C allocator as WebAssembly; on 147 runs its `output.csv` equals the Python simulator's, byte for byte. It also talks to an ESP32 over USB from the browser (Chrome or Edge).
- The race page replays two methods on the same requests, side by side. It is one offline HTML file.
- Input and output follow the class's shared JSON and CSV contract, kept unchanged in `contract/` (by Raz Maliah and Shirel).

## Result

Mean total time of a passenger, from the request to the doors opening at the destination, in seconds. The comparison set: 40 scenarios fixed by seed and pinned by a SHA-256, 5 per row, 200 requests each, run with the three methods through the C allocator (`python -m sim compare`).

| Building | Traffic | Nearest elevator | Least added time | With parking |
|---|---|---|---|---|
| `ariel_tower` | morning | 117.6 | 73.7 | 71.2 |
| `ariel_tower` | lunch | 101.9 | 50.9 | 49.8 |
| `ariel_tower` | afternoon | 130.4 | 76.7 | 72.0 |
| `ariel_tower` | mixed | 115.4 | 90.8 | 89.0 |
| `tower_20_floors` | morning | 89.2 | 42.4 | 39.0 |
| `tower_20_floors` | lunch | 70.7 | 37.8 | 36.3 |
| `tower_20_floors` | afternoon | 99.8 | 43.5 | 42.1 |
| `tower_20_floors` | mixed | 63.1 | 37.6 | 37.9 |

On the comparison set, both of our methods are lower than Nearest elevator in every row and left nobody behind (Nearest elevator: 116 passengers over the 40 scenarios). Parking is the lowest in 7 of 8 rows; in the 20-floor mixed traffic it loses by 0.3 s, because no floor stands out there. Under overload both methods leave passengers behind (demo scenario `tower_overload`). The baseline is simple on purpose, so this does not show that the method beats real elevator systems. The same numbers, with the 90th percentile, the mean wait and the worst scenario of each row, are written by a tool from a fresh run in `docs/06_CONCLUSION.md`.

The recorded race page shows a different run: the demo scenario `office_morning`, one seed, 200 requests. There the mean total is 111.7 s with Nearest elevator and 66.4 s with Least added time.

## What makes it more than the assignment asks

| What | Where to see it |
|---|---|
| The same C gives the same answers on the PC, in the Python twin and on a 32-bit CPU without floating point, checked bit for bit | `tests/test_parity.py`, `tools/riscv_check.py` |
| "Why this elevator?": for every request, each candidate's own time, added time and cost | The live page: tap a person |
| A live simulator in the browser running the real C allocator, equal to the Python one on 147 runs | `web/live/`, `tools/live_parity.mjs`, TC-LIVE-1 |
| Reads other pairs' config and request files, even outside the class contract, and says what it changed | The live page: "Your files" |
| ESP32 settings from the browser: speed, Wi-Fi, and a check that the board answers like the page | The live page: "ESP32 board" |
| The load rule of the comparison set was fixed before the method existed; the requests were pinned by a SHA-256 before the methods were compared | `scenarios/comparison_set.json`, TC-GEN-30 |
| 27 planted bugs, and 10 more planted blind by a fresh agent: all caught | `tools/planted_bugs.py` |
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
| 8 | Simulation and GUI | `web/live/` (the live page), `web/app.js`, `docs/demo/index.html`, TC-ENG-1, TC-WEB-4 |
| 9 | Testing strategy | `docs/05_TESTING.md`, the last saved test report `docs/test-reports/README.md`, TC-TOOL-31, TC-TOOL-13 |
| 10 | Output format | `sim/recording.py`, TC-REC-1, TC-REC-2 |
| 11 | ESP over BLE or Wi-Fi | `allocator/esp32/`, TC-BRD-11. Done: a real ESP32 answers every stored line as the PC does, over the USB cable; Wi-Fi and Bluetooth are in the firmware |
| 12 | Conclusion | `docs/06_CONCLUSION.md`, `tools/make_conclusion.py`, TC-DOC-22, TC-DOC-23 |

## Documents

| Path | What |
|---|---|
| `docs/01_SOW.md` to `docs/05_TESTING.md` | The spec in Hebrew: scope, the problem, the design, use cases, testing |
| `docs/06_CONCLUSION.md`, `docs/07_BY_HAND.md` | The conclusion, and the 4-floor scenario worked out by hand |

## How it was made

Maor and Noam decided what the system does and checked it. An AI assistant (Claude, by Anthropic) wrote most of the code, the tests and the documents from those decisions; every part is checked by the tests that run on every push.
