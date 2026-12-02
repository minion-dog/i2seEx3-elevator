/*
 * test_line_reader.c: unit tests of the line reader (allocator/core/line_reader.c): bytes in, lines out.
 *
 * Run: python -m pytest tests/test_c_core.py -k tc_alc_2
 * Test ids: TC-ALC-201 to TC-ALC-208.
 */

#include <string.h>

#include "ctest.h"
#include "line_reader.h"

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define LOG_LINES 8                     /* how many events one test can record */
#define LOG_BYTES 64                    /* how many bytes of each line are kept for the checks */

/* ------------------------------------------------------------------------- */
/* HELPERS                                                                   */
/* ------------------------------------------------------------------------- */

static LineReader reader;                       /* static: its buffer is too big for the stack */
static char big[LIMIT_LINE_BYTES + LOG_BYTES];  /* room for a line that is too long */
static LineEvent log_event[LOG_LINES];          /* what came out, in order */
static size_t log_length[LOG_LINES];            /* the length the reader reported */
static char log_text[LOG_LINES][LOG_BYTES];     /* the first bytes of that line, zero-ended */
static int log_count;                           /* how many events were recorded */

/* Empties the reader and the record of what came out. */
static void start_over(void)
{
    line_reader_init(&reader);
    memset(log_text, 0, sizeof(log_text));
    log_count = 0;
}

/*
 * Pushes a chunk of bytes into the reader and records every line that comes out.
 * bytes: the chunk. count: how many bytes it holds.
 */
static void feed(const char *bytes, size_t count)
{
    size_t i;

    for (i = 0; i < count; i++)
    {
        LineEvent event = line_reader_push(&reader, bytes[i]);

        if (event != LINE_NONE && log_count < LOG_LINES)
        {
            size_t kept = reader.length < LOG_BYTES - 1 ? reader.length : LOG_BYTES - 1;

            log_event[log_count] = event;
            log_length[log_count] = reader.length;
            memcpy(log_text[log_count], reader.buffer, kept);
            log_count++;
        }
    }
}

/*
 * Pushes a zero-ended text in chunks of one size.
 * text: the bytes. chunk: the size of each piece, 1 or more.
 */
static void feed_in_chunks(const char *text, size_t chunk)
{
    size_t total = strlen(text);
    size_t done = 0;

    while (done < total)
    {
        size_t step = total - done < chunk ? total - done : chunk;

        feed(text + done, step);
        done += step;
    }
}

/* ------------------------------------------------------------------------- */
/* TESTS                                                                     */
/* ------------------------------------------------------------------------- */

/* TC-ALC-201: one line that arrives in one chunk comes out once, without its newline. */
static void test_tc_alc_201_one_line_in_one_chunk(void)
{
    start_over();
    feed("{\"a\":1}\n", 8);
    CHECK_INT(log_count, 1);
    CHECK_INT(log_event[0], LINE_READY);
    CHECK_INT(log_length[0], 7);
    CHECK_TEXT(log_text[0], "{\"a\":1}");
}

/* TC-ALC-202: a line split over three chunks comes out only when its newline arrives. */
static void test_tc_alc_202_a_line_split_over_chunks(void)
{
    start_over();
    feed("{\"a\"", 4);
    CHECK_INT(log_count, 0);
    feed(":1", 2);
    CHECK_INT(log_count, 0);
    feed("}\n", 2);
    CHECK_INT(log_count, 1);
    CHECK_INT(log_length[0], 7);
    CHECK_TEXT(log_text[0], "{\"a\":1}");
}

/* TC-ALC-203: lines glued in one chunk come out one by one, and a half line waits for its rest. */
static void test_tc_alc_203_lines_glued_in_one_chunk(void)
{
    start_over();
    feed("one\ntwo\nthr", 11);
    CHECK_INT(log_count, 2);
    CHECK_TEXT(log_text[0], "one");
    CHECK_TEXT(log_text[1], "two");
    feed("ee\nfour\n", 8);
    CHECK_INT(log_count, 4);
    CHECK_TEXT(log_text[2], "three");
    CHECK_INT(log_length[2], 5);
    CHECK_TEXT(log_text[3], "four");
}

