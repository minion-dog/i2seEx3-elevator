/*
 * test_json_reader.c: unit tests of the strict JSON reader (allocator/core/json_reader.c).
 *
 * Run: python -m pytest tests/test_c_core.py -k tc_alc_1
 * (that builds this file together with the core, with every warning as an error, and runs it).
 * Test ids: TC-ALC-101 to TC-ALC-119.
 */

#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

#include "ctest.h"
#include "json_reader.h"

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define ANY_LOW (-1e300)                /* a range that lets every finite test number through */
#define ANY_HIGH 1e300
#define LIST_END NULL                   /* closes a list of test texts */
#define NUMBER_TEXT_LIMIT 63            /* the longest number text the reader takes (LIMIT_NUMBER_BYTES) */

/* One object with every kind of value, used to cut the line short at every possible place. */
static const char SAMPLE[] =
    "{\"id\":\"R1\",\"time\":3.5,\"floor\":-2,\"open\":true,\"none\":null,\"stops\":[1,2,3],\"inner\":{\"a\":[1]}}";

/* ------------------------------------------------------------------------- */
/* HELPERS                                                                   */
/* ------------------------------------------------------------------------- */

/*
 * Returns a reader that stands at the start of a zero-ended text.
 * text: the text; its zero byte is not part of what is read.
 */
static JsonReader reader_on(const char *text)
{
    JsonReader r;

    json_start(&r, text, strlen(text));
    return r;
}

/*
 * Reads a text as one number and nothing else.
 * text: zero-ended. value: receives the number.
 * Returns NULL when that worked, or the reader's words about the problem.
 */
static const char *number_problem(const char *text, double *value)
{
    JsonReader r = reader_on(text);

    *value = json_read_number(&r, ANY_LOW, ANY_HIGH);
    json_finish(&r);
    return r.error;
}

/*
 * Reads a text as one object whose values are all numbers.
 * text: zero-ended. Returns true when the whole text was read without a problem.
 */
static bool reads_as_object_of_numbers(const char *text)
{
    JsonReader r = reader_on(text);
    const char *key = NULL;
    size_t key_length = 0;

    json_open(&r, '{');
    while (json_next_key(&r, &key, &key_length))
    {
        json_read_number(&r, ANY_LOW, ANY_HIGH);
    }
    json_finish(&r);
    return r.error == NULL;
}

/*
 * Reads a text as one array of numbers.
 * text: zero-ended. Returns true when the whole text was read without a problem.
 */
static bool reads_as_array_of_numbers(const char *text)
{
    JsonReader r = reader_on(text);

    json_open(&r, '[');
    while (json_next_item(&r))
    {
        json_read_number(&r, ANY_LOW, ANY_HIGH);
    }
    json_finish(&r);
    return r.error == NULL;
}

/*
 * Reads an object of the shape of SAMPLE, whatever its values are.
 * text: the bytes, with no zero byte needed. length: how many bytes.
 * Returns true when the whole text was read without a problem.
 */
static bool reads_as_sample(const char *text, size_t length)
{
    JsonReader r;
    const char *piece = NULL;
    size_t piece_length = 0;

    json_start(&r, text, length);
    json_open(&r, '{');
    while (json_next_key(&r, &piece, &piece_length))
    {
        char kind = json_peek(&r);

        if (kind == '"')
        {
            json_read_string(&r, &piece);
        }
        else if (kind == 't' || kind == 'f')
        {
            json_read_bool(&r);
        }
        else if (kind == 'n')
        {
            json_read_null(&r);
        }
        else if (kind == '{')
        {
            json_skip_object(&r);
        }
        else if (kind == '[')
        {
            json_open(&r, '[');
            while (json_next_item(&r))
            {
                json_read_whole(&r, ANY_LOW, ANY_HIGH);
            }
        }
        else
        {
            json_read_number(&r, ANY_LOW, ANY_HIGH);
        }
    }
    json_finish(&r);
    return r.error == NULL;
}

/* ------------------------------------------------------------------------- */
/* TESTS                                                                     */
/* ------------------------------------------------------------------------- */

