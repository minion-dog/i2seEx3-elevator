/*
 * alloc_limits.h: every limit of the allocator, and the allowed range of every number it reads.
 *
 * One set for the PC stand-in and for the chip (decision D18, BUILD_SPEC 8.4). A message that goes one
 * past a limit, or holds a number outside its range, gets an `error` reply (rules V4, V5 and V12).
 * The file is not called limits.h on purpose: a build that adds this folder with -I would then hand
 * this file to the C library's own headers whenever they ask for <limits.h>.
 *
 * How to use: #include "alloc_limits.h". There is nothing to run.
 */

#ifndef ALLOC_LIMITS_H
#define ALLOC_LIMITS_H

/* ------------------------------------------------------------------------- */
/* CONSTANTS: the limits (BUILD_SPEC 8.4)                                    */
/* ------------------------------------------------------------------------- */

#define LIMIT_ELEVATORS 16              /* elevators in one building */
#define LIMIT_FLOORS 128                /* floors from the lowest to the highest of a building, both counted */
#define LIMIT_OPEN_TRIPS 512            /* passengers who were assigned and have not arrived yet */
#define LIMIT_LINE_BYTES 16384          /* bytes in one message line, its newline included */
#define LIMIT_REPLY_BYTES 4096          /* bytes in one reply line, its newline included; the one reply buffer */
#define LIMIT_ID_BYTES 31               /* bytes in an elevator id, a request id or a name of ours */
#define LIMIT_PREDICT_PAGE 8            /* trips in one `predict` reply: the first page fits LIMIT_REPLY_BYTES */
#define LIMIT_EXPLAIN_PAGE 8            /* candidates in one `explain` reply: 16 do not fit LIMIT_REPLY_BYTES (D49) */
#define LIMIT_NUMBER_BYTES 63           /* bytes in the text of one number */
#define LIMIT_TRIP_BYTES 32             /* bytes of memory for one open trip */
#define LIMIT_ALLOCATOR_BYTES 73728     /* bytes of memory for the whole Allocator object: 72 KB */

/* ------------------------------------------------------------------------- */
/* CONSTANTS: the range of every number that is read (rules V4 and V5)       */
/* ------------------------------------------------------------------------- */

#define TIME_MIN_S 0.0                  /* a moment of the run, in seconds since its start */
#define TIME_MAX_S 1e9                  /* about 31 years: far beyond any run */
#define FLOOR_MIN (-256)                /* a floor number; negative floors are basements */
#define FLOOR_MAX 255                   /* 512 floor numbers in all: a set of floors is 64 bytes of bits */
#define SEED_MIN (-9007199254740991.0)  /* the seed: any whole number that a double holds exactly */
#define SEED_MAX 9007199254740991.0     /* 2 to the power 53, minus 1 */
#define PERSONS_MIN 0                   /* people counted in an elevator or in a building */
#define PERSONS_MAX 1000000000          /* a count this large still fits an int */
#define CAPACITY_MIN 1                  /* the most persons an elevator takes: at least one */
#define CAPACITY_MAX 1000000000         /* large on purpose: some configs use a huge number for "no limit" */
#define WEIGHT_MIN_KG 1e-6              /* the most weight an elevator takes; the contract wants more than 0 */
#define WEIGHT_MAX_KG 1e9               /* kilograms */
#define LOAD_MIN_KG 0.0                 /* a reported load, in kilograms */
#define LOAD_MAX_KG 1e9                 /* kilograms */
#define SPEED_MIN 1e-6                  /* top speed in floors per second; the contract wants more than 0 */
#define SPEED_MAX 1e6                   /* floors per second */
#define ACCEL_MIN 1e-6                  /* acceleration in floors per second squared; more than 0 */
#define ACCEL_MAX 1e6                   /* floors per second squared */
#define DOOR_MIN_S 0.0                  /* the time the doors take to open or to close, in seconds */
#define DOOR_MAX_S 1e6                  /* seconds */
#define BOARDING_MEAN_MIN_S 1e-6        /* mean boarding time of one passenger; the contract wants more than 0 */
#define BOARDING_MIN_S 0.0              /* its standard deviation and its smallest value, in seconds */
#define BOARDING_MAX_S 1e6              /* seconds, for all three boarding numbers */

#endif /* ALLOC_LIMITS_H */
