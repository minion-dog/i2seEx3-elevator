"""Runs the twin as its own process, with exactly the two modes of the C stand-in (allocator/host/standin.c).

Run: python -m allocator.twin --port <number>   TCP on 127.0.0.1 only; port 0 = any free port. It prints
                                                "PORT <number>" on the first line, serves ONE client and
                                                exits with code 0 when the client closes. Nobody within
                                                30 s: exit code 3.
     python -m allocator.twin --stdio           lines from standard input, replies on standard output,
                                                flushed after each line; exit code 0 at the end of the
                                                input. A last line without a newline is dropped.
Wrong arguments: a usage line and exit code 2. A broken connection: exit code 1.
LineReader cuts the bytes into lines as allocator/core/line_reader.c does, so that a line split over
several reads comes out whole and a line of 16,384 bytes or more gets one error (rule V8).
Its tests: python -m pytest tests/test_twin.py
"""

import os
import select
import socket
import sys

from allocator.twin.protocol import TwinAllocator
from allocator.twin.state import LIMIT_LINE_BYTES

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

CHUNK_BYTES = 4096  # how many bytes are read at once
MAX_PORT = 65535  # the largest TCP port number
LOCAL_HOST = "127.0.0.1"  # the twin listens only on this PC, so nothing outside can reach it (D9)
WAIT_FOR_CLIENT_S = 30.0  # give up when nobody connects, so a lost twin never stays running
EXIT_OK = 0  # the client closed, or the input ended
EXIT_BROKEN = 1  # the connection broke, or the socket could not be opened
EXIT_USAGE = 2  # wrong arguments
EXIT_NOBODY = 3  # nobody connected within WAIT_FOR_CLIENT_S
USAGE = (
    "usage: python -m allocator.twin --port <number>   (TCP on 127.0.0.1; 0 = any free port)\n"
    "       python -m allocator.twin --stdio           (lines on standard input and output)\n"
)

# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


class LineReader:
    """Bytes in, whole lines out. buffer: the line so far. skipping: True while a long line is thrown away."""

    def __init__(self) -> None:
        """Makes an empty reader."""
        self.buffer: bytes = b""
        self.skipping: bool = False

    def push(self, chunk: bytes) -> list[bytes | None]:
        """Takes the bytes that arrived and returns the lines they ended, in order, without newlines.

        chunk: any number of bytes. A line that reaches LIMIT_LINE_BYTES bytes with no newline gives
        None, once, and the rest of it is thrown away up to its newline (rule V8).
        """
        lines: list[bytes | None] = []
        while chunk != b"":
            end = chunk.find(b"\n")
            piece = chunk if end < 0 else chunk[:end]
            rest = b"" if end < 0 else chunk[end + 1 :]
            if self.skipping:
                self.skipping = end < 0
            elif len(self.buffer) + len(piece) >= LIMIT_LINE_BYTES:
                lines.append(None)
                self.buffer = b""
                self.skipping = end < 0
            elif end < 0:
                self.buffer += piece
            else:
                lines.append(self.buffer + piece)
                self.buffer = b""
            chunk = rest
        return lines


def answer(twin: TwinAllocator, line: bytes | None) -> bytes:
    """Returns the reply line, with its newline, to one line of a LineReader.

    twin: the allocator. line: the line, or None for one that was too long.
    """
    if line is None:
        return twin.handle_bytes(b" " * LIMIT_LINE_BYTES)  # the same "line too long" as any long line
    return twin.handle_bytes(line)


def serve_stdio(twin: TwinAllocator) -> int:
    """Serves standard input and output until the input ends. twin: the allocator.

    Returns EXIT_OK, or EXIT_BROKEN when a reply could not be written.
    """
    reader = LineReader()
    chunk = os.read(sys.stdin.fileno(), CHUNK_BYTES)
    try:
        while chunk != b"":
            for line in reader.push(chunk):
                sys.stdout.buffer.write(answer(twin, line))
                sys.stdout.buffer.flush()
            chunk = os.read(sys.stdin.fileno(), CHUNK_BYTES)
    except OSError:  # BrokenPipeError: nobody reads the replies any more
        return EXIT_BROKEN
    return EXIT_OK


def serve_tcp(twin: TwinAllocator, port: int) -> int:
    """Serves one TCP client on 127.0.0.1: prints the port, waits for the client, answers its lines.

    twin: the allocator. port: the wanted port, or 0 for any free one.
    Returns EXIT_OK, EXIT_BROKEN or EXIT_NOBODY.
    """
    try:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind((LOCAL_HOST, port))
        listener.listen(1)
    except OSError:
        print("twin: cannot listen on 127.0.0.1", file=sys.stderr)
        return EXIT_BROKEN
    with listener:
        print(f"PORT {listener.getsockname()[1]}", flush=True)
        readable, _, _ = select.select([listener], [], [], WAIT_FOR_CLIENT_S)
        if not readable:
            print(f"twin: nobody connected within {WAIT_FOR_CLIENT_S:.0f} s", file=sys.stderr)
            return EXIT_NOBODY
        client, _ = listener.accept()
        with client:
            client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)  # answer each short line at once
            return serve_client(twin, client)


def serve_client(twin: TwinAllocator, client: socket.socket) -> int:
    """Answers the lines of one connected client until it closes. twin: the allocator. client: the socket.

    Returns EXIT_OK when the client closed, EXIT_BROKEN when the connection broke.
    """
    reader = LineReader()
    try:
        chunk = client.recv(CHUNK_BYTES)
        while chunk != b"":
            for line in reader.push(chunk):
                client.sendall(answer(twin, line))
            chunk = client.recv(CHUNK_BYTES)
    except OSError:
        return EXIT_BROKEN
    return EXIT_OK


def main(arguments: list[str]) -> int:
    """Starts the twin in the mode its arguments name. arguments: the command line after the program.

    Returns the exit code: EXIT_OK, EXIT_BROKEN, EXIT_USAGE or EXIT_NOBODY.
    """
    twin = TwinAllocator()
    if arguments == ["--stdio"]:
        return serve_stdio(twin)
    if len(arguments) == 2 and arguments[0] == "--port" and arguments[1].isascii() and arguments[1].isdigit():
        port = int(arguments[1])
        if port <= MAX_PORT:
            return serve_tcp(twin, port)
    sys.stderr.write(USAGE)
    return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