/* TC-ALC-101: an empty object is read, with spaces, tabs and carriage returns around its brackets. */
static void test_tc_alc_101_empty_object_with_white_space(void)
{
    JsonReader r = reader_on(" \t{ \r } \r");
    const char *key = NULL;
    size_t key_length = 0;

    json_open(&r, '{');
    CHECK(!json_next_key(&r, &key, &key_length));
    json_finish(&r);
    CHECK(r.error == NULL);
}

/* TC-ALC-102: an object hands out its keys in order, and a value of every kind. */
static void test_tc_alc_102_every_kind_of_value(void)
{
    JsonReader r = reader_on("{\"id\":\"R1\" , \"time\" : 3.5,\"floor\":-2,\"open\":true,\"shut\":false,\"none\":null}");
    const char *key = NULL;
    const char *text = NULL;
    size_t key_length = 0;

    json_open(&r, '{');
    CHECK(json_next_key(&r, &key, &key_length));
    CHECK_INT(key_length, 2);
    CHECK(memcmp(key, "id", 2) == 0);
    CHECK_INT(json_read_string(&r, &text), 2);
    CHECK(memcmp(text, "R1", 2) == 0);
    CHECK(json_next_key(&r, &key, &key_length));
    CHECK_INT(key_length, 4);
    CHECK(memcmp(key, "time", 4) == 0);
    CHECK_NUMBER(json_read_number(&r, 0.0, 10.0), 3.5);
    CHECK(json_next_key(&r, &key, &key_length));
    CHECK_NUMBER(json_read_whole(&r, -5.0, 5.0), -2.0);
    CHECK(json_next_key(&r, &key, &key_length));
    CHECK(json_read_bool(&r));
    CHECK(json_next_key(&r, &key, &key_length));
    CHECK(!json_read_bool(&r));
    CHECK(r.error == NULL);
    CHECK(json_next_key(&r, &key, &key_length));
    CHECK_INT(key_length, 4);
    json_read_null(&r);
    CHECK(!json_next_key(&r, &key, &key_length));
    json_finish(&r);
    CHECK(r.error == NULL);
}

/* TC-ALC-103: arrays: empty, one item, many items, and arrays and objects inside each other. */
static void test_tc_alc_103_arrays_and_nesting(void)
{
    JsonReader r = reader_on("{\"a\":[[1,2],[]],\"b\":{\"c\":[{\"d\":7}]},\"e\":{}}");
    const char *key = NULL;
    size_t key_length = 0;

    CHECK(reads_as_array_of_numbers("[]"));
    CHECK(reads_as_array_of_numbers(" [ ] "));
    CHECK(reads_as_array_of_numbers("[1]"));
    CHECK(reads_as_array_of_numbers("[1, 2 ,3]"));

    json_open(&r, '{');
    CHECK(json_next_key(&r, &key, &key_length));        /* "a": [[1,2],[]] */
    json_open(&r, '[');
    CHECK(json_next_item(&r));
    json_open(&r, '[');
    CHECK(json_next_item(&r));
    CHECK_NUMBER(json_read_whole(&r, 0.0, 9.0), 1.0);
    CHECK(json_next_item(&r));
    CHECK_NUMBER(json_read_whole(&r, 0.0, 9.0), 2.0);
    CHECK(!json_next_item(&r));
    CHECK(json_next_item(&r));
    json_open(&r, '[');
    CHECK(!json_next_item(&r));
    CHECK(!json_next_item(&r));
    CHECK(json_next_key(&r, &key, &key_length));        /* "b": {"c":[{"d":7}]} */
    json_open(&r, '{');
    CHECK(json_next_key(&r, &key, &key_length));
    json_open(&r, '[');
    CHECK(json_next_item(&r));
    json_open(&r, '{');
    CHECK(json_next_key(&r, &key, &key_length));
    CHECK(memcmp(key, "d", 1) == 0);
    CHECK_NUMBER(json_read_whole(&r, 0.0, 9.0), 7.0);
    CHECK(!json_next_key(&r, &key, &key_length));
    CHECK(!json_next_item(&r));
    CHECK(!json_next_key(&r, &key, &key_length));
    CHECK(json_next_key(&r, &key, &key_length));        /* "e": {} */
    json_open(&r, '{');
    CHECK(!json_next_key(&r, &key, &key_length));
    CHECK(!json_next_key(&r, &key, &key_length));
    json_finish(&r);
    CHECK(r.error == NULL);
}

