/*
 * machine.h: the rules of one elevator in C: a flight by formula (Leg) and the state machine that moves
 * the elevator from event to event (BUILD_SPEC sections 3 and 4).
 *
 * This is sim/motion.py and sim/elevator_machine.py again, line for line: the same functions in the
 * same order, the same constants, the same order of every floating-point operation, so that both give
 * the same times bit for bit (BUILD_SPEC section 1 rule 7). The C name of a Python function is its own
 * name, with "leg_" for a method of Leg, "machine_" for a method of ElevatorMachine, and no leading "_".
 * Only what the allocator needs is here: the track pieces, the state-report floor and the planned stops
 * of the Python file belong to the simulator and have no C twin.
 *
 * Storage: the machine owns no trip. Its caller owns an array of TripRecord (alloc.h) and the
 * ElevatorMachine object itself; the machine's lists (riders, waiting, left) hold indices into that
 * array. So the model can copy one elevator's trips into its one scratch area and run a machine there.
 * A trip is known by its index in the array and identified by its `number`; ids are not stored.
 *
 * How to use: machine_init(), write trips into the array, machine_assign() each one, then run
 * machine_on_event(m, m->next_time) while next_time is finite. There is nothing to run;
 * allocator/tests/test_machine.c tests this part, and tests/test_machine_parity.py compares it with
 * the Python machine through allocator/tests/machine_trace.c.
 */

#ifndef MACHINE_H
#define MACHINE_H

#include <math.h>
#include <stdbool.h>

#include "alloc.h"
#include "alloc_limits.h"

