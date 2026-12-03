"""The one command line behind every starter file (BUILD_SPEC section 13, milestones M1 to M2b).

    python -m sim demo [--no-browser] [--out DIR]
        runs the demo set of BUILD_SPEC 9 (DEMO_SET, every scenario of scenarios/ named there) with both
        methods and `explain` switched on; writes each run under DIR/<scenario>/<method>/ (recording.json
        with its metrics block) and DIR/run-info.json; prints one short table per scenario, both methods
        side by side. Who answers follows the demo ladder (D30): the C stand-in only when a compiler of
        this PC builds it within 25 s and it proves itself (it prints its port within 5 s and gives every
        stored reply of the sessions in tests/vectors/streams/); otherwise the Python twin, as its own
        process. The console and run-info.json say which one answered and why, in one plain sentence.
        Then, through the same allocator, it compares both methods on the whole comparison set (what
        `compare` does: one line says so first), prints the verdict and writes DIR/comparison.json, so
        the page never shows an empty comparison. Then it builds the race page DIR/demo.html
        (sim/page.py: these runs, DIR/comparison.json, DIR/run-info.json) and opens it in the browser,
        unless --no-browser.
    python -m sim page [--publish] [--out DIR]
        rebuilds DIR/demo.html from the recordings in DIR (in the order of DIR/run-info.json), with
        DIR/comparison.json and DIR/run-info.json; --publish also writes the recorded copy
        docs/demo/index.html (PLAN D29), the page a PC without Python opens.
    python -m sim run --scenario NAME_OR_FILE [--method nearest_elevator|least_added_time]
                      [--allocator standin|twin|tcp://HOST:PORT|serial:PORT] [--out DIR]
                      [--wire-log] [--explain] [--predict]
    python -m sim run --config FILE --requests FILE [the same options]
        one run: a scenario (a name is looked up in scenarios/, else it is a *.scenario.json file), or a
        class config and a requests.csv. The files and run-info.json go into DIR (default
        out/<scenario>/<method>/). --wire-log writes session.jsonl; --explain keeps the allocator's
        explanation of every answer with the passenger; --predict asks for its forecast after every answer.
    python -m sim compare [--quick] [--out DIR]
        the three methods on the comparison set (scenarios/comparison_set.json) through the wire, with the
        allocator the demo ladder picks; prints the table and writes DIR/comparison.json. --quick runs only
        the first seed of each row (for tests).
    python -m sim generate --config FILE --profile P --requests N --seed S --out FILE
                           [--mean-gap-s S] [--entry-share X]
        writes a request list made by sim/generator.py; the mean gap is the comparison set's load rule
        (GENERATE_LOAD requests per elevator per 5 minutes) unless --mean-gap-s names one.
    python -m sim replay --session FILE [--allocator standin|twin|tcp://HOST:PORT|serial:PORT]
        sends the lines of a stored wire log to an allocator and compares every reply with the stored
        one (check P6: an error by its type, floats bit for bit); prints one verdict line, and the first
        difference when there is one. Exit code 0 when every reply is equal, 1 otherwise.

It never shows a traceback: any error prints three plain lines (what failed, what to do, where the
details are) and writes the details to run-log.txt in the output folder (in the default one when that
cannot be written). Exit code 0 on success, 1 on error. `run`, `demo` and `compare` check that their
output folder can be written before anything runs.
The output folder is out/ of the project unless --out names one; the setting EX3_OUT names another
default (the tests set it, so that a test run never overwrites the run-log.txt of a real failure).
The --out of `generate` is a file, so its run-log.txt goes to the default output folder.
"""

import argparse
import errno
import json
import os
import platform
import sys
import time
import traceback
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

