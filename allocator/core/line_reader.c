/*
 * line_reader.c: bytes in, whole lines out, in one fixed buffer.
 *
 * line_reader.h says how it is used. There is nothing to run here;
 * allocator/tests/test_line_reader.c tests this file.
 */

#include "line_reader.h"

/* ------------------------------------------------------------------------- */
/* PUBLIC                                                                    */
/* ------------------------------------------------------------------------- */

/* Makes a line reader empty (details in line_reader.h). */
void line_reader_init(LineReader *reader)
{
    reader->length = 0;
    reader->given = false;
    reader->skipping = false;
}

/* Takes one byte and tells whether a line is ready (details in line_reader.h). */
LineEvent line_reader_push(LineReader *reader, char byte)
{
    if (reader->given)                      /* the last line was handed out: this byte starts a new one */
    {
        reader->length = 0;
        reader->given = false;
    }
    if (reader->skipping)
    {
        reader->skipping = byte != '\n';    /* the newline of the long line ends the skipping */
        return LINE_NONE;
    }
    if (byte == '\n')
    {
        reader->given = true;
        return LINE_READY;
    }
    reader->buffer[reader->length] = byte;
    reader->length++;
    if (reader->length == LIMIT_LINE_BYTES) /* the limit counts the newline, and none came (V8) */
    {
        reader->given = true;
        reader->skipping = true;
        return LINE_TOO_LONG;
    }
    return LINE_NONE;
}
