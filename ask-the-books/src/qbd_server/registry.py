from __future__ import annotations

import calendar
import copy
import gc
import json
import logging
import re
import threading
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Callable, Optional

import jsonschema

from . import bills_due
from . import calculate
from . import display
from . import excel_export as xe
from . import lookup_requests as lr
from . import lookup_tools as lt
from .lookup_parse import ACCOUNT_TYPE_NAMES
from . import qb_parse as qp, qb_session, report_requests as rq, report_tools as rt, setup_check as sc, tools
from .qb_errors import QbError, SENTENCES, _sentence_regexes, put_limit_sentence, sentence_for
from .report_parse import amount_key
from . import lookup_parse as lp, report_parse as rp
from .tools import ToolOutput

log = logging.getLogger("qbd")

HOLD_SECONDS = 600.0
NOT_HELD = frozenset({"save_report_as_excel", "check_setup", "which_company_is_open", "calculate"})
CHECK_AGAIN = {"type": "boolean", "default": False,
               "description": "True only when the person asks to check again or says the figures may have changed: the saved copy of the last answer is skipped and QuickBooks is asked."}


def _today() -> date:
    return date.today()


def _hhmm() -> str:
    return datetime.now().strftime("%H:%M")


PERIODS = list(rq.MACROS)
AS_OF_PERIODS = [w for w in PERIODS if w != "last_week"]
BASES = ["Accrual", "Cash"]
ROUTE_PREFIX = "Reads the QuickBooks Desktop Enterprise company file open on this computer: "


def route_description(text: str) -> str:
    return ROUTE_PREFIX + text



def _s(desc: str, **extra) -> dict:
    return {"type": "string", "description": desc, **extra}


def _enum(values, desc: str = "", default: Optional[str] = None) -> dict:
    d: dict = {"type": "string", "enum": list(values)}
    if desc:
        d["description"] = desc
    if default is not None:
        d["default"] = default
    return d


def _int(lo: int, hi: int, default: int, desc: str = "") -> dict:
    d = {"type": "integer", "minimum": lo, "maximum": hi, "default": default}
    if desc:
        d["description"] = desc
    return d


def _bool(default: bool, desc: str = "") -> dict:
    d = {"type": "boolean", "default": default}
    if desc:
        d["description"] = desc
    return d


WORDING_OVERRIDES = {
    "RN3": "This is not a forecast. For a projection, QuickBooks has its own cash forecast among its reports.",
    "RU1": "Figures as of {time}, read earlier in this conversation. Say check again and I will ask QuickBooks once more.",
    "L1": "QuickBooks shows this notice for this sign-in: \"This report will only display transaction types that you are permitted to view and report may go out of balance.\"",
}


def tool_sentence(key: str, now: Optional[float] = None, **fill) -> str:
    text = WORDING_OVERRIDES.get(key)
    if text is None:
        return sentence_for(key, now=now, **fill)
    if "{hhmm}" in text:
        text = text.replace("{hhmm}", time.strftime("%H:%M", time.localtime(now)))
    for k, v in fill.items():
        text = text.replace("{" + k + "}", str(v))
    return text


_MONTHS = ["january", "february", "march", "april", "may", "june",
           "july", "august", "september", "october", "november", "december"]
_QB_DATE_RE = re.compile(r"^As of ([A-Z][a-z]+) (\d{1,2}), (\d{4})$")
_ISO_DATE_STR = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"}
_COMPARE_PERIOD_OBJ_SCHEMA = {
    "oneOf": [
        {"type": "object", "properties": {"from_date": _ISO_DATE_STR, "to_date": _ISO_DATE_STR},
         "required": ["from_date", "to_date"], "additionalProperties": False},
        {"type": "object", "properties": {"as_of_date": _ISO_DATE_STR},
         "required": ["as_of_date"], "additionalProperties": False},
    ]
}
_PERIOD_ARGUMENTS = ("period", "from_date", "to_date", "as_of_date", "since_date", "date", "period_a", "period_b",
                     "not_sold_in", "not_sold_in_from_date", "not_sold_in_to_date")
_SINGLE_DAY_ARGUMENTS = ("as_of_date", "since_date", "date")


def schema_sentence_key(e) -> str:
    path = list(e.absolute_path)
    first = path[0] if path else None
    if first in _PERIOD_ARGUMENTS:
        return "B8" if first in _SINGLE_DAY_ARGUMENTS else "B4"
    if e.validator == "enum":
        return "B5"
    if e.validator == "maxLength" and first == "summary_lines":
        return "E23"
    if e.validator in ("minimum", "maximum") or (e.validator == "type" and e.validator_value == "integer"):
        return "B7"
    return "B6"


def _is_total_row(r) -> bool:
    if not isinstance(r, dict):
        return False
    label = str(r.get("label") or "").strip().lower()
    return r.get("kind") in ("total", "subtotal") or label == "total" or label in rt.KEY_TOTAL_LABELS


def _date_words(d: date) -> str:
    return "%s %d, %d" % (_MONTHS[d.month - 1].capitalize(), d.day, d.year)


def _parse_qb_date(report_dates) -> Optional[tuple]:
    if not isinstance(report_dates, str):
        return None
    m = _QB_DATE_RE.match(report_dates.strip())
    if not m:
        return None
    month_word, day_str, year_str = m.groups()
    m_low = month_word.lower()
    if m_low not in _MONTHS:
        return None
    qb_month = _MONTHS.index(m_low) + 1
    qb_year = int(year_str)
    try:
        date(qb_year, qb_month, int(day_str))
    except ValueError:
        return None
    return (qb_month, qb_year, "%s %s, %s" % (month_word, day_str, year_str))


_DATE_WINDOW_NOTE = ("Use the person's period word or dates, or the dates a roundup part returned, and choose no date window of your own; open or unpaid "
                     "transactions, and what was charged a named customer before, read all dates.")
_PERIOD_BASE_NOTE = ("A period word; QuickBooks works out the dates itself (its fiscal quarter and fiscal year). Prefer this over dates. "
                     + _DATE_WINDOW_NOTE
                     + " Never write a period setting's name, such as this_quarter_to_date, in the answer.")
_DEFAULT_TODAY_CLOCK_NOTE = "Default as of today by QuickBooks' own clock."
_DEFAULT_QUARTER_CLOCK_NOTE = "Default last fiscal quarter by QuickBooks' own clock."
_TOP_NAMED_ONLY_NOTE = "Only when the person names how many; leave it out otherwise."
_FROM_TO_DESC = "Only the person's own dates or the dates a roundup part returned."

PERIOD = _enum(PERIODS, _PERIOD_BASE_NOTE + " For a month named with no year, send `month`: the server takes the year from QuickBooks' own date.")
PERIOD_AS_OF = _enum(AS_OF_PERIODS, _PERIOD_BASE_NOTE)
LAST_12_MONTHS = "last_12_months"
MONTH = _enum(_MONTHS, "A month the person named with no year. The server reads the latest such month that has begun by QuickBooks' own date and says which year it used. Not with period or dates.")
FROM = _s("Start date, YYYY-MM-DD. Give both from_date and to_date, or neither. Wins over period. " + _DATE_WINDOW_NOTE + " " + _FROM_TO_DESC)
TO = _s("End date, YYYY-MM-DD. " + _FROM_TO_DESC)
AS_OF = _s("As-of date, YYYY-MM-DD. Wins over period.")
BASIS = _enum(BASES, "Accounting basis.", "Accrual")
SUMMARY_BASIS = _enum(BASES, "Accounting basis. Leave omitted unless the person explicitly asks for Cash or Accrual.")
MAXROWS = {"type": "integer", "minimum": 1, "description": "Only when the person says how many rows; without it every row comes."}
def _schema(props: dict, required: Optional[list] = None) -> dict:
    d = {"type": "object", "properties": props, "additionalProperties": False}
    if required:
        d["required"] = required
    return d


@dataclass
class ToolDef:
    name: str
    description: str
    schema: dict
    run: Callable[..., ToolOutput]
    read_only: bool = True
    report_shaped: bool = True




@rt._safe
def _which_company(session, **kw):
    res = tools.which_company_is_open(session)
    if res.is_error:
        return res
    return ToolOutput("You're on **%s**." % res.structured["company"], res.structured)


def _row_zero_or_blank(amount) -> bool:
    v = amount_key("" if amount is None else str(amount))
    return (not v.is_finite()) or v == 0


def _period_label_fallback(p: rq.Period) -> str:
    if p.explicit and p.from_date and p.to_date:
        return "%s to %s" % (p.from_date.isoformat(), p.to_date.isoformat())
    return (p.word or "").replace("_", " ")


JOBS_AGES_NOTE = "A job's aging_columns are in the order of the report's aging_columns."


def _with_own_line(fn):
    @rt._safe
    def _wrapped(session, *args, **kw):
        if not kw.get("include_jobs"):
            return fn(session, *args, **kw)
        proxy = _ScopeSession(session)
        out = fn(proxy, *args, **kw)
        reply = object.__getattribute__(proxy, "last_reply")
        if out.is_error or not isinstance(out.structured, dict) or not reply:
            return out
        rep = rp.parse(qp.parse_reply(reply))
        lines = [r for r in rep.rows if r.kind == "data" and 0 <= rep.total_index < len(r.values)]
        ages = {(r.name, r.label): {"aging_columns": [rp.money_text(v) for i, v in enumerate(r.values) if i != rep.total_index]} for r in lines} if len(rep.columns) > 1 else {}
        own = {r.label[:-len(" - Other")]: {"label": r.label, "total": rp.money_text(r.values[rep.total_index]), **ages.get((r.name, r.label), {})}
               for r in lines if r.label.endswith(" - Other") and ":" not in r.name}
        for r in (out.structured.get("rows") or []) + (out.structured.get("top") or []):
            for j in r.get("jobs") or []:
                j.update(ages.get((j["full_name"], j["label"]), {}))
            line = own.get(r.get("label") or r.get("customer"))
            if r.get("jobs") and line and line["total"]:
                r["not_on_a_job"] = line
        return out
    _wrapped.__wrapped__ = fn
    return _wrapped


@rt._safe
def sales_by_resolved(session, by="customer", period=None, from_date=None, to_date=None,
                  include_jobs=False, basis=None, max_rows=None,
                  not_sold_in=None, not_sold_in_from_date=None,
                  not_sold_in_to_date=None, not_sold_in_month=None,
                  want_labels=None, _ctx=None) -> ToolOutput:
    has_not_sold = any(x is not None for x in (not_sold_in, not_sold_in_from_date, not_sold_in_to_date, not_sold_in_month))
    sales_by = _with_own_line(rt.sales_by)
    if not has_not_sold:
        return sales_by(session, by=by, period=period, from_date=from_date, to_date=to_date,
                           include_jobs=include_jobs, basis=basis, max_rows=max_rows,
                           want_labels=want_labels, _ctx=_ctx)
    if by not in ("customer", "item"):
        raise QbError("B5", raw="bad sales_by %r" % (by,))
    if not_sold_in_month is not None:
        raise QbError("E17", raw="not_sold_in_month unresolved")
    p_a = rq.resolve_period(period, from_date, to_date, default="last_quarter")
    p_b = rq.resolve_period(not_sold_in, not_sold_in_from_date, not_sold_in_to_date)
    ctx_a = {**(_ctx or {}), "no_footer": True, "for_excel": True}
    out_a = sales_by(
        session, by=by, period=p_a.word,
        from_date=p_a.from_date.isoformat() if p_a.from_date else None,
        to_date=p_a.to_date.isoformat() if p_a.to_date else None,
        include_jobs=include_jobs, basis=basis, max_rows=rt.MAX_ROWS_HARD, _ctx=ctx_a,
    )
    if out_a.is_error or out_a.structured is None:
        return out_a
    sa = out_a.structured
    ctx_b = {**(_ctx or {}), "no_footer": True, "for_excel": True}
    if sa.get("company"):
        ctx_b["company"] = sa["company"]
    out_b = rt.sales_by(
        session, by=by, period=p_b.word,
        from_date=p_b.from_date.isoformat() if p_b.from_date else None,
        to_date=p_b.to_date.isoformat() if p_b.to_date else None,
        include_jobs=include_jobs, basis=basis, max_rows=rt.MAX_ROWS_HARD, _ctx=ctx_b,
    )
    if out_b.is_error:
        return out_b
    kind_plural = "customers" if by == "customer" else "items"
    kind_singular = "customer" if by == "customer" else "item"
    sb = out_b.structured
    label_a = sa.get("period_label") or _period_label_fallback(p_a)
    label_b = (sb.get("period_label") if isinstance(sb, dict) else None) or _period_label_fallback(p_b)
    if isinstance(sb, dict) and (sb.get("partial") or sb.get("limited")):
        msg = "QuickBooks did not return the full sales list for %s, so Ask the Books cannot say which %s had no sales in that period." % (label_b, kind_plural)
        return ToolOutput(msg, {
            "company": sa.get("company"),
            "report": sa.get("report"),
            "by": by,
            "basis": sa.get("basis"),
            "period_label": label_a,
            "period_label_b": label_b,
            "report_scope": "not sold in %s" % label_b,
            "not_sold": True,
            "partial": True,
            "limited": bool(sb.get("limited")),
            "look_only": bool(session.look_only),
            "notices": [msg],
        }, False)
    b_nonzero = set()
    if isinstance(sb, dict):
        for r in sb.get("rows") or []:
            if _is_total_row(r):
                continue
            lbl = r.get("label")
            if lbl is not None and not _row_zero_or_blank(r.get("amount")):
                b_nonzero.add(lbl)
    diff_rows, sold = [], False
    for r in sa.get("rows") or []:
        if _is_total_row(r):
            continue
        lbl = r.get("label")
        if lbl is None or _row_zero_or_blank(r.get("amount")):
            continue
        sold = True
        if lbl not in b_nonzero:
            diff_rows.append(dict(r))
    base_notices = []
    limited = bool(sa.get("limited") or (isinstance(sb, dict) and sb.get("limited")))
    if limited:
        base_notices.append(tool_sentence("L1"))
    if sa.get("partial"):
        base_notices.append("QuickBooks did not return the full sales list for %s. Only the %s in that list were checked." % (label_a, kind_plural))
    if not diff_rows:
        base_notices.append("QuickBooks sent no %s with sales in %s." % (kind_plural, label_a) if not sold else
                            "Of the %s QuickBooks sent, every one with sales in %s also had sales in %s." % (kind_plural, label_a, label_b) if limited else
                            "Every %s with sales in %s also had sales in %s." % (kind_singular, label_a, label_b))
    head = "%s - %s - %s (not sold in %s)" % (sa.get("company"), sa.get("report"), label_a, label_b)
    block = {"lists": {"rows": diff_rows}, "more": {"rows": 0}}

    def assemble(blk):
        shown = blk["lists"]["rows"]
        more = blk["more"]["rows"]
        notices = list(base_notices)
        if more:
            notices.append(_cut_more_sentence("The first entry is listed", "The first {k} entries are listed",
                                              len(shown), more, str(sa.get("report") or "Sales")))
        listing = "; ".join("%d. %s %s" % (i + 1, r["label"], display.dollar(display.money_value(str(r["amount"])))) for i, r in enumerate(shown))
        if diff_rows:
            body = "%s. %s%d %s with sales in %s and none in %s: %s." % (head, "At least " if limited else "", len(diff_rows), kind_singular if len(diff_rows) == 1 else kind_plural, label_a, label_b, listing)
            if notices:
                body += " " + " ".join(notices)
        else:
            body = "%s. %s" % (head, " ".join(notices))
        if not (_ctx and _ctx.get("no_footer")) and rt._first_report_in_session(session):
            body += " " + sentence_for("L2")
        structured = {
            "company": sa.get("company"),
            "report": sa.get("report"),
            "by": by,
            "basis": sa.get("basis"),
            "report_dates": sa.get("report_dates"),
            "period_label": label_a,
            "period_label_b": label_b,
            "report_scope": "not sold in %s" % label_b,
            "rows": shown,
            "count": len(diff_rows),
            "not_sold": True,
            "partial": bool(sa.get("partial") or more),
            "limited": limited,
            "look_only": bool(session.look_only),
            display.COLUMNS_KEY: list(sa.get(display.COLUMNS_KEY) or []),
        }
        if notices:
            structured["notices"] = notices
        return ToolOutput(body, structured, False)

    return assemble(block)


_REQ_REPORT_BASIS_RE = re.compile(r"<ReportBasis>[^<]*</ReportBasis>")
_RESP_REPORT_BASIS_RE = re.compile(r"<ReportBasis>([^<]*)</ReportBasis>")


class _BasisSession:

    def __init__(self, inner, *, strip_bs_basis: bool = False, strip_summary_basis: bool = False):
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "_strip_bs_basis", strip_bs_basis)
        object.__setattr__(self, "_strip_summary_basis", strip_summary_basis)
        object.__setattr__(self, "captured_bases", [])

    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, "_inner"), name)

    def __setattr__(self, name, value):
        setattr(object.__getattribute__(self, "_inner"), name, value)

    def request(self, xml, tool):
        inner = object.__getattribute__(self, "_inner")
        strip_bs = object.__getattribute__(self, "_strip_bs_basis")
        strip_sum = object.__getattribute__(self, "_strip_summary_basis")
        if (strip_bs and "BalanceSheetStandard" in xml) or (strip_sum and "GeneralSummaryReportQueryRq" in xml):
            out_xml = _REQ_REPORT_BASIS_RE.sub("", xml)
        else:
            out_xml = xml
        reply = inner.request(out_xml, tool)
        if isinstance(reply, str) and "<ReportRet" in reply:
            m = _RESP_REPORT_BASIS_RE.search(reply)
            val = m.group(1).strip() if m else ""
            object.__getattribute__(self, "captured_bases").append(val if val in ("Cash", "Accrual") else "")
        return reply


class _BalanceSession(_BasisSession):

    def __init__(self, inner):
        super().__init__(inner)
        object.__setattr__(self, "balances", {})
        object.__setattr__(self, "vendor_balances", {})

    def request(self, xml, tool=""):
        reply = super().request(xml, tool)
        if "<CustomerQueryRq" in xml:
            self.balances.update((r["name"], r.get("balance") or "") for r in lp.parse_customers(qp.parse_reply(reply)))
        elif "<VendorQueryRq" in xml:
            self.vendor_balances.update((r["name"], r.get("balance") or "") for r in lp.parse_vendors(qp.parse_reply(reply)))
        return reply


def _wrap_summary_none(attr_name: str):
    @rt._safe
    def _run(session, **kw):
        if kw.get("basis") is None:
            kw["basis"] = None
        return getattr(rt, attr_name)(session, **kw)
    return _run


class _CompareSession:

    def __init__(self, inner):
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "_replies", [])

    def request(self, xml: str, tool: str = ""):
        rep = self._inner.request(xml, tool)
        if tool != "compare_periods":
            self._replies.append((tool, rep))
        return rep

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    def __setattr__(self, name: str, value) -> None:
        setattr(self._inner, name, value)


class _ScopeSession:

    def __init__(self, inner):
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "last_req", "")
        object.__setattr__(self, "last_reply", "")

    def request(self, xml: str, tool: str = ""):
        rep = object.__getattribute__(self, "_inner").request(xml, tool)
        if any(tag in xml for tag in ("GeneralDetailReportQueryRq", "GeneralSummaryReportQueryRq", "JobReportQueryRq", "AgingReportQueryRq")):
            object.__setattr__(self, "last_req", xml)
            object.__setattr__(self, "last_reply", rep)
        return rep

    def __getattr__(self, name: str):
        return getattr(object.__getattribute__(self, "_inner"), name)

    def __setattr__(self, name: str, value) -> None:
        setattr(object.__getattribute__(self, "_inner"), name, value)


def _xml_report_scope(req_xml: str) -> str:
    if not req_xml:
        return ""
    try:
        root = ET.fromstring(req_xml)
    except ET.ParseError:
        return ""
    acct = ""
    ent = ""
    for el in root.iter():
        if el.tag == "ReportAccountFilter" and not acct:
            fn = el.findtext("FullNameWithChildren") or el.findtext("FullName")
            if fn and fn.strip():
                acct = fn.strip()
        elif el.tag == "ReportEntityFilter" and not ent:
            fn = el.findtext("FullNameWithChildren") or el.findtext("FullName")
            if fn and fn.strip():
                ent = fn.strip()
    parts = [p for p in (acct, ent) if p]
    return "; ".join(parts)


_PLAIN_MONEY_RE = re.compile(r"^-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{2})?$")
_JP_UNASSIGNED_LINE = "Costs not assigned to a customer or job are not included, so this can differ from the Profit and Loss report."


def _parse_plain_money(raw) -> Optional[Decimal]:
    s = str(raw or "").strip()
    if not s or not _PLAIN_MONEY_RE.match(s):
        return None
    try:
        return Decimal(s.replace(",", ""))
    except InvalidOperation:
        return None


def _fmt_dollar_signed(val: Decimal) -> str:
    if val == 0:
        return "$0.00"
    if val < 0:
        return "-$%s" % display.money_value(str(-val))
    return "$%s" % display.money_value(str(val))


def _rename_job_label(lbl: str, full_name: str) -> str:
    if not full_name or ":" not in full_name:
        return lbl
    short = full_name.rsplit(":", 1)[1]
    if lbl == short:
        return full_name
    if lbl == "%s - Other" % short:
        return "%s - Other" % full_name
    if lbl == "Total %s" % short:
        return "Total %s" % full_name
    return lbl


def _job_totals_lines(trow_vals: dict, has_scope: bool) -> list:
    rev = _parse_plain_money(trow_vals.get("Act. Revenue"))
    cost = _parse_plain_money(trow_vals.get("Act. Cost"))
    diff = _parse_plain_money(trow_vals.get("($) Diff."))
    if rev is None or cost is None or diff is None:
        return []
    if diff == 0:
        diff_word, diff_amt = "profit", "$0.00"
    elif diff < 0:
        diff_word, diff_amt = "loss", "$%s" % display.money_value(str(-diff))
    else:
        diff_word, diff_amt = "profit", "$%s" % display.money_value(str(diff))
    first = "Total revenue %s, total cost %s, total %s %s." % (
        _fmt_dollar_signed(rev), _fmt_dollar_signed(cost), diff_word, diff_amt
    )
    return [first] if has_scope else [first, _JP_UNASSIGNED_LINE]


@rt._safe
def job_profitability_named(session, period=None, from_date=None, to_date=None, customer=None, max_rows=None, _ctx=None) -> ToolOutput:
    proxy = session if isinstance(session, _ScopeSession) else _ScopeSession(session)
    out = rt.job_profitability(proxy, period=period, from_date=from_date, to_date=to_date, customer=customer, max_rows=max_rows, _ctx=_ctx)
    if out.is_error or not isinstance(out.structured, dict):
        return out
    st = out.structured
    rows = st.get("rows") or []
    for r in rows:
        if isinstance(r, dict):
            fn = getattr(r, "full_name", None) or r.get("full_name") or ""
            if fn and ":" in str(fn):
                r["label"] = _rename_job_label(str(r.get("label") or ""), str(fn))
    reply_xml = object.__getattribute__(proxy, "last_reply")
    req_xml = object.__getattribute__(proxy, "last_req")
    has_scope = bool(_xml_report_scope(req_xml))
    trow_vals = None
    parsed = None
    if reply_xml:
        try:
            parsed = rp.parse(qp.parse_reply(reply_xml))
        except Exception:
            parsed = None
    if parsed is not None:
        idx = parsed.total_index if parsed.columns else 0
        for pr in reversed(parsed.rows):
            if pr.kind == "total" and pr.values:
                trow_vals = {c: v for c, v in zip(parsed.columns, pr.values) if c}
                break
        data = [r for r in parsed.rows if r.kind == "data" and idx < len(r.values) and r.values[idx].strip()]
        data = sorted(data, key=lambda r: rp.amount_key(r.values[idx]), reverse=True)
        ranked_items = []
        for i, dr in enumerate(data):
            disp_name = _rename_job_label(dr.label, dr.name or "")
            ranked_items.append("%d. %s %s" % (i + 1, disp_name, display.dollar(display.money_value(rp.money_text(dr.values[idx])))))
        ranked = "; ".join(ranked_items) or "none"
        old_ranking = st.get("ranking") or ""
        if old_ranking.startswith("Jobs ranked by what they earned minus what they cost, largest first:"):
            new_ranking = "Customers and jobs ranked by profit, largest first: %s." % ranked
            st["ranking"] = new_ranking
            if old_ranking in out.text:
                out = ToolOutput(out.text.replace(old_ranking, new_ranking, 1), st, out.is_error)
        elif old_ranking.startswith("Largest:"):
            new_ranking = "Largest: %s." % ranked
            st["ranking"] = new_ranking
            if old_ranking in out.text:
                out = ToolOutput(out.text.replace(old_ranking, new_ranking, 1), st, out.is_error)
    if trow_vals is None:
        for r in reversed(rows):
            if isinstance(r, dict) and r.get("kind") == "total" and isinstance(r.get("values"), dict):
                trow_vals = r["values"]
                break
        if trow_vals is None and isinstance(st.get("total_row"), dict) and isinstance(st["total_row"].get("values"), dict):
            trow_vals = st["total_row"]["values"]
    if isinstance(trow_vals, dict):
        tlines = _job_totals_lines(trow_vals, has_scope)
        if tlines:
            st["totals_lines"] = tlines
    return out


