/*
 * board_driver.cpp: a fake ESP32 board on the PC, and a main() that runs the firmware wrapper
 * (allocator/esp32/src/main.cpp) on it. tests/test_board_firmware.py builds it with the wrapper and the
 * C core, and runs it.
 *
 * Run: board_driver SCRIPT OUTPUT
 * SCRIPT is a list of records: one byte that says what happens, four bytes of length (little-endian),
 * then that many bytes:
 *     'W' "1" or "0"       the network of the next WiFi.begin() answers, or does not (none does, until told)
 *     'P' name \n password the board's storage already holds these Wi-Fi details (before 'B')
 *     'B'                  power-up: setup() runs
 *     'S' bytes            the bytes arrive on the serial port
 *     'U' bytes            the bytes arrive on the chip's own USB port (only when built with ARDUINO_USB_MODE=1)
 *     'C'                  a TCP client knocks on the server
 *     'T' bytes            the bytes arrive from the TCP client
 *     'D'                  the TCP client hangs up
 *     'Z' milliseconds     this much time passes on the board's clock
 * After each record but 'W' and 'P', loop() runs until a call of it changes nothing that waits.
 * The Wi-Fi station behaves as in arduino-esp32 2.0.x where it matters to the wrapper: modem sleep is on
 * until WiFi.setSleep(false); WiFi.begin() with other details, or WiFi.disconnect(), leaves the network at
 * once, but status() and localIP() go on saying connected, with the old address, for LEAVE_REPORT_MS (the
 * real library hears of it from its event task); each join gets the next address, starting at BOARD_IP.
 * OUTPUT gets records of the same shape, in the order things happened:
 *     'S' bytes            the wrapper wrote these to the serial port (one record per write)
 *     'U' bytes            the wrapper wrote these to the chip's own USB port
 *     'T' bytes            the wrapper wrote these to the TCP client
 *     'L' port             the TCP server started listening on this port
 *     'G' level            the chip's log level for every tag was set to this number
 *     'E' words            the wrapper did something the real board does not allow
 *     and at the end: 'N' "namespace/key=value" for each entry of the board's storage, 'J' "name \n
 *     password" for each WiFi.begin(), 'K' the milliseconds that delay() and 'Z' let pass.
 * Exit code 0; 2 for wrong arguments or a broken script. The Wi-Fi details of a test are made up.
 */

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>
#include <vector>

#include "Arduino.h"
#include "Preferences.h"
#include "WiFi.h"
#include "esp_heap_caps.h"
#include "esp_log.h"

void setup();   /* the wrapper's two functions, from allocator/esp32/src/main.cpp */
void loop();

/* ------------------------------------------------------------------------- */
/* CONSTANTS                                                                 */
/* ------------------------------------------------------------------------- */

