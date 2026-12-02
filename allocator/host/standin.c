/*
 * standin.c: the allocator's PC stand-in: the same C core that runs on the chip, behind TCP or stdio.
 *
 * It only moves bytes: lines come in, every line goes to protocol_handle_line() of the core, and the
 * one reply line goes back (PLAN I1, decision D9). The rules live in allocator/core/.
 *
 * Run: standin --port <number>    TCP on 127.0.0.1 only; port 0 = any free port. It prints
 *                                 "PORT <number>" on the first line, serves ONE client and exits with
 *                                 code 0 when the client closes. Nobody within 30 s: exit code 3.
 *      standin --stdio            lines from standard input, replies on standard output, flushed after
 *                                 each line; exit code 0 at the end of the input.
 * Wrong arguments: a usage line and exit code 2. A broken connection: exit code 1.
 * Build: this file with every .c file of allocator/core/, include folder allocator/core/
 * (on Windows also the library ws2_32). tests/test_standin.py does that and tests the program.
 */

#ifndef _WIN32
#define _POSIX_C_SOURCE 200112L   /* asks the C library for the socket functions under -std=c99 */
#endif

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#include <winsock2.h>
#include <ws2tcpip.h>
typedef SOCKET socket_t;
typedef int socklen_type;
#define CLOSE_SOCKET closesocket
#define BAD_SOCKET INVALID_SOCKET
#else
#include <arpa/inet.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <signal.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <unistd.h>
typedef int socket_t;
typedef socklen_t socklen_type;
#define CLOSE_SOCKET close
#define BAD_SOCKET (-1)
#endif

#include "alloc.h"
#include "line_reader.h"
#include "protocol.h"

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define CHUNK_BYTES 4096        /* how many bytes are read from the socket at once */
#define MAX_PORT 65535          /* the largest TCP port number */
#define NO_PORT (-1)            /* the arguments name no usable port */
#define WAIT_FOR_CLIENT_S 30    /* give up when nobody connects, so a lost stand-in never stays running */

#define EXIT_OK 0               /* the client closed, or the input ended */
#define EXIT_BROKEN 1           /* the connection broke, or the socket could not be opened */
#define EXIT_USAGE 2            /* wrong arguments */
#define EXIT_NOBODY 3           /* nobody connected within WAIT_FOR_CLIENT_S */

static const char USAGE[] = "usage: standin --port <number>   (TCP on 127.0.0.1; 0 = any free port)\n"
                            "       standin --stdio           (lines on standard input and output)\n";

/* The big objects are static: none of them fits a small stack, and the chip keeps them the same way. */
static Allocator allocator;                 /* everything the allocator knows */
static LineReader reader;                   /* collects the bytes of the line that is arriving */
static char reply[PROTOCOL_REPLY_BYTES];    /* the reply to the last whole line; a full predict page fits */

/* ------------------------------------------------------------------------- */
/* HELPERS                                                                   */
/* ------------------------------------------------------------------------- */

/*
 * Takes one byte from the client. When it ends a line, the allocator answers that line.
 * byte: the byte that arrived.
 * Returns the length in bytes of the answer now waiting in `reply`, or 0 when no line ended.
 */
static size_t take_byte(char byte)
{
    if (line_reader_push(&reader, byte) == LINE_NONE)
    {
        return 0;
    }
    return protocol_handle_line(&allocator, reader.buffer, reader.length, reply, sizeof(reply));
}

/*
 * Serves standard input and output until the input ends. A last line without a newline is dropped.
 * Returns EXIT_OK, or EXIT_BROKEN when a reply could not be written.
 */
static int serve_stdio(void)
{
    size_t length;
    int byte;

#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);    /* no translation of line ends, and byte 0x1A does not end the input */
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    byte = getc(stdin);
    while (byte != EOF)
    {
        length = take_byte((char)byte);
        if (length > 0 && (fwrite(reply, 1, length, stdout) != length || fflush(stdout) != 0))
        {
            return EXIT_BROKEN;
        }
        byte = getc(stdin);
    }
    return EXIT_OK;
}

/*
 * Sends all the bytes of a buffer, in as many pieces as the network takes.
 * client: the connected socket. data: the bytes. length: how many bytes.
 * Returns 0 on success, -1 if the connection broke.
 */
static int send_all(socket_t client, const char *data, size_t length)
{
    size_t sent = 0;

    while (sent < length)
    {
        int step = (int)send(client, data + sent, (int)(length - sent), 0);

        if (step <= 0)
        {
            return -1;
        }
        sent += (size_t)step;
    }
    return 0;
}

/*
 * Serves one client until it closes the connection.
 * client: the connected socket.
 * Returns EXIT_OK when the client closed, EXIT_BROKEN if the connection broke.
 */
static int serve_client(socket_t client)
{
    static char chunk[CHUNK_BYTES];     /* static: too big for a small stack */

    for (;;)
    {
        int received = (int)recv(client, chunk, (int)sizeof(chunk), 0);
        int i;

        if (received <= 0)
        {
            return received == 0 ? EXIT_OK : EXIT_BROKEN;
        }
        for (i = 0; i < received; i++)
        {
            size_t length = take_byte(chunk[i]);

            if (length > 0 && send_all(client, reply, length) != 0)
            {
                return EXIT_BROKEN;
            }
        }
    }
}