def _with_scope(fn):
    @rt._safe
    def _wrapped(session, *args, **kw):
        proxy = _ScopeSession(session)
        out = fn(proxy, *args, **kw)
        if not out.is_error and isinstance(out.structured, dict) and out.structured.get("rows"):
            scope = _xml_report_scope(object.__getattribute__(proxy, "last_req"))
            if scope:
                out.structured["report_scope"] = scope
        return out
    _wrapped.__wrapped__ = fn
    return _wrapped


class _CompareReplaySession:

    def __init__(self, xml: str, company: str, look_only: bool):
        self._xml = xml
        self.company = company
        self.look_only = look_only
        self._qbd_l2_shown = True

    def request(self, xml: str, tool: str = "") -> str:
        return self._xml


def _attach_compare_sections(struct: dict, rep: str, kw: dict, replies: list, look_only: bool) -> list:
    rows = struct.get("rows") or []
    fn = rt.COMPARABLE.get(rep)
    if not rows or len(replies) != 2 or fn is None:
        return rows
    period_a, period_b = kw.get("period_a"), kw.get("period_b")
    if period_a is None or period_b is None:
        return rows
    opts = dict(kw.get("options") or {})
    opts.pop("_ctx", None)
    if rep in ("who_owes_us", "who_do_we_owe"):
        opts.pop("top", None)
    company = struct.get("company") or ""
    ctx = {"no_footer": True, "for_excel": True, "company": company}
    out_a = fn(_CompareReplaySession(replies[0][1], company, look_only), **{**opts, **rt._period_args(period_a, rep)}, _ctx=ctx)
    out_b = fn(_CompareReplaySession(replies[1][1], company, look_only), **{**opts, **rt._period_args(period_b, rep)}, _ctx=ctx)
    if out_a.is_error or out_b.is_error or not isinstance(out_a.structured, dict) or not isinstance(out_b.structured, dict):
        return rows
    a_rows = out_a.structured.get("rows") or []
    b_rows = out_b.structured.get("rows") or []
    ka, kb = rt._keyed(a_rows), rt._keyed(b_rows)
    labels = rt._merge_order(a_rows, b_rows)

    def _meta(src):
        seen, out = {}, {}
        for r in src:
            pk = rt._pair_key(r)
            seen[pk] = seen.get(pk, 0) + 1
            out[(pk, seen[pk])] = (tuple(getattr(r, "section_path", None) or ()), getattr(r, "full_name", "") or "")
        return out

    ma, mb = _meta(a_rows), _meta(b_rows)
    merged = []
    for k in labels:
        spa, fna = ma.get(k, ((), ""))
        spb, fnb = mb.get(k, ((), ""))
        av, bv = ka.get(k), kb.get(k)
        merged.append((k[0][1], av, bv, av != bv, spa or spb, fna or fnb))

    wrapped, pos = [], 0
    for r in rows:
        if not isinstance(r, dict):
            wrapped.append(r)
            continue
        sig = (r.get("label"), r.get("a"), r.get("b"), bool(r.get("differs")))
        sp, full_name = (), ""
        scan = pos
        while scan < len(merged):
            if merged[scan][:4] == sig:
                sp, full_name = merged[scan][4], merged[scan][5]
                pos = scan + 1
                break
            scan += 1
        r2 = rt._ReportRow(r)
        r2.section_path = sp
        r2.full_name = full_name
        wrapped.append(r2)
    return wrapped


def _compare(session, **kw):
    rep = kw.get("report") or "profit_and_loss"
    opts_in = kw.get("options") or {}
    is_summary = rep in ("profit_and_loss", "what_were_worth", "sales_by", "expenses_by")
    req_session = _BasisSession(session, strip_summary_basis=(opts_in.get("basis") is None)) if (is_summary and session is not None) else session
    cap = _CompareSession(req_session) if req_session is not None else None
    out = rt.compare_periods(cap, **kw)
    if not out.is_error and isinstance(out.structured, dict):
        new = copy.copy(out)
        rep_actual = out.structured.get("report_tool") or rep
        if rep_actual in ("profit_and_loss", "what_were_worth", "sales_by", "expenses_by") and isinstance(req_session, _BasisSession):
            bases = set(req_session.captured_bases)
            if len(bases) == 1:
                basis = next(iter(bases))
            elif not bases and opts_in.get("basis") in ("Cash", "Accrual"):
                basis = opts_in["basis"]
            else:
                basis = ""
        else:
            basis = ""
        s2 = {**out.structured, "basis": basis}
        if cap is not None:
            s2["rows"] = _attach_compare_sections(s2, rep_actual, kw, cap._replies, bool(getattr(session, "look_only", True)))
        if out.structured.get("report") == "A/P Aging Summary":
            s2["notes_for_claude"] = list(out.structured.get("notes_for_claude") or []) + [OWE_SUMMARY_NOTE]
        new.structured = s2
        return new
    return out


_OPEN_CREDITS_UNCHECKED_NOTICE = (
    "QuickBooks did not send a complete list of open items for this customer, so credits or payments may be missing here and the total balance is not given."
)
_NOTHING_OPEN = "As of {as_of}, QuickBooks has no open credits or payments for {name}, and the balance is $0.00."
_NOTHING_LISTED = "QuickBooks' Open Invoices report as of {as_of} lists nothing under the name {name}"
_BALANCE_ZERO = ", and QuickBooks' balance for that name is {balance}"
_BALANCE_ONLY = (
    "QuickBooks shows a balance of {balance} for {name}, but its Open Invoices report as of {as_of} lists nothing under that name. "
    "To see what makes up the balance, open {name} in QuickBooks' Customer Center and show all transactions, for all dates."
)
_OPEN_CREDITS_COLUMNS = {"type", "open balance"}


def _extract_invoice_customer(out: ToolOutput, status: str) -> str:
    s = out.structured if isinstance(out.structured, dict) else {}
    company = s.get("company") or ""
    report = s.get("report") or ""
    st = s.get("status") or status or ""
    if not (company and report and st and isinstance(out.text, str)):
        return ""
    prefix = "%s - %s for " % (company, report)
    marker = ", %s, period: " % st
    if not out.text.startswith(prefix):
        return ""
    rest = out.text[len(prefix):]
    if marker not in rest:
        return ""
    return rest.split(marker, 1)[0].strip()


def _parse_customer_open_credits(parsed, target_name: str) -> tuple:
    items = []
    customer_total = ""
    job_prefix = target_name + ":"
    for r in parsed.rows:
        rname = (r.name or "").strip()
        if r.kind == "data" and (rname == target_name or rname.startswith(job_prefix)):
            rtype = bills_due._cell(parsed, r, "Type").strip()
            if "".join(rtype.split()).lower() == "invoice":
                continue
            rbal = bills_due._cell(parsed, r, "Open Balance").strip()
            if not rbal:
                continue
            rdate = bills_due._cell(parsed, r, "Date").strip()
            rnum = bills_due._cell(parsed, r, "Num").strip()
            item = {"type": rtype or "Open item", "date": rdate, "name": rname, "open_balance": rbal}
            if rnum:
                item["number"] = rnum
            items.append(item)
        elif r.kind == "subtotal" and rname == target_name:
            bal = bills_due._cell(parsed, r, "Open Balance").strip()
            if bal:
                customer_total = bal
    return items, customer_total


def _format_open_credit_line(item: dict) -> str:
    bits = [item["type"] + (" " + item["number"] if item.get("number") else "")]
    if item.get("date"):
        bits.append(item["date"])
    if item.get("name"):
        bits.append(item["name"])
    bits.append("open balance %s" % display.dollar(display.money_value(item["open_balance"])))
    return ", ".join(bits)


def _open_items_line(items: list) -> str:
    return "Other open items on this customer's account: %s." % "; ".join(_format_open_credit_line(c) for c in items)


def _open_balance_line(s: dict) -> str:
    if not s.get("customer_total") or not (s.get("status") in ("open", "unpaid") or s.get("other_open_items") or not s.get("rows")):
        return ""
    return "QuickBooks' Open Invoices balance for %s (%s): %s." % (s["customer_total_for"], s["customer_total_scope"], display.dollar(display.money_value(s["customer_total"])))


def _late_items_said(s: dict) -> list:
    shown, more = len(s.get("late_open_items") or []), s.get("late_open_items_more") or 0
    if not shown + more:
        return []
    said = [_late_plural("L_ITEMS" if shown else "L_ITEMS_NONE", shown + more)]
    if shown and more:
        said.append(_cut_more_sentence("The first of these items is listed", "The first {k} of these items are listed", shown, more, "Open Invoices"))
    return [" ".join(said + ([s["late_open_items_line"]] if s.get("late_open_items_line") else []))]


def _whole_total_said(s: dict) -> list:
    total = ((s.get("total_row") or {}).get("values") or {}).get("Balance")
    return ["Total line (QuickBooks' own): balance %s. %s" % (display.dollar(display.money_value(total)), lt.TOTAL_COUNTS_OTHER_ROWS)] if total and s.get("total_counts_other_rows") else []


PART_NAMES = {"A/P Aging Detail": "Bills", "Cash": "Cash in the bank", "Vendor terms": "Vendor terms"}


def _parts_refused(s: dict) -> list:
    return ["%s: %s" % (PART_NAMES[x["report"]], x["refused"]) for x in s.get("sections") or [] if x.get("refused") and x.get("report") in PART_NAMES]


def _bills_refused(s: dict) -> bool:
    return any(x.startswith("Bills: ") for x in _parts_refused(s))


def _mmddyyyy(raw_date: str) -> str:
    d = bills_due._iso(raw_date)
    return d.strftime("%m/%d/%Y") if d is not None else (raw_date or "").strip()


_VENDOR_OPEN_CREDITS_UNCHECKED_NOTICE = (
    "QuickBooks did not send a complete list of open items for this vendor, so open credits or item receipts may be missing and the balance is not given."
)
_VENDOR_NOTHING_OPEN = "As of {as_of}, QuickBooks has no open credits or other open items for {name}, and the balance is $0.00."
_VENDOR_NOTHING_LISTED = "QuickBooks' A/P Aging Detail report as of {as_of} lists nothing under the name {name}."
_VENDOR_BALANCE_ONLY = (
    "QuickBooks shows a balance of {balance} for {name}, but its A/P Aging Detail report as of {as_of} lists nothing under that name. "
    "Open {name} in QuickBooks' Vendor Center and show all transactions for all dates."
)
_BILL_AMOUNT_SCOPE_NOTICE = "Bill amounts are each bill's full amount, not what is still unpaid; this list covers bills only, not checks, card charges, or vendor credits."
_VENDOR_BILL_AND_ITEMS_NOTICE = "Bill amounts are each bill's full amount, not what is still unpaid; open credits and item receipts from A/P Aging Detail are listed separately."
_VENDOR_BILL_ONLY_NOTICE = "Bill amounts are each bill's full amount, not what is still unpaid; this list covers bills only, not checks or card charges."


def _parse_vendor_ap_open_items(parsed, target_name: str) -> tuple:
    detail = bills_due.detail_rows(parsed)
    items, own = [], []
    for r in detail["rows"]:
        if (r["name"] or "").strip() != target_name:
            continue
        rbal = (r["open_balance"] or "").strip()
        if not rbal:
            continue
        own.append(rbal)
        rtype = (r["type"] or "").strip()
        amt = calculate._money(rbal)
        if "".join(rtype.split()).lower() != "bill" or (amt is not None and amt < 0):
            item = {"type": rtype or "Open item", "date": (r["date"] or "").strip(), "name": target_name, "open_balance": rbal}
            if (r["number"] or "").strip():
                item["number"] = r["number"].strip()
            items.append(item)
    vendor_total = ((detail.get("total") or {}).get("amount") or "").strip()
    return items, own, vendor_total


def _vendor_open_items_lines(items: list) -> list:
    if not items:
        return []

    def _entry(it: dict) -> str:
        head = it["type"] + (" " + it["number"] if it.get("number") else "")
        d_str = _mmddyyyy(it.get("date") or "")
        bal = display.dollar(display.money_value(it["open_balance"]))
        return "%s (%s): %s" % (head, d_str, bal) if d_str else "%s: %s" % (head, bal)

    if len(items) == 1:
        return ["Other open item for this vendor: %s." % _entry(items[0])]
    if len(items) <= 3:
        return ["Other open items for this vendor: %s." % "; ".join(_entry(it) for it in items)]
    return ["Other open items for this vendor:"] + ["- " + _entry(it) for it in items]


def _vendor_open_items_table(items: list) -> Optional[str]:
    if not items or len(items) < 2:
        return None
    has_num = any((it.get("number") or "").strip() for it in items)
    headers = ["Type", "Number", "Date", "Open Balance"] if has_num else ["Type", "Date", "Open Balance"]
    body = []
    for it in items:
        d_str = _mmddyyyy(it.get("date") or "")
        bal = display.dollar(display.money_value(it["open_balance"]))
        if has_num:
            body.append([it["type"], (it.get("number") or "").strip(), d_str, bal])
        else:
            body.append([it["type"], d_str, bal])
    return display._md_table(headers, body)


def _vendor_balance_line(s: dict) -> str:
    if not s.get("vendor_total") or not (s.get("status") in ("open", "unpaid") or s.get("other_open_items") or not s.get("rows")):
        return ""
    return "QuickBooks' A/P Aging balance for %s (%s): %s." % (s["vendor_total_for"], s["vendor_total_scope"], display.dollar(display.money_value(s["vendor_total"])))


def _open_items_said(s: dict) -> list:
    if s.get("report") == "Bills":
        said = _vendor_open_items_lines(s.get("other_open_items") or [])
        if _vendor_balance_line(s):
            said.append(_vendor_balance_line(s))
        if s.get("nothing_listed"):
            said.append(s["nothing_listed"])
        for note in s.get("notices") or []:
            if note in (_BILL_AMOUNT_SCOPE_NOTICE, _VENDOR_BILL_AND_ITEMS_NOTICE, _VENDOR_BILL_ONLY_NOTICE) and note not in said:
                said.append(note)
        if s.get("other_open_items_checked") is False:
            said.append(_VENDOR_OPEN_CREDITS_UNCHECKED_NOTICE)
        return said
    said = [_open_items_line(s["other_open_items"])] if s.get("other_open_items") else []
    said += [_open_balance_line(s)] if _open_balance_line(s) else []
    said += [s["nothing_listed"]] if s.get("nothing_listed") else []
    said += _late_items_said(s)
    said += _owe_credits_lines(s)
    if s.get("owe_open_credits_checked") is False and not s.get("owe_open_credits"):
        said.append(OWE_CREDITS_UNCHECKED)
    return said + ([_OPEN_CREDITS_UNCHECKED_NOTICE] if s.get("other_open_items_checked") is False else [])


def _find_transactions_with_credits(session, **kw) -> ToolOutput:
    session = _BalanceSession(session)
    out = lt.find_transactions(session, **kw)
    kind = kw.get("kind")
    if not out.is_error and isinstance(out.structured, dict) and out.structured.get("rows") and out.structured.get("total_counts_other_rows") and not kw.get("for_excel"):
        out.structured["notices"] = [*(out.structured.get("notices") or []), lt.TOTAL_COUNTS_OTHER_ROWS]
    status = kw.get("status", "open")

    if (
        not out.is_error
        and isinstance(out.structured, dict)
        and kind == "bill"
        and status in ("open", "unpaid", "all")
        and not kw.get("summary_part")
        and not out.structured.get("ambiguous")
        and not out.structured.get("scope_guard")
        and not out.structured.get("not_found")
    ):
        vendor = kw.get("vendor")
        s2 = dict(out.structured)
        text = out.text or ""

        def _append_v(cur_text: str, sentence: str, to_notes: bool = False) -> str:
            notices = list(s2.get("notices") or [])
            if sentence not in notices:
                notices.append(sentence)
            s2["notices"] = notices
            if to_notes:
                notes = list(s2.get("notes_for_claude") or [])
                if sentence not in notes:
                    notes.append(sentence)
                s2["notes_for_claude"] = notes
            return cur_text + " " + sentence

        if not (vendor and str(vendor).strip()):
            if s2.get("rows"):
                text = _append_v(text, _BILL_AMOUNT_SCOPE_NOTICE)
            return ToolOutput(text, s2, False)

        if sentence_for("N2") in text:
            return out

        has_bill_rows = bool(s2.get("rows"))
        company = s2.get("company") or ""
        if has_bill_rows:
            target_name = _extract_invoice_customer(out, status)
        else:
            try:
                resolved, prob, _names = lt._resolve_party(session, "find_transactions", "bill", str(vendor).strip())
                target_name = resolved if (resolved and not prob) else ""
            except Exception:
                target_name = ""
            if not target_name:
                return out

        def _v_unchecked(items=None) -> ToolOutput:
            s2["other_open_items_checked"] = False
            s2.pop("vendor_total", None)
            s2.pop("vendor_total_scope", None)
            t = text
            if has_bill_rows:
                t = _append_v(t, _VENDOR_BILL_AND_ITEMS_NOTICE if items else _VENDOR_BILL_ONLY_NOTICE)
            if items:
                s2["other_open_items"] = items
                tbl = _vendor_open_items_table(items)
                if tbl is not None:
                    s2["other_open_items_table"] = tbl
                for ln in _vendor_open_items_lines(items):
                    t = _append_v(t, ln)
            t = _append_v(t, _VENDOR_OPEN_CREDITS_UNCHECKED_NOTICE, to_notes=True)
            return ToolOutput(t, s2, False)

        if not target_name:
            return _v_unchecked()
        record_balance = session.vendor_balances.get(target_name, "")
        listed_open = any("unpaid" in str(r.get("status") or "").lower() for r in s2.get("rows") or [])
        items, own, other_name, nothing_open = [], [], False, False
        vendor_total = ""
        f_ap = None
        for asked in (target_name, None):
            try:
                f_ap = rt._fetch(session, "find_transactions", rq.aging("APAgingDetail", rq.Period("today"), entity=asked),
                                 False, {"company": company} if company else {})
            except Exception as e:
                if asked and getattr(e, "key", "") not in lt.SESSION_ERRORS:
                    continue
                return _v_unchecked(items=items or None)
            if f_ap.limited:
                return _v_unchecked()
            if not _OPEN_CREDITS_COLUMNS <= {c.strip().lower() for c in f_ap.parsed.columns}:
                if asked:
                    continue
                return _v_unchecked(items=items or None)
            items, own_raw, tot_raw = _parse_vendor_ap_open_items(f_ap.parsed, target_name)
            own = [calculate._money(x) for x in own_raw if x]
            vendor_total = (tot_raw if asked else "") or (record_balance if own else "")
            if own and None not in own and vendor_total and sum(own, Decimal(0)) == calculate._money(vendor_total):
                break
            lines = [r for r in f_ap.parsed.rows if r.kind == "data"]
            other_name = other_name or bool(asked and lines and not own)
            nothing_open = not own and not calculate._money(vendor_total) and calculate._money(record_balance) == 0 and not listed_open and not other_name
            if nothing_open:
                break
        else:
            if own or calculate._money(vendor_total):
                return _v_unchecked(items=items or None)

        s2["other_open_items_checked"] = True
        as_of_d = bills_due.as_of_date(f_ap.parsed.subtitle)
        as_of_str = as_of_d.strftime("%m/%d/%Y") if as_of_d is not None else (_owe_as_of_words(f_ap.parsed.subtitle) or "today")
        scope_label = "as of %s" % as_of_str
        if has_bill_rows:
            text = _append_v(text, _VENDOR_BILL_AND_ITEMS_NOTICE if items else _VENDOR_BILL_ONLY_NOTICE)
        if items:
            s2["other_open_items"] = items
            tbl = _vendor_open_items_table(items)
            if tbl is not None:
                s2["other_open_items_table"] = tbl
            for ln in _vendor_open_items_lines(items):
                text = _append_v(text, ln)
        if not own:
            said = {"as_of": as_of_str, "name": target_name, "balance": display.dollar(display.money_value(record_balance))}
            if nothing_open:
                s2["nothing_listed"] = _VENDOR_NOTHING_OPEN.format(**said)
            elif calculate._money(record_balance):
                s2["nothing_listed"] = _VENDOR_BALANCE_ONLY.format(**said)
            else:
                s2["nothing_listed"] = _VENDOR_NOTHING_LISTED.format(**said)
            text = _append_v(text, s2["nothing_listed"])
        else:
            s2["vendor_total"], s2["vendor_total_for"] = vendor_total, target_name
            s2["vendor_total_scope"] = scope_label
            total_line = _vendor_balance_line({**s2, "status": status})
            if total_line:
                text = _append_v(text, total_line)
        out_v = ToolOutput(text, s2, False)
        if as_of_d is not None:
            out_v.qb_today_as_of = as_of_d
        return out_v

    customer = kw.get("customer")
    if (
        out.is_error
        or not isinstance(out.structured, dict)
        or kind != "invoice"
        or status not in ("open", "unpaid", "all")
        or not (customer and str(customer).strip())
        or kw.get("summary_part")
        or kw.get("item")
        or out.structured.get("ambiguous")
        or out.structured.get("scope_guard")
    ):
        return out

    orig_notes = list(out.structured.get("notes_for_claude") or [])
    if sentence_for("N1_STOP") in orig_notes:
        return out

    s2 = dict(out.structured)
    text = out.text or ""
    has_inv_rows = bool(s2.get("rows"))
    company = s2.get("company") or ""

    if has_inv_rows:
        target_name = _extract_invoice_customer(out, status)
    else:
        try:
            resolved, prob, _names = lt._resolve_party(session, "find_transactions", "invoice", str(customer).strip())
            target_name = resolved if (resolved and not prob) else ""
        except Exception:
            target_name = ""
        if not target_name:
            return out

    def _append_notice(cur_text: str, sentence: str, to_notes: bool = False) -> str:
        notices = list(s2.get("notices") or [])
        if sentence not in notices:
            notices.append(sentence)
        s2["notices"] = notices
        if to_notes:
            notes = list(s2.get("notes_for_claude") or [])
            if sentence not in notes:
                notes.append(sentence)
            s2["notes_for_claude"] = notes
        return cur_text + " " + sentence

    def _unchecked(items=None) -> ToolOutput:
        s2["other_open_items_checked"] = False
        s2.pop("customer_total", None)
        s2.pop("customer_total_scope", None)
        t = text
        if items:
            s2["other_open_items"] = items
            items_line = _open_items_line(items)
            t = _append_notice(t, items_line)
        t = _append_notice(t, _OPEN_CREDITS_UNCHECKED_NOTICE, to_notes=True)
        return ToolOutput(t, s2, False)

    if not target_name:
        return _unchecked()
    record_balance = session.balances.get(target_name, "")
    listed_open = any("pending" not in str(r.get("status")) and calculate._money(r.get("balance") or "0.00") != 0 for r in s2.get("rows") or [])
    items, own, other_name, nothing_open = [], [], False, False
    for asked in (target_name, None):
        try:
            f_open = rt._fetch(session, "find_transactions", rq.general_detail("OpenInvoices", rq.Period("today"), basis=None, entity=asked, with_children=bool(asked)),
                               False, {"company": company} if company else {})
        except Exception as e:
            if asked and getattr(e, "key", "") not in lt.SESSION_ERRORS:
                continue
            return _unchecked(items=items or None)
        if f_open.limited:
            return _unchecked()
        if not _OPEN_CREDITS_COLUMNS <= {c.strip().lower() for c in f_open.parsed.columns}:
            if asked:
                continue
            return _unchecked(items=items or None)
        items, customer_total = _parse_customer_open_credits(f_open.parsed, target_name)
        lines = [r for r in f_open.parsed.rows if r.kind == "data"]
        own = [bills_due._cell(f_open.parsed, r, "Open Balance") for r in lines if ((r.name or "").strip() + ":").startswith(target_name + ":")]
        own = [calculate._money(x) for x in own if x]
        customer_total = customer_total or (record_balance if own else "")
        if own and None not in own and sum(own, Decimal(0)) == calculate._money(customer_total):
            break
        other_name = other_name or bool(asked and lines and not own)
        nothing_open = not own and not calculate._money(customer_total) and calculate._money(record_balance) == 0 and not listed_open and not other_name
        if nothing_open:
            break
    else:
        if own or calculate._money(customer_total):
            return _unchecked(items=items or None)

    s2["other_open_items_checked"] = True
    as_of_d = bills_due.as_of_date(f_open.parsed.subtitle)
    as_of_words = _owe_as_of_words(f_open.parsed.subtitle) or "today"
    scope_label = "%s as of %s (all dates)" % ("this job only" if ":" in target_name else "whole customer account", as_of_words)
    if items:
        s2["other_open_items"] = items
        items_line = _open_items_line(items)
        text = _append_notice(text, items_line)
    if not own:
        said = {"as_of": as_of_words, "name": target_name, "balance": display.dollar(display.money_value(record_balance))}
        if nothing_open:
            s2["nothing_listed"] = _NOTHING_OPEN.format(**said)
        elif calculate._money(record_balance):
            s2["nothing_listed"] = _BALANCE_ONLY.format(**said)
        else:
            s2["nothing_listed"] = (_NOTHING_LISTED + (_BALANCE_ZERO if record_balance else "") + ".").format(**said)
        text = _append_notice(text, s2["nothing_listed"])
    else:
        s2["customer_total"], s2["customer_total_for"] = customer_total, target_name
        s2["customer_total_scope"] = scope_label
        total_line = _open_balance_line({**s2, "status": status})
        if total_line:
            text = _append_notice(text, total_line)
    out_c = ToolOutput(text, s2, False)
    if as_of_d is not None:
        out_c.qb_today_as_of = as_of_d
    return out_c


