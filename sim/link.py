"""Links the simulator to an allocator: one JSON line out, one JSON line back (PLAN I1 and I5).

A Transport moves whole lines: over TCP, through the pipes of a child process, or straight into a
Python function (for fast tests). WireAllocator turns the engine's calls into the messages of
BUILD_SPEC section 8.3 and reads the replies; it is what sim/engine.py gets as its allocator.
The bodies of the class's own messages come from sim/contract_io.py (decision D4).
launch_standin() builds the allocator's C code for this PC, starts it as its own process and ends it
again on close. A wire log (session.jsonl) can keep every line sent and every reply.

Not run on its own. Its tests: python -m pytest tests/test_link.py
"""

import json
import queue
import re
import socket
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import IO, Any, Protocol

from sim import contract_io
from sim.model import Request, SimConfig, StateReport
from tools import c_build

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "allocator" / "core"  # the allocator's portable C code
STANDIN_SOURCE = REPO_ROOT / "allocator" / "host" / "standin.c"  # its wrapper for the PC
WAIT_FOR_ANSWER_S = 5.0  # the allocator must answer within this many seconds (PLAN I1)
EXIT_WAIT_S = 2.0  # how long a child process gets to end by itself before it is ended, in seconds
SESSION_FILE = "session.jsonl"  # the name of the wire log in a run's folder (BUILD_SPEC section 10)
TCP = "tcp"  # mode of a child allocator: it listens on a local port
STDIO = "stdio"  # mode of a child allocator: lines through its standard input and output
MODES = (TCP, STDIO)
LOCAL_HOST = "127.0.0.1"  # a child allocator listens only on this PC
TCP_ADDRESS = re.compile(r"tcp://([^:/\s]+):([0-9]{1,5})")  # how an allocator's address is written
MAX_PORT = 65535  # the largest TCP port number
CHUNK_BYTES = 4096  # how many bytes are read from a socket at once
MAX_LINE_BYTES = 1 << 20  # a reply longer than this is not a reply: the read gives up
MAX_PREDICT_PAGES = 64  # a forecast with more pages than this never ends: the read gives up
SHOWN_CHARS = 80  # how much of a bad reply an error message shows
SENT = "sent"  # direction of a wire-log row: simulator to allocator
RECEIVED = "received"  # direction of a wire-log row: allocator to simulator
ERROR = "error"  # the reply type that refuses a line

# ---------------------------------------------------------------------------
# PUBLIC: the transports
# ---------------------------------------------------------------------------


class LinkError(RuntimeError):
    """The talk with the allocator failed. The message says in plain words what happened."""


class LinkTimeout(LinkError):
    """The allocator did not answer in time."""


class Transport(Protocol):
    """Whatever moves whole lines to an allocator and back. Every failure raises LinkError."""

    def send_line(self, text: str) -> None:
        """Sends one line. text: the line, without its newline."""

    def read_line(self, timeout_s: float) -> str:
        """Returns the next line, without its newline. timeout_s: the longest wait, in seconds.
        Raises LinkTimeout when no whole line came in that time."""

    def close(self) -> None:
        """Ends the talk; safe to call twice."""


