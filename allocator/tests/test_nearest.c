/*
 * test_nearest.c: unit tests of the Allocator object and of Nearest elevator, through the C functions
 * of alloc.h (allocator/core/model.c and methods.c). No message lines here: test_protocol.c has those.
 *
 * Run: python -m pytest tests/test_c_core.py -k tc_alc_3
 * Test ids: TC-ALC-301 to TC-ALC-320. The program also prints sizeof(Allocator) (TC-ALC-318).
 *
 * The test building: floors 0 to 20 and three elevators,
 *     A (index 0): stops at 0 to 20, starts at floor 0
 *     B (index 1): stops at 0 to 20, starts at floor 10
 *     C (index 2): stops at 10 to 20 only, starts at floor 20
 * each for 10 persons and 1000 kg.
 */

#include <stdio.h>
#include <string.h>

#include "alloc.h"
#include "ctest.h"

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define A 0                             /* the index of each test elevator */
#define B 1
#define C 2
#define TOP_FLOOR 20                    /* the test building has floors 0 to 20 */
#define TEST_PERSONS 10                 /* the most persons in each test elevator */
#define TEST_WEIGHT_KG 1000.0           /* the most load in each test elevator */
#define NOT_REPORTED (-1)               /* a report without a person count, or without a load */
#define UNTOUCHED (-77)                 /* a value that must still be there after a refused call */

/* ------------------------------------------------------------------------- */
/* HELPERS                                                                   */
/* ------------------------------------------------------------------------- */

static Allocator alloc;                 /* static: far too big for the stack */
static Allocator before;                /* a copy, to prove that a refused call changed nothing */
static SimConfig building;              /* the building the tests hand to the allocator */

/*
 * Fills in one elevator of a building, with the same sizes and times for every test elevator.
 * config: the building. index: which elevator. id: its id. low, high: the floors it stops at.
 * initial: the floor where it starts.
 */
static void set_elevator(SimConfig *config, int index, const char *id, int low, int high, int initial)
{
    ElevatorModel *e = &config->elevators[index];
    int floor;

    memset(e, 0, sizeof(*e));
    strcpy(e->id, id);
    for (floor = low; floor <= high; floor++)
    {
        floor_set_add(&e->floors, floor);
    }
    e->initial_floor = initial;
    e->max_persons = TEST_PERSONS;
    e->max_weight_kg = TEST_WEIGHT_KG;
    e->door_open_s = 2.0;
    e->door_close_s = 2.5;
    e->v_max = 0.8;
    e->accel = 0.3;
    e->boarding_mean_s = 1.2;
    e->boarding_std_s = 0.3;
    e->boarding_min_s = 0.3;
}

/* Builds the test building of this file's header in `building`. */
static void make_building(void)
{
    int floor;

    memset(&building, 0, sizeof(building));
    for (floor = 0; floor <= TOP_FLOOR; floor++)
    {
        floor_set_add(&building.floors, floor);
    }
    building.elevator_count = 3;
    set_elevator(&building, A, "A", 0, TOP_FLOOR, 0);
    set_elevator(&building, B, "B", 0, TOP_FLOOR, 10);
    set_elevator(&building, C, "C", 10, TOP_FLOOR, TOP_FLOOR);
}

/* Starts a fresh allocator with the test building. */
static void start_building(void)
{
    alloc_init(&alloc);
    make_building();
    CHECK_INT(alloc_set_config(&alloc, &building), ALLOC_OK);
    CHECK_INT(alloc_set_method(&alloc, ALLOC_METHOD_NEAREST_ELEVATOR), ALLOC_OK);   /* this file tests Nearest */
}

/*
 * Sends one state report.
 * elevator: its index. time_s: the moment, seconds. floor: the reported floor.
 * persons: passengers inside, or NOT_REPORTED. load_kg: the load, or NOT_REPORTED.
 * Returns what alloc_on_state returned.
 */
static int report(int elevator, double time_s, int floor, int persons, double load_kg)
{
    StateReport state;

    memset(&state, 0, sizeof(state));
    state.elevator = elevator;
    state.time_s = time_s;
    state.floor = floor;
    state.has_persons = persons != NOT_REPORTED;
    state.persons = persons;
    state.has_load = load_kg >= 0.0;
    state.load_kg = load_kg;
    return alloc_on_state(&alloc, &state);
}