namespace
{
const unsigned long PC_BAUD = 921600;               /* the one baud rate the PC side uses (sim/link.py, D77) */
const unsigned long JOIN_MS = 1500;                 /* a network that answers is joined this long after begin(), ms */
const unsigned long LEAVE_REPORT_MS = 50;           /* status() still says connected this long after leaving, ms */
const uint32_t WAIT_POLL_MS = 100;                  /* waitForConnectResult() checks this often, ms (arduino-esp32) */
const uint32_t FREE_HEAP_BYTES = 123456;            /* what ESP.getFreeHeap() says */
const UBaseType_t FREE_STACK_BYTES = 5120;          /* what uxTaskGetStackHighWaterMark() says */
const char CHIP_MODEL[] = "ESP32-HOST-FAKE";        /* what ESP.getChipModel() says: no real chip's name */
const uint8_t BOARD_IP[IP_ADDRESS_BYTES] = {192, 168, 1, 50};  /* the address of the first join; then the next */
const size_t SSID_BYTES = 32;                       /* the longest Wi-Fi name the real library takes */
const size_t PASSPHRASE_BYTES = 64;                 /* the longest Wi-Fi password the real library takes */
const int MAX_LOOPS = 100000;                       /* loop() calls for one record; more means it never settles */
const size_t HEAD_BYTES = 5;                        /* a record's head: one byte of kind, four of length */
const int BITS_PER_BYTE = 8;                        /* for the little-endian length */
const unsigned long US_PER_MS = 1000;               /* microseconds in a millisecond */
const int EXIT_OK = 0;
const int EXIT_BAD_RUN = 2;                         /* wrong arguments, or a broken script */

/* ------------------------------------------------------------------------- */
/* The state of the fake board                                               */
/* ------------------------------------------------------------------------- */

FILE *g_out = NULL;                                 /* where the records of what happened go */
const std::chrono::steady_clock::time_point g_power_up = std::chrono::steady_clock::now();
unsigned long g_skipped_us = 0;                     /* time that delay() and 'Z' let pass, microseconds */
unsigned long g_ticks_us = 0;                       /* one microsecond per micros() call: a span is never 0 */

std::string g_serial_in;                            /* bytes that arrived on the serial port */
size_t g_serial_taken = 0;                          /* how many of them the wrapper read */
size_t g_serial_rx_bytes = 0;                       /* the receive buffer the wrapper asked for */
bool g_serial_open = false;                         /* Serial.begin() was called */

std::string g_usb_in;                               /* bytes that arrived on the chip's own USB port */
size_t g_usb_taken = 0;                             /* how many of them the wrapper read */
#if ARDUINO_USB_MODE
size_t g_usb_rx_bytes = 0;                          /* the receive queue the wrapper asked for */
bool g_usb_open = false;                            /* USBSerial.begin() was called */
#endif

bool g_network_answers = false;                     /* 'W': the network of the next WiFi.begin() answers */
bool g_wifi_saves_itself = true;                    /* the real library saves the details itself until persistent(false) */
bool g_modem_sleep = true;                          /* arduino-esp32 2.0.x starts the station with modem sleep on */
bool g_joining = false;                             /* WiFi.begin() was called and the board did not leave since */
bool g_join_answers = false;                        /* the network of the current join answers */
size_t g_join_number = 0;                           /* joins so far; the current one has this number */
std::string g_join_details;                         /* "name\npassword" of the current join */
unsigned long g_joined_at_ms = 0;                   /* when the network lets the board in, ms on the board's clock */
size_t g_left_join_number = 0;                      /* the join the board left last */
unsigned long g_left_until_ms = 0;                  /* until then status() still says connected, with its address */
std::vector<std::string> g_joins;                   /* "name\npassword" of every WiFi.begin() */

bool g_listening = false;                           /* the TCP server was started */
bool g_knocking = false;                            /* a client waits to be taken */
int g_live = 0;                                     /* the number of the open connection; 0 = none */
int g_last_connection = 0;                          /* the number given to the last connection */
bool g_peer_open = false;                           /* the client has not hung up */
bool g_no_delay = false;                            /* Nagle's rule is off on the open connection */
std::string g_tcp_in;                               /* bytes that arrived from the client */
size_t g_tcp_taken = 0;                             /* how many of them the wrapper read */

std::map<std::string, std::string> g_storage;       /* the board's storage: "namespace/key" -> text */
int g_heap_asks = 0;                                /* heap_caps_malloc() calls: the wrapper may make one (D78) */

/* ------------------------------------------------------------------------- */
/* HELPERS                                                                   */
/* ------------------------------------------------------------------------- */

/*
 * Writes one record to the output.
 * kind: what it is ('S', 'T', ...). bytes, count: its content.
 */
void put_record(char kind, const char *bytes, size_t count)
{
    unsigned char head[HEAD_BYTES];

    head[0] = (unsigned char)kind;
    for (size_t i = 1; i < HEAD_BYTES; i++)
    {
        head[i] = (unsigned char)((count >> (BITS_PER_BYTE * (i - 1))) & 0xFFu);
    }
    fwrite(head, 1, HEAD_BYTES, g_out);
    fwrite(bytes, 1, count, g_out);
}

/*
 * Writes one record that holds a text.
 * kind: what it is. text: its content.
 */
void put_text(char kind, const std::string &text)
{
    put_record(kind, text.data(), text.size());
}

/*
 * Records a use of the fake board that the real board does not allow; the test fails on it.
 * words: what was wrong.
 */
void misuse(const char *words)
{
    put_text('E', words);
}

/* Returns how many bytes wait on every channel, unread. */
size_t waiting_bytes()
{
    return (g_serial_in.size() - g_serial_taken) + (g_usb_in.size() - g_usb_taken) + (g_tcp_in.size() - g_tcp_taken);
}

/* Runs loop() until one call of it changed nothing that waits (at least twice, at most MAX_LOOPS). */
void run_loops()
{
    for (int i = 0; i < MAX_LOOPS; i++)
    {
        size_t before = waiting_bytes();

        loop();
        if (i > 0 && waiting_bytes() == before)
        {
            return;
        }
    }
    misuse("loop() never settled");
}

/* Returns true when the board has joined the network of the current join. */
bool joined()
{
    return g_joining && g_join_answers && millis() >= g_joined_at_ms;
}

/* Returns true while the board has left a network and the library has not heard of it yet. */
bool leaving()
{
    return millis() < g_left_until_ms;
}

/* Returns the address the network gave a join. join_number: 1 for the first join. */
IPAddress address_of(size_t join_number)
{
    return IPAddress(BOARD_IP[0], BOARD_IP[1], BOARD_IP[2], (uint8_t)(BOARD_IP[3] + join_number - 1));
}

/* Leaves the network: at once, but the library hears of it LEAVE_REPORT_MS later. */
void leave()
{
    if (joined())
    {
        g_left_join_number = g_join_number;
        g_left_until_ms = millis() + LEAVE_REPORT_MS;
    }
    g_joining = false;
}

/*
 * Performs one record of the script.
 * kind: what happens. payload: its bytes.
 * Returns false for a kind the script may not hold.
 */
bool perform(char kind, const std::string &payload)
{
    size_t split = payload.find('\n');

    switch (kind)
    {
    case 'W':
        g_network_answers = payload == "1";
        return true;
    case 'P':
        g_storage["ex3/name"] = payload.substr(0, split);
        g_storage["ex3/password"] = payload.substr(split + 1);
        return true;
    case 'B':
        setup();
        break;
    case 'S':
        g_serial_in += payload;
        break;
#if ARDUINO_USB_MODE
    case 'U':
        g_usb_in += payload;
        break;
#endif
    case 'C':
        g_knocking = true;
        break;
    case 'T':
        g_tcp_in += payload;
        break;
    case 'D':
        g_peer_open = false;
        break;
    case 'Z':
        g_skipped_us += std::strtoul(payload.c_str(), NULL, 10) * US_PER_MS;
        break;
    default:
        return false;
    }
    run_loops();
    return true;
}

/* Writes the end records: the board's storage, every WiFi.begin(), and the time that was let pass. */
void put_end_records()
{
    for (std::map<std::string, std::string>::const_iterator entry = g_storage.begin(); entry != g_storage.end();
         ++entry)
    {
        put_text('N', entry->first + "=" + entry->second);
    }
    for (size_t i = 0; i < g_joins.size(); i++)
    {
        put_text('J', g_joins[i]);
    }
    put_text('K', std::to_string(g_skipped_us / US_PER_MS));
}

/*
 * Reads a whole file.
 * path: the file. text: receives its bytes.
 * Returns false if it cannot be read.
 */
bool read_file(const char *path, std::string *text)
{
    FILE *file = std::fopen(path, "rb");
    char chunk[BUFSIZ];
    size_t count;

    if (file == NULL)
    {
        return false;
    }
    count = std::fread(chunk, 1, sizeof(chunk), file);
    while (count > 0)
    {
        text->append(chunk, count);
        count = std::fread(chunk, 1, sizeof(chunk), file);
    }
    std::fclose(file);
    return true;
}
}  // namespace

