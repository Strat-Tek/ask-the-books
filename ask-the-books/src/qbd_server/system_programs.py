from __future__ import annotations

import ntpath
import os

FALLBACK_ROOT = "C:\\Windows"


def windows_folder() -> str:
    return os.environ.get("SystemRoot") or FALLBACK_ROOT


def windows_program(*parts: str) -> str:
    return ntpath.join(windows_folder(), *parts)


def tasklist_exe() -> str:
    return windows_program("System32", "tasklist.exe")


def explorer_exe() -> str:
    return windows_program("explorer.exe")
