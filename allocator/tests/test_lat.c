/*
 * test_lat.c: unit tests of Least added time, `explain` and the work counters in C (allocator/core/methods.c,
 * model.c and protocol.c; BUILD_SPEC 7, 8.2 and 8.3). The same hand-made cases as tests/test_lat.py
 * (TC-LAT-1 to 11): the case each test ports is named in its comment. The cases that run the engine
 * against the simulator (P3, P5, the stress run of P9) are in tests/test_standin.py and tests/test_lat.py.
 *
 * Run: python -m pytest tests/test_c_core.py -k tc_alc_9
 * Test ids: TC-ALC-901 to TC-ALC-913. The program also prints sizeof(Allocator) and the largest explain page.
 *
 * The building is the contract's example, boarding std 0: E1 (floors -2 to 20, starts at 0, doors open in
 * 2.0 s and close in 2.5 s, 1.2 s per passenger, 0.8 floors per second, 0.3 floors per second squared,
 * 13 persons, 1000 kg) and E2 (floors 0 and 10 to 20, starts at 10). Most tests talk to the allocator
 * through protocol_handle_line(), as the stand-in does, and read its records directly.
 */

#include <math.h>
#include <stdio.h>
#include <string.h>

#include "alloc.h"
#include "ctest.h"
#include "model.h"
#include "protocol.h"

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define E1 0                            /* index of E1 in the config */
#define E2 1                            /* index of E2 */
#define E3 2                            /* index of a third elevator of a hand-made explanation */
#define TWO_DECIMALS 0.005              /* how close a time must be to a value of PLAN M2b written with 2 decimals, s */
#define R2_TIME_S 9.85                  /* the second request of the PLAN M2b example, seconds */
#define FULL_REQUESTS 13                /* requests of the full-elevator case: E1 takes 12 (960 of 1000 kg) */
#define FULL_DOORS_OPEN_S 3.0           /* E1, idle at 0, opens there 2.0 s after the first request at 1.0 */
#define MANY 11                         /* elevators of the paging test: one full page and one of 3 */
#define SPACING 8                       /* floors between two elevators' first floors: 16 * 8 = 128 floors */
#define LONGEST_DOUBLE_TEXT 24          /* "-2.2250738585072014e-308": a sign, 17 digits, a point, an exponent */
#define LONGEST_WHOLE_TEXT 11           /* "-2147483648": the longest whole number of a 32-bit long (the board's) */
#define REPLY_BYTES (LIMIT_REPLY_BYTES + 1) /* the reply buffer of the stand-in and the board, and a zero byte */
#define LINE_BYTES 512                  /* room for one message line of these tests */
#define TYPE_BYTES 48                   /* room for the head of a reply, up to its type */
#define WORK_EVENTS 15                  /* TC-LAT-11: E1 plays 7 events, E2 8 */
#define WORK_VISITS 3                   /* TC-LAT-11: the new passenger in each copy, then E1's one trip */
#define ADDED_TOP 20                    /* TC-ALC-913: the top floor; E1 starts at 0, E2 at the top */
#define ADDED_R2_TIME_S 5.0             /* TC-ALC-913: R2, from 5 to 6, comes while E1 carries R1 up past 5 */
#define ADDED_E1_OWN_S 21.97            /* TC-ALC-913, the twin's numbers with 2 decimals: R2's own time on E1 */
#define ADDED_E1_ADDED_S 16.47          /* the time E1's two stops for R2 add to R1 */
#define ADDED_E2_OWN_S 32.77            /* R2's own time on E2, which comes down from 20 */

#define EXAMPLE_ELEVATORS \
    "[{\"id\":\"E1\",\"floors\":{\"min\":-2,\"max\":20}," \
    "\"initial_floor\":0,\"max_weight_kg\":1000,\"max_persons\":13,\"door_open_s\":2.0,\"door_close_s\":2.5," \
    "\"max_speed_floors_per_s\":0.8,\"acceleration_floors_per_s2\":0.3," \
    "\"boarding_time_s\":{\"mean\":1.2,\"std\":0.0,\"min\":0.3}}," \
    "{\"id\":\"E2\",\"floors\":[0,10,11,12,13,14,15,16,17,18,19,20],\"initial_floor\":10," \
    "\"max_weight_kg\":1600,\"max_persons\":20,\"door_open_s\":1.8,\"door_close_s\":2.2," \
    "\"max_speed_floors_per_s\":1.2,\"acceleration_floors_per_s2\":0.4," \
    "\"boarding_time_s\":{\"mean\":1.0,\"std\":0.0,\"min\":0.3}}]"
#define EXAMPLE_CONFIG \
    "{\"type\":\"config\",\"body\":{\"seed\":42,\"building\":{\"name\":\"Ariel Tower\"," \
    "\"floors\":{\"min\":-2,\"max\":20},\"elevators\":" EXAMPLE_ELEVATORS "}}}"
#define EXPLAIN_FIRST "{\"type\":\"explain\",\"body\":{\"from\":0}}"
#define INFO "{\"type\":\"info\",\"body\":{}}"

