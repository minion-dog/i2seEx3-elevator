/*
 * methods.c: how the allocator chooses an elevator for a request (BUILD_SPEC 8.2).
 *
 * Today there is one method, Nearest elevator: it reads only the latest report of every elevator.
 * M2b adds Least added time and `explain` here. After every answer the tracked model of model.c takes
 * the passenger (BUILD_SPEC 7), whichever method chose the elevator. This is allocator/twin/methods.py
 * again: the same functions in the same order. alloc.h says what each public function does.
 * There is nothing to run here; allocator/tests/test_nearest.c and test_model.c test this file.
 */

#include <string.h>

#include "alloc.h"
#include "model.h"

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define NO_ELEVATOR (-1)                /* no candidate was found yet */

/* ------------------------------------------------------------------------- */
/* HELPERS                                                                   */
/* ------------------------------------------------------------------------- */

/*
 * Tells whether an elevator's latest report says it is full (PLAN 6.4).
 * model: the elevator as built. last: its latest report.
 * Returns true when the report counts max_persons or more, or when one more passenger of
 * PASSENGER_KG would pass max_weight_kg. A number the report did not carry never makes it full.
 */
static bool reported_full(const ElevatorModel *model, const StateReport *last)
{
    if (last->has_persons && last->persons >= model->max_persons)
    {
        return true;
    }
    return last->has_load && last->load_kg + PASSENGER_KG > model->max_weight_kg;
}

/*
 * Picks by Nearest elevator: the candidate whose reported floor is the fewest floors from the source.
 * Candidates are in service and stop at both floors. Full ones lose to any that is not full.
 * Ties go to the first in the config, because a later elevator must be strictly better to win.
 * a: the allocator, with a config. src, dst: the request's floors.
 * Returns the index of the elevator, or NO_ELEVATOR when there is no candidate.
 */
static int nearest_elevator(const Allocator *a, int src, int dst)
{
    int best = NO_ELEVATOR;
    int best_distance = 0;              /* floors between the best one's reported floor and the source */
    bool best_full = false;
    int i;

    for (i = 0; i < a->config.elevator_count; i++)
    {
        const ElevatorModel *model = &a->config.elevators[i];
        const ElevatorState *state = &a->elevators[i];
        int distance = state->last.floor - src;
        bool full = reported_full(model, &state->last);

        if (!state->in_service || !floor_set_has(&model->floors, src) || !floor_set_has(&model->floors, dst))
        {
            continue;
        }
        if (distance < 0)
        {
            distance = -distance;
        }
        if (best == NO_ELEVATOR || (best_full && !full) || (best_full == full && distance < best_distance))
        {
            best = i;
            best_distance = distance;
            best_full = full;
        }
    }
    return best;
}

/* ------------------------------------------------------------------------- */
/* PUBLIC                                                                    */
/* ------------------------------------------------------------------------- */

/* Chooses the method that picks the elevator (details in alloc.h). */
int alloc_set_method(Allocator *a, AllocMethod method)
{
    if (!a->configured)
    {
        return ALLOC_ERR_NO_CONFIG;
    }
    if (method == ALLOC_METHOD_LEAST_ADDED_TIME)
    {
        return ALLOC_ERR_NOT_SUPPORTED;
    }
    if (method != ALLOC_METHOD_NEAREST_ELEVATOR)
    {
        return ALLOC_ERR_UNKNOWN_METHOD;
    }
    a->method = method;
    return ALLOC_OK;
}

/* Answers one request (details in alloc.h). */
int alloc_on_request(Allocator *a, const Request *rq, int *elevator_out)
{
    TripRecord p;
    int chosen;
    int e;

    if (!a->configured)
    {
        return ALLOC_ERR_NO_CONFIG;
    }
    if (!(rq->time_s >= a->time_s))         /* written this way round so that "not a number" is refused too */
    {
        return ALLOC_ERR_TIME_BACK;
    }
    if (rq->src == rq->dst)
    {
        return ALLOC_ERR_SAME_FLOOR;
    }
    if (a->trip_count >= LIMIT_OPEN_TRIPS)  /* rule V12: one open trip more than the limit */
    {
        return ALLOC_ERR_OPEN_TRIPS;
    }
    chosen = nearest_elevator(a, rq->src, rq->dst);
    if (chosen == NO_ELEVATOR)
    {
        return ALLOC_ERR_NO_CANDIDATE;
    }
    a->time_s = rq->time_s;
    a->requests++;
    for (e = 0; e < a->config.elevator_count; e++)  /* catch_up runs on every message, before anything else */
    {
        catch_up(a, e, rq->time_s);
    }
    memset(&p, 0, sizeof(p));
    p.number = (unsigned int)a->requests;
    p.t_req = rq->time_s;
    p.src = (unsigned char)(rq->src - a->config.floors.lowest);    /* a candidate serves both: inside the building */
    p.dst = (unsigned char)(rq->dst - a->config.floors.lowest);
    assign(a, chosen, &p, rq->time_s);
    *elevator_out = chosen;
    return ALLOC_OK;
}

/* Tells every candidate's numbers for the last request: built in M2b (details in alloc.h). */
int alloc_explain(const Allocator *a, Explanation *out)
{
    (void)a;
    (void)out;
    return ALLOC_ERR_NOT_SUPPORTED;
}
