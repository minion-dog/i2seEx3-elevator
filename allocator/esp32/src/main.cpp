/*
 * main.cpp: the firmware of the board, first version.
 *
 * It puts the allocator's C core (../../core) on an ESP32 and speaks the same lines as the PC stand-in
 * over the USB serial port: one JSON line in, one JSON line out. This first version exists so that
 * GitHub's CI links the core for three chip families and checks the memory budget early (decision D18).
 * The Wi-Fi server is only set up here, not served yet: that comes with milestone M4, and it is named
 * now so that the build already carries the Wi-Fi code and the memory numbers are honest.
 *
 * How it is built: by the workflow .github/workflows/firmware.yml (PlatformIO). Nothing is compiled
 * on a PC. "Flash Board.bat" (milestone M4) writes the ready image to the board.
 */

#include <Arduino.h>
#include <WiFi.h>

extern "C" {
#include "alloc.h"
#include "line_reader.h"
#include "protocol.h"
}

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

static const unsigned long SERIAL_BAUD = 115200;   /* bits per second on the USB serial port */
static const size_t SERIAL_RX_BYTES = 4096;        /* the driver's receive buffer: holds a burst while a reply is computed */
static const uint16_t TCP_PORT = 3333;             /* the port of the Wi-Fi server (milestone M4) */

/* Everything large is static: the loop task's stack is only 8 KB, and there is no heap use (D18). */
static Allocator g_allocator;
static LineReader g_reader;
static char g_reply[LIMIT_REPLY_BYTES];
static WiFiServer g_server(TCP_PORT);

/* ------------------------------------------------------------------------- */
/* PUBLIC: the two functions the Arduino framework calls                     */
/* ------------------------------------------------------------------------- */

/*
 * Runs once after power-up: opens the serial port and makes the allocator and the line reader valid.
 */
void setup()
{
    Serial.setRxBufferSize(SERIAL_RX_BYTES);
    Serial.begin(SERIAL_BAUD);
    WiFi.mode(WIFI_STA);
    alloc_init(&g_allocator);
    line_reader_init(&g_reader);
}

/*
 * Runs again and again: takes the bytes that arrived, and answers every whole line with one line.
 */
void loop()
{
    while (Serial.available() > 0)
    {
        char byte = (char)Serial.read();
        if (line_reader_push(&g_reader, byte) == LINE_NONE)
        {
            continue;
        }
        size_t length = protocol_handle_line(&g_allocator, g_reader.buffer, g_reader.length, g_reply, sizeof(g_reply));
        Serial.write((const uint8_t *)g_reply, length);
    }
    (void)g_server;
}
