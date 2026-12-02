/*
 * alloc.h: the allocator's public types and functions (PLAN I2).
 *
 * The allocator answers one question per request: which elevator? Everything it knows lives in one
 * Allocator object: no heap, no I/O, no clock, no recursion. The same code runs in the PC stand-in
 * and on the chip.
 *     model.c    what the allocator knows: the config, the last report of every elevator, service flags,
 *                and the tracked model of BUILD_SPEC section 7 with its look-ahead copy (model.h)
 *     methods.c  how it chooses: Nearest elevator or Least added time, and what `explain` tells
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
#define NEW_LEFT_OVERRUN 1000000000     /* new_left of a copy that hit MAX_PLAY_EVENTS: more than any real count
                                           (at most LIMIT_OPEN_TRIPS + 1), and it still fits a 32-bit int (8.2) */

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
    ALLOC_ERR_UNKNOWN_METHOD = -14,     /* a method that does not exist */
    ALLOC_ERR_NO_REQUEST = -16          /* `explain` before any request was answered since the config
                                           (-15 is ALLOC_ERR_OPEN_TRIPS of model.h) */
} AllocError;

/* The rule that picks the elevator (PLAN 6.4). */
typedef enum
{
    ALLOC_METHOD_NEAREST_ELEVATOR = 0,
    ALLOC_METHOD_LEAST_ADDED_TIME = 1,  /* the default after a config, from M2b on (PLAN I1) */
    ALLOC_METHOD_LAT_PARKING = 2        /* least added time, and idle elevators park where calls come from (D61) */
} AllocMethod;

#define PARK_WINDOW 20                  /* the latest requests whose source floors choose where to park (D61) */
#define NO_PARK (-1000000)              /* not sent to park; no floor is this low (LIMIT_FLOORS) */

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

