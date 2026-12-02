/*
 * json_reader.c: the strict JSON reader for exactly our messages (decision D32).
 *
 * json_reader.h says what each function does and how the reader is used.
 * There is nothing to run here; allocator/tests/test_json_reader.c tests this file.
 */

#include <stdlib.h>
#include <string.h>

#include "alloc_limits.h"
#include "json_reader.h"

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define FIRST_PLAIN_BYTE 0x20           /* bytes below this are control bytes: never inside a string (V7) */
#define FIRST_HIGH_BYTE 0x80            /* bytes from here on belong to a UTF-8 sequence of 2 to 4 bytes */
#define CONTINUATION_LOW 0x80           /* the range of a UTF-8 continuation byte */
#define CONTINUATION_HIGH 0xBF
#define SHORT_ESCAPE_BYTES 2            /* a backslash and one byte, for example \n */
#define HEX_DIGITS 4                    /* a \u escape has four hex digits after its two bytes */
#define LINE_END '\0'                   /* what a look at the line gives when no byte is left */

/* The bytes that may follow a backslash, besides u (RFC 8259, section 7). */
static const char SHORT_ESCAPES[] = "\"\\/bfnrt";
static const char HEX_DIGIT_BYTES[] = "0123456789abcdefABCDEF";     /* what may follow \u; no locale is asked */

/* One form of a UTF-8 sequence: which lead bytes start it, and the range its second byte must lie in. */
typedef struct
{
    unsigned char lead_low;             /* the lead bytes of this form, both included */
    unsigned char lead_high;
    unsigned char second_low;           /* the second byte; narrower than a continuation for some leads */
    unsigned char second_high;
    size_t length;                      /* bytes in the whole sequence */
} Utf8Form;

/* Every well-formed UTF-8 sequence of 2 to 4 bytes (the Unicode standard, table 3-7). */
static const Utf8Form UTF8_FORMS[] = {
    {0xC2, 0xDF, 0x80, 0xBF, 2},        /* C0 and C1 would be overlong forms of plain bytes */
    {0xE0, 0xE0, 0xA0, 0xBF, 3},        /* below A0: an overlong form */
    {0xE1, 0xEC, 0x80, 0xBF, 3},
    {0xED, 0xED, 0x80, 0x9F, 3},        /* above 9F: a surrogate, U+D800 to U+DFFF */
    {0xEE, 0xEF, 0x80, 0xBF, 3},
    {0xF0, 0xF0, 0x90, 0xBF, 4},        /* below 90: an overlong form */
    {0xF1, 0xF3, 0x80, 0xBF, 4},
    {0xF4, 0xF4, 0x80, 0x8F, 4}};       /* above 8F: beyond U+10FFFF */

#define UTF8_FORM_COUNT (sizeof(UTF8_FORMS) / sizeof(UTF8_FORMS[0]))   /* how many forms the table holds */

/* ------------------------------------------------------------------------- */
/* HELPERS                                                                   */
/* ------------------------------------------------------------------------- */

/*
 * Returns the byte at one place of the line.
 * r: the reader. index: the place, counted in bytes from the start of the line.
 * Returns LINE_END when the place is past the end, so nothing behind the line is ever read.
 */
static char byte_at(const JsonReader *r, size_t index)
{
    return index < r->length ? r->text[index] : LINE_END;
}

/*
 * Moves the reader over white space: space, tab, carriage return and line feed, as JSON defines it.
 * r: the reader.
 */
static void skip_white_space(JsonReader *r)
{
    char byte = byte_at(r, r->pos);

    while (byte == ' ' || byte == '\t' || byte == '\r' || byte == '\n')
    {
        r->pos++;
        byte = byte_at(r, r->pos);
    }
}

/*
 * Takes one given byte if it is the next one after white space.
 * r: the reader. byte: the byte that is wanted, never LINE_END.
 * Returns true when it was taken.
 */
static bool take(JsonReader *r, char byte)
{
    if (json_peek(r) != byte)
    {
        return false;
    }
    r->pos++;
    return true;
}

/*
 * Takes one exact word if it is next after white space.
 * r: the reader. word: zero-ended, for example "true".
 * Returns true when it was taken.
 */
