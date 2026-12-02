/*
 * machine_trace.c: runs the C elevator machine (allocator/core/machine.c) on a script from standard input
 * and prints everything it reports, one line each, so that tests/test_machine_parity.py can compare it
 * with the Python machine (sim/elevator_machine.py) bit for bit.
 *
 * Run: python -m pytest tests/test_machine_parity.py   (it builds this program and feeds it)
 * By hand, after a build: machine_trace < script.txt
 *
 * The script, one command per line, in time order; every number as Python's repr writes it:
 *     elevator INITIAL MAX_PERSONS MAX_WEIGHT_KG DOOR_OPEN_S DOOR_CLOSE_S V_MAX ACCEL BOARDING_MEAN_S
 *              PASSENGER_KG LOWEST_FLOOR        a new elevator and a new run (more than one per input is fine)
 *     assign NUMBER T_REQ SRC DST BOARDING_S    a passenger with its own boarding time, assigned at T_REQ
 *     run until T                               the machine's own events while next_time <= T (T may be inf;
 *                                               an idle machine has no event, so the run ends)
 * What it prints, every time with %.17g:
 *     BEGIN                                     for each elevator line
 *     PICKUP|BOARDED|DROPOFF|EXITED|RELEASED NUMBER FLOOR TIME
 *     STOP FLOOR ARRIVE OPEN CLOSING CLOSED EXITS BOARDINGS LEFT_BEHIND
 *     STATE PHASE FLOOR DIR NEXT_TIME RIDERS WAITING LEFT DEPARTED     after every assign and every event
 *     TRIP NUMBER PICKED DROPPED LEFT ARRIVAL_S DROPOFF_S              at the end of each run; "-" = none
 *     ERROR CODE                                a machine function refused; the rest of that run is skipped
 */

#include <stdio.h>
#include <string.h>

#include "machine.h"

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define LINE_BYTES 512                  /* the longest script line */
#define MAX_RUN_EVENTS 100000           /* events of one "run until" before it is called endless */
#define ERR_SCRIPT (-100)               /* the script itself is wrong */

/* ------------------------------------------------------------------------- */
/* HELPERS                                                                   */
/* ------------------------------------------------------------------------- */

static ElevatorModel model;                     /* the elevator of the running script */
static TripRecord trips[LIMIT_OPEN_TRIPS];      /* every passenger of the run, in the order of the assigns */
static double own_boarding_s[LIMIT_OPEN_TRIPS]; /* each passenger's own boarding time, seconds */
static int trip_count;
static ElevatorMachine machine;                 /* static: it holds four lists of 512 indices */
static char line[LINE_BYTES];
static const char *const PHASE_NAMES[] = {"idle", "moving", "opening", "open", "closing"};  /* as in Python */
static const char *const KIND_NAMES[] = {"PICKUP", "BOARDED", "DROPOFF", "EXITED", "STOP", "RELEASED"};

/*
 * Prints one report of the machine. context: unused. m: the machine. kind: what. trip: the index or -1.
 * time_s: when, seconds.
 */
static void print_report(void *context, const ElevatorMachine *m, MachineEventKind kind, int trip, double time_s)
{
    (void)context;
    if (kind == MACHINE_STOP_DONE)
    {
        printf("STOP %d %.17g %.17g %.17g %.17g %d %d %d\n", m->stop.floor, m->stop.arrive_s, m->stop.doors_open_s,
               m->stop.closing_start_s, m->stop.doors_closed_s, m->stop.exits, m->stop.boardings,
               m->stop.left_behind);
        return;
    }
    printf("%s %u %d %.17g\n", KIND_NAMES[kind], m->trips[trip].number, m->floor, time_s);
}

/* Prints the state of the machine after one call. */
static void print_state(void)
{
    printf("STATE %s %d %d %.17g %d %d %d %d\n", PHASE_NAMES[machine.phase], machine.floor, machine.dir,
           machine.next_time, machine.rider_count, machine.waiting_count, machine.left_count,
           machine.departed ? 1 : 0);
}

/* Prints a time, or "-" when it did not happen. known: whether it happened. time_s: seconds. */
static void print_time(bool known, double time_s)
{
    if (known)
    {
        printf(" %.17g", time_s);
    }
    else
    {
        printf(" -");
    }
}