_SOURCE_NAMES: set = set()


_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _tool_defs() -> list:
    t = [
        ToolDef("which_company_is_open",
                "Tell which QuickBooks company file is open right now.",
                _schema({}), _which_company, report_shaped=False),
        ToolDef("who_owes_us",
                "A/R Aging Summary balances (1 row/customer, jobs in Total; includes current). " + _DEFAULT_TODAY_CLOCK_NOTE + " Clarify once if no A/R words; late/overdue -> late_customers_list. Open Invoices / Aging Detail list per-invoice.",
                _schema({"as_of_date": AS_OF, "period": PERIOD_AS_OF, "top": {"type": "integer", "minimum": 1, "description": "How many customers to list. " + _TOP_NAMED_ONLY_NOTE},
                         "include_jobs": _bool(False, "Also list job rows under each customer.")}),
                _with_own_line(rt.who_owes_us)),
        ToolDef("who_do_we_owe",
                "Money you owe vendors, from QuickBooks' own A/P Aging Summary, with which bills are past their due dates from QuickBooks' own A/P Aging Detail. " + _DEFAULT_TODAY_CLOCK_NOTE,
                _schema({"as_of_date": AS_OF, "period": PERIOD_AS_OF, "top": {"type": "integer", "minimum": 1, "description": "How many vendors to list. " + _TOP_NAMED_ONLY_NOTE},
                         "include_detail": _bool(False, "Use the A/P Aging Detail report instead. Leave it out; set it only when the person asks for individual bills or their due dates.")}),
                who_do_we_owe_aged),
        ToolDef("profit_and_loss",
                "P&L (default this_month_to_date). Month vs last: 2 calls (this_month_to_date, last_month); YTD vs prior yr: this_year_to_date, view=previous_year; neither uses compare_periods or explain-the-change. Customer/job -> job_profitability. Uses Net/Total Income; 1 period pairs w/ to-date; never guess quarter dates; gross margin reads P&L first & asks period/COGS.",
                _schema({"period": PERIOD, "month": MONTH, "from_date": FROM, "to_date": TO, "basis": SUMMARY_BASIS,
                         "view": _enum(["standard", "by_class", "by_job", "previous_year", "by_month"], "Which layout of the report.", "standard"),
                         "max_rows": MAXROWS}),
                _wrap_summary_none("profit_and_loss")),
        ToolDef("what_were_worth",
                "QuickBooks' own Balance Sheet: cash total (QuickBooks' own bank row), assets, liabilities, equity.",
                _schema({"as_of_date": AS_OF, "period": PERIOD_AS_OF, "basis": SUMMARY_BASIS, "max_rows": MAXROWS}),
                _wrap_summary_none("what_were_worth")),
        ToolDef("sales_by",
                "Sales by customer or item. " + _DEFAULT_QUARTER_CLOCK_NOTE + " Say 'largest sales', never 'best', 'top', or 'most popular'; keep row order. Pct change needs customer/item. Unsold in 2nd period: period + not_sold_in (not a refusal).",
                _schema({"by": _enum(["customer", "item"], "", "customer"), "period": PERIOD, "month": MONTH, "from_date": FROM, "to_date": TO,
                         "not_sold_in": _enum([*PERIODS, LAST_12_MONTHS], "Second period word to check for zero or no sales; not with its own dates or month. "
                                              "last_12_months: by QuickBooks' own date; with no first period named, against the 12 months before."),
                         "not_sold_in_from_date": _s("Start date of that second period, YYYY-MM-DD."),
                         "not_sold_in_to_date": _s("End date of that second period, YYYY-MM-DD."),
                         "not_sold_in_month": _enum(_MONTHS, "Month name with no year for that second period."),
                         "include_jobs": _bool(False), "basis": SUMMARY_BASIS, "max_rows": MAXROWS}),
                sales_by_resolved),
        ToolDef("expenses_by",
                "Expenses by vendor, or by account (the expense section of the Profit and Loss). " + _DEFAULT_QUARTER_CLOCK_NOTE,
                _schema({"by": _enum(["vendor", "account"], "", "vendor"), "period": PERIOD, "month": MONTH, "from_date": FROM, "to_date": TO,
                         "basis": SUMMARY_BASIS, "max_rows": MAXROWS}),
                _wrap_summary_none("expenses_by")),
        ToolDef("job_profitability",
                "Job profitability (if offered), default fiscal YTD; jobs + 'Total <customer>' (use row, never add). It has no cash basis. Customer P&L detail -> report_detail (profit_and_loss_detail). Cash basis -> profit_and_loss_detail (basis=Cash), quote Net Income, and say: \"The job report is read here without a cash-basis choice, so this cash-basis figure is from QuickBooks' Profit and Loss Detail.\" Why changed -> explain-the-change.",
                _schema({"period": PERIOD, "month": MONTH, "from_date": FROM, "to_date": TO, "customer": _s("One customer, with all of that customer's jobs."),
                         "max_rows": MAXROWS}),
                _with_scope(job_profitability_named)),
        ToolDef("look_up_customer",
                "Look up one customer in QuickBooks by part of the name: balance, terms, phone, e-mail, bill-to address and contact, each only if QuickBooks shows it to this sign-in. If several customers match, it lists their names and asks which one. A name from this company file is never sent to a web search.",
                _schema({"name": _s("Part of the customer's name.")}, ["name"]),
                lt.look_up_customer),
        ToolDef("list_lookup",
                "List customers, vendors, accounts, items, classes, standard terms or employees from QuickBooks (employees: names and active status only; no personal details; vendors: balance, terms and phone, and with a name also the contact and our account number with them, each only if QuickBooks shows it to this sign-in). For items, only_low_stock lists the ones at or below their reorder point and sort_by_quantity lists the most stocked first. With a name, only_low_stock lists every item that matches, the low ones first; give the name in the singular (kit, not kits).",
                _schema({"kind": _enum(lt.LIST_KINDS), "name": _s("Optional part of the name."), "only_low_stock": _bool(False),
                         "sort_by_quantity": _bool(False), "include_jobs": _bool(False, "Customers only: also list job rows."),
                         "include_inactive": _bool(False, "Employees only."), "max_rows": MAXROWS}, ["kind"]),
                lt.list_lookup),
        ToolDef("find_transactions",
                "Invoices/estimates/SOs/bills/payments/deposits/POs (period or 'all' req'd). A customer or vendor is optional: with no name the list holds everybody's, so never ask for a name the person did not mean to give. Past item prices: customer + item, one read (no price advice).",
                _schema({"kind": _enum(lt.TXN_KINDS), "status": _enum(lt.TXN_STATUSES, "", "open"),
                         "customer": _s("Part of a customer's name (not for bills, purchase orders or deposits)."),
                         "vendor": _s("Part of a vendor's name (bills and purchase orders only)."),
                         "item": _s("Invoices only: part of an item's name, in the singular (door). Gives every invoice line with it, paid or not, and those on sales receipts and credit memos. `*`: all a customer was charged, by document (for billed or invoiced: no item)."),
                         "period": PERIOD, "month": MONTH, "from_date": FROM, "to_date": TO, "max_rows": MAXROWS}, ["kind"]),
                _find_transactions_with_credits),
        ToolDef("get_transaction",
                "1 invoice/estimate/SO/bill/payment/PO/credit_memo/sales_receipt by number (deposit by date). Bill PO -> purchase_order (strip #/PO). Bill searches all vendors: list all matches; claim none only if empty w/ partial=false & limited=false; keep partial/limited text verbatim; no next question after bill.",
                _schema({"kind": _enum(lt.GET_TXN_KINDS), "number": _s("The transaction number (not for deposits)."), "txn_id": _s("QuickBooks' own id, if known."),
                         "date": _s("A deposit's date, YYYY-MM-DD (deposits only; it is shown on every deposit in find_transactions).")}, ["kind"]),
                lt.get_transaction),
        ToolDef("compare_periods",
                "Two periods side by side (no math). Never P&L month-vs-last or YTD-vs-prior-yr. 'Compare the profit and loss for A with B' (two named months): call once (report=profit_and_loss, period_b=A, period_a=B), answer 'was X, now Y'.",
                _schema({"report": _enum(sorted(rt.COMPARABLE)), "period_a": {"description": "A period word, or an object {from_date, to_date} (or {as_of_date}).", "anyOf": [{"type": "string", "enum": PERIODS}, {"type": "object"}]},
                         "period_b": {"description": "A period word, or an object {from_date, to_date} (or {as_of_date}).", "anyOf": [{"type": "string", "enum": PERIODS}, {"type": "object"}]},
                         "options": {"type": "object", "description": "That report's own options, for example {\"by\": \"vendor\"}."}},
                        ["report", "period_a", "period_b"]),
                _compare),
        ToolDef("report_detail",
                "P&L, A/R Aging, or A/P Aging detail. Explain-change: profit_and_loss_detail (account+name for P&L/exp acct; name only for sales cust/exp vendor/job), ar_aging_detail (cust), ap_aging_detail (vendor). Note once: uses QB figures, not new report.",
                _schema({"kind": _enum(sorted(rt.DETAIL_KINDS), "", "profit_and_loss_detail"), "account": _s("Full account name (P&L detail)."),
                         "name": _s("Customer or vendor; then only that one's lines come back. Without it, everybody's."), "period": PERIOD, "month": MONTH, "from_date": FROM, "to_date": TO,
                         "as_of_date": AS_OF, "basis": BASIS, "max_rows": MAXROWS}),
                _with_scope(report_detail_pl_jobs)),
        ToolDef("bills_to_pay",
                "the bills to pay this week - bills that are overdue or due in the next few days, grouped by vendor "
                "with the vendor's usual terms, open vendor credits listed separately and never taken off a bill, and the cash in the bank beside them. "
                "Use for 'which bills should we pay this week', 'what do we owe', 'can we afford to pay the bills'. It pays nothing.",
                _schema({"days_ahead": _int(1, 36500, 7, "Bills due within this many days after QuickBooks' report date are listed."),
                         "due_by_weekday": _enum(_WEEKDAYS, "Weekday name (monday to sunday) the person named, such as Friday; overrides days_ahead and counts from QuickBooks' report date."),
                         "pay_day": {"type": "integer", "minimum": 1, "maximum": 31,
                                     "description": "Day of the month payroll runs (1 to 31); overrides days_ahead and counts from QuickBooks' report date. "
                                                    "Pass it only when the person names just a day of the month, such as the 15th, with no month or weekday; "
                                                    "for any other payroll question pass days_ahead 30 instead."},
                         "max_rows": MAXROWS}),
                bills_to_pay_by_due),
        ToolDef("late_customers_list",
                "Past-due customer invoices (Open Invoices vs report date) + A/R Aging Summary; for late/overdue & over-60. Over-60 + LQ sales: no args then sales_by (by=customer, period). Omit count unless over_60_count returned.",
                _schema({"top": {"type": "integer", "minimum": 1, "description": "Only when the person names how many customers."}}),
                late_customers_by_due),
    ]
    return t


def _save_def() -> ToolDef:
    return ToolDef(
        "save_report_as_excel",
        "Open last report in Excel (unsaved; else Downloads, name path). No folder choice (call anyway, say Save As). Never writes QB, makes folders, or overwrites. Exactly two short summary lines."
        " It saves one report as its own Excel file, never a pack of reports."
        " Company open invoices: no find_transactions call first; source=find_transactions (kind=invoice, status=unpaid, period=all).",
        _schema({"source": _enum(sorted(_SOURCE_NAMES), "The tool whose result to save."),
                 "arguments": {"type": "object", "description": "The same arguments that tool was called with."},
                 "summary_lines": {"type": "array", "items": {"type": "string", "maxLength": 200}, "minItems": 2, "maxItems": 2,
                                   "description": "Exactly two plain lines, written from the figures shown."},
                 },
                []),
        _save_stub, read_only=False, report_shaped=False)


PACK_STOP_KEYS = ("E1", "E2", "E3", "E4", "E6", "E7", "E9", "E10", "E11", "E14", "E25", "E26", "E26C", "E27")


def _brief_def() -> ToolDef:
    return ToolDef("monday_brief",
                   "The Monday roundup in one call: the company, cash in the bank, sales this month and last, who owes you with invoices over 30 days late, and who you owe, read from QuickBooks over one connection. "
                   "Use for 'the Monday roundup'. "
                   "A part QuickBooks refuses carries its own sentence and the other parts still answer.",
                   _schema({}), _brief_stub, report_shaped=False)


def _brief_stub(session, **kw):
    raise NotImplementedError


BRIEF_PARTS = (
    ("Company", "which_company_is_open", {}),
    ("Cash in the bank", "what_were_worth", {}),
    ("Cash a week before", "what_were_worth", {}),
    ("This month so far", "profit_and_loss", {"period": "this_month_to_date"}),
    ("Last month to the same day", "profit_and_loss", {}),
    ("Money owed to you", "who_owes_us", {}),
    ("Overdue > 30 days", "late_customers_list", {}),
    ("Money you owe", "who_do_we_owe", {}),
)

NOT_ALL_INVOICES = "The age groups are not shown, because they do not add up to QuickBooks' total."
ROUNDUP_NOTE = (
    "Give the parts in this order with their figures as returned: the cash, said as was the earlier cash on its date, now today's; "
    "sales this month so far compared with the same days last month; money owed with the open invoice count, the 0-30, 31-60 and 61+ days groups "
    "and the credits line when present, or the part's sentence when they are not shown, adding nothing of your own; every Overdue > 30 days line; "
    "money you owe; then one thing to act on, named from these figures, adding no figure. "
    "Give a part's refusal sentence where it was refused. Write (no prior baseline) only where a part says its read held no earlier figure. "
    "Aim for one page, two at most, but never leave out an Overdue > 30 days line or a figure. "
    "If a part says its read was cut, say that part covers only the rows read. Include among the follow-ups: What are this week's invoices? On yes, one call: find_transactions with kind invoice, status all, period this_week_to_date."
)

def _apply_report_l1(text: str, s: dict) -> tuple:
    report_l1 = tool_sentence("L1")
    shared_l1 = SENTENCES["L1"]
    s2 = dict(s)
    s2["limited"] = True
    if shared_l1 in text:
        text = text.replace(shared_l1, report_l1)
    elif report_l1 not in text:
        text = (text.rstrip() + " " + report_l1).strip()
    notices = [report_l1 if n == shared_l1 else n for n in (s2.get("notices") or [])]
    if report_l1 not in notices:
        notices.append(report_l1)
    s2["notices"] = notices
    return text, s2


def _cut_more_sentence(k1_head: str, kn_head: str, k: int, more: int, report_name: str) -> str:
    head = k1_head if k == 1 else kn_head.format(k=k)
    tail = "1 more is not listed." if more == 1 else ("%d more are not listed." % more)
    return "%s, and %s QuickBooks' own %s report shows every one." % (head, tail, report_name)


RN_NO_DUE_1 = "This bill has no due date in QuickBooks, so it is listed here, apart from the bills with a due date."
RN_NO_DUE = "These {n} bills have no due date in QuickBooks, so they are listed here, apart from the bills with a due date."
BILLS_PAST_DUE_NOTE = ("Call a bill past due, late or overdue only when its past_due is true. Call no line in received_not_billed or no_due_date past "
                       "due, late, overdue or not overdue. Give the Aging figure and the aging column no meaning of their own, such as a count of days late.")
BILLS_SIDE_BY_SIDE_NOTE = (
    "On a plain bills list, give the cash, the bills and each worked_out_totals text exactly as returned; "
    "write no total, difference or limit of your own, and no bound word such as or less. "
    "When the person asks whether they can afford to pay these bills, or what is left after paying them, "
    "with no stated change (choosing which bills, a weekday, or giving the cash figure is not a stated change), "
    "and at least one bill is listed, call calculate with purpose left_after_paying: the cash minus the window total "
    "(or the past_due total for the overdue bills) recorded with this read, or minus the sum of the bills the person named; name each total as this read does, with source='bills_to_pay'. "
    "When the person gave the cash figure, that figure is the cash; do not use this read's bank total for it. "
    "Say: Paying the {n} bills {window words}, {bills total}, leaves {left} of the {cash} in the bank; or, "
    "when calculate returns short_by: Paying the {n} bills {window words}, {bills total}, is short by {short_by} against the {cash} in the bank. "
    "Never write leaves with a minus sign and never the word shortfall. "
    "When the cash is the person's figure, say of the {cash} you said is in the bank, or against the {cash} you said is in the bank. "
    "If limited_reads is not empty, end that sentence with a semicolon and the notice calculate returns, word for word. "
    "You may say in words whether the cash covers the bills; never give a yes or no without that sentence. "
    "For a payroll cover question, after reading profit_and_loss for the payroll period (last month by default), if a payroll line above zero is returned, call calculate with purpose left_after_paying: bank cash minus the bills window total (when bills are listed) minus that payroll line. Lead with one plain sentence naming bills overdue or due through the through_date and that payroll period (saying what would remain, or cash is short by when below zero, never leaves with a minus sign or shortfall; when no unpaid bills are listed, start with No unpaid bills are overdue or due through that date, then After a month of payroll and what would remain or cash is short by; when the person named the cash and money would remain, say of your cash amount would remain; name a quarter in words such as first-quarter, second-quarter, third-quarter, or fourth-quarter rather than a Q code), followed by a compact Amount table (Cash in the bank or Cash you said is in the bank, Less bills overdue or due through that date when any bills are listed, Less payroll for that period, and bold final row Left or Short by), then under the table list any unbilled item receipts, undated bills, or vendor credits left out on their own lines, give the payroll stand-in notice verbatim, and give no yes, no no, no forecast, and no follow-ups. "
    "Turn no weekday or other day word into a date; write only the dates this result gives, as given; "
    "for a weekday the person names, read bills_to_pay with due_by_weekday. "
    "When this read answers a payroll question that does not name just a day of the month, such as the 15th, "
    "and days_ahead is not 30, read bills_to_pay again with days_ahead 30 before answering."
)


def _rn_no_due(n: int, days: int) -> str:
    return RN_NO_DUE_1 if n == 1 else RN_NO_DUE.format(n=n)


_FIRST_K_MORE_1 = "The first {k} are listed, and 1 more is not listed."
_FIRST_K_MORE = "The first {k} are listed, and {more} more are not listed."

OWE_DUE_SENTENCES = {
    "S_LEAD": "The due dates in QuickBooks' A/P Aging Detail were compared with QuickBooks' report date, {as_of}.",
    "S_NONE": "No bill is past its due date.",
    "S_NONE_B": "No bill with a due date is past its due date.",
    "S_SOME_1": "1 bill is past its due date:",
    "S_SOME": "{n} bills are past their due dates:",
    "S_SOME_MORE_K1_1": "The first bill is listed, and 1 more is not listed. QuickBooks' own A/P Aging Detail report shows every one.",
    "S_SOME_MORE_K1": "The first bill is listed, and {more} more are not listed. QuickBooks' own A/P Aging Detail report shows every one.",
    "S_SOME_MORE_1": _FIRST_K_MORE_1 + " QuickBooks' own A/P Aging Detail report shows every one.",
    "S_SOME_MORE": _FIRST_K_MORE + " QuickBooks' own A/P Aging Detail report shows every one.",
    "S_NOTYET_1": "1 bill is due on or after {as_of}.",
    "S_NOTYET": "{n} bills are due on or after {as_of}.",
    "S_RECEIPT_1": "QuickBooks shows the goods on this item receipt as received, with no bill and no due date:",
    "S_RECEIPT": "QuickBooks shows the goods on these {n} item receipts as received, with no bill and no due date:",
    "S_RECEIPT_MORE_K1_1": "The first receipt line is listed, and 1 more is not listed. QuickBooks' own A/P Aging Detail report shows every one.",
    "S_RECEIPT_MORE_K1": "The first receipt line is listed, and {more} more are not listed. QuickBooks' own A/P Aging Detail report shows every one.",
    "S_RECEIPT_MORE_1": "The first {k} item receipts are listed, and 1 more is not listed. QuickBooks' own A/P Aging Detail report shows every one.",
    "S_RECEIPT_MORE": "The first {k} item receipts are listed, and {more} more are not listed. QuickBooks' own A/P Aging Detail report shows every one.",
    "S_OTHER_1": "This open line is not a bill with a due date, so it is not counted above:",
    "S_OTHER": "These {n} open lines are not bills with a due date, so they are not counted above:",
    "S_OTHER_MORE_K1_1": "The first other line is listed, and 1 more is not listed. QuickBooks' own A/P Aging Detail report shows every one.",
    "S_OTHER_MORE_K1": "The first other line is listed, and {more} more are not listed. QuickBooks' own A/P Aging Detail report shows every one.",
    "S_OTHER_MORE_1": "The first {k} of these lines are listed, and 1 more is not listed. QuickBooks' own A/P Aging Detail report shows every one.",
    "S_OTHER_MORE": "The first {k} of these lines are listed, and {more} more are not listed. QuickBooks' own A/P Aging Detail report shows every one.",
    "S_FAST": ("Every amount in QuickBooks' A/P Aging Summary as of {as_of} is in its Current column, and none is below zero, so no bill is past its "
               "due date."),
    "F_REFUSED": "QuickBooks did not let this sign-in read its A/P Aging Detail, so this answer says nothing about what is overdue.",
    "F_NOREPORT": ("This copy of QuickBooks does not offer its A/P Aging Detail through the connection, so this answer says nothing about what is "
                   "overdue."),
    "F_READ": "QuickBooks' due dates could not be read for this answer, so this answer says nothing about what is overdue.",
    "F_DATE": "QuickBooks' A/P Aging Detail gave no report date that could be read, so this answer says nothing about what is overdue.",
    "F_DATE_S": "QuickBooks' A/P Aging Summary gave no report date that could be read, so this answer says nothing about what is overdue.",
    "F_LIMITED": "Because this QuickBooks sign-in may not see every bill, this answer says nothing about what is overdue.",
    "F_MATCH": ("QuickBooks' A/P Aging Detail did not match its A/P Aging Summary when Ask the Books read them, so this answer says nothing about what is "
                "overdue."),
}
_OWE_FAIL_REASON = {"F_REFUSED": "refused", "F_NOREPORT": "noreport", "F_READ": "read", "F_DATE": "date", "F_DATE_S": "date_summary",
                    "F_LIMITED": "limited", "F_MATCH": "match"}
OWE_DUE_DATES_NOTE = (
    "After the vendors, give the sentences in due_dates.text as they are written, in their order, and under each one that ends with a colon list the "
    "lines of its list in due_dates (overdue, received or other), each with its vendor, the Type, Num, Date and Due Date in its values, and its open "
    "balance, as given. Call nothing past due, late, overdue or not yet due that those sentences do not call so, give no aging column a meaning of its "
    "own, such as \"not yet due\" for Current, and name every other amount by its aging column. Name the bill by the aging column QuickBooks put it in.")
ORDER_NOTE_DUE = (
    "The lines of each list in due_dates are in order of QuickBooks' due date for each line, earliest first, and lines with no due date come after them, "
    "by vendor name; Ask the Books put them in that order. If you say what order they are in, say they are earliest due date first, with lines that have "
    "no due date after them; never say that QuickBooks lists or listed them in this order, and never call it QuickBooks' order.")
OWE_SUMMARY_NOTE = ("On the summary, which gives no due dates, write no heading or sentence that calls an amount past due, late or overdue, and add no "
                    "sentence of your own about the missing due dates and no offer of your own to list the bills one by one; name each amount by its "
                    "aging column.")
X_OWE = "The report in the Excel file is QuickBooks' A/P Aging Summary; it does not show due dates."

_OWE_CREDITS_ALREADY_OFF = "QuickBooks' total of what you owe already takes it off."
OWE_CREDITS_1_CREDIT = "{vendor} has an open credit of {abs_amt} ({date_and_num}). " + _OWE_CREDITS_ALREADY_OFF
OWE_CREDITS_1_OTHER = "{vendor} has an open item of {abs_amt} in your favor ({date_and_num}) that is not a vendor credit. " + _OWE_CREDITS_ALREADY_OFF
OWE_CREDITS_UNCHECKED = "QuickBooks could not be checked for open vendor credits. If there are any, QuickBooks' total of what you owe already takes them off."
OWE_CREDITS_NOTE = (
    "Each open vendor credit or below-zero item in owe_open_credits is already counted in QuickBooks' A/P Aging Summary totals: "
    "never subtract it again; when owe_open_credits_table is present, present it verbatim right after its lead sentence and do not repeat the individual itemized lines from notices, "
    "otherwise show every credit sentence in notices verbatim."
)


def _owe_is_credit_type(raw_type: str) -> bool:
    return "".join((raw_type or "").split()).lower() in ("credit", "billcredit")


def _owe_extract_credits(detail: dict) -> list:
    credits_list = []
    for row in detail["rows"]:
        amt = calculate._money(row["open_balance"])
        if _owe_is_credit_type(row.get("type") or "") or (amt is not None and amt < 0):
            credits_list.append({
                "vendor": row["name"],
                "type": row["type"],
                "number": row["number"],
                "date": row["date"],
                "open_amount": row["open_balance"],
            })
    return sorted(credits_list, key=lambda c: (c["vendor"].lower(), c["date"], c["number"]))


