/* The race page's script (milestone M3): replays two recorded runs of the same requests side by side.
   It only draws what the recordings say. The one rule of the elevator world it holds is the motion
   formula of BUILD_SPEC section 3, written in the same order of operations as sim/motion.py.
   In a browser it starts by itself and reads the page's data block (format 1, see sim/page.py); with
   ?tour=1 in the address it also plays the data's tour, the script of the video (M5).
   Its texts are in web/texts.json, which sim/page.py puts into the data block. In Node,
   require("web/app.js") returns the pure functions and the (empty) TEXTS for the tests
   (tests/web/pure.js fills TEXTS from web/texts.json) and nothing else happens.
   sim/page.py puts this file into the page; there is nothing to build. */
"use strict";

// ---------------------------------------------------------------------------
// CONSTANTS
// ---------------------------------------------------------------------------

const DATA_FORMAT = 1;            // the only data block format this script reads (sim/page.py)
const METHODS = ["nearest_elevator", "least_added_time"];  // the panels of the race, in this order
const OURS = "least_added_time";  // the method whose recorded explanation "Why this elevator?" shows
const TOO_EARLY = 5;              // the leader is named once both runs have this many passengers arrived
const LEAD_SWITCH_S = 1.0;        // a new leader is named only once it is ahead by this many seconds
const SHOWN_MARKS = 3;            // direction marks per waiting group before "+n" (panel must-fix)
const NARROW_FROM = 5;            // from this many elevators on, the box shows the count only
const FLAT_PITCH_REM = 1.2;       // a floor lower than this (rem) also shows the count only
const SLIM_SHAFT_REM = 3.9;       // a shaft narrower than this (rem) has no room for "E1 12/13": the count only
const THIN_SHAFT_REM = 2.5;       // a shaft narrower than this (rem) has no room for its state word
const KEY_LOAD = 0.7;             // the legend's sample elevator is this full
const START_SPEED = 10;           // simulated seconds per real second when a race opens
const SHORT_RUN_S = 120;          // a race shorter than this (seconds) opens at x1: at x10 it is over at once
const MERGE_FROM = 10;            // from this speed on, the three door phases show as one word
const DOOR_WORDS = ["opening", "open", "closing"];  // the phases merged into "stop"
const WORD_HOLD_MS = 500;         // a state word stays at least this long (real ms), so it can be read
const MAX_FRAME_S = 0.25;         // the most real time one frame plays, seconds (after a hidden tab)
const MS_PER_S = 1000;            // milliseconds per second
const PERCENT = 100;              // a share written in percent
const TENTHS = 10;                // times are shown with one decimal: the page adds and compares them in tenths
const SUBPIXEL = 0.5;             // pixels a measured width may be off by rounding
const SCRUB_SNAP_S = 1e-6;        // a scrubbed time this close to the end is the end, seconds
const TICK_STEPS_S = [5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600];  // ruler label steps, s
const MAX_TICKS = 8;              // at most this many labels on the ruler
const MINOR_TICKS = 5;            // small ticks per labelled step
const LAST_LABEL = 0.92;          // no ruler label after this share of the run: it would run into the clock
const SECONDS_PER_MINUTE = 60;    // for the clock
const LRI = "⁦";             // starts a left-to-right island inside Hebrew text
const PDI = "⁩";             // ends it
const NO_NUMBER = "–";       // a number that does not exist yet
const LIST_ROWS = 30;             // rows the decision list keeps in the page, newest first (panel must-fix)
const MINUS = "−";           // the minus sign of a formula or a change
const ARROW = ' <svg class="i to" aria-hidden="true"><use href="#to"/></svg> ';  // from one floor to the other
const CHECK = '<svg class="i ok" aria-hidden="true"><use href="#ok"/></svg>';   // the better of two numbers
const BETTER = [  // the live numbers that get a check mark, and which way is better (+1: more is better)
  ["mean_total", -1],
  ["arrived", 1],
  ["mean_wait", -1],
  ["max_wait", -1],
  ["left", -1],
];
const TEXTS = {};                 // every text of the page, {key: [Hebrew, English]}: web/texts.json, filled at start

// ---------------------------------------------------------------------------
// STATE
// ---------------------------------------------------------------------------

const ui = {
  lang: 0,             // the page's language: 0 Hebrew, 1 English
  data: null,          // the data block
  pans: [],            // the panels of the race on screen, one per method
  t: 0,                // the clock, seconds of the run
  end: 0,              // the race's end: the later end of its runs, seconds
  speed: START_SPEED,  // simulated seconds per real second
  play: true,          // the clock moves
  now: 0,              // the time of the last frame, real ms
  dirty: true,         // the next frame draws again
  select: null,        // the first id of the selected request, or null
  row: null,           // the selected row's place in reqs, or null
  reqs: [],            // the rows of the decision list (requestRows), oldest first
  clockText: "",       // the clock as written
  listHtml: null,      // the decision list as written
  lead: null,          // the leader shown: 0 or 1, -1 (tied or close), null (too early)
  follow: false,       // the list scrolls once to show the selected row and its "Why this elevator?"
  why: null,           // the "Why this elevator?" box, moved under the selected row
  tour: null,          // the tour being played, { steps, next, start: real ms of its first frame }, or null
  caption: null,       // the tour's caption on screen, { he, en }, or null
};

// ---------------------------------------------------------------------------
// PUBLIC: the motion formula (BUILD_SPEC section 3), the same order of operations as sim/motion.py
// ---------------------------------------------------------------------------

/** Returns one flight toward a target floor, computed once (the fields of motion.py's Leg).
 *  t0: start, seconds. x0: start position, floors. v0: start speed toward the target, floors per second.
 *  target: the floor where it ends at rest. vMax: top speed, floors per second. accel: floors per s². */
function makeLeg(t0, x0, v0, target, vMax, accel) {
  const leg = { t0: t0, x0: x0, v0: v0, target: target, accel: accel, dir: target > x0 ? 1 : -1 };
  const dist = Math.abs(target - x0);
  leg.peak = Math.max(Math.min(Math.sqrt(accel * dist + v0 * v0 / 2.0), vMax), v0);
  leg.tAcc = (leg.peak - v0) / accel;
  leg.dAcc = (leg.peak * leg.peak - v0 * v0) / (2.0 * accel);
  const dDec = leg.peak * leg.peak / (2.0 * accel);
  leg.cruise = Math.max(dist - leg.dAcc - dDec, 0.0);
  leg.tCruise = leg.peak > 0.0 ? leg.cruise / leg.peak : 0.0;
  leg.tDec = leg.peak / accel;
  leg.tEnd = t0 + leg.tAcc + leg.tCruise + leg.tDec;
  return leg;
}