/* ------------------------------------------------------------------------- */
/* HELPERS                                                                   */
/* ------------------------------------------------------------------------- */

static Allocator alloc;                 /* static: far too big for the stack */
static Allocator kept;                  /* a copy, to prove that a line changed nothing */
static SimConfig building;              /* the building of the tests that build it by hand */
static char reply[REPLY_BYTES];         /* the last protocol reply, zero-ended, without its newline */
static char line[LINE_BYTES];           /* a line built by a test */

/* Hands one line to the allocator through the protocol, with the board's reply room. text: zero-ended. */
static const char *send(const char *text)
{
    size_t got = protocol_handle_line(&alloc, text, strlen(text), reply, sizeof(reply) - 1);

    CHECK(got >= 2 && reply[got - 1] == '\n');
    reply[got > 0 ? got - 1 : 0] = '\0';
    return reply;
}

/*
 * Sends a request line and returns the reply.
 * id: the request id. time_s: its time, seconds. src, dst: its floors.
 */
static const char *request(const char *id, double time_s, int src, int dst)
{
    sprintf(line, "{\"type\":\"request\",\"body\":{\"request_id\":\"%s\",\"time_s\":%.17g,\"src\":%d,\"dst\":%d}}",
            id, time_s, src, dst);
    return send(line);
}

/* Checks that a reply is of one type. text: the reply. type: e.g. "error". */
static bool is_type(const char *text, const char *type)
{
    char head[TYPE_BYTES];

    snprintf(head, sizeof(head), "{\"type\":\"%s\"", type);
    return strncmp(text, head, strlen(head)) == 0;
}

/* Returns how often a text appears in another. text: where to look. part: what to count. */
static int count_of(const char *text, const char *part)
{
    int count = 0;
    const char *at = strstr(text, part);

    while (at != NULL)
    {
        count++;
        at = strstr(at + 1, part);
    }
    return count;
}

/* Returns the whole number that follows a key in a reply, or -1 when the key is not there. key: e.g. "\"events\":". */
static long number_after(const char *text, const char *key)
{
    const char *at = strstr(text, key);
    long value = -1;

    if (at != NULL)
    {
        sscanf(at + strlen(key), "%ld", &value);
    }
    return value;
}

/*
 * Returns the length a reply would have if every number in it took its longest text: a number with a point
 * or an exponent LONGEST_DOUBLE_TEXT bytes, a whole number LONGEST_WHOLE_TEXT (as test_model.c measures
 * `predict`). text: a reply, zero-ended; its strings hold no quote of their own (ids cannot, rule V7).
 */
static size_t stretched_length(const char *text)
{
    size_t length = 0;
    bool in_string = false;

    while (*text != '\0')
    {
        if (!in_string && (*text == '-' || (*text >= '0' && *text <= '9')))
        {
            size_t span = strspn(text, "-+.eE0123456789");

            length += strcspn(text, ".eE") < span ? LONGEST_DOUBLE_TEXT : LONGEST_WHOLE_TEXT;
            text += span;
            continue;
        }
        if (*text == '"')
        {
            in_string = !in_string;
        }
        length++;
        text++;
    }
    return length;
}

/* Starts a fresh allocator with the contract's example building, boarding std 0, through the protocol. */
static void start_example(void)
{
    alloc_init(&alloc);
    CHECK_TEXT(send(EXAMPLE_CONFIG), "{\"type\":\"ack\",\"body\":{}}");
}

/*
 * Starts a fresh allocator with `count` copies of the example's E1 that differ only in their ids and
 * where they start. count: 1 to LIMIT_ELEVATORS. first_floor: where the first starts. step: floors
 * between two starts. top: the highest floor of the building (the lowest is 0). long_ids: ids of
 * LIMIT_ID_BYTES bytes, else E1, E2, ...
 */
static void start_copies(int count, int first_floor, int step, int top, bool long_ids)
{
    ElevatorModel shape;
    int floor;
    int k;

    memset(&shape, 0, sizeof(shape));
    memset(&building, 0, sizeof(building));
    for (floor = 0; floor <= top; floor++)
    {
        floor_set_add(&building.floors, floor);
        floor_set_add(&shape.floors, floor);
    }
    shape.max_persons = 13;
    shape.max_weight_kg = 1000.0;
    shape.door_open_s = 2.0;
    shape.door_close_s = 2.5;
    shape.v_max = 0.8;
    shape.accel = 0.3;
    shape.boarding_mean_s = 1.2;
    shape.boarding_min_s = 0.3;
    building.elevator_count = count;
    for (k = 0; k < count; k++)
    {
        ElevatorModel *e = &building.elevators[k];

        *e = shape;
        sprintf(e->id, "E%d", k + 1);
        if (long_ids)
        {
            sprintf(e->id, "E%02d", k);
            memset(e->id + 3, 'x', LIMIT_ID_BYTES - 3);
            e->id[LIMIT_ID_BYTES] = '\0';
        }
        e->initial_floor = first_floor + k * step;
    }
    alloc_init(&alloc);
    CHECK_INT(alloc_set_config(&alloc, &building), ALLOC_OK);
}

