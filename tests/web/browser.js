/* Opens the race page in headless Chromium (Playwright) and reports what it shows; used by
   tests/test_page.py (TC-WEB-11 to TC-WEB-14). Every check reads what a person would see: texts,
   pressed buttons, the clock and the scrubber. It prints one JSON object.

   Run: node tests/web/browser.js ASK.json, where ASK.json is {"page": PATH} and the page holds the
   races web_tower6, web_small4, perf_20x6 and big_30x6 (made by tests/test_page.py). */
"use strict";

const fs = require("fs");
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

/** Runs every check and prints the report. */
async function main() {
  const ask = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
  const url = pathToFileURL(ask.page).href;
  const report = { errors: [], requests: [] };
  const browser = await chromium.launch();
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
      if (!request.url().startsWith(url) && !request.url().startsWith("data:")) {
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
  await frames(page, context, report);
  await phone(browser, url, report);
  await browser.close();
  process.stdout.write(JSON.stringify(report));
}

main().catch((error) => {
  process.stderr.write(String(error.stack || error));
  process.exit(1);
});
