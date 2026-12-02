/*
 * added_order.c: feeds message lines from standard input to the allocator core, and after every answered
 * request prints, for each candidate with room, explain's added_s next to two sums worked out here from
 * the same look-ahead copies: in order of `number` (BUILD_SPEC 8.2) and in the order of the trip list.
 * tests/test_c_core.py (TC-ALC-10) checks that added_s is the first sum bit for bit, and that a stored
 * stream holds a request where the second sum differs: a slip to list order cannot pass unseen.
 *
 * Run: python -m pytest tests/test_c_core.py -k tc_alc_10   (it builds this program and feeds it)
 * By hand, after a build: added_order < tests/vectors/streams/number_order.txt
 *
 * What it prints, every number with %.17g:
 *     ADDED NUMBER ELEVATOR ADDED_S IN_NUMBER_ORDER IN_LIST_ORDER
 * NUMBER is the request's number, ELEVATOR the candidate's index in the config.
 */

#include <stdio.h>
#include <string.h>

#include "alloc.h"
#include "model.h"
#include "protocol.h"

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define LINE_ROOM (LIMIT_LINE_BYTES + 2)    /* one message line, its newline and a zero byte */
#define REPLY_ROOM (LIMIT_REPLY_BYTES + 1)  /* the reply buffer of the stand-in, and a zero byte */
#define RESPONSE_HEAD "{\"type\":\"response\""  /* how an answered request's reply begins */
#define NOT_FOUND (-1)                      /* no trip was found */

/* ------------------------------------------------------------------------- */
/* HELPERS                                                                   */
/* ------------------------------------------------------------------------- */

static Allocator alloc;                 /* the allocator the lines go to; static: far too big for the stack */
static Allocator saved;                 /* alloc just before the line in hand */
static Allocator work;                  /* a copy of saved that one candidate's two plans are played on */
static char line[LINE_ROOM];            /* the line in hand */
static char reply[REPLY_ROOM];          /* its reply */
static double before_s[LIMIT_OPEN_TRIPS];           /* per open trip: its drop-off without the new passenger, s */
static unsigned char before_flags[LIMIT_OPEN_TRIPS];    /* and its TRIP_ flags there */
static int in_number_order[LIMIT_OPEN_TRIPS];       /* indices of one elevator's trips, sorted by number */

/*
 * Returns the index in alloc.trips of the trip with a given number, or NOT_FOUND.
 * number: the request's number.
 */
static int trip_with_number(unsigned int number)
{
    int i;

    for (i = 0; i < alloc.trip_count; i++)
    {
        if (alloc.trips[i].number == number)
        {
            return i;
        }
    }
    return NOT_FOUND;
}

/*
 * Puts the indices of one elevator's open trips of `work` in order of number, by insertion.
 * e: the elevator's index. Returns how many there are.
 */
static int sort_by_number(int e)
{
    int count = 0;
    int i;

    for (i = 0; i < work.trip_count; i++)
    {
        int place = count;

        if (work.trips[i].elevator != e)
        {
            continue;
        }
        while (place > 0 && work.trips[in_number_order[place - 1]].number > work.trips[i].number)
        {
            in_number_order[place] = in_number_order[place - 1];
            place--;
        }
        in_number_order[place] = i;
        count++;
    }
    return count;
}

/*
 * Tells whether trip i of `work` arrives in both plans of the last two look-ahead copies.
 * i: the trip's index.
 */
static bool arrives_in_both(int i)
{
    return (work.scratch[i].flags & TRIP_DROPPED) != 0 && (before_flags[i] & TRIP_DROPPED) != 0;
}

/*
 * Plays one candidate's plan without and with the new passenger on a copy of `saved`, as the method does,
 * and prints explain's added_s with the two sums.
 * e: the candidate's index. p: the new passenger, as the method built it. added_s: explain's number, s.
 */
static void print_sums(int e, const TripRecord *p, double added_s)
{
    double number_sum = 0.0;            /* the sum in order of number, seconds */
    double list_sum = 0.0;              /* the sum in the order of the trip list, seconds */
    int count;
    int k;
    int i;

    work = saved;
    for (k = 0; k < work.config.elevator_count; k++)    /* the method runs after every elevator caught up */
    {
        catch_up(&work, k, p->t_req);
    }
    (void)look_ahead(&work, e, p->t_req, NULL);
    for (i = 0; i < work.trip_count; i++)
    {
        before_s[i] = work.scratch[i].dropoff_s;
        before_flags[i] = work.scratch[i].flags;
    }
    (void)look_ahead(&work, e, p->t_req, p);
    count = sort_by_number(e);
    for (k = 0; k < count; k++)
    {
        i = in_number_order[k];
        if (arrives_in_both(i))
        {
            number_sum = number_sum + (work.scratch[i].dropoff_s - before_s[i]);
        }
    }
    for (i = 0; i < work.trip_count; i++)
    {
        if (work.trips[i].elevator == e && arrives_in_both(i))
        {
            list_sum = list_sum + (work.scratch[i].dropoff_s - before_s[i]);
        }
    }
    printf("ADDED %u %d %.17g %.17g %.17g\n", p->number, e, added_s, number_sum, list_sum);
}

/*
 * Prints the sums of every candidate with room of the request just answered.
 * The new passenger is rebuilt from its open trip, as alloc_on_request() built it: number, t_req and floors.
 */
static void print_request(void)
{
    TripRecord p;
    int at = trip_with_number((unsigned int)alloc.requests);
    int e;

    if (at == NOT_FOUND)
    {
        printf("ERROR the trip of request %ld is not open\n", alloc.requests);
        return;
    }
    memset(&p, 0, sizeof(p));
    p.number = alloc.trips[at].number;
    p.t_req = alloc.time_s;
    p.src = alloc.trips[at].src;
    p.dst = alloc.trips[at].dst;
    for (e = 0; e < alloc.config.elevator_count; e++)
    {
        const Candidate *c = &alloc.explanation.candidates[e];

        if (c->candidate && c->has_room && c->has_cost)
        {
            print_sums(e, &p, c->added_s);
        }
    }
}

/* ------------------------------------------------------------------------- */
/* MAIN                                                                      */
/* ------------------------------------------------------------------------- */

/* Reads every line of standard input and prints the sums of every answered request. Returns 0. */
int main(void)
{
    alloc_init(&alloc);
    while (fgets(line, sizeof(line), stdin) != NULL)
    {
        size_t length = strcspn(line, "\n");
        size_t got;

        saved = alloc;
        got = protocol_handle_line(&alloc, line, length, reply, sizeof(reply) - 1);
        reply[got] = '\0';
        if (strncmp(reply, RESPONSE_HEAD, strlen(RESPONSE_HEAD)) == 0)
        {
            print_request();
        }
    }
    return 0;
}
