/*
 * model.c: what the allocator knows: the building, the latest report of every elevator, who is in service,
 * and its tracked model of every elevator (BUILD_SPEC section 7, decisions D20 and D26).
 *
 * The tracked model is allocator/twin/model.py again, line for line: catch_up, assign, on_state,
 * departure, contradiction, look_ahead and their helpers, in the same order and under the same names,
 * with the same order of every floating-point operation (BUILD_SPEC section 1 rule 7). model.h says
 * what each of them does. The alloc_ functions at the end are the part of the twin's protocol.py that
 * takes the config and the messages about one elevator; alloc.h says what each one does.
 * C-only helpers: trip_floor() and trip_want() (a TripRecord keeps its floors as offsets), note_stop()
 * (Python reads the copy's finished_stops afterwards) and the checks of a new config.
 * There is nothing to run here; allocator/tests/test_model.c and test_nearest.c test this file.
 */

#include <string.h>

#include "alloc.h"
#include "machine.h"
#include "model.h"

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define BITS_PER_BYTE 8                 /* a set of floors keeps eight floor numbers in each byte */
#define TRIP_KEEP 0x10u                 /* TripRecord.flags, inside departure() only: the trip stays where it is */
#define TRIP_BOARD 0x20u                /* inside departure() only: the trip boarded and moves to the end */

/* The build stops here when the Allocator object or a trip record is over its memory budget (D18). */
typedef char allocator_fits_its_budget[(sizeof(Allocator) <= LIMIT_ALLOCATOR_BYTES) ? 1 : -1];
typedef char trip_record_fits_its_budget[(sizeof(TripRecord) <= LIMIT_TRIP_BYTES) ? 1 : -1];

/* ------------------------------------------------------------------------- */
/* HELPERS (declared first; defined after the model, in the order of model.py) */
/* ------------------------------------------------------------------------- */

static int situation(const StateReport *r);
static bool in_line(const Allocator *a, const TripRecord *item, int e, int f, int d, double td);
static int count_riders(const Allocator *a, int e);
static int count_trips(const Allocator *a, int e);
static ElevatorMachine *load_machine(Allocator *a, int e, bool with_waiting);
static void replay_until(Allocator *a, ElevatorMachine *machine, double t);
static int trip_floor(const Allocator *a, unsigned char offset);
static int trip_want(const TripRecord *item);
static void note_stop(void *context, const ElevatorMachine *m, MachineEventKind kind, int trip, double time_s);
static void remove_trip(Allocator *a, int i);

/* ------------------------------------------------------------------------- */
/* PUBLIC: the model (BUILD_SPEC 7, in its order)                            */
/* ------------------------------------------------------------------------- */

/* Puts an elevator whose leg is over on its stop (details in model.h). */
void catch_up(Allocator *a, int e, double t)
{
    Tracked *tracked = &a->tracked[e];
    int i;

    if (tracked->status != STATUS_MOVING || tracked->leg.t_end > t + EPS)
    {
        return;
    }
    tracked->floor = tracked->leg.target;
    tracked->status = STATUS_AT_STOP;
    tracked->t_doors = tracked->leg.t_end + a->config.elevators[e].door_open_s;
    tracked->from_idle = false;
    for (i = 0; i < a->trip_count; i++)
    {
        TripRecord *item = &a->trips[i];

        if (item->elevator == e && (item->flags & TRIP_RIDING) != 0 && trip_floor(a, item->dst) == tracked->floor)
        {
            item->dropoff_s = tracked->t_doors;
            item->flags = (unsigned char)(item->flags | TRIP_DROPPED);
        }
    }
}

/* Takes a passenger the method gave to an elevator (details in model.h). */
void assign(Allocator *a, int e, const TripRecord *p, double t)
{
    Tracked *tracked = &a->tracked[e];
    ElevatorMachine *machine;
    TripRecord *item = &a->trips[a->trip_count];
    double x;
    double v;
    int target;

    *item = *p;
    item->elevator = (unsigned char)e;
    item->flags = 0;
    a->trip_count++;
    if (tracked->status == STATUS_AT_STOP)
    {
        return;
    }
    machine = load_machine(a, e, true);
    if (tracked->status == STATUS_IDLE)
    {
        (void)machine_decide(machine, t);   /* a new passenger always gives a direction and a stop */
        tracked->dir = machine->dir;
        if (machine->phase == MACHINE_MOVING)
        {
            tracked->status = STATUS_MOVING;
            tracked->leg = machine->leg;
        }
        else  /* the passenger waits right here: a stop whose doors are open door_open_s from now */
        {
            tracked->status = STATUS_AT_STOP;
            tracked->t_doors = machine->next_time;
            tracked->from_idle = true;
        }
        return;
    }
    leg_at(&tracked->leg, t, &x, &v);
    target = machine_pick_target(machine, x, v, tracked->leg.dir, tracked->leg.target);
    if (target != MACHINE_NO_STOP && target != tracked->leg.target)
    {
        const ElevatorModel *model = &a->config.elevators[e];

        leg_init(&tracked->leg, t, x, v, target, model->v_max, model->accel);
    }
}

