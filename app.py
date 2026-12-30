#!/usr/bin/env python3
"""
Tally AI Application Entrypoint
Run this to launch the modern web frontend and API server:
    python app.py
or with options:
    python app.py --port 8080
"""

import os
import sys
from pathlib import Path

# Ensure UTF-8 safe stdout/stderr on Windows (prevents CP1252 emoji crashes)
for _stream_name in ("stdout", "stderr"):
    _stream = getattr(sys, _stream_name, None)
    if _stream is None:
        setattr(sys, _stream_name, open(os.devnull, "w", encoding="utf-8"))
    elif hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

# Add current workspace to path
root_dir = Path(__file__).resolve().parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))

try:
    from web.server import run_web_server
except ModuleNotFoundError as exc:
    missing = exc.name or "a required package"
    print(f"\nTallyBridge cannot start yet: the Python package '{missing}' is not installed.")
    print("One-click fix (creates a private environment and installs everything):")
    print("  macOS / Linux:  ./start.sh")
    print("  Windows:        start.bat")
    print("Or manually:      python -m pip install -r requirements.txt")
    raise SystemExit(1)

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Tally AI Bridge Web Application")
    parser.add_argument("--port", type=int, default=8080, help="Port to bind web server (default: 8080)")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Host interface (default: 127.0.0.1)")
    args = parser.parse_args()
    # Local launcher: explicit local single-user opt-in (hosted
    # protections are the server default). Only on a loopback bind —
    # exposing this launcher on the network stays fail-closed hosted.
    if args.host in ("127.0.0.1", "localhost", "::1"):
        os.environ.setdefault("TALLYBRIDGE_LOCAL", "1")
    run_web_server(port=args.port, host=args.host)
