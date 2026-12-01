"""Tests for sim/motion.py: one flight of an elevator by formula (BUILD_SPEC section 3, decision D5).

The last two tests are the M1 check of PLAN section 10: the formula against a slow step-by-step version.
Run: python -m pytest tests/test_motion.py
"""

import math
import random

import pytest

from sim.motion import BRAKE_SLACK, EPS, TIE_BAND_S, Leg, braking_distance, rest_to_rest_time

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

E1_V_MAX = 0.8  # top speed of the example's first elevator, floors per second
E1_ACCEL = 0.3  # its acceleration, floors per second squared
E2_V_MAX = 1.2  # top speed of the example's second elevator, floors per second
E2_ACCEL = 0.4  # its acceleration, floors per second squared
EXAMPLE_ELEVATORS = (
    (E1_V_MAX, E1_ACCEL),
    (E2_V_MAX, E2_ACCEL),
)  # (v_max, accel) of contract/example.config.json
SLOW_STEP_S = 0.0001  # step of the slow version, seconds (PLAN M1)
ALLOWED_GAP_S = 0.005  # the formula and the slow version must agree within this, seconds (PLAN M1)
ALLOWED_GAP_FLOORS = 0.001  # how far from the target the slow version may stop, floors
REST_DISTANCES = (0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 5.0, 7.0, 12.0, 22.5, 50.0, 100.0)  # floors (PLAN M1)
MOVING_START_CASES = 20  # seeded cases that start while moving (PLAN M1)
MOVING_START_SEED = 20261201  # fixed, so the same 20 cases run everywhere
BORDER_STEP_S = 1e-7  # how far each side of a phase border is sampled, seconds
BORDER_GAP = 1e-6  # the largest jump in position or speed allowed across a border
CLOSE = 1e-12  # two numbers that differ by less are the same result of one formula


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def slow_flight(dist: float, v0: float, v_max: float, accel: float) -> tuple[float, float]:
    """Returns the end time and end position of a flight computed in tiny steps, with no closed formula.

    It speeds up while it can, and starts to brake at the last step that still stops before the target.
    Once it brakes it never speeds up again, so it ends at most one step's travel short of the target.

    dist: floors to travel, above 0. v0: starting speed in floors per second, 0 or more.
    v_max: top speed in floors per second. accel: acceleration and braking in floors per second squared.
    Returns (seconds from the start until the speed is 0, floors travelled).
    """
    x = 0.0
    v = v0
    t = 0.0
    braking = False
    while True:
        if not braking:
            stop_room = dist - x - v * SLOW_STEP_S
            braking = v * v / (2.0 * accel) >= stop_room
        if braking:
            v_next = max(0.0, v - accel * SLOW_STEP_S)
        else:
            v_next = min(v_max, v + accel * SLOW_STEP_S)
        x += 0.5 * (v + v_next) * SLOW_STEP_S
        v = v_next
        t += SLOW_STEP_S
        if braking and v == 0.0:
            return t, x


def phase_borders(leg: Leg) -> list[float]:
    """Returns the times where a leg changes phase: start, end of speeding up, start of braking, end.

    leg: the leg to look at. Returns seconds on the simulation clock.
    """
    return [leg.t0, leg.t0 + leg.t_acc, leg.t0 + leg.t_acc + leg.t_cruise, leg.t_end]


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


def test_tc_mot_1_the_contracts_leg_takes_11_4167_seconds() -> None:
    """TC-MOT-1: 7 floors at 0.8 floors/s and 0.3 floors/s2 take 11.4167 s (the contract's example leg)."""
    leg = Leg(8.8, 0.0, 0.0, 7, E1_V_MAX, E1_ACCEL)
    expected = 7.0 / E1_V_MAX + E1_V_MAX / E1_ACCEL
    assert leg.t_end - leg.t0 == pytest.approx(11.4167, abs=0.00005)
    assert leg.t_end - leg.t0 == pytest.approx(expected, abs=CLOSE)
    assert leg.dir == 1
    assert leg.peak == E1_V_MAX
    assert rest_to_rest_time(7.0, E1_V_MAX, E1_ACCEL) == pytest.approx(expected, abs=CLOSE)


