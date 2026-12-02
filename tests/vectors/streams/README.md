# Stored sessions: the known answers of the demo ladder

Each `*.jsonl` file here is a wire log (`session.jsonl`) of one run through the Python twin: every line the simulator sent and every reply, one JSON object per line (`{"direction": "sent" | "received", "text": ...}`). Every response is followed by a `predict` (all its pages), so the forecast is part of the known answers.

They have two uses:

- `python -m sim demo` (decision D30, BUILD_SPEC section 13) uses the C stand-in only when it gives every stored reply of every file here. Otherwise the twin answers.
- `python -m sim replay --session FILE --allocator standin|twin|tcp://HOST:PORT` checks any allocator against one of them (the board too, in M4).

A reply counts as equal by the rule of check P6: an `error` by its type, `info` by method, limits and counters, everything else by keys, texts, whole numbers and the bits of every float.

| File | Building | Requests | What it covers |
|---|---|---|---|
| `example.jsonl` | `contract/example.config.json` (boarding std 0.3 and 0.2) | `example.requests.csv` | the class example, both elevators, a skipped-floors elevator |
| `small_elevators.jsonl` | `scenarios/tower_small_elevators.config.json` | `small_elevators.requests.csv` | a lobby rush into elevators for 6: full elevators, left-behind passengers and their retries |
| `ties_e1_alone.jsonl` | `e1_alone_std0.config.json` (the example's E1 alone, std 0) | `ties_e1_alone.requests.csv` | the tie "the doors start to close first" of BUILD_SPEC 4.5 (R4 pickup 11.10) |

## How they were made

From the project folder, for each row of the table (NAME, CONFIG):

```
python -m sim run --config CONFIG --requests tests/vectors/streams/NAME.requests.csv --allocator twin --wire-log --predict --out out/streams/NAME
cp out/streams/NAME/session.jsonl tests/vectors/streams/NAME.jsonl
```

`tests/test_e2e.py` (TC-E2E-20) records each one again from its inputs and requires the same bytes, and requires that the C stand-in gives every stored reply. When the rules change on purpose, make them again with the lines above, and say so in the decision log.

## `number_order.txt`: the order of the sum of added times

Not a session of the demo ladder (its name does not end in `.jsonl`, so neither the demo nor TC-E2E-20 reads it): only the message lines sent, one per line, no replies. One elevator (floors 0 to 8, 13 persons, 1000 kg, boarding std 0), passengers of 120 kg, 52 requests; the reviewers' seeded stream 760, cut after request 52.

At request 52 the elevator's sum of added times (BUILD_SPEC 8.2) runs over 22 passengers whose list order is not their order of `number` (a departure moves its boarders to the end of the list), and the two orders give sums that differ in the last bit: 210.77744930696167 in order of number, 210.77744930696164 in list order. Among about 78,000 measured candidates of the reviewers' search this was the only such case, so the stored streams of P6 would not catch a slip to list order. `tests/test_c_core.py` (TC-ALC-10) feeds it to `allocator/tests/added_order.c` and to the twin.

It is made by `save_order_stream()` in `tests/helpers.py` (a random building and request list from seed 760, recorded through the engine and the twin with a `predict` after every response, keeping the first 113 lines without the `predict` lines); TC-LAT-17 rebuilds it and checks that it is byte for byte the stored file, and `search_order_cases()` in the same file finds other seeds where the two orders of the sum differ. If a change of the rules makes the case go away, TC-ALC-10 fails and says so: search for a new case rather than drop the check.
