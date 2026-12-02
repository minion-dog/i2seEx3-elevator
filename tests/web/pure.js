/* Loads web/app.js in Node, with no browser, and answers one question about stored recordings.
   Used by tests/test_page.py (TC-WEB-9, TC-WEB-10, TC-WEB-20, TC-WEB-28, TC-WEB-29); it prints one JSON
   object. The page's texts (web/texts.json) are put into app.TEXTS first, as the page does at start.

   Run: node tests/web/pure.js ASK.json, where ASK.json is one of
     {"do": "positions", "recording": PATH, "times": {"E1": [seconds, ...], ...}}
         -> {"E1": [[position in floors, kind], ...], ...}
     {"do": "replay", "recordings": [PATH, PATH], "times": [seconds, ...]}
         -> {"runs": [{"states": [[state per passenger] per time], "numbers": [liveNumbers per time]}],
             "leaders": [leaderOf(first run, second run, the race is over) per time]}
     {"do": "leads", "recordings": [PATH, PATH], "times": [seconds, ascending]}
         -> [{"now": leaderOf, "shown": holdLead of the shown lead so far, "means": the two mean total
              times as shown, "stamps": the two panels' stamps, "check": the panel whose mean total time
              gets the check mark, or null} per time], played in order as the page plays
     {"do": "call", "fn": NAME, "args": [...]} -> what app[NAME](...args) returns
     {"do": "why", "recording": PATH} -> [{"id": request id, "html": whyLines of its explanation}]
     {"do": "texts"} -> the page's dictionary TEXTS: {key: [Hebrew, English]} */
"use strict";

const fs = require("fs");
const path = require("path");
const app = require(path.join(__dirname, "..", "..", "web", "app.js"));

/** Returns a parsed JSON file. file: its path. */
function readJson(file) {
  return JSON.parse(fs.readFileSync(file, "utf8"));
}

/** Returns the end of a race: the later end of its runs, seconds. runs: the prepared runs. */
function endOf(runs) {
  return Math.max(...runs.map((run) => run.end_time_s));
}

/** Returns each elevator's position and kind at its own sample times. ask: the request. */
function positions(ask) {
  const run = readJson(ask.recording);
  const out = {};
  for (const el of run.elevators) {
    out[el.id] = ask.times[el.id].map((t) => {
      const at = app.positionAt(run.tracks[el.id], el, t);
      return [at.x, at.kind];
    });
  }
  return out;
}

/** Returns every passenger's state, the live numbers and the leader at each sample time. ask: the request. */
function replay(ask) {
  const runs = ask.recordings.map((file) => app.prepare(readJson(file)));
  const end = endOf(runs);
  const out = { runs: [], leaders: [] };
  for (const run of runs) {
    out.runs.push({
      states: ask.times.map((t) => run.passengers.map((p) => app.passengerState(p, t))),
      numbers: ask.times.map((t) => app.liveNumbers(run, t)),
    });
  }
  for (const t of ask.times) {
    out.leaders.push(app.leaderOf(app.liveNumbers(runs[0], t), app.liveNumbers(runs[1], t), t >= end));
  }
  return out;
}

/** Returns what the two panels' headers show at each time, played in order: the leader now, the leader
 *  shown, the two mean total times as shown, both stamps and the hero's check mark. ask: the request. */
function leads(ask) {
  const runs = ask.recordings.map((file) => app.prepare(readJson(file)));
  const end = endOf(runs);
  let shown = { lead: null, by: null, final: false };
  return ask.times.map((t) => {
    const a = app.liveNumbers(runs[0], t);
    const b = app.liveNumbers(runs[1], t);
    const now = app.leaderOf(a, b, t >= end);
    shown = app.holdLead(shown.lead, now);
    const checks = app.checksOf(app.shownNumbers(a), app.shownNumbers(b), shown);
    return {
      now: now,
      shown: shown,
      means: [app.shownNumbers(a).mean_total, app.shownNumbers(b).mean_total],
      stamps: [app.stampText(shown, 0, true), app.stampText(shown, 1, true)],
      check: checks.mean_total,
    };
  });
}

/** Returns what one function of the page gives for the arguments asked. ask: the request. */
function call(ask) {
  return app[ask.fn](...ask.args);
}

/** Returns the "Why this elevator?" lines of every passenger with a recorded explanation. ask: the request. */
function why(ask) {
  const run = readJson(ask.recording);
  return run.passengers.filter((p) => p.explain).map((p) => ({ id: p.id, html: app.whyLines(p.explain) }));
}

const ask = readJson(process.argv[2]);
Object.assign(app.TEXTS, readJson(path.join(__dirname, "..", "..", "web", "texts.json")));
const answers = { positions: positions, replay: replay, leads: leads, call: call, why: why };
let answer = app.TEXTS;
if (answers[ask.do] !== undefined) {
  answer = answers[ask.do](ask);
}
process.stdout.write(JSON.stringify(answer));
