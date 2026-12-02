/*
 * protocol.c: one message line in, exactly one reply line out (BUILD_SPEC 8.1 and 8.3).
 *
 * This is the ONLY C file that knows the class format: the key names of the contract and of our own
 * messages appear here and nowhere else in the core (decision D4). It checks every line by the rules
 * V1 to V12, turns it into one call of an alloc_ function, and writes the reply through one checked
 * writer. A line that is refused changes nothing: a body is read into local records, or into the
 * allocator's draft config, and reaches the allocator only when all of it was accepted.
 *
 * protocol.h says how it is used. There is nothing to run here;
 * allocator/tests/test_protocol.c tests this file.
 */

#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#include "alloc.h"
#include "json_reader.h"
#include "protocol.h"

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

#define NO_FIELD (-1)                   /* no key is left in an object, or a word is not in a list */
#define WHOLE_TEXT_BYTES 24             /* room for the digits of the longest whole number in a reply */
#define NUMBER_TEXT_BYTES 32            /* room for a double written with 17 digits, its sign, point and exponent */
#define COUNT_OF(list) ((int)(sizeof(list) / sizeof((list)[0])))    /* how many words a list holds */
#define FIRST_KEYS(count) ((1u << (count)) - 1u)                    /* the bits of the first keys of a list */

#define ACK_TEXT "{\"type\":\"ack\",\"body\":{}}"
#define ERROR_HEAD "{\"type\":\"error\",\"body\":{\"message\":\""
#define ERROR_TAIL "\"}}"
#define WORDS_REPLY_TOO_LONG "reply too long"                    /* the reply does not fit the caller's buffer */
#define REPLY_TOO_LONG ERROR_HEAD WORDS_REPLY_TOO_LONG ERROR_TAIL "\n"  /* what a reply that does not fit becomes */
#define RESPONSE_HEAD "{\"type\":\"response\",\"body\":{\"request_id\":\""
#define RESPONSE_MIDDLE "\",\"elevator_id\":\""
#define RESPONSE_TAIL "\"}}"

/* Our own problems, as the plain words that go into an `error` reply. None holds a quote or a backslash. */
#define WORDS_LINE_TOO_LONG "line too long"                                             /* rule V8 */
#define WORDS_UNKNOWN_TYPE "unknown message type"                                       /* rule V2 */
#define WORDS_UNKNOWN_KEY "an object holds a key that is not allowed there"             /* rules V2, V3 */
#define WORDS_KEY_TWICE "an object holds the same key twice"                            /* rules V2, V3 */
#define WORDS_KEY_MISSING "an object lacks a key that is required"                      /* rules V2, V3 */
#define WORDS_ID "an id is empty or too long"                                           /* rule V7 */
#define WORDS_NO_NAME "the building has an empty name"                                  /* the contract */
#define WORDS_BUILDING_TYPE "unknown building type"                                     /* the contract */
#define WORDS_FLOOR_TWICE "a list of floors names a floor twice"                        /* the contract */
#define WORDS_NO_FLOORS "a list of floors is empty"                                     /* the contract */
#define WORDS_RANGE "a range of floors has its max below its min (contract rule 4)"     /* rule V11 */
#define WORDS_FROM_BEYOND "from lies beyond the last candidate"                         /* `explain` (D49) */

/* What each AllocError means, in plain words; the place in the list is the error's number without its sign. */
static const char *const ERROR_WORDS[] = {
    "no error",
    "config must come first",
    "not supported yet",
    "too few or too many elevators in the building",
    "the building spans too many floors",
    "two elevators have the same id (contract rule 1)",
    "an elevator stops at a floor the building does not have (contract rule 2)",
    "an elevator starts at a floor it does not stop at (contract rule 3)",
    "the smallest boarding time is above the mean (contract rule 5)",
    "the lobby is not a floor of the building (contract rule 7)",
    "unknown elevator",
    "time_s goes back",
    "src and dst are the same floor (contract rule 6)",
    "no elevator in service stops at both floors (contract rule 6)",
    "unknown method",
    "too many open trips",
    "no request was answered since the config"};

/* The keys of every object that is read. Required keys come first; the enum names their places. */
static const char *const ENVELOPE_KEYS[] = {"type", "body"};
enum
{
    ENVELOPE_TYPE,
    ENVELOPE_BODY
};
static const char *const CONFIG_KEYS[] = {"seed", "building"};
enum
{
    CONFIG_SEED,
    CONFIG_BUILDING
};
static const char *const BUILDING_KEYS[] = {"name", "floors", "elevators", "address", "metadata"};
enum
{
    BUILDING_NAME,
    BUILDING_FLOORS,
    BUILDING_ELEVATORS,
    BUILDING_ADDRESS,
    BUILDING_METADATA
};
#define BUILDING_REQUIRED 3             /* name, floors and elevators */
static const char *const METADATA_KEYS[] = {"building_type", "lobby_floor", "occupants", "timezone", "notes"};
enum
{
    METADATA_TYPE,
    METADATA_LOBBY,
    METADATA_OCCUPANTS,
    METADATA_TIMEZONE,
    METADATA_NOTES
};
static const char *const BUILDING_TYPES[] = {"office", "residential", "hotel", "hospital", "mixed"};
static const char *const RANGE_KEYS[] = {"min", "max"};
enum
{
    RANGE_MIN,
    RANGE_MAX
};
static const char *const ELEVATOR_KEYS[] = {
    "id",           "floors",       "initial_floor",          "max_weight_kg",              "max_persons",
    "door_open_s",  "door_close_s", "max_speed_floors_per_s", "acceleration_floors_per_s2", "boarding_time_s"};