/* ------------------------------------------------------------------------- */
/* PUBLIC: the fake board (declared in Arduino.h, WiFi.h, Preferences.h)     */
/* ------------------------------------------------------------------------- */

HardwareSerial Serial;
EspClass ESP;
WiFiClass WiFi;
#if ARDUINO_USB_MODE
HWCDC USBSerial;
#endif

/*
 * Returns microseconds since power-up: the PC's real time, the time that was let pass, and one more for
 * every call, so that a measured span is never 0 even on a fast PC.
 */
unsigned long micros()
{
    std::chrono::steady_clock::duration passed = std::chrono::steady_clock::now() - g_power_up;

    g_ticks_us++;
    return (unsigned long)std::chrono::duration_cast<std::chrono::microseconds>(passed).count() + g_skipped_us
           + g_ticks_us;
}

/* Returns milliseconds since power-up. */
unsigned long millis()
{
    return micros() / US_PER_MS;
}

/* Lets time pass without waiting on the PC. ms: milliseconds. */
void delay(uint32_t ms)
{
    g_skipped_us += ms * US_PER_MS;
}

/* Returns the least free stack the task ever had, bytes. task: NULL for the calling task. */
UBaseType_t uxTaskGetStackHighWaterMark(TaskHandle_t task)
{
    if (task != NULL)
    {
        misuse("uxTaskGetStackHighWaterMark asked about another task");
    }
    return FREE_STACK_BYTES;
}

