#!/usr/bin/env bash
# run_tests.sh: the Linux twin of "Run Tests.bat". Runs every test and check and writes the test report.
# Run: ./run_tests.sh            (add --quick to skip the planted bugs, --no-save to only print)
# Set EX3_SANITIZE=1 to build the C code with the address and undefined-behaviour sanitizers.
cd "$(dirname "$0")" || exit 1
if [ -x .venv/bin/python ]; then
    PY=.venv/bin/python
else
    PY="${PYTHON:-python3}"
fi
exec "$PY" tools/test_report.py "$@"