/*
 * Sends one request.
 * time_s: the moment, seconds. src, dst: the floors.
 * Returns the index of the chosen elevator, or the negative AllocError.
 */
static int ask(double time_s, int src, int dst)
{
    Request rq;
    int chosen = UNTOUCHED;
    int code;

    memset(&rq, 0, sizeof(rq));
    strcpy(rq.request_id, "R");
    rq.time_s = time_s;
    rq.src = src;
    rq.dst = dst;
    code = alloc_on_request(&alloc, &rq, &chosen);
    if (code != ALLOC_OK)
    {
        CHECK_INT(chosen, UNTOUCHED);           /* a refused request names no elevator */
        return code;
    }
    return chosen;
}

/* ------------------------------------------------------------------------- */
/* TESTS: Nearest elevator (BUILD_SPEC 8.2)                                  */
/* ------------------------------------------------------------------------- */

/* TC-ALC-301: the elevator with the smallest distance between its reported floor and the source wins. */
static void test_tc_alc_301_smallest_distance_wins(void)
{
    start_building();
    CHECK_INT(report(A, 1.0, 3, 0, 0.0), ALLOC_OK);
    CHECK_INT(report(B, 1.0, 12, 0, 0.0), ALLOC_OK);
    CHECK_INT(ask(1.0, 4, 9), A);               /* A is 1 floor away, B 8 */
    CHECK_INT(ask(1.0, 11, 2), B);              /* B is 1 away, A 8 */
    CHECK_INT(ask(1.0, 15, 12), B);             /* B is 3 away, C (at 20) 5, A 12 */
    CHECK_INT(ask(1.0, 19, 15), C);             /* C is 1 away, B 7 */
    CHECK_INT(report(A, 2.0, 18, 0, 0.0), ALLOC_OK);
    CHECK_INT(ask(2.0, 19, 15), A);             /* a newer report counts: A is now 1 away too, and first */
}

/* TC-ALC-302: before its first report an elevator counts as standing at its initial floor. */
static void test_tc_alc_302_initial_floor_before_any_report(void)
{
    start_building();
    CHECK_INT(ask(0.0, 9, 3), B);               /* B starts at 10, A at 0 */
    CHECK_INT(ask(0.0, 2, 8), A);
    CHECK_INT(ask(0.0, 18, 11), C);             /* C starts at 20 */
}

/* TC-ALC-303: on equal distance the first elevator of the config wins. */
static void test_tc_alc_303_ties_go_to_the_first_in_the_config(void)
{
    start_building();
    CHECK_INT(report(A, 1.0, 5, 0, 0.0), ALLOC_OK);
    CHECK_INT(report(B, 1.0, 5, 0, 0.0), ALLOC_OK);
    CHECK_INT(ask(1.0, 5, 9), A);               /* both stand at the source */
    CHECK_INT(report(A, 2.0, 3, 0, 0.0), ALLOC_OK);
    CHECK_INT(report(B, 2.0, 7, 0, 0.0), ALLOC_OK);
    CHECK_INT(ask(2.0, 5, 9), A);               /* one below, one above, both 2 away */
    CHECK_INT(report(A, 3.0, 0, 0, 0.0), ALLOC_OK);
    CHECK_INT(report(B, 3.0, 18, 0, 0.0), ALLOC_OK);
    CHECK_INT(ask(3.0, 19, 12), B);             /* B and C are both 1 away: B comes first */
}

/* TC-ALC-304: an elevator reported full by persons is skipped while another candidate is not full. */
static void test_tc_alc_304_reported_full_by_persons(void)
{
    start_building();
    CHECK_INT(report(A, 1.0, 5, TEST_PERSONS, 0.0), ALLOC_OK);
    CHECK_INT(report(B, 1.0, 15, 0, 0.0), ALLOC_OK);
    CHECK_INT(ask(1.0, 5, 9), B);               /* A stands at the source but is full */
    CHECK_INT(report(A, 2.0, 5, TEST_PERSONS + 3, 0.0), ALLOC_OK);
    CHECK_INT(ask(2.0, 5, 9), B);               /* more than full is full */
    CHECK_INT(report(A, 3.0, 5, TEST_PERSONS - 1, 0.0), ALLOC_OK);
    CHECK_INT(ask(3.0, 5, 9), A);               /* one seat left: not full */
}

