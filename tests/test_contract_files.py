"""Tests that the class contract files are the pinned ones and that the example fits the schema.

Run: python -m pytest tests/test_contract_files.py
"""

import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any

import jsonschema
import pytest

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
CONTRACT_DIR = REPO_ROOT / "contract"
CONTRACT_FILES = ("CONTRACT.md", "elevator-contract.schema.json", "example.config.json")  # pinned by D4
HASH_ROW = re.compile(r"^\| `([^`]+)` \|.*\| `([0-9a-f]{64})` \|$")  # one table row of contract/SOURCE.md

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def read_pinned_hashes() -> dict[str, str]:
    """Returns the SHA-256 that contract/SOURCE.md lists for each contract file.

    Returns a dict: file name -> 64 hex characters.
    """
    hashes: dict[str, str] = {}
    for line in (CONTRACT_DIR / "SOURCE.md").read_text(encoding="utf-8").splitlines():
        match = HASH_ROW.match(line.strip())
        if match:
            hashes[match.group(1)] = match.group(2)
    return hashes


def load_json(name: str) -> Any:
    """Returns the parsed content of a JSON file in contract/.

    name: file name inside contract/.
    """
    return json.loads((CONTRACT_DIR / name).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", CONTRACT_FILES)
def test_tc_con_1_contract_file_matches_its_pinned_hash(name: str) -> None:
    """TC-CON-1: every contract file is byte-identical to the copy pinned in contract/SOURCE.md."""
    pinned = read_pinned_hashes()
    assert name in pinned, f"contract/SOURCE.md lists no hash for {name}"
    actual = hashlib.sha256((CONTRACT_DIR / name).read_bytes()).hexdigest()
    assert actual == pinned[name], f"contract/{name} was changed; the class contract is never edited (D4)"


def test_tc_con_2_example_config_passes_the_class_schema() -> None:
    """TC-CON-2: the contract's own example config is valid against the class schema."""
    schema = load_json("elevator-contract.schema.json")
    example = load_json("example.config.json")
    jsonschema.Draft202012Validator.check_schema(schema)
    errors = list(jsonschema.Draft202012Validator(schema).iter_errors(example))
    assert errors == []


def test_tc_con_3_schema_rejects_an_extra_key() -> None:
    """TC-CON-3: an extra key on an elevator is rejected, so our own settings cannot live in the contract."""
    schema = load_json("elevator-contract.schema.json")
    broken = copy.deepcopy(load_json("example.config.json"))
    broken["building"]["elevators"][0]["out_of_service"] = True
    errors = list(jsonschema.Draft202012Validator(schema).iter_errors(broken))
    assert errors != []
