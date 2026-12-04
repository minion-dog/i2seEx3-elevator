# allocator/esp32/: the board's firmware

The firmware puts the allocator's C core (`allocator/core/`) on an ESP32. It is a thin wrapper, `src/main.cpp` (at most 240 code lines), that moves bytes between the board's channels and the core. The rules live in the core; the board answers exactly as the PC stand-in (`allocator/host/standin.c`) does (decisions D9, D15, D28).

## The channels

| Channel | How | When |
|---|---|---|
| USB serial port | 921,600 baud (D77; 115,200 until 4 Dec 2026), the cable to the PC through the board's USB-to-serial chip (`Serial`, UART0) | always, from power-up |
| The chip's own USB port | ESP32-S3 and ESP32-C3 only (`USBSerial`, USB-Serial-JTAG): the only port of many small boards (C3 SuperMini, XIAO), the port marked "USB" on an S3 DevKitC | always, from power-up |
| Bluetooth | classic ESP32 only: the serial port profile (`BluetoothSerial`), named `Ex3-Elevator`. Windows pairs it and gives it a COM port, which the page and `--allocator serial:COMx` open like a cable. It cannot set Wi-Fi details (D15) | always, from power-up |
| Wi-Fi TCP server | port 3333, one client at a time, Nagle's rule off (`setNoDelay`) and the radio's modem sleep off (`WiFi.setSleep(false)`) | once the board has joined a Wi-Fi network |

