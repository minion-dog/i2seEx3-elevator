# CLAUDE.md: I2SE Ex3, smart elevator

Read this file first in every session. Then read `CONSTITUTION.md` (Maor's rules) and `plans/PLAN.md` (what to build and in what order).

## What this repo is

- Assignment 3 of Intro to Software Engineering, Ariel University, fall 2026: an end-to-end smart elevator system.
- Pair work: Maor (GitHub `minion-dog`) does the build with the assistant; Noam is his partner.
- What gets built: a Python simulator on the PC, one allocation method in C that also runs on a real ESP32, a browser replay page as the GUI, tests, short Hebrew documents, a video under one minute.
- State on 1 Dec 2026: milestone M0 is built and pushed (`plans/M0_PLAN.md` lists every task, its proof and what is still open: Maor's `setup-report.txt` and his read of the Hebrew spec). M1 has not started; it starts in a new session with `KICKOFF_M1.md`.

## Where things are

| Path | What it is |
|---|---|
| `plans/PLAN.md` | The approved plan, v1.2. Decisions D1 to D18 (§5), the rules of the simulated world (§6), glossary (§7), file map (§8), interfaces (§9), milestones M0 to M5 with their checks (§10) |
| `CONSTITUTION.md` | Rules that do not bend |
| `contract/` | The class's shared format, copied unchanged. Never edit. See `contract/SOURCE.md` |
| `reference/` | Throwaway scripts and notes from the planning chat. Read them; never import or copy from them. Start with `reference/README.md` |
| `KICKOFF_PROMPT.md` | The prompt that started M0 (kept as a record) |
| `KICKOFF_M1.md` | The prompt that starts milestone M1 |
| `plans/M0_PLAN.md` | The file-level tasks of M0, their state, and the questions waiting for Maor |
| `tools/`, `tests/` | The checking tools and their tests (each file's first lines say how to run it) |
| `docs/` | The Hebrew spec (drafts until Maor approves), the decision log, the AI usage log, the test reports |

Everything else in the file map of PLAN §8 is created in its own milestone.

## How we work

- One milestone at a time, in the order of PLAN §10. A milestone is done when every check in it is green and its output was shown in the chat.
- Plan mode first for each milestone: a list of file-level tasks, Maor approves, then build.
- Tests first for logic: write the failing test, watch it fail, then write the code.
- The documents in `docs/` are the source of truth. When code and documents disagree, fix the documents first.
- A decision that is not in the plan gets a row in `docs/DECISIONS.md` before the code changes.
- The same thing failed three times: stop and tell Maor what was tried and the exact error.
- At the end of a work session, update `docs/AI_USAGE.md`: what was asked, what the AI did, how it was checked.

## Words

- Always "elevator". Never "car". The glossary of PLAN §7 is binding for names in code and in documents.

## Code style (the pair's style from Ex1 and Ex2)

- English names, comments and commit messages. Hebrew appears only in `docs/` and in GUI texts.
- Every file opens with a plain description: what the file does and how to run it.
- Every function has a doc comment. First line starts with a verb ("Returns ...", "Checks ..."). Then each parameter with its type and unit, the return value, and the errors.
- Comments explain why, not what. A decision of the plan is cited by its number, for example `D10`.
- Named constants with a short trailing comment: the reason and the unit. No bare numbers inside logic.
- A long file is split by three-line section banners: `CONSTANTS`, `PUBLIC`, `HELPERS`.
- One statement per line. No clever one-liners.
- Tests carry their test-case id: `test_tc_mot_3_...`, with a docstring that starts `TC-MOT-3: ...`.
- Python: type hints everywhere, pytest, ruff and mypy clean.
- C: C99, Allman braces, header guards, no dynamic memory, no variable-length arrays, `-Wall -Wextra -Wpedantic -Werror`, `-ffp-contract=off`.

Example of the comment style, Python:

```python
WAIT_FOR_ANSWER_S = 5.0     # the allocator must answer within this many seconds (PLAN I1)


def travel_time(distance_floors: float, v_max: float, accel: float) -> float:
    """Returns the time to travel a distance from rest to rest.

    distance_floors: floors to travel, 0 or more.
    v_max: top speed in floors per second.
    accel: acceleration in floors per second squared; braking is equal (contract §7).
    Returns seconds.
    """
```

## Commands

- For Maor, on Windows (double-click): `Setup.bat` once, then `Run Tests.bat`.
- Linux twins: `./setup.sh`, `./run_tests.sh` (`--quick` skips the planted bugs, `--no-save` only prints; `EX3_SANITIZE=1` builds the C code with the sanitizers).
- One tool at a time: `python tools/word_count.py`, `python tools/rtl_check.py`, `python tools/planted_bugs.py`, `python tools/tool_check.py`.
- The two reference checks, from the repo root:
    - `python3 reference/contract_checks.py contract/elevator-contract.schema.json contract/example.config.json` (needs `jsonschema`)
    - `python3 reference/rules_prototype.py contract/example.config.json`
- M1 adds `Run Demo.bat`; M4 adds `Flash Board.bat`. List each one here, with its Linux twin, when it exists. Keep every `.bat` working at all times: they are the only way Maor runs anything.

## Talking with Maor

- The rules are in `CONSTITUTION.md` §8. In short: very short lines, forms to fill in, plain words, long content in a file, a real opinion when he asks, and he decides.
