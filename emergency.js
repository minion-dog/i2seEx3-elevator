// emergency.js: the page's emergency button: one elevator is reserved for a stretcher trip (decision D63).
//
// This is not part of any method and not part of the class format: a request there has no "who is it",
// so the allocator never gives priority. The page does it by itself, in plain sight:
// 1. it picks the in-service elevator that serves both floors and has the fewest passengers (idle first,
//    then the nearest), and takes it out of normal service, so the allocator sends nobody new to it;
// 2. it gives that elevator the stretcher trip directly, without asking the allocator;
// 3. when the stretcher is out at its floor, the elevator goes back into service.
// The trip is in output.csv like any other, with an id that starts with "SOS".
// Not run on its own: web/live/app.js imports it.

import { Trip, maxPlayEvents } from "./sim.js?v=1c9f8d1";

// ---------------------------------------------------------------------------
// PUBLIC
// ---------------------------------------------------------------------------

/**
 * Starts an emergency trip now. world: the run. src, dst: the floors.
 * Returns the trip. Throws in plain words when no elevator can take it.
 */
export function startEmergency(world, src, dst)
{
    if (src === dst)
    {
        throw new Error("the two floors are the same");
    }
    const now = world.timeS;
    let best = null;
    let bestScore = Infinity;
    for (const m of world.machines)
    {
        const e = m.model;
        if (world.outOfService.has(e.id) || !e.floorSet.has(src) || !e.floorSet.has(dst))
        {
            continue;
        }
        const busy = m.riders.length + m.waiting.length + m.left.length;
        const where = m.leg ? m.leg.at(now)[0] : m.floor;
        const score = busy * 1000 + Math.abs(where - src);    // an empty elevator first, then the nearest
        if (score < bestScore)
        {
            bestScore = score;
            best = m;
        }
    }
    if (best === null)
    {
        throw new Error(`no elevator in service stops at both ${src} and ${dst}`);
    }
    world.emergencies = (world.emergencies ?? 0) + 1;
    let id = `SOS${world.emergencies}`;
    while (world.takenIds.has(id))
    {
        id = id + "~";
    }
    world.takenIds.add(id);
    world.setService(best.model.id, false);
    const trip = new Trip(world.trips.length + 1, id, id, now, now, src, dst);
    trip.emergency = true;
    trip.elevatorId = best.model.id;
    world.trips.push(trip);
    best.assign(trip, now);
    world.collect(best);
    const index = world.machines.indexOf(best);
    world.playEvents[index] = 0;
    world.playLimits[index] = maxPlayEvents(best.riders.length + best.waiting.length + best.left.length);
    world.onEvent("emergency", { trip, id: best.model.id, time: now });
    return trip;
}

/**
 * Brings the reserved elevator back once the stretcher is out. Call it on every EXITED event.
 * world: the run. trip: the passenger who just got out.
 */
export function endEmergency(world, trip)
{
    if (trip.emergency === true && world.outOfService.has(trip.elevatorId))
    {
        world.setService(trip.elevatorId, true);
    }
}
