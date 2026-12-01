# reference/: read, do not import

Files from the planning chat of 1 Dec 2026. They are evidence and notes, not project code.

**Rule:** nothing in `sim/`, `web/`, `allocator/` or `tests/` imports from this folder or copies code from it.
Reason: project code is written test-first, in the pair's style, with its own structure. These files were quick checks.

| File | What it is | How to run it (from the repo root) |
|---|---|---|
| `ASSIGNMENT.md` | The 12 items of the assignment sheet in our words, what the teacher said in class, links | read |
| `CONTRACT_GAPS.md` | What the class contract leaves open, what we chose, and the questions for the class | read |
| `AI_USAGE_SO_FAR.md` | What the AI did before this repo existed. Goes into `docs/AI_USAGE.md` in M0 | read |
| `contract_checks.py` | Validates the example config against the class schema; re-derives the contract's worked example; compares the travel-time formula with a slow step version; shows how far a careless fixed-step simulator drifts | `python3 reference/contract_checks.py contract/elevator-contract.schema.json contract/example.config.json` (needs `jsonschema`) |
| `contract_checks_output.txt` | Its output on 1 Dec 2026 | read |
| `rules_prototype.py` | The rules of `plans/PLAN.md` §6 in one Python file: the elevator rule, one stop, a full elevator, both methods. It prints the contract example, the two-request example and a comparison of the two methods | `python3 reference/rules_prototype.py contract/example.config.json` (standard library only, about 20 seconds) |
| `rules_prototype_output.txt` | Its output on 1 Dec 2026 | read |

## What to take from the prototype

- **The expected numbers.** They become stored known-answer tests (PLAN, M1):
    - contract example, boarding at its mean: assign 3.10, pickup 5.10, drop-off 22.2167 (printed 22.22);
    - two requests (R1 at 3.10, floor 0 to 7; R2 at 9.85, floor 0 to 12): Nearest elevator sends R2 to E1 (pickup 39.33, drop-off 62.70); Least added time sends R2 to E2 (pickup 22.98, drop-off 40.98);
    - 13 requests for E1 from floor 0 to 5 at times 1.00 to 1.12: 12 board at the stop that opens at 3.00, `R13` is left behind and asks again as `R13~2` at 19.90;
    - a request at 5.50 while E1's doors are open at floor 0: pickup 5.50; at 7.00 while they close: pickup 10.80;
    - E1 alone leaves floor 0 for floor 12 at 8.80. A request at 11.5 from floor 2 (0.907 floors ahead, braking needs 1.067) is served later, at 49.33; from floor 3 it gets a stop at 17.22.
- **The rules as running code,** when a sentence of PLAN §6 leaves a question. Where the prototype and the plan disagree, the plan wins; tell Maor about the difference.

## What not to take from it

- Its structure. It is one file and one process, and the allocator reads the simulator's objects directly. The project has two sides that talk only over the wire (PLAN §2).
- Its shortcuts: every passenger weighs 80 kg; no outages; no state reports; a boarding that is in progress uses the real draw, which a real allocator cannot know.
- Its comparison numbers as a promise. The baseline is simple on purpose. M2b repeats the comparison through the wire, in C.
