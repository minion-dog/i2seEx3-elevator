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
