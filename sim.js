// sim.js: the simulated world of sim/engine.py, sim/elevator_machine.py and sim/motion.py, in JavaScript.
//
// The page runs the simulator itself, live, instead of replaying a file (decision D59). The rules are a
// line-for-line port of the Python rules code (BUILD_SPEC sections 3 to 6), so a run here and a run of
// `python -m sim run` give the same output.csv; tools/live_parity.mjs checks that on every scenario.
// One change of shape, not of rules: the Python engine runs to the end in one call; here World.advanceTo(t)
// handles every item up to the clock time t and stops, so the page can draw between steps, and a passenger
// can be added, or an elevator taken out of service, while the run goes on.
// Not run on its own: web/live/app.js and tools/live_parity.mjs import it.

import { PyRandom } from "./pyrandom.js?v=1c9f8d1";

// ---------------------------------------------------------------------------
// CONSTANTS
// ---------------------------------------------------------------------------

export const EPS = 1e-9;            // two times (s) or positions (floors) this close are the same (PLAN 6.6)
const BRAKE_SLACK = 1e-7;           // a stop this many floors too close to brake for still counts (PLAN 6.8)
const MAX_QUEUE_REPORT = 32;        // the most floors in the queue of a state report (BUILD_SPEC 6)
const NEAR_TIE_S = 1e-6;            // a request this close to an elevator event counts as a near tie, s
export const DEFAULT_WEIGHT_KG = 80.0; // one passenger when the scenario names none, kg
export const PARKING_METHOD = "least_added_time_parking"; // idle elevators of this method park (D61)
const PLAY_EVENTS_PER_TRIP = 8;     // events one passenger can cause (BUILD_SPEC 4.3)
const PLAY_EVENTS_BASE = 64;        // spare events of a play (BUILD_SPEC 4.3)

export const IDLE = "idle";         // phase: standing, doors closed, nothing to do
export const MOVING = "moving";     // phase: on a leg toward a stop
export const OPENING = "opening";   // phase: at a stop, the doors are opening
export const OPEN = "open";         // phase: at a stop, passengers go through one at a time
export const CLOSING = "closing";   // phase: at a stop, the doors are closing

// ---------------------------------------------------------------------------
// PUBLIC: motion (sim/motion.py)
// ---------------------------------------------------------------------------

/** One flight toward a target floor; every number is fixed when it is made (BUILD_SPEC 3). */
export class Leg
{
    /**
     * t0: start, s. x0: start position, floors. v0: start speed toward the target, floors/s, 0 or more.
     * target: the floor where it ends at rest. vMax: top speed, floors/s. accel: floors/s², braking equal.
     */
    constructor(t0, x0, v0, target, vMax, accel)
    {
        this.t0 = t0;
        this.x0 = x0;
        this.v0 = v0;
        this.target = target;
        this.accel = accel;
        this.dir = -1;
        if (target > x0)
        {
            this.dir = 1;
        }
        let dist = target - x0;
        if (dist < 0.0)
        {
            dist = -dist;
        }
        let peak = Math.sqrt(accel * dist + v0 * v0 / 2.0);
        if (peak > vMax)
        {
            peak = vMax;
        }
        if (peak < v0)
        {
            peak = v0;
        }
        this.peak = peak;
        this.tAcc = (peak - v0) / accel;
        this.dAcc = (peak * peak - v0 * v0) / (2.0 * accel);
        const dDec = peak * peak / (2.0 * accel);
        let cruise = dist - this.dAcc - dDec;
        if (cruise < 0.0)
        {
            cruise = 0.0;
        }
        this.cruise = cruise;
        this.tCruise = 0.0;
        if (peak > 0.0)
        {
            this.tCruise = cruise / peak;
        }
        this.tDec = peak / accel;
        this.tEnd = t0 + this.tAcc + this.tCruise + this.tDec;
    }

    /** Returns [position in floors, speed toward the target] at time t, s. */
    at(t)
    {
        if (t >= this.tEnd)
        {
            return [this.target, 0.0];
        }
        let s = t - this.t0;
        if (s <= 0.0)
        {
            return [this.x0, this.v0];
        }
        if (s < this.tAcc)
        {
            const gone = this.v0 * s + 0.5 * this.accel * s * s;
            return [this.x0 + this.dir * gone, this.v0 + this.accel * s];
        }
        s = s - this.tAcc;
        if (s < this.tCruise)
        {
            const gone = this.dAcc + this.peak * s;
            return [this.x0 + this.dir * gone, this.peak];
        }
        s = s - this.tCruise;
        const gone = this.dAcc + this.cruise + this.peak * s - 0.5 * this.accel * s * s;
        let speed = this.peak - this.accel * s;
        if (speed < 0.0)
        {
            speed = 0.0;
        }
        return [this.x0 + this.dir * gone, speed];
    }
}

/** Returns the floors needed to stop from speed v (floors/s) at braking accel (floors/s²). */
export function brakingDistance(v, accel)
{
    return v * v / (2.0 * accel);
}

// ---------------------------------------------------------------------------
// PUBLIC: one passenger (sim/model.py Trip)
// ---------------------------------------------------------------------------

