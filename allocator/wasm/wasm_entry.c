/*
 * wasm_entry.c: the allocator as the browser sees it: one allocator, one line in, one reply out.
 *
 * The page writes a message line into the input buffer, calls wasm_handle_line with its length, and
 * reads the reply from the output buffer: the same protocol as the board and the PC stand-in (PLAN I1),
 * so the same C code answers everywhere (decision D59).
 * Not run on its own: tools/build_wasm.sh builds web/live/allocator.wasm from it.
 */

#include "../core/alloc.h"
#include "../core/protocol.h"

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define IN_CAP_BYTES LIMIT_LINE_BYTES     /* the longest message line the allocator takes */
#define OUT_CAP_BYTES LIMIT_REPLY_BYTES   /* the one reply size of the stand-in and the board */

static Allocator allocator;              /* the one allocator of the page */
static char in_buffer[IN_CAP_BYTES];
static char out_buffer[OUT_CAP_BYTES];

/* ------------------------------------------------------------------------- */
/* PUBLIC                                                                    */
/* ------------------------------------------------------------------------- */

/* Resets the allocator to a fresh one. Called once before each run. */
__attribute__((export_name("wasm_reset")))
void wasm_reset(void)
{
    alloc_init(&allocator);
}

/* Returns where the page writes a message line. */
__attribute__((export_name("wasm_in")))
char *wasm_in(void)
{
    return in_buffer;
}

/* Returns the size of the input buffer, in bytes. */
__attribute__((export_name("wasm_in_cap")))
int wasm_in_cap(void)
{
    return IN_CAP_BYTES;
}

/* Returns where the reply is. */
__attribute__((export_name("wasm_out")))
char *wasm_out(void)
{
    return out_buffer;
}

/*
 * Handles the line in the input buffer and returns the reply's length.
 * length: the line's bytes, without the newline.
 */
__attribute__((export_name("wasm_handle_line")))
int wasm_handle_line(int length)
{
    return (int)protocol_handle_line(&allocator, in_buffer, (size_t)length, out_buffer, OUT_CAP_BYTES);
}
