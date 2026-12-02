"""Keeps what a finished run leaves: every passenger, every stop, every elevator's track (PLAN I3).

A Recording is filled by sim/engine.py. It writes the four files of a run (BUILD_SPEC section 10):
output.csv (the class format, through sim/contract_io.py), stops.csv, retries.csv and recording.json.
recording.json alone holds everything; the three CSV files are computed from the same records, so
they can never disagree with it. load() reads recording.json back, and snapshot(t) gives a frozen
picture of the world at any time: positions come from the formulas of sim/motion.py.

Not run on its own. Its tests: python -m pytest tests/test_recording.py
"""

import csv
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from sim import contract_io
from sim.elevator_machine import IDLE, MOVE, OPENING, Segment
from sim.model import ASSIGN, DROPOFF, PICKUP, OutputRow
from sim.motion import Leg

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

FORMAT = 1  # the format number written into recording.json; the page refuses any other
OUTPUT_FILE = "output.csv"  # the class's output file
STOPS_FILE = "stops.csv"  # one row per door opening
RETRIES_FILE = "retries.csv"  # one row per new request of a passenger who was left behind
RECORDING_FILE = "recording.json"  # everything the page needs
STOPS_HEADER = (  # the first line of stops.csv (BUILD_SPEC section 10)
    "elevator_id,floor,arrive_s,doors_open_s,closing_start_s,doors_closed_s,exits,boardings,left_behind"
)
RETRIES_HEADER = "first_id,old_id,new_id,time_s"  # the first line of retries.csv
CSV_TIME = contract_io.OUTPUT_TIME_FORMAT  # times in our CSV files print as in output.csv: 2 decimals

# ---------------------------------------------------------------------------
# PUBLIC: the records
# ---------------------------------------------------------------------------


class RecordingError(ValueError):
    """A recording.json file cannot be read as a recording of this format. The message names the file."""


@dataclass(frozen=True)
class ElevatorInfo:
    """One elevator as the page needs it; the fields are the keys of recording.json.

    id: its name. floors: where it stops. initial_floor: where it stands at time 0.
    max_persons, max_weight_kg: its two limits. v_max: top speed, floors per second.
    accel: floors per second squared. door_open_s, door_close_s: seconds. in_service: False when the
    scenario switched it off for the whole run.
    """

    id: str
    floors: tuple[int, ...]
    initial_floor: int
    max_persons: int
    max_weight_kg: float
    v_max: float
    accel: float
    door_open_s: float
    door_close_s: float
    in_service: bool


@dataclass(frozen=True)
class PassengerRecord:
    """One request and what became of it; the fields are the keys of recording.json. A passenger who was
    left behind has one record per request: the old one ends with left_s, the new one has a new id.

    number: the order in which the request was sent to the allocator, from 1. id: the request id.
    first_id, t_first: the id and time (seconds) of this passenger's first request.
    t_req: when this request was handled, seconds; the ASSIGN time. src, dst: the floors.
    elevator: the elevator the allocator chose. pickup_s, dropoff_s: the PICKUP and DROPOFF times.
    boarded_s, exited_s: when the passenger was through the door, in and out. left_s: when the passenger
    was released as left behind. None means "did not happen". explain: the allocator's explanation, if asked.
    """

    number: int
    id: str
    first_id: str
    t_first: float
    t_req: float
    src: int
    dst: int
    elevator: str
    pickup_s: float | None
    boarded_s: float | None
    dropoff_s: float | None
    exited_s: float | None
    left_s: float | None
    explain: object | None = None


@dataclass(frozen=True)
class StopRow:
    """One door opening: one row of stops.csv. A reopening at the same floor is a row of its own.
    The fields are the keys of recording.json, plus arrive_s; stops.csv gives them longer names.

    elevator, floor: who and where. arrive_s: the elevator stands and the doors start to open.
    open_s: the doors are fully open. closing_s: they start to close. closed_s: closed. All in seconds.
    off, on, left: how many passengers got out, got in, and did not fit (left behind).
    """

    elevator: str
    floor: int
    arrive_s: float
    open_s: float
    closing_s: float
    closed_s: float
    off: int
    on: int
    left: int


