# PLAN: I2SE Ex3, smart elevator

- **Version:** 1.3, 1 Dec 2026. Maor asked for the whole build in one go ("do the whole project and come back to me when it all ready"), with four stand-outs he picked. Four independent reviews of that build plan (a teacher's view, the Windows double-click, embedded C, the rules) changed how it is done. v1.3 = v1.2 + those changes. The exact rules and shapes are in `plans/BUILD_SPEC.md`.
- **For:** Maor, and the builders (AI agents), who read this file and `plans/BUILD_SPEC.md` before they write anything.
- **Sources:** the research notes of the planning chat hold every fact below with its source. They are kept in Maor's Claude project, not in this repo. What the build needs from them is in `reference/`.
- **Checked:** a fresh reviewer read the first draft against the sheet and the contract and raised 14 points; all 14 are settled here. The rules of §6 were run in a small throwaway prototype (§6.7). v1.3 was attacked by four reviewers before any code was written; what they found and what was done about it is in `plans/BUILD_LOG.md`.

### Changes from v1.2
- **Honest finish line.** Sheet item 11 (the ESP32) counts as OPEN until the real board has run it. The docs say "board-ready", never "board-proven", before that.
- **Order.** A complete hand-in first (must), a tag on it, then the stand-outs.
- **One elevator state machine, written twice** (Python and C, same names, same order), and a **Python twin of the allocator** as the test oracle for the C code (D24, D25).
- **The allocator's model** (D26): a stop ends only when the simulator's departure report arrives. §6.5 is rewritten.
- **Exact wordings** for ten sentences of §6 that could be read two ways (§6.8), a tolerance for "the same instant" (§6.6), and the moment a left-behind passenger asks again (§6.3).
- **Double-click ladder** (D30): `Run Demo.bat` installs nothing and needs only Python; the C stand-in is used after it proved itself, else the twin; with no Python a recorded page opens.
- **The page** is one self-contained file, with a recorded copy in the repo (D29). matplotlib is dropped.
- **The board** is flashed with firmware built in CI; nothing is compiled on Maor's PC; first proof over the USB cable (D15, D17, D28).
- **JSON on the chip** is read by a small strict reader of our own, not jsmn (D32). Memory and code-line budgets are checked (D18, D34).
- **CI** adds Windows (from GitHub's real ZIP), a firmware size budget and a 32-bit software-float run (D31).
- Cut: an outage that starts mid-run, a 10,000-request run, charts beyond the comparison table, the board opening its own Wi-Fi network.

## 0. The plan on one page

| Step | What you get | Proof |
|---|---|---|
| **M0** Ground and spec | The repo, the tools, the short Hebrew spec | Tools green on Linux and on Windows |
| **M1** Thin slice | Requests go in, result files come out. The simple method runs in C over TCP | The contract's own example comes out exactly. The firmware links and fits |
| **M2a** One set of rules | The allocator's model, in Python (the twin) and in C | Model equals simulator after every departure, at three noise levels. Forecast equals simulation. C equals twin |
| **M2b** Best method and stress | Least added time, out of service, the traffic generator, the comparison | Cost equals a replay. Under overload nobody is lost. The result table, whatever it shows |
| **Hand-in skeleton** | README with the result table, the conclusion, a slides stub | Exists and is green |
| **M3** Race page | One self-contained page: the race and the decision list. A recorded copy in the repo | Same results with and without the page. Every request shows its elevator |
| **M4** Board-ready | Firmware built in CI, one double-click to flash and check | Builds for 3 chip families and fits the memory budget. The run on the real board is Maor's step and stays OPEN until it happened |
| **M5** Wrap-up | The video, 4 slides, final Hebrew docs, README | A fresh copy installs and runs on Linux and Windows. 11 of 12 sheet items checked; item 11 open until the board ran |
| **Stand-outs** | Live link, "why this elevator", the chip-like CPU check, works on an empty PC | Each one green, or dropped with a note |

**Maor's part, at the end:** double-click `Run Demo.bat` on his own PC; read the five Hebrew files; the board (plug it in, double-click `Flash Board.bat`); 3 clicks for the live link; check the by-hand sheet with a calculator; the defence questions with Noam.

Sections 1 to 16 are the detail the builders need.

## 1. Goal

Build Ex3 end to end: a class-contract elevator simulator on the PC and one allocation method that also runs on a real ESP32, proven by tests, a comparison report, a GUI and a video under one minute.

## 2. Architecture in three sentences

- The **simulator** (Python, PC, standard library only) owns the world: elevators, doors, passengers and time. It runs without a screen and records the run.
- The **allocator** (C) answers one question per request, "which elevator?", and keeps its own model of the elevators. The same C source is built as a PC stand-in and as ESP32 firmware. A **twin** of the allocator in Python answers exactly the same lines: it is the test oracle for the C code, and the fallback on a PC that has no C compiler.
- They talk only in class-contract messages, one JSON per line (TCP on the PC; Wi-Fi or the USB cable to the board). The simulator cannot tell which allocator answers. The **GUI** is one self-contained page that replays recorded runs and never touches the simulator.

```
config.json ──┐                     requests.csv            output.csv, stops.csv
(contract)    ├─► Request generator ────────────► Simulator ──────────► Results table
scenario.json ┘                                    │   ▲   └─ recording ─► demo.html (browser)
(ours)                              one JSON line  ▼   │
                                              Allocator: one line in, one line out
                                              ├─ C core: PC stand-in (TCP on this PC)
                                              ├─ C core: ESP32 board (USB cable, Wi-Fi)
                                              └─ Python twin (oracle, fallback)
```

## 3. Tech stack

- **Running the demo:** any Python 3.10 or newer, standard library only. Nothing is installed by `Run Demo.bat`.
- **Tests:** pytest, jsonschema, ruff, mypy (installed by `Setup.bat` into the project folder). Playwright for the page tests and the video runs in CI and on the build machine only.
- **GUI:** one HTML page with plain JavaScript, canvas and CSS. No framework, no build step, no network: page, fonts (OFL) and recordings are inlined into one file.
- **C on the PC:** C99. Compilers: Zig's C compiler (pip package `ziglang`, fetched by `Setup.bat` when the PC has none), or a 64-bit gcc or clang that is already there. The stand-in is used only after it proved itself (BUILD_SPEC §13).
- **Chip:** the same C99 core, no dynamic memory at all. JSON is read by a small strict reader of our own (D32); replies go through one checked writer.
- **Same numbers on PC and chip:** only `double`, no fast-math, no fused multiply-add (`-ffp-contract=off`), the same order of operations in Python and C.
- **ESP32 firmware:** PlatformIO with the Arduino core, built in CI only, one image per chip family, version pinned (D17). On Maor's PC nothing is compiled: `Flash Board.bat` flashes the CI-built image with `esptool`.
- **Sanitizers** (address, undefined behaviour, float overflow and division by zero; any report fails the run): on Linux, in CI and on the build machine.
- **CI:** GitHub Actions on every push: Linux (tests, sanitizers, page tests), Windows (the `.bat` files, run from GitHub's real ZIP), the firmware build with a size budget, a 32-bit software-float run under an emulator.
- **Line endings:** a `.gitattributes` file keeps `contract/` byte-exact, `.bat` files with Windows line ends and everything else with Unix line ends.

## 4. Global constraints

- Class contract (`CONTRACT.md`, schema, example) is copied unchanged and never edited. Gaps go to Maor as proposals for the class.
- Documents in Hebrew. Code, names, JSON keys, commit messages and comments in English, in Maor's comment style.
- Documents stay short: about 3,000 prose words in `docs/01` to `06` (the check fails above 3,300; tables, code, `DECISIONS.md` and `AI_USAGE.md` are not counted). The README has its own limit of 200 prose words. `docs/` is the source of truth; when code and docs disagree, fix the docs first.
- We design it ourselves. Ideas from classmates are credited in `docs/DECISIONS.md`. No code is copied.
- Ask Maor first, every time: creating the repo, making anything public, publishing or deploying, any Moodle or Zoom fetch, any commit or push after a deadline.
- Commits are made as Claude. A push happens only after the tests pass and the staged diff was scanned for keys.
- No paid APIs. No keys or passwords in the repo or in chat. Wi-Fi details live in an untracked file Maor fills in.
- Everything Maor runs is a double-click `.bat`.
- No commits under Noam's name.
- Every claim of "works" comes with a test result shown.

## 4b. Scope

- **In:** one building per run; destination dispatch; the class contract in and out; one best method plus the simple baseline; traffic profiles and a stress level; an out-of-service scenario; a GUI in Hebrew with an English switch; the algorithm on a real ESP32 (USB cable first, then Wi-Fi); a video under one minute.
- **Out:** choosing how many elevators a building needs; buttons inside the cabin; weighing each person; several buildings at once; vibration and door sensors; machine learning (kept as a "star" idea); Bluetooth (Wi-Fi covers sheet item 11); real elevator safety; a failure with passengers stuck inside; FCFS and SCAN as separate methods (the sweep of §6.1 is how every elevator here already moves).
- **Cut on 1 Dec (review):** an outage that starts in the middle of a run; a 10,000-request run; charts beyond the comparison table; the board opening its own Wi-Fi network; booting the firmware in an emulator.
- **Must** (the minimum hand-in): the 12 sheet items. Item 11 needs Maor's board for its last check.
- **Stand-outs** (Maor's pick on 1 Dec; built after the must is complete and tagged): (1) a live link to the race page; (2) "why this elevator": a decision list with each candidate's cost; (3) the same C code checked on a chip-like 32-bit CPU, and one double-click to flash the real board; (4) the demo works on a PC with nothing installed.

## 5. Decisions

| # | Decision | Why | Source |
|---|---|---|---|
| D1 | Python on the PC, C on the chip | The teacher's split; C is Maor's language to defend | Maor 1 Dec; class 15 Nov 01:10-01:12 |
| D2 | One best method runs on the chip: **Least added time**. One simple baseline next to it: **Nearest elevator**. Both are defined in §6.4 | The sheet asks for "the allocation method"; the teacher asked to start simple, then smarter, and compare | Sheet item 5; class 18 Nov 01:02:23, 01:08:03; Maor 1 Dec |
| D3 | Objective: smallest sum, over passengers, of (doors open at destination − first request time). The contract's own per-request total is reported next to it. Also reported: average and longest wait, 95th percentile, stops per elevator, passengers left behind | Sheet; contract §12; first-request idea from Raz and Shirel | Class 15 Nov 00:54-00:56 |
| D4 | Contract files copied from `razmaliah/EX3` at commit `00c3d81`, pinned by hash. The class format lives in exactly two files: `sim/contract_io.py` and `allocator/core/protocol.c` | The teacher plans to change the data format late; he had notes on this contract. A change then means: edit those two, re-flash, re-run M4's check | Class 18 Nov 01:17:54; Maor 1 Dec |
| D5 | Exact event times by formula. No step size. Time is still virtual, with no sleep. Recorded in the decision log as a chosen change from the teacher's `t = t + dt` example | A careless fixed-step version was off by 0.52 s on one 7-floor leg at dt 0.1 s | Script check 1 Dec; class 15 Nov 01:01:59 |
| D6 | Elevator rule: the classic sweep (§6.1). A moving elevator takes a new stop only if it can still brake in time | The rule from class; the contract lets the elevator order its own stops | Class 15 Nov 00:42; contract §8, §10 |
| D7 | Two classes for an elevator: the model as built, and the elevator's state right now | "Whoever does not separate them made a very big mistake" | Class 15 Nov 00:59; 18 Nov 00:51 |
| D8 | Wire format: one JSON message per line, `{"type","body"}`, lock-step. Core types match Raz and Shirel's published design so class projects can plug into each other. Our extras are optional | The contract defines message bodies, not how they travel | Contract §8-10; razmaliah/EX3 docs |
| D9 | Transport: TCP with `TCP_NODELAY` on both ends: the stand-in on this PC (127.0.0.1), the board over Wi-Fi. The board also speaks the same lines over its USB serial port (D28). Switching is a change of address | The stand-in then runs the same client code as the board. Lock-step tiny lines with Nagle's rule on can wait about 200 ms each for a delayed ACK; at about 7 lines per request that would break the 1-second answer | Ex2 lesson 2; razmaliah/EX3 docs |
| D10 | Randomness: one standard-normal draw per passenger, in request order. Boarding time = max(min, mean + std × draw); the same value is used for the exit. A passenger who asks again keeps the same draw | Every method then meets the same passengers; fair comparison | Contract §7 |
| D11 | Passenger weight: 80 kg, a setting in our scenario file. The allocator assumes the same 80 kg for passengers it expects to board, and takes the measured `persons` and `load_kg` from every state report | The contract has no weight. The teacher: a count sensor and a load sensor, no weighing of each person | Contract §7-8; class 18 Nov 01:00:30 |
| D12 | Out of service: the elevators listed in our scenario file are out for the whole run. The simulator tells the allocator with the optional `service` message and never assigns to them. A scenario is refused at load if a request has no in-service elevator that serves both its floors. (An outage that starts mid-run was an extra and was cut on 1 Dec.) | The teacher asked for it; the contract has no field and rejects extra keys | Class 18 Nov 00:58, 01:07; script check |
| D12b | The allocator re-anchors its model at every departure report (§6.5) | The contract gives the state report exactly this job; no extra message is needed | Contract §8 |
| D13 | `output.csv`: times printed with 2 decimals; rows sorted by the time as printed, then by the order the requests were sent to the allocator, then ASSIGN before PICKUP before DROPOFF. Two files of our own next to it: `stops.csv` (one line per door opening: arrival, doors open, closing start, doors closed, exits, boardings, left behind) and `retries.csv` (which request replaced which). `output.csv` and `stops.csv` together are the simulator's log | The contract fixes no row order. The sheet asks for "a line for each stop (with elevator ID)". The teacher: a simulator needs a log | Contract §11, §12; sheet item 10; class 15 Nov 01:01 |
| D14 | GUI: one self-contained page, `out/demo.html` (page, fonts and recordings inlined; no server, no network), made by `Run Demo.bat`. Canvas + CSS, 2D with depth, a race of baseline against best on the same requests, a decision list (one row per request with its elevator), a comparison table, Hebrew right-to-left with an English switch, ×1 ×10 ×100, pause. No real 3D. The page replays recorded runs; it never runs the simulator. A recorded copy, `docs/demo/index.html`, is kept in the repo: it is what a PC without Python opens, and what the live link shows | Maor: modern, stands out, not flat, not AI-looking, not over-engineered. The browser draws Hebrew right-to-left natively, and the video can be recorded from the page. The teacher: a UI detached from the simulator. Replay idea also in Shlomi's project | Maor 1 Dec; class 18 Nov 01:04, 01:09; review of 1 Dec |
| D15 | ESP32: a thin firmware wrapper around the same C core. First proof over the USB cable (the same lines on the serial port), then Wi-Fi (home or a phone hotspot). The Wi-Fi name and password are sent to the board at run time over the cable, from a local untracked file; they are never in a binary and never in the repo | The teacher allowed a cable; a room's Wi-Fi can block devices from each other | Sheet item 11; class 15 Nov 01:13 |
| D16 | No dates, order only. The teacher's unofficial hint is around 18 Dec | Maor 1 Dec | Class 18 Nov 00:14:04 |
| D17 | Firmware framework: Arduino core through PlatformIO, built in CI only, one image per chip family (ESP32, ESP32-S3, ESP32-C3), version pinned. On Maor's PC nothing is compiled: `Flash Board.bat` flashes the CI-built image with `esptool`. The core stays plain C, so a move to ESP-IDF stays open | Fastest route to a first answer from the board. Building on his PC would need a download of hundreds of MB and breaks on folder names with Hebrew letters | Maor confirmed the framework on 1 Dec (D21); review of 1 Dec |
| D18b | Numbers are `double` on both builds. The ESP32 (classic and S3) has no hardware for `double`, so it computes them in software: same IEEE results, slower. M4 prints the time per request. A different choice between PC and board can only come from a near-tie; the same-answer check then prints both costs | Same answers on both builds, and a mismatch that can be explained | Espressif chip docs; review 1 Dec |
| D18 | Limits are named constants in one C header, one set for PC and chip: 16 elevators, 128 floors, 512 open trips, 16,384 bytes per line, 4,096 bytes per reply. Above a limit the allocator answers `error` and the simulator stops the run with a clear message. The whole allocator object must fit a memory budget of 72 KB; a C test and the firmware build fail above it | No dynamic memory on the chip; a classic ESP32 has about 124 KB for all static data. The teacher: up to about 100 floors, about 1,000 requests | Class 15 Nov 01:08; 18 Nov 01:08; review of 1 Dec |
| D23 | The whole build, M1 to M5, runs in one go. Per-milestone approvals and "three looks, Maor picks" are replaced by fresh-reviewer checks; Maor reviews at the end. If a rule is unclear the simplest option is taken and logged for him | Maor: "do the whole project and come back to me when it all ready"; his choice "decide, log it, keep going" | Maor 1 Dec |
| D24 | One elevator state machine (the rules of §6.1 to §6.3), written twice with the same function names in the same order: `sim/elevator_machine.py` and `allocator/core/machine.c`. The Python rules files keep to a C-shaped subset (plain loops, no sorting, no dicts), so the C file is a port, line for line | "One set of rules" made literal; the easiest thing to explain in a defence | Review of 1 Dec |
| D25 | A twin of the allocator in Python (`allocator/twin/`), behind exactly the same lines. It is the test oracle for the C code, and the fallback, as its own process, when a PC has no usable C compiler. The simulator imports nothing from it | The C port is the biggest risk; the first differing reply names the bug. The simulator still cannot tell who answers | Review of 1 Dec |
| D26 | The allocator's model commits only what has no randomness (leg, arrival, door-open time). A stop ends only by its departure report; who boarded is settled there by count and direction (D20). Looking ahead is done on a throwaway copy. A report the model cannot explain is counted; the count must be 0 | A model that ended stops on its own clock had left before the real elevator in 54% of the departures of a trial run | §6.5; review of 1 Dec |
| D27 | Two more optional messages of ours: `explain` (every candidate's cost for the last request, as stored when it was answered) and `info` (core version, limits, counters, memory and timing numbers) | `explain` lets a test compare each cost with a replay, and feeds the page's decision list. `info` turns "board-ready" into numbers | Review of 1 Dec |
| D28 | The board also speaks the same lines over its USB serial port. Wi-Fi TCP stays the path of sheet item 11 | The teacher: Bluetooth, Wi-Fi or a cable are all fine. The first proof then needs no network | Class 15 Nov 01:13 |
| D29 | matplotlib is dropped. The comparison is a table with bars inside the page. Fonts are vendored (OFL) and inlined | One less heavy package; the page works offline and can be hosted as it is | Review of 1 Dec |
| D30 | The double-click ladder. `Run Demo.bat` installs nothing and needs only a Python 3.10 or newer. The C stand-in is used only after it proved itself on this PC; otherwise the twin answers and the page says so. With no Python, or on any error, the recorded page opens. Only `Setup.bat` downloads: the test packages, Zig's C compiler when there is none, and a private Python (pinned by hash) when there is none; all into the project folder | "Download, double-click, it works" on a PC we do not know. A first picture within about 30 seconds | Maor 1 Dec (he ticked "works on an empty PC"); review of 1 Dec |
| D31 | CI also runs: the `.bat` files on Windows from GitHub's real ZIP (a loaded PC, a PC with Python only, a PC with nothing); the firmware build with a size budget; the C core on a 32-bit RISC-V CPU with software floating point under an emulator | The only way to check Windows and the chip without Maor's PC and board | Review of 1 Dec |
| D32 | JSON on the chip is read by a small strict reader of our own (`json_reader.c`), not by jsmn | jsmn accepts broken JSON and needs 16 bytes of memory per value; a strict reader for exactly our messages is smaller and C and twin can be held to the same rules | Review of 1 Dec; replaces the jsmn line of v1.2 |
| D33 | The exact wordings of §6.8, the tolerance for "the same instant" (§6.6) and the moment a left-behind passenger asks again (§6.3). Where they differ from the prototype, they win | Ten sentences of §6 could be read two ways; three builders would have read them three ways | Review of 1 Dec |
| D34 | Code-line budgets per folder, printed in every test report (BUILD_SPEC §15). Above a budget a feature is cut | "Simple enough" is graded, and the pair must be able to explain every line | Class rules; review of 1 Dec |
| D35 | Sheet item 11 is reported as OPEN until the real board has run the stored streams (`board-report.txt`). Before that the docs say "board-ready" | A check that did not run is not a pass | Review of 1 Dec |

## 6. Rules of the simulated world

The contract leaves these open. Both sides follow them: the simulator in Python, the allocator's model in C.

### 6.1 The elevator rule: how one elevator orders its stops

- Going up, an elevator serves in floor order every stop ahead that belongs to the up sweep: its riders' destinations, and the floors where one of its passengers waits to go up.
- When none is left ahead, it continues to the highest floor ahead where one of its passengers waits to go down, and turns there. With nothing ahead at all, it turns where it stands. Going down is the mirror image.
- With nothing assigned it stays where it is, doors closed. From idle it starts toward its earliest assignment.
- For a moving elevator, "ahead" means beyond its position and far enough to brake: distance ≥ speed² ÷ (2 × acceleration). A stop that is too close is served on a later sweep.
- A waiting passenger boards only when the elevator's next leg goes their way.
- Credit: the classic collective rule; Raz and Shirel's problem definition states the same direction rule.

### 6.2 One stop, in order

1. The elevator stands. The doors open, which takes `door_open_s`. The instant they are fully open is the DROPOFF time of everyone leaving here.
2. Riders leave, one at a time. Then the line boards, one at a time, earliest request first. Each takes their own boarding time. The PICKUP of a passenger who boards is the later of the door-open time and their request time.
3. A request that arrives while the doors are opening or open joins this stop's line. It boards in this stop only if the elevator's next leg goes its way and it fits.
4. The doors close, which takes `door_close_s`. Doors that started closing finish closing. Then the elevator decides again: if one of its passengers waits at this floor for the direction of its next leg, the doors open again. That is a new stop at the same floor.
5. A stop costs its door time even when nobody boards. The elevator never checks room before it stops or opens.

### 6.3 A full elevator

- Room is checked for each boarding passenger against both limits: `max_persons` and `max_weight_kg`.
- When the next passenger in line does not fit, everyone still in the line (waiting for that direction at that floor) is left behind.
- Each of them asks again at the moment that elevator starts its next leg from that floor, or goes idle there. If the doors reopen for a late passenger first, they wait until that stop is over too. The new request is the contract's rule; the moment is Raz and Shirel's choice. New id: the first id plus `~2`, `~3`, and so on (one more `~` at the end while that id is taken).
- In `output.csv` the old id keeps only its ASSIGN row. The new id gets ASSIGN, PICKUP and DROPOFF. `retries.csv` links them.
- A moving elevator never goes back to the floor it has just left, so no loop is possible.
- An elevator that cannot take even one passenger (its `max_weight_kg` is below one passenger's weight) is refused when the scenario is loaded.

### 6.4 The two methods

Both choose among the elevators that serve the source and the destination and are in service.

- **Nearest elevator** (baseline): the smallest distance, in floors, between the elevator's last reported floor and the source. An elevator is reported full when its last report has `persons >= max_persons` or `load_kg + 80 > max_weight_kg`. Full elevators are skipped while another has room. Ties: the first in the config.
- **Least added time** (the method): for each candidate, the allocator plays that elevator's plan forward twice, without and with the new passenger, by the rules of 6.1 to 6.3, with every boarding time at its mean.
    - **Newly left behind:** the passengers left behind in the plan with the new passenger and not in the plan without it. The new passenger counts.
    - An elevator **has room** if nobody is newly left behind.
    - **Cost** = the new passenger's own total time + the time the new passenger adds to every passenger already assigned to that elevator. The added time is the sum, with its sign, of (drop-off with - drop-off without) over the passengers who arrive in both plans, added in the order their requests arrived.
    - **Choice:** the lowest cost among the elevators with room. Costs within 0.000001 s of the lowest count as equal; then the earliest pickup wins (pickups within 0.000001 s count as equal); then the first in the config.
    - If no elevator has room: the fewest newly left behind, then the earliest arrival at the source (D19: the door-open moment of the first stop where the passenger stood in the line), then the first in the config.
- Credit: choosing by least added cost is a known idea; Raz and Shirel ("marginal cost") and Shlomi describe relatives of it. The cost, the room test and the tie rules here are ours.
- Starvation: while there is room, the sweep bounds every wait. Under overload a passenger can be left behind more than once, so the longest total time and the number of retries are reported next to the average.

### 6.5 State reports: how the allocator's model stays true

- The simulator sends `state` for an elevator at a departure: the moment it starts a leg from a stop or goes idle. It also sends `state` for every elevator right before each `request`. `persons` and `load_kg` are always filled in.
- `queue` keeps the current stop's floor at its head from arrival until the next leg starts, also when the doors close and reopen. While moving, the head is the leg's target.
- The model commits only what has no randomness in it: the leg, the arrival and the door-open time, all by formula. These are exact, also after a re-target.
- **A stop ends only by its departure report.** The model never closes its own doors and never decides on its own who got in.
- At the departure report (D20): the direction is toward the head of `queue`. Stayed = the model's riders whose destination is not this floor. Boarded = the first (`persons` - stayed) passengers of the line (waiting at this floor for that direction, by request time, then by arrival order). The rest of that line is removed; they ask again. The new leg starts at the report's `time_s`.
- To look ahead (cost, `predict`, `explain`) the allocator works on a throwaway copy: it replays the stop from its exact door-open time with mean boarding times, then runs the elevator's plan to its end.
- A report the model cannot explain adds 1 to a contradiction counter and re-anchors that elevator on the report. With our simulator the counter must be 0, at every boarding std.

### 6.6 Same instant

- The simulator always handles the earliest pending item. Two times are the same instant when they differ by at most 0.000000001 s.
- At the same instant an elevator event comes before a request. Elevator events go by their own times; only exactly equal times go in config order (D46). An event that creates another event of the same elevator at the same instant is followed by it before any request. A request is handled at the later of its own time and the clock, and an elevator event within EPS of that time comes before it.
- Requests of one instant: first those of `requests.csv` in file order, then retries in the order they were created.
- The clock never goes back: an item is handled at the later of its own time and the clock.

### 6.7 What a throwaway prototype showed (1 Dec)

One Python file (`reference/rules_prototype.py`), one process, no C and no wire. It exists only to test these rules and is not project code.

- The contract's example comes out: 3.10 / 5.10 / 22.22.
- Two requests on the example building (R1 at 3.10, floor 0 to 7; R2 at 9.85, floor 0 to 12). Nearest elevator sends R2 to E1, which has just left: total 52.85 s. Least added time sends R2 to E2: total 31.13 s. This becomes a stored known-answer test.
- 13 passengers at once for E1 (1,000 kg, 13 persons): 12 board, the 13th is left behind and asks again as `R13~2`.
- Random traffic, 4 buildings and loads × 4 profiles × 5 seeds: Least added time's average total time is lower in 16 of 16 cells, by 28% to 53%.
- The same input twice gives the same rows.
- Limits of this result: the baseline is simple on purpose, and the prototype's allocator saw the simulator's real state. M2b repeats the comparison through the wire, in C.

### 6.8 Exact wordings (added in v1.3; each closes a sentence that could be read two ways)

1. A request that arrives while the doors are opening or open joins this stop's line. It boards in this stop only if the elevator's next leg goes its way and it fits. Its PICKUP is the later of the door-open time and the request time.
2. When the doors have closed the elevator decides again. If one of its passengers waits at this floor for the direction of its next leg, the doors open again: a new stop at the same floor, with its own line in `stops.csv`. The elevator never checks room before it stops or opens.
3. A floor is ahead when its distance in the travel direction is more than 0.000000001 floors and at least speed² ÷ (2 × acceleration) - 0.0000001 floors, with position and speed at the request's time. The stop the elevator is already heading for always counts as ahead.
4. The line is ordered by the time of the current request (a retry counts from its own time), then by the order in which the requests were sent to the allocator.
5. `output.csv` is sorted by the time as printed, then by the order in which the requests were sent to the allocator, then ASSIGN, PICKUP, DROPOFF.
6. Boarding draws: `random.Random(seed).gauss(0.0, 1.0)`, one call per row of `requests.csv` in file order, all before the run starts.
7. A time is written on the wire with full precision and is never rounded before it is used. Only the CSV writers round.
8. Where the prototype (`reference/rules_prototype.py`) differs from this section, this section wins. The known differences are listed in `plans/BUILD_SPEC.md` §4.4.

The machine as step-by-step functions, the model, the messages and the checks: `plans/BUILD_SPEC.md`.

## 7. Glossary (use these words exactly)

| Term | Meaning | Not |
|---|---|---|
| Elevator | One cabin and its shaft. Always this word | "Car": never used in this project, because Ex4 is about cars |
| Request | One passenger's call: time, source floor, destination floor | A group; a button press inside the elevator |
| Method | The rule that picks which elevator answers a request | The number of elevators |
| Elevator model | What the elevator is as built: floors, capacity, speeds, door times | Where it is now |
| Elevator state | Where an elevator is now: position, doors, passengers, planned stops | Its technical data |
| Stop | A floor where an elevator opens its doors | A floor it passes |
| Sweep | One pass of an elevator in one direction, serving the stops on its way | A full up-and-down cycle |
| Open trip | An assigned passenger who has not arrived yet | A finished trip |
| Total time | Doors open at the destination − first request time. The number we minimise | Waiting time |
| Waiting time | PICKUP time − first request time | Total time |
| Left behind | A passenger who could not board because the elevator was full | Out of service |
| Retry | The new request a left-behind passenger sends, with a new id | A new passenger |
| Departure report | The `state` message sent when an elevator leaves a stop | The state sent before a request |
| Stand-in | The allocator's C code running on the PC | A different algorithm |
| Scenario | A building config + a request list + our own settings (weight, outages, traffic) | One request |
| Recording | What a finished run leaves: the three CSV files and the elevators' movements | A video |
| Contract | The class's shared JSON and CSV format | Our own settings files |
| Twin | The allocator written again in Python, behind the same lines: the test oracle for the C code, and the fallback with no compiler | A different method |
| Look-ahead copy | A throwaway copy of one elevator's plan that the allocator plays forward | The model itself |
| Recorded page | `docs/demo/index.html`: the page made from a run on the build machine | A live run on this PC |
| Decision list | The page's list of requests, each with its elevator and every candidate's cost | A log file |

## 8. File map

```
i2seEx3-elevator/
  README.md  CLAUDE.md  CONSTITUTION.md  .gitattributes
  Setup.bat  Run Demo.bat  Run Tests.bat  Flash Board.bat   (each with a .sh twin)
  contract/            CONTRACT.md, schema, example: unchanged, credited
  docs/                Hebrew: 01_SOW 02_PROBLEM 03_DESIGN 04_USE_CASES_SRS 05_TESTING 06_CONCLUSION
                       DECISIONS.md AI_USAGE.md test-reports/
                       demo/index.html   the recorded page (opened when a PC has no Python; the live link)
  plans/               PLAN.md (this file), BUILD_SPEC.md, BUILD_LOG.md, M0_PLAN.md: the record of the AI work
  reference/           planning-stage checks and notes: read, never import
  sim/                 the simulator, Python, standard library only
    contract_io.py     the only Python code that knows the class format
    model.py  motion.py  elevator_machine.py  engine.py  recording.py
    link.py  scenario.py  generator.py  metrics.py  page.py  __main__.py
  allocator/
    core/              portable C: alloc_limits.h, alloc.h, json_reader, line_reader, machine, model, methods,
                       protocol (the only C code that knows the class format)
    host/              echo_server.c (tool check), standin.c (PC stand-in: TCP on 127.0.0.1, or stdio)
    tests/             C unit tests
    twin/              the allocator again in Python: the oracle for the C code, the fallback with no compiler
    esp32/             firmware wrapper (PlatformIO project, built in CI)
  web/                 template.html, app.js, style.css, fonts/: reads recordings only
  scenarios/           configs, our scenario files, stored request lists
  tests/               pytest; tests/vectors/: stored message streams and bad lines
  tools/               c_build, test_report, planted_bugs, rtl_check, word_count, tool_check, flash_board, make_video
  .github/workflows/   tests.yml (Linux), windows.yml, firmware.yml
```

The exact list of modules and what each holds: `plans/BUILD_SPEC.md` §2.

## 9. Interfaces (shapes frozen at the end of M1; exact shapes in `plans/BUILD_SPEC.md` §8)

### I1. Wire protocol, simulator to allocator

- UTF-8, one JSON object per line, ended by `\n`. The simulator sends one line and waits for one line. The same lines travel over TCP, over the board's USB serial port, or over a child process's standard input and output.

| Sent | `body` | Reply | Built in |
|---|---|---|---|
| `config` | contract `SimulationConfig` | `ack`. Everything is reset, the method too | M1 |
| `method` (ours, optional) | `{"name":"nearest_elevator"}` or `"least_added_time"` | `ack` | M1 |
| `state` | contract `ElevatorState` | `ack` | M1 |
| `request` | contract `Request` | `response` with contract `Response` | M1 |
| `info` (ours, optional) | `{}` | `info`: core version, limits, counters, memory and timing numbers | M1 |
| `service` (ours, optional) | `{"elevator_id","time_s","in_service"}` | `ack` | M2b |
| `predict` (ours, tests) | `{"from": 0}` | `prediction`: every open trip with its request number, elevator, state and predicted pickup and drop-off; every elevator's next door-open time and floor; in pages of 64 trips | M2a |
| `explain` (ours, optional) | `{}` | `explanation`: for the last request, every candidate's cost, own time, added time, pickup and room, as stored when it was answered | M2b |

- Order: `config` first. `method`, if sent, right after `config`. From M2b on the default method is `least_added_time`.
- `state` is sent as §6.5 says.
- A bad line gets `{"type":"error","body":{"message":"..."}}` and never changes the state. The validation rules are numbered in BUILD_SPEC §8.3; C and twin must agree on every stored bad line.
- What the simulator does with trouble: an `error`, or no answer within 5 seconds, to `config`, `state` or `request` stops the run with a clear message and keeps the files written so far. An `error` to one of our extras means "not supported", and the run goes on.
- Every `response` is checked: the elevator exists, serves both floors (contract rule 8) and is in service. A wrong answer stops the run.

### I2. Allocator core, C

```c
void   alloc_init(Allocator *a);
int    alloc_set_config(Allocator *a, const SimConfig *cfg);
int    alloc_set_method(Allocator *a, AllocMethod method);
int    alloc_on_state(Allocator *a, const StateReport *report);
int    alloc_on_service(Allocator *a, int elevator, double time_s, bool in_service);
int    alloc_on_request(Allocator *a, const Request *rq, int *elevator_out);
int    alloc_predict(Allocator *a, Prediction *out, int from, int cap);
int    alloc_explain(const Allocator *a, Explanation *out);
void   alloc_info(const Allocator *a, AllocInfo *out);
size_t protocol_handle_line(Allocator *a, const char *line, size_t line_len, char *out, size_t out_cap);
```

- No I/O, no clock, no heap, no recursion. Everything lives inside one `Allocator` object, the look-ahead scratch included. Limits come from `alloc_limits.h` (D18).
- The `alloc_` functions return 0 or more on success and a negative named error code otherwise.
- `protocol_handle_line` always writes exactly one reply line and returns its length. A bad or oversized line produces an `error` reply.
- The twin has the same shape: `TwinAllocator.handle_line(line) -> reply`.

### I3. Simulator to recording to GUI, Python

```python
run(config, requests, scenario, allocator) -> Recording   # no screen; imports nothing from web/ or allocator/
Recording.snapshot(t: float) -> Snapshot                  # frozen: elevators, doors, passengers, numbers
Recording.save(folder) -> None                            # output.csv, stops.csv, retries.csv, recording.json
Recording.load(folder) -> Recording
make_page(recordings, comparison, run_info, out_html) -> None   # one self-contained file from web/ and the data
```

- `recording.json` holds every elevator's track (segments with their motion parameters), door events and passenger events. The page computes positions from the same formulas as `motion.py`; a test compares the two.
- The page reads recordings. Nothing else.
- A race is two recordings of the same requests. Runs are made one after another, so one board can serve both.

### I4. Contract adapter, Python

```python
load_config(path) -> SimConfig                   # the contract's structure and its rules 1-5 and 7, checked by our own code
read_requests(path, config) -> list[Request]     # header; times not decreasing; contract rule 6
write_output(path, events) -> None
```

- The demo needs no extra package: the adapter checks the contract's structure itself (required keys, types, no extra keys). When `jsonschema` is installed it also runs the class schema, and a test proves the two agree on good and bad files.
- Requests with the same time keep their file order. Our generator never writes two requests with the same time.

### I5. Link, Python

```python
class Transport:        send_line(text), read_line(timeout_s) -> str, close()      # TCP, serial, child process, in-process
class WireAllocator:    configure(config), set_method(name), set_service(elevator_id, time_s, in_service),
                        report_state(state), allocate(request) -> str,
                        explain() -> Explanation | None, predict() -> Prediction, info() -> dict, close()
```

- A wire log can record every line sent and received. A stored wire log can be replayed to any allocator (the stand-in, a 32-bit build, the board) and the replies compared: one fixture, many targets.

## 10. Milestones

Order: M0 (done), M1, M2a, M2b, the hand-in skeleton, M3, M4, M5, the tag `handin-1`, then the stand-outs. A milestone counts as done when every check in it is green and shown. The extra checks named P1 to P9 are defined in `plans/BUILD_SPEC.md` §11.

### M0. Ground and spec (built on 1 Dec)

- Built: the tools, the three contract tests, the echo server, the Hebrew spec drafts. Details and what is still open: `plans/M0_PLAN.md`.
- Added with v1.3: the Windows CI job, the rules for `.bat` files (BUILD_SPEC §14), the code-line budgets in the test report.
- Open: Maor's read of the five Hebrew files.

### M1. Thin slice, end to end

- **Builds (Python):** `contract_io` (with our own structure check), `model`, `motion`, `elevator_machine` (the full rules of §6.1 to §6.3), `engine`, `recording` (`output.csv`, `stops.csv`, `retries.csv`, `recording.json`), `link` (TCP, child process, wire log), a small seeded test helper that makes random requests, the command line with `run` and a first `demo` (the result table in the console).
- **Builds (C):** the limits, the strict JSON reader, the line reader, the protocol, Nearest elevator, the `method` and `info` messages, the stand-in (TCP and stdio), C unit tests.
- **Builds:** `Run Demo.bat` with its twin `run_demo.sh`; a near-empty firmware wrapper, so that CI links the core for three chip families and checks the memory budget early.
- **Check:** the contract's own example comes out exactly: `R1` assign 3.10, pickup 5.10, drop-off 22.22 (exact 22.2167, boarding std 0).
- **Check:** the stored answers of BUILD_SPEC §4.5 that need no smart method (the two-request example with Nearest elevator, the 13 requests, doors open and doors closing, the braking pair) and the four tie cases.
- **Check:** 50 scenarios from a fixed list of seeds (2 to 6 elevators, 5 to 30 floors, 15 of them with an elevator that skips floors). For every request: ASSIGN time = request time ≤ PICKUP < DROPOFF; the floors are src, src, dst; one elevator on all three rows; that elevator serves both floors. Plus P4: the rules read back from the output files.
- **Check:** `stops.csv` and `output.csv` agree: every DROPOFF row has the door-open time of one stop of that elevator at that floor; every PICKUP row has the later of that stop's door-open time and its own ASSIGN time, and is not after that stop's closing start; the counts of exits and boardings match.
- **Check:** P5: stored std-0 scenarios with numbers from the prototype, Nearest elevator.
- **Check:** `motion` against a slow step-by-step version with a step of 0.0001 s: within 0.005 s, for distances of 0.5 to 100 floors with both example elevators, plus 20 cases that start while moving.
- **Check:** a fake allocator that answers with a wrong elevator, or with one that is out of service, is caught. One that never answers ends the run with a clear message.
- **Check:** the C tests pass with all warnings as errors, and on Linux with the sanitizers (any report fails the run). Every stored bad line gets exactly one `error`, and the state is unchanged after it.
- **Check:** 200 `request` round trips to the stand-in over local TCP: the worst is under 50 ms (proves `TCP_NODELAY`).
- **Check:** a contract key name appears only in the adapter files (D4).
- **Check (CI):** the firmware links for the three chip families; the allocator object and the static memory stay under the budget (D18).
- **Check (CI, Windows):** `Run Demo.bat` from GitHub's real ZIP, in a folder with a space and Hebrew letters: exit code 0, and `out/run-info.json` names the allocator that answered.

### M2a. One set of rules (the gate before the smart method)

- **Builds:** the twin's model (the tracked state, the departure rule, the look-ahead copy) and `predict`. Then the same in C (`machine.c`, `model.c`), ported from the finished Python files, not invented next to them.
- **Check:** P1, model truth: after every departure report the model's riders and waiting passengers equal the simulator's, at boarding std 0, 0.3 and 1.0, also with small elevators; the contradiction counter is 0.
- **Check:** P2, forecast = simulation: after every answer, `predict` equals a second simulation of the requests so far.
- **Check:** P6, C equals twin: the same lines to both, every reply equal, every number bit for bit.
- **Check:** the Python and the C machine hold the same function names in the same order and the same constants; the Python rules files keep to the C-shaped subset.
- **If this fails:** stop. Find which rule the two sides read differently, fix the spec first, then both sides. Nothing of M2b starts before this is green.

### M2b. The best method, and stress

- **First:** the comparison set (scenarios, seeds, loads) is committed before Least added time exists. It is not tuned afterwards.
- **Builds:** Least added time and `explain`, in the twin and then in C; `service` and the out-of-service scenario; our scenario file with its schema; the request generator (morning up from the lobby and the floors below it, lunch, afternoon down, mixed, and a stress level); `metrics`; `compare`.
- **Check:** P1, P2 and P6 again, as the first step after the method is in.
- **Check:** P3, cost = replay: every cost that `explain` reports equals the cost measured by forcing that choice in the simulator.
- **Check:** the two-request example with Least added time: R2 rides E2, pickup 22.98, drop-off 40.98.
- **Check, full elevator:** E1 of the example takes its 12th passenger and leaves the 13th behind, and the allocator predicted both.
- **Check, nobody lost:** 1,000 requests, sized so that at least 20% of the passengers meet a full elevator and the open trips stay inside the limit of D18. Every passenger has exactly one DROPOFF, at their destination, across their chain of ids. The model never holds more open trips than the simulator has passengers who have not arrived. The run time is printed in the test report.
- **Check:** P7 (same seed, same bytes, in two processes), P8 (passengers of 120 kg: nobody lost), P9 (the work per request stays under its budget).
- **Check, generator:** every scenario file passes our schema. 4 profiles × 5 seeds pass `read_requests`. In the morning profile the share of trips that start at the entry floors is within 5 points of the profile's setting.
- **Check, out of service:** no ASSIGN row names an elevator that is out of service.
- **Check, limits:** one more elevator, floor, open trip or byte than the limit gets an `error`, and the run ends with a clear message.
- **Check, the method is worth it:** both methods on the comparison set, through the wire. The table is reported as it comes out, the worst cell included. Nothing is tuned to make it look better. If Least added time is not at or below Nearest elevator on at least 3 of 4 profiles, the decision log explains why and Maor decides.
- **Check, planted bugs:** at least 10 by the builders, with at least 2 each in motion, engine, the elevator rules, the contract adapter and the C cost code. Then 10 more, planted blind by a fresh agent that has not seen the tests. The report says how many were found and located; every survivor becomes a new test.

### The hand-in skeleton (right after M2b)

- README with the result table and one still picture; `docs/06_CONCLUSION.md` with numbers generated from `metrics` (a test compares the file with a fresh run); a slides stub; the AI usage log up to date.
- Reason: if the build stops early, what exists can be handed in.

### M3. The race page

- **First:** three different looks as still pictures. A review panel picks one against Maor's brief (modern, cool, stands out, not flat and boring, not AI-looking, not over-engineered, no real 3D). He waived his own pick for the build; all three stills are kept for him, and the look lives in one CSS file, so a different pick later is a small change.
- **Builds:** `web/` (template, `app.js`, `style.css`, fonts), `make_page`, the race view (baseline against best on the same requests), speed ×1, ×10, ×100, pause, a scenario picker, Hebrew right-to-left and English, live numbers, the comparison table. `Run Demo.bat` opens the page. The recorded copy `docs/demo/index.html`.
- JavaScript only draws. No rule logic beyond the motion formula.
- **Check:** `sim/` imports nothing from `web/`. A run that also writes the page and the same run without it write the same `output.csv`.
- **Check:** the page's elevator positions equal `motion.py`'s at 100 sample times, within 0.001 floors.
- **Check (headless browser):** the page opens from a file, shows no console errors, and plays a 20-floor, 6-elevator recording at ×10 for 10 s; the average frame time is printed in the test report.
- **Check:** for a stored recording, every request's row on the page shows its elevator, equal to `output.csv` (sheet item 8: the GUI shows the allocation).
- **Check:** the page is one file: the charset line is in its first 1,024 bytes; it loads nothing from outside.
- **Check:** the numbers inside the recorded copy equal a fresh run.
- **Check (CI, Windows):** the page opens in Edge from the folder with Hebrew letters, with no console errors.
- One screenshot in Hebrew and one in English are kept for Maor.

### M4. Board-ready

- **Builds:** the firmware wrapper: the same lines over the USB serial port and over a Wi-Fi TCP server; the Wi-Fi name and password arrive at run time over the cable and are stored on the board. CI builds one image per chip family and publishes the images on a branch of this repo.
- **Builds:** `tools/flash_board.py` and `Flash Board.bat`: find the port, read the chip type, fetch the image and check its hash, flash, then run the board check over the cable and print one verdict. The board check (in `Flash Board.bat`, also alone with `--check-only`, D57) replays the stored streams to the board and compares every reply with the stand-in's.
- **Check:** the firmware builds for ESP32, ESP32-S3 and ESP32-C3 and stays under the memory budget.
- **Check:** the flash script's decisions are unit-tested without a board: which port, which image for which chip, which advice for which error. On Windows CI `Flash Board.bat` with no board ends with a clear message and a known exit code.
- **Check:** every stored bad line on the PC build under the sanitizers; a seeded mutation of all stored lines with a fixed number of rounds: always exactly one valid reply line, and a valid request afterwards still gets the right answer.
- **OPEN until Maor's board has run it** (never claimed before that): the board gives the same answers as the stand-in on the stored streams; the worst answer time is under 1 second; the board's free memory is printed. `Flash Board.bat` writes `board-report.txt`; only that file, when it says the answers are equal, turns sheet item 11 green.
- If there is no working board by the hand-in: the docs say plainly that no board ran it. The TA is asked about a course board first.

### M5. Wrap-up

- **Builds:** the video (under one minute; five beats: who, what was asked, the approach, how to run, the result; the 4-floor building; captions; "real-board run pending" on screen until a clip of the board exists), 4 slides, the final Hebrew docs (the design table equal to the code; the conclusion with measured numbers; a by-hand sheet that derives the 4-floor scenario step by step), a short README (one picture, the 3 run steps, the result table, the 12-item map).
- **Check:** a fresh copy installs and runs: on Linux on the build machine, and on Windows in CI from GitHub's real ZIP.
- **Check:** sheet coverage (table in §12): 11 of 12 items with a passing check; item 11 is printed as OPEN until `board-report.txt` exists.
- **Check:** a test finds every class and public method named in `docs/03_DESIGN.md` in the code.
- **Check:** the video's measured length is at most 60 seconds and its caption file holds the five beats; there are at most 4 slides.
- **Check:** the docs are within the word budget, the README within its own limit; the right-to-left check reports 0 errors; `docs/03_DESIGN.md` has one class diagram and one sequence diagram as Mermaid blocks.
- **Check:** no document says that a person read, approved or checked something unless a dated message of theirs says so. The AI usage log has a row for every phase.
- **Then:** the tag `handin-1` on a green commit.
- **Maor, at the end:** double-clicks `Run Demo.bat` on his PC; reads the five Hebrew files and signs off in the decision log with the date; checks the by-hand sheet with a calculator; picks or keeps the look; the board; the 3 clicks for the live link. Maor and Noam each answer 5 questions per module without looking, before any defence.

### The stand-outs (after the tag; each gets at most two fix rounds, then it is dropped with a note in `plans/BUILD_LOG.md`)

1. **Live link.** The recorded page served by GitHub Pages from `docs/`. Needs Maor's 3 clicks in the repo settings.
2. **"Why this elevator".** A decision list in the page: one row per request with the time, the floors, the chosen elevator and each candidate's cost from `explain`. A click jumps the replay to that moment.
3. **A chip-like CPU.** The C core built for a 32-bit RISC-V CPU with all `double` arithmetic done in software, run under an emulator in CI on the stored streams: every reply equal to the PC build, bit for bit. It is called a portability check. It does not prove that the board works.
4. **An empty PC.** `Setup.bat` fetches a private Python (pinned by hash, into the project folder) when the PC has none. Windows CI proves three paths: a loaded PC, a PC with Python only, a PC with nothing.

## 11. How the build runs

- The builders are AI agents, run as workflows: builders (tests first), then independent reviewers with different angles (the rules against §6, C safety, test quality, the style of `CLAUDE.md`), then a fix loop of at most 3 rounds.
- Agents own disjoint folders and never run git. The main session integrates: it runs the gates, commits, pushes and reads CI. The build machine has 4 CPUs, so two agents work at a time.
- `main` stays green. CI experiments happen on `ci/*` branches and are merged when green.
- Gates before every push: `./run_tests.sh` with the sanitizers green; the contract hashes match; the staged diff scanned for keys; the word count, the code-line budgets and the right-to-left check pass; the AI usage log has a row for the phase.
- The interface shapes of §9 are frozen at the end of M1. A change after that is a decision-log entry first.
- If a rule turns out unclear, or a decision has to change: the simplest option that fits this plan is taken, recorded in `docs/DECISIONS.md` as "decided during the build, for Maor to confirm", and the build continues (Maor's choice, 1 Dec). The build stops only for something that cannot be undone, anything with secrets or money, and anything outside this repo.
- `plans/BUILD_LOG.md` says after every push what is done and what is next, so a lost session can be continued.

## 12. Sheet coverage

| Sheet item | Where |
|---|---|
| 1 Repo | M0 |
| 2 Optimization problem | M0, `docs/02_PROBLEM.md` |
| 3 High-level design | M0, `docs/03_DESIGN.md` |
| 4 Low-level design | M0, `docs/03_DESIGN.md` with a class diagram and a sequence diagram; refined in M1; checked against the code in M5 |
| 5 Allocation method | §6.4 here; `docs/03_DESIGN.md`; M2b `allocator/core` |
| 6 Simulation parameters, class JSON | `contract/` (the class list); M1 `contract_io`; one table of every parameter, ours included, in `docs/03_DESIGN.md`; a schema test for our scenario files |
| 7 Request list and auto-generator | M1 reader; M2b `generator`, which takes the config JSON as input |
| 8 Simulation and GUI | M1, M2a, M2b, M3 (the page shows every request's elevator) |
| 9 Testing strategy | M0 `docs/05_TESTING.md`; tests in every milestone |
| 10 Output format | M1: the contract's `output.csv` (the request format plus elevator and event) and our `stops.csv`, one line per stop with the elevator id |
| 11 ESP over BLE or Wi-Fi | M4: firmware, flash script, board check. Checked without hardware: it builds, fits the memory budget and gives the same answers on a 32-bit CPU. The run on the real board is OPEN until `board-report.txt` exists |
| 12 Conclusion | M5 `docs/06_CONCLUSION.md`, numbers generated from the runs |

## 13. Review focus: where this is most likely to break

| # | Failure | Test that catches it |
|---|---|---|
| 1 | Time model wrong (doors, boarding, acceleration) | Contract example, stored answers, tie cases, P4, M1 |
| 2 | The Python rules and the C rules disagree | P6: C equals twin bit for bit; the names-and-constants test, M2a |
| 3 | The allocator's model drifts from the simulator | P1 at three noise levels; contradictions 0, M2a |
| 4 | The forecast or the cost is wrong | P2 and P3, M2a and M2b |
| 5 | Output or messages break the contract | Schema check on every produced file and message; contract hash test; key names in the adapter files only |
| 6 | Passengers lost or doubled at a full elevator | Nobody-lost run and P4, M2b |
| 7 | Stand-in and board answer differently | Stored streams replayed on the board: OPEN until the board ran. Until then: the 32-bit software-float run in CI |
| 8 | The GUI changes results, or draws elevators in the wrong place | `sim/` imports nothing from `web/`; same `output.csv`; page positions equal `motion.py`'s, M3 |
| 9 | A bad network line crashes the allocator | The stored bad lines under sanitizers, the seeded mutation, C and twin agree on every bad line, M1 and M4 |
| 10 | Lock-step messages stall on TCP | `TCP_NODELAY`; round-trip check in M1; time per answer on the board |
| 11 | The double-click fails on a real PC | The table below |

What can go wrong with "download, unzip, double-click" on a real Windows PC:

| What goes wrong | What we do | Proven by |
|---|---|---|
| No Python | The recorded page opens. `Setup.bat` can fetch a private Python | CI (Windows) |
| A Store alias that answers "python" but is not Python | A Python counts only if it runs a one-line program | CI |
| Python too old | The version is checked; too old counts as none | A unit test |
| No C compiler | The twin answers and the page says so. `Setup.bat` fetches Zig | CI |
| A compiler that is there but broken, or a blocked program | Verify, then use; otherwise the twin | A unit test |
| Slow or blocked downloads | `Run Demo.bat` downloads nothing | CI with the network cut |
| A space, Hebrew letters, parentheses or `&` in the folder name | Relative paths, quoted, `pushd` | CI |
| A Hebrew user name, a OneDrive Desktop, a very long path | Builds stay inside the project; a warning | Partly CI |
| Double-click inside the ZIP without extracting | A plain "extract first" message | A person |
| The Windows security warning on a downloaded `.bat` | The README shows the two clicks; the live link needs no download | A person |
| A firewall question | The stand-in listens on 127.0.0.1 only | Not proven |
| The page opened as a file | Everything inline, the charset line first | CI (Edge) |
| A second run, a moved folder | Builds named by a hash of the sources; a setup stamp | CI |

Edge cases, each pinned to a rule:

- The request arrives while its elevator stands at the source with open doors: it joins the line of that stop (§6.2).
- The elevator stands there idle with closed doors (the contract's example): the doors open; PICKUP = request time + `door_open_s`.
- The doors are closing: they finish closing, then open again (§6.2).
- The elevator is too fast to brake for the new stop: a later sweep (§6.1).
- The elevator arrives full, or seats run out while boarding: earliest request first, the rest are left behind (§6.3).
- A passenger at the stop wants the other direction: they wait for the pass that goes their way (§6.1).
- Two requests at the same time; a request and a door event at the same instant: the order of §6.6.
- A request no elevator in service can serve: the scenario is refused at load (D12).
- An idle elevator gets two assignments at the same instant: it starts toward the earlier one in file order (§6.1).

## 14. Risks

| Risk | What we do |
|---|---|
| The board is missing, is not an ESP32, or will not flash | The stand-in keeps every other milestone moving. Item 11 stays honestly OPEN. Ask the TA about course boards |
| The contract changes (the teacher had notes on it) | Two adapter files and a test that keeps the key names there; the hash test shows what moved; the class repo is re-checked at the start and at the end of the build |
| The two languages drift apart | One state machine with the same names; the twin as oracle; P1, P2, P3, P6 |
| Too much code to explain ("simple enough" is graded; the pair must explain every line) | Code-line budgets per folder, printed in every test report; JavaScript only draws; a reading order and a by-hand sheet for Maor and Noam |
| The evidence is self-graded (the builder writes the rule, the answer and the test) | The comparison set is fixed before the method exists; blind planted bugs; a by-hand sheet Maor checks with a calculator; honest wording in the README |
| The double-click fails on a real PC | The ladder of D30 with a recorded page as the floor; Windows CI from the real ZIP; one real double-click by Maor stays necessary |
| The board has less memory than the limits need | A memory budget checked in CI from M1 on |
| The build stops early | Must before stand-outs; the hand-in skeleton right after M2b; a push at every green step; `plans/BUILD_LOG.md` |
| Docs grow long again | Word-count check in the test report |

## 15. Open items

- The board model at Maor's home (a photo of the board, or the text on the chip's metal cover).
- The official deadline, and anything said in class about Ex3 after 18 Nov (a date, the demo, notes on the contract).
- What Maor meant on 1 Dec by "with out performance". The build reads it as "with outstanding results" and keeps performance work small.
- Maor's read of the five Hebrew files, his check of the by-hand sheet, his pick of the look.
- The live link needs 3 clicks by Maor in the repo settings (Pages).
- A Hebrew message to the class group about the contract's gaps is drafted (`docs/CLASS_MESSAGE_DRAFT.md`); Maor decides whether to send it.

## 16. How this continues

1. Maor approved v1.0 and v1.1 on 1 Dec 2026, answered the M0 questions (v1.2), and then asked for the whole build in one go (v1.3).
2. The build runs as §11 says. `plans/BUILD_LOG.md` is its diary.
3. At the end Maor gets one fill-in form with everything that waits for him.
4. A change to this plan is a row in the decision log first, then an edit here with a new version number.
