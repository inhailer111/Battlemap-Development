"""Cross-platform path resolution for both source runs and frozen Windows/desktop executables.

- When running from source (`not sys.frozen`), `BUNDLE_ROOT` and `DATA_ROOT` both point to
  the repository root so development behavior is 100% unchanged.
- When running from a PyInstaller `.exe` (`sys.frozen`):
  - `BUNDLE_ROOT` points to `sys._MEIPASS` (read-only bundled static assets & templates).
  - `DATA_ROOT` uses the folder containing `InfinityGrid.exe` when writable (portable zip),
    or falls back to `~/Documents/InfinityGrid` when installed into a read-only folder such
    as `C:\\Program Files\\InfinityGrid`.
"""
import os
import shutil
import sys
from pathlib import Path

IS_FROZEN: bool = bool(getattr(sys, "frozen", False))


def _resolve_bundle_root() -> Path:
    if IS_FROZEN and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS).resolve()
    return Path(__file__).resolve().parent.parent


def _is_dir_writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".ig_write_test_{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _resolve_data_root() -> Path:
    if not IS_FROZEN:
        return _resolve_bundle_root()
    exe_dir = Path(sys.executable).resolve().parent
    # Portable mode: if exe folder is writable (and not inside Program Files), keep data beside exe
    prog_files = [
        os.environ.get("ProgramFiles", ""),
        os.environ.get("ProgramFiles(x86)", ""),
    ]
    in_program_files = any(
        pf and str(exe_dir).lower().startswith(str(Path(pf).resolve()).lower())
        for pf in prog_files
    )
    if not in_program_files and _is_dir_writable(exe_dir):
        return exe_dir
    docs_dir = Path.home() / "Documents" / "InfinityGrid"
    docs_dir.mkdir(parents=True, exist_ok=True)
    return docs_dir


BUNDLE_ROOT: Path = _resolve_bundle_root()
DATA_ROOT: Path = _resolve_data_root()


def bundle_path(*parts: str) -> Path:
    """Return a path inside the read-only bundle (or repo root when running from source)."""
    return BUNDLE_ROOT.joinpath(*parts)


def data_path(*parts: str) -> Path:
    """Return a writable campaign/user data path."""
    return DATA_ROOT.joinpath(*parts)


def seed_data_dir(*parts: str) -> Path:
    """Ensure a writable data directory exists and seed any missing default files from the bundle."""
    dst = DATA_ROOT.joinpath(*parts)
    dst.mkdir(parents=True, exist_ok=True)
    if IS_FROZEN:
        src = BUNDLE_ROOT.joinpath(*parts)
        if src.is_dir() and src.resolve() != dst.resolve():
            for item in src.rglob("*"):
                rel = item.relative_to(src)
                target = dst / rel
                if item.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                elif not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        shutil.copy2(item, target)
                    except OSError:
                        pass
    return dst