/* TC-ALC-305: reported full by weight means load + 80 kg is above the limit; exactly at the limit is not full. */
static void test_tc_alc_305_reported_full_by_weight(void)
{
    start_building();
    CHECK_INT(report(B, 1.0, 15, 0, 0.0), ALLOC_OK);
    CHECK_INT(report(A, 1.0, 5, 1, TEST_WEIGHT_KG - PASSENGER_KG), ALLOC_OK);
    CHECK_INT(ask(1.0, 5, 9), A);               /* 920 + 80 = 1000: one more passenger still fits */
    CHECK_INT(report(A, 2.0, 5, 1, TEST_WEIGHT_KG - PASSENGER_KG + 0.5), ALLOC_OK);
    CHECK_INT(ask(2.0, 5, 9), B);               /* 920.5 + 80 is above 1000: full */
    CHECK_INT(report(A, 3.0, 5, NOT_REPORTED, TEST_WEIGHT_KG), ALLOC_OK);
    CHECK_INT(ask(3.0, 5, 9), B);               /* full by weight also without a person count */
}

/* TC-ALC-306: when every candidate is reported full, the nearest of them is taken, ties as always. */
static void test_tc_alc_306_all_candidates_full(void)
{
    start_building();
    CHECK_INT(report(A, 1.0, 5, TEST_PERSONS, 0.0), ALLOC_OK);
    CHECK_INT(report(B, 1.0, 15, TEST_PERSONS, 0.0), ALLOC_OK);
    CHECK_INT(ask(1.0, 6, 2), A);               /* C does not stop at 6 or 2; A is nearer than B */
    CHECK_INT(ask(1.0, 14, 2), B);
    CHECK_INT(ask(1.0, 10, 2), A);              /* both full, both 5 away: the first in the config */
    CHECK_INT(report(C, 2.0, 20, 0, 0.0), ALLOC_OK);
    CHECK_INT(ask(2.0, 15, 12), C);             /* C has room, so the full ones are skipped though B is nearer */
}

/* TC-ALC-307: a report without a person count and without a load never counts as full. */
static void test_tc_alc_307_report_without_persons_and_load(void)
{
    start_building();
    CHECK_INT(report(A, 1.0, 5, NOT_REPORTED, NOT_REPORTED), ALLOC_OK);
    CHECK_INT(report(B, 1.0, 15, 0, 0.0), ALLOC_OK);
    CHECK_INT(ask(1.0, 5, 9), A);
    CHECK(!alloc.elevators[A].last.has_persons);
    CHECK(!alloc.elevators[A].last.has_load);
    CHECK_INT(alloc.elevators[A].last.floor, 5);
}

/* TC-ALC-308: an elevator that is out of service is never chosen; back in service it counts again. */
static void test_tc_alc_308_out_of_service(void)
{
    start_building();
    CHECK_INT(alloc_on_service(&alloc, A, 1.0, false), ALLOC_OK);
    CHECK_INT(ask(1.0, 0, 5), B);               /* A stands at the source, but it is out */
    CHECK_INT(alloc_on_service(&alloc, B, 2.0, false), ALLOC_OK);
    CHECK_INT(ask(2.0, 0, 5), ALLOC_ERR_NO_CANDIDATE);      /* C does not stop at 0 or 5 */
    CHECK_INT(ask(2.0, 12, 18), C);
    CHECK_INT(alloc_on_service(&alloc, A, 3.0, true), ALLOC_OK);
    CHECK_INT(ask(3.0, 0, 5), A);
    CHECK_INT(alloc_on_service(&alloc, -1, 3.0, false), ALLOC_ERR_UNKNOWN_ELEVATOR);
    CHECK_INT(alloc_on_service(&alloc, 3, 3.0, false), ALLOC_ERR_UNKNOWN_ELEVATOR);
    CHECK_INT(alloc_on_service(&alloc, LIMIT_ELEVATORS, 3.0, false), ALLOC_ERR_UNKNOWN_ELEVATOR);
    CHECK_INT(alloc_on_service(&alloc, ALLOC_ERR_UNKNOWN_ELEVATOR, 3.0, false), ALLOC_ERR_UNKNOWN_ELEVATOR);
}