/** Returns the position of a flight at a time, in floors; before t0 the start, from tEnd on the target.
 *  leg: what makeLeg returned. t: the time, seconds. */
function legAt(leg, t) {
  if (t >= leg.tEnd) {
    return leg.target;
  }
  let s = t - leg.t0;
  if (s <= 0.0) {
    return leg.x0;
  }
  if (s < leg.tAcc) {
    return leg.x0 + leg.dir * (leg.v0 * s + 0.5 * leg.accel * s * s);
  }
  s = s - leg.tAcc;
  if (s < leg.tCruise) {
    return leg.x0 + leg.dir * (leg.dAcc + leg.peak * s);
  }
  s = s - leg.tCruise;
  return leg.x0 + leg.dir * (leg.dAcc + leg.cruise + leg.peak * s - 0.5 * leg.accel * s * s);
}

/** Returns where an elevator is at a time: { x: floors, kind: idle|opening|open|closing|move, seg }.
 *  The piece is the last one that has started by t (as sim/recording.py); past a standing piece's end
 *  the elevator is idle there. track: its pieces from recording.json. el: its elevator record.
 *  t: the time, seconds. A move's flight is computed once and kept on its piece. */
function positionAt(track, el, t) {
  if (track.length === 0) {
    return { x: el.initial_floor, kind: "idle", seg: null };
  }
  const started = upperBound(track, t, (piece) => piece.t0);
  const seg = track[Math.max(0, started - 1)];
  if (seg.kind !== "move") {
    const kind = t >= seg.t1 ? "idle" : seg.kind;
    return { x: seg.floor, kind: kind, seg: seg };
  }
  if (seg.leg === undefined) {
    seg.leg = makeLeg(seg.t0, seg.x0, seg.v0, seg.target, el.v_max, el.accel);
  }
  return { x: legAt(seg.leg, Math.min(t, seg.t1)), kind: "move", seg: seg };
}

/** Returns how many items of a sorted list are at or before a time. list: sorted by time. t: seconds.
 *  timeOf: gives an item's time; the item itself when left out. */
function upperBound(list, t, timeOf = (item) => item) {
  let low = 0;
  let high = list.length;
  while (low < high) {
    const mid = (low + high) >> 1;
    if (timeOf(list[mid]) <= t) {
      low = mid + 1;
    } else {
      high = mid;
    }
  }
  return low;
}

// ---------------------------------------------------------------------------
// PUBLIC: passengers and numbers, read from the recording
// ---------------------------------------------------------------------------

/** Readies one run for drawing and returns it: each passenger gets leftFrom (when they stood left
 *  behind: the closing start of the stop whose doors closed at their left_s, joined on elevator and
 *  floor), the run gets total (passengers, by first id) and times (every moment something changes for
 *  a passenger). run: the content of one recording.json; it is extended, not copied. */
function prepare(run) {
  const closing = new Map();
  for (const stop of run.stops) {
    closing.set(stop.elevator + "|" + stop.floor + "|" + stop.closed_s, stop.closing_s);
  }
  const firsts = new Set();
  run.times = [];
  for (const p of run.passengers) {
    firsts.add(p.first_id);
    p.leftFrom = null;
    if (p.left_s !== null) {
      const key = p.elevator + "|" + p.src + "|" + p.left_s;
      p.leftFrom = closing.has(key) ? closing.get(key) : p.left_s;
    }
    for (const time of [p.t_req, p.boarded_s, p.exited_s, p.pickup_s, p.dropoff_s, p.leftFrom, p.left_s]) {
      if (time !== null) {
        run.times.push(time);
      }
    }
  }
  run.times.sort((a, b) => a - b);
  run.total = firsts.size;
  return run;
}

/** Returns a passenger's state at a time: absent (not asked yet), waiting (asked, not through the
 *  door), left (left behind by a full elevator, until the new request), gone (this request ended in a
 *  new one), riding (through the door, not out again) or arrived. p: a prepared record. t: seconds. */
function passengerState(p, t) {
  if (t < p.t_req) {
    return "absent";
  }
  if (p.left_s !== null) {
    if (t >= p.left_s) {
      return "gone";
    }
    return t >= p.leftFrom ? "left" : "waiting";
  }
  if (p.boarded_s === null || t < p.boarded_s) {
    return "waiting";
  }
  return p.exited_s === null || t < p.exited_s ? "riding" : "arrived";
}

/** Returns the live numbers of a run at a time; a mean of nobody is null. Sums run in record order.
 *  total, arrived: passengers, and those with their DROPOFF by t. mean_total: DROPOFF minus first
 *  request time. mean_wait, max_wait: PICKUP minus first request time, of those picked up by t.
 *  left: passengers who stood left behind by t. run: a prepared run. t: seconds. */
function liveNumbers(run, t) {
  let arrived = 0;
  let totalSum = 0.0;
  let picked = 0;
  let waitSum = 0.0;
  let maxWait = null;
  const left = new Set();
  for (const p of run.passengers) {
    if (p.dropoff_s !== null && p.dropoff_s <= t) {
      arrived += 1;
      totalSum += p.dropoff_s - p.t_first;
    }
    if (p.pickup_s !== null && p.pickup_s <= t) {
      const wait = p.pickup_s - p.t_first;
      picked += 1;
      waitSum += wait;
      if (maxWait === null || wait > maxWait) {
        maxWait = wait;
      }
    }
    if (p.leftFrom !== null && p.leftFrom <= t) {
      left.add(p.first_id);
    }
  }
  return {
    total: run.total,
    arrived: arrived,
    mean_total: arrived > 0 ? totalSum / arrived : null,
    mean_wait: picked > 0 ? waitSum / picked : null,
    max_wait: maxWait,
    left: left.size,
  };
}

/** Returns the live numbers as the panel writes them: seconds with one decimal (a dash for none) and
 *  counts. n: what liveNumbers gave. */
function shownNumbers(n) {
  return {
    mean_total: seconds(n.mean_total),
    arrived: String(n.arrived),
    mean_wait: seconds(n.mean_wait),
    max_wait: seconds(n.max_wait),
    left: String(n.left),
  };
}

/** Returns which run leads, by the mean total times as the panels show them (one decimal), so that
 *  "ahead by" is always the difference of the two numbers beside it: { lead: 0 or 1 (the lower), -1 (the
 *  same shown number) or null (too early), by: seconds apart, in tenths, final }. It is too early while
 *  a run has fewer than TOO_EARLY passengers arrived, unless the race is final: over, or everyone in
 *  both runs arrived. a, b: liveNumbers of the two runs. over: the clock stands at the race's end. */
