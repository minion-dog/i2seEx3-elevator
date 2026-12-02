#!/usr/bin/env bash
# flash_board.sh: the Linux twin of "Flash Board.bat". Writes the ready program to the ESP32 board on the
# USB cable and checks that it answers. Needs ./setup.sh once (it installs the board packages).
# Run: ./flash_board.sh            (--port PORT: which board; --image FILE: a local image; --dry-run)
# Wi-Fi is optional: line 1 the network name, line 2 the password, in wifi.local.txt next to this file.
cd "$(dirname "$0")" || exit 1
export PYTHONUTF8=1
if [ -f .venv/ex3-setup-ok.txt ]; then
    PY=.venv/bin/python
elif [ -n "${PYTHON:-}" ]; then
    PY="$PYTHON"   # a machine that already has the board packages (CI)
else
    echo "Writing to the board needs a one-time setup. Run ./setup.sh first, then this file again."
    exit 2
fi
exec "$PY" tools/flash_board.py "$@"
