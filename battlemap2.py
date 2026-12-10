#!/usr/bin/env python3
"""InfinityGrid Tabletop - Launcher Entry Point."""
import multiprocessing
import sys
from pathlib import Path

if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    ROOT = Path(sys._MEIPASS).resolve()
else:
    ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ui_docks.main_window import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
