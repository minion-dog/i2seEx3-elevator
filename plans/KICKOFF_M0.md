# Kickoff prompt for Claude Code (milestone M0)

> Status: M0 was built on 1 Dec 2026 (`plans/M0_PLAN.md`). This file is kept as the record of how it started; the plan has since moved to v1.2. For the next milestone use `KICKOFF_M1.md`.

## For Maor: how to use this file

1. Open Claude Code on this repo, in plan mode.
2. Easiest: type `Read KICKOFF_PROMPT.md and do what the prompt in it says.`
   Or copy everything inside the grey box below and paste it.
3. It asks you 5 short questions, then shows a plan for step M0. Say OK, or say what to change.
4. Optional, after you approve its plan: paste the goal line at the bottom of this file. It keeps working until M0's checks are green.

M0 runs in the normal mode. ultracode comes later, at M1 only (plan §11).

## The prompt

~~~text
You are starting the build of this repo: assignment 3 of Intro to Software Engineering at Ariel
University, a smart elevator system. The planning is finished and approved. Your job now is
milestone M0 only, and you are in plan mode: read and plan, do not write files yet.

Maor owns this repo and approves every step. He does not use git or a terminal, and he reads
short lines, not paragraphs.

<read_first>
Read these files in full, in this order, before you plan anything:
1. CLAUDE.md: what the repo is and how we work.
2. CONSTITUTION.md: Maor's rules. They do not bend. If one blocks you, stop and ask him.
3. plans/PLAN.md: the approved plan, v1.1. Decisions D1 to D18, the rules of the simulated
   world (section 6), interfaces (section 9), milestones with their checks (section 10).
4. contract/SOURCE.md, contract/CONTRACT.md (Hebrew), contract/elevator-contract.schema.json,
   contract/example.config.json: the class format. Never edit these.
5. reference/README.md, then every file it lists. They are evidence and notes from the planning
   chat; nothing may import or copy code from them.
</read_first>

<ask_maor_first>
Before you write the plan, ask Maor these as one short fill-in form. Use plain words.
1. Where does this session run: on his own PC, or in the cloud? (It decides how the .bat files
   get tested and where the sanitizer runs happen.)
2. Which ESP32 board does he have? The letters printed on the small metal cover of the chip, or
   a photo, are enough. "Not found yet" is a fine answer; M0 does not need the board.
3. Decision D17 of the plan: the firmware is built with the Arduino core through PlatformIO, and
   the core stays plain C. OK, or does he want ESP-IDF?
4. The repo: does minion-dog/i2seEx3-elevator exist yet? If not: may you create it
   (public), or will he? Nothing is committed or pushed before this answer.
