/*
 * libc_shim.c: the few C library functions allocator/core needs, for the WebAssembly build.
 *
 * Why: the browser has no C library. Plain byte functions are written here; the two that must round
 * exactly like the PC (reading a number, printing a number with 17 digits) are asked of the page, whose
 * JavaScript reads and prints doubles exactly (decision D59).
 * Not run on its own: tools/build_wasm.sh compiles it together with allocator/core and wasm_entry.c.
 */

#include <stdarg.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define WHOLE_DIGITS_MAX 24     /* digits of the longest long, with its sign, in bytes */

/* ------------------------------------------------------------------------- */
/* IMPORTS FROM THE PAGE                                                     */
/* ------------------------------------------------------------------------- */

/*
 * Reads a decimal number: the page's parseFloat, which rounds correctly.
 * text: the bytes. length: how many. Returns the double.
 */
__attribute__((import_module("env"), import_name("js_read_number")))
double js_read_number(const char *text, size_t length);

/*
 * Prints a double like C's "%.17g". value: the number. out: where. cap: room in bytes.
 * Returns the number of bytes the full text has.
 */
__attribute__((import_module("env"), import_name("js_print_g17")))
int js_print_g17(double value, char *out, size_t cap);

/* ------------------------------------------------------------------------- */
/* PUBLIC                                                                    */
/* ------------------------------------------------------------------------- */

/* Fills bytes. dst: where. value: the byte. count: how many. Returns dst. */
void *memset(void *dst, int value, size_t count)
{
    unsigned char *p = (unsigned char *)dst;
    size_t i;

    for (i = 0; i < count; i++)
    {
        p[i] = (unsigned char)value;
    }
    return dst;
}

/* Copies bytes that do not overlap. dst, src: where to and from. count: how many. Returns dst. */
void *memcpy(void *dst, const void *src, size_t count)
{
    unsigned char *d = (unsigned char *)dst;
    const unsigned char *s = (const unsigned char *)src;
    size_t i;

    for (i = 0; i < count; i++)
    {
        d[i] = s[i];
    }
    return dst;
}

/* Copies bytes that may overlap. dst, src: where to and from. count: how many. Returns dst. */
void *memmove(void *dst, const void *src, size_t count)
{
    unsigned char *d = (unsigned char *)dst;
    const unsigned char *s = (const unsigned char *)src;
    size_t i;

    if (d < s)
    {
        for (i = 0; i < count; i++)
        {
            d[i] = s[i];
        }
        return dst;
    }
    for (i = count; i > 0; i--)
    {
        d[i - 1] = s[i - 1];
    }
    return dst;
}

/* Compares bytes. a, b: the two blocks. count: how many. Returns <0, 0 or >0. */
int memcmp(const void *a, const void *b, size_t count)
{
    const unsigned char *x = (const unsigned char *)a;
    const unsigned char *y = (const unsigned char *)b;
    size_t i;

    for (i = 0; i < count; i++)
    {
        if (x[i] != y[i])
        {
            return (int)x[i] - (int)y[i];
        }
    }
    return 0;
}

/* Returns the length of a zero-ended text. text: the text. */
size_t strlen(const char *text)
{
    size_t n = 0;

    while (text[n] != '\0')
    {
        n++;
    }
    return n;
}

/* Compares two zero-ended texts. a, b: the texts. Returns <0, 0 or >0. */
int strcmp(const char *a, const char *b)
{
    size_t i = 0;

    while (a[i] != '\0' && a[i] == b[i])
    {
        i++;
    }
    return (int)(unsigned char)a[i] - (int)(unsigned char)b[i];
}

/* Compares at most count bytes of two texts. a, b: the texts. count: the most bytes. */
int strncmp(const char *a, const char *b, size_t count)
{
    size_t i;

    for (i = 0; i < count; i++)
    {
        if (a[i] != b[i] || a[i] == '\0')
        {
            return (int)(unsigned char)a[i] - (int)(unsigned char)b[i];
        }
    }
    return 0;
}

/* Returns the first place of a byte in a text, or NULL. text: the text. value: the byte. */
char *strchr(const char *text, int value)
{
    size_t i = 0;

    while (1)
    {
        if (text[i] == (char)value)
        {
            return (char *)&text[i];
        }
        if (text[i] == '\0')
        {
            return NULL;
        }
        i++;
    }
}

/* Returns the first place in a text of any byte of accept, or NULL. text, accept: zero-ended texts. */
char *strpbrk(const char *text, const char *accept)
{
    size_t i;

    for (i = 0; text[i] != '\0'; i++)
    {
        if (strchr(accept, text[i]) != NULL)
        {
            return (char *)&text[i];
        }
    }
    return NULL;
}

/* Reads a number from a zero-ended text through the page. text: the text. end: not set; must be NULL. */
double strtod(const char *text, char **end)
{
    (void)end;
    return js_read_number(text, strlen(text));
}

/*
 * Prints "%ld" or "%.17g" (the only two formats allocator/core uses) into a buffer.
 * out: where. cap: room in bytes, the zero byte included. format: one of the two.
 * Returns the length of the full text, as snprintf does.
 */
int snprintf(char *out, size_t cap, const char *format, ...)
{
    va_list args;
    int count = 0;

    va_start(args, format);
    if (strcmp(format, "%ld") == 0)
    {
        long value = va_arg(args, long);
        char digits[WHOLE_DIGITS_MAX];
        unsigned long rest = (unsigned long)value;
        int n = 0;
        int i;

        if (value < 0)
        {
            rest = 0UL - (unsigned long)value;
        }
        do
        {
            digits[n] = (char)('0' + (int)(rest % 10UL));
            n++;
            rest = rest / 10UL;
        } while (rest > 0UL);
        if (value < 0)
        {
            digits[n] = '-';
            n++;
        }
        for (i = 0; i < n && (size_t)i + 1 < cap; i++)
        {
            out[i] = digits[n - 1 - i];
        }
        count = n;
    }
    else
    {
        double value = va_arg(args, double);
        count = js_print_g17(value, out, cap);
    }
    va_end(args);
    if (cap > 0)
    {
        size_t last = (size_t)count;
        if (last >= cap)
        {
            last = cap - 1;
        }
        out[last] = '\0';
    }
    return count;
}
