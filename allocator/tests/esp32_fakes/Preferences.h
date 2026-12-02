/*
 * Preferences.h (fake): the board's own storage (NVS) as allocator/esp32/src/main.cpp uses it
 * (tests/test_board_firmware.py).
 *
 * Names and signatures follow arduino-esp32 2.0.x. The fake storage lives in board_driver.cpp and is
 * printed at the end of a run, so a test can see what the wrapper stored. A namespace opened read-only
 * that was never written does not exist, as on the real board. There is nothing to run here.
 */

#ifndef FAKE_PREFERENCES_H
#define FAKE_PREFERENCES_H

#include "Arduino.h"

#define NVS_NAMESPACE_BYTES 15          /* NVS: the longest namespace name, bytes */

/* One open namespace of the board's storage. */
class Preferences
{
public:
    Preferences();                                                  /* nothing open */
    ~Preferences();                                                 /* closes what is open */
    bool begin(const char *name, bool readOnly = false);           /* opens a namespace; false if it cannot */
    void end();                                                     /* closes it */
    size_t putString(const char *key, const char *value);          /* stores a text; returns its length, 0 on failure */
    size_t getString(const char *key, char *value, size_t maxLen); /* reads a text with its zero byte; returns
                                                                       that length, 0 when missing or too long */

private:
    char name_[NVS_NAMESPACE_BYTES + 1];                            /* the open namespace */
    bool started_;                                                  /* true while one is open */
    bool read_only_;                                                /* true when opened read-only */
};

#endif /* FAKE_PREFERENCES_H */
