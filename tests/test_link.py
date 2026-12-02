"""Tests of the link between the simulator and an allocator (sim/link.py, PLAN I5, BUILD_SPEC 8.1).

Each transport is tried on its own: TCP against a small server inside this file, a child process against
a small Python program, and the in-process callable. WireAllocator is tried against a fake allocator
that is one Python function, so every line it sends can be read. The last tests start the real C
stand-in through launch_standin() and check that no process is left behind.

Run: python -m pytest tests/test_link.py
     EX3_SANITIZE=1 python -m pytest tests/test_link.py
"""

import json
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from sim import contract_io, link
from sim.model import Request, StateReport
from tests import helpers

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

SHORT_WAIT_S = 0.3  # a timeout for the tests that wait for nothing, in seconds
SLACK_S = 3.0  # how much later than its timeout a read may come back on a busy machine, in seconds
SLEEPER = "import time; time.sleep(60)"  # a child program that never answers and never ends by itself
ECHO_CHILD = (  # a child program that answers every line with the same line in capital letters
    "import sys\n"
    "for line in sys.stdin.buffer:\n"
    "    sys.stdout.buffer.write(line.upper())\n"
    "    sys.stdout.buffer.flush()\n"
)
ACK = '{"type":"ack","body":{}}'
HEBREW_NAME = "\u05de\u05d2\u05d3\u05dc"  # a Hebrew word, written as escapes: "tower"
PREDICT_PAGE = 64  # trips in one page of a forecast (BUILD_SPEC section 8.4)

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


class LocalServer:
    """A TCP server on 127.0.0.1 that serves one client with a function of the test.

    port: where it listens. The function gets the connected socket and returns when it is done.
    """

    def __init__(self, serve: Callable[[socket.socket], None]) -> None:
        """Starts to listen on a free port. serve: what to do with the one client."""
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.listener.settimeout(10.0)
        self.port: int = self.listener.getsockname()[1]
        self.serve = serve
        self.done = threading.Event()  # set by the test when the client may be dropped
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self) -> None:
        """Takes one client, serves it, and closes it."""
        try:
            client, _ = self.listener.accept()
        except OSError:
            return
        with client:
            self.serve(client)

    def stop(self) -> None:
        """Lets the serving function end and frees the port."""
        self.done.set()
        self.listener.close()
        self.thread.join(timeout=10.0)


@pytest.fixture()
def server_maker() -> Iterator[Callable[[Callable[[socket.socket], None]], LocalServer]]:
    """Yields a function that starts a LocalServer; every server is stopped after the test."""
    servers: list[LocalServer] = []

    def make(serve: Callable[[socket.socket], None]) -> LocalServer:
        """Starts one server. serve: what it does with its client."""
        server = LocalServer(serve)
        servers.append(server)
        return server

    yield make
    for server in servers:
        server.stop()


def child(program: str) -> "subprocess.Popen[bytes]":
    """Starts a Python child with pipes on its input and output. program: its source text."""
    return subprocess.Popen([sys.executable, "-c", program], stdin=subprocess.PIPE, stdout=subprocess.PIPE)


def end_child(process: "subprocess.Popen[bytes]") -> None:
    """Ends a child for sure and frees its pipes. process: the child."""
    if process.poll() is None:
        process.kill()
    process.wait()
    for pipe in (process.stdin, process.stdout):
        if pipe is not None:
            pipe.close()