/* TC-ALC-104: a missing colon, a missing comma, a comma too many and an open end are all refused. */
static void test_tc_alc_104_commas_colons_and_brackets(void)
{
    static const char *const BAD_OBJECTS[] = {
        "{\"a\":1 \"b\":2}", "{\"a\":1,}", "{,\"a\":1}", "{\"a\" 1}", "{\"a\"::1}", "{\"a\":1,,\"b\":2}",
        "{a:1}", "{'a':1}", "{\"a\":1", "{\"a\":", "{\"a\"", "{", "", "}", "[1]", "{\"a\":1]", "{1:1}", LIST_END};
    static const char *const BAD_ARRAYS[] = {"[1 2]", "[1,]", "[,1]", "[1,,2]", "[1", "[", "]", "{}", "[1}", LIST_END};
    int i;

    CHECK(reads_as_object_of_numbers("{\"a\":1,\"b\":2}"));
    CHECK(reads_as_object_of_numbers("{ \"a\" : 1 , \"b\" : 2 }"));
    for (i = 0; BAD_OBJECTS[i] != LIST_END; i++)
    {
        if (reads_as_object_of_numbers(BAD_OBJECTS[i]))
        {
            printf("this object should be refused: %s\n", BAD_OBJECTS[i]);
        }
        CHECK(!reads_as_object_of_numbers(BAD_OBJECTS[i]));
    }
    for (i = 0; BAD_ARRAYS[i] != LIST_END; i++)
    {
        if (reads_as_array_of_numbers(BAD_ARRAYS[i]))
        {
            printf("this array should be refused: %s\n", BAD_ARRAYS[i]);
        }
        CHECK(!reads_as_array_of_numbers(BAD_ARRAYS[i]));
    }
}

/* TC-ALC-105: a string comes back as the bytes between its quotes, never decoded; UTF-8 bytes pass. */
static void test_tc_alc_105_strings_are_handed_out_as_they_came(void)
{
    JsonReader r = reader_on("\"abc\"");
    const char *text = NULL;

    CHECK_INT(json_read_string(&r, &text), 3);
    CHECK(memcmp(text, "abc", 3) == 0);
    json_finish(&r);
    CHECK(r.error == NULL);

    r = reader_on("\"\"");
    CHECK_INT(json_read_string(&r, &text), 0);
    CHECK(r.error == NULL);

    r = reader_on("\"\xd7\x9e\xd7\xa2\x7f ~\"");        /* two Hebrew letters in UTF-8, DEL, a space, a tilde */
    CHECK_INT(json_read_string(&r, &text), 7);
    CHECK(memcmp(text, "\xd7\x9e\xd7\xa2\x7f ~", 7) == 0);
    json_finish(&r);
    CHECK(r.error == NULL);
}

/* TC-ALC-106: a string with a control byte or a backslash is refused (rule V7); so is an open string. */
static void test_tc_alc_106_strings_that_are_refused(void)
{
    static const char *const BAD_BYTES[] = {
        "\"a\tb\"", "\"a\x01\"", "\"\x1f\"", "\"a\\\"b\"", "\"a\\\\b\"", "\"\\u0041\"", "\"a\\nb\"", "\"\\\"", LIST_END};
    static const char *const NOT_A_STRING[] = {"\"abc", "\"", "123", "{", "true", "abc", "'abc'", "", LIST_END};
    JsonReader r;
    const char *text = NULL;
    int i;

    for (i = 0; BAD_BYTES[i] != LIST_END; i++)
    {
        r = reader_on(BAD_BYTES[i]);
        CHECK_INT(json_read_string(&r, &text), 0);
        CHECK(r.error != NULL && strcmp(r.error, JSON_ERR_STRING) == 0);
    }
    for (i = 0; NOT_A_STRING[i] != LIST_END; i++)
    {
        r = reader_on(NOT_A_STRING[i]);
        CHECK_INT(json_read_string(&r, &text), 0);
        CHECK(r.error != NULL && strcmp(r.error, JSON_ERR_SYNTAX) == 0);
    }
    json_start(&r, "\"a\0b\"", 5);                      /* a zero byte inside the string */
    CHECK_INT(json_read_string(&r, &text), 0);
    CHECK(r.error != NULL && strcmp(r.error, JSON_ERR_STRING) == 0);
}

