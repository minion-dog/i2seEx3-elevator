#!/usr/bin/env python3
"""REFERENCE ONLY: a THROWAWAY prototype of the Ex3 rule set (planning chat, 1 Dec 2026).
Not project code, not a design to copy: read it, do not import it.

It answers three questions before the plan is approved:
  1. Are the rules of the plan (elevator rule, stop rule, full-elevator rule) complete and deterministic?
  2. Do they reproduce the class contract's worked example and the two-request example by hand?
  3. Does "Least added time" beat "Nearest elevator" on simple traffic?

Shortcuts taken on purpose: one process, the allocator reads the simulator's objects directly
(no wire, no C), every passenger weighs 80 kg, no outages.

Usage, from the repo root (standard library only, about 20 seconds):
    python3 reference/rules_prototype.py contract/example.config.json

The rules it follows are written in plans/PLAN.md, section 6. Where this file and the plan disagree, the plan wins.
"""

import heapq
import json
import math
import random
import sys

EPS = 1e-9
PASSENGER_KG = 80.0
TIE_BAND_S = 1e-6


# ---------------------------------------------------------------- motion
class Leg:
    """One flight toward a target floor, from position x0 with speed v0 (>= 0, toward the target)."""

    def __init__(self, t0, x0, v0, target, v_max, accel):
        self.t0, self.x0, self.v0, self.target = t0, x0, v0, target
        self.dir = 1 if target > x0 else -1
        dist = abs(target - x0)
        peak = min(v_max, math.sqrt(accel * dist + v0 * v0 / 2.0))
        peak = max(peak, v0)                       # guards a rounding error when dist == braking distance
        self.accel, self.peak = accel, peak
        self.t_acc = (peak - v0) / accel
        self.d_acc = (peak * peak - v0 * v0) / (2.0 * accel)
        d_dec = peak * peak / (2.0 * accel)
        self.cruise = max(0.0, dist - self.d_acc - d_dec)
        self.t_cruise = self.cruise / peak if peak > 0 else 0.0
        self.t_dec = peak / accel
        self.t_end = t0 + self.t_acc + self.t_cruise + self.t_dec

    def at(self, t):
        """(position, speed) at time t. Speed is measured along the leg's direction."""
        s = t - self.t0
        if s <= 0:
            return self.x0, self.v0
        if s < self.t_acc:
            return self.x0 + self.dir * (self.v0 * s + 0.5 * self.accel * s * s), self.v0 + self.accel * s
        if s < self.t_acc + self.t_cruise:
            return self.x0 + self.dir * (self.d_acc + self.peak * (s - self.t_acc)), self.peak
        if s < self.t_acc + self.t_cruise + self.t_dec:
            u = s - self.t_acc - self.t_cruise
            return (self.x0 + self.dir * (self.d_acc + self.cruise + self.peak * u - 0.5 * self.accel * u * u),
                    self.peak - self.accel * u)
        return float(self.target), 0.0


# ---------------------------------------------------------------- passenger
class Passenger:
    def __init__(self, request_id, time_s, src, dst, z, order):
        self.request_id = request_id          # current id (changes after a full elevator)
        self.first_id = request_id
        self.t_first = time_s
        self.t_req = time_s                   # time of the current request
        self.src, self.dst = src, dst
        self.z = z                            # one standard-normal draw, fixed for this passenger
        self.order = order                    # arrival order of the current request
        self.attempt = 1
        self.elevator = None
        self.pickup = None
        self.drop = None

    @property
    def want(self):
        return 1 if self.dst > self.src else -1

    def clone_mean(self):
        """Copy for the predictor: boarding time at its mean."""
        c = Passenger(self.request_id, self.t_req, self.src, self.dst, 0.0, self.order)
        c.first_id, c.t_first, c.attempt = self.first_id, self.t_first, self.attempt
        return c


def key_order(p):
    return (p.t_req, p.order)


