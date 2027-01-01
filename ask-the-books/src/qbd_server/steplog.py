from __future__ import annotations

import contextlib
import logging
import time

log = logging.getLogger("qbd")


@contextlib.contextmanager
def timed_step(name: str):
    t0 = time.perf_counter()
    try:
        yield
    finally:
        log.info("step %s ms=%d", name, round((time.perf_counter() - t0) * 1000))
