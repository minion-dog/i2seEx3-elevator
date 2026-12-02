# BUILD_SPEC: the exact rules and shapes the builders work from

- **What this is:** the working spec of the build. It adds the precision that `plans/PLAN.md` leaves open: the elevator state machine step by step, how the allocator's model stays true, the exact messages and files, the checks.
- **Where it comes from:** plan v1.3, the rules prototype, and four independent reviews of 1 Dec 2026 (teacher, Windows, embedded, rules). The reviews changed several first ideas; what is written here is the result.
- **Authority:** `CONSTITUTION.md`, then `plans/PLAN.md`, then this file, then `reference/`. PLAN section 6 and this file say the same thing in different detail. If you find a real contradiction, stop and report it; do not pick one silently.
- **Language:** English here. The graded Hebrew documents in `docs/` are kept equal to this file by the integrator, not by builders.

## 1. Rules for every builder

1. **Files.** Edit only the files your task names. Never edit `contract/`, `reference/`, `plans/`, `docs/`, `.github/`, the `.bat` and `.sh` starters, `CLAUDE.md`, `CONSTITUTION.md`, `README.md`, unless your task names them.
2. **Git.** Never run a git command that changes anything (no add, commit, push, checkout, stash, reset, clean, worktree). The integrator commits.
3. **Tests first.** Write the failing test, run it, see it fail, then write the code. No hard-coding to make a test pass. If a test or a rule looks wrong, say so in your report.
4. **Own code only.** Nothing is copied from `reference/` or from the internet. `reference/rules_prototype.py` may be RUN to compare numbers and READ to settle a question. Where it differs from this spec (section 4.4 lists the known differences), this spec wins.
5. **Style.** `CLAUDE.md` is binding: file header (what it does, how to run it), a doc comment on every function (verb first, each parameter with its unit), named constants with a trailing comment, section banners in long files, one statement per line, test ids (`test_tc_mot_3_...`, docstring `TC-MOT-3: ...`), type hints, ruff and mypy clean. C: C99, Allman braces, header guards, `extern "C"` guards in headers, no heap, no variable-length arrays, no recursion, no arrays on the stack above 512 bytes, only `double` (never `float`).
6. **Words.** "elevator" everywhere. Never "car", "cab" or "lift".
7. **Same answers everywhere.** The rules code (section 4, 7, 8.2) is written the same way in Python and in C:
    - Python rules files (`sim/motion.py`, `sim/elevator_machine.py`, `allocator/twin/model.py`, `allocator/twin/methods.py`) use a C-shaped subset: plain records, lists used as arrays, explicit `for` and `while` loops, floors as `int`. On floats only `+ - * /`, `math.sqrt`, `math.floor`, `math.ceil` and comparisons. Not allowed there: `sum`, `math.fsum`, `round`, `**`, `%` on floats, `sorted`, `.sort`, `min` or `max` with a key, `dict`, `set`, comprehensions that add floats. A test enforces this list.
    - A float sum is always a plain loop in a stated order.
    - Nothing may depend on the order of a `dict` or a `set` anywhere in the project.
    - A time is never rounded before it is used in a calculation. Only the CSV writers round.
    - Allowed as the Python spelling of a C construct, in this form only: `copy.copy` (a struct assignment) and `try`/`except MachineError` or `PlayOverrun` (a returned error code). Banned: a list or generator comprehension that computes (`+ - * /`), and every special method but `__init__` and `__post_init__` (D48).
8. **Size.** Simple enough beats clever. Each folder has a code-line budget (section 15). If your part does not fit, cut a feature and say so; do not squeeze the code.
9. **Unsure?** Take the simplest option that fits this spec and PLAN section 6, and list it under "decisions" in your report. Do not stop to ask.
10. **Report honestly.** The commands you ran and their real output, what is not done, what you are unsure about. Never "works" without the output that shows it.
11. **Dependencies.** Running the demo needs only Python's standard library (3.10 or newer). Tests may use `pytest`, `jsonschema`, `ruff`, `mypy`. Anything else: ask in your report first.

## 2. Module map

```
sim/                     the simulator (Python, standard library only)
  motion.py              Leg: travel by formula (position, speed, end time)
  model.py               SimConfig, Building, ElevatorModel, Request, Trip
  contract_io.py         the ONLY Python code that knows the class format (config, requests.csv, output.csv, message bodies)
  elevator_machine.py    ElevatorMachine: the rules of PLAN 6.1 to 6.3 for one elevator (section 4)
  engine.py              the world: event loop, state reports, allocator calls, retries (section 5)
  recording.py           Recording, Snapshot; output.csv, stops.csv, retries.csv, recording.json (section 10)
  link.py                Transport (TCP, serial, stdio pipe), WireAllocator, process launchers, the wire log
  scenario.py            our own scenario file and its schema (section 9)
  generator.py           traffic profiles -> requests
  metrics.py             numbers and comparison tables
  page.py                make_page: builds the self-contained page from web/ and recordings
  __main__.py            the one command line behind every .bat file (section 13)
allocator/
  core/                  portable C99: no heap, no I/O, no clock
    alloc_limits.h       every limit and number range (one set for PC and chip); not named limits.h, which would shadow the C library's own header
    alloc.h              public API and types
    json_reader.c/.h     a small strict JSON reader for exactly our messages
    line_reader.c/.h     bytes in, whole lines out (shared by stand-in, stdio and firmware)
    machine.c/.h         the same state machine as sim/elevator_machine.py, same names, same order
    model.c/.h           the tracked model: catch-up, state reports, departure (section 7)
    methods.c/.h         Nearest elevator, Least added time, explain
    protocol.c/.h        the ONLY C code that knows the class format: one line in, one line out
  host/
    echo_server.c        M0's tiny echo server; stays as the tool check
    standin.c            the PC stand-in: `standin --port N` (TCP on 127.0.0.1) or `standin --stdio`
  tests/                 C unit tests (ctest.h + test_*.c)
  twin/                  the allocator again, in Python: `python -m allocator.twin --port N | --stdio`
    model.py, methods.py the rules (C-shaped subset)
    protocol.py          one line in, one line out, same replies as protocol.c
    __main__.py          the same two modes as the stand-in
  esp32/                 firmware wrapper (M4)
web/                     template.html, app.js, style.css, fonts/   (M3)
scenarios/               configs, scenario files, stored request lists
tests/                   pytest; tests/vectors/ holds stored message streams and bad lines
tools/                   c_build, test_report, planted_bugs, rtl_check, word_count, tool_check, flash_board, make_video
docs/demo/index.html     the recorded page: what a PC without Python opens, and what the live link shows
```