#ifdef __cplusplus
extern "C" {
#endif

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define EPS 1e-9                    /* two times (seconds) or two positions (floors) this close are the same (PLAN 6.6) */
#define BRAKE_SLACK 1e-7            /* a stop this many floors too close to brake for still counts (PLAN 6.8) */
#define TIE_BAND_S 1e-6             /* two costs or pickup times this close, in seconds, are equal (PLAN 6.4) */
#define PLAY_EVENTS_PER_TRIP 8      /* events one passenger can cause: arrive, open, pass, closed, at two stops */
#define PLAY_EVENTS_BASE 64         /* spare events of a play, so a short plan never trips the guard (BUILD_SPEC 4.3) */
#define MACHINE_NO_STOP (FLOOR_MIN - 1)     /* "no floor": Python's None for a stop or a target */
#define MACHINE_INFINITY HUGE_VAL   /* "never": Python's math.inf; INFINITY is a float and would be promoted */

/* Bits of TripRecord.flags that the machine sets. The model may use the bits above them. */
#define TRIP_PICKED 0x01u           /* picked up: pickup_s holds the PICKUP time, which is also arrival_s */
#define TRIP_DROPPED 0x02u          /* dropoff_s holds the DROPOFF time */
#define TRIP_LEFT 0x04u             /* left behind: pickup_s holds arrival_s (decision D19); no PICKUP */

/* Why a machine function refused (Python raises MachineError or PlayOverrun). Never 0 or more. */
#define MACHINE_ERR_NO_STOP (-1)    /* a direction was chosen, or a leg is under way, and no stop lies ahead */
#define MACHINE_ERR_NO_EVENT (-2)   /* an event came to an idle machine, which expects none */
#define MACHINE_ERR_OVERRUN (-3)    /* the plan did not end within max_play_events() (BUILD_SPEC 4.3) */

/* The phase of an elevator (BUILD_SPEC 4.1). */
typedef enum
{
    MACHINE_IDLE = 0,               /* standing with closed doors and nothing to do */
    MACHINE_MOVING = 1,             /* on a leg toward a stop */
    MACHINE_OPENING = 2,            /* at a stop, the doors are opening */
    MACHINE_OPEN = 3,               /* at a stop, the doors are open; passengers go through one at a time */
    MACHINE_CLOSING = 4             /* at a stop, the doors are closing; they always finish closing */
} MachinePhase;

/* What the machine reports to its caller, in the order it happens (Python: events, finished_stops, released). */
typedef enum
{
    MACHINE_PICKUP = 0,             /* the passenger starts to get in; time = the PICKUP time */
    MACHINE_BOARDED = 1,            /* the passenger has finished getting in; time = then */
    MACHINE_DROPOFF = 2,            /* the doors are open at the passenger's destination; time = then */
    MACHINE_EXITED = 3,             /* the passenger has finished getting out; time = then */
    MACHINE_STOP_DONE = 4,          /* the doors are closed; the stop record `stop` is complete; trip = -1 */
    MACHINE_RELEASED = 5            /* a left-behind passenger is released at the departure; time = then */
} MachineEventKind;

/* ------------------------------------------------------------------------- */
/* PUBLIC: the records                                                       */
/* ------------------------------------------------------------------------- */

/* One flight toward a target floor (BUILD_SPEC section 3). It never changes after leg_init(). */
typedef struct
{
    double t0;                      /* the start, seconds */
    double x0;                      /* the position at t0, floors */
    double v0;                      /* the speed at t0 toward the target, floors per second */
    int target;                     /* the floor where it ends at rest */
    double accel;                   /* floors per second squared; braking is equal */
    int dir;                        /* +1 up, -1 down */
    double peak;                    /* the highest speed reached, floors per second */
    double t_acc;                   /* seconds spent speeding up */
    double d_acc;                   /* floors covered while speeding up */
    double cruise;                  /* floors covered at the peak speed */
    double t_cruise;                /* seconds spent cruising */
    double t_dec;                   /* seconds spent braking */
    double t_end;                   /* the arrival, seconds */
} Leg;

/* One door opening, as one row of stops.csv (Python StopRecord). Times in seconds. */
typedef struct
{
    int floor;                      /* where */
    double arrive_s;                /* standing still there (a reopening: when the doors started to open again) */
    double doors_open_s;            /* fully open */
    double closing_start_s;         /* the doors start to close */
    double doors_closed_s;          /* fully closed */
    int exits;                      /* passengers who got out */
    int boardings;                  /* passengers who got in */
    int left_behind;                /* passengers who did not fit */
} MachineStop;

struct ElevatorMachine;

/*
 * Receives what happened. context: the caller's own pointer. m: the machine. kind: what happened.
 * trip: the index of the passenger in the trip array, or -1 for MACHINE_STOP_DONE. time_s: when, seconds;
 * the event's own time, which for BOARDED and EXITED lies after the call by the passenger's own time.
 */
typedef void (*MachineReport)(void *context, const struct ElevatorMachine *m, MachineEventKind kind, int trip,
                              double time_s);

/*
 * The state of one elevator (BUILD_SPEC 4.1). The caller owns the object (static, never on the stack:
 * it holds four lists of LIMIT_OPEN_TRIPS indices) and the trip array it points to.
 */
typedef struct ElevatorMachine
{
    const ElevatorModel *model;             /* the elevator as built */
    double passenger_weight_kg;             /* the weight of one passenger, kg */
    const double *own_boarding_s;           /* NULL: every passenger takes the mean (a look-ahead copy);
                                               else each trip's own boarding time, by trip index (tests) */
    TripRecord *trips;                      /* the caller's trips; the lists below hold indices into it */
    int floor_base;                         /* the floor that TripRecord src and dst count from */
    int floor;                              /* where it stands, or the last stop floor while moving */
    MachinePhase phase;
    int dir;                                /* the sweep direction: +1 up, -1 down, 0 none */
    Leg leg;                                /* the flight; valid only while phase is MACHINE_MOVING */
    double next_time;                       /* its next own event, seconds; MACHINE_INFINITY when none */
    int rider_count;
    unsigned short riders[LIMIT_OPEN_TRIPS];    /* inside, in the order they got in */
    int waiting_count;
    unsigned short waiting[LIMIT_OPEN_TRIPS];   /* assigned, not inside */
    int left_count;
    unsigned short left[LIMIT_OPEN_TRIPS];      /* left behind at this floor, not yet released */
    int line_count;
    unsigned short line[LIMIT_OPEN_TRIPS];      /* the working list of boardable() and of the riders going out */
    double t_doors;                         /* when the doors became fully open in this stop, seconds */
    double arrive_s;                        /* when this stop started, seconds */
    MachineStop stop;                       /* this stop, valid from doors open to doors closed */
    bool departed;                          /* the last on_event was a departure: it left or went idle */
    MachineReport report;                   /* NULL: nothing is reported */
    void *report_context;                   /* handed to report */
} ElevatorMachine;

/* ------------------------------------------------------------------------- */
/* PUBLIC: motion (sim/motion.py)                                            */
/* ------------------------------------------------------------------------- */

/*
 * Computes one whole flight; the order of the operations is fixed by BUILD_SPEC section 3.
 * leg: receives the flight. t0: start, seconds. x0: position at t0, floors. v0: speed at t0 toward the
 * target, floors per second, 0 or more. target: the floor. v_max: top speed, floors per second, above 0.
 * accel: floors per second squared, above 0.
 */
void leg_init(Leg *leg, double t0, double x0, double v0, int target, double v_max, double accel);

/*
 * Gives the position and the speed at a time. leg: the flight. t: seconds.
 * x: receives the position, floors. v: receives the speed toward the target, floors per second.
 * Before t0 that is the start; from t_end on it is exactly the target, at rest.
 */
void leg_at(const Leg *leg, double t, double *x, double *v);

/* Returns the floors an elevator needs to stop. v: its speed, floors per second. accel: floors per s^2. */
double braking_distance(double v, double accel);

/*
 * Returns the seconds to travel a distance from rest to rest: the same sums as a Leg with v0 = 0.
 * d: floors, 0 or more. v_max: floors per second. accel: floors per second squared.
 */
double rest_to_rest_time(double d, double v_max, double accel);

/* ------------------------------------------------------------------------- */
/* PUBLIC: the machine (sim/elevator_machine.py)                             */
/* ------------------------------------------------------------------------- */

/*
 * Makes an idle elevator at its first floor, at time 0, with empty lists and no report function.
 * m: the machine. model: the elevator as built; kept by pointer. passenger_weight_kg: one passenger, kg.
 * trips: the caller's trip array. floor_base: the floor that a trip's src and dst count from.
 */
void machine_init(ElevatorMachine *m, const ElevatorModel *model, double passenger_weight_kg, TripRecord *trips,
                  int floor_base);

/* Returns the seconds one passenger takes to get in; the same value is used for getting out. */
double machine_boarding_time(const ElevatorMachine *m, int trip);

/* Checks whether one more passenger fits: both limits, persons and weight (PLAN 6.3). */
bool machine_has_room(const ElevatorMachine *m);

/* Returns the direction of the next leg, decided while standing at `floor`: +1, -1 or 0. t: now, s. */
int machine_next_dir(const ElevatorMachine *m, double t);

/*
 * Fills m->line with the line at this floor for one direction, in boarding order, and returns its length.
 * t: now, seconds; a passenger whose request is later is not here yet. d: +1 up or -1 down.
 */
int machine_boardable(ElevatorMachine *m, double t, int d);

/*
 * Returns the next stop of a sweep, or MACHINE_NO_STOP when no stop lies ahead.
 * x: position, floors. v: speed, floors per second. d: +1 or -1. current: the stop already headed for,
 * or MACHINE_NO_STOP; it always counts as ahead (4.3 rule 4).
 */
int machine_pick_target(const ElevatorMachine *m, double x, double v, int d, int current);

/* Decides what a standing elevator with closed doors does. t: now, s. Returns 0 or MACHINE_ERR_NO_STOP. */
int machine_decide(ElevatorMachine *m, double t);

/*
 * Takes a passenger the allocator gave to this elevator. trip: its index in the trip array, already
 * filled in. t: now, seconds. Returns 0 or MACHINE_ERR_NO_STOP.
 */
int machine_assign(ElevatorMachine *m, int trip, double t);

/* Handles the machine's own next event. t: now, s (next_time). Returns 0 or a negative MACHINE_ERR_. */
int machine_on_event(ElevatorMachine *m, double t);

/* Lets the next passenger through the open doors, or starts to close them. t: now, seconds. */
void machine_next_action(ElevatorMachine *m, double t);

/* Returns the most events a machine may need until nothing is left: 8 * trips + 64. trips: passengers. */
int max_play_events(int trips);

/*
 * Runs a machine's own events until it has none left, with nobody new assigned.
 * Returns the number of events, MACHINE_ERR_OVERRUN when the plan does not end within the guard,
 * or the error of machine_on_event().
 */
int play_to_end(ElevatorMachine *m);

/* Checks whether trip a stands before trip b in boarding order: request time, then number (4.3 rule 5). */
bool comes_before(const TripRecord *a, const TripRecord *b);

/* Returns the first trip of a list in boarding order. list: one index or more. count: how many. */
int first_in_order(const ElevatorMachine *m, const unsigned short *list, int count);

/* Returns a trip's source floor, as a real floor number. */
int machine_trip_src(const ElevatorMachine *m, int trip);

/* Returns a trip's destination floor, as a real floor number. */
int machine_trip_dst(const ElevatorMachine *m, int trip);

/* Returns a trip's direction: +1 up, -1 down. */
int machine_trip_want(const ElevatorMachine *m, int trip);

#ifdef __cplusplus
}
#endif

#endif /* MACHINE_H */
