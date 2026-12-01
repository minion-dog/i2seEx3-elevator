# PLAN: I2SE Ex3, smart elevator

- **Version:** 1.2, 1 Dec 2026. v1.1 (approved by Maor: v1.0 + the second review: browser GUI, M2a/M2b, lighter checks, `TCP_NODELAY`) + Maor's answers of 1 Dec, recorded as D19 to D22 in `docs/DECISIONS.md`: the two wording questions settled, the build runs in the cloud, D17 confirmed, the repo is `minion-dog/i2seEx3-elevator`. No rule of §6 changed.
- **For:** Maor, and Claude Code plan mode (which turns each milestone into file-level tasks).
- **Sources:** the research notes of the planning chat hold every fact below with its source. They are kept in Maor's Claude project, not in this repo. What the build needs from them is in `reference/`.
- **Checked:** a fresh reviewer read the first draft against the sheet and the contract and raised 14 points. All 14 are settled here. The rules of §6 were then run in a small throwaway prototype (§6.7, `reference/rules_prototype.py`). A second review on 1 Dec gave v1.1; a fresh agent then read the package cold and its gaps were closed.

### Changes from v1.0
- GUI is a **browser replay page**, not pygame-ce (Maor's pick). Folder `gui/` is now `web/`. D14, M3, §8, §13, §14 changed.
- D9: `TCP_NODELAY` on both ends; M1 checks local round-trip time.
- M2 is split: **M2a** proves the C rules equal the Python rules first; **M2b** builds the rest.
- Lighter checks where they cost more than they prove (Maor's pick): 50 scenarios in M1, no FPS numbers, one approved screenshot, 3 bad lines on the board (all 12 on the PC).
- `AI_USAGE.md` and `DECISIONS.md` are kept from M0 on. The word count counts prose only. `docs/03_DESIGN.md` gets a class diagram and a sequence diagram. Noam joins the defence questions.
- ESP32 note on doubles (D18b). §6 rules are unchanged.

## 0. The plan on one page

| Step | What you get | Proof |
|---|---|---|
| **M0** Ground and spec | The repo, the tools, the short Hebrew spec | You approve the spec |
| **M1** Thin slice | Requests go in, a result file comes out. The simple method runs in C on the PC | The contract's own example comes out exactly |
| **M2a** One set of rules | The elevator rules in C, next to the Python ones | The C code's predicted times equal the simulated ones |
| **M2b** Best method and stress | The smart method, capacity, outages, the traffic generator, the comparison | Under overload nobody is lost. The best method is at or below the simple one on at least 3 of 4 traffic profiles |
| **M3** GUI | The race page in the browser, in the look you picked | Same results with and without the page. Smooth at ×10 |
| **M4** Real board | The same C code on the ESP32 over Wi-Fi | Board and PC give the same answer 500 times, each under 1 second |
| **M5** Wrap-up | The video, 4 slides, final Hebrew docs, README | A fresh copy installs and runs. 12 of 12 sheet items |

**Your part:** approve this plan; find the board and a USB data cable; double-click `Setup.bat`; pick one of three GUI looks; watch the page and say what feels off; double-click `Flash Board.bat`.

Sections 1 to 16 are the detail Claude Code needs.

## 1. Goal

Build Ex3 end to end: a class-contract elevator simulator on the PC and one allocation method that also runs on a real ESP32, proven by tests, a comparison report, a GUI and a video under one minute.

## 2. Architecture in three sentences

- The **simulator** (Python, PC) owns the world: elevators, doors, passengers and time. It runs without a screen and records the run.
- The **allocator** (C) answers one question per request, "which elevator?", and keeps its own model of the elevators. The same C source is built as a PC stand-in and as ESP32 firmware.
- They talk only in class-contract messages, one JSON per line over TCP. The simulator cannot tell the stand-in from the board. The **GUI** is a browser page that replays a recorded run and never touches the simulator.

```
config.json ──┐                     requests.csv            output.csv
(contract)    ├─► Request generator ────────────► Simulator ──────────► Results, charts
scenario.json ┘                                    │   ▲   └─ recording ─► replay.html (browser)
(ours)                              one JSON line  ▼   │
                                              Allocator core (C, one source)
                                              ├─ PC stand-in  (TCP on this PC)
                                              └─ ESP32 board  (TCP over Wi-Fi)
```

## 3. Tech stack

- **PC:** Python 3 (jsonschema, pytest, ruff, mypy, matplotlib; Playwright for the page test and the video). Versions are pinned in M0 after the tool check on Maor's PC.
- **GUI:** one HTML page with plain JavaScript, canvas and CSS. No framework, no build step, no CDN at run time: it works offline. Fonts are vendored files.
- **C on the PC:** C99. The compiler is the one M0's tool check finds on Maor's PC (gcc, clang or MSVC). If there is none, `Setup.bat` installs Zig's C compiler through pip (`ziglang`), which needs no admin rights.
- **Chip:** the same C99 core, no dynamic memory at all. JSON is read with jsmn (one vendored header, MIT, no allocation) and replies are written with `snprintf`.
- **Same numbers on PC and chip:** no fast-math and no fused multiply-add on any build (`-ffp-contract=off`). M4's same-answer test is the proof.
- **ESP32 build:** PlatformIO Core (installed by pip) with the Arduino core (D17). The firmware wrapper is the only board-specific file.
- **Sanitizer runs** (address, undefined behaviour): on Linux only, in CI and in Claude Code's cloud workspace. `Run Tests.bat` on Windows runs the same tests without them.
- **CI:** GitHub Actions on every push: Python tests, C tests with sanitizers, a firmware compile.
- **Line endings:** a `.gitattributes` file keeps `contract/` byte-exact and the stored answers with Unix line ends, so the hash test also passes on Windows.
- Tool facts checked on 1 Dec: github.com/zserge/jsmn, pypi.org/project/ziglang, docs.platformio.org/en/latest/core/installation.

## 4. Global constraints

- Class contract (`CONTRACT.md`, schema, example) is copied unchanged and never edited. Gaps go to Maor as proposals for the class.
- Documents in Hebrew. Code, names, JSON keys, commit messages and comments in English, in Maor's comment style.
- Documents stay short: about 3,000 prose words in `docs/01` to `05` (the check fails above 3,300; tables, code, `DECISIONS.md` and `AI_USAGE.md` are not counted). `docs/` is the source of truth; when code and docs disagree, fix the docs first.
- We design it ourselves. Ideas from classmates are credited in `docs/DECISIONS.md`. No code is copied.
- Ask Maor first, every time: creating the repo, making anything public, publishing or deploying, any Moodle or Zoom fetch, any commit or push after a deadline.
- Commits are made as Claude. A push happens only after the tests pass and the staged diff was scanned for keys.
- No paid APIs. No keys or passwords in the repo or in chat. Wi-Fi details live in an untracked file Maor fills in.
- Everything Maor runs is a double-click `.bat`.
- No commits under Noam's name.
- Every claim of "works" comes with a test result shown.

## 4b. Scope

- **In:** one building per run; destination dispatch; the class contract in and out; one best method plus the simple baseline; traffic profiles and a stress level; an out-of-service scenario; a GUI in Hebrew with an English switch; the algorithm on a real ESP32 over Wi-Fi; a video under one minute.
- **Out:** choosing how many elevators a building needs; buttons inside the cabin; weighing each person; several buildings at once; vibration and door sensors; machine learning (kept as a "star" idea); Bluetooth (Wi-Fi covers sheet item 11); real elevator safety; a failure with passengers stuck inside; FCFS and SCAN as separate methods (the sweep of §6.1 is how every elevator here already moves).
- **Must** (the minimum hand-in): the 12 sheet items.
- **Extra** (built only after the must is green): an outage that starts in the middle of a run; the board opening its own Wi-Fi network; a 10,000-request run; charts beyond the comparison table.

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
| D9 | Transport: TCP only, with `TCP_NODELAY` set on both ends. The stand-in listens on this PC (127.0.0.1), the board on Wi-Fi. Switching is a change of address. A pipe is built only if M0 shows that local TCP is blocked on Maor's PC | The stand-in then runs the same client code as the board. Lock-step tiny lines with Nagle's rule on can wait about 200 ms each for a delayed ACK; at about 7 lines per request that would break the 1-second answer | Ex2 lesson 2; razmaliah/EX3 docs |
| D10 | Randomness: one standard-normal draw per passenger, in request order. Boarding time = max(min, mean + std × draw); the same value is used for the exit. A passenger who asks again keeps the same draw | Every method then meets the same passengers; fair comparison | Contract §7 |
| D11 | Passenger weight: 80 kg, a setting in our scenario file. The allocator assumes the same 80 kg for passengers it expects to board, and takes the measured `persons` and `load_kg` from every state report | The contract has no weight. The teacher: a count sensor and a load sensor, no weighing of each person | Contract §7-8; class 18 Nov 01:00:30 |
| D12 | Out of service: our scenario file plus an optional `service` message. Soft outage: the elevator finishes its trips and takes no new ones. A scenario is refused at load if an outage leaves a request with no elevator in service. Must: elevators out for a whole run. Extra: an outage that starts mid-run | The teacher asked for it; the contract has no field and rejects extra keys | Class 18 Nov 00:58, 01:07; script check |
| D12b | The allocator re-anchors its model at every departure report (§6.5) | The contract gives the state report exactly this job; no extra message is needed | Contract §8 |
| D13 | `output.csv`: times printed with 2 decimals; rows sorted by time, then by the order the requests arrived, then ASSIGN before PICKUP before DROPOFF. Two files of our own next to it: `stops.csv` (one line per stop) and `retries.csv` (which request replaced which) | The contract fixes no row order. The sheet asks for "a line for each stop (with elevator ID)" | Contract §11, §12; sheet item 10 |
| D14 | GUI: a browser page, `web/replay.html`. `Run Demo.bat` runs the simulator, then writes a copy of the page with the recording inlined and opens it; no server. Canvas + CSS, 2D with depth, a race of baseline against best on the same requests, Hebrew right-to-left with an English switch, ×1 ×10 ×100, pause. No real 3D. The page replays recorded runs; it never runs the simulator | Maor: modern, stands out, not flat, not AI-looking, not over-engineered. The browser draws Hebrew right-to-left natively, and the video can be recorded from the page. The teacher: a UI detached from the simulator. Replay idea also in Shlomi's project | Maor 1 Dec (picked the browser page in the draft 2 review); class 18 Nov 01:04, 01:09 |
| D15 | ESP32: thin firmware wrapper. Must: it joins a Wi-Fi network (home or a phone hotspot). Extra: it opens its own network | No campus Wi-Fi needed in a demo | Sheet item 11 |
| D16 | No dates, order only. The teacher's unofficial hint is around 18 Dec | Maor 1 Dec | Class 18 Nov 00:14:04 |
| D17 | Firmware framework: Arduino core through PlatformIO. The core stays plain C, so a move to ESP-IDF stays open | Fastest route to a first answer from the board. Maor can veto this | Maor confirmed on 1 Dec (D21) |
| D18b | Numbers are `double` on both builds. The ESP32 (classic and S3) has no hardware for `double`, so it computes them in software: same IEEE results, slower. M4 prints the time per request. A different choice between PC and board can only come from a near-tie; the same-answer check then prints both costs | Same answers on both builds, and a mismatch that can be explained | Espressif chip docs; review 1 Dec |
| D18 | Limits are named constants in one C header. Starting values: 16 elevators, 128 floors, 512 open trips, 16,384 bytes per line. Above a limit the allocator answers `error` and the simulator stops the run with a clear message. M4 confirms the values on the real board or lowers them | No dynamic memory on the chip. The teacher: up to about 100 floors, about 1,000 requests | Class 15 Nov 01:08; 18 Nov 01:08 |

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

1. The elevator stands. The doors open, which takes `door_open_s`. The instant they are fully open is the DROPOFF time of everyone leaving here and the PICKUP time of everyone already waiting here.
2. Riders leave, one at a time. Then waiting passengers board, one at a time, earliest request first. Each takes their own boarding time.
3. A request that arrives while the doors are open boards in the same stop. Its PICKUP time is its request time.
4. The doors close, which takes `door_close_s`. Doors that started closing finish closing; a passenger who came too late gets a new opening at the same floor.
5. A stop costs its door time even when nobody boards.

### 6.3 A full elevator

- Room is checked for each boarding passenger against both limits: `max_persons` and `max_weight_kg`.
- When the next passenger in line does not fit, everyone still waiting for that direction at that floor is left behind.
- Each of them asks again at the moment that elevator leaves. The new request is the contract's rule; the moment is Raz and Shirel's choice. New id: the first id plus `~2`, `~3`, and so on (one more `~` if that id is taken).
- In `output.csv` the old id keeps only its ASSIGN row. The new id gets ASSIGN, PICKUP and DROPOFF. `retries.csv` links them.
- A moving elevator never goes back to the floor it has just left, so no loop is possible.

### 6.4 The two methods

Both choose among the elevators that serve the source and the destination and are in service.

- **Nearest elevator** (baseline): the smallest distance, in floors, between the elevator's last reported floor and the source. Elevators reported full are skipped while another has room. Ties: the first in the config.
- **Least added time** (the method): for each candidate, the allocator plays that elevator's plan forward twice, without and with the new passenger, by the rules of 6.1 to 6.3, with every boarding time at its mean.
    - **Cost** = the new passenger's own total time + the time the new passenger adds to every passenger already assigned to that elevator.
    - An elevator **has room** if, in the plan with the new passenger, the new passenger boards and nobody else is newly left behind.
    - **Choice:** the lowest cost among the elevators with room. Costs within 0.000001 s of the lowest count as equal; then the earliest pickup wins; then the first in the config.
    - If no elevator has room: the fewest newly left behind, then the earliest arrival at the source, then the first in the config.
- Credit: choosing by least added cost is a known idea; Raz and Shirel ("marginal cost") and Shlomi describe relatives of it. The cost, the room test and the tie rules here are ours.
- Starvation: while there is room, the sweep bounds every wait. Under overload a passenger can be left behind more than once, so the longest total time and the number of retries are reported next to the average.

### 6.5 State reports: how the allocator's model stays true

- The simulator sends `state` for an elevator at the moment it leaves a stop or becomes idle (a departure report), and for every elevator right before each `request`. `persons` and `load_kg` are always filled in.
- `queue` keeps the current stop's floor at its head until the elevator leaves that stop.
- Between reports the allocator advances its own model. The first report after a stop whose `queue` no longer starts with that floor is the departure report. Its `time_s` becomes the model's clock for that elevator, and its `persons` settles who boarded: the first in line. The rest are dropped from the plan; they will ask again.
- From a departure on, the next door-open time is exact: travel and door times have no randomness.
- A report that contradicts the model (another floor, another stop order) resets that elevator's model to the report.

### 6.6 Same instant

Elevator events first, in config order. Then outages. Then requests, in file order.

### 6.7 What a throwaway prototype showed (1 Dec)

One Python file (`reference/rules_prototype.py`), one process, no C and no wire. It exists only to test these rules and is not project code.

- The contract's example comes out: 3.10 / 5.10 / 22.22.
- Two requests on the example building (R1 at 3.10, floor 0 to 7; R2 at 9.85, floor 0 to 12). Nearest elevator sends R2 to E1, which has just left: total 52.85 s. Least added time sends R2 to E2: total 31.13 s. This becomes a stored known-answer test.
- 13 passengers at once for E1 (1,000 kg, 13 persons): 12 board, the 13th is left behind and asks again as `R13~2`.
- Random traffic, 4 buildings and loads × 4 profiles × 5 seeds: Least added time's average total time is lower in 16 of 16 cells, by 28% to 53%.
- The same input twice gives the same rows.
- Limits of this result: the baseline is simple on purpose, and the prototype's allocator saw the simulator's real state. M2b repeats the comparison through the wire, in C.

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

## 8. File map

```
i2seEx3-elevator/
  README.md  CLAUDE.md  CONSTITUTION.md  .gitattributes
  contract/            CONTRACT.md, schema, example: unchanged, credited
  docs/                Hebrew: 01_SOW 02_PROBLEM 03_DESIGN 04_USE_CASES_SRS 05_TESTING
                       DECISIONS.md AI_USAGE.md test-reports/
  plans/PLAN.md        this file: working plan for Claude Code, not a graded document
  reference/           planning-stage checks and notes: read, never import
  KICKOFF_PROMPT.md    the prompt that started the build (M0)
  KICKOFF_M1.md        the prompt that starts milestone M1
  sim/                 Python package
    contract_io.py     the only Python code that knows the class format
    model.py           SimConfig, Building, ElevatorModel, ElevatorState, Request, Trip
    motion.py          travel time and position by formula
    elevator_policy.py the elevator rule (§6.1)
    engine.py          events, doors, boarding, capacity, retries
    recording.py       Recording, Snapshot, the three output files
    generator.py       traffic profiles -> requests.csv
    link.py            Transport (TCP) + AllocatorClient
    metrics.py         numbers and comparison tables
  web/                 replay.html, app.js, style.css, fonts/: reads recordings only
  allocator/
    core/              portable C: limits.h, config, elevator_plan, cost, methods,
                       protocol (the only C code that knows the class format), jsmn.h
    host/              PC stand-in: TCP server on 127.0.0.1
    esp32/             PlatformIO project: wrapper + secrets.example.h
    tests/             C unit tests
  scenarios/           configs, our scenario files, known-answer outputs
  tests/               pytest: contract, motion, engine, cross-language, end to end, page (Playwright)
  tools/               test_report.py  planted_bugs.py  make_video.py
  Setup.bat  Run Demo.bat  Run Tests.bat  Flash Board.bat
  .github/workflows/tests.yml
```

## 9. Interfaces (shapes frozen at the end of M1)

### I1. Wire protocol, simulator to allocator

- UTF-8, one JSON object per line, ended by `\n`, over TCP. One `send` per line. The simulator sends one line and waits for one line.

| Sent | `body` | Reply | Built in |
|---|---|---|---|
| `config` | contract `SimulationConfig` | `ack`. Everything is reset, the method too | M1 |
| `state` | contract `ElevatorState` | `ack` | M1 |
| `request` | contract `Request` | `response` with contract `Response` | M1 |
| `method` (ours, optional) | `{"name":"nearest_elevator"}` or `"least_added_time"` | `ack` | M1 |
| `service` (ours, optional) | `{"elevator_id","time_s","in_service"}` | `ack` | M2b |
| `predict` (ours, test only) | `{}` | `prediction`: for every open trip, its request number and predicted pickup and drop-off times; for every elevator, its next door-open time and floor | M2a |

- Order: `config` first. `method`, if sent, right after `config`. From M2b on the default method is `least_added_time`.
- `state` is sent as §6.5 says.
- A bad line gets `{"type":"error","body":{"message":"..."}}`.
- What the simulator does with trouble: an `error`, or no answer within 5 seconds, to `config`, `state` or `request` stops the run with a clear message and keeps the files written so far. An `error` to one of our extras means "not supported", and the run goes on.
- Every `response` is checked against contract rule 8: the elevator exists and serves both floors. A wrong answer stops the run.

### I2. Allocator core, C

```c
void   alloc_init(Allocator *a);
int    alloc_set_config(Allocator *a, const SimConfig *cfg);
int    alloc_set_method(Allocator *a, AllocMethod method);
int    alloc_on_state(Allocator *a, const StateReport *report);
int    alloc_on_service(Allocator *a, int elevator, double time_s, bool in_service);
int    alloc_on_request(Allocator *a, const Request *rq, int *elevator_out);
int    alloc_predict(const Allocator *a, Prediction *out, int cap);
size_t protocol_handle_line(Allocator *a, const char *line, char *out, size_t out_cap);
```

- No I/O, no clock, no heap. Limits come from `limits.h` (D18).
- The `alloc_` functions return 0 or more on success and a negative named error code otherwise.
- `protocol_handle_line` always writes exactly one reply line and returns its length. A bad or oversized line produces an `error` reply.

### I3. Simulator to recording to GUI, Python

```python
run(config, requests, scenario, client) -> Recording   # no screen, imports nothing from web/
Recording.snapshot(t: float) -> Snapshot               # frozen: elevators, doors, passengers, numbers
Recording.save(folder) -> None                         # output.csv, stops.csv, retries.csv, recording.json
Recording.load(folder) -> Recording
make_page(recordings, out_html) -> None                # copies web/replay.html with the recordings inlined
```

- `recording.json` holds every elevator's legs (start time, start floor, end floor, motion parameters), door events and passenger events. The page computes positions from the same formulas as `motion.py`; a test compares the two at 100 sample times.
- The page reads recordings. Nothing else.
- A race is two recordings of the same requests. Runs are made one after another, so one board can serve both.

### I4. Contract adapter, Python

```python
load_config(path) -> SimConfig                   # seed + building; schema; contract rules 1-5 and 7
read_requests(path, config) -> list[Request]     # header; times not decreasing; contract rule 6
write_output(path, events) -> None
```

- Requests with the same time keep their file order: the contract does not say whether ids sort as text or as numbers. Our generator never writes two requests with the same time.

### I5. Link, Python

```python
class Transport:        send_line(text), read_line(timeout_s) -> str, close()
class AllocatorClient:  configure(config), set_method(name), report_state(state),
                        allocate(request) -> str, set_service(elevator_id, time_s, in_service),
                        predict() -> Prediction
```

## 10. Milestones

Order: M0, M1, M2a, M2b, M3. M4 starts after M1 and finishes after M2b. M5 needs M2b, M3 and M4 (or M4's fallback). A milestone counts as done when every check in it is green and shown.

### M0. Ground and spec

- **Builds:** the layout of §8 on top of the starter package (which already holds `CLAUDE.md`, `CONSTITUTION.md`, `contract/`, `reference/` and `.gitattributes`), CI, the test-report tool, the word-count tool and a right-to-left check for the Hebrew documents. The repo itself is created by Maor, or on his go. Also `docs/DECISIONS.md` and `docs/AI_USAGE.md` (both kept up to date in every milestone from here on).
- **Builds:** `Setup.bat`. It finds Python (if it is missing, it says how to install it and stops, as in Ex2), makes a local environment and installs the pinned packages. Its tool check reports Python, a C compiler and local TCP; the result picks the versions and the compiler.
- **Builds:** the Hebrew spec, 5 short files, written from this plan: the rules of §6, the edge cases of §13, and one table of every parameter, the contract's and ours.
- **Check:** `Run Tests.bat` is green with three tests: the contract files match their pinned hash; the example config passes the schema; a tiny C echo server compiles on Maor's PC and answers one line over local TCP (it later grows into the stand-in).
- **Check:** a tool counts the prose words of `docs/01` to `05` (tables, code blocks and diagrams not counted) and fails above 3,300. It lists the files it counted. The right-to-left check reports 0 errors.
- **Check:** a fresh reviewer who saw only the spec answers 5 stored questions (kept in `tests/spec_questions.md` with the expected answers): (1) what is built and how the parts talk; (2) how it is tested; (3) what is out of scope; (4) the full-elevator rule, with ids and output rows; (5) the Least added time cost, the room test and the tie rules. Pass = all 5 match the expected answers.
- **Builds:** `tools/planted_bugs.py` as a working stub with one planted bug (the contract hash), so the test report shows it from M0 on.
- **Builds:** `docs/CLASS_MESSAGE_DRAFT.md`: the Hebrew message to the class about the contract's gaps (§15), for Maor to decide.
- **Builds:** the M0 plan shows the full contents of `Setup.bat` (what it installs) for Maor's OK before it is written.
- **Note:** the contract files and their SHA-256 values are already in `contract/` and `contract/SOURCE.md`; the hash test reads them from there.
- **Maor:** approves the spec. Finds the board and a USB data cable.

### M1. Thin slice, end to end

- **Builds:** `contract_io`, `model`, `motion`, `elevator_policy`, `engine` (no capacity limits yet), `recording` with `output.csv` and `stops.csv`, `link` over TCP, the C core with Nearest elevator and the `method` message, the stand-in.
- **Builds:** a small seeded test helper that makes random requests. The real generator comes in M2b.
- **Check:** the contract's own example comes out exactly: `R1` assign 3.10, pickup 5.10, drop-off 22.22. The scenario is the example building with boarding std set to 0 (the exact value is 22.2167).
- **Check:** the two-request example of §6.7 equals its stored answer. So does a hand-worked scenario of 2 elevators and 5 requests.
- **Check:** 50 scenarios from a fixed list of seeds (2 to 6 elevators, 5 to 30 floors, 15 of them with an elevator that skips floors). For every request: ASSIGN time = request time ≤ PICKUP < DROPOFF; the floors are src, src, dst; one elevator on all three rows; that elevator serves both floors.
- **Check:** `stops.csv` and `output.csv` agree: every PICKUP and DROPOFF row belongs to one stop with the same elevator, floor and time, and the counts match.
- **Check:** `motion` against a slow step-by-step version with a step of 0.0001 s: within 0.005 s, for distances of 0.5 to 100 floors with both example elevators, plus 20 cases that start while moving.
- **Check:** a fake allocator that answers with a wrong elevator is caught (contract rule 8). One that never answers ends the run with a clear message.
- **Check:** the C tests pass with all warnings as errors, and on Linux with the sanitizers.
- **Check:** 200 `request` round trips to the stand-in over local TCP: the worst is under 50 ms (proves `TCP_NODELAY`).
- **Maor:** double-clicks `Run Demo.bat` and sees the result table.

### M2a. One set of rules (the gate before the smart method)

- **Builds (C):** the elevator plan (the rules of §6.1, 6.2, 6.5 in C), the model's re-anchoring from state reports, `predict`.
- **Check, two languages and one set of rules:** first on the stored known-answer scenarios (contract example, two-request example, hand-worked 2 × 5), then on 50 scenarios with boarding std 0 and no full elevator: `predict` is asked after every `response`. Every predicted pickup and drop-off that happens before the next request equals the simulated one within 0.01 s.
- **If this fails:** stop. Find which rule the two sides read differently, fix the spec (§6) first, then both sides. Nothing of M2b starts before this is green.

### M2b. The best method, and stress

- **Builds (C):** Least added time, room by persons and by weight (§6.3, 6.4), `service`.
- **Builds (Python):** capacity, left-behind passengers and `retries.csv`, our scenario file (passenger weight, outages, traffic) with its own schema, the request generator (morning up, lunch, afternoon down, mixed, and a stress level), `metrics`.
- **Check, state reports:** at the example's std, after every departure report the predicted next door-open time equals the simulated one within 0.01 s. A planted "ignore state reports" bug turns this red.
- **Check, full elevator:** E1 of the example takes its 12th passenger and leaves the 13th behind, and the allocator predicted both. After every departure the allocator's riders equal the reported `persons`.
- **Check, nobody lost:** 1,000 requests, sized so that at least 20% of the passengers meet a full elevator and the open trips stay inside the limit of D18. Every passenger has exactly one DROPOFF, at their destination, across their chain of ids. The run time is printed in the test report.
- **Check, same seed:** the same seed gives a byte-identical `requests.csv` and `output.csv`. Each passenger's draw is the same under both methods.
- **Check, generator:** every scenario file passes our schema. 4 profiles × 5 seeds pass `read_requests`. In the morning profile the share of trips that start at `lobby_floor` is within 5 points of the profile's setting.
- **Check, outage:** no ASSIGN row names an elevator that is out of service at that time.
- **Check, limits:** one more elevator, floor, open trip or byte than the limit gets an `error`, and the run ends with a clear message.
- **Check, the method is worth it:** 4 profiles × 5 seeds at normal load, through the wire. Least added time's average total time is at or below Nearest elevator's on at least 3 of 4 profiles. Otherwise the build stays red until the decision log explains why.
- **Check, planted bugs:** at least 10, with at least 2 each in motion, engine, elevator rule, contract adapter and C cost code. Each is caught by the test listed for it.
- **Maor:** reads the comparison table.
- **Extra:** a 10,000-request timed run; an outage that starts mid-run.

### M3. GUI (browser replay page)

- **First:** three different looks as still pictures (static HTML mock-ups, screenshotted). Maor picks one before any page code is written. The brief in his words: modern, cool, stands out, not flat and boring, not AI-looking, not over-engineered, no real 3D.
- **Builds:** `web/replay.html` with the replay player and the race view (baseline against best on the same requests), speed ×1, ×10, ×100, pause, scenario picker (the recordings inlined by `Run Demo.bat`), Hebrew right-to-left and English, live numbers. `make_page` in `sim/recording.py`.
- **Order:** the player can start after M1 with one recorded run. The race and the numbers need M2b.
- **Check:** a test proves `sim/` imports nothing from `web/`. A run made by `Run Demo.bat` (which also writes the page) and the same run made without the page write the same `output.csv`.
- **Check:** the page's elevator positions equal `motion.py`'s at 100 sample times, within 0.001 floors.
- **Check (Playwright, headless):** the page opens from a file, shows no console errors, and plays a 20-floor, 6-elevator recording at ×10 for 10 s; the average frame time is printed in the test report.
- **Check:** one screenshot in Hebrew and one in English; Maor approves them once.
- **Maor:** picks the look. Watches it at ×10 on his PC and says what feels off.

### M4. The real board

- **Builds:** the firmware wrapper, Wi-Fi join (name and password from an untracked file Maor fills in), TCP server, `Flash Board.bat`. A serial debug line only if bring-up needs it.
- **Order:** starts any time after M1, once the board is identified. Finishes after M2b, because it needs the best method.
- **Check:** the board gives the same answer as the stand-in for every request of a 500-request scenario with 6 elevators.
- **Check:** the time from sending the `request` line to receiving the `response` line, measured on the PC: the worst of the 500 is under 1 second.
- **Check:** 12 listed bad lines (broken JSON, wrong types, too long, unknown elevator and so on) run on the PC build under the sanitizers: each gets `error`, then a valid request gets the right answer. On the board, 3 of them (broken JSON, too long, unknown elevator): `error` within 1 second, then a valid request is answered the same as the stand-in.
- **Check:** the board prints its free memory at start and the time it spends on each request. The limits of D18 are confirmed or lowered.
- **Maor:** double-clicks `Flash Board.bat`, fills in the Wi-Fi file, runs the demo against the board.
- **Fallback** if there is no working board by the hand-in: the firmware compiles in CI, the stand-in answers over TCP, and the docs say plainly that no board ran it. The TA is asked about a course board first.
- **Extra:** the board opens its own Wi-Fi network.

### M5. Wrap-up

- **Builds:** the video (under one minute, with captions, with the board run in it): `tools/make_video.py` records the replay page headlessly with Playwright, and a short phone clip of the board is joined in. 4 slides for the demo, final Hebrew docs, the conclusion with the results, README with a picture and run steps, complete decision log and AI usage log.
- **Check:** a fresh clone in an empty folder: `Setup.bat`, tests green, demo runs.
- **Check:** the 12 sheet items map to files (table in §12), 12 of 12.
- **Check:** a test finds every class and public method named in `docs/03_DESIGN.md` in the code.
- **Check:** the video file exists and its measured length is at most 60 seconds.
- **Check:** the docs are within the word budget; the right-to-left check tool reports 0 errors.
- **Check:** `docs/03_DESIGN.md` has one class diagram and one sequence diagram (request to response), as Mermaid blocks inside the Markdown (drawn by GitHub; the text stays in the repo).
- **Maor:** reads the five Hebrew files once and signs off in the decision log with the date. Maor and Noam each answer 5 questions per module without looking, before any defence (Noam at least on `02_PROBLEM` and `03_DESIGN`).

## 11. Lanes for ultracode

- M0 and M1 run as one lane. They create the interfaces of §9. Their shapes are frozen at the end of M1; `service` and `predict` are built later, against the frozen shape.
- After M1, lanes can run side by side, each in its own folders with its own tests:
    - **A** `sim/` and `scenarios/` (M2a, M2b: Python side)
    - **B** `allocator/core` and `allocator/tests` (M2a, M2b: C side)
    - **C** `web/` (M3: the replay player first, the race after M2b)
    - **D** `allocator/esp32` (M4: bring-up with M1's core, the rest after M2b)
- A and B implement one set of rules (§6) and meet in the stored known-answer scenarios. Neither edits the other's folder. M2a is one lane (A and B together) because it is the gate.
- A change to a frozen interface is a decision-log entry first, then one small commit that both sides adopt.
- First ultracode run: M1 only, to see how much usage one milestone costs.

## 12. Sheet coverage

| Sheet item | Where |
|---|---|
| 1 Repo | M0 |
| 2 Optimization problem | M0, `docs/02_PROBLEM.md` |
| 3 High-level design | M0, `docs/03_DESIGN.md` |
| 4 Low-level design | M0, `docs/03_DESIGN.md` with a class diagram and a sequence diagram; refined in M1; checked against the code in M5 |
| 5 Allocation method | §6.4 here; M0 `docs/03_DESIGN.md`; M2b `allocator/core` |
| 6 Simulation parameters, class JSON | `contract/` (the class list); M1 `contract_io`; one table of every parameter, ours included, in `docs/03_DESIGN.md`; a schema test for our scenario files |
| 7 Request list and auto-generator | M1 reader; M2b `generator`, which takes the config JSON as input |
| 8 Simulation and GUI | M1, M2a, M2b, M3 (browser page) |
| 9 Testing strategy | M0 `docs/05_TESTING.md`; tests in every milestone |
| 10 Output format | M1: the contract's `output.csv` (the request format plus elevator and event) and our `stops.csv`, one line per stop with the elevator id |
| 11 ESP over BLE or Wi-Fi | M4 (Wi-Fi) |
| 12 Conclusion | M5 |

## 13. Review focus: where this is most likely to break

| # | Failure | Test that catches it |
|---|---|---|
| 1 | Time model wrong (doors, boarding, acceleration) | Contract example, two-request example, hand-worked scenario, M1 |
| 2 | The Python rules and the C rules disagree | `predict` after every response at std 0, M2a (a gate) |
| 3 | The allocator ignores or misreads state reports | Next door-open check and its planted bug, M2b |
| 4 | Output or messages break the contract | Schema check on every produced file and message; contract hash test |
| 5 | Passengers lost or doubled at a full elevator or an outage | Nobody-lost run, M2b |
| 6 | Stand-in and board answer differently | Same-answer test on 500 requests, M4 |
| 7 | The GUI changes results, or draws elevators in the wrong place | `sim/` imports nothing from `web/`; same `output.csv`; page positions equal `motion.py`'s, M3 |
| 8 | A bad network line crashes the chip | 12 bad lines under sanitizers on the PC, 3 on the board, M4 |
| 9 | Lock-step messages stall on TCP | `TCP_NODELAY`; round-trip check in M1; per-request time in M4 |

Edge cases, each pinned to a rule:

- The request arrives while its elevator stands at the source with open doors: it boards in the same stop (§6.2).
- The elevator stands there idle with closed doors (the contract's example): the doors open; PICKUP = request time + `door_open_s`.
- The doors are closing: they finish closing, then open again (§6.2).
- The elevator is too fast to brake for the new stop: a later sweep (§6.1).
- The elevator arrives full, or seats run out while boarding: earliest request first, the rest are left behind (§6.3).
- A passenger at the stop wants the other direction: they wait for the pass that goes their way (§6.1).
- Two requests at the same time; a request, a door event and an outage at the same instant: the order of §6.6.
- A request no elevator in service can serve: the scenario is refused at load (D12).
- An elevator goes out of service with trips assigned: it finishes them (D12).
- An idle elevator gets two assignments at the same instant: it starts toward the earlier one in file order (§6.1).

## 14. Risks

| Risk | What we do |
|---|---|
| The board is missing, is not an ESP32, or will not flash | The stand-in keeps every other milestone moving. M4 has a named fallback. Ask the TA about course boards |
| The contract changes (the teacher had notes on it) | Two adapter files; the hash test shows what moved; re-check the class repo before each milestone |
| The two languages drift apart | One set of rules (§6); `predict` compares them after every request; shared known-answer scenarios |
| Windows asks to allow the stand-in on the network | It listens on this PC only; M0's tool check tries it; a pipe is the fallback (D9) |
| The board has less memory than the limits need | Limits are constants; M4 prints free memory and lowers them with a note in the decision log |
| The page looks good on one screen and breaks on his | Maor watches it on his PC in M3; one Hebrew and one English screenshot approved |
| Tool setup on Windows eats time | M0 checks the PC first; Linux is the reference build |
| ultracode burns usage | First run is M1 only |
| Docs grow long again | Word-count check in the test report |

## 15. Open items

- The board model at Maor's home.
- Settled on 1 Dec as D19 and D20 (`docs/DECISIONS.md`, `docs/03_DESIGN.md`), with Maor's OK. They were two wording questions in §6.4 and §6.5: (a) "earliest pickup" and "earliest arrival at the source" in the tie rules: whether they are the same moment (doors fully open at the source) or should differ; (b) "`persons` settles who boarded: the first in line" means the first `persons` minus riders already inside, in boarding order (§6.2), with weight already applied by the simulator.
- Settled on 1 Dec (D21): Claude Code runs in the cloud; sanitizer runs happen there and in CI; Maor double-clicks the `.bat` files on his PC. (The cloud session of 1 Dec was attached to the old repo `minion-dog/i2cs_ex3` of another course; nothing for Ex3 goes there.)
- Settled on 1 Dec (D22): the repo is `minion-dog/i2seEx3-elevator`, public, created by Maor. The old `minion-dog/I2CS_Ex3` belongs to another course.
- The recording of the later Ex3 lesson, and the teacher's notes on the contract.
- The official deadline.
- A Hebrew message to the class group about the contract's gaps, drafted in M0 from `reference/CONTRACT_GAPS.md` for Maor to decide.

## 16. How this continues

1. Maor approved v1.0 on 1 Dec 2026, and v1.1 after the second review the same day.
2. The starter package is in this repo: `CLAUDE.md`, `CONSTITUTION.md`, this file, `contract/`, `reference/` and `KICKOFF_PROMPT.md`.
3. Claude Code plan mode turns M0 into file-level tasks (`KICKOFF_PROMPT.md`). Maor approves. Build.
4. A change to this plan is a row in the decision log first, then an edit here with a new version number.
