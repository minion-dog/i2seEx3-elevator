# BUILD_LOG: the diary of the build

What is done, what is next, and what was decided on the way. Newest entry first. Written by the main session after every push, so that a lost session can be continued from here.


## 3 Dec 2026: the real board passes; the gap of class 7 is closed

- Done: `python -m sim check` and a "Check only" button for building files (D73); one settings menu (D74); a speed race of no parking, parking and a rollout (D75); GitHub Pages is on: https://minion-dog.github.io/i2seEx3-elevator/
- Race, 30 rounds, 240 scenarios of 150 requests, seeds from 1000: parking 56.00 s, no parking 57.38 s, rollout 60.91 s (20 times slower to compute). Maor keeps parking.
- Real board, on Maor's PC: ESP32-D0WD-V3 on an HW-463 board, CP2102 USB chip on COM3 (needed the Silicon Labs driver and a data cable). Flash Board.bat wrote and verified the program while BOOT was held. The page's board check: all 1,150 replies equal to the page's allocator; slowest 74 ms, mean 22.5 ms.
- Found on the way: this board does not enter download mode by itself; BOOT has to be held while "Reading the board's chip type" shows.
- Next: nothing blocks the hand-in. Optional: a Wi-Fi run on the board.

## Where the build stands

| Step | State |
|---|---|
| M0 Ground and spec | built, pushed, green on Linux and Windows |
| Phase 0: plan v1.3, build spec, hardened build helper | pushed (`3d2c0c6`) |
| Starters by the written rules, private Python, Windows CI from the real ZIP | pushed (`90e1526`), green on Linux and on three Windows paths |
| Hebrew spec synced to plan v1.3; stored prototype answers; firmware size check | pushed (`8889d18`), green |
| M1 Thin slice | built, reviewed, integrated (entry 4) |
| M3, first step: three looks as stills | done: look A, the section drawing, picked by the panel (`docs/looks/`) |
| M2a One set of rules | built, reviewed, integrated (entry 5) |
| M2b Best method and stress | built, reviewed, integrated with M3 and M4 (entry 6) |
| M3 The race page | built, reviewed twice, integrated (entry 8) |
| Stand-out: a chip-like CPU (RISC-V, doubles in software) | built, passing (entry 8) |
| M4 Board-ready, first part | built and reviewed (entry 7); the run on a real board waits for Maor |
| M5 Wrap-up (README, conclusion, by-hand sheet, final docs, video, slides) | built, reviewed, integrated (entry 9) |
| On `main` | `74108c1`, 2 Dec 2026: M0 to M5 and the saved test report; CI green on Linux, Windows (3 paths), firmware (3 chips, images published on `firmware`) and RISC-V. The tag `handin-1` was not made: the build session could not push a tag |
| What waits for Maor | the list at the end of entry 9 |
| Maor's answers, 2 Dec 2026 (his message) | "Ex5" is the course's final project: a separate project that improves one of the earlier ones and is presented. The board for the class comes from the lecturer; Maor's own board is at home, its model unknown. The deadline is not known yet. For Ex5 the pair picked Ex2, not Ex3; Ex3 was finished to stand out on its own. The real-board run and a live link are the upgrades the lecturer named |

Open for Maor at the end (never claimed before he did them): a real double-click of `Run Demo.bat` on his PC; his read of the Hebrew files; the by-hand sheet; the board; the 3 clicks for the live link; the defence questions with Noam.

## 2 Dec 2026, entry 9: M5, the hand-in

**What was built.** `README.md` (English, as the pair's Ex2 README: what it is, the 3 run steps first, one picture, the result table, the 12 sheet items with their checks). `docs/06_CONCLUSION.md`: every number is written by `tools/make_conclusion.py` from a fresh `compare`, and a test compares them. `docs/07_BY_HAND.md`: the 4-floor scenario worked out with a calculator, where the two methods choose differently for R3 and the sheet shows why (E1 adds 6 s to R1 and saves R3 10 s); a test compares every number with a run. `tools/sheet_check.py`: the 12 items of the assignment sheet with the checks that cover them; item 11 stays OPEN until `board-report.txt` exists and says the board's answers equal the PC's. The video, `docs/video/ex3-demo.mp4` (46 s, made by `tools/make_video.py` from the real page with `?tour=1`, five beats with Hebrew captions). Four slides, `docs/slides/` (HTML and PDF, in the page's look). The final Hebrew docs 01 to 05, equal to the code (a test finds every name of `03_DESIGN.md` in the code). The board check in `Flash Board.bat` now writes `board-report.txt`. `Run Demo.bat` now also runs the comparison, so the page's table is never empty.

