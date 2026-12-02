// pyrandom.js: Python's random.Random(seed).gauss(0, 1), in JavaScript, number for number.
//
// Why: the simulator draws one boarding time per passenger from the config's seed (decision D10).
// The browser must draw the very same numbers as sim/engine.py, so that a run in the page and a run
// of `python -m sim run` give the same output.csv (decision D59). This is the Mersenne Twister
// (MT19937) with Python's seeding by an int, its 53-bit random() and its gauss().
// Not run on its own: web/live/sim.js imports it. Its check: node tools/live_parity.mjs

// ---------------------------------------------------------------------------
// CONSTANTS
// ---------------------------------------------------------------------------

const N = 624;                     // words in the Mersenne Twister state
const M = 397;                     // the twist offset of MT19937
const MATRIX_A = 0x9908b0df;       // the twist constant of MT19937
const UPPER_MASK = 0x80000000;     // the top bit of a word
const LOWER_MASK = 0x7fffffff;     // the other 31 bits
const TWO_POW_26 = 67108864.0;     // 2**26: shifts the first 27 bits of random() up (Python's genrand_res53)
const TWO_POW_53 = 9007199254740992.0; // 2**53: random() is a 53-bit fraction
const TWO_PI = 2.0 * Math.PI;      // Python's random.TWOPI

// ---------------------------------------------------------------------------
// PUBLIC
// ---------------------------------------------------------------------------

export class PyRandom
{
    /**
     * Makes a generator in the state of Python's random.Random(seed).
     * seed: a whole number (a JavaScript number up to 2**53, or a BigInt); its sign is ignored, as in Python.
     */
    constructor(seed)
    {
        this.mt = new Uint32Array(N);
        this.index = N + 1;
        this.gaussNext = null;
        let rest = BigInt(seed);
        if (rest < 0n)
        {
            rest = -rest;
        }
        const key = [];
        while (rest > 0n)
        {
            key.push(Number(rest & 0xffffffffn));
            rest = rest >> 32n;
        }
        if (key.length === 0)
        {
            key.push(0);
        }
        this.initByArray(key);
    }

    /** Returns the next 32-bit word, 0 to 2**32 - 1. */
    nextWord()
    {
        const mt = this.mt;
        if (this.index >= N)
        {
            let k;
            for (k = 0; k < N - M; k++)
            {
                const y = (mt[k] & UPPER_MASK) | (mt[k + 1] & LOWER_MASK);
                mt[k] = mt[k + M] ^ (y >>> 1) ^ ((y & 1) ? MATRIX_A : 0);
            }
            for (; k < N - 1; k++)
            {
                const y = (mt[k] & UPPER_MASK) | (mt[k + 1] & LOWER_MASK);
                mt[k] = mt[k + (M - N)] ^ (y >>> 1) ^ ((y & 1) ? MATRIX_A : 0);
            }
            const y = (mt[N - 1] & UPPER_MASK) | (mt[0] & LOWER_MASK);
            mt[N - 1] = mt[M - 1] ^ (y >>> 1) ^ ((y & 1) ? MATRIX_A : 0);
            this.index = 0;
        }
        let y = mt[this.index];
        this.index = this.index + 1;
        y = y ^ (y >>> 11);
        y = (y ^ ((y << 7) & 0x9d2c5680)) >>> 0;
        y = (y ^ ((y << 15) & 0xefc60000)) >>> 0;
        y = y ^ (y >>> 18);
        return y >>> 0;
    }

    /** Returns a fraction in [0, 1) with 53 random bits: Python's random(). */
    random()
    {
        const a = this.nextWord() >>> 5;
        const b = this.nextWord() >>> 6;
        return (a * TWO_POW_26 + b) * (1.0 / TWO_POW_53);
    }

    /** Returns one standard-normal draw: Python's gauss(0.0, 1.0), which makes two and keeps one. */
    gauss()
    {
        let z = this.gaussNext;
        this.gaussNext = null;
        if (z === null)
        {
            const x2pi = this.random() * TWO_PI;
            const g2rad = Math.sqrt(-2.0 * Math.log(1.0 - this.random()));
            z = Math.cos(x2pi) * g2rad;
            this.gaussNext = Math.sin(x2pi) * g2rad;
        }
        return 0.0 + z * 1.0;
    }

    // -----------------------------------------------------------------------
    // HELPERS
    // -----------------------------------------------------------------------

    /** Seeds the state with one word: MT19937's init_genrand. s: the word. */
    initGenrand(s)
    {
        const mt = this.mt;
        mt[0] = s >>> 0;
        for (let i = 1; i < N; i++)
        {
            const prev = mt[i - 1] ^ (mt[i - 1] >>> 30);
            mt[i] = (Math.imul(1812433253, prev) + i) >>> 0;
        }
        this.index = N;
    }

    /** Seeds the state with a list of words: MT19937's init_by_array, as Python does. key: the words. */
    initByArray(key)
    {
        const mt = this.mt;
        this.initGenrand(19650218);
        let i = 1;
        let j = 0;
        let k = Math.max(N, key.length);
        for (; k > 0; k--)
        {
            const prev = mt[i - 1] ^ (mt[i - 1] >>> 30);
            mt[i] = ((mt[i] ^ Math.imul(prev, 1664525)) + key[j] + j) >>> 0;
            i++;
            j++;
            if (i >= N)
            {
                mt[0] = mt[N - 1];
                i = 1;
            }
            if (j >= key.length)
            {
                j = 0;
            }
        }
        for (k = N - 1; k > 0; k--)
        {
            const prev = mt[i - 1] ^ (mt[i - 1] >>> 30);
            mt[i] = ((mt[i] ^ Math.imul(prev, 1566083941)) - i) >>> 0;
            i++;
            if (i >= N)
            {
                mt[0] = mt[N - 1];
                i = 1;
            }
        }
        mt[0] = 0x80000000;
        this.index = N;
    }
}