@dataclass(frozen=True)
class RetryRow:
    """One row of retries.csv: a passenger who was left behind asked again.

    first_id: the passenger's first request id. old_id: the request that was left behind.
    new_id: the new request. time_s: when the new request was handled, seconds (its ASSIGN time).
    """

    first_id: str
    old_id: str
    new_id: str
    time_s: float


@dataclass(frozen=True)
class ElevatorView:
    """One elevator at one moment. position: in floors, 3.5 is halfway between floors 3 and 4.
    phase: idle, opening, open, closing or move. persons: passengers fully inside."""

    elevator_id: str
    position: float
    phase: str
    persons: int


@dataclass(frozen=True)
class Snapshot:
    """The world at one moment, frozen (PLAN I3).

    time_s: the moment, seconds. elevators: one view per elevator, in config order.
    waiting: (floor, request id) of everyone who has asked and is not inside yet, in the order of sending.
    arrived: how many passengers have had their DROPOFF.
    A passenger is inside from the moment they are through the door until they are out through it again;
    while they walk in they still count as waiting, while they walk out they still count as inside.
    """

    time_s: float
    elevators: tuple[ElevatorView, ...]
    waiting: tuple[tuple[int, str], ...]
    arrived: int


# ---------------------------------------------------------------------------
# PUBLIC: the recording
# ---------------------------------------------------------------------------


