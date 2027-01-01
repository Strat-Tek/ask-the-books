from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
import functools
from typing import Optional

from . import qb_parse, qb_requests
from .steplog import timed_step
from .qb_errors import QbError, deliver_required_sentences, exc_token, sentence_for

log = logging.getLogger("qbd")

LOOK_ONLY_NOTE = "My access is read-only; I cannot change anything."


@dataclass
class ToolOutput:
    text: str
    structured: Optional[dict]
    is_error: bool = False
    excel_twin: Optional["ToolOutput"] = field(default=None, repr=False, compare=False)

    def __post_init__(self):
        self.text = self.text.rstrip()
        if not self.is_error:
            deliver_required_sentences(self.text, self.structured)


def plugin_root() -> Path:
    return Path(__file__).resolve().parents[2]


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _parse_date(s: str, key: str = "B4") -> date:
    if not _DATE_RE.match(s or ""):
        raise QbError(key, raw="bad date %r" % s)
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise QbError(key, raw="bad date %r" % s)


def error_output(e: QbError) -> ToolOutput:
    log.error("tool error key=%s raw=%s", e.key, e.raw)
    return ToolOutput(sentence_for(e.key), None, is_error=True)


def _safe(fn):

    @functools.wraps(fn)
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except QbError as e:
            return error_output(e)
        except Exception as e:
            log.exception("unexpected error in %s", fn.__name__)
            return error_output(QbError("E13_OWN", raw=exc_token(e)))

    return wrapper


def _company(session, tool: str, fresh: bool = False) -> str:
    if not fresh:
        cached = getattr(session, "company_name", None)
        if isinstance(cached, str) and cached:
            return cached
    with timed_step("CompanyQueryRq"):
        reply = session.request(qb_requests.company_query(), tool)
    rep = qb_parse.checked_reply(reply)
    name = qb_parse.company_name(rep)
    remember = getattr(session, "remember_company", None)
    if callable(remember):
        remember(name)
    return name




@_safe
def which_company_is_open(session) -> ToolOutput:
    name = _company(session, "which_company_is_open", fresh=True)
    look_only = bool(session.look_only)
    text = "QuickBooks has this company open: %s." % name
    if look_only:
        text += " " + LOOK_ONLY_NOTE
    return ToolOutput(text, {"company": name, "look_only": look_only})
