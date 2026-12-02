/*
 * test_protocol.c: unit tests of the protocol (allocator/core/protocol.c): one message line in,
 * exactly one reply line out. Every message of BUILD_SPEC 8.3 and every validation rule V1 to V12.
 *
 * Run: python -m pytest tests/test_c_core.py -k tc_alc_4
 * Test ids: TC-ALC-401 to TC-ALC-425.
 *
 * The test building is the contract's own example: floors -2 to 20, elevator E1 stops at every
 * floor and starts at floor 0, elevator E2 stops at 0 and at 10 to 20 and starts at floor 10.
 */

#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>

#include "alloc.h"
#include "ctest.h"
#include "json_reader.h"
#include "protocol.h"

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define GUARD_BYTES 16                  /* bytes behind a reply buffer that must never be written */
#define GUARD_BYTE 0x5A                 /* what those bytes hold */
#define CAPS_TRIED 700                  /* reply buffers of 0 to this many bytes are tried (TC-ALC-421) */
#define MANY_BYTES 20000                /* room for a line that is longer than the limit */
#define SMALL_TEXT 200                  /* room for one short message that a test puts together */

#define ACK "{\"type\":\"ack\",\"body\":{}}"
#define ERROR_START "{\"type\":\"error\",\"body\":{\"message\":\""
#define ERROR_END "\"}}"

#define E1_FLOORS "\"id\":\"E1\",\"floors\":{\"min\":-2,\"max\":20}"
#define E1_REST \
    ",\"initial_floor\":0,\"max_weight_kg\":1000,\"max_persons\":13,\"door_open_s\":2.0,\"door_close_s\":2.5," \
    "\"max_speed_floors_per_s\":0.8,\"acceleration_floors_per_s2\":0.3," \
    "\"boarding_time_s\":{\"mean\":1.2,\"std\":0.3,\"min\":0.3}"
#define E2 \
    "{\"id\":\"E2\",\"floors\":[0,10,11,12,13,14,15,16,17,18,19,20],\"initial_floor\":10," \
    "\"max_weight_kg\":1600,\"max_persons\":20,\"door_open_s\":1.8,\"door_close_s\":2.2," \
    "\"max_speed_floors_per_s\":1.2,\"acceleration_floors_per_s2\":0.4," \
    "\"boarding_time_s\":{\"mean\":1.0,\"std\":0.2,\"min\":0.3}}"
#define CONFIG_HEAD \
    "{\"type\":\"config\",\"body\":{\"seed\":42,\"building\":{\"name\":\"Ariel Tower\"," \
    "\"address\":\"1 Science Park, Ariel\",\"floors\":{\"min\":-2,\"max\":20}," \
    "\"metadata\":{\"building_type\":\"office\",\"lobby_floor\":0,\"occupants\":900," \
    "\"timezone\":\"Asia/Jerusalem\"},\"elevators\":["
#define CONFIG_TAIL "]}}}"

/* The contract's example building as one config message. */
static const char CONFIG[] = CONFIG_HEAD "{" E1_FLOORS E1_REST "}," E2 CONFIG_TAIL;

/* One good message of every other kind. */
static const char STATE_E1[] =
    "{\"type\":\"state\",\"body\":{\"elevator_id\":\"E1\",\"time_s\":3.1,\"floor\":0,\"queue\":[],"
    "\"persons\":0,\"load_kg\":0.0}}";
static const char REQUEST_R1[] =
    "{\"type\":\"request\",\"body\":{\"request_id\":\"R1\",\"time_s\":3.1,\"src\":0,\"dst\":7}}";
static const char RESPONSE_R1_E1[] =
    "{\"type\":\"response\",\"body\":{\"request_id\":\"R1\",\"elevator_id\":\"E1\"}}";
static const char SERVICE_E2_OUT[] =
    "{\"type\":\"service\",\"body\":{\"elevator_id\":\"E2\",\"time_s\":0.0,\"in_service\":false}}";
static const char METHOD_NEAREST[] = "{\"type\":\"method\",\"body\":{\"name\":\"nearest_elevator\"}}";
static const char INFO[] = "{\"type\":\"info\",\"body\":{}}";

/* ------------------------------------------------------------------------- */
/* HELPERS                                                                   */
/* ------------------------------------------------------------------------- */

static Allocator alloc;                             /* static: far too big for the stack */
static Allocator before;                            /* a copy, to prove that a bad line changed nothing */
static Allocator other;                             /* a second allocator that never sees the bad lines */
static char reply[LIMIT_REPLY_BYTES + GUARD_BYTES]; /* the last reply, zero-ended, without its newline */
static char other_reply[LIMIT_REPLY_BYTES + 1];     /* the last reply of `other`, kept the same way */
static char swapped[MANY_BYTES];                    /* where swap() builds its line */
static char swapped_again[MANY_BYTES];              /* where swap_again() builds its line */
static char big[MANY_BYTES];                        /* where long lines are built */

/*
 * Hands one line to an allocator and keeps the reply as a zero-ended text without its newline.
 * a: the allocator. line: the bytes. length: how many. kept: receives the reply, LIMIT_REPLY_BYTES + 1 or more.
 * Checks that the reply is exactly one line that fits the reply limit.
 */
static void exchange(Allocator *a, const char *line, size_t length, char *kept)
{
    size_t got = protocol_handle_line(a, line, length, kept, LIMIT_REPLY_BYTES);

    CHECK(got >= 2 && got <= LIMIT_REPLY_BYTES);
    if (got < 2 || got > LIMIT_REPLY_BYTES)
    {
        kept[0] = '\0';
        return;
    }
    CHECK(kept[got - 1] == '\n');
    kept[got - 1] = '\0';
    CHECK(strlen(kept) == got - 1);                 /* no zero byte inside the reply */
    CHECK(strchr(kept, '\n') == NULL);              /* and no second line */
}

/*
 * Sends a zero-ended line to the test allocator.
 * line: the message. Returns the reply, zero-ended, without its newline.
 */
static const char *send(const char *line)
{
    exchange(&alloc, line, strlen(line), reply);
    return reply;
}

/* Tells whether the last reply is an error message. */
static bool reply_is_error(void)
{
    size_t length = strlen(reply);
    size_t start = strlen(ERROR_START);
    size_t end = strlen(ERROR_END);

    return length > start + end && strncmp(reply, ERROR_START, start) == 0
           && strcmp(reply + length - end, ERROR_END) == 0;
}

/* Tells whether the allocator's state equals the copy in `before`; the work space (machine, draft) is not state. */
static bool state_unchanged(void)
{
    return memcmp(&before, &alloc, offsetof(Allocator, machine)) == 0;
}

/*
 * Sends bytes that must be refused.
 * line: the bytes. length: how many.
 * Returns true when the reply was an error and the allocator's state did not change.
 */
static bool refused_bytes(const char *line, size_t length)
{
    memcpy(&before, &alloc, sizeof(alloc));
    exchange(&alloc, line, length, reply);
    if (!reply_is_error())
    {
        printf("    not refused: %.300s\n    reply: %.200s\n", line, reply);
        return false;
    }
    return state_unchanged();
}

/* Sends a zero-ended line that must be refused; returns as refused_bytes(). */
static bool refused(const char *line)
{
    return refused_bytes(line, strlen(line));
}

/*
 * Sends a line that must be refused with given words.
 * line: zero-ended. words: text that the error message must hold.
 * Returns true when it was refused, nothing changed, and the message holds the words.
 */
static bool refused_saying(const char *line, const char *words)
{
    if (!refused(line))
    {
        return false;
    }
    if (strstr(reply, words) == NULL)
    {
        printf("    wrong words: %.200s\n    wanted: %s\n", reply, words);
        return false;
    }
    return true;
}

/*
 * Copies a line with one part replaced: the work behind swap() and swap_again().
 * out: receives the new line, MANY_BYTES. line: zero-ended. old_part: text that the line holds; its
 * first place is replaced. new_part: what comes instead.
 * Returns out.
 */
static const char *swap_into(char *out, const char *line, const char *old_part, const char *new_part)
{
    const char *at = strstr(line, old_part);
    size_t head;

    CHECK(at != NULL);
    CHECK(strlen(line) + strlen(new_part) < MANY_BYTES);
    if (at == NULL || strlen(line) + strlen(new_part) >= MANY_BYTES)
    {
        return line;
    }
    head = (size_t)(at - line);
    memcpy(out, line, head);
    strcpy(out + head, new_part);
    strcat(out, at + strlen(old_part));
    return out;
}

/* Returns a line with one part replaced (see swap_into). The result lives until the next swap(). */
static const char *swap(const char *line, const char *old_part, const char *new_part)
{
    return swap_into(swapped, line, old_part, new_part);
}

/* Returns a line with one part replaced, for a line that swap() made. */
static const char *swap_again(const char *line, const char *old_part, const char *new_part)
{
    return swap_into(swapped_again, line, old_part, new_part);
}

/* Starts a fresh allocator with the example building. */
static void start_building(void)
{
    alloc_init(&alloc);
    CHECK_TEXT(send(CONFIG), ACK);
}

/*
 * Builds a config message with a number of equal elevators E1, E2, ... in `big`.
 * count: how many elevators. Returns big.
 */
static const char *config_with_elevators(int count)
{
    char one[SMALL_TEXT];
    int i;

    strcpy(big, CONFIG_HEAD);
    for (i = 1; i <= count; i++)
    {
        sprintf(one, "%s{\"id\":\"E%d\",\"floors\":{\"min\":-2,\"max\":20}", i == 1 ? "" : ",", i);
        strcat(big, one);
        strcat(big, E1_REST "}");
    }
    strcat(big, CONFIG_TAIL);
    return big;
}

/*
 * Builds a request message in `big`.
 * id: the request id. time_text: the time as JSON text. src, dst: the floors.
 * Returns big.
 */
