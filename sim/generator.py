"""Makes request lists from a traffic profile: who asks, from which floor, to which floor, and when.

Four profiles (PLAN M2b, BUILD_SPEC section 9). The entry floors are the lobby and every floor below it.
    morning_up       a share entry_share of the trips starts at an entry floor and goes up; the rest go
                     between floors above the lobby
    afternoon_down   the mirror image: a share entry_share ends at an entry floor
    lunch            a share entry_share goes down to the lobby or up from it, in waves: the list is cut
                     into LUNCH_WAVES equal parts, out to lunch (down) first, then back (up), and again;
                     the rest go between floors above the lobby
    mixed            any trip of the building (entry_share is not used)
Arrival gaps are exponential with the asked mean, rounded to whole hundredths of a second, at least one
hundredth, so the times rise strictly and two requests never share a time. Every trip has src != dst and
an elevator in service that stops at both floors (contract rule 6, decision D12). Every draw comes from
one random.Random(seed), in a fixed order per request: the gap, the kind of trip, the trip. Nothing
depends on the order of a dict or a set, so the same arguments give the same list in any process.

Not run on its own: sim/scenario.py and the command line call it. Its tests:
python -m pytest tests/test_generator.py
"""

import random

from sim.model import Building, Request, SimConfig

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

MORNING_UP = "morning_up"  # most trips start at an entry floor
LUNCH = "lunch"  # down to the lobby and back up, in waves
AFTERNOON_DOWN = "afternoon_down"  # most trips end at an entry floor
MIXED = "mixed"  # any trip
PROFILES = (MORNING_UP, LUNCH, AFTERNOON_DOWN, MIXED)  # in the order of BUILD_SPEC section 9
LUNCH_WAVES = 4  # lunch: out, back, out, back; each wave is an equal part of the list
DEFAULT_ENTRY_SHARE = 0.85  # the share of trips that use an entry floor when a scenario names none
LOAD_WINDOW_S = 300.0  # a load is counted in requests per elevator per 5 minutes (300 s)
TICKS_PER_SECOND = 100  # times are whole hundredths of a second: 2 decimals, as in requests.csv
MIN_GAP_TICKS = 1  # the shortest gap, in hundredths of a second: no two requests share a time
ID_PREFIX = "R"  # request ids are R1, R2, ... in time order

# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


class GeneratorError(ValueError):
    """The settings cannot make a request list. The message names the setting in plain words."""


def lobby_of(building: Building) -> int:
    """Returns the lobby: the config's lobby floor, else the lowest floor at or above 0, else the lowest.

    building: the building; its floors are sorted.
    """
    if building.lobby_floor is not None:
        return building.lobby_floor
    for floor in building.floors:
        if floor >= 0:
            return floor
    return building.floors[0]


def entry_floors(building: Building) -> tuple[int, ...]:
    """Returns the entry floors: the lobby and every floor below it, lowest first. building: the building."""
    lobby = lobby_of(building)
    found: list[int] = []
    for floor in building.floors:
        if floor <= lobby:
            found.append(floor)
    return tuple(found)


def mean_gap_for_load(load: float, elevators: int) -> float:
    """Returns the mean gap between two requests that gives a load.

    load: requests per elevator per 5 minutes. elevators: how many elevators share it (those in service).
    Returns seconds. A 'stress' level is simply a high load, so a small mean gap.
    """
    return LOAD_WINDOW_S / (load * elevators)


