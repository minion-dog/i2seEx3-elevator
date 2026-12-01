# Kickoff prompt for milestone M1

## For Maor: how to use this file

1. Open a NEW Claude Code session on this repo (`minion-dog/i2seEx3-elevator`), in plan mode.
2. Type: `Read KICKOFF_M1.md and do what the prompt in it says.`
3. It asks you 2 short questions, then shows a plan for step M1. Say OK, or say what to change.
4. After you approve its plan: if you want to try ultracode, turn it on now (the effort menu). M1 is the first and only ultracode run for now, to see what one milestone costs (plan §11).
5. Optional: paste the goal line at the bottom of this file. It keeps working until M1's checks are green.

## The prompt

~~~text
You are continuing the build of this repo: assignment 3 of Intro to Software Engineering at Ariel
University, a smart elevator system. Milestone M0 (ground and spec) is built. Your job now is
milestone M1 only, "Thin slice, end to end", and you are in plan mode: read and plan, do not write
files yet.

Maor owns this repo and approves every step. He does not use git or a terminal, and he reads
short lines, not paragraphs.

<read_first>
Read these in full, in this order, before you plan anything:
1. CLAUDE.md: what the repo is and how we work.
2. CONSTITUTION.md: Maor's rules. They do not bend. If one blocks you, stop and ask him.
3. plans/PLAN.md (v1.2): the rules of the simulated world (section 6), the interfaces (section 9),
   milestone M1 and its checks (section 10), where it is most likely to break (section 13).
4. plans/M0_PLAN.md: what M0 built, and what is still open from it.
5. docs/02_PROBLEM.md, docs/03_DESIGN.md and docs/DECISIONS.md (Hebrew): the spec is the source
   of truth. D19 to D22 were added after the plan.
6. contract/SOURCE.md, contract/CONTRACT.md, the schema and the example. Never edit these.
7. reference/README.md, then the files it lists. The expected numbers of the known-answer tests
   come from there. Nothing may import or copy code from there.
8. The code that exists: tools/, tests/, allocator/host/echo_server.c (it grows into the stand-in).
</read_first>

<first_checks>
Before you plan:
- Run ./setup.sh, then ./run_tests.sh. It must be GREEN. If it is not, stop and show Maor why.
- Look at the class repo named in contract/SOURCE.md. If it moved since commit 00c3d81, tell Maor
  first; do not replace the files on your own.
- Ask Maor these as one short fill-in form:
  1. Did Setup.bat run on his PC? If yes, he sends setup-report.txt. If not yet, M1 still starts.
  2. Did he read the five Hebrew spec files? Any change he wants? A change goes into the
     documents first, then into your plan.
</first_checks>

<task>
Make a plan for milestone M1 (plans/PLAN.md, section 10): a list of small tasks. For each task:
the files it creates or changes, what each must contain, the test that proves it (with its id,
like TC-MOT-1), and which M1 check of section 10 it serves.

M1 builds:
- sim/: contract_io, model, motion, elevator_policy, engine (no capacity limits yet), recording
  with output.csv and stops.csv, link over TCP.
- allocator/core: the C core with Nearest elevator and the "method" message; allocator/host: the
  stand-in, grown from echo_server.c; allocator/tests: C unit tests.
- A small seeded test helper that makes random requests (the real generator is M2b).
- Run Demo.bat with a Linux twin: runs the contract example and prints the result table.

A good order: motion (formulas, checked against a slow step version) -> contract_io -> model ->
elevator_policy -> engine -> recording -> the wire messages pinned by a test on both sides ->
C core and protocol -> stand-in and link -> end to end -> Run Demo.
Once the wire messages are pinned, the Python side and the C side can be built side by side:
neither edits the other's folder (plan, section 11).
</task>

<constraints>
- M1 only. Stop when M1's checks are green and show Maor the results. M2a gets its own plan.
- Tests first for anything with logic. Every new module adds at least one bug to
  tools/planted_bugs.py, with the test that must catch it.
- The rules of PLAN section 6 are implemented as written. If a sentence leaves a question, ask
  Maor, fix the documents, then code. Where reference/rules_prototype.py and the plan disagree,
  the plan wins; tell Maor about the difference.
- The word is always "elevator", never "car". PLAN section 7 is the glossary for every name.
- English for code, names, comments and commit messages, in the style shown in CLAUDE.md.
  Hebrew documents stay within the word budget; ./run_tests.sh checks it.
- Keep docs/03_DESIGN.md's class table equal to the code, keep docs/DECISIONS.md and
  docs/AI_USAGE.md current, and list every new command in CLAUDE.md.
- Every .bat has a Linux twin that does the same steps. Test the twin; ask Maor to double-click
  the .bat.
- The interface shapes of PLAN section 9 are frozen at the end of M1. A change after that is a
  decision-log row first.
- Ask Maor before: any change to a decision of the plan, anything hard to undo, any install on
  his PC outside Setup.bat, any commit or push after a deadline.
- Commits are made as Claude, with the co-author lines your own session gives you. A push
  happens only after the tests pass and the staged diff was scanned for keys.
- No paid services. No keys. Nothing from reference/ or from a classmate's repo is copied into
  project code.
</constraints>

<done_when>
M1 is done when every check of M1 in PLAN section 10 is shown in the chat:
1. The contract's example comes out exactly: R1 assign 3.10, pickup 5.10, drop-off 22.22.
2. The two-request example and a hand-worked scenario of 2 elevators and 5 requests equal their
   stored answers.
3. The 50 seeded scenarios pass the property checks.
4. stops.csv and output.csv agree.
5. motion is within 0.005 s of the slow step version (step 0.0001 s), also from a moving start.
6. A wrong answer and a silent allocator are both caught with a clear message.
7. The C tests pass with all warnings as errors, and with the sanitizers on Linux.
8. 200 local round trips: the worst is under 50 ms.
9. Maor double-clicked Run Demo.bat and saw the result table.
</done_when>
~~~

## The goal line (optional, after the M1 plan is approved)

~~~text
/goal Milestone M1 of plans/PLAN.md is done: every M1 check of section 10 is green and its output is shown in this chat (contract example 3.10 / 5.10 / 22.22, the two stored known-answer scenarios, the 50-scenario property checks, stops.csv equal to output.csv, motion within 0.005 s of the step version, wrong and silent allocators caught, C tests with warnings as errors and sanitizers, 200 local round trips with the worst under 50 ms). Proven by ./run_tests.sh and the test report. Keep contract/ unchanged, the rules of PLAN section 6, and every rule of CONSTITUTION.md. Stop after 25 rounds, or as soon as only Maor can decide (a rule that is unclear, a plan change, his double-click on Run Demo.bat).
~~~