# ---------------------------------------------------------------- elevator
class Elevator:
    def __init__(self, cfg, index):
        self.cfg, self.index, self.id = cfg, index, cfg["id"]
        fl = cfg["floors"]
        self.floors = set(range(fl["min"], fl["max"] + 1)) if isinstance(fl, dict) else set(fl)
        self.v_max = cfg["max_speed_floors_per_s"]
        self.accel = cfg["acceleration_floors_per_s2"]
        self.t_open, self.t_close = cfg["door_open_s"], cfg["door_close_s"]
        self.max_persons, self.max_kg = cfg["max_persons"], cfg["max_weight_kg"]
        self.bt = cfg["boarding_time_s"]
        self.floor = cfg["initial_floor"]
        self.phase = "idle"                   # idle | moving | opening | open | closing
        self.dir = 0                          # sweep direction: +1 up, -1 down, 0 none
        self.leg = None
        self.next_time = math.inf
        self.riders, self.waiting, self.left = [], [], []
        self.t_doors = None
        self.stops = []                       # one record per stop: (time doors open, floor, out, in, left behind)
        self.cur = None

    def clone(self):
        c = Elevator(self.cfg, self.index)
        c.floor, c.phase, c.dir, c.leg, c.next_time, c.t_doors = (
            self.floor, self.phase, self.dir, self.leg, self.next_time, self.t_doors)
        c.riders = [p.clone_mean() for p in self.riders]
        c.waiting = [p.clone_mean() for p in self.waiting]
        c.left = [p.clone_mean() for p in self.left]
        c.cur = list(self.cur) if self.cur else None
        return c

    # ---- small facts
    def boarding_time(self, p):
        return max(self.bt["min"], self.bt["mean"] + self.bt["std"] * p.z)

    def has_room(self):
        n = len(self.riders)
        return n < self.max_persons and (n + 1) * PASSENGER_KG <= self.max_kg + EPS

    def reported_floor(self, t):
        """The contract's ElevatorState.floor: while moving, the last floor passed."""
        if self.phase != "moving":
            return self.floor
        x, _ = self.leg.at(t)
        return math.floor(x + 1e-9) if self.leg.dir > 0 else math.ceil(x - 1e-9)

    def serves(self, p):
        return p.src in self.floors and p.dst in self.floors

    # ---- the elevator rule
    def next_dir(self, t):
        """Direction of the next leg, decided while standing at self.floor."""
        f = self.floor
        if self.riders:
            return 1 if self.riders[0].dst > f else -1
        if not self.waiting:
            return 0
        if self.dir == 0:
            p = min(self.waiting, key=key_order)
            first = p.want if p.src == f else (1 if p.src > f else -1)
        else:
            first = self.dir
        for d in (first, -first):
            here = any(p.src == f and p.want == d and p.t_req <= t + EPS for p in self.waiting)
            beyond = any((p.src - f) * d > EPS for p in self.waiting)
            if here or beyond:
                return d
        return 0

    def boardable(self, t, d):
        return sorted((p for p in self.waiting if p.src == self.floor and p.want == d and p.t_req <= t + EPS),
                      key=key_order)

    def pick_target(self, x, v, d, current=None):
        """Next stop for a sweep in direction d from position x at speed v. None when nothing lies ahead."""
        need = v * v / (2.0 * self.accel)

        def ahead(fl):
            dist = (fl - x) * d
            return dist > EPS and (fl == current or dist >= need - 1e-7)

        sweep = [p.dst for p in self.riders if ahead(p.dst)]
        sweep += [p.src for p in self.waiting if p.want == d and ahead(p.src)]
        if sweep:
            return min(sweep, key=lambda fl: (fl - x) * d)
        turn = [p.src for p in self.waiting if p.want == -d and ahead(p.src)]
        if turn:
            return max(turn, key=lambda fl: (fl - x) * d)
        return None

    def decide(self, t):
        """Standing with closed doors: stay, open here, or start a leg."""
        d = self.next_dir(t)
        self.dir = d
        if d == 0:
            self.phase, self.next_time = "idle", math.inf
            return
        if self.boardable(t, d):
            self.phase, self.next_time = "opening", t + self.t_open
            return
        target = self.pick_target(float(self.floor), 0.0, d)
        assert target is not None, "direction chosen but no stop ahead"
        self.leg = Leg(t, float(self.floor), 0.0, target, self.v_max, self.accel)
        self.phase, self.next_time = "moving", self.leg.t_end

    def assign(self, p, t):
        self.waiting.append(p)
        if self.phase == "idle":
            self.decide(t)
        elif self.phase == "moving":
            x, v = self.leg.at(t)
            target = self.pick_target(x, v, self.leg.dir, current=self.leg.target)
            assert target is not None
            if target != self.leg.target:
                self.leg = Leg(t, x, v, target, self.v_max, self.accel)
                self.next_time = self.leg.t_end
        # opening / open: the passenger is seen at the next boarding decision
        # closing: the doors finish closing; decide() then reopens if the passenger can board here

    # ---- one event of this elevator
    def on_event(self, t, world):
        if self.phase == "moving":                       # arrived, doors start opening
            self.floor, self.leg = self.leg.target, None
            self.phase, self.next_time = "opening", t + self.t_open
        elif self.phase == "opening":                    # doors fully open
            self.phase, self.t_doors = "open", t
            self.cur = [t, self.floor, 0, 0, 0]
            for p in self.riders:
                if p.dst == self.floor:
                    p.drop = t
                    world.event(p, self, "DROPOFF", t, self.floor)
            self._next_action(t, world)
        elif self.phase == "open":                       # one passenger finished exiting or boarding
            self._next_action(t, world)
        elif self.phase == "closing":                    # doors closed
            self.stops.append(tuple(self.cur))
            left, self.left = self.left, []
            self.decide(t)
            for p in left:                               # after the elevator has left
                world.left_behind(p, self, t)

    def _next_action(self, t, world):
        f = self.floor
        out = [p for p in self.riders if p.dst == f]
        if out:                                          # exits first, one at a time
            p = min(out, key=key_order)
            self.riders.remove(p)
            self.cur[2] += 1
            self.next_time = t + self.boarding_time(p)
            return
        d = self.next_dir(t)
        queue = self.boardable(t, d) if d != 0 else []
        if queue:
            p = queue[0]
            if self.has_room():
                self.waiting.remove(p)
                self.riders.append(p)
                self.dir = d
                p.pickup = max(self.t_doors, p.t_req)
                world.event(p, self, "PICKUP", p.pickup, f)
                self.cur[3] += 1
                self.next_time = t + self.boarding_time(p)
                return
            for q in queue:                              # full: everyone still waiting for this direction stays
                self.waiting.remove(q)
                self.left.append(q)
                self.cur[4] += 1
        self.phase, self.next_time = "closing", t + self.t_close


