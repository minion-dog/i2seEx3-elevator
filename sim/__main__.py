"""The one command line behind every starter file (BUILD_SPEC section 13, milestones M1 and M2a).

    python -m sim demo [--no-browser] [--out DIR]
        runs the class's example building with a small built-in request list, prints a result table,
        writes the files under DIR/<scenario>/<method>/ and DIR/run-info.json. Who answers follows the
        demo ladder (D30): the C stand-in only when a compiler of this PC builds it within 25 s and it
        proves itself (it prints its port within 5 s and gives every stored reply of the sessions in
        tests/vectors/streams/); otherwise the Python twin, as its own process. The console and
        run-info.json say which one answered and why, in one plain sentence.
    python -m sim run --config FILE --requests FILE [--method NAME]
                      [--allocator standin|twin|tcp://HOST:PORT] [--out DIR] [--wire-log] [--predict]
        one run of a class config and a requests.csv; the files and run-info.json go into DIR.
        --predict asks for the allocator's forecast after every answer (lines in the wire log).
    python -m sim replay --session FILE [--allocator standin|twin|tcp://HOST:PORT]
        sends the lines of a stored wire log to an allocator and compares every reply with the stored
        one (check P6: an error by its type, floats bit for bit); prints one verdict line, and the first
        difference when there is one. Exit code 0 when every reply is equal, 1 otherwise.

It never shows a traceback: any error prints three plain lines (what failed, what to do, where the
details are) and writes the details to run-log.txt in the output folder. Exit code 0 on success, 1 on error.
The output folder is out/ of the project unless --out names one; the setting EX3_OUT names another
default (the tests set it, so that a test run never overwrites the run-log.txt of a real failure).
"""

