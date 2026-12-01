/*
 * line_reader.h: bytes in, whole lines out.
 *
 * The network and the serial port hand over bytes in pieces of any size. The line reader collects
 * them in one fixed buffer until a newline comes, and then holds one whole line for its user.
 * A line that passes the limit is reported once and thrown away up to its newline (rule V8).
 * The PC stand-in uses it now, the firmware later: one LineReader per connection, kept static,
 * because its buffer is too big for a small stack.
 *
 * How to use:
 *     static LineReader reader;
 *     line_reader_init(&reader);
 *     for every byte that arrives:
 *         if (line_reader_push(&reader, byte) != LINE_NONE)
 *             hand reader.buffer and reader.length to protocol_handle_line(), send its reply
 * There is nothing to run; allocator/tests/test_line_reader.c tests it.
 */

#ifndef LINE_READER_H
#define LINE_READER_H

#include <stdbool.h>
#include <stddef.h>

#include "alloc_limits.h"

#ifdef __cplusplus
extern "C" {
#endif

/* What one pushed byte led to. */
typedef enum
{
    LINE_NONE = 0,          /* no whole line yet */
    LINE_READY = 1,         /* buffer holds a whole line of `length` bytes, without its newline */
    LINE_TOO_LONG = 2       /* the line passed the limit; buffer holds its first LIMIT_LINE_BYTES bytes */
} LineEvent;

/* The bytes of the line that is being collected. */
typedef struct
{
    char buffer[LIMIT_LINE_BYTES];      /* the line so far; there is no zero byte at its end */
    size_t length;                      /* how many bytes of it are in the buffer */
    bool given;                         /* true when the buffer was handed out: the next byte starts a new line */
    bool skipping;                      /* true while the rest of a line that was too long is thrown away */
} LineReader;

/*
 * Makes a line reader empty.
 * reader: the reader to set up.
 */
void line_reader_init(LineReader *reader);

/*
 * Takes one more byte.
 * reader: the reader. byte: the byte that arrived.
 * Returns LINE_READY when this byte was the newline that ended a line; LINE_TOO_LONG, once, when the
 * line reached LIMIT_LINE_BYTES bytes with no newline (that length makes protocol_handle_line answer
 * "line too long"); LINE_NONE otherwise. After LINE_READY and LINE_TOO_LONG the buffer stays as it is
 * until the next push.
 */
LineEvent line_reader_push(LineReader *reader, char byte);

#ifdef __cplusplus
}
#endif

#endif /* LINE_READER_H */