function leaderOf(a, b, over) {
  const everyone = a.arrived === a.total && b.arrived === b.total;
  const final = over || everyone;
  const early = a.arrived < TOO_EARLY || b.arrived < TOO_EARLY;
  if ((early && !final) || a.mean_total === null || b.mean_total === null) {
    return { lead: null, by: null, final: final };
  }
  const diff = tenthsOf(a.mean_total) - tenthsOf(b.mean_total);
  const by = Math.abs(diff) / TENTHS;
  if (diff === 0) {
    return { lead: -1, by: by, final: final };
  }
  return { lead: diff < 0 ? 0 : 1, by: by, final: final };
}

/** Returns the leader to show after a new count, so the stamp does not jump between the panels: the
 *  leader shown so far stays named while it is ahead; a panel that takes the lead is named only once it
 *  is ahead by LEAD_SWITCH_S, and until then the race shows as close (lead -1). A final result is shown
 *  as it is. Never names a panel that is behind. shown: the lead shown so far (0, 1, -1 or null).
 *  now: what leaderOf gives now. */
function holdLead(shown, now) {
  if (now.lead === null || now.final || now.lead === shown || now.by >= LEAD_SWITCH_S) {
    return now;
  }
  return { lead: -1, by: now.by, final: now.final };
}

/** Returns one panel's stamp: "ahead by" on the leader and "behind by" on the other (the difference of
 *  the two shown times), "tied" for two equal shown times, "close" while a new leader is not yet ahead
 *  by LEAD_SWITCH_S, "too early" before; nothing for a race of one panel.
 *  lead: what holdLead gave. i: the panel's place. two: the race has two panels. */
function stampText(lead, i, two) {
  if (!two) {
    return "";
  }
  if (lead.lead === null) {
    return tr("early");
  }
  if (lead.lead === -1 && lead.by === 0) {
    return tr("even");
  }
  if (lead.lead === -1) {
    return tr("tight");
  }
  if (lead.lead === i) {
    return tr("ahead", lead.by.toFixed(1));
  }
  return tr("behind", lead.by.toFixed(1));
}

/** Returns which panel gets the check mark of each number, {key: 0, 1 or null (equal, or missing)}:
 *  the better shown value. The mean total time gets none while it is too early to name a leader, so the
 *  mark never runs ahead of the stamp. a, b: the panels' shownNumbers. lead: what holdLead gave. */
function checksOf(a, b, lead) {
  const checks = {};
  for (const [key, sign] of BETTER) {
    checks[key] = null;
    const named = key !== "mean_total" || lead.lead !== null;
    if (named && a[key] !== NO_NUMBER && b[key] !== NO_NUMBER) {
      const diff = (Number(b[key]) - Number(a[key])) * sign;
      if (diff > 0) {
        checks[key] = 1;
      } else if (diff < 0) {
        checks[key] = 0;
      }
    }
  }
  return checks;
}

// ---------------------------------------------------------------------------
// HELPERS: texts
// ---------------------------------------------------------------------------

/** Returns a text in the page's language, each {} replaced by the next value as a left-to-right island;
 *  an unknown key (a method this page has no name for) is shown as it is. key: a key of TEXTS.
 *  values: what goes into the {} marks, in order. */
function tr(key, ...values) {
  const pair = TEXTS[key] || [key, key];
  let text = pair[ui.lang];
  for (const value of values) {
    text = text.replace("{}", LRI + value + PDI);
  }
  return text;
}