/** One passenger from the request to the destination (BUILD_SPEC 4.1). Times are null until they happen. */
export class Trip
{
    /** number, requestId, firstId, tFirst, tReq, src, dst, attempt, draw: as in sim/model.py. */
    constructor(number, requestId, firstId, tFirst, tReq, src, dst, attempt = 1, draw = 0.0)
    {
        this.number = number;
        this.requestId = requestId;
        this.firstId = firstId;
        this.tFirst = tFirst;
        this.tReq = tReq;
        this.src = src;
        this.dst = dst;
        this.want = dst > src ? 1 : -1;
        this.attempt = attempt;
        this.draw = draw;
        this.pickupS = null;
        this.dropoffS = null;
        this.arrivalS = null;
        this.boardedS = null;
        this.exitedS = null;
        this.leftS = null;
        this.elevatorId = null;
        this.explain = null;    // the allocator's numbers behind its answer, for the "why" panel
    }

    /** Returns a copy for a look-ahead play. */
    copy()
    {
        const c = Object.assign(Object.create(Trip.prototype), this);
        return c;
    }
}

// ---------------------------------------------------------------------------
// PUBLIC: one elevator (sim/elevator_machine.py)
// ---------------------------------------------------------------------------

/** The state of one elevator and the rules that move it (BUILD_SPEC 4.1 and 4.2). */
export class ElevatorMachine
{
    /** model: the elevator as built. weightKg: one passenger, kg. useDraws: real (true) or mean boarding. */
    constructor(model, weightKg, useDraws)
    {
        this.model = model;
        this.weightKg = weightKg;
        this.useDraws = useDraws;
        this.floor = model.initialFloor;
        this.phase = IDLE;
        this.dir = 0;
        this.leg = null;
        this.nextTime = Infinity;
        this.riders = [];
        this.waiting = [];
        this.left = [];
        this.tDoors = 0.0;
        this.arriveS = 0.0;
        this.stop = newStop(model.initialFloor, 0.0, 0.0);
        this.segmentT0 = 0.0;
        this.events = [];
        this.finishedStops = [];
        this.segments = [];
        this.released = [];
        this.departed = false;
        this.parking = false;    // on a leg with nobody to serve at its end (decision D61)
        this.emergency = false;  // fire or breakdown: stop at the nearest floor and let everyone out (D85)
        this.goingOut = [];      // riders stepping out at an emergency stop, not at their own floor
        this.ejected = [];       // riders out at an emergency stop, to ask again from that floor
    }

    /** Returns one passenger's seconds to get in (and out). p: the passenger. */
    boardingTime(p)
    {
        if (!this.useDraws)
        {
            return this.model.boardingMean;
        }
        let own = this.model.boardingMean + this.model.boardingStd * p.draw;
        if (own < this.model.boardingMin)
        {
            own = this.model.boardingMin;
        }
        return own;
    }

    /** Checks whether one more passenger fits, by persons and by weight (PLAN 6.3). */
    hasRoom()
    {
        const n = this.riders.length;
        if (n >= this.model.maxPersons)
        {
            return false;
        }
        return (n + 1) * this.weightKg <= this.model.maxWeightKg + EPS;
    }

    /** Returns the direction of the next leg, decided while standing: +1, -1 or 0. t: now, s. */
    nextDir(t)
    {
        if (this.riders.length > 0)
        {
            if (this.riders[0].dst > this.floor)
            {
                return 1;
            }
            return -1;
        }
        if (this.waiting.length === 0)
        {
            return 0;
        }
        let first = this.dir;
        if (first === 0)
        {
            const p = firstInOrder(this.waiting);
            first = p.want;
            if (p.src > this.floor)
            {
                first = 1;
            }
            if (p.src < this.floor)
            {
                first = -1;
            }
        }
        let d = first;
        for (let round = 0; round < 2; round++)
        {
            let here = false;
            let beyond = false;
            for (const p of this.waiting)
            {
                if (p.src === this.floor && p.want === d && p.tReq <= t + EPS)
                {
                    here = true;
                }
                if ((p.src - this.floor) * d > 0)
                {
                    beyond = true;
                }
            }
            if (here || beyond)
            {
                return d;
            }
            d = -d;
        }
        return 0;
    }

    /** Returns the line at this floor for direction d, in boarding order. t: now, s. */
    boardable(t, d)
    {
        const line = [];
        for (const p of this.waiting)
        {
            if (p.src === this.floor && p.want === d && p.tReq <= t + EPS)
            {
                let place = line.length;
                while (place > 0 && comesBefore(p, line[place - 1]))
                {
                    place = place - 1;
                }
                line.splice(place, 0, p);
            }
        }
        return line;
    }

    /** Returns the next stop of a sweep, or null. x: floors. v: floors/s. d: ±1. current: the stop headed for. */
    pickTarget(x, v, d, current = null)
    {
        const need = brakingDistance(v, this.model.accel);
        let best = null;
        for (const p of this.riders)
        {
            if (ahead(p.dst, x, d, need, current))
            {
                if (best === null || (p.dst - best) * d < 0)
                {
                    best = p.dst;
                }
            }
        }
        for (const p of this.waiting)
        {
            if (p.want === d && ahead(p.src, x, d, need, current))
            {
                if (best === null || (p.src - best) * d < 0)
                {
                    best = p.src;
                }
            }
        }
        if (best !== null)
        {
            return best;
        }
        for (const p of this.waiting)
        {
            if (p.want === -d && ahead(p.src, x, d, need, current))
            {
                if (best === null || (p.src - best) * d > 0)
                {
                    best = p.src;
                }
            }
        }
        return best;
    }