static bool take_word(JsonReader *r, const char *word)
{
    size_t length = strlen(word);

    if (json_peek(r) == LINE_END || r->length - r->pos < length || memcmp(r->text + r->pos, word, length) != 0)
    {
        return false;
    }
    r->pos += length;
    return true;
}

/*
 * Counts the digits that stand in a row at one place of the line.
 * r: the reader. from: the place of the first byte to look at.
 * Returns how many digits there are, 0 or more.
 */
static size_t count_digits(const JsonReader *r, size_t from)
{
    size_t index = from;

    while (byte_at(r, index) >= '0' && byte_at(r, index) <= '9')
    {
        index++;
    }
    return index - from;
}

/*
 * Measures the JSON number at the reader's place: a minus sign or none, digits with no leading zero,
 * then a point with digits or none, then e or E with a sign or none and digits, or none.
 * r: the reader. whole: receives true when the number has no fraction and no exponent.
 * Returns the number's length in bytes, or 0 when no JSON number stands there.
 */
static size_t number_length(const JsonReader *r, bool *whole)
{
    size_t index = r->pos;
    size_t digits;
    bool good;                              /* stays true while every part has the digits it needs */

    *whole = true;
    if (byte_at(r, index) == '-')
    {
        index++;
    }
    digits = count_digits(r, index);
    good = digits == 1 || (digits > 1 && byte_at(r, index) != '0');
    index += digits;
    if (byte_at(r, index) == '.')
    {
        digits = count_digits(r, index + 1);
        good = good && digits > 0;
        index += 1 + digits;
        *whole = false;
    }
    if (byte_at(r, index) == 'e' || byte_at(r, index) == 'E')
    {
        index++;
        if (byte_at(r, index) == '+' || byte_at(r, index) == '-')
        {
            index++;
        }
        digits = count_digits(r, index);
        good = good && digits > 0;
        index += digits;
        *whole = false;
    }
    return good ? index - r->pos : 0;
}

/*
 * Measures the UTF-8 sequence that starts at one place of the line.
 * r: the reader. index: the place of the sequence's lead byte, FIRST_HIGH_BYTE or more.
 * Returns its length, 2 to 4 bytes, or 0 when the bytes there are not UTF-8: a stray continuation
 * byte, an overlong form, a surrogate, a value beyond U+10FFFF, or a sequence that is cut short.
 */
static size_t utf8_length(const JsonReader *r, size_t index)
{
    unsigned char lead = (unsigned char)byte_at(r, index);
    unsigned char byte;
    size_t form;
    size_t k;

    for (form = 0; form < UTF8_FORM_COUNT; form++)
    {
        const Utf8Form *f = &UTF8_FORMS[form];

        if (lead < f->lead_low || lead > f->lead_high)
        {
            continue;
        }
        byte = (unsigned char)byte_at(r, index + 1);
        if (byte < f->second_low || byte > f->second_high)
        {
            return 0;
        }
        for (k = 2; k < f->length; k++)    /* from the third byte on: plain continuation bytes */
        {
            byte = (unsigned char)byte_at(r, index + k);
            if (byte < CONTINUATION_LOW || byte > CONTINUATION_HIGH)
            {
                return 0;
            }
        }
        return f->length;
    }
    return 0;
}

/*
 * Measures the escape that starts with a backslash at one place of the line.
 * r: the reader. index: the place of the backslash.
 * Returns its length: 2 for a short escape such as \n, 6 for \u and four hex digits; 0 for anything else.
 */
static size_t escape_length(const JsonReader *r, size_t index)
{
    char kind = byte_at(r, index + 1);
    size_t k;

    if (kind != LINE_END && strchr(SHORT_ESCAPES, kind) != NULL)    /* strchr also finds the zero byte */
    {
        return SHORT_ESCAPE_BYTES;
    }
    if (kind != 'u')
    {
        return 0;
    }
    for (k = SHORT_ESCAPE_BYTES; k < SHORT_ESCAPE_BYTES + HEX_DIGITS; k++)
    {
        char digit = byte_at(r, index + k);

        if (digit == LINE_END || strchr(HEX_DIGIT_BYTES, digit) == NULL)
        {
            return 0;
        }
    }
    return SHORT_ESCAPE_BYTES + HEX_DIGITS;
}

