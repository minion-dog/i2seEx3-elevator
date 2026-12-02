/*
 * methods.c: how the allocator chooses an elevator for a request (BUILD_SPEC 8.2).
 *
 * Two methods. Nearest elevator reads only the latest report of every elevator. Least added time, the
 * default after a config, plays every candidate's plan forward twice with the look-ahead copy of model.c,
 * without and with the new passenger, and takes the lowest cost by the tie rules of BUILD_SPEC 8.2. After
 * every answer the tracked model takes the passenger (BUILD_SPEC 7), whichever method chose the elevator,
 * and the numbers of every candidate stay in a->explanation for `explain` (BUILD_SPEC 8.3).
 * This is allocator/twin/methods.py again, line for line: the same functions in the same order, the same
 * constants, the same order of every floating-point operation (the sum of added times: a plain loop in
 * order of number). alloc.h says what each public function does.
 * There is nothing to run here; allocator/tests/test_nearest.c, test_model.c and test_lat.c test this file.
 */

#include <string.h>

#include "alloc.h"
#include "machine.h"
#include "model.h"

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define NO_ELEVATOR (-1)                /* no candidate was found yet */
#define NO_TRIP (-1)                    /* no open trip was found yet */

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

/*
 * Tells whether an elevator is a candidate of a request: in service and stopping at both floors.
 * a: the allocator, with a config. e: the elevator's index. src, dst: the request's floors.
 */
static bool is_candidate(const Allocator *a, int e, int src, int dst)
{
    const ElevatorModel *model = &a->config.elevators[e];

    return a->elevators[e].in_service && floor_set_has(&model->floors, src) && floor_set_has(&model->floors, dst);
}

/*
 * Keeps what Nearest elevator knows of each candidate for `explain`: whether it is reported full.
 * a: the allocator; a->explanation was started for this request. src, dst: the request's floors.
 * Nearest elevator plays no plan, so every time and new_left stay without their flags.
 */
static void explain_nearest(Allocator *a, int src, int dst)
{
    int e;

    for (e = 0; e < a->config.elevator_count; e++)
    {
        if (is_candidate(a, e, src, dst))
        {
            Candidate *c = &a->explanation.candidates[e];

            c->candidate = true;
            c->has_room = !reported_full(&a->config.elevators[e], &a->elevators[e].last);
        }
    }
}

/*
 * Measures one candidate of Least added time (BUILD_SPEC 8.2) into a->explanation.candidates[e].
 * a: the allocator, caught up to the request's time. e: the candidate's index. p: the new passenger,
 * not assigned yet; its t_req is now, in seconds.
 * The plan without the passenger (before) and with it (after) are played by look_ahead(). Newly left
 * behind: left behind in after and not in before, the new passenger included. With room (nobody newly
 * left behind): own = the new passenger's drop-off - t_req; added = the sum, with its sign, of the
 * change of drop-off of every passenger who arrives in both plans, added in order of `number`;
 * cost = own + added. A copy that overran has no room and new_left NEW_LEFT_OVERRUN.
 */
static void measure(Allocator *a, int e, const TripRecord *p)
{
    Candidate *c = &a->explanation.candidates[e];
    int n = a->trip_count;
    long overruns = a->counters.play_overruns;
    const TripRecord *added_trip;           /* the new passenger in the plan with it (Python: new) */
    int new_left;
    double added;
    unsigned int last;                      /* the number of the passenger added last */
    int i;
    int k;

    c->candidate = true;
    (void)look_ahead(a, e, p->t_req, NULL);
    for (i = 0; i < n; i++)                 /* the plan without the new passenger; only this elevator's places are read */
    {
        a->before_s[i] = a->scratch[i].dropoff_s;
        a->before_flags[i] = a->scratch[i].flags;
    }
    (void)look_ahead(a, e, p->t_req, p);
    added_trip = &a->scratch[n];
    c->has_pickup = (added_trip->flags & TRIP_PICKED) != 0;
    c->pickup_s = added_trip->pickup_s;
    c->has_arrival = (added_trip->flags & (TRIP_PICKED | TRIP_LEFT)) != 0;
    c->arrival_s = added_trip->pickup_s;    /* the machine keeps arrival_s in pickup_s (machine.h) */
    c->has_new_left = true;
    if (a->counters.play_overruns != overruns)
    {
        c->new_left = NEW_LEFT_OVERRUN;
        return;
    }
    new_left = 0;
    if ((added_trip->flags & TRIP_LEFT) != 0)
    {
        new_left += 1;
    }
    for (i = 0; i < n; i++)
    {
        if (a->trips[i].elevator == e && (a->scratch[i].flags & TRIP_LEFT) != 0 && (a->before_flags[i] & TRIP_LEFT) == 0)
        {
            new_left += 1;
        }
    }
    c->new_left = new_left;
    if (new_left > 0 || (added_trip->flags & TRIP_DROPPED) == 0)
    {
        return;
    }
    added = 0.0;
    last = 0;
    for (;;)                                /* the passengers of this elevator in order of number: a sum in a stated order */
    {
        k = NO_TRIP;                        /* the index of the next one in a->trips */
        for (i = 0; i < n; i++)
        {
            unsigned int number = a->trips[i].number;

            if (a->trips[i].elevator == e && number > last && (k == NO_TRIP || number < a->trips[k].number))
            {
                k = i;
            }
        }
        if (k == NO_TRIP)
        {
            break;
        }
        last = a->trips[k].number;
        if ((a->scratch[k].flags & TRIP_DROPPED) != 0 && (a->before_flags[k] & TRIP_DROPPED) != 0)
        {
            added = added + (a->scratch[k].dropoff_s - a->before_s[k]);
        }
    }
    c->has_room = true;
    c->has_cost = true;
    c->own_s = added_trip->dropoff_s - p->t_req;
    c->added_s = added;
    c->cost_s = c->own_s + added;
}