**Reviews.** A reviewer in the lecturer's place graded the first version 81 of 100 and listed 15 points; a second reviewer checked the Hebrew against the code. Fixed: the empty comparison in the demo, a hand font whose ayin read like a 3, a by-hand sheet that could not show why the methods differ, the missing board report, wrong-direction Hebrew lines on GitHub, numbers that drifted between documents, and a sheet check that could say "0 failing" while a test was red. Not fixable here: the real board, and Maor's and Noam's own reading.

**Checks, as run by the integrator on the exact tree of the commit:** `python tools/test_report.py --no-save` GREEN: 1,038 tests pass, 27 of 27 planted bugs caught, the 1,000-request run 9.9 s, the page's mean frame 16.7 ms; with `EX3_SANITIZE=1` and `--quick` GREEN (926 pass, 112 slow ones left out); ruff and mypy clean; 3,296 of 3,300 words in the spec documents; 0 right-to-left problems in 11 documents; code lines sim/ 3,249 of 3,500, C core and host 3,819 of 4,200, twin 1,057 of 1,100, web/ 1,692 of 1,700, esp32 199 of 200, tools/ 2,867 of 2,900; `./run_demo.sh` exits 0 (17.1 s with the C stand-in, the comparison included); `tools/sheet_check.py`: 10 of 12 covered, item 11 OPEN (no board yet), item 9 waiting for the saved full test report, which is made right after this commit on its exact tree and committed next.

**What waits for Maor** (never claimed before he did it): a real double-click of `Run Demo.bat` on his PC; reading the Hebrew files and the decisions D23 to D57, and confirming or changing them; checking the by-hand sheet with a calculator; the board: `Flash Board.bat`, then sending back `board-report.txt`; GitHub Pages, three clicks, for a live link to `docs/demo/index.html`; with Noam, answering the defence questions without the code.

## 2 Dec 2026, entry 8: M3, the race page, and the chip-like CPU

**The race page.** One offline HTML file (`out/demo.html`, made by `python -m sim demo`; the recorded copy `docs/demo/index.html`) that replays the two methods on the same requests side by side, in look A, "the section drawing". Each method has a cross-section of the building: elevators move by the motion formula of BUILD_SPEC 3 (the same as `sim/motion.py`, checked at 100 times per elevator), doors open and close, waiting passengers stand on their floor tagged with the elevator they were given, left-behind passengers are marked. Live numbers per panel with the leader. Speeds x1, x10, x100, pause, a scrubber, the space key, Hebrew and English, a phone layout. The side column: the decision list (each request, the elevator each method chose, its state in each run), "Why this elevator?" (every candidate's own time + added time = cost, from `explain`), and the comparison of the 40 scenarios. `?tour=1` plays a scripted tour for the video.

**How it was built.** Two builders, two reviewers (the look against the chosen mock; the truth of every number against `recording.json`), a fixer, a recheck, and a second fix round: the first round had fitted the page into 1,300 lines by cutting the tour player, the motion cues and the phone layout, so the budget was raised (D55) and they came back.

**Checks:** 34 page tests (Python, Node and a headless browser): positions equal `motion.py`; every waiting group equals the data at 1280x720, 1100x700 and 390x844 in both languages; every request's row names the elevator of `output.csv` for both methods; no console error and no outside request; the recorded copy equals a fresh run. A 6-elevator, 300-passenger race plays at x10 with a mean frame of 16.7 ms (the screen's own rate); the page's work is 0.6 ms per frame.

