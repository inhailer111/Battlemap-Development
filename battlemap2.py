#!/usr/bin/env python3
"""InfinityGrid Tabletop - Launcher Entry Point."""
import multiprocessing
import os
import sys
from pathlib import Path

if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    ROOT = Path(sys._MEIPASS).resolve()
    if sys.platform == "win32":
        _exe_dir = Path(sys.executable).resolve().parent
        _dll_dirs = [
            _exe_dir,
            ROOT,
            ROOT / "PySide6",
            ROOT / "shiboken6",
        ]
        _path_parts = []
        for _d in _dll_dirs:
            if _d.is_dir():
                _s = str(_d)
                _path_parts.append(_s)
                if hasattr(os, "add_dll_directory"):
                    try:
                        os.add_dll_directory(_s)
                    except OSError:
                        pass
        if _path_parts:
            os.environ["PATH"] = os.pathsep.join(_path_parts) + os.pathsep + os.environ.get("PATH", "")
else:
    ROOT = Path(__file__).resolve().parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ui_docks.main_window import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    if "--smoke-test" in sys.argv:
        from PySide6.QtWidgets import QApplication
        from ui_docks.main_window import MainWindow
        _app = QApplication([sys.argv[0]])
        _win = MainWindow()
        assert len(_win.ruleset_manager.get_available_systems()) >= 5
        print("INFINITYGRID_SMOKE_TEST_OK")
        os._exit(0)
    main()