/* TC-ALC-107: every form of the JSON number grammar is read, and gives exactly the double of that text. */
static void test_tc_alc_107_numbers_and_their_exact_values(void)
{
    static const char *const TEXTS[] = {
        "0", "-0", "7", "-12", "3.25", "0.1", "3.1", "22.216666666666665", "1e3", "1E3", "1e+3", "25e-1",
        "-2.5E-3", "0.000001", "123456789.125", "1e-7", "9007199254740993", "0e0", "0.0", "1e-999", LIST_END};
    static const double VALUES[] = {
        0.0, 0.0, 7.0, -12.0, 3.25, 0.1, 3.1, 22.216666666666665, 1000.0, 1000.0, 1000.0, 2.5,
        -0.0025, 0.000001, 123456789.125, 1e-7, 9007199254740992.0, 0.0, 0.0, 0.0};
    double value = 0.0;
    int i;

    for (i = 0; TEXTS[i] != LIST_END; i++)
    {
        const char *problem = number_problem(TEXTS[i], &value);

        if (problem != NULL)
        {
            printf("this number should be read: %s (%s)\n", TEXTS[i], problem);
        }
        CHECK(problem == NULL);
        CHECK_NUMBER(value, VALUES[i]);
    }
}

/* TC-ALC-108: what is not a JSON number is refused: NaN, Infinity, a leading zero, a plus sign, a bare point. */
static void test_tc_alc_108_numbers_that_break_the_grammar(void)
{
    static const char *const BAD[] = {
        "01", "-01", "00", "+1", ".5", "5.", "1.e3", "1e", "1e+", "1e-", "-", "--1", "0x10", "1.2.3", "1,5",
        "NaN", "nan", "Infinity", "-Infinity", "inf", "1f", "1 2", "\xd9\xa1", "", " ", "\"1\"", "true", LIST_END};
    double value = 0.0;
    int i;

    for (i = 0; BAD[i] != LIST_END; i++)
    {
        const char *problem = number_problem(BAD[i], &value);

        if (problem == NULL)
        {
            printf("this number should be refused: %s\n", BAD[i]);
        }
        CHECK(problem != NULL && strcmp(problem, JSON_ERR_SYNTAX) == 0);
    }
}

/* TC-ALC-109: a number must lie in the range the caller names; both ends are allowed; 1e999 is not finite. */
static void test_tc_alc_109_numbers_outside_their_range(void)
{
    static const char *const INSIDE[] = {"0", "10", "0.0", "-0.0", "1e1", "5.5", "1e-999", LIST_END};
    static const char *const OUTSIDE[] = {"10.000001", "-0.000001", "11", "-1", "1e999", "-1e999", "1e2", LIST_END};
    JsonReader r;
    int i;

    for (i = 0; INSIDE[i] != LIST_END; i++)
    {
        r = reader_on(INSIDE[i]);
        json_read_number(&r, 0.0, 10.0);
        json_finish(&r);
        CHECK(r.error == NULL);
    }
    for (i = 0; OUTSIDE[i] != LIST_END; i++)
    {
        r = reader_on(OUTSIDE[i]);
        CHECK_NUMBER(json_read_number(&r, 0.0, 10.0), 0.0);
        CHECK(r.error != NULL && strcmp(r.error, JSON_ERR_RANGE) == 0);
    }
}