class FakeAllocator:
    """An allocator that is one function from a line to a reply; it keeps every line it got.

    lines: the parsed messages, in order. errors: message types that get an `error` reply.
    answer: the elevator every request is given to. pages: the trips of each `predict` page.
    """

    def __init__(self, errors: tuple[str, ...] = (), answer: str = "E1") -> None:
        """errors: the types to refuse. answer: the elevator id of every response."""
        self.lines: list[dict[str, Any]] = []
        self.errors: tuple[str, ...] = errors
        self.answer: str = answer
        self.pages: list[list[dict[str, Any]]] = [[]]

    def handle(self, line: str) -> str:
        """Returns the reply to one line. line: the message, without its newline."""
        message = json.loads(line)
        self.lines.append(message)
        kind = message["type"]
        body: dict[str, Any] = {}
        reply = "ack"
        if kind in self.errors:
            reply = "error"
            body = {"message": f"no {kind} here"}
        elif kind == "request":
            reply = "response"
            body = contract_io.response_to_body(message["body"]["request_id"], self.answer)
        elif kind == "explain":
            reply = "explanation"
            body = {"number": 1, "method": "nearest_elevator", "chosen": self.answer, "candidates": []}
        elif kind == "predict":
            page = message["body"]["from"] // PREDICT_PAGE
            following = None
            if page + 1 < len(self.pages):
                following = (page + 1) * PREDICT_PAGE
            reply = "prediction"
            body = {"time_s": 4.5, "trips": self.pages[page], "next": following}
            if page == 0:
                body["elevators"] = [{"elevator_id": "E1", "status": "idle"}]
        elif kind == "info":
            reply = "info"
            body = {"core": 1, "build": "fake", "method": "nearest_elevator"}
        return json.dumps({"type": reply, "body": body})

    def kinds(self) -> list[str]:
        """Returns the type of every line received, in order."""
        return [message["type"] for message in self.lines]


def always(reply: str | None) -> Callable[[str], str | None]:
    """Returns a function that answers every line with one reply. reply: the line, or None for silence."""

    def answer(line: str) -> str | None:
        """Returns the fixed reply. line: not read."""
        return reply

    return answer


def wired(fake: FakeAllocator, wire_log: Path | None = None) -> link.WireAllocator:
    """Returns a WireAllocator that talks to a fake inside this process. wire_log: the log file, if any."""
    return link.WireAllocator(link.CallableTransport(fake.handle), wire_log=wire_log)


def talk_everything(allocator: link.WireAllocator) -> None:
    """Sends one message of every kind, in the order of a run. allocator: who gets them."""
    allocator.configure(helpers.example_config())
    allocator.set_method("nearest_elevator")
    allocator.set_service("E2", 0.0, False)
    allocator.report_state(StateReport("E1", 3.1, 0, (), 0, 0.0))
    allocator.allocate(Request("R1", 3.1, 0, 7))
    allocator.explain()
    allocator.predict()
    allocator.info()


# ---------------------------------------------------------------------------
# TESTS: the transports
# ---------------------------------------------------------------------------


def test_tc_net_12_callable_transport_answers_in_process() -> None:
    """TC-NET-12: the in-process transport gives each line to a function and hands back its reply."""
    seen: list[str] = []

    def shout(line: str) -> str | None:
        """Answers in capital letters; stays silent on the word "quiet"."""
        seen.append(line)
        if line == "quiet":
            return None
        return line.upper()

    transport = link.CallableTransport(shout)
    transport.send_line("one")
    assert transport.read_line(link.WAIT_FOR_ANSWER_S) == "ONE"
    transport.send_line("quiet")
    started = time.monotonic()
    with pytest.raises(link.LinkTimeout, match="no answer within 5 s"):
        transport.read_line(link.WAIT_FOR_ANSWER_S)  # nothing can still come, so it does not wait
    assert time.monotonic() - started < 1.0
    with pytest.raises(link.LinkTimeout):
        transport.read_line(SHORT_WAIT_S)  # a read with no line sent before it
    transport.close()
    with pytest.raises(link.LinkError, match="closed"):
        transport.send_line("late")
    assert seen == ["one", "quiet"]


