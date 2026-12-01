#!/usr/bin/env bash
# run_demo.sh: the Linux twin of "Run Demo.bat". Runs the elevator simulation with the allocator and
# shows the result. It installs nothing and downloads nothing. If this machine has no Python 3.10 or
# newer, or the run fails, it shows the recorded demo page instead.
# Run: ./run_demo.sh            (EX3_NO_BROWSER=1: print the page's path, open nothing)
cd "$(dirname "$0")" || exit 1
export PYTHONUTF8=1
if [ -x .venv/bin/python ]; then
    PY=.venv/bin/python
else
    PY="${PYTHON:-python3}"
fi
ARGS=()
if [ -n "${EX3_NO_BROWSER:-}" ]; then
    ARGS+=(--no-browser)
fi
if "$PY" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" 2>/dev/null; then
    "$PY" -m sim demo "${ARGS[@]}" "$@"
    RESULT=$?
    if [ "$RESULT" -eq 0 ]; then
        exit 0
    fi
else
    RESULT=1
    echo "This machine has no Python 3.10 or newer, so the simulation cannot run here."
fi
if [ -f docs/demo/index.html ]; then
    echo "Showing the recorded demo instead: docs/demo/index.html"
    if [ -z "${EX3_NO_BROWSER:-}" ]; then
        xdg-open docs/demo/index.html >/dev/null 2>&1
    fi
    exit 0
fi
exit "$RESULT"