/* TC-ALC-110: a whole number has no fraction and no exponent and lies in its range (rule V4). */
static void test_tc_alc_110_whole_numbers(void)
{
    static const char *const NOT_WHOLE[] = {"7.0", "7e0", "1e2", "0.5", "-3.0", "1E1", LIST_END};
    static const char *const TOO_FAR[] = {
        "256", "-257", "70000000000000000000", "-70000000000000000000", "9007199254740992", LIST_END};
    JsonReader r;
    int i;

    r = reader_on("7");
    CHECK_NUMBER(json_read_whole(&r, -256.0, 255.0), 7.0);
    r = reader_on("-256");
    CHECK_NUMBER(json_read_whole(&r, -256.0, 255.0), -256.0);
    r = reader_on("-0");
    CHECK_NUMBER(json_read_whole(&r, -256.0, 255.0), 0.0);
    r = reader_on("9007199254740991");
    CHECK_NUMBER(json_read_whole(&r, -9007199254740991.0, 9007199254740991.0), 9007199254740991.0);
    json_finish(&r);
    CHECK(r.error == NULL);
    for (i = 0; NOT_WHOLE[i] != LIST_END; i++)
    {
        r = reader_on(NOT_WHOLE[i]);
        CHECK_NUMBER(json_read_whole(&r, -256.0, 255.0), 0.0);
        CHECK(r.error != NULL && strcmp(r.error, JSON_ERR_WHOLE) == 0);
    }
    for (i = 0; TOO_FAR[i] != LIST_END; i++)
    {
        r = reader_on(TOO_FAR[i]);
        CHECK_NUMBER(json_read_whole(&r, -256.0, 255.0), 0.0);
        CHECK(r.error != NULL && strcmp(r.error, JSON_ERR_RANGE) == 0);
    }
    r = reader_on("9007199254740992");                  /* one past the largest exact whole number */
    json_read_whole(&r, -9007199254740991.0, 9007199254740991.0);
    CHECK(r.error != NULL && strcmp(r.error, JSON_ERR_RANGE) == 0);
}

/* TC-ALC-111: a number text of 63 bytes is read; one byte more is refused (rule V12). */
static void test_tc_alc_111_number_text_limit(void)
{
    char text[NUMBER_TEXT_LIMIT + 2];
    JsonReader r;

    memset(text, '0', sizeof(text));
    text[1] = '.';
    text[NUMBER_TEXT_LIMIT - 1] = '5';
    text[NUMBER_TEXT_LIMIT] = '\0';                     /* "0.000...05": 63 bytes */
    r = reader_on(text);
    CHECK(json_read_number(&r, 0.0, 1.0) > 0.0);
    json_finish(&r);
    CHECK(r.error == NULL);

    text[NUMBER_TEXT_LIMIT] = '5';
    text[NUMBER_TEXT_LIMIT + 1] = '\0';                 /* 64 bytes */
    r = reader_on(text);
    CHECK_NUMBER(json_read_number(&r, 0.0, 1.0), 0.0);
    CHECK(r.error != NULL && strcmp(r.error, JSON_ERR_LONG) == 0);
}

/* TC-ALC-112: true, false and null must be spelled exactly (rule V6). */
static void test_tc_alc_112_true_false_null_spelled_exactly(void)
{
    static const char *const BAD[] = {
        "True", "TRUE", "tru", "t", "False", "fals", "falsy", "1", "0", "\"true\"", "yes", "", "truex", LIST_END};
    static const char *const BAD_NULL[] = {"nul", "Null", "NULL", "none", "0", "\"null\"", "", "nullnull", LIST_END};
    JsonReader r;
    int i;

    r = reader_on(" true ");
    CHECK(json_read_bool(&r));
    json_finish(&r);
    CHECK(r.error == NULL);
    r = reader_on("false");
    CHECK(!json_read_bool(&r));
    json_finish(&r);
    CHECK(r.error == NULL);
    r = reader_on(" null");
    json_read_null(&r);
    json_finish(&r);
    CHECK(r.error == NULL);
    for (i = 0; BAD[i] != LIST_END; i++)
    {
        r = reader_on(BAD[i]);
        json_read_bool(&r);
        json_finish(&r);
        CHECK(r.error != NULL && strcmp(r.error, JSON_ERR_SYNTAX) == 0);
    }
    for (i = 0; BAD_NULL[i] != LIST_END; i++)
    {
        r = reader_on(BAD_NULL[i]);
        json_read_null(&r);
        json_finish(&r);
        CHECK(r.error != NULL && strcmp(r.error, JSON_ERR_SYNTAX) == 0);
    }
}