def generate_requests(
    config: SimConfig,
    profile: str,
    count: int,
    mean_gap_s: float,
    entry_share: float,
    seed: int,
    out_of_service: tuple[str, ...] = (),
) -> list[Request]:
    """Returns a request list R1, R2, ... drawn from a traffic profile, sorted by time.

    config: the building. profile: one of PROFILES. count: how many requests, 1 or more.
    mean_gap_s: the mean time between two requests, seconds, above 0. entry_share: the share of trips that
    use an entry floor (morning_up, afternoon_down) or the lobby (lunch), 0 to 1; mixed ignores it.
    seed: the seed of every draw. out_of_service: elevator ids that carry nobody (decision D12).
    Raises GeneratorError for a bad setting, and for a building that has no trip of a kind the profile
    needs (for example no two floors above the lobby that one elevator in service connects).
    """
    _check_settings(config.building, profile, count, mean_gap_s, entry_share, out_of_service)
    lobby = lobby_of(config.building)
    entries = entry_floors(config.building)
    pairs = _served_pairs(config.building, out_of_service)
    upper = _pairs_where(pairs, entries, False, entries, False)  # between floors above the lobby
    kinds = _kinds(profile, pairs, entries, lobby)
    needs_upper = profile != MIXED and entry_share < 1.0
    if needs_upper and len(upper) == 0:
        raise GeneratorError(f"{profile}: the building has no trip between other floors above the lobby")
    for name, trips in kinds:
        if len(trips) == 0 and (profile == MIXED or entry_share > 0.0):
            raise GeneratorError(f"{profile}: the building has no trip {name}")
    rng = random.Random(seed)
    requests: list[Request] = []
    ticks = 0
    for index in range(count):
        gap_ticks = round(rng.expovariate(1.0 / mean_gap_s) * TICKS_PER_SECOND)
        ticks += max(MIN_GAP_TICKS, gap_ticks)
        trips = kinds[0][1]
        if profile == LUNCH and (index * LUNCH_WAVES // count) % 2 == 1:
            trips = kinds[1][1]  # an odd wave: back from lunch
        if profile != MIXED and rng.random() >= entry_share:
            trips = upper
        src, dst = trips[rng.randrange(len(trips))]
        requests.append(Request(f"{ID_PREFIX}{index + 1}", ticks / TICKS_PER_SECOND, src, dst))
    return requests


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _check_settings(
    building: Building,
    profile: str,
    count: int,
    mean_gap_s: float,
    entry_share: float,
    out_of_service: tuple[str, ...],
) -> None:
    """Refuses settings that cannot make a list. The parameters are those of generate_requests."""
    if profile not in PROFILES:
        raise GeneratorError(f'unknown profile "{profile}"; the profiles are: {", ".join(PROFILES)}')
    if count < 1:
        raise GeneratorError(f"the number of requests must be 1 or more, not {count}")
    if not mean_gap_s > 0.0:
        raise GeneratorError(f"mean_gap_s must be above 0 seconds, not {mean_gap_s}")
    if not 0.0 <= entry_share <= 1.0:
        raise GeneratorError(f"entry_share must be between 0 and 1, not {entry_share}")
    ids = [elevator.id for elevator in building.elevators]
    for name in out_of_service:
        if name not in ids:
            raise GeneratorError(f'out of service: the building has no elevator "{name}"')
    if all(name in out_of_service for name in ids):
        raise GeneratorError("every elevator is out of service: no elevator is left to carry anybody")


def _served_pairs(building: Building, out_of_service: tuple[str, ...]) -> list[tuple[int, int]]:
    """Returns every trip (src, dst) with src != dst that one elevator in service stops at both ends of.

    building: the building. out_of_service: ids of elevators that do not count.
    The list goes by src, then by dst, both from the lowest floor: a fixed order for the draws.
    """
    pairs: list[tuple[int, int]] = []
    for src in building.floors:
        for dst in building.floors:
            if src == dst:
                continue
            for elevator in building.elevators:
                if elevator.id in out_of_service:
                    continue
                if elevator.serves(src) and elevator.serves(dst):
                    pairs.append((src, dst))
                    break
    return pairs


def _pairs_where(
    pairs: list[tuple[int, int]],
    src_floors: tuple[int, ...],
    src_inside: bool,
    dst_floors: tuple[int, ...],
    dst_inside: bool,
) -> list[tuple[int, int]]:
    """Returns the trips whose src is inside (or outside) some floors and whose dst is inside (or outside)
    others, in the order of `pairs`.

    pairs: the trips to choose from. src_floors, dst_floors: the floors. src_inside, dst_inside: True keeps
    the trips whose end is one of the floors, False the trips whose end is none of them.
    """
    found: list[tuple[int, int]] = []
    for src, dst in pairs:
        if (src in src_floors) == src_inside and (dst in dst_floors) == dst_inside:
            found.append((src, dst))
    return found


def _kinds(
    profile: str, pairs: list[tuple[int, int]], entries: tuple[int, ...], lobby: int
) -> list[tuple[str, list[tuple[int, int]]]]:
    """Returns the kinds of trips that use an entry floor in one profile, each with its name and its trips.

    profile: the profile. pairs: every served trip. entries: the entry floors. lobby: the lobby.
    morning_up: up from an entry floor. afternoon_down: down to one. lunch: down to the lobby (the waves
    out), then up from it (the waves back), both from or to floors above the lobby. mixed: every trip.
    """
    if profile == MORNING_UP:
        return [("up from an entry floor", _pairs_where(pairs, entries, True, entries, False))]
    if profile == AFTERNOON_DOWN:
        return [("down to an entry floor", _pairs_where(pairs, entries, False, entries, True))]
    if profile == LUNCH:
        down = _pairs_where(pairs, entries, False, (lobby,), True)
        up = _pairs_where(pairs, (lobby,), True, entries, False)
        return [("down to the lobby", down), ("up from the lobby", up)]
    return [("at all", pairs)]
