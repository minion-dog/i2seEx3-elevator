# allocator/tests/: the C unit tests of the core

`ctest.h` is a tiny test header; each `test_*.c` is one program. `tests/test_c_core.py` builds and runs them all (with the sanitizers when `EX3_SANITIZE=1`).

Two drivers are no unit tests of their own: `machine_trace.c` (run by `tests/test_machine_parity.py`) prints the machine's reports for a script, and `added_order.c` (run by `tests/test_c_core.py`, TC-ALC-10) prints every candidate's `added_s` next to its sum in order of number and in list order.
