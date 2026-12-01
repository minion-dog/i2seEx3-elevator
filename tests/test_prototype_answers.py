"""Tests for the stored answers of the rules prototype (check P5) and for the tool that writes them.

The stored file is tests/vectors/prototype_answers.json. The tool runs reference/rules_prototype.py;
the simulator and the allocator never see that file.
Run: python -m pytest tests/test_prototype_answers.py
"""

import json
from typing import Any

from tools import make_prototype_answers as answers_tool

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def stored() -> dict[str, Any]:
    """Returns the parsed content of the stored answers file."""
    content: dict[str, Any] = json.loads(answers_tool.ANSWERS_FILE.read_text(encoding="utf-8"))
    return content


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


def test_tc_tool_14_the_stored_answers_are_what_the_prototype_gives_today() -> None:
    """TC-TOOL-14: the stored file equals a fresh run of the tool, so nobody edited a number by hand."""
    content, _ = answers_tool.build_answers()
    assert stored() == content
    for method in answers_tool.METHODS:
        assert answers_tool.count_answers(content, method) >= answers_tool.WANTED


def test_tc_tool_15_the_request_maker_is_seeded_and_keeps_the_contracts_rules() -> None:
    """TC-TOOL-15: same seed, same list; times strictly rising; every pair is served by one elevator."""
    config_path = answers_tool.BUILDINGS_DIR / "ariel_tower.config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    first = answers_tool.make_requests(config, 40, 8.0, 7)
    assert first == answers_tool.make_requests(config, 40, 8.0, 7)
    assert first != answers_tool.make_requests(config, 40, 8.0, 8)
    times = [row[1] for row in first]
    for index in range(1, len(times)):
        assert times[index] > times[index - 1]
    floor_lists = [answers_tool._floors_of(elevator) for elevator in config["building"]["elevators"]]
    for _, _, src, dst in first:
        assert src != dst
        assert any(src in floors and dst in floors for floors in floor_lists)


def test_tc_tool_16_every_stored_scenario_stays_away_from_the_known_differences() -> None:
    """TC-TOOL-16: each stored row has an elevator, a pickup not before its request, and a later drop-off."""
    for scenario in stored()["scenarios"]:
        times = {row[0]: row[1] for row in scenario["requests"]}
        assert scenario["boarding_std"] == 0.0
        for method, rows in scenario["answers"].items():
            assert method in answers_tool.METHODS
            assert [row[0] for row in rows] == [row[0] for row in scenario["requests"]]
            for request_id, elevator, pickup_s, dropoff_s in rows:
                assert elevator.startswith("E")
                assert times[request_id] <= pickup_s < dropoff_s