class TcpTransport:
    """Lines over one TCP connection. connection: the socket. received: bytes not handed out yet."""

    def __init__(self, host: str, port: int, connect_wait_s: float = WAIT_FOR_ANSWER_S) -> None:
        """Connects to an allocator.

        host, port: where it listens. connect_wait_s: the longest wait for the connection, in seconds.
        Raises LinkError when nobody answers there.
        """
        try:
            self.connection: socket.socket = socket.create_connection((host, port), timeout=connect_wait_s)
        except OSError as error:
            raise LinkError(f"no allocator answers at {host}:{port} ({error})") from error
        # without this the system holds a short line back for up to 40 ms, to send it with the next one
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.received: bytes = b""

    def send_line(self, text: str) -> None:
        """Sends one line. text: the line, without its newline. Raises LinkError on a broken connection."""
        try:
            self.connection.sendall(text.encode("utf-8") + b"\n")
        except OSError as error:
            raise LinkError(f"the connection to the allocator is closed or broken ({error})") from error

    def read_line(self, timeout_s: float) -> str:
        """Returns the next line, without its newline. timeout_s: the longest wait in all, in seconds.
        Raises LinkTimeout after that time, LinkError when the other side closed or sent no line end."""
        deadline = time.monotonic() + timeout_s
        while b"\n" not in self.received:
            left_s = deadline - time.monotonic()
            if left_s <= 0.0:
                raise LinkTimeout(_no_answer(timeout_s))
            try:
                self.connection.settimeout(left_s)
                chunk = self.connection.recv(CHUNK_BYTES)
            except TimeoutError:
                raise LinkTimeout(_no_answer(timeout_s)) from None
            except OSError as error:
                raise LinkError(f"the connection to the allocator is closed or broken ({error})") from error
            if chunk == b"":
                raise LinkError("the allocator closed the connection")
            self.received += chunk
            if len(self.received) > MAX_LINE_BYTES:
                raise LinkError(f"the allocator sent more than {MAX_LINE_BYTES} bytes without a line end")
        line, _, self.received = self.received.partition(b"\n")
        return _to_text(line)

    def close(self) -> None:
        """Closes the connection; safe to call twice."""
        self.connection.close()


class ProcessTransport:
    """Lines through the standard input and output of a child process. process: the child.
    output: the lines it prints. Whoever started the child also ends it (see AllocatorProcess)."""

    def __init__(self, process: "subprocess.Popen[bytes]") -> None:
        """process: a child that was started with pipes on its standard input and output."""
        if process.stdin is None or process.stdout is None:
            raise LinkError("the allocator's program was started without pipes")
        self.process: subprocess.Popen[bytes] = process
        self.stdin: IO[bytes] = process.stdin
        self.output: _PipeLines = _PipeLines(process.stdout)

    def send_line(self, text: str) -> None:
        """Sends one line. text: the line, without its newline. Raises LinkError when the child is gone."""
        try:
            self.stdin.write(text.encode("utf-8") + b"\n")
            self.stdin.flush()
        except (OSError, ValueError) as error:
            raise LinkError(f"the allocator's program takes no more lines ({error})") from error

    def read_line(self, timeout_s: float) -> str:
        """Returns the next line the child printed. timeout_s: the longest wait, in seconds.
        Raises LinkTimeout after that time, LinkError when the child ended."""
        return self.output.next_line(timeout_s)

    def close(self) -> None:
        """Closes the child's input, which tells it to end; safe to call twice."""
        try:
            self.stdin.close()
        except OSError:
            pass  # the child is gone already and took its end of the pipe with it


class CallableTransport:
    """Lines into a Python function, inside this process: for tests. handler: the function.
    replies: its answers that were not read yet. closed: True after close()."""

    def __init__(self, handler: Callable[[str], str | None]) -> None:
        """handler: gets each line and returns the reply line, or None to stay silent."""
        self.handler: Callable[[str], str | None] = handler
        self.replies: list[str] = []
        self.closed: bool = False

    def send_line(self, text: str) -> None:
        """Gives one line to the function and keeps its reply. Raises LinkError after close()."""
        if self.closed:
            raise LinkError("the link to the allocator is closed")
        reply = self.handler(text)
        if reply is not None:
            self.replies.append(reply)

    def read_line(self, timeout_s: float) -> str:
        """Returns the oldest reply not read yet. timeout_s: only named in the error, seconds.
        Raises LinkTimeout at once when there is none: nothing can still arrive inside one process."""
        if len(self.replies) == 0:
            raise LinkTimeout(_no_answer(timeout_s))
        return self.replies.pop(0)

    def close(self) -> None:
        """Marks the link as closed; safe to call twice."""
        self.closed = True


def parse_tcp_address(text: str) -> tuple[str, int]:
    """Returns (host, port) of an allocator's address. text: "tcp://HOST:PORT".
    Raises LinkError for any other text."""
    found = TCP_ADDRESS.fullmatch(text)
    if found is None or int(found.group(2)) > MAX_PORT:
        raise LinkError(f'an allocator\'s address must look like tcp://HOST:PORT; found "{text}"')
    return found.group(1), int(found.group(2))


# ---------------------------------------------------------------------------
# PUBLIC: the allocator behind a transport
# ---------------------------------------------------------------------------


