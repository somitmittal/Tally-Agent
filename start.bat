@echo off
rem One-click start: create .venv, install requirements once, launch TallyBridge.
cd /d %~dp0
if not exist .venv\Scripts\python.exe (
  echo First run: setting up TallyBridge ^(one time, a few minutes^)...
  py -m venv .venv || python -m venv .venv
  .venv\Scripts\python -m pip install --upgrade pip
  .venv\Scripts\python -m pip install -r requirements.txt
)
if not defined TALLYBRIDGE_LOCAL set TALLYBRIDGE_LOCAL=1
echo Starting TallyBridge at http://127.0.0.1:8080  (Ctrl+C to stop)
.venv\Scripts\python app.py --port 8080