enum
{
    EL_ID,
    EL_FLOORS,
    EL_INITIAL,
    EL_WEIGHT,
    EL_PERSONS,
    EL_OPEN,
    EL_CLOSE,
    EL_SPEED,
    EL_ACCEL,
    EL_BOARDING
};
static const char *const BOARDING_KEYS[] = {"mean", "std", "min"};
enum
{
    BOARDING_MEAN,
    BOARDING_STD,
    BOARDING_MIN
};
static const char *const STATE_KEYS[] = {"elevator_id", "time_s", "floor", "queue", "persons", "load_kg"};
enum
{
    STATE_ELEVATOR,
    STATE_TIME,
    STATE_FLOOR,
    STATE_QUEUE,
    STATE_PERSONS,
    STATE_LOAD
};
#define STATE_REQUIRED 4                /* the contract makes persons and load_kg optional */
static const char *const REQUEST_KEYS[] = {"request_id", "time_s", "src", "dst"};
enum
{
    REQUEST_ID,
    REQUEST_TIME,
    REQUEST_SRC,
    REQUEST_DST
};
static const char *const SERVICE_KEYS[] = {"elevator_id", "time_s", "in_service"};
enum
{
    SERVICE_ELEVATOR,
    SERVICE_TIME,
    SERVICE_FLAG
};
static const char *const PARK_KEYS[] = {"elevator_id", "time_s"};    /* `park` (ours, D61) */
#define PARK_REPLY_EXTRA_BYTES 64       /* a `park` reply without its id: the keys, a floor, the newline */
enum
{
    PARK_ELEVATOR,
    PARK_TIME
};
static const char *const METHOD_KEYS[] = {"name"};
static const char *const FROM_KEYS[] = {"from"};      /* the body of `predict` and of `explain` */
static const char *const STATUS_WORDS[] = {"idle", "moving", "at_stop"};   /* by Tracked.status (model.h) */
static const char *const METHOD_NAMES[] = {"nearest_elevator", "least_added_time",
                                           "least_added_time_parking"};    /* in AllocMethod order */

/* Where one reply is written: the one writer that can never pass the end of its buffer. */
typedef struct
{
    char *out;              /* the caller's buffer */
    size_t cap;             /* its size in bytes */
    size_t length;          /* bytes written so far, never more than cap */
    bool cut;               /* true when something did not fit */
} Reply;

static Prediction prediction;           /* one page of the forecast; static: too big for the stack */

/* The build stops here if the short error line no longer fits the size that protocol.h promises. */
typedef char short_reply_fits[(sizeof(REPLY_TOO_LONG) - 1 <= PROTOCOL_SHORT_REPLY_BYTES) ? 1 : -1];

/* ------------------------------------------------------------------------- */
/* HELPERS: writing a reply                                                  */
/* ------------------------------------------------------------------------- */

/*
 * Adds bytes to a reply; what does not fit is dropped and remembered.
 * reply: the reply. bytes: what to add. count: how many bytes.
 */
static void put_bytes(Reply *reply, const char *bytes, size_t count)
{
    size_t room = reply->cap - reply->length;
    size_t fits = count < room ? count : room;

    if (fits > 0)
    {
        memcpy(reply->out + reply->length, bytes, fits);
    }
    reply->length += fits;
    if (fits < count)
    {
        reply->cut = true;
    }
}

/*
 * Adds a zero-ended text to a reply.
 * reply: the reply. text: what to add, without its zero byte.
 */
static void put_text(Reply *reply, const char *text)
{
    put_bytes(reply, text, strlen(text));
}

/*
 * Adds a text and then a whole number to a reply: one `"key":123` piece.
 * reply: the reply. before: the text in front of the number. value: the number.
 */
static void put_whole(Reply *reply, const char *before, long value)
{
    char digits[WHOLE_TEXT_BYTES];
    int count = snprintf(digits, sizeof(digits), "%ld", value);

    put_text(reply, before);
    put_bytes(reply, digits, (size_t)count);
}

/*
 * Adds a text and then a number with a fraction: one `"key":1.5` piece. %.17g gives back the same
 * double when read; a value it writes as a whole number gets ".0", so that every reader takes it as a
 * float, as Python's repr writes it (BUILD_SPEC 8.3).
 * reply: the reply. before: the text in front of the number. value: a finite number.
 */
static void put_number(Reply *reply, const char *before, double value)
{
    char digits[NUMBER_TEXT_BYTES];
    int count = snprintf(digits, sizeof(digits), "%.17g", value);

    put_text(reply, before);
    put_bytes(reply, digits, (size_t)count);
    if (strpbrk(digits, ".e") == NULL)
    {
        put_text(reply, ".0");
    }
}

/*
 * Adds a text and then a time, or null for a time that will not happen.
 * reply: the reply. before: the text in front. known: false writes null. time_s: the time, seconds.
 */