**The chip-like CPU (stand-out 3).** `tools/riscv_check.py` builds the C core and the stand-in for a 32-bit RISC-V CPU with no floating-point unit (every `double` in software), runs them under an emulator, and compares every reply with the PC build: 375 replies in 4 stored streams, equal byte for byte except the allocator's own size in `info` (D56). Its own CI workflow, `riscv`. A portability check: it does not show that the board works.

## 2 Dec 2026, entry 7: M4, first part: the board is ready to be written

**What it is.** The firmware wrapper (`allocator/esp32/src/main.cpp`, 199 of 200 lines) puts the same C core on an ESP32 and answers the same lines over the USB cable and over Wi-Fi (TCP port 3333), with one allocator, one line reader and one 4,096-byte reply buffer for both. It answers two messages of its own: `wifi` (over the cable only; the password is stored on the board and never sent back) and `board` (the chip, free memory, the smallest free stack, lines answered). `Flash Board.bat` finds the board, reads its chip, downloads the image CI built for that chip, checks its SHA-256, writes it, checks that the board answers, and sends the Wi-Fi details from `wifi.local.txt`. CI builds one image per family (ESP32, S3, C3) and, after a push to `main`, puts them on the branch `firmware` (D54).

**How it was checked without a board.** A fake board on this PC (fake Arduino, Wi-Fi and storage headers that model arduino-esp32 2.0.17): the wrapper and the core are built with g++, clang++ and Zig, also for 32-bit RISC-V, and every reply is compared with the PC stand-in's (TC-BRD-10 to 29, 90 to 96). Every bug planted in `main.cpp` was caught. The flash tool is tested with fake ports, a fake `esptool` and fake downloads (TC-BRD-30 to 66).

**What the embedded reviewer found, and what was done:**

| Finding | Done |
|---|---|
| Nothing built or published the images the flash tool downloads | CI merges the parts into one image per chip and publishes them on `firmware` after a push to `main` |
| A malformed `wifi` line made the board write through a NULL pointer | Refused; four new cases |
| S3 and C3 boards plugged in by the chip's own USB port would never answer | One image per family answers on both ports |
| The S3 image was built for 8 MB of flash and would not start on 4 MB boards | Built for 4 MB |
| A half line on one channel blocked the other with no limit | Dropped after 2 s of silence |
| Wi-Fi power saving delayed every answer over TCP | Off |

**Firmware CI on the trial branch** (run `46908940492`): all three families build with the strict warnings on the core's six files, and each gives one image to write at address 0. Static memory: ESP32 117,476, S3 117,588, C3 111,804 of the 118,000-byte budget. Little room is left: the hard limit of a classic ESP32 is about 124,500 bytes.

**Not checked here, and why:** the firmware is built only in CI (no PlatformIO here); nothing ran on a real board. The real run, the time per answer on the board, and Wi-Fi on Maor's network wait for his board (PLAN M4, D35).

## 2 Dec 2026, entry 6: M2b is built and reviewed

**What M2b is.** The pair's own method, Least added time, in the twin and in C, giving the same replies bit for bit: for each candidate elevator the copy is played twice, without and with the new passenger, and the cost is the new passenger's own time plus the time added to everyone already assigned. `explain` gives every candidate's numbers, in pages of 8 (D49). Our scenario file with its schema, the request generator (morning, lunch, afternoon, mixed; the lobby is the main entry floor, D50), the metrics, the demo set of 9 scenarios, the fixed comparison set of 40 scenarios, and the command line: `run --scenario`, `compare`, `generate`, `demo`.

**How it was built.** Three workflows: the simulator side (one builder, one reviewer, one fixer); the method (twin, then C, two reviewers, two fixers, a recheck); the join (command line, stress and safety checks, planted bugs, then 10 bugs planted blind by a fresh agent, one reviewer, one fixer). Two small agents between them: the lobby rule and the closing points.

**The comparison, as it came out** (both methods through the wire, the C stand-in, the comparison set fixed before the method existed; mean total time over 5 seeds, seconds):