@dataclass
class Recording:
    """Everything one run leaves. The engine fills it; the caller may fill in the allocator's kind.

    scenario_name, scenario_title: the scenario's name and its titles by language ("he", "en").
    method: the method's name. allocator_kind, allocator_why: which allocator answered and why that one.
    allocator_info: what the allocator said about itself at the end. building_name, floors, lobby_floor:
    the building. elevators: in config order. end_time_s: when the last thing happened, seconds.
    tracks: for each elevator, in the same order, the pieces of its movement from time 0 to the end.
    passengers: one record per request, in the order of sending. stops: in the order the doors closed.
    metrics: numbers of the run (filled by sim/metrics.py).
    near_ties: how many requests of the file came within 0.000001 s of an elevator event; not saved.
    """

    scenario_name: str = ""
    scenario_title: dict[str, str] = field(default_factory=dict)
    method: str = ""
    allocator_kind: str = ""
    allocator_why: str = ""
    allocator_info: dict[str, Any] = field(default_factory=dict)
    building_name: str = ""
    floors: tuple[int, ...] = ()
    lobby_floor: int | None = None
    elevators: list[ElevatorInfo] = field(default_factory=list)
    end_time_s: float = 0.0
    tracks: list[list[Segment]] = field(default_factory=list)
    passengers: list[PassengerRecord] = field(default_factory=list)
    stops: list[StopRow] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    near_ties: int = 0
    parkings: int = 0  # how many times an idle elevator was sent to park (decision D61); not saved

    def output_rows(self) -> list[OutputRow]:
        """Returns the rows of output.csv, not rounded and not sorted: the writer does both.

        Every request has an ASSIGN row. PICKUP and DROPOFF follow when they happened, so a request that
        was left behind keeps only its ASSIGN row (PLAN 6.3).
        """
        rows: list[OutputRow] = []
        for p in self.passengers:
            rows.append(OutputRow(p.id, p.t_req, p.src, p.dst, p.elevator, ASSIGN, p.src, p.number))
            if p.pickup_s is not None:
                rows.append(OutputRow(p.id, p.pickup_s, p.src, p.dst, p.elevator, PICKUP, p.src, p.number))
            if p.dropoff_s is not None:
                rows.append(OutputRow(p.id, p.dropoff_s, p.src, p.dst, p.elevator, DROPOFF, p.dst, p.number))
        return rows

    def retry_rows(self) -> list[RetryRow]:
        """Returns the rows of retries.csv, in the order the new requests were sent."""
        rows: list[RetryRow] = []
        latest: dict[str, str] = {}  # first id -> the id of that passenger's latest request so far
        for p in self.passengers:
            if p.first_id in latest:
                rows.append(RetryRow(p.first_id, latest[p.first_id], p.id, p.t_req))
            latest[p.first_id] = p.id
        return rows

    def to_json(self) -> dict[str, Any]:
        """Returns the content of recording.json: format 1, the keys of BUILD_SPEC section 10."""
        tracks: dict[str, Any] = {}
        for index, elevator in enumerate(self.elevators):
            tracks[elevator.id] = [_segment_to_json(piece) for piece in self.tracks[index]]
        stops: list[dict[str, Any]] = []
        for stop in self.stops:
            item = asdict(stop)
            del item["arrive_s"]  # not a key of the format; load() finds it again in the track
            stops.append(item)
        return {
            "format": FORMAT,
            "scenario": {"name": self.scenario_name, "title": dict(self.scenario_title)},
            "method": self.method,
            "allocator": {
                "kind": self.allocator_kind,
                "why": self.allocator_why,
                "info": self.allocator_info,
            },
            "building": {
                "name": self.building_name,
                "floors": list(self.floors),
                "lobby_floor": self.lobby_floor,
            },
            "elevators": [asdict(elevator) for elevator in self.elevators],
            "end_time_s": self.end_time_s,
            "tracks": tracks,
            "passengers": [asdict(p) for p in self.passengers],
            "stops": stops,
            "metrics": self.metrics,
        }

    def save(self, folder: Path | str) -> None:
        """Writes output.csv, stops.csv, retries.csv and recording.json into a folder (UTF-8, Unix line ends).

        folder: where to write; it is made when it does not exist. Files of an earlier run are replaced.
        """
        target = Path(folder)
        target.mkdir(parents=True, exist_ok=True)
        contract_io.write_output(target / OUTPUT_FILE, self.output_rows())
        stop_rows: list[list[object]] = []
        for stop in self.stops:
            times = (stop.arrive_s, stop.open_s, stop.closing_s, stop.closed_s)
            printed = [CSV_TIME.format(time_s) for time_s in times]
            stop_rows.append([stop.elevator, stop.floor, *printed, stop.off, stop.on, stop.left])
        _write_csv(target / STOPS_FILE, STOPS_HEADER, stop_rows)
        retry_rows: list[list[object]] = []
        for retry in self.retry_rows():
            retry_rows.append([retry.first_id, retry.old_id, retry.new_id, CSV_TIME.format(retry.time_s)])
        _write_csv(target / RETRIES_FILE, RETRIES_HEADER, retry_rows)
        text = json.dumps(self.to_json(), ensure_ascii=False, indent=1)
        with open(target / RECORDING_FILE, "w", encoding="utf-8", newline="\n") as file:
            file.write(text + "\n")

    @staticmethod
    def load(folder: Path | str) -> "Recording":
        """Returns the recording saved in a folder; only recording.json is read.

        folder: a folder written by save(). Saving the result again gives the same four files.
        Raises RecordingError when the file is not a recording of format 1; OSError when it cannot be read.
        """
        path = Path(folder) / RECORDING_FILE
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(obj, dict) or obj.get("format") != FORMAT:
                raise RecordingError(f"{path}: not a recording of format {FORMAT}")
            return _from_json(obj)
        except (KeyError, TypeError, json.JSONDecodeError) as error:
            raise RecordingError(f"{path}: not a recording of format {FORMAT} ({error})") from None

    def snapshot(self, t: float) -> Snapshot:
        """Returns the world at one moment.

        t: the moment, in seconds. Before 0 the world is as at 0; after the end it is as at the end.
        """
        inside: dict[str, int] = {}  # elevator id -> passengers fully inside at t
        waiting: list[tuple[int, str]] = []
        arrived = 0
        for p in self.passengers:
            if p.dropoff_s is not None and p.dropoff_s <= t:
                arrived += 1
            gone = p.left_s
            if p.boarded_s is not None:
                gone = p.boarded_s
            if p.t_req <= t and (gone is None or t < gone):
                waiting.append((p.src, p.id))
            if p.boarded_s is not None and p.boarded_s <= t and (p.exited_s is None or t < p.exited_s):
                inside[p.elevator] = inside.get(p.elevator, 0) + 1
        views: list[ElevatorView] = []
        for index, elevator in enumerate(self.elevators):
            position, phase = _where(elevator, self.tracks[index], t)
            views.append(ElevatorView(elevator.id, position, phase, inside.get(elevator.id, 0)))
        return Snapshot(t, tuple(views), tuple(waiting), arrived)


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _where(elevator: ElevatorInfo, track: list[Segment], t: float) -> tuple[float, str]:
    """Returns (position in floors, phase) of one elevator at a time.

    elevator: the elevator. track: its pieces, in time order. t: the moment, in seconds.
    The piece is the last one that has started by t. Inside a move the position is the flight's formula.
    After the last piece the elevator is idle where that piece left it.
    """
    position = float(elevator.initial_floor)
    phase = IDLE
    current: Segment | None = None
    for piece in track:
        if piece.t0 <= t or current is None:
            current = piece
    if current is None:
        return position, phase
    phase = current.kind
    position = float(current.floor)
    if current.kind != MOVE and t >= current.t1:
        phase = IDLE  # past the last piece: the run is over and the elevator stands with closed doors
    if current.kind == MOVE:
        leg = Leg(current.t0, current.x0, current.v0, current.target, elevator.v_max, elevator.accel)
        moment = t
        if moment > current.t1:
            moment = current.t1  # only the last piece of a run that was stopped on the way
        position, _speed = leg.at(moment)
    return position, phase