static void put_time(Reply *reply, const char *before, bool known, double time_s)
{
    if (!known)
    {
        put_text(reply, before);
        put_text(reply, "null");
        return;
    }
    put_number(reply, before, time_s);
}

/*
 * Adds the counters object, in the order `info` and `predict` write them (the twin's _counters).
 * reply: the reply. before: the text in front of the object. counters: the numbers.
 */
static void put_counters(Reply *reply, const char *before, const AllocCounters *counters)
{
    put_text(reply, before);
    put_whole(reply, "{\"contradictions\":", counters->contradictions);
    put_whole(reply, ",\"early_replays\":", counters->early_replays);
    put_whole(reply, ",\"play_overruns\":", counters->play_overruns);
    put_whole(reply, ",\"events\":", counters->events);
    put_whole(reply, ",\"visits\":", counters->visits);
    put_text(reply, "}");
}

/*
 * Ends a reply with its newline. A reply that did not fit is replaced by a short error line.
 * reply: the reply. Returns its length in bytes.
 */
static size_t end_reply(Reply *reply)
{
    put_text(reply, "\n");
    if (reply->cut)
    {
        reply->length = 0;
        put_text(reply, REPLY_TOO_LONG);
    }
    return reply->length;
}

/*
 * Writes an `error` reply in place of whatever was written so far.
 * reply: the reply. words: plain words without quote or backslash.
 * Returns the reply's length in bytes.
 */
static size_t error_reply(Reply *reply, const char *words)
{
    reply->length = 0;
    reply->cut = false;
    put_text(reply, ERROR_HEAD);
    put_text(reply, words);
    put_text(reply, ERROR_TAIL);
    return end_reply(reply);
}

/*
 * Tells whether a reply of a given length still fits, its newline included. A handler that changes the
 * allocator asks before the change, so that a change is never followed by a reply that does not fit.
 * reply: the reply. count: the bytes still to come, without the newline.
 */
static bool has_room(const Reply *reply, size_t count)
{
    return count + 1 <= reply->cap - reply->length;
}

/*
 * Returns the length in bytes of the longest elevator id of the building in use; 0 before a config.
 * a: the allocator.
 */
static size_t longest_elevator_id(const Allocator *a)
{
    size_t longest = 0;
    int i;

    for (i = 0; i < a->config.elevator_count; i++)
    {
        size_t length = strlen(a->config.elevators[i].id);

        longest = length > longest ? length : longest;
    }
    return longest;
}

/*
 * Returns the plain words for an AllocError.
 * code: a negative AllocError.
 */
static const char *error_words(int code)
{
    if (code >= 0 || -code >= COUNT_OF(ERROR_WORDS))
    {
        return "the allocator refused the message";
    }
    return ERROR_WORDS[-code];
}

/*
 * Ends a handler after its alloc_ call.
 * reply: the reply. code: what the alloc_ function returned. text: the reply when it was accepted.
 * Returns NULL when the reply was written, or the words of the error.
 */
static const char *answer(Reply *reply, int code, const char *text)
{
    if (code != ALLOC_OK)
    {
        return error_words(code);
    }
    put_text(reply, text);
    return NULL;
}

/* ------------------------------------------------------------------------- */
/* HELPERS: reading the parts of a body                                      */
/* ------------------------------------------------------------------------- */

/*
 * Finds a text in a list of words.
 * text: the bytes, not zero-ended. length: how many. words: the list. count: how many words it holds.
 * Returns the word's place in the list, or NO_FIELD.
 */
static int find_word(const char *text, size_t length, const char *const *words, int count)
{
    int i;

    for (i = 0; i < count; i++)
    {
        if (strlen(words[i]) == length && memcmp(text, words[i], length) == 0)
        {
            return i;
        }
    }
    return NO_FIELD;
}

/*
 * Moves to the next key of an object and tells which of the allowed keys it is (rule V3).
 * r: the reader, inside an object. names: the keys allowed there. count: how many.
 * seen: one bit for each key met so far in this object; the new key's bit is added.
 * Returns the key's place in names; NO_FIELD at the end of the object and after a problem.
 * A key that is not in names, or that came before, is recorded as a problem.
 */
static int next_field(JsonReader *r, const char *const *names, int count, unsigned *seen)
{
    const char *key = NULL;
    size_t key_length = 0;
    int field;

    if (!json_next_key(r, &key, &key_length))
    {
        return NO_FIELD;
    }
    field = find_word(key, key_length, names, count);
    if (field == NO_FIELD)
    {
        json_fail(r, WORDS_UNKNOWN_KEY);
        return NO_FIELD;
    }
    if (((*seen >> field) & 1u) != 0)
    {
        json_fail(r, WORDS_KEY_TWICE);
        return NO_FIELD;
    }
    *seen |= 1u << field;
    return field;
}

/*
 * Records a problem when a required key did not come (rule V3).
 * r: the reader. seen: the keys that came. required: how many keys, from the first of the list, must come.
 */
static void need_keys(JsonReader *r, unsigned seen, int required)
{
    if ((seen & FIRST_KEYS(required)) != FIRST_KEYS(required))
    {
        json_fail(r, WORDS_KEY_MISSING);
    }
}

/*
 * Reads a whole number that fits an int.
 * r: the reader. low, high: the allowed range, both included.
 * Returns the value; 0 after a problem.
 */