/*
 * Gives a hand-made candidate room, a cost and a pickup (TC-LAT-4's room()).
 * e: the elevator's index. cost_s, pickup_s: seconds.
 */
static void room(int e, double cost_s, double pickup_s)
{
    Candidate *c = &alloc.explanation.candidates[e];

    memset(c, 0, sizeof(*c));
    c->candidate = true;
    c->has_room = true;
    c->has_new_left = true;
    c->has_cost = true;
    c->has_pickup = true;
    c->has_arrival = true;
    c->cost_s = cost_s;
    c->own_s = cost_s;
    c->pickup_s = pickup_s;
    c->arrival_s = pickup_s;
}

/*
 * Gives a hand-made candidate no room (TC-LAT-4's no_room()).
 * e: the elevator's index. new_left: newly left behind. has_arrival: false = no arrival. arrival_s: seconds.
 */
static void no_room(int e, int new_left, bool has_arrival, double arrival_s)
{
    Candidate *c = &alloc.explanation.candidates[e];

    memset(c, 0, sizeof(*c));
    c->candidate = true;
    c->has_new_left = true;
    c->new_left = new_left;
    c->has_arrival = has_arrival;
    c->arrival_s = arrival_s;
}

/* ------------------------------------------------------------------------- */
/* TESTS: the method                                                         */
/* ------------------------------------------------------------------------- */

/*
 * TC-ALC-901 (TC-LAT-1): after a config the method is least_added_time; `method` takes both names and
 * refuses others; a new config resets it to least_added_time.
 */
static void test_tc_alc_901_least_added_time_is_the_default(void)
{
    start_example();
    CHECK_INT(alloc.method, ALLOC_METHOD_LEAST_ADDED_TIME);
    CHECK(strstr(send(INFO), "\"method\":\"least_added_time\"") != NULL);
    CHECK(strstr(send(INFO), "\"predict_page\":8,\"explain_page\":8}") != NULL);
    CHECK(is_type(send("{\"type\":\"method\",\"body\":{\"name\":\"nearest_elevator\"}}"), "ack"));
    CHECK_INT(alloc.method, ALLOC_METHOD_NEAREST_ELEVATOR);
    CHECK(is_type(send("{\"type\":\"method\",\"body\":{\"name\":\"least_added_time\"}}"), "ack"));
    CHECK_INT(alloc.method, ALLOC_METHOD_LEAST_ADDED_TIME);
    CHECK(is_type(send("{\"type\":\"method\",\"body\":{\"name\":\"fastest\"}}"), "error"));
    CHECK_INT(alloc_set_method(&alloc, ALLOC_METHOD_NEAREST_ELEVATOR), ALLOC_OK);
    CHECK(is_type(send(EXAMPLE_CONFIG), "ack"));
    CHECK_INT(alloc.method, ALLOC_METHOD_LEAST_ADDED_TIME);
}

/*
 * TC-ALC-902 (TC-LAT-2): the PLAN M2b example as the engine sends it: R1 at 3.10 from 0 to 7, E1's
 * departure at 8.80, R2 at 9.85 from 0 to 12: R2 rides E2, pickup 22.98, drop-off 40.98 (cost 31.13);
 * E1 would pick it up at 39.33 (cost 52.85). R1's explanation names E1 alone (E2 does not stop at 7).
 */
