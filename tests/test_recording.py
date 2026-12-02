"""Tests for sim/recording.py: the four files a run writes, reading them back, and the frozen picture.

The runs come from sim/engine.py with the scripted allocators of tests/helpers.py. The second half reads
ONLY the saved files of 50 random runs and checks the rules on them: each request's rows (PLAN M1),
stops.csv against output.csv (PLAN M1), and check P4 of BUILD_SPEC section 11.
E1 of the contract's example: door open 2.0 s, door close 2.5 s, boarding 1.2 s, speed 0.8, acceleration 0.3.

Run: python -m pytest tests/test_recording.py
"""

import dataclasses
import json
from pathlib import Path

import helpers
import pytest

from sim import engine
from sim.elevator_machine import MOVING, ElevatorMachine
from sim.model import Request, SimConfig, Trip
from sim.motion import Leg
from sim.recording import FORMAT, Recording, RecordingError, Snapshot

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

FILES = ("output.csv", "stops.csv", "retries.csv", "recording.json")  # what save() writes
PLAIN_SEEDS = tuple(range(1, 36))  # 35 random runs whose elevators all stop at every floor
SKIP_SEEDS = tuple(range(101, 116))  # 15 random runs with an elevator that skips floors (PLAN M1)
RUN_REQUESTS = 40  # requests of each random run
EXAMPLE_DROPOFF_S = (
    3.10 + 2.0 + 1.2 + 2.5 + (2 * 0.8 / 0.3 + (7 - 2 * 0.8 * 0.8 / 0.6) / 0.8) + 2.0
)  # 22.2167
SAMPLES_PER_PIECE = 7  # moments checked inside each piece of a track

RunFiles = tuple[int, SimConfig, list[Request], Path]  # seed, building, requests, the folder of the files

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def example_run(**settings: object) -> Recording:
    """Returns the recording of the contract's example: R1 at 3.10 from floor 0 to 7, boarding std 0.

    settings: fields of RunSettings to set.
    """
    config = helpers.example_config()
    chosen = engine.RunSettings(**settings)  # type: ignore[arg-type]
    return engine.run(config, [helpers.ask("R1", 3.10, 0, 7)], chosen, helpers.FirstFit())


def thirteen_run() -> Recording:
    """Returns the recording of 13 requests for E1 (1.00 to 1.12, floor 0 to 5): R13 asks again."""
    requests = [helpers.ask(f"R{index + 1}", (100 + index) / 100.0, 0, 5) for index in range(13)]
    return engine.run(helpers.example_config(), requests, engine.RunSettings(), helpers.Always("E1"))


def random_run(seed: int, skip_floors: bool) -> tuple[SimConfig, list[Request], Recording]:
    """Returns one random building, its requests and the recording of the run; all fixed by the seed.

    seed: the seed. skip_floors: True gives an elevator that skips floors.
    Odd seeds draw boarding times with std 0.3 s, even seeds use the mean. A seeded allocator spreads the
    passengers over every elevator that can serve them.
    """
    std = 0.3 * (seed % 2)
    config, requests = helpers.random_scenario(seed, skip_floors, RUN_REQUESTS, boarding_std_s=std)
    recording = engine.run(config, requests, engine.RunSettings(), helpers.Seeded(seed))
    return config, requests, recording


def read_files(folder: Path) -> dict[str, bytes]:
    """Returns the bytes of the four files of a run. folder: where it was saved."""
    return {name: (folder / name).read_bytes() for name in FILES}


@pytest.fixture(scope="module")
def run_files(tmp_path_factory: pytest.TempPathFactory) -> list[RunFiles]:
    """Runs the 50 random scenarios once, saves each, and returns where; the checks read only the files."""
    saved: list[RunFiles] = []
    for seed in PLAIN_SEEDS + SKIP_SEEDS:
        config, requests, recording = random_run(seed, seed in SKIP_SEEDS)
        folder = tmp_path_factory.mktemp(f"run{seed}")
        recording.save(folder)
        saved.append((seed, config, requests, folder))
    return saved


