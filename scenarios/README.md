# scenarios/: buildings, scenario files, request lists, the comparison set

- `*.config.json`: buildings in the class contract's format (valid against `contract/elevator-contract.schema.json`). `ariel_tower.config.json` is the contract's own example, unchanged.
- `*.scenario.json`: our own scenario files (`plans/BUILD_SPEC.md` section 9). `sim/scenario.py` reads and checks them; `scenario.schema.json` describes the same shape as JSON Schema (draft 2020-12) for readers, and `tests/test_scenario.py` holds the two together.
- `*.requests.csv`: stored request lists in the class format (`requests.csv`).
- `comparison_set.json`: the fixed comparison set of PLAN M2b.

| Building | Why it exists |
|---|---|
| `byhand_4_floors` | Round numbers and no randomness: every time can be checked with a calculator (the by-hand sheet) |
| `video_4_floors` | The teacher: make the video with 4 floors |
| `check_7_floors` | The teacher: check the logic by eye on a building of 7 floors |
| `ariel_tower` | The class contract's example: 23 floors, 2 elevators, one of them skips floors |
| `tower_20_floors` | 20 floors with 2 parking floors, 4 elevators: the comparison runs |
| `tower_small_elevators` | The same tower with small elevators: overload, passengers left behind |

## The scenario file

```json
{
  "name": "office_morning",
  "title": {"he": "...", "en": "Office tower, morning rush"},
  "config": "ariel_tower.config.json",
  "traffic": {"profile": "morning_up", "requests": 200, "mean_gap_s": 15.0, "entry_share": 0.85, "seed": 1},
  "passenger_weight_kg": 80,
  "out_of_service": ["E2"]
}
```

