/*
 * main.cpp: the firmware of the board: the allocator's C core on an ESP32 (decisions D9, D15, D18, D28).
 *
 * It speaks the same lines as the PC stand-in (allocator/host/standin.c) over every channel the board has:
 * the USB serial port at 921600 baud (D77); on an ESP32-S3 or ESP32-C3 also the chip's own USB port, the only
 * port of many small boards (built with ARDUINO_USB_MODE=1, see platformio.ini); on a classic ESP32 also
 * Bluetooth (the serial port profile, named BT_NAME: the PC pairs it and gets a COM port, D77); and a TCP server on port
 * 3333 once Wi-Fi is joined (one client at a time: a new client replaces the old one; Nagle's rule and the
 * radio's modem sleep off, D9). Every byte goes through the core's line reader, every whole line goes to
 * protocol_handle_line(), and exactly one reply line goes back on the channel the line came from. Two
 * messages never reach the core; both are read with the core's strict JSON reader:
 *     wifi   {"name":..,"password":..} stores the details in the board's storage (namespace "ex3"), leaves
 *            the old network and joins, waiting at most 15 s; {} only reports. Over a USB cable only. The
 *            password is never sent back and never printed.
 *     board  {} gives the chip, the free heap, the least free stack and the lines handled. The time per
 *            answer is measured on the PC (board-check), which sees what the simulator sees.
 * Memory (D18, D78): the ONE line buffer and the ONE reply buffer are static and serve every channel; the
 * Allocator (52 KB) is taken from the heap once, at power-up, and never given back, because the static
 * memory of a classic ESP32 cannot hold it next to Wi-Fi and Bluetooth. The protocol is lock-step, so the channel that began a line owns the line buffer until its
 * newline; the other channels' bytes wait in their driver's buffer meanwhile. A line its channel leaves
 * unfinished is dropped, unanswered: at once when its TCP client leaves or is replaced, and after
 * LINE_PAUSE_MS of quiet otherwise (a PC that died in a line, noise at plug-in, a half-open TCP socket), so
 * it never blocks the other channels. On the Arduino core every channel is a Stream, so one channel is one
 * Stream pointer. Nothing but reply lines is written to a cable: the PC reads it as protocol lines.
 *
 * How it is built: by the workflow .github/workflows/firmware.yml (PlatformIO, one image per chip family).
 * Nothing is compiled on a PC; "Flash Board.bat" writes the ready image to the board.
 * On a PC it runs on a fake board: python -m pytest tests/test_board_firmware.py
 */

#include <Arduino.h>
#include <Preferences.h>
#include <WiFi.h>
#include <esp_heap_caps.h>
#include <esp_log.h>

#include "alloc.h"
#include "json_reader.h"
#include "line_reader.h"
#include "protocol.h"

/* Bluetooth's serial port profile exists only on the classic ESP32 (not on the S3 or the C3) */
#if defined(CONFIG_BT_ENABLED) && defined(CONFIG_BLUEDROID_ENABLED) && defined(CONFIG_BT_SPP_ENABLED)
#include <BluetoothSerial.h>
#define EX3_BLUETOOTH 1
#endif

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

static const unsigned long SERIAL_BAUD = 921600;   /* bits per second on the USB serial port: 8 times 115200 (D77) */
static const size_t SERIAL_RX_BYTES = 4096;        /* each cable's receive buffer: a burst while another is served */
static const uint16_t TCP_PORT = 3333;             /* the Wi-Fi server's port (D9) */
static const unsigned long WIFI_WAIT_MS = 15000;   /* a `wifi` message stops waiting for the network after this, ms */
static const int WIFI_LEAVE_CHECKS = 100;          /* a `wifi` message checks at most this often that the board left */
static const uint32_t WIFI_CHECK_MS = 10;          /* ms between two of those checks: 1 s in all */
static const unsigned long LINE_PAUSE_MS = 2000;   /* a channel quiet this long in a line loses it, ms (16 KB: 0.2 s) */
static const size_t WIFI_NAME_BYTES = 32;          /* the longest Wi-Fi name (SSID) there is */
static const size_t WIFI_PASSWORD_BYTES = 64;      /* the longest Wi-Fi password (WPA2: 63 letters or 64 hex digits) */
static const char STORE[] = "ex3";                 /* the namespace in the board's storage */
static const size_t PAIR_SIZE = 2;                 /* the objects this file reads hold at most two keys */
static const unsigned BOTH_KEYS = 3u;              /* read_pair(): bit 1 the first key came, bit 2 the second */
static const char *const ENVELOPE_KEYS[] = {"type", "body"};       /* every message (PLAN I1) */
static const char *const WIFI_KEYS[] = {"name", "password"};       /* a `wifi` body, and the keys in the storage */