/*
 * Measures the next piece of a string at the reader's place: one plain byte, one UTF-8 sequence, or,
 * when allowed, one escape.
 * r: the reader, inside a string. escapes: true when the string's text is dropped, so escapes are allowed.
 * Returns the piece's length in bytes; 0 after a problem, which is recorded.
 */
static size_t string_piece(JsonReader *r, bool escapes)
{
    unsigned char byte = (unsigned char)byte_at(r, r->pos);
    size_t length = 1;
    const char *problem = NULL;

    if (r->pos >= r->length)
    {
        problem = JSON_ERR_SYNTAX;              /* the closing quote never came */
    }
    else if (byte < FIRST_PLAIN_BYTE || (byte == '\\' && !escapes))
    {
        problem = JSON_ERR_STRING;
    }
    else if (byte == '\\')
    {
        length = escape_length(r, r->pos);
        problem = length == 0 ? JSON_ERR_SYNTAX : NULL;
    }
    else if (byte >= FIRST_HIGH_BYTE)
    {
        length = utf8_length(r, r->pos);
        problem = length == 0 ? JSON_ERR_UTF8 : NULL;
    }
    if (problem != NULL)
    {
        json_fail(r, problem);
        return 0;
    }
    return length;
}

/*
 * Reads a string: the work behind json_read_string and json_skip_string.
 * r: the reader. start: receives a pointer into the line. escapes: true to allow JSON escapes.
 * Returns the number of bytes between the quotes; 0 after a problem.
 */
static size_t scan_string(JsonReader *r, const char **start, bool escapes)
{
    size_t begin;
    size_t piece;

    *start = r->text;
    if (!take(r, '"'))
    {
        json_fail(r, JSON_ERR_SYNTAX);
        return 0;
    }
    begin = r->pos;
    while (byte_at(r, r->pos) != '"')                /* LINE_END at the end: string_piece says so */
    {
        piece = string_piece(r, escapes);
        if (piece == 0)
        {
            return 0;
        }
        r->pos += piece;
    }
    *start = r->text + begin;
    r->pos++;
    return r->pos - 1 - begin;
}

/*
 * Reads one number: the work behind json_read_number and json_read_whole.
 * r: the reader. low, high: the allowed range, both included.
 * whole_only: true to refuse a fraction and an exponent.
 * Returns the value; 0 after a problem.
 */
static double read_number(JsonReader *r, double low, double high, bool whole_only)
{
    char copy[LIMIT_NUMBER_BYTES + 1];      /* strtod wants a zero byte behind the number; the line has none */
    const char *problem = NULL;
    bool whole = true;
    size_t length;
    double value = 0.0;

    skip_white_space(r);
    length = number_length(r, &whole);
    if (length == 0)
    {
        problem = JSON_ERR_SYNTAX;
    }
    else if (length > LIMIT_NUMBER_BYTES)
    {
        problem = JSON_ERR_LONG;
    }
    else if (whole_only && !whole)
    {
        problem = JSON_ERR_WHOLE;
    }
    else
    {
        memcpy(copy, r->text + r->pos, length);
        copy[length] = '\0';
        value = strtod(copy, NULL);
        if (!(value >= low && value <= high))   /* also refuses 1e999, which strtod turns into infinity */
        {
            problem = JSON_ERR_RANGE;
        }
    }
    if (problem != NULL || r->error != NULL)
    {
        json_fail(r, problem);
        return 0.0;
    }
    r->pos += length;
    return value;
}

/* ------------------------------------------------------------------------- */
/* PUBLIC                                                                    */
/* ------------------------------------------------------------------------- */

/* Starts reading a line (details in json_reader.h). */
void json_start(JsonReader *r, const char *text, size_t length)
{
    r->text = text;
    r->length = length;
    r->pos = 0;
    r->first = false;
    r->error = NULL;
}