def test_tc_mot_2_a_short_leg_never_reaches_top_speed() -> None:
    """TC-MOT-2: on 1 or 2 floors the elevator speeds up, then brakes at once; the time is 2*sqrt(d/a)."""
    for dist in (1, 2):
        leg = Leg(0.0, 0.0, 0.0, dist, E1_V_MAX, E1_ACCEL)
        assert leg.peak == pytest.approx(math.sqrt(E1_ACCEL * dist), abs=CLOSE)
        assert leg.peak < E1_V_MAX
        assert leg.t_cruise == pytest.approx(0.0, abs=1e-9)
        assert leg.t_end == pytest.approx(2.0 * math.sqrt(dist / E1_ACCEL), abs=1e-9)
        half_way = leg.at(leg.t_acc)
        assert half_way[0] == pytest.approx(dist / 2.0, abs=1e-9)
        assert half_way[1] == pytest.approx(leg.peak, abs=1e-9)
    assert rest_to_rest_time(1.0, E1_V_MAX, E1_ACCEL) == pytest.approx(3.6515, abs=0.00005)


def test_tc_mot_3_a_leg_that_starts_while_moving() -> None:
    """TC-MOT-3: from 0.6 floors/s the elevator still speeds up, cruises and brakes; worked by hand."""
    leg = Leg(10.0, 2.5, 0.6, 5, E1_V_MAX, E1_ACCEL)
    # speed up 0.6 -> 0.8: 0.6667 s over 0.4667 floors; brake: 2.6667 s over 1.0667 floors; cruise: the rest
    assert leg.t_acc == pytest.approx(0.2 / 0.3, abs=CLOSE)
    assert leg.t_cruise == pytest.approx((2.5 - 0.28 / 0.6 - 0.64 / 0.6) / 0.8, abs=CLOSE)
    assert leg.t_end == pytest.approx(10.0 + 4.541667, abs=0.000001)
    assert leg.at(10.0) == (2.5, 0.6)
    # Going down is the mirror image: the speed stays positive, measured toward the target.
    down = Leg(10.0, 7.5, 0.6, 5, E1_V_MAX, E1_ACCEL)
    assert down.dir == -1
    assert down.t_end == pytest.approx(leg.t_end, abs=CLOSE)
    position, speed = down.at(10.5)
    assert position == pytest.approx(7.5 - (0.6 * 0.5 + 0.5 * 0.3 * 0.25), abs=CLOSE)
    assert speed == pytest.approx(0.75, abs=CLOSE)


def test_tc_mot_4_a_leg_as_long_as_the_braking_distance_only_brakes() -> None:
    """TC-MOT-4: when the target is exactly the braking distance away, the speed never rises above v0."""
    v0 = 0.6
    need = braking_distance(v0, E1_ACCEL)
    assert need == pytest.approx(0.6, abs=CLOSE)
    leg = Leg(0.0, 3.0 - need, v0, 3, E1_V_MAX, E1_ACCEL)
    assert leg.peak == pytest.approx(v0, abs=1e-9)
    assert leg.peak >= v0
    assert leg.t_end == pytest.approx(v0 / E1_ACCEL, abs=1e-6)
    # A target inside the brake slack is a hair too close: still pure braking, and the peak is v0 itself.
    close = Leg(0.0, 3.0 - need + BRAKE_SLACK / 2.0, v0, 3, E1_V_MAX, E1_ACCEL)
    assert close.peak == v0
    assert close.t_acc == 0.0
    assert close.t_cruise == 0.0
    assert close.t_end == v0 / E1_ACCEL
    assert close.at(1.0)[1] == pytest.approx(v0 - E1_ACCEL, abs=CLOSE)
    assert braking_distance(0.0, E1_ACCEL) == 0.0
    assert braking_distance(E1_V_MAX, E1_ACCEL) == pytest.approx(1.066667, abs=0.000001)


@pytest.mark.parametrize(
    ("x0", "v0", "target", "v_max", "accel"),
    [
        (0.0, 0.0, 7, E1_V_MAX, E1_ACCEL),
        (0.0, 0.0, 1, E1_V_MAX, E1_ACCEL),
        (12.0, 0.0, -2, E2_V_MAX, E2_ACCEL),
        (2.5, 0.6, 5, E1_V_MAX, E1_ACCEL),
        (9.25, 1.1, 3, E2_V_MAX, E2_ACCEL),
        (4.1, 0.8, 20, E1_V_MAX, E1_ACCEL),
    ],
)
def test_tc_mot_5_position_and_speed_are_continuous_at_the_phase_borders(
    x0: float, v0: float, target: int, v_max: float, accel: float
) -> None:
    """TC-MOT-5: across every phase border the position and the speed do not jump."""
    leg = Leg(100.0, x0, v0, target, v_max, accel)
    for border in phase_borders(leg):
        before = leg.at(border - BORDER_STEP_S)
        after = leg.at(border + BORDER_STEP_S)
        assert abs(after[0] - before[0]) < BORDER_GAP, f"position jumps at {border}"
        assert abs(after[1] - before[1]) < BORDER_GAP, f"speed jumps at {border}"
    # Between the borders the elevator only moves toward its target, never faster than its top speed.
    last = (target - x0) * leg.dir
    samples = 500
    for step in range(samples + 1):
        position, speed = leg.at(leg.t0 + (leg.t_end - leg.t0) * step / samples)
        left = (target - position) * leg.dir
        assert -EPS <= left <= last + EPS
        assert 0.0 <= speed <= v_max + EPS
        last = left


