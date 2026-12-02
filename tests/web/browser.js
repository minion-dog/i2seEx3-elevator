/* Opens the race page in headless Chromium (Playwright) and reports what it shows; used by
   tests/test_page.py (TC-WEB-11 to TC-WEB-14, TC-WEB-21 to TC-WEB-26, TC-WEB-31 to TC-WEB-34). Every
   check reads what a person would see: texts, pressed buttons, the clock, the scrubber, the decision
   list, the waiting marks, the elevator boxes and their marks, element boxes. It prints one JSON object.

   Run: node tests/web/browser.js ASK.json, where ASK.json is
     {"page": PATH, "bare": PATH, "decisions": [SCENARIO, ...], "why": {"scenario", "ids", "none"},
      "landing": [SCENARIO, ...], "tour": [Hebrew caption, ...], "rescrub": {"scenario", "times"},
      "shots": DIR}
   The page holds the races web_tower6, web_small4, perf_20x6, quad_20x4, big_30x6 and check_7_floors,
   a comparison table and a tour; the bare page only the first two races (both made by
   tests/test_page.py).
   With {"stills": true, "page": PATH, "query": "?s=...&r=...", "at_s": SECONDS, "shots": DIR} it only
   makes the two stills page-he.jpg and page-en.jpg (1440x900 at scale 2, JPEG quality 88). */
"use strict";

const fs = require("fs");
const path = require("path");
const { pathToFileURL } = require("url");
const { chromium } = require("playwright");

const VIEW = { width: 1280, height: 720 };  // the size the page must read well at (panel must-fix)
const WIDE = { width: 1440, height: 900 };  // the size of the stills
const NARROW = { width: 1100, height: 700 };  // the narrowest window that shows the panels side by side (web/README.md)
const PHONE = { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 3 };  // a phone held upright
const TOUR_WAIT_MS = 10000;                 // the longest a caption of the tour may take to show, ms
const TOUR_REST_MS = 300;                   // real time after the last caption, so its step is drawn, ms
const PERF_MS = 10000;                      // real time of the frame-time check, ms
const X1_MS = 2000;                         // real time of the x1 check, ms
const X100_MS = 1000;                       // real time of the x100 check, ms
const PAUSE_MS = 600;                       // real time the clock must stand still when paused, ms
const CHURN_MS = 3000;                      // real time the state words are watched, ms
const CHURN_FROM_S = 60;                    // where the word check starts playing, seconds of the run
const SCRUB_TO_S = 300;                     // where the scrubber check jumps to, seconds
const STATES = { "השהה": "playing", "נגן": "paused", pause: "playing", play: "paused" };  // play button
const STILL_SCALE = 2;                      // device pixels per CSS pixel of a still
const STILL_QUALITY = 88;                   // JPEG quality of a still
const LANDING_SAMPLES = 20;                 // times of each race at which the waiting marks are read
const HIDDEN_SAMPLES = 8;                   // times of each race at which hidden groups are looked for (other sizes)
const LAYOUTS = [  // the races and times of the layout check: a crowd, a left-behind passenger, 30 floors, 4 elevators
  ["?s=web_tower6&r=R30", 163.5], ["?s=check_7_floors&r=R3", 120], ["?s=big_30x6&r=R30", 120],
  ["?s=quad_20x4&r=R30", 120],
];
const BOXES = [  // the texts and controls that must not overlap or leave the screen
  ".head h1", ".pickbox", "#alloc", "#rec", ".lang", ".ph > *", ".sh > .bub", ".st", ".lvl > span",
  ".dim span", ".nums li", ".key > span", "#play", ".speeds", ".scrub", ".clock", ".side .cap > *",
  ".dh > span", ".dr > span", "#list .end", "#why-list li > *", "#why .q", "#cmp li > *", "#verdict",
  ".ruler span", ".grp",
].join(", ");
const WHOLE = ".st, .el, .tag, .nums li, .lvl > span, .dr > span, #cmp li > span";  // never cut (a cell, not its inline words)
const ID = /^[A-Z][A-Za-z]?\d+(~\d+)?$/;    // an elevator or request id: the only Latin word Hebrew may show
const GLYPH_PX = 2;                         // a glyph's box may stand this far over a line of line-height 1

/** Times every animation frame of the page: put in before the page's own script runs. */
function timeFrames() {
  const original = window.requestAnimationFrame.bind(window);
  window.__frames = { n: 0, work: 0, gaps: 0, worst: 0, last: 0 };
  window.requestAnimationFrame = (callback) => original((now) => {
    const stats = window.__frames;
    const start = performance.now();
    callback(now);
    stats.work += performance.now() - start;
    if (stats.last > 0) {
      stats.gaps += now - stats.last;
      stats.worst = Math.max(stats.worst, now - stats.last);
    }
    stats.last = now;
    stats.n += 1;
  });
}