class WireAllocator:
    """An allocator at the other end of a transport; the engine's Allocator protocol (sim/engine.py).

    transport: how the lines travel. timeout_s: the longest wait for one reply, in seconds.
    refused: the types of our own messages that the allocator answered with an error, in order;
    such an error means "not supported" and the run goes on (PLAN I1).
    log: the open wire log, or None.
    """

    def __init__(
        self, transport: Transport, timeout_s: float = WAIT_FOR_ANSWER_S, wire_log: Path | str | None = None
    ) -> None:
        """transport: an open transport. timeout_s: seconds. wire_log: the file that gets every line
        sent and every reply, one JSON object per line; None keeps no log."""
        self.transport: Transport = transport
        self.timeout_s: float = timeout_s
        self.refused: list[str] = []
        self.log: IO[str] | None = None
        if wire_log is not None:
            Path(wire_log).parent.mkdir(parents=True, exist_ok=True)
            self.log = open(wire_log, "w", encoding="utf-8", newline="\n")

    def configure(self, config: SimConfig) -> None:
        """Sends the building; the allocator forgets everything else. config: the building.
        Raises LinkError when the allocator refuses it or does not answer."""
        self._must("config", contract_io.config_to_body(config), "ack")

    def set_method(self, name: str) -> None:
        """Asks for a method. name: its name. An allocator that refuses is noted in `refused`."""
        self._may("method", {"name": name}, "ack")

    def set_service(self, elevator_id: str, time_s: float, in_service: bool) -> None:
        """Switches one elevator off or on. elevator_id: which. time_s: when, seconds. in_service: on?
        This is our own message; that two of its keys read like the class's is our choice, not its format."""
        body = {"elevator_id": elevator_id, "time_s": time_s, "in_service": in_service}
        self._may("service", body, "ack")

    def report_state(self, state: StateReport) -> None:
        """Sends the state of one elevator. state: the report. Raises LinkError on an error or silence."""
        self._must("state", contract_io.state_to_body(state), "ack")

    def allocate(self, request: Request) -> str:
        """Returns the id of the elevator the allocator gives a request to. request: the request.
        Raises LinkError on an error reply, on silence, and on an answer to another request."""
        body = self._must("request", contract_io.request_to_body(request), "response")
        answered_id, elevator_id = contract_io.body_to_response(body)
        if answered_id != request.request_id:
            raise LinkError(f'it answered request "{answered_id}" when asked about "{request.request_id}"')
        return elevator_id

    def explain(self) -> object | None:
        """Returns the numbers behind the last answer, or None when the allocator cannot explain."""
        return self._may("explain", {}, "explanation")

    def predict(self) -> object | None:
        """Returns the allocator's forecast with the trips of every page, or None when it has none."""
        whole = self._may("predict", {"from": 0}, "prediction")
        if whole is None:
            return None
        trips = list(whole.get("trips", []))
        following = whole.get("next")
        pages = 1
        while following is not None:
            if pages >= MAX_PREDICT_PAGES:
                raise LinkError(f"its forecast has more than {MAX_PREDICT_PAGES} pages")
            page = self._must("predict", {"from": following}, "prediction")
            trips.extend(page.get("trips", []))
            following = page.get("next")
            pages += 1
        whole["trips"] = trips
        whole["next"] = None
        return whole

    def info(self) -> dict[str, Any]:
        """Returns what the allocator says about itself; {} when it does not know the message."""
        return self._may("info", {}, "info") or {}

    def close(self) -> None:
        """Closes the wire log and the transport; safe to call twice."""
        if self.log is not None:
            self.log.close()
            self.log = None
        self.transport.close()

    def _must(self, kind: str, body: dict[str, Any], expected: str) -> dict[str, Any]:
        """Sends a message the run cannot go on without, and returns the body of its reply.

        kind: the message type. body: its body. expected: the reply type that must come.
        Raises LinkError when the reply is an error or of another type.
        """
        reply, answer = self._ask(kind, body)
        if reply == ERROR:
            raise LinkError(f'it answered with an error: "{answer.get("message", "")}"')
        if reply != expected:
            raise LinkError(f'it answered "{kind}" with "{reply}"; expected "{expected}"')
        return answer

    def _may(self, kind: str, body: dict[str, Any], expected: str) -> dict[str, Any] | None:
        """Sends one of our own optional messages; returns the body of its reply, or None on an error.

        kind: the message type. body: its body. expected: the reply type when it is supported.
        Raises LinkError when the reply is neither an error nor of the expected type.
        """
        reply, answer = self._ask(kind, body)
        if reply == ERROR:
            self.refused.append(kind)
            return None
        if reply != expected:
            raise LinkError(f'it answered "{kind}" with "{reply}"; expected "{expected}"')
        return answer

    def _ask(self, kind: str, body: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """Sends one line, waits for one line, and returns (reply type, reply body).

        kind: the message type. body: its body. The line has no spaces and no \\u escapes: the
        allocator's reader refuses a backslash, and Python writes each float so that it reads back equal.
        Raises LinkTimeout after timeout_s of silence, LinkError for a reply of the wrong shape.
        """
        line = json.dumps(
            {"type": kind, "body": body}, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        )
        self._note(SENT, line)
        self.transport.send_line(line)
        reply = self.transport.read_line(self.timeout_s)
        self._note(RECEIVED, reply)
        shown = reply[:SHOWN_CHARS]
        try:
            parsed = contract_io.loads_strict(reply)
        except contract_io.ContractError:
            raise LinkError(f"its reply is not JSON: {shown}") from None
        if not isinstance(parsed, dict) or sorted(parsed) != ["body", "type"]:
            raise LinkError(f'its reply is not an object with exactly "type" and "body": {shown}')
        if not isinstance(parsed["type"], str) or not isinstance(parsed["body"], dict):
            raise LinkError(f'in its reply "type" must be text and "body" an object: {shown}')
        return parsed["type"], parsed["body"]

    def _note(self, direction: str, text: str) -> None:
        """Writes one row of the wire log, at once, so that a run that stops leaves its log.

        direction: SENT or RECEIVED. text: the line as it travelled, without its newline.
        """
        if self.log is not None:
            self.log.write(json.dumps({"direction": direction, "text": text}, ensure_ascii=False) + "\n")
            self.log.flush()


# ---------------------------------------------------------------------------
# PUBLIC: an allocator as a child process
# ---------------------------------------------------------------------------


class AllocatorProcess:
    """One allocator that runs as a child process, and the open transport to it.

    process: the child. transport: how to talk to it. mode: TCP or STDIO.
    build: how the program was built, or None when it was not built here.
    exit_code: the child's exit code after close(); None before.
    Use it in a `with` block, or call close(): no child is left behind.
    """

    def __init__(
        self,
        process: "subprocess.Popen[bytes]",
        transport: Transport,
        mode: str,
        build: c_build.BuildResult | None = None,
    ) -> None:
        """process: the running child. transport: open to it. mode: TCP or STDIO. build: its build."""
        self.process: subprocess.Popen[bytes] = process
        self.transport: Transport = transport
        self.mode: str = mode
        self.build: c_build.BuildResult | None = build
        self.exit_code: int | None = None

    def close(self) -> None:
        """Closes the transport, lets the child end by itself for EXIT_WAIT_S, then ends it. Safe twice."""
        self.transport.close()
        self.exit_code = _end_process(self.process, EXIT_WAIT_S)

    def __enter__(self) -> "AllocatorProcess":
        """Returns itself, for a `with` block."""
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        """Closes at the end of a `with` block, also when the block failed."""
        self.close()


def start_allocator(
    command: list[str],
    mode: str,
    build: c_build.BuildResult | None = None,
    start_wait_s: float = WAIT_FOR_ANSWER_S,
) -> AllocatorProcess:
    """Starts an allocator program as a child process and opens the transport to it.

    command: the program and its first arguments; "--port 0" or "--stdio" is added (the stand-in and
    the twin take the same two). mode: TCP or STDIO. build: kept in the result.
    start_wait_s: in TCP mode, how long the program has to print "PORT <number>", in seconds.
    Raises LinkError when the program cannot be started or does not start right; it is ended then.
    """
    if mode not in MODES:
        raise LinkError(f'the mode of an allocator program must be tcp or stdio; found "{mode}"')
    try:
        if mode == STDIO:
            process = subprocess.Popen([*command, "--stdio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        else:
            process = subprocess.Popen(
                [*command, "--port", "0"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE
            )
    except OSError as error:
        raise LinkError(f"the allocator's program could not be started ({error})") from error
    try:
        if mode == STDIO:
            return AllocatorProcess(process, ProcessTransport(process), mode, build)
        assert process.stdout is not None  # it was started with a pipe
        try:
            words = _PipeLines(process.stdout).next_line(start_wait_s).split()
        except LinkTimeout:
            words = []
        if len(words) != 2 or words[0] != "PORT" or not words[1].isdigit():
            raise LinkError(f"the allocator's program did not say which port it listens on: {words}")
        return AllocatorProcess(process, TcpTransport(LOCAL_HOST, int(words[1])), mode, build)
    except LinkError:
        _end_process(process, 0.0)
        raise


def launch_standin(
    mode: str = TCP, strict: bool = True, build_wait_s: float = c_build.COMPILE_TIMEOUT_S
) -> AllocatorProcess:
    """Builds the allocator's C stand-in for this PC, starts it, and returns it with its transport.

    mode: TCP (it listens on a free local port) or STDIO. strict: True makes every compiler warning an
    error (tests); False is for the demo on an unknown PC. build_wait_s: the longest wait for one
    compiler, in seconds. A program built before is reused.
    Raises c_build.BuildError when no compiler here builds it, LinkError when it does not start.
    """
    sources = [STANDIN_SOURCE, *sorted(CORE_DIR.glob("*.c"))]
    build = c_build.build(
        sources,
        "standin",
        include_dirs=[CORE_DIR],
        libs=c_build.SOCKET_LIBS,
        strict=strict,
        timeout_s=build_wait_s,
    )
    return start_allocator([str(build.output)], mode, build)


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


class _PipeLines:
    """The lines a child process prints, read by a thread, so that a read can have a time limit.

    lines: what was printed and not handed out yet; b"" marks the end of the output.
    The thread owns the pipe: it closes it when the child's output ends.
    """

    def __init__(self, stream: IO[bytes]) -> None:
        """stream: the child's standard output."""
        self.stream: IO[bytes] = stream
        self.lines: queue.Queue[bytes] = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        """Moves every line into the queue until the output ends, then marks the end."""
        try:
            for line in self.stream:
                self.lines.put(line)
            self.stream.close()
        except (OSError, ValueError):
            pass  # the pipe broke: that is the end of the output too
        self.lines.put(b"")

    def next_line(self, timeout_s: float) -> str:
        """Returns the next line, without its newline. timeout_s: the longest wait, in seconds.
        Raises LinkTimeout after that time, LinkError when the child's output has ended."""
        try:
            line = self.lines.get(timeout=timeout_s)
        except queue.Empty:
            raise LinkTimeout(_no_answer(timeout_s)) from None
        if not line.endswith(b"\n"):
            self.lines.put(b"")  # the end stays the end for every later read
            raise LinkError("the allocator's program ended")
        return _to_text(line[:-1])


def _end_process(process: "subprocess.Popen[bytes]", patience_s: float) -> int:
    """Makes sure a child process has ended, and returns its exit code.

    process: the child. patience_s: how long it may take to end by itself, in seconds.
    After that it is asked to end, and after EXIT_WAIT_S more it is killed.
    """
    try:
        return process.wait(timeout=patience_s)
    except subprocess.TimeoutExpired:
        process.terminate()
    try:
        return process.wait(timeout=EXIT_WAIT_S)
    except subprocess.TimeoutExpired:
        process.kill()
    return process.wait()


def _to_text(line: bytes) -> str:
    """Returns a received line as text. line: its bytes, without the newline.
    One carriage return at the end is dropped (a Windows program may add it)."""
    if line.endswith(b"\r"):
        line = line[:-1]
    return line.decode("utf-8", errors="replace")


def _no_answer(timeout_s: float) -> str:
    """Returns the words of a timeout error. timeout_s: how long the wait was, in seconds."""
    return f"no answer within {timeout_s:g} s"