# ---------------------------------------------------------------- predictor (what the allocator would compute)
class _Quiet:
    def __init__(self):
        self.drops, self.pickups, self.bumped = {}, {}, []

    def event(self, p, elevator, kind, t, floor):
        (self.drops if kind == "DROPOFF" else self.pickups)[p.request_id] = t

    def left_behind(self, p, elevator, t):
        self.bumped.append(p.request_id)


def predict(elevator, t, extra=None):
    """Run one elevator alone, with mean boarding times, until it has nothing left to do."""
    c = elevator.clone()
    quiet = _Quiet()
    if extra is not None:
        c.assign(extra.clone_mean(), t)
    guard = 0
    while c.next_time < math.inf:
        c.on_event(c.next_time, quiet)
        guard += 1
        assert guard < 100000, "prediction does not end"
    return quiet


# ---------------------------------------------------------------- the two methods
def candidates(world, p):
    return [e for e in world.elevators if e.serves(p)]


def nearest_elevator(world, p, t):
    cand = candidates(world, p)
    pool = [e for e in cand if e.has_room()] or cand
    return min(pool, key=lambda e: (abs(e.reported_floor(t) - p.src), e.index))


def least_added_time(world, p, t):
    """Cost of an elevator = the new passenger's own total time + the delay added to its other passengers.

    An elevator has room when, in its predicted plan with the new passenger, the new passenger boards
    and nobody else is newly left behind. (Tried the stricter "nobody at all is left behind": worse
    under overload, equal otherwise.)
    """
    with_room, without_room = [], []
    for e in candidates(world, p):
        before = predict(e, t)
        after = predict(e, t, extra=p)
        new_left = len(after.bumped) - len(before.bumped)
        if new_left > 0 or p.request_id in after.bumped:
            arrive = after.pickups.get(p.request_id, math.inf)
            without_room.append((new_left, arrive, e.index, e))
            continue
        own = after.drops[p.request_id] - p.t_req
        delay = sum(after.drops[k] - before.drops[k] for k in before.drops if k in after.drops)
        with_room.append((own + delay, after.pickups[p.request_id], e.index, e))
    if with_room:
        low = min(c[0] for c in with_room)
        tied = [c for c in with_room if c[0] <= low + TIE_BAND_S]
        return min(tied, key=lambda c: (c[1], c[2]))[3]
    return min(without_room, key=lambda c: (c[0], c[1], c[2]))[3]


