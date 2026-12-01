# tests/vectors: stored message lines

- `bad_lines.jsonl`: lines that every allocator (the C stand-in, the Python twin, the board) must refuse. One JSON object per file line: `{"rule": "V3", "why": "extra key in body", "line": "...", "needs_config": true}`.
- `rule` is the validation rule of `plans/BUILD_SPEC.md` section 8.3 that the line breaks (V1 to V12). `why` says in plain words what is wrong.
- `line` is the bad line as a string, without its newline. It is sent as UTF-8 bytes; a `\u0000` in it is a real zero byte on the wire. No line holds a newline.
- `needs_config: true`: before the line, the allocator got the `config` message of `contract/example.config.json` and then the request `R1` (`time_s` 3.1, floor 0 to 7), so its clock stands at 3.1. The line is bad in that state.
- `needs_config: false`: the line is sent to an allocator that has no config yet (rule V9).
- What must happen: the line gets exactly one reply, of type `error`, and changes nothing. A valid request sent afterwards gets the same answer as if the bad line had never come.
- Rule V8 (a line of 16,384 bytes or more) has no row here: the tests build that line themselves.
- Who reads it: `tests/test_standin.py` (TC-NET-7, TC-NET-8) sends every row to the C stand-in; the twin's tests and the C-against-twin check send the same rows.
- A row is only added when the line is bad by the written rules for every allocator. Lines that only one side refuses (for example bytes that are not UTF-8) do not belong here.
- `prototype_answers.json`: the stored answers of check P5; `tools/make_prototype_answers.py` writes it.