/* Gives the one block the wrapper takes at power-up (D78), and calls any second request a misuse.
 * size: bytes. caps: the abilities asked for; byte access is needed. Returns the block, never NULL here. */
void *heap_caps_malloc(size_t size, uint32_t caps)
{
    g_heap_asks++;
    if (g_heap_asks > 1)
    {
        misuse("heap_caps_malloc called more than once: only the Allocator, at power-up, may take heap");
    }
    if ((caps & MALLOC_CAP_8BIT) == 0)
    {
        misuse("heap_caps_malloc without MALLOC_CAP_8BIT: the Allocator is read a byte at a time");
    }
    return std::calloc(1, size);
}

/* Records the log level set for every tag. tag: "*" for all. level: the level. */
void esp_log_level_set(const char *tag, esp_log_level_t level)
{
    if (std::string(tag) == "*")
    {
        put_text('G', std::to_string((int)level));
    }
}

/* Takes the size of the receive buffer; only before begin(), as on the real board. new_size: bytes. */
size_t HardwareSerial::setRxBufferSize(size_t new_size)
{
    if (g_serial_open)
    {
        misuse("Serial.setRxBufferSize after Serial.begin has no effect");
    }
    g_serial_rx_bytes = new_size;
    return new_size;
}

/* Opens the port. baud: bits per second; the PC side uses 921600 (D77). */
void HardwareSerial::begin(unsigned long baud)
{
    if (g_serial_rx_bytes == 0)
    {
        misuse("Serial.begin without a receive buffer for a burst");
    }
    if (baud != PC_BAUD)
    {
        misuse("Serial.begin with a baud rate the PC does not use");
    }
    g_serial_open = true;
}

/* Takes the switch for the core's own log lines. on: true would mix them into the protocol lines. */
void HardwareSerial::setDebugOutput(bool on)
{
    if (on)
    {
        misuse("Serial.setDebugOutput(true) mixes log lines into the protocol lines");
    }
}

/* Returns how many bytes wait on the serial port. */
int HardwareSerial::available()
{
    if (!g_serial_open)
    {
        misuse("Serial read before Serial.begin");
    }
    return (int)(g_serial_in.size() - g_serial_taken);
}

/* Returns the next byte of the serial port, or -1. */
int HardwareSerial::read()
{
    if (g_serial_taken == g_serial_in.size())
    {
        return -1;
    }
    g_serial_taken++;
    return (unsigned char)g_serial_in[g_serial_taken - 1];
}

/* Records bytes written to the serial port. buffer, size: the bytes. Returns size. */
size_t HardwareSerial::write(const uint8_t *buffer, size_t size)
{
    if (!g_serial_open)
    {
        misuse("Serial write before Serial.begin");
    }
    put_record('S', (const char *)buffer, size);
    return size;
}

