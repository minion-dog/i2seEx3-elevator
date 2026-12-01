"""Tests that the tiny C echo server compiles on this computer and answers over local TCP.

The echo server is the seed of the allocator's PC stand-in (PLAN, M0 and M1).
Run: python -m pytest tests/test_echo_server.py
"""

import socket
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from tools import c_build

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
ECHO_SOURCE = REPO_ROOT / "allocator" / "host" / "echo_server.c"
WAIT_FOR_ANSWER_S = 5.0  # the allocator must answer within this many seconds (PLAN I1)
LINE_CAP_BYTES = 16384  # longest line the server accepts, the newline included (PLAN D18)

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def echo_binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Returns the path of the echo server, compiled once for this test file."""
    out_dir = tmp_path_factory.mktemp("echo_build")
    return c_build.build([ECHO_SOURCE], out_dir / "echo_server").output


@pytest.fixture()
def echo_connection(echo_binary: Path) -> Iterator[socket.socket]:
    """Starts the echo server on a free port and yields a socket connected to it."""
    server = subprocess.Popen([str(echo_binary), "0"], stdout=subprocess.PIPE, text=True)
    try:
        assert server.stdout is not None
        first_line = server.stdout.readline().split()
        assert first_line[:1] == ["PORT"], f"the server did not print its port: {first_line}"
        connection = socket.create_connection(("127.0.0.1", int(first_line[1])), timeout=WAIT_FOR_ANSWER_S)
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            yield connection
        finally:
            connection.close()
        assert server.wait(timeout=WAIT_FOR_ANSWER_S) == 0, "the server did not exit cleanly"
    finally:
        if server.poll() is None:
            server.kill()
        if server.stdout is not None:
            server.stdout.close()


def read_line(connection: socket.socket) -> bytes:
    """Returns one line from the socket, the newline included.

    connection: a connected socket with a timeout.
    """
    data = b""
    while not data.endswith(b"\n"):
        chunk = connection.recv(4096)
        assert chunk != b"", "the server closed the connection before a full line arrived"
        data += chunk
    return data


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


def test_tc_net_1_echo_server_compiles_and_answers_one_line(echo_connection: socket.socket) -> None:
    """TC-NET-1: the C echo server compiles here and sends one JSON line back over 127.0.0.1."""
    line = b'{"type":"ping","body":{}}\n'
    echo_connection.sendall(line)
    assert read_line(echo_connection) == line


def test_tc_net_2_echo_server_answers_lines_in_order(echo_connection: socket.socket) -> None:
    """TC-NET-2: lock-step, three lines in a row come back one by one, in order."""
    for number in range(3):
        line = f'{{"type":"ping","body":{{"n":{number}}}}}\n'.encode()
        echo_connection.sendall(line)
        assert read_line(echo_connection) == line


def test_tc_net_3_echo_server_refuses_a_line_that_is_too_long(echo_connection: socket.socket) -> None:
    """TC-NET-3: a line over the limit gets one error line, and the next line is still answered."""
    echo_connection.sendall(b"x" * (LINE_CAP_BYTES + 100) + b"\n")
    assert read_line(echo_connection) == b'{"type":"error","body":{"message":"line too long"}}\n'
    echo_connection.sendall(b"ok\n")
    assert read_line(echo_connection) == b"ok\n"