/* Returns the time that breaks a tie for one candidate (defined after choose_least, as in methods.py). */
static double when_of(const Candidate *c, double lowest, int fewest);

/*
 * Picks by the rules of Least added time from the numbers in a->explanation (details in alloc.h).
 * Among the elevators with room: the lowest cost, costs within TIE_BAND_S of it counting as equal; then
 * the earliest pickup, within TIE_BAND_S; then the first in the config. With no room anywhere: the
 * fewest newly left behind; then the earliest arrival (D19; none counts as never), within TIE_BAND_S;
 * then the first in the config.
 */
int choose_least(const Allocator *a)
{
    const Candidate *candidates = a->explanation.candidates;
    int count = a->config.elevator_count;
    double lowest = MACHINE_INFINITY;      /* the lowest cost of an elevator with room, seconds */
    int fewest = NEW_LEFT_OVERRUN + 1;      /* the fewest newly left behind of any candidate */
    double earliest = MACHINE_INFINITY;    /* the earliest pickup among the cheapest, or arrival among the fewest left, s */
    int e;

    for (e = 0; e < count; e++)
    {
        const Candidate *c = &candidates[e];

        if (c->candidate && c->has_room && c->has_cost && c->cost_s < lowest)
        {
            lowest = c->cost_s;
        }
        if (c->candidate && c->has_new_left && c->new_left < fewest)
        {
            fewest = c->new_left;
        }
    }
    for (e = 0; e < count; e++)
    {
        double when = when_of(&candidates[e], lowest, fewest);

        if (when < earliest)
        {
            earliest = when;
        }
    }
    for (e = 0; e < count; e++)
    {
        double when = when_of(&candidates[e], lowest, fewest);

        if (when < MACHINE_INFINITY && when <= earliest + TIE_BAND_S)
        {
            return e;
        }
    }
    for (e = 0; e < count; e++)             /* every time is never: the first of the fewest left behind */
    {
        if (candidates[e].candidate && candidates[e].has_new_left && candidates[e].new_left == fewest)
        {
            return e;
        }
    }
    return NO_ELEVATOR;
}

/*
 * Returns the time that breaks a tie for one candidate, or infinity when it is out of the running.
 * c: the candidate. lowest: the lowest cost with room, seconds (infinity when no elevator has room).
 * fewest: the fewest newly left behind. With room anywhere: the pickup of a candidate with room whose
 * cost is within TIE_BAND_S of the lowest. Else: the arrival of a candidate with the fewest newly left.
 */
static double when_of(const Candidate *c, double lowest, int fewest)
{
    if (!c->candidate)
    {
        return MACHINE_INFINITY;
    }
    if (lowest < MACHINE_INFINITY)
    {
        if (c->has_room && c->has_cost && c->has_pickup && c->cost_s <= lowest + TIE_BAND_S)
        {
            return c->pickup_s;
        }
        return MACHINE_INFINITY;
    }
    if (c->has_new_left && c->new_left == fewest && c->has_arrival)
    {
        return c->arrival_s;
    }
    return MACHINE_INFINITY;
}

/*
 * Picks by Least added time: measures every candidate, then chooses (BUILD_SPEC 8.2).
 * a: the allocator, caught up to the request's time; a->explanation was started for this request.
 * p: the new passenger, not assigned yet; its floors are offsets from the building's lowest floor.
 * Returns the index of the elevator, or NO_ELEVATOR.
 */