# ---------------------------------------------------------------------------
# TESTS: the files
# ---------------------------------------------------------------------------


def test_tc_rec_1_output_csv_of_the_contract_example(tmp_path: Path) -> None:
    """TC-REC-1: the class's header and three rows; times with 2 decimals: 3.10, 5.10, 22.22."""
    example_run().save(tmp_path)
    assert (tmp_path / "output.csv").read_text(encoding="utf-8") == (
        "request_id,time_s,src,dst,elevator_id,event,floor\n"
        "R1,3.10,0,7,E1,ASSIGN,0\n"
        "R1,5.10,0,7,E1,PICKUP,0\n"
        "R1,22.22,0,7,E1,DROPOFF,7\n"
    )


def test_tc_rec_2_stops_csv_has_one_row_per_door_opening(tmp_path: Path) -> None:
    """TC-REC-2: the example has two stops: floor 0 (one in) and floor 7 (one out)."""
    example_run().save(tmp_path)
    # floor 0: stands 3.10, open 5.10, R1 in 6.30, closed 8.80
    # floor 7: stands 20.2167, open 22.2167, R1 out 23.4167, closed 25.9167
    assert (tmp_path / "stops.csv").read_text(encoding="utf-8") == (
        "elevator_id,floor,arrive_s,doors_open_s,closing_start_s,doors_closed_s,exits,boardings,left_behind\n"
        "E1,0,3.10,5.10,6.30,8.80,0,1,0\n"
        "E1,7,20.22,22.22,23.42,25.92,1,0,0\n"
    )


def test_tc_rec_3_retries_csv_links_the_old_id_to_the_new_one(tmp_path: Path) -> None:
    """TC-REC-3: R13 was left behind and asked again as R13~2 at 19.90; with no retry: only the header."""
    thirteen_run().save(tmp_path / "full")
    assert (tmp_path / "full" / "retries.csv").read_text(encoding="utf-8") == (
        "first_id,old_id,new_id,time_s\nR13,R13,R13~2,19.90\n"
    )
    stops = helpers.read_csv(tmp_path / "full" / "stops.csv")
    assert (stops[0]["boardings"], stops[0]["left_behind"]) == ("12", "1")
    example_run().save(tmp_path / "calm")
    assert (tmp_path / "calm" / "retries.csv").read_text(
        encoding="utf-8"
    ) == "first_id,old_id,new_id,time_s\n"


def test_tc_rec_4_output_csv_is_sorted_by_printed_time_then_number_then_event(tmp_path: Path) -> None:
    """TC-REC-4: 12 passengers are picked up at 3.00; their rows go in the order of their numbers (D13)."""
    thirteen_run().save(tmp_path)
    rows = helpers.read_csv(tmp_path / "output.csv")
    assert [row["request_id"] for row in rows[:13]] == [
        f"R{index}" for index in range(1, 14)
    ]  # the ASSIGN rows
    pickups = [row for row in rows if row["event"] == "PICKUP" and row["time_s"] == "3.00"]
    assert [row["request_id"] for row in pickups] == [f"R{index}" for index in range(1, 13)]
    assert [float(row["time_s"]) for row in rows] == sorted(float(row["time_s"]) for row in rows)
    # the old id keeps only its ASSIGN row; the new id has all three
    assert [row["event"] for row in rows if row["request_id"] == "R13"] == ["ASSIGN"]
    assert [row["event"] for row in rows if row["request_id"] == "R13~2"] == ["ASSIGN", "PICKUP", "DROPOFF"]
    assert [row["time_s"] for row in rows if row["request_id"] == "R13~2"][0] == "19.90"


