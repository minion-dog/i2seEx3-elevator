/* Opens the race page in headless Chromium (Playwright) and reports what it shows; used by
   tests/test_page.py (TC-WEB-11 to TC-WEB-14, TC-WEB-21 to TC-WEB-26). Every check reads what a person
   would see: texts, pressed buttons, the clock, the scrubber, the decision list, element boxes.
   It prints one JSON object.

   Run: node tests/web/browser.js ASK.json, where ASK.json is
     {"page": PATH, "bare": PATH, "decisions": [SCENARIO, ...], "why": {"scenario", "ids", "none"},
      "tour": [caption, ...], "shots": DIR}
   The page holds the races web_tower6, web_small4, perf_20x6, big_30x6 and check_7_floors, a comparison
   table and a tour; the bare page only the first two races (both made by tests/test_page.py).
   With {"stills": true, "page": PATH, "query": "?s=...&r=...", "at_s": SECONDS, "shots": DIR} it only
   makes the two stills page-he.jpg and page-en.jpg (1440x900 at scale 2, JPEG quality 88). */
"use strict";

const fs = require("fs");
const path = require("path");
const { pathToFileURL } = require("url");
const { chromium } = require("playwright");

const VIEW = { width: 1280, height: 720 };  // the size the page must read well at (panel must-fix)
const PHONE = { width: 390, height: 844 };  // a phone held upright
const PERF_MS = 10000;                      // real time of the frame-time check, ms
const X1_MS = 2000;                         // real time of the x1 check, ms
const X100_MS = 1000;                       // real time of the x100 check, ms
const PAUSE_MS = 600;                       // real time the clock must stand still when paused, ms
const SCRUB_TO_S = 300;                     // where the scrubber check jumps to, seconds
const STATES = { "השהה": "playing", "נגן": "paused", pause: "playing", play: "paused" };  // play button
const STILL = { width: 1440, height: 900 };  // the stills of docs/looks/, at device scale factor 2
const STILL_SCALE = 2;                      // device pixels per CSS pixel of a still
const STILL_QUALITY = 88;                   // JPEG quality of a still
const TOUR_WAIT_MS = 10000;                 // the longest a caption of the tour may take to show, ms
const LAYOUT_TIME_S = 120;                  // where the layout check stops the clock, seconds
const BOXES = [  // the texts and controls that must not overlap or leave the screen
  ".head h1", ".pickbox", "#alloc", "#rec", ".lang", ".ph > *", ".sh > .bub", ".st", ".lvl > span",
  ".dim span", ".nums li", ".key > span", "#play", ".speeds", ".scrub", ".clock", ".side .cap > *",
  ".dh > span", ".dr > span", "#list .end", "#why-list li > *", "#why .q", "#cmp li > *", "#verdict",
  ".ruler span",
].join(", ");
const WHOLE = ".st, .el, .nums li, .lvl > span, .dr > span, #cmp li > span";  // texts that must never be cut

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
      panels: document.querySelectorAll(".pan").length,
      shafts: document.querySelectorAll(".sh").length,
      levels: document.querySelectorAll(".lvl > span").length,
      floors_label: document.querySelector(".dim span").textContent.replace(/[⁦-⁩]/g, ""),
      methods: [...document.querySelectorAll(".mname")].map((h) => h.textContent),
      allocator: document.getElementById("alloc").textContent,
      rec: document.getElementById("rec").textContent,
      cap_hidden: document.getElementById("cap").hidden,
      min_font_px: smallest,
    };
  });
}

/** Returns the play button's state as "playing" or "paused". page: the Playwright page. */
async function playState(page) {
  return STATES[await page.getAttribute("#play", "aria-label")];
}

/** Pauses the page when it plays. page: the Playwright page. */
async function pause(page) {
  if ((await playState(page)) === "playing") {
    await page.click("#play");
  }
}

/** Returns the scrubber's position, seconds. page: the Playwright page. */
async function scrubbed(page) {
  return Number(await page.inputValue("#scrub"));
}

