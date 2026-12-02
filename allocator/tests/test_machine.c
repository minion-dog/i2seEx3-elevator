/*
 * test_machine.c: unit tests of the elevator rules in C (allocator/core/machine.c): the Leg of
 * BUILD_SPEC section 3 and the machine of section 4, on the stored cases of section 4.5.
 *
 * Run: python -m pytest tests/test_machine_parity.py -k tc_x_20
 * Test ids: TC-ALC-501 to TC-ALC-512. The program also prints sizeof(ElevatorMachine).
 *
 * Every test drives one machine the way the engine does: the earliest item first, and the elevator's
 * own event before a request that is not later by more than EPS (BUILD_SPEC section 5).
 * The elevator is E1 of contract/example.config.json: floors -2 to 20, door open 2.0 s, door close 2.5 s,
 * boarding 1.2 s (the mean: no own times here), top speed 0.8, acceleration 0.3, 13 persons, 1000 kg.
 * Each expected time is derived in a comment from these numbers and ride_s(); the bit-for-bit
 * comparison with the Python machine is tests/test_machine_parity.py.
 */

#include <math.h>
#include <stdio.h>
#include <string.h>

#include "ctest.h"
#include "machine.h"

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define OPEN_S 2.0                      /* E1: seconds for the doors to open */
#define CLOSE_S 2.5                     /* E1: seconds for the doors to close */
#define BOARD_S 1.2                     /* E1: mean seconds for one passenger to get in or out */
#define V 0.8                           /* E1: top speed, floors per second */
#define ACC 0.3                         /* E1: acceleration and braking, floors per second squared */
#define RAMP_S (V / ACC)                /* 2.6667 s from rest to top speed, and the same to brake */
#define RAMP_FLOORS (V * V / (2.0 * ACC))   /* 1.0667 floors while speeding up, and the same while braking */
#define WEIGHT_KG 80.0                  /* one passenger, kilograms */
#define LOWEST_FLOOR (-2)               /* E1's lowest floor: trip floors count from here */
#define CLOSE 1e-9                      /* two times this close, in seconds, are the same derivation */
#define MAX_SEEN 256                    /* events one test can record */
#define MAX_STOPS 32                    /* stops one test can record */
#define MAX_STEPS 10000                 /* the driver gives up after this many calls instead of hanging */
#define UNTOUCHED 77.0                  /* a time written into a trip the machine must not touch */
#define NO_TIME (-1.0)                  /* "never happened" in the lookup helpers */

/* Checks that two times are within CLOSE of each other, and prints both when they are not. */
#define CHECK_NEAR(actual, expected) \
    do \
    { \
        double near_actual = (actual); \
        double near_expected = (expected); \
        ctest_checks++; \
        if (!(fabs(near_actual - near_expected) <= CLOSE)) \
        { \
            ctest_failures++; \
            printf("FAIL %s:%d: %s is %.17g, expected %.17g\n", __FILE__, __LINE__, #actual, near_actual, \
                   near_expected); \
        } \
    } while (0)

/* ------------------------------------------------------------------------- */
/* HELPERS                                                                   */
/* ------------------------------------------------------------------------- */

/* One thing the machine reported. */
typedef struct
{
    MachineEventKind kind;
    int trip;                           /* index in the trip array, -1 for a finished stop */
    double time_s;
} Seen;

static ElevatorModel e1;                        /* the elevator of every test */
static TripRecord trips[LIMIT_OPEN_TRIPS];      /* the caller's trip storage */
static ElevatorMachine machine;                 /* static: it holds four lists of 512 indices */
static int asks[LIMIT_OPEN_TRIPS];              /* the requests still to come, in time order */
static int ask_count;
static int ask_next;                            /* the first request not handled yet */
static Seen seen[MAX_SEEN];
static int seen_count;
static MachineStop stops[MAX_STOPS];
static int stop_count;
static double departures[MAX_STOPS];
static int departure_count;
static int calls;                               /* calls the driver made */

/*
 * Records one report of the machine. context: unused. m: the machine. kind, trip, time_s: what happened.
 */
static void record(void *context, const ElevatorMachine *m, MachineEventKind kind, int trip, double time_s)
{
    (void)context;
    if (seen_count < MAX_SEEN)
    {
        seen[seen_count].kind = kind;
        seen[seen_count].trip = trip;
        seen[seen_count].time_s = time_s;
        seen_count++;
    }
    if (kind == MACHINE_STOP_DONE && stop_count < MAX_STOPS)
    {
        stops[stop_count] = m->stop;
        stop_count++;
    }
}

