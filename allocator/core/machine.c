/*
 * machine.c: the rules of one elevator: a flight by formula, and the state machine that decides which
 * stop comes next, who gets in and out, and who is left behind (BUILD_SPEC sections 3 and 4).
 *
 * This file is sim/motion.py and sim/elevator_machine.py again, line for line: the same functions in
 * the same order, the same constants, the same order of every floating-point operation (BUILD_SPEC
 * section 1 rule 7). Where the Python code reads odd, this file reads odd the same way. The allocator
 * runs it on look-ahead copies with mean boarding times (BUILD_SPEC section 7); it owns no memory:
 * see machine.h for who owns the trips.
 *
 * Not run on its own. Its tests: python -m pytest tests/test_machine_parity.py
 */

#include <math.h>

#include "machine.h"

/* ------------------------------------------------------------------------- */
/* HELPERS (declared first; defined at the end, in the order of the Python file) */
/* ------------------------------------------------------------------------- */

static bool ahead(int floor, double x, int d, double need, int current);
static void take(unsigned short *list, int *count, int trip);
static double later(double a, double b);
static void say(ElevatorMachine *m, MachineEventKind kind, int trip, double time_s);
static void append(unsigned short *list, int *count, int trip);

/* ------------------------------------------------------------------------- */
/* PUBLIC: motion (sim/motion.py)                                            */
/* ------------------------------------------------------------------------- */

/*
 * Computes the whole flight once; the order of the operations is fixed by BUILD_SPEC section 3.
 * leg: receives it. t0: start, s. x0: position at t0, floors. v0: speed toward the target, floors per s,
 * 0 or more. target: the floor. v_max: top speed, floors per s, above 0. accel: floors per s^2, above 0.
 */
void leg_init(Leg *leg, double t0, double x0, double v0, int target, double v_max, double accel)
{
    double dist;
    double peak;
    double d_dec;
    double cruise;

    leg->t0 = t0;
    leg->x0 = x0;
    leg->v0 = v0;
    leg->target = target;
    leg->accel = accel;
    leg->dir = -1;
    if ((double)target > x0)
    {
        leg->dir = 1;
    }
    dist = (double)target - x0;
    if (dist < 0.0)
    {
        dist = -dist;
    }
    peak = sqrt(accel * dist + v0 * v0 / 2.0);
    if (peak > v_max)
    {
        peak = v_max;
    }
    if (peak < v0)
    {
        peak = v0;  /* rounding can put the root a hair under v0 when the leg is pure braking */
    }
    leg->peak = peak;
    leg->t_acc = (peak - v0) / accel;
    leg->d_acc = (peak * peak - v0 * v0) / (2.0 * accel);
    d_dec = peak * peak / (2.0 * accel);
    cruise = dist - leg->d_acc - d_dec;
    if (cruise < 0.0)
    {
        cruise = 0.0;
    }
    leg->cruise = cruise;
    leg->t_cruise = 0.0;
    if (peak > 0.0)
    {
        leg->t_cruise = cruise / peak;
    }
    leg->t_dec = peak / accel;
    leg->t_end = t0 + leg->t_acc + leg->t_cruise + leg->t_dec;
}

/*
 * Gives the position and the speed at a time. leg: the flight. t: seconds.
 * x: receives the position, floors. v: receives the speed toward the target, floors per second, 0 or more.
 * Before t0 that is the start; from t_end on it is exactly the target, at rest.
 */