static void test_tc_alc_902_the_two_request_example_of_plan_m2b(void)
{
    const Candidate *e1;
    const Candidate *e2;

    start_example();
    send("{\"type\":\"state\",\"body\":{\"elevator_id\":\"E1\",\"time_s\":3.1,\"floor\":0,\"queue\":[],"
         "\"persons\":0,\"load_kg\":0.0}}");
    send("{\"type\":\"state\",\"body\":{\"elevator_id\":\"E2\",\"time_s\":3.1,\"floor\":10,\"queue\":[],"
         "\"persons\":0,\"load_kg\":0.0}}");
    CHECK_TEXT(request("R1", 3.1, 0, 7), "{\"type\":\"response\",\"body\":{\"request_id\":\"R1\",\"elevator_id\":\"E1\"}}");
    send(EXPLAIN_FIRST);
    CHECK(strstr(reply, "{\"type\":\"explanation\",\"body\":{\"number\":1,\"method\":\"least_added_time\","
                        "\"chosen\":\"E1\",\"candidates\":[{\"elevator_id\":\"E1\",\"has_room\":true,") == reply);
    CHECK_INT(count_of(reply, "\"elevator_id\""), 1);
    send("{\"type\":\"state\",\"body\":{\"elevator_id\":\"E1\",\"time_s\":8.8,\"floor\":0,\"queue\":[7],"
         "\"persons\":1,\"load_kg\":80.0}}");
    send("{\"type\":\"state\",\"body\":{\"elevator_id\":\"E1\",\"time_s\":9.85,\"floor\":0,\"queue\":[7],"
         "\"persons\":1,\"load_kg\":80.0}}");
    send("{\"type\":\"state\",\"body\":{\"elevator_id\":\"E2\",\"time_s\":9.85,\"floor\":10,\"queue\":[],"
         "\"persons\":0,\"load_kg\":0.0}}");
    CHECK_TEXT(request("R2", R2_TIME_S, 0, 12),
               "{\"type\":\"response\",\"body\":{\"request_id\":\"R2\",\"elevator_id\":\"E2\"}}");
    e1 = &alloc.explanation.candidates[E1];
    e2 = &alloc.explanation.candidates[E2];
    CHECK_INT(alloc.explanation.number, 2);
    CHECK_INT(alloc.explanation.chosen, E2);
    CHECK(e1->candidate && e1->has_room && e1->has_cost && e2->candidate && e2->has_room && e2->has_cost);
    CHECK(fabs(e2->pickup_s - 22.98) < TWO_DECIMALS);
    CHECK(fabs(e2->own_s + R2_TIME_S - 40.98) < TWO_DECIMALS);
    CHECK(fabs(e1->pickup_s - 39.33) < TWO_DECIMALS);
    CHECK_NUMBER(e2->added_s, 0.0);
    CHECK_NUMBER(e2->cost_s, e2->own_s + e2->added_s);
    CHECK_NUMBER(e2->arrival_s, e2->pickup_s);
    CHECK_INT(e2->new_left, 0);
    CHECK(e2->cost_s < e1->cost_s);
    send(EXPLAIN_FIRST);
    sprintf(line, "{\"type\":\"explanation\",\"body\":{\"number\":2,\"method\":\"least_added_time\",\"chosen\":\"E2\","
                  "\"candidates\":[{\"elevator_id\":\"E1\",\"has_room\":true,\"cost_s\":%.17g,\"own_s\":%.17g,"
                  "\"added_s\":0.0,\"pickup_s\":%.17g,\"arrival_s\":%.17g,\"new_left\":0},{\"elevator_id\":\"E2\","
                  "\"has_room\":true,\"cost_s\":%.17g,\"own_s\":%.17g,\"added_s\":0.0,\"pickup_s\":%.17g,"
                  "\"arrival_s\":%.17g,\"new_left\":0}],\"next\":null}}",
            e1->cost_s, e1->own_s, e1->pickup_s, e1->arrival_s, e2->cost_s, e2->own_s, e2->pickup_s, e2->arrival_s);
    CHECK_TEXT(reply, line);
}

/*
 * TC-ALC-903 (TC-LAT-4): the choice of BUILD_SPEC 8.2 on hand-made candidate numbers: costs within
 * TIE_BAND_S are equal and the earlier pickup wins; pickups within the band too: the first in the config,
 * even when the second has the earliest pickup; a pickup later by more than the band loses; a cost
 * lower by more than the band wins outright; any elevator with room beats every one without;
 * without room: the fewest newly left behind, then the earliest arrival (within the band), then the first;
 * a copy that overran (NEW_LEFT_OVERRUN) loses to any real count.
 */
static void test_tc_alc_903_ties_go_by_cost_then_pickup_then_config_order(void)
{
    start_copies(3, 0, 1, 9, false);
    room(E1, 10.0 + 0.5 * TIE_BAND_S, 5.0);
    room(E2, 10.0, 4.0);
    room(E3, 10.0 + 2.0 * TIE_BAND_S, 1.0);
    CHECK_INT(choose_least(&alloc), E2);    /* E3's cost is out of the band; E1 and E2 tie, E2 is earlier */
    room(E2, 10.0, 5.0 + 0.5 * TIE_BAND_S);
    CHECK_INT(choose_least(&alloc), E1);    /* costs and pickups both tie: the first in the config */
    room(E1, 10.0 + 2.0 * TIE_BAND_S, 0.0);
    CHECK_INT(choose_least(&alloc), E2);    /* lower by more than the band */
    room(E1, 10.0, 5.0 + 0.5 * TIE_BAND_S);
    room(E2, 10.0, 5.0);
    CHECK_INT(choose_least(&alloc), E1);    /* E2's pickup is the earliest, but E1's is within the band */
    room(E1, 10.0, 5.0 + 2.0 * TIE_BAND_S);
    CHECK_INT(choose_least(&alloc), E2);    /* E1's pickup is later by more than the band: E2 wins */
    no_room(E2, 1, true, 0.0);
    no_room(E3, 0, true, 0.0);              /* never happens with room, but shows that room is asked first */
    CHECK_INT(choose_least(&alloc), E1);
    no_room(E1, 2, true, 0.0);
    no_room(E3, 1, true, 3.0);
    CHECK_INT(choose_least(&alloc), E2);    /* one newly left each: the earlier arrival */
    no_room(E2, 1, true, 3.0 + 0.5 * TIE_BAND_S);
    CHECK_INT(choose_least(&alloc), E2);    /* arrivals tie: the first of the two */
    no_room(E2, 1, false, 0.0);
    CHECK_INT(choose_least(&alloc), E3);    /* no arrival at all counts as never */
    memset(&alloc.explanation.candidates[E3], 0, sizeof(Candidate));
    CHECK_INT(choose_least(&alloc), E2);    /* not a candidate: never chosen */
    no_room(E1, NEW_LEFT_OVERRUN, true, 0.0);
    no_room(E2, 3, false, 0.0);
    CHECK_INT(choose_least(&alloc), E2);    /* an overrun loses to any count, even with no arrival anywhere */
}

