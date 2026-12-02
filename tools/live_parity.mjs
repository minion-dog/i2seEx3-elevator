// live_parity.mjs: checks that the page's simulator gives the same output.csv as the Python simulator.
//
// For every scenario file in a folder (made by `python tools/live_scenarios.py --comparison --out DIR/scen`)
// and both methods, runs web/live/sim.js with the C allocator in WebAssembly (web/live/allocator.wasm), and
// compares its output.csv with DIR/ref/NAME.METHOD.csv, written by the Python simulator with the C stand-in.
// The two must be equal line for line (decision D59).
// Run: node tools/live_parity.mjs DIR
// Exit code: 0 = every output equal; 1 = a difference or a failed run.

import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { World } from "../web/live/sim.js";
import { parseConfig } from "../web/live/contract.js";
import { WasmAllocator } from "../web/live/allocator.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const METHODS = ["nearest_elevator", "least_added_time", "least_added_time_parking"];   // every method

const dir = process.argv[2];
const wasm = fs.readFileSync(path.join(ROOT, "web", "live", "allocator.wasm"));
const allocator = await WasmAllocator.load(wasm);
let same = 0;
let different = 0;
const started = Date.now();
for (const file of fs.readdirSync(path.join(dir, "scen")).sort())
{
    if (file === "index.json")
    {
        continue;
    }
    const s = JSON.parse(fs.readFileSync(path.join(dir, "scen", file), "utf8"));
    const config = parseConfig(s.config);
    const requests = s.requests.map(([requestId, timeS, src, dst]) => ({ requestId, timeS, src, dst }));
    for (const method of METHODS)
    {
        const refPath = path.join(dir, "ref", `${s.name}.${method}.csv`);
        let got;
        try
        {
            const world = new World(config, requests, allocator, { weightKg: s.weight_kg, outOfService: s.out_of_service, method });
            world.start();
            world.advanceTo(Infinity);
            got = world.outputCsv();
        }
        catch (error)
        {
            got = `error: ${error.message}`;
        }
        const want = fs.existsSync(refPath) ? fs.readFileSync(refPath, "utf8") : "(no reference)";
        if (got === want)
        {
            same++;
        }
        else
        {
            different++;
            const a = got.split("\n");
            const b = want.split("\n");
            const i = a.findIndex((line, k) => line !== b[k]);
            console.log(`DIFFERENT ${s.name} ${method} at line ${i + 1}:\n  page:   ${a[i]}\n  python: ${b[i]}`);
        }
    }
}
console.log(`${same} equal, ${different} different, ${((Date.now() - started) / 1000).toFixed(1)} s`);
process.exit(different === 0 ? 0 : 1);