/*
 * Opens a listening socket on 127.0.0.1 only, so nothing outside this computer can reach it (D9).
 * port: the wanted port, or 0 for any free one. port_out: receives the port actually bound.
 * Returns the listening socket, or BAD_SOCKET on failure.
 */
static socket_t listen_on_this_pc(int port, int *port_out)
{
    struct sockaddr_in address;
    socklen_type address_size = (socklen_type)sizeof(address);
    socket_t listener = socket(AF_INET, SOCK_STREAM, 0);

    if (listener == BAD_SOCKET)
    {
        return BAD_SOCKET;
    }
    memset(&address, 0, sizeof(address));
    address.sin_family = AF_INET;
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    address.sin_port = htons((unsigned short)port);
    if (bind(listener, (struct sockaddr *)&address, address_size) != 0
        || listen(listener, 1) != 0
        || getsockname(listener, (struct sockaddr *)&address, &address_size) != 0)
    {
        CLOSE_SOCKET(listener);
        return BAD_SOCKET;
    }
    *port_out = (int)ntohs(address.sin_port);
    return listener;
}

/*
 * Waits until a client knocks, at most WAIT_FOR_CLIENT_S seconds.
 * listener: the listening socket.
 * Returns 0 when a client is waiting, -1 on timeout or error.
 */
static int wait_for_client(socket_t listener)
{
    static fd_set readable;             /* static: on Windows this set alone is over 500 bytes */
    struct timeval limit;

    FD_ZERO(&readable);
    FD_SET(listener, &readable);
    limit.tv_sec = WAIT_FOR_CLIENT_S;
    limit.tv_usec = 0;
    return select((int)listener + 1, &readable, NULL, NULL, &limit) > 0 ? 0 : -1;
}

/*
 * Serves one TCP client on 127.0.0.1: prints the port, waits for the client, answers its lines.
 * port: the wanted port, or 0 for any free one.
 * Returns the program's exit code: EXIT_OK, EXIT_BROKEN or EXIT_NOBODY.
 */
static int serve_tcp(int port)
{
    int no_delay = 1;                   /* TCP_NODELAY: answer each short line at once (D9) */
    int result = EXIT_BROKEN;
    socket_t listener;
    socket_t client;
#ifdef _WIN32
    static WSADATA winsock_data;        /* static: about 400 bytes, too much for a small stack frame */

    if (WSAStartup(MAKEWORD(2, 2), &winsock_data) != 0)
    {
        fprintf(stderr, "standin: cannot start Windows sockets\n");
        return EXIT_BROKEN;
    }
#endif
    listener = listen_on_this_pc(port, &port);
    if (listener == BAD_SOCKET)
    {
        fprintf(stderr, "standin: cannot listen on 127.0.0.1\n");
        return EXIT_BROKEN;
    }
    printf("PORT %d\n", port);
    fflush(stdout);
    if (wait_for_client(listener) != 0)
    {
        fprintf(stderr, "standin: nobody connected within %d s\n", WAIT_FOR_CLIENT_S);
        CLOSE_SOCKET(listener);
        return EXIT_NOBODY;
    }
    client = accept(listener, NULL, NULL);
    if (client != BAD_SOCKET)
    {
        setsockopt(client, IPPROTO_TCP, TCP_NODELAY, (const char *)&no_delay, (socklen_type)sizeof(no_delay));
        result = serve_client(client);
        CLOSE_SOCKET(client);
    }
    CLOSE_SOCKET(listener);
#ifdef _WIN32
    WSACleanup();
#endif
    return result;
}

/*
 * Reads a port number from an argument.
 * text: the argument, zero-ended.
 * Returns the port, 0 to MAX_PORT, or NO_PORT when the text is not such a number.
 */
static int read_port(const char *text)
{
    char *end = NULL;
    long port = strtol(text, &end, 10);

    if (end == text || *end != '\0' || port < 0 || port > MAX_PORT)
    {
        return NO_PORT;
    }
    return (int)port;
}

/* ------------------------------------------------------------------------- */
/* ENTRY                                                                     */
/* ------------------------------------------------------------------------- */

/*
 * Starts the stand-in in the mode its arguments name (the file's header lists them).
 * argc, argv: the command line. Returns the exit code: EXIT_OK, EXIT_BROKEN, EXIT_USAGE or EXIT_NOBODY.
 */
int main(int argc, char **argv)
{
    int port = NO_PORT;

    alloc_init(&allocator);
    line_reader_init(&reader);
#ifndef _WIN32
    signal(SIGPIPE, SIG_IGN);       /* a reader that hangs up: send() and fwrite() fail, exit code 1, no signal */
#endif
    if (argc == 2 && strcmp(argv[1], "--stdio") == 0)
    {
        return serve_stdio();
    }
    if (argc == 3 && strcmp(argv[1], "--port") == 0)
    {
        port = read_port(argv[2]);
    }
    if (port == NO_PORT)
    {
        fputs(USAGE, stderr);
        return EXIT_USAGE;
    }
    return serve_tcp(port);
}
