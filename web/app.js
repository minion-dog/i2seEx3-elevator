/* The race page's script (milestone M3): replays two recorded runs of the same requests side by side.
   It only draws what the recordings say. The one rule of the elevator world it holds is the motion
   formula of BUILD_SPEC section 3, written in the same order of operations as sim/motion.py.
   In a browser it starts by itself and reads the page's data block (format 1, see sim/page.py).
   In Node, require("web/app.js") returns the pure functions for the tests (tests/web/pure.js) and
   nothing else happens. sim/page.py puts this file into the page; there is nothing to build. */
"use strict";

// ---------------------------------------------------------------------------
// CONSTANTS
// ---------------------------------------------------------------------------

const DATA_FORMAT = 1;            // the only data block format this script reads (sim/page.py)
const METHODS = ["nearest_elevator", "least_added_time"];  // the panels of the race, in this order
const TOO_EARLY = 5;              // the leader is named once both runs have this many passengers arrived
const SHOWN_MARKS = 3;            // direction marks per waiting group before "+n" (panel must-fix)
const NARROW_FROM = 5;            // from this many elevators on, the box shows the count only
const START_SPEED = 10;           // simulated seconds per real second when the page opens
const MAX_FRAME_S = 0.25;         // the most real time one frame plays, seconds (after a hidden tab)
const TICK_STEPS_S = [5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600];  // ruler label steps, s
const MAX_TICKS = 8;              // at most this many labels on the ruler
const MINOR_TICKS = 5;            // small ticks per labelled step
const LAST_LABEL = 0.92;          // no ruler label after this share of the run: it would run into the clock
const SECONDS_PER_MINUTE = 60;    // for the clock
const LRI = "⁦";             // starts a left-to-right island inside Hebrew text
const PDI = "⁩";             // ends it
const NO_NUMBER = "–";            // a number that does not exist yet
const LIST_ROWS = 30;             // rows the decision list keeps in the page, newest first (panel must-fix)
const OURS = "least_added_time";  // the method whose recorded explanation "Why this elevator?" shows
const ARROW = " → ";              // between the two floors of a request, inside a left-to-right island
const MINUS = "−";                // the minus sign of a formula or a change
const BETTER = [["mean_total", -1], ["arrived", 1], ["mean_wait", -1], ["max_wait", -1], ["left", -1]];  // +1: more is better
const TEXTS = {                   // every text of the page: [Hebrew, English]
  title: ["מעלית חכמה", "Smart elevator"],
  scenario: ["תרחיש", "Scenario"],
  allocator: ["המקצה: ", "Allocator: "],
  k_c_standin: ["קוד ה-C, שנבנה במחשב הזה", "the C code, built on this PC"],
  k_twin: ["התאום בפייתון", "the Python twin"],
  k_tcp: ["מקצה שמאזין ברשת", "an allocator on the network"],
  recorded: ["הרצה מוקלטת: נעשתה במחשב הבנייה בתאריך ", "A recorded run, made on the build machine on "],
  noData: ["אין בדף הזה הקלטות של הרצות.", "This page holds no recorded runs."],
  m_nearest_elevator: ["המעלית הקרובה", "Nearest elevator"],
  s_nearest_elevator: ["השיטה הפשוטה", "the simple method"],
  m_least_added_time: ["הכי פחות זמן נוסף", "Least added time"],
  s_least_added_time: ["השיטה שלנו", "our method"],
  meanTotal: ["זמן כולל ממוצע", "mean total time"],
  s: ["שנ׳", "s"],
  arrived: ["הגיעו ליעד", "arrived"],
  meanWait: ["המתנה ממוצעת", "mean waiting"],
  maxWait: ["המתנה הכי ארוכה", "longest waiting"],
  left: ["נשארו בחוץ", "left behind"],
  ahead: ["מובילה ב-{} שנ׳", "ahead by {} s"],
  behind: ["מאחור ב-{} שנ׳", "behind by {} s"],
  even: ["שוויון", "level"],
  early: ["מוקדם מדי לדעת", "too early to tell"],
  floors: ["{} קומות", "{} floors"],
  lobby: ["לובי", "lobby"],
  st_up: ["עולה", "up"],
  st_down: ["יורדת", "down"],
  st_opening: ["נפתחת", "opens"],
  st_open: ["דלתות פתוחות", "doors open"],
  st_closing: ["נסגרת", "closes"],
  st_idle: ["פנויה", "idle"],
  st_out: ["לא פעילה", "out of use"],
  keyWait: ["ממתין, לעלות או לרדת", "waiting, up or down"],
  keyTag: ["המעלית שהוקצתה לו", "the elevator it was given"],
  keyLeft: ["נשאר בחוץ: המעלית הייתה מלאה", "left behind: the elevator was full"],
  keySkip: ["קומה שהמעלית לא עוצרת בה", "a floor the elevator does not stop at"],
  keyEl: ["מעלית {}, ובה {} נוסעים מתוך {}", "elevator {} with {} of {} riding"],
  speed: ["מהירות", "speed"],
  play: ["נגן", "play"],
  pause: ["השהה", "pause"],
  decisions: ["החלטות", "Decisions"],
  newest: ["החדשה למעלה", "newest first"],
  request: ["בקשה", "request"],
  time: ["זמן", "time"],
  fromTo: ["קומות", "floors"],
  simple: ["פשוטה", "simple"],
  ours: ["שלנו", "ours"],
  p_waiting: ["ממתין", "waiting"],
  p_left: ["נשאר בחוץ", "left behind"],
  p_gone: ["ביקש שוב", "asked again"],
  p_riding: ["בנסיעה", "riding"],
  p_arrived: ["הגיע", "arrived"],
  earlier: ["ועוד {} בקשות מוקדמות יותר", "and {} earlier requests"],
  why: ["למה המעלית הזאת?", "Why this elevator?"],
  whyHow: ["הזמן של הנוסע + הזמן שנוסף לאחרים = מחיר, שנ׳", "own time + time added to others = cost, s"],
  chosen: ["נבחרה", "chosen"],
  noRoom: ["אין מקום", "no room"],
  noWhy: ["ההרצה הזאת לא שמרה את הסיבות.", "This run did not record the reasons."],
  noReq: ["השיטה שלנו לא קיבלה את הבקשה הזאת.", "Our method never got this request."],
  close: ["סגירה", "close"],
  cmp: ["השוואה", "Comparison"],
  cmpSub: ["זמן כולל ממוצע (ההרצה הגרועה), שנ׳", "mean total time (worst run), s"],
  noCmp: ["בדף הזה אין טבלת השוואה.", "This page has no comparison table."],
  verdict: ["השיטה שלנו מהירה לפחות כמו הפשוטה ב-{} מתוך {} סוגי עומס.",
    "Our method is at least as fast as the simple one on {} of {} kinds of traffic."],
  p_morning_up: ["עומס בוקר", "morning rush"],
  p_lunch: ["הפסקת צהריים", "lunch break"],
  p_afternoon_down: ["סוף יום העבודה", "end of the working day"],
  p_mixed: ["תנועה מעורבת", "mixed traffic"],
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
  const seg = track[Math.max(0, upperBound(track, t, (piece) => piece.t0) - 1)];
  if (seg.kind !== "move") {
    return { x: seg.floor, kind: t >= seg.t1 ? "idle" : seg.kind, seg: seg };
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
 *  behind: the closing start of the stop that released them, read from the stops), the run gets
 *  total (passengers, by first id) and times (every moment something changes for a passenger).
 *  run: the content of one recording.json; it is extended, not copied. */
function prepare(run) {
  const closing = new Map();
  for (const stop of run.stops) {
    closing.set(stop.elevator + "|" + stop.floor + "|" + stop.closed_s, stop.closing_s);
  }
  const firsts = new Set();
  run.times = [];
  for (const p of run.passengers) {
    firsts.add(p.first_id);
    const key = p.elevator + "|" + p.src + "|" + p.left_s;
    p.leftFrom = p.left_s === null ? null : closing.has(key) ? closing.get(key) : p.left_s;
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
    return t >= p.left_s ? "gone" : t >= p.leftFrom ? "left" : "waiting";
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
      maxWait = maxWait === null || wait > maxWait ? wait : maxWait;
    }
    if (p.leftFrom !== null && p.leftFrom <= t) {
      left.add(p.first_id);
    }
  }
  const meanTotal = arrived > 0 ? totalSum / arrived : null;
  const meanWait = picked > 0 ? waitSum / picked : null;
  const numbers = { total: run.total, arrived: arrived, mean_total: meanTotal, mean_wait: meanWait };
  return Object.assign(numbers, { max_wait: maxWait, left: left.size });
}

