#!/usr/bin/env bash
# run_tests.sh: the Linux twin of "Run Tests.bat". Runs every test and check and writes the test report.
# Run: ./run_tests.sh            (--quick: under a minute; --no-save: only print)
# Set EX3_SANITIZE=1 to build the C code with the sanitizers.
cd "$(dirname "$0")" || exit 1
export PYTHONUTF8=1
if [ -f .venv/ex3-setup-ok.txt ]; then
    PY=.venv/bin/python
else
    PY="${PYTHON:-python3}"   # a machine that already has the test packages (CI, the build machine)
fi
exec "$PY" tools/test_report.py "$@"
