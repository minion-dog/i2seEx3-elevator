/* Loads web/app.js in Node, with no browser, and answers one question about stored recordings.
   Used by tests/test_page.py (TC-WEB-9, TC-WEB-10); it prints one JSON object.

   Run: node tests/web/pure.js ASK.json, where ASK.json is one of
     {"do": "positions", "recording": PATH, "times": {"E1": [seconds, ...], ...}}
         -> {"E1": [[position in floors, kind], ...], ...}
     {"do": "replay", "recordings": [PATH, PATH], "times": [seconds, ...]}
         -> {"runs": [{"states": [[state per passenger] per time], "numbers": [liveNumbers per time]}],
             "leaders": [leaderOf(first run, second run) per time]}
     {"do": "texts"} -> the page's dictionary TEXTS: {key: [Hebrew, English]} */
"use strict";

const fs = require("fs");
const path = require("path");
const app = require(path.join(__dirname, "..", "..", "web", "app.js"));

/** Returns a parsed JSON file. file: its path. */
function readJson(file) {
  return JSON.parse(fs.readFileSync(file, "utf8"));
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
  const out = { runs: [], leaders: [] };
  for (const run of runs) {
    out.runs.push({
      states: ask.times.map((t) => run.passengers.map((p) => app.passengerState(p, t))),
      numbers: ask.times.map((t) => app.liveNumbers(run, t)),
    });
  }
  for (const t of ask.times) {
    out.leaders.push(app.leaderOf(app.liveNumbers(runs[0], t), app.liveNumbers(runs[1], t)));
  }
  return out;
}

const ask = readJson(process.argv[2]);
let answer = app.TEXTS;
if (ask.do === "positions") {
  answer = positions(ask);
} else if (ask.do === "replay") {
  answer = replay(ask);
}
process.stdout.write(JSON.stringify(answer));
