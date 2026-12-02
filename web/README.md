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

`sim/page.py` `make_page(recordings, comparison, run_info, out_path, recorded=False, tour=None)` reads these files and writes ONE file that loads nothing from anywhere: the style, the script, the fonts (as `data:` addresses) and the runs are inside it. Open that file in any browser; the address may add `?lang=en`, `?s=SCENARIO` (which race) and `?r=REQUEST` (select one request: its mark and its elevator light up in both panels, and "Why this elevator?" opens under its row once the request is made).

The runs are one JSON block, `<script type="application/json" id="data">`, format 1:

```json
{"format": 1, "recorded": null, "run_info": {"allocator": {"kind": "twin", "why": "..."}},
 "comparison": null, "tour": null, "texts": {"title": ["מעלית חכמה", "Smart elevator"]},
 "first": "office_morning",
 "scenarios": [{"name": "office_morning", "title": {"he": "...", "en": "..."}, "lobby": 0,
                "runs": {"nearest_elevator": {"format": 1, "...": "recording.json"},
                         "least_added_time": {"format": 1, "...": "recording.json"}}}]}
```

`recorded` is `{"date": "YYYY-MM-DD"}` for the recorded page; `run_info` is `out/run-info.json`, `comparison` is `out/comparison.json` (both may be `null`). `first` is the race the page opens on (office_morning, the scenario of look A, when the page holds it). `lobby` is resolved by the simulator's own rule (`generator.lobby_of`), so the page holds no rule of the building. Every `<`, `>` and `&` inside the block is written as a JSON escape, so a title with `</script>` cannot end it. `tour` (steps for the video) is carried for the video tool; the page itself does not play it.

The comparison does not change while the page plays, so `sim/page.py` writes its lines once into `<ul id="cmp">` (the building titles come from `scenarios/comparison_set.json`), and adds their texts to `texts`: `b_` + building, and `verdict_now`, the verdict sentence that names the best method.

## What the page shows

- One panel per method: the building's cross-section (any building: 2 to 6 elevators, 4 to 30 floors, floors below the lobby, elevators that skip floors, an elevator out of service crossed out). A floor is drawn at most 2.6 rem high, so a low building keeps flat elevator boxes and stands on the sheet with paper above its roof.
- Each elevator box: its doors (the cream lamp between two leaves), its riders as `9/13` (the count only from 5 elevators on, or when a floor is lower than 1.2 rem), and a load bar on a faint track at its bottom edge, under the text.
- The waiting passengers on their floor, one group per elevator they were given, in the order of the shafts (E1 nearest the shafts, the selected request's group first): the elevator's tag, at most 3 direction marks, then `+n`. When the groups do not fit the floor's row, the row shows compact chips (tag and count); when those do not fit either, the chips that fit and one `+n` chip for the passengers of the rest. Then the passengers left behind by a full elevator. No group is ever hidden without a trace.
- The live numbers, with a check mark beside the better of each pair; the leader's stamp and a quiet "behind by" on the other panel. A panel that takes the lead is named only once it leads by 1 s; until then the race shows as tied, so the stamp does not jump between the panels.
- The state word under each shaft (up, down, the door phases, idle, out of use) stays at least 0.5 s on screen; from x10 on, the three door phases are one word ("stop").
- One clock for both panels: play and pause, x1, x10, x100 (a race shorter than 2 minutes opens at x1), a scrubber that runs left to right in both languages and reaches the run's true end.
- The side column: the decision list (one row per request: its elevator in each method, outlined for the simple method and filled for ours, and its state in each run), "Why this elevator?" under the selected row (own time + time added to others = cost, as numbers that add up and as a bar), and the comparison.
- Hebrew first (right to left); English with the switch.
- On a phone the page shows the whole sheet, 1280 px wide, scaled to the screen (the viewport line); pinch to zoom.

Per frame the script only changes each elevator box's transform and its door variable `--o`, a few classes and texts; the waiting marks and the numbers are rebuilt only when a passenger's state changes. The landing's width and the floor height are measured once per race and after a resize.

## Cut for the code-line budget (1,300 lines of JavaScript and CSS)

The page does not play the tour; it has no stacked layout for narrow screens (a phone shows the desktop sheet scaled; a desktop window should be at least 1,100 px wide); no direction triangle on a moving box and no next-stop mark on the rope (the word under the shaft says up or down); no legend samples of an open or an idle box (the word under each shaft names them); no space key for play; the legend's sample box is fixed text.

## Names Node uses

`require("web/app.js")` returns `makeLeg, legAt, positionAt, prepare, passengerState, liveNumbers, leaderOf, holdLead, whyLines` and an empty `TEXTS` (fill it from `texts.json`), and starts nothing. `tests/web/pure.js` and `tests/web/browser.js` are the Node scripts of `tests/test_page.py`.

## Fonts (SIL Open Font License 1.1)

| Family | Files | Licence |
|---|---|---|
| IBM Plex Sans Hebrew, 400 and 600 | `ibm-plex-sans-hebrew-{hebrew,latin}-{400,600}-normal.woff2`, unchanged from `@fontsource/ibm-plex-sans-hebrew` 5.3.0 | `fonts/OFL-IBM-Plex-Sans-Hebrew.txt` |
| Playpen Sans Hebrew, 500 (the hand notes only) | `playpen-sans-hebrew-{hebrew,latin}-500-subset.woff2`: subsets of `@fontsource/playpen-sans-hebrew` 5.3.0 with the Hebrew letters, maqaf, geresh and gershayim, and a-z, 0-9, space and `. , - + % / : ( )`; layout features kern, mark, mkmk, ccmp, liga | `fonts/OFL-Playpen-Sans-Hebrew.txt` |

The subsets were made once with the npm package `subset-font` 2 (`subsetFont(buffer, text, {targetFormat: "woff2", keepFeatures: [...]})`), outside the repo. A hand note with another letter falls back to IBM Plex Sans Hebrew. The arrow between two floors is an SVG symbol (`#to`), not a glyph: the Plex latin subset has no U+2192.

## Checks

`python -m pytest tests/test_page.py` (the browser checks need Node with Playwright; they are marked slow). Code lines of JavaScript and CSS together: `python tools/line_budget.py` (budget 1,300).
