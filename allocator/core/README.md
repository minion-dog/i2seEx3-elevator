# allocator/core/: the portable C allocator

No I/O, no clock, no heap, no recursion: the same files run in the PC stand-in (`../host`) and in the firmware (`../esp32`).

| File | What it does |
|---|---|
| `alloc_limits.h` | every limit and the range of every number that is read (decision D18) |
| `alloc.h` | the public types and functions; the `Allocator` object holds everything |
| `json_reader.c/.h` | a small strict JSON reader for exactly our messages (decision D32) |
| `line_reader.c/.h` | bytes in, whole lines out |
| `protocol.c/.h` | the only C code that knows the class format: one line in, one line out |
| `methods.c` | the methods; Nearest elevator from milestone M1 |
| `model.c` | what the allocator knows: the building, the latest report of every elevator, who is in service. The full tracked model comes in milestone M2a |
