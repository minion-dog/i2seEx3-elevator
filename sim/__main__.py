"""The one command line behind every starter file (BUILD_SPEC section 13, the part of milestone M1).

    python -m sim demo [--no-browser] [--out DIR]
        runs the class's example building with a small built-in request list through the allocator's C
        code, prints a result table, writes the files under DIR/<scenario>/<method>/ and DIR/run-info.json.
    python -m sim run --config FILE --requests FILE [--method NAME]
                      [--allocator standin|tcp://HOST:PORT] [--out DIR] [--wire-log]
        one run of a class config and a requests.csv; the files and run-info.json go into DIR.

It never shows a traceback: any error prints three plain lines (what failed, what to do, where the
details are) and writes the details to run-log.txt in the output folder. Exit code 0 on success, 1 on error.
"""

import argparse
import contextlib
import json
import platform
import sys
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from sim import contract_io, engine, link
from sim.model import Request, SimConfig
from sim.recording import PassengerRecord, Recording
from tools import c_build

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = REPO_ROOT / "out"  # every run writes under this folder unless --out says otherwise
EXAMPLE_CONFIG = REPO_ROOT / "contract" / "example.config.json"  # the class's own example building
RUN_INFO_FILE = "run-info.json"  # which Python and which allocator made the run (BUILD_SPEC section 10)
RUN_LOG_FILE = "run-log.txt"  # the details of a failure, for whoever helps
NEAREST = "nearest_elevator"  # the method of milestone M1 and the default of `run`
STANDIN = "standin"  # --allocator: build the C stand-in on this PC and start it
DEMO_NAME = "contract_example"  # the demo's scenario: the class example building
DEMO_TITLE = {"en": "The class example building"}  # no Hebrew title yet: Hebrew only in docs/ and the page
DEMO_REQUESTS = (  # a small fixed list on the example building; R1 is the contract's own example request
    Request("R1", 3.1, 0, 7),
    Request("R2", 9.85, 0, 12),
    Request("R3", 14.0, 5, -2),
    Request("R4", 20.5, 15, 0),
    Request("R5", 26.0, 0, 18),
    Request("R6", 31.0, -1, 3),
)
DEMO_BUILD_WAIT_S = 120.0  # the longest the demo waits for one compiler, in seconds
TABLE_HEADER = ("request", "elevator", "pickup", "drop-off", "total")  # the columns of the result table
CELL_WIDTH = 10  # characters per column of the result table
NOT_YET = "-"  # a table cell for a time that did not happen
USAGE = (  # the "what to do" of a command line that is not right
    "write it as: python -m sim demo, or python -m sim run --config FILE --requests FILE --allocator standin"
)

# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


class CommandError(RuntimeError):
    """The command line is not right. The message says what is wrong."""


@dataclass
class Job:
    """One run that a command asks for.

    command: "demo" or "run". name, title: the scenario's name and its titles by language.
    method: the method to ask for. spec: which allocator (see open_allocator). wire_log: True writes
    session.jsonl. folder: where the run's files go. info_folder: where run-info.json goes.
    """

    command: str
    name: str
    title: dict[str, str]
    method: str
    spec: str
    wire_log: bool
    folder: Path
    info_folder: Path


class MethodMustExist(link.WireAllocator):
    """A WireAllocator that stops the run when the allocator refuses the method asked for.

    For the engine a refused `method` only means "not supported" (PLAN I1); on the command line the
    person asked for that method by name, so a run with another one would answer the wrong question.
    """

    def set_method(self, name: str) -> None:
        """Asks for a method. name: its name. Raises link.LinkError when the allocator refuses it."""
        super().set_method(name)
        if "method" in self.refused:
            raise link.LinkError(f'it does not offer the method "{name}"')


@dataclass
class Opened:
    """An allocator ready to answer, and what run-info.json says about it.

    allocator: the open link. kind: "c_standin" or "tcp". why: one plain sentence on where it came from.
    compiler: the compiler that built it, or None. build_s: the compile time in seconds, or None.
    process: the child process that runs it, or None when somebody else runs it.
    """

    allocator: MethodMustExist
    kind: str
    why: str
    compiler: str | None
    build_s: float | None
    process: link.AllocatorProcess | None


def main(argv: list[str] | None = None) -> int:
    """Runs one command and returns the exit code: 0 on success, 1 on any error.

    argv: the words after `python -m sim`; None reads them from the command line.
    Any error becomes three plain lines on the screen and a traceback in run-log.txt.
    """
    words = sys.argv[1:] if argv is None else argv
    started = time.monotonic()
    try:
        return _command(words, started)
    except (Exception, KeyboardInterrupt) as error:
        log_path = _out_folder(words) / RUN_LOG_FILE
        with contextlib.suppress(OSError):  # a log that cannot be written must not hide the first error
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text(traceback.format_exc(), encoding="utf-8", newline="\n")
        print(f"What failed: {_plain(error)}")
        print(f"What to do: {_advice(error)}")
        print(f"Details: {log_path}")
        return 1


