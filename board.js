// board.js: the page's ESP32 settings: talk to any board on a USB cable from the browser (decision D64).
//
// Chrome and Edge on a computer can open a serial port from a web page (Web Serial). With it the page:
// sets the board's Wi-Fi (the board's own `wifi` message; the password is sent once and never kept here),
// asks the board what it is (`board`), and checks it: the current scenario is run with the allocator in
// the page, every line the page sent is sent to the board too, and each reply is compared with the page's
// (as parsed JSON; the build's name and the allocator's size in bytes are facts of each chip, not answers).
// Nothing about a board lives in the code: the speed, the Wi-Fi and the port are chosen here.
// Not run on its own: web/live/app.js imports it.

// ---------------------------------------------------------------------------
// CONSTANTS
// ---------------------------------------------------------------------------

export const DEFAULT_BAUD = 921600;          // the firmware's USB serial speed (allocator/esp32/src/main.cpp, D77)
const SERIAL_PORT_PROFILE = "00001101-0000-1000-8000-00805f9b34fb";   // Bluetooth's serial port service (D77)
export const BOARD_TCP_PORT = 3333;          // the firmware's Wi-Fi server port (decision D9)
const REPLY_WAIT_MS = 5000;                  // the longest wait for one reply (PLAN I1: 5 s)
const WIFI_WAIT_MS = 20000;                  // joining a network takes up to 15 s on the board
const IGNORED_KEYS = new Set(["build", "allocator_bytes"]);   // facts of each build, not answers

// ---------------------------------------------------------------------------
// PUBLIC
// ---------------------------------------------------------------------------

/** Checks whether this browser can open a serial port (Chrome or Edge on a computer). */
export function canUseSerial()
{
    return typeof navigator !== "undefined" && "serial" in navigator;
}

export const UNPLUGGED = "unplugged";   // the error message when the cable was pulled out
const TIMEOUT = "the board did not answer in time";

export class Board
{
    constructor()
    {
        this.port = null;
        this.reader = null;
        this.writer = null;
        this.buffer = "";
        this.decoder = new TextDecoder();
        this.encoder = new TextEncoder();
        this.onLost = null;   // called when the board is unplugged while open
    }

    /**
     * Asks the person to pick the board's port, and opens it. baud: bits per second (a Bluetooth port
     * ignores it). bluetooth: list only boards paired over Bluetooth (D77).
     */
    async connect(baud, bluetooth = false)
    {
        // the Bluetooth service lets a paired board show up in the list next to the cables
        const options = { allowedBluetoothServiceClassIds: [SERIAL_PORT_PROFILE] };
        if (bluetooth)
        {
            options.filters = [{ bluetoothServiceClassId: SERIAL_PORT_PROFILE }];
        }
        this.port = await navigator.serial.requestPort(options);
        await this.port.open({ baudRate: baud });
        this.writer = this.port.writable.getWriter();
        this.reader = this.port.readable.getReader();
        this.buffer = "";
        const mine = this.port;
        mine.addEventListener("disconnect", () => this.lose(mine));
    }

    /** Forgets a port that was unplugged, and tells the page. port: the port that went away. */
    async lose(port)
    {
        if (this.port !== port)
        {
            return;
        }
        await this.close();
        this.onLost?.();
    }

    /** Closes the port, if open. */
    async close()
    {
        try
        {
            this.reader?.releaseLock();
            this.writer?.releaseLock();
            await this.port?.close();
        }
        catch (error)
        {
            // already closed or unplugged: nothing to do
        }
        this.port = null;
    }

    /** Checks whether a port is open. */
    connected()
    {
        return this.port !== null;
    }