static const char *request(const char *id, const char *time_text, int src, int dst)
{
    sprintf(big, "{\"type\":\"request\",\"body\":{\"request_id\":\"%s\",\"time_s\":%s,\"src\":%d,\"dst\":%d}}", id,
            time_text, src, dst);
    return big;
}

/*
 * Builds the response that names an elevator for a request.
 * id: the request id. elevator: the elevator id. Returns a text that lives until the next call.
 */
static const char *response(const char *id, const char *elevator)
{
    static char text[SMALL_TEXT];

    sprintf(text, "{\"type\":\"response\",\"body\":{\"request_id\":\"%s\",\"elevator_id\":\"%s\"}}", id, elevator);
    return text;
}

/* ------------------------------------------------------------------------- */
/* TESTS: every message                                                      */
/* ------------------------------------------------------------------------- */

/* TC-ALC-401: config gets an ack, and the contract's example request R1 is given to E1. */
static void test_tc_alc_401_config_then_request(void)
{
    alloc_init(&alloc);
    CHECK_TEXT(send(CONFIG), ACK);
    CHECK(alloc.configured);
    CHECK_INT(alloc.config.elevator_count, 2);
    CHECK_TEXT(alloc.config.elevators[1].id, "E2");
    CHECK_INT(alloc.config.elevators[1].floors.count, 12);
    CHECK_INT(alloc.config.elevators[0].floors.count, 23);
    CHECK_INT(alloc.config.elevators[0].max_persons, 13);
    CHECK_NUMBER(alloc.config.elevators[1].max_weight_kg, 1600.0);
    CHECK_NUMBER(alloc.config.elevators[0].v_max, 0.8);
    CHECK_NUMBER(alloc.config.elevators[0].accel, 0.3);
    CHECK_NUMBER(alloc.config.elevators[1].door_open_s, 1.8);
    CHECK_NUMBER(alloc.config.elevators[1].door_close_s, 2.2);
    CHECK_NUMBER(alloc.config.elevators[0].boarding_mean_s, 1.2);
    CHECK_NUMBER(alloc.config.elevators[0].boarding_std_s, 0.3);
    CHECK_NUMBER(alloc.config.elevators[0].boarding_min_s, 0.3);
    CHECK(alloc.config.has_lobby);
    CHECK_TEXT(send(REQUEST_R1), RESPONSE_R1_E1);
    CHECK_INT(alloc.requests, 1);
    CHECK_NUMBER(alloc.time_s, 3.1);
}

/* TC-ALC-402: method, service and state get an ack; what they say reaches the allocator. */
static void test_tc_alc_402_method_service_state(void)
{
    start_building();
    CHECK_TEXT(send(METHOD_NEAREST), ACK);
    CHECK_TEXT(send(SERVICE_E2_OUT), ACK);
    CHECK(!alloc.elevators[1].in_service);
    CHECK_TEXT(send(swap(SERVICE_E2_OUT, "false", "true")), ACK);
    CHECK(alloc.elevators[1].in_service);
    CHECK_TEXT(send("{\"type\":\"state\",\"body\":{\"elevator_id\":\"E2\",\"time_s\":2.5,\"floor\":14,"
                    "\"queue\":[17,12,0],\"persons\":3,\"load_kg\":240.5}}"),
               ACK);
    CHECK_INT(alloc.elevators[1].last.floor, 14);
    CHECK_INT(alloc.elevators[1].last.queue_length, 3);
    CHECK_INT(alloc.elevators[1].last.queue_head, 17);
    CHECK_INT(alloc.elevators[1].last.persons, 3);
    CHECK_NUMBER(alloc.elevators[1].last.load_kg, 240.5);
    CHECK_NUMBER(alloc.elevators[1].last.time_s, 2.5);
    CHECK(alloc.elevators[1].last.has_persons);
    CHECK(alloc.elevators[1].last.has_load);
    CHECK_NUMBER(alloc.time_s, 2.5);
    CHECK_TEXT(send(STATE_E1), ACK);
    CHECK_INT(alloc.elevators[0].last.queue_length, 0);
}

/* TC-ALC-403: a state report may come without persons and without load_kg (the contract's optional keys). */
static void test_tc_alc_403_state_without_optional_keys(void)
{
    start_building();
    CHECK_TEXT(send("{\"type\":\"state\",\"body\":{\"queue\":[5],\"floor\":-2,\"time_s\":1,\"elevator_id\":\"E1\"}}"),
               ACK);
    CHECK(!alloc.elevators[0].last.has_persons);
    CHECK(!alloc.elevators[0].last.has_load);
    CHECK_INT(alloc.elevators[0].last.floor, -2);
    CHECK_INT(alloc.elevators[0].last.queue_head, 5);
}

/*
 * Writes the `info` reply the core must give into `expected`.
 * expected: room for LIMIT_REPLY_BYTES. method: the method's name. events, visits: the work counters.
 */
static void expected_info(char *expected, const char *method, long events, long visits)
{
    sprintf(expected,
            "{\"type\":\"info\",\"body\":{\"core\":%d,\"build\":\"%s\",\"method\":\"%s\","
            "\"limits\":{\"elevators\":16,\"floors\":128,\"open_trips\":512,\"line_bytes\":16384,"
            "\"reply_bytes\":4096,\"id_bytes\":31,\"predict_page\":8,\"explain_page\":8},"
            "\"counters\":{\"contradictions\":0,\"early_replays\":0,\"play_overruns\":0,\"events\":%ld,"
            "\"visits\":%ld},\"memory\":{\"allocator_bytes\":%lu,\"free_heap\":null,\"min_free_stack\":null},"
            "\"timing\":{\"last_request_us\":null,\"worst_request_us\":null}}}",
            ALLOC_CORE_VERSION, ALLOC_BUILD_NAME, method, events, visits, (unsigned long)sizeof(Allocator));
}

/*
 * TC-ALC-404: info answers with the core's numbers, before a config too, and exactly in this shape: the
 * method is nearest_elevator before the first config and least_added_time after it (M2b); events and
 * visits are the work of the last request.
 */
static void test_tc_alc_404_info(void)
{
    static char expected[LIMIT_REPLY_BYTES];

    expected_info(expected, "nearest_elevator", 0, 0);
    alloc_init(&alloc);
    CHECK_TEXT(send(INFO), expected);
    start_building();
    CHECK_TEXT(send(REQUEST_R1), RESPONSE_R1_E1);
    CHECK(alloc.counters.events > 0 && alloc.counters.visits > 0);
    expected_info(expected, "least_added_time", alloc.counters.events, alloc.counters.visits);
    CHECK_TEXT(send(INFO), expected);
    CHECK_TEXT(send(" { \"body\" : { } , \"type\" : \"info\" } \r"), expected);
}

/*
 * TC-ALC-405: both methods are taken by name and others refused; explain needs its "from" and a request
 * since the config (M2b; test_lat.c tests explain itself).
 */
static void test_tc_alc_405_methods_and_explain(void)
{
    start_building();
    CHECK(refused_saying("{\"type\":\"explain\",\"body\":{}}", "lacks a key"));
    CHECK(refused_saying("{\"type\":\"explain\",\"body\":{\"from\":0}}", "no request was answered"));
    CHECK_TEXT(send("{\"type\":\"method\",\"body\":{\"name\":\"least_added_time\"}}"), ACK);
    CHECK_TEXT(send("{\"type\":\"method\",\"body\":{\"name\":\"nearest_elevator\"}}"), ACK);
    CHECK(refused_saying("{\"type\":\"method\",\"body\":{\"name\":\"fastest\"}}", "unknown method"));
    CHECK(refused_saying("{\"type\":\"method\",\"body\":{\"name\":\"\"}}", "unknown method"));
    CHECK_TEXT(send(REQUEST_R1), RESPONSE_R1_E1);
    CHECK(strstr(send("{\"type\":\"explain\",\"body\":{\"from\":0}}"), "\"method\":\"nearest_elevator\"") != NULL);
    CHECK(refused_saying("{\"type\":\"explain\",\"body\":{\"from\":1}}", "beyond the last candidate"));
}

/* TC-ALC-406: Nearest elevator through the messages: distance, reported full, out of service. */
static void test_tc_alc_406_nearest_elevator_through_messages(void)
{
    start_building();
    CHECK_TEXT(send("{\"type\":\"method\",\"body\":{\"name\":\"nearest_elevator\"}}"), ACK);
    CHECK_TEXT(send(request("R1", "1.0", 12, 0)), response("R1", "E2"));        /* E2 at 10 is 2 away, E1 12 */
    CHECK_TEXT(send(request("R2", "1.0", 0, 12)), response("R2", "E1"));        /* E1 stands at floor 0 */
    CHECK_TEXT(send(request("R3", "1.0", 5, 0)), response("R3", "E1"));         /* a tie at 5 floors: only E1 stops at 5 */
    CHECK_TEXT(send("{\"type\":\"state\",\"body\":{\"elevator_id\":\"E1\",\"time_s\":2.0,\"floor\":0,\"queue\":[],"
                    "\"persons\":13,\"load_kg\":1040.0}}"),
               ACK);
    CHECK_TEXT(send(request("R4", "2.0", 0, 12)), response("R4", "E2"));        /* E1 is reported full */
    CHECK_TEXT(send(request("R5", "2.0", 0, 7)), response("R5", "E1"));         /* full, but the only candidate */
    CHECK_TEXT(send("{\"type\":\"state\",\"body\":{\"elevator_id\":\"E1\",\"time_s\":3.0,\"floor\":0,\"queue\":[],"
                    "\"persons\":2,\"load_kg\":920.5}}"),
               ACK);
    CHECK_TEXT(send(request("R6", "3.0", 0, 12)), response("R6", "E2"));        /* 920.5 + 80 is above 1000 */
    CHECK_TEXT(send("{\"type\":\"state\",\"body\":{\"elevator_id\":\"E1\",\"time_s\":4.0,\"floor\":0,\"queue\":[]}}"),
               ACK);
    CHECK_TEXT(send(request("R7", "4.0", 0, 12)), response("R7", "E1"));        /* no numbers: not full */
    CHECK_TEXT(send(swap(SERVICE_E2_OUT, "0.0", "5.0")), ACK);
    CHECK_TEXT(send(request("R8", "5.0", 12, 0)), response("R8", "E1"));        /* E2 is out of service */
    CHECK_TEXT(send(swap(swap_again(SERVICE_E2_OUT, "E2", "E1"), "0.0", "6.0")), ACK);
    CHECK(refused_saying(request("R9", "6.0", 12, 0), "no elevator in service"));
    CHECK_INT(alloc.requests, 8);
}

