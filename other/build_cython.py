#!/usr/bin/env python3
"""Compile optional Cython native kernels (`app/core/_fast_kernels*.so` / `.pyd`).

Run once (or after editing `app/core/_fast_kernels.pyx`):
    python3 other/build_cython.py

Supports both Linux/macOS (gcc -O3) and Windows (MSVC via setuptools/Cython).
Set `PORTABLE_BUILD=1` to avoid `-march=native` when building distributable binaries.
If not built on another machine, InfinityGrid automatically falls back to pure Python.
"""
import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_ROOT = REPO_ROOT / "app"
PYX = APP_ROOT / "core" / "_fast_kernels.pyx"
C_FILE = APP_ROOT / "core" / "_fast_kernels.c"
EXT_SUFFIX = sysconfig.get_config_var("EXT_SUFFIX") or (".pyd" if os.name == "nt" else ".so")
OUT_EXT = APP_ROOT / "core" / f"_fast_kernels{EXT_SUFFIX}"


def _build_with_setuptools():
    from Cython.Build import cythonize
    from setuptools import Extension, setup

    extra_compile = ["/O2", "/fp:fast"] if os.name == "nt" else ["-O3", "-ffast-math"]
    if os.name != "nt" and os.environ.get("PORTABLE_BUILD") != "1":
        extra_compile.append("-march=native")

    ext = Extension(
        name="core._fast_kernels",
        sources=[str(PYX)],
        extra_compile_args=extra_compile,
    )
    prev_argv = sys.argv[:]
    prev_cwd = os.getcwd()
    try:
        os.chdir(APP_ROOT)
        sys.argv = [prev_argv[0], "build_ext", "--inplace"]
        setup(
            name="infinitygrid-fast-kernels",
            ext_modules=cythonize([ext], language_level="3", force=True),
        )
    finally:
        sys.argv = prev_argv
        os.chdir(prev_cwd)

    for cleanup in (C_FILE, APP_ROOT / "build"):
        try:
            if cleanup.is_dir():
                shutil.rmtree(cleanup)
            elif cleanup.exists():
                cleanup.unlink()
        except OSError:
            pass
    print(f"Done! Built {OUT_EXT}")


def build():
    if os.name == "nt" or shutil.which("gcc") is None:
        print(f"Building {OUT_EXT.name} via Cython + setuptools...")
        _build_with_setuptools()
        return

    inc = sysconfig.get_path("include")
    if not inc or not os.path.exists(os.path.join(inc, "Python.h")):
        raise RuntimeError(f"Python.h not found in {inc!r}; install python3-dev to build Cython kernels.")

    print(f"[1/2] Cythonizing {PYX.name} -> {C_FILE.name}...")
    subprocess.run([sys.executable, "-m", "cython", "-3", str(PYX), "-o", str(C_FILE)], check=True)

    cmd = ["gcc", "-O3", "-ffast-math", "-shared", "-fPIC", f"-I{inc}", str(C_FILE), "-lm", "-o", str(OUT_EXT)]
    if os.environ.get("PORTABLE_BUILD") != "1":
        cmd.insert(2, "-march=native")
    print(f"[2/2] Compiling {OUT_EXT.name} with gcc -O3...")
    subprocess.run(cmd, check=True)

    try:
        C_FILE.unlink()
    except OSError:
        pass
    print(f"Done! Built {OUT_EXT}")


if __name__ == "__main__":
    build()