static int read_int(JsonReader *r, int low, int high)
{
    return (int)json_read_whole(r, (double)low, (double)high);
}

/*
 * Reads an id: 1 to LIMIT_ID_BYTES bytes, copied as they came (rule V7).
 * r: the reader. id: receives the id, zero-ended; LIMIT_ID_BYTES + 1 bytes. Empty after a problem.
 */
static void read_id(JsonReader *r, char *id)
{
    const char *start = NULL;
    size_t length = json_read_string(r, &start);

    id[0] = '\0';
    if (r->error != NULL)
    {
        return;
    }
    if (length < 1 || length > LIMIT_ID_BYTES)
    {
        json_fail(r, WORDS_ID);
        return;
    }
    memcpy(id, start, length);
    id[length] = '\0';
}

/*
 * Reads a set of floors in one of the contract's two forms: a range with min and max, or a list.
 * r: the reader. set: receives the floors; it must be empty. After a problem it may hold anything.
 */
static void read_floors(JsonReader *r, FloorSet *set)
{
    unsigned seen = 0;
    int field;
    int floor;
    int low = 0;
    int high = 0;

    if (json_peek(r) == '[')
    {
        json_open(r, '[');
        while (json_next_item(r))
        {
            if (!floor_set_add(set, read_int(r, FLOOR_MIN, FLOOR_MAX)))
            {
                json_fail(r, WORDS_FLOOR_TWICE);
            }
        }
        if (set->count == 0)
        {
            json_fail(r, WORDS_NO_FLOORS);
        }
        return;
    }
    json_open(r, '{');
    while ((field = next_field(r, RANGE_KEYS, COUNT_OF(RANGE_KEYS), &seen)) != NO_FIELD)
    {
        if (field == RANGE_MIN)
        {
            low = read_int(r, FLOOR_MIN, FLOOR_MAX);
        }
        else
        {
            high = read_int(r, FLOOR_MIN, FLOOR_MAX);
        }
    }
    need_keys(r, seen, COUNT_OF(RANGE_KEYS));
    if (high < low)
    {
        json_fail(r, WORDS_RANGE);
    }
    for (floor = low; floor <= high; floor++)
    {
        floor_set_add(set, floor);
    }
}

/*
 * Reads the boarding times of one elevator.
 * r: the reader. e: the elevator that receives them.
 */
static void read_boarding(JsonReader *r, ElevatorModel *e)
{
    unsigned seen = 0;
    int field;

    json_open(r, '{');
    while ((field = next_field(r, BOARDING_KEYS, COUNT_OF(BOARDING_KEYS), &seen)) != NO_FIELD)
    {
        switch (field)
        {
        case BOARDING_MEAN:
            e->boarding_mean_s = json_read_number(r, BOARDING_MEAN_MIN_S, BOARDING_MAX_S);
            break;
        case BOARDING_STD:
            e->boarding_std_s = json_read_number(r, BOARDING_MIN_S, BOARDING_MAX_S);
            break;
        default:
            e->boarding_min_s = json_read_number(r, BOARDING_MIN_S, BOARDING_MAX_S);
            break;
        }
    }
    need_keys(r, seen, COUNT_OF(BOARDING_KEYS));
}

/*
 * Reads one elevator of a config.
 * r: the reader. e: receives the elevator; it must be all zero.
 */
static void read_elevator(JsonReader *r, ElevatorModel *e)
{
    unsigned seen = 0;
    int field;

    json_open(r, '{');
    while ((field = next_field(r, ELEVATOR_KEYS, COUNT_OF(ELEVATOR_KEYS), &seen)) != NO_FIELD)
    {
        switch (field)
        {
        case EL_ID:
            read_id(r, e->id);
            break;
        case EL_FLOORS:
            read_floors(r, &e->floors);
            break;
        case EL_INITIAL:
            e->initial_floor = read_int(r, FLOOR_MIN, FLOOR_MAX);
            break;
        case EL_WEIGHT:
            e->max_weight_kg = json_read_number(r, WEIGHT_MIN_KG, WEIGHT_MAX_KG);
            break;
        case EL_PERSONS:
            e->max_persons = read_int(r, CAPACITY_MIN, CAPACITY_MAX);
            break;
        case EL_OPEN:
            e->door_open_s = json_read_number(r, DOOR_MIN_S, DOOR_MAX_S);
            break;
        case EL_CLOSE:
            e->door_close_s = json_read_number(r, DOOR_MIN_S, DOOR_MAX_S);
            break;
        case EL_SPEED:
            e->v_max = json_read_number(r, SPEED_MIN, SPEED_MAX);
            break;
        case EL_ACCEL:
            e->accel = json_read_number(r, ACCEL_MIN, ACCEL_MAX);
            break;
        default:
            read_boarding(r, e);
            break;
        }
    }
    need_keys(r, seen, COUNT_OF(ELEVATOR_KEYS));
}

/*
 * Reads the building's metadata. Only the lobby floor is kept; the rest is checked and dropped.
 * r: the reader. draft: the config that receives the lobby floor.
 */