/** Returns which run leads: { lead: 0 or 1 (the lower mean total time), -1 (level at one decimal),
 *  or null (too early: fewer than TOO_EARLY arrived in a run), by: seconds apart }. a, b: liveNumbers. */
function leaderOf(a, b) {
  if (a.arrived < TOO_EARLY || b.arrived < TOO_EARLY) {
    return { lead: null, by: null };
  }
  const diff = a.mean_total - b.mean_total;
  const by = Math.abs(diff);
  if (by.toFixed(1) === "0.0") {
    return { lead: -1, by: by };
  }
  return { lead: diff < 0 ? 0 : 1, by: by };
}

// ---------------------------------------------------------------------------
// HELPERS: texts
// ---------------------------------------------------------------------------

const ui = {  // the state of the page: language, data, the race on screen, the clock, the selection
  lang: 0, data: null, pans: [], t: 0, end: 0, speed: START_SPEED, play: true, last: 0, dirty: true,
  select: null, clockText: "", reqs: [], row: null, listHtml: null, tour: null, caption: null,
};

/** Returns a text in the page's language, each {} replaced by the next value as a left-to-right island;
 *  an unknown key (a method this page has no name for) is shown as it is. key: a key of TEXTS.
 *  values: what goes into the {} marks, in order. */
function tr(key, ...values) {
  let text = (TEXTS[key] || [key, key])[ui.lang];
  for (const value of values) {
    text = text.replace("{}", LRI + value + PDI);
  }
  return text;
}