- The lines are the same as the stand-in's: one JSON object per line, lock-step. Every byte goes through the core's line reader, every whole line to `protocol_handle_line()`, and exactly one reply line goes back on the channel the line came from.
- One image per chip family answers on whichever USB port the cable is in: the S3 and C3 images are built with `ARDUINO_USB_MODE=1` and without `ARDUINO_USB_CDC_ON_BOOT` (see `platformio.ini`), so `Serial` stays the UART port and the chip's own port is `USBSerial` (arduino-esp32 2.0.x, `HWCDC.h`).
- A line longer than 16,384 bytes gets one `error` and is skipped up to its newline (the core's line reader does this, rule V8).
- The channel that began a line owns the one line buffer until its newline. A line its channel leaves unfinished is dropped without a reply, so it never blocks the other channels: at once when its TCP client leaves or a new client replaces it, and after 2 s with no byte from that channel otherwise (a PC that died in the middle of a line, noise when a cable is plugged in, a TCP socket left half open when Wi-Fi drops). A whole 16 KB line takes 0.18 s at 921,600 baud, and its bytes come without pause.
- Modem sleep is off because with it the radio wakes only at the access point's beacons: each lock-step line could wait up to about 100 ms, the same kind of delay as Nagle's rule (D9).
- Nothing but reply lines is written to a USB port, because the PC reads it as protocol lines. The chip's own log lines are switched off at power-up. The boot loader's start-up text cannot be avoided; the PC side skips lines that are not JSON objects until the first valid reply.

## The two messages the board answers itself

Both are read with the core's strict JSON reader (keys in any order, no key twice, no unknown key, nothing after the object), and never reach the core.

| Sent | Reply |
|---|---|
| `{"type":"wifi","body":{"name":"...","password":"..."}}` | Stores both in the board's storage (Preferences, namespace `ex3`), leaves the old network, joins, waits at most 15 s: `{"type":"wifi","body":{"connected":true,"ip":"192.168.1.50","port":3333}}`, or `"connected":false,"ip":null` |
| `{"type":"wifi","body":{}}` | Only reports the current state, in the same shape |
| `{"type":"board","body":{}}` | `{"type":"board","body":{"chip":"ESP32-D0WD-V3","free_heap":123456,"min_free_stack":5120,"lines":1234}}` |

- `wifi` works over a USB port only (either one); over TCP it gets an `error`. The Wi-Fi details are sent at run time from a file on the PC that git ignores (`wifi.local.txt`), never built into the firmware (D15). The password is never sent back, never printed and never in an error.
- A name is 1 to 32 bytes, a password 0 to 64 bytes (empty for an open network), both strings. Like an id, neither may hold a `"` or a `\` (rule V7): such a password cannot be sent this way. An object or an array in their place gets an `error`.
- New details while the board is joined to another network: the board leaves it first and waits (at most 1 s) until the Wi-Fi library has heard of it, because the library hears it a little later and until then still says "connected", with the old address. The reply is always about the network just sent.
- At power-up the board starts joining with the stored details without waiting, so the USB ports answer at once; the TCP server starts when the network let the board in.
- `board`: `free_heap` is `ESP.getFreeHeap()`, `min_free_stack` the least free stack the loop task ever had (`uxTaskGetStackHighWaterMark`, bytes), `lines` counts every line handled, this one too. The time per answer is measured on the PC (the board check of `tools/flash_board.py`), which sees what the simulator sees; the board no longer measures it itself (it gave up those lines to the 200-line budget).
- `chip` is `ESP.getChipModel()`, and on the classic ESP32 that is the package, not the family: for example `ESP32-D0WD-V3`, `ESP32-D0WDQ6`, `ESP32-D0WD`, `ESP32-D2WD`, `ESP32-PICO-D4`, `ESP32-PICO-V3-02`, or `Unknown`. The ESP32-S3 and ESP32-C3 say `ESP32-S3` and `ESP32-C3`. So never compare `chip` with a family name for equality: the family comes from the flashing tool's chip read (`tools/flash_board.py`), and `chip` is shown as it is.
- The core's own `info` reply still says `null` for the heap, the stack and the times: the core offers no way to pass them in, and the core is not changed for the board.

## Memory (decisions D18, D78)

Everything large is static but the `Allocator`, and the loop task's 8 KB stack holds no large array. The `Allocator` is the one block the wrapper takes from the heap: once, in `setup()`, before Wi-Fi and Bluetooth take theirs, and never given back (D78). The classic ESP32's static memory cannot hold it next to Wi-Fi and Bluetooth (it overflowed by 6,632 bytes). If the block cannot be had, every line gets an `error` reply instead of a crash.

| Object | Bytes (about) | Note |
|---|---|---|
| `Allocator` | 51,816 | the whole allocator (budget 72 KB), from the heap at power-up (D78) |
| one `LineReader` | 16,392 | the one line buffer, shared by every channel |
| one reply buffer | 4,096 | `LIMIT_REPLY_BYTES`, the same size as on the PC (D45) |
| the wrapper's own | under 100 | the TCP client object, the owner of the line and when it was last heard, the line counter |
| the chip's own USB port | about 120, S3 and C3 only | the driver's object and its 64-byte packet buffer; its 4,096-byte receive queue comes from the heap at `begin()` |

The protocol is lock-step, so one line buffer is enough: the channel that began a line owns it until its newline, and the other channels' bytes wait in their own driver's buffer meanwhile (each USB port's driver is asked for 4,096 bytes before its `begin`; TCP waits in the network stack). The firmware CI fails above 118,000 bytes of static memory on the classic ESP32.

## Build and flash

- GitHub's CI builds it (`.github/workflows/firmware.yml`): PlatformIO, the Arduino framework, one image per chip family (ESP32, ESP32-S3, ESP32-C3), and checks the memory budget. Nothing is compiled on a PC (D17).
- All three images are built for 4 MB of flash, so each starts on boards with 4, 8 or 16 MB. The S3 and C3 use the default partition table (app 1,310,720 bytes); the classic ESP32 uses `huge_app` (one app of 3,145,728 bytes, no updates over the air), because Bluetooth makes its program larger (D77). The size check allows 92% of the app partition. PlatformIO's S3 board is the 8 MB DevKitC-1-N8; `platformio.ini` sets it back to 4 MB, because an image whose header says 8 MB stops at start-up on a 4 MB chip. A merged image for flashing at 0x0 keeps that header (`esptool merge-bin` with `--flash-size keep` or `4MB`).
- `Flash Board.bat` writes the ready image to the board, then runs the board check: every line of the stored streams (`tests/vectors/streams/`) goes to the board over the cable, and over TCP port 3333 when Wi-Fi joined; each reply is compared with the PC stand-in's (the twin's on a PC with no compiler) by the rule of check P6 and timed on the PC. `Flash Board.bat --check-only` runs the check without writing.
- The check writes `board-report.txt` at the repo root: the date, the chip, the image's SHA-256, the core version, per channel the lines sent, "answers equal: yes/no" with the first difference, the worst reply time (PLAN M4: under 1 s) and the mean, and whether Wi-Fi joined (never the password). Maor sends that file back; only it closes sheet item 11 (D35).
- By hand, on a machine with PlatformIO: `pio run -d allocator/esp32 -e esp32` (or `esp32s3`, `esp32c3`).
- `strict_core.py` builds the core's files with the PC's strict warnings.

## What was checked without a board, and what was not

Checked on a PC: `tests/test_board_firmware.py` builds `main.cpp` with the core and the fake board headers of `allocator/tests/esp32_fakes/` (warnings as errors; the sanitizers with `EX3_SANITIZE=1`), as for an S3 or C3 (with the chip's own USB port) and as for the classic ESP32, and runs scripted bytes through it: the same replies as `standin --stdio` on all three channels and on every stored session, lines split over many reads, two lines in one read, an oversized line, the two messages (an object or an array where a string belongs included), a TCP client that leaves in a line, bytes of another channel in the middle of a line, a half line that goes quiet, modem sleep off before any TCP reply, new Wi-Fi details while joined to another network, and that nothing but reply lines reaches a USB port. It also reads `platformio.ini`: the USB port flags of the S3 and C3 images, and the S3 image's 4 MB.

Not checked here: the real Arduino and ESP32 libraries (the fakes follow arduino-esp32 2.0.17 by name, signature and the behaviour that matters here, read from its source), the build for the three chip families (the firmware CI does that), the chip's speed and memory, a real Wi-Fi network, and a real USB port of either kind. The run on a real board stays OPEN until it happened (D35).