/* Makes a fresh E1 machine, idle at floor `initial`, for `persons` persons, and empties every record. */
static void fresh(int initial, int persons)
{
    int index;

    memset(&e1, 0, sizeof(e1));
    strcpy(e1.id, "E1");
    e1.initial_floor = initial;
    e1.max_persons = persons;
    e1.max_weight_kg = 1000.0;
    e1.door_open_s = OPEN_S;
    e1.door_close_s = CLOSE_S;
    e1.v_max = V;
    e1.accel = ACC;
    e1.boarding_mean_s = BOARD_S;
    e1.boarding_std_s = 0.3;
    e1.boarding_min_s = 0.3;
    for (index = 0; index < LIMIT_OPEN_TRIPS; index++)
    {
        memset(&trips[index], 0, sizeof(trips[index]));
        trips[index].pickup_s = UNTOUCHED;
        trips[index].dropoff_s = UNTOUCHED;
    }
    machine_init(&machine, &e1, WEIGHT_KG, trips, LOWEST_FLOOR);
    machine.report = record;
    ask_count = 0;
    ask_next = 0;
    seen_count = 0;
    stop_count = 0;
    departure_count = 0;
    calls = 0;
}

/*
 * Writes passenger R<number> into trip slot number - 1 and queues its request. Requests are queued in
 * time order. number: from 1. time_s: request time, seconds. src, dst: real floors.
 */
static void ask(int number, double time_s, int src, int dst)
{
    TripRecord *p = &trips[number - 1];

    p->number = (unsigned int)number;
    p->t_req = time_s;
    p->src = (unsigned char)(src - LOWEST_FLOOR);
    p->dst = (unsigned char)(dst - LOWEST_FLOOR);
    p->flags = 0;
    asks[ask_count] = number - 1;
    ask_count++;
}

/*
 * Runs the machine the way the engine does, until nothing is left or the next item lies after `until`.
 * until: seconds; MACHINE_INFINITY runs to the end. Every result must be 0.
 */
static void drive(double until)
{
    for (;;)
    {
        double t_ask = MACHINE_INFINITY;
        double t_own = machine.next_time;
        int result;

        if (ask_next < ask_count)
        {
            t_ask = trips[asks[ask_next]].t_req;
        }
        if (t_ask == MACHINE_INFINITY && t_own == MACHINE_INFINITY)
        {
            return;
        }
        if ((t_ask < t_own ? t_ask : t_own) > until)
        {
            return;
        }
        if (calls >= MAX_STEPS)
        {
            CHECK(calls < MAX_STEPS);
            return;
        }
        calls++;
        if (t_own <= t_ask + EPS)
        {
            result = machine_on_event(&machine, t_own);
            if (machine.departed && departure_count < MAX_STOPS)
            {
                departures[departure_count] = t_own;
                departure_count++;
            }
        }
        else
        {
            result = machine_assign(&machine, asks[ask_next], t_ask);
            ask_next++;
        }
        CHECK_INT(result, 0);
    }
}

/* Returns the time of the first report of a kind for a passenger, or NO_TIME. number: R<number>. */
static double time_of(MachineEventKind kind, int number)
{
    int index;

    for (index = 0; index < seen_count; index++)
    {
        if (seen[index].kind == kind && seen[index].trip == number - 1)
        {
            return seen[index].time_s;
        }
    }
    return NO_TIME;
}

/* Returns the E1 travel time from rest to rest by the closed formula, written here on its own. */
static double ride_s(double floors)
{
    if (floors >= 2.0 * RAMP_FLOORS)
    {
        return 2.0 * RAMP_S + (floors - 2.0 * RAMP_FLOORS) / V;
    }
    return 2.0 * sqrt(floors / ACC);
}

/* Checks every field of one recorded stop. index: which stop; the rest: the expected fields. */
static void check_stop(int index, int floor, double arrive_s, double open_s, double closing_s, double closed_s,
                       int exits, int boardings, int left_behind)
{
    CHECK(index < stop_count);
    if (index >= stop_count)
    {
        return;
    }
    CHECK_INT(stops[index].floor, floor);
    CHECK_NEAR(stops[index].arrive_s, arrive_s);
    CHECK_NEAR(stops[index].doors_open_s, open_s);
    CHECK_NEAR(stops[index].closing_start_s, closing_s);
    CHECK_NEAR(stops[index].doors_closed_s, closed_s);
    CHECK_INT(stops[index].exits, exits);
    CHECK_INT(stops[index].boardings, boardings);
    CHECK_INT(stops[index].left_behind, left_behind);
}