/*
 * Takes one state report: fine, a departure, or a contradiction (details in model.h). A report with
 * persons above 0 and a load measures the weight of one passenger, lighter or heavier than PASSENGER_KG,
 * for every elevator; it is kept until the next measurement or config, so that the copies board exactly
 * as the elevators do once one passenger was seen.
 */
void on_state(Allocator *a, int e, const StateReport *r)
{
    Tracked *tracked = &a->tracked[e];
    int seen;

    catch_up(a, e, r->time_s);
    a->elevators[e].last = *r;
    if (r->has_persons && r->has_load && r->persons > 0)
    {
        a->passenger_kg = r->load_kg / (double)r->persons;
    }
    seen = situation(r);
    if (tracked->status == STATUS_AT_STOP)
    {
        if (r->floor != tracked->floor)
        {
            contradiction(a, e, r);
        }
        else if (seen != STATUS_AT_STOP)
        {
            departure(a, e, r);
        }
        return;
    }
    if (tracked->status == STATUS_MOVING)
    {
        bool same_count = !r->has_persons || r->persons == count_riders(a, e);

        if (seen != STATUS_MOVING || r->queue_head != tracked->leg.target || !same_count)
        {
            contradiction(a, e, r);
        }
        return;
    }
    if (seen != STATUS_IDLE || r->floor != tracked->floor)
    {
        contradiction(a, e, r);
    }
}

/*
 * Settles a stop by its departure report (details in model.h). Boarded are the first n of the line
 * (waiting here for the direction of the next leg, in boarding order), with n = r->persons minus the
 * riders who stayed; the rest of the line is removed (they ask again with new ids); passengers here
 * who want the other way stay. A boarder's pickup is the one of the replay of this stop (look_ahead at
 * the departure), and max(T, t_req) only when the replay did not board it here. The next leg starts
 * at r->time_s. A report the line cannot explain is a contradiction.
 */
