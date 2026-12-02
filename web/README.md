# web/: the race page

The page replays two recorded runs of the same requests side by side: Nearest elevator (the simple method) against Least added time (our method). It only draws what the recordings say; the one rule of the world it holds is the motion formula of `plans/BUILD_SPEC.md` section 3, in the same order of operations as `sim/motion.py`. Look A of `docs/looks/` ("the section drawing"); built in milestone M3 (PLAN D14, D29).

| File | What it is |
|---|---|
| `template.html` | The markup: header, legend, controls, and two `<template>` elements (a panel, a shaft) that the script copies per method and per elevator |
| `style.css` | The look; its fonts are named as `url("fonts/NAME.woff2")` |
| `app.js` | Plain JavaScript, no library, nothing to build. The texts of both languages are in `TEXTS` |
| `fonts/` | The font files and their licence texts (below) |

## How the page is made

`sim/page.py` `make_page(recordings, comparison, run_info, out_path, recorded=False)` reads these files and writes ONE file that loads nothing from anywhere: the style, the script, the fonts (as `data:` addresses) and the runs are inside it. Open that file in any browser; the address may add `?lang=en`, `?s=SCENARIO` (which race) and `?r=REQUEST` (highlight one request and its elevator in both panels).

The runs are one JSON block, `<script type="application/json" id="data">`, format 1:

```json
{"format": 1, "recorded": null, "run_info": {"allocator": {"kind": "twin", "why": "..."}},
 "comparison": null,
 "scenarios": [{"name": "office_morning", "title": {"he": "...", "en": "..."},
                "runs": {"nearest_elevator": {"format": 1, "...": "recording.json"},
                         "least_added_time": {"format": 1, "...": "recording.json"}}}]}
```

`recorded` is `{"date": "YYYY-MM-DD"}` for the recorded page; `run_info` is `out/run-info.json`, `comparison` is `out/comparison.json` (both may be `null`). Every `<`, `>` and `&` inside the block is written as a JSON escape, so a title with `</script>` cannot end it.

## What the page shows

- One panel per method: the building's cross-section (any building: 2 to 6 elevators, 4 to 30 floors, floors below the lobby, elevators that skip floors), the elevators moving by the formula, the doors, the riders (`9/13` up to 4 elevators, the count and a load bar from 5), the waiting passengers on their floor with the elevator they were given (at most 3 marks per group, then `+n`), the passengers left behind by a full elevator, and the live numbers with a check mark beside the better of each pair.
- One clock for both panels: play and pause (space), x1, x10, x100, a scrubber that runs left to right in both languages.
- Hebrew first (right to left); English with the switch.

Per frame the script only changes each elevator box's transform and its door variable `--o`, a few classes and texts; the waiting marks and the numbers are rebuilt only when a passenger's state changes.

## Names Node uses

`require("web/app.js")` returns `makeLeg, legAt, positionAt, prepare, passengerState, liveNumbers, leaderOf` and starts nothing. `tests/web/pure.js` and `tests/web/browser.js` are the Node scripts of `tests/test_page.py`.

## Fonts (SIL Open Font License 1.1)

| Family | Files | Licence |
|---|---|---|
| IBM Plex Sans Hebrew, 400 and 600 | `ibm-plex-sans-hebrew-{hebrew,latin}-{400,600}-normal.woff2`, unchanged from `@fontsource/ibm-plex-sans-hebrew` 5.3.0 | `fonts/OFL-IBM-Plex-Sans-Hebrew.txt` |
| Playpen Sans Hebrew, 500 (the hand notes only) | `playpen-sans-hebrew-{hebrew,latin}-500-subset.woff2`: subsets of `@fontsource/playpen-sans-hebrew` 5.3.0 with the Hebrew letters, maqaf, geresh and gershayim, and a-z, 0-9, space and `. , - + % / : ( )`; layout features kern, mark, mkmk, ccmp, liga | `fonts/OFL-Playpen-Sans-Hebrew.txt` |

The subsets were made once with the npm package `subset-font` 2 (`subsetFont(buffer, text, {targetFormat: "woff2", keepFeatures: [...]})`), outside the repo. A hand note with another letter falls back to IBM Plex Sans Hebrew.

## Checks

`python -m pytest tests/test_page.py` (the browser checks need Node with Playwright; they are marked slow). Code lines of JavaScript and CSS together: `python tools/line_budget.py` (budget 1,300).