def test_tc_rec_5_recording_json_has_format_1_and_exactly_the_keys_of_the_spec(tmp_path: Path) -> None:
    """TC-REC-5: every level of recording.json has the keys of BUILD_SPEC section 10, no more and no fewer."""
    title = {"he": "\u05d3\u05d5\u05d2\u05de\u05d4", "en": "Example"}  # a Hebrew word, written as escapes
    recording = example_run(scenario_name="example", scenario_title=title, method="nearest_elevator")
    recording.allocator_kind = "scripted"
    recording.allocator_why = "a test"
    recording.save(tmp_path)
    text = (tmp_path / "recording.json").read_text(encoding="utf-8")
    assert title["he"] in text  # written as letters, not as escapes
    obj = json.loads(text)
    assert list(obj) == [
        "format",
        "scenario",
        "method",
        "allocator",
        "building",
        "elevators",
        "end_time_s",
        "tracks",
        "passengers",
        "stops",
        "metrics",
    ]
    assert (obj["format"], FORMAT) == (1, 1)
    assert obj["scenario"] == {"name": "example", "title": title}
    assert obj["method"] == "nearest_elevator"
    assert obj["allocator"] == {"kind": "scripted", "why": "a test", "info": {"core": 0, "build": "scripted"}}
    assert obj["building"] == {"name": "Ariel Tower", "floors": list(range(-2, 21)), "lobby_floor": 0}
    assert obj["elevators"][0] == {
        "id": "E1",
        "floors": list(range(-2, 21)),
        "initial_floor": 0,
        "max_persons": 13,
        "max_weight_kg": 1000,
        "v_max": 0.8,
        "accel": 0.3,
        "door_open_s": 2.0,
        "door_close_s": 2.5,
        "in_service": True,
    }
    assert obj["end_time_s"] == pytest.approx(EXAMPLE_DROPOFF_S + 1.2 + 2.5)
    assert obj["metrics"] == {}
    assert obj["passengers"] == [
        {
            "number": 1,
            "id": "R1",
            "first_id": "R1",
            "t_first": 3.1,
            "t_req": 3.1,
            "src": 0,
            "dst": 7,
            "elevator": "E1",
            "pickup_s": pytest.approx(5.1),
            "boarded_s": pytest.approx(6.3),
            "dropoff_s": pytest.approx(EXAMPLE_DROPOFF_S),
            "exited_s": pytest.approx(EXAMPLE_DROPOFF_S + 1.2),
            "left_s": None,
            "explain": None,
        }
    ]
    assert list(obj["stops"][0]) == [
        "elevator",
        "floor",
        "open_s",
        "closing_s",
        "closed_s",
        "off",
        "on",
        "left",
    ]
    assert obj["stops"][1] == {
        "elevator": "E1",
        "floor": 7,
        "open_s": pytest.approx(EXAMPLE_DROPOFF_S),
        "closing_s": pytest.approx(EXAMPLE_DROPOFF_S + 1.2),
        "closed_s": pytest.approx(EXAMPLE_DROPOFF_S + 3.7),
        "off": 1,
        "on": 0,
        "left": 0,
    }


def test_tc_rec_6_the_track_of_the_example_piece_by_piece(tmp_path: Path) -> None:
    """TC-REC-6: E1's track: idle, opening, open, closing, move, opening, open, closing; E2 stands idle."""
    example_run().save(tmp_path)
    tracks = json.loads((tmp_path / "recording.json").read_text(encoding="utf-8"))["tracks"]
    assert list(tracks) == ["E1", "E2"]
    kinds = [piece["kind"] for piece in tracks["E1"]]
    assert kinds == ["idle", "opening", "open", "closing", "move", "opening", "open", "closing"]
    assert tracks["E1"][0] == {"t0": 0.0, "t1": 3.1, "kind": "idle", "floor": 0}
    move = tracks["E1"][4]
    assert list(move) == ["t0", "t1", "kind", "x0", "v0", "target"]
    assert (move["x0"], move["v0"], move["target"]) == (0.0, 0.0, 7)
    assert (move["t0"], move["t1"]) == (pytest.approx(8.8), pytest.approx(EXAMPLE_DROPOFF_S - 2.0))
    assert tracks["E1"][7]["floor"] == 7
    end = EXAMPLE_DROPOFF_S + 1.2 + 2.5
    assert tracks["E2"] == [{"t0": 0.0, "t1": pytest.approx(end), "kind": "idle", "floor": 10}]


