# web/: the race page

The page replays two recorded runs of the same requests side by side: Nearest elevator (the simple method) against Least added time (our method). It only draws what the recordings say; the one rule of the world it holds is the motion formula of `plans/BUILD_SPEC.md` section 3, in the same order of operations as `sim/motion.py`. Look A of `docs/looks/` ("the section drawing"); built in milestone M3 (PLAN D14, D29).

| File | What it is |
|---|---|
| `template.html` | The markup: header, legend, controls, and two `<template>` elements (a panel, a shaft) that the script copies per method and per elevator |
| `style.css` | The look; its fonts are named as `url("fonts/NAME.woff2")` |
| `app.js` | Plain JavaScript, no library, nothing to build |
| `texts.json` | Every text of the page, `{key: [Hebrew, English]}`: data, kept out of the code so the Hebrew can be read and corrected in one place |
| `fonts/` | The font files and their licence texts (below) |

## How the page is made

`sim/page.py` `make_page(recordings, comparison, run_info, out_path, recorded=False, tour=None)` reads these files and writes ONE file that loads nothing from anywhere: the style, the script, the fonts (as `data:` addresses) and the runs are inside it. Open that file in any browser; the address may add `?lang=en`, `?s=SCENARIO` (which race), `?r=REQUEST` (select one request: its mark and its elevator light up in both panels, and "Why this elevator?" opens under its row once the request is made) and `?tour=1` (play the tour, below).

The runs are one JSON block, `<script type="application/json" id="data">`, format 1:

```json
{"format": 1, "recorded": null, "run_info": {"allocator": {"kind": "twin", "why": "..."}},
 "comparison": null, "tour": null, "texts": {"title": ["מעלית חכמה", "Smart elevator"]},
 "first": "office_morning",
 "scenarios": [{"name": "office_morning", "title": {"he": "...", "en": "..."}, "lobby": 0,
                "runs": {"nearest_elevator": {"format": 1, "...": "recording.json"},
                         "least_added_time": {"format": 1, "...": "recording.json"}}}]}
```

`recorded` is `{"date": "YYYY-MM-DD"}` for the recorded page; `run_info` is `out/run-info.json`, `comparison` is `out/comparison.json` (both may be `null`). `first` is the race the page opens on (office_morning, the scenario of look A, when the page holds it). `lobby` is resolved by the simulator's own rule (`generator.lobby_of`), so the page holds no rule of the building. Every `<`, `>` and `&` inside the block is written as a JSON escape, so a title with `</script>` cannot end it.

`tour` is the script of the video (M5), `web/tour.json` when it is written, else `null`: a list of steps, each `{"at_s": seconds of real time from the start}` with any of `"scenario"`, `"speed"`, `"time_s"`, `"play"` (true or false), `"select"` (a request id, or null) and `"caption"` (`{"he": ..., "en": ...}`, or null). With `?tour=1` the page plays each step when its time has come, its parts in that order, and shows the caption in a line above the decision list; without it, or with no tour, that line is not there.

The comparison does not change while the page plays, so `sim/page.py` writes its lines once into `<ul id="cmp">` (the building titles come from `scenarios/comparison_set.json`), and adds their texts to `texts`: `b_` + building, and `verdict_now`, the verdict sentence that names the best method.

## What the page shows