    /** Decides what a standing elevator with closed doors does. t: now, s. Throws when no stop lies ahead. */
    decide(t)
    {
        if (this.emergency)
        {
            // stuck at this floor: open again while anyone is inside, otherwise stand still (D85)
            this.dir = 0;
            if (this.riders.length > 0)
            {
                this.enter(OPENING, t);
                this.arriveS = t;
                this.nextTime = t + this.model.doorOpen;
                return;
            }
            this.enter(IDLE, t);
            this.nextTime = Infinity;
            return;
        }
        const d = this.nextDir(t);
        this.dir = d;
        if (d === 0)
        {
            this.enter(IDLE, t);
            this.nextTime = Infinity;
            return;
        }
        if (this.boardable(t, d).length > 0)
        {
            this.enter(OPENING, t);
            this.arriveS = t;
            this.nextTime = t + this.model.doorOpen;
            return;
        }
        const target = this.pickTarget(this.floor, 0.0, d);
        if (target === null)
        {
            throw new Error(`elevator ${this.model.id}: direction ${d} chosen at floor ${this.floor}, no stop ahead`);
        }
        this.enter(MOVING, t);
        this.leg = new Leg(t, this.floor, 0.0, target, this.model.vMax, this.model.accel);
        this.nextTime = this.leg.tEnd;
    }

    /** Sends an idle elevator to a floor to wait with closed doors (D61). floor: where. t: now, s. */
    park(floor, t)
    {
        if (this.phase !== IDLE || floor === this.floor || !this.model.floorSet.has(floor))
        {
            throw new Error(`elevator ${this.model.id}: cannot park at floor ${floor} now`);
        }
        this.enter(MOVING, t);
        this.parking = true;
        this.leg = new Leg(t, this.floor, 0.0, floor, this.model.vMax, this.model.accel);
        this.nextTime = this.leg.tEnd;
    }

    /**
     * Stops for an emergency (fire or breakdown, D85): a moving elevator stops at the nearest floor it can
     * still brake for, opens there and lets every rider out; they ask again from that floor. t: now, s.
     */
    emergencyStop(t)
    {
        this.emergency = true;
        if (this.phase === MOVING)
        {
            const leg = this.leg;
            const [x, v] = leg.at(t);
            const target = this.nearestBrakeFloor(x, v, leg.dir);
            if (target !== leg.target)
            {
                this.closeSegment(t);
                this.leg = new Leg(t, x, v, target, this.model.vMax, this.model.accel);
                this.nextTime = this.leg.tEnd;
            }
        }
    }

    /** Turns a parking leg into service the moment a passenger is assigned (D61). t: now, s. */
    endParking(t)
    {
        const leg = this.leg;
        this.parking = false;
        const [x, v] = leg.at(t);
        if (v <= 0.0)
        {
            this.closeSegment(t);
            this.leg = null;
            this.phase = IDLE;
            this.decide(t);
            return;
        }
        let target = this.pickTarget(x, v, leg.dir);
        if (target === null)
        {
            target = this.nearestBrakeFloor(x, v, leg.dir);
            this.parking = true;
        }
        this.dir = leg.dir;
        this.closeSegment(t);
        this.leg = new Leg(t, x, v, target, this.model.vMax, this.model.accel);
        this.nextTime = this.leg.tEnd;
    }

    /** Returns the nearest floor of this elevator it can still stop at going on in direction d. */
    nearestBrakeFloor(x, v, d)
    {
        const need = brakingDistance(v, this.model.accel);
        let best = this.leg.target;
        for (const floor of this.model.floors)
        {
            if (ahead(floor, x, d, need, null) && (floor - best) * d < 0)
            {
                best = floor;
            }
        }
        return best;
    }

    /** Takes a passenger the allocator gave to this elevator. p: the passenger. t: now, s. */
    assign(p, t)
    {
        this.waiting.push(p);
        if (this.parking)
        {
            this.endParking(t);
        }
        else if (this.phase === IDLE)
        {
            this.decide(t);
        }
        else if (this.phase === MOVING)
        {
            const leg = this.leg;
            const [x, v] = leg.at(t);
            const target = this.pickTarget(x, v, leg.dir, leg.target);
            if (target === null)
            {
                throw new Error(`elevator ${this.model.id}: on its way to floor ${leg.target}, no stop ahead`);
            }
            if (target !== leg.target)
            {
                this.closeSegment(t);
                this.leg = new Leg(t, x, v, target, this.model.vMax, this.model.accel);
                this.nextTime = this.leg.tEnd;
            }
        }
    }