def test_tc_rec_7_the_same_input_twice_gives_the_same_bytes(tmp_path: Path) -> None:
    """TC-REC-7: two runs of one busy scenario with drawn boarding times write four identical files."""
    for name in ("first", "second"):
        _, _, recording = random_run(113, True)
        recording.save(tmp_path / name)
    first = read_files(tmp_path / "first")
    assert first == read_files(tmp_path / "second")
    assert len(first["output.csv"].splitlines()) > 3 * RUN_REQUESTS
    assert all(b"\r" not in content and content.endswith(b"\n") for content in first.values())


def test_tc_rec_8_save_then_load_then_save_gives_the_same_files(tmp_path: Path) -> None:
    """TC-REC-8: load() brings back every record exactly, so a second save writes the same bytes."""
    _, _, recording = random_run(113, True)
    assert len(recording.retry_rows()) > 0 and len(recording.stops) > 20  # a run with something in every file
    recording.scenario_title = {"he": "\u05e2\u05d5\u05de\u05e1", "en": "Busy"}  # Hebrew, as escapes
    recording.metrics = {"arrived": RUN_REQUESTS, "mean_total_s": 58.9}
    recording.passengers[0] = dataclasses.replace(
        recording.passengers[0], explain={"number": 1, "chosen": "E1"}
    )
    recording.save(tmp_path / "first")
    loaded = Recording.load(tmp_path / "first")
    assert loaded == dataclasses.replace(recording, near_ties=0)  # near_ties is not in the file
    loaded.save(tmp_path / "second")
    assert read_files(tmp_path / "first") == read_files(tmp_path / "second")


def test_tc_rec_9_load_refuses_a_file_that_is_not_a_recording_of_this_format(tmp_path: Path) -> None:
    """TC-REC-9: another format number, a missing key, text that is not JSON: RecordingError names it."""
    example_run().save(tmp_path)
    path = tmp_path / "recording.json"
    good = json.loads(path.read_text(encoding="utf-8"))
    without_stops = {key: value for key, value in good.items() if key != "stops"}
    for bad in (json.dumps({**good, "format": 2}), json.dumps(without_stops), "not json", "[1]"):
        path.write_text(bad, encoding="utf-8")
        with pytest.raises(RecordingError, match="recording.json"):
            Recording.load(tmp_path)
    with pytest.raises(OSError):
        Recording.load(tmp_path / "nowhere")


def test_tc_rec_10_save_makes_the_folder_and_replaces_older_files(tmp_path: Path) -> None:
    """TC-REC-10: saving into out/a/b makes the folders; saving another run there leaves no old rows."""
    folder = tmp_path / "out" / "a" / "b"
    thirteen_run().save(folder)
    example_run().save(folder)
    assert sorted(path.name for path in folder.iterdir()) == sorted(FILES)
    assert len((folder / "output.csv").read_text(encoding="utf-8").splitlines()) == 4


# ---------------------------------------------------------------------------
# TESTS: the frozen picture
# ---------------------------------------------------------------------------