/* Checks the floors of the recorded stops. floors: the expected ones. count: how many. */
static void check_floors(const int *floors, int count)
{
    int index;

    CHECK_INT(stop_count, count);
    for (index = 0; index < count && index < stop_count; index++)
    {
        CHECK_INT(stops[index].floor, floors[index]);
    }
}

/* ------------------------------------------------------------------------- */
/* TESTS                                                                     */
/* ------------------------------------------------------------------------- */

/* TC-ALC-501: a Leg from rest to rest, a Leg that starts at top speed, and the braking distance. */
static void test_tc_alc_501_legs_by_formula(void)
{
    Leg leg;
    double x;
    double v;

    leg_init(&leg, 0.0, 0.0, 0.0, 7, V, ACC);
    CHECK_INT(leg.dir, 1);
    CHECK_NEAR(leg.t_end, ride_s(7.0));                 /* 5.3333 + (7 - 2.1333) / 0.8 = 11.4167 s */
    CHECK_NEAR(rest_to_rest_time(7.0, V, ACC), ride_s(7.0));
    CHECK_NEAR(rest_to_rest_time(1.0, V, ACC), ride_s(1.0));   /* short: no cruise */
    CHECK_NUMBER(rest_to_rest_time(0.0, V, ACC), 0.0);
    leg_at(&leg, -1.0, &x, &v);
    CHECK_NUMBER(x, 0.0);
    CHECK_NUMBER(v, 0.0);
    leg_at(&leg, 5.0, &x, &v);                           /* cruising: 1.0667 + 0.8 * (5 - 2.6667) */
    CHECK_NEAR(x, RAMP_FLOORS + V * (5.0 - RAMP_S));
    CHECK_NEAR(v, V);
    leg_at(&leg, leg.t_end, &x, &v);
    CHECK_NUMBER(x, 7.0);
    CHECK_NUMBER(v, 0.0);
    CHECK_NEAR(braking_distance(V, ACC), RAMP_FLOORS);
    leg_init(&leg, 10.0, 12.0, 0.0, 3, V, ACC);          /* going down */
    CHECK_INT(leg.dir, -1);
    leg_at(&leg, 10.0 + RAMP_S, &x, &v);
    CHECK_NEAR(x, 12.0 - RAMP_FLOORS);
    leg_init(&leg, 0.0, 1.0, V, 3, V, ACC);              /* at top speed, 2 floors: cruise 0.9333, brake */
    CHECK_NEAR(leg.t_end, (2.0 - RAMP_FLOORS) / V + RAMP_S);
}

/* TC-ALC-502: the contract example on E1 alone: R1 at 3.10, 0 to 7: pickup 5.10, drop-off 22.2167. */
static void test_tc_alc_502_the_contract_example(void)
{
    const int floors[] = {0, 7};
    double pickup = 3.10 + OPEN_S;                       /* 5.10 */
    double boarded = pickup + BOARD_S;                   /* 6.30 */
    double left_at = boarded + CLOSE_S;                  /* 8.80 */
    double arrive = left_at + ride_s(7.0);               /* 20.2167 */
    double dropoff = arrive + OPEN_S;                    /* 22.2167 */
    double exited = dropoff + BOARD_S;                   /* 23.4167 */
    double closed = exited + CLOSE_S;                    /* 25.9167 */

    fresh(0, 13);
    CHECK_INT(machine.phase, MACHINE_IDLE);
    CHECK_NUMBER(machine.next_time, MACHINE_INFINITY);
    ask(1, 3.10, 0, 7);
    drive(MACHINE_INFINITY);
    CHECK_INT(seen_count, 6);
    CHECK_INT(seen[0].kind, MACHINE_PICKUP);
    CHECK_INT(seen[1].kind, MACHINE_BOARDED);
    CHECK_INT(seen[2].kind, MACHINE_STOP_DONE);
    CHECK_INT(seen[3].kind, MACHINE_DROPOFF);
    CHECK_INT(seen[4].kind, MACHINE_EXITED);
    CHECK_INT(seen[5].kind, MACHINE_STOP_DONE);
    CHECK_NEAR(time_of(MACHINE_PICKUP, 1), pickup);
    CHECK_NEAR(time_of(MACHINE_BOARDED, 1), boarded);
    CHECK_NEAR(time_of(MACHINE_DROPOFF, 1), 22.0 + 13.0 / 60.0);
    CHECK_NEAR(time_of(MACHINE_EXITED, 1), exited);
    CHECK_NEAR(trips[0].pickup_s, pickup);
    CHECK_NEAR(trips[0].dropoff_s, dropoff);
    CHECK_INT(trips[0].flags, TRIP_PICKED | TRIP_DROPPED);
    check_floors(floors, 2);
    check_stop(0, 0, 3.10, pickup, boarded, left_at, 0, 1, 0);
    check_stop(1, 7, arrive, dropoff, exited, closed, 1, 0, 0);
    CHECK_INT(departure_count, 2);
    CHECK_NEAR(departures[0], left_at);
    CHECK_NEAR(departures[1], closed);
    CHECK_INT(machine.phase, MACHINE_IDLE);
    CHECK_INT(machine.floor, 7);
    CHECK_INT(machine.dir, 0);
    CHECK_INT(machine.rider_count + machine.waiting_count + machine.left_count, 0);
}