def test_tc_net_13_tcp_transport_sends_and_reads_whole_lines(
    server_maker: Callable[[Callable[[socket.socket], None]], LocalServer],
) -> None:
    """TC-NET-13: over TCP a line goes out with its newline, replies come back whole, TCP_NODELAY is on."""
    got: list[bytes] = []

    def serve(client: socket.socket) -> None:
        """Reads two lines; answers the first in three pieces and then two replies glued together."""
        data = b""
        while data.count(b"\n") < 1:
            data += client.recv(4096)
        got.append(data)
        reply = ('{"name":"' + HEBREW_NAME + '"}\n').encode()
        for piece in (reply[:3], reply[3:11], reply[11:]):  # the cuts fall inside a Hebrew letter too
            client.sendall(piece)
            time.sleep(0.05)
        while data.count(b"\n") < 2:
            data += client.recv(4096)
        got.append(data)
        client.sendall(b"second\r\nthird\n")

    server = server_maker(serve)
    transport = link.TcpTransport("127.0.0.1", server.port)
    try:
        assert transport.connection.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY) != 0
        transport.send_line('{"ask":"' + HEBREW_NAME + '"}')
        assert transport.read_line(link.WAIT_FOR_ANSWER_S) == '{"name":"' + HEBREW_NAME + '"}'
        transport.send_line("more")
        assert transport.read_line(link.WAIT_FOR_ANSWER_S) == "second"  # the \r of a Windows peer is dropped
        assert transport.read_line(link.WAIT_FOR_ANSWER_S) == "third"
    finally:
        transport.close()
    assert got[0] == ('{"ask":"' + HEBREW_NAME + '"}\n').encode()
    assert got[1].endswith(b"more\n")
    transport.close()  # closing twice is safe


def test_tc_net_14_tcp_transport_never_waits_for_ever(
    server_maker: Callable[[Callable[[socket.socket], None]], LocalServer],
) -> None:
    """TC-NET-14: a silent peer gives a timeout error in time; a closed or missing peer a clear error."""
    silent = server_maker(lambda client: None if silent.done.wait(30.0) else None)
    transport = link.TcpTransport("127.0.0.1", silent.port)
    transport.send_line("anybody there?")
    started = time.monotonic()
    with pytest.raises(link.LinkTimeout, match="no answer within 0.3 s"):
        transport.read_line(SHORT_WAIT_S)
    waited = time.monotonic() - started
    assert SHORT_WAIT_S - 0.05 <= waited < SHORT_WAIT_S + SLACK_S
    transport.close()

    half = server_maker(lambda client: client.sendall(b"half a line"))  # then the server closes
    transport = link.TcpTransport("127.0.0.1", half.port)
    with pytest.raises(link.LinkError, match="closed the connection") as caught:
        transport.read_line(link.WAIT_FOR_ANSWER_S)
    assert not isinstance(caught.value, link.LinkTimeout)
    transport.close()

    unused = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    unused.bind(("127.0.0.1", 0))
    free_port: int = unused.getsockname()[1]
    unused.close()  # nobody listens there now
    with pytest.raises(link.LinkError, match=f"127.0.0.1:{free_port}"):
        link.TcpTransport("127.0.0.1", free_port)


def test_tc_net_15_process_transport_talks_through_the_pipes() -> None:
    """TC-NET-15: a child process is talked to through its standard input and output, with a time limit."""
    process = child(ECHO_CHILD)
    try:
        transport = link.ProcessTransport(process)
        for word in ("one", "two", HEBREW_NAME):
            transport.send_line(word)
            assert transport.read_line(link.WAIT_FOR_ANSWER_S) == word.upper()
        transport.close()  # closes the child's input, so the child ends by itself
        assert process.wait(timeout=link.WAIT_FOR_ANSWER_S) == 0
        with pytest.raises(link.LinkError, match="ended"):
            transport.read_line(link.WAIT_FOR_ANSWER_S)
    finally:
        end_child(process)

    process = child(SLEEPER)
    try:
        transport = link.ProcessTransport(process)
        transport.send_line("anybody there?")
        started = time.monotonic()
        with pytest.raises(link.LinkTimeout, match="no answer within 0.3 s"):
            transport.read_line(SHORT_WAIT_S)
        assert SHORT_WAIT_S - 0.05 <= time.monotonic() - started < SHORT_WAIT_S + SLACK_S
    finally:
        end_child(process)
    with pytest.raises(link.LinkError):
        for _ in range(100):  # the child is gone: writing to it fails, at once or when the pipe is full
            transport.send_line("x" * 65536)


# ---------------------------------------------------------------------------
# TESTS: WireAllocator
# ---------------------------------------------------------------------------