/* TC-ALC-113: the reader never reads past the given length: a line cut at any byte is refused, not over-read. */
static void test_tc_alc_113_never_reads_past_the_length(void)
{
    size_t full = strlen(SAMPLE);
    size_t length;
    const char *text = NULL;
    JsonReader r;

    CHECK(reads_as_sample(SAMPLE, full));
    for (length = 0; length < full; length++)
    {
        /* An exact-size block on the heap: the sanitizer build stops at the first byte read beyond it. */
        char *exact = (char *)malloc(length > 0 ? length : 1);

        if (exact == NULL)
        {
            CHECK(exact != NULL);
            return;
        }
        memcpy(exact, SAMPLE, length);
        CHECK(!reads_as_sample(exact, length));
        free(exact);
    }
    json_start(&r, "123456", 3);                        /* the digits behind the length are not part of the number */
    CHECK_NUMBER(json_read_number(&r, ANY_LOW, ANY_HIGH), 123.0);
    json_finish(&r);
    CHECK(r.error == NULL);
    json_start(&r, "true", 3);                          /* "tru" */
    json_read_bool(&r);
    CHECK(r.error != NULL);
    json_start(&r, "\"abc\"", 4);                       /* the closing quote is behind the length */
    CHECK_INT(json_read_string(&r, &text), 0);
    CHECK(r.error != NULL);
}

/* TC-ALC-114: after the first problem every call does nothing and returns zero; the first words stay. */
static void test_tc_alc_114_first_problem_sticks(void)
{
    JsonReader r = reader_on("{\"a\":x,\"b\":2,\"c\":[1]}");
    const char *key = NULL;
    const char *text = NULL;
    size_t key_length = 0;

    json_open(&r, '{');
    CHECK(json_next_key(&r, &key, &key_length));
    CHECK_NUMBER(json_read_number(&r, ANY_LOW, ANY_HIGH), 0.0);
    CHECK(r.error != NULL && strcmp(r.error, JSON_ERR_SYNTAX) == 0);
    CHECK(!json_next_key(&r, &key, &key_length));
    CHECK(!json_next_item(&r));
    CHECK_INT(json_read_string(&r, &text), 0);
    CHECK_NUMBER(json_read_number(&r, ANY_LOW, ANY_HIGH), 0.0);
    CHECK_NUMBER(json_read_whole(&r, ANY_LOW, ANY_HIGH), 0.0);
    CHECK(!json_read_bool(&r));
    CHECK_INT(json_peek(&r), 0);
    json_read_null(&r);
    json_open(&r, '[');
    json_skip_object(&r);
    json_finish(&r);
    json_fail(&r, "other words");
    CHECK_TEXT(r.error, JSON_ERR_SYNTAX);

    r = reader_on("{}");
    json_fail(&r, "a rule of the caller");
    json_fail(&r, "a later problem");
    CHECK_TEXT(r.error, "a rule of the caller");
    json_open(&r, '{');
    CHECK(!json_next_key(&r, &key, &key_length));
    CHECK_TEXT(r.error, "a rule of the caller");
}

/* TC-ALC-115: stepping over an object ends right behind its closing brace, also with brackets inside strings. */
static void test_tc_alc_115_skip_object(void)
{
    static const char TEXT[] = " {\"a\":{\"b\":[1,2,{\"c\":\"}]\"}]},\"d\":\"{[\"} tail";
    static const char *const BAD[] = {"{\"a\":1", "{\"a\":\"}", "{", "[1]", "\"x\"", "7", "", LIST_END};
    JsonReader r = reader_on(TEXT);
    int i;

    json_skip_object(&r);
    CHECK(r.error == NULL);
    CHECK_TEXT(TEXT + r.pos, " tail");
    for (i = 0; BAD[i] != LIST_END; i++)
    {
        r = reader_on(BAD[i]);
        json_skip_object(&r);
        CHECK(r.error != NULL && strcmp(r.error, JSON_ERR_SYNTAX) == 0);
    }
}