static void read_metadata(JsonReader *r, SimConfig *draft)
{
    const char *text = NULL;
    size_t length;
    unsigned seen = 0;
    int field;

    json_open(r, '{');
    while ((field = next_field(r, METADATA_KEYS, COUNT_OF(METADATA_KEYS), &seen)) != NO_FIELD)
    {
        switch (field)
        {
        case METADATA_TYPE:
            length = json_read_string(r, &text);
            if (find_word(text, length, BUILDING_TYPES, COUNT_OF(BUILDING_TYPES)) == NO_FIELD)
            {
                json_fail(r, WORDS_BUILDING_TYPE);
            }
            break;
        case METADATA_LOBBY:
            draft->lobby = read_int(r, FLOOR_MIN, FLOOR_MAX);
            draft->has_lobby = true;
            break;
        case METADATA_OCCUPANTS:
            read_int(r, PERSONS_MIN, PERSONS_MAX);
            break;
        default:
            json_skip_string(r);                /* timezone and notes: any text, escapes too */
            break;
        }
    }
}

/*
 * Reads the building of a config.
 * r: the reader. draft: receives the building; it must be all zero.
 */
static void read_building(JsonReader *r, SimConfig *draft)
{
    unsigned seen = 0;
    int field;

    json_open(r, '{');
    while ((field = next_field(r, BUILDING_KEYS, COUNT_OF(BUILDING_KEYS), &seen)) != NO_FIELD)
    {
        switch (field)
        {
        case BUILDING_NAME:
            if (json_skip_string(r) == 0)       /* any text, escapes too; it is checked and dropped */
            {
                json_fail(r, WORDS_NO_NAME);
            }
            break;
        case BUILDING_FLOORS:
            read_floors(r, &draft->floors);
            break;
        case BUILDING_ELEVATORS:
            json_open(r, '[');
            while (json_next_item(r))
            {
                if (draft->elevator_count == LIMIT_ELEVATORS)   /* one more than the limit (rule V12) */
                {
                    json_fail(r, error_words(ALLOC_ERR_ELEVATOR_COUNT));
                }
                else
                {
                    read_elevator(r, &draft->elevators[draft->elevator_count]);
                    draft->elevator_count++;
                }
            }
            break;
        case BUILDING_ADDRESS:
            json_skip_string(r);
            break;
        default:
            read_metadata(r, draft);
            break;
        }
    }
    need_keys(r, seen, BUILDING_REQUIRED);
}

/* ------------------------------------------------------------------------- */
/* HELPERS: one handler for each message type                                */
/* ------------------------------------------------------------------------- */

/*
 * Every handler below has the same shape.
 * a: the allocator. r: a reader that stands at the message's body. reply: receives the reply.
 * Returns NULL when the reply was written, or the plain words of the error; then nothing has changed.
 */

/* Handles `config`: reads the building into the draft, and the allocator takes it only when all of it is good. */
static const char *on_config(Allocator *a, JsonReader *r, Reply *reply)
{
    unsigned seen = 0;
    int field;

    memset(&a->draft, 0, sizeof(a->draft));
    json_open(r, '{');
    while ((field = next_field(r, CONFIG_KEYS, COUNT_OF(CONFIG_KEYS), &seen)) != NO_FIELD)
    {
        if (field == CONFIG_SEED)
        {
            json_read_whole(r, SEED_MIN, SEED_MAX);     /* checked; the allocator draws nothing at random */
        }
        else
        {
            read_building(r, &a->draft);
        }
    }
    need_keys(r, seen, COUNT_OF(CONFIG_KEYS));
    if (r->error != NULL)
    {
        return r->error;
    }
    return answer(reply, alloc_set_config(a, &a->draft), ACK_TEXT);
}

/* Handles `method`: chooses the method by its name. */
static const char *on_method(Allocator *a, JsonReader *r, Reply *reply)
{
    const char *name = NULL;
    size_t length = 0;
    unsigned seen = 0;
    int method;

    json_open(r, '{');
    while (next_field(r, METHOD_KEYS, COUNT_OF(METHOD_KEYS), &seen) != NO_FIELD)
    {
        length = json_read_string(r, &name);
    }
    need_keys(r, seen, COUNT_OF(METHOD_KEYS));
    if (r->error != NULL)
    {
        return r->error;
    }
    method = find_word(name, length, METHOD_NAMES, COUNT_OF(METHOD_NAMES));     /* NO_FIELD is no method */
    return answer(reply, alloc_set_method(a, (AllocMethod)method), ACK_TEXT);
}

/* Handles `service`: takes an elevator out of service or puts it back. */
static const char *on_service(Allocator *a, JsonReader *r, Reply *reply)
{
    char id[LIMIT_ID_BYTES + 1] = "";
    double time_s = 0.0;
    bool in_service = true;
    unsigned seen = 0;
    int field;

    json_open(r, '{');
    while ((field = next_field(r, SERVICE_KEYS, COUNT_OF(SERVICE_KEYS), &seen)) != NO_FIELD)
    {
        switch (field)
        {
        case SERVICE_ELEVATOR:
            read_id(r, id);
            break;
        case SERVICE_TIME:
            time_s = json_read_number(r, TIME_MIN_S, TIME_MAX_S);
            break;
        default:
            in_service = json_read_bool(r);
            break;
        }
    }
    need_keys(r, seen, COUNT_OF(SERVICE_KEYS));
    if (r->error != NULL)
    {
        return r->error;
    }
    return answer(reply, alloc_on_service(a, alloc_find_elevator(a, id), time_s, in_service), ACK_TEXT);
}