def test_tc_rec_11_a_snapshot_tells_where_everybody_is() -> None:
    """TC-REC-11: the example at chosen moments: waiting, in the door, riding, getting out, gone."""
    recording = example_run()
    before = recording.snapshot(2.0)
    assert [(view.elevator_id, view.position, view.phase, view.persons) for view in before.elevators] == [
        ("E1", 0.0, "idle", 0),
        ("E2", 10.0, "idle", 0),
    ]
    assert (before.waiting, before.arrived, before.time_s) == ((), 0, 2.0)
    assert recording.snapshot(4.0).waiting == ((0, "R1"),)  # asked at 3.10; the doors open until 5.10
    assert recording.snapshot(4.0).elevators[0].phase == "opening"
    in_the_door = recording.snapshot(6.0)  # R1 walks in from 5.10 to 6.30: still counted on the floor
    assert (in_the_door.waiting, in_the_door.elevators[0].phase, in_the_door.elevators[0].persons) == (
        ((0, "R1"),),
        "open",
        0,
    )
    riding = recording.snapshot(7.0)  # the doors close from 6.30 to 8.80
    assert (riding.waiting, riding.elevators[0].phase, riding.elevators[0].persons) == ((), "closing", 1)
    assert recording.snapshot(15.0).elevators[0].phase == "move"
    getting_out = recording.snapshot(23.0)  # the doors are open at 22.2167: arrived; R1 is out at 23.4167
    assert (getting_out.arrived, getting_out.elevators[0].persons, getting_out.elevators[0].position) == (
        1,
        1,
        7.0,
    )
    gone = recording.snapshot(24.0)
    assert (gone.arrived, gone.elevators[0].persons) == (1, 0)


def test_tc_rec_12_a_snapshot_is_frozen_and_clamps_to_the_run() -> None:
    """TC-REC-12: a Snapshot cannot be changed; before 0 it shows the start, after the end the end."""
    recording = example_run()
    start = recording.snapshot(-5.0)
    assert isinstance(start, Snapshot)
    with pytest.raises(dataclasses.FrozenInstanceError):
        start.arrived = 3  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        start.elevators[0].position = 3.0  # type: ignore[misc]
    assert [(view.position, view.phase) for view in start.elevators] == [(0.0, "idle"), (10.0, "idle")]
    end = recording.snapshot(recording.end_time_s + 1000.0)
    assert [(view.position, view.phase, view.persons) for view in end.elevators] == [
        (7.0, "idle", 0),
        (10.0, "idle", 0),
    ]
    assert (end.waiting, end.arrived) == ((), 1)


def test_tc_rec_13_a_left_behind_passenger_waits_under_the_old_id_and_then_under_the_new_one() -> None:
    """TC-REC-13: R13 waits until E1 leaves at 19.90; from then on R13~2 waits; 12 ride."""
    recording = thirteen_run()
    assert (0, "R13") in recording.snapshot(19.0).waiting
    after = recording.snapshot(21.0)
    assert after.waiting == ((0, "R13~2"),)
    assert after.elevators[0].persons == 12
    assert recording.snapshot(recording.end_time_s).arrived == 13


def test_tc_rec_21_a_snapshot_counts_the_passengers_of_each_elevator_apart() -> None:
    """TC-REC-21: R1 rides in E1, R2 and R3 in E2: the snapshot says 1 and 2, not 3 in one of them."""
    requests = [
        helpers.ask("R1", 3.10, 0, 7),
        helpers.ask("R2", 3.20, 10, 20),
        helpers.ask("R3", 3.30, 10, 20),
    ]
    allocator = helpers.Script(["E1", "E2", "E2"])
    recording = engine.run(helpers.example_config(), requests, engine.RunSettings(), allocator)
    # E1: R1 is in at 6.3. E2 (door 1.8 s, boarding 1.0 s): open 5.0, R2 in 6.0, R3 in 7.0
    assert [view.persons for view in recording.snapshot(6.5).elevators] == [1, 1]
    assert [view.persons for view in recording.snapshot(7.5).elevators] == [1, 2]
    assert recording.snapshot(6.5).waiting == ((10, "R3"),)


