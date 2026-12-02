/*
 * protocol.h: one message line in, exactly one reply line out (PLAN I1, BUILD_SPEC 8.1 and 8.3).
 *
 * This is the door between the wire and the allocator: the PC stand-in and the firmware both hand
 * every line they receive to protocol_handle_line() and send back what it wrote.
 *
 * How to use:
 *     static Allocator allocator;
 *     static char reply[LIMIT_REPLY_BYTES];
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
 * Handles one message line and writes exactly one reply line.
 * a: the allocator. line: the bytes of the line without its newline; no zero byte is needed.
 * line_len: how many bytes; LIMIT_LINE_BYTES or more is answered with "line too long" (rule V8).
 * out: receives the reply, ended by a newline, with no zero byte behind it.
 * out_cap: the size of out in bytes; LIMIT_REPLY_BYTES, the one size of the stand-in and the board, holds
 * every reply: the largest first `predict` page (LIMIT_PREDICT_PAGE trips of at most about 160 bytes and
 * 16 elevators of at most about 140 bytes) is about 3.6 KB (TC-ALC-628).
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
