# CLAUDE.md: I2SE Ex3, smart elevator

Read this file first in every session. Then read `CONSTITUTION.md` (Maor's rules), `plans/PLAN.md` (what to build and in what order) and `plans/BUILD_SPEC.md` (the exact rules and shapes; its section 1 is binding for every builder).

## What this repo is

- Assignment 3 of Intro to Software Engineering, Ariel University, fall 2026: an end-to-end smart elevator system.
- Pair work: Maor (GitHub `minion-dog`) does the build with the assistant; Noam is his partner.
- What gets built: a Python simulator on the PC, one allocation method in C that also runs on a real ESP32, a browser replay page as the GUI, tests, short Hebrew documents, a video under one minute.
- State: M0 to M3 and the first part of M4 are built; M5 (the hand-in) is next. The run on a real board waits for Maor. On 1 Dec 2026 Maor asked for the whole build in one go (`CONSTITUTION.md` §9). `plans/BUILD_LOG.md` says what is done and what is next.

## Where things are

| Path | What it is |
|---|---|
| `plans/PLAN.md` | The plan, v1.3. Decisions (§5), the rules of the simulated world (§6), glossary (§7), file map (§8), interfaces (§9), milestones with their checks (§10) |
| `plans/BUILD_SPEC.md` | The exact state machine, the allocator's model, messages, files, checks, the rules for builders and for `.bat` files, the code-line budgets |
| `plans/BUILD_LOG.md` | The diary of the build: what is done, what is next, what was decided on the way |
| `CONSTITUTION.md` | Rules that do not bend |
| `contract/` | The class's shared format, copied unchanged. Never edit. See `contract/SOURCE.md` |
| `reference/` | Throwaway scripts and notes from the planning chat. Read them; never import or copy from them. Start with `reference/README.md` |
| `plans/M0_PLAN.md`, `plans/KICKOFF_M0.md` | The record of M0: its tasks, and the prompt that started it |
| `tools/`, `tests/` | The checking tools and their tests (each file's first lines say how to run it) |
| `docs/` | The Hebrew spec (drafts until Maor approves), the decision log, the AI usage log, the test reports |

Everything else in the file map of PLAN §8 is created in its own milestone.

## How we work

- One milestone at a time, in the order of PLAN §10. A milestone is done when every check in it is green and its output was shown in the chat.
- For this build (`CONSTITUTION.md` §9) milestones need no separate approval: builders work from `plans/BUILD_SPEC.md`, fresh reviewers check each step, and the main session integrates. Builders never run git and edit only the files their task names.
- Tests first for logic: write the failing test, watch it fail, then write the code.
- The documents in `docs/` are the source of truth. When code and documents disagree, fix the documents first.
- A decision that is not in the plan gets a row in `docs/DECISIONS.md` before the code changes. During this build such a row is marked "decided during the build, for Maor to confirm".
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
- C: C99, Allman braces, header guards, no dynamic memory, no variable-length arrays, no recursion, only `double`, `-Wall -Wextra -Wpedantic -Werror`, `-ffp-contract=off`.
- The rules code (`sim/motion.py`, `sim/elevator_machine.py`, `allocator/twin/`) is written in a C-shaped subset of Python, so that the C files are a line-for-line port (BUILD_SPEC §1 rule 7).
- Each folder has a code-line budget (BUILD_SPEC §15). The test report prints it.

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

- For Maor, on Windows (double-click): `Run Demo.bat` (needs nothing installed but Python), `Setup.bat` once for the tests, then `Run Tests.bat`.
- Linux twins: `./run_demo.sh`, `./setup.sh`, `./run_tests.sh` (`--quick` skips the slow tests and the planted bugs, `--no-save` only prints; `EX3_SANITIZE=1` builds the C code with the sanitizers; `EX3_OUT=DIR` is where a run writes when `--out` names no folder).
- The simulator's command line (BUILD_SPEC §13):
    - `python -m sim demo [--no-browser] [--out DIR]`: the demo set with both methods, the comparison set (`out/comparison.json`), then the race page `out/demo.html`
    - `python -m sim run --scenario NAME --method nearest_elevator|least_added_time --allocator standin|twin|tcp://HOST:PORT|serial:PORT [--explain] [--wire-log] --out DIR` (the older `--config FILE --requests FILE` still works)
    - `python -m sim compare [--quick]`: both methods on the comparison set, `out/comparison.json`
    - `python -m sim generate ...`, `python -m sim replay ...`, `python -m sim page [--publish]`
- One tool at a time: `python tools/word_count.py`, `python tools/rtl_check.py`, `python tools/planted_bugs.py`, `python tools/tool_check.py`.
- The two reference checks, from the repo root:
    - `python3 reference/contract_checks.py contract/elevator-contract.schema.json contract/example.config.json` (needs `jsonschema`)
    - `python3 reference/rules_prototype.py contract/example.config.json`
- `Flash Board.bat` (Linux: `./flash_board.sh`): writes the CI-built firmware to a board on USB and sends the Wi-Fi details of `wifi.local.txt` (untracked; line 1 the name, line 2 the password). Setup installs its packages. `--dry-run` touches no port. Keep every `.bat` working at all times: they are the only way Maor runs anything.

## Talking with Maor

- The rules are in `CONSTITUTION.md` §8. In short: very short lines, forms to fill in, plain words, long content in a file, a real opinion when he asks, and he decides.
