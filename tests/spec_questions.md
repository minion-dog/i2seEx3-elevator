# The 5 questions of the fresh-reviewer check (PLAN, M0)

How it is used: a reviewer who has seen ONLY the files in `docs/` (not the plan, not the code) answers
these five questions. The check passes when all five answers hold every point listed under "Expected".
The questions are in English; the documents are in Hebrew.

## 1. What is built, and how do the parts talk?

Expected:
- A simulator in Python on the PC that owns the world: elevators, doors, passengers, time.
- An allocator in C that answers "which elevator?" for each request; the same C code runs as a PC stand-in and on a real ESP32.
- They talk only in class-contract messages, one JSON object per line: over TCP (local on the PC, Wi-Fi to the board), and the same lines over the board's USB cable.
- The allocator is written a second time in Python (the twin): the test oracle for the C code, and the fallback on a PC with no C compiler.
- A browser page replays recorded runs; it never runs the simulator.

## 2. How is it tested?

Expected:
- Known answers: the contract's own example gives assign 3.10, pickup 5.10, drop-off 22.22.
- The rules exist in two languages; the allocator's predicted times are compared with the simulated ones, and every reply of the C code is compared with the twin's.
- Planted bugs must be caught by the tests, and a test report is written on every run.
- The board must give the same answers as the PC stand-in.

## 3. What is out of scope?

Expected (at least four of these):
- Choosing how many elevators a building needs.
- Buttons inside the cabin; weighing each person.
- Several buildings at once; vibration and door sensors.
- Machine learning; Bluetooth; real elevator safety; passengers stuck inside a failed elevator.

## 4. The full-elevator rule

Expected:
- Room is checked for each boarding passenger against both limits: persons and weight.
- When the next passenger in line does not fit, everyone still waiting for that direction at that floor is left behind.
- Each of them asks again at the moment that elevator really leaves (not when its doors close and reopen), with a new id (the first id plus `~2`, `~3`, ...).
- In `output.csv` the old id keeps only its ASSIGN row; the new id gets ASSIGN, PICKUP and DROPOFF; `retries.csv` links them.

## 5. The method: Least added time

Expected:
- For each candidate elevator the plan is played forward twice, without and with the new passenger, with boarding times at their mean.
- Cost = the new passenger's own total time + the time the new passenger adds to every passenger already assigned to that elevator.
- An elevator has room when nobody is newly left behind because of the new passenger; the new passenger counts too.
- Choice: the lowest cost among elevators with room; ties (within 0.000001 s) go to the earliest pickup, then the first elevator in the config.
- If no elevator has room: the fewest newly left behind, then the earliest arrival at the source, then the first in the config.