import argparse
import contextlib
import json
import os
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
DEFAULT_OUT = REPO_ROOT / "out"  # every run writes under this folder unless --out or EX3_OUT says otherwise
OUT_SETTING = "EX3_OUT"  # the environment setting that names another default output folder
EXAMPLE_CONFIG = REPO_ROOT / "contract" / "example.config.json"  # the class's own example building
RUN_INFO_FILE = "run-info.json"  # which Python and which allocator made the run (BUILD_SPEC section 10)
RUN_LOG_FILE = "run-log.txt"  # the details of a failure, for whoever helps
NEAREST = "nearest_elevator"  # the method of milestone M1 and the default of `run`
STANDIN = "standin"  # --allocator: build the C stand-in on this PC and start it
TWIN = "twin"  # --allocator: start the Python twin as its own process
LADDER = "ladder"  # the demo's allocator: the C stand-in if it proves itself, else the twin (D30)
KIND_C = "c_standin"  # run-info.json and recording.json: the C stand-in answered
KIND_TWIN = "twin"  # the Python twin answered
KIND_TCP = "tcp"  # an allocator that somebody else started answered
STREAMS_DIR = REPO_ROOT / "tests" / "vectors" / "streams"  # the stored sessions that the C stand-in must pass
LADDER_BUILD_WAIT_S = (
    25.0  # the longest the demo waits for one compiler, in seconds (D30: a first picture fast)
)
LADDER_START_WAIT_S = 5.0  # the stand-in must print its port within this many seconds (BUILD_SPEC 13)
SHOWN_CHARS = 160  # how much of a line the first difference of a replay shows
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
TABLE_HEADER = ("request", "elevator", "pickup", "drop-off", "total")  # the columns of the result table
CELL_WIDTH = 10  # characters per column of the result table
NOT_YET = "-"  # a table cell for a time that did not happen
USAGE = (  # the "what to do" of a command line that is not right
    "write it as: python -m sim demo, python -m sim run --config FILE --requests FILE --allocator standin,"
    " or python -m sim replay --session FILE --allocator twin"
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
    method: the method to ask for. spec: which allocator (see open_allocator), or LADDER for the demo's.
    wire_log: True writes session.jsonl. folder: where the run's files go. info_folder: where
    run-info.json goes. predict: True asks for the allocator's forecast after every answer.
    """

    command: str
    name: str
    title: dict[str, str]
    method: str
    spec: str
    wire_log: bool
    folder: Path
    info_folder: Path
    predict: bool = False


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

    allocator: the open link. kind: KIND_C, KIND_TWIN or KIND_TCP. why: one plain sentence on where it
    came from. compiler: the compiler that built the C code, or None. build_s: its compile time in
    seconds, or None. process: the child process that runs it, or None when somebody else runs it.
    ladder: why the demo did not take the C code, with the details (a compiler's message, the first
    difference of the proof); None when nothing was passed over.
    """

    allocator: MethodMustExist
    kind: str
    why: str
    compiler: str | None
    build_s: float | None
    process: link.AllocatorProcess | None
    ladder: str | None = None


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

    spec: "standin" (build the C code here and start it), "twin" (start the Python twin) or
    "tcp://HOST:PORT" (one that runs already). wire_log: the session.jsonl to write, or None.
    build_wait_s: the longest wait for one compiler, in seconds.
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
        return Opened(allocator, KIND_C, why, compiler, build.seconds, process)
    if spec == TWIN:
        process = link.launch_twin(link.TCP)
        allocator = MethodMustExist(process.transport, wire_log=wire_log)
        return Opened(
            allocator, KIND_TWIN, "the Python twin, as asked on the command line", None, None, process
        )
    if spec.startswith("tcp://"):
        host, port = link.parse_tcp_address(spec)
        allocator = MethodMustExist(link.TcpTransport(host, port), wire_log=wire_log)
        return Opened(allocator, KIND_TCP, f"the allocator that listens at {host}:{port}", None, None, None)
    raise CommandError(f'the allocator "{spec}" is not known; use standin, twin or tcp://HOST:PORT')


def demo_allocator(wire_log: Path | None) -> Opened:
    """Opens the demo's allocator by the ladder of D30 (BUILD_SPEC 13): the C stand-in only when it proves
    itself on this PC, otherwise the Python twin, as its own process over the same lines.

    The C code proves itself when a compiler of this PC builds it within LADDER_BUILD_WAIT_S, it prints
    its port within LADDER_START_WAIT_S, and it gives every stored reply of the sessions in STREAMS_DIR
    (the same connection then serves the run: each session starts with `config`, which resets it).
    wire_log: the session.jsonl to write, or None; the proof's lines are not written to it.
    Raises link.LinkError only when the twin does not start either.
    """
    try:
        build = link.build_standin(strict=False, build_wait_s=LADDER_BUILD_WAIT_S)
    except c_build.BuildError as error:
        if len(c_build.find_compilers()) == 0:
            return _twin(wire_log, "this PC has no C compiler", None, None, None)
        return _twin(wire_log, "the C code did not build on this PC", None, None, f"the C code: {error}")
    compiler = build.compiler.name
    try:
        process = link.start_allocator([str(build.output)], link.TCP, build, LADDER_START_WAIT_S)
    except link.LinkError as error:
        because = "the C code built on this PC did not start"
        return _twin(wire_log, because, compiler, build.seconds, f"the C code: {error}")
    try:
        failed = _prove(process.transport)
    except (link.LinkError, link.SessionError, OSError) as error:
        failed = ("the C code built on this PC did not answer the stored sessions", f"the C code: {error}")
    if failed is not None:
        process.close()
        return _twin(wire_log, failed[0], compiler, build.seconds, failed[1])
    if build.cached:
        why = f"the C code, built earlier on this PC with {compiler}, stored answers equal"
    else:
        why = f"the C code, built on this PC with {compiler} in {build.seconds:.1f} s, stored answers equal"
    allocator = MethodMustExist(process.transport, wire_log=wire_log)
    return Opened(allocator, KIND_C, why, compiler, build.seconds, process)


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
    commands = parser.add_subparsers(dest="command", required=True, metavar="demo|run|replay")
    demo = commands.add_parser("demo", help="the example building with a small request list")
    demo.add_argument("--no-browser", action="store_true", help="open no page (there is none yet)")
    demo.add_argument("--out", type=Path, default=_default_out(), help="the output folder")
    one = commands.add_parser("run", help="one run of a config and a requests.csv")
    one.add_argument("--config", type=Path, required=True, help="a class config file")
    one.add_argument("--requests", type=Path, required=True, help="a requests.csv file")
    one.add_argument("--method", default=NEAREST, help="the method to ask the allocator for")
    one.add_argument("--allocator", default=STANDIN, help="standin, twin or tcp://HOST:PORT")
    one.add_argument("--out", type=Path, default=None, help="the output folder")
    one.add_argument("--wire-log", action="store_true", help="also write session.jsonl")
    one.add_argument("--predict", action="store_true", help="ask for the forecast after every answer")
    again = commands.add_parser("replay", help="send a stored session.jsonl and compare every reply")
    again.add_argument("--session", type=Path, required=True, help="a session.jsonl of a run")
    again.add_argument("--allocator", default=STANDIN, help="standin, twin or tcp://HOST:PORT")
    arguments = parser.parse_args(words)
    if arguments.command == "replay":
        return _replay(arguments.session, arguments.allocator)
    if arguments.command == "demo":
        config = contract_io.load_config(EXAMPLE_CONFIG)
        out: Path = arguments.out
        folder = out / DEMO_NAME / NEAREST
        job = Job("demo", DEMO_NAME, dict(DEMO_TITLE), NEAREST, LADDER, False, folder, out)
        _run_and_report(job, config, list(DEMO_REQUESTS), started)
        return 0
    config = contract_io.load_config(arguments.config)
    requests = contract_io.read_requests(arguments.requests, config)
    name = arguments.requests.stem
    folder = arguments.out or _default_out() / name / arguments.method
    job = Job("run", name, {}, arguments.method, arguments.allocator, arguments.wire_log, folder, folder)
    job.predict = arguments.predict
    _run_and_report(job, config, requests, started)
    return 0


def _replay(session: Path, spec: str) -> int:
    """Sends a stored session to an allocator, prints the verdict, and returns the exit code.

    session: the session.jsonl. spec: which allocator (see open_allocator).
    Prints one line when every reply is equal (exit code 0); else that line names the first line that
    differs, and a second line gives the difference, the line sent, the stored reply and the new one
    (exit code 1). Raises link.SessionError for a file that is not a whole wire log, and the errors of
    open_allocator.
    """
    pairs = link.read_session(session)
    opened = open_allocator(spec, None, c_build.COMPILE_TIMEOUT_S)
    try:
        result = link.replay_session(opened.allocator.transport, pairs)
    finally:
        opened.allocator.close()
        if opened.process is not None:
            opened.process.close()
    if result.line is None:
        print(f"Replay of {session.name}: all {result.lines} replies equal ({opened.why})")
        return 0
    print(f"Replay of {session.name}: line {result.line} of {result.lines} differs")
    shown = f"sent {_cut(result.sent)}; stored {_cut(result.stored)}; got {_cut(result.got)}"
    print(f"First difference: {result.difference}; {shown}")
    return 1


def _run_and_report(job: Job, config: SimConfig, requests: list[Request], started: float) -> None:
    """Runs one scenario, saves its files, prints the result table and writes run-info.json.

    job: what to run and where the files go. config, requests: the scenario.
    started: when the command began, monotonic seconds.
    A run that stops still saves its files so far, then the error goes on to main().
    """
    log = job.folder / link.SESSION_FILE if job.wire_log else None
    if job.spec == LADDER:
        opened = demo_allocator(log)
    else:
        opened = open_allocator(job.spec, log, c_build.COMPILE_TIMEOUT_S)
    settings = engine.RunSettings(
        method=job.method, scenario_name=job.name, scenario_title=job.title, ask_predict=job.predict
    )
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
        "ladder": opened.ladder,
        "seconds": time.monotonic() - started,
        "runs": [{"scenario": result.scenario_name, "method": result.method, "folder": relative}],
    }
    info_folder.mkdir(parents=True, exist_ok=True)
    text = json.dumps(info, indent=1, ensure_ascii=False) + "\n"
    (info_folder / RUN_INFO_FILE).write_text(text, encoding="utf-8", newline="\n")


