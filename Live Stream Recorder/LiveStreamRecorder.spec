# -*- mode: python ; coding: utf-8 -*-
"""Single-file, windowless V366 EXE. Mutable tools/state stay beside the EXE."""
from pathlib import Path

ROOT = Path(SPECPATH).resolve()
VENDOR = ROOT / "vendor"

required = [
    ROOT / "app.py",
    ROOT / "certs" / "cacert.pem",
    ROOT / "certs" / "CERTIFI-LICENSE.txt",
    VENDOR / "urllib3" / "__init__.py",
    ROOT / "hls_engine" / "dist" / "remux_worker.bundle.js",
]
missing = [str(path) for path in required if not path.is_file()]
if missing:
    raise SystemExit("Missing V366 PyInstaller inputs: " + "; ".join(missing))

a = Analysis(
    [str(ROOT / "app.py")],
    pathex=[str(ROOT), str(VENDOR)],
    binaries=[],
    datas=[
        (str(ROOT / "certs" / "cacert.pem"), "certs"),
        (str(ROOT / "certs" / "CERTIFI-LICENSE.txt"), "certs"),
        (str(ROOT / "vendor" / "urllib3"), "vendor/urllib3"),
        (
            str(ROOT / "hls_engine" / "dist" / "remux_worker.bundle.js"),
            "hls_engine/dist",
        ),
    ],
    hiddenimports=[
        "urllib3",
        "urllib3.util",
        "urllib3.util.timeout",
    ],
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
    name="LiveStreamRecorder",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