/* TC-ALC-309: an elevator that does not stop at the source or at the destination is never chosen. */
static void test_tc_alc_309_floors_not_served(void)
{
    start_building();
    CHECK_INT(report(C, 1.0, 5, 0, 0.0), ALLOC_OK);     /* C passes floor 5 but does not stop there */
    CHECK_INT(report(A, 1.0, 0, 0, 0.0), ALLOC_OK);
    CHECK_INT(report(B, 1.0, 20, 0, 0.0), ALLOC_OK);
    CHECK_INT(ask(1.0, 5, 12), A);              /* C is "at" the source, yet only A and B stop at 5 */
    CHECK_INT(report(C, 2.0, 15, 0, 0.0), ALLOC_OK);
    CHECK_INT(ask(2.0, 15, 5), B);              /* C stands at the source but does not stop at 5 */
    CHECK_INT(ask(2.0, 15, 16), C);             /* and it is chosen when it stops at both */
}

/* TC-ALC-310: a refused request changes nothing: same floor, floors nobody stops at, a floor outside. */
static void test_tc_alc_310_refused_requests_change_nothing(void)
{
    start_building();
    CHECK_INT(report(A, 1.0, 3, 2, 160.0), ALLOC_OK);
    CHECK_INT(ask(1.0, 3, 9), A);
    memcpy(&before, &alloc, sizeof(alloc));
    CHECK_INT(ask(2.0, 7, 7), ALLOC_ERR_SAME_FLOOR);
    CHECK_INT(ask(2.0, 3, 25), ALLOC_ERR_NO_CANDIDATE);     /* 25 is not a floor of the building */
    CHECK_INT(ask(2.0, -1, 3), ALLOC_ERR_NO_CANDIDATE);
    CHECK_INT(ask(2.0, 5000, 3), ALLOC_ERR_NO_CANDIDATE);   /* far outside every floor number */
    CHECK_INT(ask(0.5, 3, 9), ALLOC_ERR_TIME_BACK);
    CHECK(memcmp(&before, &alloc, sizeof(alloc)) == 0);
    CHECK_INT(alloc.requests, 1);
}

/* TC-ALC-311: every answered request is counted, and the clock follows the accepted messages. */
static void test_tc_alc_311_request_counter_and_clock(void)
{
    start_building();
    CHECK_INT(alloc.requests, 0);
    CHECK_INT(ask(1.5, 0, 5), A);
    CHECK_INT(ask(2.5, 0, 6), A);
    CHECK_INT(ask(2.5, 9, 3), B);
    CHECK_INT(alloc.requests, 3);
    CHECK_NUMBER(alloc.time_s, 2.5);
    CHECK_INT(report(B, 4.0, 9, 1, 80.0), ALLOC_OK);
    CHECK_NUMBER(alloc.time_s, 4.0);
    CHECK_INT(alloc.requests, 3);
}

/* TC-ALC-312: a time that goes back is refused for reports, service messages and requests (rule V10). */
static void test_tc_alc_312_time_never_goes_back(void)
{
    start_building();
    CHECK_INT(report(A, 10.0, 4, 0, 0.0), ALLOC_OK);
    CHECK_INT(report(B, 10.0, 6, 0, 0.0), ALLOC_OK);        /* the same instant is fine */
    memcpy(&before, &alloc, sizeof(alloc));
    CHECK_INT(report(A, 9.999, 9, 0, 0.0), ALLOC_ERR_TIME_BACK);
    CHECK_INT(alloc_on_service(&alloc, B, 5.0, false), ALLOC_ERR_TIME_BACK);
    CHECK_INT(ask(9.0, 4, 8), ALLOC_ERR_TIME_BACK);
    CHECK(memcmp(&before, &alloc, sizeof(alloc)) == 0);
    CHECK_INT(ask(10.0, 4, 8), A);
    CHECK_INT(alloc_on_service(&alloc, B, 10.0, false), ALLOC_OK);
    CHECK_INT(report(A, 10.5, 9, 0, 0.0), ALLOC_OK);
}

/* ------------------------------------------------------------------------- */
/* TESTS: the Allocator object                                               */
/* ------------------------------------------------------------------------- */

