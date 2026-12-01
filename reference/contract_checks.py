"""REFERENCE ONLY (planning chat, 1 Dec 2026). Not project code: read it, do not import it.

Checks on the class contract (razmaliah/EX3 @ 00c3d81). Read-only.

Usage, from the repo root (needs the jsonschema package):
    python3 reference/contract_checks.py contract/elevator-contract.schema.json contract/example.config.json

1. The example config validates against the class JSON Schema.
2. The contract's worked example (R1: ASSIGN 3.10, PICKUP 5.10, DROPOFF 22.22, elevator E1, 0 -> 7)
   is re-derived from E1's parameters with the trapezoid motion model.
3. The closed-form travel time agrees with a slow numeric integration (the naive version).
"""

import json
import math
import sys

import jsonschema


def travel_time(distance_floors, v_max, accel):
    """Rest-to-rest travel time over a distance, constant accel, cruise at v_max, constant decel."""
    if distance_floors <= 0:
        return 0.0
    if distance_floors >= v_max * v_max / accel:
        return distance_floors / v_max + v_max / accel
    return 2.0 * math.sqrt(distance_floors / accel)


def travel_time_numeric(distance_floors, v_max, accel, dt=1e-4):
    """Naive version: tiny steps. Speed up (or hold top speed) only if the elevator can still stop in time.

    The elevator brakes a little early, never late, and the clock stops when the speed reaches zero,
    so the time error is of the order of dt.
    """
    x = 0.0
    v = 0.0
    t = 0.0
    while True:
        v_up = min(v_max, v + accel * dt)
        need = v_up * dt + v_up * v_up / (2.0 * accel)   # this step at v_up, then full braking
        if need <= distance_floors - x:
            v = v_up
        else:
            v = max(0.0, v - accel * dt)
        x += v * dt
        t += dt
        if v == 0.0:
            return t


def travel_time_late_brake(distance_floors, v_max, accel, dt):
    """A careless fixed-step version: brakes only once the braking distance has been passed,
    and counts arrival when the position passes the target. Kept to show how far it drifts."""
    x = 0.0
    v = 0.0
    t = 0.0
    while True:
        if v * v / (2.0 * accel) >= distance_floors - x:
            v = max(0.0, v - accel * dt)
        elif v < v_max:
            v = min(v_max, v + accel * dt)
        x += v * dt
        t += dt
        if x >= distance_floors or (v == 0.0 and t > dt):
            return t


def main():
    schema_path, example_path = sys.argv[1], sys.argv[2]
    with open(schema_path, encoding="utf-8") as f:
        schema = json.load(f)
    with open(example_path, encoding="utf-8") as f:
        example = json.load(f)

    # 1. schema validation
    jsonschema.Draft202012Validator.check_schema(schema)
    errors = list(jsonschema.Draft202012Validator(schema).iter_errors(example))
    print("1. example config vs class schema:", "PASS (0 errors)" if not errors else f"FAIL ({len(errors)} errors)")

    # an extra key must be rejected (the contract forbids extra keys)
    broken = json.loads(json.dumps(example))
    broken["building"]["elevators"][0]["out_of_service"] = True
    extra_errors = list(jsonschema.Draft202012Validator(schema).iter_errors(broken))
    print("   extra key 'out_of_service' on an elevator:", "REJECTED" if extra_errors else "accepted (unexpected)")

    # 2. worked example
    e1 = example["building"]["elevators"][0]
    v, a = e1["max_speed_floors_per_s"], e1["acceleration_floors_per_s2"]
    t_open, t_close = e1["door_open_s"], e1["door_close_s"]
    assign, pickup, dropoff = 3.10, 5.10, 22.22
    pickup_model = assign + t_open                      # elevator already at floor 0, doors closed
    leg = travel_time(7, v, a)
    fixed = pickup + t_close + leg + t_open              # everything except the boarding time
    implied_boarding = dropoff - fixed
    b = e1["boarding_time_s"]
    print(f"2. PICKUP model = {pickup_model:.2f} (contract says {pickup:.2f}):",
          "PASS" if abs(pickup_model - pickup) < 1e-9 else "FAIL")
    print(f"   travel 0 -> 7 with v={v}, a={a}: {leg:.4f} s")
    print(f"   DROPOFF = {fixed:.4f} + boarding; contract 22.22 -> boarding = {implied_boarding:.4f} s "
          f"(mean {b['mean']}, std {b['std']}, min {b['min']})")
    z = (implied_boarding - b["mean"]) / b["std"]
    print(f"   implied boarding is {z:+.2f} std from the mean:", "PASS (plausible)" if abs(z) < 3 and implied_boarding >= b["min"] else "FAIL")

    # 3. closed form vs naive integration
    worst = 0.0
    for d in (0.5, 1, 2, 2.13, 3, 7, 22, 45):
        for (vv, aa) in ((0.8, 0.3), (1.2, 0.4), (2.5, 1.0)):
            diff = abs(travel_time(d, vv, aa) - travel_time_numeric(d, vv, aa))
            worst = max(worst, diff)
    print(f"3. closed form vs naive integration (dt 1e-4), worst difference over 24 cases: {worst:.5f} s:",
          "PASS" if worst < 0.002 else "FAIL")

    # 4. how far a careless fixed-step simulator drifts on one 7-floor leg (E1's numbers)
    exact = travel_time(7, v, a)
    for dt in (0.1, 0.05, 0.01):
        drift = travel_time_late_brake(7, v, a, dt) - exact
        print(f"4. careless fixed step dt={dt}: one 7-floor leg is off by {drift:+.3f} s")


if __name__ == "__main__":
    main()