def _owe_credits_lines(s: dict) -> list:
    items = s.get("owe_open_credits") or []
    if not items:
        return []

    def _meta(c: dict) -> tuple:
        raw_amt = str(c.get("open_amount") or "").strip()
        abs_amt = display.dollar(display.money_value(raw_amt[1:] if raw_amt.startswith("-") else raw_amt))
        d_str = _mmddyyyy(c.get("date") or "")
        num = (c.get("number") or "").strip()
        dn = ", ".join(x for x in (num, d_str) if x)
        return abs_amt, dn, _owe_is_credit_type(c.get("type") or "")

    if len(items) == 1:
        c = items[0]
        abs_amt, dn, is_cred = _meta(c)
        tpl = OWE_CREDITS_1_CREDIT if is_cred else OWE_CREDITS_1_OTHER
        return [tpl.format(vendor=c["vendor"], abs_amt=abs_amt, date_and_num=dn)]

    has_other = any(not _owe_is_credit_type(c.get("type") or "") for c in items)
    lead = (
        "QuickBooks' total of what you owe already takes off these open vendor credits and other open items in your favor:"
        if has_other else
        "QuickBooks' total of what you owe already takes off these open vendor credits:"
    )
    if len(items) <= 3:
        parts = []
        for c in items:
            abs_amt, dn, _is_cred = _meta(c)
            parts.append("%s %s (%s)" % (c["vendor"], abs_amt, dn) if dn else "%s %s" % (c["vendor"], abs_amt))
        return ["%s %s." % (lead, "; ".join(parts))]

    out = [lead]
    for c in items:
        abs_amt, dn, is_cred = _meta(c)
        kind_words = "open credit of" if is_cred else "open item in your favor of"
        out.append("- %s: %s %s (%s)" % (c["vendor"], kind_words, abs_amt, dn) if dn else "- %s: %s %s" % (c["vendor"], kind_words, abs_amt))
    return out


def _owe_credits_table(items: list) -> Optional[str]:
    if not items or len(items) < 2:
        return None
    has_num = any((c.get("number") or "").strip() for c in items)
    headers = ["Vendor", "Type", "Number", "Date", "Open Balance"] if has_num else ["Vendor", "Type", "Date", "Open Balance"]
    body = []
    for c in items:
        d_str = _mmddyyyy(c.get("date") or "")
        bal = display.dollar(display.money_value(str(c.get("open_amount") or "").strip()))
        if has_num:
            body.append([c["vendor"], c.get("type") or "", (c.get("number") or "").strip(), d_str, bal])
        else:
            body.append([c["vendor"], c.get("type") or "", d_str, bal])
    return display._md_table(headers, body)


def _owe_as_of_words(subtitle) -> str:
    m = bills_due._AS_OF.search(subtitle or "")
    return ("%s %s, %s" % m.groups()) if m else ""


def _owe_line(row: dict) -> dict:
    return {"vendor": row["name"], "open_balance": row["open_balance"],
            "values": {"Type": row["type"], "Num": row["number"], "Date": row["date"], "Due Date": row["due_date"]}}


def _owe_type_is_bill(row: dict) -> bool:
    return "".join((row.get("type") or "").split()).lower() == "bill"


def _due_before(row: dict, as_of) -> bool:
    due = bills_due._iso(row.get("due_date"))
    return bool(due and as_of and due < as_of)


def _resolve_pay_day(as_of: date, pay_day: int) -> date:
    last_this = calendar.monthrange(as_of.year, as_of.month)[1]
    clamped_this = min(pay_day, last_this)
    if as_of.day <= clamped_this:
        return date(as_of.year, as_of.month, clamped_this)
    ny, nm = (as_of.year + 1, 1) if as_of.month == 12 else (as_of.year, as_of.month + 1)
    last_next = calendar.monthrange(ny, nm)[1]
    return date(ny, nm, min(pay_day, last_next))


def _owe_number(v):
    x = amount_key(str(v if v is not None else ""))
    return None if x.is_infinite() else x


def _owe_fast_path(s: dict) -> bool:
    if s.get("partial") or s.get("limited"):
        return False
    cols = s.get("aging_columns")
    if not isinstance(cols, dict) or not cols or not any(str(t).strip().lower() == "current" for t in cols):
        return False
    if bills_due.as_of_date(s.get("report_dates")) is None:
        return False
    cells = [cols]
    for r in s.get("rows") or []:
        if not isinstance(r, dict) or not isinstance(r.get("values"), dict):
            return False
        cells.append(r["values"])
    for d in cells:
        for title, v in d.items():
            x = _owe_number(v)
            if x is None or x < 0:
                return False
            if str(title).strip().lower() not in ("current", "total") and x != 0:
                return False
    return True


def _owe_with(out: ToolOutput, due: dict, sentences: list, notes: list, limited: bool = False, extra_struct: dict | None = None, credit_notices: list | None = None) -> ToolOutput:
    new = copy.copy(out)
    s = dict(out.structured)
    if extra_struct:
        s.update(extra_struct)
    s["due_dates"] = {**due, "text": list(sentences)}
    s["notes_for_claude"] = list(s.get("notes_for_claude") or []) + notes
    if credit_notices:
        notices = list(s.get("notices") or [])
        for cn in credit_notices:
            if cn not in notices:
                notices.append(cn)
        s["notices"] = notices
    base_text = out.text.rstrip()
    if limited or s.get("limited"):
        shared_l1 = SENTENCES["L1"]
        base_text = base_text.replace(" " + shared_l1, "").replace(shared_l1, "").rstrip()
    tail = list(sentences) + [cn for cn in (credit_notices or []) if cn not in sentences]
    text = (base_text + " " + " ".join(tail)).strip()
    if limited or s.get("limited"):
        text, s = _apply_report_l1(text, s)
    new.structured = s
    new.text = text
    return new


def _owe_none(out: ToolOutput, key: str, as_of: str) -> ToolOutput:
    return _owe_with(out, {"verdict": "none", "reason": _OWE_FAIL_REASON[key], "as_of": as_of}, [OWE_DUE_SENTENCES[key]],
                     [OWE_DUE_DATES_NOTE, OWE_SUMMARY_NOTE],
                     extra_struct={"owe_open_credits_checked": False},
                     credit_notices=[OWE_CREDITS_UNCHECKED])


def _owe_plural(key: str, n: int, **fill) -> str:
    return OWE_DUE_SENTENCES[key + "_1"].format(**fill) if n == 1 else OWE_DUE_SENTENCES[key].format(n=n, **fill)


def _owe_more(key: str, more: int, k: int) -> str:
    full_key = (key + "_K1") if k == 1 and (key + "_K1") in OWE_DUE_SENTENCES else key
    return OWE_DUE_SENTENCES[full_key + "_1"].format(k=k) if more == 1 else OWE_DUE_SENTENCES[full_key].format(k=k, more=more)


def _owe_check_detail(s: dict, f):
    as_of = bills_due.as_of_date(f.parsed.subtitle)
    as_of_words = _owe_as_of_words(f.parsed.subtitle)
    if as_of is None:
        return None, None, "", "F_DATE"
    summary_as_of = bills_due.as_of_date(s.get("report_dates"))
    if summary_as_of is None:
        return None, as_of, as_of_words, "F_DATE_S"
    if not _OPEN_CREDITS_COLUMNS <= {c.strip().lower() for c in f.parsed.columns}:
        return None, as_of, as_of_words, "F_MATCH"
    detail = bills_due.detail_rows(f.parsed)
    dtotal = (detail.get("total") or {}).get("amount")
    if summary_as_of != as_of or (not f.limited and (dtotal is None or s.get("total") is None or _owe_number(dtotal) is None
                                                     or _owe_number(dtotal) != _owe_number(s.get("total")))):
        return None, as_of, as_of_words, "F_MATCH"
    return detail, as_of, as_of_words, None


def _owe_read(out: ToolOutput, f) -> ToolOutput:
    s = out.structured
    detail, as_of, as_of_words, fail_key = _owe_check_detail(s, f)
    if fail_key is not None:
        return _owe_none(out, fail_key, as_of_words)
    credits_list = _owe_extract_credits(detail)
    extra_s: dict = {"owe_open_credits_checked": not bool(f.limited)}
    if credits_list:
        extra_s["owe_open_credits"] = credits_list
        cred_tbl = _owe_credits_table(credits_list)
        if cred_tbl is not None:
            extra_s["owe_open_credits_table"] = cred_tbl
    credit_notices = _owe_credits_lines(extra_s)
    if f.limited and not credits_list:
        credit_notices = [OWE_CREDITS_UNCHECKED]
    overdue, due_later, received, other = [], [], [], []
    for row in detail["rows"]:
        due_day = bills_due._iso(row["due_date"])
        amt = calculate._money(row["open_balance"])
        if amt is not None and amt < 0:
            other.append(row)
        elif bills_due.is_received_not_billed(row):
            received.append(row)
        elif _owe_type_is_bill(row) and due_day is not None:
            (overdue if _due_before(row, as_of) else due_later).append(row)
        else:
            other.append(row)
    lists = {k: sorted(v, key=bills_due._sort_key) for k, v in (("overdue", overdue), ("received", received), ("other", other))}
    overdue_total = calculate.total_of([r["open_balance"] for r in overdue]) if overdue else None
    od_text = ""
    if overdue_total is not None:
        n_od = len(overdue)
        od_amt = display.dollar(overdue_total)
        od_text = ("The 1 bill past its due date totals %s." % od_amt) if n_od == 1 else ("The %d bills past their due date total %s." % (n_od, od_amt))
    block = {"lists": {k: [_owe_line(r) for r in rows] for k, rows in lists.items()}, "more": {"overdue": 0, "received": 0, "other": 0}}

    def assemble(blk):
        due = {"verdict": "read", "as_of": as_of_words, "due_later_count": len(due_later)}
        for k in ("overdue", "received", "other"):
            due[k] = blk["lists"][k]
            due[k + "_count"] = len(lists[k])
            due[k + "_more"] = blk["more"][k]
        if overdue_total is not None:
            due["worked_out_totals"] = [{"what": "overdue", "count": len(overdue), "amount": overdue_total, "text": od_text}]
        sentences = [OWE_DUE_SENTENCES["S_LEAD"].format(as_of=as_of_words)]
        if overdue:
            sentences.append(_owe_plural("S_SOME", len(overdue)))
            if due["overdue_more"]:
                sentences.append(_owe_more("S_SOME_MORE", due["overdue_more"], len(due["overdue"])))
            if overdue_total is not None:
                sentences.append(od_text)
        elif f.limited or s.get("limited"):
            sentences.append(OWE_DUE_SENTENCES["F_LIMITED"])
        elif any(_owe_type_is_bill(r) for r in other):
            sentences.append(OWE_DUE_SENTENCES["S_NONE_B"])
        else:
            sentences.append(OWE_DUE_SENTENCES["S_NONE"])
        if due_later:
            sentences.append(_owe_plural("S_NOTYET", len(due_later), as_of=as_of_words))
        if received:
            sentences.append(_owe_plural("S_RECEIPT", len(received)))
            if due["received_more"]:
                sentences.append(_owe_more("S_RECEIPT_MORE", due["received_more"], len(due["received"])))
        if other:
            sentences.append(_owe_plural("S_OTHER", len(other)))
            if due["other_more"]:
                sentences.append(_owe_more("S_OTHER_MORE", due["other_more"], len(due["other"])))
        if f.limited or s.get("limited"):
            sentences.append(tool_sentence("L1"))
        notes = [OWE_DUE_DATES_NOTE] + ([ORDER_NOTE_DUE] if any(due[k] for k in lists) else []) + ([OWE_CREDITS_NOTE] if credits_list else [])
        return _owe_with(out, due, sentences, notes, limited=bool(f.limited), extra_struct=extra_s, credit_notices=credit_notices)

    return assemble(block)


def _owe_excel_credits(out: ToolOutput, session, as_of_date, period, ctx: dict) -> ToolOutput:
    s = dict(out.structured)
    text = out.text or ""

    def _with_credit_notices(extra: dict, cnotices: list, limited: bool = False) -> ToolOutput:
        s.update(extra)
        notices = list(s.get("notices") or [])
        for cn in cnotices:
            if cn not in notices:
                notices.append(cn)
        s["notices"] = notices
        new_text = (text.rstrip() + " " + " ".join(cnotices)).strip() if cnotices else text
        if limited or s.get("limited"):
            new_text, s_lim = _apply_report_l1(new_text, s)
            return ToolOutput(new_text, s_lim, False)
        return ToolOutput(new_text, s, False)

    try:
        p = rq.resolve_period(period, as_of_date=as_of_date, to_date=None, default="today", balance_style=True)
        f = rt._fetch(session, "who_do_we_owe", rq.aging("APAgingDetail", p), False, {**ctx, "company": s.get("company")})
        detail, _as_of, _as_of_words, fail_key = _owe_check_detail(s, f)
        if fail_key is not None:
            return _with_credit_notices({"owe_open_credits_checked": False}, [OWE_CREDITS_UNCHECKED])
        credits_list = _owe_extract_credits(detail)
        extra: dict = {"owe_open_credits_checked": not bool(f.limited)}
        if credits_list:
            extra["owe_open_credits"] = credits_list
        cnotices = _owe_credits_lines(extra)
        if f.limited and not credits_list:
            cnotices = [OWE_CREDITS_UNCHECKED]
        return _with_credit_notices(extra, cnotices, limited=bool(f.limited))
    except QbError as e:
        if e.key in ("E26", "E27"):
            log.info("who_do_we_owe excel credit read ended the call key=%s", e.key)
            return rt._error(e)
        return _with_credit_notices({"owe_open_credits_checked": False}, [OWE_CREDITS_UNCHECKED])
    except Exception:
        log.exception("who_do_we_owe excel credit read failed")
        return _with_credit_notices({"owe_open_credits_checked": False}, [OWE_CREDITS_UNCHECKED])


def who_do_we_owe_aged(session, as_of_date=None, period=None, top=5, include_detail=False, max_rows=None, _ctx=None) -> ToolOutput:
    ctx = dict(_ctx or {})
    summary_only = bool(ctx.pop("summary_only", False))
    shared_ctx = ctx or None
    if include_detail:
        return rt.who_do_we_owe(session, as_of_date=as_of_date, period=period, top=top, include_detail=True, max_rows=max_rows, _ctx=shared_ctx)
    out = rt.who_do_we_owe(session, as_of_date=as_of_date, period=period, top=top, include_detail=False, max_rows=max_rows, _ctx=shared_ctx)
    if out.is_error or not isinstance(out.structured, dict) or "report" not in out.structured:
        return out
    if summary_only:
        return out
    if ctx.get("for_excel"):
        return _owe_excel_credits(out, session, as_of_date, period, ctx)
    s = out.structured
    try:
        p = rq.resolve_period(period, as_of_date=as_of_date, to_date=None, default="today", balance_style=True)
        f = rt._fetch(session, "who_do_we_owe", rq.aging("APAgingDetail", p), False, {**ctx, "company": s.get("company")})
        return _owe_read(out, f)
    except QbError as e:
        if e.key in ("E26", "E27"):
            log.info("who_do_we_owe detail read ended the call key=%s", e.key)
            return rt._error(e)
        if e.key in ("E5", "E15"):
            return _owe_none(out, "F_REFUSED", "")
        if e.key == "E16":
            return _owe_none(out, "F_NOREPORT", "")
        log.error("who_do_we_owe detail read failed key=%s raw=%s", e.key, e.raw)
        return _owe_none(out, "F_READ", "")
    except Exception:
        log.exception("who_do_we_owe detail read failed")
        return _owe_none(out, "F_READ", "")


def _bills_apart_rows(credits: list, below_zero: list) -> list:
    return [{"label": c["vendor"], "list": what, "terms": c.get("terms", ""), "type": "Vendor Credit" if what == "Vendor credit" else c.get("type", ""), "number": c["number"], "bill_date": c["date"],
             "due_date": "", "aging": "", "open_balance": c["open_amount"]} for what, group in (("Vendor credit", credits), ("Other amount below zero", below_zero)) for c in group]


def _cash_of_all_banks(session, tool: str, sources: list, company: str) -> dict:
    out = {"total": None, "total_label": None, "lines": [], "source": None, "limited": False, "note": None, "refused": None, "total_refused": None, "permission_refused": False}
    f, refused = bills_due._try(lambda: bills_due._balance_sheet(session, tool, sources, company))
    if f is not None:
        out["limited"] = f.limited
        total, label = rt.all_bank_total(f.parsed)
        if total is not None:
            out.update(total=total, total_label=label, source="Balance Sheet bank total row")
            return out
    accounts, refused2 = bills_due._try(lambda: lt._query(session, bills_due.rr.bank_accounts(), tool))
    sources.append("AccountQueryRq (Bank)")
    if accounts is None:
        out["refused"] = refused2 or refused
        return out
    out["lines"] = [{"name": a["name"], "balance": a.get("balance", "")} for a in lp.parse_accounts(accounts[0])]
    out.update(source="Bank accounts", limited=out["limited"] or accounts[1], note=bills_due.sentence_for("RN27" if refused else "N7"))
    out["permission_refused"] = bool(refused and refused == bills_due.sentence_for("E5") and out["lines"])
    if not out["permission_refused"]:
        out["total_refused"] = refused
    return out


def _bills_cash_text(cash: dict) -> str:
    if cash["total"] is not None:
        return "Cash in the bank (QuickBooks' %s, %s): %s." % (cash["source"], cash["total_label"], display.dollar(display.money_value(cash["total"])))
    if cash["lines"]:
        named = ("Bank total: %s " % cash["total_refused"]) if cash.get("total_refused") else ""
        return "%sCash in the bank, account by account. %s %s." % (
            named, cash["note"], "; ".join("%s %s" % (l["name"], display.dollar(display.money_value(l["balance"]))) for l in cash["lines"]))
    return bills_due._cash_text(cash)


