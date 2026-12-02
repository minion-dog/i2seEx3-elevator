/*
 * Arduino.h (fake): the few parts of the ESP32 Arduino core that allocator/esp32/src/main.cpp uses, so
 * that the firmware wrapper can be built and run on a PC (tests/test_board_firmware.py).
 *
 * Names and signatures follow arduino-esp32 2.0.x, the core of platform espressif32@6.9.0 that
 * allocator/esp32/platformio.ini pins. Only what the wrapper calls is here, so that a call the fakes do
 * not know fails the host build. The behaviour lives in board_driver.cpp, which also records every use
 * that the real board would not allow. There is nothing to run here.
 */

#ifndef FAKE_ARDUINO_H
#define FAKE_ARDUINO_H

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef void *TaskHandle_t;             /* FreeRTOS: a task; NULL means the calling task */
typedef unsigned int UBaseType_t;       /* FreeRTOS: an unsigned number as wide as the CPU's word */

unsigned long millis();                 /* milliseconds since power-up */
unsigned long micros();                 /* microseconds since power-up */
void delay(uint32_t ms);                /* waits ms milliseconds; other tasks run meanwhile */
UBaseType_t uxTaskGetStackHighWaterMark(TaskHandle_t task);    /* the least free stack ever, bytes (ESP-IDF) */

/* The serial port behind the USB cable (UART0). */
class HardwareSerial
{
public:
    size_t setRxBufferSize(size_t new_size);            /* the driver's receive buffer, bytes; before begin() */
    void begin(unsigned long baud);                     /* opens the port at baud bits per second */
    void setDebugOutput(bool on);                       /* false: the core's own log lines stay off this port */
    int available();                                    /* bytes waiting to be read */
    int read();                                         /* the next byte, 0 to 255, or -1 when none waits */
    size_t write(const uint8_t *buffer, size_t size);   /* sends bytes; returns how many were taken */
};

/* The chip's own numbers. */
class EspClass
{
public:
    const char *getChipModel();         /* the chip's name, for example "ESP32-S3" */
    uint32_t getFreeHeap();             /* free heap now, bytes */
};

extern HardwareSerial Serial;
extern EspClass ESP;

#endif /* FAKE_ARDUINO_H */