/*
 * TC-ALC-904 (TC-LAT-5): two elevators that differ only in their ids, idle at the same floor: costs and
 * pickups are exactly equal, so the first in the config wins, whichever id it has.
 */
static void test_tc_alc_904_two_equal_elevators_go_to_the_first_in_the_config(void)
{
    int order;

    for (order = 0; order < 2; order++)
    {
        start_copies(2, 0, 0, 20, false);
        strcpy(alloc.config.elevators[0].id, order == 0 ? "A" : "B");
        strcpy(alloc.config.elevators[1].id, order == 0 ? "B" : "A");
        request("R1", 1.0, 3, 9);
        CHECK(strstr(reply, order == 0 ? "\"elevator_id\":\"A\"" : "\"elevator_id\":\"B\"") != NULL);
        CHECK_INT(alloc.explanation.chosen, 0);
        CHECK(alloc.explanation.candidates[0].has_room && alloc.explanation.candidates[1].has_room);
        CHECK_NUMBER(alloc.explanation.candidates[0].cost_s, alloc.explanation.candidates[1].cost_s);
        CHECK_NUMBER(alloc.explanation.candidates[0].pickup_s, alloc.explanation.candidates[1].pickup_s);
    }
}

/*
 * TC-ALC-905 (TC-LAT-3): 13 requests from floor 0 at 1.00 to 1.12, to floors 1 to 9, 1 to 4 (E2 stops at
 * none of them): E1 takes 12 (960 kg of 1000), R12 has room; R13 has none: one newly left behind, no
 * pickup, arrival 3.00 when the doors opened (D19), no cost. The same with R13 to floor 12: E1 has no
 * room, E2 has, and gets it (no room anywhere would go by the fewest newly left: TC-ALC-903).
 */
static void test_tc_alc_905_a_full_elevator_has_no_room_for_the_thirteenth(void)
{
    static const int FLOORS[FULL_REQUESTS] = {1, 2, 3, 4, 5, 6, 7, 8, 9, 1, 2, 3, 4};
    static char id[LINE_BYTES];
    const Candidate *c = &alloc.explanation.candidates[E1];
    int variant;
    int k;

    for (variant = 0; variant < 2; variant++)
    {
        start_example();
        for (k = 0; k < FULL_REQUESTS; k++)
        {
            int dst = FLOORS[k];

            if (variant == 1 && k + 1 == FULL_REQUESTS)
            {
                dst = 12;
            }
            sprintf(id, "R%d", k + 1);
            request(id, 1.0 + k / 100.0, 0, dst);
            CHECK(is_type(reply, "response"));
            if (k + 2 == FULL_REQUESTS)
            {
                CHECK(c->has_room && c->new_left == 0 && c->has_pickup);
                CHECK_NUMBER(c->pickup_s, FULL_DOORS_OPEN_S);
            }
        }
        CHECK(!c->has_room && c->has_new_left && c->new_left == 1);
        CHECK(!c->has_pickup && !c->has_cost);
        CHECK(c->has_arrival);
        CHECK_NUMBER(c->arrival_s, FULL_DOORS_OPEN_S);
        send(EXPLAIN_FIRST);
        CHECK(strstr(reply, "\"has_room\":false,\"cost_s\":null,\"own_s\":null,\"added_s\":null,\"pickup_s\":null,"
                            "\"arrival_s\":3.0,\"new_left\":1}") != NULL);
        CHECK_INT(alloc.explanation.chosen, variant == 0 ? E1 : E2);
        CHECK(variant == 0 || (alloc.explanation.candidates[E2].has_room && alloc.explanation.candidates[E2].new_left == 0));
    }
}

/* ------------------------------------------------------------------------- */
/* TESTS: explain                                                            */
/* ------------------------------------------------------------------------- */

/*
 * TC-ALC-906 (TC-LAT-7): explain before a config and before the first request is an error; pages hold
 * LIMIT_EXPLAIN_PAGE candidates in config order, `next` is null on the last; `from` at or beyond the
 * end, negative, not whole, missing or with another key is an error, and changes nothing; a new config
 * forgets the last explanation.
 */
