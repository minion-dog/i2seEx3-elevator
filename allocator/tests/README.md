# allocator/tests/: C unit tests of the allocator core.

- `ctest.h` is the tiny test kit; each `test_*.c` is one program with test ids TC-ALC-101 and up.
- Run them all: `python -m pytest tests/test_c_core.py` (`EX3_SANITIZE=1` in front adds the sanitizers).