/* TC-ALC-407: a new config resets everything, and a refused config keeps the building that was there. */
static void test_tc_alc_407_config_resets_and_bad_config_keeps(void)
{
    start_building();
    CHECK_TEXT(send(SERVICE_E2_OUT), ACK);
    CHECK_TEXT(send(swap(STATE_E1, "\"floor\":0", "\"floor\":15")), ACK);
    CHECK_TEXT(send(REQUEST_R1), RESPONSE_R1_E1);
    CHECK(refused(swap(CONFIG, "\"seed\":42", "\"seed\":4.2")));
    CHECK(refused(config_with_elevators(LIMIT_ELEVATORS + 1)));
    CHECK_INT(alloc.requests, 1);
    CHECK(!alloc.elevators[1].in_service);
    CHECK_TEXT(send(CONFIG), ACK);
    CHECK_INT(alloc.requests, 0);
    CHECK_NUMBER(alloc.time_s, 0.0);
    CHECK(alloc.elevators[1].in_service);
    CHECK_INT(alloc.elevators[0].last.floor, 0);
    CHECK_TEXT(send(request("R1", "0", 12, 0)), response("R1", "E2"));
}

/* ------------------------------------------------------------------------- */
/* TESTS: the validation rules V1 to V12                                     */
/* ------------------------------------------------------------------------- */

/* TC-ALC-408: rule V1: one JSON object per line and nothing after it; one trailing carriage return is fine. */
static void test_tc_alc_408_v1_one_json_object_per_line(void)
{
    static const char *const BAD[] = {
        "",
        " ",
        "\r",
        "hello",
        "null",
        "42",
        "\"info\"",
        "[]",
        "[{\"type\":\"info\",\"body\":{}}]",
        "{",
        "}",
        "{}",
        "{\"type\":\"info\",\"body\":{}",
        "{\"type\":\"info\",\"body\":{}}}",
        "{\"type\":\"info\",\"body\":{}} {\"type\":\"info\",\"body\":{}}",
        "{\"type\":\"info\",\"body\":{}}{\"type\":\"info\",\"body\":{}}",
        "{\"type\":\"info\",\"body\":{}} x",
        "{\"type\":\"info\",\"body\":{}},",
        "{\"type\" \"info\",\"body\":{}}",
        "{\"type\":\"info\" \"body\":{}}",
        "{\"type\":\"info\",\"body\":{},}",
        "{,\"type\":\"info\",\"body\":{}}",
        "{\"type\":\"info\",,\"body\":{}}",
        "{\"type\":\"info\";\"body\":{}}",
        "{'type':'info','body':{}}",
        "{type:\"info\",body:{}}",
        "{\"type\":\"info\",\"body\":{}} // a comment",
        "{\"type\":\"info\",\"body\":{}",
        "{\"type\":\"info\",\"body\":{}]",
        "{\"type\":\"info\",\"body\":{]}",
        "{\"type\":\"info",
        "\xEF\xBB\xBF{\"type\":\"info\",\"body\":{}}",
        NULL};
    int i;

    start_building();
    for (i = 0; BAD[i] != NULL; i++)
    {
        CHECK(refused(BAD[i]));
    }
    CHECK(refused(swap(REQUEST_R1, "\"src\":0,", "\"src\":0")));        /* a missing comma inside a body */
    CHECK(refused(swap(REQUEST_R1, "\"src\":0", "\"src\" 0")));         /* a missing colon inside a body */
    CHECK(refused(swap(REQUEST_R1, "\"dst\":7", "\"dst\":7,")));        /* a comma too many */
    CHECK(refused(swap(STATE_E1, "[]", "[1,]")));
    CHECK(refused(swap(STATE_E1, "[]", "[,1]")));
    CHECK(refused(swap(STATE_E1, "[]", "[1 2]")));
    CHECK(refused(swap(STATE_E1, "[]", "[1")));
    CHECK(refused(swap(STATE_E1, "[]", "{}")));
    CHECK(refused(swap(REQUEST_R1, "\"src\":0", "\"src\":zero")));      /* a bare word where a number is due */
    CHECK(refused(swap(REQUEST_R1, "\"src\":0", "\"src\":\"0\"")));     /* a string where a number is due */
    CHECK(refused(swap(REQUEST_R1, "\"R1\"", "17")));                   /* a number where a string is due */
    CHECK(refused(swap(REQUEST_R1, "\"src\":0", "\"src\":[0]")));
    CHECK(refused(swap(REQUEST_R1, "\"src\":0", "\"src\":{}")));
    CHECK(refused(swap(REQUEST_R1, "\"src\":0", "\"src\":")));
    CHECK(strstr(send("{\"type\":\"info\",\"body\":{}}\r"), "\"type\":\"info\"") != NULL);    /* one trailing \r */
    CHECK_TEXT(send("  \t{ \"type\" :\t\"request\" , \"body\" : { \"request_id\" : \"R1\" , \"time_s\" : 3.1 , "
                    "\"src\" : 0 , \"dst\" : 7 } }  \r"),
               RESPONSE_R1_E1);
}

/* TC-ALC-409: rule V2: the line's object has exactly the keys type (a string) and body (an object). */
static void test_tc_alc_409_v2_type_and_body(void)
{
    static const char *const BAD[] = {
        "{\"type\":\"info\"}",
        "{\"body\":{}}",
        "{\"type\":\"info\",\"body\":{},\"extra\":1}",
        "{\"id\":7,\"type\":\"info\",\"body\":{}}",
        "{\"type\":\"info\",\"type\":\"info\",\"body\":{}}",
        "{\"type\":\"info\",\"body\":{},\"body\":{}}",
        "{\"type\":7,\"body\":{}}",
        "{\"type\":null,\"body\":{}}",
        "{\"type\":[\"info\"],\"body\":{}}",
        "{\"type\":\"info\",\"body\":[]}",
        "{\"type\":\"info\",\"body\":null}",
        "{\"type\":\"info\",\"body\":\"{}\"}",
        "{\"type\":\"info\",\"body\":0}",
        "{\"Type\":\"info\",\"body\":{}}",
        "{\"type\":\"info\",\"Body\":{}}",
        "{\"type\":\"\",\"body\":{}}",
        "{\"type\":\"Info\",\"body\":{}}",
        "{\"type\":\"infos\",\"body\":{}}",
        "{\"type\":\"inf\",\"body\":{}}",
        "{\"type\":\"ping\",\"body\":{}}",
        "{\"type\":\"response\",\"body\":{\"request_id\":\"R1\",\"elevator_id\":\"E1\"}}",
        "{\"type\":\"ack\",\"body\":{}}",
        "{\"type\":\"in\\u0066o\",\"body\":{}}",
        NULL};
    int i;

    start_building();
    for (i = 0; BAD[i] != NULL; i++)
    {
        CHECK(refused(BAD[i]));
    }
    CHECK(refused_saying("{\"type\":\"ping\",\"body\":{}}", "unknown message type"));
    CHECK_TEXT(send("{\"body\":{\"request_id\":\"R1\",\"time_s\":3.1,\"src\":0,\"dst\":7},\"type\":\"request\"}"),
               RESPONSE_R1_E1);                                         /* body before type is the same message */
}

