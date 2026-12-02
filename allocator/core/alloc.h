/*
 * alloc.h: the allocator's public types and functions (PLAN I2).
 *
 * The allocator answers one question per request: which elevator? Everything it knows lives in one
 * Allocator object: no heap, no I/O, no clock, no recursion. The same code runs in the PC stand-in
 * and on the chip.
 *     model.c    what the allocator knows: the config, the last report of every elevator, service flags
 *     methods.c  how it chooses: Nearest elevator (Least added time comes in M2b)
 *     protocol.c the one place that turns message lines into calls of these functions
 *
 * How to use: keep one static Allocator, call alloc_init() once, then alloc_set_config() and the
 * alloc_on_ functions. Every function that can fail returns 0 or more on success and a negative
 * AllocError otherwise, and changes nothing when it fails. There is nothing to run;
 * allocator/tests/test_nearest.c tests this part.
 */

#ifndef ALLOC_H
#define ALLOC_H

#include <stdbool.h>
#include <stddef.h>

#include "alloc_limits.h"

#ifdef __cplusplus
extern "C" {
#endif

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define ALLOC_CORE_VERSION 1            /* goes up when the rules of the core change; `info` reports it */
#define PASSENGER_KG 80.0               /* the weight the allocator assumes for one passenger, in kg (D11) */
#define FLOOR_SET_BYTES ((FLOOR_MAX - FLOOR_MIN + 1) / 8)   /* one bit for every floor number there is */

#ifndef ALLOC_BUILD_NAME                /* which build answers; `info` reports it */
#ifdef ESP_PLATFORM
#define ALLOC_BUILD_NAME "esp32"        /* the firmware; its build may pass a more exact name with -D */
#else
#define ALLOC_BUILD_NAME "pc"           /* the stand-in */
#endif
#endif

/* Why a function refused. The values are negative, so a result of 0 or more always means success. */
typedef enum
{
    ALLOC_OK = 0,
    ALLOC_ERR_NO_CONFIG = -1,           /* a message came before the first accepted config (rule V9) */
    ALLOC_ERR_NOT_SUPPORTED = -2,       /* this part is not built yet */
    ALLOC_ERR_ELEVATOR_COUNT = -3,      /* fewer than 1 or more than LIMIT_ELEVATORS elevators (rule V12) */
    ALLOC_ERR_FLOOR_SPAN = -4,          /* the building spans more than LIMIT_FLOORS floors (rule V12) */
    ALLOC_ERR_DUPLICATE_ID = -5,        /* two elevators have the same id (contract rule 1) */
    ALLOC_ERR_FLOOR_OUTSIDE = -6,       /* an elevator stops at a floor the building does not have (rule 2) */
    ALLOC_ERR_INITIAL_FLOOR = -7,       /* an elevator starts at a floor it does not stop at (rule 3) */
    ALLOC_ERR_BOARDING_MIN = -8,        /* the smallest boarding time is above the mean (rule 5) */
    ALLOC_ERR_LOBBY = -9,               /* the lobby is not a floor of the building (rule 7) */
    ALLOC_ERR_UNKNOWN_ELEVATOR = -10,   /* no elevator has this id or this index (rule V9) */
    ALLOC_ERR_TIME_BACK = -11,          /* the time lies before the last accepted message (rule V10) */
    ALLOC_ERR_SAME_FLOOR = -12,         /* a request from a floor to that same floor (contract rule 6) */
    ALLOC_ERR_NO_CANDIDATE = -13,       /* no elevator in service stops at both floors (rule 6, BUILD_SPEC 8.2) */
    ALLOC_ERR_UNKNOWN_METHOD = -14      /* a method that does not exist */
} AllocError;

/* The rule that picks the elevator (PLAN 6.4). */
typedef enum
{
    ALLOC_METHOD_NEAREST_ELEVATOR = 0,
    ALLOC_METHOD_LEAST_ADDED_TIME = 1   /* built in M2b; until then alloc_set_method() refuses it */
} AllocMethod;

/* ------------------------------------------------------------------------- */
/* PUBLIC: the records                                                       */
/* ------------------------------------------------------------------------- */

/* A set of floors: one bit for every floor number from FLOOR_MIN to FLOOR_MAX. All zero is the empty set. */
typedef struct
{
    int count;                              /* how many floors are in the set */
    int lowest;                             /* the lowest of them; meaningless while count is 0 */
    int highest;                            /* the highest of them; meaningless while count is 0 */
    unsigned char bits[FLOOR_SET_BYTES];    /* bit (floor - FLOOR_MIN) is 1 when the floor is in the set */
} FloorSet;

/* One elevator as it was built (decision D7): what the config says about it. */
typedef struct
{
    char id[LIMIT_ID_BYTES + 1];        /* zero-ended, kept exactly as it came */
    FloorSet floors;                    /* the floors it stops at */
    int initial_floor;                  /* where it stands at time 0, doors closed */
    int max_persons;                    /* the most passengers at once */
    double max_weight_kg;               /* the most load, in kg */
    double door_open_s;                 /* seconds from standing still to doors fully open */
    double door_close_s;                /* seconds from the start of closing until it can move */
    double v_max;                       /* top speed, floors per second */
    double accel;                       /* acceleration and braking, floors per second squared */
    double boarding_mean_s;             /* mean time one passenger takes to board or to leave, seconds */
    double boarding_std_s;              /* its standard deviation, seconds */
    double boarding_min_s;              /* its smallest value, seconds */
} ElevatorModel;

/* The building and its elevators: what a `config` message carries, as far as the allocator needs it. */
typedef struct
{
    FloorSet floors;                            /* every floor the building has */
    bool has_lobby;                             /* true when the config names a lobby floor */
    int lobby;                                  /* that floor; it is only checked (contract rule 7) */
    int elevator_count;                         /* 1 to LIMIT_ELEVATORS */
    ElevatorModel elevators[LIMIT_ELEVATORS];   /* in the order of the config: the order that breaks ties */
} SimConfig;

/* One state report of one elevator: what a `state` message carries (BUILD_SPEC 6). */
typedef struct
{
    int elevator;                       /* index of the elevator in the config */
    int floor;                          /* standing: its floor; moving: a floor behind it, never its target */
    int queue_length;                   /* how many stops the report lists; 0 means idle */
    int queue_head;                     /* the first of them: the stop it stands at or heads for */
    int persons;                        /* passengers inside; only when has_persons is true */
    bool has_persons;                   /* false when the report came without a person count */
    bool has_load;                      /* false when the report came without a load */
    double load_kg;                     /* the load inside, in kg; only when has_load is true */
    double time_s;                      /* the moment of the report, seconds */
} StateReport;

/* One elevator as it is now (decision D7). M2a adds the tracked state: status, leg, door-open time. */
typedef struct
{
    StateReport last;                   /* its latest report; before the first one: standing empty at its initial floor */
    bool in_service;                    /* false while a `service` message has taken it out */
} ElevatorState;

/* One request: one passenger asks to go from one floor to another. */
typedef struct
{
    char request_id[LIMIT_ID_BYTES + 1];    /* zero-ended, kept exactly as it came */
    double time_s;                          /* the moment of the request, seconds */
    int src;                                /* the floor where the passenger waits */
    int dst;                                /* the floor the passenger wants to reach */
} Request;

/*
 * One open trip: a passenger who was assigned and has not arrived yet (BUILD_SPEC 4.1 and 7).
 * M1 only reserves the memory, so that the budget of 72 KB is real from the first day. M2a fills the
 * records in and may reshape the fields; model.c checks at compile time that the record still fits
 * LIMIT_TRIP_BYTES. Because M1 stores no trip, it does not yet refuse a request beyond
 * LIMIT_OPEN_TRIPS open trips (rule V12): M2a must, and TC-ALC-6 (tests/test_c_core.py) waits for it.
 */
typedef struct
{
    double t_req;                       /* time of the passenger's current request, seconds */
    double pickup_s;                    /* when the passenger boards, seconds */
    double dropoff_s;                   /* when the doors open at the destination, seconds */
    unsigned int number;                /* arrival order of the request, from 1 */
    unsigned char src;                  /* source floor, counted from the building's lowest floor */
    unsigned char dst;                  /* destination floor, counted the same way */
    unsigned char elevator;             /* index of the assigned elevator */
    unsigned char flags;                /* M2a: riding, left behind */
} TripRecord;

/* The counters that `info` and `predict` return (BUILD_SPEC 7). All stay 0 in M1. */
typedef struct
{
    long contradictions;                /* reports the model could not explain */
    long early_replays;                 /* look-ahead copies that would have left a stop too early */
    long play_overruns;                 /* look-ahead copies that hit the event limit */
    long events;                        /* machine events played for the last request */
    long visits;                        /* trips looked at for the last request */
} AllocCounters;

/* What `info` reports from the core. */
typedef struct
{
    int core;                           /* ALLOC_CORE_VERSION */
    AllocMethod method;                 /* the method in use */
    AllocCounters counters;
    long allocator_bytes;               /* sizeof(Allocator) */
} AllocInfo;

/* The results of `predict` and `explain`. M2a and M2b define them; M1 only names them. */
typedef struct Prediction Prediction;
typedef struct Explanation Explanation;

/* Everything the allocator knows. One object, kept static by its user; alloc_init() makes it valid. */
typedef struct
{
    bool configured;                            /* false until the first config was accepted (rule V9) */
    AllocMethod method;                         /* the method in use */
    double time_s;                              /* the time of the last accepted message (rule V10) */
    long requests;                              /* requests answered since the config: the last `number` */
    AllocCounters counters;
    SimConfig config;                           /* the building in use */
    ElevatorState elevators[LIMIT_ELEVATORS];   /* the state of each elevator, in config order */
    TripRecord trips[LIMIT_OPEN_TRIPS];         /* reserved for M2a: the open trips */
    TripRecord scratch[LIMIT_OPEN_TRIPS];       /* reserved for M2a: the one look-ahead copy works here */
    double before_s[LIMIT_OPEN_TRIPS];          /* reserved for M2b: drop-offs of the plan without the new passenger */
    /*
     * Where protocol.c builds a config before it is accepted. The draft is not part of the state: a
     * refused config may leave anything here. It stays the LAST member, because the tests compare
     * every byte before it to prove that a bad line changes nothing.
     */
    SimConfig draft;
} Allocator;

/* ------------------------------------------------------------------------- */
/* PUBLIC: the functions                                                     */
/* ------------------------------------------------------------------------- */

/*
 * Makes an Allocator empty: no config, nothing known. Call it once before anything else.
 * a: the object to set up.
 */
void alloc_init(Allocator *a);

/*
 * Takes a new building: checks it, copies it and resets everything else, the method included.
 * a: the allocator. cfg: the building; its single values (ranges, ids) were checked by whoever built it.
 * Returns ALLOC_OK, or, with nothing changed: ALLOC_ERR_ELEVATOR_COUNT, ALLOC_ERR_FLOOR_SPAN,
 * ALLOC_ERR_LOBBY, ALLOC_ERR_FLOOR_OUTSIDE, ALLOC_ERR_INITIAL_FLOOR, ALLOC_ERR_BOARDING_MIN,
 * ALLOC_ERR_DUPLICATE_ID (the first that applies, elevators in config order).
 */
int alloc_set_config(Allocator *a, const SimConfig *cfg);

/*
 * Chooses the method that picks the elevator.
 * a: the allocator. method: the method.
 * Returns ALLOC_OK, ALLOC_ERR_NO_CONFIG, ALLOC_ERR_NOT_SUPPORTED (Least added time, until M2b)
 * or ALLOC_ERR_UNKNOWN_METHOD.
 */
int alloc_set_method(Allocator *a, AllocMethod method);

/*
 * Takes one state report and remembers it as that elevator's latest.
 * a: the allocator. report: the report; report->elevator is an index, or a negative AllocError that
 * alloc_find_elevator() gave, which is then returned as it is.
 * Returns ALLOC_OK, ALLOC_ERR_NO_CONFIG, ALLOC_ERR_UNKNOWN_ELEVATOR or ALLOC_ERR_TIME_BACK.
 */
int alloc_on_state(Allocator *a, const StateReport *report);

/*
 * Takes an elevator out of service or puts it back.
 * a: the allocator. elevator: its index in the config (or a negative AllocError, as in alloc_on_state).
 * time_s: the moment, seconds. in_service: false = out of service.
 * Returns ALLOC_OK, ALLOC_ERR_NO_CONFIG, ALLOC_ERR_UNKNOWN_ELEVATOR or ALLOC_ERR_TIME_BACK.
 */
int alloc_on_service(Allocator *a, int elevator, double time_s, bool in_service);

/*
 * Answers one request: picks the elevator by the method in use (BUILD_SPEC 8.2).
 * a: the allocator. rq: the request. elevator_out: receives the index of the chosen elevator.
 * Returns ALLOC_OK, ALLOC_ERR_NO_CONFIG, ALLOC_ERR_TIME_BACK, ALLOC_ERR_SAME_FLOOR
 * or ALLOC_ERR_NO_CANDIDATE.
 */
int alloc_on_request(Allocator *a, const Request *rq, int *elevator_out);

/*
 * Predicts the pickup and drop-off of the open trips. Built in M2a.
 * a: the allocator. out: receives the prediction. from: the first trip of the page. cap: trips per page.
 * Returns ALLOC_ERR_NOT_SUPPORTED in M1.
 */
int alloc_predict(Allocator *a, Prediction *out, int from, int cap);

/*
 * Tells every candidate's numbers for the last request. Built in M2b.
 * a: the allocator. out: receives the explanation.
 * Returns ALLOC_ERR_NOT_SUPPORTED in M1.
 */
int alloc_explain(const Allocator *a, Explanation *out);

/*
 * Reports the core's version, method, counters and memory size. Works before a config too.
 * a: the allocator. out: receives the numbers.
 */
void alloc_info(const Allocator *a, AllocInfo *out);

/*
 * Finds an elevator by its id.
 * a: the allocator. id: zero-ended.
 * Returns its index in the config, ALLOC_ERR_NO_CONFIG or ALLOC_ERR_UNKNOWN_ELEVATOR.
 */
int alloc_find_elevator(const Allocator *a, const char *id);

/*
 * Adds one floor to a set of floors.
 * set: the set. floor: the floor number.
 * Returns true when it was added; false when it was in the set already or lies outside
 * FLOOR_MIN to FLOOR_MAX.
 */
bool floor_set_add(FloorSet *set, int floor);

/*
 * Tells whether a floor is in a set of floors.
 * set: the set. floor: any number. Returns true when it is in the set.
 */
bool floor_set_has(const FloorSet *set, int floor);

#ifdef __cplusplus
}
#endif

#endif /* ALLOC_H */