/* Handles `park` (ours, D61): where an elevator that just went idle should wait, or null to stay. */
static const char *on_park(Allocator *a, JsonReader *r, Reply *reply)
{
    char id[LIMIT_ID_BYTES + 1] = "";
    double time_s = 0.0;
    unsigned seen = 0;
    int floor = NO_PARK;
    int field;
    int code;

    json_open(r, '{');
    while ((field = next_field(r, PARK_KEYS, COUNT_OF(PARK_KEYS), &seen)) != NO_FIELD)
    {
        if (field == PARK_ELEVATOR)
        {
            read_id(r, id);
        }
        else
        {
            time_s = json_read_number(r, TIME_MIN_S, TIME_MAX_S);
        }
    }
    need_keys(r, seen, COUNT_OF(PARK_KEYS));
    if (r->error != NULL)
    {
        return r->error;
    }
    if (!has_room(reply, strlen(id) + PARK_REPLY_EXTRA_BYTES))
    {
        return WORDS_REPLY_TOO_LONG;
    }
    code = alloc_on_park(a, alloc_find_elevator(a, id), time_s, &floor);
    if (code != ALLOC_OK)
    {
        return error_words(code);
    }
    put_text(reply, "{\"type\":\"park\",\"body\":{\"elevator_id\":\"");
    put_text(reply, id);
    if (floor == NO_PARK)
    {
        put_text(reply, "\",\"floor\":null}}");
    }
    else
    {
        put_whole(reply, "\",\"floor\":", floor);
        put_text(reply, "}}");
    }
    return NULL;
}

/* Handles `state`: one state report of one elevator. */
static const char *on_state(Allocator *a, JsonReader *r, Reply *reply)
{
    char id[LIMIT_ID_BYTES + 1] = "";
    StateReport report;
    unsigned seen = 0;
    int field;
    int stop;

    memset(&report, 0, sizeof(report));
    json_open(r, '{');
    while ((field = next_field(r, STATE_KEYS, COUNT_OF(STATE_KEYS), &seen)) != NO_FIELD)
    {
        switch (field)
        {
        case STATE_ELEVATOR:
            read_id(r, id);
            break;
        case STATE_TIME:
            report.time_s = json_read_number(r, TIME_MIN_S, TIME_MAX_S);
            break;
        case STATE_FLOOR:
            report.floor = read_int(r, FLOOR_MIN, FLOOR_MAX);
            break;
        case STATE_QUEUE:
            json_open(r, '[');
            while (json_next_item(r))
            {
                stop = read_int(r, FLOOR_MIN, FLOOR_MAX);
                if (report.queue_length == 0)
                {
                    report.queue_head = stop;
                }
                report.queue_length++;
            }
            break;
        case STATE_PERSONS:
            report.persons = read_int(r, PERSONS_MIN, PERSONS_MAX);
            report.has_persons = true;
            break;
        default:
            report.load_kg = json_read_number(r, LOAD_MIN_KG, LOAD_MAX_KG);
            report.has_load = true;
            break;
        }
    }
    need_keys(r, seen, STATE_REQUIRED);
    if (r->error != NULL)
    {
        return r->error;
    }
    report.elevator = alloc_find_elevator(a, id);
    return answer(reply, alloc_on_state(a, &report), ACK_TEXT);
}

/* Handles `request`: asks the allocator for an elevator and names it in a `response`. */
static const char *on_request(Allocator *a, JsonReader *r, Reply *reply)
{
    Request rq;
    unsigned seen = 0;
    int field;
    int chosen = 0;
    int code;

    memset(&rq, 0, sizeof(rq));
    json_open(r, '{');
    while ((field = next_field(r, REQUEST_KEYS, COUNT_OF(REQUEST_KEYS), &seen)) != NO_FIELD)
    {
        switch (field)
        {
        case REQUEST_ID:
            read_id(r, rq.request_id);
            break;
        case REQUEST_TIME:
            rq.time_s = json_read_number(r, TIME_MIN_S, TIME_MAX_S);
            break;
        case REQUEST_SRC:
            rq.src = read_int(r, FLOOR_MIN, FLOOR_MAX);
            break;
        default:
            rq.dst = read_int(r, FLOOR_MIN, FLOOR_MAX);
            break;
        }
    }
    need_keys(r, seen, COUNT_OF(REQUEST_KEYS));
    if (r->error != NULL)
    {
        return r->error;
    }
    if (!has_room(reply, strlen(RESPONSE_HEAD RESPONSE_MIDDLE RESPONSE_TAIL) + strlen(rq.request_id)
                             + longest_elevator_id(a)))
    {
        return WORDS_REPLY_TOO_LONG;        /* the elevator is not known yet: the longest id must fit */
    }
    code = alloc_on_request(a, &rq, &chosen);
    if (code != ALLOC_OK)
    {
        return error_words(code);
    }
    put_text(reply, RESPONSE_HEAD);
    put_text(reply, rq.request_id);
    put_text(reply, RESPONSE_MIDDLE);
    put_text(reply, a->config.elevators[chosen].id);
    put_text(reply, RESPONSE_TAIL);
    return NULL;
}