/* TC-ALC-313: before the first config every message is refused (rule V9); only alloc_info answers. */
static void test_tc_alc_313_config_comes_first(void)
{
    AllocInfo info;

    alloc_init(&alloc);
    CHECK_INT(report(A, 1.0, 0, 0, 0.0), ALLOC_ERR_NO_CONFIG);
    CHECK_INT(alloc_on_service(&alloc, A, 1.0, false), ALLOC_ERR_NO_CONFIG);
    CHECK_INT(ask(1.0, 0, 5), ALLOC_ERR_NO_CONFIG);
    CHECK_INT(alloc_set_method(&alloc, ALLOC_METHOD_NEAREST_ELEVATOR), ALLOC_ERR_NO_CONFIG);
    CHECK_INT(alloc_find_elevator(&alloc, "A"), ALLOC_ERR_NO_CONFIG);
    memset(&info, 0, sizeof(info));
    alloc_info(&alloc, &info);
    CHECK_INT(info.core, ALLOC_CORE_VERSION);
    CHECK_INT(info.method, ALLOC_METHOD_NEAREST_ELEVATOR);
    CHECK_INT(info.allocator_bytes, sizeof(Allocator));
    CHECK_INT(info.counters.contradictions, 0);
}

/*
 * TC-ALC-314: the methods: both are accepted, any other number is refused; explain before the first
 * request answers ALLOC_ERR_NO_REQUEST (M2b; test_lat.c tests explain itself).
 */
static void test_tc_alc_314_methods_and_explain_before_a_request(void)
{
    AllocInfo info;
    int page[LIMIT_EXPLAIN_PAGE];
    int rows = 0;

    start_building();
    CHECK_INT(alloc_set_method(&alloc, ALLOC_METHOD_LEAST_ADDED_TIME), ALLOC_OK);
    CHECK_INT(alloc_set_method(&alloc, ALLOC_METHOD_NEAREST_ELEVATOR), ALLOC_OK);
    CHECK_INT(alloc_set_method(&alloc, (AllocMethod)7), ALLOC_ERR_UNKNOWN_METHOD);
    CHECK_INT(alloc_explain(&alloc, page, &rows, 0, LIMIT_EXPLAIN_PAGE), ALLOC_ERR_NO_REQUEST);
    alloc_info(&alloc, &info);
    CHECK_INT(info.method, ALLOC_METHOD_NEAREST_ELEVATOR);
}

/* TC-ALC-315: a config that breaks a limit or a contract rule is refused, and the old config stays. */
static void test_tc_alc_315_config_rules(void)
{
    start_building();
    memcpy(&before, &alloc, sizeof(alloc));

    make_building();
    building.elevator_count = 0;
    CHECK_INT(alloc_set_config(&alloc, &building), ALLOC_ERR_ELEVATOR_COUNT);
    building.elevator_count = LIMIT_ELEVATORS + 1;
    CHECK_INT(alloc_set_config(&alloc, &building), ALLOC_ERR_ELEVATOR_COUNT);

    make_building();
    floor_set_add(&building.floors, LIMIT_FLOORS);          /* floors 0 to 128: 129 floors from end to end */
    CHECK_INT(alloc_set_config(&alloc, &building), ALLOC_ERR_FLOOR_SPAN);

    make_building();
    building.has_lobby = true;
    building.lobby = TOP_FLOOR + 1;
    CHECK_INT(alloc_set_config(&alloc, &building), ALLOC_ERR_LOBBY);                /* contract rule 7 */

    make_building();
    floor_set_add(&building.elevators[B].floors, TOP_FLOOR + 1);
    CHECK_INT(alloc_set_config(&alloc, &building), ALLOC_ERR_FLOOR_OUTSIDE);        /* contract rule 2 */

    make_building();
    building.elevators[C].initial_floor = 9;
    CHECK_INT(alloc_set_config(&alloc, &building), ALLOC_ERR_INITIAL_FLOOR);        /* contract rule 3 */

    make_building();
    building.elevators[A].boarding_min_s = 1.3;
    CHECK_INT(alloc_set_config(&alloc, &building), ALLOC_ERR_BOARDING_MIN);         /* contract rule 5 */

    make_building();
    strcpy(building.elevators[C].id, "A");
    CHECK_INT(alloc_set_config(&alloc, &building), ALLOC_ERR_DUPLICATE_ID);         /* contract rule 1 */

    make_building();
    building.elevators[A].initial_floor = TOP_FLOOR + 5;    /* two rules broken: the first elevator's is named */
    strcpy(building.elevators[C].id, "B");
    CHECK_INT(alloc_set_config(&alloc, &building), ALLOC_ERR_INITIAL_FLOOR);

    CHECK(memcmp(&before, &alloc, sizeof(alloc)) == 0);
    CHECK_INT(ask(0.0, 9, 3), B);                           /* the old building still answers */
}