static void test_tc_alc_906_explain_before_a_request_paging_and_bad_bodies(void)
{
    static const char *const BAD[] = {"{\"from\":11}", "{\"from\":-1}", "{\"from\":0.5}", "{\"from\":true}", "{}",
                                      "{\"from\":0,\"x\":1}", "{\"from\":17}", "{\"from\":1e1}", NULL};
    static char first[REPLY_BYTES];
    int page[LIMIT_EXPLAIN_PAGE];
    int rows = 0;
    int i;

    alloc_init(&alloc);
    CHECK_TEXT(send(EXPLAIN_FIRST), "{\"type\":\"error\",\"body\":{\"message\":\"config must come first\"}}");
    CHECK_INT(alloc_explain(&alloc, page, &rows, 0, LIMIT_EXPLAIN_PAGE), ALLOC_ERR_NO_CONFIG);
    start_copies(MANY, 0, 1, 20, false);
    CHECK_INT(alloc_explain(&alloc, page, &rows, 0, LIMIT_EXPLAIN_PAGE), ALLOC_ERR_NO_REQUEST);
    CHECK_TEXT(send(EXPLAIN_FIRST),
               "{\"type\":\"error\",\"body\":{\"message\":\"no request was answered since the config\"}}");
    request("R1", 1.0, 0, 5);
    CHECK_INT(alloc_explain(&alloc, page, &rows, 2, LIMIT_EXPLAIN_PAGE), MANY);
    CHECK_INT(rows, LIMIT_EXPLAIN_PAGE);
    CHECK_INT(page[0], 2);
    send(EXPLAIN_FIRST);
    CHECK_INT(count_of(reply, "\"elevator_id\""), LIMIT_EXPLAIN_PAGE);
    CHECK(strstr(reply, "\"candidates\":[{\"elevator_id\":\"E1\",") != NULL);
    CHECK(strstr(reply, "{\"elevator_id\":\"E8\",") != NULL && strstr(reply, "\"E9\"") == NULL);
    CHECK(strstr(reply, "}],\"next\":8}}") != NULL);
    strcpy(first, reply);
    send("{\"type\":\"explain\",\"body\":{\"from\":8}}");
    CHECK_INT(count_of(reply, "\"elevator_id\""), MANY - LIMIT_EXPLAIN_PAGE);
    CHECK(strstr(reply, "\"candidates\":[{\"elevator_id\":\"E9\",") != NULL);
    CHECK(strstr(reply, "}],\"next\":null}}") != NULL);
    send("{\"type\":\"explain\",\"body\":{\"from\":2}}");
    CHECK(strstr(reply, "\"next\":10}}") != NULL);
    memcpy(&kept, &alloc, sizeof(alloc));
    for (i = 0; BAD[i] != NULL; i++)
    {
        sprintf(line, "{\"type\":\"explain\",\"body\":%s}", BAD[i]);
        CHECK(is_type(send(line), "error"));
    }
    CHECK(memcmp(&kept, &alloc, offsetof(Allocator, machine)) == 0);
    CHECK_TEXT(send(EXPLAIN_FIRST), first);
    CHECK(is_type(send("{\"type\":\"config\",\"body\":{\"seed\":1,\"building\":{\"name\":\"x\",\"floors\":{\"min\":-2,"
                       "\"max\":20},\"elevators\":" EXAMPLE_ELEVATORS "}}}"), "ack"));
    CHECK(is_type(send(EXPLAIN_FIRST), "error"));
}

/*
 * TC-ALC-907 (TC-LAT-8): under Nearest elevator `explain` lists the candidates in config order with
 * has_room = "not reported full" and null for every time and for new_left. An elevator out of service is
 * not a candidate.
 */
static void test_tc_alc_907_explain_under_nearest_elevator(void)
{
    start_example();
    send("{\"type\":\"method\",\"body\":{\"name\":\"nearest_elevator\"}}");
    send("{\"type\":\"state\",\"body\":{\"elevator_id\":\"E1\",\"time_s\":0.5,\"floor\":0,\"queue\":[],"
         "\"persons\":13,\"load_kg\":1040}}");
    CHECK(strstr(request("R1", 1.0, 0, 12), "\"elevator_id\":\"E2\"") != NULL);
    CHECK_TEXT(send(EXPLAIN_FIRST),
               "{\"type\":\"explanation\",\"body\":{\"number\":1,\"method\":\"nearest_elevator\",\"chosen\":\"E2\","
               "\"candidates\":[{\"elevator_id\":\"E1\",\"has_room\":false,\"cost_s\":null,\"own_s\":null,"
               "\"added_s\":null,\"pickup_s\":null,\"arrival_s\":null,\"new_left\":null},{\"elevator_id\":\"E2\","
               "\"has_room\":true,\"cost_s\":null,\"own_s\":null,\"added_s\":null,\"pickup_s\":null,"
               "\"arrival_s\":null,\"new_left\":null}],\"next\":null}}");
    send("{\"type\":\"service\",\"body\":{\"elevator_id\":\"E2\",\"time_s\":1.5,\"in_service\":false}}");
    request("R2", 2.0, 0, 12);
    send(EXPLAIN_FIRST);
    CHECK_INT(count_of(reply, "\"elevator_id\""), 1);   /* E1 alone */
    CHECK(strstr(reply, "\"chosen\":\"E1\",\"candidates\":[{\"elevator_id\":\"E1\",") != NULL);
}

/*
 * TC-ALC-908 (TC-LAT-9, D49): the largest `explain` page fits LIMIT_REPLY_BYTES: 16 elevators with 31-byte
 * ids over 128 floors, every one a candidate with room (every number present), a full page with more
 * behind it, every number counted at its longest text. The page from LIMIT_EXPLAIN_PAGE on is as long.
 */
