"""Build the grid-pulse Windows console executable with PyInstaller."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys


PROJECT_DIR = Path(__file__).resolve().parent
DIST_DIR = PROJECT_DIR / "dist"
BUILD_DIR = PROJECT_DIR / "build"


def main() -> int:
    if os.name != "nt":
        print("This build script creates the Windows grid-pulse executable.")
        print("Run it from Windows where the Windows PyInstaller environment is active.")
        return 1

    try:
        import PyInstaller.__main__
    except ImportError:
        print("PyInstaller is not installed.")
        print("Install it with: py -m pip install -r requirements.txt")
        return 1

    for directory in (DIST_DIR, BUILD_DIR):
        if directory.exists():
            shutil.rmtree(directory)

    arguments = [
        str(PROJECT_DIR / "main.py"),
        "--name",
        "grid-pulse",
        "--console",
        "--onefile",
        "--noconfirm",
        "--clean",
        "--distpath",
        str(DIST_DIR),
        "--workpath",
        str(BUILD_DIR),
        "--specpath",
        str(BUILD_DIR),
    ]

    print("Building standalone grid-pulse.exe...")
    PyInstaller.__main__.run(arguments)

    executable = DIST_DIR / "grid-pulse.exe"
    if executable.is_file():
        print(f"Build complete: {executable}")
        return 0

    print("Build failed: grid-pulse.exe was not created.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
