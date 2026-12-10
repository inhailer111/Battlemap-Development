# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for InfinityGrid Tabletop (Windows / Desktop standalone bundle)."""
import os
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_dynamic_libs, collect_submodules

WIN_DIR = Path(SPECPATH).resolve()
REPO_ROOT = WIN_DIR.parent
APP_ROOT = REPO_ROOT / "app"

if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

datas = [
    (str(APP_ROOT / "rulesets"), "rulesets"),
    (str(APP_ROOT / "multiclient" / "static"), "multiclient/static"),
]
if (WIN_DIR / "infinitygrid.ico").exists():
    datas.append((str(WIN_DIR / "infinitygrid.ico"), "windows"))
if (APP_ROOT / "core" / "assets").is_dir():
    datas.append((str(APP_ROOT / "core" / "assets"), "assets"))
if (APP_ROOT / "prefabs").is_dir():
    datas.append((str(APP_ROOT / "prefabs"), "prefabs"))

# Collect native Cython accelerator + shiboken6/PySide6 shared DLLs
binaries = []
for ext_file in (APP_ROOT / "core").glob("_fast_kernels*"):
    if ext_file.suffix in (".pyd", ".so", ".dylib"):
        binaries.append((str(ext_file), "core"))

binaries += collect_dynamic_libs("shiboken6")

# On Windows, explicitly bundle Microsoft Visual C++ 2015-2022 Runtime DLLs so fresh
# Windows 10/11 PCs without VC++ Redistributable never fail importing PySide6.QtCore.
if sys.platform == "win32":
    _msvc_dlls = (
        "vcruntime140.dll",
        "vcruntime140_1.dll",
        "msvcp140.dll",
        "msvcp140_1.dll",
        "msvcp140_2.dll",
        "concrt140.dll",
    )
    _search_dirs = [
        Path(sys.base_prefix),
        Path(sys.base_prefix) / "DLLs",
        Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32",
    ]
    try:
        import PySide6 as _ps6
        _search_dirs.insert(0, Path(_ps6.__file__).resolve().parent)
    except Exception:
        pass
    _seen = set()
    for _dll_name in _msvc_dlls:
        for _sdir in _search_dirs:
            _cand = _sdir / _dll_name
            if _cand.is_file() and _dll_name not in _seen:
                binaries.append((str(_cand), "."))
                _seen.add(_dll_name)
                break

hiddenimports = (
    collect_submodules("core")
    + collect_submodules("map_canvas")
    + collect_submodules("multiclient")
    + collect_submodules("ui_docks")
    + [
        "worldgen2",
        "shiboken6",
        "PySide6",
        "PySide6.QtCore",
        "PySide6.QtGui",
        "PySide6.QtWidgets",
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
]

icon_path = WIN_DIR / "infinitygrid.ico"

a = Analysis(
    [str(APP_ROOT / "battlemap2.py")],
    pathex=[str(APP_ROOT)],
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