void leg_at(const Leg *leg, double t, double *x, double *v)
{
    double s;
    double gone;
    double speed;

    if (t >= leg->t_end)
    {
        *x = (double)leg->target;
        *v = 0.0;
        return;
    }
    s = t - leg->t0;
    if (s <= 0.0)
    {
        *x = leg->x0;
        *v = leg->v0;
        return;
    }
    if (s < leg->t_acc)
    {
        gone = leg->v0 * s + 0.5 * leg->accel * s * s;
        *x = leg->x0 + (double)leg->dir * gone;
        *v = leg->v0 + leg->accel * s;
        return;
    }
    s = s - leg->t_acc;
    if (s < leg->t_cruise)
    {
        gone = leg->d_acc + leg->peak * s;
        *x = leg->x0 + (double)leg->dir * gone;
        *v = leg->peak;
        return;
    }
    s = s - leg->t_cruise;
    gone = leg->d_acc + leg->cruise + leg->peak * s - 0.5 * leg->accel * s * s;
    speed = leg->peak - leg->accel * s;
    if (speed < 0.0)
    {
        speed = 0.0;  /* the last instant before t_end can round to a hair below 0 */
    }
    *x = leg->x0 + (double)leg->dir * gone;
    *v = speed;
}

/* Returns the floors an elevator needs to stop. v: its speed, floors per second. accel: floors per s^2. */
double braking_distance(double v, double accel)
{
    return v * v / (2.0 * accel);
}

/* ------------------------------------------------------------------------- */
/* PUBLIC: the machine (sim/elevator_machine.py)                             */
/* ------------------------------------------------------------------------- */

/*
 * Makes an idle elevator at its first floor, at time 0, with empty lists and no report function.
 * m: the machine. model: the elevator as built. passenger_weight_kg: one passenger, kg.
 * trips: the caller's trip array. floor_base: the floor that a trip's src and dst count from.
 */
void machine_init(ElevatorMachine *m, const ElevatorModel *model, double passenger_weight_kg, TripRecord *trips,
                  int floor_base)
{
    m->model = model;
    m->passenger_weight_kg = passenger_weight_kg;
    m->own_boarding_s = NULL;
    m->trips = trips;
    m->floor_base = floor_base;
    m->floor = model->initial_floor;
    m->phase = MACHINE_IDLE;
    m->dir = 0;
    m->next_time = MACHINE_INFINITY;
    m->rider_count = 0;
    m->waiting_count = 0;
    m->left_count = 0;
    m->line_count = 0;
    m->t_doors = 0.0;
    m->arrive_s = 0.0;
    m->stop.floor = model->initial_floor;
    m->stop.arrive_s = 0.0;
    m->stop.doors_open_s = 0.0;
    m->stop.closing_start_s = 0.0;
    m->stop.doors_closed_s = 0.0;
    m->stop.exits = 0;
    m->stop.boardings = 0;
    m->stop.left_behind = 0;
    m->departed = false;
    m->report = NULL;
    m->report_context = NULL;
}

/*
 * Returns the seconds one passenger takes to get in; the same value is used for getting out.
 * m: the machine. trip: the passenger's index. A look-ahead copy has no own times: the mean.
 */
double machine_boarding_time(const ElevatorMachine *m, int trip)
{
    if (m->own_boarding_s == NULL)
    {
        return m->model->boarding_mean_s;
    }
    return m->own_boarding_s[trip];
}

/* Checks whether one more passenger fits: both limits, persons and weight (PLAN 6.3). m: the machine. */
bool machine_has_room(const ElevatorMachine *m)
{
    int n = m->rider_count;

    if (n >= m->model->max_persons)
    {
        return false;
    }
    return (double)(n + 1) * m->passenger_weight_kg <= m->model->max_weight_kg + EPS;
}

/*
 * Returns the direction of the next leg, decided while standing at `floor`: +1, -1, or 0 for none.
 * m: the machine. t: now, seconds.
 */
