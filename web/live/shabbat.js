// shabbat.js: Shabbat mode, a setting of one elevator (decisions D70, D83). A picture, not a method.
//
// An elevator in Shabbat mode needs no button: it goes up and down and stops at every floor on the way,
// so a guest who keeps Shabbat only has to step in and out. While it is on, the elevator is out of the
// allocator's service (D80): the methods and output.csv never see it or its guests. It starts once the
// elevator stands empty, from the floor where it stands, and it ends when the elevator comes back to that
// floor with its doors open, so the run's elevator never jumps. Its motion is a function of the run's
// clock, so ×1, ×10 and ×100 all show the same day. Not run on its own: app.js and scene.js import it.

// ---------------------------------------------------------------------------
// CONSTANTS
// ---------------------------------------------------------------------------

const DWELL_S = 5.5;          // doors open at every floor, seconds (slow on purpose: nobody presses anything)
const MOVE_S = 2.5;           // one floor up or down, seconds
const GUEST_GAP_S = 18.0;     // a new guest appears about this often, seconds of the run
const GUESTS_PER_DAY = 400;   // guests planned ahead; more than a run ever shows
const LEAVE_S = 3.0;          // how long a guest is seen walking away after stepping out, seconds

const LEG_S = DWELL_S + MOVE_S;  // one stop and the ride to the next, seconds

// ---------------------------------------------------------------------------
// PUBLIC
// ---------------------------------------------------------------------------

/**
 * Puts an elevator in Shabbat mode: out of service now, its round once it stands empty (D83).
 * world: the run. id: the elevator. Throws like a breakdown (D80) when it must stay in service.
 */
export function startShabbat(world, id)
{
    world.shabbat = world.shabbat ?? new Map();
    if (world.shabbat.has(id))
    {
        return;
    }
    if (!world.outOfService.has(id))
    {
        world.setService(id, false);
    }
    const m = world.machines.find((x) => x.model.id === id);
    let seed = 0;
    for (const ch of id)
    {
        seed = (seed * 31 + ch.charCodeAt(0)) >>> 0;
    }
    world.shabbat.set(id, { phase: "pending", lift: new ShabbatLift([...m.model.floorSet], seed), offset: 0, home: m.floor });
    world.onEvent("shabbat", { id, phase: "pending", time: world.timeS });
}

/** Asks an elevator to leave Shabbat mode: it does once it is back at its floor with the doors open. */
export function stopShabbat(world, id)
{
    const s = world.shabbat?.get(id);
    if (!s)
    {
        return;
    }
    if (s.phase === "pending")
    {
        world.shabbat.delete(id);
        world.setService(id, true);
        world.onEvent("shabbat", { id, phase: "off", time: world.timeS });
        return;
    }
    s.phase = "ending";
    world.onEvent("shabbat", { id, phase: "ending", time: world.timeS });
}

/** Moves every Shabbat elevator to its next stage when its time has come. Call it once per frame. */
export function updateShabbat(world)
{
    for (const [id, s] of world.shabbat ?? [])
    {
        const m = world.machines.find((x) => x.model.id === id);
        if (s.phase === "pending" && m.phase === "idle" && m.riders.length + m.waiting.length === 0)
        {
            // the round starts at the floor where it stands, going up (or down from the top floor)
            s.home = m.floor;
            let k = 0;
            while (s.lift.stopFloor(k) !== m.floor && k < s.lift.stopsPerCycle)
            {
                k++;
            }
            s.offset = world.timeS - k * LEG_S - 1.0;     // one second in: the doors are already opening
            s.startU = world.timeS - s.offset;
            s.phase = "on";
            world.onEvent("shabbat", { id, phase: "on", time: world.timeS });
        }
        else if (s.phase === "ending")
        {
            const pos = s.lift.at(world.timeS - s.offset);
            if (pos.doors >= 0.99 && pos.floor === s.home)
            {
                world.shabbat.delete(id);
                world.setService(id, true);
                world.onEvent("shabbat", { id, phase: "off", time: world.timeS });
            }
        }
    }
}

/**
 * Returns what to draw for an elevator in Shabbat mode at time t, or null: its position
 * ({floor, doors, dir}), its guests ([{guest, state}]) and its stage. world: the run. id: the elevator.
 */
export function shabbatOf(world, id, t)
{
    const s = world.shabbat?.get(id);
    if (!s || s.phase === "pending")
    {
        return s ? { phase: s.phase, pos: null, guests: [] } : null;
    }
    const u = t - s.offset;
    const guests = s.lift.guestsAt(u).filter((x) => x.guest.appear >= s.startU);
    return { phase: s.phase, pos: s.lift.at(u), guests };
}