/* TC-ALC-316: the values at their limits are accepted: 16 elevators, 128 floors, a lobby, equal boarding times. */
static void test_tc_alc_316_config_at_its_limits(void)
{
    static const char *const IDS[LIMIT_ELEVATORS] = {
        "E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8", "E9", "E10", "E11", "E12", "E13", "E14", "E15", "E16"};
    int i;

    alloc_init(&alloc);
    memset(&building, 0, sizeof(building));
    for (i = 0; i < LIMIT_FLOORS; i++)
    {
        floor_set_add(&building.floors, i - 2);             /* floors -2 to 125: exactly 128 */
    }
    building.has_lobby = true;
    building.lobby = 0;
    building.elevator_count = LIMIT_ELEVATORS;
    for (i = 0; i < LIMIT_ELEVATORS; i++)
    {
        set_elevator(&building, i, IDS[i], -2, LIMIT_FLOORS - 3, i);
        building.elevators[i].boarding_min_s = building.elevators[i].boarding_mean_s;
    }
    CHECK_INT(building.floors.count, LIMIT_FLOORS);
    CHECK_INT(alloc_set_config(&alloc, &building), ALLOC_OK);
    CHECK_INT(ask(0.0, 15, 125), 15);                       /* the last of 16 elevators starts at floor 15 */
    CHECK_INT(alloc_find_elevator(&alloc, "E16"), 15);
    CHECK_INT(report(15, 1.0, 125, 0, 0.0), ALLOC_OK);
}

/* TC-ALC-317: a new config resets everything: reports, service flags, the counter and the clock. */
static void test_tc_alc_317_a_new_config_resets_everything(void)
{
    start_building();
    CHECK_INT(report(A, 5.0, 17, 4, 320.0), ALLOC_OK);
    CHECK_INT(alloc_on_service(&alloc, B, 6.0, false), ALLOC_OK);
    CHECK_INT(ask(7.0, 2, 3), A);
    make_building();
    CHECK_INT(alloc_set_config(&alloc, &building), ALLOC_OK);
    CHECK_INT(alloc.requests, 0);
    CHECK_NUMBER(alloc.time_s, 0.0);
    CHECK_INT(alloc.method, ALLOC_METHOD_LEAST_ADDED_TIME);         /* the default after a config (M2b) */
    CHECK_INT(alloc_set_method(&alloc, ALLOC_METHOD_NEAREST_ELEVATOR), ALLOC_OK);
    CHECK_INT(alloc.elevators[A].last.floor, 0);
    CHECK_INT(alloc.elevators[A].last.persons, 0);
    CHECK_INT(alloc.elevators[A].last.queue_length, 0);
    CHECK(alloc.elevators[A].last.has_persons);
    CHECK(alloc.elevators[A].last.has_load);
    CHECK(alloc.elevators[B].in_service);
    CHECK_INT(ask(0.0, 9, 3), B);                           /* time 0 is fine again, and B is back at floor 10 */
    CHECK_INT(alloc_set_config(&alloc, &alloc.config), ALLOC_OK);   /* its own config handed back: also fine */
    CHECK_INT(alloc.requests, 0);
    CHECK_INT(alloc.config.elevator_count, 3);
}

/* TC-ALC-318: the Allocator object fits its memory budget of 72 KB, and a trip record fits 32 bytes (D18). */
static void test_tc_alc_318_memory_budget(void)
{
    AllocInfo info;

    printf("sizeof(Allocator) = %lu bytes (budget %d), sizeof(TripRecord) = %lu bytes (budget %d)\n",
           (unsigned long)sizeof(Allocator), LIMIT_ALLOCATOR_BYTES, (unsigned long)sizeof(TripRecord),
           LIMIT_TRIP_BYTES);
    CHECK(sizeof(Allocator) <= LIMIT_ALLOCATOR_BYTES);
    CHECK(sizeof(TripRecord) <= LIMIT_TRIP_BYTES);
    CHECK(sizeof(alloc.trips) + sizeof(alloc.trips[0]) == sizeof(alloc.scratch));   /* and a new passenger */
    CHECK_INT(sizeof(alloc.trips) / sizeof(alloc.trips[0]), LIMIT_OPEN_TRIPS);
    alloc_init(&alloc);
    alloc_info(&alloc, &info);
    CHECK_INT(info.allocator_bytes, sizeof(Allocator));
}

