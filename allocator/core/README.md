# allocator/core/: the portable C allocator (no I/O, no clock, no heap); see `plans/PLAN.md` I2.

- `alloc_limits.h`: every limit and the allowed range of every number that is read.
- `alloc.h`, `model.c`, `methods.c`: the `Allocator` object and Nearest elevator.
- `json_reader`, `line_reader`: the strict JSON reader and "bytes in, lines out".
- `protocol`: one message line in, one reply line out; the only C file that knows the class format.
- Tests: `allocator/tests/`, run by `python -m pytest tests/test_c_core.py`.