- The engine imports nothing from `web/` and nothing from `allocator/`. The twin may import `sim.motion`, `sim.elevator_machine` and `sim.contract_io`. Tests prove both.
- A contract key name (for example `max_speed_floors_per_s`) may appear only in `sim/contract_io.py`, `allocator/core/protocol.c`, `allocator/twin/protocol.py` (through `contract_io`), test data and documents. A test proves it (decision D4).

## 3. Motion (`sim/motion.py`, mirrored in `machine.c`)

`Leg(t0, x0, v0, target, v_max, accel)`: one flight toward a target floor, from position `x0` with speed `v0 >= 0` measured toward the target.

```
dir      = +1 if target > x0 else -1
dist     = |target - x0|
peak     = min(v_max, sqrt(accel*dist + v0*v0/2));  peak = max(peak, v0)
t_acc    = (peak - v0)/accel
d_acc    = (peak*peak - v0*v0)/(2*accel)
d_dec    = peak*peak/(2*accel)
cruise   = max(0, dist - d_acc - d_dec);  t_cruise = cruise/peak   (0 if peak == 0)
t_dec    = peak/accel
t_end    = t0 + t_acc + t_cruise + t_dec
at(t) -> (position, speed along dir):   before t0: (x0, v0); accelerating; cruising; braking; after t_end: (target, 0)
```

- Constants, the same in every file that needs them: `EPS = 1e-9` (times and positions), `BRAKE_SLACK = 1e-7` (floors), `TIE_BAND_S = 1e-6` (costs and pickup times).
- The operations are written in exactly the order shown, in both languages.
- A leg that starts within `BRAKE_SLACK` of its stop may pass the target by up to `BRAKE_SLACK` floors before `at(t_end)` returns the target exactly (decision D43).

## 4. The elevator state machine (`sim/elevator_machine.py`, `allocator/core/machine.c`)

One machine per elevator. The engine runs it with the real boarding times. The allocator runs copies of it with mean boarding times to look ahead (section 7).

### 4.1 Data