/* TC-ALC-319: an elevator is found by its exact id only. */
static void test_tc_alc_319_find_elevator_by_id(void)
{
    start_building();
    CHECK_INT(alloc_find_elevator(&alloc, "A"), A);
    CHECK_INT(alloc_find_elevator(&alloc, "C"), C);
    CHECK_INT(alloc_find_elevator(&alloc, "D"), ALLOC_ERR_UNKNOWN_ELEVATOR);
    CHECK_INT(alloc_find_elevator(&alloc, "a"), ALLOC_ERR_UNKNOWN_ELEVATOR);
    CHECK_INT(alloc_find_elevator(&alloc, "AB"), ALLOC_ERR_UNKNOWN_ELEVATOR);
    CHECK_INT(alloc_find_elevator(&alloc, ""), ALLOC_ERR_UNKNOWN_ELEVATOR);
    CHECK_INT(report(ALLOC_ERR_UNKNOWN_ELEVATOR, 1.0, 0, 0, 0.0), ALLOC_ERR_UNKNOWN_ELEVATOR);
    CHECK_INT(report(3, 1.0, 0, 0, 0.0), ALLOC_ERR_UNKNOWN_ELEVATOR);
}

/* TC-ALC-320: a set of floors: floors are added once, found again, and counted; outside the range is refused. */
static void test_tc_alc_320_floor_sets(void)
{
    FloorSet set;

    memset(&set, 0, sizeof(set));
    CHECK(!floor_set_has(&set, 0));
    CHECK(floor_set_add(&set, 7));
    CHECK(floor_set_add(&set, -2));
    CHECK(floor_set_add(&set, 12));
    CHECK(!floor_set_add(&set, 7));                         /* twice */
    CHECK(floor_set_has(&set, 7));
    CHECK(floor_set_has(&set, -2));
    CHECK(!floor_set_has(&set, 8));
    CHECK_INT(set.count, 3);
    CHECK_INT(set.lowest, -2);
    CHECK_INT(set.highest, 12);
    CHECK(floor_set_add(&set, FLOOR_MIN));
    CHECK(floor_set_add(&set, FLOOR_MAX));
    CHECK(floor_set_has(&set, FLOOR_MIN));
    CHECK(floor_set_has(&set, FLOOR_MAX));
    CHECK(!floor_set_add(&set, FLOOR_MIN - 1));
    CHECK(!floor_set_add(&set, FLOOR_MAX + 1));
    CHECK(!floor_set_has(&set, FLOOR_MIN - 1));
    CHECK(!floor_set_has(&set, FLOOR_MAX + 1));
    CHECK(!floor_set_has(&set, 1000000));
    CHECK_INT(set.count, 5);
    CHECK_INT(set.lowest, FLOOR_MIN);
    CHECK_INT(set.highest, FLOOR_MAX);
}

/* ------------------------------------------------------------------------- */
/* ENTRY                                                                     */
/* ------------------------------------------------------------------------- */

int main(void)
{
    test_tc_alc_301_smallest_distance_wins();
    test_tc_alc_302_initial_floor_before_any_report();
    test_tc_alc_303_ties_go_to_the_first_in_the_config();
    test_tc_alc_304_reported_full_by_persons();
    test_tc_alc_305_reported_full_by_weight();
    test_tc_alc_306_all_candidates_full();
    test_tc_alc_307_report_without_persons_and_load();
    test_tc_alc_308_out_of_service();
    test_tc_alc_309_floors_not_served();
    test_tc_alc_310_refused_requests_change_nothing();
    test_tc_alc_311_request_counter_and_clock();
    test_tc_alc_312_time_never_goes_back();
    test_tc_alc_313_config_comes_first();
    test_tc_alc_314_methods_and_explain_before_a_request();
    test_tc_alc_315_config_rules();
    test_tc_alc_316_config_at_its_limits();
    test_tc_alc_317_a_new_config_resets_everything();
    test_tc_alc_318_memory_budget();
    test_tc_alc_319_find_elevator_by_id();
    test_tc_alc_320_floor_sets();
    return ctest_result();
}