/* TC-ALC-503: R2 at 5.50 from floor 0 while the doors are open: PICKUP 5.50, in after R1 (4.5). */
static void test_tc_alc_503_a_request_while_the_doors_are_open(void)
{
    const int floors[] = {0, 5, 7};

    fresh(0, 13);
    ask(1, 3.10, 0, 7);
    ask(2, 5.50, 0, 5);
    drive(MACHINE_INFINITY);
    CHECK_NUMBER(trips[1].pickup_s, 5.50);               /* the later of 5.10 and 5.50 */
    CHECK_NEAR(time_of(MACHINE_BOARDED, 2), 7.50);       /* after R1 is in at 6.30 */
    check_stop(0, 0, 3.10, 5.10, 7.50, 10.0, 0, 2, 0);
    check_floors(floors, 3);
}

/* TC-ALC-504: R2 at 7.00 while the doors close: they close, open again: PICKUP 10.80 (4.5). */
static void test_tc_alc_504_a_request_while_the_doors_close(void)
{
    const int floors[] = {0, 0, 5, 7};

    fresh(0, 13);
    ask(1, 3.10, 0, 7);
    ask(2, 7.00, 0, 5);
    drive(8.5);
    CHECK_INT(machine.phase, MACHINE_CLOSING);
    CHECK_NEAR(machine.next_time, 8.80);
    drive(8.80 + CLOSE);
    CHECK_INT(machine.phase, MACHINE_OPENING);           /* a reopening is not a departure */
    CHECK(!machine.departed);
    CHECK_INT(departure_count, 0);
    drive(MACHINE_INFINITY);
    CHECK_NEAR(trips[1].pickup_s, 10.80);
    check_floors(floors, 4);
    check_stop(0, 0, 3.10, 5.10, 6.30, 8.80, 0, 1, 0);
    check_stop(1, 0, 8.80, 10.80, 12.0, 14.5, 0, 1, 0);
    CHECK_NEAR(departures[0], 14.5);
}

/*
 * Runs one braking case: E1 leaves 0 for 12 at 8.80; R2 asks at `time_s` from `src` to 9.
 * Checks the floors of the stops and R2's pickup.
 */
static void braking_case(double time_s, int src, const int *floors, double pickup_s)
{
    fresh(0, 13);
    ask(1, 3.10, 0, 12);
    ask(2, time_s, src, 9);
    drive(MACHINE_INFINITY);
    check_floors(floors, 4);
    CHECK_NEAR(trips[1].pickup_s, pickup_s);
}