static void test_tc_alc_908_the_largest_explain_page_fits_the_reply_limit(void)
{
    static char id[LINE_BYTES];
    size_t longest = 0;
    int start;

    start_copies(LIMIT_ELEVATORS, 0, SPACING, LIMIT_FLOORS - 1, true);
    memset(id, 'x', LIMIT_ID_BYTES);
    id[0] = 'R';
    id[LIMIT_ID_BYTES] = '\0';
    CHECK(is_type(request(id, 1.0, 64, 0), "response"));
    for (start = 0; start < LIMIT_ELEVATORS; start += LIMIT_EXPLAIN_PAGE)
    {
        size_t length;

        sprintf(line, "{\"type\":\"explain\",\"body\":{\"from\":%d}}", start);
        send(line);
        CHECK(is_type(reply, "explanation"));
        CHECK_INT(count_of(reply, "\"has_room\":true,\"cost_s\":"), LIMIT_EXPLAIN_PAGE);
        CHECK_INT(count_of(reply, "null"), start == 0 ? 0 : 1);
        length = stretched_length(reply) + 1;       /* the newline counts too */
        longest = length > longest ? length : longest;
    }
    printf("largest explain page = %lu bytes (limit %d)\n", (unsigned long)longest, LIMIT_REPLY_BYTES);
    CHECK(longest <= LIMIT_REPLY_BYTES);
}

/*
 * TC-ALC-909 (TC-LAT-10): after R2 of the example, lines that are refused (a request with no candidate,
 * one back in time, a broken line) change nothing: the explanation and the whole state stay as they were.
 */
static void test_tc_alc_909_a_refused_line_after_a_request_keeps_the_explanation(void)
{
    static char before[REPLY_BYTES];

    start_example();
    request("R1", 3.1, 0, 7);
    request("R2", R2_TIME_S, 0, 12);
    strcpy(before, send(EXPLAIN_FIRST));
    send("{\"type\":\"service\",\"body\":{\"elevator_id\":\"E1\",\"time_s\":10.0,\"in_service\":false}}");
    memcpy(&kept, &alloc, sizeof(alloc));
    CHECK(is_type(request("X", 10.0, -2, 5), "error"));
    CHECK(is_type(request("Y", 1.0, 0, 12), "error"));
    CHECK(is_type(send("{\"type\":\"request\",\"body\":{"), "error"));
    CHECK(memcmp(&kept, &alloc, offsetof(Allocator, machine)) == 0);
    CHECK_TEXT(send(EXPLAIN_FIRST), before);
}

/* ------------------------------------------------------------------------- */
/* TESTS: the work counters (BUILD_SPEC 7, check P9)                         */
/* ------------------------------------------------------------------------- */

/*
 * TC-ALC-910 (TC-LAT-11): R1 at 1.00 from 0 to 12 on the example, both elevators idle: Least added time
 * plays E1 (7 events) and E2 (8 events) once each with the passenger; the plans without it are empty.
 * Copies: the new passenger into each copy, then the chosen E1's one trip when the model assigns it: 3.
 * `predict` and a state report at the stop change neither number; under Nearest elevator there is no
 * look-ahead (0 events) and the assignment to the idle E2 copies one trip.
 */
static void test_tc_alc_910_the_work_of_one_request_by_hand(void)
{
    start_example();
    CHECK(strstr(request("R1", 1.0, 0, 12), "\"elevator_id\":\"E1\"") != NULL);
    CHECK_INT(alloc.counters.events, WORK_EVENTS);
    CHECK_INT(alloc.counters.visits, WORK_VISITS);
    send(INFO);
    CHECK_INT(number_after(reply, "\"events\":"), WORK_EVENTS);
    CHECK_INT(number_after(reply, "\"visits\":"), WORK_VISITS);
    send("{\"type\":\"predict\",\"body\":{\"from\":0}}");
    CHECK_INT(number_after(reply, "\"events\":"), WORK_EVENTS);
    CHECK_INT(number_after(reply, "\"visits\":"), WORK_VISITS);
    send("{\"type\":\"state\",\"body\":{\"elevator_id\":\"E1\",\"time_s\":1.0,\"floor\":0,\"queue\":[0],"
         "\"persons\":0,\"load_kg\":0.0}}");
    CHECK_INT(alloc.counters.events, WORK_EVENTS);
    CHECK_INT(alloc.counters.visits, WORK_VISITS);
    send("{\"type\":\"method\",\"body\":{\"name\":\"nearest_elevator\"}}");
    CHECK(strstr(request("R2", 2.0, 12, 0), "\"elevator_id\":\"E2\"") != NULL);
    CHECK_INT(alloc.counters.events, 0);
    CHECK_INT(alloc.counters.visits, 1);
}

