#!/usr/bin/env bash
# One-click start: create .venv, install requirements once, launch TallyBridge.
set -e
cd "$(dirname "$0")"
PY="$(command -v python3 || command -v python)"
if [ ! -x .venv/bin/python ]; then
  echo "First run: setting up TallyBridge (one time, a few minutes)..."
  "$PY" -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -r requirements.txt
fi
export TALLYBRIDGE_LOCAL="${TALLYBRIDGE_LOCAL:-1}"
echo "Starting TallyBridge at http://127.0.0.1:${1:-8080}  (Ctrl+C to stop)"
exec .venv/bin/python app.py --port "${1:-8080}"