/* TC-ALC-505: the braking pair: a stop just reachable is served on the way, one too close on a later pass. */
static void test_tc_alc_505_the_braking_pair(void)
{
    const int on_the_way[] = {0, 3, 9, 12};
    const int too_close_3[] = {0, 12, 3, 9};
    const int too_close_2[] = {0, 12, 2, 9};
    double back_at_top = 8.80 + ride_s(12.0) + OPEN_S + BOARD_S + CLOSE_S;     /* 32.1667 */

    /* At 12.55 floor 3 is 1.0667 floors away, just what E1 needs: arrives 15.2167, open 17.2167. */
    braking_case(12.55, 3, on_the_way, 12.55 + RAMP_S + OPEN_S);
    /* At 12.56 it is 0.008 floors closer: on to 12, then 9 floors down: open 48.0833. */
    braking_case(12.56, 3, too_close_3, back_at_top + ride_s(9.0) + OPEN_S);
    /* At 11.50 floor 3 is 1.9067 away: cruise 1.05 s, brake: open 17.2167 (4.5: 17.22). */
    braking_case(11.50, 3, on_the_way, 11.50 + 1.05 + RAMP_S + OPEN_S);
    /* At 11.50 floor 2 is 0.9067 away: too close. 10 floors down from 12: open 49.3333 (4.5: 49.33). */
    braking_case(11.50, 2, too_close_2, back_at_top + ride_s(10.0) + OPEN_S);
}

/* TC-ALC-506: the tie cases of 4.5: the elevator's event of the same instant comes first. */
static void test_tc_alc_506_the_tie_cases(void)
{
    const int back_again[] = {0, 5, 0, 5};
    int number;

    /* Three boardings from 3.00 end at 6.6000000000000005; R4 at 6.60: the doors close first. */
    fresh(0, 13);
    ask(1, 1.00, 0, 5);
    ask(2, 1.00, 0, 5);
    ask(3, 1.00, 0, 5);
    ask(4, 6.60, 0, 5);
    drive(MACHINE_INFINITY);
    CHECK_NEAR(trips[3].pickup_s, 11.10);                /* closing 6.60 to 9.10, reopening to 11.10 */
    CHECK_INT(stops[0].boardings, 3);
    CHECK_INT(stops[1].boardings, 1);

    /* Four boarders from 3.10: open 5.10, in by 9.899999999999999; R5 at 9.90: pickup 14.40. */
    fresh(0, 13);
    for (number = 1; number <= 4; number++)
    {
        ask(number, 3.10, 0, 5);
    }
    ask(5, 9.90, 0, 5);
    drive(MACHINE_INFINITY);
    CHECK_NEAR(trips[4].pickup_s, 14.40);
    CHECK_INT(stops[0].boardings, 4);
    CHECK_INT(stops[1].boardings, 1);

    /* R4 at the instant the doors finish closing (9.10): the elevator has left; it comes back for R4. */
    fresh(0, 13);
    ask(1, 1.00, 0, 5);
    ask(2, 1.00, 0, 5);
    ask(3, 1.00, 0, 5);
    ask(4, 9.10, 0, 5);
    drive(MACHINE_INFINITY);
    CHECK_NEAR(departures[0], 9.10);
    check_floors(back_again, 4);
    CHECK_NEAR(trips[3].pickup_s, 9.10 + 2.0 * ride_s(5.0) + 2.0 * OPEN_S + 3.0 * BOARD_S + CLOSE_S);
}

/* TC-ALC-507: 13 requests at 1.00 to 1.12 from 0 to 5: 12 fit by weight, R13 is released at 19.90. */
static void test_tc_alc_507_the_thirteenth_is_left_behind(void)
{
    int number;
    int released = 0;
    int index;

    fresh(0, 13);
    for (number = 1; number <= 13; number++)
    {
        ask(number, 1.0 + 0.01 * (double)(number - 1), 0, 5);
    }
    drive(25.0);
    /* Open 3.00; twelve boardings of 1.2 s end at 17.40 (13 * 80 kg = 1040 > 1000); closed 19.90. */
    check_stop(0, 0, 1.00, 3.00, 3.00 + 12.0 * BOARD_S, 3.00 + 12.0 * BOARD_S + CLOSE_S, 0, 12, 1);
    for (index = 0; index < seen_count; index++)
    {
        if (seen[index].kind == MACHINE_RELEASED)
        {
            released++;
            CHECK_INT(seen[index].trip, 12);
            CHECK_NEAR(seen[index].time_s, 19.90);
            CHECK(index > 0 && seen[index - 1].kind == MACHINE_STOP_DONE);
        }
    }
    CHECK_INT(released, 1);
    CHECK_INT(trips[12].flags, TRIP_LEFT);               /* no pickup; pickup_s holds arrival_s (D19) */
    CHECK_NEAR(trips[12].pickup_s, 3.00);
    CHECK_INT(departure_count, 1);
    CHECK_NEAR(departures[0], 19.90);
    CHECK_INT(machine.rider_count, 12);
    CHECK_INT(machine.waiting_count, 0);
    CHECK_INT(machine.left_count, 0);
    for (number = 1; number <= 12; number++)
    {
        CHECK_NEAR(trips[number - 1].pickup_s, 3.00);
        CHECK_INT(trips[number - 1].flags, TRIP_PICKED);
    }
}