    /** Handles the machine's own next event. t: now, s (the caller passes nextTime). */
    onEvent(t)
    {
        this.departed = false;
        if (this.parking)
        {
            const leg = this.leg;
            this.closeSegment(t);
            this.floor = leg.target;
            this.leg = null;
            this.parking = false;
            this.phase = IDLE;
            this.nextTime = Infinity;
            if (this.waiting.length > 0)
            {
                this.decide(t);
            }
            return;
        }
        if (this.phase === MOVING)
        {
            const leg = this.leg;
            this.enter(OPENING, t);
            this.floor = leg.target;
            this.leg = null;
            this.arriveS = t;
            this.nextTime = t + this.model.doorOpen;
        }
        else if (this.phase === OPENING)
        {
            this.enter(OPEN, t);
            this.tDoors = t;
            this.stop = newStop(this.floor, this.arriveS, t);
            for (const p of this.riders)
            {
                if (p.dst === this.floor)
                {
                    p.dropoffS = t;
                    this.events.push({ kind: "DROPOFF", trip: p, time: t });
                }
            }
            this.nextAction(t);
        }
        else if (this.phase === OPEN)
        {
            this.nextAction(t);
        }
        else if (this.phase === CLOSING)
        {
            this.stop.doorsClosedS = t;
            this.finishedStops.push(this.stop);
            this.decide(t);
            if (this.phase !== OPENING)
            {
                this.departed = true;
                while (this.left.length > 0)
                {
                    const p = firstInOrder(this.left);
                    take(this.left, p);
                    p.leftS = t;
                    this.released.push(p);
                }
            }
        }
        else
        {
            throw new Error(`elevator ${this.model.id}: an event at ${t} s, but it is idle and expects none`);
        }
    }

    /** Lets the next passenger through the open doors, or starts to close them (PLAN 6.2). t: now, s. */
    nextAction(t)
    {
        this.ejected.push(...this.goingOut);
        this.goingOut.length = 0;
        const out = this.riders.filter((p) => p.dst === this.floor);
        if (out.length === 0 && this.emergency && this.riders.length > 0)
        {
            // an emergency stop: everyone gets out here, not at their own floor (D85)
            const p = firstInOrder(this.riders);
            take(this.riders, p);
            this.stop.exits += 1;
            p.exitFloor = this.floor;
            p.exitedS = t + this.boardingTime(p);
            this.events.push({ kind: "EXITED", trip: p, time: p.exitedS });
            this.goingOut.push(p);
            this.nextTime = p.exitedS;
            return;
        }
        if (out.length > 0)
        {
            const p = firstInOrder(out);
            take(this.riders, p);
            this.stop.exits += 1;
            p.exitedS = t + this.boardingTime(p);
            this.events.push({ kind: "EXITED", trip: p, time: p.exitedS });
            this.nextTime = p.exitedS;
            return;
        }
        const d = this.nextDir(t);
        let queue = [];
        if (d !== 0)
        {
            queue = this.boardable(t, d);
        }
        if (queue.length > 0)
        {
            const p = queue[0];
            if (this.hasRoom())
            {
                take(this.waiting, p);
                this.riders.push(p);
                this.dir = d;
                p.pickupS = later(this.tDoors, p.tReq);
                p.arrivalS = p.pickupS;
                this.events.push({ kind: "PICKUP", trip: p, time: p.pickupS });
                this.stop.boardings += 1;
                p.boardedS = t + this.boardingTime(p);
                this.events.push({ kind: "BOARDED", trip: p, time: p.boardedS });
                this.nextTime = p.boardedS;
                return;
            }
            for (const q of queue)
            {
                take(this.waiting, q);
                this.left.push(q);
                q.arrivalS = later(this.tDoors, q.tReq);
                this.stop.leftBehind += 1;
            }
        }
        this.enter(CLOSING, t);
        this.stop.closingStartS = t;
        this.nextTime = t + this.model.doorClose;
    }

    /** Returns the floor of a state report: standing its floor, moving the last floor passed (BUILD_SPEC 6). */
    reportedFloor(t)
    {
        if (this.phase !== MOVING)
        {
            return this.floor;
        }
        const leg = this.leg;
        const [x] = leg.at(t);
        if (leg.dir > 0)
        {
            let passed = Math.floor(x + EPS);
            if (passed > leg.target - 1)
            {
                passed = leg.target - 1;
            }
            return passed;
        }
        let passed = Math.ceil(x - EPS);
        if (passed < leg.target + 1)
        {
            passed = leg.target + 1;
        }
        return passed;
    }

    /** Returns a copy to play forward with mean boarding times; nothing it does changes this machine. */
    copyForLookAhead()
    {
        const twin = new ElevatorMachine(this.model, this.weightKg, false);
        twin.floor = this.floor;
        twin.phase = this.phase;
        twin.dir = this.dir;
        twin.leg = this.leg;
        twin.nextTime = this.nextTime;
        twin.riders = this.riders.map((p) => p.copy());
        twin.waiting = this.waiting.map((p) => p.copy());
        twin.left = this.left.map((p) => p.copy());
        twin.tDoors = this.tDoors;
        twin.arriveS = this.arriveS;
        twin.stop = Object.assign({}, this.stop);
        twin.segmentT0 = this.segmentT0;
        twin.parking = this.parking;
        twin.emergency = this.emergency;
        return twin;
    }