void departure(Allocator *a, int e, const StateReport *r)
{
    const ElevatorModel *model = &a->config.elevators[e];
    Tracked *tracked = &a->tracked[e];
    double td = r->time_s;
    int f = tracked->floor;
    int d = 0;
    int stayed = 0;
    int line = 0;
    long early;
    long events;
    long visits;
    int replayed = 0;
    int n;
    int boarders = 0;
    int kept = 0;
    int i;
    int target;

    if (r->queue_length > 0)
    {
        d = -1;
        if (r->queue_head > f)
        {
            d = 1;
        }
    }
    for (i = 0; i < a->trip_count; i++)
    {
        const TripRecord *item = &a->trips[i];

        if (item->elevator == e && (item->flags & TRIP_RIDING) != 0 && trip_floor(a, item->dst) != f)
        {
            stayed += 1;
        }
        if (in_line(a, item, e, f, d, td))
        {
            line += 1;
        }
    }
    early = a->counters.early_replays;
    events = a->counters.events;
    visits = a->counters.visits;
    (void)look_ahead(a, e, td, NULL);   /* the replay of this stop; at std 0 it boards exactly who boarded */
    a->counters.early_replays = early;  /* a copy that leaves at the departure itself did not leave early */
    a->counters.events = events;        /* the counters of work belong to the last request */
    a->counters.visits = visits;
    for (i = 0; i < a->trip_count; i++)
    {
        const TripRecord *copy = &a->scratch[i];

        if (in_line(a, &a->trips[i], e, f, d, td) && (copy->flags & TRIP_PICKED) != 0 && copy->pickup_s <= td + EPS)
        {
            replayed += 1;
        }
    }
    n = replayed;                       /* no person count: the model's own guess, the replay of this stop */
    if (r->has_persons)
    {
        n = r->persons - stayed;
    }
    if (n < 0 || n > line)
    {
        contradiction(a, e, r);
        return;
    }
    for (i = 0; i < a->trip_count; i++)  /* first mark each trip: it stays, it boarded, or it goes */
    {
        TripRecord *item = &a->trips[i];
        const TripRecord *copy = &a->scratch[i];
        bool riding = (item->flags & TRIP_RIDING) != 0;

        if (item->elevator != e || (riding && trip_floor(a, item->dst) != f))
        {
            item->flags = (unsigned char)(item->flags | TRIP_KEEP);
        }
        else if (in_line(a, item, e, f, d, td))
        {
            if (boarders < n)           /* boarded; the others of the line are left behind and removed */
            {
                double pickup = copy->pickup_s;

                if ((copy->flags & TRIP_PICKED) == 0 || pickup > td + EPS)
                {
                    pickup = tracked->t_doors;
                    if (item->t_req > pickup)
                    {
                        pickup = item->t_req;
                    }
                }
                item->pickup_s = pickup;
                item->flags = (unsigned char)(item->flags | TRIP_RIDING | TRIP_PICKED | TRIP_BOARD);
                boarders += 1;
            }
        }
        else if (!riding)               /* waiting for another floor or the other way */
        {
            item->flags = (unsigned char)(item->flags | TRIP_KEEP);
        }
    }
    for (i = 0; i < a->trip_count; i++)  /* the look-ahead copy is spent: the scratch holds the old list */
    {
        a->scratch[i] = a->trips[i];
    }
    for (i = 0; i < a->trip_count; i++)  /* those who stay keep their order */
    {
        if ((a->scratch[i].flags & TRIP_KEEP) != 0)
        {
            a->trips[kept] = a->scratch[i];
            a->trips[kept].flags = (unsigned char)(a->trips[kept].flags & ~TRIP_KEEP);
            kept++;
        }
    }
    for (i = 0; i < a->trip_count; i++)  /* the boarders ride after those who stayed, in boarding order */
    {
        if ((a->scratch[i].flags & TRIP_BOARD) != 0)
        {
            a->trips[kept] = a->scratch[i];
            a->trips[kept].flags = (unsigned char)(a->trips[kept].flags & ~TRIP_BOARD);
            kept++;
        }
    }
    a->trip_count = kept;
    if (d == 0)
    {
        if (count_trips(a, e) > 0)
        {
            contradiction(a, e, r);
            return;
        }
        tracked->status = STATUS_IDLE;
        tracked->dir = 0;
        return;
    }
    target = machine_pick_target(load_machine(a, e, true), (double)f, 0.0, d, MACHINE_NO_STOP);
    if (target != r->queue_head)        /* the model would go elsewhere: the report's stop wins */
    {
        a->counters.contradictions += 1;
        target = r->queue_head;
    }
    leg_init(&tracked->leg, td, (double)f, 0.0, target, model->v_max, model->accel);
    tracked->status = STATUS_MOVING;
    tracked->dir = d;
}

/*
 * Counts a report the model cannot explain and re-anchors the elevator on it (details in model.h).
 * Idle: every trip of the elevator is closed. At a stop: its doors are taken as open at r->time_s.
 * Moving: a leg from rest at the reported floor toward the report's first stop. More riders than the
 * report counts: the last-boarded are removed.
 */
void contradiction(Allocator *a, int e, const StateReport *r)
{
    const ElevatorModel *model = &a->config.elevators[e];
    Tracked *tracked = &a->tracked[e];
    int seen;
    int extra;
    int i;

    a->counters.contradictions += 1;
    tracked->floor = r->floor;
    seen = situation(r);
    if (seen == STATUS_IDLE)
    {
        for (i = a->trip_count - 1; i >= 0; i--)
        {
            if (a->trips[i].elevator == e)
            {
                remove_trip(a, i);
            }
        }
        tracked->status = STATUS_IDLE;
        tracked->dir = 0;
    }
    else if (seen == STATUS_AT_STOP)
    {
        tracked->status = STATUS_AT_STOP;
        tracked->t_doors = r->time_s;
        tracked->from_idle = false;
    }
    else
    {
        leg_init(&tracked->leg, r->time_s, (double)r->floor, 0.0, r->queue_head, model->v_max, model->accel);
        tracked->status = STATUS_MOVING;
        tracked->dir = tracked->leg.dir;
    }
    if (!r->has_persons)
    {
        return;
    }
    extra = count_riders(a, e) - r->persons;
    i = a->trip_count - 1;
    while (extra > 0 && i >= 0)         /* from the end of the list: the last-boarded rider first */
    {
        if (a->trips[i].elevator == e && (a->trips[i].flags & TRIP_RIDING) != 0)
        {
            remove_trip(a, i);
            extra -= 1;
        }
        i -= 1;
    }
}