/* Handles `info`: the core's version, limits, counters and memory size. Works before a config too. */
static const char *on_info(Allocator *a, JsonReader *r, Reply *reply)
{
    AllocInfo info;
    unsigned seen = 0;

    json_open(r, '{');
    next_field(r, NULL, 0, &seen);                      /* the body is empty: any key is a problem */
    if (r->error != NULL)
    {
        return r->error;
    }
    alloc_info(a, &info);
    put_whole(reply, "{\"type\":\"info\",\"body\":{\"core\":", info.core);
    put_text(reply, ",\"build\":\"" ALLOC_BUILD_NAME "\",\"method\":\"");
    put_text(reply, METHOD_NAMES[info.method]);
    put_whole(reply, "\",\"limits\":{\"elevators\":", LIMIT_ELEVATORS);
    put_whole(reply, ",\"floors\":", LIMIT_FLOORS);
    put_whole(reply, ",\"open_trips\":", LIMIT_OPEN_TRIPS);
    put_whole(reply, ",\"line_bytes\":", LIMIT_LINE_BYTES);
    put_whole(reply, ",\"reply_bytes\":", LIMIT_REPLY_BYTES);
    put_whole(reply, ",\"id_bytes\":", LIMIT_ID_BYTES);
    put_whole(reply, ",\"predict_page\":", LIMIT_PREDICT_PAGE);
    put_whole(reply, ",\"explain_page\":", LIMIT_EXPLAIN_PAGE);
    put_counters(reply, "},\"counters\":", &info.counters);
    put_whole(reply, ",\"memory\":{\"allocator_bytes\":", info.allocator_bytes);
    put_text(reply, ",\"free_heap\":null,\"min_free_stack\":null}");            /* the firmware fills these in M4 */
    put_text(reply, ",\"timing\":{\"last_request_us\":null,\"worst_request_us\":null}}}");
    return NULL;
}

/*
 * Handles `predict`: one page of the forecast, from the open trip `from` (BUILD_SPEC 8.3). A page holds at
 * most LIMIT_PREDICT_PAGE trips in the model's order; `next` is where the next page starts, null on the
 * last; `elevators` comes only on the first page; a time that will not happen is null; the counters come
 * on every page. A page that does not fit the reply puts the counters back (protocol.h).
 */
static const char *on_predict(Allocator *a, JsonReader *r, Reply *reply)
{
    AllocCounters counters = a->counters;
    unsigned seen = 0;
    int from = 0;
    int count;
    int end;
    int k;
    int e;

    json_open(r, '{');
    while (next_field(r, FROM_KEYS, COUNT_OF(FROM_KEYS), &seen) != NO_FIELD)
    {
        from = read_int(r, 0, LIMIT_OPEN_TRIPS);
    }
    need_keys(r, seen, COUNT_OF(FROM_KEYS));
    if (r->error != NULL)
    {
        return r->error;
    }
    count = alloc_predict(a, &prediction, from, LIMIT_PREDICT_PAGE);
    if (count < 0)
    {
        return error_words(count);
    }
    end = from + prediction.rows;
    put_number(reply, "{\"type\":\"prediction\",\"body\":{\"time_s\":", a->time_s);
    put_text(reply, ",\"trips\":[");
    for (k = 0; k < prediction.rows; k++)
    {
        const PredictedTrip *row = &prediction.trips[k];
        const TripRecord *item = &a->trips[row->trip];

        put_whole(reply, k == 0 ? "{\"number\":" : ",{\"number\":", (long)item->number);
        put_text(reply, ",\"elevator_id\":\"");
        put_text(reply, a->config.elevators[item->elevator].id);
        put_text(reply, row->riding ? "\",\"riding\":true" : "\",\"riding\":false");
        put_time(reply, ",\"pickup_s\":", row->has_pickup, row->pickup_s);
        put_time(reply, ",\"dropoff_s\":", row->has_dropoff, row->dropoff_s);
        put_text(reply, "}");
    }
    if (end < count)
    {
        put_whole(reply, "],\"next\":", end);
    }
    else
    {
        put_text(reply, "],\"next\":null");
    }
    for (e = 0; from == 0 && e < a->config.elevator_count; e++)
    {
        put_text(reply, e == 0 ? ",\"elevators\":[{\"elevator_id\":\"" : ",{\"elevator_id\":\"");
        put_text(reply, a->config.elevators[e].id);
        put_text(reply, "\",\"status\":\"");
        put_text(reply, STATUS_WORDS[a->tracked[e].status]);
        put_time(reply, "\",\"next_open_s\":", prediction.opens[e], prediction.open_s[e]);
        if (prediction.opens[e])
        {
            put_whole(reply, ",\"next_open_floor\":", prediction.open_floor[e]);
        }
        else
        {
            put_text(reply, ",\"next_open_floor\":null");
        }
        put_text(reply, e + 1 == a->config.elevator_count ? "}]" : "}");
    }
    put_counters(reply, ",\"counters\":", &a->counters);
    put_text(reply, "}}");
    if (!has_room(reply, 0))
    {
        a->counters = counters;         /* the reply will be the short error line: nothing may change */
    }
    return NULL;
}

/*
 * Handles `explain`: one page of the numbers kept when the last request was answered, from the candidate
 * `from` (BUILD_SPEC 8.3, D49). A page holds at most LIMIT_EXPLAIN_PAGE candidates in config order; `next`
 * is where the next page starts, null on the last. A number the method did not measure, or a time that
 * will not happen, is null. `from` at or beyond the last candidate is an error. Nothing changes.
 */
