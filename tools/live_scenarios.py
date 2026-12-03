"""Writes the scenarios the live page offers, one JSON file each, into web/live/scenarios/.

The page runs the simulator in the browser (decision D59), so it needs each scenario's class config and
its request list as plain data. Generated traffic is made here, once, by sim/generator.py, so the page and
`python -m sim run` see the very same requests. Also writes index.json, the list the page's picker shows.

Run: python tools/live_scenarios.py [--out DIR] [--comparison]
  --out DIR       where to write (default web/live/scenarios)
  --comparison    also write the 40 scenarios of the comparison set (used by tools/live_parity.mjs)
Exit code: 0 = written; 1 = a scenario could not be loaded.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))  # lets "python tools/live_scenarios.py" import the simulator

from sim import scenario as scenario_mod  # noqa: E402
from sim.scenario import Scenario  # noqa: E402

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

DEFAULT_OUT = REPO_ROOT / "web" / "live" / "scenarios"  # the page reads its scenarios here
THEMES = {  # the look of each building on the page (decision D58); unknown buildings get "office"
    "ariel_tower": "office",
    "tower_20_floors": "office",
    "tower_small_elevators": "office",
    "byhand_4_floors": "house",
    "check_7_floors": "school",
    "video_4_floors": "house",
    "stepped_tower": "office",
    "city_hospital": "hospital",
    "seaside_hotel": "hotel",
    "tower_full_day": "office",
}
EXTRA_DIR = REPO_ROOT / "scenarios" / "extra"  # page-only scenarios: themes and shapes the class set lacks (D62)

# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


def scenario_to_json(loaded: Scenario) -> dict[str, Any]:
    """Returns one scenario as the page reads it.

    loaded: the scenario. The config is the class object exactly as read; requests keep full precision.
    """
    return {
        "name": loaded.name,
        "title": dict(loaded.title),
        "theme": THEMES.get(loaded.building, "office"),
        "config": loaded.config.raw,
        "requests": [[r.request_id, r.time_s, r.src, r.dst] for r in loaded.requests],
        "weight_kg": loaded.passenger_weight_kg,
        "out_of_service": list(loaded.out_of_service),
    }


def main(argv: list[str] | None = None) -> int:
    """Writes the files. argv: the command line. Returns the exit code."""
    parser = argparse.ArgumentParser(description="write the live page's scenarios")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--comparison", action="store_true")
    args = parser.parse_args(argv)
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)
    items: list[Scenario] = []
    try:
        for path in scenario_mod.scenario_files() + scenario_mod.scenario_files(EXTRA_DIR):
            items.append(scenario_mod.load_scenario(path))
        if args.comparison:
            items.extend(scenario_mod.load_comparison_set())
    except scenario_mod.ScenarioError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    index = []
    for loaded in items:
        data = scenario_to_json(loaded)
        (out / f"{loaded.name}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        index.append({"name": loaded.name, "title": data["title"], "theme": data["theme"],
                      "requests": len(loaded.requests)})
    (out / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {len(index)} scenarios to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
