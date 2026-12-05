// fire.js: an elevator on fire, the firefighters and the mechanic (decision D71). Part of the page's
// "outside effects", not of any method.
//
// The page takes the elevator out of normal service at once, so the allocator sends nobody new to it.
// It stops at the nearest floor, everyone inside gets out there and waits for another elevator (D85),
// and the fire starts once the elevator stands empty. Then, by the run's clock: it burns while the fire truck
// drives up and the firefighters climb the emergency stairs (D84) -> they put it out (RESCUE_S) -> a
// mechanic comes up the same way and fixes it (FIX_S) -> back in service, and the crew walk back down.
// Not run on its own: web/live/app.js imports it and calls updateFires once per frame.

import { IDLE } from "./sim.js?v=1c9f8d1";

// ---------------------------------------------------------------------------
// CONSTANTS
// ---------------------------------------------------------------------------

const FIRE_S = 6.0;       // the flames burn alone at least this long, seconds of the run
const RESCUE_S = 9.0;     // the firefighters' work, seconds
const FIX_S = 10.0;       // the mechanic's work, seconds
export const TRUCK_S = 4.0;      // the fire truck drives up from the street's edge, seconds (D84)
export const DOOR_S = 2.0;       // from the truck to the foot of the stairs, seconds
export const FLIGHT_S = 2.5;     // one flight of the emergency stairs, up or down, seconds
export const HALL_S = 2.0;       // from the stairs along the hall to the elevator, seconds
export const LEAVE_EXTRA_S = 2.0; // the truck waits this long after the crew is back, then drives away

// ---------------------------------------------------------------------------
// PUBLIC
// ---------------------------------------------------------------------------

/**
 * Returns how long a crew member walks from the truck to an elevator's floor (or back), seconds (D84).
 * flights: flights of stairs from the street, the lowest floor's, to the elevator's floor.
 */
export function walkS(flights)
{
    return DOOR_S + flights * FLIGHT_S + HALL_S;
}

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
        world.setService(id, false, true);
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
            f.floor = m.floor;
            const lowest = Math.min(...world.machines.flatMap((x) => [...x.model.floorSet]));
            f.flights = m.floor - lowest;      // the stairs start at the street, by the lowest floor
            f.burnAt = now;
        }
        else if (f.phase === "burning" && now - f.since >= Math.max(FIRE_S, TRUCK_S + walkS(f.flights)))
        {
            next = "rescue";
            f.rescueAt = now;
        }
        else if (f.phase === "rescue" && now - f.since >= RESCUE_S)
        {
            next = "fixing";
            f.fixAt = now;
        }
        else if (f.phase === "fixing" && now - f.since >= walkS(f.flights) + FIX_S)
        {
            next = "done";
            f.doneAt = now;
        }
        if (next === null)
        {
            continue;
        }
        if (next === "done")
        {
            world.fires.delete(id);
            world.fireTrails = world.fireTrails ?? new Map();
            world.fireTrails.set(id, f);       // the crew still walks back down to the truck (scene.js)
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

/** Returns an elevator's fire with its times (burnAt, rescueAt, fixAt, doneAt, floor), or its trail. */
export function fireRecord(world, id)
{
    return world.fires?.get(id) ?? world.fireTrails?.get(id) ?? null;
}

/** Returns the stage of an elevator's fire ("pending", "burning", "rescue", "fixing") or null. */
export function fireOf(world, id)
{
    return world.fires?.get(id)?.phase ?? null;
}