/* TC-ALC-410: rule V3: in every body no unknown key, no missing required key and no key twice. */
static void test_tc_alc_410_v3_keys_of_every_body(void)
{
    static const char *const REQUIRED_IN_CONFIG[] = {
        "\"seed\":42,",
        "\"name\":\"Ariel Tower\",",
        "\"floors\":{\"min\":-2,\"max\":20},",
        "\"id\":\"E1\",",
        "\"initial_floor\":0,",
        "\"max_weight_kg\":1000,",
        "\"max_persons\":13,",
        "\"door_open_s\":2.0,",
        "\"door_close_s\":2.5,",
        "\"max_speed_floors_per_s\":0.8,",
        "\"acceleration_floors_per_s2\":0.3,",
        "\"mean\":1.2,",
        "\"std\":0.3,",
        "\"min\":-2,",
        ",\"boarding_time_s\":{\"mean\":1.2,\"std\":0.3,\"min\":0.3}",
        ",\"min\":0.3",
        ",\"max\":20",
        NULL};
    static const char *const OPTIONAL_IN_CONFIG[] = {
        "\"address\":\"1 Science Park, Ariel\",",
        "\"building_type\":\"office\",",
        "\"lobby_floor\":0,",
        "\"occupants\":900,",
        ",\"timezone\":\"Asia/Jerusalem\"",
        "\"metadata\":{\"building_type\":\"office\",\"lobby_floor\":0,\"occupants\":900,"
        "\"timezone\":\"Asia/Jerusalem\"},",
        NULL};
    static const char *const REQUIRED_ELSEWHERE[] = {
        "\"elevator_id\":\"E1\",", "\"time_s\":3.1,", "\"floor\":0,", "\"queue\":[],", NULL};
    static const char *const IN_REQUEST[] = {"\"request_id\":\"R1\",", "\"time_s\":3.1,", "\"src\":0,", ",\"dst\":7",
                                             NULL};
    static const char *const IN_SERVICE[] = {"\"elevator_id\":\"E2\",", "\"time_s\":0.0,", ",\"in_service\":false",
                                             NULL};
    static char doubled[2 * SMALL_TEXT];
    int i;

    start_building();
    for (i = 0; REQUIRED_IN_CONFIG[i] != NULL; i++)                     /* a required key is missing */
    {
        CHECK(refused(swap(CONFIG, REQUIRED_IN_CONFIG[i], "")));
    }
    CHECK(refused(swap(CONFIG, "\"elevators\":[", "\"machines\":[")));     /* `elevators` is missing, an unknown key came */
    for (i = 0; OPTIONAL_IN_CONFIG[i] != NULL; i++)                     /* an optional key may be missing */
    {
        CHECK_TEXT(send(swap(CONFIG, OPTIONAL_IN_CONFIG[i], "")), ACK);
    }
    CHECK_TEXT(send(swap(CONFIG, "\"timezone\":\"Asia/Jerusalem\"", "\"notes\":\"quiet at night\"")), ACK);
    for (i = 0; REQUIRED_IN_CONFIG[i] != NULL; i++)                     /* a key comes twice */
    {
        strcpy(doubled, REQUIRED_IN_CONFIG[i]);
        strcat(doubled, REQUIRED_IN_CONFIG[i]);
        CHECK(refused(swap(CONFIG, REQUIRED_IN_CONFIG[i], doubled)));
    }
    for (i = 0; OPTIONAL_IN_CONFIG[i] != NULL; i++)
    {
        strcpy(doubled, OPTIONAL_IN_CONFIG[i]);
        strcat(doubled, OPTIONAL_IN_CONFIG[i]);
        CHECK(refused(swap(CONFIG, OPTIONAL_IN_CONFIG[i], doubled)));
    }
    CHECK(refused(swap(CONFIG, "\"seed\":42,", "\"seed\":42,\"version\":1,")));         /* unknown keys, each level */
    CHECK(refused(swap(CONFIG, "\"name\":", "\"owner\":\"x\",\"name\":")));
    CHECK(refused(swap(CONFIG, "\"lobby_floor\":0,", "\"lobby_floor\":0,\"lobby\":0,")));
    CHECK(refused(swap(CONFIG, "\"initial_floor\":0,", "\"initial_floor\":0,\"speed\":1,")));
    CHECK(refused(swap(CONFIG, "\"std\":0.3,", "\"std\":0.3,\"max\":9,")));
    CHECK(refused(swap(CONFIG, "{\"min\":-2,\"max\":20}", "{\"min\":-2,\"max\":20,\"step\":1}")));
    CHECK(refused(swap(CONFIG, "\"seed\":42,", "\"seed\":42,\"\":1,")));
    CHECK(refused_saying(swap(CONFIG, "\"seed\":42,", "\"seed\":42,\"Seed\":1,"), "not allowed"));
    CHECK(refused_saying(swap(CONFIG, "\"seed\":42,", ""), "lacks a key"));
    CHECK(refused_saying(swap(CONFIG, "\"seed\":42,", "\"seed\":42,\"seed\":42,"), "twice"));

    for (i = 0; REQUIRED_ELSEWHERE[i] != NULL; i++)                     /* state */
    {
        CHECK(refused(swap(STATE_E1, REQUIRED_ELSEWHERE[i], "")));
        strcpy(doubled, REQUIRED_ELSEWHERE[i]);
        strcat(doubled, REQUIRED_ELSEWHERE[i]);
        CHECK(refused(swap(STATE_E1, REQUIRED_ELSEWHERE[i], doubled)));
    }
    CHECK(refused(swap(STATE_E1, "\"persons\":0,", "\"persons\":0,\"persons\":0,")));
    CHECK(refused(swap(STATE_E1, ",\"load_kg\":0.0", ",\"load_kg\":0.0,\"load_kg\":0.0")));
    CHECK(refused(swap(STATE_E1, "\"persons\":0,", "\"doors\":\"open\",")));
    for (i = 0; IN_REQUEST[i] != NULL; i++)                             /* request */
    {
        CHECK(refused(swap(REQUEST_R1, IN_REQUEST[i], "")));
        strcpy(doubled, IN_REQUEST[i]);
        strcat(doubled, IN_REQUEST[i]);
        CHECK(refused(swap(REQUEST_R1, IN_REQUEST[i], doubled)));
    }
    CHECK(refused(swap(REQUEST_R1, "\"src\":0,", "\"src\":0,\"weight_kg\":80,")));
    CHECK(refused(swap(REQUEST_R1, "\"src\":0,", "\"src\":0,\"elevator_id\":\"E1\",")));
    for (i = 0; IN_SERVICE[i] != NULL; i++)                             /* service */
    {
        CHECK(refused(swap(SERVICE_E2_OUT, IN_SERVICE[i], "")));
        strcpy(doubled, IN_SERVICE[i]);
        strcat(doubled, IN_SERVICE[i]);
        CHECK(refused(swap(SERVICE_E2_OUT, IN_SERVICE[i], doubled)));
    }
    CHECK(refused(swap(SERVICE_E2_OUT, "\"time_s\":0.0,", "\"time_s\":0.0,\"why\":\"fire\",")));
    CHECK(refused("{\"type\":\"method\",\"body\":{}}"));                /* method */
    CHECK(refused("{\"type\":\"method\",\"body\":{\"name\":\"nearest_elevator\",\"name\":\"nearest_elevator\"}}"));
    CHECK(refused("{\"type\":\"method\",\"body\":{\"name\":\"nearest_elevator\",\"seed\":1}}"));
    CHECK(refused("{\"type\":\"info\",\"body\":{\"verbose\":true}}"));  /* info takes an empty body */
    CHECK_TEXT(send(REQUEST_R1), RESPONSE_R1_E1);
}

/* TC-ALC-411: rule V4: a whole number has no fraction and no exponent, and lies in its named range. */
static void test_tc_alc_411_v4_whole_numbers(void)
{
    static const char *const NOT_WHOLE[] = {"0.0", "0.5", "1e0", "0e0", "1E1", "-0.0", "0.", "00", "+0", NULL};
    char src[SMALL_TEXT];
    int i;

    start_building();
    for (i = 0; NOT_WHOLE[i] != NULL; i++)
    {
        sprintf(src, "\"src\":%s", NOT_WHOLE[i]);
        CHECK(refused(swap(REQUEST_R1, "\"src\":0", src)));
    }
    CHECK(refused_saying(swap(REQUEST_R1, "\"src\":0", "\"src\":0.0"), JSON_ERR_WHOLE));
    CHECK(refused(swap(REQUEST_R1, "\"dst\":7", "\"dst\":7.0")));
    CHECK(refused(swap(STATE_E1, "\"floor\":0", "\"floor\":0.0")));
    CHECK(refused(swap(STATE_E1, "[]", "[1,2.0]")));
    CHECK(refused(swap(STATE_E1, "\"persons\":0", "\"persons\":0.0")));
    CHECK(refused(swap(STATE_E1, "\"persons\":0", "\"persons\":-1")));
    CHECK(refused(swap(STATE_E1, "\"persons\":0", "\"persons\":1000000001")));
    CHECK(refused(swap(CONFIG, "\"seed\":42", "\"seed\":42.0")));
    CHECK(refused(swap(CONFIG, "\"seed\":42", "\"seed\":4e1")));
    CHECK(refused(swap(CONFIG, "\"seed\":42", "\"seed\":9007199254740993")));       /* a double cannot hold it */
    CHECK(refused(swap(CONFIG, "\"max_persons\":13", "\"max_persons\":13.5")));
    CHECK(refused(swap(CONFIG, "\"max_persons\":13", "\"max_persons\":0")));        /* at least one person */
    CHECK(refused(swap(CONFIG, "\"max_persons\":13", "\"max_persons\":1000000001")));
    CHECK(refused(swap(CONFIG, "\"initial_floor\":0", "\"initial_floor\":0.0")));
    CHECK(refused(swap(CONFIG, "\"lobby_floor\":0", "\"lobby_floor\":0.0")));
    CHECK(refused(swap(CONFIG, "\"occupants\":900", "\"occupants\":9e2")));
    CHECK(refused(swap(CONFIG, "\"occupants\":900", "\"occupants\":-1")));
    CHECK(refused(swap(CONFIG, "{\"min\":-2,\"max\":20}", "{\"min\":-2.0,\"max\":20}")));
    CHECK(refused(swap(CONFIG, "[0,10,11", "[0,10.0,11")));
    CHECK(refused_saying(swap(REQUEST_R1, "\"src\":0", "\"src\":256"), JSON_ERR_RANGE));    /* floors: -256 to 255 */
    CHECK(refused(swap(REQUEST_R1, "\"dst\":7", "\"dst\":-257")));
    CHECK(refused(swap(REQUEST_R1, "\"src\":0", "\"src\":99999999999999999999")));
    CHECK(refused(swap(STATE_E1, "\"floor\":0", "\"floor\":256")));
    CHECK(refused(swap(STATE_E1, "[]", "[7,-257]")));
    CHECK_TEXT(send(swap(CONFIG, "\"seed\":42", "\"seed\":-9007199254740991")), ACK);       /* the ends are allowed */
    CHECK_TEXT(send(swap(CONFIG, "\"max_persons\":13", "\"max_persons\":1000000000")), ACK);
    CHECK_TEXT(send(swap(CONFIG, "\"occupants\":900", "\"occupants\":0")), ACK);
    CHECK_TEXT(send(swap(STATE_E1, "[]", "[255,-256,-0]")), ACK);
    CHECK_TEXT(send(swap(STATE_E1, "\"floor\":0", "\"floor\":-256")), ACK);
    CHECK_TEXT(send(swap(STATE_E1, "\"persons\":0", "\"persons\":1000000000")), ACK);
}