from sim import contract_io, engine, generator, link, metrics, page, scenario
from sim.model import Request, SimConfig
from sim.recording import PassengerRecord, Recording
from tools import c_build

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = REPO_ROOT / "out"  # every run writes under this folder unless --out or EX3_OUT says otherwise
OUT_SETTING = "EX3_OUT"  # the environment setting that names another default output folder
RUN_INFO_FILE = "run-info.json"  # which Python and which allocator made the run (BUILD_SPEC section 10)
RUN_LOG_FILE = "run-log.txt"  # the details of a failure, for whoever helps
NO_LOG = "none: no folder could be written"  # the third line of a failure when no run-log.txt was written
WRITE_PROBE = ".ex3-write-check"  # a file made and removed to prove that the output folder can be written
PAGE_FILE = "demo.html"  # the race page that `demo` and `page` write into the output folder
PUBLISHED_PAGE = REPO_ROOT / "docs" / "demo" / "index.html"  # the recorded copy (`page --publish`, D29)
NEAREST = "nearest_elevator"  # the simple method, and the default of `run` (as in M1)
LEAST = "least_added_time"  # the best method (PLAN M2b)
METHODS = (NEAREST, LEAST)  # every method, in the order of the tables: the baseline first
PARKING = "least_added_time_parking"  # least added time, and idle elevators park where calls come from (D61)
RUN_METHODS = (*METHODS, PARKING)  # every method `run` can ask for
COMPARE_METHODS = RUN_METHODS  # the comparison set runs all three; the verdict is about PARKING (D61, D67)
STANDIN = "standin"  # --allocator: build the C stand-in on this PC and start it
TWIN = "twin"  # --allocator: start the Python twin as its own process
LADDER = "ladder"  # the demo's allocator: the C stand-in if it proves itself, else the twin (D30)
KIND_C = "c_standin"  # run-info.json and recording.json: the C stand-in answered
KIND_TWIN = "twin"  # the Python twin answered
KIND_TCP = "tcp"  # an allocator that somebody else started answered
KIND_SERIAL = "serial"  # an allocator on a serial port answered (the board, M4)
STREAMS_DIR = REPO_ROOT / "tests" / "vectors" / "streams"  # the stored sessions that the C stand-in must pass
LADDER_BUILD_WAIT_S = (
    25.0  # the longest the demo waits for one compiler, in seconds (D30: a first picture fast)
)
LADDER_START_WAIT_S = 5.0  # the stand-in must print its port within this many seconds (BUILD_SPEC 13)
SHOWN_CHARS = 160  # how much of a line the first difference of a replay shows
DEMO_SET = (  # the demo set of BUILD_SPEC section 9, in its order; each is a scenario file of scenarios/
    "byhand_4_floors",
    "video_4_floors",
    "check_7_floors",
    "office_morning",
    "office_lunch",
    "office_afternoon",
    "office_mixed",
    "tower_outage",
    "tower_overload",
)
COMPARE_ABOUT_S = 15  # seconds the demo's comparison takes with the C stand-in (12 s on the build PC)
COMPARE_ABOUT_TWIN_S = 30  # the same with the Python twin, which answers more slowly (27 s on the build PC)
GENERATE_LOAD = 10.0  # `generate`: requests per elevator per 5 minutes when no mean gap is named (D50)
TABLE_HEADER = ("request", "elevator", "pickup", "drop-off", "total")  # the columns of the result table
CELL_WIDTH = 10  # characters per column of the result table
DEMO_LABEL_WIDTH = 20  # characters of the row names of a demo table
DEMO_CELL_WIDTH = 18  # characters per method column of a demo table
DEMO_ROWS = (  # the rows of a demo table: (row name, metric of sim/metrics.py, decimals)
    ("  mean total, s", "mean_total_s", 2),
    ("  longest total, s", "max_total_s", 2),
    ("  left behind", "left_behind", 0),
)
NOT_YET = "-"  # a table cell for a time that did not happen
USAGE = (  # the "what to do" of a command line that is not right
    "write it as: python -m sim demo, python -m sim run --scenario NAME --allocator twin,"
    " python -m sim compare, python -m sim generate --config FILE --profile P --requests N --seed S"
    " --out FILE, python -m sim replay --session FILE --allocator twin, or python -m sim page [--publish]"
)

# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


class CommandError(RuntimeError):
    """The command line is not right. The message says what is wrong."""


@dataclass
class Job:
    """One run that a command asks for.

    name: the scenario's name. method: the method to ask for. folder: where the run's files go.
    config, requests: the building and the request list. settings: the engine's settings of the run.
    """

    name: str
    method: str
    folder: Path
    config: SimConfig
    requests: list[Request]
    settings: engine.RunSettings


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

    allocator: the open link. kind: KIND_C, KIND_TWIN, KIND_TCP or KIND_SERIAL. why: one plain sentence
    on where it came from. compiler: the compiler that built the C code, or None. build_s: its compile
    time in seconds, or None. process: the child process that runs it, or None when somebody else runs
    it. ladder: why the demo did not take the C code, with the details (a compiler's message, the first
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
        details = traceback.format_exc()
        log_path = _write_log(_out_folder(words), details)
        if log_path is None:  # --out cannot hold it: the default folder, so the third line names a real file
            log_path = _write_log(_default_out(), details)
        print(f"What failed: {_plain(error)}")
        print(f"What to do: {_advice(error)}")
        print(f"Details: {log_path or NO_LOG}")
        return 1


def find_scenario(text: str) -> Path:
    """Returns the scenario file a command line names: a file that exists, else a name of scenarios/.

    text: a path to a *.scenario.json file, or a name such as "office_morning".
    Raises scenario.ScenarioError, naming the known scenarios, when it is neither.
    """
    path = Path(text)
    if path.is_file():
        return path
    named = scenario.SCENARIOS_DIR / (text + scenario.SCENARIO_SUFFIX)
    if named.is_file():
        return named
    known: list[str] = []
    for found in scenario.scenario_files():
        known.append(found.name.removesuffix(scenario.SCENARIO_SUFFIX))
    raise scenario.ScenarioError(
        f'there is no scenario "{text}": no such file, and scenarios/ has only {", ".join(known)}'
    )


def open_allocator(spec: str, wire_log: Path | None, build_wait_s: float) -> Opened:
    """Opens the allocator named on the command line.

    spec: "standin" (build the C code here and start it), "twin" (start the Python twin),
    "tcp://HOST:PORT" (one that runs already) or "serial:PORT" (one on a serial port, the board).
    wire_log: the session.jsonl to write, or None. build_wait_s: the longest wait for one compiler, s.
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
    if spec.startswith(link.SERIAL_PREFIX):
        port_name = link.parse_serial_address(spec)
        allocator = MethodMustExist(link.SerialTransport(port_name), wire_log=wire_log)
        why = f"the allocator on the serial port {port_name}"
        return Opened(allocator, KIND_SERIAL, why, None, None, None)
    raise CommandError(
        f'the allocator "{spec}" is not known; use standin, twin, tcp://HOST:PORT or serial:PORT'
    )


def demo_allocator(wire_log: Path | None) -> Opened:
    """Opens the demo's allocator by the ladder of D30 (BUILD_SPEC 13): the C stand-in only when it proves
    itself on this PC, otherwise the Python twin, as its own process over the same lines.

    The C code proves itself when a compiler of this PC builds it within LADDER_BUILD_WAIT_S, it prints
    its port within LADDER_START_WAIT_S, and it gives every stored reply of the sessions in STREAMS_DIR
    (the same connection then serves the runs: each session starts with `config`, which resets it).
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
# HELPERS: the command line
# ---------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    """An argument parser that raises CommandError instead of printing and leaving."""

    def error(self, message: str) -> NoReturn:
        """Raises CommandError. message: argparse's words."""
        raise CommandError(f"the command line is not right: {message}")


def _command(words: list[str], started: float) -> int:
    """Reads the command line and runs the command. words: the arguments. started: monotonic seconds."""
    parser = _Parser(prog="python -m sim", description="The smart elevator simulator.")
    commands = parser.add_subparsers(
        dest="command", required=True, metavar="demo|run|compare|generate|replay|page|check"
    )
    demo = commands.add_parser("demo", help="the demo set with both methods")
    demo.add_argument("--no-browser", action="store_true", help="do not open the page")
    demo.add_argument("--out", type=Path, default=_default_out(), help="the output folder")
    one = commands.add_parser("run", help="one run of a scenario, or of a config and a requests.csv")
    one.add_argument("--scenario", default=None, help="a name of scenarios/ or a *.scenario.json file")
    one.add_argument("--config", type=Path, default=None, help="a class config file")
    one.add_argument("--requests", type=Path, default=None, help="a requests.csv file")
    one.add_argument("--method", default=NEAREST, choices=RUN_METHODS, help="the method to ask for")
    one.add_argument("--allocator", default=STANDIN, help="standin, twin, tcp://HOST:PORT or serial:PORT")
    one.add_argument("--out", type=Path, default=None, help="the output folder")
    one.add_argument("--wire-log", action="store_true", help="also write session.jsonl")
    one.add_argument("--explain", action="store_true", help="keep the explanation of every answer")
    one.add_argument("--predict", action="store_true", help="ask for the forecast after every answer")
    table = commands.add_parser("compare", help="the three methods on the comparison set")
    table.add_argument("--quick", action="store_true", help="only the first seed of each row")
    table.add_argument("--out", type=Path, default=_default_out(), help="the output folder")
    make = commands.add_parser("generate", help="write a request list from a traffic profile")
    make.add_argument("--config", type=Path, required=True, help="a class config file")
    make.add_argument("--profile", required=True, help=", ".join(generator.PROFILES))
    make.add_argument("--requests", type=int, required=True, help="how many requests")
    make.add_argument("--seed", type=int, required=True, help="the seed, 0 or more")
    make.add_argument("--out", type=Path, required=True, help="the requests.csv to write")
    make.add_argument("--mean-gap-s", type=float, default=None, help="mean seconds between requests")
    make.add_argument("--entry-share", type=float, default=generator.DEFAULT_ENTRY_SHARE, help="0 to 1")
    again = commands.add_parser("replay", help="send a stored session.jsonl and compare every reply")
    again.add_argument("--session", type=Path, required=True, help="a session.jsonl of a run")
    again.add_argument("--allocator", default=STANDIN, help="standin, twin, tcp://HOST:PORT or serial:PORT")
    remake = commands.add_parser("page", help="rebuild the race page from the output folder")
    remake.add_argument("--publish", action="store_true", help="also write docs/demo/index.html")
    remake.add_argument("--out", type=Path, default=_default_out(), help="the output folder")
    probe = commands.add_parser("check", help="check a building file and a requests.csv against the contract")
    probe.add_argument("config", type=Path, help="a class config file")
    probe.add_argument("--requests", type=Path, default=None, help="a requests.csv file for that building")
    arguments = parser.parse_args(words)
    if arguments.command == "check":
        return _check(arguments.config, arguments.requests)
    if arguments.command == "replay":
        return _replay(arguments.session, arguments.allocator)
    if arguments.command == "demo":
        _demo(arguments.out, started, not arguments.no_browser)
        return 0
    if arguments.command == "page":
        _page(arguments.out, arguments.publish)
        return 0
    if arguments.command == "compare":
        _compare(arguments.out, arguments.quick, started)
        return 0
    if arguments.command == "generate":
        _generate(arguments)
        return 0
    _run(arguments, started)
    return 0


# ---------------------------------------------------------------------------
# HELPERS: the commands
# ---------------------------------------------------------------------------


def _run(arguments: argparse.Namespace, started: float) -> None:
    """Runs `run`: one scenario, or one config with one requests.csv; prints the table, writes the files.

    arguments: the parsed command line. started: when the command began, monotonic seconds.
    Raises CommandError when it names both a scenario and files, or neither.
    """
    method: str = arguments.method
    if arguments.scenario is not None:
        if arguments.config is not None or arguments.requests is not None:
            raise CommandError("give either --scenario, or --config with --requests, not both")
        loaded = scenario.load_scenario(find_scenario(arguments.scenario))
        name = loaded.name
        config = loaded.config
        requests = loaded.requests
        settings = scenario.run_settings(loaded, method)
    else:
        if arguments.config is None or arguments.requests is None:
            raise CommandError("give --scenario NAME, or --config FILE with --requests FILE")
        config = contract_io.load_config(arguments.config)
        requests = contract_io.read_requests(arguments.requests, config)
        name = arguments.requests.stem
        settings = engine.RunSettings(method=method, scenario_name=name)
    settings.ask_explain = arguments.explain
    settings.ask_predict = arguments.predict
    folder: Path = arguments.out or _default_out() / name / method
    _check_out(folder)
    job = Job(name, method, folder, config, requests, settings)
    log = folder / link.SESSION_FILE if arguments.wire_log else None
    opened = _open(arguments.allocator, log)
    try:
        result = _run_one(job, opened)
    finally:
        _close(opened)
    _check_ended(opened)
    _print_table(result, requests, opened, folder)
    _write_run_info("run", folder, opened, [(job, result)], started)


def _demo(out: Path, started: float, browse: bool) -> None:
    """Runs `demo`: every scenario of DEMO_SET with both methods and `explain`, through one allocator of
    the ladder; prints one table per scenario; then compares both methods on the whole comparison set
    through the same allocator (as `compare` does) and prints its verdict; writes the files,
    comparison.json and run-info.json, then the race page.

    out: the output folder. started: when the command began, monotonic seconds.
    browse: True opens the page in the browser (a file:// address).
    """
    _check_out(out)
    jobs: list[Job] = []
    for name in DEMO_SET:
        loaded = scenario.load_scenario(scenario.SCENARIOS_DIR / (name + scenario.SCENARIO_SUFFIX))
        for method in METHODS:
            settings = scenario.run_settings(loaded, method)
            settings.ask_explain = True
            jobs.append(Job(name, method, out / name / method, loaded.config, loaded.requests, settings))
    chosen = scenario.load_comparison_set()
    opened = _open(LADDER, None)
    print(f"Allocator: {opened.why}")
    done: list[tuple[Job, Recording]] = []
    try:
        for job in jobs:
            done.append((job, _run_one(job, opened)))
        for index in range(0, len(done), len(METHODS)):  # each scenario's runs follow each other
            for line in _demo_lines(done[index : index + len(METHODS)]):
                print(line)
        about_s = COMPARE_ABOUT_S if opened.kind == KIND_C else COMPARE_ABOUT_TWIN_S
        said = f"Comparing the three methods on the {len(chosen)} scenarios of the comparison set"
        print(f"{said}, about {about_s} s ...", flush=True)  # flushed: the person sees why the demo waits
        table = _compare_on(opened, chosen)
    finally:
        _close(opened)
    _check_ended(opened)
    metrics.write_comparison(out / metrics.COMPARISON_FILE, table)
    print(metrics.comparison_lines(table)[-1])  # the verdict; the page shows the whole table
    print(f"Files: {out} ({time.monotonic() - started:.1f} s)")
    _write_run_info("demo", out, opened, done, started)
    made = _write_page(out, [result for _job, result in done])
    if browse:
        webbrowser.open(made.resolve().as_uri())


def _page(out: Path, publish: bool) -> None:
    """Runs `page`: rebuilds the race page from what the output folder holds; with publish also the
    recorded copy PUBLISHED_PAGE. out: the output folder. publish: True writes the recorded copy too.
    Raises page.PageError when the folder holds no recording.
    """
    recordings = page.recordings_in(out)
    if len(recordings) == 0:
        raise page.PageError(f"{out} holds no recording.json of a run")
    made = _write_page(out, recordings)
    if publish:
        page.publish(made, PUBLISHED_PAGE)
        print(f"Recorded copy: {PUBLISHED_PAGE}")


def _write_page(out: Path, recordings: list[Any]) -> Path:
    """Writes the race page PAGE_FILE into the output folder and returns its path.

    out: the output folder; its comparison.json and run-info.json go into the page when they are there.
    recordings: Recording objects or recording.json contents, in the order of the page's scenario list.
    """
    made = out / PAGE_FILE
    comparison = _json_or_none(out / metrics.COMPARISON_FILE)
    page.make_page(recordings, comparison, _json_or_none(out / RUN_INFO_FILE), made, tour=page.read_tour())
    print(f"Page: {made}")
    return made


def _json_or_none(path: Path) -> Any:
    """Returns the content of a JSON file, or None when there is no such file. path: the file."""
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _compare(out: Path, quick: bool, started: float) -> None:
    """Runs `compare`: the three methods on the comparison set through one allocator of the ladder; prints the
    table and writes comparison.json.

    out: the output folder. quick: True runs only the first seed of each row. started: monotonic seconds.
    """
    _check_out(out)
    chosen = scenario.load_comparison_set()
    if quick:
        first = chosen[0].traffic
        assert first is not None  # every scenario of the comparison set has a traffic block
        chosen = [item for item in chosen if item.traffic is not None and item.traffic.seed == first.seed]
    opened = _open(LADDER, None)
    print(f"Allocator: {opened.why}")
    try:
        table = _compare_on(opened, chosen)
    finally:
        _close(opened)
    _check_ended(opened)
    path = out / metrics.COMPARISON_FILE
    metrics.write_comparison(path, table)
    for line in metrics.comparison_lines(table):
        print(line)
    print(f"Files: {path} ({time.monotonic() - started:.1f} s)")


def _compare_on(opened: Opened, chosen: list[scenario.Scenario]) -> dict[str, Any]:
    """Runs the three methods on every scenario given, through an open allocator, and returns the comparison
    table of sim/metrics.py (the best method: PARKING, D67). Shared by `compare` and `demo`.

    opened: the allocator; it stays open. chosen: the scenarios, in the comparison set's order.
    Raises engine.RunError and link.LinkError when a run stops.
    """
    runs: list[metrics.RunResult] = []
    for loaded in chosen:
        for method in COMPARE_METHODS:
            settings = scenario.run_settings(loaded, method)
            result = engine.run(loaded.config, loaded.requests, settings, opened.allocator)
            runs.append(metrics.result_of(loaded, result))
    return metrics.compare(runs, PARKING)


def _generate(arguments: argparse.Namespace) -> None:
    """Runs `generate`: writes the request list of a traffic profile. arguments: the parsed command line.

    Raises generator.GeneratorError for a bad setting, contract_io.ContractError for a bad config.
    """
    config = contract_io.load_config(arguments.config)
    gap_s = arguments.mean_gap_s
    if gap_s is None:
        gap_s = generator.mean_gap_for_load(GENERATE_LOAD, len(config.building.elevators))
    requests = generator.generate_requests(
        config, arguments.profile, arguments.requests, gap_s, arguments.entry_share, arguments.seed
    )
    out: Path = arguments.out
    if out.is_dir():
        raise IsADirectoryError(errno.EISDIR, "it is a folder; --out of generate names a file", str(out))
    out.parent.mkdir(parents=True, exist_ok=True)
    contract_io.write_requests(out, requests)
    print(
        f"Wrote {len(requests)} requests ({arguments.profile}, seed {arguments.seed}, mean gap {gap_s:g} s)"
    )
    print(f"Files: {out}")


def _check(config_path: Path, requests_path: Path | None) -> int:
    """Checks a building file, and a request list for it, the way every run reads them (D73).

    config_path: the config. requests_path: a requests.csv, or None.
    Prints VALID with what was read (exit code 0), or NOT VALID with the first broken rule (exit code 1).
    A missing file is an error of main, like in every other command.
    """
    try:
        config = contract_io.load_config(config_path)
    except contract_io.ContractError as error:
        print(f"NOT VALID: {config_path.name}: {error}")
        return 1
    building = config.building
    names = ", ".join(e.id for e in building.elevators)
    low = building.floors[0]
    high = building.floors[-1]
    print(f"VALID: {config_path.name}: {building.name}, {len(building.floors)} floors ({low} to {high}), "
          f"{len(building.elevators)} elevators ({names})")
    if requests_path is None:
        return 0
    try:
        requests = contract_io.read_requests(requests_path, config)
    except contract_io.ContractError as error:
        print(f"NOT VALID: {error}")  # the reader's words already name the file and the line
        return 1
    print(f"VALID: {requests_path.name}: {len(requests)} requests, all served by some elevator")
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


# ---------------------------------------------------------------------------
# HELPERS: one run, its files and its tables
# ---------------------------------------------------------------------------


def _open(spec: str, wire_log: Path | None) -> Opened:
    """Opens the allocator of a command. spec: LADDER, or what open_allocator takes. wire_log: or None."""
    if spec == LADDER:
        return demo_allocator(wire_log)
    return open_allocator(spec, wire_log, c_build.COMPILE_TIMEOUT_S)


def _close(opened: Opened) -> None:
    """Closes an allocator and ends its program. opened: the allocator. Never raises for the exit code,
    so that an error of the run itself is the one shown (see _check_ended)."""
    opened.allocator.close()
    if opened.process is not None:
        opened.process.close()


def _check_ended(opened: Opened) -> None:
    """Raises link.LinkError when the allocator's program ended with an exit code other than 0.
    opened: the closed allocator."""
    if opened.process is not None and opened.process.exit_code != 0:
        raise link.LinkError(f"the allocator's program ended with exit code {opened.process.exit_code}")


def _run_one(job: Job, opened: Opened) -> Recording:
    """Runs one job on an open allocator, saves its files, and returns the recording.

    job: what to run and where the files go. opened: the allocator; it stays open.
    A run that stops still saves its files so far, then the error goes on to main().
    """
    try:
        result = engine.run(job.config, job.requests, job.settings, opened.allocator)
    except engine.RunError as error:
        if error.recording is not None:
            _save(error.recording, opened, job.folder)
        raise
    _save(result, opened, job.folder)
    return result


def _save(result: Recording, opened: Opened, folder: Path) -> None:
    """Names the allocator in a recording, adds its metrics block, and writes its files.
    result: the run. opened: the allocator. folder: where the files go."""
    result.allocator_kind = opened.kind
    result.allocator_why = opened.why
    result.metrics = metrics.run_metrics(result)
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


def _demo_lines(runs: list[tuple[Job, Recording]]) -> list[str]:
    """Returns the short table of one demo scenario: its name and title, then one row per number of
    DEMO_ROWS, with one column per method.

    runs: the scenario's runs, one per method, in METHODS order; their metrics blocks are filled.
    """
    first = runs[0][1]
    title = first.scenario_title.get("en", "")
    lines = [f"{first.scenario_name}: {title} ({len(runs[0][0].requests)} requests)"]
    header = "".ljust(DEMO_LABEL_WIDTH)
    for job, _result in runs:
        header += job.method.rjust(DEMO_CELL_WIDTH)
    lines.append(header)
    for label, key, decimals in DEMO_ROWS:
        line = label.ljust(DEMO_LABEL_WIDTH)
        for _job, result in runs:
            value = result.metrics[key]
            cell = NOT_YET
            if value is not None:
                cell = f"{value:.{decimals}f}"
            line += cell.rjust(DEMO_CELL_WIDTH)
        lines.append(line)
    return lines


def _write_run_info(
    command: str, info_folder: Path, opened: Opened, done: list[tuple[Job, Recording]], started: float
) -> None:
    """Writes run-info.json: which Python ran, which allocator answered and why, which runs, how long.

    command: "demo" or "run". info_folder: where the file goes. opened: the allocator.
    done: every finished run with its job, in order; the allocator's own info is the last run's.
    started: when the command began, monotonic seconds.
    """
    runs: list[dict[str, str]] = []
    for job, result in done:
        try:
            relative = job.folder.resolve().relative_to(info_folder.resolve()).as_posix()
        except ValueError:
            relative = str(
                job.folder.resolve()
            )  # the files are not under the info folder: say where they are
        runs.append({"scenario": result.scenario_name, "method": result.method, "folder": relative})
    said: dict[str, Any] = {}
    if len(done) > 0:
        said = done[len(done) - 1][1].allocator_info
    info = {
        "command": command,
        "python": {
            "version": platform.python_version(),
            "implementation": platform.python_implementation(),
            "executable": sys.executable,
        },
        "platform": platform.platform(),
        "allocator": {"kind": opened.kind, "why": opened.why, "info": said},
        "compiler": opened.compiler,
        "build_s": opened.build_s,
        "ladder": opened.ladder,
        "seconds": time.monotonic() - started,
        "runs": runs,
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
    The --out of `generate` names a file, not a folder: its details go to the default folder.
    """
    if len(words) > 0 and words[0] == "generate":
        return _default_out()
    for index, word in enumerate(words):
        if word == "--out" and index + 1 < len(words):
            return Path(words[index + 1])
        if word.startswith("--out="):
            return Path(word[len("--out=") :])
    return _default_out()


def _check_out(folder: Path) -> None:
    """Makes the output folder and proves that it can be written, before anything runs (a compare or a
    demo would otherwise fail only at its end). folder: the output folder.
    Raises OSError (with the folder's name) when it cannot be made or written.
    """
    folder.mkdir(parents=True, exist_ok=True)
    probe = folder / WRITE_PROBE
    probe.write_text("", encoding="utf-8")
    probe.unlink()


def _write_log(folder: Path, details: str) -> Path | None:
    """Writes the details of a failure to run-log.txt in a folder and returns its path, or None when the
    folder cannot hold it. folder: the output folder. details: the traceback."""
    log_path = folder / RUN_LOG_FILE
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(details, encoding="utf-8", newline="\n")
    except OSError:  # a log that cannot be written must not hide the first error
        return None
    return log_path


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
    if isinstance(error, scenario.ScenarioError):
        return (
            "name a scenario of scenarios/ or a *.scenario.json file (scenarios/README.md), then start again"
        )
    if isinstance(error, generator.GeneratorError):
        return "change the setting named above (see scenarios/README.md), then start again"
    if isinstance(error, page.PageError):
        return "run the demo first (python -m sim demo), then start again"
    if isinstance(error, c_build.BuildError):
        return "run Setup once (it installs a C compiler), then start again"
    if isinstance(error, (engine.RunError, link.LinkError)):
        return "check that the allocator runs and answers, then start again; the files so far are kept"
    if isinstance(error, contract_io.ContractError):
        return "fix the file named above (the format is in contract/CONTRACT.md), then start again"
    if isinstance(error, FileNotFoundError):
        return "check the name of the file above (it must exist), then start again"
    if isinstance(error, OSError):
        return (
            "the path above cannot be used: give an --out that names a folder you can write to (a file for "
            "generate), and input files you can read, then start again"
        )
    if isinstance(error, KeyboardInterrupt):
        return "start again when you are ready"
    return "start again; if it fails again, send the details file below"


if __name__ == "__main__":
    sys.exit(main())
