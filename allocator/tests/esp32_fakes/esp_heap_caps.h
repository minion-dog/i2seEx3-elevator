/*
 * esp_heap_caps.h (fake): ESP-IDF's heap call, as allocator/esp32/src/main.cpp uses it once, at power-up,
 * for the Allocator (D78; tests/test_board_firmware.py). board_driver.cpp gives the block and checks that
 * it is asked for once only. There is nothing to run here.
 */

#ifndef FAKE_ESP_HEAP_CAPS_H
#define FAKE_ESP_HEAP_CAPS_H

#include <cstddef>
#include <cstdint>

#define MALLOC_CAP_8BIT (1u << 2)                  /* memory that bytes can be read from one at a time */

void *heap_caps_malloc(size_t size, uint32_t caps);  /* a block of size bytes with those abilities, or NULL */

#endif /* FAKE_ESP_HEAP_CAPS_H */