def test_tc_rec_14_snapshot_positions_are_the_formulas_of_motion() -> None:
    """TC-REC-14: inside every move piece the position is Leg.at(); elsewhere it is the piece's floor."""
    _, _, recording = random_run(109, True)
    moves = 0
    for index, elevator in enumerate(recording.elevators):
        for piece in recording.tracks[index]:
            for step in range(SAMPLES_PER_PIECE):
                moment = piece.t0 + (piece.t1 - piece.t0) * step / SAMPLES_PER_PIECE
                view = recording.snapshot(moment).elevators[index]
                assert view.phase == piece.kind
                if piece.kind != "move":
                    assert view.position == float(piece.floor)
                    continue
                leg = Leg(piece.t0, piece.x0, piece.v0, piece.target, elevator.v_max, elevator.accel)
                assert view.position == leg.at(moment)[0]
                low, high = sorted((piece.x0, float(piece.target)))
                assert low <= view.position <= high
                moves += 1
    assert moves > 50 * SAMPLES_PER_PIECE


def test_tc_rec_15_snapshots_equal_the_live_elevators_at_every_request() -> None:
    """TC-REC-15: at each request the engine's own machines are noted; later the snapshots say the same."""
    noted: list[tuple[float, list[tuple[float, str]]]] = []

    def note(world: engine.World, _passenger: Trip) -> None:
        """Notes every live elevator's position and phase at the clock's time."""
        noted.append((world.time_s, [live(machine, world.time_s) for machine in world.machines]))

    def live(machine: ElevatorMachine, time_s: float) -> tuple[float, str]:
        """Returns (position, phase as a track kind) of one live machine at a time."""
        if machine.phase == MOVING and machine.leg is not None:
            return machine.leg.at(time_s)[0], "move"
        return float(machine.floor), machine.phase

    config, requests = helpers.random_scenario(113, True, RUN_REQUESTS, boarding_std_s=0.3)
    recording = engine.run(config, requests, engine.RunSettings(on_response=note), helpers.Seeded(113))
    assert len(noted) == len(recording.passengers)
    for time_s, lives in noted:
        views = recording.snapshot(time_s).elevators
        assert [(view.position, view.phase) for view in views] == lives, f"at {time_s}"
    assert any(phase == "move" for _, lives in noted for _, phase in lives)


def test_tc_rec_16_every_track_runs_from_0_to_the_end_without_a_gap() -> None:
    """TC-REC-16: per elevator the pieces follow each other and end with the run; then everybody is idle."""
    _, _, recording = random_run(109, True)
    assert len(recording.tracks) == len(recording.elevators)
    for track in recording.tracks:
        clock = 0.0
        for piece in track:
            assert piece.t0 == clock and piece.t1 > piece.t0
            clock = piece.t1
        assert clock == recording.end_time_s
    # the elevator that ended the run closed its doors at the last moment: its idle piece has no length
    assert sorted(track[-1].kind for track in recording.tracks).count("closing") == 1
    assert all(view.phase == "idle" for view in recording.snapshot(recording.end_time_s).elevators)


def test_tc_rec_20_a_run_that_was_stopped_can_still_be_saved_and_shown(tmp_path: Path) -> None:
    """TC-REC-20: the allocator fails at 30.0 while E1 is on its way: the files hold everything until then."""
    requests = [helpers.ask("R1", 3.10, 0, 7), helpers.ask("R2", 5.50, 0, 12), helpers.ask("R3", 30.00, 0, 3)]
    with pytest.raises(engine.RunError) as caught:
        engine.run(helpers.example_config(), requests, engine.RunSettings(), helpers.Failing("request", at=3))
    partial = caught.value.recording
    assert partial is not None
    partial.save(tmp_path)
    rows = helpers.read_csv(tmp_path / "output.csv")
    # R1 arrived at floor 7 (doors open 23.42); R2 is still inside, on the way to floor 12
    assert [(row["request_id"], row["event"]) for row in rows] == [
        ("R1", "ASSIGN"),
        ("R1", "PICKUP"),
        ("R2", "ASSIGN"),
        ("R2", "PICKUP"),
        ("R1", "DROPOFF"),
    ]
    assert Recording.load(tmp_path) == partial
    last = partial.tracks[0][-1]  # the leg from floor 7 to 12, cut at 30.0
    assert (last.kind, last.t1, last.target) == ("move", 30.00, 12)
    leg = Leg(last.t0, last.x0, last.v0, last.target, 0.8, 0.3)
    later = partial.snapshot(99.0).elevators[0]  # after the end the elevator stays where the run stopped
    assert (later.phase, later.position, later.persons) == ("move", leg.at(30.00)[0], 1)
    assert 7.0 < later.position < 12.0


