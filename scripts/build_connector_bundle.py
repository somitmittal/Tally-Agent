#!/usr/bin/env python3
"""Build the downloadable connector bundle + print its SHA-256.

Usage:
    python3 scripts/build_connector_bundle.py [--server https://app.example.com]
                                              [--out dist/]

The bundle is an unsigned Python-source zip (see
connector_agent/bundle.py for the honest scope). Publish the printed
SHA-256 next to the download so customers can verify the file.
"""
import argparse
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from connector_agent.bundle import BUNDLE_NAME, build_bundle  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", default="",
                        help="Server URL pre-filled into INSTALL.txt")
    parser.add_argument("--out", default="dist",
                        help="Output directory (default: dist/)")
    args = parser.parse_args()
    data = build_bundle(args.server)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / BUNDLE_NAME
    target.write_bytes(data)
    print(f"{target}  {len(data)} bytes")
    print(f"sha256  {hashlib.sha256(data).hexdigest()}")
    print("Unsigned developer bundle — not a signed Windows installer.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