/** Returns text safe inside HTML. text: any text from the data (an id, a title). */
function esc(text) {
  let safe = String(text).replace(/&/g, "&amp;");
  safe = safe.replace(/</g, "&lt;").replace(/>/g, "&gt;");
  return safe.replace(/"/g, "&quot;");
}

/** Returns seconds with one decimal, or NO_NUMBER. value: seconds or null. */
function seconds(value) {
  return value === null ? NO_NUMBER : value.toFixed(1);
}

/** Returns a time as the page shows it (one decimal), in whole tenths of a second. value: seconds. */
function tenthsOf(value) {
  return Math.round(Number(value.toFixed(1)) * TENTHS);
}

/** Returns a time as mm:ss (minutes may pass 99). t: seconds. */
function clock(t) {
  const whole = Math.floor(t);
  const minutes = String(Math.floor(whole / SECONDS_PER_MINUTE)).padStart(2, "0");
  return minutes + ":" + String(whole % SECONDS_PER_MINUTE).padStart(2, "0");
}

/** Returns the element of an id. id: the id. */
function $(id) {
  return document.getElementById(id);
}

/** Switches every text and the direction of the page to a language, then measures the drawing again
 *  (the texts may change its sizes). lang: 0 Hebrew, 1 English. */
function setLang(lang) {
  const code = lang === 0 ? "he" : "en";
  ui.lang = lang;
  document.documentElement.lang = code;
  document.documentElement.dir = lang === 0 ? "rtl" : "ltr";
  document.title = tr("title");
  for (const el of document.querySelectorAll("[data-t]")) {
    let values = [];
    if (el.dataset.v) {
      values = el.dataset.v.split(" ");
    }
    el.textContent = tr(el.dataset.t, ...values);
  }
  for (const button of document.querySelectorAll(".lang button")) {
    button.setAttribute("aria-pressed", String(button.value === code));
  }
  for (const option of $("pick").options) {
    const title = ui.data.scenarios[option.index].title || {};
    option.textContent = title[code] || title.en || option.value;
  }
  drawAllocator();
  $("rec").hidden = !ui.data.recorded;
  $("rec").textContent = ui.data.recorded ? tr("recorded") + LRI + ui.data.recorded.date + PDI : "";
  setPlay(ui.play);
  drawCaption();
  drawWhy();
  measure();
}

/** Writes which allocator answered: the run info's, else the one this race's first run names; in
 *  English with the run's own sentence why. A kind with no name of its own is "another allocator". The
 *  line may be cut short, so its tooltip holds it whole, in the page's language. */
function drawAllocator() {
  const info = (ui.data.run_info && ui.data.run_info.allocator) || ui.pans[0].run.allocator;
  let text = tr("k_other");
  if (TEXTS["k_" + info.kind]) {
    text = tr("k_" + info.kind);
  }
  if (ui.lang === 1 && info.why) {
    text = info.why;  // written in English by sim/__main__.py
  }
  $("alloc").textContent = tr("allocator") + text;
  $("alloc").title = tr("allocator") + text;
}

// ---------------------------------------------------------------------------
// HELPERS: building the race (once per scenario)
// ---------------------------------------------------------------------------

/** Draws the race of one scenario: a panel per method, the ruler, the legend's sample, the clock at 0
 *  (at x1 for a short race). name: the scenario's name; an unknown name takes the first scenario. */
function pickScenario(name) {
  const scenario = ui.data.scenarios.find((item) => item.name === name) || ui.data.scenarios[0];
  $("pick").value = scenario.name;
  for (const pan of ui.pans) {
    pan.root.remove();
  }
  const ours = METHODS.filter((m) => scenario.runs[m] !== undefined);
  const others = Object.keys(scenario.runs).filter((m) => !METHODS.includes(m));
  const methods = ours.concat(others);
  ui.pans = methods.map((m, index) => buildPanel(scenario, scenario.runs[m], index));
  ui.reqs = requestRows();
  select(null);
  ui.lead = null;
  $("race").style.setProperty("--pans", ui.pans.length);
  ui.end = Math.max(...ui.pans.map((pan) => pan.run.end_time_s));
  ui.t = 0;
  $("scrub").max = ui.end;
  $("end").textContent = "/ " + clock(ui.end);
  buildRuler();
  buildKey(ui.pans[0].run.elevators[0]);
  setSpeed(ui.end < SHORT_RUN_S ? 1 : START_SPEED);
  setLang(ui.lang);
}

/** Returns one panel, drawn into the race: header, building, numbers. scenario: its scenario (for the
 *  lobby, resolved by sim/page.py). run: a recording.json content. index: its place, 0 first. */
function buildPanel(scenario, run, index) {
  if (run.total === undefined) {
    prepare(run);
  }
  const root = $("pan-t").content.firstElementChild.cloneNode(true);
  const floors = run.building.floors;
  const pan = { run: run, root: root, floors: floors, low: floors[0], idx: -1, rows: [], html: [], els: [] };
  root.querySelector(".dim span").dataset.v = floors.length;
  root.style.setProperty("--n", floors.length);
  root.style.setProperty("--e", run.elevators.length);
  root.classList.toggle("narrow", run.elevators.length >= NARROW_FROM);
  root.querySelector(".mk").textContent = String(index + 1);
  root.querySelector(".mk").classList.add("m" + METHODS.indexOf(run.method));
  root.querySelector(".mname").dataset.t = "m_" + run.method;
  root.querySelector(".msub").dataset.t = "s_" + run.method;
  for (let f = floors.length - 1; f >= 0; f--) {
    let label = "<span>";
    if (floors[f] === scenario.lobby) {
      label = '<span class="lobby"><span data-t="lobby"></span>';
    } else if (floors[f] < scenario.lobby) {
      label = '<span class="under">';
    }
    root.querySelector(".lvl").insertAdjacentHTML("beforeend", label + '<span class="n">' + floors[f] + "</span></span>");
    pan.rows[f] = document.createElement("div");
    pan.rows[f].className = "row";
    pan.rows[f].dataset.floor = floors[f];
    root.querySelector(".land").append(pan.rows[f]);
  }
  for (const el of run.elevators) {
    pan.els.push(buildShaft(pan, el, root.querySelector(".core")));
  }
  $("race").insertBefore(root, $("race").querySelector(".key"));
  return pan;
}

/** Returns one elevator's shaft, drawn into the core: bubble, the floors it skips, the next-stop mark,
 *  its box with the arrow of its direction, its state. pan: the panel. el: the elevator record.
 *  core: the core element. */
function buildShaft(pan, el, core) {
  const root = $("shaft-t").content.firstElementChild.cloneNode(true);
  const e = { info: el, track: pan.run.tracks[el.id], root: root, y: null, o: null, count: null };
  e.box = root.querySelector(".el");
  e.nx = root.querySelector(".nx");
  e.dir = root.querySelector(".dir");
  e.st = root.querySelector(".st");
  e.cnt = root.querySelector(".cnt");
  e.load = root.querySelector(".load");
  root.querySelector(".bub").textContent = el.id;
  root.querySelector(".eid").textContent = el.id;
  root.classList.toggle("out", !el.in_service);
  pan.floors.forEach((floor, f) => {
    if (!el.floors.includes(floor)) {
      const bottom = (f * PERCENT / pan.floors.length) + "%";
      root.insertAdjacentHTML("afterbegin", '<i class="skip" style="bottom:' + bottom + '"></i>');
    }
  });
  core.append(root);
  return e;
}

/** Draws the ruler under the scrubber: labels at the smallest round step that gives at most MAX_TICKS,
 *  and MINOR_TICKS small ticks per step. */
function buildRuler() {
  let step = TICK_STEPS_S[TICK_STEPS_S.length - 1];  // the largest step, for a very long run
  for (const candidate of TICK_STEPS_S) {
    if (ui.end / candidate <= MAX_TICKS) {
      step = candidate;
      break;
    }
  }
  let html = "";
  for (let at = 0; at <= ui.end * LAST_LABEL; at += step) {
    html += '<span style="left:' + (at * PERCENT / ui.end) + '%">' + clock(at) + "</span>";
  }
  $("ruler").innerHTML = html;
  $("ruler").style.setProperty("--minor", (step / MINOR_TICKS) * PERCENT / ui.end + "%");
}

/** Writes the legend's sample elevator from the race's first elevator ("E1 9/13"), built as a real box
 *  is (the id, then the count), so it mirrors with the page as the boxes do. el: its record. */
function buildKey(el) {
  const riders = Math.round(el.max_persons * KEY_LOAD);
  let html = '<b class="n">' + esc(el.id) + "</b>";
  html += '<span class="n">' + riders + "<small>/" + el.max_persons + "</small></span>";
  $("elkey").innerHTML = html;
  $("elkey-t").dataset.v = [el.id, riders, el.max_persons].join(" ");
}

/** Measures what the drawing needs from the screen, once per race, after a resize and after a language
 *  switch: each landing's free width and the gap between its groups (to fit the waiting groups), the
 *  floor height (a flat floor shows the rider count only, panel must-fix) and the shaft width (a slim
 *  shaft shows the count only, a thin one no state word). Then everything is drawn again. */
function measure() {
  const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
  for (const pan of ui.pans) {
    const row = pan.rows[0];
    const style = getComputedStyle(row);
    pan.room = row.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    pan.gap = parseFloat(style.columnGap);
    const shaft = pan.els[0].root.clientWidth;
    pan.root.classList.toggle("flat", row.clientHeight < FLAT_PITCH_REM * rem);
    pan.root.classList.toggle("slim", shaft < SLIM_SHAFT_REM * rem);
    pan.root.classList.toggle("thin", shaft < THIN_SHAFT_REM * rem);
    resetPanel(pan);
  }
}

/** Makes a panel draw everything again on the next frame: passengers, numbers and state words.
 *  pan: the panel. */
function resetPanel(pan) {
  pan.idx = -1;
  pan.html = [];
  for (const e of pan.els) {
    e.word = null;
    e.wordAt = -Infinity;
  }
  ui.dirty = true;
}

// ---------------------------------------------------------------------------
// HELPERS: drawing (every frame: transforms, a few classes and texts; the rest only on events)
// ---------------------------------------------------------------------------

/** Plays one frame: plays the tour's due steps, moves the clock when playing, then draws what changed.
 *  At the end of the race it stops and draws everything once more (the leader is now final).
 *  now: rAF time, ms. */
function frame(now) {
  const step = Math.min((now - ui.now) / MS_PER_S, MAX_FRAME_S);
  ui.now = now;
  if (ui.tour !== null) {
    playTour(now);
  }
  if (ui.play) {
    ui.t = Math.min(ui.t + step * ui.speed, ui.end);
    ui.dirty = true;
    if (ui.t >= ui.end) {
      setPlay(false);
      ui.pans.forEach(resetPanel);
    }
  }
  if (ui.dirty) {
    ui.dirty = false;
    draw();
  }
  requestAnimationFrame(frame);
}

/** Draws the race at the clock's time: elevators always, passengers and numbers when they changed. */
function draw() {
  let changed = false;
  for (const pan of ui.pans) {
    for (const e of pan.els) {
      drawElevator(pan, e);
    }
    const idx = upperBound(pan.run.times, ui.t);
    if (idx !== pan.idx) {
      pan.idx = idx;
      refresh(pan);
      changed = true;
    }
  }
  if (changed) {
    drawNumbers();
    drawList();
  }
  const text = clock(ui.t);
  if (text !== ui.clockText) {
    ui.clockText = text;
    $("now").textContent = text;
  }
  $("scrub").value = ui.t;
  const share = ui.end > 0 ? ui.t / ui.end : 0;
  $("fill").style.transform = "scaleX(" + share + ")";
}

/** Moves one elevator's box and its direction arrow (transforms of one floor-high boxes) and opens its
 *  doors; when its piece changes, sets the box's look and its flight's marks. The arrow is a mark of
 *  its own beside the box, so the box keeps its own size. pan: the panel. e: the elevator's drawing. */
function drawElevator(pan, e) {
  const at = positionAt(e.track, e.info, ui.t);
  const y = (at.x - pan.low) * -PERCENT;  // in % of the box, which is one floor high
  if (y !== e.y) {
    e.y = y;
    e.box.style.transform = "translateY(" + y + "%)";
    e.dir.style.transform = "translateY(" + y + "%)";
  }
  let doors = at.kind === "open" ? 1 : 0;
  if (at.kind === "opening" || at.kind === "closing") {
    const part = Math.min(1, (ui.t - at.seg.t0) / (at.seg.t1 - at.seg.t0));
    doors = at.kind === "closing" ? 1 - part : part;
  }
  if (doors !== e.o) {
    e.o = doors;
    e.box.style.setProperty("--o", doors.toFixed(3));
  }
  const word = wordOf(e.info, at);
  if (at.seg !== e.seg || at.kind !== e.kind) {
    e.seg = at.seg;
    e.kind = at.kind;
    e.box.className = "el " + boxLook(word);
    drawFlight(pan, e, at);
  }
  drawWord(e, word);
}

/** Returns the class of an elevator box for its state word: in a flight, idle, out of service, else
 *  standing at a stop (the doors drawn by --o). word: what wordOf gave. */
function boxLook(word) {
  if (word === "up" || word === "down") {
    return "go";
  }
  if (word === "idle" || word === "out") {
    return word;
  }
  return "stop";
}

/** Shows the marks of a flight: the arrow of its direction on the box's leading edge, and the next stop
 *  as a mark on the rope, at the floor where the flight ends; a standing elevator has neither.
 *  pan: the panel. e: the elevator's drawing. at: what positionAt gave. */
function drawFlight(pan, e, at) {
  const flying = at.kind === "move";
  e.nx.hidden = !flying;
  e.dir.hidden = !flying;
  if (flying) {
    const y = (at.seg.target - pan.low) * -PERCENT;  // in % of the mark, which is one floor high
    e.nx.style.transform = "translateY(" + y + "%)";
    e.dir.className = at.seg.target > at.seg.x0 ? "dir up" : "dir down";
  }
}

/** Returns the state word of an elevator: out, idle, up, down, or its door phase (one word, "stop",
 *  from MERGE_FROM on, so the words do not flicker). el: its record. at: what positionAt gave. */
function wordOf(el, at) {
  if (!el.in_service) {
    return "out";
  }
  if (at.kind === "move") {
    return at.seg.target > at.seg.x0 ? "up" : "down";
  }
  if (ui.speed >= MERGE_FROM && DOOR_WORDS.includes(at.kind)) {
    return "stop";
  }
  return at.kind;
}

/** Writes an elevator's state word under its shaft, but only once the word on screen has stood for
 *  WORD_HOLD_MS of real time; until then the page keeps drawing. e: the elevator's drawing. word: it. */
function drawWord(e, word) {
  if (word === e.word) {
    return;
  }
  if (ui.now - e.wordAt < WORD_HOLD_MS) {
    ui.dirty = true;
    return;
  }
  e.word = word;
  e.wordAt = ui.now;
  e.st.textContent = tr("st_" + word);
}

/** Redraws what passengers change in one panel: the waiting marks of each floor, the riders of each
 *  elevator, the highlight of the selected request, and the panel's numbers. pan: the panel. */
function refresh(pan) {
  const index = new Map(pan.els.map((e, i) => [e.info.id, i]));
  const floors = pan.floors.map(() => ({ groups: pan.els.map(() => []), left: [] }));
  const riders = pan.els.map(() => 0);
  let chosen = null;
  for (const p of pan.run.passengers) {
    const state = passengerState(p, ui.t);
    const floor = floors[pan.floors.indexOf(p.src)];
    if (p.first_id === ui.select && state !== "absent") {
      chosen = index.get(p.elevator);
    }
    if (state === "waiting") {
      floor.groups[index.get(p.elevator)].push(p);
    } else if (state === "left") {
      floor.left.push(p);
    } else if (state === "riding") {
      riders[index.get(p.elevator)] += 1;
    }
  }
  drawLanding(pan, floors);
  pan.els.forEach((e, i) => drawRiders(e, riders[i], chosen === i));
  pan.numbers = liveNumbers(pan.run, ui.t);
}

/** Writes the waiting marks of every floor whose passengers changed. A floor shows its full groups when
 *  they fit its row; else compact chips (the elevator and a count); else the chips that fit, one "+n"
 *  chip for the passengers of the rest, and the left-behind chip: no group ever goes without a trace
 *  (panel must-fix). All rows are written, then measured together, so the page is laid out at most
 *  twice. pan: the panel. floors: { groups, left } per floor. */
function drawLanding(pan, floors) {
  const changed = [];
  floors.forEach((floor, f) => {
    const html = landingHtml(pan, floor, false, Infinity);
    if (html !== pan.html[f]) {
      pan.html[f] = html;
      pan.rows[f].innerHTML = html;
      changed.push(f);
    }
  });
  const tight = changed.filter((f) => overflows(pan, pan.rows[f]));
  for (const f of tight) {
    pan.rows[f].innerHTML = landingHtml(pan, floors[f], true, Infinity);
  }
  const cut = tight.filter((f) => overflows(pan, pan.rows[f]));
  const keep = cut.map((f) => chipsThatFit(pan, pan.rows[f]));
  cut.forEach((f, k) => {
    pan.rows[f].innerHTML = landingHtml(pan, floors[f], true, keep[k]);
  });
}

/** Checks whether a row's chips are wider than its landing. pan: the panel. row: the row. */
function overflows(pan, row) {
  return widthOf(pan, [...row.children]) > pan.room + SUBPIXEL;
}

/** Returns the width a row of chips takes with its gaps, px. pan: the panel. chips: elements. */
function widthOf(pan, chips) {
  let width = 0;
  for (const chip of chips) {
    width += chip.getBoundingClientRect().width + pan.gap;
  }
  return width - pan.gap;
}

/** Returns how many compact group chips of a row fit beside a "+n" chip (taken as wide as the next
 *  chip) and the left-behind chip. pan: the panel. row: the row, drawn with compact chips. */
function chipsThatFit(pan, row) {
  const chips = [...row.querySelectorAll(".grp:not(.lb)")];
  const left = [...row.querySelectorAll(".lb")];
  let keep = chips.length - 1;
  while (keep > 0 && widthOf(pan, chips.slice(0, keep + 1).concat(left)) > pan.room + SUBPIXEL) {
    keep -= 1;
  }
  return keep;
}

/** Returns the marks of one floor: per elevator a group (its tag, then marks), in the order of the
 *  shafts, the selected request's group first; "+n" for the passengers of the groups past keep; then
 *  the passengers left behind. The row lays them out from the shafts outward.
 *  pan: the panel. floor: { groups, left }. compact: tags with counts, no marks. keep: groups shown. */
function landingHtml(pan, floor, compact, keep) {
  const groups = [];
  floor.groups.forEach((ps, i) => {
    if (ps.length > 0) {
      groups.push({ id: pan.els[i].info.id, ps: ps });
    }
  });
  const mine = groups.findIndex((group) => group.ps.some((p) => p.first_id === ui.select));
  if (mine > 0) {
    const selected = groups.splice(mine, 1)[0];
    groups.unshift(selected);
  }
  let html = "";
  let rest = 0;
  groups.forEach((group, k) => {
    if (k >= keep) {
      rest += group.ps.length;
      return;
    }
    const sel = k === 0 && mine >= 0 ? " sel" : "";
    html += '<span class="grp' + sel + '"><b class="tag n">' + esc(group.id) + "</b>";
    html += marksHtml(group.ps, false, compact) + "</span>";
  });
  if (rest > 0) {
    html += '<span class="grp rest n">+' + rest + "</span>";
  }
  if (floor.left.length > 0) {
    html += '<span class="grp lb">' + marksHtml(floor.left, true, compact) + "</span>";
  }
  return html;
}

/** Returns the marks of a group: the selected passenger first, at most SHOWN_MARKS marks and "+n";
 *  compact: only the count (with one mark for the left behind). ps: passenger records. left: true draws
 *  the left-behind mark, false the direction each wants to go. compact: as above. */
function marksHtml(ps, left, compact) {
  const mine = ps.filter((p) => p.first_id === ui.select);
  const others = ps.filter((p) => p.first_id !== ui.select);
  const ordered = mine.concat(others);
  let shown = SHOWN_MARKS;
  if (compact) {
    shown = left ? 1 : 0;
  }
  let html = "";
  for (const p of ordered.slice(0, shown)) {
    let symbol = "lb";
    if (!left) {
      symbol = p.dst > p.src ? "up" : "dn";
    }
    const sel = p.first_id === ui.select ? " sel" : "";
    html += '<svg class="p ' + symbol + sel + '" aria-hidden="true"><use href="#' + symbol + '"/></svg>';
  }
  if (compact) {
    html += '<span class="tally n">' + ps.length + "</span>";
  } else if (ps.length > SHOWN_MARKS) {
    html += '<span class="more n">+' + (ps.length - SHOWN_MARKS) + "</span>";
  }
  return html;
}

/** Writes one elevator's riders ("9/13"; the style keeps "9" alone on a slim shaft or a flat floor)
 *  and its load bar. e: the elevator's drawing. count: riders. chosen: it carries the selected request. */
function drawRiders(e, count, chosen) {
  if (count !== e.count) {
    e.count = count;
    e.cnt.innerHTML = count + "<small>/" + e.info.max_persons + "</small>";
    e.load.style.setProperty("--r", count / e.info.max_persons);
  }
  e.root.classList.toggle("sel", chosen);
}

/** Writes both panels' numbers (a missing one as a quiet dash with no unit), a check mark beside the
 *  better of each pair (checksOf), and each panel's stamp: the leader named, or the race tied, close
 *  or too early (leaderOf, holdLead). */
function drawNumbers() {
  for (const pan of ui.pans) {
    pan.shown = shownNumbers(pan.numbers);
    for (const box of pan.root.querySelectorAll(".v")) {
      const text = pan.shown[box.dataset.v];
      box.querySelector(".val").textContent = text;
      box.classList.toggle("none", text === NO_NUMBER);
    }
    pan.root.querySelector(".of").textContent = " / " + pan.numbers.total;
  }
  const two = ui.pans.length === 2;
  let lead = { lead: null, by: null, final: false };
  let checks = {};
  if (two) {
    const now = leaderOf(ui.pans[0].numbers, ui.pans[1].numbers, ui.t >= ui.end);
    lead = holdLead(ui.lead, now);
    checks = checksOf(ui.pans[0].shown, ui.pans[1].shown, lead);
  }
  ui.lead = lead.lead;
  ui.pans.forEach((pan, i) => {
    for (const [key] of BETTER) {
      pan.root.querySelector("[data-v=" + key + "]").classList.toggle("best", checks[key] === i);
    }
    drawStamp(pan, i, two, lead);
  });
}

/** Writes one panel's stamp (stampText); the leader's is the orange hand-written one.
 *  pan: the panel. i: its place. two: the race has two panels. lead: what holdLead gave. */
function drawStamp(pan, i, two, lead) {
  const stamp = pan.root.querySelector(".stamp");
  const named = lead.lead === i;
  stamp.textContent = stampText(lead, i, two);
  stamp.className = named ? "stamp lead hand" : "stamp q";
  pan.root.classList.toggle("lead", named);
}

// ---------------------------------------------------------------------------
// HELPERS: the side column (decision list and "Why this elevator?"; sim/page.py writes the comparison)
// ---------------------------------------------------------------------------

/** Returns the rows of the decision list, oldest first: one per request (an id at its time) of any run,
 *  with its record in each panel's run, null where that run never got that request then. */
function requestRows() {
  const rows = new Map();
  ui.pans.forEach((pan, i) => {
    for (const p of pan.run.passengers) {
      const key = p.id + "@" + p.t_req;
      if (!rows.has(key)) {
        rows.set(key, { id: p.id, t: p.t_req, recs: ui.pans.map(() => null) });
      }
      rows.get(key).recs[i] = p;
    }
  });
  return [...rows.values()].sort((a, b) => a.t - b.t);
}

/** Returns the place in ui.reqs of the first request with an id, or null. id: a request id, or null. */
function rowOf(id) {
  const k = ui.reqs.findIndex((row) => row.id === id);
  return k < 0 ? null : k;
}

/** Writes the decision list at the clock's time: the newest LIST_ROWS requests, then how many earlier
 *  ones it leaves out; "Why this elevator?" goes under the selected row. The page is touched only when
 *  the list changed. */
function drawList() {
  const count = upperBound(ui.reqs, ui.t, (row) => row.t);
  const oldest = Math.max(0, count - LIST_ROWS);
  let html = "";
  for (let k = count - 1; k >= oldest; k--) {
    html += rowHtml(ui.reqs[k], k);
  }
  if (oldest > 0) {
    html += '<p class="q end">' + tr("earlier", oldest) + "</p>";
  }
  if (html !== ui.listHtml) {
    ui.listHtml = html;
    $("list").innerHTML = html;
    placeWhy();
  }
}

/** Puts "Why this elevator?" right under the selected row, hidden while that row is not in the list
 *  (its request has not been made yet); the first time it shows, the list scrolls to show both. */
function placeWhy() {
  const list = $("list");
  const row = list.querySelector(".dr.on");
  ui.why.hidden = row === null;
  if (row === null) {
    list.append(ui.why);
    return;
  }
  row.after(ui.why);
  if (ui.follow) {
    ui.follow = false;
    const bottom = ui.why.offsetTop + ui.why.offsetHeight;
    const lowest = Math.max(list.scrollTop, bottom - list.clientHeight);
    list.scrollTop = Math.min(lowest, row.offsetTop);
  }
}

/** Returns one row of the decision list: the request's id, time and floors, then for each panel the
 *  elevator its method gave it (outlined: the simple method, filled: ours) and its state now.
 *  row: a row of ui.reqs. k: its place there. */
function rowHtml(row, k) {
  const p = row.recs.find((rec) => rec !== null);
  const on = k === ui.row ? " on" : "";
  let html = '<button type="button" class="dr' + on + '" data-k="' + k + '" data-id="' + esc(row.id) + '">';
  html += '<span class="n">' + esc(row.id) + "</span>";
  html += '<span class="n">' + clock(row.t) + "</span>";
  html += '<span class="n">' + p.src + ARROW + p.dst + "</span>";
  row.recs.forEach((rec, i) => {
    let cell = NO_NUMBER;
    if (rec !== null) {
      const mark = "m" + METHODS.indexOf(ui.pans[i].run.method);
      cell = '<b class="tag n ' + mark + '">' + esc(rec.elevator) + "</b> ";
      cell += '<span class="q">' + tr("p_" + passengerState(rec, ui.t)) + "</span>";
    }
    html += '<span class="m">' + cell + "</span>";
  });
  return html + "</button>";
}

/** Selects a row of the decision list: its passenger and the elevator each method gave it light up in
 *  both panels, and "Why this elevator?" opens under it. k: the row's place in ui.reqs, or null. */
function select(k) {
  ui.row = k;
  ui.select = null;
  if (k !== null) {
    ui.select = ui.reqs[k].recs.find((rec) => rec !== null).first_id;
  }
  ui.follow = k !== null;
  ui.pans.forEach(resetPanel);
  drawWhy();
}

/** Writes "Why this elevator?" for the selected row from our method's recorded explanation; a run that
 *  kept no explanation, or never got the request, says so in one line. */
function drawWhy() {
  if (ui.row === null) {
    return;
  }
  const row = ui.reqs[ui.row];
  let at = ui.pans.findIndex((pan) => pan.run.method === OURS);
  if (at < 0) {
    at = ui.pans.length - 1;
  }
  const p = row.recs[at];
  ui.why.querySelector("#why-id").textContent = row.id;
  let html = '<li class="q">' + tr(p === null ? "noReq" : "noWhy") + "</li>";
  if (p !== null && p.explain) {
    html = whyLines(p.explain);
  }
  ui.why.querySelector("#why-list").innerHTML = html;
}

/** Returns one line per candidate of an explanation: the elevator, own time + time added to others =
 *  cost, a bar of the two parts (solid: own, hatched: added; the longest line fills its bar), and a
 *  check mark on the chosen one; "no room" where the recording says so.
 *  explain: { chosen, candidates: [{ elevator_id, has_room, own_s, added_s, cost_s }] }. */
function whyLines(explain) {
  let top = Number.MIN_VALUE;  // never 0: a list of zero costs draws no bars
  for (const c of explain.candidates) {
    if (c.has_room && c.cost_s !== null) {
      top = Math.max(top, c.own_s + Math.max(c.added_s, 0));
    }
  }
  let html = "";
  for (const c of explain.candidates) {
    const on = c.elevator_id === explain.chosen;
    html += "<li" + (on ? ' class="on"' : "") + '><b class="n">' + esc(c.elevator_id) + "</b>";
    if (!c.has_room || c.cost_s === null) {
      const empty = c.has_room ? NO_NUMBER : tr("noRoom");
      html += '<span class="q wide">' + empty + "</span>";
    } else {
      const own = (c.own_s * PERCENT / top).toFixed(1);
      const added = (Math.max(c.added_s, 0) * PERCENT / top).toFixed(1);
      html += whyFormula(c);
      html += '<span class="wb"><i style="--w:' + own + '%"></i><i class="h" style="--w:' + added + '%"></i></span>';
    }
    html += (on ? CHECK : "<span></span>") + "</li>";
  }
  return html;
}

/** Returns "own + added = cost" in tenths of a second. The cost is written as the sum of the two terms
 *  as they are shown, so every line adds up; it differs from the recorded cost by less than 0.1 s.
 *  c: one candidate of the explanation. */
function whyFormula(c) {
  const own = Math.round(c.own_s * TENTHS);
  const added = Math.round(c.added_s * TENTHS);
  let sign = " + ";
  if (added < 0) {
    sign = " " + MINUS + " ";
  }
  const sum = (own + added) / TENTHS;
  let text = (own / TENTHS).toFixed(1) + sign + (Math.abs(added) / TENTHS).toFixed(1);
  text += " = " + sum.toFixed(1);
  return '<span class="n f">' + text + "</span>";
}

// ---------------------------------------------------------------------------
// HELPERS: the tour (?tour=1), the script of the video
// ---------------------------------------------------------------------------

/** Plays the steps of the tour that are due: a step plays once its at_s seconds of real time have
 *  passed since the tour's first frame. now: the frame's time, ms. */
function playTour(now) {
  const tour = ui.tour;
  if (tour.start === null) {
    tour.start = now;
  }
  const passed = (now - tour.start) / MS_PER_S;
  while (tour.next < tour.steps.length && tour.steps[tour.next].at_s <= passed) {
    const step = tour.steps[tour.next];
    tour.next += 1;
    playStep(step);
  }
}

/** Does what one step of the tour says, in this order: pick a race, set the speed, move the clock,
 *  play or pause, select a request (null: none), show a caption (null: none). step: the step, with any
 *  of "scenario", "speed", "time_s", "play", "select", "caption" (sim/page.py). */
function playStep(step) {
  if (step.scenario !== undefined) {
    pickScenario(step.scenario);
  }
  if (step.speed !== undefined) {
    setSpeed(step.speed);
  }
  if (step.time_s !== undefined) {
    jump(step.time_s);
  }
  if (step.play !== undefined) {
    setPlay(step.play);
  }
  if (step.select !== undefined) {
    select(rowOf(step.select));
  }
  if (step.caption !== undefined) {
    ui.caption = step.caption;
    drawCaption();
  }
}

/** Writes the tour's caption in the page's language; the line is there only while a tour plays. */
function drawCaption() {
  $("cap").hidden = ui.tour === null;
  let text = "";
  if (ui.caption !== null) {
    text = ui.caption[ui.lang === 0 ? "he" : "en"];
  }
  $("cap").textContent = text;
}

// ---------------------------------------------------------------------------
// HELPERS: controls and start
// ---------------------------------------------------------------------------

/** Starts or stops playing, and shows it on the play button. on: true plays. */
function setPlay(on) {
  ui.play = on;
  $("play").classList.toggle("on", on);
  $("play").setAttribute("aria-label", tr(on ? "pause" : "play"));
  $("play").title = tr(on ? "pause" : "play");
}

/** Sets the speed and shows which speed button is pressed. speed: simulated seconds per real second. */
function setSpeed(speed) {
  ui.speed = speed;
  for (const button of document.querySelectorAll(".speeds button")) {
    button.setAttribute("aria-pressed", String(Number(button.value) === speed));
  }
}

/** Toggles playing; at the end it plays again from the start. */
function togglePlay() {
  if (!ui.play && ui.t >= ui.end) {
    jump(0);
  }
  setPlay(!ui.play);
}

/** Moves the clock to a time and redraws everything there, the leader too: the page forgets the one it
 *  showed, so a moment shows the same whatever was shown before. t: seconds; kept inside the run, and
 *  the scrubber's end (the input keeps 12 digits) is the run's true end. */
function jump(t) {
  ui.t = Math.min(Math.max(t, 0), ui.end);
  if (ui.end - ui.t < SCRUB_SNAP_S) {
    ui.t = ui.end;
  }
  ui.lead = null;
  ui.pans.forEach(resetPanel);
}

/** Plays or pauses on the space key, except in the race picker (where space opens the list). On keyup
 *  too the default is stopped: a focused button would take the space as a click. event: the key event. */
function onSpace(event) {
  if (event.code !== "Space" || event.target.tagName === "SELECT") {
    return;
  }
  event.preventDefault();
  if (event.type === "keydown" && !event.repeat) {
    togglePlay();
  }
}

/** Connects the controls: language, scenario, play, speeds, scrubber, the list, space for play, and a
 *  new measure after a resize. */
function bindControls() {
  for (const button of document.querySelectorAll(".lang button")) {
    button.addEventListener("click", () => setLang(button.value === "he" ? 0 : 1));
  }
  for (const button of document.querySelectorAll(".speeds button")) {
    button.addEventListener("click", () => setSpeed(Number(button.value)));
  }
  $("pick").addEventListener("change", () => pickScenario($("pick").value));
  $("list").addEventListener("click", (event) => {
    const row = event.target.closest("[data-k]");
    if (row === null) {
      return;
    }
    const k = Number(row.dataset.k);
    select(k === ui.row ? null : k);
  });
  $("why-x").addEventListener("click", () => select(null));
  $("play").addEventListener("click", togglePlay);
  $("scrub").addEventListener("input", () => jump(Number($("scrub").value)));
  document.addEventListener("keydown", onSpace);
  document.addEventListener("keyup", onSpace);
  window.addEventListener("resize", measure);
}

/** Starts the page: reads the data block, fills the picker, draws the first race (the data's "first",
 *  else the first one), starts the loop. The address may say ?lang=en, ?s=SCENARIO (which race),
 *  ?r=REQUEST (a request to select) and ?tour=1 (play the data's tour, for the video). */
function boot() {
  const block = JSON.parse($("data").textContent);
  const query = new URLSearchParams(location.search);
  ui.lang = query.get("lang") === "en" ? 1 : 0;
  if (block !== null) {
    Object.assign(TEXTS, block.texts);
  }
  if (block === null || block.format !== DATA_FORMAT || block.scenarios.length === 0) {
    $("race").textContent = tr("noData");
    return;
  }
  ui.data = block;
  ui.why = $("why");
  if (query.get("tour") === "1" && Array.isArray(block.tour)) {
    ui.tour = { steps: block.tour, next: 0, start: null };
    document.body.classList.add("tour");  // before the first measure: the sheet leaves room for the caption
  }
  for (const scenario of block.scenarios) {
    $("pick").add(new Option(scenario.name, scenario.name));
  }
  bindControls();
  pickScenario(query.get("s") || block.first);
  select(rowOf(query.get("r")));
  document.fonts.ready.then(measure);
  requestAnimationFrame((now) => {
    ui.now = now;
    frame(now);
  });
}

if (typeof module === "object" && module.exports) {
  module.exports = {
    makeLeg,
    legAt,
    positionAt,
    prepare,
    passengerState,
    liveNumbers,
    shownNumbers,
    leaderOf,
    holdLead,
    stampText,
    checksOf,
    whyLines,
    TEXTS,
  };
} else {
  boot();
}