- Passenger (`Trip`): `number` (the count of requests sent to the allocator so far, from 1; it is the arrival order), `request_id`, `first_id`, `t_first`, `t_req` (time of the current request), `src`, `dst`, `want` (+1 up, -1 down), `attempt`, `draw` (engine only), `pickup_s`, `dropoff_s`, `arrival_s` (section 7).
- Boarding order everywhere: by `t_req`, then by `number`. A retry counts from its own time.
- Machine: `floor` (where it stands, or the last stop floor while moving), `phase` (`idle`, `moving`, `opening`, `open`, `closing`), `dir` (sweep direction +1, -1, 0), `leg`, `next_time` (its next own event; infinity if none), `riders` (inside, in boarding order), `waiting` (assigned, not inside), `left` (left behind at this floor, not yet released), `t_doors` (when the doors became fully open in this stop), the current stop record.
- `boarding_time(p)`: engine: `max(min, mean + std*draw)`; look-ahead copies: `mean`. The same value is used for leaving.
- `has_room()`: `n < max_persons and (n + 1)*W <= max_weight_kg + EPS`, with `n = len(riders)` and `W` the weight of one passenger (engine: the scenario's value; allocator: section 7).

### 4.2 The rules, as functions (same names and same order in Python and C)

```
next_dir(t):                                   # direction of the next leg, decided while standing at `floor`
    if riders:  return +1 if riders[0].dst > floor else -1
    if not waiting:  return 0
    if dir == 0:
        p = first of waiting in boarding order
        first = p.want if p.src == floor else sign(p.src - floor)
    else:
        first = dir
    for d in (first, -first):
        here   = any(p.src == floor and p.want == d and p.t_req <= t + EPS  for p in waiting)
        beyond = any((p.src - floor)*d > 0                                   for p in waiting)
        if here or beyond:  return d
    return 0

boardable(t, d):   waiting passengers with src == floor, want == d, t_req <= t + EPS, in boarding order

pick_target(x, v, d, current=None):            # next stop of a sweep in direction d from position x at speed v
    need = v*v/(2*accel)
    ahead(fl) = fl == current or ((fl - x)*d > EPS and (fl - x)*d >= need - BRAKE_SLACK)
                                 # the stop already headed for always counts (4.3 rule 4), also in the last
                                 # instant of a leg, when it is closer than EPS
    sweep = [p.dst for p in riders if ahead(p.dst)] + [p.src for p in waiting if p.want == d and ahead(p.src)]
    if sweep:  return the nearest of sweep
    turn = [p.src for p in waiting if p.want == -d and ahead(p.src)]
    if turn:   return the farthest of turn
    return None

decide(t):                                     # standing with closed doors: stay, open here, or start a leg
    d = next_dir(t);  dir = d
    if d == 0:              phase = idle;  next_time = infinity;  return
    if boardable(t, d):     phase = opening;  next_time = t + door_open_s;  return      # a new stop at the same floor
    target = pick_target(floor, 0, d)          # never None here
    leg = Leg(t, floor, 0, target);  phase = moving;  next_time = leg.t_end

assign(p, t):                                  # the allocator gave this passenger to this elevator
    waiting.append(p)
    if phase == idle:      decide(t)
    elif phase == moving:
        x, v = leg.at(t)
        target = pick_target(x, v, leg.dir, current=leg.target)
        if target != leg.target:  leg = Leg(t, x, v, target);  next_time = leg.t_end
    # opening, open: the passenger joins this stop's line and is seen at the next boarding decision
    # closing: the doors finish closing; decide() then reopens if the passenger can board here

on_event(t):                                   # the machine's own next event
    moving:   floor = leg.target;  leg = None;  phase = opening;  next_time = t + door_open_s;  arrive_s = t
    opening:  phase = open;  t_doors = t;  start a stop record
              every rider with dst == floor gets DROPOFF at t
              next_action(t)
    open:     next_action(t)
    closing:  close the stop record
              decide(t)
              if the elevator did not reopen here (it started a leg or went idle):   # a departure
                  every passenger in `left` is released as left behind at t;  left = []

next_action(t):                                # doors are open: who moves next
    out = riders with dst == floor
    if out:    p = first of out in boarding order;  remove p from riders;  next_time = t + boarding_time(p);  return
    d = next_dir(t)
    queue = boardable(t, d) if d != 0 else []
    if queue:
        p = queue[0]
        if has_room():
            move p from waiting to riders;  dir = d
            p.pickup_s = max(t_doors, p.t_req);  PICKUP at that time
            next_time = t + boarding_time(p);  return
        move everyone in queue from waiting to left
    phase = closing;  closing_start_s = t;  next_time = t + door_close_s
```

### 4.3 The same rules in words (these sentences are binding; PLAN section 6.8 holds the same list)

1. A request that arrives while the doors are opening or open joins this stop's line. It boards in this stop only if the elevator's next leg goes its way and it fits. Its PICKUP is the later of the door-open time and the request time.
2. When the doors have closed the elevator decides again. If one of its passengers waits at this floor for the direction of its next leg, the doors open again: a new stop at the same floor, with its own line in `stops.csv`. The elevator never checks room before it stops or opens.
3. A passenger who is left behind asks again at the moment that elevator starts its next leg from that floor (or goes idle there). If the doors reopen for a late passenger first, the left-behind passengers wait until that stop is over too. Order at that instant: the elevator's event, its departure report, then the retries in boarding order.
4. A floor is ahead when its distance in the travel direction is more than `EPS` floors and at least `v*v/(2*accel) - BRAKE_SLACK`, with position and speed at the request's time. The stop the elevator is already heading for always counts as ahead.
5. The line is ordered by the time of the current request, then by the order in which the requests were sent to the allocator.
6. A stop costs its door time even when nobody boards.
7. A moving elevator never goes back to the floor it has just left.

- Every loop that runs a machine "until nothing is left" stops after `MAX_PLAY_EVENTS = 8*trips + 64` events. In the engine each elevator counts its events from its last new passenger, with `trips` = that elevator's riders, waiting and left-behind passengers at that moment; more is an error with a clear message. The engine also stops a run in which one passenger is left behind more times than the request file has requests (each retry is a new trip, so the event guard alone cannot end an endless chain of retries; with this bound the retries are finite). In a look-ahead copy that elevator counts as "no room" and a counter goes up; the counter must be 0 in every test.

### 4.4 Where this spec differs from `reference/rules_prototype.py` (the spec wins)

| Topic | Prototype | Here |
|---|---|---|
| Same instant | exact compare of two floats | within `EPS`; elevator events first (section 5) |
| Left-behind passengers | released when the doors close, even if they reopen | released at the real departure (4.3 rule 3) |
| "Newly left behind" | difference of two counts | the set of passengers left behind with the new passenger and not without (8.2) |
| Tie on pickup time | exact compare | within `TIE_BAND_S` (8.2) |
| D19, no elevator has room | the passenger's own pickup, infinity if left behind | the door-open moment of the first stop where they stood in line |
| Sum of added times | Python `sum` | a plain loop in order of `number` |

### 4.5 Stored answers

Example building (`contract/example.config.json`), boarding std 0. These are stored tests; the numbers come from the prototype and were re-derived by hand on 1 Dec.

| Case | Expected |
|---|---|
| R1 at 3.10, floor 0 to 7 | E1: ASSIGN 3.10, PICKUP 5.10, DROPOFF 22.2167 (prints 22.22) |
| + R2 at 9.85, floor 0 to 12, Nearest elevator | R2 on E1: pickup 39.33, drop-off 62.70 |
| same, Least added time | R2 on E2: pickup 22.98, drop-off 40.98 |
| 13 requests for E1, floor 0 to 5, times 1.00 to 1.12 | the stop opens at 3.00, 12 board, R13 is left behind and asks again as `R13~2` at 19.90 |
| R1 as above + R2 at 5.50 from floor 0 (doors open) | R2 pickup 5.50 |
| R1 as above + R2 at 7.00 from floor 0 (doors closing) | R2 pickup 10.80 |
| E1 alone: R1 at 3.10 floor 0 to 12, R2 at 11.50 from floor 2 to 9 | R2 pickup 49.33 |
| same with R2 from floor 3 | R2 pickup 17.22 |

Tie cases, E1 alone, std 0 (the "same instant" rule decides; the prototype gets the first and third wrong):

| Case | Expected |
|---|---|
| R1, R2, R3 at 1.00 from floor 0 to 5; R4 at 6.60 from floor 0 to 5 (the third boarding ends at 6.6000000000000005) | the doors start to close first; R4 gets a new opening: pickup 11.10 |
| four boarders from 3.10 (ends 9.899999999999999); R5 at 9.90 | the doors start to close first; R5 pickup 14.40 |
| a request at the instant the doors finish closing (9.10) | the elevator has left; the passenger waits for the next pass |
| E1 on its way from 0 to 12 since 8.80; a request from floor 3 at 12.55, and one at 12.56 | 12.55 still gets its stop (pickup 17.22); 12.56 does not (pickup 48.08) |

## 5. The engine (`sim/engine.py`)

```
The simulator always handles the earliest pending item.
Two times are the same instant when they differ by at most EPS.
At the same instant: an elevator event comes before a request.
    Elevator events go by their own times; only exactly equal times go in config order (D46). An event that
    creates another event of the same elevator at the same instant is followed by it before any request.
    A request is handled at the later of its own time and the clock; an elevator event within EPS of that
    time comes before it (D46).
    Requests of one instant: first those of requests.csv in file order, then retries in the order they were created.
The clock never goes back: an item is handled at the later of its own time and the clock.

elevator event at t:
    machine.on_event(t)
    if it was a departure:
        send a departure report (`state`) for this elevator
        every passenger released as left behind becomes a retry request at time t:
            new id = first_id + "~" + attempt (2, 3, ...); while that id is taken, add one more "~" at the end
            the passenger keeps its draw; t_req = t; it gets the next `number` when it is sent to the allocator
            retries.csv gets a row; the old id keeps only its ASSIGN row in output.csv

request at t:
    send `state` for every elevator, in config order              (pre-request reports)
    send `request`, read `response`
    the answer must name an elevator that serves both floors (contract rule 8) and is in service;
        anything else stops the run with a clear message
    record ASSIGN (time = t, floor = src);  machine.assign(p, t)
    when switched on: `explain` and `predict` right after the response
```

- Boarding draws (D10): `random.Random(config.seed).gauss(0.0, 1.0)`, one call per row of `requests.csv` in file order, all before the run starts.
- Out of service (D12, the must part): elevators listed in the scenario are out for the whole run. The engine sends `service` for each right after `config`, never assigns to them, and refuses the scenario at load if some request has no in-service elevator that serves both floors.
- Trouble (PLAN I1): an `error` reply or 5 s of silence on `config`, `state` or `request` stops the run, keeps the files written so far, and says in plain words what happened. An `error` to one of our own messages means "not supported"; the run goes on.
- The loader refuses an elevator whose `max_weight_kg` is below the passenger weight (nobody could ever board), and a request id so long that a retry id (`~` and the attempt number) would pass the 31 bytes of rule V7 (decision D42).

## 6. State reports (`state`, body = contract `ElevatorState`)

| Field | Value |
|---|---|
| `elevator_id`, `time_s` | the elevator, now (full precision) |
| `floor` | standing: its floor. Moving up: the smaller of `floor(x + EPS)` and `target - 1`; moving down: the larger of `ceil(x - EPS)` and `target + 1` (`target` is the leg's target). So a moving elevator never reports its target floor, not even in the last instant before it arrives: `floor == queue[0]` always means "at a stop". Any building floor, also one this elevator does not serve |
| `queue` | idle: `[]`. At a stop: the stop's floor first, from arrival until the next leg starts, also across a reopening; then the planned stops. Moving: the leg's target first, then the planned stops |
| `persons` | passengers inside; a passenger counts from the moment boarding starts until the moment leaving starts. Always sent |
| `load_kg` | `persons * W`. Always sent |

- When: (a) at a departure: when an elevator starts a leg from a stop or goes idle, after its own event of that instant and before any retry or request of that instant; (b) before every request, file or retry: one per elevator, in config order. Not at arrival, and not when the doors close and reopen.
- Planned stops after the head: the floors where a mean-time copy of the machine opens its doors, in order, repeats in a row merged, at most `MAX_QUEUE_REPORT = 32` floors. The allocator reads only the head and whether the queue is empty.
- From one report: idle (`queue` empty), at a stop (`floor == queue[0]`), moving (otherwise). A report cannot tell "left a stop at f" from "passed f"; only the allocator's own leg tells that (section 7).

## 7. The allocator's model (`allocator/twin/model.py`, `allocator/core/model.c`), decisions D20 and D26

The model commits only what has no randomness in it. Everything random (how long a stop takes, who got in) is settled by the departure report.

```
Tracked state per elevator:  floor, status (idle | moving | at_stop), leg, T (the doors-open time of the stop),
                             riders, waiting, last report (floor, persons, load_kg), in_service

catch_up(e, t):                                  # run on every message, before anything else
    moving and leg.t_end <= t + EPS:   floor = leg.target;  status = at_stop;  T = leg.t_end + door_open_s
                                       riders with dst == floor get dropoff_s = T        # they stay in `riders` until the departure
    The model never closes its own doors and never boards anyone on its own.

assign(e, p, t):                                 # after the method chose e
    waiting.append(p)
    idle:      p.src == floor:  status = at_stop;  T = t + door_open_s
               else:            leg = Leg(t, floor, 0, target of the machine rule);  status = moving
    moving:    re-target exactly as the machine does (pick_target with position and speed at t)
    at_stop:   nothing more; the stop is still running

on state report r for elevator e:
    r.time_s earlier than the last message's time:  `error`
    catch_up(e, r.time_s);  remember r as the last report
    situation = idle | at_stop | moving          (section 6)
    model at_stop on floor f:
        r says at_stop on f:               fine
        r says moving or idle, r.floor == f:   departure(e, r)
        anything else:                     contradiction(e, r)
    model moving:
        r says moving, r.queue[0] == leg.target, r.persons == len(riders):   fine
        anything else:                     contradiction(e, r)
    model idle:
        r says idle on the same floor:     fine
        anything else:                     contradiction(e, r)

departure(e, r):                                 # decision D20
    td = r.time_s;  f = floor
    stayed = riders whose dst is not f           # the others got off; their dropoff_s is T
    r.queue empty:   d = 0;  line = []
    else:            q = r.queue[0];  d = +1 if q > f else -1
                     line = waiting passengers with src == f, want == d, t_req <= td + EPS, in boarding order
    n = r.persons - len(stayed)                  # r.persons missing: the model's own guess (the replay of this stop)
    n < 0 or n > len(line):   contradiction(e, r);  return
    the first n of line boarded: pickup_s = the pickup of the replay of this stop (look_ahead at td) when the
        replay boarded the passenger by td, else max(T, t_req) (D47); they join riders after `stayed`
    the rest of line is removed from the model (they ask again with new ids)
    passengers at f who want the other way stay in waiting
    r.queue empty:   riders or waiting not empty: contradiction;  status = idle
    else:            target = pick_target(f, 0, d);  target != q:  contradictions += 1;  target = q
                     leg = Leg(td, f, 0, target);  status = moving;  dir = d

contradiction(e, r):                             # with our simulator this must never happen, at any boarding std
    contradictions += 1
    floor = r.floor
    r idle:      close every trip of e;  status = idle
    r at_stop:   status = at_stop;  T = r.time_s
    r moving:    leg = Leg(r.time_s, r.floor, 0, r.queue[0]);  status = moving
    more riders than r.persons:  remove the last-boarded extras

look_ahead(e, now, extra=None):                  # the copy that cost, predict and explain use
    copy the elevator's trips into the ONE scratch area;  build a machine (section 4) on the copy, mean boarding times
    at_stop:  replay the stop from T: phase = opening until T, then the machine's own events up to `now`
              if the copy would leave the stop before `now`: it does not; its doors are taken as open at `now`
                  (phase = open, next_time = now), and early_replays += 1
              a stop begun by assigning a passenger to an idle elevator at its own floor (from_idle) is
              replayed from idle: that assignment makes the opening, as in the engine (D48)
    moving:   the copy continues the same leg;   idle: the copy is idle
    extra given:  copy.assign(extra, now)
    run the copy's events until next_time is infinity (at most MAX_PLAY_EVENTS)
    result per trip:  pickup_s, dropoff_s, left behind or not, arrival_s
        arrival_s = max(t_doors, t_req) of the first stop where the passenger stood in the boarding line (D19)
```

- Passenger weight in the allocator (D47): 80 until a state report with `persons` above 0 and a `load_kg` measures it; then the latest measured `load_kg / persons`, for every elevator, lighter or heavier, until the next `config`. Before the first measurement the allocator cannot know another weight: the contract's config carries none.
- Counters, all returned by `info` and `predict`: `contradictions` (0 at every std), `early_replays` (0 at std 0), `play_overruns` (0 whenever `contradictions` is 0, D52), `events` and `visits` of the last request (work done, the same on PC and chip; counted from M2b with check P9, 0 until then).
- `machine.c` holds the whole machine, because the copy needs it. What does not exist is a second way of ending a stop.

## 8. The allocator: interface, methods, messages

### 8.1 One line in, one line out

- C: `size_t protocol_handle_line(Allocator *a, const char *line, size_t line_len, char *out, size_t out_cap)`. It always writes exactly one reply line and returns its length.
- Python twin: `TwinAllocator.handle_line(line: str) -> str`, the same contract.
- Simulator side (`sim/link.py`): `WireAllocator(transport)` offers `configure`, `set_method`, `set_service`, `report_state`, `allocate`, `explain`, `predict`, `info`, `close`. Transports: TCP, serial, a child process's stdio, and an in-process callable for fast tests. A wire log can record every line sent and received (`session.jsonl`).
- C API behind the protocol (PLAN I2, amended): `alloc_init`, `alloc_set_config`, `alloc_set_method`, `alloc_on_state`, `alloc_on_service`, `alloc_on_request`, `alloc_predict(Allocator *a, ...)` (not const: the scratch lives inside `Allocator`), `alloc_explain`, `alloc_info`. Functions return 0 or more on success and a negative named error code otherwise.

### 8.2 Methods

Candidates of a request: elevators that serve `src` and `dst` and are in service. No candidate: `error`.

- **Nearest elevator** uses only the latest reports. Smallest `|reported floor - src|`. "Reported full": in its last report `persons >= max_persons`, or `load_kg + 80 > max_weight_kg`. Full elevators are skipped while another candidate is not full. Ties: first in the config.
- **Least added time.** For each candidate: `before = look_ahead(e, t)` and `after = look_ahead(e, t, extra = the new passenger)`.
    - Newly left behind: the passengers left behind in `after` and not in `before`. The new passenger counts. `new_left` = how many.
    - The elevator has room when `new_left == 0`.
    - Room: `own = after.dropoff[new] - t_req`. `added` = the sum, with its sign, of `after.dropoff[k] - before.dropoff[k]` over the passengers who arrive in both, added in order of `number`. `cost = own + added`.
    - Choice among elevators with room: the lowest cost; costs within `TIE_BAND_S` of the lowest count as equal; then the earliest pickup of the new passenger, pickups within `TIE_BAND_S` of the earliest count as equal; then the first in the config.
    - No elevator has room: the fewest newly left behind; then the earliest `arrival_s` of the new passenger (within `TIE_BAND_S`); then the first in the config.
    - A copy that hit `MAX_PLAY_EVENTS`, or met a rule it cannot follow (a leg with no stop at its target, which only a contradiction can cause), counts as an elevator with no room and `new_left` = a very large number; both add 1 to `play_overruns` (D52).
- After the choice: `assign(e, p, t)` in the tracked model. The numbers of every candidate are stored for `explain`.

### 8.3 Messages (PLAN I1): one JSON object per line, `{"type": ..., "body": ...}`, UTF-8, ended by `\n`, lock-step

| Sent | `body` | Reply |
|---|---|---|
| `config` | contract `SimulationConfig` | `{"type":"ack","body":{}}`. Everything is reset. Method = `nearest_elevator` until Least added time exists, then `least_added_time` |
| `method` (ours) | `{"name":"nearest_elevator"}` | `ack` |
| `service` (ours) | `{"elevator_id":"E2","time_s":0.0,"in_service":false}` | `ack` |
| `state` | contract `ElevatorState` | `ack` |
| `request` | contract `Request` | `{"type":"response","body":{"request_id":"R1","elevator_id":"E1"}}` |
| `explain` (ours) | `{"from":0}` | `{"type":"explanation","body":{"number":7,"method":"least_added_time","chosen":"E2","candidates":[{"elevator_id":"E1","has_room":true,"cost_s":..,"own_s":..,"added_s":..,"pickup_s":..,"arrival_s":..,"new_left":0}],"next":8}}`: the numbers stored when request 7 was answered; at most 8 candidates per reply, in config order, `next` is `null` on the last page (D49: 16 candidates with 31-byte ids do not fit one 4,096-byte reply) |
| `predict` (ours, tests) | `{"from":0}` | `{"type":"prediction","body":{"time_s":..,"trips":[{"number":7,"elevator_id":"E2","riding":false,"pickup_s":..,"dropoff_s":..}],"next":64,"elevators":[{"elevator_id":"E1","status":"moving","next_open_s":..,"next_open_floor":5}]}}`; at most 8 trips per reply (D45), `next` is `null` on the last page; `elevators` only on the first page; a time that will not happen is `null` |
| `info` (ours) | `{}` | `{"type":"info","body":{"core":1,"build":"pc","method":"..","limits":{..},"counters":{"contradictions":0,"early_replays":0,"play_overruns":0,"events":0,"visits":0},"memory":{"allocator_bytes":..,"free_heap":null,"min_free_stack":null},"timing":{"last_request_us":null,"worst_request_us":null}}}` |
| `wifi` (board only, answered by the wrapper, over the USB cable only) | `{"name":"..","password":".."}`, or `{}` to ask | `{"type":"wifi","body":{"connected":true,"ip":"192.168.1.50","port":3333}}`; the password is stored on the board, never sent back or printed (D15, D54) |
| `board` (board only, answered by the wrapper) | `{}` | `{"type":"board","body":{"chip":"ESP32-S3","free_heap":..,"min_free_stack":..,"lines":..}}`; the time per answer is measured on the PC by the board check of `Flash Board.bat` (D54) |
| anything bad | | `{"type":"error","body":{"message":"plain words"}}` |

Numbers on the wire: Python writes floats with `repr`. C writes them with `%.17g`. Both read with a strict reader. Replies are compared as parsed numbers, never as text.

Validation rules (every line; C and twin must agree on every line of `tests/vectors/bad_lines.jsonl`):

| # | Rule |
|---|---|
| V1 | One JSON object per line, in UTF-8, nothing after it. One trailing `\r` is ignored. A line that is not UTF-8 is an `error` |
| V2 | The object has exactly the keys `type` (a string) and `body` (an object) |
| V3 | In every body we read: no unknown key, no missing required key, no key twice |
| V4 | A whole number has no fraction and no exponent and fits the range named in `alloc_limits.h` |
| V5 | A number is finite and inside its named range (times 0 to 1e9; speed, acceleration, door and boarding times in their ranges) |
| V6 | `true`, `false` and `null` are spelled exactly |
| V7 | An id is 1 to 31 bytes with no double quote, backslash or byte below 0x20; it is copied back as it came, never decoded. The message type, a method name and a building type are compared as raw bytes in the same way (an escape is refused). Strings that are only checked and dropped (the building name and address, the metadata timezone and notes) may hold any JSON escape |
| V8 | A line is at most 16,384 bytes. A longer line gets one `error` and is skipped up to its newline |
| V9 | `config` comes first. A `request`, `state` or `service` for an unknown elevator is an `error` |
| V10 | `time_s` never goes back |
| V11 | Contract rules 1 to 5 and 7 on a `config`; rule 6 on a `request` |
| V12 | A limit of `alloc_limits.h` exceeded by one is an `error` |

A bad line never changes the state: after an `error`, a valid request gets the same answer as if the bad line had never come. A message whose reply would not fit the caller's reply buffer is refused before anything changes.

### 8.4 Limits and memory (`allocator/core/alloc_limits.h`, D18)

One set of limits for PC and chip: 16 elevators, 128 floors (span of the building), 512 open trips, 16,384 bytes per line, 4,096 bytes per reply (the same reply buffer on PC and chip), ids up to 31 bytes, 8 trips per `predict` page (D45). Every reply fits 4,096 bytes in the worst case (16 elevators, 31-byte ids, longest numbers); a test proves it for each message type.

Memory budget of the whole `Allocator` object: at most 72 KB (trips 512 x 32 bytes; one scratch of the same size plus the "before" times; elevators; the line and reply buffers live in the host or the firmware). A C test and the firmware build print `sizeof(Allocator)` and fail above the budget. No large array on the stack: `-Wframe-larger-than=512`.

## 9. Our scenario file (`sim/scenario.py`, schema `scenarios/scenario.schema.json`)

```json
{
  "name": "office_morning",
  "title": {"he": "...", "en": "Office tower, morning rush"},
  "config": "ariel_tower.config.json",
  "requests": "office_morning.requests.csv",
  "traffic": {"profile": "morning_up", "requests": 200, "mean_gap_s": 14.0, "entry_share": 0.85, "seed": 1},
  "passenger_weight_kg": 80,
  "out_of_service": ["E2"]
}
```

- `config` is a class-contract file, untouched. Exactly one of `requests` (a stored list) and `traffic` (generated) is given.
- Profiles: `morning_up` (most trips start at the entry floors: the lobby and every floor below it; the lobby, the main entry floor of the contract, takes 70% of those trips, D50), `lunch`, `afternoon_down` (the mirror image), `mixed`. Limits of the generator and the rules of the comparison table: D51. The generator never writes two requests with the same time, and only pairs that some in-service elevator serves.
- The demo set: `byhand_4_floors` (3 requests, the by-hand sheet), `video_4_floors`, `check_7_floors`, `office_morning`, `office_lunch`, `office_afternoon`, `office_mixed`, `tower_outage`, `tower_overload`.
- The comparison set (4 profiles x 5 seeds on two buildings) is committed before Least added time exists and is not tuned afterwards.

## 10. Files a run writes (folder `out/<scenario>/<method>/`)

- `output.csv`: the contract's header and rows; times with 2 decimals; rows sorted by the time as printed, then by `number`, then ASSIGN, PICKUP, DROPOFF (D13).
- `stops.csv`: `elevator_id,floor,arrive_s,doors_open_s,closing_start_s,doors_closed_s,exits,boardings,left_behind`. One row per door opening; a reopening is a new row. `output.csv` and `stops.csv` together are the simulator's log.
- `retries.csv`: `first_id,old_id,new_id,time_s`.
- `session.jsonl`: every line sent to the allocator and every reply (the wire log), when asked for.
- `recording.json` (format 1): what the page needs and nothing else:

```json
{"format": 1, "scenario": {"name": "...", "title": {"he": "...", "en": "..."}}, "method": "least_added_time",
 "allocator": {"kind": "c_standin", "why": "built on this PC with gcc 15.2 in 2 s, known answers equal", "info": {}},
 "building": {"name": "...", "floors": [0, 1], "lobby_floor": 0},
 "elevators": [{"id": "E1", "floors": [0, 1], "initial_floor": 0, "max_persons": 13, "max_weight_kg": 1000, "v_max": 0.8, "accel": 0.3, "door_open_s": 2.0, "door_close_s": 2.5, "in_service": true}],
 "end_time_s": 512.3,
 "tracks": {"E1": [{"t0": 0, "t1": 3.1, "kind": "idle", "floor": 0}, {"t0": 8.8, "t1": 20.2, "kind": "move", "x0": 0, "v0": 0, "target": 7}]},
 "passengers": [{"number": 1, "id": "R1", "first_id": "R1", "t_first": 3.1, "t_req": 3.1, "src": 0, "dst": 7, "elevator": "E1", "pickup_s": 5.1, "boarded_s": 5.1, "dropoff_s": 22.2167, "exited_s": 23.4, "left_s": null, "explain": null}],
 "stops": [{"elevator": "E1", "floor": 0, "open_s": 5.1, "closing_s": 6.3, "closed_s": 8.8, "off": 0, "on": 1, "left": 0}],
 "metrics": {}}
```

- `kind` of a track segment: `idle`, `opening`, `open`, `closing` (with `floor`) or `move` (with `x0`, `v0`, `target`). The page computes positions from `move` segments with the formulas of section 3. A test compares the page's positions with `motion.py`.
- `out/run-info.json`: which Python ran, which allocator answered and why, the compiler and build time, seconds from start to page. The page prints one line from it.
- `metrics` of one run, inside `recording.json` (filled by `sim/metrics.py` from M2b on; `{}` before): `{"arrived": 200, "mean_total_s": 58.9, "median_total_s": 51.2, "p90_total_s": 101.7, "max_total_s": 160.3, "mean_wait_s": 22.4, "max_wait_s": 71.3, "left_behind": 1, "retries": 1, "stops": 310, "end_time_s": 850.0}`. Total time and waiting time count from the passenger's first request (PLAN section 7). `left_behind` counts passengers, `retries` counts new requests.
- `out/comparison.json` (format 1), written by `compare` and read by the page. One row per building and profile. Each number is the mean over the seeds, except `max_total_s` (the worst single passenger of all seeds), `worst_mean_total_s` (the worst seed's mean, so a bad seed is not averaged away) and `left_behind` and `retries` (sums over the seeds). Each row also has `p90_total_s` and `best_not_worse` (the best method's `mean_total_s` is at or below every other method's); the verdict is `{"best", "profiles", "best_not_worse_on"}`. A cell is `null` unless every seed of its row gave a number (D51). The code's list of columns is `COLUMNS` in `sim/metrics.py`; the example below shows the first four:

```json
{"format": 1, "methods": ["nearest_elevator", "least_added_time"],
 "rows": [{"building": "ariel_tower", "profile": "morning_up", "seeds": 5, "requests": 200,
           "mean_total_s": {"nearest_elevator": 74.2, "least_added_time": 58.9},
           "max_total_s": {"nearest_elevator": 212.0, "least_added_time": 160.3},
           "mean_wait_s": {"nearest_elevator": 31.0, "least_added_time": 22.4},
           "left_behind": {"nearest_elevator": 3, "least_added_time": 1}}],
 "verdict": {"profiles": 4, "best_not_worse_on": 3}}
```

## 11. Checks that must pass (beyond PLAN section 10)

| Id | Property | When |
|---|---|---|
| P1 | Model truth, at boarding std 0, 0.3 and 1.0, also with small elevators: after every departure report the model's riders (as a set of ids) and its waiting passengers equal the simulator's; the predicted next door-open (time and floor) is right within 1e-6 s when no request comes before it; `contradictions` is 0 | M2a gate, again in M2b |
| P2 | Forecast = simulation, std 0: for every request i, `predict` after response i equals a second simulation that gets only requests 1 to i with the same answers: the same PICKUP and DROPOFF for every open trip, within 1e-6 s, for passengers of 80 kg, or of any weight once a report has measured it (D47); forecasts made before that are counted and skipped | M2a gate, again in M2b |
| P3 | Cost = replay, std 0, no full elevator: for every request i and candidate e, `explain`'s cost equals `(D1[i] - t_i) +` the sum over earlier passengers of `(D1[k] - D0[k])`, where D0 are the drop-offs of the simulation of requests 1 to i-1 and D1 the same with request i forced onto e; and the answer is the winner by the tie rules | M2b |
| P4 | Read from the output files of every test run, no model code: stop length = door open + each passenger's own time + door close; next arrival - departure is at least the travel time for that distance, and equal when nothing was assigned to that elevator during the leg; after a PICKUP the elevator's next stop is on the passenger's side; persons and load inside the limits at every departure; nobody left behind unless the next in line did not fit; every stop has at least one exit, boarding or left-behind passenger, unless a request was assigned to that elevator between the stop's arrival and its doors-open time (that request can turn the next leg away from the caller it stopped for); every passenger has exactly one DROPOFF across their chain of ids | M1 on |
| P5 | About 20 stored std-0 scenarios with numbers from the prototype, both methods, none of them touching the differences of 4.4 | M1 (Nearest), M2b (both) |
| P6 | C equals twin: the same lines to both; every reply equal: type, ids and whole numbers equal, every float equal bit for bit after parsing. Streams: std 0, 0.3 and 1.0, small elevators in overload, an elevator out of service, the tie cases, the bad lines, a seeded mutation of all of them | M2a on |
| P7 | Same seed, same bytes: two separate processes with `PYTHONHASHSEED` 1 and 2 write identical `requests.csv`, `output.csv`, `stops.csv` | M2b |
| P8 | Heavy passengers: weight 120 kg in the scenario: nobody lost, P1 holds | M2b |
| P9 | Work budget: `events` and `visits` per request stay under a budget tied to the open trips when the request came (the copy of each candidate's own trips is work that cannot be avoided; the rule and its numbers are in `tests/helpers.py`, D53) on the stress scenarios, also on the 1,000-request run; a planted "scan every trip" bug trips it | M2b |

## 12. Test ids

| Prefix | Area | Where |
|---|---|---|
| TC-CON | contract files and adapter | `tests/test_contract_files.py`, `test_contract_io.py` |
| TC-MOT | motion | `tests/test_motion.py` |
| TC-POL | the elevator rules (machine) | `tests/test_elevator_machine.py` |
| TC-ENG | engine | `tests/test_engine.py` |
| TC-REC | recording and output files | `tests/test_recording.py` |
| TC-NET | link, stand-in, echo server | `tests/test_echo_server.py`, `test_link.py` |
| TC-ALC | the C core | `allocator/tests/`, run by `tests/test_c_core.py` |
| TC-TWN | the twin | `tests/test_twin.py` |
| TC-X | C against twin, model against simulator (P1, P2, P3, P6) | `tests/test_parity.py` |
| TC-GEN | generator and scenario file | `tests/test_generator.py`, `test_scenario.py` |
| TC-MET | metrics | `tests/test_metrics.py` |
| TC-E2E | end to end | `tests/test_e2e.py` |
| TC-CLI | the command line | `tests/test_cli.py` |
| TC-LAT | Least added time and `explain` in the twin (P3, P5, P9) | `tests/test_lat.py` |
| TC-STR | stress: 1,000 requests, heavy passengers, work budget | `tests/test_stress.py` |
| TC-CHK | the other checks of PLAN M2b (P7, out of service, limits, `compare`) | `tests/test_m2b_checks.py` |
| TC-WEB | the page | `tests/test_page.py` |
| TC-BRD | the firmware wrapper on a fake board (10 to 29, 90 to 96), the flash tool (30 to 66), firmware size | `tests/test_board_firmware.py`, `test_flash_board.py`, `test_firmware_size.py` |
| TC-BAT | the starters and the file tree | `tests/test_starters.py` |
| TC-DOC, TC-TOOL | document tools, report, planted bugs | existing |

- Slow tests carry `@pytest.mark.slow`. `./run_tests.sh --quick` skips them and the planted bugs and finishes in under one minute, still naming the failing test and its file.

## 13. Command line (`python -m sim ...`) and the demo ladder

| Command | What it does |
|---|---|
| `demo [--no-browser]` | the ladder below: runs the demo scenarios with both methods and the comparison set (D57), writes `out/` and `out/comparison.json`, builds `out/demo.html`, opens it |
| `run --scenario NAME --method M --allocator standin\|twin\|tcp://HOST:PORT\|serial:PORT --out DIR [--wire-log]` | one run |
| `compare` | both methods on the comparison set; prints the table; writes `out/comparison.json` |
| `generate --config FILE --profile P --requests N --seed S --out FILE` | a request list |
| `replay --session FILE --allocator ...` | sends a stored wire log to any allocator and compares the replies |
| (the board check) | not a command of `python -m sim`: `Flash Board.bat` (and `--check-only`) replays the stored streams to the board over the cable and over Wi-Fi, compares every reply with the PC's, times them, and writes `board-report.txt` (D57) |
| `page [--publish]` | rebuilds `out/demo.html` from `out/`; with `--publish` also the recorded page `docs/demo/index.html` |

The demo ladder (decision D30). The aim: a first picture within about 30 seconds on any PC, and never a traceback.

1. `Run Demo.bat` installs nothing. It looks for a Python 3.10 or newer (the project's own `.python` or `.venv` first, then `py -3`, `python`, `python3`); a Python counts only if it runs a one-line program.
2. Python found: `python -m sim demo`. The C stand-in is used only when a compiler already on the PC builds it and the build proves itself: it starts, prints its port within 5 s, and answers the stored known-answer streams exactly as the twin does. Otherwise the twin answers, as its own process over the same lines. The page says which one ran, and why.
3. No Python, or any error at all: the `.bat` opens the recorded page `docs/demo/index.html`, which says on top that it is a recorded run and why.
4. `Setup.bat` is the only starter that downloads: the test packages, Zig's C compiler when the PC has none, and a private Python (python.org's NuGet package, pinned by hash) when the PC has none. Everything goes into the project folder.
5. One `try/except` at the top of `sim/__main__.py`: a run ends with the page open, or with three plain lines and `out/run-log.txt`.
6. The setting `EX3_OUT` names the default output folder when `--out` names none (the tests use it, so a test never writes into the project's own `out/`).

## 14. Rules for `.bat` files (a test enforces them)

- ASCII only, CRLF line ends, about 25 lines at most. All logic lives in Python.
- `pushd "%~dp0"` first. `set "PYTHONUTF8=1"`. No parenthesised blocks, no delayed expansion, no `timeout`, `choice` or `set /p`.
- The first check: if the project's own files are not next to the starter (it was double-clicked inside the ZIP), say "extract the ZIP first" in plain lines.
- Every exit path pauses, unless `EX3_NO_PAUSE` is set. `EX3_NO_BROWSER` prints the page's path and opens nothing.
- No name of a tool or a person in what the user reads. Say what failed, what to do, and where the details are (`out\run-log.txt`).
- Every `.bat` has a `.sh` twin that does the same steps.
- The file tree must survive a ZIP on Windows: ASCII file names, no symlinks, no names that differ only by case, no reserved names, no path over 100 characters.

## 15. Code-line budgets (code lines only: no blank lines, no comment-only lines)

| Folder | Budget |
|---|---|
| `sim/` | 3,500 (raised from 2,400 to 3,200 after M2a, D44, and to 3,500 after M2b, D53: the command line of M2b took about 450 lines, and the page maker of M3 needs about 150) |
| `allocator/core/` + `allocator/host/` | 4,200 (raised from 1,900 to 3,000 on 2 Dec, D39, and to 4,200 after M2a, D44: the machine port and the tracked model used about 1,400 lines; room is left for Least added time and `explain`) |
| `allocator/twin/` | 1,100 (raised from 600 after M2a, D44: the twin mirrors the C model line for line, so it grows with it) |
| `web/` (JavaScript and CSS) | 1,700 (raised from 1,300 after M3, D55: the reviewed page needed about 1,470 lines; at 1,300 the tour player, the motion cues and the phone layout had been cut) |
| `allocator/esp32/` (our wrapper) | 200 |
| `tools/` | 2,900 (raised from 1,900 after M2b and M4, D54, and to 2,900 in M5, D57: the planted bugs, the report's stress line, the flash tool and its board report, and the hand-in tools: conclusion, sheet check, video, slides, the RISC-V check) |

The test report prints the count next to each budget and fails above it. Raising a budget needs a decision-log row.