/* The replies this file writes itself; every one is far shorter than LIMIT_REPLY_BYTES. */
#define ERROR_FORMAT "{\"type\":\"error\",\"body\":{\"message\":\"%s\"}}\n"
#define WIFI_OFF_FORMAT "{\"type\":\"wifi\",\"body\":{\"connected\":false,\"ip\":null,\"port\":%u}}\n"
#define WIFI_ON_FORMAT "{\"type\":\"wifi\",\"body\":{\"connected\":true,\"ip\":\"%u.%u.%u.%u\",\"port\":%u}}\n"
#define BOARD_FORMAT "{\"type\":\"board\",\"body\":{\"chip\":\"%s\",\"free_heap\":%lu,\"min_free_stack\":%lu," \
                     "\"lines\":%lu}}\n"
static const char WORDS_CABLE_ONLY[] = "wifi works over a USB cable only";       /* D15 */
static const char WORDS_NO_MEMORY[] = "the board had no memory for the allocator at power-up";   /* D78 */
static const char WORDS_BODY[] = "wifi takes a name of 1 to 32 bytes and a password of at most 64; board takes {}";

/* One value of an object that read_pair() read: a string's bytes, or a reader at an object. */
struct Value
{
    JsonReader at;                                 /* a reader that stands at the value */
    const char *text;                              /* a string's bytes inside the line; not zero-ended; NULL if none */
    size_t length;                                 /* how many */
};

/* Everything is static but the Allocator, taken once in setup() (D18, D78): the loop task's stack is 8 KB. */
static Allocator *g_allocator = NULL;              /* everything the allocator knows; NULL if there was no room */
static LineReader g_reader;                        /* the one line buffer of every channel */
static char g_reply[LIMIT_REPLY_BYTES];            /* the one reply buffer of every channel (D45) */
static WiFiServer g_server(TCP_PORT);              /* true once it listens */
static WiFiClient g_client;                        /* the one TCP client */
#ifdef EX3_BLUETOOTH
static const char BT_NAME[] = "Ex3-Elevator";      /* the name the PC sees when it looks for Bluetooth devices */
static BluetoothSerial g_bluetooth;                /* the Bluetooth channel: a Stream like the cables */
#endif
static Stream *g_owner = NULL;                     /* the channel whose line is in g_reader while it is busy */
static unsigned long g_heard_ms = 0;               /* when the last byte of g_owner was read, ms since power-up */
static unsigned long g_lines = 0;                  /* whole lines handled, every channel */

/* ------------------------------------------------------------------------- */
/* HELPERS                                                                   */
/* ------------------------------------------------------------------------- */

/* Returns whether bytes of the line are exactly a word. text, length: the bytes. word: zero-ended. */
static bool same(const char *text, size_t length, const char *word)
{
    return length == strlen(word) && memcmp(text, word, length) == 0;
}

/* Returns whether g_reader holds part of a line, or skips the rest of a long one: its channel owns it. */
static bool reader_busy()
{
    return g_reader.skipping || (!g_reader.given && g_reader.length > 0);
}

/* Returns whether a channel is a USB cable: Wi-Fi details travel over a cable only (D15). */
static bool is_cable(Stream *channel)
{
    return channel != &g_client
#ifdef EX3_BLUETOOTH
           && channel != &g_bluetooth
#endif
        ;
}

/* Writes an `error` reply. words: plain words with no quote or backslash. Returns its length in bytes. */
static size_t error_reply(const char *words)
{
    return (size_t)snprintf(g_reply, sizeof(g_reply), ERROR_FORMAT, words);
}

/*
 * Reads an object whose keys can only be the two names, each at most once (rule V3). A string value is
 * read strictly, as an id is (rule V7: no escape); an object value is stepped over and read later, and its
 * text stays NULL. r: the reader, at the object. names: the two keys. values: receives the value of each
 * key that came. Returns the bits of the keys that came; any other key, or a value of another kind, is a
 * problem in r.
 */