@bills_due._safe
def bills_to_pay_by_due(session, days_ahead=7, max_rows=None, for_excel=False, pay_day=None, due_by_weekday=None) -> ToolOutput:
    tool = "bills_to_pay"
    try:
        days = int(days_ahead)
    except (TypeError, ValueError):
        raise QbError("B7", raw="bad days_ahead %r" % (days_ahead,))
    if not 1 <= days <= 36500:
        raise QbError("B7", raw="days_ahead out of range %r" % days)
    pday = None
    if pay_day is not None:
        if isinstance(pay_day, bool) or not isinstance(pay_day, int):
            raise QbError("B7", raw="bad pay_day %r" % (pay_day,))
        pday = pay_day
        if not 1 <= pday <= 31:
            raise QbError("B7", raw="pay_day out of range %r" % pday)
    weekday_name = None
    if due_by_weekday is not None:
        if not isinstance(due_by_weekday, str) or due_by_weekday.strip().lower() not in _WEEKDAYS:
            raise QbError("B5", raw="bad due_by_weekday %r" % (due_by_weekday,))
        weekday_name = due_by_weekday.strip().lower()
    cap = rt.FOR_EXCEL_ROWS if (for_excel or max_rows is None) else bills_due._limit_cap(max_rows, bills_due.lr.DEFAULT_ROWS)
    company = rt._company(session, tool, None)
    sources = ["AgingReportQueryRq (APAgingDetail)"]
    det, det_ref = bills_due._try(lambda: rt._fetch(session, tool, bills_due.rr.aging("APAgingDetail"), False))
    as_of = bills_due.as_of_date(det.parsed.subtitle) if det is not None else None
    target_date = None
    if as_of is not None:
        if pday is not None:
            target_date = _resolve_pay_day(as_of, pday)
            days = (target_date - as_of).days
        elif weekday_name is not None:
            target_wd = _WEEKDAYS.index(weekday_name)
            days = (target_wd - as_of.weekday()) % 7
            target_date = as_of + timedelta(days=days)
        elif days != 7:
            target_date = as_of + timedelta(days=days)
    through_str = target_date.strftime("%m/%d/%Y") if target_date is not None else None
    dr = bills_due.detail_rows(det.parsed) if det is not None else {"rows": [], "subtotals": [], "total": None}
    picked, received, no_due, credit_rows, below_zero = [], [], [], [], []
    for row in sorted(dr["rows"], key=bills_due._sort_key):
        if "".join((row.get("type") or "").split()).lower() == "credit":
            credit_rows.append({"vendor": row["name"], "number": row["number"], "date": row["date"], "open_amount": row["open_balance"]})
            continue
        amt = calculate._money(row["open_balance"])
        if amt is not None and amt < 0:
            below_zero.append({"vendor": row["name"], "type": row["type"], "number": row["number"], "date": row["date"], "open_amount": row["open_balance"]})
            continue
        if bills_due.is_received_not_billed(row):
            received.append(row)
            continue
        past = _due_before(row, as_of)
        dtd = bills_due.days_to_due(row, as_of)
        if past or (dtd is not None and 0 <= dtd <= days):
            picked.append({**row, "past_due": past})
        elif _owe_type_is_bill(row) and bills_due._iso(row["due_date"]) is None:
            no_due.append(row)
    win_total = calculate.total_of([b["open_balance"] for b in picked]) if (as_of is not None and not det_ref and picked) else None
    pd_amounts = [b["open_balance"] for b in picked if b["past_due"]] if win_total is not None else []
    pd_total = calculate.total_of(pd_amounts) if pd_amounts else None
    if weekday_name is not None:
        w_words = "overdue or due by %s" % weekday_name.capitalize()
    elif days == 0 and through_str is not None:
        w_words = "overdue or due through %s" % through_str
    elif days == 0:
        w_words = "overdue or due today"
    elif through_str is not None:
        w_words = "overdue or due through %s" % through_str
    else:
        w_words = "overdue or due in the next %d days" % days
    window_meta = {"days_ahead": days}
    if through_str is not None:
        window_meta["through_date"] = through_str
    if weekday_name is not None:
        window_meta["due_by_weekday"] = weekday_name
    shown, bills_more = bills_due._cut(picked, cap)
    received_shown, received_more = bills_due._cut([{k: r_[k] for k in ("type", "number", "date", "name", "bucket", "open_balance")} for r_ in received], cap)
    no_due_shown, no_due_more = bills_due._cut([_owe_line(r_) for r_ in no_due], cap)
    below_zero_all = sorted(below_zero, key=lambda c: (c["vendor"].lower(), c["date"]))
    below_zero_shown, below_zero_more = bills_due._cut(below_zero_all, cap)
    terms: dict = {}
    vend_ref = None
    if shown:
        vend, vend_ref = bills_due._try(lambda: bills_due.lt._read_all(session, bills_due.rr.vendor_terms(), tool)[:2])
        sources.append("VendorQueryRq")
        if vend is not None:
            terms = {v["name"]: v.get("terms", "") for v in bills_due.lp.parse_vendors(vend[0])}
    credits_all = sorted(credit_rows, key=lambda c: (c["vendor"].lower(), c["date"]))
    credits, credits_more = bills_due._cut(credits_all, cap)
    session = _BasisSession(session, strip_bs_basis=True)
    cash = _cash_of_all_banks(session, tool, sources, company)
    limited = cash["limited"] or bool(det and det.limited)
    limited_reads = []
    if cash["limited"]:
        limited_reads.append("cash")
    if det and det.limited:
        limited_reads.append("bills")
    for c in credits:
        c["terms"] = terms.get(c["vendor"], "")
    block = {"lists": {"bills": shown, "received": received_shown, "credits": credits, "no_due": no_due_shown, "below_zero": below_zero_shown},
             "more": {"bills": bills_more, "received": received_more, "credits": credits_more, "no_due": no_due_more, "below_zero": below_zero_more}}

    def assemble(block):
        shown, received_shown, credits = block["lists"]["bills"], block["lists"]["received"], block["lists"]["credits"]
        bills_more, received_more, credits_more = block["more"]["bills"], block["more"]["received"], block["more"]["credits"]
        no_due_shown, no_due_more = block["lists"]["no_due"], block["more"]["no_due"]
        below_zero_shown, below_zero_more = block["lists"]["below_zero"], block["more"]["below_zero"]
        groups: dict = {}
        for row in shown:
            g = groups.setdefault(row["name"], {"vendor": row["name"], "terms": terms.get(row["name"], ""), "bills": []})
            g["bills"].append({k: row[k] for k in ("type", "number", "date", "due_date", "aging", "open_balance", "bucket", "past_due")})
        by_vendor = list(groups.values())
        wt = []
        if win_total is not None:
            n_picked = len(picked)
            w_amt = display.dollar(win_total)
            win_text = ("The 1 bill %s totals %s." % (w_words, w_amt)) if n_picked == 1 else ("The %d bills %s total %s." % (n_picked, w_words, w_amt))
            wt.append({"what": "window", "count": n_picked, "in_result": len(shown), "amount": win_total, **window_meta, "text": win_text})
            if pd_total is not None:
                k_pd = len(pd_amounts)
                p_amt = display.dollar(pd_total)
                if k_pd == n_picked:
                    pd_text = "It is past its due date." if n_picked == 1 else ("All %d are past their due date." % n_picked)
                elif k_pd == 1:
                    pd_text = "1 of them, %s, is past its due date." % p_amt
                else:
                    pd_text = "%d of them, %s, are past their due date." % (k_pd, p_amt)
                wt.append({"what": "past_due", "count": k_pd, "amount": pd_total, **window_meta, "text": pd_text})
        label = "Bills to pay - %s" % ((det.parsed.subtitle.strip() if det is not None else "") or rt.NO_LABEL)
        parts = ["%s - %s (QuickBooks' own reports)." % (company, label), _bills_cash_text(cash)]
        if vend_ref:
            parts.append("Vendor terms: " + vend_ref)
        cut_sentences = []
        if det_ref:
            parts.append("Bills: " + det_ref)
        elif as_of is None:
            if dr["subtotals"] or dr["total"]:
                parts.append("QuickBooks' own lines on the A/P Aging Detail report: %s." % "; ".join(
                    "%s %s" % (x["label"], display.dollar(display.money_value(x["amount"]))) for x in dr["subtotals"] + ([dr["total"]] if dr["total"] else [])))
        elif not picked:
            if days == 0 and weekday_name is None:
                parts.append(("QuickBooks shows no unpaid bills that are overdue or due through %s." % through_str) if through_str is not None else "QuickBooks shows no unpaid bills that are overdue or due today.")
            else:
                parts.append(sentence_for("N13", n=days))
        else:
            if weekday_name is not None:
                parts.append("Bills that are overdue or due by %s (through %s), by vendor:" % (weekday_name.capitalize(), through_str))
            elif days == 0 and through_str is not None:
                parts.append("Bills that are overdue or due through %s, by vendor:" % through_str)
            elif days == 0:
                parts.append("Bills that are overdue or due today, by vendor:")
            elif through_str is not None:
                parts.append("Bills that are overdue or due in the next %d days (through %s), by vendor:" % (days, through_str))
            else:
                parts.append("Bills that are overdue or due in the next %d days, by vendor:" % days)
            for g in by_vendor:
                parts.append("%s%s:" % (g["vendor"], (" (the vendor's usual terms in QuickBooks: %s)" % g["terms"]) if g["terms"] else ""))
                for b in g["bills"]:
                    parts.append("   " + bills_due._line("%s %s" % (b["type"], b["number"]) if b["number"] else b["type"], "dated %s" % b["date"] if b["date"] else "",
                                                "due %s" % b["due_date"] if b["due_date"] else "", "past its due date" if b["past_due"] else
                                                ("in the %s group" % b["bucket"] if b["bucket"] else ""), "open balance %s" % display.dollar(display.money_value(b["open_balance"]))))
            if bills_more:
                cs = _cut_more_sentence("The first bill is listed", "The first {k} bills are listed", len(shown), bills_more, "A/P Aging Detail")
                parts.append("   " + cs)
                cut_sentences.append(cs)
            if dr["subtotals"] or dr["total"]:
                parts.append("QuickBooks' own lines on the A/P Aging Detail report: %s." % "; ".join(
                    "%s %s" % (x["label"], display.dollar(display.money_value(x["amount"]))) for x in dr["subtotals"] + ([dr["total"]] if dr["total"] else [])))
            if wt:
                parts.append(" ".join(e["text"] for e in wt))
        if received_shown and not det_ref:
            parts.append(sentence_for("RN19"))
            for x in received_shown:
                parts.append("   " + bills_due._line("%s %s" % (x["type"], x["number"]) if x["number"] else x["type"], x["name"],
                                           "dated %s" % x["date"] if x["date"] else "", "open balance %s" % display.dollar(display.money_value(x["open_balance"]))))
            if received_more:
                cs = _cut_more_sentence("The first receipt line is listed", "The first {k} receipt lines are listed", len(received_shown), received_more, "A/P Aging Detail")
                parts.append("   " + cs)
                cut_sentences.append(cs)
        if no_due_shown and not det_ref:
            parts.append(_rn_no_due(len(no_due_shown) + no_due_more, days))
            for x in no_due_shown:
                v = x["values"]
                parts.append("   " + bills_due._line("%s %s" % (v["Type"], v["Num"]) if v["Num"] else v["Type"], x["vendor"],
                                           "dated %s" % v["Date"] if v["Date"] else "", "open balance %s" % display.dollar(display.money_value(x["open_balance"]))))
            if no_due_more:
                cs = _cut_more_sentence("The first bill with no due date is listed", "The first {k} bills with no due date are listed", len(no_due_shown), no_due_more, "A/P Aging Detail")
                parts.append("   " + cs)
                cut_sentences.append(cs)
        if det is not None and det_ref is None:
            if credits:
                parts.append("Vendor credits QuickBooks shows as still open, each on its own line and not taken off any bill:")
                for c in credits:
                    parts.append("   " + bills_due._line(c["vendor"], "credit %s" % c["number"] if c["number"] else "credit", "dated %s" % c["date"] if c["date"] else "",
                                               "open amount %s" % display.dollar(display.money_value(c["open_amount"]))))
                if credits_more:
                    cs = _cut_more_sentence("The first credit is listed", "The first {k} credits are listed", len(credits), credits_more, "A/P Aging Detail")
                    parts.append("   " + cs)
                    cut_sentences.append(cs)
            else:
                parts.append("QuickBooks shows no open vendor credits.")
            if below_zero_shown:
                parts.append("Other amounts below zero that QuickBooks shows as still open, each on its own line and not taken off any bill:")
                for bz in below_zero_shown:
                    parts.append("   " + bills_due._line(bz["vendor"], "%s %s" % (bz["type"], bz["number"]) if bz["number"] else bz["type"],
                                               "dated %s" % bz["date"] if bz["date"] else "", "open amount %s" % display.dollar(display.money_value(bz["open_amount"]))))
                if below_zero_more:
                    cs = _cut_more_sentence("The first other line is listed", "The first {k} other lines are listed", len(below_zero_shown), below_zero_more, "A/P Aging Detail")
                    parts.append("   " + cs)
                    cut_sentences.append(cs)
        if det is not None and as_of is None:
            parts.append(sentence_for("RN4"))
        partial = bool(bills_more or credits_more or received_more or no_due_more or below_zero_more)
        if limited:
            parts.append(tool_sentence("L1"))
        rows = [{"label": g["vendor"], "list": "Bill to pay", "terms": g["terms"], "type": b["type"], "number": b["number"], "bill_date": b["date"],
                 "due_date": b["due_date"], "aging": b["aging"], "open_balance": b["open_balance"]} for g in by_vendor for b in g["bills"]]
        rows += [{"label": x["name"], "list": "Received, bill not yet entered", "terms": "", "type": x["type"], "number": x["number"],
                  "bill_date": x["date"], "due_date": "", "aging": "", "open_balance": x["open_balance"]} for x in received_shown]
        rows += [{"label": x["vendor"], "list": "Bill with no due date in QuickBooks", "terms": "", "type": x["values"]["Type"],
                  "values": {"Num": x["values"]["Num"], "Date": x["values"]["Date"]}, "due_date": "", "aging": "", "open_balance": x["open_balance"]}
                 for x in no_due_shown]
        rows += _bills_apart_rows(credits, below_zero_shown)
        rows += bills_due._cash_bill_rows(cash)
        for r in rows:
            if r["list"] in ("Cash in the bank", "Bank account"):
                r["bank_balance"] = r.pop("open_balance")
        sections = [
            bills_due._section("A/P Aging Detail", det.parsed.subtitle.strip() if det is not None else "", [g for g in by_vendor], None, bool(det and det.limited), bool(bills_more), det_ref),
            bills_due._section("Received, bill not yet entered", "no due date", received_shown, None, bool(det and det.limited), bool(received_more), None),
            *([bills_due._section("Bills with no due date in QuickBooks", "no due date", no_due_shown, None, bool(det and det.limited), bool(no_due_more), None)]
              if no_due_shown else []),
            bills_due._section("Vendor credits", "open credits", credits, None, bool(det and det.limited), bool(credits_more), None),
            *([bills_due._section("Other amounts below zero", "open amounts", below_zero_shown, None, bool(det and det.limited), bool(below_zero_more), None)]
              if below_zero_shown else []),
            bills_due._section("Cash", cash["source"] or "", cash["lines"], cash["total"], cash["limited"], False, cash["refused"]),
            *([bills_due._section("Vendor terms", "", [], None, False, False, vend_ref)] if vend_ref else []),
        ]
        said: list = []
        if not det_ref and not picked and as_of is not None:
            said.append((("QuickBooks shows no unpaid bills that are overdue or due through %s." % through_str) if through_str is not None else "QuickBooks shows no unpaid bills that are overdue or due today.") if (days == 0 and weekday_name is None) else sentence_for("N13", n=days))
        if received_shown and not det_ref:
            said.append(sentence_for("RN19"))
        if no_due_shown and not det_ref:
            said.append(_rn_no_due(len(no_due_shown) + no_due_more, days))
        if det is not None and as_of is None:
            said.append(sentence_for("RN4"))
        said.extend(cut_sentences)
        if limited:
            said.append(tool_sentence("L1"))
        structured = bills_due._shape(session, company, "Bills to pay", label.partition(" - ")[2], sources, sections=sections, rows=rows, total=None,
                            notices=said + bills_due._cash_notices(cash), refusal_notices=bills_due._cash_refusals(cash),
                            limited=limited, limited_reads=limited_reads, partial=partial, as_of=(det.parsed.subtitle.strip() or None) if det is not None else None,
                            days_ahead=days, bills=by_vendor, received_not_billed=received_shown, no_due_date=no_due_shown, below_zero=below_zero_shown,
                            notes_for_claude=[BILLS_PAST_DUE_NOTE, BILLS_SIDE_BY_SIDE_NOTE], credits=credits, report_lines=dr["subtotals"] + ([dr["total"]] if dr["total"] else []),
                            cash={k: cash[k] for k in ("total", "total_label", "lines", "source", "note", "refused")},
                            terms_label="the vendor's usual terms in QuickBooks",
                            **({"worked_out_totals": wt} if wt else {}),
                            **({"through_date": through_str} if through_str is not None else {}),
                            **({"due_by_weekday": weekday_name} if weekday_name is not None else {}),
                            **({"pay_day": pday} if pday is not None else {}))
        return ToolOutput("\n".join(p.rstrip() for p in parts if p.strip()), structured)

    return assemble(block)



LATE_SENTENCES = {
    "L_LEAD": "The due dates in QuickBooks' Open Invoices report were compared with QuickBooks' report date, {as_of}.",
    "L_NONE": "No invoice is past its due date.",
    "L_NONE_B": "No invoice with a due date is past its due date.",
    "L_SOME_1": "1 customer has an invoice past its due date:",
    "L_SOME": "{n} customers have invoices past their due dates:",
    "L_MORE_1": "The first {k} customers are listed, and 1 more is not listed. QuickBooks' own Open Invoices report shows every one.",
    "L_MORE": "The first {k} customers are listed, and {more} more are not listed. QuickBooks' own Open Invoices report shows every one.",
    "L_MORE_K1_1": "The first customer is listed, and 1 more is not listed. QuickBooks' own Open Invoices report shows every one.",
    "L_MORE_K1": "The first customer is listed, and {more} more are not listed. QuickBooks' own Open Invoices report shows every one.",
    "L_60_1": "1 of them has an invoice more than 60 days past its due date:",
    "L_60": "{n} of them have an invoice more than 60 days past its due date:",
    "L_60_0": "None of them has an invoice more than 60 days past its due date.",
    "L_60_MORE_K1_1": "The first of these customers is listed, and 1 more is not listed. QuickBooks' own Open Invoices report shows every one.",
    "L_60_MORE_K1": "The first of these customers is listed, and {more} more are not listed. QuickBooks' own Open Invoices report shows every one.",
    "L_60_MORE_1": "The first {k} of these customers are listed, and 1 more is not listed. QuickBooks' own Open Invoices report shows every one.",
    "L_60_MORE": "The first {k} of these customers are listed, and {more} more are not listed. QuickBooks' own Open Invoices report shows every one.",
    "L_NOLINE": "QuickBooks' A/R Aging Summary has no line for this customer, so no total is shown for it.",
    "L_NODUE_1": "This invoice has no due date in QuickBooks, so it is listed here, apart from the invoices with a due date:",
    "L_NODUE": "These {n} invoices have no due date in QuickBooks, so they are listed here, apart from the invoices with a due date:",
    "L_NODUE_MORE_K1_1": "The first of these invoices is listed, and 1 more is not listed. QuickBooks' own Open Invoices report shows every one.",
    "L_NODUE_MORE_K1": "The first of these invoices is listed, and {more} more are not listed. QuickBooks' own Open Invoices report shows every one.",
    "L_NODUE_MORE_1": _FIRST_K_MORE_1 + " QuickBooks' own Open Invoices report shows every one.",
    "L_NODUE_MORE": _FIRST_K_MORE + " QuickBooks' own Open Invoices report shows every one.",
    "L_ITEMS_1": "This other open item of a late customer is not an invoice. It was not taken off the late invoices or added to them, and QuickBooks' total for the customer already counts it:",
    "L_ITEMS": "These {n} other open items of the late customers are not invoices. They were not taken off the late invoices or added to them, and QuickBooks' total for each customer already counts them:",
    "L_ITEMS_NONE_1": ("A late customer also has 1 open item that is not an invoice. It was not taken off the late invoices or added to them, and QuickBooks' "
                       "total for the customer already counts it. It is not listed here; QuickBooks' own Open Invoices report shows it."),
    "L_ITEMS_NONE": ("The late customers also have {n} open items that are not invoices. They were not taken off the late invoices or added to them, and "
                     "QuickBooks' total for each customer already counts them. They are not listed here; QuickBooks' own Open Invoices report shows every one."),
    "L_FAST": ("Every amount in QuickBooks' A/R Aging Summary as of {as_of} is in its Current column, and none is below zero, so no invoice is past its "
               "due date."),
    "LF_REFUSED": "QuickBooks did not let this sign-in read its Open Invoices report, so this answer says nothing about which customers are late.",
    "LF_NOREPORT": ("This copy of QuickBooks does not offer its Open Invoices report through the connection, so this answer says nothing about which "
                    "customers are late."),
    "LF_READ": "QuickBooks' due dates could not be read for this answer, so this answer says nothing about which customers are late.",
    "LF_DATE": ("QuickBooks' Open Invoices report gave no report date that could be read, so this answer says nothing about which customers are "
                "late."),
    "LF_DATE_S": ("QuickBooks' A/R Aging Summary gave no report date that could be read, so this answer says nothing about which customers are "
                  "late."),
    "LF_LIMITED": "Because this QuickBooks sign-in may not see every invoice, this answer says nothing about which customers are late.",
    "LF_MATCH": ("QuickBooks' Open Invoices report did not match its A/R Aging Summary when Ask the Books read them, so this answer says nothing about "
                 "which customers are late."),
}
_LATE_FAIL_REASON = {"LF_REFUSED": "refused", "LF_NOREPORT": "noreport", "LF_READ": "read", "LF_DATE": "date", "LF_DATE_S": "date_summary",
                     "LF_LIMITED": "limited", "LF_MATCH": "match"}
RU1_SAVE = WORDING_OVERRIDES["RU1"].split(" Say ")[0]
RN4_SAVE = SENTENCES["RN4"].split(" The amounts ")[0]
X_LATE = ("The report in the Excel file lists the late customers only: their lines from QuickBooks' A/R Aging Summary and, on the sheet Late invoices, "
          "one line for each invoice that is late by one day or more, with its days late. Customers with no late invoice are not in it, "
          "and neither are invoices without a due date.")
LATE_INVOICES_SHEET = "Late invoices"
LATE_SHEET_SCOPE = "late customers only (customers with no late invoice are not listed); every late invoice is on the sheet %s" % LATE_INVOICES_SHEET
LATE_INVOICES_SCOPE = "late invoices only, one line each - As of {as_of} - days late are counted from the due date to that day"
LATE_INVOICES_COLUMNS = ["Customer", "Invoice", "Invoice date", "Due date", "Days late", "Open balance", "P.O. number", "Terms"]
COLLECTIONS_NOTE = "QuickBooks' own Collections Report counts open payments and credits in its total, so that total can differ from the late invoices added together."
LATE_DUE_DATES_NOTE = (
    "Give the sentences in due_dates.text as they are written, in their order, and under each sentence that ends with a colon list its lines: under "
    "the customers sentence the customers in customers, each with its invoices in late_invoices; under the over-60 sentence the customers in "
    "over_60_customers, each with its invoices in over_60_invoices; and under the no-due-date sentence the invoices in no_due_date; each invoice with "
    "the Type, Num, Date, Due Date and Days Late in its values and its open balance, as given. When a customer's late_invoices_more or over_60_invoices_more is "
    "above 0, say that that many more of those invoices are not listed. When a customer has a total_note, give it after the customer's name. A "
    "customer's customer_total is QuickBooks' total for that customer, including invoices not yet due; never call it late, overdue or past due. Call "
    "no customer or amount late, overdue or past due that those sentences do not call so, give no aging column a meaning of its own, and say how many "
    "customers have an invoice more than 60 days past its due date only as over_60_count gives it.")
ORDER_NOTE_LATE = (
    "The customers are in order of their earliest due date that has passed, oldest first, and each customer's invoices are earliest due date first; "
    "Ask the Books put them in that order. If you say what order they are in, say the customers are oldest past due date first and each customer's "
    "invoices earliest due date first; never say that QuickBooks lists or listed them in this order, and never call it QuickBooks' order.")
LATE_OPEN_ITEMS_NOTE = (
    "Under the sentence on open items that are not invoices, list each line in late_open_items: its customer, the Type, Num and Date in its values, and "
    "its open balance with its sign, as given. In every answer that uses these late invoices or a sum of them, a what-if included, also name each of these "
    "lines that belongs to a customer whose late invoices the answer uses, with its amount, and say it was not taken off the late invoices and that QuickBooks' total for the customer already counts it. Never add, subtract or combine them yourself, never send them to calculate, and call one a credit "
    "only when its Type is a credit memo or a payment. If the person asks to have them taken off, say that QuickBooks has not applied them to an invoice, "
    "and that once they are applied in QuickBooks the invoices' open balances will show it.")
_LATE_OPEN_COLUMNS = {"type", "due date", "open balance"}


def _open_item_words(customer: str, kind: str, number: str, date: str, amount: str) -> str:
    return " ".join(x for x in (customer, kind, number if number else ("of %s" % date if date else ""), display.dollar(display.money_value(amount))) if x)


def _late_line(row: dict) -> dict:
    return {"open_balance": row["open_balance"],
            "values": {"Type": row["type"], "Num": row["number"], "Date": row["date"], "Due Date": row["due_date"],
                       **({"Days Late": row["days_late"]} if "days_late" in row else {})}}


def _late_open_rows(parsed) -> list:
    out = []
    for r in parsed.rows:
        if r.kind != "data":
            continue
        out.append({"type": bills_due._cell(parsed, r, "Type"), "date": bills_due._cell(parsed, r, "Date"), "number": bills_due._cell(parsed, r, "Num"),
                    "name": (r.name or "").strip(), "due_date": bills_due._cell(parsed, r, "Due Date"),
                    "open_balance": bills_due._cell(parsed, r, "Open Balance"), "po_number": bills_due._cell(parsed, r, "P. O. #"),
                    "terms": bills_due._cell(parsed, r, "Terms")})
    return out


def _late_invoice_sheet(s: dict) -> dict:
    def lines(rows):
        return [{"label": r["name"], "kind": "data", "values": [
            r["number"] if "days_late" in r else ("%s %s" % (r["type"], r["number"])).strip(), bills_due._iso(r["date"]) or r["date"],
            bills_due._iso(r["due_date"]) or r["due_date"], str(r.get("days_late", "")), r["open_balance"], r["po_number"], r["terms"]]} for r in rows]
    late, others = s["late_sheet"]["late"], s["late_sheet"]["others"]
    apart = [{"label": "", "kind": "text", "values": []}, {"label": _late_plural("L_ITEMS", len(others)), "kind": "text", "values": []}, *lines(others),
             *([{"label": COLLECTIONS_NOTE, "kind": "text", "values": []}] if any(r["open_balance"].startswith("-") for r in others) else [])] if others else []
    return {**{k: s.get(k) for k in ("company", "limited", "partial", "retrieved_at")}, "report": "Open Invoices",
            "period_label": LATE_INVOICES_SCOPE.format(as_of=s["late_sheet"]["as_of"]), "columns": LATE_INVOICES_COLUMNS, "text_columns": (1, 6), "money_columns": {5}, "rows": lines(late) + apart}


def _late_summary_state(f_summary, units: list) -> dict:
    trow = [r for r in f_summary.parsed.rows if r.kind == "total"]
    cols = {t: v for t, v in zip(f_summary.parsed.columns, trow[-1].values)} if trow else {}
    return {"partial": False, "limited": bool(f_summary.limited), "aging_columns": cols, "report_dates": f_summary.parsed.subtitle,
            "rows": [{"values": u.get("values") or {}} for u in units]}


def _late_with_notes(out: ToolOutput, notes: list) -> ToolOutput:
    if isinstance(out.structured, dict):
        out.structured["notes_for_claude"] = list(out.structured.get("notes_for_claude") or []) + notes
    return out


def _late_plural(key: str, n: int) -> str:
    return LATE_SENTENCES[key + "_1"] if n == 1 else LATE_SENTENCES[key].format(n=n)


def _late_more(key: str, more: int, **kw) -> str:
    if kw.get("k") == 1 and (key + "_K1") in LATE_SENTENCES:
        key = key + "_K1"
    return LATE_SENTENCES[key + "_1"].format(**kw) if more == 1 else LATE_SENTENCES[key].format(more=more, **kw)


