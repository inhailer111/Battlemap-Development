# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for InfinityGrid Tabletop (Windows / Desktop standalone bundle)."""
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve()

datas = [
    (str(ROOT / "rulesets"), "rulesets"),
    (str(ROOT / "multiclient" / "static"), "multiclient/static"),
]
if (ROOT / "packaging" / "infinitygrid.ico").exists():
    datas.append((str(ROOT / "packaging" / "infinitygrid.ico"), "packaging"))
if (ROOT / "core" / "assets").is_dir():
    datas.append((str(ROOT / "core" / "assets"), "assets"))
if (ROOT / "prefabs").is_dir():
    datas.append((str(ROOT / "prefabs"), "prefabs"))

# Include any compiled Cython extension binary (.pyd on Windows, .so on Linux/macOS)
binaries = []
for ext_file in (ROOT / "core").glob("_fast_kernels*"):
    if ext_file.suffix in (".pyd", ".so", ".dylib"):
        binaries.append((str(ext_file), "core"))

hiddenimports = (
    collect_submodules("core")
    + collect_submodules("map_canvas")
    + collect_submodules("multiclient")
    + collect_submodules("ui_docks")
    + [
        "worldgen2",
        "PySide6.QtSvg",
        "PySide6.QtXml",
    ]
)

excludes = [
    "tkinter",
    "unittest",
    "test",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DInput",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuick3D",
    "PySide6.QtQml",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtCharts",
    "PySide6.QtGraphs",
    "PySide6.QtDataVisualization",
    "PySide6.QtBluetooth",
    "PySide6.QtPositioning",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtWebSockets",
]

icon_path = ROOT / "packaging" / "infinitygrid.ico"

a = Analysis(
    [str(ROOT / "battlemap2.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="InfinityGrid",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    icon=str(icon_path) if icon_path.exists() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name="InfinityGrid",
)