static unsigned read_pair(JsonReader *r, const char *const names[], Value values[])
{
    const char *key = "";
    size_t key_length = 0;
    unsigned seen = 0;

    json_open(r, '{');
    while (json_next_key(r, &key, &key_length))
    {
        int k = same(key, key_length, names[1]) ? 1 : 0;
        if (!same(key, key_length, names[k]) || (seen & (1u << k)) != 0)
        {
            json_fail(r, JSON_ERR_SYNTAX);
        }
        seen |= 1u << k;
        values[k].at = *r;
        if (json_peek(r) == '{')
        {
            json_skip_object(r);
            continue;
        }
        values[k].length = json_read_string(r, &values[k].text);
    }
    return seen;
}

/*
 * Answers `wifi` (D15): a name and a password are stored in the board's storage and joined, waiting at
 * most WIFI_WAIT_MS, because the PC that sent them over the cable waits for the reply; {} only reports.
 * The old network is left first: the library hears of it a little later (from its event task), and until
 * then status() still says connected, so the reply would give the old network's address.
 * body: a reader at the message's body. Returns the reply's length in bytes.
 */
static size_t on_wifi(JsonReader *body)
{
    Value values[PAIR_SIZE] = {};
    unsigned seen = read_pair(body, WIFI_KEYS, values);
    Preferences store;                              /* closed by its destructor */

    /* An object as the name has length 0; as the password it has no text, and no closing quote to end it. */
    if (body->error != NULL || (seen != 0 && (seen != BOTH_KEYS || values[0].length == 0 || values[1].text == NULL
                                              || values[0].length > WIFI_NAME_BYTES
                                              || values[1].length > WIFI_PASSWORD_BYTES)))
    {
        return error_reply(WORDS_BODY);
    }
    if (seen == BOTH_KEYS)
    {
        /* The line was read to its end: the closing quote of each value becomes its zero byte. */
        g_reader.buffer[values[0].text - g_reader.buffer + values[0].length] = '\0';
        g_reader.buffer[values[1].text - g_reader.buffer + values[1].length] = '\0';
        store.begin(STORE, false);
        store.putString(WIFI_KEYS[0], values[0].text);
        store.putString(WIFI_KEYS[1], values[1].text);
        WiFi.disconnect();
        for (int check = 0; check < WIFI_LEAVE_CHECKS && WiFi.status() == WL_CONNECTED; check++)
        {
            delay(WIFI_CHECK_MS);
        }
        WiFi.begin(values[0].text, values[1].text);
        WiFi.waitForConnectResult(WIFI_WAIT_MS);    /* returns early when the network refuses */
    }
    if (WiFi.status() != WL_CONNECTED)
    {
        return (size_t)snprintf(g_reply, sizeof(g_reply), WIFI_OFF_FORMAT, (unsigned)TCP_PORT);
    }
    IPAddress ip = WiFi.localIP();
    return (size_t)snprintf(g_reply, sizeof(g_reply), WIFI_ON_FORMAT, (unsigned)ip[0], (unsigned)ip[1],
                            (unsigned)ip[2], (unsigned)ip[3], (unsigned)TCP_PORT);
}

/*
 * Answers the whole line in g_reader and counts it: `wifi` and `board` here, everything else in the core.
 * channel: where it came from. event: LINE_READY, or LINE_TOO_LONG (the core answers that one, rule V8).
 * Returns the reply's length in bytes; the reply is in g_reply.
 */
static size_t answer(Stream *channel, LineEvent event)
{
    JsonReader r;
    Value values[PAIR_SIZE] = {};
    Value board[PAIR_SIZE] = {};

    g_lines++;
    json_start(&r, g_reader.buffer, g_reader.length);
    bool envelope = event == LINE_READY && read_pair(&r, ENVELOPE_KEYS, values) == BOTH_KEYS;
    json_finish(&r);                                /* anything but a type and a body, and nothing after: the core's */
    if (envelope && r.error == NULL && same(values[0].text, values[0].length, "wifi"))
    {
        return is_cable(channel) ? on_wifi(&values[1].at) : error_reply(WORDS_CABLE_ONLY);
    }
    if (envelope && r.error == NULL && same(values[0].text, values[0].length, "board"))
    {
        if (read_pair(&values[1].at, WIFI_KEYS, board) != 0 || values[1].at.error != NULL)
        {
            return error_reply(WORDS_BODY);             /* board takes no key at all */
        }
        return (size_t)snprintf(g_reply, sizeof(g_reply), BOARD_FORMAT, ESP.getChipModel(),
                                (unsigned long)ESP.getFreeHeap(),
                                (unsigned long)uxTaskGetStackHighWaterMark(NULL), g_lines);
    }
    if (g_allocator == NULL)
    {
        return error_reply(WORDS_NO_MEMORY);
    }
    return protocol_handle_line(g_allocator, g_reader.buffer, g_reader.length, g_reply, sizeof(g_reply));
}

