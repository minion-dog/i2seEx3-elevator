/*
 * test_model.c: unit tests of the tracked model in C (allocator/core/model.c, BUILD_SPEC section 7) and of
 * `predict` (protocol.c, BUILD_SPEC 8.3). The same hand-made cases as tests/test_model.py (TC-TWN-18 to 46):
 * the case each test ports is named in its comment. The cases that run the engine (TC-TWN-36 to 39, 42)
 * are in tests/test_parity.py instead: there C must answer every `predict` exactly as the twin does.
 *
 * Run: python -m pytest tests/test_c_core.py -k tc_alc_8
 * Test ids: TC-ALC-601 to TC-ALC-628. The program also prints sizeof(Allocator) and the largest predict page.
 *
 * The building is the contract's example; most tests keep only E1 (floors -2 to 20, starts at 0, doors
 * open in 2.0 s and close in 2.5 s, 1.2 s per passenger with std 0, top speed 0.8 floors per second,
 * acceleration 0.3, 13 persons, 1000 kg). A model is driven through the same functions the protocol
 * calls (alloc_set_config, alloc_on_request, alloc_on_state), and its records are read directly.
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

#define OPEN_S 2.0                      /* E1's doors open in this many seconds */
#define CLOSE_S 2.5                     /* and close in this many */
#define BOARD_S 1.2                     /* one passenger through E1's door, seconds (std 0) */
#define V_MAX 0.8                       /* E1's top speed, floors per second */
#define ACCEL 0.3                       /* E1's acceleration, floors per second squared */
#define E1 0                            /* index of E1 in the config */
#define LOWEST (-2)                     /* the example building's lowest floor */
#define HIGHEST 20                      /* and its highest */
#define PERSONS 13                      /* E1's limit of persons */
#define WEIGHT_KG 1000.0                /* E1's limit of load, kg */
#define KG_EACH 80.0                    /* the simulator's passenger weight, kg: a report's load is persons * this */
#define NOT_REPORTED (-1)               /* a report without a person count, or without a load */
#define PRINTED 1e-4                    /* how close a time must be to a value of 4.5 written with 4 decimals, s */
#define NO_QUEUE (-999)                 /* "the report's queue is empty" for report() */
#define MAX_LIST 16                     /* the most trip numbers a test lists */
#define REPLY_BYTES (LIMIT_REPLY_BYTES + 1) /* the reply buffer of the stand-in and the board, and a zero byte */
#define LINE_BYTES 256                  /* room for one request line */
#define PAGE_TRIPS (LIMIT_PREDICT_PAGE + 6) /* open trips of the paging test: one full page and one of 6 */
#define SPACING 8                       /* floors between two elevators' first floors: 16 * 8 = 128 floors */
#define LONGEST_DOUBLE_TEXT 24          /* "-2.2250738585072014e-308": a sign, 17 digits, a point, an exponent */
#define LONGEST_WHOLE_TEXT 11           /* "-2147483648": the longest whole number of a 32-bit long (the board's) */

#define EXAMPLE_CONFIG \
    "{\"type\":\"config\",\"body\":{\"seed\":42,\"building\":{\"name\":\"Ariel Tower\"," \
    "\"floors\":{\"min\":-2,\"max\":20},\"elevators\":[{\"id\":\"E1\",\"floors\":{\"min\":-2,\"max\":20}," \
    "\"initial_floor\":0,\"max_weight_kg\":1000,\"max_persons\":13,\"door_open_s\":2.0,\"door_close_s\":2.5," \
    "\"max_speed_floors_per_s\":0.8,\"acceleration_floors_per_s2\":0.3," \
    "\"boarding_time_s\":{\"mean\":1.2,\"std\":0.0,\"min\":0.3}}," \
    "{\"id\":\"E2\",\"floors\":[0,10,11,12,13,14,15,16,17,18,19,20],\"initial_floor\":10," \
    "\"max_weight_kg\":1600,\"max_persons\":20,\"door_open_s\":1.8,\"door_close_s\":2.2," \
    "\"max_speed_floors_per_s\":1.2,\"acceleration_floors_per_s2\":0.4," \
    "\"boarding_time_s\":{\"mean\":1.0,\"std\":0.0,\"min\":0.3}}]}}}"

/* ------------------------------------------------------------------------- */
/* HELPERS                                                                   */
/* ------------------------------------------------------------------------- */

static Allocator alloc;                 /* static: far too big for the stack */
static SimConfig building;              /* the building the tests hand to the allocator */
static char reply[REPLY_BYTES];         /* the last protocol reply, zero-ended, without its newline */

/*
 * Starts a fresh allocator with E1 of the example building alone, boarding std 0.
 * max_persons: E1's limit of persons.
 */
static void start_e1(int max_persons)
{
    ElevatorModel *e = &building.elevators[0];
    int floor;

    memset(&building, 0, sizeof(building));
    for (floor = LOWEST; floor <= HIGHEST; floor++)
    {
        floor_set_add(&building.floors, floor);
        floor_set_add(&e->floors, floor);
    }
    building.elevator_count = 1;
    strcpy(e->id, "E1");
    e->initial_floor = 0;
    e->max_persons = max_persons;
    e->max_weight_kg = WEIGHT_KG;
    e->door_open_s = OPEN_S;
    e->door_close_s = CLOSE_S;
    e->v_max = V_MAX;
    e->accel = ACCEL;
    e->boarding_mean_s = BOARD_S;
    e->boarding_std_s = 0.0;
    e->boarding_min_s = 0.3;
    alloc_init(&alloc);
    CHECK_INT(alloc_set_config(&alloc, &building), ALLOC_OK);
}

/*
 * Sends one request and returns the chosen elevator's index, or the error code.
 * id: the request id. time_s: its time, seconds. src, dst: its floors.
 */
static int ask(const char *id, double time_s, int src, int dst)
{
    Request rq;
    int chosen = -1;
    int code;

    memset(&rq, 0, sizeof(rq));
    strcpy(rq.request_id, id);
    rq.time_s = time_s;
    rq.src = src;
    rq.dst = dst;
    code = alloc_on_request(&alloc, &rq, &chosen);
    if (code != ALLOC_OK)
    {
        return code;
    }
    return chosen;
}

/*
 * Sends a state report of E1; a load that is not given is persons * 80, as the simulator writes it.
 * time_s: now. floor: the reported floor. head: the queue's first floor, or NO_QUEUE. length: the
 * queue's length. persons: passengers inside, or NOT_REPORTED. load_kg: the load, or NOT_REPORTED
 * (with a person count: persons * 80).
 */
