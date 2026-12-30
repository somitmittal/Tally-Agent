# PyInstaller spec for the Bridge connector (Windows).
# Build from repo root:  pyinstaller connector_agent/installer/bridge_connector.spec
# Console build for now; switch console=False when the tray UI lands
# (see tray_service_notes.md). No UPX: it trips antivirus heuristics.
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, "..", ".."))

a = Analysis(
    [os.path.join(ROOT, "connector_agent", "__main__.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[],
    hiddenimports=["connector_agent.agent", "connector_agent.tally_executor"],
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "test", "unittest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="BridgeConnector",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,  # TODO(tray): False once the tray UI is the entry point
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,  # TODO(release): sign before distribution
    entitlements_file=None,
)