/*
 * Plays a throwaway copy of one elevator's plan to its end (details in model.h).
 * At a stop, the stop is replayed from T: every waiting passenger is assigned to the copy at the time
 * of its request, so that the copy decides with what the real elevator knew then (a stop begun from idle
 * is replayed from idle: its first passenger's assignment makes the opening, as in the engine, which
 * matters when door_open_s is 0 and the opening falls on that same instant); the copy never leaves
 * the stop before `now` (its doors are taken as open at `now`, early_replays + 1). Moving: the copy
 * continues the leg. Idle: the copy is idle. A copy that does not end within MAX_PLAY_EVENTS, or meets
 * a rule it cannot follow, counts in play_overruns. The events of the replay and of a play that ended,
 * and the copy of the new passenger, go into the counters events and visits (check P9).
 */
ElevatorMachine *look_ahead(Allocator *a, int e, double now, const TripRecord *extra)
{
    const Tracked *tracked = &a->tracked[e];
    ElevatorMachine *machine = load_machine(a, e, tracked->status != STATUS_AT_STOP);
    int result = 0;
    int i;

    a->look.now_s = now;
    a->look.opens = false;
    machine->report = note_stop;
    machine->report_context = a;
    if (tracked->status == STATUS_AT_STOP)
    {
        for (i = 0; i < a->trip_count; i++)
        {
            if (a->trips[i].elevator == e && (a->trips[i].flags & TRIP_RIDING) == 0)
            {
                replay_until(a, machine, a->scratch[i].t_req);
                (void)machine_assign(machine, i, a->scratch[i].t_req);  /* at a stop it only joins the line */
            }
        }
        replay_until(a, machine, now);
    }
    if (extra != NULL)
    {
        a->scratch[a->trip_count] = *extra;
        a->counters.visits += 1;
        result = machine_assign(machine, a->trip_count, now);
    }
    if (result >= 0)
    {
        result = play_to_end(machine);
    }
    if (result < 0)
    {
        a->counters.play_overruns += 1;
        return machine;
    }
    a->counters.events += result;
    return machine;
}

/* ------------------------------------------------------------------------- */
/* HELPERS                                                                   */
/* ------------------------------------------------------------------------- */

/*
 * Returns what a report says (BUILD_SPEC 6): STATUS_IDLE (no queue), STATUS_AT_STOP (its floor is the
 * queue's head) or STATUS_MOVING. r: the report.
 */
static int situation(const StateReport *r)
{
    if (r->queue_length == 0)
    {
        return STATUS_IDLE;
    }
    if (r->floor == r->queue_head)
    {
        return STATUS_AT_STOP;
    }
    return STATUS_MOVING;
}

/*
 * Checks whether an open trip stands in the line of a departure (D20).
 * a: the allocator. item: the trip. e: the elevator's index. f: the stop's floor. d: the direction of
 * the next leg, or 0 (no line). td: the departure's time, seconds; a later request was not in the line.
 */
static bool in_line(const Allocator *a, const TripRecord *item, int e, int f, int d, double td)
{
    bool in_stop = item->elevator == e && (item->flags & TRIP_RIDING) == 0 && trip_floor(a, item->src) == f;

    return d != 0 && in_stop && trip_want(item) == d && item->t_req <= td + EPS;
}

/* Returns how many riders the model has in one elevator. a: the allocator. e: the elevator's index. */
static int count_riders(const Allocator *a, int e)
{
    int riders = 0;
    int i;

    for (i = 0; i < a->trip_count; i++)
    {
        if (a->trips[i].elevator == e && (a->trips[i].flags & TRIP_RIDING) != 0)
        {
            riders += 1;
        }
    }
    return riders;
}

/* Returns how many open trips one elevator has, riding or waiting. a: the allocator. e: its index. */
static int count_trips(const Allocator *a, int e)
{
    int trips = 0;
    int i;

    for (i = 0; i < a->trip_count; i++)
    {
        if (a->trips[i].elevator == e)
        {
            trips += 1;
        }
    }
    return trips;
}

