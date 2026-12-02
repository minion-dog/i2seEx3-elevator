# tests/vectors: stored message lines

- `bad_lines.jsonl`: lines that every allocator (the C stand-in, the Python twin, the board) must refuse. One JSON object per file line: `{"rule": "V3", "why": "extra key in body", "line": "...", "needs_config": true}`.
- `rule` is the validation rule of `plans/BUILD_SPEC.md` section 8.3 that the line breaks (V1 to V12). `why` says in plain words what is wrong.
- `line` is the bad line as a string, without its newline. It is sent as UTF-8 bytes; a `\u0000` in it is a real zero byte on the wire. No line holds a newline.
- `needs_config: true`: before the line, the allocator got the `config` message of `contract/example.config.json` and then the request `R1` (`time_s` 3.1, floor 0 to 7), so its clock stands at 3.1. The line is bad in that state.
- `needs_config: false`: the line is sent to an allocator that has no config yet (rule V9).
- What must happen: the line gets exactly one reply, of type `error`, and changes nothing. A valid request sent afterwards gets the same answer as if the bad line had never come.
- Rule V8 (a line of 16,384 bytes or more) has no row here: the tests build that line themselves.
- Who reads it: `tests/test_standin.py` (TC-NET-7, TC-NET-8) sends every row to the C stand-in; the twin's tests and the C-against-twin check send the same rows.
- A row is only added when the line is bad by the written rules for every allocator.
- Strings whose text is kept (ids, the message type, a method name, a building type) are never decoded: a backslash in them is refused (rule V7 for ids; an escaped spelling of a known word is not that word). Strings that are only checked and dropped (the building's name and address, the metadata's timezone and notes) may hold any JSON escape, as `json.dumps` writes them; a bad escape or a raw control byte there is not JSON (rule V1). TC-NET-40 sends such configs and expects `ack`.
- `bad_utf8.jsonl`: lines whose bytes are not UTF-8 (PLAN I1: the lines are UTF-8), which `bad_lines.jsonl` cannot hold because its lines are UTF-8 text. Same keys, except that `hex` holds the line's bytes in hexadecimal instead of `line`. Every allocator refuses each of them with one `error` and changes nothing (TC-NET-42).
- `prototype_answers.json`: the stored answers of check P5; `tools/make_prototype_answers.py` writes it.