    /** Ends the running piece of the track at t (s) and starts the next one there. */
    closeSegment(t)
    {
        if (t > this.segmentT0)
        {
            let piece = { kind: this.phase, t0: this.segmentT0, t1: t, floor: this.floor };
            if (this.phase === MOVING)
            {
                const leg = this.leg;
                piece = { kind: "move", t0: this.segmentT0, t1: t, x0: leg.x0, v0: leg.v0, target: leg.target };
            }
            this.segments.push(piece);
            this.segmentT0 = t;
        }
    }

    /** Changes the phase and ends the track piece of the old one. phase: the new one. t: now, s. */
    enter(phase, t)
    {
        this.closeSegment(t);
        this.phase = phase;
    }
}

/** Returns the most events a machine may need until nothing is left (BUILD_SPEC 4.3). trips: passengers. */
export function maxPlayEvents(trips)
{
    return PLAY_EVENTS_PER_TRIP * trips + PLAY_EVENTS_BASE;
}

/** Runs a machine's own events until none is left. Returns the count; throws past the guard. */
export function playToEnd(machine)
{
    const limit = maxPlayEvents(machine.riders.length + machine.waiting.length + machine.left.length);
    let events = 0;
    while (machine.nextTime < Infinity)
    {
        if (events >= limit)
        {
            throw new Error(`elevator ${machine.model.id}: its plan did not end after ${limit} events`);
        }
        machine.onEvent(machine.nextTime);
        events = events + 1;
    }
    return events;
}

/** Returns the queue of a state report: the stop it is at or heads for, then the later ones (BUILD_SPEC 6). */
export function plannedStops(machine, limit)
{
    const twin = machine.copyForLookAhead();
    playToEnd(twin);
    const floors = [];
    for (const stop of twin.finishedStops)
    {
        if (floors.length < limit && (floors.length === 0 || floors[floors.length - 1] !== stop.floor))
        {
            floors.push(stop.floor);
        }
    }
    return floors;
}

/** Checks whether passenger a stands before b in boarding order: request time, then number (4.3 rule 5). */
export function comesBefore(a, b)
{
    if (a.tReq < b.tReq)
    {
        return true;
    }
    return a.tReq === b.tReq && a.number < b.number;
}

/** Returns the first passenger of a non-empty list in boarding order. */
export function firstInOrder(trips)
{
    let first = trips[0];
    for (const p of trips)
    {
        if (comesBefore(p, first))
        {
            first = p;
        }
    }
    return first;
}

// ---------------------------------------------------------------------------
// PUBLIC: the world (sim/engine.py), one step at a time
// ---------------------------------------------------------------------------

/**
 * One run. Make it, then call start(), then advanceTo(t) as the clock goes; addRequest() and setService()
 * may be called between steps. Every change is told to onEvent(kind, data) for the page.
 */
export class World
{
    /**
     * config: a parsed config (web/live/contract.js). requests: its request list, times not decreasing.
     * allocator: an object with configure, setMethod, setService, reportState, allocate, explain.
     * options: { weightKg, outOfService: [ids], method, explain: bool, onEvent(kind, data) }.
     */
    constructor(config, requests, allocator, options = {})
    {
        this.config = config;
        this.allocator = allocator;
        this.weightKg = options.weightKg ?? DEFAULT_WEIGHT_KG;
        this.outOfService = new Set(options.outOfService ?? []);
        this.method = options.method ?? null;
        this.askExplain = options.explain ?? false;
        this.onEvent = options.onEvent ?? (() => {});
        this.machines = config.elevators.map((model) => new ElevatorMachine(model, this.weightKg, true));
        this.timeS = 0.0;
        this.trips = [];
        this.retries = [];
        this.takenIds = new Set();
        this.rows = requests.length;
        this.events = 0;
        this.lastEventS = -Infinity;
        this.nearTies = 0;
        this.parkings = 0;
        this.playEvents = this.machines.map(() => 0);
        this.playLimits = this.machines.map(() => maxPlayEvents(0));
        this.stops = [];
        this.tracks = this.machines.map(() => []);
        this.requests = requests.slice();
        this.nextRow = 0;
        this.liveCount = 0;
        checkScenario(config, this.requests, this.outOfService, this.weightKg);
        for (const r of this.requests)
        {
            this.takenIds.add(r.requestId);
        }
        this.rng = new PyRandom(config.seed);
        this.draws = this.requests.map(() => this.rng.gauss()); // one per row, before the run (PLAN 6.8 item 6)
    }

    /** Sends the building, the method and the elevators out of service to the allocator. */
    start()
    {
        this.allocator.configure(this.config);
        if (this.method !== null)
        {
            this.allocator.setMethod(this.method);
        }
        for (const m of this.machines)
        {
            if (this.outOfService.has(m.model.id))
            {
                this.allocator.setService(m.model.id, 0.0, false);
            }
        }
    }

    /** Returns the time of the earliest pending item, s, or Infinity when the run is over. */
    nextItemTime()
    {
        let t = Infinity;
        for (const m of this.machines)
        {
            t = Math.min(t, m.nextTime);
        }
        if (this.nextRow < this.requests.length)
        {
            t = Math.min(t, Math.max(this.timeS, this.requests[this.nextRow].timeS));
        }
        if (this.retries.length > 0)
        {
            t = Math.min(t, Math.max(this.timeS, this.retries[0].tReq));
        }
        return t;
    }