/* TC-ALC-508: the doors reopen for a late passenger: the left-behind wait for the real departure (4.3). */
static void test_tc_alc_508_released_only_at_the_real_departure(void)
{
    int index;
    int order = 0;

    fresh(0, 2);
    ask(1, 1.00, 0, 5);
    ask(2, 1.01, 0, 5);
    ask(3, 1.02, 0, 5);
    ask(4, 6.00, 0, 5);                                  /* asks while the doors close (5.40 to 7.90) */
    drive(7.90 + CLOSE);
    CHECK_INT(machine.phase, MACHINE_OPENING);
    CHECK(!machine.departed);
    CHECK_INT(machine.left_count, 1);
    check_stop(0, 0, 1.00, 3.00, 5.40, 7.90, 0, 2, 1);
    drive(12.40 + CLOSE);
    check_stop(1, 0, 7.90, 9.90, 9.90, 12.40, 0, 0, 1);
    CHECK_INT(departure_count, 1);
    CHECK_NEAR(departures[0], 12.40);
    for (index = 0; index < seen_count; index++)
    {
        if (seen[index].kind == MACHINE_RELEASED)
        {
            CHECK_INT(seen[index].trip, 2 + order);      /* R3 then R4: boarding order */
            CHECK_NEAR(seen[index].time_s, 12.40);
            order++;
        }
    }
    CHECK_INT(order, 2);
    CHECK_NEAR(trips[2].pickup_s, 3.00);                 /* their arrival_s: where they stood in line */
    CHECK_NEAR(trips[3].pickup_s, 9.90);
    CHECK_INT(trips[3].flags, TRIP_LEFT);
    CHECK_INT(machine.left_count, 0);
    CHECK_INT(machine.phase, MACHINE_MOVING);
}

/* TC-ALC-509: next_dir, boardable and pick_target on a hand-made sweep (BUILD_SPEC 4.2). */
static void test_tc_alc_509_the_rule_functions(void)
{
    fresh(4, 13);
    ask(1, 1.0, 4, 8);                                   /* here, up */
    ask(2, 0.5, 4, 9);                                   /* here, up, earlier */
    ask(3, 2.0, 4, 1);                                   /* here, down */
    ask(4, 3.0, 6, 2);                                   /* above, wants down */
    ask(5, 3.0, 9, 1);                                   /* farther above, wants down */
    machine.waiting[0] = 0;
    machine.waiting[1] = 1;
    machine.waiting[2] = 2;
    machine.waiting[3] = 3;
    machine.waiting[4] = 4;
    machine.waiting_count = 5;
    CHECK_INT(machine_next_dir(&machine, 0.6), 1);       /* from rest toward the earliest request: R2, up */
    CHECK_INT(machine_boardable(&machine, 0.6, 1), 1);   /* R1 is not here yet */
    CHECK_INT(machine_boardable(&machine, 1.0, 1), 2);
    CHECK_INT(machine.line[0], 1);                       /* R2 first: earlier request */
    CHECK_INT(machine.line[1], 0);
    CHECK_INT(machine_boardable(&machine, 5.0, -1), 1);
    CHECK_INT(machine_pick_target(&machine, 4.0, 0.0, 1, MACHINE_NO_STOP), 9);  /* no up caller ahead: farthest turn */
    machine.waiting_count = 4;                           /* without R5 the turn floor is 6 */
    CHECK_INT(machine_pick_target(&machine, 4.0, 0.0, 1, MACHINE_NO_STOP), 6);
    CHECK_INT(machine_pick_target(&machine, 4.0, 0.0, -1, MACHINE_NO_STOP), MACHINE_NO_STOP);
    machine.riders[0] = 0;
    machine.rider_count = 1;                             /* R1 inside, for floor 8 */
    CHECK_INT(machine_next_dir(&machine, 5.0), 1);
    CHECK_INT(machine_pick_target(&machine, 4.0, 0.0, 1, MACHINE_NO_STOP), 8);
    CHECK_INT(machine_pick_target(&machine, 7.5, V, 1, MACHINE_NO_STOP), MACHINE_NO_STOP);  /* 8 too close */
    CHECK_INT(machine_pick_target(&machine, 7.5, V, 1, 8), 8);                  /* unless headed for it */
    CHECK(comes_before(&trips[1], &trips[0]));
    CHECK(!comes_before(&trips[0], &trips[0]));
    CHECK(comes_before(&trips[3], &trips[4]));           /* same time: the smaller number */
    CHECK_INT(first_in_order(&machine, machine.waiting, 4), 1);
    CHECK_INT(machine_trip_src(&machine, 3), 6);
    CHECK_INT(machine_trip_want(&machine, 3), -1);
    CHECK_INT(machine_trip_want(&machine, 0), 1);
}

