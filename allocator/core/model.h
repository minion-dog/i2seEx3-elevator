/*
 * model.h: the allocator's tracked model of every elevator (BUILD_SPEC section 7, decisions D20 and D26).
 *
 * The model commits only what has no randomness in it: the leg, the arrival and the door-open time, all
 * by formula. Who got in and how long a stop took are settled by the departure report: a stop ends only
 * there. To look ahead (`predict`, and the cost of Least added time in M2b) it builds ONE throwaway copy:
 * the machine of machine.c, with mean boarding times, on a copy of the trips in Allocator.scratch.
 *
 * This is allocator/twin/model.py again, line for line: the same functions in the same order under the
 * same names, the same order of every floating-point operation (BUILD_SPEC section 1 rule 7). Python's
 * Tracked record is Tracked in alloc.h, its OpenTrip is TripRecord with `elevator` and TRIP_RIDING, and
 * the open trips are Allocator.trips[0 .. trip_count - 1] in the model's order: an elevator's riders are
 * its riding trips in list order (the order they boarded), its waiting passengers its other trips in list
 * order (the order they were assigned, which is the line order).
 *
 * How to use: the alloc_ functions of model.c and methods.c call these; there is nothing to run.
 * allocator/tests/test_model.c tests this part, and tests/test_parity.py compares it with the twin.
 */

#ifndef MODEL_H
#define MODEL_H

#include <stdbool.h>

#include "alloc.h"
#include "machine.h"

#ifdef __cplusplus
extern "C" {
#endif

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define STATUS_IDLE 0                   /* standing with closed doors and nothing to do */
#define STATUS_MOVING 1                 /* on a leg; it stands at the leg's target only when the leg is over */
#define STATUS_AT_STOP 2                /* at a stop, from the arrival until the departure report */
#define ALLOC_ERR_OPEN_TRIPS (-15)      /* a request beyond LIMIT_OPEN_TRIPS open trips (rule V12); as in model.py,
                                           until alloc.h's AllocError and the twin's state.py both take it over */
#define TRIP_RIDING 0x08u               /* TripRecord.flags: a departure report settled the trip as inside (D20) */

/* ------------------------------------------------------------------------- */
/* PUBLIC: the model (BUILD_SPEC 7, in its order)                            */
/* ------------------------------------------------------------------------- */

/*
 * Puts an elevator whose leg is over on its stop; runs on every message before anything else.
 * a: the allocator. e: the elevator's index. t: the message's time, seconds.
 * The doors are open door_open_s after the arrival: that is T, the drop-off of every rider for this
 * floor. The riders stay in the model until the departure report.
 */
void catch_up(Allocator *a, int e, double t);

/*
 * Takes a passenger the method gave to an elevator, as the machine's assign does (BUILD_SPEC 4.2).
 * a: the allocator; it has room for one more open trip. e: the elevator's index. p: the passenger
 * (number, t_req, src, dst; copied, its elevator and flags are set here). t: the request's time, seconds.
 * Idle: the machine's own decision starts a stop here or a leg. Moving: the leg is re-targeted exactly
 * as the machine does. At a stop: the passenger joins its line; the stop is still running.
 */
void assign(Allocator *a, int e, const TripRecord *p, double t);

/*
 * Takes one state report: fine, a departure, or a contradiction (BUILD_SPEC 7).
 * a: the allocator. e: the elevator's index. r: the report; its time does not go back (checked before).
 * A report with persons above 0 and a load sets a->passenger_kg, the weight the copies use.
 */
void on_state(Allocator *a, int e, const StateReport *r);

/*
 * Settles a stop by its departure report: who got off, who boarded, who was left behind (D20).
 * a: the allocator. e: the elevator's index, at a stop on its floor. r: the report (moving or idle).
 */
void departure(Allocator *a, int e, const StateReport *r);

/*
 * Counts a report the model cannot explain and re-anchors the elevator on it (BUILD_SPEC 7).
 * a: the allocator. e: the elevator's index. r: the report.
 */
void contradiction(Allocator *a, int e, const StateReport *r);

/*
 * Plays a throwaway copy of one elevator's plan to its end, with mean boarding times (BUILD_SPEC 7).
 * a: the allocator. e: the elevator's index. now: the time of the look, seconds.
 * extra: a new passenger to assign to the copy at `now` (Least added time), or NULL; it is copied to
 * a->scratch[a->trip_count], which exists also with LIMIT_OPEN_TRIPS open trips (MACHINE_TRIPS).
 * Returns the copy (a->machine). Each trip's result is in a->scratch at its own index (only this elevator's
 * places are written); the first door opening after now is in a->look. Nothing of the model changes but
 * the counters (events and visits count the work, check P9) and the work space.
 */
ElevatorMachine *look_ahead(Allocator *a, int e, double now, const TripRecord *extra);

#ifdef __cplusplus
}
#endif

#endif /* MODEL_H */