/*
 * Builds the look-ahead machine of one elevator on the scratch area, as the model has it now.
 * a: the allocator. e: the elevator's index. with_waiting: false leaves the waiting passengers out
 * (look_ahead() replays them one by one). Every open trip of this elevator is copied to a->scratch at
 * its own index, and counted in visits; the trips of the other elevators are not copied (check P9), and
 * their places keep whatever they held: nothing reads them. The passenger weight is a->passenger_kg, the one measured by the reports (on_state).
 * Moving: the machine is on the model's leg. At a stop: its doors open at T, or it is idle when the
 * stop was begun from idle (look_ahead() assigns its first passenger, which opens the doors). Idle: idle.
 * Returns the machine: a->machine.
 */
static ElevatorMachine *load_machine(Allocator *a, int e, bool with_waiting)
{
    const ElevatorModel *model = &a->config.elevators[e];
    const Tracked *tracked = &a->tracked[e];
    ElevatorMachine *machine = &a->machine;
    int i;

    machine_init(machine, model, a->passenger_kg, a->scratch, a->config.floors.lowest);
    machine->floor = tracked->floor;
    machine->dir = tracked->dir;
    for (i = 0; i < a->trip_count; i++)
    {
        const TripRecord *item = &a->trips[i];

        if (item->elevator == e)
        {
            a->scratch[i] = *item;
            a->counters.visits += 1;
        }
        if (item->elevator == e && (item->flags & TRIP_RIDING) != 0)
        {
            machine->riders[machine->rider_count] = (unsigned short)i;
            machine->rider_count++;
        }
        else if (item->elevator == e && with_waiting)
        {
            machine->waiting[machine->waiting_count] = (unsigned short)i;
            machine->waiting_count++;
        }
    }
    if (tracked->status == STATUS_MOVING)
    {
        machine->phase = MACHINE_MOVING;
        machine->leg = tracked->leg;
        machine->next_time = tracked->leg.t_end;
    }
    else if (tracked->status == STATUS_AT_STOP && !tracked->from_idle)
    {
        machine->phase = MACHINE_OPENING;
        machine->arrive_s = tracked->t_doors - model->door_open_s;
        machine->next_time = tracked->t_doors;
    }
    return machine;
}

/*
 * Replays a copy's events at its stop up to a time; it never leaves the stop before that time.
 * a: the allocator (its counters early_replays and events). machine: the copy, at a stop. t: the time, seconds.
 * An event of the same instant (within EPS) comes first, as in the engine (PLAN 6.6). When the doors
 * would finish closing and the copy would leave (decide() would neither reopen nor stay), the doors
 * are taken as open at t instead: the real elevator has not left yet.
 */
static void replay_until(Allocator *a, ElevatorMachine *machine, double t)
{
    while (machine->next_time <= t + EPS)
    {
        if (machine->phase == MACHINE_CLOSING)
        {
            int d = machine_next_dir(machine, machine->next_time);

            if (d == 0 || machine_boardable(machine, machine->next_time, d) == 0)
            {
                machine->phase = MACHINE_OPEN;
                machine->next_time = t;
                a->counters.early_replays += 1;
                return;
            }
        }
        (void)machine_on_event(machine, machine->next_time);   /* at a stop that never leaves: no error */
        a->counters.events += 1;
    }
}

/* Returns a real floor number from a TripRecord's floor offset. a: the allocator. offset: src or dst. */
static int trip_floor(const Allocator *a, unsigned char offset)
{
    return a->config.floors.lowest + (int)offset;
}

/* Returns a trip's direction, +1 up or -1 down, as Python's Trip.want. item: the trip. */
static int trip_want(const TripRecord *item)
{
    if (item->dst > item->src)
    {
        return 1;
    }
    return -1;
}

/*
 * Notes the first finished stop of a look-ahead copy whose doors opened after the look's time (Python
 * reads it from the copy's finished_stops). The arguments are those of MachineReport (machine.h);
 * context is the Allocator.
 */
static void note_stop(void *context, const ElevatorMachine *m, MachineEventKind kind, int trip, double time_s)
{
    Allocator *a = (Allocator *)context;

    (void)trip;
    (void)time_s;
    if (kind == MACHINE_STOP_DONE && !a->look.opens && m->stop.doors_open_s > a->look.now_s + EPS)
    {
        a->look.opens = true;
        a->look.open_floor = m->stop.floor;
        a->look.open_s = m->stop.doors_open_s;
    }
}