static const char *on_explain(Allocator *a, JsonReader *r, Reply *reply)
{
    const Explanation *explanation = &a->explanation;
    int page[LIMIT_EXPLAIN_PAGE];
    unsigned seen = 0;
    int from = 0;
    int rows = 0;
    int count;
    int k;

    json_open(r, '{');
    while (next_field(r, FROM_KEYS, COUNT_OF(FROM_KEYS), &seen) != NO_FIELD)
    {
        from = read_int(r, 0, LIMIT_ELEVATORS);
    }
    need_keys(r, seen, COUNT_OF(FROM_KEYS));
    if (r->error != NULL)
    {
        return r->error;
    }
    count = alloc_explain(a, page, &rows, from, LIMIT_EXPLAIN_PAGE);
    if (count < 0)
    {
        return error_words(count);
    }
    if (from >= count)
    {
        return WORDS_FROM_BEYOND;
    }
    put_whole(reply, "{\"type\":\"explanation\",\"body\":{\"number\":", explanation->number);
    put_text(reply, ",\"method\":\"");
    put_text(reply, METHOD_NAMES[explanation->method]);
    put_text(reply, "\",\"chosen\":\"");
    put_text(reply, a->config.elevators[explanation->chosen].id);
    put_text(reply, "\",\"candidates\":[");
    for (k = 0; k < rows; k++)
    {
        const Candidate *c = &explanation->candidates[page[k]];

        put_text(reply, k == 0 ? "{\"elevator_id\":\"" : ",{\"elevator_id\":\"");
        put_text(reply, a->config.elevators[page[k]].id);
        put_text(reply, c->has_room ? "\",\"has_room\":true" : "\",\"has_room\":false");
        put_time(reply, ",\"cost_s\":", c->has_cost, c->cost_s);
        put_time(reply, ",\"own_s\":", c->has_cost, c->own_s);
        put_time(reply, ",\"added_s\":", c->has_cost, c->added_s);
        put_time(reply, ",\"pickup_s\":", c->has_pickup, c->pickup_s);
        put_time(reply, ",\"arrival_s\":", c->has_arrival, c->arrival_s);
        if (c->has_new_left)
        {
            put_whole(reply, ",\"new_left\":", c->new_left);
        }
        else
        {
            put_text(reply, ",\"new_left\":null");
        }
        put_text(reply, "}");
    }
    if (from + rows < count)
    {
        put_whole(reply, "],\"next\":", from + rows);
    }
    else
    {
        put_text(reply, "],\"next\":null");
    }
    put_text(reply, "}}");
    return NULL;
}

/* The message types, and the handler of each in the same order. */
typedef const char *(*Handler)(Allocator *a, JsonReader *r, Reply *reply);
static const char *const MESSAGE_TYPES[] = {"config", "method",  "service", "state",
                                            "request", "info",   "predict", "explain", "park"};
static const Handler HANDLERS[] = {on_config,  on_method, on_service, on_state,
                                   on_request, on_info,   on_predict, on_explain, on_park};

/* ------------------------------------------------------------------------- */
/* PUBLIC                                                                    */
/* ------------------------------------------------------------------------- */

/* Handles one message line and writes exactly one reply line (details in protocol.h). */
size_t protocol_handle_line(Allocator *a, const char *line, size_t line_len, char *out, size_t out_cap)
{
    const char *type = "";
    const char *words;
    size_t type_length = 0;
    unsigned seen = 0;
    int field;
    JsonReader r;
    JsonReader body;        /* a second reader that stays at the start of the body until the type is known */
    Reply reply;

    reply.out = out;
    reply.cap = out_cap;
    reply.length = 0;
    reply.cut = false;
    if (!has_room(&reply, strlen(ACK_TEXT)))            /* the shortest reply there is: nothing is handled */
    {
        return error_reply(&reply, WORDS_REPLY_TOO_LONG);
    }
    if (line_len >= LIMIT_LINE_BYTES)                   /* the limit counts the newline too (rule V8) */
    {
        return error_reply(&reply, WORDS_LINE_TOO_LONG);
    }
    json_start(&r, line, line_len);
    body = r;
    json_open(&r, '{');
    while ((field = next_field(&r, ENVELOPE_KEYS, COUNT_OF(ENVELOPE_KEYS), &seen)) != NO_FIELD)
    {
        if (field == ENVELOPE_TYPE)
        {
            type_length = json_read_string(&r, &type);
        }
        else
        {
            body = r;
            json_skip_object(&r);                       /* the handler reads these bytes again, with every check */
        }
    }
    need_keys(&r, seen, COUNT_OF(ENVELOPE_KEYS));
    json_finish(&r);
    if (r.error != NULL)
    {
        return error_reply(&reply, r.error);
    }
    field = find_word(type, type_length, MESSAGE_TYPES, COUNT_OF(MESSAGE_TYPES));
    if (field == NO_FIELD)
    {
        return error_reply(&reply, WORDS_UNKNOWN_TYPE);
    }
    words = HANDLERS[field](a, &body, &reply);
    if (words != NULL)
    {
        return error_reply(&reply, words);
    }
    return end_reply(&reply);
}