/*
 * TC-ALC-911: the work counters follow the candidates' own trips, not the building's: with E1 holding
 * 5 open trips and then taken out of service, a request from 10 to 20 has only the idle E2 as candidate:
 * its copies hold the new passenger once, the assignment copies E2's one trip; no trip of E1 is visited.
 */
static void test_tc_alc_911_a_look_ahead_copies_only_the_elevators_own_trips(void)
{
    static char id[LINE_BYTES];
    int k;

    start_example();
    for (k = 0; k < 5; k++)
    {
        sprintf(id, "R%d", k + 1);
        request(id, 1.0, 0, 5);
    }
    send("{\"type\":\"service\",\"body\":{\"elevator_id\":\"E1\",\"time_s\":1.2,\"in_service\":false}}");
    CHECK(strstr(request("R9", 1.5, 10, 20), "\"elevator_id\":\"E2\"") != NULL);
    CHECK_INT(alloc.counters.visits, 2);   /* the new passenger in E2's copy, then R9 when E2 is assigned */
}

/*
 * TC-ALC-913 (BUILD_SPEC 8.2: cost = own + added): the time added to the passengers already inside decides
 * the winner. Two copies of the example's E1 over floors 0 to 20, E1 at 0 and E2 at 20. R1 at 1.00 from 0
 * to 20 rides E1. R2 at 5.00 from 5 to 6: E1, on its way up, would carry R2 sooner (own 21.97 s against
 * E2's 32.77 s), but its two stops add 16.47 s to R1, so E1 costs 38.44 s and E2, with nobody inside,
 * 32.77 s: E2 wins. A cost without the added part (own alone) would give R2 to E1.
 */
static void test_tc_alc_913_the_time_added_to_the_riders_decides_the_winner(void)
{
    const Candidate *e1 = &alloc.explanation.candidates[E1];
    const Candidate *e2 = &alloc.explanation.candidates[E2];

    start_copies(2, 0, ADDED_TOP, ADDED_TOP, false);
    CHECK(strstr(request("R1", 1.0, 0, ADDED_TOP), "\"elevator_id\":\"E1\"") != NULL);
    CHECK(strstr(request("R2", ADDED_R2_TIME_S, 5, 6), "\"elevator_id\":\"E2\"") != NULL);
    CHECK_INT(alloc.explanation.chosen, E2);
    CHECK(e1->has_room && e1->has_cost && e2->has_room && e2->has_cost);
    CHECK(fabs(e1->own_s - ADDED_E1_OWN_S) < TWO_DECIMALS);
    CHECK(fabs(e1->added_s - ADDED_E1_ADDED_S) < TWO_DECIMALS);
    CHECK(fabs(e2->own_s - ADDED_E2_OWN_S) < TWO_DECIMALS);
    CHECK_NUMBER(e2->added_s, 0.0);
    CHECK_NUMBER(e1->cost_s, e1->own_s + e1->added_s);
    CHECK_NUMBER(e2->cost_s, e2->own_s + e2->added_s);
    CHECK(e1->own_s < e2->own_s && e2->cost_s < e1->cost_s);   /* own alone would choose E1 */
}

/* TC-ALC-912: sizeof(Allocator) with the explanation inside is printed and stays within its budget (D18). */
static void test_tc_alc_912_the_allocator_with_its_explanation_fits_its_budget(void)
{
    printf("sizeof(Allocator) = %lu bytes (budget %d), of which the explanation %lu\n",
           (unsigned long)sizeof(Allocator), LIMIT_ALLOCATOR_BYTES, (unsigned long)sizeof(Explanation));
    CHECK(sizeof(Allocator) <= LIMIT_ALLOCATOR_BYTES);
}

/* ------------------------------------------------------------------------- */
/* MAIN                                                                      */
/* ------------------------------------------------------------------------- */

typedef void (*TestFunction)(void);

static const TestFunction TESTS[] = {
    test_tc_alc_901_least_added_time_is_the_default,
    test_tc_alc_902_the_two_request_example_of_plan_m2b,
    test_tc_alc_903_ties_go_by_cost_then_pickup_then_config_order,
    test_tc_alc_904_two_equal_elevators_go_to_the_first_in_the_config,
    test_tc_alc_905_a_full_elevator_has_no_room_for_the_thirteenth,
    test_tc_alc_906_explain_before_a_request_paging_and_bad_bodies,
    test_tc_alc_907_explain_under_nearest_elevator,
    test_tc_alc_908_the_largest_explain_page_fits_the_reply_limit,
    test_tc_alc_909_a_refused_line_after_a_request_keeps_the_explanation,
    test_tc_alc_910_the_work_of_one_request_by_hand,
    test_tc_alc_911_a_look_ahead_copies_only_the_elevators_own_trips,
    test_tc_alc_912_the_allocator_with_its_explanation_fits_its_budget,
    test_tc_alc_913_the_time_added_to_the_riders_decides_the_winner,
};

/* Runs every test and prints the totals. Returns 0 when every check passed. */
int main(void)
{
    size_t index;

    for (index = 0; index < sizeof(TESTS) / sizeof(TESTS[0]); index++)
    {
        TESTS[index]();
    }
    return ctest_result();
}