- One panel per method: the building's cross-section (any building: 2 to 6 elevators, 4 to 30 floors, floors below the lobby, elevators that skip floors, an elevator out of service crossed out). A floor is drawn at most 2.6 rem high, so a low building keeps flat elevator boxes and stands on the sheet with paper above its roof.
- Each elevator box: its doors (the cream lamp between two leaves), its riders as `9/13` (the count only when its shaft is narrower than 3.9 rem or a floor lower than 1.2 rem), and a load bar on a faint track at its bottom edge, under the text. In a flight a small arrow on its leading edge shows the direction, and a diamond on its rope marks the next stop, the floor where the flight ends.
- The legend: a waiting group, a passenger left behind, the race's own first elevator as a sample box (70% full, built as a box is, so it mirrors with the page), the doors open, an idle box, the next-stop mark, a floor the elevator skips.
- The waiting passengers on their floor, one group per elevator they were given, in the order of the shafts (E1 nearest the shafts, the selected request's group first): the elevator's tag, at most 3 direction marks, then `+n`. When the groups do not fit the floor's row, the row shows compact chips (tag and count); when those do not fit either, the chips that fit and one `+n` chip for the passengers of the rest. Then the passengers left behind by a full elevator. No group is ever hidden without a trace. The landing is never narrower than 5.5 rem, so it always holds a chip: the shafts give way first (from 4.2 rem down to 2.8 rem; from 5 elevators on, from 2.8 rem down to 1.9 rem).
- The live numbers, with a check mark beside the better of each pair; the leader's stamp and a quiet "behind by" on the other panel. The leader is found from the two mean total times as shown (one decimal), so "ahead by" is always the difference of the two numbers beside it, and "tied" stands only for two equal numbers (neither then has the check mark). It is "too early" until each run has 5 passengers arrived, but never once everyone arrived or the race is over. A panel that takes the lead is named only once it leads by 1 s; until then the race shows as "close", so the stamp does not jump between the panels. A jump of the clock forgets the leader shown, so a scrubbed moment always shows the same stamps; the end shows the final result as it is.
- The state word under each shaft (up, down, the door phases, idle, out of use) stays at least 0.5 s on screen; from x10 on, the three door phases are one word ("stop"). A shaft narrower than 2.5 rem has no room for it: the box's look tells the state.
- One clock for both panels: play and pause (also the space key), x1, x10, x100 (a race shorter than 2 minutes opens at x1), a scrubber that runs left to right in both languages and reaches the run's true end.
- The side column: the decision list (one row per request: its elevator in each method, outlined for the simple method and filled for ours, and its state in each run), "Why this elevator?" under the selected row (own time + time added to others = cost, as numbers that add up and as a bar), and the comparison.
- Hebrew first (right to left); English with the switch. In Hebrew no tooltip holds an English word.
- From 1,100 px wide the panels stand side by side in a sheet as high as the window. Under 1,280 px, where the type stops shrinking, the stamp takes the place of the method's subtitle in the panel's head (the bubble still says which method), so a 30-floor building keeps rows a waiting group fits in. Under 1,100 px, a phone: the controls come first, then the panels one under the other, then the side column, and the page scrolls down.

Per frame the script only changes each elevator box's transform (and its arrow's) and its door variable `--o`, a few classes and texts; the waiting marks and the numbers are rebuilt only when a passenger's state changes. The landing's width, the floor height and the shaft width are measured once per race, after a resize and after a language switch.

## Names Node uses

`require("web/app.js")` returns `makeLeg, legAt, positionAt, prepare, passengerState, liveNumbers, shownNumbers, leaderOf, holdLead, stampText, checksOf, whyLines` and an empty `TEXTS` (fill it from `texts.json`), and starts nothing. `tests/web/pure.js` and `tests/web/browser.js` are the Node scripts of `tests/test_page.py`.

## Fonts (SIL Open Font License 1.1)

| Family | Files | Licence |
|---|---|---|
| IBM Plex Sans Hebrew, 400 and 600 | `ibm-plex-sans-hebrew-{hebrew,latin}-{400,600}-normal.woff2`, unchanged from `@fontsource/ibm-plex-sans-hebrew` 5.3.0 | `fonts/OFL-IBM-Plex-Sans-Hebrew.txt` |
| Playpen Sans Hebrew, 500 (the hand notes only) | `playpen-sans-hebrew-{hebrew,latin}-500-subset.woff2`: subsets of `@fontsource/playpen-sans-hebrew` 5.3.0 with the Hebrew letters, maqaf, geresh and gershayim, and a-z, 0-9, space and `. , - + % / : ( )`; layout features kern, mark, mkmk, ccmp, liga | `fonts/OFL-Playpen-Sans-Hebrew.txt` |

The subsets were made once with the npm package `subset-font` 2 (`subsetFont(buffer, text, {targetFormat: "woff2", keepFeatures: [...]})`), outside the repo. A hand note with another letter falls back to IBM Plex Sans Hebrew. The arrow between two floors is an SVG symbol (`#to`), not a glyph: the Plex latin subset has no U+2192.

## Checks

`python -m pytest tests/test_page.py` (the browser checks need Node with Playwright; they are marked slow; they look at the page at 1280x720, 1100x700, 1440x900 and on a 390x844 phone). Code lines of JavaScript and CSS together: `python tools/line_budget.py` (budget 1,700, D55).