/* TC-ALC-116: after the last value only white space may follow; a second object on the line is refused (V1). */
static void test_tc_alc_116_nothing_after_the_end(void)
{
    static const char *const GOOD[] = {"{}", "{}  ", "{}\r", "{} \t\r", LIST_END};
    static const char *const BAD[] = {"{} x", "{}{}", "{}]", "{},", "{}\"\"", "{}0", LIST_END};
    JsonReader r;
    const char *key = NULL;
    size_t key_length = 0;
    int i;

    for (i = 0; GOOD[i] != LIST_END; i++)
    {
        r = reader_on(GOOD[i]);
        json_open(&r, '{');
        CHECK(!json_next_key(&r, &key, &key_length));
        json_finish(&r);
        CHECK(r.error == NULL);
    }
    for (i = 0; BAD[i] != LIST_END; i++)
    {
        r = reader_on(BAD[i]);
        json_open(&r, '{');
        CHECK(!json_next_key(&r, &key, &key_length));
        CHECK(r.error == NULL);
        json_finish(&r);
        CHECK(r.error != NULL && strcmp(r.error, JSON_ERR_SYNTAX) == 0);
    }
}

/* TC-ALC-117: peeking shows the next byte after white space and takes nothing; it shows 0 at the end. */
static void test_tc_alc_117_peek(void)
{
    JsonReader r = reader_on("  [ 7 ]");

    CHECK_INT(json_peek(&r), '[');
    CHECK_INT(json_peek(&r), '[');
    json_open(&r, '[');
    CHECK(json_next_item(&r));
    CHECK_INT(json_peek(&r), '7');
    CHECK_NUMBER(json_read_whole(&r, 0.0, 9.0), 7.0);
    CHECK(!json_next_item(&r));
    CHECK_INT(json_peek(&r), 0);
    CHECK(r.error == NULL);
}

/* TC-ALC-118: a string that is only checked may hold every JSON escape; it is stepped over, never decoded. */
static void test_tc_alc_118_checked_strings_take_escapes(void)
{
    static const char *const GOOD[] = {
        "\"\"", "\"abc\"", "\"Tower \\\"A\\\"\"", "\"C:\\\\x\"", "\"Asia\\/Jerusalem\"", "\"line1\\nline2\"",
        "\"\\b\\f\\n\\r\\t\"", "\"\\u05de\\u05D2\\u0000\\uFFFF\"", "\"\\ud83d\\ude97\"", "\"\\ud800\"",
        "\"\xd7\x9e\xd7\x92\"", LIST_END};
    static const size_t LENGTHS[] = {0, 3, 11, 5, 15, 12, 10, 24, 12, 6, 4};
    static const char *const BAD_ESCAPES[] = {
        "\"\\a\"", "\"\\x41\"", "\"\\U0041\"", "\"\\u004\"", "\"\\u00G1\"", "\"\\u\"", "\"\\'\"", "\"\\ \"",
        "\"abc\\\"", "\"\\", LIST_END};
    static const char *const BAD_BYTES[] = {"\"a\tb\"", "\"\x01\"", "\"a\x1f\"", "\"a\nb\"", "\"\r\"", LIST_END};
    JsonReader r;
    int i;

    for (i = 0; GOOD[i] != LIST_END; i++)
    {
        r = reader_on(GOOD[i]);
        CHECK_INT(json_skip_string(&r), LENGTHS[i]);
        json_finish(&r);
        if (r.error != NULL)
        {
            printf("this string should be taken: %s\n", GOOD[i]);
        }
        CHECK(r.error == NULL);
    }
    for (i = 0; BAD_ESCAPES[i] != LIST_END; i++)
    {
        r = reader_on(BAD_ESCAPES[i]);
        CHECK_INT(json_skip_string(&r), 0);
        CHECK(r.error != NULL && strcmp(r.error, JSON_ERR_SYNTAX) == 0);
    }
    for (i = 0; BAD_BYTES[i] != LIST_END; i++)
    {
        r = reader_on(BAD_BYTES[i]);
        CHECK_INT(json_skip_string(&r), 0);
        CHECK(r.error != NULL && strcmp(r.error, JSON_ERR_STRING) == 0);
    }
    r = reader_on("{\"a\":\"x\\\"}\"} ");                 /* an escaped quote does not end the string */
    json_skip_object(&r);
    json_finish(&r);
    CHECK(r.error == NULL);
    r = reader_on("{\"a\":\"x\\\\\"}");                   /* an escaped backslash does not escape the quote */
    json_skip_object(&r);
    json_finish(&r);
    CHECK(r.error == NULL);
}

