"""Build the downloadable connector bundle (honest scope).

The bundle is the connector_agent Python source plus the Windows
installer scaffolding, zipped with a SHA-256 manifest. It is NOT a
signed Windows installer: no code-signing certificate or tray UI
exists yet, and the download page says so plainly. What it does give
a customer today is an installable-by-hand agent: unzip, run the pair
command from the pairing wizard, then run the agent next to
TallyPrime. Stdlib only; deterministic zip (fixed timestamps, sorted
entries) so the published SHA-256 is reproducible from the same tree.
"""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

BUNDLE_VERSION = "0.3.0-dev"
BUNDLE_NAME = f"bridge-connector-{BUNDLE_VERSION}.zip"
_ROOT = Path(__file__).resolve().parent.parent

# Explicit allowlist: never sweep the repo (no state, no secrets, no
# tests, no __pycache__) into a customer download.
_FILES = (
    # tally_client.py is imported by the Tally executor at runtime;
    # without it a downloaded bundle cannot post. Its only third-party
    # deps (requests, defusedxml) are installed into the venv by the
    # one-click installer.
    "tally_client.py",
    "posting_checks.py",
    "connector_agent/__init__.py",
    "connector_agent/__main__.py",
    "connector_agent/agent.py",
    "connector_agent/tally_executor.py",
    "connector_agent/bundle.py",
    "connector_agent/README.md",
    "connector_agent/installer/README.md",
    "connector_agent/installer/install.ps1",
    "connector_agent/installer/install-connector.ps1",
    "connector_agent/installer/install-connector.bat",
    "connector_agent/installer/uninstall.ps1",
    "connector_agent/installer/bridge_connector.spec",
    "connector_agent/installer/tray_service_notes.md",
    "connector_agent/installer/auto_update_stub.py",
    "connector_agent/installer/verify-bundle.ps1",
)


def _install_text(server_url: str) -> str:
    server = (server_url or "https://YOUR-HOST").rstrip("/")
    return f"""Bridge connector {BUNDLE_VERSION} — install notes
====================================================

Honest status: this is an unsigned developer bundle (Python source),
not a signed Windows installer and not a tray app. Windows may warn
about unsigned scripts. Verify the SHA-256 on the connector page
matches this file before running anything, then run
connector_agent\installer\verify-bundle.ps1 to check every
file against MANIFEST.json (integrity, not publisher identity).

You need: Python 3.11+ on the Tally PC, TallyPrime open with your
company, and Tally's connectivity (ODBC/XML server) enabled.

ONE-CLICK (Windows):
1. Unzip this bundle somewhere permanent, e.g. C:\\BridgeAI\\Connector
2. In the web app, open "Connect Tally", register your company and
   mint a pairing code (one-time, expires in 15 minutes).
3. Double-click install-connector.bat in this folder. It creates a
   virtual environment (.venv-connector), installs requests +
   defusedxml into it, asks for the server address
   ({server}) and your pairing code, creates Desktop / Start Menu
   shortcuts plus a Startup shortcut (auto-start at sign-in), and
   starts the connector. No admin rights, no inbound port.
4. Back in the web app, use "Sync masters from Tally" so review
   matches your real ledgers. Auto-create missing ledgers is OFF by
   default.

MANUAL (any OS):
     python -m venv .venv-connector
     .venv-connector\\Scripts\\pip install requests defusedxml
     python -m connector_agent --server {server} pair --code XXXX-XXXX-XXXX --name "Office PC"
     python -m connector_agent --server {server} run --executor tally
     python -m connector_agent --server {server} status

The agent token is stored only in ~/.bridge-ai/agent-state.json.
To uninstall shortcuts + venv:
     powershell -ExecutionPolicy Bypass -File connector_agent\\installer\\install-connector.ps1 -Uninstall
Then revoke the agent in the web app and delete the state file.
Signed tray installer scaffolding is in connector_agent/installer/
— see its README for the release checklist.
"""


def build_bundle(server_url: str = "", root: Path | None = None) -> bytes:
    """Return deterministic zip bytes for the connector bundle."""
    base = Path(root) if root else _ROOT
    entries: dict[str, bytes] = {}
    for rel in _FILES:
        path = base / rel
        if not path.is_file():
            raise FileNotFoundError(f"bundle file missing: {rel}")
        entries[f"bridge-connector/{rel}"] = path.read_bytes()
    entries["bridge-connector/INSTALL.txt"] = _install_text(
        server_url).encode("utf-8")
    entries["bridge-connector/install-connector.bat"] = (
        "@echo off\r\n"
        "rem Bridge connector one-click install (unsigned bundle).\r\n"
        "rem Verify the bundle SHA-256 on the connector page first.\r\n"
        "setlocal\r\n"
        "title Bridge Connector install\r\n"
        'powershell -NoProfile -ExecutionPolicy Bypass -File '
        '"%~dp0connector_agent\\installer\\install-connector.ps1" %*\r\n'
        "set EXITCODE=%ERRORLEVEL%\r\n"
        "echo.\r\n"
        "pause\r\n"
        "exit /b %EXITCODE%\r\n").encode("utf-8")
    manifest = {
        "name": "Bridge connector",
        "version": BUNDLE_VERSION,
        "signed": False,
        "kind": "unsigned-python-source-bundle",
        "files": {
            name: hashlib.sha256(data).hexdigest()
            for name, data in sorted(entries.items())
        },
    }
    entries["bridge-connector/MANIFEST.json"] = json.dumps(
        manifest, indent=2, sort_keys=True).encode("utf-8")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in sorted(entries):
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.external_attr = 0o644 << 16
            zf.writestr(info, entries[name])
    return buffer.getvalue()


def bundle_info(server_url: str = "") -> dict:
    data = build_bundle(server_url)
    return {
        "name": "Bridge connector",
        "version": BUNDLE_VERSION,
        "filename": BUNDLE_NAME,
        "size_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "signed": False,
        "kind": "unsigned-python-source-bundle",
        "download_path": "/api/connector/download",
        "note": "Unsigned developer bundle (Python source + one-click "
                "Windows install script that creates a venv, shortcuts "
                "and auto-start), not a signed Windows installer or "
                "tray app yet.",
    }