/** The Shabbat elevator: where it is at any second, and who waits for it, rides it and leaves it. */
export class ShabbatLift
{
    /**
     * floors: the building's floors, any order. seed: a whole number, so the same building gets the same guests.
     */
    constructor(floors, seed)
    {
        this.floors = [...new Set(floors)].sort((a, b) => a - b);
        const n = this.floors.length;
        this.stopsPerCycle = Math.max(1, 2 * (n - 1));      // up through every floor, then down again
        this.cycle = this.stopsPerCycle * (DWELL_S + MOVE_S);
        this.guests = makeGuests(this, seed >>> 0);
    }

    /**
     * Returns where the elevator is at time t: floor (a fraction while it moves), doors (0 shut .. 1 open)
     * and dir (+1 up, -1 down). t: seconds of the run.
     */
    at(t)
    {
        const leg = DWELL_S + MOVE_S;
        const inCycle = ((t % this.cycle) + this.cycle) % this.cycle;
        const k = Math.floor(inCycle / leg);
        const u = inCycle - k * leg;
        const [from, to] = [this.stopFloor(k), this.stopFloor(k + 1)];
        if (u < DWELL_S)
        {
            const edge = Math.min(u, DWELL_S - u, 1);         // the doors take a second to open or shut
            return { floor: from, doors: edge, dir: Math.sign(to - from) };
        }
        return { floor: from + ((to - from) * (u - DWELL_S)) / MOVE_S, doors: 0, dir: Math.sign(to - from) };
    }

    /**
     * Returns the guests seen at time t, each with its state: "wait" on its floor, "ride" inside,
     * or "leave" walking away from the elevator. t: seconds of the run.
     */
    guestsAt(t)
    {
        return this.guests.filter((g) => g.appear <= t && t < g.exit + LEAVE_S).map((g) => ({
            guest: g,
            state: t < g.board ? "wait" : (t < g.exit ? "ride" : "leave"),
        }));
    }

    // -----------------------------------------------------------------------
    // HELPERS
    // -----------------------------------------------------------------------

    /** Returns the floor of stop number k of the cycle (0 = the lowest floor). */
    stopFloor(k)
    {
        const n = this.floors.length;
        const i = ((k % this.stopsPerCycle) + this.stopsPerCycle) % this.stopsPerCycle;
        return n === 1 ? this.floors[0] : this.floors[i < n ? i : this.stopsPerCycle - i];
    }

    /**
     * Returns the first time, at or after t, that the doors are open at a floor with the elevator going the
     * right way (dir 0: any way). floor: the floor. Returns the time the doors start to open, seconds.
     */
    nextOpen(t, floor, dir)
    {
        const leg = DWELL_S + MOVE_S;
        let k = Math.floor(t / leg);
        for (let guard = 0; guard < 4 * this.stopsPerCycle + 4; guard++, k++)
        {
            const start = k * leg;
            const f = this.stopFloor(k);
            const going = Math.sign(this.stopFloor(k + 1) - f);
            if (f === floor && start + DWELL_S - 2 >= t && (dir === 0 || going === dir))
            {
                return Math.max(start, t);
            }
        }
        return Infinity;
    }
}

/** Plans the guests of a day: when each appears, from where to where, and when it boards and steps out. */
function makeGuests(lift, seed)
{
    let s = seed || 1;
    const rand = () =>
    {
        s = (Math.imul(s, 1664525) + 1013904223) >>> 0;     // a small LCG: the same seed, the same day
        return s / 4294967296;
    };
    const guests = [];
    const n = lift.floors.length;
    let t = 2.0;
    for (let i = 0; i < GUESTS_PER_DAY && n > 1; i++)
    {
        t += GUEST_GAP_S * (0.4 + 1.2 * rand());
        const src = lift.floors[Math.floor(rand() * n)];
        let dst = lift.floors[Math.floor(rand() * n)];
        if (dst === src)
        {
            dst = src === lift.floors[0] ? lift.floors[n - 1] : lift.floors[0];
        }
        const board = lift.nextOpen(t, src, Math.sign(dst - src)) + 0.8;
        const exit = lift.nextOpen(board, dst, 0) + 0.8;
        guests.push({ id: `shabbat-${i}`, appear: t, src, dst, board, exit });
    }
    return guests;
}
