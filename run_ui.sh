#!/usr/bin/env bash
# Quick launcher for Tally AI Web UI
set -e

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null 2>&1 && pwd )"
cd "$DIR"

# Prefer virtual environment python if present
if [ -f "./venv/bin/python" ]; then
    PYTHON_BIN="./venv/bin/python"
elif [ -f "./.venv/bin/python" ]; then
    PYTHON_BIN="./.venv/bin/python"
else
    PYTHON_BIN="python3"
fi

export TALLYBRIDGE_LOCAL="${TALLYBRIDGE_LOCAL:-1}"
PORT="${1:-8080}"
echo "Starting Tally AI Web UI on port $PORT..."
"$PYTHON_BIN" app.py --port "$PORT"