def _twin(
    wire_log: Path | None, because: str, compiler: str | None, build_s: float | None, ladder: str | None
) -> Opened:
    """Starts the Python twin for the demo, when the C code was passed over, and returns it.

    wire_log: the session.jsonl to write, or None. because: why the C code was passed over, plain words.
    compiler, build_s: the compiler that built the C code and its time, or None. ladder: the details.
    Raises link.LinkError when the twin does not start.
    """
    process = link.launch_twin(link.TCP)
    allocator = MethodMustExist(process.transport, wire_log=wire_log)
    why = f"the Python twin, because {because}"
    return Opened(allocator, KIND_TWIN, why, compiler, build_s, process, ladder)


def _prove(transport: link.Transport) -> tuple[str, str] | None:
    """Replays every stored session of STREAMS_DIR, in name order, and returns None when every reply is
    equal, else (why in plain words, the details). transport: open to the C stand-in.
    Raises link.LinkError when it does not answer, link.SessionError for a broken stored file."""
    sessions = sorted(STREAMS_DIR.glob("*.jsonl"))
    if len(sessions) == 0:
        return (
            "the stored answers that check the C code are missing",
            f"the C code: nothing in {STREAMS_DIR}",
        )
    for path in sessions:
        result = link.replay_session(transport, link.read_session(path))
        if result.line is not None:
            where = f"line {result.line} of the stored session {path.stem}"
            detail = f"the C code: line {result.line} of {path.name}: {result.difference}"
            return (f"the C code built on this PC gave a different answer on {where}", detail)
    return None


def _cut(text: str) -> str:
    """Returns a line shortened to SHOWN_CHARS characters, with "..." when it was cut. text: the line."""
    if len(text) <= SHOWN_CHARS:
        return text
    return text[:SHOWN_CHARS] + "..."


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
    return _default_out()


def _default_out() -> Path:
    """Returns the output folder when --out names none: EX3_OUT when it is set, else out/ of the project."""
    named = os.environ.get(OUT_SETTING, "")
    if named != "":
        return Path(named)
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
    if isinstance(error, link.SessionError):
        return "give a session.jsonl that a run wrote with --wire-log, then start again"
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