#if ARDUINO_USB_MODE
/* Takes the size of the receive queue; only before begin(), as on the serial port. new_size: bytes. */
size_t HWCDC::setRxBufferSize(size_t new_size)
{
    if (g_usb_open)
    {
        misuse("USBSerial.setRxBufferSize after USBSerial.begin swaps the queue under the driver");
    }
    g_usb_rx_bytes = new_size;
    return new_size;
}

/* Starts the USB port's driver. baud: ignored on USB. */
void HWCDC::begin(unsigned long baud)
{
    (void)baud;
    if (g_usb_rx_bytes == 0)
    {
        misuse("USBSerial.begin without a receive queue for a burst (its own is 256 bytes)");
    }
    g_usb_open = true;
}

/* Returns how many bytes wait on the USB port; -1 before begin(), as the real driver. */
int HWCDC::available()
{
    if (!g_usb_open)
    {
        return -1;
    }
    return (int)(g_usb_in.size() - g_usb_taken);
}

/* Returns the next byte of the USB port, or -1. */
int HWCDC::read()
{
    if (!g_usb_open || g_usb_taken == g_usb_in.size())
    {
        return -1;
    }
    g_usb_taken++;
    return (unsigned char)g_usb_in[g_usb_taken - 1];
}

/* Records bytes written to the USB port. buffer, size: the bytes. Returns size, or 0 before begin(). */
size_t HWCDC::write(const uint8_t *buffer, size_t size)
{
    if (!g_usb_open)
    {
        misuse("USBSerial write before USBSerial.begin");
        return 0;
    }
    put_record('U', (const char *)buffer, size);
    return size;
}
#endif

/* Returns the fake chip's name. */
const char *EspClass::getChipModel()
{
    return CHIP_MODEL;
}

/* Returns the fake free heap, bytes. */
uint32_t EspClass::getFreeHeap()
{
    return FREE_HEAP_BYTES;
}

/* Takes whether the Wi-Fi library saves the details itself. on: false = only our storage holds them. */
void WiFiClass::persistent(bool on)
{
    g_wifi_saves_itself = on;
}

/* Takes the modem sleep switch. enabled: false = the radio stays awake. Returns true if it changed. */
bool WiFiClass::setSleep(bool enabled)
{
    bool changed = g_modem_sleep != enabled;

    g_modem_sleep = enabled;
    return changed;
}

/*
 * Starts joining a network; it answers JOIN_MS later if 'W' said so before this call. Joined with the same
 * details it changes nothing; with other details it leaves the old network first, as the real library does.
 * ssid, passphrase: the details. Returns status(), which can still say connected to the old network.
 */
wl_status_t WiFiClass::begin(const char *ssid, const char *passphrase)
{
    std::string password = passphrase == NULL ? "" : passphrase;
    std::string details = std::string(ssid) + "\n" + password;

    if (g_wifi_saves_itself)
    {
        misuse("WiFi.begin before WiFi.persistent(false): the library would save the details a second time");
    }
    if (std::string(ssid).size() > SSID_BYTES || password.size() > PASSPHRASE_BYTES)
    {
        misuse("WiFi.begin with a name or a password that the library refuses");
    }
    g_joins.push_back(details);
    if (joined() && details == g_join_details)
    {
        return WL_CONNECTED;
    }
    leave();
    g_join_number++;
    g_join_details = details;
    g_join_answers = g_network_answers;
    g_joining = true;
    g_joined_at_ms = millis() + JOIN_MS;
    return status();
}

/*
 * Leaves the network; the library hears of it LEAVE_REPORT_MS later. Only leaving is faked: turning the radio
 * off and erasing the details are not. wifioff, eraseap: ignored. Returns true once the station was started.
 */
bool WiFiClass::disconnect(bool wifioff, bool eraseap)
{
    (void)wifioff;
    (void)eraseap;
    leave();
    return g_join_number > 0;
}

/*
 * Returns WL_CONNECTED once joined, and also while the library has not heard yet that the board left;
 * WL_DISCONNECTED while joining or after leaving; WL_IDLE_STATUS before the first begin().
 */
wl_status_t WiFiClass::status()
{
    if (leaving())
    {
        return WL_CONNECTED;
    }
    if (!g_joining)
    {
        return g_join_number == 0 ? WL_IDLE_STATUS : WL_DISCONNECTED;
    }
    return joined() ? WL_CONNECTED : WL_DISCONNECTED;
}

