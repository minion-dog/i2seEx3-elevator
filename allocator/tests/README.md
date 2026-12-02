# allocator/tests/: the C unit tests of the core

`ctest.h` is a tiny test header; each `test_*.c` is one program. `tests/test_c_core.py` builds and runs them all (with the sanitizers when `EX3_SANITIZE=1`).
