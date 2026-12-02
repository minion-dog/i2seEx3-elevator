# allocator/tests/: the C unit tests of the core

`ctest.h` is a tiny test header; each `test_*.c` is one program. `tests/test_c_core.py` builds and runs them all (with the sanitizers when `EX3_SANITIZE=1`).

Two drivers are no unit tests of their own: `machine_trace.c` (run by `tests/test_machine_parity.py`) prints the machine's reports for a script, and `added_order.c` (run by `tests/test_c_core.py`, TC-ALC-10) prints every candidate's `added_s` next to its sum in order of number and in list order.

## The stream `added_order.c` is fed: `tests/vectors/streams/number_order.txt`

It holds the one known case where the sum of added times gives other bits in list order than in order of `number` (request 52, elevator index 0). It is made by tracked code: `search_scenario()` and `search_run()` in `tests/helpers.py` build a random building and request list from seed 760 and record the lines the engine sends to the twin; `order_case()` finds the first request where the two orders differ, and the stream is cut after that request. TC-LAT-17 (`tests/test_lat.py`) checks that this gives the stored file byte for byte. From the project folder:

```
python -c "import sys; sys.path.insert(0, 'tests'); import helpers; helpers.save_order_stream()"
```

If a change of the rules makes the case go away, TC-ALC-10, TC-LAT-16 and TC-LAT-17 fail. Then search seeds 0 to 999 for a new one (prints `(seed, request number, elevator index)` of every case; about five minutes; on 2 Dec 2026 it found 760, the first, then 946 and 998), store it with `helpers.save_order_stream(SEED)`, and update `NUMBER_ORDER_SEED`, `NUMBER_ORDER_CASE` and `NUMBER_ORDER_ROWS` in `tests/helpers.py`:

```
python -c "import sys; sys.path.insert(0, 'tests'); import helpers; print(helpers.search_order_cases())"
```
