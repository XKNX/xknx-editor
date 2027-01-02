"""Locate the optional ETSApp host."""

import os
import platform
import sys
from pathlib import Path


def binary() -> Path | None:
    machine = platform.machine().lower()
    arch = {"x86_64": "x64", "amd64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(
        machine
    )
    system = {"win32": "win", "linux": "linux", "darwin": "osx"}.get(sys.platform)
    rid = f"{system}-{arch}"
    if rid not in {"win-x64", "win-arm64", "linux-x64", "linux-arm64", "osx-arm64"}:
        return None
    name = "config-app-host.exe" if system == "win" else "config-app-host"
    path = Path(__file__).parent / "_prebuilt" / rid / name
    return path if path.is_file() and os.access(path, os.X_OK) else None
