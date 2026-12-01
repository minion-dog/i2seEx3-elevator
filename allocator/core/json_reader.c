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
#define LINE_END '\0'                   /* what a look at the line gives when no byte is left */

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

void json_start(JsonReader *r, const char *text, size_t length)
{
    r->text = text;
    r->length = length;
    r->pos = 0;
    r->first = false;
    r->error = NULL;
}

void json_fail(JsonReader *r, const char *words)
{
    if (r->error == NULL)
    {
        r->error = words;
    }
}

char json_peek(JsonReader *r)
{
    if (r->error != NULL)
    {
        return LINE_END;
    }
    skip_white_space(r);
    return byte_at(r, r->pos);
}

void json_open(JsonReader *r, char bracket)
{
    if (!take(r, bracket))
    {
        json_fail(r, JSON_ERR_SYNTAX);
    }
    r->first = true;
}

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

size_t json_read_string(JsonReader *r, const char **start)
{
    size_t begin;

    *start = r->text;
    if (!take(r, '"'))
    {
        json_fail(r, JSON_ERR_SYNTAX);
        return 0;
    }
    begin = r->pos;
    while (r->pos < r->length && r->text[r->pos] != '"')
    {
        unsigned char byte = (unsigned char)r->text[r->pos];

        if (byte < FIRST_PLAIN_BYTE || byte == '\\')
        {
            json_fail(r, JSON_ERR_STRING);
            return 0;
        }
        r->pos++;
    }
    if (r->pos == r->length)                /* the closing quote never came */
    {
        json_fail(r, JSON_ERR_SYNTAX);
        return 0;
    }
    *start = r->text + begin;
    r->pos++;
    return r->pos - 1 - begin;
}

double json_read_number(JsonReader *r, double low, double high)
{
    return read_number(r, low, high, false);
}

double json_read_whole(JsonReader *r, double low, double high)
{
    return read_number(r, low, high, true);
}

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

void json_read_null(JsonReader *r)
{
    if (!take_word(r, "null"))
    {
        json_fail(r, JSON_ERR_SYNTAX);
    }
}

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
        if (in_string)
        {
            in_string = byte != '"';        /* no escapes: a string with a backslash is refused when it is read */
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

void json_finish(JsonReader *r)
{
    skip_white_space(r);
    if (r->pos < r->length)
    {
        json_fail(r, JSON_ERR_SYNTAX);
    }
}
