"""Tests for tools/test_report.py: the history of test runs and the comparison with the run before.

Run: python -m pytest tests/test_test_report.py
"""

import json
from pathlib import Path

from tools import test_report

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def suite(
    name: str, ok: bool = True, passed: int = 3, failed: int = 0, seconds: float = 1.0
) -> test_report.SuiteResult:
    """Returns one suite result for a test.

    name: the suite's name. ok: whether it passed. passed, failed: test counts. seconds: its run time.
    """
    return test_report.SuiteResult(
        name=name, ok=ok, passed=passed, failed=failed, skipped=0, seconds=seconds, note=""
    )


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


def test_tc_tool_1_a_new_run_is_added_and_old_runs_are_kept(tmp_path: Path) -> None:
    """TC-TOOL-1: every run adds one row to history.json; earlier rows stay."""
    history_file = tmp_path / "history.json"
    first = test_report.make_run(
        [suite("python tests")], when="2026-12-01T10:00:00", commit="aaa", mode="all"
    )
    second = test_report.make_run(
        [suite("python tests")], when="2026-12-01T11:00:00", commit="bbb", mode="all"
    )

    test_report.append_run(history_file, first)
    history = test_report.append_run(history_file, second)

    assert [run["commit"] for run in history] == ["aaa", "bbb"]
    assert json.loads(history_file.read_text(encoding="utf-8")) == history


def test_tc_tool_2_a_run_is_green_only_if_every_suite_is() -> None:
    """TC-TOOL-2: one failed suite makes the whole run red."""
    green = test_report.make_run([suite("a"), suite("b")], when="t", commit="c", mode="all")
    red = test_report.make_run([suite("a"), suite("b", ok=False, failed=1)], when="t", commit="c", mode="all")
    assert green["ok"] is True
    assert red["ok"] is False


def test_tc_tool_3_comparison_names_new_failures_slower_suites_and_lost_tests() -> None:
    """TC-TOOL-3: against the run before, the report names what broke, what got slower and what shrank."""
    before = test_report.make_run(
        [suite("python tests", passed=10, seconds=2.0), suite("lint", seconds=1.0)],
        when="t1",
        commit="a",
        mode="all",
    )
    after = test_report.make_run(
        [suite("python tests", passed=8, seconds=9.0), suite("lint", ok=False, failed=1, seconds=1.0)],
        when="t2",
        commit="b",
        mode="all",
    )
    notes = "\n".join(test_report.compare_runs(before, after))
    assert "lint" in notes and "failed" in notes
    assert "python tests" in notes and "slower" in notes
    assert "10" in notes and "8" in notes


def test_tc_tool_4_readme_lists_runs_newest_first() -> None:
    """TC-TOOL-4: the report page shows every run, the newest at the top."""
    old = test_report.make_run([suite("python tests")], when="2026-12-01T10:00:00", commit="aaa", mode="all")
    new = test_report.make_run([suite("python tests")], when="2026-12-02T10:00:00", commit="bbb", mode="all")
    page = test_report.render_readme([old, new])
    assert page.index("bbb") < page.index("aaa")
