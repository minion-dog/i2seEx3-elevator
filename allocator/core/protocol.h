/*
 * protocol.h: one message line in, exactly one reply line out (PLAN I1, BUILD_SPEC 8.1 and 8.3).
 *
 * This is the door between the wire and the allocator: the PC stand-in and the firmware both hand
 * every line they receive to protocol_handle_line() and send back what it wrote.
 *
 * How to use:
 *     static Allocator allocator;
 *     static char reply[PROTOCOL_REPLY_BYTES];
 *     alloc_init(&allocator);
 *     for every line: length = protocol_handle_line(&allocator, line, line_length, reply, sizeof(reply));
 *                     send `length` bytes of reply
 * There is nothing to run; allocator/tests/test_protocol.c tests it.
 */

#ifndef PROTOCOL_H
#define PROTOCOL_H

#include <stddef.h>

#include "alloc.h"

#ifdef __cplusplus
extern "C" {
#endif

#define PROTOCOL_SHORT_REPLY_BYTES 64   /* a reply buffer of at least this size always gets one whole line */
/*
 * A reply buffer of this size holds every reply, a full `predict` page included: 64 trips of at most
 * about 160 bytes (a 31-byte id, two times of 24 bytes) and 16 elevators of at most about 140 bytes,
 * about 12.6 KB in all. LIMIT_REPLY_BYTES (4,096) holds every other reply but cannot hold the 64 trips
 * that BUILD_SPEC 8.3 puts on one page; the stand-in uses this size (see the M2a report).
 */
#define PROTOCOL_REPLY_BYTES 16384

/*
 * Handles one message line and writes exactly one reply line.
 * a: the allocator. line: the bytes of the line without its newline; no zero byte is needed.
 * line_len: how many bytes; LIMIT_LINE_BYTES or more is answered with "line too long" (rule V8).
 * out: receives the reply, ended by a newline, with no zero byte behind it.
 * out_cap: the size of out in bytes; PROTOCOL_REPLY_BYTES holds every reply, LIMIT_REPLY_BYTES every
 * reply but a `predict` page of more than about 25 trips.
 * Returns the reply's length in bytes, never more than out_cap. A reply that does not fit becomes
 * the short error line "reply too long"; below PROTOCOL_SHORT_REPLY_BYTES even that line is cut off.
 * A line that gets an `error` reply, whole or cut off, has changed nothing in the allocator
 * (BUILD_SPEC 8.3): a message that would change it is refused before the change when its reply could
 * not fit (a `request` needs room for its id and the longest elevator id of the building). A `predict`
 * whose page does not fit puts its counters back; the catch-up it did stays, which no later answer can
 * tell from the catch-up that the next message does anyway.
 */
size_t protocol_handle_line(Allocator *a, const char *line, size_t line_len, char *out, size_t out_cap);

#ifdef __cplusplus
}
#endif

#endif /* PROTOCOL_H */
