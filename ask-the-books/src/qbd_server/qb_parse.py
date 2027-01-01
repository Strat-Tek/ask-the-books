from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Optional

import logging

from .qb_errors import QbError, classify_status

log = logging.getLogger("qbd")


@dataclass
class Reply:
    request_name: str
    status_code: str
    status_severity: str
    status_message: str
    element: ET.Element
    iterator_id: str = ""
    iterator_remaining: Optional[int] = None


_DTD = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)", re.IGNORECASE)


def _root(xml: str) -> ET.Element:
    body = xml.split("?>", 2)[-1] if xml.lstrip().startswith("<?") else xml
    if _DTD.search(xml):
        raise QbError("E12", raw="reply holds a DOCTYPE or ENTITY declaration")
    try:
        return ET.fromstring(body)
    except ET.ParseError as e:
        raise QbError("E12", raw="reply is not parseable XML: %s" % e)


def parse_reply(xml: str) -> Reply:
    root = _root(xml)
    msgs = root.find("QBXMLMsgsRs")
    if msgs is None or len(msgs) == 0:
        raise QbError("E12", raw="reply has no QBXMLMsgsRs element")
    rs = msgs[0]
    return Reply(
        request_name=rs.tag,
        status_code=rs.get("statusCode", ""),
        status_severity=rs.get("statusSeverity", ""),
        status_message=rs.get("statusMessage", ""),
        element=rs,
        iterator_id=rs.get("iteratorID", ""),
        iterator_remaining=_whole_number(rs.get("iteratorRemainingCount")),
    )


def _whole_number(value) -> Optional[int]:
    try:
        n = int(value) if value is not None and value.strip() != "" else None
    except ValueError:
        return None
    return n if n is None or n >= 0 else None


def status_only(reply: Reply) -> str:
    return "statusCode=%s severity=%s" % (reply.status_code, reply.status_severity)


def is_empty_answer(reply: Reply) -> bool:
    try:
        code = int(reply.status_code or "0")
    except ValueError:
        return False
    return 0 <= code <= 499 and reply.status_severity in ("Info", "Warn", "")


def checked_reply(xml: str) -> Reply:
    reply = parse_reply(xml)
    if reply.status_code not in ("", "0") and is_empty_answer(reply):
        log.info("reply status %s (%s) treated as an empty answer", reply.status_code, reply.status_severity)
        return reply
    key = classify_status(reply.status_code)
    if key is not None:
        raise QbError(
            key,
            raw=status_only(reply),
            extra={"status_code": reply.status_code, "status_message": reply.status_message},
        )
    return reply


def company_name(reply: Reply) -> str:
    name = reply.element.findtext("CompanyRet/CompanyName")
    if not name or not name.strip():
        raise QbError("E12", raw="CompanyRet/CompanyName missing in CompanyQueryRs")
    return name.strip()


def to_decimal(text: str) -> Decimal:
    t = (text or "").replace(",", "").replace("$", "").strip()
    if t.startswith("(") and t.endswith(")"):
        t = "-" + t[1:-1]
    try:
        return Decimal(t)
    except InvalidOperation:
        raise QbError("E12", raw="not a number in report cell")