def test_tc_net_16_wire_allocator_sends_the_messages_of_the_spec() -> None:
    """TC-NET-16: every call becomes one line {"type","body"} of BUILD_SPEC 8.3 and its reply is read."""
    fake = FakeAllocator(answer="E2")
    allocator = wired(fake)
    config = helpers.example_config()
    state = StateReport("E1", 3.1, 0, (7, 12), 2, 160.0)
    allocator.configure(config)
    allocator.set_method("nearest_elevator")
    allocator.set_service("E2", 0.0, False)
    allocator.report_state(state)
    assert allocator.allocate(Request("R1", 6.6000000000000005, 0, 7)) == "E2"
    explanation = allocator.explain()
    assert isinstance(explanation, dict) and explanation["chosen"] == "E2"
    assert allocator.info() == {"core": 1, "build": "fake", "method": "nearest_elevator"}
    assert fake.kinds() == ["config", "method", "service", "state", "request", "explain", "info"]
    for message in fake.lines:
        assert list(message) == ["type", "body"]
    bodies = [message["body"] for message in fake.lines]
    assert bodies[0] == contract_io.config_to_body(config)
    assert bodies[1] == {"name": "nearest_elevator"}
    assert bodies[2] == {"elevator_id": "E2", "time_s": 0.0, "in_service": False}
    assert contract_io.body_to_state(bodies[3]) == state
    assert contract_io.body_to_request(bodies[4]) == Request("R1", 6.6000000000000005, 0, 7)  # not rounded
    assert bodies[5] == {} and bodies[6] == {}
    assert allocator.refused == []


def test_tc_net_17_lines_are_one_line_of_plain_utf8() -> None:
    """TC-NET-17: a line has no newline and no \\u escape: the C reader refuses a backslash in a string."""
    sent: list[str] = []

    def keep(line: str) -> str:
        """Keeps the line and acks it."""
        sent.append(line)
        return ACK

    raw = helpers.example_raw()
    raw["building"]["name"] = HEBREW_NAME
    allocator = link.WireAllocator(link.CallableTransport(keep))
    allocator.configure(contract_io.parse_config(raw))
    assert len(sent) == 1
    assert "\n" not in sent[0] and "\\" not in sent[0]
    assert HEBREW_NAME in sent[0]
    assert sent[0].startswith('{"type":"config","body":{"seed":42,')  # no spaces: short lines for the chip


def test_tc_net_18_an_error_to_config_state_or_request_stops() -> None:
    """TC-NET-18: an `error` reply to config, state or request raises, with the allocator's own words."""
    state = StateReport("E1", 3.1, 0, (), 0, 0.0)
    request = Request("R1", 3.1, 0, 7)
    calls: list[tuple[str, Callable[[link.WireAllocator], object]]] = [
        ("config", lambda allocator: allocator.configure(helpers.example_config())),
        ("state", lambda allocator: allocator.report_state(state)),
        ("request", lambda allocator: allocator.allocate(request)),
    ]
    for kind, call in calls:
        allocator = wired(FakeAllocator(errors=(kind,)))
        with pytest.raises(link.LinkError, match=f"no {kind} here"):
            call(allocator)


def test_tc_net_19_a_reply_that_is_not_the_expected_one_stops() -> None:
    """TC-NET-19: not JSON, a wrong shape, a wrong type, another request's answer, or silence: each raises."""
    request = Request("R1", 3.1, 0, 7)
    other = json.dumps({"type": "response", "body": contract_io.response_to_body("R2", "E1")})
    extra = json.dumps({"type": "response", "body": {"request_id": "R1", "elevator_id": "E1", "why": "x"}})
    bad_replies = {
        "not json": "not JSON",
        '["ack"]': "type",
        '{"type":"ack"}': "body",
        '{"type":"ack","body":{},"more":1}': "type",
        '{"type":7,"body":{}}': "type",
        ACK: 'expected "response"',
        other: '"R2"',
        extra: "why",
    }
    for reply, words in bad_replies.items():
        allocator = link.WireAllocator(link.CallableTransport(always(reply)))
        with pytest.raises((link.LinkError, contract_io.ContractError), match=words):
            allocator.allocate(request)
    silent = link.WireAllocator(link.CallableTransport(always(None)), timeout_s=SHORT_WAIT_S)
    with pytest.raises(link.LinkTimeout, match="no answer within 0.3 s"):
        silent.allocate(request)
    with pytest.raises(link.LinkTimeout):
        silent.info()  # silence is trouble also on one of our own messages: it is not "not supported"
    confused = link.WireAllocator(link.CallableTransport(always(ACK)))
    with pytest.raises(link.LinkError, match='expected "info"'):
        confused.info()