/** Returns text safe inside HTML. text: any text from the data (an id, a title). */
function esc(text) {
  return String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

/** Returns seconds with one decimal, or NO_NUMBER. value: seconds or null. */
function seconds(value) {
  return value === null ? NO_NUMBER : value.toFixed(1);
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

/** Switches every text and the direction of the page to a language. lang: 0 Hebrew, 1 English. */
function setLang(lang) {
  const code = lang === 0 ? "he" : "en";
  ui.lang = lang;
  document.documentElement.lang = code;
  document.documentElement.dir = lang === 0 ? "rtl" : "ltr";
  document.title = tr("title");
  for (const el of document.querySelectorAll("[data-t]")) {
    el.textContent = tr(el.dataset.t, ...(el.dataset.v ? el.dataset.v.split(" ") : []));
  }
  for (const button of document.querySelectorAll(".lang button")) {
    button.setAttribute("aria-pressed", String(button.value === code));
  }
  for (const option of $("pick").options) {
    const title = ui.data.scenarios[option.index].title || {};
    option.textContent = title[code] || title.en || option.value;
  }
  const info = allocatorInfo();
  const named = TEXTS["k_" + info.kind] === undefined ? info.kind : tr("k_" + info.kind);
  $("alloc").textContent = tr("allocator") + (lang === 1 && info.why ? info.why : named);
  $("alloc").title = info.why || "";
  $("rec").hidden = !ui.data.recorded;
  $("rec").textContent = ui.data.recorded ? tr("recorded") + LRI + ui.data.recorded.date + PDI : "";
  for (const pan of ui.pans) {
    pan.dim.textContent = tr("floors", pan.floors.length);
    pan.idx = -1;
    pan.els.forEach((e) => (e.word = null));
  }
  setPlay(ui.play);
  ui.dirty = true;
  drawWhy();
  drawCmp();
  drawCaption();
}

/** Returns which allocator answered: { kind, why }, from the run info, else from the first recording. */
function allocatorInfo() {
  if (ui.data.run_info && ui.data.run_info.allocator) {
    return ui.data.run_info.allocator;
  }
  const runs = ui.data.scenarios[0].runs;
  return runs[Object.keys(runs)[0]].allocator;
}

// ---------------------------------------------------------------------------
// HELPERS: building the race (once per scenario)
// ---------------------------------------------------------------------------

/** Draws the race of one scenario: a panel per method, the ruler, the clock at 0.
 *  name: the scenario's name; an unknown name takes the first scenario. */
function pickScenario(name) {
  const scenario = ui.data.scenarios.find((item) => item.name === name) || ui.data.scenarios[0];
  $("pick").value = scenario.name;
  ui.pans.forEach((pan) => pan.root.remove());
  const others = Object.keys(scenario.runs).filter((m) => !METHODS.includes(m));
  const methods = METHODS.filter((m) => scenario.runs[m] !== undefined).concat(others);
  ui.pans = methods.map((m, index) => buildPanel(scenario.runs[m], index));
  ui.reqs = requestRows();
  ui.row = null;
  ui.select = null;
  $("race").style.setProperty("--pans", ui.pans.length);
  ui.end = Math.max(...ui.pans.map((pan) => pan.run.end_time_s));
  ui.t = 0;
  $("scrub").max = ui.end;
  $("end").textContent = "/ " + clock(ui.end);
  buildRuler();
  setLang(ui.lang);
}

/** Returns one panel, drawn into the race: header, building, numbers. run: a recording.json content.
 *  index: its place, 0 first. */
function buildPanel(run, index) {
  if (run.total === undefined) {
    prepare(run);
  }
  const root = $("pan-t").content.firstElementChild.cloneNode(true);
  const floors = run.building.floors;
  const pan = { run: run, root: root, floors: floors, low: floors[0], idx: -1, rows: [], html: [], els: [] };
  pan.dim = root.querySelector(".dim span");
  root.style.setProperty("--n", floors.length);
  root.style.setProperty("--e", run.elevators.length);
  root.classList.toggle("narrow", run.elevators.length >= NARROW_FROM);
  root.querySelector(".mk").textContent = String(index + 1);
  root.querySelector(".mk").classList.add("m" + METHODS.indexOf(run.method));
  root.querySelector(".mname").dataset.t = "m_" + run.method;
  root.querySelector(".msub").dataset.t = "s_" + run.method;
  const lobby = lobbyOf(run.building);
  for (let f = floors.length - 1; f >= 0; f--) {
    const label = floors[f] === lobby ? ' class="lobby"' : floors[f] < lobby ? ' class="under"' : "";
    const word = floors[f] === lobby ? '<span data-t="lobby"></span>' : "";
    const html = "<span" + label + '><span class="n">' + floors[f] + "</span>" + word + "</span>";
    root.querySelector(".lvl").insertAdjacentHTML("beforeend", html);
    pan.rows[f] = document.createElement("div");
    pan.rows[f].className = "row";
    root.querySelector(".land").append(pan.rows[f]);
  }
  for (const el of run.elevators) {
    pan.els.push(buildShaft(pan, el, root.querySelector(".core")));
  }
  $("race").insertBefore(root, $("race").querySelector(".key"));
  return pan;
}

/** Returns the lobby floor of a building: lobby_floor, else the lowest floor at or above 0, else the
 *  lowest floor (the same reading as scenarios/README.md). building: the recording's building. */
function lobbyOf(building) {
  if (building.lobby_floor !== null && building.lobby_floor !== undefined) {
    return building.lobby_floor;
  }
  const above = building.floors.filter((f) => f >= 0);
  return above.length > 0 ? above[0] : building.floors[0];
}

/** Returns one elevator's shaft, drawn into the core: bubble, the floors it skips, its box, its state.
 *  pan: the panel. el: the elevator record. core: the core element. */
function buildShaft(pan, el, core) {
  const root = $("shaft-t").content.firstElementChild.cloneNode(true);
  const e = { info: el, track: pan.run.tracks[el.id], root: root, y: null, o: null, word: null, count: null };
  e.box = root.querySelector(".el");
  e.st = root.querySelector(".st");
  e.cnt = root.querySelector(".cnt");
  e.load = root.querySelector(".load");
  root.querySelector(".bub").textContent = el.id;
  root.querySelector(".eid").textContent = el.id;
  root.classList.toggle("out", !el.in_service);
  pan.floors.forEach((floor, f) => {
    if (!el.floors.includes(floor)) {
      const bottom = (f * 100 / pan.floors.length) + "%";
      root.insertAdjacentHTML("afterbegin", '<i class="skip" style="bottom:' + bottom + '"></i>');
    }
  });
  core.append(root);
  return e;
}

/** Draws the ruler under the scrubber: labels at the smallest round step that gives at most MAX_TICKS,
 *  and MINOR_TICKS small ticks per step. */
function buildRuler() {
  const step = TICK_STEPS_S.find((s) => ui.end / s <= MAX_TICKS) || TICK_STEPS_S[TICK_STEPS_S.length - 1];
  let html = "";
  for (let at = 0; at <= ui.end * LAST_LABEL; at += step) {
    html += '<span style="left:' + (at * 100 / ui.end) + '%">' + clock(at) + "</span>";
  }
  $("ruler").innerHTML = html;
  $("ruler").style.setProperty("--minor", (step / MINOR_TICKS) * 100 / ui.end + "%");
}

// ---------------------------------------------------------------------------
// HELPERS: drawing (every frame: transforms, a few classes and texts; the rest only on events)
// ---------------------------------------------------------------------------

/** Plays one frame: moves the clock when playing, then draws what changed. now: rAF time, ms. */
function frame(now) {
  if (ui.tour !== null) {
    playTour(now);
  }
  const step = Math.min((now - ui.last) / 1000, MAX_FRAME_S);
  ui.last = now;
  if (ui.play) {
    ui.t = Math.min(ui.t + step * ui.speed, ui.end);
    ui.dirty = true;
    if (ui.t >= ui.end) {
      setPlay(false);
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
    pan.els.forEach((e) => drawElevator(pan, e));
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
  $("fill").style.transform = "scaleX(" + (ui.end > 0 ? ui.t / ui.end : 0) + ")";
}

/** Moves one elevator's box (a transform of one floor-high box), opens its doors, names its state.
 *  pan: the panel. e: the elevator's drawing. */
function drawElevator(pan, e) {
  const at = positionAt(e.track, e.info, ui.t);
  const y = (at.x - pan.low) * -100;  // in % of the box, which is one floor high
  if (y !== e.y) {
    e.y = y;
    e.box.style.transform = "translateY(" + y + "%)";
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
  let word = at.kind;
  if (!e.info.in_service) {
    word = "out";
  } else if (at.kind === "move") {
    word = at.seg.target > at.seg.x0 ? "up" : "down";
  }
  if (word !== e.word) {
    e.word = word;
    e.st.textContent = tr("st_" + word);
    e.box.className = "el " + (word === "out" || word === "idle" ? word : at.kind === "move" ? "go" : "stop");
  }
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
  floors.forEach((floor, f) => {
    const html = landingHtml(pan, floor);
    if (html !== pan.html[f]) {
      pan.html[f] = html;
      pan.rows[f].innerHTML = html;
    }
  });
  pan.els.forEach((e, i) => drawRiders(pan, e, riders[i], chosen === i));
  pan.numbers = liveNumbers(pan.run, ui.t);
}

/** Returns the marks of one floor: per elevator a group (its tag, at most SHOWN_MARKS direction marks,
 *  then "+n"), then the passengers left behind. They are written backwards: the row lays them out from
 *  the shafts outward, so a crowded floor hides the groups farthest from the shafts, never the
 *  left-behind mark. pan: the panel. floor: { groups, left } of that floor. */
function landingHtml(pan, floor) {
  let html = "";
  if (floor.left.length > 0) {
    html += '<span class="grp lb">' + marksHtml(floor.left, true) + "</span>";
  }
  for (let i = floor.groups.length - 1; i >= 0; i--) {
    const group = floor.groups[i].sort((a, b) => (b.first_id === ui.select) - (a.first_id === ui.select));
    if (group.length > 0) {
      const mine = group[0].first_id === ui.select ? " sel" : "";
      html += '<span class="grp' + mine + '"><b class="tag n">' + esc(pan.els[i].info.id) + "</b>";
      html += marksHtml(group, false) + "</span>";
    }
  }
  return html;
}

/** Returns at most SHOWN_MARKS marks of passengers and "+n" for the rest. group: passenger records.
 *  left: true draws them as left behind, false by the direction they want to go. */
function marksHtml(group, left) {
  let html = "";
  for (const p of group.slice(0, SHOWN_MARKS)) {
    const symbol = left ? "lb" : p.dst > p.src ? "up" : "dn";
    const mine = p.first_id === ui.select ? " sel" : "";
    html += '<svg class="p ' + symbol + mine + '" aria-hidden="true"><use href="#' + symbol + '"/></svg>';
  }
  if (group.length > SHOWN_MARKS) {
    html += '<span class="more n">+' + (group.length - SHOWN_MARKS) + "</span>";
  }
  return html;
}

/** Writes one elevator's riders ("9/13" when the shaft is wide, else "9") and its load bar.
 *  pan: the panel. e: the elevator's drawing. count: riders. chosen: it carries the selected request. */
function drawRiders(pan, e, count, chosen) {
  if (count !== e.count) {
    e.count = count;
    const narrow = pan.els.length >= NARROW_FROM;
    e.cnt.innerHTML = count + (narrow ? "" : "<small>/" + e.info.max_persons + "</small>");
    e.load.style.setProperty("--r", count / e.info.max_persons);
  }
  e.root.classList.toggle("sel", chosen);
}

/** Writes both panels' numbers, a check mark beside the better of each pair (the mean total time only
 *  once a leader can be named), and the leader's stamp with a quiet note on the other panel. */
function drawNumbers() {
  for (const pan of ui.pans) {
    const n = pan.numbers;
    pan.shown = { mean_total: seconds(n.mean_total), mean_wait: seconds(n.mean_wait), max_wait: seconds(n.max_wait) };
    Object.assign(pan.shown, { arrived: String(n.arrived), left: String(n.left) });
    for (const box of pan.root.querySelectorAll("[data-v]")) {
      box.querySelector("span").textContent = pan.shown[box.dataset.v];
    }
    pan.root.querySelector(".of").textContent = "/ " + n.total;
  }
  const two = ui.pans.length === 2;
  const lead = two ? leaderOf(ui.pans[0].numbers, ui.pans[1].numbers) : { lead: null, by: null };
  for (const [key, sign] of BETTER) {
    let best = null;
    const known = two && (key !== "mean_total" || lead.lead !== null);
    if (known && ui.pans[0].shown[key] !== NO_NUMBER && ui.pans[1].shown[key] !== NO_NUMBER) {
      const diff = (Number(ui.pans[1].shown[key]) - Number(ui.pans[0].shown[key])) * sign;
      best = diff > 0 ? 1 : diff < 0 ? 0 : null;
    }
    ui.pans.forEach((pan, i) => pan.root.querySelector("[data-v=" + key + "]").classList.toggle("best", best === i));
  }
  ui.pans.forEach((pan, i) => {
    const stamp = pan.root.querySelector(".stamp");
    let text = two ? tr("early") : "";
    if (lead.lead === -1) {
      text = tr("even");
    } else if (lead.lead !== null) {
      text = tr(lead.lead === i ? "ahead" : "behind", lead.by.toFixed(1));
    }
    stamp.textContent = text;
    stamp.className = "stamp" + (lead.lead === i ? " lead hand" : "");
    pan.root.classList.toggle("lead", lead.lead === i);
  });
}

// ---------------------------------------------------------------------------
// HELPERS: the side column (decision list, "Why this elevator?", comparison) and the tour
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

/** Writes the decision list at the clock's time: the newest LIST_ROWS requests, then how many earlier
 *  ones it leaves out. The page is touched only when the list changed. */
function drawList() {
  const count = upperBound(ui.reqs, ui.t, (row) => row.t);
  let html = "";
  for (let k = count - 1; k >= Math.max(0, count - LIST_ROWS); k--) {
    html += rowHtml(ui.reqs[k], k);
  }
  if (count > LIST_ROWS) {
    html += '<p class="q end">' + tr("earlier", count - LIST_ROWS) + "</p>";
  }
  if (html !== ui.listHtml) {
    ui.listHtml = html;
    $("list").innerHTML = html;
  }
}

/** Returns one row of the decision list: the request's id, time and floors, then for each panel the
 *  elevator its method gave it (outlined: the simple method, filled: ours) and its state now.
 *  row: a row of ui.reqs. k: its place there. */
function rowHtml(row, k) {
  const p = row.recs.find((rec) => rec !== null);
  let html = '<button type="button" class="dr' + (k === ui.row ? " on" : "") + '" data-k="' + k + '" data-id="';
  html += esc(row.id) + '"><span class="n">' + esc(row.id) + '</span><span class="n">' + clock(row.t);
  html += '</span><span class="n">' + p.src + ARROW + p.dst + "</span>";
  row.recs.forEach((rec, i) => {
    let cell = NO_NUMBER;
    if (rec !== null) {
      cell = '<b class="tag n m' + METHODS.indexOf(ui.pans[i].run.method) + '">' + esc(rec.elevator) + "</b> ";
      cell += '<span class="q">' + tr("p_" + passengerState(rec, ui.t)) + "</span>";
    }
    html += '<span class="m">' + cell + "</span>";
  });
  return html + "</button>";
}

/** Returns the place in ui.reqs of the first request with an id, or null. id: a request id, or null. */
function rowOf(id) {
  const k = ui.reqs.findIndex((row) => row.id === id);
  return k < 0 ? null : k;
}

/** Selects a row of the decision list: its passenger and the elevator each method gave it light up in
 *  both panels, and "Why this elevator?" opens. k: the row's place in ui.reqs, or null to clear. */
function select(k) {
  ui.row = k;
  ui.select = k === null ? null : ui.reqs[k].recs.find((rec) => rec !== null).first_id;
  ui.pans.forEach((pan) => (pan.idx = -1));
  ui.dirty = true;
  drawWhy();
}

/** Writes "Why this elevator?" for the selected row from our method's recorded explanation (hidden with
 *  no row selected); a run that kept no explanation says so in one line. */
function drawWhy() {
  $("why").hidden = ui.row === null;
  if (ui.row === null) {
    return;
  }
  const row = ui.reqs[ui.row];
  const at = ui.pans.findIndex((pan) => pan.run.method === OURS);
  const p = row.recs[at < 0 ? ui.pans.length - 1 : at];
  $("why-id").textContent = row.id;
  let html = '<li class="q">' + tr(p === null ? "noReq" : "noWhy") + "</li>";
  if (p !== null && p.explain) {
    html = whyLines(p.explain);
  }
  $("why-list").innerHTML = html;
}

/** Returns one line per candidate of an explanation: own time + time added to others = cost; the chosen
 *  one marked; "no room" where the recording says so.
 *  explain: { chosen, candidates: [{ elevator_id, has_room, own_s, added_s, cost_s }] }. */
function whyLines(explain) {
  let html = "";
  for (const c of explain.candidates) {
    const on = c.elevator_id === explain.chosen;
    html += "<li" + (on ? ' class="on"' : "") + '><b class="n">' + esc(c.elevator_id) + "</b>";
    if (!c.has_room || c.cost_s === null) {
      html += '<span class="q">' + (c.has_room ? NO_NUMBER : tr("noRoom")) + "</span>";
    } else {
      const sign = c.added_s < 0 ? " " + MINUS + " " : " + ";
      html += '<span class="n f">' + c.own_s.toFixed(1) + sign + Math.abs(c.added_s).toFixed(1) + " = ";
      html += c.cost_s.toFixed(1) + "</span>";
    }
    html += "<span>" + (on ? '<svg class="i" aria-hidden="true"><use href="#ok"/></svg> ' + tr("chosen") : "");
    html += "</span></li>";
  }
  return html;
}

/** Writes the comparison from the page's table (out/comparison.json): per building and kind of traffic,
 *  each method's mean total time with a bar and its worst run, then the verdict sentence. */
function drawCmp() {
  const table = ui.data.comparison;
  if (!table || !Array.isArray(table.rows) || table.rows.length === 0) {
    $("cmp").innerHTML = '<li class="q none">' + tr("noCmp") + "</li>";
    return;
  }
  let html = "";
  const heads = table.methods.map((m, k) => '<span><b class="bub mk n m' + k + '">' + (k + 1) + "</b></span>");
  table.rows.forEach((row, i) => {
    if (i === 0 || row.building !== table.rows[i - 1].building) {
      html += '<li class="q"><span class="n">' + esc(row.building) + "</span>" + heads.join("") + "</li>";
    }
    html += cmpRow(row, table.methods);
  });
  $("cmp").innerHTML = html;
  $("verdict").textContent = tr("verdict", table.verdict.best_not_worse_on, table.verdict.profiles);
}

/** Returns one line of the comparison: the kind of traffic, then per method its mean total time and its
 *  worst run (a missing number is a dash) over a bar; the longer mean of the line fills its bar.
 *  row: a row of comparison.json. methods: the table's methods, the simple one first. */
function cmpRow(row, methods) {
  const top = Math.max(...methods.map((m) => row.mean_total_s[m] || 0));
  let html = "<li data-row><span>" + (TEXTS["p_" + row.profile] ? tr("p_" + row.profile) : esc(row.profile));
  html += "</span>";
  methods.forEach((m, i) => {
    const mean = row.mean_total_s[m] ?? null;
    html += '<span><b class="n">' + seconds(mean) + '</b> <small class="n">(';
    html += seconds((row.worst_mean_total_s || {})[m] ?? null) + ')</small><i class="bar' + (i === 0 ? " h" : "");
    html += '" style="--w:' + (top > 0 ? (mean || 0) * 100 / top : 0).toFixed(1) + '%"></i></span>';
  });
  return html + "</li>";
}

/** Plays the steps of the tour that are due (?tour=1 plays the data's "tour", for the video). A step may
 *  pick a scenario, set the speed, jump to a time, play or pause, select a request and show a caption.
 *  now: the frame's time, ms; the tour's clock starts at its first frame. */
function playTour(now) {
  const tour = ui.tour;
  tour.t0 = tour.t0 === null ? now : tour.t0;
  while (tour.next < tour.steps.length && tour.steps[tour.next].at_s * 1000 <= now - tour.t0) {
    const step = tour.steps[tour.next];
    tour.next += 1;
    for (const [key, does] of TOUR_STEPS) {
      if (step[key] !== undefined) {
        does(step[key]);
      }
    }
  }
}

/** Moves the clock to a time and redraws. t: seconds; kept inside the run. */
function jump(t) {
  ui.t = Math.min(Math.max(t, 0), ui.end);
  ui.dirty = true;
}

/** Shows a caption of the tour. caption: { he, en }, or null for none. */
function showCaption(caption) {
  ui.caption = caption;
  drawCaption();
}

/** Shows the tour's caption in the page's language; the line is there only while a tour plays. */
function drawCaption() {
  $("cap").hidden = ui.tour === null;
  $("cap").textContent = ui.caption ? ui.caption[ui.lang === 0 ? "he" : "en"] : "";
}

const TOUR_STEPS = [  // what a step of the tour can do, in the order it is done: [its key, the function]
  ["scenario", pickScenario],
  ["speed", setSpeed],
  ["time_s", jump],
  ["play", setPlay],
  ["select", (id) => select(rowOf(id))],
  ["caption", showCaption],
];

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
    ui.t = 0;
  }
  setPlay(!ui.play);
}

/** Connects the controls: language, scenario, play, speeds, scrubber, and space for play. */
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
    if (row !== null) {
      select(Number(row.dataset.k) === ui.row ? null : Number(row.dataset.k));
    }
  });
  $("why-x").addEventListener("click", () => select(null));
  $("play").addEventListener("click", togglePlay);
  $("scrub").addEventListener("input", () => jump(Number($("scrub").value)));
  for (const type of ["keydown", "keyup"]) {
    document.addEventListener(type, (event) => {
      if (event.code !== "Space" || event.target.tagName === "SELECT") {
        return;
      }
      event.preventDefault();  // on keyup: a focused button would otherwise take the space as a click
      if (type === "keydown" && !event.repeat) {
        togglePlay();
      }
    });
  }
}

