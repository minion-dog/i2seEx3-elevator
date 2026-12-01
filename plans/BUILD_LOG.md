# BUILD_LOG: the diary of the build

What is done, what is next, and what was decided on the way. Newest entry first. Written by the main session after every push, so that a lost session can be continued from here.

## Where the build stands

| Step | State |
|---|---|
| M0 Ground and spec | built, pushed, green on Linux and Windows |
| Phase 0: plan v1.3, build spec, hardened build helper | this entry |
| M1 Thin slice | next |
| M2a, M2b, hand-in skeleton, M3, M4, M5, stand-outs | not started |

Open for Maor at the end (never claimed before he did them): a real double-click of `Run Demo.bat` on his PC; his read of the Hebrew files; the by-hand sheet; the board; the 3 clicks for the live link; the defence questions with Noam.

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