def _segment_to_json(piece: Segment) -> dict[str, Any]:
    """Returns one track piece as recording.json holds it: a move carries its flight, the others their floor.

    piece: the piece.
    """
    base = {"t0": piece.t0, "t1": piece.t1, "kind": piece.kind}
    if piece.kind == MOVE:
        return {**base, "x0": piece.x0, "v0": piece.v0, "target": piece.target}
    return {**base, "floor": piece.floor}


def building_lobby(building: dict[str, Any]) -> int | None:
    """Returns the lobby floor written in the "building" block of a recording.json, or None.

    building: the parsed block ({"name", "floors", "lobby_floor"}). recording.json is this file's format,
    so only this file names its keys (D4): the page asks here.
    """
    lobby = building["lobby_floor"]
    if lobby is None:
        return None
    return int(lobby)


def _from_json(obj: dict[str, Any]) -> Recording:
    """Returns the recording held in the parsed content of recording.json.

    obj: the parsed JSON object. Raises KeyError or TypeError for a missing or unknown key.
    """
    recording = Recording(
        scenario_name=obj["scenario"]["name"],
        scenario_title=dict(obj["scenario"]["title"]),
        method=obj["method"],
        allocator_kind=obj["allocator"]["kind"],
        allocator_why=obj["allocator"]["why"],
        allocator_info=obj["allocator"]["info"],
        building_name=obj["building"]["name"],
        floors=tuple(obj["building"]["floors"]),
        lobby_floor=building_lobby(obj["building"]),
        end_time_s=obj["end_time_s"],
        metrics=obj["metrics"],
    )
    for item in obj["elevators"]:
        elevator = ElevatorInfo(**{**item, "floors": tuple(item["floors"])})
        recording.elevators.append(elevator)
        recording.tracks.append([Segment(**piece) for piece in obj["tracks"][elevator.id]])
    for item in obj["passengers"]:
        recording.passengers.append(PassengerRecord(**item))
    ids = [elevator.id for elevator in recording.elevators]
    for item in obj["stops"]:
        arrive_s = item["open_s"]
        for piece in recording.tracks[ids.index(item["elevator"])]:
            if piece.kind == OPENING and piece.t1 == item["open_s"]:
                arrive_s = piece.t0  # the stop began when its doors began to open
        recording.stops.append(StopRow(arrive_s=arrive_s, **item))
    return recording


def _write_csv(path: Path, header: str, rows: list[list[object]]) -> None:
    """Writes one of our own CSV files. path: the file. header: its first line. rows: the cells."""
    with open(path, "w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(header.split(","))
        writer.writerows(rows)