- `name`, `title` (Hebrew and English) and `config` are required. `config` is a class config file next to the scenario file.
- Exactly one of `requests` (a stored list next to the file) and `traffic` (a list made by `sim/generator.py` when the scenario is loaded).
- `traffic`: `profile` is `morning_up`, `lunch`, `afternoon_down` or `mixed`; `requests` is how many (1 to 10,000); `mean_gap_s` the mean time between two requests, 0.1 s to one hour (the gaps are exponential; below 0.1 s too many gaps would be lifted to the shortest gap of 0.01 s, and the list would come out slower than asked); `entry_share` the share of trips that use an entry floor (0.85 when left out; `mixed` does not use it); `seed` the seed of every draw, 0 or more (Python's `random` takes -3 as 3).
- `passenger_weight_kg`: 80 when left out. `out_of_service`: elevators that are out for the whole run (decision D12); empty when left out.
- The loader refuses, with a message that names the key: an unknown or missing key, both or neither of `requests` and `traffic`, an unknown profile, a number that is not finite or outside its range, an unknown elevator in `out_of_service`, a request that no elevator in service stops at both floors of, and an elevator that cannot carry one passenger (also one that is out of service).

## The profiles

The entry floors are the lobby and every floor below it. The lobby is the config's `lobby_floor`, or the lowest floor at or above 0 when the config names none. The lobby is the main entry floor: in `morning_up` and `afternoon_down`, of the trips that use an entry floor, a share 0.7 (`LOBBY_SHARE` in `sim/generator.py`) uses the lobby and the rest the floors below it (decision D50, amended on 2 Dec 2026, for Maor to confirm).

| Profile | Trips |
|---|---|
| `morning_up` | A share `entry_share` starts at an entry floor and goes up: 0.7 of those from the lobby, the rest from the floors below it. The rest go between floors above the lobby |
| `afternoon_down` | The mirror image: a share `entry_share` ends at an entry floor, 0.7 of those at the lobby |
| `lunch` | A share `entry_share` goes down to the lobby or up from it, in 4 waves of a quarter of the list each: down, up, down, up. The rest go between floors above the lobby |
| `mixed` | Any trip of the building |

Within a kind, every trip (src, dst) that an elevator in service connects is equally likely: a trip from the lobby among the lobby's trips, a trip from a parking floor among the parking floors' trips. With `entry_share` 0.85 the lobby is the source of 0.7 x 0.85 = 59.5% of the morning trips: most of them, as the class contract describes `lobby_floor` ("the main entry floor, from which most trips start or at which most end"). Measured on the comparison set: in the 10 `morning_up` lists the lobby is the source of 55.5% to 64% of the trips and each of the two parking floors of 6% to 15.5%; in the 10 `afternoon_down` lists the lobby is the destination of 55.5% to 64%, each parking floor of 7.5% to 16.5%. (In the first version every entry floor had the same weight, and the lobby started only 23% to 33.5% of the morning trips.) A building with no floor below the lobby that an elevator in service reaches gets exactly the lists it got before (`tests/test_generator.py`, TC-GEN-36). `lunch` uses the lobby only and `mixed` has no entry floors, so neither changed. Times are whole hundredths of a second and rise strictly.

## The demo set

| Scenario | Building | Requests | What it shows |
|---|---|---|---|
| `byhand_4_floors` | `byhand_4_floors` | 3, stored | The by-hand sheet: every time is a round number (below) |
| `video_4_floors` | `video_4_floors` | 12 in 86 s, stored | The video: four single trips, then 7 people at the lobby within 2.4 s for elevators of 6. With Nearest elevator all 7 go to one elevator: one is left behind and asks again. Least added time spreads them over both elevators, so nobody is left behind (`tests/test_scenario.py`, TC-GEN-37) |
| `check_7_floors` | `check_7_floors` | 25 in 138 s, stored | A check by eye. Made once by the generator: profile `mixed`, 25 requests, mean gap 8 s, entry share 0.85, seed 7 (`tests/test_generator.py` makes it again and compares) |
| `office_morning` | `ariel_tower` | 200, `morning_up` | Morning rush |
| `office_lunch` | `ariel_tower` | 200, `lunch` | Lunch break |
| `office_afternoon` | `ariel_tower` | 200, `afternoon_down` | End of the working day |
| `office_mixed` | `ariel_tower` | 200, `mixed` | Traffic in every direction |
| `tower_outage` | `tower_20_floors` | 200, `morning_up` | E2 out of service for the whole run |
| `tower_overload` | `tower_small_elevators` | 200, `morning_up` | Elevators for 6 persons at a load where many meet a full elevator |

Loads, in requests per elevator in service per 5 minutes (`generator.mean_gap_for_load`):

- The office scenarios and `tower_outage`: 10, the load of the comparison set. Office: 2 elevators, mean gap 15 s. Outage: 3 elevators in service, mean gap 10 s. Measured with Nearest elevator on these demo files (all of seed 1, after D50 amended): in each office scenario an elevator is busy 99% of the run or more, and at most 1 passenger in 200 (0.5%) meets a full elevator; in `tower_outage` 2 passengers in 200 (1%) meet one, and its busiest elevator is busy 74% of the run. In `ariel_tower` only E1 reaches floors 1 to 9 and the parking floors, so E1 is busy all the time and E2 much less.
- Seed 1 is one of the calm days. Measured on 2 Dec 2026 with Nearest elevator (the twin) on all 40 scenarios of the comparison set, after D50 amended: on `ariel_tower` 0% to 10% of the passengers meet a full elevator (`afternoon_down` 0% to 10%, seeds 3 and 4: 10% and 7.5%; `morning_up` 0.5% to 6.5%; `lunch` 0% to 2.5%; `mixed` 0%), and the worst passenger's total time is 195 s to 542 s (the longest: `afternoon_down` seed 3). On `tower_20_floors`: 0% to 6% (`morning_up` seeds 3, 4 and 5: 6%, 5% and 4%), worst 171 s to 331 s. Most trips of `ariel_tower` have only E1 to choose: there E1 carries 80% to 94.5% of the passengers and makes 205 to 288 stops, E2 18 to 77, so the load of E1 is well above the 10 per 5 minutes of the rule. These numbers describe the set; they were not used to change it.
- `tower_overload`: 25, mean gap 3 s. Measured on 2 Dec 2026, after D50 amended, with the engine and the scripted allocator `Seeded` of `tests/helpers.py` (a random elevator that fits): 41.5%, 43% and 42% of the passengers met a full elevator at least once (allocator seeds 1, 2, 3); with Nearest elevator 37.5%. `tests/test_scenario.py` checks at least 20%.

## The by-hand sheet: `byhand_4_floors`

The building: floors 0 to 3; E1 stands at 0, E2 at 3. Both: top speed 1 floor/s, acceleration 1 floor/s², doors open in 2 s and close in 2 s, each passenger 1 s through the door (std 0). A trip of d floors from rest to rest takes d + 1 seconds (1 s to speed up over half a floor, d - 1 floors at full speed, 1 s to brake).

| Request | Time | From | To | Elevator (Nearest elevator) | PICKUP | DROPOFF | Total |
|---|---|---|---|---|---|---|---|
| R1 | 1.00 | 0 | 3 | E1: it stands at floor 0 | 3.00 | 18.00 | 17.00 |
| R2 | 2.00 | 3 | 0 | E2: it stands at floor 3 | 4.00 | 13.00 | 11.00 |
| R3 | 6.50 | 1 | 3 | E1: it passes floor 1 on its way up | 10.00 | 18.00 | 11.50 |

- Both elevators move. R3 waits for a passing elevator: at 6.50 E1 has just left floor 0 for floor 3 (it is at 0.125 floors, at 0.5 floors/s, and needs only 0.125 floors to brake), so floor 1 is still ahead. E1 reports floor 0 (1 floor from R3), E2 reports floor 3 (2 floors), so Nearest elevator picks E1.
- E1: doors open at floor 0 from 1.00 to 3.00, R1 boards until 4.00, doors close until 6.00. It leaves for floor 3 at 6.00, takes the new stop at floor 1 and stands there at 8.00 (the same as a 1-floor trip from 6.00: 2 s). Doors open until 10.00, R3 boards until 11.00, doors close until 13.00. Floor 1 to 3 is 2 floors: 3 s, so it stands at floor 3 at 16.00 and the doors are open at 18.00. R1 and R3 get out until 20.00, doors closed at 22.00, the end of the run.
- E2: R2 asks at its own floor, so the doors open at once: open at 4.00, R2 boards until 5.00, doors closed at 7.00. Floor 3 to 0 is 3 floors: 4 s, so it stands at floor 0 at 11.00, doors open at 13.00, R2 out until 14.00, doors closed at 16.00.
- `tests/test_scenario.py` (TC-GEN-10) runs this scenario with Nearest elevator and checks every one of these times, and the five stops.

## The comparison set: `comparison_set.json`

- 2 buildings (`ariel_tower`, `tower_20_floors`) x 4 profiles (`morning_up`, `lunch`, `afternoon_down`, `mixed`) x 5 seeds (1 to 5) = 40 scenarios of 200 requests each, entry share 0.85. `sim/scenario.py` expands the file in this order: building, then profile, then seed. Names are `<building>_<profile>_<seed>`.
- The load rule, the same for every building and every profile: **10 requests per elevator in service per 5 minutes**, so the mean gap is 300 / (10 x elevators in service): 15 s on `ariel_tower` (2 elevators), 7.5 s on `tower_20_floors` (4 elevators).
- Why 10: about half of what one elevator of these buildings carries in 5 minutes of a morning rush, estimated by hand from the buildings' numbers alone (a round trip of about 2 minutes with about 8 passengers is about 20 passengers per 5 minutes). It was not chosen from any run of any method.
- The set was written on 2 Dec 2026, before Least added time existed, and is not tuned afterwards (PLAN M2b, "First").