int machine_next_dir(const ElevatorMachine *m, double t)
{
    int first;
    int d;
    int side;
    int index;

    if (m->rider_count > 0)
    {
        if (machine_trip_dst(m, m->riders[0]) > m->floor)
        {
            return 1;
        }
        return -1;
    }
    if (m->waiting_count == 0)
    {
        return 0;
    }
    first = m->dir;
    if (first == 0)
    {
        int p = first_in_order(m, m->waiting, m->waiting_count);  /* from rest: toward the earliest request */

        first = machine_trip_want(m, p);
        if (machine_trip_src(m, p) > m->floor)
        {
            first = 1;
        }
        if (machine_trip_src(m, p) < m->floor)
        {
            first = -1;
        }
    }
    d = first;
    for (side = 0; side < 2; side++)  /* the sweep direction first, then the other one */
    {
        bool here = false;
        bool beyond = false;

        for (index = 0; index < m->waiting_count; index++)
        {
            int p = m->waiting[index];

            if (machine_trip_src(m, p) == m->floor && machine_trip_want(m, p) == d
                && m->trips[p].t_req <= t + EPS)
            {
                here = true;
            }
            if ((machine_trip_src(m, p) - m->floor) * d > 0)
            {
                beyond = true;
            }
        }
        if (here || beyond)
        {
            return d;
        }
        d = -d;
    }
    return 0;
}

/*
 * Fills m->line with the line at this floor for one direction, in boarding order; returns its length.
 * m: the machine. t: now, seconds; a passenger whose request is later than t is not here yet.
 * d: +1 up or -1 down.
 */
int machine_boardable(ElevatorMachine *m, double t, int d)
{
    int index;

    m->line_count = 0;
    for (index = 0; index < m->waiting_count; index++)
    {
        int p = m->waiting[index];

        if (machine_trip_src(m, p) == m->floor && machine_trip_want(m, p) == d && m->trips[p].t_req <= t + EPS)
        {
            int place = m->line_count;
            int move;

            while (place > 0 && comes_before(&m->trips[p], &m->trips[m->line[place - 1]]))
            {
                place = place - 1;
            }
            for (move = m->line_count; move > place; move--)
            {
                m->line[move] = m->line[move - 1];
            }
            m->line[place] = (unsigned short)p;
            m->line_count = m->line_count + 1;
        }
    }
    return m->line_count;
}

/*
 * Returns the next stop of a sweep, or MACHINE_NO_STOP when no stop lies ahead.
 * m: the machine. x: the position, floors. v: the speed, floors per second. d: +1 or -1.
 * current: the stop already headed for, or MACHINE_NO_STOP; it always counts as ahead (4.3 rule 4).
 * The nearest stop of the sweep wins: a rider's destination, or a caller who wants direction d.
 * With none of those, the farthest caller who wants the other direction: the turn floor (PLAN 6.1).
 */
int machine_pick_target(const ElevatorMachine *m, double x, double v, int d, int current)
{
    double need = braking_distance(v, m->model->accel);
    int best = MACHINE_NO_STOP;
    int index;

    for (index = 0; index < m->rider_count; index++)
    {
        int dst = machine_trip_dst(m, m->riders[index]);

        if (ahead(dst, x, d, need, current))
        {
            if (best == MACHINE_NO_STOP || (dst - best) * d < 0)
            {
                best = dst;
            }
        }
    }
    for (index = 0; index < m->waiting_count; index++)
    {
        int p = m->waiting[index];
        int src = machine_trip_src(m, p);

        if (machine_trip_want(m, p) == d && ahead(src, x, d, need, current))
        {
            if (best == MACHINE_NO_STOP || (src - best) * d < 0)
            {
                best = src;
            }
        }
    }
    if (best != MACHINE_NO_STOP)
    {
        return best;
    }
    for (index = 0; index < m->waiting_count; index++)
    {
        int p = m->waiting[index];
        int src = machine_trip_src(m, p);

        if (machine_trip_want(m, p) == -d && ahead(src, x, d, need, current))
        {
            if (best == MACHINE_NO_STOP || (src - best) * d > 0)
            {
                best = src;
            }
        }
    }
    return best;
}

/*
 * Decides what a standing elevator with closed doors does: stay, open here, or start a leg.
 * m: the machine. t: now, seconds.
 * Returns 0, or MACHINE_ERR_NO_STOP when a direction was chosen and no stop lies that way.
 */
