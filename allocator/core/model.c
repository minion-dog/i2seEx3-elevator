/*
 * model.c: what the allocator knows: the building, the latest report of every elevator, who is in service.
 *
 * In M1 this is all Nearest elevator needs. M2a adds the tracked model of BUILD_SPEC section 7 here
 * (catch-up, departure, look-ahead). alloc.h says what each public function does.
 * There is nothing to run here; allocator/tests/test_nearest.c tests this file.
 */

#include <string.h>

#include "alloc.h"

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define BITS_PER_BYTE 8                 /* a set of floors keeps eight floor numbers in each byte */

/* The build stops here when the Allocator object or a trip record is over its memory budget (D18). */
typedef char allocator_fits_its_budget[(sizeof(Allocator) <= LIMIT_ALLOCATOR_BYTES) ? 1 : -1];
typedef char trip_record_fits_its_budget[(sizeof(TripRecord) <= LIMIT_TRIP_BYTES) ? 1 : -1];

/* ------------------------------------------------------------------------- */
/* HELPERS                                                                   */
/* ------------------------------------------------------------------------- */

/*
 * Checks one elevator of a new building against the contract's rules 2, 3, 5 and 1, in that order.
 * cfg: the building. index: which elevator, 0 to elevator_count - 1.
 * Returns ALLOC_OK or the AllocError of the first rule that is broken.
 */
static int check_elevator(const SimConfig *cfg, int index)
{
    const ElevatorModel *e = &cfg->elevators[index];
    int floor;
    int other;

    for (floor = FLOOR_MIN; floor <= FLOOR_MAX; floor++)
    {
        if (floor_set_has(&e->floors, floor) && !floor_set_has(&cfg->floors, floor))
        {
            return ALLOC_ERR_FLOOR_OUTSIDE;
        }
    }
    if (!floor_set_has(&e->floors, e->initial_floor))
    {
        return ALLOC_ERR_INITIAL_FLOOR;
    }
    if (e->boarding_min_s > e->boarding_mean_s)
    {
        return ALLOC_ERR_BOARDING_MIN;
    }
    for (other = 0; other < index; other++)
    {
        if (strcmp(cfg->elevators[other].id, e->id) == 0)
        {
            return ALLOC_ERR_DUPLICATE_ID;
        }
    }
    return ALLOC_OK;
}

/*
 * Checks a new building: the limits first, then the lobby (rule 7), then every elevator in config order.
 * cfg: the building.
 * Returns ALLOC_OK or the AllocError of the first thing that is wrong.
 */
static int check_config(const SimConfig *cfg)
{
    int code = ALLOC_OK;
    int i;

    if (cfg->elevator_count < 1 || cfg->elevator_count > LIMIT_ELEVATORS)
    {
        return ALLOC_ERR_ELEVATOR_COUNT;
    }
    if (cfg->floors.count > 0 && cfg->floors.highest - cfg->floors.lowest + 1 > LIMIT_FLOORS)
    {
        return ALLOC_ERR_FLOOR_SPAN;
    }
    if (cfg->has_lobby && !floor_set_has(&cfg->floors, cfg->lobby))
    {
        return ALLOC_ERR_LOBBY;
    }
    for (i = 0; i < cfg->elevator_count && code == ALLOC_OK; i++)
    {
        code = check_elevator(cfg, i);
    }
    return code;
}

/*
 * Checks what every message about one elevator needs: a config, a real elevator, a time that does not go back.
 * a: the allocator. elevator: an index, or a negative AllocError from alloc_find_elevator().
 * time_s: the message's time, seconds.
 * Returns ALLOC_OK, ALLOC_ERR_NO_CONFIG, ALLOC_ERR_UNKNOWN_ELEVATOR or ALLOC_ERR_TIME_BACK.
 */
static int check_message(const Allocator *a, int elevator, double time_s)
{
    if (!a->configured)
    {
        return ALLOC_ERR_NO_CONFIG;
    }
    if (elevator < 0 || elevator >= a->config.elevator_count)
    {
        return ALLOC_ERR_UNKNOWN_ELEVATOR;
    }
    if (!(time_s >= a->time_s))             /* written this way round so that "not a number" is refused too */
    {
        return ALLOC_ERR_TIME_BACK;
    }
    return ALLOC_OK;
}

