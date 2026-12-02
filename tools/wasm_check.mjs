// wasm_check.mjs: checks that the allocator compiled to WebAssembly (web/live/allocator.wasm) answers every
// stored line of tests/vectors/streams/*.jsonl as the PC build did: replies are compared as parsed JSON, and
// two fields that name the build are set aside (`build` and the allocator's size in bytes).
// Run: node tools/wasm_check.mjs
// Exit code: 0 = every reply equal; 1 = a reply differs.

import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { WasmAllocator } from "../web/live/allocator.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const STREAMS = path.join(ROOT, "tests", "vectors", "streams");
const IGNORED = new Set(["allocator_bytes", "build"]);   // facts of each build, not answers

const a = await WasmAllocator.load(fs.readFileSync(path.join(ROOT, "web", "live", "allocator.wasm")));
let total = 0;
let bad = 0;
for (const name of fs.readdirSync(STREAMS).filter((f) => f.endsWith(".jsonl")).sort())
{
    a.x.wasm_reset();
    const lines = fs.readFileSync(path.join(STREAMS, name), "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l));
    for (let i = 0; i < lines.length; i++)
    {
        if (lines[i].direction !== "sent" || !lines[i + 1] || lines[i + 1].direction !== "received")
        {
            continue;
        }
        const [type, body] = a.ask(JSON.parse(lines[i].text).type, JSON.parse(lines[i].text).body);
        const got = JSON.stringify({ type, body }, (k, v) => (IGNORED.has(k) ? 0 : v));
        const want = JSON.stringify(JSON.parse(lines[i + 1].text), (k, v) => (IGNORED.has(k) ? 0 : v));
        total++;
        if (got !== want)
        {
            bad++;
            console.log(`DIFFERENT ${name} line ${i + 2}:\n  wasm: ${got.slice(0, 200)}\n  want: ${want.slice(0, 200)}`);
        }
    }
}
console.log(`${total} replies, ${bad} different`);
process.exit(bad === 0 ? 0 : 1);
