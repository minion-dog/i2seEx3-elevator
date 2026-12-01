# What the class contract leaves open

The contract (`contract/CONTRACT.md`) is the class standard and is never edited here.
This list says what it does not fix, what this project chose, and what to ask the class.
Found on 1 Dec 2026 by reading the contract in full, by script checks, and by comparing two classmates' designs.

M0 turns the last section into a short Hebrew message. Maor decides whether to send it. The assistant never posts it.

## The gaps, and our choice for each

| # | The contract does not say | Why it matters | Our choice (plan) |
|---|---|---|---|
| 1 | How the random boarding times are drawn. It says the same file and seed give the same run in every simulator | Two languages have different random generators, so the same seed gives different passengers | One standard-normal draw per passenger, in request order (D10). Fair inside our simulator; not equal across projects |
| 2 | How to mark an elevator as out of service. Extra keys are forbidden | The teacher asked for scenarios with broken elevators | Our own scenario file and an optional `service` message (D12) |
| 3 | From when a passenger's time counts after a full elevator. The new request has a new id | Total time = DROPOFF − ASSIGN restarts the clock, so that passenger looks faster than they were | We report both totals; ours counts from the first request (D3) |
| 4 | When a left-behind passenger sends the new request | Earlier or later changes every total | When that elevator leaves (§6.3), the same as Raz and Shirel |
| 5 | Which rows the old request id keeps in `output.csv`. The contract says three rows per request | A left-behind request has no PICKUP and no DROPOFF | The old id keeps only ASSIGN; `retries.csv` links the ids (§6.3) |
| 6 | The order in which an elevator serves its stops, and who may board | Two simulators with different rules give different totals for the same allocation | The sweep rule and the boarding rule of §6.1 and §6.2 |
| 7 | When `ElevatorState` is sent, and what `queue` holds during a stop | The allocator's model depends on it | At every departure and before every request; a stop stays at the head of `queue` until the elevator leaves it (§6.5) |
| 8 | Direction and door state. `floor` is a whole number only | A moving elevator's position cannot be read from one report | The allocator keeps its own model and re-anchors it at departures (§6.5) |
| 9 | How messages travel: framing, transport, message types | Projects cannot plug into each other without it | One JSON per line over TCP, `{"type","body"}`, the same envelope as Raz and Shirel (D8, D9) |
| 10 | A passenger's weight | `max_weight_kg` cannot be enforced without it | 80 kg, the same as Raz and Shirel (D11) |
| 11 | Traffic parameters: how long, how busy, which profile | The generator needs them | Our own scenario file, outside the contract (PLAN §2) |
| 12 | The row order of `output.csv`, and whether ids sort as text or as numbers at equal times | `R10` comes before `R2` as text | Rows by time, then arrival order, then event (D13); the reader keeps file order at equal times (I4) |
| 13 | A line for each stop. The sheet asks for it; the contract has rows per passenger | A stop where nobody boards has no row | Our own `stops.csv` next to `output.csv` (D13) |

Checked by script (`reference/contract_checks.py`): the schema rejects an extra key such as `out_of_service`, and the contract's worked example follows from E1's numbers with a boarding time of about 1.2 s.

## Questions for the class

1. A full elevator: when does the passenger ask again, and which rows does the old request keep?
2. Total time for that passenger: from the first request or from the new one?
3. When is `ElevatorState` sent, and does `queue` include the stop the elevator stands at?
4. Random boarding times: can the class fix one way to draw them, or compare projects only with `std` 0?
5. Out of service: can the class add one agreed field or message?

Classmates whose published designs we compared, with thanks: Raz Maliah and Shirel (`razmaliah/EX3`), Shlomi (`shlomi56/I2SE_Exe3`).