/** Returns what the top of the page and the race show now. page: the Playwright page. */
async function look(page) {
  return page.evaluate(() => {
    let smallest = 1000;
    for (const el of document.querySelectorAll("body *")) {
      const own = [...el.childNodes].some((node) => node.nodeType === 3 && node.textContent.trim() !== "");
      if (own && el.getClientRects().length > 0) {
        smallest = Math.min(smallest, parseFloat(getComputedStyle(el).fontSize));
      }
    }
    return {
      lang: document.documentElement.lang,
      dir: document.documentElement.dir,
      h1: document.querySelector("h1").textContent,
      pick: document.getElementById("pick").value,
      panels: document.querySelectorAll(".pan").length,
      shafts: document.querySelectorAll(".sh").length,
      levels: document.querySelectorAll(".lvl > span").length,
      floors_label: document.querySelector(".dim span").textContent.replace(/[⁦-⁩]/g, ""),
      methods: [...document.querySelectorAll(".mname")].map((h) => h.textContent),
      allocator: document.getElementById("alloc").textContent,
      rec: document.getElementById("rec").textContent,
      speed: document.querySelector('.speeds [aria-pressed="true"]').value,
      key: document.getElementById("elkey").textContent,
      cap_hidden: document.getElementById("cap").hidden,
      min_font_px: smallest,
    };
  });
}

/** Returns the play button's state as "playing" or "paused". page: the Playwright page. */
async function playState(page) {
  return STATES[await page.getAttribute("#play", "aria-label")];
}

/** Pauses the page when it plays: a set-up step, not a check, so it clicks the button from inside the
 *  page, which works even where the layout under test hides it. page: the Playwright page. */
async function pause(page) {
  if ((await playState(page)) === "playing") {
    await page.$eval("#play", (button) => button.click());
  }
}

/** Returns the scrubber's position, seconds. page: the Playwright page. */
async function scrubbed(page) {
  return Number(await page.inputValue("#scrub"));
}

/** Waits until the page has drawn twice (one frame takes the change, the next shows it). */
async function drawn(page) {
  await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
}

/** Drags the scrubber to a time, as a person's drag ends (the value changes, then "input" fires), and
 *  waits until it is drawn. page: the Playwright page. seconds: where to. */
async function jumpTo(page, seconds) {
  await page.evaluate((value) => {
    const range = document.getElementById("scrub");
    range.value = String(value);
    range.dispatchEvent(new Event("input", { bubbles: true }));
  }, seconds);
  await drawn(page);
}

/** Returns the "arrived" number and the total of both panels. page: the Playwright page. */
async function arrived(page) {
  return page.evaluate(() => [...document.querySelectorAll(".pan")].map((pan) => [
    pan.querySelector('[data-v="arrived"] .val').textContent,
    pan.querySelector(".of").textContent.replace("/", "").trim(),
  ]));
}

/** Checks the picker, the language switch and the address options. page, url: the open page. */
async function pickerAndLanguage(page, url, context, report) {
  report.picker = { options: await page.$$eval("#pick option", (all) => all.map((o) => o.textContent)) };
  for (const [key, name] of [["small", "web_small4"], ["big", "big_30x6"]]) {
    await page.selectOption("#pick", name);
    const seen = await look(page);
    report.picker[key] = { floors_label: seen.floors_label, shafts: seen.shafts, levels: seen.levels, speed: seen.speed, key: seen.key };
  }
  await page.selectOption("#pick", "web_tower6");
  await page.click('.lang button[value="en"]');
  report.english = await look(page);
  await page.click('.lang button[value="he"]');
  report.back = await look(page);
  const other = await context.newPage();
  await other.goto(url + "?lang=en");
  report.query_en = await look(other);
  await other.close();
}

