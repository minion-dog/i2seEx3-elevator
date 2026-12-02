/*
 * json_reader.h: a small strict JSON reader for exactly our messages (decision D32).
 *
 * It walks over one line from left to right and hands out one piece at a time: the next key of an
 * object, the next item of an array, a string, a number, true or false. It keeps no copy of the line,
 * uses no heap and never reads past the given length, so the line needs no zero byte at its end.
 * The first problem it meets is kept as plain words in `error`; after that every call does nothing
 * and returns zero, so a caller can read a whole message and check `error` once at the end.
 *
 * What it refuses on purpose: a backslash in a string whose text is kept (an id, the message type, a
 * name of ours), so such a string is never decoded (rule V7); a byte below 0x20 in any string, as JSON
 * does; bytes that are not UTF-8 in any string (PLAN I1); a number that breaks the JSON number grammar
 * (NaN, Infinity, 01, +1, .5), a number outside the range the caller names (rules V4 and V5), words
 * that are not spelled exactly true, false or null (rule V6). A string whose text is dropped (the
 * building's name, say) is stepped over with json_skip_string(), which takes every JSON escape.
 *
 * How to use: json_start(), then json_open(), json_next_key() or json_next_item(), the json_read_
 * functions, and json_finish() at the end. There is nothing to run; allocator/tests/test_json_reader.c
 * tests it.
 */

#ifndef JSON_READER_H
#define JSON_READER_H

#include <stdbool.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

/* The problems the reader can meet, as the plain words that go into an `error` reply. */
#define JSON_ERR_SYNTAX "not valid JSON, or not the kind of value that is expected"     /* rules V1, V2, V6 */
#define JSON_ERR_STRING "a string holds a backslash or a control byte"                  /* rule V7 */
#define JSON_ERR_UTF8 "a string holds bytes that are not UTF-8"                        /* PLAN I1 */
#define JSON_ERR_WHOLE "a whole number is needed: no fraction and no exponent"          /* rule V4 */
#define JSON_ERR_RANGE "a number is outside its allowed range"                          /* rules V4, V5 */
#define JSON_ERR_LONG "a number has too many characters"                                /* rule V12 */

/* ------------------------------------------------------------------------- */
/* PUBLIC                                                                    */
/* ------------------------------------------------------------------------- */

/* The place of one reader inside one line. A plain record: it may be copied to read a part twice. */
typedef struct
{
    const char *text;       /* the bytes of the line; real memory even when length is 0 */
    size_t length;          /* how many bytes may be read */
    size_t pos;             /* the next byte to read, 0 to length */
    bool first;             /* true right after '{' or '[': no comma is due before the next item */
    const char *error;      /* NULL, or the plain words of the first problem met */
} JsonReader;

/*
 * Starts reading a line.
 * r: the reader to set up. text: the bytes; no zero byte is needed. length: how many bytes.
 */
void json_start(JsonReader *r, const char *text, size_t length);

/*
 * Records a problem, unless an earlier one is already recorded. Callers use it for their own rules.
 * r: the reader. words: plain words that stay valid for as long as the reader is used.
 */
void json_fail(JsonReader *r, const char *words);

/*
 * Returns the next byte that is not white space, without taking it.
 * r: the reader. Returns 0 at the end of the line and after a problem.
 */
char json_peek(JsonReader *r);

/*
 * Takes the opening bracket of an object or an array.
 * r: the reader. bracket: '{' or '['. A problem is recorded if that bracket is not next.
 */
void json_open(JsonReader *r, char bracket);

/*
 * Moves to the next key of the object that was opened, and takes the key and its colon.
 * r: the reader. key: receives a pointer into the line. key_length: receives the key's bytes.
 * Returns true when a value follows; false at the closing brace, which is taken, and after a problem.
 */
bool json_next_key(JsonReader *r, const char **key, size_t *key_length);

/*
 * Moves to the next item of the array that was opened.
 * r: the reader.
 * Returns true when an item follows; false at the closing bracket, which is taken, and after a problem.
 */
bool json_next_item(JsonReader *r);

/*
 * Reads a string whose text is kept: an id, the message type, a name of ours. It is not copied and not
 * decoded: the caller gets the bytes between the quotes, so a backslash is refused (rule V7).
 * r: the reader. start: receives a pointer into the line.
 * Returns the number of bytes; 0 after a problem (an empty string also gives 0, without a problem).
 */
size_t json_read_string(JsonReader *r, const char **start);

/*
 * Steps over a string whose text is not kept, checking it fully: it may hold any JSON escape
 * (\" \\ \/ \b \f \n \r \t, or \u and four hex digits), which is checked and not decoded.
 * r: the reader.
 * Returns the number of bytes between the quotes, as they stand in the line; 0 after a problem
 * (an empty string also gives 0, without a problem).
 */
size_t json_skip_string(JsonReader *r);

/*
 * Reads a number that must lie in a range.
 * r: the reader. low, high: the smallest and the largest value allowed, both included.
 * Returns the value; 0 after a problem.
 */
double json_read_number(JsonReader *r, double low, double high);

/*
 * Reads a whole number: digits only, no fraction and no exponent (rule V4).
 * r: the reader. low, high: the range, both included; whole numbers up to 2 to the power 53 are exact.
 * Returns the value; 0 after a problem.
 */
double json_read_whole(JsonReader *r, double low, double high);

/*
 * Reads true or false, spelled exactly (rule V6).
 * r: the reader. Returns the value; false after a problem.
 */
bool json_read_bool(JsonReader *r);

/*
 * Reads null, spelled exactly (rule V6).
 * r: the reader. A problem is recorded if anything else is next.
 */
void json_read_null(JsonReader *r);

/*
 * Steps over one object without checking what is inside it: only quotes and brackets are followed.
 * The caller reads the same bytes again with the checking functions, so nothing unchecked is used.
 * r: the reader; afterwards it stands right behind the object's closing brace.
 */
void json_skip_object(JsonReader *r);

/*
 * Ends the reading: only white space may be left (one trailing carriage return is white space, V1).
 * r: the reader. A problem is recorded if anything else is left.
 */
void json_finish(JsonReader *r);

#ifdef __cplusplus
}
#endif

#endif /* JSON_READER_H */