METHODS = {"nearest_elevator": nearest_elevator, "least_added_time": least_added_time}


# ---------------------------------------------------------------- the world
class World:
    def __init__(self, config, requests, method, std_zero=False):
        self.elevators = [Elevator(c, i) for i, c in enumerate(config["building"]["elevators"])]
        if std_zero:
            for e in self.elevators:
                e.bt = dict(e.bt, std=0.0)
        self.method = METHODS[method]
        rng = random.Random(config["seed"])
        self.heap, self.seq = [], 0
        self.people = []
        self.ids = {r[0] for r in requests}
        for (rid, t, src, dst) in requests:               # one draw per passenger, in request order
            p = Passenger(rid, t, src, dst, rng.gauss(0.0, 1.0), self.seq)
            self.people.append(p)
            heapq.heappush(self.heap, (t, self.seq, p))
            self.seq += 1
        self.rows = []
        self.retries = []

    def event(self, p, elevator, kind, t, floor):
        self.rows.append((p.request_id, t, p.src, p.dst, elevator.id, kind, floor))

    def left_behind(self, p, elevator, t):
        """The passenger asks again, with a new id, at the moment the full elevator leaves."""
        p.attempt += 1
        new_id = f"{p.first_id}~{p.attempt}"
        while new_id in self.ids:
            new_id += "~"
        self.ids.add(new_id)
        self.retries.append((p.first_id, p.request_id, new_id, t))
        p.request_id, p.t_req, p.order = new_id, t, self.seq
        heapq.heappush(self.heap, (t, self.seq, p))
        self.seq += 1

    def run(self):
        while True:
            t_e, i_e = min((e.next_time, e.index) for e in self.elevators)
            t_r = self.heap[0][0] if self.heap else math.inf
            if t_e == math.inf and t_r == math.inf:
                break
            if t_e <= t_r:                                 # elevator events first at the same instant
                self.elevators[i_e].on_event(t_e, self)
            else:
                t, _, p = heapq.heappop(self.heap)
                e = self.method(self, p, t)
                assert e.serves(p)
                p.elevator = e.id
                self.event(p, e, "ASSIGN", t, p.src)
                e.assign(p, t)
        return self

    # ---- checks and numbers
    def check(self):
        for p in self.people:
            assert p.drop is not None and p.pickup is not None, f"{p.first_id} never arrived"
            assert p.t_req <= p.pickup + EPS and p.pickup < p.drop, f"{p.first_id} out of order"
        drops = [r for r in self.rows if r[5] == "DROPOFF"]
        assert len(drops) == len(self.people), "a passenger arrived twice or never"
        for (rid, t, src, dst, eid, kind, floor) in self.rows:
            e = next(x for x in self.elevators if x.id == eid)
            assert floor in e.floors, "stop at a floor the elevator does not serve"
            assert floor == (dst if kind == "DROPOFF" else src)
        return self

    def numbers(self):
        total = [p.drop - p.t_first for p in self.people]
        wait = [p.pickup - p.t_first for p in self.people]
        contract_total = [p.drop - p.t_req for p in self.people]
        return {
            "n": len(total),
            "mean_total": sum(total) / len(total),
            "max_total": max(total),
            "mean_wait": sum(wait) / len(wait),
            "mean_contract_total": sum(contract_total) / len(contract_total),
            "left_behind": len(self.retries),
            "stops": sum(len(e.stops) for e in self.elevators),
            "empty_stops": sum(1 for e in self.elevators for s in e.stops if s[2] == 0 and s[3] == 0),
        }