/* TC-ALC-412: rule V5: a number is finite and inside its named range. */
static void test_tc_alc_412_v5_numbers_in_their_ranges(void)
{
    static const char *const NOT_A_TIME[] = {"NaN",  "nan",    "Infinity", "-Infinity", "inf",        "1e999", "-1e999",
                                             "-0.1", "-1e-30", "1e9999",   "1.0e10",    "1000000001", "03.1",  ".5",
                                             "5.",   "+1",     "0x10",     "1e",        "1e+",        "--1",   "1_000",
                                             "1,5",  "\"3.1\"", "true",    "null",      NULL};
    static const char *const KEYS_ABOVE_ZERO[] = {"\"max_weight_kg\":1000", "\"max_speed_floors_per_s\":0.8",
                                                  "\"acceleration_floors_per_s2\":0.3", "\"mean\":1.2", NULL};
    static const char *const KEYS_FROM_ZERO[] = {"\"door_open_s\":2.0", "\"door_close_s\":2.5", "\"std\":0.3",
                                                 "\"min\":0.3", NULL};
    static const char *const BAD_ABOVE_ZERO[] = {"0", "0.0", "-1", "1e-7", "1e10", "1e999", "NaN", "null", NULL};
    static const char *const BAD_FROM_ZERO[] = {"-0.5", "-1e-9", "1e7", "1e999", "Infinity", "null", NULL};
    static char part[2 * SMALL_TEXT];   /* static: a key and a value together; too big for the stack */
    char key[SMALL_TEXT];
    int i;
    int k;

    start_building();
    for (i = 0; NOT_A_TIME[i] != NULL; i++)
    {
        sprintf(part, "\"time_s\":%s", NOT_A_TIME[i]);
        CHECK(refused(swap(REQUEST_R1, "\"time_s\":3.1", part)));
        CHECK(refused(swap(STATE_E1, "\"time_s\":3.1", part)));
        CHECK(refused(swap(SERVICE_E2_OUT, "\"time_s\":0.0", part)));
    }
    for (k = 0; KEYS_ABOVE_ZERO[k] != NULL; k++)
    {
        strcpy(key, KEYS_ABOVE_ZERO[k]);
        *(strchr(key, ':') + 1) = '\0';                                 /* keeps the key and its colon */
        for (i = 0; BAD_ABOVE_ZERO[i] != NULL; i++)
        {
            sprintf(part, "%s%s", key, BAD_ABOVE_ZERO[i]);
            CHECK(refused(swap(CONFIG, KEYS_ABOVE_ZERO[k], part)));
        }
        sprintf(part, "%s0.000001", key);                               /* the smallest value of these ranges */
        CHECK_TEXT(send(swap(swap_again(CONFIG, "\"min\":0.3", "\"min\":0"), KEYS_ABOVE_ZERO[k], part)), ACK);
    }
    for (k = 0; KEYS_FROM_ZERO[k] != NULL; k++)
    {
        strcpy(key, KEYS_FROM_ZERO[k]);
        *(strchr(key, ':') + 1) = '\0';
        for (i = 0; BAD_FROM_ZERO[i] != NULL; i++)
        {
            sprintf(part, "%s%s", key, BAD_FROM_ZERO[i]);
            CHECK(refused(swap(CONFIG, KEYS_FROM_ZERO[k], part)));
        }
        sprintf(part, "%s0", key);
        CHECK_TEXT(send(swap(CONFIG, KEYS_FROM_ZERO[k], part)), ACK);
    }
    CHECK(refused(swap(STATE_E1, "\"load_kg\":0.0", "\"load_kg\":-0.5")));
    CHECK(refused(swap(STATE_E1, "\"load_kg\":0.0", "\"load_kg\":1e10")));
    CHECK(refused(swap(STATE_E1, "\"load_kg\":0.0", "\"load_kg\":null")));
    CHECK_TEXT(send(CONFIG), ACK);
    CHECK_TEXT(send(swap(STATE_E1, "\"time_s\":3.1", "\"time_s\":0")), ACK);                /* both ends of a time */
    CHECK_TEXT(send(swap(STATE_E1, "\"time_s\":3.1", "\"time_s\":1E+9")), ACK);
    CHECK_NUMBER(alloc.time_s, 1e9);
    CHECK_TEXT(send(swap(STATE_E1, "\"time_s\":3.1", "\"time_s\":1000000000.0")), ACK);
    CHECK(refused(swap(STATE_E1, "\"time_s\":3.1", "\"time_s\":1000000000.0000002")));
    CHECK_TEXT(send(CONFIG), ACK);
    CHECK_TEXT(send(swap(REQUEST_R1, "3.1", "3.0999999999999996")), RESPONSE_R1_E1);        /* full precision is kept */
    CHECK_NUMBER(alloc.time_s, 3.0999999999999996);
    CHECK(alloc.time_s != 3.1);
}

/* TC-ALC-413: rule V6: true and false are spelled exactly; nothing else stands for them. */
static void test_tc_alc_413_v6_true_false_null(void)
{
    static const char *const NOT_BOOL[] = {"True", "FALSE", "tru",    "falsey", "truefalse", "0",
                                           "1",    "null",  "\"true\"", "t",     "yes",       "[true]", NULL};
    char part[SMALL_TEXT];
    int i;

    start_building();
    for (i = 0; NOT_BOOL[i] != NULL; i++)
    {
        sprintf(part, "\"in_service\":%s", NOT_BOOL[i]);
        CHECK(refused(swap(SERVICE_E2_OUT, "\"in_service\":false", part)));
    }
    CHECK(refused(swap(STATE_E1, "\"persons\":0", "\"persons\":null")));        /* null is not a missing key */
    CHECK(refused(swap(STATE_E1, "\"queue\":[]", "\"queue\":null")));
    CHECK(refused(swap(CONFIG, "\"address\":\"1 Science Park, Ariel\"", "\"address\":null")));
    CHECK(refused(swap(CONFIG, "\"lobby_floor\":0", "\"lobby_floor\":null")));
    CHECK(refused(swap(REQUEST_R1, "\"R1\"", "true")));
    CHECK(alloc.elevators[1].in_service);
    CHECK_TEXT(send(swap(SERVICE_E2_OUT, "false", " false ")), ACK);
    CHECK(!alloc.elevators[1].in_service);
    CHECK_TEXT(send(swap(SERVICE_E2_OUT, "false", "\ttrue")), ACK);
    CHECK(alloc.elevators[1].in_service);
}

