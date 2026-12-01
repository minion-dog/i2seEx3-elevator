"""Computes one flight of an elevator by formula: where it is, how fast it goes, when it arrives.

There is no time step: every time is exact (decision D5). The elevator speeds up at a constant rate,
may cruise at its top speed, and brakes at the same rate (contract section 7).
This file is rules code: it keeps to the C-shaped subset of BUILD_SPEC section 1 rule 7, and
allocator/core/machine.c holds the same operations in the same order (BUILD_SPEC section 3).

Not run on its own. Its tests: python -m pytest tests/test_motion.py
"""

import math

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

EPS = 1e-9  # two times (seconds) or two positions (floors) this close are the same (PLAN 6.6)
BRAKE_SLACK = 1e-7  # a stop this many floors too close to brake for still counts as reachable (PLAN 6.8)
TIE_BAND_S = 1e-6  # two costs or two pickup times this close, in seconds, count as equal (PLAN 6.4)

# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


class Leg:
    """One flight toward a target floor.

    Fields: t0 (start, seconds), x0 (start position, floors), v0 (start speed, floors per second),
    target (floor), accel (floors per second squared), dir (+1 up, -1 down), peak (the highest speed
    reached), t_acc, t_cruise, t_dec (seconds spent speeding up, cruising, braking), d_acc and cruise
    (floors covered while speeding up and while cruising), t_end (arrival, seconds).
    """

    def __init__(self, t0: float, x0: float, v0: float, target: int, v_max: float, accel: float) -> None:
        """Computes the whole flight once; the order of the operations is fixed by BUILD_SPEC section 3.

        t0: the time the leg starts, in seconds.
        x0: the position at t0, in floors.
        v0: the speed at t0 toward the target, in floors per second, 0 or more.
        target: the floor where the leg ends at rest.
        v_max: top speed, in floors per second, above 0.
        accel: acceleration, in floors per second squared, above 0; braking is equal.
        """
        self.t0: float = t0
        self.x0: float = x0
        self.v0: float = v0
        self.target: int = target
        self.accel: float = accel
        self.dir: int = -1
        if target > x0:
            self.dir = 1
        dist = target - x0
        if dist < 0.0:
            dist = -dist
        peak = math.sqrt(accel * dist + v0 * v0 / 2.0)
        if peak > v_max:
            peak = v_max
        if peak < v0:
            peak = v0  # rounding can put the root a hair under v0 when the leg is pure braking
        self.peak: float = peak
        self.t_acc: float = (peak - v0) / accel
        self.d_acc: float = (peak * peak - v0 * v0) / (2.0 * accel)
        d_dec = peak * peak / (2.0 * accel)
        cruise = dist - self.d_acc - d_dec
        if cruise < 0.0:
            cruise = 0.0
        self.cruise: float = cruise
        self.t_cruise: float = 0.0
        if peak > 0.0:
            self.t_cruise = cruise / peak
        self.t_dec: float = peak / accel
        self.t_end: float = t0 + self.t_acc + self.t_cruise + self.t_dec

    def at(self, t: float) -> tuple[float, float]:
        """Returns the position and the speed at a time.

        t: the time asked about, in seconds.
        Returns (position in floors, speed in floors per second measured toward the target, 0 or more).
        Before t0 that is the start; from t_end on it is exactly the target, at rest.
        """
        if t >= self.t_end:
            return float(self.target), 0.0
        s = t - self.t0
        if s <= 0.0:
            return self.x0, self.v0
        if s < self.t_acc:
            gone = self.v0 * s + 0.5 * self.accel * s * s
            return self.x0 + self.dir * gone, self.v0 + self.accel * s
        s = s - self.t_acc
        if s < self.t_cruise:
            gone = self.d_acc + self.peak * s
            return self.x0 + self.dir * gone, self.peak
        s = s - self.t_cruise
        gone = self.d_acc + self.cruise + self.peak * s - 0.5 * self.accel * s * s
        speed = self.peak - self.accel * s
        if speed < 0.0:
            speed = 0.0  # the last instant before t_end can round to a hair below 0
        return self.x0 + self.dir * gone, speed


def braking_distance(v: float, accel: float) -> float:
    """Returns the distance an elevator needs to stop.

    v: its speed now, in floors per second.
    accel: its braking rate, in floors per second squared, above 0.
    Returns floors.
    """
    return v * v / (2.0 * accel)


def rest_to_rest_time(d: float, v_max: float, accel: float) -> float:
    """Returns the time to travel a distance from rest to rest: the same sums as a Leg with v0 = 0.

    d: floors to travel, 0 or more.
    v_max: top speed, in floors per second, above 0.
    accel: acceleration, in floors per second squared, above 0; braking is equal.
    Returns seconds.
    """
    peak = math.sqrt(accel * d)
    if peak > v_max:
        peak = v_max
    if peak <= 0.0:
        return 0.0
    ramp = peak * peak / (2.0 * accel)
    cruise = d - ramp - ramp
    if cruise < 0.0:
        cruise = 0.0
    return peak / accel + cruise / peak + peak / accel