    /** Checks whether nothing is left to do. */
    finished()
    {
        return this.nextItemTime() === Infinity;
    }

    /**
     * Handles every pending item whose time is at most t, then moves the clock to t (BUILD_SPEC 5).
     * t: the clock time to reach, s. Returns how many items were handled.
     */
    advanceTo(t)
    {
        let handled = 0;
        while (true)
        {
            let tEvent = Infinity;
            for (const m of this.machines)
            {
                tEvent = Math.min(tEvent, m.nextTime);
            }
            let tFile = Infinity;
            if (this.nextRow < this.requests.length)
            {
                tFile = this.requests[this.nextRow].timeS;
            }
            let tRetry = Infinity;
            if (this.retries.length > 0)
            {
                tRetry = this.retries[0].tReq;
            }
            const fromFile = tFile <= tRetry + EPS;
            const tAsk = fromFile ? tFile : tRetry;
            if (tEvent === Infinity && tAsk === Infinity)
            {
                break;
            }
            if (tEvent <= Math.max(this.timeS, tAsk) + EPS)
            {
                if (tEvent > t)
                {
                    break;
                }
                const machine = this.machines.find((m) => m.nextTime === tEvent);
                this.timeS = Math.max(this.timeS, machine.nextTime);
                this.elevatorEvent(machine);
                handled++;
                continue;
            }
            if (Math.max(this.timeS, tAsk) > t)
            {
                break;
            }
            this.timeS = Math.max(this.timeS, tAsk);
            let trip;
            if (fromFile)
            {
                const asked = this.requests[this.nextRow];
                const before = Math.abs(asked.timeS - this.lastEventS);
                if (before <= NEAR_TIE_S || Math.abs(tEvent - asked.timeS) <= NEAR_TIE_S)
                {
                    this.nearTies += 1;
                }
                trip = new Trip(0, asked.requestId, asked.requestId, asked.timeS, 0.0, asked.src, asked.dst);
                trip.draw = this.draws[this.nextRow];
                trip.live = asked.live === true;
                this.nextRow += 1;
            }
            else
            {
                trip = this.retries.shift();
            }
            this.request(trip);
            handled++;
        }
        if (t !== Infinity && t > this.timeS)
        {
            this.timeS = t;
        }
        return handled;
    }

    /**
     * Adds a passenger now, while the run goes on (the page's "add a passenger").
     * src, dst: floors. Returns the new request. Throws when no elevator in service stops at both floors.
     */
    addRequest(src, dst)
    {
        if (src === dst)
        {
            throw new Error("the two floors are the same");
        }
        if (!this.machines.some((m) => !this.outOfService.has(m.model.id) && serves(m.model, src) && serves(m.model, dst)))
        {
            throw new Error(`no elevator in service stops at both ${src} and ${dst}`);
        }
        this.liveCount += 1;
        let id = `live${this.liveCount}`;
        while (this.takenIds.has(id))
        {
            id = id + "~";
        }
        this.takenIds.add(id);
        const request = { requestId: id, timeS: this.timeS, src, dst, live: true };
        let place = this.requests.length;
        while (place > this.nextRow && this.requests[place - 1].timeS > request.timeS)
        {
            place--;
        }
        this.requests.splice(place, 0, request);
        this.draws.splice(place, 0, this.rng.gauss());
        this.rows += 1;
        return request;
    }

    /**
     * Takes an elevator out of service or back in, now (teacher: never send a passenger to a broken one).
     * Those still waiting for it ask again at once and go to another elevator; it gets no new ones and does
     * not park while it is out (D80). For a fire or a breakdown (evacuate) it stops at the nearest floor and
     * everyone inside gets out there and asks again from that floor (D85); the emergency button keeps its
     * stretcher inside. id: the elevator. inService: back (true) or out. evacuate: an emergency stop.
     */
    setService(id, inService, evacuate = false)
    {
        if (inService)
        {
            this.outOfService.delete(id);
        }
        else
        {
            const others = this.machines.filter((m) => m.model.id !== id && !this.outOfService.has(m.model.id));
            if (others.length === 0)
            {
                throw new Error("at least one elevator must stay in service");
            }
            const machine = this.machines.find((m) => m.model.id === id);
            const floors = [...machine.model.floorSet];
            for (const a of floors)
            {
                for (const b of floors)
                {
                    if (a !== b && !others.some((m) => serves(m.model, a) && serves(m.model, b)))
                    {
                        // its passengers would have nowhere to go (contract rule 6): the page says so (D80)
                        throw new Error(`only:${a}:${b}`);
                    }
                }
            }
            this.outOfService.add(id);
        }
        this.allocator.setService(id, this.timeS, inService);
        this.onEvent("service", { id, inService, time: this.timeS });
        if (!inService)
        {
            const machine = this.machines.find((m) => m.model.id === id);
            machine.released.push(...machine.waiting);
            machine.waiting.length = 0;
            this.askAgain(machine, "broken");
            if (evacuate)
            {
                machine.emergencyStop(this.timeS);
                this.collect(machine);
                const index = this.machines.indexOf(machine);
                this.playEvents[index] = 0;
                this.playLimits[index] = maxPlayEvents(machine.riders.length + machine.left.length);
            }
        }
        else
        {
            this.machines.find((m) => m.model.id === id).emergency = false;
        }
    }