@rt._safe
def late_customers_by_due(session, top=None, _ctx=None, over_days=None) -> ToolOutput:
    tool = "late_customers_list"
    n = rt._count(top)
    company = rt._company(session, tool, _ctx)
    p = rq.Period("today")
    f_summary = rt._fetch(session, tool, rq.aging("ARAgingSummary", p), False, _ctx)
    report = "A/R Aging Summary"
    empty = rt._no_rows(f_summary, report)
    if empty:
        return empty
    units = rp.customer_unit(f_summary.parsed, False)
    grand = rp.grand_total(f_summary.parsed)
    headline = "Total owed by all customers, including amounts not yet due"
    over_zero = {} if n is not None else {"over_60_customers": [], "over_60_count": 0, "over_60_more": 0}
    for_excel = bool(_ctx and _ctx.get("for_excel"))
    roundup_only = bool(_ctx and _ctx.get("roundup_only"))

    def finish(text, struct, rows, partial, is_fallback=False):
        out = rt._finish(session, f_summary, report, p, text, struct, rows, grand, partial, len(rows), ctx=_ctx, headline_label=headline, of=struct.get("customers_listed"))
        if isinstance(out.structured, dict):
            tr = out.structured.get("total_row")
            if isinstance(tr, dict):
                tr["label"] = headline
            for rr in out.structured.get("rows") or []:
                if isinstance(rr, dict) and rr.get("kind") == "total":
                    rr["label"] = headline
            if not rows and isinstance(out.structured.get("due_dates"), dict):
                dd_lines = [str(x) for x in (out.structured["due_dates"].get("text") or []) if str(x).strip()]
                if dd_lines:
                    notices = list(out.structured.get("notices") or [])
                    for line in dd_lines:
                        if line not in notices:
                            notices.append(line)
                    out.structured["notices"] = notices
            if not is_fallback and not roundup_only:
                out.structured["report_scope"] = "late customers"
        return out

    def grand_line():
        return ("Total owed by all customers, including amounts not yet due (QuickBooks' own A/R Aging Summary total, for your own reading): %s." % display.dollar(display.money_value(grand))
                ) if grand is not None else ""

    def fallback(key, as_of_words=""):
        due = {"verdict": "none", "reason": _LATE_FAIL_REASON[key], "as_of": as_of_words, "text": [LATE_SENTENCES[key]]}
        out = finish(" ".join(x for x in (LATE_SENTENCES[key], grand_line()) if x), {"due_dates": due, "customers": []}, [], False, is_fallback=True)
        if (f_summary.limited or key == "LF_LIMITED") and isinstance(out.structured, dict):
            out = copy.copy(out)
            out.text, out.structured = _apply_report_l1(out.text, out.structured)
        return _late_with_notes(out, [LATE_DUE_DATES_NOTE])

    state = _late_summary_state(f_summary, units)
    if over_days is None and _owe_fast_path(state):
        as_of_words = _owe_as_of_words(f_summary.parsed.subtitle)
        sentence_fast = LATE_SENTENCES["L_FAST"].format(as_of=as_of_words)
        struct = {"due_dates": {"verdict": "fast", "as_of": as_of_words, "text": [sentence_fast]}, "customers": [], "customers_listed": 0,
                  "customers_more": 0, "no_due_date": [], "no_due_date_count": 0, "no_due_date_more": 0, **over_zero}
        return _late_with_notes(finish(" ".join(x for x in (sentence_fast, grand_line()) if x), struct, [], False), [LATE_DUE_DATES_NOTE])
    try:
        f_open = rt._fetch(session, tool, rq.general_detail("OpenInvoices", rq.Period("today"), basis=None), False, {**(_ctx or {}), "company": company})
        as_of = bills_due.as_of_date(f_open.parsed.subtitle)
        as_of_words = _owe_as_of_words(f_open.parsed.subtitle)
        if as_of is None:
            return fallback("LF_DATE")
        summary_as_of = bills_due.as_of_date(f_summary.parsed.subtitle)
        if summary_as_of is None:
            return fallback("LF_DATE_S", as_of_words)
        if not _LATE_OPEN_COLUMNS <= {c.strip().lower() for c in f_open.parsed.columns}:
            return fallback("LF_READ", as_of_words)
        open_total = ((lp.open_invoices_total(f_open.parsed) or {}).get("values") or {}).get("Balance")
        if not f_open.limited and (summary_as_of != as_of or open_total is None or grand is None or _owe_number(open_total) is None
                                   or _owe_number(open_total) != _owe_number(grand)):
            return fallback("LF_MATCH", as_of_words)
        open_invoice_count = 0
        over_30_all = []
        late_by_customer: dict = {}
        no_due = []
        others: list = []
        for row in _late_open_rows(f_open.parsed):
            customer = row["name"].split(":", 1)[0].strip()
            if "".join(row["type"].split()).lower() != "invoice":
                others.append({**row, "customer": customer})
                continue
            open_invoice_count += 1
            if _due_before(row, as_of):
                row["days_late"] = (as_of - bills_due._iso(row["due_date"])).days
                late_by_customer.setdefault(customer, []).append(row)
                if over_days is not None and row["days_late"] > over_days:
                    over_30_all.append((row["days_late"], row, customer))
            elif bills_due._iso(row["due_date"]) is None:
                no_due.append({**row, "customer": customer})
        over_30_items_all = [
            {
                "customer": cust,
                "open_balance": r_["open_balance"],
                "days_past_due": dp,
                "values": {"num": r_["number"], "due date": r_["due_date"]},
            }
            for dp, r_, cust in sorted(over_30_all, key=lambda x: bills_due._sort_key(x[1]))
        ]
        unit_by_name = {u["label"]: u for u in units}
        summary_names = {(r.name or "").strip() for r in f_summary.parsed.rows
                         if (r.kind == "data" and ":" not in (r.name or "")) or (r.kind == "subtotal" and ":" not in (r.name or ""))}
        people = []
        for customer, rows_ in late_by_customer.items():
            rows_ = sorted(rows_, key=bills_due._sort_key)
            entry = {"name": customer}
            unit = unit_by_name.get(customer)
            missing_total = False
            if unit is not None:
                entry["customer_total"] = unit["total"]
            elif customer in summary_names:
                missing_total = True
            else:
                entry["total_note"] = LATE_SENTENCES["L_NOLINE"]
            over = [r_ for r_ in rows_ if r_["days_late"] > 60]
            people.append({"entry": entry, "rows": rows_, "over": over, "unit": unit, "missing_total": missing_total,
                           "oldest": bills_due._iso(rows_[0]["due_date"])})
        people.sort(key=lambda x: (x["oldest"], x["entry"]["name"].lower()))
        read = people if n is None or for_excel else people[:n]
        partial = not for_excel and n is not None and len(people) > n
        read_names = [x["entry"]["name"] for x in read]
        others = sorted((r_ for r_ in others if r_["customer"] in read_names and r_["open_balance"]), key=lambda r_: read_names.index(r_["customer"]))
        no_due = sorted(no_due, key=lambda r_: (r_["customer"].lower(), r_["number"]))
        over_people = [x for x in people if x["over"]] if (people and n is None) else []
        block = {
            "lists": {
                "customers": [] if roundup_only else read,
                "over_60": [] if roundup_only else over_people,
                "no_due": [] if roundup_only else no_due,
                "others": [] if roundup_only else others,
                "over_30": over_30_items_all if over_days is not None else [],
            },
            "more": {"customers": 0, "over_60": 0, "no_due": 0, "others": 0, "over_30": 0},
        }
        rows_all = [] if roundup_only else [
            {"label": x["entry"]["name"], "amount": x["unit"]["total"] or "", "values": dict(x["unit"].get("values") or {})}
            for x in read if x["unit"] is not None
        ]
        is_limited = bool(f_open.limited or f_summary.limited)
        if is_limited and not (over_30_items_all if roundup_only else people or no_due):
            return fallback("LF_LIMITED", as_of_words)

        def assemble(blk, sheet=for_excel):
            shown = blk["lists"]["customers"]
            over_listed = blk["lists"]["over_60"]
            no_due_shown = blk["lists"]["no_due"]
            over_30_shown = blk["lists"]["over_30"]
            over_30_more = blk["more"]["over_30"]
            if roundup_only:
                struct = {
                    "due_dates": {"verdict": "read", "as_of": as_of_words, "text": []},
                    "over_30_invoices": over_30_shown,
                    "open_invoice_count": open_invoice_count,
                    "over_30_more": over_30_more,
                }
                if not over_30_items_all:
                    empty_30_msg = "No invoice is more than %d days overdue." % over_days
                    struct["over_30_empty_note"] = empty_30_msg
                    r_lines = [empty_30_msg]
                else:
                    r_lines = [
                        "%s." % "; ".join("%s - %s (%d days overdue)" % (inv["customer"], display.dollar(display.money_value(inv["open_balance"])), inv["days_past_due"]) for inv in over_30_shown),
                    ]
                    if over_30_more:
                        r_lines.append(_cut_more_sentence("The first of these invoices is listed", "The first {k} of these invoices are listed",
                                                          len(over_30_shown), over_30_more, "Open Invoices"))
                out_fin = finish(" ".join(r_lines), struct, rows_all, partial)
                if is_limited and isinstance(out_fin.structured, dict):
                    out_fin = copy.copy(out_fin)
                    out_fin.text, out_fin.structured = _apply_report_l1(out_fin.text, out_fin.structured)
                return _late_with_notes(out_fin, [LATE_DUE_DATES_NOTE])
            customers = [
                {**x["entry"], "late_invoices": [_late_line(r_) for r_ in x["rows"]],
                 "late_invoice_count": len(x["rows"]), "late_invoices_more": 0}
                for x in shown
            ]
            no_due_items = [{"customer": r_["customer"], **_late_line({**r_, "due_date": ""})} for r_ in no_due_shown]
            struct = {
                "customers": customers,
                "customers_listed": len(people),
                "customers_more": max(0, len(people) - len(shown)),
                "no_due_date": no_due_items,
                "no_due_date_count": len(no_due),
                "no_due_date_more": max(0, len(no_due) - len(no_due_shown)),
            }
            if sheet:
                struct["late_sheet"] = {"as_of": as_of_words, "late": [r_ for x in read for r_ in x["rows"]], "others": others}
            sentences = [LATE_SENTENCES["L_LEAD"].format(as_of=as_of_words)]
            if people:
                sentences.append(_late_plural("L_SOME", len(people)))
                if struct["customers_more"]:
                    sentences.append(_late_more("L_MORE", struct["customers_more"], k=len(shown)))
                if n is None and (over_people or not is_limited):
                    struct["over_60_customers"] = [
                        {**x["entry"], "over_60_invoices": [_late_line(r_) for r_ in x["over"]],
                         "over_60_invoice_count": len(x["over"]), "over_60_invoices_more": 0}
                        for x in over_listed
                    ]
                    struct["over_60_count"] = len(over_people)
                    struct["over_60_more"] = len(over_people) - len(over_listed)
                    sentences.append(LATE_SENTENCES["L_60_0"] if not over_people else _late_plural("L_60", len(over_people)))
                    if struct["over_60_more"]:
                        sentences.append(_late_more("L_60_MORE", struct["over_60_more"], k=len(over_listed)))
            else:
                sentences.append(LATE_SENTENCES["LF_LIMITED" if is_limited else "L_NONE_B" if no_due else "L_NONE"])
                struct.update({} if is_limited else over_zero)
            if no_due:
                sentences.append(_late_plural("L_NODUE", len(no_due)))
                if struct["no_due_date_more"]:
                    sentences.append(_late_more("L_NODUE_MORE", struct["no_due_date_more"], k=len(no_due_shown)))
            if others:
                names_shown = {x["entry"]["name"] for x in shown}
                others_shown = [r_ for r_ in blk["lists"]["others"] if r_["customer"] in names_shown]
                struct["late_open_items"] = [{"customer": r_["customer"], **_late_line(r_)} for r_ in others_shown]
                struct["late_open_items_more"] = len(others) - len(others_shown)
                if others_shown:
                    struct["late_open_items_line"] = "Open items not in the late invoices: %s." % "; ".join(
                        _open_item_words(r_["customer"], r_["type"], r_["number"], r_["date"], r_["open_balance"]) for r_ in others_shown)
                sentences.append(_late_plural("L_ITEMS" if others_shown else "L_ITEMS_NONE", len(others)))
                if others_shown and struct["late_open_items_more"]:
                    sentences.append(_cut_more_sentence("The first of these items is listed", "The first {k} of these items are listed", len(others_shown),
                                                        struct["late_open_items_more"], "Open Invoices"))
            if over_days is not None:
                struct["over_30_invoices"] = over_30_shown
                struct["open_invoice_count"] = open_invoice_count
                struct["over_30_more"] = over_30_more
                if not over_30_items_all and not is_limited:
                    empty_30_msg = "No invoice is more than %d days overdue." % over_days
                    struct["over_30_empty_note"] = empty_30_msg
                    sentences.append(empty_30_msg)
            lines = list(sentences) + ([struct["late_open_items_line"]] if struct.get("late_open_items_line") else [])
            if over_days is not None and over_30_items_all:
                lines.append("Overdue > %d days: %s." % (
                    over_days,
                    "; ".join("%s - %s (%d days overdue)" % (inv["customer"], display.dollar(display.money_value(inv["open_balance"])), inv["days_past_due"]) for inv in over_30_shown),
                ))
                if over_30_more:
                    lines.append(_cut_more_sentence("The first of these invoices is listed", "The first {k} of these invoices are listed",
                                                    len(over_30_shown), over_30_more, "Open Invoices"))
            if is_limited:
                sentences.append(tool_sentence("L1"))
            struct["due_dates"] = {"verdict": "read", "as_of": as_of_words, "text": sentences}
            if grand_line():
                lines.append(grand_line())
            if any(x["missing_total"] for x in shown):
                lines.append(sentence_for("N7"))
            out_fin = finish(" ".join(lines), struct, rows_all, partial)
            if people and not sheet and not partial:
                out_fin.excel_twin = assemble(block, True)
            if is_limited and isinstance(out_fin.structured, dict):
                out_fin = copy.copy(out_fin)
                out_fin.text, out_fin.structured = _apply_report_l1(out_fin.text, out_fin.structured)
            return _late_with_notes(out_fin, [LATE_DUE_DATES_NOTE] + ([ORDER_NOTE_LATE] if customers else []) + ([LATE_OPEN_ITEMS_NOTE] if others else []))

        return assemble(block)
    except QbError as e:
        if e.key in ("E26", "E27"):
            log.info("late_customers_list Open Invoices read ended the call key=%s", e.key)
            return rt._error(e)
        if e.key in ("E5", "E15"):
            return fallback("LF_REFUSED")
        if e.key == "E16":
            return fallback("LF_NOREPORT")
        log.error("late_customers_list Open Invoices read failed key=%s raw=%s", e.key, e.raw)
        return fallback("LF_READ")
    except Exception:
        log.exception("late_customers_list Open Invoices read failed")
        return fallback("LF_READ")


def _calculate_def() -> ToolDef:
    return ToolDef("calculate", calculate.DESCRIPTION, calculate.SCHEMA, _calculate_stub, read_only=True, report_shaped=False)


def _calculate_stub(session, **kw):
    raise NotImplementedError


def _check_def() -> ToolDef:
    return ToolDef("check_setup",
                   "Check, in plain words, whether this computer is ready: 64-bit program, QuickBooks open, company file approved, whether QuickBooks confirmed the read-only request, how reports open in Excel, log folder.",
                   _schema({
                       "prerequisites_only": {
                           "type": "boolean",
                           "description": "Set true to check only whether Ask the Books local prerequisites are ready on this computer without contacting QuickBooks.",
                       }
                   }), _check_stub, report_shaped=False)


def _save_stub(session, **kw):
    raise NotImplementedError


def _check_stub(session, **kw):
    raise NotImplementedError




def _part_structured(structured):
    if not isinstance(structured, dict) or ("limit_sentence" not in structured and "notes_for_claude" not in structured):
        return structured
    copy_ = dict(structured)
    copy_.pop("limit_sentence", None)
    if isinstance(copy_.get("notes_for_claude"), list):
        drop = {sentence_for("LIMIT_NOTE"), LATE_DUE_DATES_NOTE}
        kept = [n for n in copy_["notes_for_claude"] if n not in drop]
        if kept:
            copy_["notes_for_claude"] = kept
        else:
            copy_.pop("notes_for_claude")
    return copy_


def _has_refusal(structured) -> bool:
    if not isinstance(structured, dict):
        return False
    return any(isinstance(p, dict) and p.get("refused") for p in (structured.get("parts") or []))


def _key(source: str, arguments: dict) -> str:
    return source + "|" + json.dumps(arguments or {}, sort_keys=True, default=str)


_REPORT_ROW_KEYS = {"label", "kind", "amount", "values", "source_row", "jobs", "beyond_row_cap"}


_SHEET_HIDDEN_KEYS = {"amount_field", "txn_id", "sales_tax_item", "customer_tax_code"}
TXN_LINE_KEYS = ("item", "description", "quantity", "cost_before_markup", "markup", "rate", "amount", "tax_code", "received_quantity")


def _column_title(key) -> str:
    if key == "sales_tax_total":
        return "Sales Tax"
    if key == "sales_tax_rate":
        return "Tax rate"
    if key == "tax_code":
        return "Tax"
    s = str(key or "").replace("_", " ").strip()
    return s[:1].upper() + s[1:] if s else ""


@rt._safe
def report_detail_pl_jobs(session, kind="profit_and_loss_detail", account=None, name=None, period=None, from_date=None,
                       to_date=None, as_of_date=None, basis="Accrual", max_rows=None, _ctx=None) -> ToolOutput:
    cap = rt._cap_for(max_rows, _ctx)
    if kind not in rt.DETAIL_KINDS:
        raise QbError("B5", raw="bad detail kind %r" % (kind,))
    report, pl = rt.DETAIL_KINDS[kind]
    if pl:
        p = rq.resolve_period(period, from_date, to_date, default="this_month_to_date")
        xml = rq.general_detail("ProfitAndLossDetail", p, basis, account=account, entity=name,
                                with_children=True)
    else:
        return rt.report_detail(session, kind=kind, account=account, name=name, period=period, from_date=from_date,
                                to_date=to_date, as_of_date=as_of_date, basis=basis, max_rows=max_rows, _ctx=_ctx)
    f = rt._fetch(session, "report_detail", xml, pl, _ctx)
    empty = rt._no_rows(f, report)
    if empty:
        return empty
    rows, partial = rt._generic_rows(f, cap)
    for r in rows:
        if isinstance(r, dict) and r.get("kind") in ("data", "subtotal"):
            amt = calculate.pl_detail_row_amount(r)
            if amt is not None:
                r["amount"] = amt
    total = rp.grand_total(f.parsed)
    is_money = (not f.parsed.columns) or (f.parsed.total_index < len(f.parsed.columns) and f.parsed.columns[f.parsed.total_index] in f.parsed.money_titles)
    body = "%d lines shown%s." % (len(rows), (". Total: %s" % (display.dollar(display.money_value(total)) if is_money else total)) if total else "")
    struct = {"kind": kind}
    return rt._finish(session, f, report, p, body, struct, rows, total, partial, cap, ctx=_ctx, lines_in_report=rt._lines_sent(f))


_EXCEL_COL_A_BY_REPORT = {
    "Job Profitability": "Customer:Job",
    "Profit and Loss": "Account",
    "Balance Sheet": "Account",
    "A/R Aging Summary": "Customer",
    "A/P Aging Summary": "Vendor",
    "Sales by Customer Summary": "Customer",
    "Sales by Item Summary": "Item",
    "Expenses by Vendor Summary": "Vendor",
    "Expenses by Account Summary": "Account",
}


PENDING_TITLE = "Pending sales: not yet posted in QuickBooks and not counted in what customers owe"
PENDING_CUE = "pending sales in a table at the end"


def _pending_rows(pending: dict) -> list:
    out = [{"label": "", "kind": "text", "values": []}, {"label": PENDING_TITLE, "kind": "subtotal", "values": []},
           {"label": "Name", "kind": "subtotal", "values": ["Type", "Number", "Date", "Amount"]}]
    out += [{"label": r["name"], "kind": "data", "values": [r["type"], r["number"], r["date"], r["amount"]]} for r in pending["rows"]]
    if pending["total"]:
        out.append({"label": "Total pending sales", "kind": "total", "values": ["", "", "", pending["total"]]})
    return out


def _with_job_rows(r) -> list:
    if not isinstance(r, dict) or not isinstance(r.get("jobs"), list) or not r["jobs"]:
        return [r]
    cols = list(r.get("values") or {})
    at = next((c for c in cols if c.strip().upper() == "TOTAL"), cols[-1] if cols else "")
    lines = [(_rename_job_label(j["label"], j["full_name"]), j) for j in r["jobs"]] + [(o["label"], o) for o in [r.get("not_on_a_job")] if o]
    return [{"label": r["label"], "kind": "text", "values": dict.fromkeys(cols, ""), **({"beyond_row_cap": True} if r.get("beyond_row_cap") else {})},
            *({"label": lab, "kind": "data", "amount": j["total"], "values": {**dict(zip([c for c in cols if c != at], j.get("aging_columns") or [])), at: j["total"]} if cols else {}} for lab, j in lines),
            {**r, "label": "Total %s" % r["label"], "kind": "subtotal"}]


def _excel_label_title(s: dict) -> str:
    rep = str(s.get("report") or "").strip()
    if rep in _EXCEL_COL_A_BY_REPORT:
        return _EXCEL_COL_A_BY_REPORT[rep]
    by = str(s.get("by") or "").strip().lower()
    if by in ("customer", "item", "vendor", "account") and "detail" not in rep.lower():
        return by.capitalize()
    return ""


def adapt_for_excel(s: dict) -> dict:
    s = {**s, "report_scope": LATE_SHEET_SCOPE} if s.get("report_scope") == "late customers" else s
    out = {k: s.get(k) for k in ("company", "report", "period_label", "report_dates", "search_label", "limited", "partial", "retrieved_at", "total", "headline", "lines_of")}
    scope = str(s.get("report_scope") or "").strip()
    basis_raw = str(s.get("basis") or "").strip()
    basis_text = ("%s basis" % basis_raw) if (basis_raw and not basis_raw.lower().endswith("basis")) else basis_raw
    pending = s.get("pending_sales")
    if scope or basis_text or pending:
        base_period = xe._period_text(s, "")
        parts = [p for p in ((base_period, scope, basis_text) if s.get("not_sold") else (scope, base_period, basis_text)) if p] + ([PENDING_CUE] if pending else [])
        date_text = xe.report_date_text(s)
        if date_text and not date_text.startswith("retrieved "):
            out["as_of"] = date_text
        out["search_label"] = " - ".join(parts)
        out["period_label"] = ""
        out["report_dates"] = ""
    rows_in = s.get("rows") or []
    if s.get("report") == lt._LIST_TITLES["accounts"] and isinstance(rows_in, list):
        rows_in = [{**r, "type": ACCOUNT_TYPE_NAMES.get(r["type"], r["type"])} if isinstance(r, dict) and isinstance(r.get("type"), str) else r
                   for r in rows_in]
    if s.get("report") == "Bills to pay" and isinstance(rows_in, list):
        rows_in = [dict(kv for k, v in r.items() for kv in ((("number", v.get("Num", "")), ("bill_date", v.get("Date", ""))) if k == "values" else ((k, v),)))
                   if isinstance(r, dict) and isinstance(r.get("values"), dict) and "number" not in r and "bill_date" not in r else r for r in rows_in]
    if isinstance(rows_in, list) and any(isinstance(r, dict) and (isinstance(r.get("invoiced_amounts"), list) or (isinstance(r.get("invoiced_amount"), str) and "; " in r["invoiced_amount"])) for r in rows_in):
        def _fmt_multi_inv(vals):
            return "; ".join(display.dollar(display.money_value(str(x).strip())) for x in vals if str(x).strip())

        rows_in = [
            {("invoiced_amount" if k == "invoiced_amounts" else k): (
                _fmt_multi_inv(v) if k == "invoiced_amounts" and isinstance(v, list)
                else _fmt_multi_inv(v.split("; ")) if k == "invoiced_amount" and isinstance(v, str) and "; " in v
                else v
            ) for k, v in r.items()}
            if isinstance(r, dict) and (isinstance(r.get("invoiced_amounts"), list) or (isinstance(r.get("invoiced_amount"), str) and "; " in r["invoiced_amount"])) else r
            for r in rows_in
        ]
    rows_in = [x for r in rows_in for x in _with_job_rows(r)]
    cols: list = []
    rows: list = []
    if rows_in and all(isinstance(r, dict) and set(r) >= {"a", "b"} for r in rows_in):
        cols = ["", str(s.get("period_a", "A")), str(s.get("period_b", "B"))]
        rows = [{"label": r.get("label", ""), "kind": "data", "values": [r.get("a") or "", r.get("b") or ""]} for r in rows_in]
        out["money_columns"] = {1, 2}
    elif rows_in and all(isinstance(r, dict) and ("values" in r or "amount" in r) for r in rows_in) and not any(
            isinstance(v, (str, int, float)) and not isinstance(v, bool) for r in rows_in for k, v in r.items() if k not in _REPORT_ROW_KEYS):
        for r in rows_in:
            v = r.get("values")
            if isinstance(v, dict):
                for c in v:
                    if c not in cols:
                        cols.append(c)
        use_values = bool(cols)
        if not use_values:
            cols = ["Amount"]
        for r in rows_in:
            v = r.get("values")
            vals = [str((v or {}).get(c, "")) for c in cols] if use_values else [str(r.get("amount") or "")]
            rows.append({"label": str(r.get("label", "")), "kind": r.get("kind") or "data", "values": vals})
        if use_values:
            if s.get(display.COLUMNS_KEY) is not None:
                out["money_columns"] = list(s[display.COLUMNS_KEY])
            if s.get(display.PERCENT_COLUMNS_KEY):
                out["percent_columns"] = list(s[display.PERCENT_COLUMNS_KEY])
        else:
            out["money_columns"] = ["Amount"]
        cols = [_excel_label_title(s)] + cols
    elif rows_in:
        hidden = _SHEET_HIDDEN_KEYS | ({"sales_tax_rate"} if s.get("report") == "Charges by document" else set())
        keys: list = []
        for r in rows_in:
            for k, v in (r.items() if isinstance(r, dict) else []):
                if isinstance(v, (str, int, float)) and not isinstance(v, bool) and k not in keys and k not in hidden:
                    keys.append(k)
        label_key = s.get("sheet_label_key") if s.get("sheet_label_key") in keys else next((k for k in ("label", "name", "number", "ref_number") if k in keys), keys[0] if keys else None)
        value_keys = [k for k in keys if k != label_key]
        txn_lines: list = []
        one = rows_in[0] if len(rows_in) == 1 and s.get("report") != "Charges by document" and not s.get("lines_of") and isinstance(rows_in[0], dict) else None
        if one is not None and isinstance(one.get("lines"), list) and one["lines"] and all(
                isinstance(ln, dict) and set(ln) <= set(TXN_LINE_KEYS) for ln in one["lines"]):
            for n, ln in enumerate(one["lines"], 1):
                lab = "item" if ln.get("item") else "description"
                if n in (one.get("subtotal_lines") or []):
                    ln = {("subtotal_line" if k == "amount" else k): v for k, v in ln.items()}
                txn_lines.append((str(ln.get(lab) or ""), {k: v for k, v in ln.items() if k != lab and isinstance(v, (str, int, float)) and not isinstance(v, bool)}))
            value_keys += [k for k in (*TXN_LINE_KEYS, "subtotal_line") if k not in value_keys and any(k in vals for _lab, vals in txn_lines)]
        cols = [_column_title(label_key)] + [_column_title(k) for k in value_keys]
        unit_keys = frozenset({"rate", "cost_before_markup"})
        money_keys = (display.MONEY_KEYS | {"credit_left", "credit_remaining", "subtotal_line"}) - unit_keys
        out["money_columns"] = [_column_title(k) for k in value_keys if k in money_keys]
        unit_titles = [_column_title(k) for k in value_keys if k in unit_keys]
        if unit_titles:
            out["unit_money_columns"] = unit_titles
        if "sales_tax_rate" in value_keys:
            out["percent_columns"] = [_column_title("sales_tax_rate")]
        for r in rows_in:
            if isinstance(r, dict):
                rows.append({"label": str(r.get(label_key, "")), "kind": "data", "values": [str(r.get(k, "")) for k in value_keys]})
        for lab, vals in txn_lines:
            rows.append({"label": lab, "kind": "data", "values": [str(vals.get(k, "")) for k in value_keys]})
        if isinstance(s.get("foot_rows"), list):
            for fr in s["foot_rows"]:
                if isinstance(fr, dict):
                    rows.append({"label": str(fr.get("label", "")), "kind": str(fr.get("kind", "subtotal")), "values": [str(fr.get(k, "")) for k in value_keys]})
    if pending and not rows and not s.get("limited"):
        cols = [sentence_for("N4_ALL")]
    sn = s.get("sheet_note")
    pn = s.get("pending_note")
    if pn:
        rows.append({"label": str(pn), "kind": "text", "values": []})
    if sn and rows and cols:
        rows.append({"label": str(sn), "kind": "text", "values": []})
    if rows and cols:
        money, other = display.sets(s)
        rows += [{"label": display.sentence(line, money, other), "kind": "text", "values": []} for line in _open_items_said(s)]
    tr = s.get("total_row")
    if isinstance(tr, dict) and rows and cols and not any(r["kind"] == "total" and r["label"] == tr.get("label") for r in rows):
        tv = tr.get("values") or {}
        keys = cols[1:]
        if isinstance(tv, dict):
            vals = [str(tv.get(c, "")) for c in keys] if keys and any(c in tv for c in keys) else [str(v) for v in tv.values()]
        else:
            vals = [str(v) for v in tv]
        if any(v.strip() for v in vals):
            if s.get("total_counts_other_rows"):
                rows.append({"label": lt.TOTAL_COUNTS_OTHER_ROWS, "kind": "text", "values": []})
            rows.append({"label": str(tr.get("label", "Total")), "kind": "total", "values": vals})
    if isinstance(s.get("totals_lines"), list) and rows and cols:
        for tline in s["totals_lines"]:
            if str(tline).strip():
                rows.append({"label": str(tline), "kind": "text", "values": []})
    flags = [bool(isinstance(src, dict) and src.get("beyond_row_cap")) for src in rows_in]
    if rows_in and len(rows) >= len(flags) and any(flags):
        for i, f in enumerate(flags):
            if f:
                rows[i] = dict(rows[i], beyond_row_cap=True)
        if s.get("partial"):
            rows.insert(flags.index(True), {"label": SENTENCES["P4"], "kind": "text", "values": []})
    out["columns"] = cols
    out["rows"] = rows + (_pending_rows(pending) if pending else [])
    if s.get("late_sheet"):
        out["more_sheets"] = {LATE_INVOICES_SHEET: _late_invoice_sheet(s)}
    return out