/* TC-ALC-204: the same bytes give the same lines however they are cut into chunks. */
static void test_tc_alc_204_any_chunk_size_gives_the_same_lines(void)
{
    static const char STREAM[] = "{\"type\":\"info\",\"body\":{}}\n\nsecond line\r\nlast\n";
    static const size_t CHUNKS[] = {1, 2, 3, 5, 7, 11, 64};
    size_t i;

    for (i = 0; i < sizeof(CHUNKS) / sizeof(CHUNKS[0]); i++)
    {
        start_over();
        feed_in_chunks(STREAM, CHUNKS[i]);
        CHECK_INT(log_count, 4);
        CHECK_TEXT(log_text[0], "{\"type\":\"info\",\"body\":{}}");
        CHECK_INT(log_length[1], 0);
        CHECK_TEXT(log_text[2], "second line\r");
        CHECK_TEXT(log_text[3], "last");
    }
}

/* TC-ALC-205: an empty line is a line; a carriage return and a zero byte stay in the line as they came. */
static void test_tc_alc_205_empty_lines_and_odd_bytes(void)
{
    start_over();
    feed("\n\n", 2);
    CHECK_INT(log_count, 2);
    CHECK_INT(log_event[0], LINE_READY);
    CHECK_INT(log_length[0], 0);
    CHECK_INT(log_length[1], 0);
    feed("abc\r\n", 5);
    CHECK_INT(log_length[2], 4);
    CHECK_TEXT(log_text[2], "abc\r");
    feed("a\0b\n", 4);
    CHECK_INT(log_count, 4);
    CHECK_INT(log_length[3], 3);
    CHECK(memcmp(log_text[3], "a\0b", 3) == 0);
}

/* TC-ALC-206: the longest line allowed, 16,383 bytes and its newline, comes out whole. */
static void test_tc_alc_206_the_longest_line_allowed(void)
{
    start_over();
    memset(big, 'x', sizeof(big));
    big[LIMIT_LINE_BYTES - 1] = '\n';
    feed(big, LIMIT_LINE_BYTES);
    CHECK_INT(log_count, 1);
    CHECK_INT(log_event[0], LINE_READY);
    CHECK_INT(log_length[0], LIMIT_LINE_BYTES - 1);
    CHECK(reader.buffer[LIMIT_LINE_BYTES - 2] == 'x');
    feed("ok\n", 3);
    CHECK_INT(log_count, 2);
    CHECK_TEXT(log_text[1], "ok");
}

/* TC-ALC-207: one byte more is reported once as too long; the rest is skipped up to its newline (V8). */
static void test_tc_alc_207_a_line_that_is_too_long(void)
{
    start_over();
    memset(big, 'x', sizeof(big));
    feed(big, LIMIT_LINE_BYTES - 1);
    CHECK_INT(log_count, 0);
    feed(big, 1);                               /* byte number 16,384 and still no newline */
    CHECK_INT(log_count, 1);
    CHECK_INT(log_event[0], LINE_TOO_LONG);
    CHECK_INT(log_length[0], LIMIT_LINE_BYTES);
    feed(big, sizeof(big));                     /* the rest of the long line: thrown away, no second report */
    feed("{\"still\":\"the long line\"}", 25);
    CHECK_INT(log_count, 1);
    feed("\n", 1);                              /* its newline ends the skipping and gives no line */
    CHECK_INT(log_count, 1);
    feed("ok\n", 3);
    CHECK_INT(log_count, 2);
    CHECK_INT(log_event[1], LINE_READY);
    CHECK_INT(log_length[1], 2);
    CHECK_TEXT(log_text[1], "ok");
}

/* TC-ALC-208: a long line and the next line in the same chunk: one report, then the next line as usual. */
static void test_tc_alc_208_too_long_then_next_line_in_one_chunk(void)
{
    start_over();
    memset(big, 'y', sizeof(big));
    memcpy(big + LIMIT_LINE_BYTES + 10, "\nnext\n", 6);
    feed(big, LIMIT_LINE_BYTES + 16);
    CHECK_INT(log_count, 2);
    CHECK_INT(log_event[0], LINE_TOO_LONG);
    CHECK_INT(log_event[1], LINE_READY);
    CHECK_TEXT(log_text[1], "next");
}

/* ------------------------------------------------------------------------- */
/* ENTRY                                                                     */
/* ------------------------------------------------------------------------- */

int main(void)
{
    test_tc_alc_201_one_line_in_one_chunk();
    test_tc_alc_202_a_line_split_over_chunks();
    test_tc_alc_203_lines_glued_in_one_chunk();
    test_tc_alc_204_any_chunk_size_gives_the_same_lines();
    test_tc_alc_205_empty_lines_and_odd_bytes();
    test_tc_alc_206_the_longest_line_allowed();
    test_tc_alc_207_a_line_that_is_too_long();
    test_tc_alc_208_too_long_then_next_line_in_one_chunk();
    return ctest_result();
}
