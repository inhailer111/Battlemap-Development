@echo off
setlocal
cd /d "%~dp0.."

echo ============================================================
echo   InfinityGrid Tabletop - Windows EXE Builder
echo ============================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python 3.11+ not found on PATH. Install Python from python.org first.
    pause
    exit /b 1
)

if not exist ".venv-build" (
    echo [1/5] Creating build virtual environment...
    python -m venv .venv-build
)
call .venv-build\Scripts\activate.bat

echo [2/5] Installing runtime and build dependencies...
python -m pip install --upgrade pip
pip install -r windows\requirements-build.txt

echo [3/5] Compiling native Windows Cython acceleration kernels...
set PORTABLE_BUILD=1
python other\build_cython.py
if errorlevel 1 (
    echo [WARN] Cython build skipped (no C++ Build Tools installed) - falling back to pure Python.
)

echo [4/5] Building standalone InfinityGrid.exe via PyInstaller...
pyinstaller --noconfirm --clean --distpath dist --workpath build windows\InfinityGrid.spec
if errorlevel 1 (
    echo [ERROR] PyInstaller build failed!
    pause
    exit /b 1
)

echo [5/5] Checking for Inno Setup (optional Windows Installer)...
set ISCC="C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
if exist %ISCC% (
    %ISCC% windows\installer.iss
    echo Built Windows Installer: Output\InfinityGrid-Setup.exe
) else (
    echo Inno Setup 6 not installed; skipping windows\installer.iss.
)

echo.
echo ============================================================
echo   BUILD COMPLETE!
echo   Standalone EXE: dist\InfinityGrid\InfinityGrid.exe
echo ============================================================
pause