/** Starts the page: reads the data block, fills the picker, draws the first race, starts the loop.
 *  The address may say ?lang=en, ?s=SCENARIO (which race), ?r=REQUEST (a request to select) and
 *  ?tour=1 (play the tour of the data, for the video). */
function boot() {
  const block = JSON.parse($("data").textContent);
  const query = new URLSearchParams(location.search);
  ui.lang = query.get("lang") === "en" ? 1 : 0;
  if (block === null || block.format !== DATA_FORMAT || block.scenarios.length === 0) {
    $("race").textContent = tr("noData");
    return;
  }
  ui.data = block;
  if (query.get("tour") === "1" && Array.isArray(block.tour)) {
    ui.tour = { steps: block.tour, next: 0, t0: null };
  }
  block.scenarios.forEach((scenario) => $("pick").add(new Option(scenario.name, scenario.name)));
  bindControls();
  setSpeed(START_SPEED);
  pickScenario(query.get("s"));
  select(rowOf(query.get("r")));
  requestAnimationFrame((now) => {
    ui.last = now;
    frame(now);
  });
}

if (typeof module === "object" && module.exports) {
  module.exports = { makeLeg, legAt, positionAt, prepare, passengerState, liveNumbers, leaderOf, TEXTS };
} else {
  boot();
}
