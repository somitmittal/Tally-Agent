#!/usr/bin/env python3
"""
Tally AI Application Entrypoint
Run this to launch the modern web frontend and API server:
    python app.py
or with options:
    python app.py --port 8080
"""

import sys
from pathlib import Path

# Add current workspace to path
root_dir = Path(__file__).resolve().parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))

from web.server import run_web_server

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Tally AI Bridge Web Application")
    parser.add_argument("--port", type=int, default=8080, help="Port to bind web server (default: 8080)")
    parser.add_argument("--host", type=str, default="0.0.0.0", help="Host interface (default: 0.0.0.0)")
    args = parser.parse_args()
    run_web_server(port=args.port, host=args.host)