    /**
     * Sends one line and returns [reply text, milliseconds]. Lines that are not a JSON object (the boot
     * loader's start-up text) are skipped. waitMs: the longest wait.
     */
    async ask(line, waitMs = REPLY_WAIT_MS)
    {
        const start = performance.now();
        try
        {
            await this.writer.write(this.encoder.encode(line + "\n"));
        }
        catch (error)
        {
            // the browser's own words here are "an unknown system error": the cable is the usual cause
            await this.lose(this.port);
            throw new Error(UNPLUGGED);
        }
        while (true)
        {
            let reply = "";
            try
            {
                reply = await this.readLine(start + waitMs);
            }
            catch (error)
            {
                if (error.message === TIMEOUT)
                {
                    throw error;
                }
                await this.lose(this.port);
                throw new Error(UNPLUGGED);
            }
            if (reply.startsWith("{"))
            {
                try
                {
                    JSON.parse(reply);
                    return [reply, performance.now() - start];
                }
                catch (error)
                {
                    // half a line of start-up noise: keep reading
                }
            }
        }
    }

    /** Sends the Wi-Fi name and password to the board; returns its answer { connected, ip, port }. */
    async setWifi(name, password)
    {
        const [reply] = await this.ask(JSON.stringify({ type: "wifi", body: { name, password } }), WIFI_WAIT_MS);
        return JSON.parse(reply).body;
    }

    /** Returns what the board says about itself: { chip, free_heap, min_free_stack, lines }. */
    async info()
    {
        const [reply] = await this.ask(JSON.stringify({ type: "board", body: {} }));
        return JSON.parse(reply).body;
    }

    /**
     * Sends every line of a page run to the board and compares the replies (the board check).
     * log: [{direction, text}] from the page's allocator. onProgress(done, total): called as it goes.
     * Returns { lines, equal, firstDifference, worstMs, meanMs }.
     */
    async check(log, onProgress)
    {
        const pairs = [];
        for (let i = 0; i + 1 < log.length; i++)
        {
            if (log[i].direction === "sent" && log[i + 1].direction === "received")
            {
                pairs.push([log[i].text, log[i + 1].text]);
            }
        }
        let equal = 0;
        let firstDifference = null;
        let worst = 0;
        let total = 0;
        for (let k = 0; k < pairs.length; k++)
        {
            const [sent, want] = pairs[k];
            const [got, ms] = await this.ask(sent);
            worst = Math.max(worst, ms);
            total += ms;
            if (same(got, want))
            {
                equal++;
            }
            else if (firstDifference === null)
            {
                firstDifference = { sent, want, got };
            }
            if (onProgress && k % 10 === 0)
            {
                onProgress(k + 1, pairs.length);
            }
        }
        return { lines: pairs.length, equal, firstDifference, worstMs: worst, meanMs: pairs.length ? total / pairs.length : 0 };
    }

    // -----------------------------------------------------------------------
    // HELPERS
    // -----------------------------------------------------------------------

    /** Returns the next whole line from the board, or throws after the deadline (performance.now() ms). */
    async readLine(deadline)
    {
        while (true)
        {
            const cut = this.buffer.indexOf("\n");
            if (cut >= 0)
            {
                const line = this.buffer.slice(0, cut).replace(/\r$/, "");
                this.buffer = this.buffer.slice(cut + 1);
                return line;
            }
            const left = deadline - performance.now();
            if (left <= 0)
            {
                throw new Error(TIMEOUT);
            }
            const timer = new Promise((resolve) => setTimeout(() => resolve({ timeout: true }), left));
            const chunk = await Promise.race([this.reader.read(), timer]);
            if (chunk.timeout)
            {
                throw new Error(TIMEOUT);
            }
            if (chunk.done)
            {
                throw new Error("the board closed the connection");
            }
            this.buffer += this.decoder.decode(chunk.value, { stream: true });
        }
    }
}

/** Checks whether two reply lines say the same, as parsed JSON, the build facts set aside. */
function same(a, b)
{
    try
    {
        const strip = (text) => JSON.stringify(JSON.parse(text), (k, v) => (IGNORED_KEYS.has(k) ? 0 : v));
        return strip(a) === strip(b);
    }
    catch (error)
    {
        return a === b;
    }
}