def open_allocator(spec: str, wire_log: Path | None, build_wait_s: float) -> Opened:
    """Opens the allocator named on the command line.

    spec: "standin" (build the C code here and start it) or "tcp://HOST:PORT" (one that runs already).
    wire_log: the session.jsonl to write, or None. build_wait_s: the longest wait for one compiler, seconds.
    Raises CommandError for any other spec, c_build.BuildError, and link.LinkError.
    """
    if spec == STANDIN:
        process = link.launch_standin(link.TCP, strict=False, build_wait_s=build_wait_s)
        build = process.build
        assert build is not None  # launch_standin always builds
        compiler = build.compiler.name
        if build.cached:
            why = f"built earlier on this PC with {compiler}"
        else:
            why = f"built on this PC with {compiler} in {build.seconds:.1f} s"
        allocator = MethodMustExist(process.transport, wire_log=wire_log)
        return Opened(allocator, "c_standin", why, compiler, build.seconds, process)
    if spec.startswith("tcp://"):
        host, port = link.parse_tcp_address(spec)
        allocator = MethodMustExist(link.TcpTransport(host, port), wire_log=wire_log)
        return Opened(allocator, "tcp", f"the allocator that listens at {host}:{port}", None, None, None)
    raise CommandError(f'the allocator "{spec}" is not known; use standin or tcp://HOST:PORT')


# ---------------------------------------------------------------------------
# HELPERS: the commands
# ---------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    """An argument parser that raises CommandError instead of printing and leaving."""

    def error(self, message: str) -> NoReturn:
        """Raises CommandError. message: argparse's words."""
        raise CommandError(f"the command line is not right: {message}")


