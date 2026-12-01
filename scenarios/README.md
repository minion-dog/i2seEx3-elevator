# scenarios/: buildings and request lists

- `*.config.json`: buildings in the class contract's format (valid against `contract/elevator-contract.schema.json`). `ariel_tower.config.json` is the contract's own example, unchanged.
- Scenario files of our own (`*.scenario.json`: which building, which requests, passenger weight, elevators out of service) and stored request lists are added in milestone M2b; their shape is in `plans/BUILD_SPEC.md` section 9.

| Building | Why it exists |
|---|---|
| `byhand_4_floors` | Round numbers and no randomness: every time can be checked with a calculator (the by-hand sheet) |
| `video_4_floors` | The teacher: make the video with 4 floors |
| `check_7_floors` | The teacher: check the logic by eye on a building of 7 floors |
| `ariel_tower` | The class contract's example: 23 floors, 2 elevators, one of them skips floors |
| `tower_20_floors` | 20 floors with 2 parking floors, 4 elevators: the comparison runs |
| `tower_small_elevators` | The same tower with small elevators: overload, passengers left behind |