/* Removes one open trip; the others keep their order (Python's del). a: the allocator. i: its index. */
static void remove_trip(Allocator *a, int i)
{
    int k;

    for (k = i; k + 1 < a->trip_count; k++)
    {
        a->trips[k] = a->trips[k + 1];
    }
    a->trip_count--;
}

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
/* PUBLIC: what the allocator knows                                          */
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
    a->method = ALLOC_METHOD_LEAST_ADDED_TIME;      /* the default after a config from M2b on (PLAN I1) */
    a->time_s = 0.0;
    a->requests = 0;
    memset(&a->counters, 0, sizeof(a->counters));
    memset(a->elevators, 0, sizeof(a->elevators));
    memset(a->tracked, 0, sizeof(a->tracked));      /* idle, dir 0 */
    memset(a->trips, 0, sizeof(a->trips));
    memset(a->scratch, 0, sizeof(a->scratch));
    memset(&a->look, 0, sizeof(a->look));
    memset(a->before_s, 0, sizeof(a->before_s));
    memset(a->before_flags, 0, sizeof(a->before_flags));
    memset(&a->explanation, 0, sizeof(a->explanation));
    memset(a->recent, 0, sizeof(a->recent));
    a->recent_count = 0;
    a->recent_next = 0;
    a->trip_count = 0;
    a->passenger_kg = PASSENGER_KG;
    for (i = 0; i < a->config.elevator_count; i++)
    {
        ElevatorState *state = &a->elevators[i];

        state->in_service = true;
        state->park_to = NO_PARK;
        state->last.elevator = i;
        state->last.floor = a->config.elevators[i].initial_floor;   /* at time 0 it stands there, empty (contract) */
        state->last.has_persons = true;
        state->last.has_load = true;
        a->tracked[i].status = STATUS_IDLE;
        a->tracked[i].floor = a->config.elevators[i].initial_floor;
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
    on_state(a, report->elevator, report);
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
    catch_up(a, elevator, time_s);
    a->elevators[elevator].in_service = in_service;
    a->time_s = time_s;
    return ALLOC_OK;
}

/* Says where an elevator that just went idle should wait (details in alloc.h). */
int alloc_on_park(Allocator *a, int elevator, double time_s, int *floor_out)
{
    int code = check_message(a, elevator, time_s);

    if (code != ALLOC_OK)
    {
        return code;
    }
    catch_up(a, elevator, time_s);
    a->time_s = time_s;
    *floor_out = alloc_park(a, elevator);
    return ALLOC_OK;
}

/* Forecasts one page of the open trips and the next door openings (details in alloc.h). */
int alloc_predict(Allocator *a, Prediction *out, int from, int cap)
{
    long events;
    long visits;
    int e;
    int k;

    if (!a->configured)
    {
        return ALLOC_ERR_NO_CONFIG;
    }
    events = a->counters.events;
    visits = a->counters.visits;
    for (e = 0; e < a->config.elevator_count; e++)
    {
        catch_up(a, e, a->time_s);
    }
    out->count = a->trip_count;
    out->rows = a->trip_count - from;
    if (out->rows > cap)
    {
        out->rows = cap;
    }
    if (out->rows < 0)
    {
        out->rows = 0;
    }
    for (e = 0; e < a->config.elevator_count; e++)
    {
        (void)look_ahead(a, e, a->time_s, NULL);
        out->opens[e] = a->look.opens;
        out->open_floor[e] = a->look.open_floor;
        out->open_s[e] = a->look.open_s;
        for (k = 0; k < out->rows; k++)
        {
            int i = from + k;
            const TripRecord *copy = &a->scratch[i];

            if (a->trips[i].elevator == e)
            {
                out->trips[k].trip = i;
                out->trips[k].riding = (a->trips[i].flags & TRIP_RIDING) != 0;
                out->trips[k].has_pickup = (copy->flags & TRIP_PICKED) != 0;
                out->trips[k].has_dropoff = (copy->flags & TRIP_DROPPED) != 0;
                out->trips[k].pickup_s = copy->pickup_s;
                out->trips[k].dropoff_s = copy->dropoff_s;
            }
        }
    }
    a->counters.events = events;        /* the counters of work keep the last request's */
    a->counters.visits = visits;
    return a->trip_count;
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