| Building | Traffic | Nearest elevator | Least added time |
|---|---|---|---|
| ariel_tower | morning_up | 117.6 | 73.7 |
| ariel_tower | lunch | 101.9 | 50.9 |
| ariel_tower | afternoon_down | 130.4 | 76.7 |
| ariel_tower | mixed | 115.4 | 90.8 |
| tower_20_floors | morning_up | 89.2 | 42.4 |
| tower_20_floors | lunch | 70.7 | 37.8 |
| tower_20_floors | afternoon_down | 99.8 | 43.5 |
| tower_20_floors | mixed | 63.1 | 37.6 |

Least added time is at or below Nearest elevator on 4 of 4 kinds of traffic, in every row, and nobody was left behind with it on the comparison set (Nearest elevator: 116 passengers over the 40 scenarios). The twin gives the same `comparison.json`, byte for byte.

**What was found, and what was done:**

| Finding | Done |
|---|---|
| The work budget P9 was a fixed number that correct code passes under heavy load | Tied to the open trips (D53); the "scan every trip" bug still trips it |
| `play_overruns` also counts a rule a copy cannot follow after a contradiction | Spec and decision row D52; it is 0 whenever `contradictions` is 0 |
| Parking floors outweighed the lobby 2 to 1 in morning traffic | The lobby takes 70% of the entry trips (D50 amended), before any method was compared |
| A loader that ignored the seed, or a verdict counted on "any" row, would pass | The 40 comparison lists are pinned by a SHA-256 (D51); new tests for the verdict and the seeds |
| The Windows demo check still looked for the M1 demo folder | It looks for the M2b files and the page |
| A failing test could write its log into the project's `out/` | Every end-to-end test writes into a temporary folder |

**Planted bugs.** The builders planted 27 (2 of them from M0), at least 2 in each of motion, the engine, the elevator rules, the contract adapter and the C cost code: 27 of 27 caught, each by the test it names. A fresh agent that never saw the tests planted 10 more over 9 files, 3 of them in C: 10 of 10 caught; 7 were located by the first failing test, and the other 3 by their own module's tests (checked one by one).

**Checks, as run by the integrator on the exact tree of the commit:** `python tools/test_report.py --no-save`: 1,001 tests passed and 1 failed (TC-CON-27: `sim/page.py` named the contract key `lobby_floor`; now read through `sim/recording.py`, which owns recording.json, and the affected 96 tests pass again), 27 of 27 planted bugs caught, the 1,000-request stress run 9.5 s, the page's mean frame 16.7 ms; the same with `EX3_SANITIZE=1` and `--quick`: 893 passed, the same one failure, now fixed; ruff and mypy clean (65 files); code lines sim/ 3,233 of 3,500, C core and host 3,819 of 4,200, twin 1,057 of 1,100, web/ 1,679 of 1,700, esp32 199 of 200, tools/ 2,270 of 2,600; contract files unchanged; 0 right-to-left problems; `./run_demo.sh` exits 0 with the C stand-in and writes the page (3.0 s); `python tools/riscv_check.py` PASS. M2b, M3 and the first part of M4 went to `main` in one commit, because the command line of M2b and the page of M3 share `sim/__main__.py`. The first CI run failed in two tests: TC-BRD-85 assumed that Zig is installed (now it does not), and on Windows clang measured the board wrapper's `serve()` at 536 bytes of stack, over the host test's 512; the wrapper now has its own limit of 768 bytes in that test (the loop task has 8 KB; the chip build applies 512 to the core only). The second run failed only on Windows: the runner's LLVM clang 20 is older than its Microsoft C++ library expects (error STL1000), so the board test now passes that library's own switch for this case on Windows. The third run failed only in the board test on Windows again: Microsoft's C++ library needs C++14 or newer, so on Windows the board test builds its driver as C++14; Linux still checks the wrapper as C++11, the chip build's standard.

## 2 Dec 2026, entry 5: M2a is built, reviewed and integrated