    /** Returns the rows of output.csv, sorted as sim/contract_io.py writes them (decision D13). */
    outputRows()
    {
        const rows = [];
        for (const p of this.trips)
        {
            rows.push([p.requestId, p.tReq, p.src, p.dst, p.elevatorId, "ASSIGN", p.src, p.number, 0]);
            if (p.pickupS !== null)
            {
                rows.push([p.requestId, p.pickupS, p.src, p.dst, p.elevatorId, "PICKUP", p.src, p.number, 1]);
            }
            if (p.dropoffS !== null)
            {
                rows.push([p.requestId, p.dropoffS, p.src, p.dst, p.elevatorId, "DROPOFF", p.dst, p.number, 2]);
            }
        }
        const keyed = rows.map((r) => ({ printed: r[1].toFixed(2), row: r }));
        keyed.sort((a, b) => (parseFloat(a.printed) - parseFloat(b.printed)) || (a.row[7] - b.row[7]) || (a.row[8] - b.row[8]));
        return keyed.map((k) => [k.row[0], k.printed, k.row[2], k.row[3], k.row[4], k.row[5], k.row[6]]);
    }

    /** Returns output.csv as text (contract section 9). */
    outputCsv()
    {
        const lines = ["request_id,time_s,src,dst,elevator_id,event,floor"];
        for (const r of this.outputRows())
        {
            lines.push(r.map(csvCell).join(","));
        }
        return lines.join("\n") + "\n";
    }

    /** Returns stops.csv as text: one row per door opening, as sim/recording.py writes it (sheet item 10). */
    stopsCsv()
    {
        const lines = ["elevator_id,floor,arrive_s,doors_open_s,closing_start_s,doors_closed_s,exits,boardings,left_behind"];
        for (const s of this.stops)
        {
            const times = [s.arriveS, s.doorsOpenS, s.closingStartS, s.doorsClosedS].map((v) => v.toFixed(2));
            lines.push([csvCell(s.elevatorId), s.floor, ...times, s.exits, s.boardings, s.leftBehind].join(","));
        }
        return lines.join("\n") + "\n";
    }

    // -----------------------------------------------------------------------
    // HELPERS
    // -----------------------------------------------------------------------

    /** Handles one elevator's own event; at a departure reports it and makes the retries. */
    elevatorEvent(machine)
    {
        this.events += 1;
        const index = this.machines.indexOf(machine);
        this.playEvents[index] += 1;
        if (this.playEvents[index] > this.playLimits[index])
        {
            throw new Error(`the run did not end: elevator "${machine.model.id}" had more than ${this.playLimits[index]} events since its last new passenger`);
        }
        machine.onEvent(this.timeS);
        this.lastEventS = this.timeS;
        this.collect(machine);
        if (machine.ejected.length > 0)
        {
            this.askAgain(machine, "evacuated", machine.ejected);
        }
        if (machine.departed)
        {
            this.report(machine);
            this.askAgain(machine, "full");
            if (this.method === PARKING_METHOD && machine.phase === IDLE && !this.outOfService.has(machine.model.id))
            {
                this.park(machine);
            }
        }
    }

    /**
     * Makes a new request for every passenger an elevator let go: left behind because it was full, or
     * waiting for it when it broke (D80), or let out at an emergency stop (D85, asks from that floor).
     * machine: the elevator. why: "full", "broken" or "evacuated", for the page. list: who asks again.
     */
    askAgain(machine, why, list = machine.released)
    {
        for (const old of list)
        {
            const attempt = old.attempt + 1;
            if (old.attempt > this.rows)
            {
                throw new Error(`the run did not end: passenger "${old.firstId}" was left behind ${old.attempt} times`);
            }
            let newId = `${old.firstId}~${attempt}`;
            while (this.takenIds.has(newId))
            {
                newId = newId + "~";
            }
            this.takenIds.add(newId);
            const src = old.exitFloor ?? old.src;
            const again = new Trip(0, newId, old.firstId, old.tFirst, this.timeS, src, old.dst, attempt, old.draw);
            again.live = old.live;
            this.retries.push(again);
            this.onEvent("left", { trip: old, again, why });
        }
        list.length = 0;
    }

    /** Asks the allocator where an elevator that just went idle should wait, and sends it there (D61). */
    park(machine)
    {
        const floor = this.allocator.park(machine.model.id, this.timeS);
        if (floor === null || floor === machine.floor)
        {
            return;
        }
        if (!machine.model.floorSet.has(floor))
        {
            throw new Error(`the allocator parked "${machine.model.id}" at floor ${floor}, where it does not stop`);
        }
        machine.park(floor, this.timeS);
        this.collect(machine);
        this.parkings += 1;
        this.onEvent("park", { id: machine.model.id, floor, time: this.timeS });
    }

