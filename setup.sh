#!/usr/bin/env bash
# setup.sh: the Linux twin of Setup.bat. Same steps: a private environment, the packages, the tool check.
# It installs into .venv only: the packages of requirements-dev.txt, and the pip package "ziglang"
# (Zig's C compiler) only if no C compiler is found. Run: ./setup.sh
set -u
cd "$(dirname "$0")" || exit 1

PY="${PYTHON:-python3}"
if ! command -v "$PY" >/dev/null 2>&1; then
    echo "Python 3 was not found. Install Python 3.10 or newer, then run ./setup.sh again."
    exit 1
fi

echo "Step 1 of 3: making a private Python environment in the folder .venv ..."
if [ ! -x .venv/bin/python ]; then
    "$PY" -m venv .venv || exit 1
fi
VPY=.venv/bin/python

echo "Step 2 of 3: installing the packages ..."
"$VPY" -m pip install --quiet --upgrade pip
"$VPY" -m pip install --quiet -r requirements-dev.txt || exit 1

echo "Step 3 of 3: checking the tools ..."
"$VPY" tools/tool_check.py
code=$?
if [ "$code" -eq 2 ]; then
    echo "No C compiler was found. Installing Zig's C compiler with pip ..."
    "$VPY" -m pip install --quiet ziglang || exit 1
    "$VPY" tools/tool_check.py
    code=$?
fi
exit "$code"