def test_tc_net_20_an_error_to_one_of_our_own_messages_means_not_supported() -> None:
    """TC-NET-20: method, service, explain, predict, info answered with `error`: no failure, no answer."""
    ours = ("method", "service", "explain", "predict", "info")
    fake = FakeAllocator(errors=ours)
    allocator = wired(fake)
    allocator.configure(helpers.example_config())
    allocator.set_method("least_added_time")
    allocator.set_service("E2", 0.0, False)
    assert allocator.explain() is None
    assert allocator.predict() is None
    assert allocator.info() == {}
    assert allocator.allocate(Request("R1", 3.1, 0, 7)) == "E1"  # the talk goes on after them
    assert allocator.refused == list(ours)
    assert fake.kinds() == ["config", *ours, "request"]


def test_tc_net_21_predict_reads_every_page() -> None:
    """TC-NET-21: predict asks page after page until `next` is null and returns all trips in one answer."""
    fake = FakeAllocator()
    first = [{"number": number, "elevator_id": "E1"} for number in range(1, PREDICT_PAGE + 1)]
    second = [{"number": PREDICT_PAGE + 1, "elevator_id": "E2"}]
    fake.pages = [first, second]
    allocator = wired(fake)
    forecast = allocator.predict()
    assert isinstance(forecast, dict)
    assert forecast["trips"] == first + second
    assert forecast["time_s"] == 4.5
    assert forecast["elevators"] == [{"elevator_id": "E1", "status": "idle"}]
    assert [message["body"] for message in fake.lines] == [{"from": 0}, {"from": PREDICT_PAGE}]

    one_more = '{"type":"prediction","body":{"time_s":0,"trips":[],"next":64}}'
    endless = link.WireAllocator(link.CallableTransport(always(one_more)))
    with pytest.raises(link.LinkError, match="pages"):
        endless.predict()  # an allocator that never ends its pages is stopped


