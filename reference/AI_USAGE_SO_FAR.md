# AI use before this repo existed

Facts for `docs/AI_USAGE.md`. M0 writes them there in Hebrew, in the same table shape as Ex2's log
(number, date, what we asked or decided, what the AI did, how it was checked), and keeps adding rows.

The AI is Claude (Anthropic). All of this happened on 1 Dec 2026, in one planning chat, before any project code was written.

| # | What we asked or decided | What the AI did | How it was checked |
|---|---|---|---|
| 1 | Maor asked for research before any spec: read the teacher's repo, the lectures, the class contract and classmates' repos | Read the Ex3 sheet, the Ex3 parts of the two lectures (transcripts), the class contract in full, and four classmates' Ex3 repos (ideas only). Looked for a deadline on the sheet, the teacher's repo and Moodle: none posted | A script validated the contract's example against its schema and re-derived its worked example (3.10 / 5.10 / 22.22). The contract file Maor had was compared with the class repo: identical |
| 2 | Maor's decisions: Python on the PC and C on the chip; documents in Hebrew; a real ESP32 board; one best allocation method; a GUI that stands out; a public repo on his account | Laid out the options with a recommendation for each, in a short decision sheet. Added the simple baseline method next to the best one, because the teacher asked to start simple and compare | Maor answered each item himself |
| 3 | Maor asked for a build plan first, with the Hebrew spec as its first step | Wrote the plan: decisions, the rules of the simulated world, interfaces, six milestones with a check for each | A second AI agent with no context reviewed the plan against the sheet and the contract and raised 14 points. Each point was checked against the sources before the plan changed; all 14 are settled in the plan |
| 4 | The rules of the plan had to be shown to work before building on them | Wrote a throwaway prototype of the rules (`reference/rules_prototype.py`) | The contract's example comes out exactly. The same input twice gives the same rows. The best method's average total time was lower than the baseline's in 16 of 16 test cells (by 28% to 53%). One rule was changed because of a measured result: what "the elevator has room" means |
| 5 | Maor approved the plan | Packed the plan, the rules files, the contract files and the reference checks into this starter package | Both reference scripts run from the repo root and reproduce their saved outputs. The contract files match their hashes |

## What is the AI's and what is ours

- The decisions in row 2 are Maor's.
- The wording of the plan, the rules of §6, the cost formula of the method and the prototype were written by the AI from the sheet, the lectures, the contract and Maor's decisions. Maor approved the plan.
- Ideas credited to classmates: the message envelope, the 80 kg passenger, the moment a left-behind passenger asks again, and counting that passenger's time from the first request (Raz Maliah and Shirel); replaying a recorded run in the GUI (also in Shlomi's project). No code was taken from anyone.
- Still to do before any defence: Maor answers questions about every module without looking (plan, M5).