/* Records the first problem (details in json_reader.h). */
void json_fail(JsonReader *r, const char *words)
{
    if (r->error == NULL)
    {
        r->error = words;
    }
}

/* Returns the next byte that is not white space, without taking it (details in json_reader.h). */
char json_peek(JsonReader *r)
{
    if (r->error != NULL)
    {
        return LINE_END;
    }
    skip_white_space(r);
    return byte_at(r, r->pos);
}

/* Takes the opening bracket of an object or an array (details in json_reader.h). */
void json_open(JsonReader *r, char bracket)
{
    if (!take(r, bracket))
    {
        json_fail(r, JSON_ERR_SYNTAX);
    }
    r->first = true;
}

/* Moves to the next key of an object (details in json_reader.h). */
bool json_next_key(JsonReader *r, const char **key, size_t *key_length)
{
    if (take(r, '}'))
    {
        r->first = false;                   /* the object was a value of its parent, which now wants a comma */
        return false;
    }
    if (!r->first && !take(r, ','))
    {
        json_fail(r, JSON_ERR_SYNTAX);
    }
    r->first = false;
    *key_length = json_read_string(r, key);
    if (!take(r, ':'))
    {
        json_fail(r, JSON_ERR_SYNTAX);
    }
    return r->error == NULL;
}

/* Moves to the next item of an array (details in json_reader.h). */
bool json_next_item(JsonReader *r)
{
    if (take(r, ']'))
    {
        r->first = false;                   /* the array was a value of its parent, which now wants a comma */
        return false;
    }
    if (!r->first && !take(r, ','))
    {
        json_fail(r, JSON_ERR_SYNTAX);
    }
    r->first = false;
    return r->error == NULL;
}

/* Reads a string whose text is kept; no escapes (details in json_reader.h). */
size_t json_read_string(JsonReader *r, const char **start)
{
    return scan_string(r, start, false);
}

/* Steps over a string whose text is dropped; escapes are checked (details in json_reader.h). */
size_t json_skip_string(JsonReader *r)
{
    const char *start = NULL;

    return scan_string(r, &start, true);
}

/* Reads a number in a range (details in json_reader.h). */
double json_read_number(JsonReader *r, double low, double high)
{
    return read_number(r, low, high, false);
}

/* Reads a whole number in a range (details in json_reader.h). */
double json_read_whole(JsonReader *r, double low, double high)
{
    return read_number(r, low, high, true);
}

/* Reads true or false (details in json_reader.h). */
bool json_read_bool(JsonReader *r)
{
    if (take_word(r, "true"))
    {
        return true;
    }
    if (!take_word(r, "false"))
    {
        json_fail(r, JSON_ERR_SYNTAX);
    }
    return false;
}

/* Reads null (details in json_reader.h). */
void json_read_null(JsonReader *r)
{
    if (!take_word(r, "null"))
    {
        json_fail(r, JSON_ERR_SYNTAX);
    }
}

/* Steps over one object, following only quotes, escapes and brackets (details in json_reader.h). */
void json_skip_object(JsonReader *r)
{
    int depth = 0;                          /* how many brackets are open */
    bool in_string = false;

    if (json_peek(r) != '{')
    {
        json_fail(r, JSON_ERR_SYNTAX);
        return;
    }
    while (r->pos < r->length)
    {
        char byte = r->text[r->pos];

        r->pos++;
        if (in_string && byte == '\\' && r->pos < r->length)
        {
            r->pos++;                       /* the escaped byte never ends the string; it is checked when read */
        }
        else if (in_string)
        {
            in_string = byte != '"';
        }
        else if (byte == '"')
        {
            in_string = true;
        }
        else if (byte == '{' || byte == '[')
        {
            depth++;
        }
        else if (byte == '}' || byte == ']')
        {
            depth--;
            if (depth == 0)
            {
                return;
            }
        }
    }
    json_fail(r, JSON_ERR_SYNTAX);          /* the line ended inside the object */
}

/* Ends the reading: only white space may be left (details in json_reader.h). */
void json_finish(JsonReader *r)
{
    skip_white_space(r);
    if (r->pos < r->length)
    {
        json_fail(r, JSON_ERR_SYNTAX);
    }
}