int machine_decide(ElevatorMachine *m, double t)
{
    int d = machine_next_dir(m, t);
    int target;

    m->dir = d;
    if (d == 0)
    {
        m->phase = MACHINE_IDLE;
        m->next_time = MACHINE_INFINITY;
        return 0;
    }
    if (machine_boardable(m, t, d) > 0)  /* a new stop at the same floor; room is never checked first */
    {
        m->phase = MACHINE_OPENING;
        m->arrive_s = t;
        m->next_time = t + m->model->door_open_s;
        return 0;
    }
    target = machine_pick_target(m, (double)m->floor, 0.0, d, MACHINE_NO_STOP);
    if (target == MACHINE_NO_STOP)
    {
        return MACHINE_ERR_NO_STOP;
    }
    m->phase = MACHINE_MOVING;
    leg_init(&m->leg, t, (double)m->floor, 0.0, target, m->model->v_max, m->model->accel);
    m->next_time = m->leg.t_end;
    return 0;
}

/*
 * Takes a passenger the allocator gave to this elevator.
 * m: the machine. trip: the passenger's index, its record already filled in. t: now, seconds.
 * While the doors are opening or open the passenger joins this stop's line and is seen at the next
 * boarding decision. While they close, they finish closing; decide() then reopens if the passenger
 * can board here. Returns 0, or MACHINE_ERR_NO_STOP as decide() does.
 */
int machine_assign(ElevatorMachine *m, int trip, double t)
{
    append(m->waiting, &m->waiting_count, trip);
    if (m->phase == MACHINE_IDLE)
    {
        return machine_decide(m, t);
    }
    if (m->phase == MACHINE_MOVING)
    {
        double x;
        double v;
        int target;

        leg_at(&m->leg, t, &x, &v);
        target = machine_pick_target(m, x, v, m->leg.dir, m->leg.target);
        if (target == MACHINE_NO_STOP)
        {
            return MACHINE_ERR_NO_STOP;
        }
        if (target != m->leg.target)
        {
            leg_init(&m->leg, t, x, v, target, m->model->v_max, m->model->accel);
            m->next_time = m->leg.t_end;
        }
    }
    return 0;
}

/*
 * Handles the machine's own next event.
 * m: the machine. t: now, seconds; the caller passes next_time.
 * Returns 0, MACHINE_ERR_NO_EVENT when it is idle, or MACHINE_ERR_NO_STOP as decide() does.
 */
int machine_on_event(ElevatorMachine *m, double t)
{
    int index;

    m->departed = false;
    if (m->phase == MACHINE_MOVING)  /* the leg ended: the elevator stands, the doors start to open */
    {
        m->phase = MACHINE_OPENING;
        m->floor = m->leg.target;
        m->arrive_s = t;
        m->next_time = t + m->model->door_open_s;
    }
    else if (m->phase == MACHINE_OPENING)  /* the doors are fully open: the DROPOFF of everyone leaving here */
    {
        m->phase = MACHINE_OPEN;
        m->t_doors = t;
        m->stop.floor = m->floor;
        m->stop.arrive_s = m->arrive_s;
        m->stop.doors_open_s = t;
        m->stop.closing_start_s = t;
        m->stop.doors_closed_s = t;
        m->stop.exits = 0;
        m->stop.boardings = 0;
        m->stop.left_behind = 0;
        for (index = 0; index < m->rider_count; index++)
        {
            int p = m->riders[index];

            if (machine_trip_dst(m, p) == m->floor)
            {
                m->trips[p].dropoff_s = t;
                m->trips[p].flags = (unsigned char)(m->trips[p].flags | TRIP_DROPPED);
                say(m, MACHINE_DROPOFF, p, t);
            }
        }
        machine_next_action(m, t);
    }
    else if (m->phase == MACHINE_OPEN)  /* one passenger is through the door */
    {
        machine_next_action(m, t);
    }
    else if (m->phase == MACHINE_CLOSING)  /* the doors are closed */
    {
        int result;

        m->stop.doors_closed_s = t;
        say(m, MACHINE_STOP_DONE, -1, t);
        result = machine_decide(m, t);
        if (result < 0)
        {
            return result;
        }
        if (m->phase != MACHINE_OPENING)  /* a departure: it started a leg or went idle (4.3 rule 3) */
        {
            m->departed = true;
            while (m->left_count > 0)
            {
                int p = first_in_order(m, m->left, m->left_count);

                take(m->left, &m->left_count, p);
                say(m, MACHINE_RELEASED, p, t);
            }
        }
    }
    else
    {
        return MACHINE_ERR_NO_EVENT;
    }
    return 0;
}