/*
 * Moves one channel's waiting bytes into the line buffer and answers the first whole line on the same
 * channel, then gives the other channels their turn. While another channel is in a line, nothing is read.
 * channel: a cable or the TCP client.
 */
static void serve(Stream *channel)
{
    while ((!reader_busy() || g_owner == channel) && channel->available() > 0)
    {
        g_owner = channel;
        g_heard_ms = millis();
        LineEvent event = line_reader_push(&g_reader, (char)channel->read());
        if (event != LINE_NONE)
        {
            channel->write((const uint8_t *)g_reply, answer(channel, event));
            return;
        }
    }
}

/* ------------------------------------------------------------------------- */
/* PUBLIC: the two functions the Arduino framework calls                     */
/* ------------------------------------------------------------------------- */

/*
 * Runs once after power-up: opens the cables quietly, makes the allocator and the line reader valid, and
 * starts joining Wi-Fi with stored details without waiting, so the cables are answered meanwhile.
 * It writes nothing.
 */
void setup()
{
    Preferences store;                              /* closed by its destructor */
    char name[WIFI_NAME_BYTES + 1];
    char password[WIFI_PASSWORD_BYTES + 1];

    Serial.setRxBufferSize(SERIAL_RX_BYTES);
    Serial.begin(SERIAL_BAUD);
    Serial.setDebugOutput(false);
#if ARDUINO_USB_MODE && !ARDUINO_USB_CDC_ON_BOOT    /* then the chip's own USB port is USBSerial (HWCDC.h) */
    USBSerial.setRxBufferSize(SERIAL_RX_BYTES);
    USBSerial.begin();
#endif
    esp_log_level_set("*", ESP_LOG_NONE);
    /* the one allocation of the run, before Wi-Fi and Bluetooth take theirs (D78) */
    g_allocator = (Allocator *)heap_caps_malloc(sizeof(Allocator), MALLOC_CAP_8BIT);
    if (g_allocator != NULL)
    {
        alloc_init(g_allocator);
    }
    line_reader_init(&g_reader);
#ifdef EX3_BLUETOOTH
    g_bluetooth.begin(BT_NAME);
#endif
    WiFi.persistent(false);
#ifndef EX3_BLUETOOTH
    WiFi.setSleep(false);                           /* modem sleep holds each TCP line up to a beacon interval (D9) */
#endif                                              /* with Bluetooth on, the radio must share: modem sleep stays (D82) */
    if (store.begin(STORE, true) && store.getString(WIFI_KEYS[0], name, sizeof(name)) > 0
        && store.getString(WIFI_KEYS[1], password, sizeof(password)) > 0)
    {
        WiFi.begin(name, password);
    }
}

/*
 * Runs again and again: one turn for each cable; then the network: the server starts once Wi-Fi is joined,
 * a new client replaces the old one (one client at a time), and the client gets its turn. A line left
 * unfinished is dropped, unanswered: at once when its TCP client left or is replaced, else after
 * LINE_PAUSE_MS of quiet.
 */
void loop()
{
    serve(&Serial);
#if ARDUINO_USB_MODE && !ARDUINO_USB_CDC_ON_BOOT
    serve(&USBSerial);
#endif
#ifdef EX3_BLUETOOTH
    serve(&g_bluetooth);
#endif
    if (!g_server && WiFi.status() == WL_CONNECTED)
    {
        g_server.begin();
    }
    bool knock = g_server && g_server.hasClient();
    bool client_left = g_owner == &g_client && (knock || (!g_client.connected() && g_client.available() == 0));
    if (reader_busy() && (client_left || millis() - g_heard_ms > LINE_PAUSE_MS))
    {
        line_reader_init(&g_reader);
    }
    if (knock)
    {
        g_client.stop();
        g_client = g_server.available();
        g_client.setNoDelay(true);
    }
    serve(&g_client);
}