/* TC-ALC-119: every string must be UTF-8: lead and continuation bytes, no overlong form, no surrogate. */
static void test_tc_alc_119_strings_must_be_utf8(void)
{
    static const char *const GOOD[] = {
        "\"\x7f\"", "\"\xc2\x80\"", "\"\xdf\xbf\"", "\"\xe0\xa0\x80\"", "\"\xed\x9f\xbf\"", "\"\xee\x80\x80\"",
        "\"\xef\xbf\xbf\"", "\"\xf0\x90\x80\x80\"", "\"\xf4\x8f\xbf\xbf\"", "\"a\xd7\xa2z\"", LIST_END};
    static const char *const BAD[] = {
        "\"\x80\"",             /* a continuation byte with no lead byte */
        "\"\xbf\"",
        "\"\xc0\xaf\"",         /* overlong forms */
        "\"\xc1\xbf\"",
        "\"\xe0\x9f\xbf\"",
        "\"\xf0\x8f\xbf\xbf\"",
        "\"\xed\xa0\x80\"",     /* a surrogate */
        "\"\xed\xbf\xbf\"",
        "\"\xf4\x90\x80\x80\"", /* above U+10FFFF */
        "\"\xf5\x80\x80\x80\"",
        "\"\xfe\"",
        "\"\xff\xfe\"",
        "\"\xd7\"",             /* a sequence cut short by the quote */
        "\"\xe0\xa0\"",
        "\"\xf0\x90\x80\"",
        "\"\xd7z\"",            /* a lead byte followed by a plain byte */
        "\"R\xff\xc0\"",
        LIST_END};
    JsonReader r;
    const char *text = NULL;
    int i;

    for (i = 0; GOOD[i] != LIST_END; i++)
    {
        r = reader_on(GOOD[i]);
        CHECK_INT(json_read_string(&r, &text), strlen(GOOD[i]) - 2);
        CHECK(r.error == NULL);
        r = reader_on(GOOD[i]);
        CHECK_INT(json_skip_string(&r), strlen(GOOD[i]) - 2);
        CHECK(r.error == NULL);
    }
    for (i = 0; BAD[i] != LIST_END; i++)
    {
        r = reader_on(BAD[i]);
        CHECK_INT(json_read_string(&r, &text), 0);
        CHECK(r.error != NULL && strcmp(r.error, JSON_ERR_UTF8) == 0);
        r = reader_on(BAD[i]);
        CHECK_INT(json_skip_string(&r), 0);
        CHECK(r.error != NULL && strcmp(r.error, JSON_ERR_UTF8) == 0);
    }
    json_start(&r, "\"\xe0\xa0\x80\"", 3);              /* the line ends inside a sequence: nothing behind it is read */
    CHECK_INT(json_read_string(&r, &text), 0);
    CHECK(r.error != NULL);
    json_start(&r, "\"\xe0\xa0\x80\"", 3);
    CHECK_INT(json_skip_string(&r), 0);
    CHECK(r.error != NULL);
}

/* ------------------------------------------------------------------------- */
/* ENTRY                                                                     */
/* ------------------------------------------------------------------------- */

int main(void)
{
    test_tc_alc_101_empty_object_with_white_space();
    test_tc_alc_102_every_kind_of_value();
    test_tc_alc_103_arrays_and_nesting();
    test_tc_alc_104_commas_colons_and_brackets();
    test_tc_alc_105_strings_are_handed_out_as_they_came();
    test_tc_alc_106_strings_that_are_refused();
    test_tc_alc_107_numbers_and_their_exact_values();
    test_tc_alc_108_numbers_that_break_the_grammar();
    test_tc_alc_109_numbers_outside_their_range();
    test_tc_alc_110_whole_numbers();
    test_tc_alc_111_number_text_limit();
    test_tc_alc_112_true_false_null_spelled_exactly();
    test_tc_alc_113_never_reads_past_the_length();
    test_tc_alc_114_first_problem_sticks();
    test_tc_alc_115_skip_object();
    test_tc_alc_116_nothing_after_the_end();
    test_tc_alc_117_peek();
    test_tc_alc_118_checked_strings_take_escapes();
    test_tc_alc_119_strings_must_be_utf8();
    return ctest_result();
}