/*
 * Lets the next passenger through the open doors, or starts to close them.
 * m: the machine. t: now, seconds. Riders for this floor leave first, then the line boards, one at a
 * time (PLAN 6.2). The riders going out are gathered in m->line, as Python gathers them in `out`.
 */
void machine_next_action(ElevatorMachine *m, double t)
{
    int index;
    int d;
    int queue_count;

    m->line_count = 0;
    for (index = 0; index < m->rider_count; index++)
    {
        if (machine_trip_dst(m, m->riders[index]) == m->floor)
        {
            append(m->line, &m->line_count, m->riders[index]);
        }
    }
    if (m->line_count > 0)
    {
        int p = first_in_order(m, m->line, m->line_count);
        double exited_s;

        take(m->riders, &m->rider_count, p);
        m->stop.exits += 1;
        exited_s = t + machine_boarding_time(m, p);
        say(m, MACHINE_EXITED, p, exited_s);
        m->next_time = exited_s;
        return;
    }
    d = machine_next_dir(m, t);
    queue_count = 0;
    if (d != 0)
    {
        queue_count = machine_boardable(m, t, d);
    }
    if (queue_count > 0)
    {
        int p = m->line[0];

        if (machine_has_room(m))
        {
            double boarded_s;

            take(m->waiting, &m->waiting_count, p);
            append(m->riders, &m->rider_count, p);
            m->dir = d;
            m->trips[p].pickup_s = later(m->t_doors, m->trips[p].t_req);  /* also its arrival_s (D19) */
            m->trips[p].flags = (unsigned char)(m->trips[p].flags | TRIP_PICKED);
            say(m, MACHINE_PICKUP, p, m->trips[p].pickup_s);
            m->stop.boardings += 1;
            boarded_s = t + machine_boarding_time(m, p);
            say(m, MACHINE_BOARDED, p, boarded_s);
            m->next_time = boarded_s;
            return;
        }
        for (index = 0; index < queue_count; index++)  /* the next in line does not fit: the whole line stays */
        {
            int q = m->line[index];

            take(m->waiting, &m->waiting_count, q);
            append(m->left, &m->left_count, q);
            m->trips[q].pickup_s = later(m->t_doors, m->trips[q].t_req);  /* its arrival_s (D19); no pickup */
            m->trips[q].flags = (unsigned char)(m->trips[q].flags | TRIP_LEFT);
            m->stop.left_behind += 1;
        }
    }
    m->phase = MACHINE_CLOSING;
    m->stop.closing_start_s = t;
    m->next_time = t + m->model->door_close_s;
}

/* Returns the most events a machine may need until nothing is left (BUILD_SPEC 4.3). trips: passengers. */
int max_play_events(int trips)
{
    return PLAY_EVENTS_PER_TRIP * trips + PLAY_EVENTS_BASE;
}

/*
 * Runs a machine's own events until it has none left, with nobody new assigned.
 * m: the machine; it is changed. Meant for look-ahead copies.
 * Returns the number of events it ran, MACHINE_ERR_OVERRUN when the plan does not end within the guard,
 * or the error of machine_on_event().
 */