/** Checks play, pause, the speeds and the scrubber on the 300-passenger race. page: the page. */
async function controls(page, report) {
  const out = {};
  await page.selectOption("#pick", "perf_20x6");
  await pause(page);
  await jumpTo(page, 0);
  await page.click('.speeds button[value="1"]');
  await page.click("#play");
  let before = await scrubbed(page);
  await page.waitForTimeout(X1_MS);
  out.x1_per_s = ((await scrubbed(page)) - before) * 1000 / X1_MS;
  await page.click('.speeds button[value="100"]');
  before = await scrubbed(page);
  await page.waitForTimeout(X100_MS);
  out.x100_per_s = ((await scrubbed(page)) - before) * 1000 / X100_MS;
  out.pressed = {};
  for (const speed of ["1", "10", "100"]) {
    out.pressed["x" + speed] = await page.getAttribute('.speeds button[value="' + speed + '"]', "aria-pressed");
  }
  await page.click("#play");
  before = await scrubbed(page);
  await page.waitForTimeout(PAUSE_MS);
  out.paused_moved = (await scrubbed(page)) - before;
  out.space = [];
  await page.evaluate(() => document.activeElement.blur());  // a focused button would take the space as a click
  await page.keyboard.press("Space");
  out.space.push(await playState(page));
  await page.keyboard.press("Space");
  out.space.push(await playState(page));
  await jumpTo(page, SCRUB_TO_S);
  out.scrub_clock = await page.textContent("#now");
  out.scrub_want = "05:00";
  out.scrub_arrived = (await arrived(page)).map((pair) => pair[0]);
  await page.evaluate(() => {
    const range = document.getElementById("scrub");
    range.value = range.max;
    range.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await drawn(page);
  const end = await arrived(page);
  out.end_arrived = end.map((pair) => pair[0]);
  out.end_want = end.map((pair) => pair[1]);
  out.end_clock = await scrubbed(page);
  out.end_max = Number(await page.getAttribute("#scrub", "max"));
  out.end_words = await page.$$eval(".st", (all) => all.map((st) => st.textContent));
  out.end_stamps = await page.$$eval(".stamp", (all) => all.map((stamp) => stamp.textContent));
  report.controls = out;
}

/** Checks that ?r=REQUEST highlights the request's mark and its elevator in both panels. */
async function selected(context, url, report) {
  const page = await context.newPage();
  await page.goto(url + "?s=web_tower6&r=R1");
  await pause(page);
  const askedAt = await page.evaluate(() => {
    const data = JSON.parse(document.getElementById("data").textContent);
    return data.scenarios[0].runs.nearest_elevator.passengers[0].t_req;
  });
  await jumpTo(page, askedAt + 0.1);
  report.selected = {
    marks: await page.$$eval(".pan", (all) => all.map((pan) => pan.querySelectorAll(".p.sel").length)),
    shafts: await page.$$eval(".pan", (all) => all.map((pan) => pan.querySelectorAll(".sh.sel").length)),
  };
  await page.close();
}

/** Returns the rows of the decision list as shown: [id, [elevator of each method, or null]]. */
async function listRows(page) {
  return page.$$eval("#list .dr", (rows) => rows.map((row) => [
    row.dataset.id,
    [...row.querySelectorAll(".m")].map((cell) => (cell.querySelector(".tag") || { textContent: null }).textContent),
  ]));
}

/** Plays each named race through, stopping just after every request, and notes every row the decision
 *  list shows; then the list's length and its last line at the end of the 300-passenger race. */
async function decisions(page, ask, report) {
  report.decisions = {};
  for (const name of ask.decisions) {
    await page.selectOption("#pick", name);
    await pause(page);
    const times = await page.evaluate((wanted) => {
      const data = JSON.parse(document.getElementById("data").textContent);
      const runs = Object.values(data.scenarios.find((item) => item.name === wanted).runs);
      const all = runs.flatMap((run) => run.passengers.map((p) => Math.ceil(p.t_req * 10) / 10 + 0.1));
      return [...new Set(all)].sort((a, b) => a - b);
    }, name);
    const seen = [];
    for (const t of times) {
      await jumpTo(page, t);
      seen.push(...(await listRows(page)));
    }
    report.decisions[name] = seen;
  }
  await page.selectOption("#pick", "perf_20x6");
  await pause(page);
  await jumpTo(page, Number(await page.getAttribute("#scrub", "max")));
  report.list_cap = {
    rows: await page.$$eval("#list .dr", (rows) => rows.length),
    more: await page.textContent("#list .end"),
  };
}

/** Reads "Why this elevator?" as shown: its title, its lines, the row just above it, and whether it shows
 *  inside the list's box. page: the page. */
async function readWhy(page) {
  return page.evaluate(() => {
    const why = document.getElementById("why");
    const box = why.getBoundingClientRect();
    const list = document.getElementById("list").getBoundingClientRect();
    const above = why.previousElementSibling;
    return {
      title: why.querySelector(".cap").textContent,
      lines: [...why.querySelectorAll("#why-list li")].map((li) => ({
        id: (li.querySelector("b") || { textContent: null }).textContent,
        text: li.textContent,
        formula: (li.querySelector(".f") || { textContent: null }).textContent,
        chosen: li.classList.contains("on"),
      })),
      under: above === null ? null : above.dataset.id || null,
      in_view: !why.hidden && box.top >= list.top - 1 && box.bottom <= list.bottom + 1,
    };
  });
}

/** Clicks rows of the decision list and reads "Why this elevator?" for each; then for a race whose
 *  runs kept no explanation; then whether it waits, hidden, until its request is made (?r= early). */
async function whys(context, page, url, ask, report) {
  report.why = { rows: {} };
  await page.selectOption("#pick", ask.why.scenario);
  await pause(page);
  await jumpTo(page, Number(await page.getAttribute("#scrub", "max")));
  for (const id of ask.why.ids) {
    await page.click('#list .dr[data-id="' + id + '"]');
    await drawn(page);
    report.why.rows[id] = await readWhy(page);
  }
  await page.selectOption("#pick", ask.why.none);
  await pause(page);
  await jumpTo(page, Number(await page.getAttribute("#scrub", "max")));
  await page.click('#list .dr:not([data-id*="~"])');
  await drawn(page);
  report.why.none = await page.textContent("#why-list li");
  await page.click("#why-x");
  await drawn(page);
  report.why.closed = await page.$eval("#why", (box) => box.hidden);
  const early = await context.newPage();
  await early.goto(url + "?s=" + ask.why.scenario + "&r=R10");
  await pause(early);
  await jumpTo(early, 1);
  report.why.early_hidden = await early.$eval("#why", (box) => box.hidden);
  await jumpTo(early, Number(await early.getAttribute("#scrub", "max")));
  report.why.late = await readWhy(early);
  await early.close();
}

/** Reads the comparison as shown, on the page and on the bare page (no table). */
async function comparison(page, context, ask, report) {
  report.cmp = await page.evaluate(() => ({
    rows: [...document.querySelectorAll("#cmp li[data-row]")].map((li) => ({
      label: li.children[0].textContent,
      cells: [...li.children].slice(1, -1).map((cell) => cell.querySelector("b").textContent.trim()),
      checks: [...li.children].slice(1, -1).map((cell) => cell.querySelector(".ok") !== null),
      gain: li.lastElementChild.textContent,
    })),
    buildings: [...document.querySelectorAll("#cmp li:not([data-row]) > span:first-child")].map((span) => span.textContent.replace(/[⁦-⁩]/g, "")),
    verdict: document.getElementById("verdict").textContent.replace(/[⁦-⁩]/g, ""),
  }));
  const bare = await context.newPage();
  await bare.goto(pathToFileURL(ask.bare).href + "?tour=1");
  report.cmp_bare = { verdict: await bare.textContent("#verdict"), lines: await bare.$$eval("#cmp li", (all) => all.length) };
  report.bare_allocator = await bare.textContent("#alloc");
  report.tour_bare = { cap_hidden: await bare.$eval("#cap", (cap) => cap.hidden) };
  await bare.close();
}

/** Opens the page with ?tour=1 and notes each caption of the tour as it shows (it stops at the first
 *  that does not show in time, so a broken tour fails its own test only), then what the steps did. */
async function tour(context, url, ask, report) {
  const page = await context.newPage();
  await page.goto(url + "?tour=1");
  const captions = [];
  for (const caption of ask.tour) {
    const shown = await page.waitForFunction((text) => document.getElementById("cap").textContent === text, caption, { timeout: TOUR_WAIT_MS }).then(() => true, () => false);
    if (!shown) {
      break;
    }
    captions.push(await page.textContent("#cap"));
  }
  await page.waitForTimeout(TOUR_REST_MS);
  report.tour = {
    captions: captions,
    pick: await page.inputValue("#pick"),
    pressed: await page.$eval('.speeds [aria-pressed="true"]', (button) => button.value),
    row: await page.$$eval("#list .dr.on", (rows) => (rows.length > 0 ? rows[0].dataset.id : null)),
    why_open: await page.$eval("#why", (box) => !box.hidden),
    play: await playState(page),
    time_s: await scrubbed(page),
  };
  await page.close();
}

/** Returns what reads wrong in one language: in English a visible text with a Hebrew letter (but the
 *  language switch); in Hebrew a run of digits or Latin letters inside a Hebrew text that is not kept
 *  left to right, and any Latin word that is not an id; and how many texts were read. page: the page. */
async function bidiOffenders(page, english) {
  return page.evaluate(([isEnglish, idSource]) => {
    const id = new RegExp(idSource);
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const out = { bad: [], checked: 0 };
    for (let node = walker.nextNode(); node !== null; node = walker.nextNode()) {
      const text = node.textContent;
      const shown = node.parentElement.getClientRects().length > 0 && text.trim() !== "";
      if (!shown || node.parentElement.closest(".lang, script") !== null) {
        continue;
      }
      out.checked += 1;
      const hebrew = /[֐-׿]/.test(text);
      const loose = text.replace(/⁦[^⁩]*⁩/g, "");
      const latin = !isEnglish && /[A-Za-z]{2}/.test(text) && !id.test(text.trim());
      if ((isEnglish && hebrew) || (!isEnglish && hebrew && /[0-9]|[A-Za-z]{2}/.test(loose)) || latin) {
        out.bad.push(text);
      }
    }
    return out;
  }, [english, ID.source]);
}

/** Returns the tooltips (title attributes) of the page that hold a Latin word that is not an id, and
 *  whether the legend's sample elevator and a real elevator box both put the id on the side where the
 *  page's reading starts (right in Hebrew, left in English), as [sample, box]. page: the page. */
async function titlesAndMirror(page) {
  return page.evaluate((idSource) => {
    const id = new RegExp(idSource);
    const titles = [...document.querySelectorAll("[title]")].map((el) => el.title);
    const latin = titles.filter((title) => /[A-Za-z]{2}/.test(title) && !id.test(title.trim()));
    const rtl = document.documentElement.dir === "rtl";
    const idFirst = (idEl, countEl) => {
      const a = idEl.getBoundingClientRect();
      const b = countEl.getBoundingClientRect();
      return rtl ? a.left > b.left : a.left < b.left;
    };
    const key = document.getElementById("elkey");
    const box = [...document.querySelectorAll(".el")].find((el) => el.querySelector(".eid").getClientRects().length > 0);
    let mirror = null;  // a race of 5 or more elevators shows no id in its boxes
    if (box !== undefined) {
      mirror = [idFirst(key.children[0], key.children[1]), idFirst(box.querySelector(".eid"), box.querySelector(".cnt"))];
    }
    return { latin: rtl ? latin : [], mirror: mirror };
  }, ID.source);
}

/** Checks the two languages, with a passenger left behind in the list: offenders of each, the direction
 *  of a retry id in the decision list, the tooltips of the Hebrew page and the legend's sample box. */
async function languages(page, report) {
  await page.selectOption("#pick", "web_tower6");
  await pause(page);
  report.bidi = { he: [], en: [], checked: 0, titles: [] };
  for (const at of [LAYOUTS[0][1], Number(await page.getAttribute("#scrub", "max"))]) {
    await jumpTo(page, at);
    const hebrew = await bidiOffenders(page, false);
    const hebrewLooks = await titlesAndMirror(page);
    await page.click('.lang button[value="en"]');
    await drawn(page);
    const english = await bidiOffenders(page, true);
    const englishLooks = await titlesAndMirror(page);
    await page.click('.lang button[value="he"]');
    await drawn(page);
    report.bidi.titles.push(...hebrewLooks.latin);
    report.bidi.he.push(...hebrew.bad);
    report.bidi.en.push(...english.bad);
    report.bidi.checked += hebrew.checked;
  }
  const retry = await page.$eval('#list .dr[data-id*="~"] > span', (span) => {
    const style = getComputedStyle(span);
    return [span.textContent, style.direction, style.unicodeBidi];
  });
  Object.assign(report.bidi, { retry_id: retry[0], id_style: retry.slice(1) });
  await page.selectOption("#pick", "check_7_floors");
  await drawn(page);
  report.mirror = { he: (await titlesAndMirror(page)).mirror };
  await page.click('.lang button[value="en"]');
  await drawn(page);
  report.mirror.en = (await titlesAndMirror(page)).mirror;
  await page.click('.lang button[value="he"]');
  await drawn(page);
}

/** Returns what overlaps, leaves the screen or is cut (sideways or up and down), on a page as it is now;
 *  rows of the decision list count only where they show inside the list's box. page: the page.
 *  size: the layout viewport. stacked: the page is the phone's stacked layout, which scrolls down, so
 *  only leaving the screen sideways counts. */
async function boxes(page, size, stacked) {
  return page.evaluate(([boxSelector, wholeSelector, view, glyph, tall]) => {
    const list = document.getElementById("list").getBoundingClientRect();
    const found = [];
    for (const el of document.querySelectorAll(boxSelector)) {
      let r = el.getBoundingClientRect();
      if (el.closest("#list") !== null) {
        const top = Math.max(r.top, list.top);
        const bottom = Math.min(r.bottom, list.bottom);
        r = { left: r.left, right: r.right, top: top, bottom: bottom };
      }
      if (r.right - r.left > 0.5 && r.bottom - r.top > 0.5 && el.getClientRects().length > 0) {
        found.push({ el: el, r: r, name: el.className || el.id || el.tagName });
      }
    }
    const out = { overlaps: [], outside: [], cut: [], checked: found.length };
    found.forEach((a, i) => {
      const r = a.r;
      const below = !tall && (r.top < -0.5 || r.bottom > view.height + 0.5);
      if (r.left < -0.5 || r.right > view.width + 0.5 || below) {
        out.outside.push([a.name, a.el.textContent.slice(0, 40), [r.left, r.top, r.right, r.bottom]]);
      }
      for (const b of found.slice(i + 1)) {
        const wide = Math.min(r.right, b.r.right) - Math.max(r.left, b.r.left);
        const high = Math.min(r.bottom, b.r.bottom) - Math.max(r.top, b.r.top);
        if (wide > 1 && high > 1 && !a.el.contains(b.el) && !b.el.contains(a.el)) {
          out.overlaps.push([a.name, a.el.textContent.slice(0, 30), b.name, b.el.textContent.slice(0, 30)]);
        }
      }
    });
    for (const el of document.querySelectorAll(wholeSelector)) {
      const wide = el.scrollWidth > el.clientWidth;  // an ellipsis shows from 1 px over
      const high = el.scrollHeight > el.clientHeight + glyph;
      if (el.getClientRects().length > 0 && (wide || high)) {
        out.cut.push([el.className, el.textContent.slice(0, 40), el.scrollWidth, el.clientWidth, el.scrollHeight, el.clientHeight]);
      }
    }
    out.scroll_w = document.documentElement.scrollWidth;
    out.scroll_h = document.documentElement.scrollHeight;
    out.left_rows = [...document.querySelectorAll(".dr .q")].filter((q) => q.textContent === TEXTS.p_left[0]).length;
    return out;
  }, [BOXES, WHOLE, size, GLYPH_PX, stacked]);
}

/** Opens the page in a context (a size, a phone) in a language, in the races of LAYOUTS with a request
 *  selected, and merges what boxes() finds. stacked: the phone's layout, which scrolls down. */
async function layout(browser, url, options, english, stacked) {
  const context = await browser.newContext(options);
  const page = await context.newPage();
  const merged = { overlaps: [], outside: [], cut: [], checked: 0, scroll_w: 0, scroll_h: 0, left_rows: 0 };
  for (const [query, at] of LAYOUTS) {
    await page.goto(url + query + (english ? "&lang=en" : ""));
    await pause(page);
    await jumpTo(page, at);
    const size = await page.evaluate(() => ({ width: window.innerWidth, height: window.innerHeight }));
    const seen = await boxes(page, size, stacked);
    for (const key of ["overlaps", "outside", "cut"]) {
      merged[key].push(...seen[key]);
    }
    merged.checked += seen.checked;
    merged.scroll_w = Math.max(merged.scroll_w, seen.scroll_w - size.width);
    if (!stacked) {
      merged.scroll_h = Math.max(merged.scroll_h, seen.scroll_h - size.height);
    }
    merged.left_rows = Math.max(merged.left_rows, seen.left_rows);
  }
  await context.close();
  return merged;
}

/** Returns, for each panel, what its landing shows (per floor the groups as [elevator, passengers], the
 *  passengers of the "+n" chip, the passengers left behind), each elevator's rider count, how many
 *  groups lie outside their floor's row (out of sight), and per elevator its box's classes, the way its
 *  direction arrow points and the floor whose row holds its next-stop mark (null when none shows).
 *  Runs inside the page. */
function readLanding() {
  const countOf = (grp) => {
    const tally = grp.querySelector(".tally");
    if (tally !== null) {
      return Number(tally.textContent);
    }
    const more = grp.querySelector(".more");
    return grp.querySelectorAll(".p").length + (more === null ? 0 : Number(more.textContent.replace("+", "")));
  };
  return [...document.querySelectorAll(".pan")].map((pan) => {
    const floors = {};
    let hidden = 0;
    for (const row of pan.querySelectorAll(".row")) {
      const box = row.getBoundingClientRect();
      const seen = { groups: [], rest: 0, left: 0 };
      for (const grp of row.children) {
        const r = grp.getBoundingClientRect();
        if (r.left < box.left - 0.5 || r.right > box.right + 0.5 || r.top < box.top - 0.5 || r.bottom > box.bottom + 0.5) {
          hidden += 1;
        }
        if (grp.classList.contains("lb")) {
          seen.left = countOf(grp);
        } else if (grp.classList.contains("rest")) {
          seen.rest = Number(grp.textContent.replace("+", ""));
        } else {
          seen.groups.push([grp.querySelector(".tag").textContent, countOf(grp)]);
        }
      }
      floors[row.dataset.floor] = seen;
    }
    const riders = [...pan.querySelectorAll(".sh .cnt")].map((cnt) => Number(cnt.textContent.split("/")[0]));
    const rows = [...pan.querySelectorAll(".row")];
    const shafts = [...pan.querySelectorAll(".sh")].map((sh) => {
      const mark = sh.querySelector(".nx");
      let next = null;
      if (mark.getClientRects().length > 0) {
        const box = mark.getBoundingClientRect();
        const middle = (box.top + box.bottom) / 2;
        const row = rows.find((r) => r.getBoundingClientRect().top <= middle && middle <= r.getBoundingClientRect().bottom);
        next = row === undefined ? "nowhere" : Number(row.dataset.floor);
      }
      const arrow = sh.querySelector(".dir");
      let way = null;
      if (arrow.getClientRects().length > 0) {
        way = arrow.classList.contains("up") ? "up" : "down";
      }
      return { look: sh.querySelector(".el").className, way: way, next: next };
    });
    return { floors: floors, riders: riders, hidden: hidden, shafts: shafts };
  });
}

/** Reads the waiting marks and the riders of each named race at LANDING_SAMPLES times (or only counts the
 *  hidden groups, at HIDDEN_SAMPLES times), at the size of a context. */
async function landings(browser, url, options, names, full) {
  const context = await browser.newContext(options);
  const page = await context.newPage();
  const out = {};
  const samples = full ? LANDING_SAMPLES : HIDDEN_SAMPLES;
  for (const name of names) {
    await page.goto(url + "?s=" + name);
    await pause(page);
    const end = Number(await page.getAttribute("#scrub", "max"));
    out[name] = [];
    for (let k = 1; k <= samples; k++) {
      await jumpTo(page, end * k / (samples + 1));
      const panels = await page.evaluate(readLanding);
      out[name].push({ t: await scrubbed(page), panels: full ? panels : panels.map((pan) => ({ hidden: pan.hidden })) });
    }
  }
  await context.close();
  return out;
}

/** Plays the 6-elevator tower at x10, then at x100, and counts how often each state word under a shaft
 *  changes in CHURN_MS of real time, with every word shown. page: the page. */
async function churn(page, report) {
  report.churn = {};
  for (const speed of ["10", "100"]) {
    await page.selectOption("#pick", "web_tower6");
    await pause(page);
    await jumpTo(page, CHURN_FROM_S);
    await page.click('.speeds button[value="' + speed + '"]');
    await page.evaluate(() => {
      window.__churn = { counts: [], words: [] };
      document.querySelectorAll(".st").forEach((st, i) => {
        window.__churn.counts.push(0);
        new MutationObserver(() => {
          window.__churn.counts[i] += 1;
          window.__churn.words.push(st.textContent);
        }).observe(st, { childList: true, characterData: true, subtree: true });
      });
    });
    await page.click("#play");
    await page.waitForTimeout(CHURN_MS);
    await pause(page);
    const seen = await page.evaluate(() => window.__churn);
    report.churn["x" + speed] = { most: Math.max(...seen.counts), words: [...new Set(seen.words)] };
  }
}

/** Makes the two stills (Hebrew and English) of a page at 1440x900, scale 2, as JPEG files.
 *  browser: the browser. url: the page. query: its address options. at: seconds. dir: the folder. */
async function stills(browser, url, query, at, dir) {
  fs.mkdirSync(dir, { recursive: true });
  const context = await browser.newContext({ viewport: WIDE, deviceScaleFactor: STILL_SCALE });
  const page = await context.newPage();
  for (const [lang, file] of [["he", "page-he.jpg"], ["en", "page-en.jpg"]]) {
    await page.goto(url + query + "&lang=" + lang);
    await pause(page);
    await jumpTo(page, at);
    await page.waitForTimeout(300);
    await page.screenshot({ path: path.join(dir, file), type: "jpeg", quality: STILL_QUALITY });
  }
  await context.close();
}

/** Plays the 20-floor, 6-elevator race with 300 passengers per panel at x10 and times the frames. */
async function frames(page, context, report) {
  await page.selectOption("#pick", "perf_20x6");
  await pause(page);
  await jumpTo(page, 0);
  await page.click('.speeds button[value="10"]');
  const cdp = await context.newCDPSession(page);
  await cdp.send("Performance.enable");
  const layouts = async () => (await cdp.send("Performance.getMetrics")).metrics.find((m) => m.name === "LayoutCount").value;
  const layoutsBefore = await layouts();
  await page.evaluate(() => {
    window.__frames = { n: 0, work: 0, gaps: 0, worst: 0, last: 0 };
  });
  await page.click("#play");
  await page.waitForTimeout(PERF_MS);
  const stats = await page.evaluate(() => window.__frames);
  const layoutsAfter = await layouts();
  report.perf = {
    frames: stats.n,
    mean_frame_ms: stats.gaps / Math.max(1, stats.n - 1),
    worst_frame_ms: stats.worst,
    mean_work_ms: stats.work / Math.max(1, stats.n),
    layouts_per_frame: (layoutsAfter - layoutsBefore) / Math.max(1, stats.n),
    clock_moved_s: await scrubbed(page),
  };
}

/** Opens the page on a phone: the panels stand one under the other, at the phone's own width, with
 *  nothing to scroll sideways. */
async function phone(browser, url, report) {
  const context = await browser.newContext(PHONE);
  const page = await context.newPage();
  await page.goto(url);
  report.phone = await page.evaluate(() => {
    const pans = [...document.querySelectorAll(".pan")].map((pan) => pan.getBoundingClientRect());
    return {
      layout_width: window.innerWidth,
      scroll_width: document.documentElement.scrollWidth,
      stacked: pans.length === 2 && pans[1].top >= pans[0].bottom - 1,
    };
  });
  await context.close();
}

/** Scrubs to each asked time twice, once from the start and once from the end of the race, and notes
 *  both panels' stamps each time: a scrubbed moment must show the same, whatever was shown before. */
async function rescrub(page, ask, report) {
  await page.selectOption("#pick", ask.rescrub.scenario);
  await pause(page);
  const end = Number(await page.getAttribute("#scrub", "max"));
  report.rescrub = [];
  for (const t of ask.rescrub.times) {
    const seen = [];
    for (const from of [0, end]) {
      await jumpTo(page, from);
      await jumpTo(page, t);
      seen.push(await page.$$eval(".stamp", (all) => all.map((stamp) => stamp.textContent)));
    }
    report.rescrub.push(seen);
  }
}

/** Runs every check and prints the report (or only makes the stills, when asked). */
async function main() {
  const ask = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
  const url = pathToFileURL(ask.page).href;
  const report = { errors: [], requests: [] };
  const browser = await chromium.launch();
  if (ask.stills) {
    await stills(browser, url, ask.query, ask.at_s, ask.shots);
    await browser.close();
    process.stdout.write(JSON.stringify({ stills: ask.shots }));
    return;
  }
  const context = await browser.newContext({ viewport: VIEW });
  await context.addInitScript(timeFrames);
  context.on("page", (page) => {
    page.on("console", (message) => {
      if (message.type() === "error" || message.type() === "warning") {
        report.errors.push(message.text());
      }
    });
    page.on("pageerror", (error) => report.errors.push(String(error)));
    page.on("request", (request) => {
      const mine = request.url().startsWith(url) || request.url().startsWith(pathToFileURL(ask.bare).href);
      if (!mine && !request.url().startsWith("data:")) {
        report.requests.push(request.url());
      }
    });
  });
  const page = await context.newPage();
  await page.goto(url);
  await page.waitForTimeout(300);
  report.first = await look(page);
  await pause(page);
  await pickerAndLanguage(page, url, context, report);
  await controls(page, report);
  await selected(context, url, report);
  report.texts = await page.evaluate(() => TEXTS);
  await decisions(page, ask, report);
  await whys(context, page, url, ask, report);
  await comparison(page, context, ask, report);
  await tour(context, url, ask, report);
  await languages(page, report);
  await rescrub(page, ask, report);
  await churn(page, report);
  await frames(page, context, report);
  await phone(browser, url, report);
  report.layout = {
    desk_he: await layout(browser, url, { viewport: VIEW }, false, false),
    desk_en: await layout(browser, url, { viewport: VIEW }, true, false),
    narrow_he: await layout(browser, url, { viewport: NARROW }, false, false),
    narrow_en: await layout(browser, url, { viewport: NARROW }, true, false),
    phone_he: await layout(browser, url, PHONE, false, true),
  };
  report.landing = {
    desk: await landings(browser, url, { viewport: VIEW }, ask.landing, true),
    narrow: await landings(browser, url, { viewport: NARROW }, ask.landing, true),
    phone: await landings(browser, url, PHONE, ask.landing, true),
  };
  report.hidden = {
    wide: await landings(browser, url, { viewport: WIDE }, ask.landing, false),
  };
  await stills(browser, url, "?s=check_7_floors&r=R12", 70, ask.shots);
  await browser.close();
  process.stdout.write(JSON.stringify(report));
}

main().catch((error) => {
  process.stderr.write(String(error.stack || error));
  process.exit(1);
});
