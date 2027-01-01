from __future__ import annotations

import ctypes
import logging
import os
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from . import APP_NAME
from .qb_errors import exc_token, sentence_for

log = logging.getLogger("qbd")


S = {
    "bits_ok": "This program is running as a 64-bit program, which QuickBooks Desktop Enterprise needs.",
    "bits_bad": "This program is running as a 32-bit program, and QuickBooks Desktop Enterprise needs a 64-bit one. Ask whoever looks after your computers to install the 64-bit version of uv and Python.",
    "elev_ok": "This program is not running as an administrator, which is how QuickBooks expects it.",
    "elev_bad": "This program is running as a Windows administrator. QuickBooks may refuse it that way, so if a later step fails, close Claude and open it again the normal way, without 'Run as administrator'.",
    "elev_unknown": "I could not tell whether this program is running as an administrator.",
    "qb_running": "QuickBooks is open on this computer.",
    "qb_not_running": "QuickBooks is not open on this computer. Open QuickBooks and your company file, then run this check again.",
    "company_ok": "QuickBooks has this company open: {company}.",
    "approved": "QuickBooks has approved " + APP_NAME + " for this company file.",
    "look_only_ok": "This program asked QuickBooks for read-only access and QuickBooks accepted that. It can only read; it cannot change anything.",
    "look_only_bad": "QuickBooks did not confirm read-only access for this program, so I will not claim it. The details are in the log file for support.",
    "skipped": "Not checked, because an earlier step is not ready.",
    "excel": "Reports open in Excel as a new workbook. Use Save As in Excel to keep one.",
    "log_ok": "The log folder is writable, so support has something to read if anything goes wrong.",
    "log_bad": "I cannot write to the log folder, so support would have nothing to read if something goes wrong.",
}


@dataclass
class Check:
    id: str
    status: str
    sentence: str

    def as_dict(self) -> dict:
        return {"id": self.id, "status": self.status, "sentence": self.sentence}


@dataclass
class SetupReport:
    checks: list = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return all(c.status != "NOT READY" for c in self.checks)

    def text(self) -> str:
        head = "Setup check: everything needed is ready." if self.ready else "Setup check: something is not ready yet."
        lines = [head] + ["%s: %s" % (c.status, c.sentence) for c in self.checks]
        return "\n".join(lines)

    def structured(self) -> dict:
        return {"ready": self.ready, "checks": [c.as_dict() for c in self.checks]}




def default_is_64bit() -> bool:
    return struct.calcsize("P") == 8


def default_is_elevated() -> Optional[bool]:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return None


def _writable_dir(p: Path) -> bool:
    try:
        return p.is_dir() and os.access(str(p), os.W_OK)
    except Exception:
        return False




def run_checks(
    company_probe: Callable[[], dict],
    process_check: Callable[[], bool],
    log_dir: Optional[Path] = None,
    is_64bit: Callable[[], bool] = default_is_64bit,
    is_elevated: Callable[[], Optional[bool]] = default_is_elevated,
) -> SetupReport:
    rep = SetupReport()
    add = lambda i, st, s: rep.checks.append(Check(i, st, s))

    if is_64bit():
        add("64bit", "PASS", S["bits_ok"])
    else:
        add("64bit", "NOT READY", S["bits_bad"])

    el = is_elevated()
    if el is False:
        add("not_elevated", "PASS", S["elev_ok"])
    elif el is True:
        add("not_elevated", "NOTE", S["elev_bad"])
    else:
        add("not_elevated", "NOTE", S["elev_unknown"])

    running = bool(process_check())
    add("quickbooks_running", "PASS" if running else "NOT READY", S["qb_running"] if running else S["qb_not_running"])

    if not running:
        for i in ("company_open", "approved", "look_only"):
            add(i, "NOT READY", S["skipped"])
    else:
        try:
            info = company_probe() or {}
            add("company_open", "PASS", S["company_ok"].format(company=info.get("company", "")))
            add("approved", "PASS", S["approved"])
            if info.get("look_only") is True:
                add("look_only", "PASS", S["look_only_ok"])
            else:
                add("look_only", "NOT READY", S["look_only_bad"])
        except Exception as e:
            log.info("check_setup company probe failed: %s", exc_token(e))
            sentence = getattr(e, "sentence", None) or sentence_for("E13_OWN")
            key = getattr(e, "key", "")
            add("company_open", "NOT READY", sentence)
            add("approved", "NOT READY" if key in ("E3", "E4", "E14") else "NOTE", S["skipped"])
            add("look_only", "NOT READY", S["skipped"])

    add("excel", "NOTE", S["excel"])

    if log_dir is not None:
        ok = _writable_dir(Path(log_dir))
        add("log_folder", "PASS" if ok else "NOT READY", S["log_ok"] if ok else S["log_bad"])
    return rep