int play_to_end(ElevatorMachine *m)
{
    int limit = max_play_events(m->rider_count + m->waiting_count + m->left_count);
    int events = 0;

    while (m->next_time < MACHINE_INFINITY)
    {
        int result;

        if (events >= limit)
        {
            return MACHINE_ERR_OVERRUN;
        }
        result = machine_on_event(m, m->next_time);
        if (result < 0)
        {
            return result;
        }
        events = events + 1;
    }
    return events;
}

/*
 * Checks whether passenger a stands before passenger b in boarding order.
 * The order is by the time of the current request, then by the request number (4.3 rule 5).
 */
bool comes_before(const TripRecord *a, const TripRecord *b)
{
    if (a->t_req < b->t_req)
    {
        return true;
    }
    return a->t_req == b->t_req && a->number < b->number;
}

/*
 * Returns the first passenger of a list in boarding order.
 * m: the machine whose trips the list names. list: one index or more, in any order. count: how many.
 */
int first_in_order(const ElevatorMachine *m, const unsigned short *list, int count)
{
    int first = list[0];
    int index;

    for (index = 0; index < count; index++)
    {
        if (comes_before(&m->trips[list[index]], &m->trips[first]))
        {
            first = list[index];
        }
    }
    return first;
}

/* Returns a trip's source floor as a real floor number. m: the machine. trip: the index. */
int machine_trip_src(const ElevatorMachine *m, int trip)
{
    return m->floor_base + (int)m->trips[trip].src;
}

/* Returns a trip's destination floor as a real floor number. m: the machine. trip: the index. */
int machine_trip_dst(const ElevatorMachine *m, int trip)
{
    return m->floor_base + (int)m->trips[trip].dst;
}

/* Returns a trip's direction, +1 up or -1 down, as Python's Trip.want. m: the machine. trip: the index. */
int machine_trip_want(const ElevatorMachine *m, int trip)
{
    if (m->trips[trip].dst > m->trips[trip].src)
    {
        return 1;
    }
    return -1;
}

/* ------------------------------------------------------------------------- */
/* HELPERS                                                                   */
/* ------------------------------------------------------------------------- */

/*
 * Checks whether a floor is ahead of a moving or standing elevator (4.3 rule 4).
 * floor: the floor asked about. x: the position, floors. d: the travel direction, +1 or -1.
 * need: the braking distance at the present speed, floors. current: the stop already headed for, or
 * MACHINE_NO_STOP.
 */
static bool ahead(int floor, double x, int d, double need, int current)
{
    double dist;

    if (current != MACHINE_NO_STOP && floor == current)
    {
        return true;  /* the elevator is already braking for it, however close it is */
    }
    dist = ((double)floor - x) * (double)d;
    return dist > EPS && dist >= need - BRAKE_SLACK;
}

/*
 * Removes one passenger from a list; the others keep their order.
 * list: the indices. count: their number; it goes down by one. trip: the index to remove.
 */
static void take(unsigned short *list, int *count, int trip)
{
    int index;

    for (index = 0; index < *count; index++)
    {
        if (list[index] == trip)
        {
            int move;

            for (move = index; move + 1 < *count; move++)
            {
                list[move] = list[move + 1];
            }
            *count = *count - 1;
            return;
        }
    }
}

/* Returns the later of two times. a, b: seconds. */
static double later(double a, double b)
{
    if (a > b)
    {
        return a;
    }
    return b;
}

/*
 * Hands one report to the caller's report function, if there is one (Python appends to its lists).
 * m: the machine. kind: what happened. trip: the index, or -1. time_s: when, seconds.
 */
static void say(ElevatorMachine *m, MachineEventKind kind, int trip, double time_s)
{
    if (m->report != NULL)
    {
        m->report(m->report_context, m, kind, trip, time_s);
    }
}

/* Adds one passenger at the end of a list (Python's append). list, count: the list. trip: the index. */
static void append(unsigned short *list, int *count, int trip)
{
    list[*count] = (unsigned short)trip;
    *count = *count + 1;
}
