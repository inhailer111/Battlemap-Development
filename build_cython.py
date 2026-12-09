#!/usr/bin/env python3
"""Compile optional Cython native kernels (`core/_fast_kernels*.so`) with -O3.

Run once (or after editing `core/_fast_kernels.pyx`):
    python3 build_cython.py

If not built on another machine, InfinityGrid automatically falls back to pure Python.
"""
import os
import subprocess
import sys
import sysconfig
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PYX = ROOT / "core" / "_fast_kernels.pyx"
C_FILE = ROOT / "core" / "_fast_kernels.c"
EXT_SUFFIX = sysconfig.get_config_var("EXT_SUFFIX") or ".so"
OUT_SO = ROOT / "core" / f"_fast_kernels{EXT_SUFFIX}"


def build():
    inc = sysconfig.get_path("include")
    if not inc or not os.path.exists(os.path.join(inc, "Python.h")):
        raise RuntimeError(f"Python.h not found in {inc!r}; install python3-dev to build Cython kernels.")

    print(f"[1/2] Cythonizing {PYX.name} -> {C_FILE.name}...")
    subprocess.run(["cython", "-3", str(PYX), "-o", str(C_FILE)], check=True)

    cmd = [
        "gcc",
        "-O3",
        "-march=native",
        "-ffast-math",
        "-shared",
        "-fPIC",
        f"-I{inc}",
        str(C_FILE),
        "-lm",
        "-o",
        str(OUT_SO),
    ]
    print(f"[2/2] Compiling {OUT_SO.name} with gcc -O3...")
    subprocess.run(cmd, check=True)

    # Clean intermediate .c file to keep repo tidy
    try:
        C_FILE.unlink()
    except OSError:
        pass
    print(f"Done! Built {OUT_SO}")


if __name__ == "__main__":
    build()