    /** Sends one request at the clock's time: reports, question, check, assignment. trip: the passenger. */
    request(trip)
    {
        const now = this.timeS;
        for (const m of this.machines)
        {
            this.report(m);
        }
        trip.number = this.trips.length + 1;
        trip.tReq = now;
        const request = { requestId: trip.requestId, timeS: now, src: trip.src, dst: trip.dst };
        const answer = this.allocator.allocate(request);
        const chosen = this.checkAnswer(request, answer);
        trip.elevatorId = chosen.model.id;
        this.trips.push(trip);
        chosen.assign(trip, now);
        this.collect(chosen);
        const index = this.machines.indexOf(chosen);
        this.playEvents[index] = 0;
        this.playLimits[index] = maxPlayEvents(chosen.riders.length + chosen.waiting.length + chosen.left.length);
        if (this.askExplain)
        {
            trip.explain = this.allocator.explain();
        }
        this.onEvent("assign", { trip });
    }

    /** Sends the state of one elevator at the clock's time (BUILD_SPEC 6). */
    report(machine)
    {
        const now = this.timeS;
        const persons = machine.riders.length;
        const state = {
            elevatorId: machine.model.id,
            timeS: now,
            floor: machine.reportedFloor(now),
            queue: plannedStops(machine, MAX_QUEUE_REPORT),
            persons,
            loadKg: persons * this.weightKg,
        };
        this.allocator.reportState(state);
    }

    /** Returns the elevator an answer names, after checking it (PLAN I1). */
    checkAnswer(request, answer)
    {
        const start = `the allocator answered request "${request.requestId}" with "${answer}"`;
        const machine = this.machines.find((m) => m.model.id === answer);
        if (!machine)
        {
            throw new Error(`${start}, but there is no such elevator in this building`);
        }
        if (this.outOfService.has(machine.model.id))
        {
            throw new Error(`${start}, but that elevator is out of service`);
        }
        for (const floor of [request.src, request.dst])
        {
            if (!serves(machine.model, floor))
            {
                throw new Error(`${start}, but that elevator does not stop at floor ${floor}`);
            }
        }
        return machine;
    }

    /** Moves what one elevator just reported into the run: stops, track pieces, passenger events. */
    collect(machine)
    {
        for (const stop of machine.finishedStops)
        {
            this.stops.push(Object.assign({ elevatorId: machine.model.id }, stop));
        }
        const index = this.machines.indexOf(machine);
        for (const piece of machine.segments)
        {
            this.tracks[index].push(piece);
        }
        for (const e of machine.events)
        {
            this.onEvent(e.kind, { trip: e.trip, time: e.time, elevatorId: machine.model.id });
        }
        machine.finishedStops.length = 0;
        machine.segments.length = 0;
        machine.events.length = 0;
    }
}

/** Checks whether an elevator model stops at a floor. */
export function serves(model, floor)
{
    return model.floorSet.has(floor);
}

// ---------------------------------------------------------------------------
// HELPERS
// ---------------------------------------------------------------------------

/** Returns a fresh stop record. floor: where. arriveS: the stop started, s. t: the doors are fully open, s. */
function newStop(floor, arriveS, t)
{
    return {
        floor,
        arriveS,
        doorsOpenS: t,
        closingStartS: t,
        doorsClosedS: t,
        exits: 0,
        boardings: 0,
        leftBehind: 0,
    };
}

/** Checks whether a floor is ahead of the elevator (4.3 rule 4). */
function ahead(floor, x, d, need, current)
{
    if (current !== null && floor === current)
    {
        return true;
    }
    const dist = (floor - x) * d;
    return dist > EPS && dist >= need - BRAKE_SLACK;
}

/** Removes one passenger from a list, keeping the others' order. */
function take(trips, p)
{
    const index = trips.indexOf(p);
    if (index >= 0)
    {
        trips.splice(index, 1);
    }
}

/** Returns the later of two times, s. */
function later(a, b)
{
    return a > b ? a : b;
}

/** Returns one CSV cell, quoted when it holds a comma, a quote or a line break. */
function csvCell(value)
{
    const text = String(value);
    if (/[",\n\r]/.test(text))
    {
        return '"' + text.replace(/"/g, '""') + '"';
    }
    return text;
}

/** Refuses a scenario that cannot run, before anything is sent (BUILD_SPEC 5). Throws in plain words. */
function checkScenario(config, requests, outOfService, weightKg)
{
    for (const name of outOfService)
    {
        if (!config.elevators.some((e) => e.id === name))
        {
            throw new Error(`the scenario takes "${name}" out of service, but the building has no such elevator`);
        }
    }
    for (const e of config.elevators)
    {
        if (e.maxWeightKg + EPS < weightKg)
        {
            throw new Error(`elevator "${e.id}" carries at most ${e.maxWeightKg} kg, less than one passenger of ${weightKg} kg`);
        }
    }
    for (const r of requests)
    {
        const served = config.elevators.some((e) => !outOfService.has(e.id) && serves(e, r.src) && serves(e, r.dst));
        if (!served)
        {
            throw new Error(`request "${r.requestId}" (floor ${r.src} to ${r.dst}): no elevator in service stops at both floors`);
        }
    }
}
