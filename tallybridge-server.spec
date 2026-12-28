# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

datas = [
    ("web/static", "web/static"),
    ("sample_data", "sample_data"),
]
binaries = []
hiddenimports = [
    "web",
    "web.server",
    "ai_parser",
    "pipeline",
    "tally_client",
    "mock_tally_server",
    "openpyxl",
    "pandas",
    "pypdf",
    "fitz",
    "msoffcrypto",
    "olefile",
    "cryptography",
    "xlrd",
    "rapidocr_onnxruntime",
    "onnxruntime",
    "cv2",
    "PIL",
    "defusedxml",
    "requests",
    "dotenv",
    "openai",
    "thefuzz",
    "Levenshtein",
    "rich",
]

for pkg in ["rapidocr_onnxruntime", "onnxruntime"]:
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception:
        pass

a = Analysis(
    ["app.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="tallybridge-server",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
)