EXCEL_CTX_TOOLS = frozenset({"who_owes_us", "who_do_we_owe", "profit_and_loss", "what_were_worth", "sales_by", "expenses_by",
                             "job_profitability", "report_detail", "late_customers_list"})


def _excel_source_args(source: str, src_args: dict) -> dict:
    args = dict(src_args)
    if source == "compare_periods":
        args["options"] = {**(args.get("options") or {}), "_ctx": {"for_excel": True}}
    elif source in EXCEL_CTX_TOOLS:
        args["_ctx"] = {"for_excel": True}
    elif source in ("find_transactions", "list_lookup", "look_up_customer", "bills_to_pay"):
        args["for_excel"] = True
    return args


ROW_SENTENCE_SOURCES = frozenset({"find_transactions", "list_lookup"})


NOT_SAID_WITH_A_SAVE = {
    "L2": "the standing line about the sign-in, said once in a conversation; it is about no figure of this report",
    **{k: "asks which name the person means; with rows the file holds every name (without rows _nothing_saved gives the question)" for k in SENTENCES if k.startswith("WHICH_")},
}
PENDING_CHAT_KEYS = ("N8", "N9", "N10", "N11", "N8_ALL", "N9_ALL", "N10_ALL", "N11_ALL")


def _said_with_a_save(source: str, report: dict, month_said: list) -> list:
    rx = _sentence_regexes()
    money, other = display.sets(report)
    said: list = []
    for line in [*_late_items_said(report), *_parts_refused(report), *(report.get("notices") or []), *_whole_total_said(report), *month_said]:
        if not isinstance(line, str) or any(rx[k].fullmatch(line) for k in NOT_SAID_WITH_A_SAVE):
            continue
        if report.get("figures_read_at") and line == tool_sentence("RU1", time=report["figures_read_at"]):
            continue
        if report.get("pending_note") and any(rx[k].fullmatch(line) for k in PENDING_CHAT_KEYS):
            continue
        if source in calculate.LIST_TOOLS and line == SENTENCES["L1"]:
            line = calculate.LIST_L1
        if rx["RN4"].fullmatch(line):
            line = RN4_SAVE
        line = display.sentence(line, money, other)
        if line not in said:
            said.append(line)
    if report.get("pending_note"):
        said.append(report["pending_note"])
    return said


def _is_vendor_spending(name: str, args: dict) -> bool:
    return name == "expenses_by" and (args.get("by") or "vendor") == "vendor"


def _is_week_invoices(name: str, args: dict) -> bool:
    return (name == "find_transactions" and args.get("kind") == "invoice" and args.get("status") == "all"
            and args.get("period") == "this_week_to_date" and args.get("for_excel", True)
            and not any(args.get(k) for k in ("customer", "vendor", "from_date", "to_date", "month")))


def _vendor_rows_largest_first(out: ToolOutput) -> ToolOutput:
    if getattr(out, "is_error", False) or not isinstance(out.structured, dict) or not isinstance(out.structured.get("rows"), list):
        return out
    rows = out.structured["rows"]
    data = [r for r in rows if isinstance(r, dict) and r.get("kind", "data") == "data"]
    rest = [r for r in rows if not (isinstance(r, dict) and r.get("kind", "data") == "data")]
    new = copy.copy(out)
    new.structured = {**out.structured, "rows": sorted(data, key=lambda r: amount_key(str(r.get("amount") or "")), reverse=True) + rest}
    return new


def _states_a_balance(s: dict) -> bool:
    return bool(_open_balance_line(s) or _vendor_balance_line(s) or s.get("nothing_listed") or s.get("other_open_items") or s.get("owe_open_credits") or s.get("late_open_items") or _whole_total_said(s))


def _nothing_saved(source: str, out: ToolOutput, month_said: list) -> ToolOutput:
    if not isinstance(out.structured, dict):
        words = [sentence_for("E24"), *month_said]
    else:
        text = out.text.replace(sentence_for("L2"), "")
        if source in calculate.LIST_TOOLS:
            text = text.replace(SENTENCES["L1"], calculate.LIST_L1)
        at = out.structured.get("figures_read_at")
        if at:
            text = text.replace(tool_sentence("RU1", time=at), RU1_SAVE.format(time=at))
        words = [" ".join(text.split()), *[m for m in month_said if m not in text], "Nothing was saved."]
    return ToolOutput(display.sentence(" ".join(w for w in words if w), *display.sets(out.structured or {})), None, True)


def _held_result_fits_excel(source: str, src_args: dict, report) -> bool:
    if report is None or report.get("partial") or report.get("scope_guard") or _bills_refused(report):
        return False
    if (source == "find_transactions" and src_args.get("kind") == "invoice" and (src_args.get("status") or "open") in ("unpaid", "open") and src_args.get("period") == "all"
            and not src_args.get("customer") and not src_args.get("from_date") and not src_args.get("to_date")):
        return False
    return source != "late_customers_list" or "late_sheet" in report


def _delivery(res: dict) -> tuple:
    outcome = res.get("outcome")
    fill = {"file_name": res.get("file_name"), "folder": res.get("folder")}
    if outcome == "opened":
        text = sentence_for("SV12")
    else:
        text = sentence_for("SV13_NO_TEMPLATE" if res.get("reason") == "no_template" else "SV13", **fill)
    opened = outcome == "opened"
    structured = {"saved": not opened, "opened_in_excel": opened, "outcome": outcome, "reason": res.get("reason"),
                  "path": None if opened else res.get("path"), "folder": res.get("folder"), "text": text}
    if not opened:
        structured["file_name"] = res.get("file_name")
    return text, structured




def _is_default_today(name: str, args: Optional[dict]) -> bool:
    a = args or {}
    if name in ("bills_to_pay", "late_customers_list"):
        return True
    if name in ("what_were_worth", "who_owes_us", "who_do_we_owe"):
        return not a.get("as_of_date") and (a.get("period") in (None, "", "today"))
    if name == "report_detail" and a.get("kind") in ("ar_aging_detail", "ap_aging_detail"):
        return not a.get("as_of_date") and (a.get("period") in (None, "", "today"))
    return False