def test_tc_mot_6_before_the_start_and_after_the_end() -> None:
    """TC-MOT-6: before t0 the leg reports its start; from t_end on it stands exactly on the target."""
    leg = Leg(8.8, 0.0, 0.0, 7, E1_V_MAX, E1_ACCEL)
    assert leg.at(0.0) == (0.0, 0.0)
    assert leg.at(8.8) == (0.0, 0.0)
    assert leg.at(leg.t_end) == (7.0, 0.0)
    assert leg.at(leg.t_end + 1000.0) == (7.0, 0.0)
    moving = Leg(8.8, 2.5, 0.6, 5, E1_V_MAX, E1_ACCEL)
    assert moving.at(8.0) == (2.5, 0.6)
    assert moving.at(moving.t_end) == (5.0, 0.0)
    # A leg to the floor the elevator already stands on is over when it starts.
    still = Leg(8.8, 4.0, 0.0, 4, E1_V_MAX, E1_ACCEL)
    assert still.t_end == 8.8
    assert still.at(8.8) == (4.0, 0.0)
    assert still.at(9.0) == (4.0, 0.0)


def test_tc_mot_7_the_shared_constants_have_the_values_of_the_spec() -> None:
    """TC-MOT-7: EPS, BRAKE_SLACK and TIE_BAND_S are the numbers of BUILD_SPEC section 3."""
    assert EPS == 1e-9
    assert BRAKE_SLACK == 1e-7
    assert TIE_BAND_S == 1e-6


def test_tc_mot_8_rest_to_rest_time_is_the_leg_from_rest() -> None:
    """TC-MOT-8: rest_to_rest_time gives the same number as a Leg that starts at time 0 from rest."""
    for v_max, accel in EXAMPLE_ELEVATORS:
        for floors in range(1, 40):
            leg = Leg(0.0, 0.0, 0.0, floors, v_max, accel)
            assert rest_to_rest_time(float(floors), v_max, accel) == leg.t_end
    assert rest_to_rest_time(0.0, E1_V_MAX, E1_ACCEL) == 0.0


@pytest.mark.parametrize("dist", REST_DISTANCES)
@pytest.mark.parametrize(("v_max", "accel"), EXAMPLE_ELEVATORS)
def test_tc_mot_9_the_formula_agrees_with_a_slow_step_by_step_flight(
    dist: float, v_max: float, accel: float
) -> None:
    """TC-MOT-9: from rest, 0.5 to 100 floors, both example elevators: end times within 0.005 s (PLAN M1)."""
    target = math.ceil(dist)
    leg = Leg(0.0, target - dist, 0.0, target, v_max, accel)
    slow_time, slow_position = slow_flight(dist, 0.0, v_max, accel)
    assert abs(slow_position - dist) < ALLOWED_GAP_FLOORS
    assert abs(leg.t_end - slow_time) < ALLOWED_GAP_S
    assert abs(rest_to_rest_time(dist, v_max, accel) - slow_time) < ALLOWED_GAP_S


def test_tc_mot_10_twenty_seeded_moving_starts_agree_with_the_slow_flight() -> None:
    """TC-MOT-10: 20 seeded legs that start while moving, up and down: end times within 0.005 s (PLAN M1)."""
    rng = random.Random(MOVING_START_SEED)
    for case in range(MOVING_START_CASES):
        v_max, accel = EXAMPLE_ELEVATORS[case % 2]
        v0 = rng.uniform(0.05, v_max)
        dist = braking_distance(v0, accel) + rng.uniform(0.0, 12.0)
        direction = 1 if case % 4 < 2 else -1
        target = rng.randint(-2, 20)
        leg = Leg(50.0, target - direction * dist, v0, target, v_max, accel)
        slow_time, slow_position = slow_flight(dist, v0, v_max, accel)
        label = f"case {case}: v0 {v0:.4f}, {dist:.4f} floors, v_max {v_max}, accel {accel}"
        assert leg.dir == direction, label
        assert abs(slow_position - dist) < ALLOWED_GAP_FLOORS, label
        assert abs((leg.t_end - leg.t0) - slow_time) < ALLOWED_GAP_S, label
