// fire.js: an elevator on fire, the firefighters and the mechanic (decision D71). Part of the page's
// "outside effects", not of any method.
//
// The page takes the elevator out of normal service at once, so the allocator sends nobody new to it.
// The people already inside ride to their floors first (nobody stays locked in a burning elevator), and
// the fire starts once the elevator stands empty. Then, by the run's clock:
// burning (FIRE_S) -> firefighters put it out (RESCUE_S) -> a mechanic fixes it (FIX_S) -> back in service.
// Not run on its own: web/live/app.js imports it and calls updateFires once per frame.

import { IDLE } from "./sim.js";

// ---------------------------------------------------------------------------
// CONSTANTS
// ---------------------------------------------------------------------------

const FIRE_S = 6.0;       // the flames burn alone this long before the firefighters arrive, seconds of the run
const RESCUE_S = 9.0;     // the firefighters' work, seconds
const FIX_S = 10.0;       // the mechanic's work, seconds

// ---------------------------------------------------------------------------
// PUBLIC
// ---------------------------------------------------------------------------

/**
 * Sets an elevator on fire: out of service now, the flames once it is empty. world: the run. id: the elevator.
 * Throws "at least one elevator must stay in service" like a breakdown, or when it already burns.
 */
export function startFire(world, id)
{
    world.fires = world.fires ?? new Map();
    if (world.fires.has(id))
    {
        throw new Error(`${id} is already on fire`);
    }
    if (!world.outOfService.has(id))
    {
        world.setService(id, false);
    }
    world.fires.set(id, { phase: "pending", since: world.timeS });
    world.onEvent("fire", { id, phase: "pending", time: world.timeS });
}

/**
 * Moves every fire to its next stage when its time has come. Call it once per frame.
 * world: the run. Returns nothing; each change goes out as a "fire" event.
 */
export function updateFires(world)
{
    if (!world.fires)
    {
        return;
    }
    const now = world.timeS;
    for (const [id, f] of world.fires)
    {
        const m = world.machines.find((x) => x.model.id === id);
        let next = null;
        if (f.phase === "pending" && m.phase === IDLE && m.riders.length + m.waiting.length === 0)
        {
            next = "burning";
        }
        else if (f.phase === "burning" && now - f.since >= FIRE_S)
        {
            next = "rescue";
        }
        else if (f.phase === "rescue" && now - f.since >= RESCUE_S)
        {
            next = "fixing";
        }
        else if (f.phase === "fixing" && now - f.since >= FIX_S)
        {
            next = "done";
        }
        if (next === null)
        {
            continue;
        }
        if (next === "done")
        {
            world.fires.delete(id);
            world.setService(id, true);
        }
        else
        {
            f.phase = next;
            f.since = now;
        }
        world.onEvent("fire", { id, phase: next, time: now });
    }
}

/** Returns the stage of an elevator's fire ("pending", "burning", "rescue", "fixing") or null. */
export function fireOf(world, id)
{
    return world.fires?.get(id)?.phase ?? null;
}
