/*
 * echo_server.c: a tiny TCP server that sends every line it gets straight back.
 *
 * Why it exists: milestone M0 must prove that this computer can compile C and talk over local TCP.
 * In M1 this file grows into the allocator's PC stand-in (PLAN, D9).
 *
 * Run: echo_server <port>      (port 0 = pick any free port)
 * It prints "PORT <number>" on the first line, serves ONE client on 127.0.0.1, and exits when the
 * client closes the connection. Lines are text ended by '\n', one answer line per line received.
 */

#ifndef _WIN32
#define _POSIX_C_SOURCE 200112L   /* asks the C library for the socket functions under -std=c99 */
#endif

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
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
#include <sys/select.h>
#include <sys/socket.h>
#include <unistd.h>
typedef int socket_t;
typedef socklen_t socklen_type;
#define CLOSE_SOCKET close
#define BAD_SOCKET (-1)
#endif

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define LINE_CAP_BYTES 16384    /* longest line accepted, the newline included (PLAN D18) */
#define CHUNK_BYTES 4096        /* how many bytes are read from the socket at once */
#define MAX_PORT 65535          /* the largest TCP port number */
#define WAIT_FOR_CLIENT_S 30    /* give up when nobody connects, so a lost server never stays running */

static const char TOO_LONG_REPLY[] = "{\"type\":\"error\",\"body\":{\"message\":\"line too long\"}}\n";

/* ------------------------------------------------------------------------- */
/* HELPERS                                                                   */
/* ------------------------------------------------------------------------- */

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
 * Serves one client: collects bytes into lines and answers each full line.
 * A line longer than LINE_CAP_BYTES gets one error line; the rest of that line is thrown away.
 * client: the connected socket.
 * Returns 0 when the client closed the connection, -1 if the connection broke.
 */
static int serve_client(socket_t client)
{
    static char line[LINE_CAP_BYTES];   /* static: too big for the stack of a small chip */
    static char chunk[CHUNK_BYTES];     /* static for the same reason */
    size_t line_length = 0;
    int skipping = 0;                   /* 1 while the tail of an over-long line is thrown away */

    for (;;)
    {
        int received = (int)recv(client, chunk, (int)sizeof(chunk), 0);
        int i;

        if (received == 0)
        {
            return 0;
        }
        if (received < 0)
        {
            return -1;
        }
        for (i = 0; i < received; i++)
        {
            char c = chunk[i];

            if (skipping)
            {
                if (c == '\n')
                {
                    skipping = 0;
                }
                continue;
            }
            line[line_length] = c;
            line_length++;
            if (c == '\n')
            {
                if (send_all(client, line, line_length) != 0)
                {
                    return -1;
                }
                line_length = 0;
            }
            else if (line_length == LINE_CAP_BYTES)
            {
                /* The buffer is full and no newline came: refuse the line, keep the connection. */
                if (send_all(client, TOO_LONG_REPLY, sizeof(TOO_LONG_REPLY) - 1) != 0)
                {
                    return -1;
                }
                line_length = 0;
                skipping = 1;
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

/* ------------------------------------------------------------------------- */
/* ENTRY                                                                     */
/* ------------------------------------------------------------------------- */

int main(int argc, char **argv)
{
    int no_delay = 1;                   /* TCP_NODELAY: answer each short line at once (D9) */
    int port = 0;
    int result;
    socket_t listener;
    socket_t client;
#ifdef _WIN32
    static WSADATA winsock_data;        /* static: about 400 bytes, too much for a small stack frame */

    if (WSAStartup(MAKEWORD(2, 2), &winsock_data) != 0)
    {
        fprintf(stderr, "echo_server: cannot start Windows sockets\n");
        return 1;
    }
#endif
    if (argc != 2)
    {
        fprintf(stderr, "usage: echo_server <port>   (0 = any free port)\n");
        return 2;
    }
    port = atoi(argv[1]);
    if (port < 0 || port > MAX_PORT)
    {
        fprintf(stderr, "echo_server: the port must be 0 to %d\n", MAX_PORT);
        return 2;
    }
    listener = listen_on_this_pc(port, &port);
    if (listener == BAD_SOCKET)
    {
        fprintf(stderr, "echo_server: cannot listen on 127.0.0.1\n");
        return 1;
    }
    printf("PORT %d\n", port);
    fflush(stdout);

    if (wait_for_client(listener) != 0)
    {
        fprintf(stderr, "echo_server: nobody connected within %d s\n", WAIT_FOR_CLIENT_S);
        CLOSE_SOCKET(listener);
        return 3;
    }
    client = accept(listener, NULL, NULL);
    if (client == BAD_SOCKET)
    {
        CLOSE_SOCKET(listener);
        return 1;
    }
    setsockopt(client, IPPROTO_TCP, TCP_NODELAY, (const char *)&no_delay, (socklen_type)sizeof(no_delay));
    result = serve_client(client);
    CLOSE_SOCKET(client);
    CLOSE_SOCKET(listener);
#ifdef _WIN32
    WSACleanup();
#endif
    return result == 0 ? 0 : 1;
}