**What M2a is.** One set of rules on both sides of the wire. The allocator's Python twin (`allocator/twin/`) answers the same lines as the C core, bit for bit. Both keep the tracked model of BUILD_SPEC §7: who rides, who waits, the leg, the doors, and a throwaway copy of the elevator (`look_ahead`) that plays the same state machine as the simulator. `predict` gives every open trip's pickup and drop-off. The C state machine (`allocator/core/machine.c`) is a line-for-line port of `sim/elevator_machine.py`. When no C compiler proves itself, the demo ladder runs the twin.

**How it was built.** Five builders (the twin's shell; the twin's model; the C machine; the C model; the join), three reviewers (the model; the port; the tests: 21 findings, 4 high), one fix agent per lane, and a fresh recheck. The integrator settled the points left open (decisions D44 to D49) and one more fix agent closed the last three code points.

**What was found, and what was done:**

| Finding | Done |
|---|---|
| With a door time of 0, the copy of a stop begun from idle opened its doors before the passenger was assigned | The copy replays such a stop from idle, as the engine does (`from_idle`, D48) |
| The allocator assumed 80 kg, or a heavier measured weight only | The latest measured weight, lighter or heavier, for every elevator (D47) |
| Elevator events of one instant in config order put a later elevator up to EPS after its own time | Events go by their own times; only exactly equal times by config order (D46) |
| A full `predict` page did not fit the board's 4,096-byte reply; the PC used 16,384 | One buffer of 4,096 on both; pages of 8 trips; a worst-case page measures 3,728 bytes (D45). `explain` will be paged the same way (D49) |
| The copy could write one record past its scratch area | Room for the extra passenger (`MACHINE_TRIPS`) |
| A reordered division in C (`1000 * (1/9)`) survived every test | New tests where the last bit decides who fits (TC-ALC-619, TC-NET-44) |
| The P1 check counted an early replay when another elevator left 1e-14 s after a `predict` | The check asks `predict` only after the last event of an instant; the case is stored |
| The P2 check passed at 120 kg only by the chosen seeds | Forecasts made before the first weight measurement are counted and skipped (D47); 30 seeds pass |
| The code-line budgets were over: C 3,497 of 3,000, the twin 863 of 600 | Raised to 4,200, 1,100 and the simulator to 3,200 (D44) |
| The firmware built the core without the strict warnings | `allocator/esp32/strict_core.py` adds the PC's strict flags to the core's files; the CI checks that all six got them |
| `--quick` still ran the slow tests | It leaves them out and says how many |
| The first CI run on Windows failed twice: clang put every C test of the model into `main`, whose stack frame grew to 744 bytes; and a new test asked MinGW's gcc to build in a folder with Hebrew letters, which it cannot | The C test programs call their tests through a table, so no compiler inlines them into `main` (its frame is now 24 bytes); the test asks that no compiler fails for a missing math function and that one builds. The Linux CI now runs the C tests with clang too |

