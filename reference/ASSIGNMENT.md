# The assignment, in our words

A digest for whoever writes the Hebrew spec (milestone M0). It is not a copy of the sheet: read the sheet itself before writing.

## Links

- The teacher's course repo: https://github.com/benmoshe/Intro2SE (`Exe.md` lists the assignments; `Classes.md` lists the lecture recordings).
- The Ex3 sheet: https://docs.google.com/document/d/1J5LF6BMzixGN7_mXXcP8eMa_RL1XAli6/edit (title: "Ex3: End-to-End design of a smart elevator system").
- The class contract: https://github.com/razmaliah/EX3 (copied into `contract/`).
- Our Ex2, for the document and test-tool patterns: https://github.com/minion-dog/I2CS_Ex2-smart-class-demo

## The task in two sentences

A building with several floors has a set of smart elevators. Each time a passenger asks for a destination floor, the system must choose an elevator at once (online), so that the total time from asking until arriving is as small as possible.

The sheet asks for a whole system: a simulator, the optimization, and hardware (a microcontroller with a wireless link). It names three features of real systems: destination dispatch, sensors, and traffic algorithms.

## The 12 items of the sheet's ToDo list (our wording)

| # | Item | In the plan |
|---|---|---|
| 1 | Create a repo | M0 |
| 2 | Define the optimization problem of choosing an elevator for a requested destination | M0 |
| 3 | High-level design: the main software parts, so that the best method can be simulated and also run on a microcontroller (ESP32) | M0 |
| 4 | Low-level design: a detailed abstraction; the main classes, each with its main public methods and parameters | M0, M1, M5 |
| 5 | Design the allocation method | PLAN §6.4, M2b |
| 6 | A detailed list of all simulation parameters, agreed by the whole class, in JSON | `contract/`, M1 |
| 7 | A time-based request list (time, source, target) and an automatic generator of requests that takes the simulation JSON as input | M1, M2b |
| 8 | A complete simulation of a building, its elevators and a time-based request list, testing the method on total waiting time. A GUI that shows the allocation is required; its look is free | M1, M2a, M2b, M3 |
| 9 | A testing strategy | M0 and every milestone |
| 10 | The simulator's output: the request-list format, plus the allocation, plus a line for each stop with the elevator id | M1 |
| 11 | The method runs on an ESP microcontroller that connects to the PC simulator over BLE or Wi-Fi; the PC sends a source and destination to the ESP | M4 |
| 12 | A conclusion: a short description of the results | M5 |

The sheet ends with the heading "Guidelines:" and nothing under it. It gives no deadline.

## What the teacher said in class

Two lectures covered Ex3: 15 Nov 2026 and 18 Nov 2026. The times are positions in the recordings (automatic transcripts, so they are approximate). Each line is our summary, not a quote.

### The problem

- 15 Nov 00:36: this project is mostly about the algorithm. 00:38: it is an online problem: requests arrive over time and each gets its answer at once.
- 15 Nov 00:39: no method wins on every input. Build one that is good on typical input, test it, and see what works better.
- 15 Nov 00:52 to 00:56: the objective. For each request, the time from the request until the doors open at the destination; sum over all requests; minimise. A guard against starvation may be argued for.
- 18 Nov 00:44: online means answering at once, with no prediction of future requests. Statistics about traffic are allowed.

### The model

- 15 Nov 00:47: design method: write the story in plain text and mark the important nouns; those are the classes.
- 15 Nov 00:50 to 00:52: modelling time is the core: speed, acceleration, braking, doors, and a time for each person who enters or leaves. Each is a parameter. A stop costs time even when nobody enters. People leave before others enter. Check what the AI built here, or the result can be nonsense.
- 15 Nov 00:57: some elevators serve only some floors.
- 15 Nov 00:58 to 01:00, and 18 Nov 00:48 to 00:52: an elevator is two classes: the model as built (capacity, door times, floors) and the state right now (place, queue, assignments, history). He called the split critical.
- 18 Nov 00:54: Floor and Person are probably not core classes. 00:59: no buttons inside the cabin. 01:00: the cabin has a people counter and a load sensor; nobody is weighed one by one; a very heavy load must not break the method.
- 18 Nov 00:55: a request is time first, then source, then destination, in seconds. It is complete when the doors open at the destination.
- 18 Nov 00:48: out of scope: choosing how many elevators a building needs. An idea that cannot be defined yet gets a star.
- 18 Nov 01:08: no more than about 100 floors; floors are whole numbers.

### The simulator and the generator

- 15 Nov 01:01: the simulator's input is a building and a request list. It runs at real speed for a person and fast for comparisons. Time is virtual, with no sleep. A simulator needs a log.
- 15 Nov 01:04 to 01:08: a realistic request generator is a must: the morning rush up from the lobby and the parking floors, lunch, the afternoon going down.
- 15 Nov 01:08: about 1,000 requests is a normal size; the data is tiny and the method needs little computing.
- 18 Nov 00:58: scenarios include elevators that are out of order. 01:06: never send a passenger to a broken elevator.
- 18 Nov 01:02 to 01:04: the simulator runs methods A, B and C on the same scenario and compares them. The UI draws the simulator but is detached from it.
- 18 Nov 01:08: start with ONE simple method (the closest elevator, or the classic up-and-down one). Then a smarter one. Then many scenarios.

### The hardware

- 15 Nov 01:10 to 01:16: a strict separation between simulator and algorithm. The simulator stays on the PC. The algorithm goes on a small controller, also to show that it can live in another language. They talk only through a request and an answer. The controller runs the whole algorithm. The course hopes to give a board to each pair, or one to every two pairs.
- 15 Nov 01:13: Bluetooth, Wi-Fi or a cable are all fine.

### The GUI, the video and the size of the job

- 18 Nov 01:09: a 2D GUI of a building and its elevators; speeds ×1, ×10 and ×100; check the logic by eye on a building of 7 floors; make the video with 4 floors; performance runs need no GUI.
- 18 Nov 01:11: the assignment can be done in a day. Define it yourselves; do not let the AI lead you into an existing elevator project. Good enough beats best. He wants a presentation, a video, a UI and the simulator.

### The class format and the date

- 18 Nov 01:17 to 01:19: the class fixes one structure for the building, the elevator, the timing parameters, the request and the request list, so that methods can be compared fairly. He wants it to arrive late, like a client who changes his mind, after most of the work is done. This is why the format lives in two adapter files only (PLAN D4).
- 18 Nov 00:14: Ex3 and Ex4 are both due about a month after that lecture, so around 18 Dec 2026. This is a hint, not an official date. No date is posted on the sheet, on the teacher's repo or on Moodle (checked 1 Dec).

## The teacher's rules for every assignment

- The spec comes first. When stuck, fix the spec, not the code.
- Documents are short, in points, and kept current. Keep a decision log.
- The statement of work is clear to an average high-school pupil. Requirements have numbers, priorities and the way each is tested. Use cases are written as text, the happy case first.
- Tests must find and locate a planted bug. A short automatic test report on every commit; old reports are kept.
- A video under one minute: who, what was asked, the approach, how to run, the result.
- A short README with a picture or a video.
- Demo: show first, talk later; at most 4 slides; a backup video; a working version a week ahead.
- What is graded: "correct" and "simple enough".
- The UI is separate from the logic.
- AI tools are allowed. You must be able to explain every line you submit, and you log how the AI was used.
