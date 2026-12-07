# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build definition: one portable windowed NetMeter.exe."""

import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = os.path.abspath(os.getcwd())
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

ICON = os.path.join(ROOT, "assets", "netmeter.ico")
if not os.path.exists(ICON):
    from pathlib import Path

    from netmeter.icon import ensure_ico

    ensure_ico(Path(ICON))

datas = collect_data_files("customtkinter")
hiddenimports = [
    "PIL._tkinter_finder",
    "matplotlib.backends.backend_tkagg",
    "matplotlib.backends._backend_tk",
]
hiddenimports += collect_submodules("pystray")
hiddenimports += collect_submodules("customtkinter")

a = Analysis(
    ["main.py"],
    pathex=[ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "PyQt5",
        "PyQt6",
        "PySide2",
        "PySide6",
        "IPython",
        "pytest",
        "notebook",
        "jupyter",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="NetMeter",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ICON,
)