static int least_added_time(Allocator *a, const TripRecord *p)
{
    int lowest = a->config.floors.lowest;
    int e;

    for (e = 0; e < a->config.elevator_count; e++)
    {
        if (is_candidate(a, e, lowest + (int)p->src, lowest + (int)p->dst))
        {
            measure(a, e, p);
        }
    }
    return choose_least(a);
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
    bool known = method == ALLOC_METHOD_NEAREST_ELEVATOR || method == ALLOC_METHOD_LEAST_ADDED_TIME;

    if (!known && method != ALLOC_METHOD_LAT_PARKING)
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
    chosen = nearest_elevator(a, rq->src, rq->dst);     /* also the check that some candidate exists */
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
    a->counters.events = 0;
    a->counters.visits = 0;
    memset(&a->explanation, 0, sizeof(a->explanation));
    a->explanation.number = a->requests;
    a->explanation.method = a->method;
    memset(&p, 0, sizeof(p));
    p.number = (unsigned int)a->requests;
    p.t_req = rq->time_s;
    p.src = (unsigned char)(rq->src - a->config.floors.lowest);    /* a candidate serves both: inside the building */
    p.dst = (unsigned char)(rq->dst - a->config.floors.lowest);
    if (a->method == ALLOC_METHOD_LEAST_ADDED_TIME || a->method == ALLOC_METHOD_LAT_PARKING)
    {
        chosen = least_added_time(a, &p);
    }
    else
    {
        explain_nearest(a, rq->src, rq->dst);
    }
    a->explanation.chosen = chosen;
    assign(a, chosen, &p, rq->time_s);
    a->elevators[chosen].park_to = NO_PARK;
    a->recent[a->recent_next] = rq->src;
    a->recent_next++;
    if (a->recent_next == PARK_WINDOW)
    {
        a->recent_next = 0;
    }
    if (a->recent_count < PARK_WINDOW)
    {
        a->recent_count++;
    }
    *elevator_out = chosen;
    return ALLOC_OK;
}

/*
 * Checks whether elevator e may park at a floor: it stops there, and no other elevator holds it (D61).
 * a: the allocator. e: the elevator's index. floor: the floor asked about.
 */
static bool is_free_to_park(const Allocator *a, int e, int floor)
{
    int o;

    if (!floor_set_has(&a->config.elevators[e].floors, floor))
    {
        return false;
    }
    for (o = 0; o < a->config.elevator_count; o++)
    {
        const ElevatorState *other = &a->elevators[o];

        if (o != e && other->in_service)
        {
            if (other->park_to == floor)
            {
                return false;
            }
            if (other->park_to == NO_PARK && other->last.queue_length == 0 && other->last.floor == floor)
            {
                return false;
            }
        }
    }
    return true;
}

/* Picks the floor where an idle elevator parks (details in alloc.h); allocator/twin/methods.py again. */
int alloc_park(Allocator *a, int e)
{
    int best = NO_PARK;
    int best_count = 0;
    int best_seen = -1;                 /* how recently the best floor was met: a larger number is more recent */
    int k;

    a->elevators[e].park_to = NO_PARK;
    if (a->method != ALLOC_METHOD_LAT_PARKING)
    {
        return NO_PARK;
    }
    for (k = 0; k < a->recent_count; k++)
    {
        int place = a->recent_next - 1 - k;
        int floor;
        int count = 0;
        int seen = a->recent_count - k;
        int j;

        if (place < 0)
        {
            place += PARK_WINDOW;
        }
        floor = a->recent[place];
        for (j = 0; j < a->recent_count; j++)
        {
            if (a->recent[j] == floor)
            {
                count++;
            }
        }
        if (count > best_count || (count == best_count && seen > best_seen))
        {
            if (is_free_to_park(a, e, floor))
            {
                best = floor;
                best_count = count;
                best_seen = seen;
            }
        }
    }
    if (best == NO_PARK || best == a->elevators[e].last.floor)
    {
        return NO_PARK;
    }
    a->elevators[e].park_to = best;
    return best;
}

/* Lists one page of the candidates of the last request (details in alloc.h). */
int alloc_explain(const Allocator *a, int *page, int *rows, int start, int cap)
{
    int count = 0;
    int e;

    if (!a->configured)
    {
        return ALLOC_ERR_NO_CONFIG;
    }
    if (a->explanation.number == 0)
    {
        return ALLOC_ERR_NO_REQUEST;
    }
    *rows = 0;
    for (e = 0; e < a->config.elevator_count; e++)
    {
        if (a->explanation.candidates[e].candidate)
        {
            if (count >= start && *rows < cap)
            {
                page[*rows] = e;
                *rows += 1;
            }
            count += 1;
        }
    }
    return count;
}
