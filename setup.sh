#!/usr/bin/env bash
# setup.sh: the Linux twin of Setup.bat. Prepares this folder for the tests and for the C allocator.
# It downloads into this folder only (the folder .venv). Run: ./setup.sh
cd "$(dirname "$0")" || exit 1
export PYTHONUTF8=1
PY="${PYTHON:-python3}"
if ! "$PY" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" 2>/dev/null; then
    echo "Python 3.10 or newer was not found. Install it, then run ./setup.sh again."
    exit 1
fi
exec "$PY" tools/setup_env.py
