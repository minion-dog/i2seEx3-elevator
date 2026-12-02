/*
 * WiFi.h (fake): the Wi-Fi station, the TCP server and its client, as far as
 * allocator/esp32/src/main.cpp uses them (tests/test_board_firmware.py).
 *
 * Names and signatures follow arduino-esp32 2.0.x (WiFiSTA, WiFiServer, WiFiClient, IPAddress). The
 * behaviour lives in board_driver.cpp: one network that either answers or not, one TCP client at a
 * time that a test script lets knock, send bytes and hang up. There is nothing to run here.
 */

#ifndef FAKE_WIFI_H
#define FAKE_WIFI_H

#include "Arduino.h"

/* What WiFi.status() says (the values of arduino-esp32). */
typedef enum
{
    WL_NO_SHIELD = 255,
    WL_IDLE_STATUS = 0,
    WL_CONNECTED = 3,
    WL_CONNECT_FAILED = 4,
    WL_DISCONNECTED = 6
} wl_status_t;

/* The Wi-Fi modes main.cpp may name. */
typedef enum
{
    WIFI_OFF = 0,
    WIFI_STA = 1
} wifi_mode_t;

#define IP_ADDRESS_BYTES 4              /* an IPv4 address */

/* An IPv4 address; operator[] gives one of its four bytes. */
class IPAddress
{
public:
    IPAddress(uint8_t first, uint8_t second, uint8_t third, uint8_t fourth)
    {
        bytes_[0] = first;
        bytes_[1] = second;
        bytes_[2] = third;
        bytes_[3] = fourth;
    }
    uint8_t operator[](int index) const
    {
        return bytes_[index];
    }

private:
    uint8_t bytes_[IP_ADDRESS_BYTES];
};

/* The Wi-Fi station. */
class WiFiClass
{
public:
    void persistent(bool on);                                       /* false: the Wi-Fi library saves nothing itself */
    bool mode(wifi_mode_t mode);                                    /* switches the radio's mode */
    wl_status_t begin(const char *ssid, const char *passphrase = NULL);    /* starts joining; does not wait */
    wl_status_t status();                                           /* WL_CONNECTED once joined */
    IPAddress localIP();                                            /* the board's address on the network */
};

/* One TCP connection. A copy holds the same connection. */
class WiFiClient
{
public:
    WiFiClient();                                       /* no connection */
    explicit WiFiClient(int connection);                /* the fake connection with this number */
    uint8_t connected();                                /* 1 while the other side has not hung up */
    int available();                                    /* bytes waiting to be read */
    int read();                                         /* the next byte, 0 to 255, or -1 when none waits */
    size_t write(const uint8_t *buffer, size_t size);   /* sends bytes; returns how many were taken */
    void stop();                                        /* closes the connection */
    int setNoDelay(bool on);                            /* true: TCP_NODELAY, Nagle's rule off (D9) */

private:
    int connection_;                                    /* the fake connection's number; 0 = none */
};

/* A listening TCP server. */
class WiFiServer
{
public:
    explicit WiFiServer(uint16_t port);                 /* the port to listen on once begin() is called */
    void begin();                                       /* starts listening */
    bool hasClient();                                   /* true when a client knocks */
    WiFiClient available();                             /* takes the knocking client */

private:
    uint16_t port_;
};

extern WiFiClass WiFi;

#endif /* FAKE_WIFI_H */