/* One elevator as it is now (decision D7). Its tracked state is in Allocator.tracked (model.h). */
typedef struct
{
    StateReport last;                   /* its latest report; before the first one: standing empty at its initial floor */
    bool in_service;                    /* false while a `service` message has taken it out */
    int park_to;                        /* the floor `park` sent it to, until it gets a passenger; or NO_PARK (D61) */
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
 * model.c checks at compile time that the record fits LIMIT_TRIP_BYTES. A time is only valid while
 * its flag says so: TRIP_PICKED, TRIP_DROPPED and TRIP_LEFT of machine.h, TRIP_RIDING of model.h
 * (Python's None is a missing flag).
 */
typedef struct
{
    double t_req;                       /* time of the passenger's current request, seconds */
    double pickup_s;                    /* when the passenger boards, seconds (or arrival_s, see machine.h) */
    double dropoff_s;                   /* when the doors open at the destination, seconds */
    unsigned int number;                /* arrival order of the request, from 1 */
    unsigned char src;                  /* source floor, counted from the building's lowest floor */
    unsigned char dst;                  /* destination floor, counted the same way */
    unsigned char elevator;             /* index of the assigned elevator */
    unsigned char flags;                /* TRIP_ bits: picked, dropped, left behind (machine.h), riding (model.h) */
} TripRecord;

/*
 * The counters that `info` and `predict` return (BUILD_SPEC 7). events and visits are the work done for the
 * last request (check P9): the machine events its look-ahead copies played, and the trip records copied
 * into the scratch area. A departure report's replay and `predict` keep them as the request left them.
 */
typedef struct
{
    long contradictions;                /* reports the model could not explain */
    long early_replays;                 /* look-ahead copies that would have left a stop too early */
    long play_overruns;                 /* look-ahead copies that hit the event limit */
    long events;                        /* machine events played for the last request */
    long visits;                        /* trip records copied into the scratch for the last request */
} AllocCounters;

/* What `info` reports from the core. */
typedef struct
{
    int core;                           /* ALLOC_CORE_VERSION */
    AllocMethod method;                 /* the method in use */
    AllocCounters counters;
    long allocator_bytes;               /* sizeof(Allocator) */
} AllocInfo;

/*
 * The numbers of one elevator for the last request, kept for `explain` (BUILD_SPEC 8.2 and 8.3; the twin's
 * state.Candidate). A number is only valid while its flag says so (Python's None is a false flag). Under
 * Nearest elevator only candidate and has_room are set: that method reads only the reports.
 */
typedef struct
{
    bool candidate;                     /* in service and stopping at both floors; only candidates are explained */
    bool has_room;                      /* nobody newly left behind (Least added time); not reported full (Nearest) */
    bool has_new_left;                  /* new_left was measured */
    bool has_cost;                      /* cost_s, own_s and added_s hold numbers (only with room) */
    bool has_pickup;                    /* the new passenger is picked up in the plan with it */
    bool has_arrival;                   /* the new passenger stood in a boarding line in that plan (D19) */
    int new_left;                       /* passengers newly left behind, the new one included; NEW_LEFT_OVERRUN */
    double cost_s;                      /* own_s + added_s, seconds */
    double own_s;                       /* the new passenger's drop-off minus its request time, seconds */
    double added_s;                     /* the change of drop-off of the others who arrive in both plans, seconds */
    double pickup_s;                    /* the new passenger's pickup, seconds */
    double arrival_s;                   /* its arrival (D19), seconds */
} Candidate;

/* What `explain` tells about the last request (the twin's state.Explanation). */
typedef struct Explanation
{
    long number;                        /* the request's `number`; 0 before the first request after a config */
    AllocMethod method;                 /* the method that answered it */
    int chosen;                         /* the index of its elevator */
    Candidate candidates[LIMIT_ELEVATORS];  /* one per elevator, in config order */
} Explanation;

/*
 * The elevator rules (machine.h) need the records above, and the Allocator below holds one machine:
 * so machine.h is read here, in the middle. machine.h reads this file first in turn, before its own
 * guard, so that either header may be included first.
 */
#include "machine.h"

/* What the model commits about one elevator (BUILD_SPEC 7; Python: model.Tracked). */
typedef struct
{
    int status;                         /* STATUS_IDLE, STATUS_MOVING or STATUS_AT_STOP (model.h) */
    int floor;                          /* where it stands, or the last stop floor while moving */
    int dir;                            /* the sweep direction: +1, -1 or 0, as the machine's */
    Leg leg;                            /* the flight; valid only while status is STATUS_MOVING */
    double t_doors;                     /* T: when the doors of the running stop are fully open, seconds */
    bool from_idle;                     /* the running stop was begun by assigning its first passenger to the
                                           idle elevator: the copy replays it from idle (model.c) */
} Tracked;

/* What the last look-ahead copy found out besides the trips (Python reads the copy's finished_stops). */
typedef struct
{
    double now_s;                       /* the time of the look, seconds */
    bool opens;                         /* true when a finished stop of the copy opened after now_s + EPS */
    int open_floor;                     /* the first such stop: its floor */
    double open_s;                      /* and its doors-open time, seconds */
} LookAhead;

/* One trip of a `predict` page (BUILD_SPEC 8.3). A time that will not happen has its flag false. */
typedef struct
{
    int trip;                           /* the trip's index in Allocator.trips */
    bool riding;                        /* a departure report settled it as inside */
    bool has_pickup;                    /* false: no pickup (left behind, or the copy did not get there) */
    bool has_dropoff;                   /* false: no drop-off, for the same reasons */
    double pickup_s;                    /* seconds */
    double dropoff_s;                   /* seconds */
} PredictedTrip;

/* One page of the forecast: the trips from `from` on, and every elevator's next door opening. */
typedef struct Prediction
{
    int count;                                  /* all open trips */
    int rows;                                   /* the trips of this page, in trips[] */
    PredictedTrip trips[LIMIT_PREDICT_PAGE];
    bool opens[LIMIT_ELEVATORS];                /* per elevator: true when its doors open again after now */
    int open_floor[LIMIT_ELEVATORS];            /* where */
    double open_s[LIMIT_ELEVATORS];             /* when, seconds */
} Prediction;

/* Everything the allocator knows. One object, kept static by its user; alloc_init() makes it valid. */
typedef struct Allocator
{
    bool configured;                            /* false until the first config was accepted (rule V9) */
    AllocMethod method;                         /* the method in use */
    double time_s;                              /* the time of the last accepted message (rule V10) */
    long requests;                              /* requests answered since the config: the last `number` */
    AllocCounters counters;
    SimConfig config;                           /* the building in use */
    ElevatorState elevators[LIMIT_ELEVATORS];   /* the state of each elevator, in config order */
    Tracked tracked[LIMIT_ELEVATORS];           /* the tracked model of each elevator (BUILD_SPEC 7) */
    double passenger_kg;                        /* one passenger for the copies, kg: PASSENGER_KG until a report measures it */
    int trip_count;                             /* open trips in trips[] */
    TripRecord trips[LIMIT_OPEN_TRIPS];         /* the open trips, in the model's order (model.c) */
    TripRecord scratch[MACHINE_TRIPS];          /* the one look-ahead copy works here: scratch[i] copies trips[i],
                                                   and a new passenger of look_ahead() comes last */
    double before_s[LIMIT_OPEN_TRIPS];          /* per open trip, its drop-off in the plan of one elevator without
                                                   the new passenger (Least added time, methods.c), seconds */
    unsigned char before_flags[LIMIT_OPEN_TRIPS];   /* and its TRIP_ flags there: TRIP_DROPPED says before_s holds
                                                   a time (Python: not None), TRIP_LEFT that it was left behind */
    LookAhead look;                             /* what the last look-ahead copy found besides the trips */
    Explanation explanation;                    /* the numbers of the last request, for `explain` */
    int recent[PARK_WINDOW];                    /* a ring of the source floors of the latest requests (D61) */
    int recent_count;                           /* how many places of recent[] hold a floor, at most PARK_WINDOW */
    int recent_next;                            /* the place of recent[] the next source floor goes to */
    /*
     * The one look-ahead machine and the config draft are work space, not state: the machine points into
     * its own Allocator, and a refused config may leave anything in the draft. Both stay LAST, because
     * the tests compare every byte before `machine` to prove that a bad line changes nothing.
     */
    ElevatorMachine machine;                    /* the look-ahead copy of one elevator (model.c) */
    SimConfig draft;                            /* where protocol.c builds a config before it is accepted */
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
 * Takes a new building: checks it, copies it and resets everything else: the method is Least added time
 * again, and the last explanation is forgotten.
 * a: the allocator. cfg: the building; its single values (ranges, ids) were checked by whoever built it.
 * Returns ALLOC_OK, or, with nothing changed: ALLOC_ERR_ELEVATOR_COUNT, ALLOC_ERR_FLOOR_SPAN,
 * ALLOC_ERR_LOBBY, ALLOC_ERR_FLOOR_OUTSIDE, ALLOC_ERR_INITIAL_FLOOR, ALLOC_ERR_BOARDING_MIN,
 * ALLOC_ERR_DUPLICATE_ID (the first that applies, elevators in config order).
 */
int alloc_set_config(Allocator *a, const SimConfig *cfg);

/*
 * Chooses the method that picks the elevator.
 * a: the allocator. method: the method.
 * Returns ALLOC_OK, ALLOC_ERR_NO_CONFIG or ALLOC_ERR_UNKNOWN_METHOD.
 */
int alloc_set_method(Allocator *a, AllocMethod method);

/*
 * Takes one state report: the tracked model reads it (fine, a departure or a contradiction), and it
 * is kept as that elevator's latest.
 * a: the allocator. report: the report; report->elevator is an index, or a negative AllocError that
 * alloc_find_elevator() gave, which is then returned as it is.
 * Returns ALLOC_OK, ALLOC_ERR_NO_CONFIG, ALLOC_ERR_UNKNOWN_ELEVATOR or ALLOC_ERR_TIME_BACK.
 */
int alloc_on_state(Allocator *a, const StateReport *report);

/*
 * Takes an elevator out of service or puts it back; its tracked model is caught up first.
 * a: the allocator. elevator: its index in the config (or a negative AllocError, as in alloc_on_state).
 * time_s: the moment, seconds. in_service: false = out of service.
 * Returns ALLOC_OK, ALLOC_ERR_NO_CONFIG, ALLOC_ERR_UNKNOWN_ELEVATOR or ALLOC_ERR_TIME_BACK.
 */
int alloc_on_service(Allocator *a, int elevator, double time_s, bool in_service);

/*
 * Says where an elevator that just went idle should wait (`park`, ours, D61).
 * a: the allocator. elevator: its index or a negative code. time_s: now, seconds.
 * floor_out: gets the floor, or NO_PARK to stay; only the method least_added_time_parking parks.
 * Returns ALLOC_OK, ALLOC_ERR_NO_CONFIG, ALLOC_ERR_UNKNOWN_ELEVATOR or ALLOC_ERR_TIME_BACK.
 */
int alloc_on_park(Allocator *a, int elevator, double time_s, int *floor_out);

/*
 * Picks the floor where elevator e parks under least_added_time_parking (D61), and notes it.
 * a: the allocator, caught up. e: the elevator's index. Returns the floor or NO_PARK.
 */
int alloc_park(Allocator *a, int e);

/*
 * Answers one request: picks the elevator by the method in use (BUILD_SPEC 8.2); then the tracked
 * model takes the passenger (BUILD_SPEC 7). Its passenger gets the next `number`. The numbers of every
 * candidate are kept in a->explanation for `explain`; the counters events and visits start again from 0.
 * a: the allocator. rq: the request. elevator_out: receives the index of the chosen elevator.
 * Returns ALLOC_OK, or with nothing changed: ALLOC_ERR_NO_CONFIG, ALLOC_ERR_TIME_BACK,
 * ALLOC_ERR_SAME_FLOOR, ALLOC_ERR_OPEN_TRIPS (model.h) or ALLOC_ERR_NO_CANDIDATE.
 */
int alloc_on_request(Allocator *a, const Request *rq, int *elevator_out);

/*
 * Forecasts one page of the open trips and every elevator's next door opening with the look-ahead
 * copies (BUILD_SPEC 7 and 8.3). "Now" is the time of the last accepted message; every elevator is
 * caught up to it first. Changes the counters early_replays and play_overruns and the look-ahead work
 * space, nothing else: events and visits keep the work of the last request.
 * a: the allocator. out: receives the page. from: the index of its first trip, 0 or more.
 * cap: the most trips on the page, at most LIMIT_PREDICT_PAGE.
 * Returns the number of open trips, or ALLOC_ERR_NO_CONFIG.
 */
int alloc_predict(Allocator *a, Prediction *out, int from, int cap);

/*
 * Lists one page of the candidates of the last request, for `explain` (BUILD_SPEC 8.3, D49).
 * a: the allocator; the numbers are in a->explanation. page: receives the index of each elevator of the
 * page, in config order; room for cap. rows: receives how many it got. start: the place of the page's
 * first candidate among all candidates, 0 or more. cap: the most candidates on the page.
 * Returns the number of candidates, or ALLOC_ERR_NO_CONFIG or ALLOC_ERR_NO_REQUEST.
 */
int alloc_explain(const Allocator *a, int *page, int *rows, int start, int cap);

/*
 * Picks by the rules of Least added time from the numbers in a->explanation (BUILD_SPEC 8.2). Public only
 * so that the C tests can hand it made-up numbers, as tests/test_lat.py does with methods.choose_least.
 * a: the allocator; every candidate is measured. Returns the index of the elevator, or -1 (no candidate).
 */
int choose_least(const Allocator *a);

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