/* ------------------------------------------------------------------------- */
/* PUBLIC                                                                    */
/* ------------------------------------------------------------------------- */

/* Makes an Allocator empty (details in alloc.h). */
void alloc_init(Allocator *a)
{
    memset(a, 0, sizeof(*a));               /* all zero: no config, Nearest elevator, time 0, counters 0 */
}

/* Takes a new building and resets everything else (details in alloc.h). */
int alloc_set_config(Allocator *a, const SimConfig *cfg)
{
    int code = check_config(cfg);
    int i;

    if (code != ALLOC_OK)
    {
        return code;
    }
    memmove(&a->config, cfg, sizeof(a->config));    /* memmove: cfg may be the draft or the config of `a` itself */
    a->configured = true;
    a->method = ALLOC_METHOD_NEAREST_ELEVATOR;      /* the default until Least added time exists (BUILD_SPEC 8.3) */
    a->time_s = 0.0;
    a->requests = 0;
    memset(&a->counters, 0, sizeof(a->counters));
    memset(a->elevators, 0, sizeof(a->elevators));
    for (i = 0; i < a->config.elevator_count; i++)
    {
        ElevatorState *state = &a->elevators[i];

        state->in_service = true;
        state->last.elevator = i;
        state->last.floor = a->config.elevators[i].initial_floor;   /* at time 0 it stands there, empty (contract) */
        state->last.has_persons = true;
        state->last.has_load = true;
    }
    return ALLOC_OK;
}

/* Takes one state report (details in alloc.h). */
int alloc_on_state(Allocator *a, const StateReport *report)
{
    int code = check_message(a, report->elevator, report->time_s);

    if (code != ALLOC_OK)
    {
        return code;
    }
    a->elevators[report->elevator].last = *report;
    a->time_s = report->time_s;
    return ALLOC_OK;
}

/* Takes an elevator out of service or puts it back (details in alloc.h). */
int alloc_on_service(Allocator *a, int elevator, double time_s, bool in_service)
{
    int code = check_message(a, elevator, time_s);

    if (code != ALLOC_OK)
    {
        return code;
    }
    a->elevators[elevator].in_service = in_service;
    a->time_s = time_s;
    return ALLOC_OK;
}

/* Predicts the open trips: built in M2a (details in alloc.h). */
int alloc_predict(Allocator *a, Prediction *out, int from, int cap)
{
    (void)a;
    (void)out;
    (void)from;
    (void)cap;
    return ALLOC_ERR_NOT_SUPPORTED;
}

/* Reports the core's version, method, counters and memory size (details in alloc.h). */
void alloc_info(const Allocator *a, AllocInfo *out)
{
    out->core = ALLOC_CORE_VERSION;
    out->method = a->method;
    out->counters = a->counters;
    out->allocator_bytes = (long)sizeof(Allocator);
}

/* Finds an elevator by its id (details in alloc.h). */
int alloc_find_elevator(const Allocator *a, const char *id)
{
    int i;

    if (!a->configured)
    {
        return ALLOC_ERR_NO_CONFIG;
    }
    for (i = 0; i < a->config.elevator_count; i++)
    {
        if (strcmp(a->config.elevators[i].id, id) == 0)
        {
            return i;
        }
    }
    return ALLOC_ERR_UNKNOWN_ELEVATOR;
}

/* Adds one floor to a set of floors (details in alloc.h). */
bool floor_set_add(FloorSet *set, int floor)
{
    int bit = floor - FLOOR_MIN;

    if (floor < FLOOR_MIN || floor > FLOOR_MAX || floor_set_has(set, floor))
    {
        return false;
    }
    set->bits[bit / BITS_PER_BYTE] |= (unsigned char)(1u << (bit % BITS_PER_BYTE));
    if (set->count == 0 || floor < set->lowest)
    {
        set->lowest = floor;
    }
    if (set->count == 0 || floor > set->highest)
    {
        set->highest = floor;
    }
    set->count++;
    return true;
}

/* Tells whether a floor is in a set of floors (details in alloc.h). */
bool floor_set_has(const FloorSet *set, int floor)
{
    int bit = floor - FLOOR_MIN;

    if (floor < FLOOR_MIN || floor > FLOOR_MAX)
    {
        return false;
    }
    return ((set->bits[bit / BITS_PER_BYTE] >> (bit % BITS_PER_BYTE)) & 1) != 0;
}