/*
 * Waits while the board is joining, as arduino-esp32 2.0.x does: polls status() every WAIT_POLL_MS and
 * stops when it is neither idle nor disconnected, or after timeoutLength ms. Returns status().
 */
uint8_t WiFiClass::waitForConnectResult(unsigned long timeoutLength)
{
    unsigned long started = millis();

    while ((status() == WL_IDLE_STATUS || status() >= WL_DISCONNECTED) && millis() - started < timeoutLength)
    {
        delay(WAIT_POLL_MS);
    }
    return (uint8_t)status();
}

/* Returns the board's address: its join's once joined, the old one while leaving, 0.0.0.0 otherwise. */
IPAddress WiFiClass::localIP()
{
    if (leaving())
    {
        return address_of(g_left_join_number);
    }
    if (!joined())
    {
        return IPAddress(0, 0, 0, 0);
    }
    return address_of(g_join_number);
}

/* Makes a client with no connection. */
WiFiClient::WiFiClient() : connection_(0)
{
}

/* Makes a client that holds a fake connection. connection: its number. */
WiFiClient::WiFiClient(int connection) : connection_(connection)
{
}

/* Returns 1 while this client's connection is open and the other side has not hung up. */
uint8_t WiFiClient::connected()
{
    return connection_ != 0 && connection_ == g_live && g_peer_open ? 1 : 0;
}

/* Returns how many bytes of this client wait, unread; they stay readable after a hang-up. */
int WiFiClient::available()
{
    if (connection_ == 0 || connection_ != g_live)
    {
        return 0;
    }
    return (int)(g_tcp_in.size() - g_tcp_taken);
}

/* Returns the next byte from the client, or -1. */
int WiFiClient::read()
{
    if (available() == 0)
    {
        return -1;
    }
    g_tcp_taken++;
    return (unsigned char)g_tcp_in[g_tcp_taken - 1];
}

/* Records bytes written to the client. buffer, size: the bytes. Returns size, or 0 when not connected. */
size_t WiFiClient::write(const uint8_t *buffer, size_t size)
{
    if (connected() == 0)
    {
        return 0;
    }
    if (!g_no_delay)
    {
        misuse("a TCP reply with Nagle's rule on can wait 200 ms (D9)");
    }
    if (g_modem_sleep)
    {
        misuse("a TCP line with Wi-Fi modem sleep on can wait for the next beacon, about 100 ms (D9)");
    }
    put_record('T', (const char *)buffer, size);
    return size;
}

/* Closes this client's connection; its unread bytes are gone. */
void WiFiClient::stop()
{
    if (connection_ != 0 && connection_ == g_live)
    {
        g_live = 0;
        g_tcp_in.clear();
        g_tcp_taken = 0;
    }
    connection_ = 0;
}

/* Takes TCP_NODELAY for this connection. on: true = Nagle's rule off. Returns 0. */
int WiFiClient::setNoDelay(bool on)
{
    if (connection_ != 0 && connection_ == g_live)
    {
        g_no_delay = on;
    }
    return 0;
}

/* Makes a server for a port. port: the TCP port. */
WiFiServer::WiFiServer(uint16_t port) : port_(port)
{
}

/* Starts listening and records the port; a second call does nothing, as on the real board. */
void WiFiServer::begin()
{
    if (g_listening)
    {
        return;
    }
    if (!joined())
    {
        misuse("the TCP server started before Wi-Fi was joined");
    }
    g_listening = true;
    put_text('L', std::to_string(port_));
}

/* Returns true while the server listens. */
WiFiServer::operator bool()
{
    return g_listening;
}

/* Returns true when a client knocks and the server listens. */
bool WiFiServer::hasClient()
{
    return g_listening && g_knocking;
}