# ---------------------------------------------------------------------------
# TESTS: the rules, read back from the saved files of 50 random runs
# ---------------------------------------------------------------------------


def test_tc_rec_17_fifty_random_runs_keep_every_rule_in_their_files(run_files: list[RunFiles]) -> None:
    """TC-REC-17: PLAN M1 and P4, from the files only: each request's rows, stops against output, P4."""
    assert len(run_files) == 50
    total = helpers.RunFacts()
    for seed, config, requests, folder in run_files:
        try:
            facts = helpers.check_run_files(folder, config, requests)
        except AssertionError as error:
            raise AssertionError(f"seed {seed}: {error}") from error
        assert facts.dropoffs == RUN_REQUESTS and facts.requests == RUN_REQUESTS + facts.retries, seed
        for name in dataclasses.asdict(total):
            setattr(total, name, getattr(total, name) + getattr(facts, name))
    # the checks met the hard cases, not only calm runs
    assert total.stops > 2000
    assert total.left_behind > 20 and total.retries == total.left_behind
    assert total.reopenings > 20
    assert total.retargets > 20


def test_tc_rec_18_the_fifty_buildings_are_the_ones_the_plan_asks_for(run_files: list[RunFiles]) -> None:
    """TC-REC-18: 2 to 6 elevators, 5 to 30 floors, exactly 15 with an elevator that skips floors."""
    skipping = 0
    sizes: set[tuple[int, int]] = set()
    for seed, config, requests, _folder in run_files:
        elevators = len(config.building.elevators)
        floors = len(config.building.floors)
        assert 2 <= elevators <= 6 and 5 <= floors <= 30, seed
        sizes.add((elevators, floors))
        assert helpers.has_skipping_elevator(config) == (seed in SKIP_SEEDS), seed
        skipping += helpers.has_skipping_elevator(config)
        times = [request.time_s for request in requests]
        assert all(later > earlier for earlier, later in zip(times, times[1:], strict=False)), seed
        assert all(f"{time_s:.2f}" == repr(time_s) or f"{time_s:.1f}" == repr(time_s) for time_s in times), (
            seed
        )
    assert skipping == 15
    assert len(sizes) > 30  # many different buildings, not one building 50 times
    assert helpers.random_scenario(7) == helpers.random_scenario(7)
    assert helpers.random_scenario(7) != helpers.random_scenario(8)


def test_tc_rec_19_the_file_check_catches_a_changed_file(run_files: list[RunFiles], tmp_path: Path) -> None:
    """TC-REC-19: the checker is not blind: one changed cell in a copy of a good run makes it fail."""
    seed, config, requests, folder = run_files[0]
    changes = (
        ("output.csv", "PICKUP", "DROPOFF"),  # a PICKUP row turned into a second DROPOFF
        ("stops.csv", ",0,1,0\n", ",0,2,0\n"),  # one boarding too many in a stop
        ("recording.json", '"closing_s": ', '"closing_s": 1'),  # a stop that lasted far too long
    )
    for name, old, new in changes:
        copy = tmp_path / name.replace(".", "_")
        copy.mkdir()
        for other in FILES:
            content = (folder / other).read_text(encoding="utf-8")
            if other == name:
                assert old in content, f"seed {seed}: {name} has no {old!r}"
                content = content.replace(old, new, 1)
            (copy / other).write_text(content, encoding="utf-8", newline="\n")
        with pytest.raises(AssertionError):
            helpers.check_run_files(copy, config, requests)