5. The two wording questions of PLAN section 15 (tie rules "earliest pickup" vs "earliest
   arrival"; what "persons settles who boarded" means). Give your proposed answer for each;
   he says OK or changes it. The spec uses the answer.
</ask_maor_first>

<task>
Make a plan for milestone M0, "Ground and spec" (plans/PLAN.md, section 10). M0 has three parts.

A. Ground
- The folder layout of PLAN section 8 on top of what is already here. An empty folder gets a
  one-line README.md that says what will live in it.
- Setup.bat: your M0 plan lists, in plain words, everything it will install; Maor's OK on the
  plan covers it. It finds Python (if it is missing, it says in plain words how to install it and stops,
  as in Ex2), makes a local environment, installs the packages, and runs the tool check. The
  versions it installed are then written down as the pins (PLAN section 3).
  The tool check writes setup-report.txt: the Python version, which C compiler was found (gcc,
  clang or MSVC; if none, install Zig's C compiler through pip, package "ziglang"), and whether
  a tiny C echo server compiles and answers one line over local TCP on 127.0.0.1.
- Run Tests.bat and its Linux twin: one command that runs every test and the test report.
- The test-report tool: runs every suite, measures the time, adds one row to docs/test-reports/,
  compares with the run before. Same idea as Ex2's tools/test_report.cjs
  (https://github.com/minion-dog/I2CS_Ex2-smart-class-demo), written fresh in Python.
- A word-count tool for docs/01 to docs/05: it counts prose words only (tables, code blocks
  and diagrams are not counted), lists the files it counted and fails above 3,300 words.
- tests/spec_questions.md: the 5 questions of the fresh-reviewer check with their expected
  answers (PLAN M0).
- tools/planted_bugs.py as a working stub with one planted bug (break a contract hash), so the
  test report shows it from M0 on.
- A right-to-left check for the Hebrew documents: each one is wrapped in <div dir="rtl">; code,
  file names and English terms inside Hebrew lines are in backticks; no long dashes; tables and
  lists have the blank lines they need to render on GitHub.
- CI on GitHub Actions: the Python tests, and the C echo test with all warnings as errors and
  the sanitizers, on every push.
- The three tests of M0: each contract file matches its hash in contract/SOURCE.md; the example
  config passes the schema; the echo server compiles and answers.

B. The short Hebrew spec
Five files, written from plans/PLAN.md and reference/ASSIGNMENT.md. Do not invent requirements.
If the plan does not answer something the spec needs, put the question to Maor instead of
guessing.
- docs/01_SOW.md: the goal, what is in and out (PLAN sections 1 and 4b), what success means.
  A high-school pupil must be able to follow it.
- docs/02_PROBLEM.md: the optimization problem stated exactly (D3, contract section 12), the
  online setting, and the rules of the simulated world (PLAN 6.1 to 6.3 and 6.6) with the edge
  cases of PLAN section 13.
- docs/03_DESIGN.md: the high-level design (PLAN section 2, with one block diagram), the
  low-level design (the classes of PLAN sections 8 and 9 with their public methods and
  parameters, plus one class diagram and one sequence diagram: request to response), the allocation method (6.4), state reports (6.5), and one table of every
  parameter: the contract's and ours.
- docs/04_USE_CASES_SRS.md: use cases as text, the happy case first; then numbered
  requirements, each with a priority (must or extra) and the test that proves it (the checks of
  PLAN section 10).
- docs/05_TESTING.md: the testing strategy: the kinds of tests, where the system is most likely
  to break (PLAN section 13), planted bugs, the test report, what runs on Windows, on Linux and
  in CI.
Also: docs/DECISIONS.md (D1 to D18 with D12b and D18b, in Hebrew: date, what, why, what it costs, source;
plus one row for plan v1.1: the second review of 1 Dec) and
docs/AI_USAGE.md (start from reference/AI_USAGE_SO_FAR.md).
Diagrams are Mermaid blocks inside the Markdown, with English names inside the boxes.

C. The class message
A short Hebrew draft for the class group, from reference/CONTRACT_GAPS.md, saved as
docs/CLASS_MESSAGE_DRAFT.md for
Maor. He decides whether to send it. You never post it anywhere.

Your plan is a list of small tasks. For each task: the files it creates or changes, what each
must contain, and the check that proves it (a command and the output you expect, or a named
test).
</task>

<constraints>
- M0 only. Stop when M0's checks are green and show Maor the results. M1 gets its own plan.
- Tests first for anything with logic (the tools, the three M0 tests).
- The word is always "elevator", never "car". PLAN section 7 is the glossary for every name.
- Hebrew: simple words, short sentences, points instead of paragraphs. The five spec files
  together stay at about 3,000 prose words; the check fails above 3,300. Reason: Ex2's documents were judged far too long.
- English for code, names, comments and commit messages, in the comment style shown in
  CLAUDE.md.
- If this session runs on Linux: you cannot run a .bat file. Write each one together with a
  Linux twin that does the same steps, test the twin, and ask Maor to double-click Setup.bat
  once and send back setup-report.txt.
- Ask Maor before: making anything public or publishing anything, any install on his PC outside
  Setup.bat, any change to a decision of the plan, any commit or push after a deadline.
- Commits are made as Claude, with the co-author lines your own session gives you. A push
  happens only after the tests pass and the staged diff was scanned for keys.
- No paid services. No keys. Nothing from reference/ or from a classmate's repo is copied into
  project code.
</constraints>

<done_when>
M0 is done when all of these are shown in the chat:
1. Run Tests.bat (or its Linux twin) is green with the three M0 tests.
2. setup-report.txt from Maor's PC shows Python, a C compiler and local TCP working.
3. The word-count tool reports the five spec files at or under 3,300 words, and the
   right-to-left check reports 0 errors.
4. A fresh reviewer agent that saw only docs/ answers the 5 questions of
   tests/spec_questions.md correctly: what is built, how it is tested, what is out of scope,
   the full-elevator rule, the cost formula.
5. Maor has read the spec and written that he approves it.
</done_when>
~~~

## The goal line (optional, after the M0 plan is approved)

~~~text
/goal Milestone M0 of plans/PLAN.md is done: Run Tests is green with the three M0 tests, the prose word count of docs/01 to 05 is at or under 3,300, the right-to-left check reports 0 errors, and the fresh-reviewer check passes 5 of 5. Proven by the test report, the word count and the reviewer's answers shown in the chat. Keep contract/ unchanged and every rule of CONSTITUTION.md. Stop after 20 rounds, or as soon as only Maor can decide (his setup-report.txt, his approval of the spec).
~~~