/* TC-ALC-414: rule V7: an id is 1 to 31 bytes without quote, backslash or control byte; it comes back as it came. */
static void test_tc_alc_414_v7_ids(void)
{
    static const char ID_31[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ01234";
    static const char ID_32[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ012345";
    static const char ID_40[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789ABCD";
    static const char *const BAD_IDS[] = {"",          "R\\\"1",    "R\\\\1",   "R\\n1", "R\\u00311", "R\\/1", "\\",
                                          "R\t1",      "R\x01" "1", "R\x1F",    "R\r1",  "\x7F\x1F",  NULL};
    static const char *const ODD_IDS[] = {"R 1",  " ",   "r1",   "~",          "R1~2",  "R1~2~", "{}",    "[1,2]",
                                          "null", "0",   "'",    "R/1",        "a:b,c", "\x7F",  "\xD7\xA2\xD7\x9C\xD7\x99",
                                          "\xF0\x9F\x9B\x97", NULL};
    static char zero_inside[SMALL_TEXT];
    char part[SMALL_TEXT];
    size_t length;
    int i;

    CHECK_INT(strlen(ID_31), LIMIT_ID_BYTES);
    start_building();
    for (i = 0; BAD_IDS[i] != NULL; i++)
    {
        sprintf(part, "\"%s\"", BAD_IDS[i]);
        CHECK(refused(swap(REQUEST_R1, "\"R1\"", part)));
        CHECK(refused(swap(STATE_E1, "\"E1\"", part)));
        CHECK(refused(swap(SERVICE_E2_OUT, "\"E2\"", part)));
        CHECK(refused(swap(CONFIG, "\"id\":\"E1\"", swap_again("\"id\":X", "X", part))));
    }
    CHECK(refused(request(ID_32, "3.1", 0, 7)));
    CHECK(refused(request(ID_40, "3.1", 0, 7)));
    CHECK(refused(swap(CONFIG, "\"id\":\"E1\"", "\"id\":\"ABCDEFGHIJKLMNOPQRSTUVWXYZ012345\"")));
    CHECK(refused(swap(CONFIG, "\"id\":\"E1\"", "\"id\":\"E\"1\"")));           /* a quote ends the id early */
    CHECK(refused(swap(REQUEST_R1, "\"R1\"", "\"R\"1\"")));
    CHECK(refused(swap(REQUEST_R1, "\"R1\"", "\"R1")));
    strcpy(zero_inside, REQUEST_R1);                                            /* a zero byte inside the id */
    length = strlen(zero_inside);
    *strchr(zero_inside, '1') = '\0';
    CHECK(refused_bytes(zero_inside, length));
    strcpy(zero_inside, REQUEST_R1);                                            /* a zero byte between two keys */
    *strchr(zero_inside, ',') = '\0';
    CHECK(refused_bytes(zero_inside, length));
    strcpy(zero_inside, REQUEST_R1);                                            /* a zero byte behind the object */
    CHECK(refused_bytes(zero_inside, length + 1));
    CHECK(refused(swap(CONFIG, "Ariel Tower", "Ariel\tTower")));               /* a raw control byte: not JSON */
    CHECK(refused(swap(CONFIG, "\"name\":\"Ariel Tower\"", "\"name\":\"\"")));  /* the contract wants a name */
    CHECK(refused(swap(CONFIG, "\"office\"", "\"castle\"")));                   /* not one of the contract's types */
    CHECK(refused(swap(CONFIG, "\"office\"", "\"\"")));

    for (i = 0; ODD_IDS[i] != NULL; i++)                                        /* odd, but allowed: copied back */
    {
        CHECK_TEXT(send(CONFIG), ACK);
        CHECK_TEXT(send(request(ODD_IDS[i], "3.1", 0, 7)), response(ODD_IDS[i], "E1"));
        sprintf(part, "\"id\":\"%s\"", ODD_IDS[i]);
        CHECK_TEXT(send(swap(CONFIG, "\"id\":\"E1\"", part)), ACK);
        CHECK_TEXT(send(REQUEST_R1), response("R1", ODD_IDS[i]));
        CHECK_TEXT(send(swap_again(swap(STATE_E1, "\"E1\"", "\"X\""), "X", ODD_IDS[i])), ACK);
    }
    CHECK_TEXT(send(swap(CONFIG, "\"id\":\"E1\"", "\"id\":\"ABCDEFGHIJKLMNOPQRSTUVWXYZ01234\"")), ACK);
    CHECK_TEXT(send(request(ID_31, "3.1", 0, 7)), response(ID_31, ID_31));      /* 31 bytes: the longest id */
    CHECK_TEXT(send(swap(CONFIG, "Ariel Tower", "\xD7\x9E\xD7\x92\xD7\x93\xD7\x9C / tower #2 {x}")), ACK);
    CHECK_TEXT(send(swap(CONFIG, "\"address\":\"1 Science Park, Ariel\"", "\"address\":\"\"")), ACK);
    CHECK_TEXT(send(swap(CONFIG, "\"office\"", "\"hospital\"")), ACK);
    CHECK_TEXT(send(swap(CONFIG, "\"office\"", "\"mixed\"")), ACK);
}

/* TC-ALC-415: rule V8: a line of 16,383 bytes is read; one byte more is "line too long". */
static void test_tc_alc_415_v8_longest_line(void)
{
    size_t length = strlen(CONFIG);

    start_building();
    memset(big, ' ', sizeof(big));
    memcpy(big, CONFIG, length);
    exchange(&alloc, big, LIMIT_LINE_BYTES - 1, reply);                 /* the newline is the 16,384th byte */
    CHECK_TEXT(reply, ACK);
    CHECK(refused_bytes(big, LIMIT_LINE_BYTES));
    CHECK(strstr(reply, "line too long") != NULL);
    CHECK(refused_bytes(big, LIMIT_LINE_BYTES + 1));
    CHECK(refused_bytes(big, sizeof(big)));
    memset(big, 'x', sizeof(big));                                      /* long and not JSON at all */
    CHECK(refused_bytes(big, LIMIT_LINE_BYTES - 1));
    CHECK(strstr(reply, "line too long") == NULL);
    CHECK(refused_bytes(big, LIMIT_LINE_BYTES));
    CHECK(strstr(reply, "line too long") != NULL);
    memset(big, '[', sizeof(big));                                      /* deep nesting costs no stack */
    CHECK(refused_bytes(big, LIMIT_LINE_BYTES - 1));
    strcpy(big, "{\"type\":\"info\",\"body\":");
    length = strlen(big);
    memset(big + length, '{', sizeof(big) - length);
    CHECK(refused_bytes(big, LIMIT_LINE_BYTES - 1));
    CHECK_TEXT(send(REQUEST_R1), RESPONSE_R1_E1);
}

/* TC-ALC-416: rule V9: config comes first; a message for an elevator that does not exist is refused. */
static void test_tc_alc_416_v9_config_first_and_unknown_elevator(void)
{
    alloc_init(&alloc);
    CHECK(refused_saying(REQUEST_R1, "config must come first"));
    CHECK(refused_saying(STATE_E1, "config must come first"));
    CHECK(refused_saying(SERVICE_E2_OUT, "config must come first"));
    CHECK(refused_saying(METHOD_NEAREST, "config must come first"));
    CHECK(!alloc.configured);
    CHECK(refused(swap(CONFIG, "\"seed\":42", "\"seed\":true")));       /* a refused config is not a config */
    CHECK(refused_saying(REQUEST_R1, "config must come first"));
    CHECK_TEXT(send(CONFIG), ACK);
    CHECK(refused_saying(swap(STATE_E1, "\"E1\"", "\"E3\""), "unknown elevator"));
    CHECK(refused_saying(swap(STATE_E1, "\"E1\"", "\"e1\""), "unknown elevator"));
    CHECK(refused_saying(swap(STATE_E1, "\"E1\"", "\"E1 \""), "unknown elevator"));
    CHECK(refused_saying(swap(STATE_E1, "\"E1\"", "\"E\""), "unknown elevator"));
    CHECK(refused_saying(swap(SERVICE_E2_OUT, "\"E2\"", "\"E22\""), "unknown elevator"));
    CHECK_TEXT(send(REQUEST_R1), RESPONSE_R1_E1);
}

/* TC-ALC-417: rule V10: time_s never goes back, in any mix of state, service and request. */
static void test_tc_alc_417_v10_time_never_goes_back(void)
{
    start_building();
    CHECK_TEXT(send(swap(STATE_E1, "3.1", "10.0")), ACK);
    CHECK(refused_saying(swap(STATE_E1, "3.1", "9.999999999"), "time_s goes back"));
    CHECK(refused_saying(REQUEST_R1, "time_s goes back"));
    CHECK(refused_saying(SERVICE_E2_OUT, "time_s goes back"));
    CHECK_TEXT(send(swap(swap_again(STATE_E1, "E1", "E2"), "3.1", "10.0")), ACK);   /* the same instant is fine */
    CHECK_TEXT(send(swap(SERVICE_E2_OUT, "0.0", "10")), ACK);
    CHECK_TEXT(send(request("R1", "10.0", 0, 7)), response("R1", "E1"));
    CHECK_TEXT(send(request("R2", "10.5", 0, 7)), response("R2", "E1"));
    CHECK(refused_saying(swap(STATE_E1, "3.1", "10.4999"), "time_s goes back"));
    CHECK(refused_saying(swap(SERVICE_E2_OUT, "0.0", "10.4999"), "time_s goes back"));
    CHECK_NUMBER(alloc.time_s, 10.5);
    CHECK_TEXT(send(CONFIG), ACK);                                      /* a new config starts the clock again */
    CHECK_TEXT(send(REQUEST_R1), RESPONSE_R1_E1);
}

/* TC-ALC-418: rule V11: contract rules 1 to 5 and 7 on a config, rule 6 on a request. */
static void test_tc_alc_418_v11_contract_rules(void)
{
    start_building();
    CHECK(refused_saying(swap(CONFIG, "\"id\":\"E2\"", "\"id\":\"E1\""), "rule 1"));
    CHECK(refused_saying(swap(CONFIG, E1_FLOORS, "\"id\":\"E1\",\"floors\":{\"min\":-2,\"max\":21}"), "rule 2"));
    CHECK(refused_saying(swap(CONFIG, "[0,10,11", "[-3,0,10,11"), "rule 2"));
    CHECK(refused_saying(swap(CONFIG, "\"initial_floor\":10", "\"initial_floor\":9"), "rule 3"));
    CHECK(refused_saying(swap(CONFIG, "\"initial_floor\":0", "\"initial_floor\":21"), "rule 3"));
    CHECK(refused_saying(swap(CONFIG, "{\"min\":-2,\"max\":20}", "{\"min\":20,\"max\":-2}"), "rule 4"));
    CHECK(refused_saying(swap(CONFIG, E1_FLOORS, "\"id\":\"E1\",\"floors\":{\"min\":1,\"max\":0}"), "rule 4"));
    CHECK(refused_saying(swap(CONFIG, "\"min\":0.3", "\"min\":1.3"), "rule 5"));
    CHECK(refused_saying(swap(CONFIG, "\"lobby_floor\":0", "\"lobby_floor\":21"), "rule 7"));
    CHECK(refused_saying(swap(CONFIG, "\"lobby_floor\":0", "\"lobby_floor\":-3"), "rule 7"));
    CHECK(refused(swap(CONFIG, "[0,10,11", "[0,10,10,11")));            /* the contract: no floor twice */
    CHECK(refused(swap(CONFIG, "[0,10,11,12,13,14,15,16,17,18,19,20]", "[]")));
    CHECK(refused(swap(CONFIG, "{" E1_FLOORS E1_REST "}," E2, "")));    /* the contract: at least one elevator */
    CHECK_TEXT(send(swap(CONFIG, "\"min\":0.3", "\"min\":1.2")), ACK);  /* min equal to mean is allowed */
    CHECK_TEXT(send(swap(CONFIG, E1_FLOORS, "\"id\":\"E1\",\"floors\":{\"min\":0,\"max\":0}")), ACK);
    CHECK_TEXT(send(swap(CONFIG, "\"lobby_floor\":0", "\"lobby_floor\":-2")), ACK);
    CHECK_TEXT(send(swap(CONFIG, "{\"min\":-2,\"max\":20}", "[20,3,-2,-1,0,1,2,19,4,5,6,7,8,9,10,11,12,13,14,15,16,"
                                                            "17,18]")),
               ACK);                                                    /* the building's floors as a list, any order */
    CHECK_TEXT(send(CONFIG), ACK);
    CHECK(refused_saying(request("R1", "3.1", 7, 7), "rule 6"));
    CHECK(refused_saying(request("R1", "3.1", 0, 0), "rule 6"));
    CHECK(refused_saying(request("R1", "3.1", 0, 21), "rule 6"));       /* no such floor */
    CHECK(refused_saying(request("R1", "3.1", -3, 0), "rule 6"));
    CHECK_TEXT(send(swap(CONFIG, E1_FLOORS, "\"id\":\"E1\",\"floors\":[0,5,7]")), ACK);
    CHECK(refused_saying(request("R1", "3.1", 5, 12), "rule 6"));       /* E1 stops at 5 only, E2 at 12 only */
    CHECK(refused_saying(request("R1", "3.1", 3, 4), "rule 6"));        /* floors of the building nobody stops at */
    CHECK_TEXT(send(request("R1", "3.1", 5, 7)), response("R1", "E1"));
}

/* TC-ALC-419: rule V12: each limit holds at its value and gives an error one above it. */
static void test_tc_alc_419_v12_one_more_than_each_limit(void)
{
    static const char NUMBER_63[] = "3.1000000000000000000000000000000000000000000000000000000000000";
    static const char NUMBER_64[] = "3.10000000000000000000000000000000000000000000000000000000000000";

    CHECK_INT(strlen(NUMBER_63), LIMIT_NUMBER_BYTES);
    CHECK_INT(strlen(NUMBER_64), LIMIT_NUMBER_BYTES + 1);
    alloc_init(&alloc);
    CHECK_TEXT(send(config_with_elevators(LIMIT_ELEVATORS)), ACK);              /* 16 elevators */
    CHECK_INT(alloc.config.elevator_count, LIMIT_ELEVATORS);
    CHECK_TEXT(send(request("R1", "0", 0, 7)), response("R1", "E1"));
    CHECK_TEXT(send(swap(STATE_E1, "\"E1\"", "\"E16\"")), ACK);
    CHECK(refused_saying(config_with_elevators(LIMIT_ELEVATORS + 1), "elevators"));
    CHECK(refused(config_with_elevators(LIMIT_ELEVATORS + 2)));
    CHECK(refused(config_with_elevators(2 * LIMIT_ELEVATORS)));
    CHECK_INT(alloc.config.elevator_count, LIMIT_ELEVATORS);

    CHECK_TEXT(send(swap(CONFIG, "{\"min\":-2,\"max\":20}", "{\"min\":-2,\"max\":125}")), ACK);  /* 128 floors */
    CHECK_INT(alloc.config.floors.count, LIMIT_FLOORS);
    CHECK(refused_saying(swap(CONFIG, "{\"min\":-2,\"max\":20}", "{\"min\":-2,\"max\":126}"), "floors"));
    CHECK(refused(swap(CONFIG, "{\"min\":-2,\"max\":20}", "{\"min\":-256,\"max\":255}")));
    CHECK(refused(swap(CONFIG, "{\"min\":-2,\"max\":20}", "[-2,0,10,20,126]")));    /* the span counts, not the count */
    CHECK_TEXT(send(swap(CONFIG, "{\"min\":-2,\"max\":20}", "[125,-2,-1,0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,"
                                                            "17,18,19,20]")),
               ACK);                                                            /* few floors, a span of 128 */
    CHECK(refused(swap(CONFIG, "{\"min\":-2,\"max\":20}", "{\"min\":-2,\"max\":256}")));        /* floor numbers */
    CHECK(refused(swap(CONFIG, "{\"min\":-2,\"max\":20}", "{\"min\":-257,\"max\":20}")));

    CHECK_TEXT(send(CONFIG), ACK);
    CHECK_TEXT(send(request("R1", NUMBER_63, 0, 7)), response("R1", "E1"));     /* a number of 63 bytes */
    CHECK_NUMBER(alloc.time_s, 3.1);
    CHECK(refused_saying(request("R2", NUMBER_64, 0, 7), JSON_ERR_LONG));
    CHECK_INT(alloc.requests, 1);
    /* ids: TC-ALC-414 (31 and 32 bytes); the line: TC-ALC-415 (16,383 and 16,384 bytes) */
}

/* ------------------------------------------------------------------------- */
/* TESTS: the reply writer, and "a bad line never changes the state"         */
/* ------------------------------------------------------------------------- */

/* TC-ALC-420: the largest reply of each type fits the reply limit with room to spare. */
static void test_tc_alc_420_largest_replies(void)
{
    static const char ID_31[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ01234";
    size_t largest = 0;
    size_t got;

    alloc_init(&alloc);
    CHECK_TEXT(send(swap(CONFIG, "\"id\":\"E1\"", "\"id\":\"ABCDEFGHIJKLMNOPQRSTUVWXYZ01234\"")), ACK);
    got = protocol_handle_line(&alloc, big, 0, reply, LIMIT_REPLY_BYTES);       /* an error */
    largest = got > largest ? got : largest;
    CHECK_TEXT(send(request(ID_31, "3.1", 0, 7)), response(ID_31, ID_31));      /* the longest response */
    largest = strlen(reply) + 1 > largest ? strlen(reply) + 1 : largest;
    alloc.requests = 2147483647L;                                               /* the longest numbers in info */
    alloc.counters.contradictions = 2147483647L;
    alloc.counters.early_replays = 2147483647L;
    alloc.counters.play_overruns = 2147483647L;
    alloc.counters.events = 2147483647L;
    alloc.counters.visits = 2147483647L;
    send(INFO);
    CHECK(strstr(reply, "\"visits\":2147483647}") != NULL);
    largest = strlen(reply) + 1 > largest ? strlen(reply) + 1 : largest;
    printf("largest M1 reply = %lu bytes (limit %d)\n", (unsigned long)largest, LIMIT_REPLY_BYTES);
    CHECK(largest <= LIMIT_REPLY_BYTES / 4);
    CHECK(largest > PROTOCOL_SHORT_REPLY_BYTES);
}

/* TC-ALC-421: the writer never writes past out_cap; a reply that does not fit becomes a short error. */
static void test_tc_alc_421_writer_never_passes_the_buffer(void)
{
    static const char *const LINES[] = {INFO, REQUEST_R1, STATE_E1, "not json", CONFIG, NULL};
    static char full[LIMIT_REPLY_BYTES];
    static char small[CAPS_TRIED + GUARD_BYTES];
    size_t full_length;
    size_t got;
    size_t cap;
    int i;
    int k;

    for (i = 0; LINES[i] != NULL; i++)
    {
        for (cap = 0; cap <= CAPS_TRIED; cap++)
        {
            start_building();
            full_length = protocol_handle_line(&alloc, LINES[i], strlen(LINES[i]), full, sizeof(full));
            start_building();
            memset(small, GUARD_BYTE, sizeof(small));
            got = protocol_handle_line(&alloc, LINES[i], strlen(LINES[i]), small, cap);
            for (k = 0; k < GUARD_BYTES; k++)
            {
                if (small[cap + (size_t)k] != GUARD_BYTE)
                {
                    CHECK(small[cap + (size_t)k] == GUARD_BYTE);        /* written behind the buffer */
                    return;
                }
            }
            if (got > cap || (cap >= full_length && got != full_length) || (cap == 0 && got != 0))
            {
                CHECK(got <= cap);
                CHECK(cap < full_length || got == full_length);
                return;
            }
            if (cap >= full_length)
            {
                CHECK(memcmp(small, full, full_length) == 0);           /* enough room: the same reply */
            }
            else if (cap >= PROTOCOL_SHORT_REPLY_BYTES)
            {
                CHECK(got >= 2 && small[got - 1] == '\n');              /* too small: one short error line */
                CHECK(strncmp(small, ERROR_START, strlen(ERROR_START)) == 0);
                CHECK(memchr(small, '\n', got) == small + got - 1);
            }
        }
    }
    CHECK(protocol_handle_line(&alloc, INFO, strlen(INFO), NULL, 0) == 0);      /* no buffer at all */
}

/* TC-ALC-422: bad lines between good ones change nothing: every later reply equals that of an allocator that never saw them. */
static void test_tc_alc_422_bad_lines_never_change_the_state(void)
{
    static const char *const GOOD[] = {
        "{\"type\":\"state\",\"body\":{\"elevator_id\":\"E1\",\"time_s\":1.0,\"floor\":4,\"queue\":[9],\"persons\":2,"
        "\"load_kg\":160.0}}",
        "{\"type\":\"request\",\"body\":{\"request_id\":\"A\",\"time_s\":1.0,\"src\":10,\"dst\":0}}",
        "{\"type\":\"service\",\"body\":{\"elevator_id\":\"E2\",\"time_s\":2.0,\"in_service\":false}}",
        "{\"type\":\"request\",\"body\":{\"request_id\":\"B\",\"time_s\":2.5,\"src\":10,\"dst\":0}}",
        "{\"type\":\"service\",\"body\":{\"elevator_id\":\"E2\",\"time_s\":3.0,\"in_service\":true}}",
        "{\"type\":\"state\",\"body\":{\"elevator_id\":\"E2\",\"time_s\":3.5,\"floor\":19,\"queue\":[20]}}",
        "{\"type\":\"request\",\"body\":{\"request_id\":\"C\",\"time_s\":4.0,\"src\":12,\"dst\":0}}",
        "{\"type\":\"predict\",\"body\":{\"from\":0}}",
        "{\"type\":\"explain\",\"body\":{\"from\":0}}",
        "{\"type\":\"info\",\"body\":{}}",
        NULL};
    static const char *const BAD[] = {
        "{\"type\":\"state\",\"body\":{\"elevator_id\":\"E1\",\"time_s\":0.5,\"floor\":20,\"queue\":[]}}",
        "{\"type\":\"state\",\"body\":{\"elevator_id\":\"E2\",\"time_s\":99.0,\"floor\":0,\"queue\":[],\"persons\":1.5}}",
        "{\"type\":\"state\",\"body\":{\"elevator_id\":\"E9\",\"time_s\":99.0,\"floor\":0,\"queue\":[]}}",
        "{\"type\":\"service\",\"body\":{\"elevator_id\":\"E1\",\"time_s\":99.0,\"in_service\":0}}",
        "{\"type\":\"service\",\"body\":{\"elevator_id\":\"E1\",\"time_s\":99.0,\"in_service\":false,\"x\":1}}",
        "{\"type\":\"request\",\"body\":{\"request_id\":\"Z\",\"time_s\":99.0,\"src\":3,\"dst\":3}}",
        "{\"type\":\"request\",\"body\":{\"request_id\":\"Z\",\"time_s\":99.0,\"src\":3,\"dst\":4}",
        "{\"type\":\"method\",\"body\":{\"name\":\"fastest\"}}",
        "{\"type\":\"explain\",\"body\":{\"from\":17}}",
        "{\"type\":\"predict\",\"body\":{\"from\":-1}}",
        "{\"type\":\"predict\",\"body\":{\"from\":0,\"x\":1}}",
        "{\"type\":\"config\",\"body\":{\"seed\":1,\"building\":{\"name\":\"x\",\"floors\":[0,1],\"elevators\":[]}}}",
        "{\"type\":\"config\",\"body\":{\"seed\":1,\"building\":{\"name\":\"x\",\"floors\":[0,1],\"elevators\":[{}]}}}",
        "garbage",
        "",
        NULL};
    static const char FIRST[] =
        "{\"type\":\"state\",\"body\":{\"elevator_id\":\"E2\",\"time_s\":0.75,\"floor\":10,\"queue\":[]}}";
    int g;
    int b;

    start_building();
    alloc_init(&other);
    exchange(&other, CONFIG, strlen(CONFIG), other_reply);
    exchange(&other, FIRST, strlen(FIRST), other_reply);
    CHECK_TEXT(send(FIRST), ACK);                                       /* from here on, time 0.5 lies in the past */
    for (g = 0; GOOD[g] != NULL; g++)
    {
        for (b = 0; BAD[b] != NULL; b++)
        {
            CHECK(refused(BAD[b]));
        }
        CHECK(refused(swap(CONFIG, "\"max_persons\":20", "\"max_persons\":-20")));  /* a config that fails late */
        exchange(&other, GOOD[g], strlen(GOOD[g]), other_reply);
        CHECK_TEXT(send(GOOD[g]), other_reply);
        CHECK(memcmp(&alloc, &other, offsetof(Allocator, machine)) == 0);
    }
    CHECK(strstr(other_reply, "\"type\":\"info\"") != NULL);
    CHECK_INT(other.requests, 3);
}

/* ------------------------------------------------------------------------- */
/* TESTS: strings, and a reply buffer that is too small                     */
/* ------------------------------------------------------------------------- */

/* TC-ALC-423: the strings that are only checked (name, address, timezone, notes) may hold any JSON escape. */
static void test_tc_alc_423_dropped_strings_take_escapes(void)
{
    static const char *const GOOD_NAMES[] = {
        "Tower \\\"A\\\"", "line1\\nline2", "C:\\\\x", "Ariel\\/Tower", "\\u05de\\u05d2\\u05d3\\u05dc",
        "tab\\tend", "\\b\\f\\r\\u0000", NULL};
    static const char *const BAD_NAMES[] = {"\\x41", "\\u12", "\\u12G4", "\\U0041", "a\\", "\\'", NULL};
    static const char NOTES[] = "\"timezone\":\"Asia/Jerusalem\"";
    char part[SMALL_TEXT];
    int i;

    start_building();
    CHECK_TEXT(send(REQUEST_R1), RESPONSE_R1_E1);
    for (i = 0; GOOD_NAMES[i] != NULL; i++)
    {
        CHECK_TEXT(send(swap(CONFIG, "Ariel Tower", GOOD_NAMES[i])), ACK);
        CHECK_TEXT(send(swap(CONFIG, "1 Science Park, Ariel", GOOD_NAMES[i])), ACK);
        CHECK_TEXT(send(swap(CONFIG, "Asia/Jerusalem", GOOD_NAMES[i])), ACK);
        sprintf(part, "%s,\"notes\":\"%s\"", NOTES, GOOD_NAMES[i]);
        CHECK_TEXT(send(swap(CONFIG, NOTES, part)), ACK);
        CHECK_TEXT(send(REQUEST_R1), RESPONSE_R1_E1);                           /* the config was taken */
    }
    for (i = 0; BAD_NAMES[i] != NULL; i++)                                      /* not JSON at all */
    {
        CHECK(refused(swap(CONFIG, "Ariel Tower", BAD_NAMES[i])));
        CHECK(refused(swap(CONFIG, "1 Science Park, Ariel", BAD_NAMES[i])));
        sprintf(part, "%s,\"notes\":\"%s\"", NOTES, BAD_NAMES[i]);
        CHECK(refused(swap(CONFIG, NOTES, part)));
    }
    CHECK(refused(swap(CONFIG, "1 Science Park, Ariel", "a\nb")));             /* raw control bytes */
    CHECK(refused(swap(CONFIG, "Asia/Jerusalem", "Asia\t")));
    CHECK(refused(swap(CONFIG, "\"office\"", "\"\\u006ffice\"")));          /* words we match stay strict */
    CHECK(refused(swap(METHOD_NEAREST, "nearest_elevator", "nearest\\u005felevator")));
    CHECK(refused("{\"type\":\"\\u0069nfo\",\"body\":{}}"));
}

/* TC-ALC-424: bytes that are not UTF-8 are refused in every string, so a reply never echoes them. */
static void test_tc_alc_424_strings_must_be_utf8(void)
{
    static const char *const BAD[] = {"R\xFF\xC0", "\xFF\xFE", "\x80", "\xC0\xAF", "\xED\xA0\x80", "\xF4\x90\x80\x80",
                                      "\xD7", NULL};
    char part[SMALL_TEXT];
    int i;

    start_building();
    for (i = 0; BAD[i] != NULL; i++)
    {
        sprintf(part, "\"%s\"", BAD[i]);
        CHECK(refused_saying(swap(REQUEST_R1, "\"R1\"", part), JSON_ERR_UTF8));
        CHECK(refused(swap(STATE_E1, "\"E1\"", part)));
        CHECK(refused(swap(CONFIG, "\"id\":\"E1\"", swap_again("\"id\":X", "X", part))));
        CHECK(refused(swap(CONFIG, "Ariel Tower", BAD[i])));
        CHECK(refused(swap(CONFIG, "Asia/Jerusalem", BAD[i])));
        CHECK(refused(swap(METHOD_NEAREST, "nearest_elevator", BAD[i])));
    }
    CHECK_TEXT(send(request("\xD7\xA2\xF0\x9F\x9B\x97", "3.1", 0, 7)), response("\xD7\xA2\xF0\x9F\x9B\x97", "E1"));
}

/*
 * Hands one line to the test allocator with a reply buffer of a given size.
 * line: zero-ended. cap: the buffer's size in bytes, at most SMALL_TEXT.
 * Returns the reply's length; the reply itself is copied into `reply`, zero-ended.
 */
static size_t send_with_cap(const char *line, size_t cap)
{
    static char small[SMALL_TEXT];
    size_t got = protocol_handle_line(&alloc, line, strlen(line), small, cap);

    memcpy(reply, small, got);
    reply[got] = '\0';
    return got;
}

/* TC-ALC-425: a line whose reply does not fit the buffer gets the short error line and changes nothing. */
static void test_tc_alc_425_a_reply_that_does_not_fit_changes_nothing(void)
{
    static const char ID_31[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ01234";
    static const char LATE_STATE[] =
        "{\"type\":\"state\",\"body\":{\"elevator_id\":\"E1\",\"time_s\":60.0,\"floor\":3,\"queue\":[]}}";
    size_t full;
    size_t cap;

    start_building();
    full = strlen(response(ID_31, "E1")) + 1;
    for (cap = PROTOCOL_SHORT_REPLY_BYTES; cap < full; cap++)
    {
        memcpy(&before, &alloc, sizeof(alloc));
        send_with_cap(request(ID_31, "50", 0, 7), cap);
        CHECK(strstr(reply, "reply too long") != NULL);
        CHECK(state_unchanged());
    }
    CHECK_INT(send_with_cap(request(ID_31, "50", 0, 7), full), full);           /* just enough room */
    CHECK_INT(alloc.requests, 1);
    for (cap = 0; cap < strlen(ACK) + 1; cap++)                                 /* an ack that does not fit */
    {
        memcpy(&before, &alloc, sizeof(alloc));
        CHECK(send_with_cap(LATE_STATE, cap) <= cap);
        CHECK(state_unchanged());
        send_with_cap(CONFIG, cap);
        CHECK(state_unchanged());
    }
    CHECK_INT(send_with_cap(LATE_STATE, strlen(ACK) + 1), strlen(ACK) + 1);
    CHECK_NUMBER(alloc.elevators[0].last.time_s, 60.0);
}

/* ------------------------------------------------------------------------- */
/* ENTRY                                                                     */
/* ------------------------------------------------------------------------- */

/*
 * The tests run through this table, not by direct calls: called directly, clang and zig inline every
 * test into main, whose stack frame then passes the 512-byte limit of -Wframe-larger-than (BUILD_SPEC 8.4).
 */
static void (*const TESTS[])(void) = {
    test_tc_alc_401_config_then_request,
    test_tc_alc_402_method_service_state,
    test_tc_alc_403_state_without_optional_keys,
    test_tc_alc_404_info,
    test_tc_alc_405_methods_and_explain,
    test_tc_alc_406_nearest_elevator_through_messages,
    test_tc_alc_407_config_resets_and_bad_config_keeps,
    test_tc_alc_408_v1_one_json_object_per_line,
    test_tc_alc_409_v2_type_and_body,
    test_tc_alc_410_v3_keys_of_every_body,
    test_tc_alc_411_v4_whole_numbers,
    test_tc_alc_412_v5_numbers_in_their_ranges,
    test_tc_alc_413_v6_true_false_null,
    test_tc_alc_414_v7_ids,
    test_tc_alc_415_v8_longest_line,
    test_tc_alc_416_v9_config_first_and_unknown_elevator,
    test_tc_alc_417_v10_time_never_goes_back,
    test_tc_alc_418_v11_contract_rules,
    test_tc_alc_419_v12_one_more_than_each_limit,
    test_tc_alc_420_largest_replies,
    test_tc_alc_421_writer_never_passes_the_buffer,
    test_tc_alc_422_bad_lines_never_change_the_state,
    test_tc_alc_423_dropped_strings_take_escapes,
    test_tc_alc_424_strings_must_be_utf8,
    test_tc_alc_425_a_reply_that_does_not_fit_changes_nothing,
};

int main(void)
{
    size_t index;
    for (index = 0; index < sizeof(TESTS) / sizeof(TESTS[0]); index++)
    {
        TESTS[index]();
    }
    return ctest_result();
}
