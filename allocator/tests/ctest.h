/*
 * ctest.h: a tiny test kit for the C unit tests of the allocator core.
 *
 * How to use: #include "ctest.h" in one test program. Write test functions, check values with the
 * CHECK macros, call every test function from main and end main with `return ctest_result();`.
 * A failed check prints its file and line and is counted. Any failure makes the program return 1,
 * and tests/test_c_core.py then shows everything the program printed.
 */

#ifndef CTEST_H
#define CTEST_H

#include <stdio.h>
#include <string.h>

static int ctest_checks = 0;            /* checks made so far in this program */
static int ctest_failures = 0;          /* how many of them failed */

/* Checks that a condition holds. */
#define CHECK(condition) \
    do \
    { \
        ctest_checks++; \
        if (!(condition)) \
        { \
            ctest_failures++; \
            printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #condition); \
        } \
    } while (0)

/* Checks that two whole numbers are equal, and prints both when they are not. */
#define CHECK_INT(actual, expected) \
    do \
    { \
        long ctest_actual = (long)(actual); \
        long ctest_expected = (long)(expected); \
        ctest_checks++; \
        if (ctest_actual != ctest_expected) \
        { \
            ctest_failures++; \
            printf("FAIL %s:%d: %s is %ld, expected %ld\n", __FILE__, __LINE__, #actual, ctest_actual, \
                   ctest_expected); \
        } \
    } while (0)

/* Checks that two numbers are the same double, bit for bit in value, and prints both when they are not. */
#define CHECK_NUMBER(actual, expected) \
    do \
    { \
        double ctest_actual = (actual); \
        double ctest_expected = (expected); \
        ctest_checks++; \
        if (!(ctest_actual == ctest_expected)) \
        { \
            ctest_failures++; \
            printf("FAIL %s:%d: %s is %.17g, expected %.17g\n", __FILE__, __LINE__, #actual, ctest_actual, \
                   ctest_expected); \
        } \
    } while (0)

/* Checks that two zero-ended texts are equal, and prints both when they are not. */
#define CHECK_TEXT(actual, expected) \
    do \
    { \
        const char *ctest_actual = (actual); \
        const char *ctest_expected = (expected); \
        ctest_checks++; \
        if (strcmp(ctest_actual, ctest_expected) != 0) \
        { \
            ctest_failures++; \
            printf("FAIL %s:%d: %s is\n    %s\n  expected\n    %s\n", __FILE__, __LINE__, #actual, \
                   ctest_actual, ctest_expected); \
        } \
    } while (0)

/*
 * Prints the totals of this test program.
 * Returns 0 when every check passed and 1 otherwise: the value main returns.
 */
static int ctest_result(void)
{
    printf("%d checks, %d failed\n", ctest_checks, ctest_failures);
    return ctest_failures == 0 ? 0 : 1;
}

#endif /* CTEST_H */
