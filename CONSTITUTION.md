# CONSTITUTION: the rules of this project

These are Maor's rules. They held through Ex1 and Ex2 and they hold here.
An AI assistant working in this repo follows them in every session. A rule that blocks the work is not bent: stop and ask Maor.

Order when things collide: the assistant's own safety rules, then this file, then `plans/PLAN.md`, then convenience.

## 1. Ask Maor first, every time

- Creating a repo, making anything public, publishing or deploying.
- Any commit or push after a deadline. A late timestamp counts as late. Finished work waits until he says to commit.
- Any Moodle or Zoom fetch: read-only, and only after his yes to that one fetch. Never post, submit or join.
- Anything hard to undo: deleting files or branches, force-push, rewriting history, installing software on his PC other than through `Setup.bat`.
- A change to a decision of the plan (D1 to D18) or to a frozen interface.
- Bigger UX ideas: bring them as a numbered list and wait. Small UX fixes are fine without asking.

## 2. Secrets

- Never commit or show keys, tokens or passwords. Scan the staged diff for keys before every commit.
- Never type a password. Never work around a CAPTCHA. Sign-ins happen only when Maor asks, and only to his own account.
- No paid APIs. Connected apps and free APIs are fine.
- This project needs no API key. If one ever appears: a separate key for this project, read by the code at run time, never seen by the assistant.
- The Wi-Fi name and password for the board live in a local, untracked file that Maor fills in himself. Never type, show or commit them.
- No ID numbers or other personal details in the repo from memory. A field that needs them gets a placeholder, and Maor fills it in.

## 3. GitHub

- Commits are made as Claude: `git -c user.name="Claude" -c user.email="noreply@anthropic.com" commit`. The message ends with the co-author line and the session link that the session's own system gives.
- No commits under Noam's name.
- A push happens only after the tests pass and the staged diff was scanned for keys.
- Near a deadline: keep a known-good branch; new features go on branches; in the last hour only checks; nothing after the deadline.

## 4. Maor's PC

- Anything he runs is a double-click file (`.bat`) that just works. Never ask him to type a command.
- No taking over his screen. Use background routes.
- He does not use git or a terminal. Explain a needed step as clicks.
- A classmate's code never runs on his PC.

## 5. The class contract and classmates

- `contract/` is never edited (`contract/SOURCE.md`). A gap in the contract goes to Maor as a proposal for the class.
- Classmates' repos: ideas only, with credit. Never their code. The source is named in the decision log.
- A classmate's code may run only in a cloud workspace, with no keys and no network.
- We design it ourselves. An existing elevator project from the internet is not a base for this one (the teacher's warning).

## 6. Documents and words

- Repo documents are in Hebrew, with correct right-to-left text. Code, names, JSON keys, comments and commit messages are in English.
- Simple Hebrew, short sentences, points instead of paragraphs. No long dashes in Hebrew text.
- Short: about 3,000 prose words for the five spec files together (tables and code not counted; the check fails above 3,300). Ex2's documents were judged "far too long".
- The statement of work is clear to a high-school pupil. Every requirement has a number, a priority and the test that proves it. Use cases are text, the happy case first.
- A decision log and an AI usage log are kept current. The AI usage log says plainly what the AI did, what the pair decided, and how each thing was checked.
- Always "elevator". Never "car": Ex4 is about cars.

## 7. Quality

- Every "it works" comes with a test result shown.
- Tests first for logic. The tests must find and locate a planted bug.
- A short test report on every commit. Old reports are kept.
- No hard-coding to pass a test. If a test or a task looks wrong, say so; do not work around it.
- The simplest code that does the job. No feature nobody asked for. Touch only what the task needs.
- The teacher grades "correct" and "simple enough". Maor must be able to explain every line he submits.
- The UI is separate from the logic.
- When code and documents disagree, the documents are fixed first: the spec is the source of truth.

## 8. Talking with Maor

- Very short lines, bullets and fill-in forms. Long or dense content goes into a file.
- Never shorten content to save tokens. Quality comes first.
- When he asks for an opinion: a clear pick, how sure, why, and what would change it. He decides.
- Plain words. A technical word is explained the first time it is used.
- On screens, a control must be clear and sit where the action is.

## 9. Amendment for the full build (Maor, 1 Dec 2026)

Maor's words on 1 Dec 2026: "do the whole project and come back to me when it all ready running in git hub and i can just open the repository download it run the fill via double click and it work". Asked what the assistant should do when a rule is unclear or a decision has to change, he chose: "Decide, log it, keep going".

For this build, and only for it:

- Milestones M1 to M5 are built without a separate approval for each one. Fresh reviewer agents check each step instead. Maor reviews at the end.
- When a rule turns out unclear, or a decision of the plan has to change, the assistant takes the simplest option that fits the plan, records it in `docs/DECISIONS.md` as "decided during the build, for Maor to confirm", and continues.
- He also said yes to: publishing the recorded demo page (a live link), and letting `Setup.bat` download a private Python into the project folder on a PC that has none.

What does not change: the assistant still stops and waits for him before anything that cannot be undone, anything with secrets, passwords or money, anything outside this repo, and any commit or push after a deadline. Every other rule of this file holds as written. No document may say that Maor read, approved or checked something unless a dated message of his says so.

