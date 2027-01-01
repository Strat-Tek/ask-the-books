from __future__ import annotations

import threading

from .qb_errors import QbError

MUTEX_NAME = "Local\\ClaudeForQBD-RequestLock"
WAIT_SECONDS = 30.0


class RequestLock:
    def __init__(self, name: str = MUTEX_NAME, wait_seconds: float = WAIT_SECONDS):
        self.name = name
        self.wait_seconds = wait_seconds
        self._handle = None
        self._fallback = threading.Lock()
        self._use_win = False
        try:
            import win32event

            self._win32event = win32event
            self._handle = win32event.CreateMutex(None, False, name)
            self._use_win = True
        except Exception:
            self._use_win = False

    def __enter__(self):
        if self._use_win:
            rc = self._win32event.WaitForSingleObject(self._handle, int(self.wait_seconds * 1000))
            if rc not in (0, 128):
                raise QbError("E11", raw="mutex wait result %s after %ss" % (rc, self.wait_seconds))
        else:
            if not self._fallback.acquire(timeout=self.wait_seconds):
                raise QbError("E11", raw="in-process lock timeout")
        return self

    def __exit__(self, *exc):
        if self._use_win:
            self._win32event.ReleaseMutex(self._handle)
        else:
            self._fallback.release()
        return False

    def close(self):
        if self._use_win and self._handle is not None:
            try:
                import win32api

                win32api.CloseHandle(self._handle)
            except Exception:
                pass
            self._handle = None
