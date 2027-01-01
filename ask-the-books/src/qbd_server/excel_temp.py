from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Optional

TEMP_DIR_NAME = "ask-the-books-excel"
TEMP_FILE_MAX_AGE_SECONDS = 300.0


def default_temp_dir() -> Path:
    import tempfile

    return Path(tempfile.gettempdir()) / TEMP_DIR_NAME


def _is_link(p: Path) -> bool:
    try:
        if p.is_symlink():
            return True
        isj = getattr(os.path, "isjunction", None)
        return bool(isj and isj(str(p)))
    except OSError:
        return False


def clear_open_files(temp_dir: Optional[Path] = None, older_than: float = TEMP_FILE_MAX_AGE_SECONDS, now: Optional[float] = None) -> None:
    d = Path(temp_dir) if temp_dir is not None else default_temp_dir()
    clock = time.time() if now is None else now
    try:
        if not d.is_dir() or _is_link(d):
            return
        for f in d.iterdir():
            if f.suffix.lower() != ".xltx" or not f.is_file() or _is_link(f):
                continue
            try:
                if older_than > 0 and clock - f.stat().st_mtime < older_than:
                    continue
                f.unlink()
            except OSError:
                pass
    except OSError:
        return


ASSOCF_INIT_IGNOREUNKNOWN = 0x400
ASSOCSTR_COMMAND = 1


def _command_program_exists(command: str) -> bool:
    c = command.strip()
    if not c:
        return False
    exe = c[1:c.index('"', 1)] if c.startswith('"') and '"' in c[1:] else c.split(" ")[0]
    return os.path.isfile(os.path.expandvars(exe))


def _has_handler(path: str) -> bool:
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        ext = os.path.splitext(path)[1]
        if not ext:
            return False
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        hr = ctypes.windll.shlwapi.AssocQueryStringW(ASSOCF_INIT_IGNOREUNKNOWN, ASSOCSTR_COMMAND, ext, None, buf, ctypes.byref(size))
        cmd = buf.value.strip().lower()
        if hr != 0 or not cmd or "openwith.exe" in cmd:
            return False
        return _command_program_exists(buf.value)
    except (OSError, AttributeError, ValueError):
        return False


def _launch_via_shell(path: str) -> None:
    import subprocess

    from .system_programs import explorer_exe

    subprocess.Popen('"%s" "%s"' % (explorer_exe(), path), close_fds=True)


def open_with_windows(path: str) -> None:
    if not _has_handler(path):
        raise OSError("no program opens this workbook")
    _launch_via_shell(path)