def _command(words: list[str], started: float) -> int:
    """Reads the command line and runs the command. words: the arguments. started: monotonic seconds."""
    parser = _Parser(prog="python -m sim", description="The smart elevator simulator.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="demo|run")
    demo = commands.add_parser("demo", help="the example building with a small request list")
    demo.add_argument("--no-browser", action="store_true", help="open no page (there is none yet)")
    demo.add_argument("--out", type=Path, default=DEFAULT_OUT, help="the output folder")
    one = commands.add_parser("run", help="one run of a config and a requests.csv")
    one.add_argument("--config", type=Path, required=True, help="a class config file")
    one.add_argument("--requests", type=Path, required=True, help="a requests.csv file")
    one.add_argument("--method", default=NEAREST, help="the method to ask the allocator for")
    one.add_argument("--allocator", default=STANDIN, help="standin or tcp://HOST:PORT")
    one.add_argument("--out", type=Path, default=None, help="the output folder")
    one.add_argument("--wire-log", action="store_true", help="also write session.jsonl")
    arguments = parser.parse_args(words)
    if arguments.command == "demo":
        config = contract_io.load_config(EXAMPLE_CONFIG)
        out: Path = arguments.out
        folder = out / DEMO_NAME / NEAREST
        job = Job("demo", DEMO_NAME, dict(DEMO_TITLE), NEAREST, STANDIN, False, folder, out)
        _run_and_report(job, config, list(DEMO_REQUESTS), started)
        return 0
    config = contract_io.load_config(arguments.config)
    requests = contract_io.read_requests(arguments.requests, config)
    name = arguments.requests.stem
    folder = arguments.out or DEFAULT_OUT / name / arguments.method
    job = Job("run", name, {}, arguments.method, arguments.allocator, arguments.wire_log, folder, folder)
    _run_and_report(job, config, requests, started)
    return 0


def _run_and_report(job: Job, config: SimConfig, requests: list[Request], started: float) -> None:
    """Runs one scenario, saves its files, prints the result table and writes run-info.json.

    job: what to run and where the files go. config, requests: the scenario.
    started: when the command began, monotonic seconds.
    A run that stops still saves its files so far, then the error goes on to main().
    """
    log = job.folder / link.SESSION_FILE if job.wire_log else None
    build_wait_s = DEMO_BUILD_WAIT_S if job.command == "demo" else c_build.COMPILE_TIMEOUT_S
    opened = open_allocator(job.spec, log, build_wait_s)
    settings = engine.RunSettings(method=job.method, scenario_name=job.name, scenario_title=job.title)
    folder = job.folder
    try:
        try:
            result = engine.run(config, requests, settings, opened.allocator)
        except engine.RunError as error:
            if error.recording is not None:
                _save(error.recording, opened, folder)
            raise
        _save(result, opened, folder)
    finally:
        opened.allocator.close()
        if opened.process is not None:
            opened.process.close()
    if opened.process is not None and opened.process.exit_code != 0:
        raise link.LinkError(f"the allocator's program ended with exit code {opened.process.exit_code}")
    _print_table(result, requests, opened, folder)
    _write_run_info(job, opened, result, started)


def _save(result: Recording, opened: Opened, folder: Path) -> None:
    """Names the allocator in a recording and writes its files. result: the run. opened: the allocator.
    folder: where the files go."""
    result.allocator_kind = opened.kind
    result.allocator_why = opened.why
    result.save(folder)


def _print_table(result: Recording, requests: list[Request], opened: Opened, folder: Path) -> None:
    """Prints one row per request of the file: its elevator, pickup, drop-off and total time.

    result: the finished run. requests: the file's requests. opened: the allocator. folder: the files.
    A passenger who was left behind is shown with the request that finally carried them.
    """
    print(f"Scenario {result.scenario_name}, method {result.method}, allocator: {opened.why}")
    print("".join(cell.ljust(CELL_WIDTH) for cell in TABLE_HEADER).rstrip())
    last: dict[str, PassengerRecord] = {}  # first id -> the record of that passenger's latest request
    for passenger in result.passengers:
        last[passenger.first_id] = passenger
    for request in requests:
        passenger = last[request.request_id]
        total = None if passenger.dropoff_s is None else passenger.dropoff_s - passenger.t_first
        cells = [request.request_id, passenger.elevator]
        for time_s in (passenger.pickup_s, passenger.dropoff_s, total):
            cells.append(NOT_YET if time_s is None else contract_io.OUTPUT_TIME_FORMAT.format(time_s))
        print("".join(cell.ljust(CELL_WIDTH) for cell in cells).rstrip())
    print(f"Files: {folder}")


def _write_run_info(job: Job, opened: Opened, result: Recording, started: float) -> None:
    """Writes run-info.json: which Python ran, which allocator answered and why, how long it took.

    job: the run, with its folders. opened: the allocator. result: the finished run.
    started: when the command began, monotonic seconds.
    """
    info_folder = job.info_folder
    try:
        relative = job.folder.resolve().relative_to(info_folder.resolve()).as_posix()
    except ValueError:
        relative = str(job.folder.resolve())  # the files are not under the info folder: say where they are
    info = {
        "command": job.command,
        "python": {
            "version": platform.python_version(),
            "implementation": platform.python_implementation(),
            "executable": sys.executable,
        },
        "platform": platform.platform(),
        "allocator": {"kind": opened.kind, "why": opened.why, "info": result.allocator_info},
        "compiler": opened.compiler,
        "build_s": opened.build_s,
        "seconds": time.monotonic() - started,
        "runs": [{"scenario": result.scenario_name, "method": result.method, "folder": relative}],
    }
    info_folder.mkdir(parents=True, exist_ok=True)
    text = json.dumps(info, indent=1, ensure_ascii=False) + "\n"
    (info_folder / RUN_INFO_FILE).write_text(text, encoding="utf-8", newline="\n")


# ---------------------------------------------------------------------------
# HELPERS: the three lines of a failure
# ---------------------------------------------------------------------------


def _out_folder(words: list[str]) -> Path:
    """Returns the output folder named by --out in the arguments, or the default one.

    words: the arguments, possibly not valid; read by hand because parsing them may be what failed.
    """
    for index, word in enumerate(words):
        if word == "--out" and index + 1 < len(words):
            return Path(words[index + 1])
        if word.startswith("--out="):
            return Path(word[len("--out=") :])
    return DEFAULT_OUT


def _plain(error: BaseException) -> str:
    """Returns what failed, in one plain line. error: the error that ended the command."""
    if isinstance(error, KeyboardInterrupt):
        return "the run was stopped from the keyboard"
    if isinstance(error, OSError) and error.filename is not None:
        return f"could not use {error.filename}: {error.strerror}"
    text = " ".join(str(error).split())
    if text == "":
        text = type(error).__name__
    return text


def _advice(error: BaseException) -> str:
    """Returns what to do about an error, in one plain line. error: the error that ended the command."""
    if isinstance(error, CommandError):
        return USAGE
    if isinstance(error, c_build.BuildError):
        return "run Setup once (it installs a C compiler), then start again"
    if isinstance(error, (engine.RunError, link.LinkError)):
        return "check that the allocator runs and answers, then start again; the files so far are kept"
    if isinstance(error, (contract_io.ContractError, OSError)):
        return "fix the file named above (the format is in contract/CONTRACT.md), then start again"
    if isinstance(error, KeyboardInterrupt):
        return "start again when you are ready"
    return "start again; if it fails again, send the details file below"


if __name__ == "__main__":
    sys.exit(main())