def test_tc_net_22_wire_log_keeps_every_line_and_every_reply(tmp_path: Path) -> None:
    """TC-NET-22: session.jsonl has one JSON object per line: the direction and the exact text."""
    log_path = tmp_path / "deep" / "folder" / link.SESSION_FILE
    fake = FakeAllocator(errors=("explain",))
    exchanged: list[tuple[str, str]] = []

    def spy(line: str) -> str:
        """Keeps what went over the wire, in both directions."""
        reply = fake.handle(line)
        exchanged.append((line, reply))
        return reply

    allocator = link.WireAllocator(link.CallableTransport(spy), wire_log=log_path)
    talk_everything(allocator)
    allocator.close()
    rows = [json.loads(row) for row in log_path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 2 * len(exchanged) == 16
    for index, (line, reply) in enumerate(exchanged):
        assert rows[2 * index] == {"direction": "sent", "text": line}
        assert rows[2 * index + 1] == {"direction": "received", "text": reply}
    assert log_path.read_bytes().endswith(b"\n") and b"\r" not in log_path.read_bytes()
    allocator.close()  # closing twice is safe

    silent_log = tmp_path / "silent.jsonl"
    silent = link.WireAllocator(
        link.CallableTransport(always(None)), timeout_s=SHORT_WAIT_S, wire_log=silent_log
    )
    with pytest.raises(link.LinkTimeout):
        silent.info()
    rows = [json.loads(row) for row in silent_log.read_text(encoding="utf-8").splitlines()]
    assert rows == [{"direction": "sent", "text": '{"type":"info","body":{}}'}]  # on disk before close
    silent.close()


def test_tc_net_23_closing_the_allocator_closes_its_transport() -> None:
    """TC-NET-23: WireAllocator.close() closes the transport; a call after it fails in plain words."""
    allocator = wired(FakeAllocator())
    allocator.close()
    with pytest.raises(link.LinkError, match="closed"):
        allocator.info()


def test_tc_net_24_tcp_address_is_read_from_its_text() -> None:
    """TC-NET-24: "tcp://HOST:PORT" gives the host and the port; anything else is refused in plain words."""
    assert link.parse_tcp_address("tcp://127.0.0.1:5000") == ("127.0.0.1", 5000)
    assert link.parse_tcp_address("tcp://elevator.local:80") == ("elevator.local", 80)
    for text in ("127.0.0.1:5000", "tcp://127.0.0.1", "tcp://:5000", "tcp://host:port", "tcp://host:70000"):
        with pytest.raises(link.LinkError, match="tcp://HOST:PORT"):
            link.parse_tcp_address(text)


# ---------------------------------------------------------------------------
# TESTS: the stand-in as a process
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", link.MODES)
def test_tc_net_25_launch_standin_builds_starts_and_stops(mode: str) -> None:
    """TC-NET-25: launch_standin builds the C stand-in, talks to it in both modes, and ends it on close."""
    standin = link.launch_standin(mode)
    try:
        assert standin.mode == mode
        assert standin.build is not None
        assert standin.build.output.exists() and standin.build.compiler.name != ""
        assert standin.process.poll() is None
        allocator = link.WireAllocator(standin.transport)
        allocator.configure(helpers.example_config())
        allocator.set_method("nearest_elevator")
        allocator.report_state(StateReport("E1", 3.1, 0, (), 0, 0.0))
        allocator.report_state(StateReport("E2", 3.1, 10, (), 0, 0.0))
        assert allocator.allocate(Request("R1", 3.1, 0, 7)) == "E1"
        assert allocator.info()["build"] == "pc"
        assert allocator.refused == []
    finally:
        standin.close()
    assert standin.process.poll() is not None
    assert standin.exit_code == 0  # it ended by itself when our side closed: nothing had to be killed
    standin.close()  # closing twice is safe


def test_tc_net_26_no_process_is_left_behind() -> None:
    """TC-NET-26: a block that fails, a program that will not end, a program that never starts: all end."""
    with pytest.raises(RuntimeError, match="the test failed here"):
        with link.launch_standin("tcp") as standin:
            assert standin.process.poll() is None
            raise RuntimeError("the test failed here")
    assert standin.process.poll() is not None

    process = child(SLEEPER)  # it ignores the end of its input, so it must be ended from outside
    stubborn = link.AllocatorProcess(process, link.ProcessTransport(process), "stdio")
    started = time.monotonic()
    stubborn.close()
    assert process.poll() is not None
    assert stubborn.exit_code != 0
    assert time.monotonic() - started < link.EXIT_WAIT_S + SLACK_S


def test_tc_net_27_a_program_that_does_not_start_right_is_ended(monkeypatch: pytest.MonkeyPatch) -> None:
    """TC-NET-27: no PORT line, a wrong first line, a missing program: a clear error, and no process left."""
    started: list[subprocess.Popen[bytes]] = []
    real_popen = subprocess.Popen

    def spy_popen(*arguments: Any, **options: Any) -> "subprocess.Popen[bytes]":
        """Starts the process as asked and remembers it."""
        process: subprocess.Popen[bytes] = real_popen(*arguments, **options)
        started.append(process)
        return process

    monkeypatch.setattr(subprocess, "Popen", spy_popen)  # the module sim/link.py uses too
    with pytest.raises(link.LinkError, match="did not say which port"):
        link.start_allocator([sys.executable, "-c", SLEEPER], "tcp", start_wait_s=SHORT_WAIT_S)
    chatty = "print('HELLO', flush=True); " + SLEEPER
    with pytest.raises(link.LinkError, match="did not say which port"):
        link.start_allocator([sys.executable, "-c", chatty], "tcp")
    with pytest.raises(link.LinkError, match="ended"):
        link.start_allocator([sys.executable, "-c", "pass"], "tcp")
    assert len(started) == 3
    for process in started:
        assert process.poll() is not None
    with pytest.raises(link.LinkError, match="could not be started"):
        link.start_allocator([str(Path("no") / "such" / "program")], "stdio")
    with pytest.raises(link.LinkError, match="tcp or stdio"):
        link.start_allocator([sys.executable, "-c", "pass"], "serial")
    assert len(started) == 3
