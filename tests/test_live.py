"""Tests of the live page's engine (decision D59): the browser's simulator and allocator answer as the PC.

TC-LIVE-1: the allocator compiled to WebAssembly answers every stored line as the PC build did.
TC-LIVE-2: the page's simulator (web/live/sim.js) with that allocator writes the same output.csv as the
Python simulator, on every scenario and every scenario of the comparison set, with every method.
Both need Node.js 18 or newer; without it they are skipped, and say so.

Run: python -m pytest tests/test_live.py
"""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from allocator.twin.protocol import TwinAllocator  # the reference: the twin answers as the C code does
from sim import contract_io, engine, link
from sim import scenario as scenario_mod

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
METHODS = ("nearest_elevator", "least_added_time", "least_added_time_parking")  # every method
NODE_WAIT_S = 300.0  # the longest one node check may take, seconds
NODE = shutil.which("node")

needs_node = pytest.mark.skipif(NODE is None, reason="Node.js is not installed; the live page is not checked")

# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


@needs_node
def test_tc_live_1_wasm_answers_like_the_pc() -> None:
    """TC-LIVE-1: the WebAssembly allocator answers all stored lines like the PC build."""
    assert NODE is not None
    result = subprocess.run(
        [NODE, str(REPO_ROOT / "tools" / "wasm_check.mjs")],
        capture_output=True, text=True, timeout=NODE_WAIT_S, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert ", 0 different" in result.stdout


@needs_node
@pytest.mark.slow
def test_tc_live_2_page_writes_python_output(tmp_path: Path) -> None:
    """TC-LIVE-2: the page's simulator writes the Python simulator's output.csv on every scenario."""
    made = subprocess.run(
        [sys.executable, str(REPO_ROOT / "tools" / "live_scenarios.py"), "--comparison",
         "--out", str(tmp_path / "scen")],
        capture_output=True, text=True, check=False,
    )
    assert made.returncode == 0, made.stderr
    (tmp_path / "ref").mkdir()
    extra = REPO_ROOT / "scenarios" / "extra"  # the page's own scenarios (D62), written by the same tool
    paths = scenario_mod.scenario_files() + scenario_mod.scenario_files(extra)
    items = [scenario_mod.load_scenario(p) for p in paths]
    items += scenario_mod.load_comparison_set()
    for loaded in items:
        for method in METHODS:
            allocator = link.WireAllocator(link.CallableTransport(TwinAllocator().handle_line))
            settings = scenario_mod.run_settings(loaded, method)
            result = engine.run(loaded.config, loaded.requests, settings, allocator)
            contract_io.write_output(tmp_path / "ref" / f"{loaded.name}.{method}.csv", result.output_rows())
    assert NODE is not None
    checked = subprocess.run(
        [NODE, str(REPO_ROOT / "tools" / "live_parity.mjs"), str(tmp_path)],
        capture_output=True, text=True, timeout=NODE_WAIT_S, check=False,
    )
    assert checked.returncode == 0, checked.stdout[-3000:] + checked.stderr
    assert f"{len(METHODS) * len(items)} equal, 0 different" in checked.stdout