**Checks, as run by the integrator on the exact tree of the commit:** `python tools/test_report.py --no-save` GREEN (652 tests pass, 2 of 2 planted bugs caught); the same with `EX3_SANITIZE=1` and `--quick` GREEN (594 pass, 58 slow tests left out; the last fix agent's full sanitizer run passed every test of M2a); ruff and mypy clean; contract files unchanged; 0 right-to-left problems; code lines sim/ 2,069 of 3,200, C core and host 3,496 of 4,200, the twin 863 of 1,100 (D44); `./run_demo.sh` exits 0 with the C stand-in, which proved itself on the stored answers; `sizeof(Allocator)` is 50,392 bytes on the PC (budget 73,728). The simulator side of M2b was left out of this commit: it was still being built.

**Not done in M2a, on purpose:** `explain` and the work counters `events` and `visits` (M2b, check P9).

## 2 Dec 2026, entry 4: M1 is built, reviewed and integrated

**What M1 is.** The simulator (motion, the elevator rules, the engine, the recording, the link, the command line) and the C allocator with Nearest elevator (the strict JSON reader, the line reader, the protocol with rules V1 to V12, the PC stand-in over TCP and over standard input and output), joined end to end. `Run Demo.bat` runs the contract's example building with the C stand-in and prints a result table; `out/run-info.json` names the allocator that answered.

**How it was built.** Five builders (motion, model and contract adapter; the elevator rules; the engine and the recording; the C lane; the join), two of them cut off by the usage limit and continued from their files. Then two reviewers (the rules; the C code) and one fix agent per lane. The test reviewer of the first plan was dropped to save the allowance; the integrator's run of every gate takes its place.

**What the reviewers found, and what was done:**

| Finding | Done |
|---|---|
| The engine's event guard stopped a legitimate run | Each elevator counts its events from its last new passenger (D41) |
| The left-behind guard "in all" would stop real overload runs | Per passenger (D41) |
| A retry id could pass the 31-byte limit and stop the run | The loader refuses such an id before the run (D42) |
| The C reader refused every escape, also in a building's name | Escapes are allowed in texts that are only checked and dropped; ids and enum words stay strict (V7) |
| Bytes that are not UTF-8 were echoed back | Every string must be UTF-8 (V1); stored bad lines in `tests/vectors/bad_utf8.jsonl` |
| A reply that did not fit the buffer came after the state had changed | Refused before any change |
| The stand-in died by a signal when a client hung up | It ignores that signal and ends with exit code 1 |
| The open-trips limit (512) was reported but not enforced | Open until M2a, which stores the trips (a strict expected failure, TC-ALC-6) |
| A leg that starts within `BRAKE_SLACK` of its stop passes it by up to 1e-7 floors | Written into the spec (D43); no visible effect |
| Two test runs building the same C program at once could run a half-written file | `tools/c_build.py` writes a private file and renames it |

**Checks, as run by the integrator before the push:** `python tools/test_report.py --no-save` GREEN (450 tests pass, 1 expected failure); the same with `EX3_SANITIZE=1` GREEN; ruff and mypy clean; contract hashes equal; 0 right-to-left problems; code lines sim/ 1,837 of 2,400, C core and host 2,105 of 3,000 (D39); `./run_demo.sh` exits 0 and writes `run-info.json`. The firmware links for ESP32, S3 and C3 with 107,664 bytes of static memory on the classic ESP32 (run `46764925718`, budget 118,000).

**Workflows from here on (to resume after a cut-off):** M2a run `wf_1a316835-d54`, script in the session's scratchpad folder `wf/ex3-m2a.js`. Drafted and not started: M2b traffic (`wf/ex3-m2b-traffic.js`), M3 page (`wf/ex3-m3-page.js`, with the panel's must-fix list for look A in `briefs/m3_args.json`), M4 board (`wf/ex3-m4-board.js`).

**Not done in M1, on purpose:** the demo ladder's twin fallback and its known-answer self-check (they need the twin, M2a); the page (M3); the second method (M2b).

## 1 Dec 2026, entry 3: cut off by the usage limit, restarted leaner

**What happened.** At about 17:46 UTC the account's 5-hour usage allowance ran out. Seven of the eight M1 builders and all six agents of the looks step stopped in the middle. What was already in files survived: the first Python step (motion, model, contract adapter: finished and green) and about half of the C lane (limits, public header, JSON reader, line reader, tests). The allowance came back at 22:00 UTC; Maor wrote "continue" at 22:04.

**Pushed to `main` (`8889d18`), green on Linux and on three Windows paths:** the Hebrew spec synced to plan v1.3 by a separate agent (2,607 prose words, 0 right-to-left problems; the Mermaid diagrams were not rendered), the stored prototype answers with their tool (P5), the time limit of the C build helper, the firmware size check. Runs: `.../actions/runs/46706939353` (Linux), `.../actions/runs/46706939162` (Windows).

**How the build runs from now on (to waste less when it is cut off again):**

- Every builder is told that files of its task may already exist, to continue from them, and to save each small step to its file at once.
- Builders and reviewers think at a lower effort setting than before ("high" instead of the maximum).
- Two reviewers per milestone instead of three, and the second look after the fixes is the integrator's own run of every gate.
- A scheduled check-in wakes this session a few minutes after each expected reset of the allowance (the first: 03:06 UTC on 2 Dec), so that the build goes on without Maor having to write "continue". Each check-in schedules the next one.
- Workflows that can be resumed: M1 `wf_fcc8dcef-a27`, the looks `wf_56d3642c-d8a` (script files under the session's `workflows/scripts/` folder). Drafted and not started: M2a, the M2b traffic step, M3 page, M4 board (in the session's scratchpad folder `wf/`).