static void report(double time_s, int floor, int head, int length, int persons, double load_kg)
{
    StateReport r;

    memset(&r, 0, sizeof(r));
    r.elevator = E1;
    r.time_s = time_s;
    r.floor = floor;
    r.queue_head = head;
    r.queue_length = head == NO_QUEUE ? 0 : length;
    r.has_persons = persons != NOT_REPORTED;
    r.persons = persons;
    r.has_load = load_kg >= 0.0 || persons != NOT_REPORTED;
    r.load_kg = load_kg >= 0.0 ? load_kg : (double)persons * KG_EACH;
    CHECK_INT(alloc_on_state(&alloc, &r), ALLOC_OK);
}

/*
 * Checks the numbers of E1's open trips that ride (riding true) or wait, in model order.
 * riding: which ones. expected: the numbers. count: how many.
 */
static void check_numbers(bool riding, const int *expected, int count)
{
    static int found[LIMIT_OPEN_TRIPS];
    int n = 0;
    int i;

    for (i = 0; i < alloc.trip_count; i++)
    {
        bool rides = (alloc.trips[i].flags & TRIP_RIDING) != 0;

        if (alloc.trips[i].elevator == E1 && rides == riding)
        {
            found[n] = (int)alloc.trips[i].number;
            n++;
        }
    }
    CHECK_INT(n, count);
    for (i = 0; i < n && i < count; i++)
    {
        CHECK_INT(found[i], expected[i]);
    }
}

/* Returns the model's trip with a number, or NULL. number: the trip's number. */
static const TripRecord *trip(int number)
{
    int i;

    for (i = 0; i < alloc.trip_count; i++)
    {
        if ((int)alloc.trips[i].number == number)
        {
            return &alloc.trips[i];
        }
    }
    CHECK(number < 0);                  /* the model holds no such trip */
    return NULL;
}

/* Returns the look-ahead copy of a trip after look_ahead(). number: the trip's number. extra: one more slot. */
static const TripRecord *scratch(int number)
{
    int i;

    for (i = 0; i <= alloc.trip_count; i++)
    {
        if ((int)alloc.scratch[i].number == number)
        {
            return &alloc.scratch[i];
        }
    }
    CHECK(number < 0);                  /* the scratch holds no such trip */
    return &alloc.scratch[0];
}

/* Returns the arrival of a leg from rest, as the machine computes it. t0: start, s. floor, target: floors. */
static double ride_s(double t0, double floor, int target)
{
    Leg leg;

    leg_init(&leg, t0, floor, 0.0, target, V_MAX, ACCEL);
    return leg.t_end;
}