/** Drags the scrubber to a time, as a person's drag ends: the value changes, then "input" fires.
 *  page: the Playwright page. seconds: where to. */
async function scrubTo(page, seconds) {
  await page.evaluate((value) => {
    const range = document.getElementById("scrub");
    range.value = String(value);
    range.dispatchEvent(new Event("input", { bubbles: true }));
  }, seconds);
  await page.waitForTimeout(100);
}

/** Returns the "arrived" number and the total of both panels. page: the Playwright page. */
async function arrived(page) {
  return page.evaluate(() => [...document.querySelectorAll(".pan")].map((pan) => [
    pan.querySelector('[data-v="arrived"] .n').textContent,
    pan.querySelector(".of").textContent.replace("/", "").trim(),
  ]));
}

/** Checks the picker, the language switch and the address options. page, url: the open page. */
async function pickerAndLanguage(page, url, context, report) {
  report.picker = { options: await page.$$eval("#pick option", (all) => all.map((o) => o.textContent)) };
  for (const [key, name] of [["small", "web_small4"], ["big", "big_30x6"]]) {
    await page.selectOption("#pick", name);
    const seen = await look(page);
    report.picker[key] = { floors_label: seen.floors_label, shafts: seen.shafts, levels: seen.levels };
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

/** Checks play, pause, the speeds, space and the scrubber on the 300-passenger race. page: the page. */
async function controls(page, report) {
  const out = {};
  await page.selectOption("#pick", "perf_20x6");
  await pause(page);
  await scrubTo(page, 0);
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
  await page.focus("#pick");
  await page.click("h1");
  out.space = [];
  await page.keyboard.press("Space");
  out.space.push(await playState(page));
  await page.keyboard.press("Space");
  out.space.push(await playState(page));
  await scrubTo(page, SCRUB_TO_S);
  out.scrub_clock = await page.textContent("#now");
  out.scrub_want = "05:00";
  out.scrub_arrived = (await arrived(page)).map((pair) => pair[0]);
  await scrubTo(page, Number(await page.getAttribute("#scrub", "max")));
  const end = await arrived(page);
  out.end_arrived = end.map((pair) => pair[0]);
  out.end_want = end.map((pair) => pair[1]);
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
  await scrubTo(page, askedAt + 0.1);
  report.selected = {
    marks: await page.$$eval(".pan", (all) => all.map((pan) => pan.querySelectorAll(".p.sel").length)),
    shafts: await page.$$eval(".pan", (all) => all.map((pan) => pan.querySelectorAll(".sh.sel").length)),
  };
  await page.close();
}

/** Waits until the page has drawn twice (one frame takes the change, the next shows it). */
async function drawn(page) {
  await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
}

/** Moves the clock to a time and waits until it is drawn. page: the page. seconds: where to. */
async function jumpTo(page, seconds) {
  await page.evaluate((value) => {
    const range = document.getElementById("scrub");
    range.value = String(value);
    range.dispatchEvent(new Event("input", { bubbles: true }));
  }, seconds);
  await drawn(page);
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

/** Reads "Why this elevator?" as shown. page: the page. */
async function readWhy(page) {
  return page.evaluate(() => ({
    title: document.querySelector("#why .cap").textContent,
    lines: [...document.querySelectorAll("#why-list li")].map((li) => ({
      id: (li.querySelector("b") || { textContent: null }).textContent,
      text: li.textContent,
      formula: (li.querySelector(".f") || { textContent: null }).textContent,
      chosen: li.classList.contains("on"),
    })),
  }));
}

/** Clicks rows of the decision list and reads "Why this elevator?" for each; then for a race whose
 *  runs kept no explanation. */
async function whys(page, ask, report) {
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
  report.why.closed = await page.$eval("#why", (box) => box.hidden);
}

/** Reads the comparison as shown, on the page and on the bare page (no table). */
async function comparison(page, context, ask, report) {
  report.cmp = await page.evaluate(() => ({
    rows: [...document.querySelectorAll("#cmp li[data-row]")].map((li) => ({
      label: li.children[0].textContent,
      cells: [...li.children].slice(1).map((cell) => [
        cell.querySelector("b").textContent,
        cell.querySelector("small").textContent.replace(/[()]/g, ""),
      ]),
    })),
    buildings: [...document.querySelectorAll("#cmp li:not([data-row]) > .n")].map((span) => span.textContent),
    verdict: document.getElementById("verdict").textContent.replace(/[⁦-⁩]/g, ""),
  }));
  const bare = await context.newPage();
  await bare.goto(pathToFileURL(ask.bare).href + "?tour=1");
  report.cmp_bare = await bare.textContent("#cmp");
  report.tour_bare = { cap_hidden: await bare.$eval("#cap", (cap) => cap.hidden) };
  await bare.close();
}

/** Opens the page with ?tour=1 and notes each caption of the tour as it shows, then what the steps did. */
async function tour(context, url, ask, report) {
  const page = await context.newPage();
  await page.goto(url + "?tour=1");
  const captions = [];
  for (const caption of ask.tour) {
    await page.waitForFunction((text) => document.getElementById("cap").textContent === text, caption, { timeout: TOUR_WAIT_MS });
    captions.push(await page.textContent("#cap"));
  }
  await page.waitForTimeout(300);
  report.tour = {
    captions: captions,
    pick: await page.inputValue("#pick"),
    pressed: await page.$eval('.speeds [aria-pressed="true"]', (button) => button.value),
    row: await page.$eval("#list .dr.on", (row) => row.dataset.id),
    why_open: await page.$eval("#why", (box) => !box.hidden),
    play: await playState(page),
    time_s: await scrubbed(page),
  };
  await page.close();
}

/** Returns what reads wrong in one language: in English a visible text with a Hebrew letter (but the
 *  language switch); in Hebrew a run of digits or Latin letters inside a Hebrew text that is not kept
 *  left to right; and how many texts were read. page: the page. */
async function bidiOffenders(page, english) {
  return page.evaluate((isEnglish) => {
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const out = { bad: [], checked: 0 };
    for (let node = walker.nextNode(); node !== null; node = walker.nextNode()) {
      const text = node.textContent;
      const shown = node.parentElement.getClientRects().length > 0 && text.trim() !== "";
      if (!shown || node.parentElement.closest(".lang") !== null) {
        continue;
      }
      out.checked += 1;
      const hebrew = /[\u0590-\u05FF]/.test(text);
      const loose = text.replace(/\u2066[^\u2069]*\u2069/g, "");
      if ((isEnglish && hebrew) || (!isEnglish && hebrew && /[0-9]|[A-Za-z]{2}/.test(loose))) {
        out.bad.push(text);
      }
    }
    return out;
  }, english);
}

/** Checks the two languages: offenders of each, and the direction of a retry id in the decision list. */
async function languages(page, report) {
  await page.selectOption("#pick", "web_tower6");
  await pause(page);
  await jumpTo(page, Number(await page.getAttribute("#scrub", "max")));
  const hebrew = await bidiOffenders(page, false);
  const retry = await page.$eval('#list .dr[data-id*="~"] > span', (span) => {
    const style = getComputedStyle(span);
    return [span.textContent, style.direction, style.unicodeBidi];
  });
  await page.click('.lang button[value="en"]');
  await drawn(page);
  const english = await bidiOffenders(page, true);
  await page.click('.lang button[value="he"]');
  report.bidi = {
    he: hebrew.bad, en: english.bad, checked: hebrew.checked, retry_id: retry[0], id_style: retry.slice(1),
  };
}

/** Returns what overlaps, leaves the screen or is cut, on a page as it is now; rows of the decision list
 *  count only where they show inside the list's box. page: the page. size: the viewport. desk: true
 *  also checks the height (the fixed shell); a phone only checks its first screen. */
async function boxes(page, size, desk) {
  return page.evaluate(([boxSelector, wholeSelector, view, fixed]) => {
    const list = document.getElementById("list").getBoundingClientRect();
    const found = [];
    for (const el of document.querySelectorAll(boxSelector)) {
      let r = el.getBoundingClientRect();
      if (el.closest("#list") !== null) {
        const top = Math.max(r.top, list.top);
        const bottom = Math.min(r.bottom, list.bottom);
        r = { left: r.left, right: r.right, top: top, bottom: bottom };
      }
      const visible = r.right - r.left > 0.5 && r.bottom - r.top > 0.5 && el.getClientRects().length > 0;
      if (visible && (fixed || r.top < view.height)) {
        found.push({ el: el, r: r, name: el.className || el.id || el.tagName });
      }
    }
    const out = { overlaps: [], outside: [], cut: [], checked: found.length };
    found.forEach((a, i) => {
      const r = a.r;
      if (r.left < -0.5 || r.right > view.width + 0.5 || (fixed && (r.top < -0.5 || r.bottom > view.height + 0.5))) {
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
      if (el.getClientRects().length > 0 && el.scrollWidth > el.clientWidth + 1) {
        out.cut.push([el.className, el.textContent.slice(0, 40), el.scrollWidth, el.clientWidth]);
      }
    }
    out.scroll_w = document.documentElement.scrollWidth;
    out.scroll_h = document.documentElement.scrollHeight;
    return out;
  }, [BOXES, WHOLE, size, desk]);
}

/** Opens the page at a size in a language, in two races with a request selected (the 6-elevator tower,
 *  and the race whose runs kept their explanation), and merges what boxes() finds. */
async function layout(browser, url, size, english, desk) {
  const context = await browser.newContext({ viewport: size });
  const page = await context.newPage();
  const merged = { overlaps: [], outside: [], cut: [], checked: 0, scroll_w: 0, scroll_h: 0 };
  for (const query of ["?s=web_tower6&r=R30", "?s=check_7_floors&r=R3"]) {
    await page.goto(url + query + (english ? "&lang=en" : ""));
    await pause(page);
    await jumpTo(page, LAYOUT_TIME_S);
    const seen = await boxes(page, size, desk);
    for (const key of ["overlaps", "outside", "cut"]) {
      merged[key].push(...seen[key]);
    }
    merged.checked += seen.checked;
    merged.scroll_w = Math.max(merged.scroll_w, seen.scroll_w);
    merged.scroll_h = Math.max(merged.scroll_h, seen.scroll_h);
  }
  await context.close();
  return merged;
}

/** Makes the two stills (Hebrew and English) of a page at 1440x900, scale 2, as JPEG files.
 *  browser: the browser. url: the page. query: its address options. at: seconds. dir: the folder. */
async function stills(browser, url, query, at, dir) {
  fs.mkdirSync(dir, { recursive: true });
  const context = await browser.newContext({ viewport: STILL, deviceScaleFactor: STILL_SCALE });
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
  await scrubTo(page, 0);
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

/** Opens the page at phone width: the panels must stack and nothing may scroll sideways. */
async function phone(browser, url, report) {
  const context = await browser.newContext({ viewport: PHONE });
  const page = await context.newPage();
  await page.goto(url);
  report.phone = await page.evaluate(() => {
    const pans = [...document.querySelectorAll(".pan")].map((pan) => pan.getBoundingClientRect());
    return {
      scroll_width: document.documentElement.scrollWidth,
      stacked: pans.length === 2 && pans[1].top >= pans[0].bottom - 1,
    };
  });
  await context.close();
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
  await whys(page, ask, report);
  await comparison(page, context, ask, report);
  await tour(context, url, ask, report);
  await languages(page, report);
  await frames(page, context, report);
  await phone(browser, url, report);
  report.layout = {
    desk_he: await layout(browser, url, VIEW, false, true),
    desk_en: await layout(browser, url, VIEW, true, true),
    phone_he: await layout(browser, url, PHONE, false, false),
  };
  await stills(browser, url, "?s=check_7_floors&r=R12", 70, ask.shots);
  await browser.close();
  process.stdout.write(JSON.stringify(report));
}

main().catch((error) => {
  process.stderr.write(String(error.stack || error));
  process.exit(1);
});