/* Prints the outcome of every passenger of the run, in the order of the assigns. */
static void print_trips(void)
{
    int index;

    for (index = 0; index < trip_count; index++)
    {
        const TripRecord *p = &trips[index];
        bool picked = (p->flags & TRIP_PICKED) != 0;
        bool dropped = (p->flags & TRIP_DROPPED) != 0;
        bool left = (p->flags & TRIP_LEFT) != 0;

        printf("TRIP %u %d %d %d", p->number, picked ? 1 : 0, dropped ? 1 : 0, left ? 1 : 0);
        print_time(picked || left, p->pickup_s);
        print_time(dropped, p->dropoff_s);
        printf("\n");
    }
}

/* Starts a new run from an "elevator" line. Returns 0, or ERR_SCRIPT when the line does not parse. */
static int start_run(void)
{
    double weight_kg;
    int lowest;

    memset(&model, 0, sizeof(model));
    strcpy(model.id, "E1");
    if (sscanf(line, "elevator %d %d %lf %lf %lf %lf %lf %lf %lf %d", &model.initial_floor, &model.max_persons,
               &model.max_weight_kg, &model.door_open_s, &model.door_close_s, &model.v_max, &model.accel,
               &model.boarding_mean_s, &weight_kg, &lowest)
        != 10)
    {
        return ERR_SCRIPT;
    }
    trip_count = 0;
    machine_init(&machine, &model, weight_kg, trips, lowest);
    machine.own_boarding_s = own_boarding_s;
    machine.report = print_report;
    printf("BEGIN\n");
    return 0;
}

/* Handles an "assign" line. Returns 0, ERR_SCRIPT, or the machine's error. */
static int assign_line(void)
{
    unsigned int number;
    double t_req;
    int src;
    int dst;
    double boarding_s;
    int result;

    if (sscanf(line, "assign %u %lf %d %d %lf", &number, &t_req, &src, &dst, &boarding_s) != 5
        || trip_count >= LIMIT_OPEN_TRIPS)
    {
        return ERR_SCRIPT;
    }
    memset(&trips[trip_count], 0, sizeof(trips[trip_count]));
    trips[trip_count].number = number;
    trips[trip_count].t_req = t_req;
    trips[trip_count].src = (unsigned char)(src - machine.floor_base);
    trips[trip_count].dst = (unsigned char)(dst - machine.floor_base);
    own_boarding_s[trip_count] = boarding_s;
    trip_count++;
    result = machine_assign(&machine, trip_count - 1, t_req);
    print_state();
    return result;
}

/* Handles a "run until" line. Returns 0, ERR_SCRIPT, MACHINE_ERR_OVERRUN, or the machine's error. */
static int run_line(void)
{
    double until;
    int events = 0;

    if (sscanf(line, "run until %lf", &until) != 1)
    {
        return ERR_SCRIPT;
    }
    while (machine.next_time < MACHINE_INFINITY && machine.next_time <= until)
    {
        int result;

        if (events >= MAX_RUN_EVENTS)
        {
            return MACHINE_ERR_OVERRUN;
        }
        result = machine_on_event(&machine, machine.next_time);
        print_state();
        if (result < 0)
        {
            return result;
        }
        events++;
    }
    return 0;
}

/* ------------------------------------------------------------------------- */
/* ENTRY                                                                     */
/* ------------------------------------------------------------------------- */

/* Reads the script and runs it. Returns 0, or 1 when the script could not be read. */
int main(void)
{
    bool started = false;
    bool failed = false;
    int result = 0;

    while (fgets(line, sizeof(line), stdin) != NULL)
    {
        if (strncmp(line, "elevator", 8) == 0)
        {
            if (started)
            {
                print_trips();
            }
            result = start_run();
            started = result == 0;
            failed = false;
        }
        else if (!started || failed)
        {
            continue;
        }
        else if (strncmp(line, "assign", 6) == 0)
        {
            result = assign_line();
        }
        else if (strncmp(line, "run", 3) == 0)
        {
            result = run_line();
        }
        else
        {
            result = ERR_SCRIPT;
        }
        if (result < 0)
        {
            printf("ERROR %d\n", result);
            failed = true;
            if (result == ERR_SCRIPT)
            {
                return 1;
            }
        }
    }
    if (started)
    {
        print_trips();
    }
    return 0;
}