/* TC-ALC-510: room by persons and by weight; the mean boarding time unless each trip has its own. */
static void test_tc_alc_510_room_and_boarding_time(void)
{
    const double own[2] = {0.7, 2.5};

    fresh(0, 2);
    CHECK(machine_has_room(&machine));
    machine.rider_count = 2;
    CHECK(!machine_has_room(&machine));
    e1.max_persons = 13;
    machine.rider_count = 12;
    CHECK(!machine_has_room(&machine));                  /* 13 * 80 = 1040 kg > 1000 */
    machine.rider_count = 11;
    CHECK(machine_has_room(&machine));
    CHECK_NUMBER(machine_boarding_time(&machine, 1), BOARD_S);
    machine.own_boarding_s = own;
    CHECK_NUMBER(machine_boarding_time(&machine, 1), 2.5);
}

/* TC-ALC-511: play_to_end counts the events of a plan; the guard is 8 * trips + 64; idle has no event. */
static void test_tc_alc_511_play_to_end_and_the_guard(void)
{
    fresh(0, 13);
    CHECK_INT(max_play_events(0), 64);
    CHECK_INT(max_play_events(5), 104);
    CHECK_INT(machine_on_event(&machine, 1.0), MACHINE_ERR_NO_EVENT);
    /* Six callers while the doors first open at floor 0 (the sweep story of TC-POL-40). */
    ask(1, 1.0, 0, 6);
    ask(2, 2.0, 4, 8);
    ask(3, 2.1, 9, 3);
    ask(4, 2.2, 7, 2);
    ask(5, 2.3, 2, 0);
    ask(6, 2.4, 1, 5);
    drive(2.5);
    /* 10 arrivals, 11 openings, 12 passengers through the door, 11 closings. */
    CHECK_INT(play_to_end(&machine), 10 + 11 + 12 + 11);
    CHECK_INT(play_to_end(&machine), 0);
    CHECK_INT(machine.phase, MACHINE_IDLE);
}

/* TC-ALC-512: the machine works only on the caller's trips in its lists, also with negative floors. */
static void test_tc_alc_512_caller_owned_storage(void)
{
    int index;

    fresh(-2, 13);
    ask(1, 0.5, -2, 3);
    ask(2, 0.6, 3, -1);
    drive(MACHINE_INFINITY);
    CHECK_NEAR(trips[0].pickup_s, 2.5);
    CHECK(trips[1].flags == (TRIP_PICKED | TRIP_DROPPED));
    for (index = 2; index < LIMIT_OPEN_TRIPS; index++)
    {
        CHECK(trips[index].pickup_s == UNTOUCHED && trips[index].dropoff_s == UNTOUCHED);
    }
    CHECK_INT(machine.floor, -1);
    printf("sizeof(ElevatorMachine) = %lu bytes\n", (unsigned long)sizeof(ElevatorMachine));
    CHECK(sizeof(ElevatorMachine) <= 4u * LIMIT_OPEN_TRIPS * sizeof(unsigned short) + 512u);
}

/* ------------------------------------------------------------------------- */
/* ENTRY                                                                     */
/* ------------------------------------------------------------------------- */

int main(void)
{
    test_tc_alc_501_legs_by_formula();
    test_tc_alc_502_the_contract_example();
    test_tc_alc_503_a_request_while_the_doors_are_open();
    test_tc_alc_504_a_request_while_the_doors_close();
    test_tc_alc_505_the_braking_pair();
    test_tc_alc_506_the_tie_cases();
    test_tc_alc_507_the_thirteenth_is_left_behind();
    test_tc_alc_508_released_only_at_the_real_departure();
    test_tc_alc_509_the_rule_functions();
    test_tc_alc_510_room_and_boarding_time();
    test_tc_alc_511_play_to_end_and_the_guard();
    test_tc_alc_512_caller_owned_storage();
    return ctest_result();
}