/* Takes the knocking client: a new connection, Nagle's rule on, nothing read yet. */
WiFiClient WiFiServer::available()
{
    if (!hasClient())
    {
        return WiFiClient();
    }
    if (g_live != 0)
    {
        misuse("a second TCP connection while the first is still open: one client at a time");
    }
    g_knocking = false;
    g_last_connection++;
    g_live = g_last_connection;
    g_peer_open = true;
    g_no_delay = false;
    g_tcp_in.clear();
    g_tcp_taken = 0;
    return WiFiClient(g_live);
}

/* Opens nothing yet. */
Preferences::Preferences() : started_(false), read_only_(false)
{
    name_[0] = '\0';
}

/* Closes what is open. */
Preferences::~Preferences()
{
    end();
}

/*
 * Opens a namespace of the storage. A read-only namespace that was never written does not exist.
 * name: at most NVS_NAMESPACE_BYTES bytes. readOnly: true = no writes. Returns true when it is open.
 */
bool Preferences::begin(const char *name, bool readOnly)
{
    std::string prefix = std::string(name) + "/";
    bool exists = false;

    if (started_)
    {
        misuse("Preferences.begin twice without end");
    }
    if (prefix.size() > NVS_NAMESPACE_BYTES + 1)
    {
        misuse("a storage namespace longer than NVS allows");
        return false;
    }
    for (std::map<std::string, std::string>::const_iterator entry = g_storage.begin(); entry != g_storage.end();
         ++entry)
    {
        exists = exists || entry->first.compare(0, prefix.size(), prefix) == 0;
    }
    if (readOnly && !exists)
    {
        return false;
    }
    std::snprintf(name_, sizeof(name_), "%s", name);
    started_ = true;
    read_only_ = readOnly;
    return true;
}

/* Closes the namespace. */
void Preferences::end()
{
    started_ = false;
}

/* Stores a text. key, value: zero-ended. Returns the text's length, 0 when the namespace is not writable. */
size_t Preferences::putString(const char *key, const char *value)
{
    if (!started_ || read_only_)
    {
        misuse("Preferences.putString without a namespace open for writing");
        return 0;
    }
    g_storage[std::string(name_) + "/" + key] = value;
    return std::string(value).size();
}

/*
 * Reads a text, as the real library does: its length counts the zero byte.
 * key: the key. value: receives the text. maxLen: room in value. Returns 0 when missing or too long.
 */
size_t Preferences::getString(const char *key, char *value, size_t maxLen)
{
    std::map<std::string, std::string>::const_iterator entry;

    if (!started_)
    {
        return 0;
    }
    entry = g_storage.find(std::string(name_) + "/" + key);
    if (entry == g_storage.end() || entry->second.size() + 1 > maxLen)
    {
        return 0;
    }
    std::memcpy(value, entry->second.c_str(), entry->second.size() + 1);
    return entry->second.size() + 1;
}

/* ------------------------------------------------------------------------- */
/* ENTRY                                                                     */
/* ------------------------------------------------------------------------- */

/*
 * Runs a script against the wrapper (the file's header lists the records).
 * argc, argv: the program, the script's path and the output's path. Returns EXIT_OK or EXIT_BAD_RUN.
 */
int main(int argc, char **argv)
{
    std::string script;
    size_t at = 0;

    if (argc != 3 || !read_file(argv[1], &script))
    {
        std::fprintf(stderr, "usage: board_driver SCRIPT OUTPUT\n");
        return EXIT_BAD_RUN;
    }
    g_out = std::fopen(argv[2], "wb");
    if (g_out == NULL)
    {
        return EXIT_BAD_RUN;
    }
    while (at + HEAD_BYTES <= script.size())
    {
        size_t count = 0;

        for (size_t i = HEAD_BYTES - 1; i > 0; i--)
        {
            count = (count << BITS_PER_BYTE) | (unsigned char)script[at + i];
        }
        if (at + HEAD_BYTES + count > script.size() || !perform(script[at], script.substr(at + HEAD_BYTES, count)))
        {
            std::fprintf(stderr, "board_driver: broken script at byte %lu\n", (unsigned long)at);
            return EXIT_BAD_RUN;
        }
        at += HEAD_BYTES + count;
    }
    put_end_records();
    std::fclose(g_out);
    return at == script.size() ? EXIT_OK : EXIT_BAD_RUN;
}