**Unfinished work is backed up.** Asked on 1 Dec, Maor answered "yes": a snapshot of unfinished work is pushed to the side branch `claude/coursework-plan-review-tpypz2` on GitHub, marked "work in progress", with `[skip ci]`, scanned for keys first, never to `main` (decision D38). `main` gets only checked commits, built from the checked files.

**Two changes to the spec, found by the first Python builder and by the C builder:**

| What | Before | Now | Why |
|---|---|---|---|
| The floor in a state report of a moving elevator (BUILD_SPEC §6) | `floor(x + EPS)` going up, `ceil(x - EPS)` going down | the same, but never the leg's target (`target - 1` at most going up, `target + 1` at least going down) | In the last 0.00008 s before an arrival the old rule already said "target floor", which the allocator reads as "at a stop" while its model still moves: a contradiction that check P1 forbids |
| The limits header | `allocator/core/limits.h` | `allocator/core/alloc_limits.h` | With `-I` on that folder, a file named `limits.h` would be handed to the C library's own headers |

Both get a row in `docs/DECISIONS.md` when M1 is integrated, marked "decided during the build, for Maor to confirm", together with the adapter's three stricter-than-the-schema checks (a whole number written as `42.0`, a floors range above 10,000, a request id used twice).

## 1 Dec 2026, entry 2: the starters are proven on Windows; M1 and the looks are in work

**Pushed to `main` (`90e1526`), green in CI:**

