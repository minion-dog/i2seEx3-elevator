// traffic.js: makes a request list for a building that came without requests.csv.
//
// The same four profiles as sim/generator.py (morning_up, lunch, afternoon_down, mixed), in a simpler form:
// it is for trying a classmate's building in the page, not for the comparison set, so it does not need to
// give Python's exact lists. Times are whole hundredths and rise strictly; every trip is served (rule 6).
// Not run on its own: web/live/app.js imports it.

import { PyRandom } from "./pyrandom.js?v=1c9f8d1";

// ---------------------------------------------------------------------------
// CONSTANTS
// ---------------------------------------------------------------------------

const ENTRY_SHARE = 0.85;       // the share of trips that start or end at the lobby (generator.py default)
const LUNCH_WAVES = 4;          // lunch: out, back, out, back
const GAP_PER_ELEVATOR_S = 40;  // the mean gap is this many seconds divided by the number of elevators

// ---------------------------------------------------------------------------
// PUBLIC
// ---------------------------------------------------------------------------

/**
 * Returns a request list. config: a parsed config. profile: one of the four. count: how many.
 * seed: the seed. lobby: the lobby floor.
 */
export function makeTraffic(config, profile, count, seed, lobby)
{
    const rng = new PyRandom(seed);
    const pairs = [];
    for (const a of config.floors)
    {
        for (const b of config.floors)
        {
            if (a !== b && config.elevators.some((e) => e.floorSet.has(a) && e.floorSet.has(b)))
            {
                pairs.push([a, b]);
            }
        }
    }
    const up = pairs.filter(([a, b]) => a === lobby && b > a);
    const down = pairs.filter(([a, b]) => b === lobby && a > b);
    const between = pairs.filter(([a, b]) => a !== lobby && b !== lobby);
    const meanGap = GAP_PER_ELEVATOR_S / config.elevators.length;
    const out = [];
    let ticks = 0;
    for (let i = 0; i < count; i++)
    {
        ticks += Math.max(1, Math.round(-Math.log(1 - rng.random()) * meanGap * 100));
        let pool = pairs;
        const entry = rng.random() < ENTRY_SHARE;
        if (profile === "morning_up" && entry && up.length)
        {
            pool = up;
        }
        else if (profile === "afternoon_down" && entry && down.length)
        {
            pool = down;
        }
        else if (profile === "lunch" && entry && up.length && down.length)
        {
            const wave = Math.floor(i * LUNCH_WAVES / count);
            pool = wave % 2 === 0 ? down : up;
        }
        else if (profile !== "mixed" && between.length)
        {
            pool = between;
        }
        const [src, dst] = pool[Math.floor(rng.random() * pool.length)];
        out.push({ requestId: `R${i + 1}`, timeS: ticks / 100, src, dst });
    }
    return out;
}