# ---------------------------------------------------------------- traffic for the comparison
def serves_pair(config, src, dst):
    for c in config["building"]["elevators"]:
        fl = c["floors"]
        floors = set(range(fl["min"], fl["max"] + 1)) if isinstance(fl, dict) else set(fl)
        if src in floors and dst in floors:
            return True
    return False


def make_requests(config, n, mean_gap_s, profile, seed):
    rng = random.Random(seed)
    fl = config["building"]["floors"]
    floors = list(range(fl["min"], fl["max"] + 1))
    lobby = config["building"].get("metadata", {}).get("lobby_floor", 0)
    out, t = [], 0.0
    while len(out) < n:
        t = round(t + max(0.01, rng.expovariate(1.0 / mean_gap_s)), 2)
        u = rng.random()
        if profile == "morning_up":
            src, dst = (lobby, rng.choice(floors)) if u < 0.85 else (rng.choice(floors), rng.choice(floors))
        elif profile == "afternoon_down":
            src, dst = (rng.choice(floors), lobby) if u < 0.85 else (rng.choice(floors), rng.choice(floors))
        elif profile == "lunch":
            src, dst = (rng.choice(floors), lobby) if u < 0.5 else (lobby, rng.choice(floors))
        else:
            src, dst = rng.choice(floors), rng.choice(floors)
        if src == dst or not serves_pair(config, src, dst):
            continue
        out.append((f"R{len(out) + 1}", t, src, dst))
    return out