/* Hands one line to the allocator through the protocol, with the board's reply room. line: zero-ended. */
static const char *send(const char *line)
{
    size_t got = protocol_handle_line(&alloc, line, strlen(line), reply, sizeof(reply) - 1);

    CHECK(got >= 2 && reply[got - 1] == '\n');
    reply[got > 0 ? got - 1 : 0] = '\0';
    return reply;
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

/*
 * Returns the length a reply would have if every number in it took its longest text: a number with a point
 * or an exponent LONGEST_DOUBLE_TEXT bytes, a whole number LONGEST_WHOLE_TEXT. text: a reply, zero-ended;
 * its strings hold no quote of their own (ids cannot, rule V7).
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

/* ------------------------------------------------------------------------- */
/* TESTS: assign and catch_up                                                */
/* ------------------------------------------------------------------------- */

/* TC-ALC-601 (TC-TWN-18): E1 idle at 0, R1 at 3.10 from 0 to 7: a stop at 0 whose doors open at 3.10 + 2.0. */
static void test_tc_alc_601_idle_assigned_at_its_own_floor_opens_there(void)
{
    static const int WAITING[] = {1};

    start_e1(PERSONS);
    CHECK_INT(ask("R1", 3.1, 0, 7), E1);
    CHECK_INT(alloc.tracked[E1].status, STATUS_AT_STOP);
    CHECK_INT(alloc.tracked[E1].floor, 0);
    CHECK_NUMBER(alloc.tracked[E1].t_doors, 3.1 + OPEN_S);
    check_numbers(false, WAITING, 1);
    check_numbers(true, NULL, 0);
    CHECK((trip(1)->flags & TRIP_PICKED) == 0);         /* the model never boards anyone on its own */
}

/* TC-ALC-602 (TC-TWN-19): E1 idle at 0, R1 at 1.00 from 5 to 0: a leg from 0 to 5 that starts at 1.00. */
static void test_tc_alc_602_idle_assigned_at_another_floor_starts_a_leg(void)
{
    const Tracked *tracked = &alloc.tracked[E1];

    start_e1(PERSONS);
    ask("R1", 1.0, 5, 0);
    CHECK_INT(tracked->status, STATUS_MOVING);
    CHECK_INT(tracked->dir, 1);
    CHECK_NUMBER(tracked->leg.t0, 1.0);
    CHECK_NUMBER(tracked->leg.x0, 0.0);
    CHECK_NUMBER(tracked->leg.v0, 0.0);
    CHECK_INT(tracked->leg.target, 5);
    CHECK_NUMBER(tracked->leg.t_end, ride_s(1.0, 0.0, 5));
}

/*
 * TC-ALC-603 (TC-TWN-20): E1 on its way from 0 to 12 since 8.80; R2 at 11.50 from floor 3 turns the leg
 * to 3; from floor 2 (too close to brake for) it does not (BUILD_SPEC 4.5).
 */
static void test_tc_alc_603_a_moving_elevator_is_retargeted_as_the_machine_does(void)
{
    static const int SRC[] = {3, 2};
    static const int TARGET[] = {3, 12};
    Leg first;
    double x;
    double v;
    int k;

    for (k = 0; k < 2; k++)
    {
        start_e1(PERSONS);
        ask("R1", 3.1, 0, 12);
        report(8.8, 0, 12, 1, 1, NOT_REPORTED);         /* the departure: R1 boarded */
        ask("R2", 11.5, SRC[k], 9);
        CHECK_INT(alloc.tracked[E1].leg.target, TARGET[k]);
        if (TARGET[k] == 12)
        {
            CHECK_NUMBER(alloc.tracked[E1].leg.t0, 8.8);
        }
        else
        {
            leg_init(&first, 8.8, 0.0, 0.0, 12, V_MAX, ACCEL);
            leg_at(&first, 11.5, &x, &v);
            CHECK_NUMBER(alloc.tracked[E1].leg.t0, 11.5);
            CHECK_NUMBER(alloc.tracked[E1].leg.x0, x);
            CHECK_NUMBER(alloc.tracked[E1].leg.v0, v);
        }
    }
}

/*
 * TC-ALC-604 (TC-TWN-21): R1 at 3.10 from 0 to 7, departure at 8.80: at the leg's end E1 stands at 7, its
 * doors open 2.0 s later, and R1 gets that time as its drop-off; a moment before, nothing changes.
 */
static void test_tc_alc_604_catch_up_puts_the_elevator_on_its_stop(void)
{
    static const int RIDING[] = {1};
    double end;

    start_e1(PERSONS);
    ask("R1", 3.1, 0, 7);
    report(8.8, 0, 7, 1, 1, NOT_REPORTED);
    end = ride_s(8.8, 0.0, 7);
    catch_up(&alloc, E1, end - 3.0 * EPS);
    CHECK_INT(alloc.tracked[E1].status, STATUS_MOVING);
    catch_up(&alloc, E1, end);
    CHECK_INT(alloc.tracked[E1].status, STATUS_AT_STOP);
    CHECK_INT(alloc.tracked[E1].floor, 7);
    CHECK_NUMBER(alloc.tracked[E1].t_doors, end + OPEN_S);
    CHECK((trip(1)->flags & TRIP_DROPPED) != 0);
    CHECK_NUMBER(trip(1)->dropoff_s, end + OPEN_S);
    CHECK(fabs(trip(1)->dropoff_s - 22.2167) <= PRINTED);
    check_numbers(true, RIDING, 1);                     /* R1 stays inside the model until the departure */
}

/* ------------------------------------------------------------------------- */
/* TESTS: departure (D20)                                                    */
/* ------------------------------------------------------------------------- */

/*
 * TC-ALC-605 (TC-TWN-22): R1, R2 at 1.00 from 0 to 5 stand in line at E1's stop, R3 waits at 7. The
 * departure report says how many are inside: they are the first of the line, with pickup 3.00; the
 * others of the line are removed; R3 still waits; the leg goes to the report's first stop.
 */
static void test_tc_alc_605_a_departure_boards_the_first_n_of_the_line(void)
{
    static const int LINE[] = {1, 2};
    static const int WAITING[] = {3};
    int boarded;
    int i;

    for (boarded = 0; boarded <= 2; boarded++)
    {
        int head = boarded == 0 ? 7 : 5;

        start_e1(PERSONS);
        ask("R1", 1.0, 0, 5);
        ask("R2", 1.0, 0, 5);
        ask("R3", 1.0, 7, 9);
        report(10.0, 0, head, 2, boarded, NOT_REPORTED);
        check_numbers(true, LINE, boarded);
        check_numbers(false, WAITING, 1);
        for (i = 1; i <= boarded; i++)
        {
            CHECK((trip(i)->flags & TRIP_PICKED) != 0);
            CHECK_NUMBER(trip(i)->pickup_s, 3.0);
        }
        CHECK_INT(alloc.tracked[E1].status, STATUS_MOVING);
        CHECK_NUMBER(alloc.tracked[E1].leg.t0, 10.0);
        CHECK_NUMBER(alloc.tracked[E1].leg.x0, 0.0);
        CHECK_INT(alloc.tracked[E1].leg.target, head);
        CHECK_INT(alloc.counters.contradictions, 0);
    }
}

/* TC-ALC-606 (TC-TWN-23): R1 wants up, R2 down; E1 leaves up with one inside: R1 rides, R2 still waits. */
static void test_tc_alc_606_passengers_who_want_the_other_way_stay(void)
{
    static const int RIDING[] = {1};
    static const int WAITING[] = {2};

    start_e1(PERSONS);
    ask("R1", 1.0, 0, 5);
    ask("R2", 1.0, 0, -2);
    report(6.7, 0, 5, 2, 1, NOT_REPORTED);
    check_numbers(true, RIDING, 1);
    check_numbers(false, WAITING, 1);
    CHECK_INT(alloc.counters.contradictions, 0);
}

/* TC-ALC-607 (TC-TWN-24): a departure report with no person count: the model's replay says both are inside. */
static void test_tc_alc_607_a_report_without_persons_uses_the_replay(void)
{
    static const int RIDING[] = {1, 2};

    start_e1(PERSONS);
    ask("R1", 1.0, 0, 5);
    ask("R2", 1.0, 0, 5);
    report(7.9, 0, 5, 1, NOT_REPORTED, NOT_REPORTED);
    check_numbers(true, RIDING, 2);
    CHECK_INT(alloc.counters.contradictions, 0);
}

/*
 * TC-ALC-608 (TC-TWN-41): R1 at 3.10 from 0 to 7; R2 at 7.00 from 0 while the doors close: they open
 * again at 10.80 and R2 boards there. The departure settles R2's pickup at 10.80, as the simulator does.
 */
static void test_tc_alc_608_a_boarder_after_a_reopening_keeps_its_own_pickup(void)
{
    static const int RIDING[] = {1, 2};
    double departure_s = 3.1 + OPEN_S + BOARD_S + CLOSE_S + OPEN_S + BOARD_S + CLOSE_S;

    start_e1(PERSONS);
    ask("R1", 3.1, 0, 7);
    ask("R2", 7.0, 0, 7);
    report(departure_s, 0, 7, 1, 2, NOT_REPORTED);
    check_numbers(true, RIDING, 2);
    CHECK_NUMBER(trip(1)->pickup_s, 3.1 + OPEN_S);
    CHECK(fabs(trip(2)->pickup_s - 10.80) <= 1e-9);
    CHECK_INT(alloc.counters.early_replays, 0);
    CHECK_INT(alloc.counters.contradictions, 0);
}

/* TC-ALC-609 (TC-TWN-25): R1 rides from 0 to 5; the report after that stop says idle on 5: no open trip. */
static void test_tc_alc_609_an_idle_departure_ends_the_trips_that_got_off(void)
{
    double end;

    start_e1(PERSONS);
    ask("R1", 1.0, 0, 5);
    report(6.7, 0, 5, 1, 1, NOT_REPORTED);
    end = ride_s(6.7, 0.0, 5);
    report(end + OPEN_S + BOARD_S + CLOSE_S, 5, NO_QUEUE, 0, 0, NOT_REPORTED);
    CHECK_INT(alloc.tracked[E1].status, STATUS_IDLE);
    CHECK_INT(alloc.tracked[E1].floor, 5);
    CHECK_INT(alloc.trip_count, 0);
    CHECK_INT(alloc.counters.contradictions, 0);
}

/* ------------------------------------------------------------------------- */
/* TESTS: on_state, every branch, and contradiction                          */
/* ------------------------------------------------------------------------- */

/* TC-ALC-610 (TC-TWN-26): reports that agree with the model (at a stop, moving, idle) change nothing. */
static void test_tc_alc_610_reports_that_agree_change_nothing(void)
{
    Leg leg;

    start_e1(PERSONS);
    report(0.5, 0, NO_QUEUE, 0, 0, NOT_REPORTED);       /* idle on 0, as the model */
    ask("R1", 1.0, 0, 5);
    report(2.0, 0, 0, 2, 0, NOT_REPORTED);              /* at the stop on 0 */
    CHECK_INT(alloc.tracked[E1].status, STATUS_AT_STOP);
    CHECK_NUMBER(alloc.tracked[E1].t_doors, 3.0);
    report(6.7, 0, 5, 1, 1, NOT_REPORTED);              /* departure */
    leg = alloc.tracked[E1].leg;
    report(8.0, 1, 5, 1, 1, NOT_REPORTED);              /* on the way */
    CHECK(memcmp(&leg, &alloc.tracked[E1].leg, sizeof(leg)) == 0);
    CHECK_INT(alloc.counters.contradictions, 0);
}

/* TC-ALC-611 (TC-TWN-27): the model stands at 0, the report says at a stop on 3: reset on it. */
static void test_tc_alc_611_a_report_at_another_stop_resets_the_model(void)
{
    start_e1(PERSONS);
    ask("R1", 1.0, 0, 5);
    report(4.0, 3, 3, 2, 0, NOT_REPORTED);
    CHECK_INT(alloc.counters.contradictions, 1);
    CHECK_INT(alloc.tracked[E1].status, STATUS_AT_STOP);
    CHECK_INT(alloc.tracked[E1].floor, 3);
    CHECK_NUMBER(alloc.tracked[E1].t_doors, 4.0);
}

/* TC-ALC-612 (TC-TWN-28): moving to 5, the report says moving to 8 from 2: a new leg from rest at 2. */
static void test_tc_alc_612_a_report_of_another_leg_resets_the_leg(void)
{
    start_e1(PERSONS);
    ask("R1", 1.0, 0, 5);
    report(6.7, 0, 5, 1, 1, NOT_REPORTED);
    report(8.0, 2, 8, 1, 1, NOT_REPORTED);
    CHECK_INT(alloc.counters.contradictions, 1);
    CHECK_NUMBER(alloc.tracked[E1].leg.t0, 8.0);
    CHECK_NUMBER(alloc.tracked[E1].leg.x0, 2.0);
    CHECK_NUMBER(alloc.tracked[E1].leg.v0, 0.0);
    CHECK_INT(alloc.tracked[E1].leg.target, 8);
    CHECK_INT(alloc.tracked[E1].floor, 2);
}

/* TC-ALC-613 (TC-TWN-29): R1 and R2 boarded; a report counts one person: the last-boarded (R2) goes. */
static void test_tc_alc_613_more_riders_than_reported_drops_the_last_boarded(void)
{
    static const int RIDING[] = {1};

    start_e1(PERSONS);
    ask("R1", 1.0, 0, 5);
    ask("R2", 1.0, 0, 5);
    report(7.9, 0, 5, 1, 2, NOT_REPORTED);
    report(9.0, 0, 5, 1, 1, NOT_REPORTED);
    CHECK_INT(alloc.counters.contradictions, 1);
    check_numbers(true, RIDING, 1);
}

/* TC-ALC-614 (TC-TWN-30): idle on 0 and a report of idle on 4, then of a leg: two contradictions. */
static void test_tc_alc_614_an_idle_model_and_another_report(void)
{
    start_e1(PERSONS);
    report(1.0, 4, NO_QUEUE, 0, 0, NOT_REPORTED);
    CHECK_INT(alloc.counters.contradictions, 1);
    CHECK_INT(alloc.tracked[E1].status, STATUS_IDLE);
    CHECK_INT(alloc.tracked[E1].floor, 4);
    report(2.0, 4, 6, 1, 0, NOT_REPORTED);
    CHECK_INT(alloc.counters.contradictions, 2);
    CHECK_INT(alloc.tracked[E1].status, STATUS_MOVING);
    CHECK_NUMBER(alloc.tracked[E1].leg.x0, 4.0);
    CHECK_INT(alloc.tracked[E1].leg.target, 6);
}

/* TC-ALC-615 (TC-TWN-31): at the stop on 0 with R1 in line, a report of idle on 2 closes every trip. */
static void test_tc_alc_615_idle_somewhere_else_closes_every_trip(void)
{
    start_e1(PERSONS);
    ask("R1", 1.0, 0, 5);
    report(4.0, 2, NO_QUEUE, 0, 0, NOT_REPORTED);
    CHECK_INT(alloc.counters.contradictions, 1);
    CHECK_INT(alloc.trip_count, 0);
    CHECK_INT(alloc.tracked[E1].status, STATUS_IDLE);
}

/*
 * TC-ALC-616 (TC-TWN-32): more inside than the line holds; a departure toward a floor the model would not
 * go to (the report's stop wins); an idle departure while a passenger still waits: one count each.
 */
static void test_tc_alc_616_a_departure_the_line_cannot_explain(void)
{
    start_e1(PERSONS);
    ask("R1", 1.0, 0, 5);
    ask("R2", 1.0, 0, 5);
    report(7.9, 0, 5, 1, 3, NOT_REPORTED);
    CHECK_INT(alloc.counters.contradictions, 1);
    start_e1(PERSONS);
    ask("R1", 1.0, 0, 5);
    report(6.7, 0, 4, 1, 1, NOT_REPORTED);
    CHECK_INT(alloc.counters.contradictions, 1);
    CHECK_INT(alloc.tracked[E1].leg.target, 4);
    start_e1(PERSONS);
    ask("R1", 1.0, 0, 5);
    ask("R2", 1.0, 0, -2);
    report(6.7, 0, NO_QUEUE, 0, 0, NOT_REPORTED);
    CHECK_INT(alloc.counters.contradictions, 1);
    CHECK_INT(alloc.trip_count, 0);
}

/* ------------------------------------------------------------------------- */
/* TESTS: look_ahead                                                         */
/* ------------------------------------------------------------------------- */

/*
 * TC-ALC-617 (TC-TWN-33): R1 at 1.00 from 0 to 5; by mean times the doors close at 6.70. A look at 5.00
 * sees that departure; a look at 10.00 with no departure report keeps the copy's doors open until
 * 10.00 (one early replay); R1's drop-off follows from there. The model itself does not change.
 */
static void test_tc_alc_617_a_stop_that_should_have_ended_stays_open_until_now(void)
{
    start_e1(PERSONS);
    ask("R1", 1.0, 0, 5);
    look_ahead(&alloc, E1, 5.0, NULL);
    CHECK_INT(alloc.counters.early_replays, 0);
    CHECK_NUMBER(scratch(1)->pickup_s, 3.0);
    CHECK_NUMBER(scratch(1)->dropoff_s, ride_s(3.0 + BOARD_S + CLOSE_S, 0.0, 5) + OPEN_S);
    look_ahead(&alloc, E1, 10.0, NULL);
    CHECK_INT(alloc.counters.early_replays, 1);
    CHECK_NUMBER(scratch(1)->pickup_s, 3.0);
    CHECK_NUMBER(scratch(1)->dropoff_s, ride_s(10.0 + CLOSE_S, 0.0, 5) + OPEN_S);
    CHECK_INT(alloc.tracked[E1].status, STATUS_AT_STOP);
    CHECK((trip(1)->flags & TRIP_DROPPED) == 0);
}

/*
 * TC-ALC-618 (TC-TWN-34): E1 takes one person; R1 and R2 at 1.00 from 0 to 5: the copy boards R1 and
 * leaves R2 behind, with no pickup and arrival_s 3.00 (D19); a new passenger is left behind the same way.
 */
static void test_tc_alc_618_a_passenger_left_behind_arrives_when_the_doors_opened(void)
{
    TripRecord extra;
    const ElevatorMachine *m;
    int number;

    start_e1(1);
    ask("R1", 1.0, 0, 5);
    ask("R2", 1.0, 0, 5);
    memset(&extra, 0, sizeof(extra));
    extra.number = 3;
    extra.t_req = 2.0;
    extra.src = (unsigned char)(0 - LOWEST);
    extra.dst = (unsigned char)(5 - LOWEST);
    m = look_ahead(&alloc, E1, 2.0, &extra);
    CHECK(m->next_time == MACHINE_INFINITY);
    CHECK((scratch(1)->flags & TRIP_PICKED) != 0);
    CHECK_NUMBER(scratch(1)->pickup_s, 3.0);
    for (number = 2; number <= 3; number++)
    {
        CHECK((scratch(number)->flags & (TRIP_PICKED | TRIP_DROPPED)) == 0);
        CHECK((scratch(number)->flags & TRIP_LEFT) != 0);
        CHECK_NUMBER(scratch(number)->pickup_s, 3.0);       /* holds arrival_s when TRIP_LEFT is set */
    }
    CHECK_INT(extra.flags, 0);                              /* the copy works on its own copy */
}

/*
 * TC-ALC-619 (TC-TWN-35): the copy's passenger weight is 80 kg until a report with persons above 0 and a
 * load measures it, then that load per person, heavier or lighter: 300 kg for 2 gives 150 kg, and then
 * only 6 of 7 in line fit E1's 1000 kg; 100 kg for 2 gives 50 kg; 1000 kg for 9 is a division that is
 * not exact, so a reordered division (1000 * (1 / 9)) differs from it in the last bit.
 */
static void test_tc_alc_619_the_passenger_weight_is_80_until_a_report_measures_it(void)
{
    static const int PERSONS_SENT[] = {2, 2, 9, 0, NOT_REPORTED};
    static const double LOAD_SENT[] = {300.0, 100.0, 1000.0, 0.0, NOT_REPORTED};
    static const double WEIGHT[] = {150.0, 50.0, 1000.0 / 9.0, 80.0, 80.0};
    static const char *const IDS[] = {"R1", "R2", "R3", "R4", "R5", "R6", "R7"};
    const ElevatorMachine *m;
    int k;
    int i;

    for (k = 0; k < 5; k++)
    {
        int left = 0;

        start_e1(PERSONS);
        for (i = 0; i < 7; i++)
        {
            ask(IDS[i], 1.0, 0, 5);
        }
        report(2.0, 0, 0, 2, PERSONS_SENT[k], LOAD_SENT[k]);
        m = look_ahead(&alloc, E1, 2.0, NULL);
        CHECK_NUMBER(m->passenger_weight_kg, WEIGHT[k]);
        for (i = 0; i < alloc.trip_count; i++)
        {
            if ((alloc.scratch[i].flags & TRIP_LEFT) != 0)
            {
                CHECK_INT(alloc.scratch[i].number, 7);
                left++;
            }
        }
        CHECK_INT(left, WEIGHT[k] * 7.0 > WEIGHT_KG ? 1 : 0);
    }
}

/* ------------------------------------------------------------------------- */
/* TESTS: the open-trips limit, and `predict` on the wire                    */
/* ------------------------------------------------------------------------- */

/* TC-ALC-620 (TC-TWN-43): 512 open trips are taken; the 513th request is refused and changes nothing. */
static void test_tc_alc_620_one_open_trip_more_than_the_limit_is_refused(void)
{
    char id[LIMIT_ID_BYTES + 1];
    int i;

    start_e1(PERSONS);
    for (i = 0; i < LIMIT_OPEN_TRIPS; i++)
    {
        sprintf(id, "R%d", i);
        CHECK_INT(ask(id, 1.0, 0, 5), E1);
    }
    CHECK_INT(alloc.trip_count, LIMIT_OPEN_TRIPS);
    CHECK_INT(ask("X", 2.0, 0, 5), ALLOC_ERR_OPEN_TRIPS);
    CHECK_INT(alloc.trip_count, LIMIT_OPEN_TRIPS);
    CHECK_INT(alloc.requests, LIMIT_OPEN_TRIPS);
    CHECK_NUMBER(alloc.time_s, 1.0);
    CHECK_TEXT(send("{\"type\":\"request\",\"body\":{\"request_id\":\"X\",\"time_s\":2.0,\"src\":0,\"dst\":5}}"),
               "{\"type\":\"error\",\"body\":{\"message\":\"too many open trips\"}}");
}

/*
 * TC-ALC-621 (TC-TWN-36): R1 at 3.10 from 0 to 7 on the example building: `predict` says pickup 5.10 on
 * E1, not riding; E1 stands at its stop with the doors open at 5.10, E2 is idle with no opening; times
 * are written as floats (1.0, never 1), and the counters come on every page.
 */
static void test_tc_alc_621_the_example_answer_is_forecast(void)
{
    static char expected[REPLY_BYTES];

    alloc_init(&alloc);
    CHECK_TEXT(send("{\"type\":\"predict\",\"body\":{\"from\":0}}"),
               "{\"type\":\"error\",\"body\":{\"message\":\"config must come first\"}}");
    send(EXAMPLE_CONFIG);
    send("{\"type\":\"predict\",\"body\":{\"from\":0}}");
    CHECK_TEXT(reply, "{\"type\":\"prediction\",\"body\":{\"time_s\":0.0,\"trips\":[],\"next\":null,"
                      "\"elevators\":[{\"elevator_id\":\"E1\",\"status\":\"idle\",\"next_open_s\":null,"
                      "\"next_open_floor\":null},{\"elevator_id\":\"E2\",\"status\":\"idle\",\"next_open_s\":null,"
                      "\"next_open_floor\":null}],\"counters\":{\"contradictions\":0,\"early_replays\":0,"
                      "\"play_overruns\":0,\"events\":0,\"visits\":0}}}");
    send("{\"type\":\"request\",\"body\":{\"request_id\":\"R1\",\"time_s\":3.1,\"src\":0,\"dst\":7}}");
    send("{\"type\":\"predict\",\"body\":{\"from\":0}}");
    sprintf(expected, "{\"type\":\"prediction\",\"body\":{\"time_s\":%.17g,\"trips\":[{\"number\":1,"
                      "\"elevator_id\":\"E1\",\"riding\":false,\"pickup_s\":%.17g,\"dropoff_s\":%.17g}],"
                      "\"next\":null,\"elevators\":[{\"elevator_id\":\"E1\",\"status\":\"at_stop\","
                      "\"next_open_s\":%.17g,\"next_open_floor\":0},{\"elevator_id\":\"E2\",\"status\":\"idle\","
                      "\"next_open_s\":null,\"next_open_floor\":null}],\"counters\":{\"contradictions\":0,"
                      "\"early_replays\":0,\"play_overruns\":0,\"events\":%ld,\"visits\":%ld}}}",
            3.1, 3.1 + OPEN_S, ride_s(3.1 + OPEN_S + BOARD_S + CLOSE_S, 0.0, 7) + OPEN_S, 3.1 + OPEN_S,
            alloc.counters.events, alloc.counters.visits);   /* the work of R1, kept by predict (test_lat.c) */
    CHECK_TEXT(reply, expected);
}

/*
 * TC-ALC-622 (TC-TWN-40): LIMIT_PREDICT_PAGE + 6 open trips: the first page holds LIMIT_PREDICT_PAGE and
 * `next` points behind them, the second holds the other 6 with `next` null and no `elevators`; a `from`
 * beyond the trips gives an empty page; a bad body is an error.
 */
static void test_tc_alc_622_predict_comes_in_pages(void)
{
    static const char *const BAD[] = {"{\"from\":-1}", "{\"from\":0.5}", "{\"from\":true}", "{}",
                                      "{\"from\":0,\"x\":1}", "{\"from\":513}", "{\"from\":1e1}", NULL};
    static char line[LINE_BYTES];   /* static: a test's stack frame stays under the 512-byte limit too */
    int i;

    alloc_init(&alloc);
    send(EXAMPLE_CONFIG);
    for (i = 0; i < PAGE_TRIPS; i++)
    {
        sprintf(line, "{\"type\":\"request\",\"body\":{\"request_id\":\"R%d\",\"time_s\":1.0,\"src\":0,\"dst\":5}}", i);
        CHECK(strstr(send(line), "\"type\":\"response\"") != NULL);
    }
    send("{\"type\":\"predict\",\"body\":{\"from\":0}}");
    CHECK_INT(count_of(reply, "\"number\":"), LIMIT_PREDICT_PAGE);
    sprintf(line, "{\"number\":%d,", LIMIT_PREDICT_PAGE);
    CHECK(strstr(reply, "{\"number\":1,") != NULL && strstr(reply, line) != NULL);
    sprintf(line, "{\"number\":%d,", LIMIT_PREDICT_PAGE + 1);
    CHECK(strstr(reply, line) == NULL);
    sprintf(line, "\"next\":%d,\"elevators\":[", LIMIT_PREDICT_PAGE);
    CHECK(strstr(reply, line) != NULL);
    CHECK(strstr(reply, "\"time_s\":1.0,") != NULL);
    CHECK_INT(count_of(reply, "\"elevator_id\":\"E1\",\"status\""), 1);
    CHECK_INT(count_of(reply, "\"elevator_id\":\"E2\",\"status\""), 1);
    sprintf(line, "{\"type\":\"predict\",\"body\":{\"from\":%d}}", LIMIT_PREDICT_PAGE);
    send(line);
    CHECK_INT(count_of(reply, "\"number\":"), PAGE_TRIPS - LIMIT_PREDICT_PAGE);
    CHECK(strstr(reply, "\"next\":null,\"counters\":") != NULL);
    CHECK(strstr(reply, "\"elevators\"") == NULL);
    send("{\"type\":\"predict\",\"body\":{\"from\":512}}");
    CHECK(strstr(reply, "\"trips\":[],\"next\":null,\"counters\":") != NULL);
    for (i = 0; BAD[i] != NULL; i++)
    {
        sprintf(line, "{\"type\":\"predict\",\"body\":%s}", BAD[i]);
        CHECK(strstr(send(line), "\"type\":\"error\"") != NULL);
    }
}

/*
 * TC-ALC-623: a predict page whose reply does not fit the caller's buffer is the short error line, and
 * the counters it would have changed are as before; sizeof(Allocator) is printed and within its budget.
 */
static void test_tc_alc_623_a_predict_that_does_not_fit_and_the_memory_budget(void)
{
    static char small[LIMIT_REPLY_BYTES];
    static const char PREDICT[] = "{\"type\":\"predict\",\"body\":{\"from\":0}}";
    AllocCounters counters;
    size_t got;

    start_e1(PERSONS);
    ask("R1", 1.0, 0, 5);
    alloc.counters.early_replays = 0;
    counters = alloc.counters;
    got = protocol_handle_line(&alloc, PREDICT, strlen(PREDICT), small, PROTOCOL_SHORT_REPLY_BYTES);
    CHECK(got > 0 && strstr(small, "reply too long") != NULL);
    CHECK(memcmp(&counters, &alloc.counters, sizeof(counters)) == 0);
    printf("sizeof(Allocator) = %lu bytes (budget %d), of which the look-ahead machine %lu\n",
           (unsigned long)sizeof(Allocator), LIMIT_ALLOCATOR_BYTES, (unsigned long)sizeof(ElevatorMachine));
    CHECK(sizeof(Allocator) <= LIMIT_ALLOCATOR_BYTES);
}

/*
 * TC-ALC-628 (TC-TWN-48): the largest first predict page fits LIMIT_REPLY_BYTES, the one reply buffer of
 * the stand-in and of the board: 16 elevators with 31-byte ids over 128 floors, each at a stop for the
 * passengers waiting at its own floor (status at_stop, every time known), a full page of LIMIT_PREDICT_PAGE
 * trips with more behind it, and every number counted at its longest text.
 */
static void test_tc_alc_628_the_largest_predict_page_fits_the_reply_limit(void)
{
    ElevatorModel shape;
    static char id[LINE_BYTES];     /* static: this test's frame was close to the 512-byte limit */
    size_t longest;
    int floor;
    int k;

    start_e1(PERSONS);
    shape = building.elevators[E1];                 /* every elevator is E1 but for its id, floors and start */
    memset(&shape.floors, 0, sizeof(shape.floors));
    for (floor = 0; floor < LIMIT_FLOORS; floor++)
    {
        floor_set_add(&shape.floors, floor);
    }
    memset(&building, 0, sizeof(building));
    building.floors = shape.floors;
    building.elevator_count = LIMIT_ELEVATORS;
    for (k = 0; k < LIMIT_ELEVATORS; k++)
    {
        ElevatorModel *e = &building.elevators[k];

        *e = shape;
        sprintf(e->id, "E%02d", k);
        memset(e->id + 3, 'x', LIMIT_ID_BYTES - 3);
        e->id[LIMIT_ID_BYTES] = '\0';
        e->initial_floor = k * SPACING;
    }
    alloc_init(&alloc);
    CHECK_INT(alloc_set_config(&alloc, &building), ALLOC_OK);
    for (k = 0; k < LIMIT_ELEVATORS + LIMIT_PREDICT_PAGE; k++)
    {
        sprintf(id, "R%d", k);
        floor = (k % LIMIT_ELEVATORS) * SPACING;
        CHECK_INT(ask(id, 1.0, floor, floor + 1), k % LIMIT_ELEVATORS);
    }
    send("{\"type\":\"predict\",\"body\":{\"from\":0}}");
    CHECK(strstr(reply, "{\"type\":\"prediction\",") == reply && strstr(reply, "null") == NULL);
    CHECK_INT(count_of(reply, "\"riding\":false"), LIMIT_PREDICT_PAGE);
    CHECK_INT(count_of(reply, "\"status\":\"at_stop\""), LIMIT_ELEVATORS);
    longest = stretched_length(reply) + 1;          /* the newline counts too */
    printf("largest predict page = %lu bytes (limit %d)\n", (unsigned long)longest, LIMIT_REPLY_BYTES);
    CHECK(longest <= LIMIT_REPLY_BYTES);
}

/* ------------------------------------------------------------------------- */
/* TESTS: found by the review of M2a                                         */
/* ------------------------------------------------------------------------- */

/*
 * Starts a fresh allocator with E1 alone, as start_e1(), but with its own door times and weight limit.
 * open_s, close_s: E1's door times, seconds. max_weight_kg: E1's limit of load, kg.
 */
static void start_e1_with(double open_s, double close_s, double max_weight_kg)
{
    start_e1(PERSONS);
    building.elevators[0].door_open_s = open_s;
    building.elevators[0].door_close_s = close_s;
    building.elevators[0].max_weight_kg = max_weight_kg;
    alloc_init(&alloc);
    CHECK_INT(alloc_set_config(&alloc, &building), ALLOC_OK);
}

/*
 * TC-ALC-624 (TC-TWN-44): door_open_s 0, door_close_s 2.5 or 0: E1 idle at 0, R1 at 3.10 from 0 to 7,
 * then R2 at 3.50 from 4 to 9. The doors-open event of the stop was made by R1's own assignment, so the
 * replay runs it after R1 joined the line: pickup 3.10 (not 3.10 + door_close_s), and no copy leaves
 * early (early_replays 0 at std 0).
 */
static void test_tc_alc_624_doors_that_open_in_no_time_are_replayed_after_the_passenger(void)
{
    static const double CLOSE[] = {CLOSE_S, 0.0};
    int k;

    for (k = 0; k < 2; k++)
    {
        start_e1_with(0.0, CLOSE[k], WEIGHT_KG);
        CHECK_INT(ask("R1", 3.1, 0, 7), E1);
        CHECK_NUMBER(alloc.tracked[E1].t_doors, 3.1);
        look_ahead(&alloc, E1, 3.1, NULL);
        CHECK_NUMBER(scratch(1)->pickup_s, 3.1);
        CHECK_NUMBER(scratch(1)->dropoff_s, ride_s(3.1 + BOARD_S + CLOSE[k], 0.0, 7));
        CHECK_INT(ask("R2", 3.5, 4, 9), E1);
        look_ahead(&alloc, E1, 3.5, NULL);
        CHECK_NUMBER(scratch(1)->pickup_s, 3.1);
        CHECK((scratch(2)->flags & TRIP_PICKED) != 0);
        CHECK_INT(alloc.counters.early_replays, 0);
        CHECK_INT(alloc.counters.play_overruns, 0);
    }
}

/*
 * TC-ALC-625 (TC-TWN-46): a report of 3 persons and 180 kg measures 60 kg a passenger; a later report
 * with nobody inside keeps it (it measures nothing), so 3 of 3 in line fit a 180 kg elevator, not 2 of 3
 * at 80 kg. A new config forgets the measurement.
 */
static void test_tc_alc_625_a_measured_passenger_weight_is_kept_after_the_elevator_empties(void)
{
    const ElevatorMachine *m;
    int i;

    start_e1_with(OPEN_S, CLOSE_S, 180.0);
    report(0.5, 0, NO_QUEUE, 0, 3, 180.0);
    report(0.6, 0, NO_QUEUE, 0, 0, 0.0);
    ask("R1", 1.0, 0, 5);
    ask("R2", 1.0, 0, 5);
    ask("R3", 1.0, 0, 5);
    m = look_ahead(&alloc, E1, 1.0, NULL);
    CHECK_NUMBER(m->passenger_weight_kg, 60.0);
    for (i = 0; i < alloc.trip_count; i++)
    {
        CHECK((alloc.scratch[i].flags & TRIP_LEFT) == 0);
    }
    CHECK_INT(alloc_set_config(&alloc, &building), ALLOC_OK);
    CHECK_NUMBER(look_ahead(&alloc, E1, 0.0, NULL)->passenger_weight_kg, KG_EACH);
}

/*
 * TC-ALC-626 (TC-TWN-45): R1 at 1.00 from 0 to 5 (E1's doors open at 3.00); R2 from 0 to 9 comes 0.5e-9 s
 * before the departure report at 7.00 that counts 2 inside. R2's request is the same instant as the
 * departure, so it stood in the line (t_req <= td + EPS, D20): both ride, R2 picked up at its own time.
 */
static void test_tc_alc_626_a_request_within_eps_before_the_departure_stood_in_its_line(void)
{
    static const int RIDING[] = {1, 2};
    const double td = 7.0;

    start_e1(PERSONS);
    ask("R1", 1.0, 0, 5);
    report(td - 0.5 * EPS, 0, 0, 2, 1, NOT_REPORTED);
    CHECK_INT(ask("R2", td - 0.5 * EPS, 0, 9), E1);
    report(td, 0, 5, 2, 2, NOT_REPORTED);
    check_numbers(true, RIDING, 2);
    check_numbers(false, NULL, 0);
    CHECK_NUMBER(trip(2)->pickup_s, td - 0.5 * EPS);
    CHECK_NUMBER(trip(1)->pickup_s, 3.0);
    CHECK_INT(alloc.counters.contradictions, 0);
    CHECK_INT(alloc.tracked[E1].status, STATUS_MOVING);
    CHECK_INT(alloc.tracked[E1].leg.target, 5);
}

/*
 * TC-ALC-627: with LIMIT_OPEN_TRIPS open trips, a look ahead with one new passenger (Least added time
 * asks it for every candidate) keeps the new passenger inside the scratch area and the copy's lists:
 * the field behind the scratch area is untouched, and the new passenger is the 513th in line, left behind.
 */
static void test_tc_alc_627_a_new_passenger_beyond_the_open_trips_limit_fits_the_scratch(void)
{
    static const double MARK = 12345.0;     /* a value the look ahead never writes */
    char id[LIMIT_ID_BYTES + 1];
    TripRecord extra;
    int i;

    start_e1(PERSONS);
    for (i = 0; i < LIMIT_OPEN_TRIPS; i++)
    {
        sprintf(id, "R%d", i);
        CHECK_INT(ask(id, 1.0, 0, 5), E1);
    }
    alloc.before_s[0] = MARK;
    memset(&extra, 0, sizeof(extra));
    extra.number = LIMIT_OPEN_TRIPS + 1;
    extra.t_req = 1.0;
    extra.src = (unsigned char)(0 - LOWEST);
    extra.dst = (unsigned char)(5 - LOWEST);
    look_ahead(&alloc, E1, 1.0, &extra);
    CHECK_NUMBER(alloc.before_s[0], MARK);
    CHECK_INT(alloc.scratch[LIMIT_OPEN_TRIPS].number, LIMIT_OPEN_TRIPS + 1);
    CHECK((alloc.scratch[LIMIT_OPEN_TRIPS].flags & TRIP_LEFT) != 0);
    CHECK_INT(alloc.counters.play_overruns, 0);
    CHECK_INT(alloc.trip_count, LIMIT_OPEN_TRIPS);
}

/* ------------------------------------------------------------------------- */
/* ENTRY                                                                     */
/* ------------------------------------------------------------------------- */

/*
 * The tests run through this table, not by direct calls: called directly, clang and zig inline every
 * test into main, whose stack frame then passes the 512-byte limit of -Wframe-larger-than (BUILD_SPEC 8.4).
 */
static void (*const TESTS[])(void) = {
    test_tc_alc_601_idle_assigned_at_its_own_floor_opens_there,
    test_tc_alc_602_idle_assigned_at_another_floor_starts_a_leg,
    test_tc_alc_603_a_moving_elevator_is_retargeted_as_the_machine_does,
    test_tc_alc_604_catch_up_puts_the_elevator_on_its_stop,
    test_tc_alc_605_a_departure_boards_the_first_n_of_the_line,
    test_tc_alc_606_passengers_who_want_the_other_way_stay,
    test_tc_alc_607_a_report_without_persons_uses_the_replay,
    test_tc_alc_608_a_boarder_after_a_reopening_keeps_its_own_pickup,
    test_tc_alc_609_an_idle_departure_ends_the_trips_that_got_off,
    test_tc_alc_610_reports_that_agree_change_nothing,
    test_tc_alc_611_a_report_at_another_stop_resets_the_model,
    test_tc_alc_612_a_report_of_another_leg_resets_the_leg,
    test_tc_alc_613_more_riders_than_reported_drops_the_last_boarded,
    test_tc_alc_614_an_idle_model_and_another_report,
    test_tc_alc_615_idle_somewhere_else_closes_every_trip,
    test_tc_alc_616_a_departure_the_line_cannot_explain,
    test_tc_alc_617_a_stop_that_should_have_ended_stays_open_until_now,
    test_tc_alc_618_a_passenger_left_behind_arrives_when_the_doors_opened,
    test_tc_alc_619_the_passenger_weight_is_80_until_a_report_measures_it,
    test_tc_alc_620_one_open_trip_more_than_the_limit_is_refused,
    test_tc_alc_621_the_example_answer_is_forecast,
    test_tc_alc_622_predict_comes_in_pages,
    test_tc_alc_623_a_predict_that_does_not_fit_and_the_memory_budget,
    test_tc_alc_624_doors_that_open_in_no_time_are_replayed_after_the_passenger,
    test_tc_alc_625_a_measured_passenger_weight_is_kept_after_the_elevator_empties,
    test_tc_alc_626_a_request_within_eps_before_the_departure_stood_in_its_line,
    test_tc_alc_627_a_new_passenger_beyond_the_open_trips_limit_fits_the_scratch,
    test_tc_alc_628_the_largest_predict_page_fits_the_reply_limit,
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
