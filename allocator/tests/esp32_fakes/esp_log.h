/*
 * esp_log.h (fake): ESP-IDF's log switch, as allocator/esp32/src/main.cpp uses it
 * (tests/test_board_firmware.py). The real one decides which of the chip's own log lines reach the
 * serial port. board_driver.cpp records the level that was set. There is nothing to run here.
 */

#ifndef FAKE_ESP_LOG_H
#define FAKE_ESP_LOG_H

/* The log levels of ESP-IDF, quietest first. */
typedef enum
{
    ESP_LOG_NONE = 0,
    ESP_LOG_ERROR = 1,
    ESP_LOG_WARN = 2,
    ESP_LOG_INFO = 3,
    ESP_LOG_DEBUG = 4,
    ESP_LOG_VERBOSE = 5
} esp_log_level_t;

void esp_log_level_set(const char *tag, esp_log_level_t level);    /* tag "*": every part of the chip's software */

#endif /* FAKE_ESP_LOG_H */