- `Setup.bat` and `Run Tests.bat` follow the written rules of BUILD_SPEC §14 (a test reads them). `Setup.bat` can fetch a private Python (python.org's package from nuget.org, one exact version, checked against its SHA-256) when the PC has none.
- The Windows CI downloads GitHub's real ZIP of the commit, unzips it into `C:\Users\runneradmin\Downloads\ex3 (1) & <Hebrew letters>`, starts the files from another folder with no console, and proves three paths: a PC with Python and a compiler; a PC whose only compiler is Zig; a PC with no Python at all. Run: `https://github.com/minion-dog/i2seEx3-elevator/actions/runs/46701829312`. The Linux run with the sanitizers: `.../runs/46701829330`.
- The first Windows run of that work was red: one test of the Linux twin `setup.sh` ran on Windows. It is skipped there now; the red run is kept in the history.
- `scenarios/`: six buildings in the class format (TC-CON-3b checks each against the class schema): a 4-floor building with round numbers for the by-hand sheet, a 4-floor building for the video, a 7-floor building, the contract's own example, a 20-floor tower, the same tower with small elevators.

**In work, not pushed yet:**

- M1 is built by a team of agents from `plans/BUILD_SPEC.md`: a Python lane (motion, model, contract adapter, then the elevator machine, then the engine and the recording) next to a C lane (the core and the stand-in), then the join (link, command line, end to end), three reviewers with different angles, fixes, and a second look.
- `Run Demo.bat` and `run_demo.sh` are written and wait for M1's command line.
- Check P5: `tools/make_prototype_answers.py` runs the prototype and stores its answers for 28 small scenarios (20 for each method) in `tests/vectors/prototype_answers.json`. A scenario is stored only if it stays away from the places where the spec differs from the prototype on purpose (nobody left behind, no full elevator at a request, no request at the instant of an elevator event, no tie between two elevators). TC-TOOL-14 proves that the stored file is what the tool gives today.
- `tools/c_build.py` got a time limit per build (`timeout_s`), so that the demo never waits minutes for a slow first compile (TC-TOOL-17).
- M3, first step: three designers each draw one look as a still mock (the section drawing, the lobby indicator, the line map); three judges with different angles (the brief, the teacher's 30 seconds, the engineer who must build it) rank them. The stills are kept in `docs/looks/`.

**Decided during the build, for Maor to confirm:**

| # | Decision | Why |
|---|---|---|
| 4 | The six buildings of `scenarios/` and their sizes (for example: the tower has 20 floors, 2 of them parking, and 4 elevators for 13 persons; the small-elevator tower has elevators for 6) | The plan names the scenarios; it does not give the buildings' numbers |
| 5 | The three looks start from three given directions, so that they really differ | Three free designs tend to come out alike |

## 1 Dec 2026, entry 1: the full build is asked for, reviewed, and specified

**What Maor asked.** "do the whole project and come back to me when it all ready running in git hub and i can just open the repository download it run the fill via double click and it work, as the assigment asked for as the teacher explained ... a few out standing things that make the teacher look and see it stand out from rest of the projects". Asked three questions, he chose: all four stand-outs (live demo link, "why this elevator", chip proof without the chip, works on an empty PC); the look is picked for him and shown at the end; when unsure: "Decide, log it, keep going". Then: "Ok start the project notefy me when it all finished".

**What was done before any code.** A draft build plan was attacked by four independent reviewer agents, each from one angle. They read the repo and the draft and changed nothing. Each finding was read and judged; the result is plan v1.3 and `plans/BUILD_SPEC.md`.

| Reviewer | Its main point | What changed |
|---|---|---|
| The teacher's view | The ESP32 item would be "pending" behind a "12 of 12" claim. Nothing limited how much code the pair must explain. Stand-outs were scheduled before the musts. The repo's own documents would say untrue things about approvals | Item 11 is reported OPEN until the real board ran (D35). Code-line budgets (D34). Must first, a tag, then stand-outs. A dated amendment in `CONSTITUTION.md` §9; no document may claim a read or an approval that did not happen |
| Windows double-click | No floor: the first double-click was a chain of downloads and a slow compile. The fallback fired only for "no compiler at all" | The ladder of D30: `Run Demo.bat` installs nothing; the C stand-in is used only after it proved itself; otherwise the twin; with no Python the recorded page opens. Builds stay inside the project folder |
| Embedded C | No memory budget before the real board: a natural layout does not fit a classic ESP32. Building firmware on Maor's PC is the step most likely to fail | A 72 KB budget checked in CI from M1 (D18). Firmware is built in CI and only flashed on his PC (D17). Wi-Fi details go to the board at run time (D15). A strict JSON reader of our own instead of jsmn (D32) |
| The rules | A model that ended stops on its own clock had left before the real elevator in 54% of the departures of a trial run. "Who boarded" by count alone can keep the wrong passenger. Every gate check ran only where nothing can go wrong. Ten sentences of §6 could be read two ways | A stop ends only by its departure report (D26, §6.5). Boarding is settled by count and direction (D20). New checks P1 to P9 (BUILD_SPEC §11). Exact wordings (§6.8), "the same instant" within a tolerance (§6.6), retry at the real departure (§6.3) |

**Cut after the review:** booting the firmware in an emulator; a 10,000-request run; an outage that starts mid-run; charts beyond the comparison table; a "Check Contract" tool on Maor's PC; a defence question sheet inside the public repo (it goes to Maor as a file).

**Measured on real Windows (GitHub's CI), before any change to the starters:** `Setup.bat` and `Run Tests.bat` pass from a ZIP unpacked into a folder with a space and Hebrew letters. A PC with no C compiler gets Zig and passes too. python.org's NuGet package works as a private Python (unpack, `venv`, `pip`) with no installer.

**Decided during the build, for Maor to confirm:**

| # | Decision | Why |
|---|---|---|
| 1 | "with out performance" in his message is read as "with outstanding results"; performance work stays small | It could also mean "without performance work". Both readings lead to the same small scope |
| 2 | The code-line budgets of BUILD_SPEC §15 are the builder's own numbers | The reviewer asked for a budget; the numbers fit the planned modules with little slack |
| 3 | The live link will be served from `docs/` on `main`, not from a separate branch | One recorded page to keep right, not two |

**Not checked:** whether the class changed its contract after 30 Nov is re-checked at the start of M1 and at the end of the build; the official deadline is still unknown.