class Registry:

    def __init__(self, session, clock: Callable[[], float] = time.monotonic):
        self.session = session
        self.clock = clock
        self._held: dict = {}
        self._held_out: dict = {}
        self._held_epoch = self._epoch()
        self.figures = calculate.FigureList(clock=self.clock, today=_today)
        self._figlock = threading.Lock()
        self._last_read_id = ""
        for owner, name, fn in ((session, "on_close", self._drop_held_on_close), (session, "on_idle", self._prune_on_idle)):
            cbs = getattr(owner, name, None)
            if isinstance(cbs, list):
                cbs.append(fn)
        self._held_day = _today()
        self._qb_date = None
        self._qb_date_failed = None
        self._lock = threading.Lock()
        defs = _tool_defs()
        _SOURCE_NAMES.clear()
        _SOURCE_NAMES.update(d.name for d in defs if d.report_shaped)
        defs += [_save_def(), _check_def(), _brief_def(), _calculate_def()]
        for d in defs:
            if d.name != "calculate":
                d.description = route_description(d.description)
        self.defs = {d.name: d for d in defs}
        for d in self.defs.values():
            if self._is_held(d):
                d.schema = {**d.schema, "properties": {**d.schema.get("properties", {}), "check_again": CHECK_AGAIN}}

    def _drop_held_on_close(self) -> None:
        if not self._lock.acquire(timeout=1.0):
            return
        try:
            dropped = bool(self._held_out or self._held)
            self._held_out.clear()
            self._held.clear()
            self._qb_date = None
            self._qb_date_failed = None
        finally:
            self._lock.release()
        if dropped:
            gc.collect()

    def _prune_on_idle(self) -> None:
        if not self._figlock.acquire(timeout=1.0):
            return
        try:
            before = len(self.figures.entries) + len(self.figures.other)
            self.figures._prune()
            dropped = len(self.figures.entries) + len(self.figures.other) < before
        finally:
            self._figlock.release()
        if dropped:
            gc.collect()

    def _is_held(self, d: ToolDef) -> bool:
        return d.read_only and d.name not in NOT_HELD

    def _epoch(self):
        return getattr(self.session, "hold_epoch", None)

    def _file_now(self):
        fn = getattr(self.session, "open_file_now", None)
        return fn() if fn else None

    def _drop_all(self) -> None:
        self._held_out.clear()
        self._held_epoch = None
        self._qb_date = None
        self._qb_date_failed = None
        self.figures.clear()

    def _sync_epoch(self) -> None:
        epoch = self._epoch()
        if epoch != self._held_epoch:
            self._held_out.clear()
            self._held.clear()
            self._qb_date = None
            self._qb_date_failed = None
            self._held_epoch = epoch
        day = _today()
        if day != self._held_day:
            self._held_out.clear()
            self._held.clear()
            self._qb_date = None
            self._qb_date_failed = None
            self._held_day = day

    def _forget_tool(self, name: str) -> None:
        prefix = name + "|"
        with self._lock:
            for table in (self._held_out, self._held):
                for k in [k for k in table if k.startswith(prefix)]:
                    del table[k]

    def _reuse(self, name: str, args: dict) -> Optional[ToolOutput]:
        with self._lock:
            self._sync_epoch()
            key = _key(name, args)
            hit = self._held_out.get(key)
            if hit is None:
                return None
            at, text, structured, hhmm, held_file = hit
            if self.clock() - at > HOLD_SECONDS:
                self._held_out.pop(key, None)
                return None
        fn = getattr(self.session, "current_file", None)
        try:
            now_file = fn() if fn else None
        except Exception:
            now_file = None
        with self._lock:
            if not now_file or not held_file or now_file != held_file or self._epoch() != self._held_epoch:
                self._drop_all()
                return None
            if self._held_out.get(key) is not hit:
                return None
            structured = copy.deepcopy(structured)
            if isinstance(structured, dict):
                structured["reused_from_hold"] = True
                structured["figures_read_at"] = hhmm
        said = tool_sentence("RU1", time=hhmm)
        if isinstance(structured, dict):
            structured["notices"] = [n for n in (structured.get("notices") or []) if n != said] + [said]
        out = ToolOutput(text + "\n" + said, structured)
        out.read_at = at
        return out

    def _keep(self, name: str, args: dict, out: ToolOutput, before) -> None:
        if out.is_error:
            return
        if _has_refusal(out.structured):
            return
        before_file, before_epoch, before_day = before
        if _today() != before_day:
            return
        with self._lock:
            now_file = self._file_now()
            if not now_file or (before_file is not None and before_file != now_file) or self._epoch() != before_epoch:
                if self._epoch() != self._held_epoch or (now_file and any(h[4] != now_file for h in self._held_out.values())):
                    self._drop_all()
                return
            self._sync_epoch()
            if any(h[4] != now_file for h in self._held_out.values()):
                self._held_out.clear()
            kept = copy.deepcopy(out.structured)
            if isinstance(kept, dict):
                kept["figures_read_stamp"] = _today().strftime("%Y-%m-%d") + " " + _hhmm()
            self._held_out[_key(name, args)] = (self.clock(), out.text, kept, _hhmm(), now_file)

    def _remember(self, source: str, arguments: dict, out: ToolOutput) -> None:
        if out.is_error or not out.structured or "rows" not in out.structured:
            return
        with self._lock:
            entry = (self.clock(), out.structured, datetime.now().strftime("%Y-%m-%d %H:%M"))
            self._held[_key(source, arguments)] = entry
            if source in ("who_owes_us", "who_do_we_owe") and "top" in arguments and not arguments.get("include_detail"):
                self._held[_key(source, {k: v for k, v in arguments.items() if k != "top"})] = entry

    def _recall(self, source: str, arguments: dict) -> Optional[dict]:
        with self._lock:
            self._sync_epoch()
            hit = self._held.get(_key(source, arguments))
            if hit and self.clock() - hit[0] <= HOLD_SECONDS:
                return {**hit[1], "retrieved_at": hit[2]}
            self._held.pop(_key(source, arguments), None)
        return None

    _PERIOD_KEYS = ("period", "from_date", "to_date", "as_of_date", "month",
                    "not_sold_in", "not_sold_in_from_date", "not_sold_in_to_date", "not_sold_in_month")

    @staticmethod
    def _optional_subschema(schema: dict, drop_keys: set | frozenset = frozenset()) -> dict:
        props = {k: v for k, v in ((schema or {}).get("properties") or {}).items() if k not in drop_keys}
        return {"type": "object", "properties": props, "additionalProperties": False}

    def validate_nested(self, name: str, args: Optional[dict]) -> None:
        a = args or {}
        if name == "compare_periods":
            for pk in ("period_a", "period_b"):
                val = a.get(pk)
                if isinstance(val, dict):
                    jsonschema.validate(instance={pk: val}, schema={"type": "object", "properties": {pk: _COMPARE_PERIOD_OBJ_SCHEMA}})
            opts = a.get("options")
            report = a.get("report")
            if isinstance(opts, dict) and report in self.defs:
                opt_schema = self._optional_subschema(self.defs[report].schema, drop_keys=set(self._PERIOD_KEYS) | {"check_again"})
                check_opts = {k: v for k, v in opts.items() if k != "_ctx"}
                jsonschema.validate(instance=check_opts, schema=opt_schema)
        elif name == "save_report_as_excel":
            source = a.get("source")
            raw_args = a.get("arguments")
            if source in _SOURCE_NAMES and isinstance(raw_args, dict):
                cleaned = self._public_args(source, raw_args)
                if source == "compare_periods":
                    cleaned = self.claude_arguments("compare_periods", cleaned)
                jsonschema.validate(instance=cleaned, schema=self._optional_subschema(self.defs[source].schema))
                if source == "compare_periods":
                    self.validate_nested("compare_periods", cleaned)

    def claude_arguments(self, name: str, arguments: Optional[dict]) -> dict:
        args = dict(arguments or {})
        if name != "compare_periods":
            return args
        for k in ("period_a", "period_b"):
            if isinstance(args.get(k), dict):
                args[k] = {x: v for x, v in args[k].items() if x in ("from_date", "to_date", "as_of_date")}
        opts = args.get("options")
        if isinstance(opts, dict):
            d = self.defs.get(args.get("report"))
            public = set(((d.schema or {}).get("properties") or {})) - set(self._PERIOD_KEYS) - {"check_again"} if d is not None else set()
            args["options"] = {k: v for k, v in opts.items() if k in public}
        return args

    def _qb_report_date(self, force: bool = False) -> Optional[tuple]:
        cached = None
        if not force:
            with self._lock:
                cached = self._qb_date
        if cached is not None:
            today = _today()
            epoch = self._epoch()
            now_file = self._file_now()
            c_day, c_epoch, c_file, qb_m, qb_y, qb_words = cached
            if c_day == today and c_epoch == epoch and (c_file is None or now_file in (None, c_file)):
                return (qb_m, qb_y, qb_words)
        parsed = None
        for probe in (rt.who_owes_us, rt.what_were_worth):
            out = probe(self.session, period="today", _ctx={"no_footer": True})
            if not getattr(out, "is_error", False) and isinstance(getattr(out, "structured", None), dict):
                parsed = _parse_qb_date(out.structured.get("report_dates"))
                if parsed is not None:
                    break
        if parsed is None:
            return None
        new_val = (_today(), self._epoch(), self._file_now(), *parsed)
        with self._lock:
            self._qb_date = new_val
            self._qb_date_failed = None
        return parsed

    def _qb_today_date(self) -> Optional[date]:
        info = self._qb_report_date(force=False)
        return calculate._parse_as_of(info[2]) if info is not None else None

    def _account_notice_date(self) -> Optional[str]:
        today = _today()
        epoch = self._epoch()
        now_file = self._file_now()
        if self._qb_date is not None:
            c_day, c_epoch, c_file, _m, _y, qb_words = self._qb_date
            if c_day == today and c_epoch == epoch and (c_file is None or now_file in (None, c_file)):
                return qb_words
        if self._qb_date_failed is not None:
            f_day, f_epoch, f_file = self._qb_date_failed
            if f_day == today and f_epoch == epoch and (f_file is None or now_file in (None, f_file)):
                return None
        info = self._qb_report_date(force=False)
        if info is not None:
            self._qb_date_failed = None
            return info[2]
        self._qb_date_failed = (today, epoch, now_file)
        return None

    def _resolve_month_pair(self, args: dict, month_key: str, period_key: str, from_key: str, to_key: str,
                            notices: list) -> Optional[ToolOutput]:
        if month_key not in args or args[month_key] is None:
            return None
        m_val = args.pop(month_key)
        if args.get(period_key) or args.get(from_key) or args.get(to_key):
            return ToolOutput(sentence_for("B4"), None, True)
        m_low = str(m_val).strip().lower()
        if m_low not in _MONTHS:
            return ToolOutput(sentence_for("B4"), None, True)
        qb_info = self._qb_report_date(force=bool(args.get("check_again")))
        month_title = m_low.capitalize()
        if qb_info is None:
            return ToolOutput(
                "Ask the Books could not read QuickBooks' own date, so it will not guess a year for %s. Which year should it read?"
                % month_title, None, True,
            )
        qb_m, qb_y, qb_words = qb_info
        m_num = _MONTHS.index(m_low) + 1
        year = qb_y if m_num <= qb_m else qb_y - 1
        last_day = calendar.monthrange(year, m_num)[1]
        args[from_key] = "%04d-%02d-01" % (year, m_num)
        args[to_key] = "%04d-%02d-%02d" % (year, m_num, last_day)
        notice = "%s is read as %s %d. That is the latest %s that has begun by QuickBooks' own date, %s." % (month_title, month_title, year, month_title, qb_words)
        if notice not in notices:
            notices.append(notice)
        return None

    def _resolve_last_12_months(self, args: dict, notices: list) -> Optional[ToolOutput]:
        if args.get("not_sold_in") != LAST_12_MONTHS:
            return None
        if args.get("not_sold_in_from_date") or args.get("not_sold_in_to_date"):
            return ToolOutput(sentence_for("B4"), None, True)
        qb_info = self._qb_report_date(force=bool(args.get("check_again")))
        if qb_info is None:
            return ToolOutput("Ask the Books could not read QuickBooks' own date, so it will not guess which 12 months to compare. Which dates should it read?", None, True)
        month, year, words = qb_info
        day = int(words.split()[1].rstrip(","))
        end, before, start = (date(y, month, min(day, calendar.monthrange(y, month)[1])) for y in (year, year - 1, year - 2))
        one = timedelta(days=1)
        del args["not_sold_in"]
        args.update(not_sold_in_from_date=(before + one).isoformat(), not_sold_in_to_date=end.isoformat())
        said = "The last 12 months are %s through %s, counted back from QuickBooks' own date" % (_date_words(before + one), words)
        if not (args.get("period") or args.get("from_date") or args.get("to_date")):
            args.update(from_date=(start + one).isoformat(), to_date=before.isoformat())
            said += "; the 12 months before are %s through %s" % (_date_words(start + one), _date_words(before))
        notices.append(said + ".")
        return None

    def run(self, name: str, arguments: Optional[dict]) -> ToolOutput:
        return self._run(name, arguments)

    def _run(self, name: str, arguments: Optional[dict]) -> ToolOutput:
        args = dict(arguments or {})
        month_notices: list = []
        if "month" in args:
            err = self._resolve_month_pair(args, "month", "period", "from_date", "to_date", month_notices)
            if err is not None:
                return err
        if name == "sales_by" and "not_sold_in_month" in args:
            err = self._resolve_month_pair(args, "not_sold_in_month", "not_sold_in", "not_sold_in_from_date", "not_sold_in_to_date", month_notices)
            if err is not None:
                return err
        if name == "sales_by":
            err = self._resolve_last_12_months(args, month_notices)
            if err is not None:
                return err
        out = self._run_tool(name, args)
        if month_notices and not getattr(out, "is_error", False):
            existing = set((out.structured or {}).get("notices") or []) if isinstance(out.structured, dict) else set()
            for n_msg in month_notices:
                if n_msg not in existing:
                    out = self._add_notice(out, n_msg)
        if (name == "list_lookup" and args.get("kind") in ("accounts", "classes", "terms", "employees")
                and not getattr(out, "is_error", False) and isinstance(out.structured, dict)
                and out.structured.get("partial") is True and not out.structured.get("top_cut")
                and "rows_more_in_chat" not in out.structured):
            out = copy.copy(out)
            out.structured = {**out.structured, "read_cut": True}
        if name == "find_transactions" and not getattr(out, "is_error", False) and not args.get("for_excel") and not args.get("summary_part"):
            side = next((k for k in ("customer", "vendor") if args.get(k)), "")
            whose = _extract_invoice_customer(out, args.get("status") or "open") if side else ""
            totals = calculate.list_totals(out.structured, whose)
            if totals:
                out = copy.copy(out)
                out.list_of = "%s: %s" % (side, whose) if whose else "" if side else "everyone"
                out.structured = {**out.structured, "worked_out_totals": totals}
        if name in ("who_owes_us", "sales_by") and args.get("include_jobs") and not (args.get("_ctx") or {}).get("for_excel"):
            out = self._jobs_chat_copy(out)
        self._note(name, out, args)
        return out

    def _note(self, name: str, out: ToolOutput, args: Optional[dict] = None) -> None:
        try:
            with self._figlock:
                comp = self._file_now()
                self.figures.observe_company(comp)
                read_at = getattr(out, "read_at", None)
                if name in calculate.SOURCES and not out.is_error and isinstance(out.structured, dict):
                    self.figures.record(name, out.structured, comp, default_today=_is_default_today(name, args), read_at=read_at, list_of=getattr(out, "list_of", None))
                    qb_as_of = getattr(out, "qb_today_as_of", None)
                    if qb_as_of is not None:
                        self.figures.note_books_day(qb_as_of, comp, read_at=read_at)
                    self._last_read_id = getattr(self.figures, "_last_read_id", "")
                elif name not in calculate.SOURCES and name not in NOT_HELD and not out.is_error and isinstance(out.structured, dict):
                    self.figures.record_other(name, out.structured, comp, read_at=read_at)
                    self._last_read_id = ""
                else:
                    self._last_read_id = ""
        except Exception:
            log.exception("could not record the figures of %s", name)

    def on_lines_stripped(self, stripped_doc_keys: list, kept_line_count: int) -> None:
        try:
            with self._figlock:
                self.figures.mark_lines_stripped(self._last_read_id, stripped_doc_keys, kept_line_count)
        except Exception:
            log.exception("could not mark stripped lines in FigureList")

    def _run_tool(self, name: str, arguments: Optional[dict]) -> ToolOutput:
        d = self.defs.get(name)
        if d is None:
            return ToolOutput(sentence_for("E13_OWN"), None, True)
        args = dict(arguments or {})
        if name == "compare_periods":
            try:
                self.validate_nested(name, args)
            except jsonschema.ValidationError as e:
                return ToolOutput(sentence_for(schema_sentence_key(e)), None, True)
        n = self._asked_top(name, args)
        out = self._run_tool_args(d, name, args)
        if _is_vendor_spending(name, args) and not (args.get("_ctx") or {}).get("for_excel"):
            out = self._vendor_chat_copy(out, rt._cap(args.get("max_rows")))
        if n is None or getattr(out, "is_error", False) or not isinstance(out.structured, dict):
            return out
        rows = out.structured.get("rows")
        if not isinstance(rows, list) or args.get("include_detail") or (args.get("_ctx") or {}).get("for_excel"):
            return out
        return self._cut_rows(out, n)

    @staticmethod
    def _asked_top(name: str, args: dict) -> Optional[int]:
        top = args.get("top")
        if name not in ("who_owes_us", "who_do_we_owe") or isinstance(top, bool) or not isinstance(top, (int, float)):
            return None
        args["top"] = int(top)
        return args["top"]

    @staticmethod
    def _cut_rows(out: ToolOutput, n: int) -> ToolOutput:
        rows = out.structured["rows"]
        data = [r for r in rows if not (isinstance(r, dict) and r.get("kind") in ("total", "subtotal"))]
        shown = min(n, len(data))
        new = copy.copy(out)
        s2 = dict(out.structured)
        s2["rows"] = list(data[:shown])
        s2["top_cut"] = True
        s2["rows_to_list"] = shown
        if not s2.get("partial"):
            s2["rows_more_in_chat"] = len(data) - shown
        s2["notes_for_claude"] = list(s2.get("notes_for_claude") or []) + [sentence_for("TOPN1")]
        new.structured = s2
        return new

    @staticmethod
    def _vendor_chat_copy(out: ToolOutput, cap: int) -> ToolOutput:
        if getattr(out, "is_error", False) or not isinstance(out.structured, dict) or not isinstance(out.structured.get("rows"), list):
            return out
        rows = out.structured["rows"]
        data = [r for r in rows if isinstance(r, dict) and r.get("kind", "data") == "data"]
        new = copy.copy(out)
        s2 = dict(out.structured)
        s2["max_rows"] = cap
        if len(data) > cap:
            s2["rows"] = data[:cap] + [r for r in rows if not (isinstance(r, dict) and r.get("kind", "data") == "data")]
            s2["partial"] = True
            cut = lr.FIRST_OF.format(cap, len(data))
            new.text = (out.text.rstrip() + " " + cut).strip()
            new.structured = s2
            put_limit_sentence(new, cut)
        else:
            new.structured = s2
        return new

    @staticmethod
    def _jobs_chat_copy(out: ToolOutput) -> ToolOutput:
        s = out.structured
        if getattr(out, "is_error", False) or not isinstance(s, dict) or not isinstance(s.get("rows"), list):
            return out
        if any(j.get("aging_columns") for r in s["rows"] for j in r.get("jobs") or []):
            s, out = {**s, "notes_for_claude": [*(s.get("notes_for_claude") or []), JOBS_AGES_NOTE]}, copy.copy(out)
            out.structured = s
        return out

    @staticmethod
    def _add_notice(out: ToolOutput, notice: str) -> ToolOutput:
        if getattr(out, "is_error", False):
            return out
        new = copy.copy(out)
        new.text = (out.text.rstrip() + " " + notice).strip()
        if isinstance(out.structured, dict):
            s2 = dict(out.structured)
            old = s2.get("notices")
            s2["notices"] = (list(old) if isinstance(old, list) else []) + [notice]
            new.structured = s2
        return new

    def _run_tool_args(self, d: ToolDef, name: str, args: dict) -> ToolOutput:
        if not self._is_held(d):
            return self._execute(d, name, args)
        check_again = bool(args.pop("check_again", False))
        if check_again:
            self._forget_tool(name)
        with self._lock:
            self._sync_epoch()
            before = (self._file_now(), self._epoch(), _today())
        if not check_again:
            reused = self._reuse(name, args)
            if reused is not None:
                return reused
        out = self._execute(d, name, args)
        self._keep(name, args, out, before)
        if getattr(out, "excel_twin", None) is not None:
            self._keep(name, _excel_source_args(name, args), out.excel_twin, before)
        return out

    def _execute(self, d: ToolDef, name: str, args: dict) -> ToolOutput:
        if name == "save_report_as_excel":
            return self._save(args)
        if name == "check_setup":
            return self._check(args)
        if name == "monday_brief":
            return self._brief()
        if name == "calculate":
            if self._company_unknown(args):
                held = self.figures.company
                seen = self.run("which_company_is_open", {})
                if seen.is_error:
                    return seen
                if self._company_unknown(args):
                    return ToolOutput(calculate.say("CALC_COMPANY_UNCHECKED"), {"refusal": True}, True)
                with self._figlock:
                    if held and self.figures.company != self._open_now():
                        self.figures.clear()
                        return ToolOutput(calculate.say("CALC_COMPANY_CHANGED", company=seen.structured["company"]), {"refusal": True}, True)
            books_day = None
            raw_inputs = args.get("inputs")
            needs_months = isinstance(raw_inputs, list) and any(
                isinstance(i, dict) and i.get("from") == "quickbooks_months" for i in raw_inputs
            )
            if needs_months:
                with self._figlock:
                    has_books_day = self.figures.books_day_for_months() is not None
                if not has_books_day:
                    books_day = self._qb_today_date()
            with self._figlock:
                open_now = self._open_now()
                out = calculate.run(self.figures, args, open_now, books_day=books_day)
            if open_now is None and not out.is_error and any(i["from"] == "quickbooks" for i in out.structured["inputs"]):
                return ToolOutput(calculate.say("CALC_COMPANY_UNCHECKED"), {"refusal": True}, True)
            return out
        return self._run_part(d, name, args)

    def _open_now(self):
        return self._file_now() or getattr(self.session, "company_name", None)

    def _company_unknown(self, args: dict) -> bool:
        inputs = args.get("inputs")
        with self._figlock:
            self.figures._prune()
            return self.figures.any_held() and self._open_now() is None and any(
                isinstance(i, dict) and i.get("from") == "quickbooks" for i in (inputs if isinstance(inputs, list) else []))

    def _run_part(self, d: ToolDef, name: str, args: dict, extra: Optional[dict] = None, remember: bool = True) -> ToolOutput:
        epoch_before = self._epoch()
        day_before = _today()
        vendors = _is_vendor_spending(name, args)
        if vendors and "_ctx" not in args and "_ctx" not in (extra or {}):
            extra = {**(extra or {}), "_ctx": {"for_excel": True}}
        if _is_week_invoices(name, args):
            extra = {**(extra or {}), "summary_part": True, **({} if "for_excel" in args else {"for_excel": True})}
        out = d.run(self.session, **args, **(extra or {}))
        if name == "list_lookup" and args.get("kind") == "accounts" and not getattr(out, "is_error", False) and bool((out.structured or {}).get("rows")):
            qb_date = self._account_notice_date()
            if qb_date:
                out = self._add_notice(out, "Balance in QuickBooks' account list, read on %s." % qb_date)
        if vendors:
            out = _vendor_rows_largest_first(out)
        if remember and d.report_shaped and self._epoch() == epoch_before and _today() == day_before:
            self._remember(name, args, out)
        return out

    def _public_args(self, source, arguments) -> dict:
        args = dict(arguments or {}) if isinstance(arguments, dict) else {}
        d = self.defs.get(source)
        if d is None:
            return {}
        public = (d.schema or {}).get("properties") or {}
        dropped = sorted(k for k in args if k not in public)
        if dropped:
            log.warning("save arguments for %s: keys not in its schema were not passed on: %s", source, dropped)
        return {k: v for k, v in args.items() if k in public}

    def _save(self, args: dict) -> ToolOutput:
        try:
            source = args.get("source")
            if source not in _SOURCE_NAMES:
                raise QbError("B5", raw="bad source %r" % (source,))
            src_args = self._public_args(source, args.get("arguments"))
            if source == "compare_periods":
                src_args = self.claude_arguments(source, src_args)
            try:
                self.validate_nested("save_report_as_excel", {"source": source, "arguments": src_args})
            except jsonschema.ValidationError as e:
                return ToolOutput(sentence_for(schema_sentence_key(e)), None, True)
            self._asked_top(source, src_args)
            src_args.pop("check_again", None)
            month_said: list = []
            if "month" in src_args:
                err = self._resolve_month_pair(src_args, "month", "period", "from_date", "to_date", month_said)
                if err is not None:
                    return err
            if source == "sales_by" and "not_sold_in_month" in src_args:
                err = self._resolve_month_pair(src_args, "not_sold_in_month", "not_sold_in", "not_sold_in_from_date", "not_sold_in_to_date", month_said)
                if err is not None:
                    return err
            if source == "sales_by":
                err = self._resolve_last_12_months(src_args, month_said)
                if err is not None:
                    return err
            report = self._recall(source, src_args)
            had_due_dates = source == "who_do_we_owe" and not src_args.get("include_detail")
            had_late_due_dates = source == "late_customers_list" and isinstance(report, dict) and "due_dates" in report
            if not _held_result_fits_excel(source, src_args, report) or not report.get("rows"):
                report = None
            held_at = report["retrieved_at"][-5:] if report else ""
            if report is None:
                read_args = _excel_source_args(source, src_args)
                out = self.run(source, read_args)
                if out.is_error:
                    return out
                if (out.structured or {}).get("scope_guard"):
                    return out
                if not ((out.structured or {}).get("rows") or (out.structured or {}).get("pending_sales")) or _bills_refused(out.structured):
                    return _nothing_saved(source, out, month_said)
                had_late_due_dates = had_late_due_dates or (source == "late_customers_list" and "due_dates" in out.structured)
                report = {**out.structured, "retrieved_at": out.structured.get("figures_read_stamp") or datetime.now().strftime("%Y-%m-%d %H:%M")}
            res = xe.deliver(adapt_for_excel(report), args.get("summary_lines"))
            text, structured = _delivery(res)
            structured = {**structured, "partial": bool(report.get("limited") or report.get("partial"))}
            if source in ROW_SENTENCE_SOURCES:
                n = sum(1 for r in report.get("rows") or [] if isinstance(r, dict) and r.get("kind", "data") == "data")
                if structured["partial"] or not n or report.get("lines_of"):
                    structured = {**structured, "rows_in_file": n}
                else:
                    if source == "find_transactions" and src_args.get("kind") == "deposit":
                        key = "DEP_SHEET_1" if n == 1 else "DEP_SHEET"
                    else:
                        key = "XR1_1" if n == 1 else "XR1"
                    structured = {**structured, "rows_in_file": n, "notices": [sentence_for(key, n=n)]}
            if had_due_dates:
                text = (text.rstrip() + " " + X_OWE).strip()
                structured = {**structured, "text": text, "notices": list(structured.get("notices") or []) + [X_OWE]}
            if had_late_due_dates:
                text = (text.rstrip() + " " + X_LATE).strip()
                structured = {**structured, "text": text, "notices": list(structured.get("notices") or []) + [X_LATE]}
            said = _said_with_a_save(source, report, month_said)
            held_at = held_at or report.get("figures_read_at") or ""
            if held_at and held_at != _hhmm() and _states_a_balance(report):
                said.append(RU1_SAVE.format(time=held_at))
            if said:
                structured = {**structured, "notices": list(structured.get("notices") or []) + said}
            return ToolOutput(text, structured)
        except xe.ExcelError as e:
            log.info("excel save refused: %s %s", e.key, e.raw)
            return ToolOutput(e.sentence, None, True)
        except QbError as e:
            log.error("excel save error key=%s raw=%s", e.key, e.raw)
            return ToolOutput(sentence_for(e.key), None, True)
        except Exception as e:
            log.exception("unexpected error in save_report_as_excel")
            return ToolOutput(sentence_for("E13_OWN"), None, True)

    @staticmethod
    def _normalize_part_l1(out: ToolOutput) -> ToolOutput:
        if not getattr(out, "is_error", False) and isinstance(out.structured, dict) and out.structured.get("limited"):
            new = copy.copy(out)
            new.text, new.structured = _apply_report_l1(out.text, out.structured)
            return new
        return out

    @staticmethod
    def _pl_total_income(s) -> Optional[str]:
        if not isinstance(s, dict):
            return None
        for r in s.get("rows") or []:
            if isinstance(r, dict) and str(r.get("label") or "").strip().lower() == "total income":
                amt = str(r.get("amount") or "").strip()
                if amt:
                    return amt
        return None

    def _brief(self) -> ToolOutput:
        parts: list = []
        texts: list = []

        def _is_stop(out: ToolOutput) -> bool:
            return bool(out.is_error and any(out.text == sentence_for(k) for k in PACK_STOP_KEYS))

        def _add_refused(title: str, tool: str, targs: dict, text: str) -> None:
            parts.append({"section": title, "tool": tool, "arguments": dict(targs), "refused": True, "text": text, "structured": None})
            texts.append("%s: %s" % (title, text))

        t_comp = BRIEF_PARTS[0][0]
        out1 = self.defs["which_company_is_open"].run(self.session)
        if _is_stop(out1):
            return out1
        if out1.is_error:
            _add_refused(t_comp, "which_company_is_open", {}, out1.text)
        else:
            parts.append({"section": t_comp, "tool": "which_company_is_open", "arguments": {}, "refused": False,
                          "text": out1.text, "structured": _part_structured(out1.structured)})
            texts.append("%s: %s" % (t_comp, out1.text))

        out2 = self.defs["what_were_worth"].run(self.session)
        if _is_stop(out2):
            return out2
        if out2.is_error:
            _add_refused("Cash in the bank", "what_were_worth", {}, out2.text)
        else:
            out2 = self._normalize_part_l1(out2)
            self._note("what_were_worth", out2, {})
            s2 = out2.structured
            parts.append({"section": "Cash in the bank", "tool": "what_were_worth", "arguments": {}, "refused": False,
                          "text": out2.text, "structured": _part_structured(s2)})
            texts.append("Cash in the bank: %s" % out2.text)
            cash_now = s2.get("cash_total") if isinstance(s2, dict) else None
            as_of_cash = bills_due.as_of_date(s2.get("report_dates")) if isinstance(s2, dict) else None
            if isinstance(s2, dict) and cash_now is not None and as_of_cash is not None:
                d_before = (as_of_cash - timedelta(days=7)).isoformat()
                args3 = {"as_of_date": d_before}
                out3 = self.defs["what_were_worth"].run(self.session, **args3)
                if _is_stop(out3):
                    return out3
                if out3.is_error:
                    _add_refused("Cash a week before", "what_were_worth", args3, out3.text)
                else:
                    out3 = self._normalize_part_l1(out3)
                    self._note("what_were_worth", out3, args3)
                    s3 = out3.structured
                    cash_before = s3.get("cash_total") if isinstance(s3, dict) else None
                    if cash_before is None:
                        p3_struct = _part_structured(s3)
                        if isinstance(p3_struct, dict):
                            p3_struct = {**p3_struct, "no_prior_baseline": True}
                        p3_text = (out3.text.rstrip() + " (no prior baseline)").strip()
                        parts.append({"section": "Cash a week before", "tool": "what_were_worth", "arguments": args3, "refused": False,
                                      "no_prior_baseline": True, "text": p3_text, "structured": p3_struct})
                        texts.append("Cash a week before: %s" % p3_text)
                    else:
                        date_before_words = _owe_as_of_words(s3.get("report_dates")) or d_before
                        parts.append({"section": "Cash a week before", "tool": "what_were_worth", "arguments": args3, "refused": False,
                                      "text": out3.text, "structured": _part_structured(s3)})
                        texts.append("Cash a week before: %s (was %s on %s, now %s.)" % (
                            out3.text, display.dollar(display.money_value(cash_before)), date_before_words, display.dollar(display.money_value(cash_now))))

        args4 = {"period": "this_month_to_date"}
        out4 = self.defs["profit_and_loss"].run(self.session, **args4)
        if _is_stop(out4):
            return out4
        if out4.is_error:
            _add_refused("This month so far", "profit_and_loss", args4, out4.text)
        else:
            out4 = self._normalize_part_l1(out4)
            self._note("profit_and_loss", out4, args4)
            s4 = out4.structured
            parts.append({"section": "This month so far", "tool": "profit_and_loss", "arguments": args4, "refused": False,
                          "text": out4.text, "structured": _part_structured(s4)})
            texts.append("This month so far: %s" % out4.text)
            p_range = calculate._parse_period_range(s4.get("report_dates") or s4.get("period_label")) if isinstance(s4, dict) else None
            if p_range is not None:
                _p_from, p_to = p_range
                prev_y, prev_m = (p_to.year - 1, 12) if p_to.month == 1 else (p_to.year, p_to.month - 1)
                prev_last = calendar.monthrange(prev_y, prev_m)[1]
                args5 = {"from_date": date(prev_y, prev_m, 1).isoformat(), "to_date": date(prev_y, prev_m, min(p_to.day, prev_last)).isoformat()}
                out5 = self.defs["profit_and_loss"].run(self.session, **args5)
                if _is_stop(out5):
                    return out5
                if out5.is_error:
                    _add_refused("Last month to the same day", "profit_and_loss", args5, out5.text)
                else:
                    out5 = self._normalize_part_l1(out5)
                    self._note("profit_and_loss", out5, args5)
                    s5 = out5.structured
                    prior_sales = self._pl_total_income(s5)
                    cur_sales = self._pl_total_income(s4)
                    if prior_sales is None:
                        p5_struct = _part_structured(s5)
                        if isinstance(p5_struct, dict):
                            p5_struct = {**p5_struct, "no_prior_baseline": True}
                        p5_text = (out5.text.rstrip() + " (no prior baseline)").strip()
                        parts.append({"section": "Last month to the same day", "tool": "profit_and_loss", "arguments": args5, "refused": False,
                                      "no_prior_baseline": True, "text": p5_text, "structured": p5_struct})
                        texts.append("Last month to the same day: %s" % p5_text)
                    else:
                        parts.append({"section": "Last month to the same day", "tool": "profit_and_loss", "arguments": args5, "refused": False,
                                      "text": out5.text, "structured": _part_structured(s5)})
                        cmp_line = ("%s, compared with %s for the same days last month." % (
                            display.dollar(display.money_value(cur_sales)), display.dollar(display.money_value(prior_sales)))) if cur_sales else out5.text
                        texts.append("Last month to the same day: %s (%s)" % (out5.text, cmp_line))

        out6 = self.defs["who_owes_us"].run(self.session)
        if _is_stop(out6):
            return out6
        if out6.is_error:
            _add_refused("Money owed to you", "who_owes_us", {}, out6.text)
        else:
            out6 = self._normalize_part_l1(out6)
            if isinstance(out6.structured, dict):
                s6_base = dict(out6.structured)
                f_ar = None
                ar_detail_err: Optional[str] = None
                try:
                    f_ar = rt._fetch(self.session, "monday_brief", rq.aging("ARAgingDetail", rq.Period("today")), False,
                                      {"company": s6_base.get("company")})
                except QbError as e:
                    if e.key in PACK_STOP_KEYS:
                        return rt._error(e)
                    log.info("monday_brief ARAgingDetail refused/failed key=%s", e.key)
                    ar_detail_err = rt._error(e).text
                except Exception:
                    log.exception("monday_brief ARAgingDetail failed")
                    ar_detail_err = sentence_for("E13")
                p6_text = out6.text
                if f_ar is not None and f_ar.limited:
                    p6_text, s6_base = _apply_report_l1(p6_text, s6_base)
                qb_ar_total = s6_base.get("total")
                qb_ar_dec = calculate._money(qb_ar_total) if qb_ar_total is not None else None
                ok = False
                sums: dict = {}
                credits: list = []
                credit_sum = Decimal("0.00")
                ar_inv_count = 0
                if f_ar is not None and qb_ar_dec is not None:
                    as_of_ar = bills_due.as_of_date(f_ar.parsed.subtitle)
                    ar_detail_lines = bills_due.detail_rows(f_ar.parsed)["rows"]
                    groups = {"0-30": [], "31-60": [], "61+": []}
                    group_rows = {"0-30": [], "31-60": [], "61+": []}
                    unreadable = as_of_ar is None
                    for ln in ar_detail_lines:
                        amt = calculate._money(ln["open_balance"])
                        if amt is None:
                            unreadable = True
                            continue
                        t_norm = "".join((ln.get("txn_type") or ln.get("type") or "").split()).lower()
                        if t_norm in ("creditmemo", "payment") or amt < 0:
                            credits.append(ln)
                            continue
                        if t_norm == "invoice":
                            ar_inv_count += 1
                        due = bills_due._iso(ln.get("due_date"))
                        days = (as_of_ar - due).days if (due and as_of_ar) else 0
                        gkey = "0-30" if days <= 30 else ("31-60" if days <= 60 else "61+")
                        groups[gkey].append(ln["open_balance"])
                        group_rows[gkey].append({
                            "name": ln["name"],
                            "type": ln.get("txn_type") or ln.get("type") or "Invoice",
                            "number": ln.get("number") or "",
                            "date": ln.get("date") or "",
                            "open_balance": ln["open_balance"],
                        })
                    sums = {k: (calculate.total_of(v) if v else "0.00") for k, v in groups.items()}
                    credit_sum = calculate._sum_decimals([calculate._money(c["open_balance"]) for c in credits]) if credits else Decimal("0.00")
                    ok = (not unreadable and None not in sums.values()
                          and calculate._sum_decimals([calculate._money(v) for v in sums.values()] + [credit_sum]) == qb_ar_dec)
                if ok:
                    s6_base["open_invoice_count"] = ar_inv_count
                    s6_base["aging_groups"] = [
                        {"label": "0-30 days", "what": "0-30", "amount": sums["0-30"], "rows": group_rows["0-30"]},
                        {"label": "31-60 days", "what": "31-60", "amount": sums["31-60"], "rows": group_rows["31-60"]},
                        {"label": "61+ days", "what": "61+", "amount": sums["61+"], "rows": group_rows["61+"]},
                    ]
                    inv_word = "1 open invoice" if ar_inv_count == 1 else ("%d open invoices" % ar_inv_count)
                    grp_text = "%s in all, with %s. 0-30 days: %s; 31-60 days: %s; 61+ days: %s." % (
                        display.dollar(display.money_value(qb_ar_total)), inv_word, display.dollar(sums["0-30"]), display.dollar(sums["31-60"]), display.dollar(sums["61+"]))
                    if credits:
                        aging_credits, credit_descs = [], []
                        for c in credits:
                            cust = c["name"].split(":", 1)[0].strip()
                            ctype = c.get("type") or ""
                            cnum = c.get("number") or ""
                            cdate = c.get("date") or ""
                            camt = c["open_balance"]
                            aging_credits.append({"customer": cust, "type": ctype, "number": cnum, "date": cdate, "amount": camt})
                            credit_descs.append(_open_item_words(cust, ctype, cnum, cdate, camt))
                        cred_total_str = calculate._fmt(credit_sum)
                        cred_line = "Credits and unapplied payments, not in these groups: %s (%s in all)." % ("; ".join(credit_descs), display.dollar(cred_total_str))
                        s6_base["aging_credits"] = aging_credits
                        s6_base["aging_credits_total"] = cred_total_str
                        s6_base["aging_credits_line"] = cred_line
                        grp_text = grp_text + " " + cred_line
                    p6_text = re.sub(r"\s*Aging columns \(QuickBooks' own total row\):.*?\.(?=\s|$)", "", p6_text).strip()
                    s6_base.pop("aging_columns", None)
                    p6_text = (grp_text + " " + p6_text).strip()
                else:
                    note6 = ar_detail_err if ar_detail_err is not None else NOT_ALL_INVOICES
                    s6_base["aging_groups_note"] = note6
                    notices6 = list(s6_base.get("notices") or [])
                    if note6 not in notices6:
                        notices6.append(note6)
                    s6_base["notices"] = notices6
                    fail_head = ("%s. %s" % (display.dollar(display.money_value(qb_ar_total)), note6)) if qb_ar_total is not None else note6
                    p6_text = (fail_head + " " + p6_text).strip()
                out6 = copy.copy(out6)
                out6.text = p6_text
                out6.structured = s6_base
                self._note("who_owes_us", out6, {})
                parts.append({"section": "Money owed to you", "tool": "who_owes_us", "arguments": {}, "refused": False,
                              "text": out6.text, "structured": _part_structured(out6.structured)})
            else:
                parts.append({"section": "Money owed to you", "tool": "who_owes_us", "arguments": {}, "refused": False,
                              "text": out6.text, "structured": None})
            texts.append("Money owed to you: %s" % out6.text)

        out7 = self.defs["late_customers_list"].run(self.session, over_days=30, _ctx={"roundup_only": True})
        if _is_stop(out7):
            return out7
        if out7.is_error:
            _add_refused("Overdue > 30 days", "late_customers_list", {}, out7.text)
        else:
            out7 = self._normalize_part_l1(out7)
            self._note("late_customers_list", out7, {})
            parts.append({"section": "Overdue > 30 days", "tool": "late_customers_list", "arguments": {}, "refused": False,
                          "text": out7.text, "structured": _part_structured(out7.structured)})
            texts.append("Overdue > 30 days: %s" % out7.text)

        out8 = self.defs["who_do_we_owe"].run(self.session, _ctx={"summary_only": True})
        if _is_stop(out8):
            return out8
        if out8.is_error:
            _add_refused("Money you owe", "who_do_we_owe", {}, out8.text)
        else:
            out8 = self._normalize_part_l1(out8)
            self._note("who_do_we_owe", out8, {})
            parts.append({"section": "Money you owe", "tool": "who_do_we_owe", "arguments": {}, "refused": False,
                          "text": out8.text, "structured": _part_structured(out8.structured)})
            texts.append("Money you owe: %s" % out8.text)

        notes_for_claude = [ROUNDUP_NOTE] + ([OWE_SUMMARY_NOTE] if any(p["tool"] == "who_do_we_owe" and not p["refused"] for p in parts) else [])
        return ToolOutput(" | ".join(texts), {"parts": parts, "partial": any(p["refused"] for p in parts), "notes_for_claude": notes_for_claude})

    def _check(self, args: Optional[dict] = None) -> ToolOutput:
        if bool((args or {}).get("prerequisites_only")):
            is_64 = sc.default_is_64bit()
            text = sentence_for("PREP_READY") if is_64 else sc.S["bits_bad"]
            return ToolOutput(text, {"ready": bool(is_64), "prerequisites_only": True, "local_only": True, "text": text})

        def probe():
            name = tools._company(self.session, "check_setup", fresh=True)
            return {"company": name, "look_only": bool(self.session.look_only)}

        try:
            rep = sc.run_checks(probe, qb_session.qbw_process_running, log_dir=qb_session.log_dir())
            return ToolOutput(rep.text(), {**rep.structured(), "text": rep.text(), "notes_for_claude": [sentence_for("SETUP_NOTE")]})
        except Exception:
            log.exception("unexpected error in check_setup")
            return ToolOutput(sentence_for("E13_OWN"), None, True)
