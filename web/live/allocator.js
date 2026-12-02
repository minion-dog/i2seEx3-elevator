// allocator.js: the C allocator (allocator/core), compiled to WebAssembly, behind the engine's interface.
//
// The page sends the same JSON lines as sim/link.py sends to the PC stand-in or to the board (PLAN I1),
// and the same C code answers (decision D59). WasmAllocator.load() fetches allocator.wasm once.
// Not run on its own: web/live/app.js and tools/live_parity.mjs import it.

// ---------------------------------------------------------------------------
// CONSTANTS
// ---------------------------------------------------------------------------

const EXPLAIN_PAGES_MAX = 32;   // an explanation never has more pages than this; more means a fault

// ---------------------------------------------------------------------------
// PUBLIC
// ---------------------------------------------------------------------------

export class WasmAllocator
{
    /** Returns a ready allocator. bytes: the content of allocator.wasm (an ArrayBuffer or a Uint8Array). */
    static async load(bytes)
    {
        const a = new WasmAllocator();
        const { instance } = await WebAssembly.instantiate(bytes, { env: {
            js_read_number: (p, n) => parseFloat(a.decoder.decode(new Uint8Array(a.memory.buffer, p, n))),
            js_print_g17: (v, p, cap) => a.printG17(v, p, cap),
        } });
        a.x = instance.exports;
        a.memory = a.x.memory;
        a.x.wasm_reset();
        return a;
    }

    constructor()
    {
        this.decoder = new TextDecoder();
        this.encoder = new TextEncoder();
        this.log = null;        // set to [] to keep every line sent and received
        this.refused = [];      // our own optional messages the allocator does not support
    }

    /** Sends the building; the allocator forgets everything else. config: a parsed config. */
    configure(config)
    {
        this.x.wasm_reset();
        this.must("config", config.raw, "ack");
    }

    /** Chooses the method by its name, for example "least_added_time". */
    setMethod(name)
    {
        this.may("method", { name }, "ack");
    }

    /** Switches one elevator off or on. id: the elevator. timeS: when. inService: on? */
    setService(id, timeS, inService)
    {
        this.may("service", { elevator_id: id, time_s: timeS, in_service: inService }, "ack");
    }

    /** Sends the state of one elevator (the class's ElevatorState). */
    reportState(s)
    {
        this.must("state", { elevator_id: s.elevatorId, time_s: s.timeS, floor: s.floor, queue: s.queue, persons: s.persons, load_kg: s.loadKg }, "ack");
    }

    /** Returns the id of the elevator that takes a request. r: { requestId, timeS, src, dst }. */
    allocate(r)
    {
        const body = this.must("request", { request_id: r.requestId, time_s: r.timeS, src: r.src, dst: r.dst }, "response");
        if (body.request_id !== r.requestId)
        {
            throw new Error(`it answered request "${body.request_id}" when asked about "${r.requestId}"`);
        }
        return body.elevator_id;
    }

    /** Returns the numbers behind the last answer, every page joined, or null when not supported. */
    explain()
    {
        const whole = this.may("explain", { from: 0 }, "explanation");
        if (whole === null)
        {
            return null;
        }
        let next = whole.next;
        let pages = 1;
        while (next !== null && next !== undefined)
        {
            if (pages >= EXPLAIN_PAGES_MAX)
            {
                throw new Error("its explanation never ends");
            }
            const page = this.must("explain", { from: next }, "explanation");
            whole.candidates = whole.candidates.concat(page.candidates);
            next = page.next;
            pages++;
        }
        whole.next = null;
        return whole;
    }

    /** Returns where an idle elevator should wait, or null to stay (D61). id: the elevator. timeS: now. */
    park(id, timeS)
    {
        const body = this.may("park", { elevator_id: id, time_s: timeS }, "park");
        if (body === null || body.floor === null || body.floor === undefined)
        {
            return null;
        }
        return body.floor;
    }

    /** Returns what the allocator says about itself. */
    info()
    {
        return this.may("info", {}, "info") ?? {};
    }

    // -----------------------------------------------------------------------
    // HELPERS
    // -----------------------------------------------------------------------

    /** Sends one line and returns [reply type, reply body]. */
    ask(kind, body)
    {
        const line = JSON.stringify({ type: kind, body });
        const bytes = this.encoder.encode(line);
        if (bytes.length >= this.x.wasm_in_cap())
        {
            throw new Error(`the "${kind}" message is too long for the allocator`);
        }
        new Uint8Array(this.memory.buffer, this.x.wasm_in(), bytes.length).set(bytes);
        const n = this.x.wasm_handle_line(bytes.length);
        const reply = this.decoder.decode(new Uint8Array(this.memory.buffer, this.x.wasm_out(), n)).replace(/\n$/, "");
        if (this.log !== null)
        {
            this.log.push({ direction: "sent", text: line });
            this.log.push({ direction: "received", text: reply });
        }
        const parsed = JSON.parse(reply);
        return [parsed.type, parsed.body];
    }

    /** Sends a message the run needs; returns the reply body; throws on an error or a wrong reply. */
    must(kind, body, expected)
    {
        const [type, answer] = this.ask(kind, body);
        if (type === "error")
        {
            throw new Error(`the allocator answered "${kind}" with an error: "${answer.message ?? ""}"`);
        }
        if (type !== expected)
        {
            throw new Error(`the allocator answered "${kind}" with "${type}"; expected "${expected}"`);
        }
        return answer;
    }

    /** Sends one of our optional messages; returns the reply body, or null when it is not supported. */
    may(kind, body, expected)
    {
        const [type, answer] = this.ask(kind, body);
        if (type === "error")
        {
            this.refused.push(kind);
            return null;
        }
        if (type !== expected)
        {
            throw new Error(`the allocator answered "${kind}" with "${type}"; expected "${expected}"`);
        }
        return answer;
    }

    /** Writes a double as C's "%.17g" into the allocator's memory; returns the full length. */
    printG17(v, p, cap)
    {
        const bytes = this.encoder.encode(formatG17(v));
        const n = Math.min(cap, bytes.length);
        new Uint8Array(this.memory.buffer, p, n).set(bytes.subarray(0, n));
        return bytes.length;
    }
}

/** Returns a double written as C's printf("%.17g") writes it. v: the number. */
export function formatG17(v)
{
    if (!isFinite(v))
    {
        return v > 0 ? "inf" : (v < 0 ? "-inf" : "nan");
    }
    if (v === 0)
    {
        return Object.is(v, -0) ? "-0" : "0";
    }
    const [mantissa, exponentText] = v.toExponential(16).split("e");
    const exponent = parseInt(exponentText, 10);
    if (exponent < -4 || exponent >= 17)
    {
        const m = mantissa.includes(".") ? mantissa.replace(/\.?0+$/, "") : mantissa;
        return `${m}e${exponent < 0 ? "-" : "+"}${String(Math.abs(exponent)).padStart(2, "0")}`;
    }
    let fixed = v.toFixed(Math.max(0, 16 - exponent));
    if (fixed.includes("."))
    {
        fixed = fixed.replace(/\.?0+$/, "");
    }
    return fixed;
}