def tower(n_floors, n_elevators, proto, max_persons=None):
    """A plain building: every elevator serves every floor, elevators start spread out."""
    elevators = []
    for i in range(n_elevators):
        c = dict(proto, id=f"E{i + 1}", floors={"min": 0, "max": n_floors - 1},
                 initial_floor=(i * (n_floors - 1)) // max(1, n_elevators - 1) if n_elevators > 1 else 0)
        if max_persons:
            c["max_persons"] = max_persons
        elevators.append(c)
    return {"seed": 42, "building": {"name": "Test tower", "floors": {"min": 0, "max": n_floors - 1},
                                     "metadata": {"lobby_floor": 0}, "elevators": elevators}}


# ---------------------------------------------------------------- main
def show_rows(world):
    for r in sorted(world.rows, key=lambda r: (r[1], r[0], {"ASSIGN": 0, "PICKUP": 1, "DROPOFF": 2}[r[5]])):
        print(f"     {r[0]},{r[1]:.2f},{r[2]},{r[3]},{r[4]},{r[5]},{r[6]}")


def main():
    with open(sys.argv[1], encoding="utf-8") as f:
        example = json.load(f)

    print("A. The contract's own example (R1 at 3.10, floor 0 to 7), boarding at its mean:")
    w = World(example, [("R1", 3.10, 0, 7)], "nearest_elevator", std_zero=True).run().check()
    show_rows(w)
    r = {x[5]: x[1] for x in w.rows}
    ok = abs(r["ASSIGN"] - 3.10) < 1e-9 and abs(r["PICKUP"] - 5.10) < 1e-9 and abs(r["DROPOFF"] - 22.216666666) < 1e-6
    print("   contract says 3.10 / 5.10 / 22.22:", "PASS" if ok else "FAIL", f"(exact drop-off {r['DROPOFF']:.4f})")

    print("\nB. Two requests (R1 3.10 0->7, R2 9.85 0->12), boarding at its mean:")
    for m in ("nearest_elevator", "least_added_time"):
        w = World(example, [("R1", 3.10, 0, 7), ("R2", 9.85, 0, 12)], m, std_zero=True).run().check()
        p2 = w.people[1]
        print(f"   {m:17s}: R2 rides {p2.elevator}, pickup {p2.pickup:.2f}, drop-off {p2.drop:.2f}, "
              f"total {p2.drop - p2.t_first:.2f} s")

    print("\nC. Same rules, random traffic. Mean total time per passenger in seconds (lower is better).")
    proto = example["building"]["elevators"][0]
    cases = [
        ("contract example building, 2 elevators", example, 200, 14.0),
        ("20 floors, 4 elevators, normal load", tower(20, 4, proto), 300, 7.0),
        ("20 floors, 4 elevators, heavy load", tower(20, 4, proto), 300, 3.5),
        ("20 floors, 4 small elevators (6 persons), overload", tower(20, 4, proto, max_persons=6), 300, 2.0),
    ]
    wins = 0
    cells = 0
    for name, cfg, n, gap in cases:
        print(f"   {name} ({n} requests, one every {gap} s on average)")
        for profile in ("morning_up", "lunch", "afternoon_down", "mixed"):
            a = b = 0.0
            la = lb = 0
            worst_a = worst_b = 0.0
            seeds = (1, 2, 3, 4, 5)
            for seed in seeds:
                reqs = make_requests(cfg, n, gap, profile, seed)
                na = World(cfg, reqs, "nearest_elevator").run().check().numbers()
                nb = World(cfg, reqs, "least_added_time").run().check().numbers()
                a += na["mean_total"] / len(seeds)
                b += nb["mean_total"] / len(seeds)
                la += na["left_behind"]
                lb += nb["left_behind"]
                worst_a = max(worst_a, na["max_total"])
                worst_b = max(worst_b, nb["max_total"])
            cells += 1
            wins += b <= a
            print(f"     {profile:15s} nearest {a:7.1f}   least added {b:7.1f}   ({(b - a) / a * 100:+5.1f} %)"
                  f"   left behind {la:4d} / {lb:4d}   longest {worst_a:6.0f} / {worst_b:6.0f}")
    print(f"   least added time is not worse in {wins} of {cells} cells")

    print("\nD. Same input twice gives the same rows:", end=" ")
    cfg = tower(20, 4, proto, max_persons=6)
    reqs = make_requests(cfg, 300, 2.0, "mixed", 7)
    one = World(cfg, reqs, "least_added_time").run().check().rows
    two = World(cfg, reqs, "least_added_time").run().check().rows
    print("PASS" if one == two else "FAIL")

    print("\nE. Capacity at 80 kg per passenger:")
    for c in example["building"]["elevators"]:
        by_weight = int(c["max_weight_kg"] // PASSENGER_KG)
        print(f"   {c['id']}: max_persons {c['max_persons']}, by weight {by_weight} -> full at {min(c['max_persons'], by_weight)}")

    print("\nF. Edge cases of the rules, boarding at its mean:")
    reqs = [(f"R{i + 1}", round(1.0 + 0.01 * i, 2), 0, 5) for i in range(13)]
    w = World(example, reqs, "nearest_elevator", std_zero=True).run().check()
    t_open, _, _, n_in, n_left = w.elevators[0].stops[0]
    _, old_id, new_id, t_again = w.retries[0]
    print(f"   13 requests for E1 (floor 0 to 5, times 1.00 to 1.12): the stop opens at {t_open:.2f}, "
          f"{n_in} board, {n_left} is left behind; {old_id} asks again as {new_id} at {t_again:.2f}")
    for label, t2 in (("are open", 5.5), ("are closing", 7.0)):
        w = World(example, [("R1", 3.10, 0, 7), ("R2", t2, 0, 5)], "nearest_elevator", std_zero=True).run().check()
        print(f"   R2 at {t2:.2f} from floor 0 while E1's doors {label}: pickup {w.people[1].pickup:.2f}")
    alone = {"seed": example["seed"],
             "building": dict(example["building"], elevators=[example["building"]["elevators"][0]])}
    for src in (2, 3):
        w = World(alone, [("R1", 3.10, 0, 12), ("R2", 11.5, src, 9)], "nearest_elevator", std_zero=True).run().check()
        print(f"   E1 alone, on its way from floor 0 to 12 since 8.80: a request at 11.50 from floor {src}: "
              f"pickup {w.people[1].pickup:.2f}")


if __name__ == "__main__":
    main()
