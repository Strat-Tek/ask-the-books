from __future__ import annotations

import functools
import logging
import re
from dataclasses import dataclass
from typing import Optional

from . import display, qb_parse, report_parse as rp, report_requests as rq
from .lookup_requests import EXCEL_CAP as FOR_EXCEL_ROWS, FIRST_OF
from .qb_errors import QbError, deliver_required_sentences, exc_token, put_limit_sentence, sentence_for, which_customer_key
from .tools import _company as _shared_company

log = logging.getLogger("qbd")

NO_LABEL = "QuickBooks did not state the period in its reply"
MAX_ROWS_DEFAULT = MAX_ROWS_HARD = FOR_EXCEL_ROWS


LARGEST_OF = "QuickBooks sent every line of this report. These are the {:,} largest of {:,} {}, largest first{}. An Excel file holds the whole report: ask me to save it."
LARGEST_ONE = "QuickBooks sent every line of this report. This is the largest of {:,} {}{}. An Excel file holds the whole report: ask me to save it."


def sentence(key: str, **kw) -> str:
    return sentence_for(key, **kw)


@dataclass
class ToolOutput:
    text: str
    structured: Optional[dict]
    is_error: bool = False

    def __post_init__(self):
        if not self.is_error:
            deliver_required_sentences(self.text, self.structured)


def _error(e: QbError) -> ToolOutput:
    log.error("tool error key=%s raw=%s", e.key, e.raw)
    return ToolOutput(sentence(e.key), None, True)


def _safe(fn):
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except QbError as e:
            return _error(e)
        except Exception as e:
            log.exception("unexpected error in %s", fn.__name__)
            return _error(QbError("E13_OWN", raw=exc_token(e)))

    return wrapper



_L2_SHOWN: set = set()


def _first_report_in_session(session) -> bool:
    try:
        if getattr(session, "_qbd_l2_shown", False):
            return False
        session._qbd_l2_shown = True
        return True
    except Exception:
        if id(session) in _L2_SHOWN:
            return False
        _L2_SHOWN.add(id(session))
        return True


def _cap(max_rows) -> int:
    try:
        n = int(MAX_ROWS_DEFAULT if max_rows is None else max_rows)
    except (TypeError, ValueError):
        raise QbError("B7", raw="bad max_rows %r" % (max_rows,))
    if not 1 <= n <= MAX_ROWS_HARD:
        raise QbError("B7", raw="max_rows out of range %r" % n)
    return n


def _cap_for(max_rows, ctx) -> int:
    if ctx and ctx.get("for_excel"):
        return FOR_EXCEL_ROWS
    return _cap(max_rows)


def _top(top) -> int:
    try:
        n = int(top)
    except (TypeError, ValueError):
        raise QbError("B7", raw="bad top %r" % (top,))
    if n < 1:
        raise QbError("B7", raw="top out of range %r" % n)
    return n


def _company(session, tool: str, ctx) -> str:
    if ctx and ctx.get("company"):
        return ctx["company"]
    return _shared_company(session, tool)


@dataclass
class Fetched:
    company: str
    parsed: rp.ParsedReport
    limited: bool
    request_name: str


def _fetch(session, tool: str, xml: str, pl_family: bool, ctx=None) -> Fetched:
    company = _company(session, tool, ctx)
    reply = qb_parse.parse_reply(session.request(xml, tool))
    cls = rp.classify(reply)
    if cls == "refused":
        log.info("report refused status=%s", reply.status_code)
        raise QbError("E15" if pl_family else "E5", raw="refused %s" % qb_parse.status_only(reply))
    if cls == "error":
        _raise_status(reply, tool)
    parsed = rp.parse(reply) if reply.element.find("ReportRet") is not None else rp.ParsedReport("", "", "", [])
    has_rows = any(r.kind != "text" for r in parsed.rows)
    cls = rp.classify(reply, has_rows)
    return Fetched(company, parsed, cls == "limited", reply.request_name)


NAME_FROM_PERSON_TOOLS = ("report_detail", "job_profitability")


def _raise_status(reply, tool: str = ""):
    from .qb_errors import classify_status

    key = "E31" if str(reply.status_code).strip() == "3120" and tool in NAME_FROM_PERSON_TOOLS else classify_status(reply.status_code)
    raise QbError(key or "E13",
                  raw=qb_parse.status_only(reply))


def _label(f: Fetched, period: rq.Period) -> str:
    base = f.parsed.subtitle.strip() or "%s (macro %s)" % (NO_LABEL, period.word or "explicit dates")
    if period.word in rq.FISCAL_WORDS:
        base += " (QuickBooks' %s)" % ("last fiscal quarter" if period.word == "last_quarter" else
                                       "fiscal quarter" if "quarter" in period.word else "fiscal year")
    return base


class _ReportRow(dict):
    __slots__ = ("full_name", "section_path")


def _row_struct(r: rp.Row, cols: list, idx: int) -> dict:
    row = _ReportRow({"label": r.label, "kind": r.kind, "amount": rp.money_text(r.values[idx]) if idx < len(r.values) else "",
                      "values": {rp.column_name(cols, i): v for i, v in enumerate(r.values)}})
    row.full_name = r.row_key or ""
    return row


def _total_row(f: Fetched) -> Optional[dict]:
    for r in reversed(f.parsed.rows):
        if r.kind == "total" and any(v.strip() for v in r.values):
            return {"label": r.label, "values": rp.values_by_column(f.parsed.columns, r.values)}
    return None


def _finish(session, f: Fetched, report: str, period: rq.Period, body: str, struct: dict, rows: list,
            total: Optional[str], partial: bool, n: int, extra_note: str = "", ctx=None,
            headline_label: str = "Total", lines_in_report: Optional[int] = None, of: Optional[int] = None, largest_of: tuple = ()) -> ToolOutput:
    label = _label(f, period)
    head = "%s - %s - %s" % (f.company, report, label)
    if f.parsed.basis:
        head += " - %s basis" % f.parsed.basis
    parts = ["%s (QuickBooks' own report). %s" % (head, body)]
    if extra_note:
        parts.append(extra_note)
    if f.limited:
        parts.append(sentence("L1"))
    carried = sum(1 for r in rows if isinstance(r, dict) and r.get("beyond_row_cap"))
    cut = ""
    if partial:
        if largest_of:
            cut = LARGEST_ONE.format(*largest_of) if n == 1 else LARGEST_OF.format(n, *largest_of)
        else:
            cut = FIRST_OF.format(n, lines_in_report if of is None else of) if lines_in_report is None or not carried else sentence("P2_LINES", n=n, total=lines_in_report)
        parts.append(cut)
    if not (ctx and ctx.get("no_footer")) and _first_report_in_session(session):
        parts.append(sentence("L2"))
    structured = {
        "company": f.company, "report": report, "period_label": label, "basis": f.parsed.basis,
        "report_dates": f.parsed.subtitle.strip() or None,
        "rows": rows, "total": total, "limited": f.limited, "partial": partial,
        "look_only": bool(session.look_only), "source_request": f.request_name,
        "max_rows": n, "total_row": _total_row(f),
        "totals_carried_past_cap": carried,
        "lines_in_report": lines_in_report,
        **({"lines_without_totals": sum(r.kind == "data" for r in f.parsed.rows)} if partial and of is None and lines_in_report is not None else {}),
        "headline": {"label": headline_label, "value": total} if total is not None else None,
        display.COLUMNS_KEY: sorted(f.parsed.money_titles),
        **({display.PERCENT_COLUMNS_KEY: sorted({rp.column_name(f.parsed.columns, i) for i in range(len(f.parsed.columns)) if i < len(f.parsed.col_types) and f.parsed.col_types[i] == "PERCENTTYPE"})}
           if any(ct == "PERCENTTYPE" for ct in f.parsed.col_types) else {}),
        **({"column_period": f.parsed.column_period} if f.parsed.column_period and f.parsed.subtitle.strip() else {}),
    }
    structured.update(struct)
    out = ToolOutput(" ".join(p.strip() for p in parts), structured)
    put_limit_sentence(out, cut)
    return out


def _no_rows(f: Fetched, report: str) -> Optional[ToolOutput]:
    has_cols = bool(f.parsed.columns)
    if not any(r.kind != "text" and (not has_cols or any(v.strip() for v in r.values)) for r in f.parsed.rows):
        return ToolOutput(sentence("N5", report=report), None, False)
    return None


KEY_TOTAL_LABELS = frozenset(s.lower() for s in (
    "Total Income", "Total COGS", "Gross Profit", "Total Expense", "Net Ordinary Income", "Net Other Income", "Net Income",
    "Total Other Income", "Total Other Expense", "Total Assets", "Total Liabilities", "Total Equity",
    "Total Liabilities & Equity", "Total Current Assets", "Total Current Liabilities"))


def _is_key_total(r: rp.Row) -> bool:
    return r.kind == "total" or (r.kind == "subtotal" and r.label.strip().lower() in KEY_TOTAL_LABELS)


def _lines_sent(f: Fetched, rows=None) -> int:
    return sum(1 for r in (f.parsed.rows if rows is None else rows) if r.kind != "text")


_HEADING_CLOSERS = {"cost of goods sold": "total cogs", "ordinary income/expense": "net ordinary income", "other income/expense": "net other income"}


def _closes_heading(heading: str, label: str) -> bool:
    h, lab = heading.strip().lower(), label.strip().lower()
    return lab == "total " + h or _HEADING_CLOSERS.get(h) == lab


def _section_paths(rows) -> list:
    stack, out = [], []
    for r in rows:
        if r.kind == "text":
            stack.append(r.label)
            out.append(None)
            continue
        out.append(tuple(stack))
        if r.kind in ("subtotal", "total") and stack and _closes_heading(stack[-1], r.label):
            stack.pop()
    return out


def _generic_rows(f: Fetched, cap: int, rows=None):
    p = f.parsed
    idx = p.total_index if p.columns else 0
    every = p.rows if rows is None else rows
    paths = _section_paths(every)
    src = [(r, sp) for r, sp in zip(every, paths) if r.kind != "text"]
    out = []
    for r, sp in src[:cap]:
        s = _row_struct(r, p.columns, idx)
        s.section_path = sp
        out.append(s)
    dropped = False
    for r, sp in src[cap:]:
        if _is_key_total(r):
            s = _row_struct(r, p.columns, idx)
            s.section_path = sp
            s["beyond_row_cap"] = True
            out.append(s)
        else:
            dropped = True
    return out, dropped


def _own_name(r: rp.Row) -> str:
    path, _, short = (r.row_key or "").rpartition(":")
    return "%s:%s" % (path, r.label) if path and r.label in (short, short + " - Other") else r.label


def _largest_rows(f: Fetched, cap: int, rows=None) -> tuple:
    whole = _generic_rows(f, FOR_EXCEL_ROWS, rows)[0]
    ranked = _ranked(f, rows=rows)
    if len(ranked) <= cap:
        return whole, 0
    lines = [r for r in (f.parsed.rows if rows is None else rows) if r.kind != "text"]
    row_of = {id(r): s for r, s in zip(lines, whole)}
    totals = [row_of[id(r)] for r in lines if _is_key_total(r)]
    for s in totals:
        s["beyond_row_cap"] = True
    for r in ranked[:cap]:
        row_of[id(r)]["label"] = _own_name(r)
    return [row_of[id(r)] for r in ranked[:cap]] + totals, len(ranked)


def _figure_suffix(f: Fetched) -> str:
    cols = f.parsed.columns
    if len(cols) < 2 or f.parsed.total_index >= len(cols):
        return ""
    title = cols[f.parsed.total_index].strip()
    return "" if not title or title.upper() == "TOTAL" else " (%s)" % title


def _find(p: rp.ParsedReport, *labels):
    want = {l.lower() for l in labels}
    idx = p.total_index if p.columns else 0
    for r in p.rows:
        if r.kind in ("subtotal", "total") and r.label.strip().lower() in want and idx < len(r.values):
            return rp.money_text(r.values[idx])
    return None


def _key_lines(f: Fetched, labels) -> str:
    idx = f.parsed.total_index if f.parsed.columns else 0
    is_money = (not f.parsed.columns) or (idx < len(f.parsed.columns) and f.parsed.columns[idx] in f.parsed.money_titles)
    out = []
    for lab in labels:
        v = _find(f.parsed, lab)
        if v is not None:
            out.append("%s %s" % (lab, display.dollar(display.money_value(v)) if is_money else v))
    return "; ".join(out)




def _aging_tool(session, tool, report_name, owed_words, who, summary_type, period, as_of_date, top, include_jobs, ctx, max_rows=None):
    n = _top(top)
    cap = _cap_for(max_rows, ctx)
    p = rq.resolve_period(period, as_of_date=as_of_date, to_date=None, default="today", balance_style=True)
    f = _fetch(session, tool, rq.aging(summary_type, p), False, ctx)
    empty = _no_rows(f, report_name)
    if empty:
        return empty
    units = rp.customer_unit(f.parsed, include_jobs)
    total = rp.grand_total(f.parsed)
    shown = units[:n]
    oldest = rp.oldest_columns(f.parsed, 2)

    def _line(i, u):
        vals = u.get("values") or {}
        old = ", ".join("%s %s" % (c, display.dollar(display.money_value(vals[c])) if c in f.parsed.money_titles else vals[c]) for c in oldest if c in vals)
        return "%d. %s %s%s" % (i + 1, u["label"], display.dollar(display.money_value(u["total"])), (" (%s)" % old) if old else "")

    listing = "; ".join(_line(i, u) for i, u in enumerate(shown)) or "none"
    brackets = ""
    trow = [r for r in f.parsed.rows if r.kind == "total"]
    if trow:
        brackets = " Aging columns (QuickBooks' own total row): " + "; ".join(
            "%s %s" % (t or "col", display.dollar(display.money_value(v)) if t in f.parsed.money_titles else v) for t, v in zip(f.parsed.columns, trow[-1].values)) + "."
    if total is None:
        body = sentence("N7") + " Largest balances: %s." % listing
    else:
        body = "Total %s: %s. Largest balances: %s.%s" % (owed_words, display.dollar(display.money_value(total)), listing, brackets)
    rows = [dict(label=u["label"], amount=u["total"], **{k: v for k, v in u.items() if k in ("source_row", "jobs", "values")})
            for u in units[:cap]]
    top_key = [{who: u["label"], "total": u["total"], "values": u.get("values", {}),
                **({"jobs": u["jobs"]} if "jobs" in u else {})} for u in shown]
    return _finish(session, f, report_name, p, body, {"top": top_key, "aging_columns":
                   {t: v for t, v in zip(f.parsed.columns, trow[-1].values)} if trow else {}},
                   rows, total, len(units) > len(rows), len(rows), ctx=ctx, of=len(units),
                   headline_label="Total " + owed_words)


@_safe
def who_owes_us(session, as_of_date=None, period=None, top=5, include_jobs=False, max_rows=None, _ctx=None) -> ToolOutput:
    return _aging_tool(session, "who_owes_us", "A/R Aging Summary", "owed to you", "customer",
                       "ARAgingSummary", period, as_of_date, top, include_jobs, _ctx, max_rows)


@_safe
def who_do_we_owe(session, as_of_date=None, period=None, top=5, include_detail=False, max_rows=None, _ctx=None) -> ToolOutput:
    if include_detail:
        return report_detail(session, "ap_aging_detail", period=period, as_of_date=as_of_date, max_rows=max_rows, _ctx=_ctx)
    return _aging_tool(session, "who_do_we_owe", "A/P Aging Summary", "owed by you", "vendor",
                       "APAgingSummary", period, as_of_date, top, False, _ctx, max_rows)


def late_customers(rep: rp.ParsedReport) -> list:
    out = []
    cur_title = next((t for t in rep.columns if t and t.strip().lower() == "current"), None)
    for u in rp.customer_unit(rep, False):
        vals = u.get("values") or {}
        late = [{"column": t, "amount": vals[t]} for i, t in enumerate(rep.columns)
                if t and i != rep.total_index and t.strip().lower() != "current" and t in vals
                and rp.amount_key(vals[t]) > 0]
        if late:
            out.append({"name": u["label"], "customer_total": u["total"], "overdue_total": None, "late_columns": late,
                        "current": vals.get(cur_title) if cur_title else None,
                        "oldest_late_column": late[-1]["column"], "invoices": [],
                        "column_amounts": dict(vals)})
    pos = {t: i for i, t in enumerate(rep.columns)}
    out.sort(key=lambda p: (pos.get(p["oldest_late_column"], -1), rp.amount_key(p["late_columns"][-1]["amount"]), rp.amount_key(p["customer_total"] or "")),
             reverse=True)
    return out


_BUCKET_RANGE = re.compile(r"^\s*(\d+)\s*-\s*(\d+)\s*$")
_BUCKET_OVER = re.compile(r"^\s*>\s*(\d+)\s*$")


def over_60_count(rep: rp.ParsedReport, people: list) -> Optional[int]:
    cur = {t for t in rep.columns if t and t.strip().lower() == "current"}
    starts = {}
    for i, t in enumerate(rep.columns):
        if not t or i == rep.total_index or t in cur:
            continue
        m, o = _BUCKET_RANGE.match(t), _BUCKET_OVER.match(t)
        if m:
            lo, hi = int(m.group(1)), int(m.group(2))
            if lo <= 60 < hi:
                return None
            starts[t] = lo
        elif o:
            starts[t] = int(o.group(1)) + 1
    if not any(lo > 60 for lo in starts.values()):
        return None
    n = 0
    for p in people:
        cols = [c["column"] for c in p.get("late_columns") or []]
        if any(c not in starts for c in cols):
            return None
        n += any(starts[c] > 60 for c in cols)
    return n


def _count(top):
    if top is None:
        return None
    if isinstance(top, bool):
        raise QbError("B7", raw="bad top %r" % (top,))
    try:
        n = int(top)
    except (TypeError, ValueError):
        raise QbError("B7", raw="bad top %r" % (top,)) from None
    if n < 1 or (isinstance(top, float) and top != n):
        raise QbError("B7", raw="bad top %r" % (top,))
    return n


CHAT_MAX_CUSTOMERS = 10


@_safe
def late_customers_list(session, top=None, _ctx=None) -> ToolOutput:
    tool = "late_customers_list"
    n = _count(top)
    company = _company(session, tool, _ctx)
    p = rq.Period("today")
    f = _fetch(session, tool, rq.aging("ARAgingSummary", p), False, _ctx)
    people = late_customers(f.parsed)
    report = "A/R Aging Summary"
    grand = rp.grand_total(f.parsed)
    if not people:
        out = _finish(session, f, report, p, sentence("N12"), {
            "customers": [], "customers_listed": 0, "customers_more": 0,
            **({} if n is not None else {"over_60_count": 0, "over_60_more": 0})}, [], None, False, 0, ctx=_ctx)
        return out
    read = people if n is None else people[:n]
    shown = read if (_ctx and _ctx.get("for_excel")) else read[:CHAT_MAX_CUSTOMERS]
    partial = n is not None and len(people) > n
    lines = ["%d %s %s%s." % (len(people), "customer" if len(people) == 1 else "customers",
                              "owes money that is past due" if len(people) == 1 else "owe money that is past due",
                              " (the first %d are shown)" % len(shown) if len(people) > len(shown) else "")]
    missing_total = False
    for i, c in enumerate(shown, 1):
        past = ", ".join("%s %s" % (x["column"], display.dollar(display.money_value(x["amount"])) if x["column"] in f.parsed.money_titles else x["amount"]) for x in c["late_columns"])
        if c["customer_total"] is None:
            missing_total = True
            lines.append("%d. %s: QuickBooks gave no total line for this customer." % (i, c["name"]))
        else:
            lines.append("%d. %s: past due in %s; QuickBooks' total %s." % (i, c["name"], past, display.dollar(display.money_value(c["customer_total"]))))
    if len(people) > len(shown):
        left = len(people) - len(shown)
        lines.append("and %d more %s not shown." % (left, "customer is" if left == 1 else "customers are"))
    if grand is not None:
        lines.append("Total owed by all customers, including amounts not yet due (QuickBooks' own A/R Aging Summary total, for your own reading): %s." % display.dollar(display.money_value(grand)))
    if missing_total:
        lines.append(sentence("N7"))
    rows = [{"label": c["name"], "amount": c["customer_total"] or "", "values": dict(c.get("column_amounts") or {})} for c in read]
    over_60 = {}
    if n is None:
        n60 = over_60_count(f.parsed, people)
        over_60 = {"over_60_count": n60, "over_60_more": None if n60 is None else n60 - over_60_count(f.parsed, shown)}
    keys = ("name", "customer_total", "late_columns", "current", "oldest_late_column")
    struct = {"customers": [{k: c[k] for k in keys} for c in shown], "customers_listed": len(people),
              "customers_more": max(0, len(people) - len(shown)), **over_60}
    return _finish(session, f, report, p, " ".join(lines), struct, rows, grand, partial, len(rows), ctx=_ctx, of=struct["customers_listed"],
                   headline_label="Total owed by all customers, including amounts not yet due")



PL_KEYS = ("Total Income", "Total COGS", "Gross Profit", "Total Expense", "Net Ordinary Income", "Net Income")


@_safe
def profit_and_loss(session, period=None, from_date=None, to_date=None, basis="Accrual", view="standard",
                    max_rows=None, _ctx=None) -> ToolOutput:
    cap = _cap_for(max_rows, _ctx)
    p = rq.resolve_period(period, from_date, to_date, default="this_month_to_date")
    f = _fetch(session, "profit_and_loss", rq.profit_and_loss(p, basis, view), True, _ctx)
    empty = _no_rows(f, "Profit and Loss")
    if empty:
        return empty
    if view == "previous_year" and f.parsed.columns:
        f.parsed.figure_index = 0
    net = _find(f.parsed, "Net Income")
    rows, partial = _generic_rows(f, cap)
    key = _key_lines(f, PL_KEYS)
    body = ("Net income: %s. Key lines: %s." % (display.dollar(display.money_value(net)), key)) if net is not None else (sentence("N7") + " Key lines: %s." % (key or "none"))
    return _finish(session, f, "Profit and Loss", p, body, {"net_income": net, "view": view}, rows, net, partial, cap, ctx=_ctx, lines_in_report=_lines_sent(f),
                   headline_label="Net Income" + _figure_suffix(f))



BANK_PREFIXES = ("total checking/savings", "total bank")


def all_bank_total(p: rp.ParsedReport):
    idx = p.total_index if p.columns else 0
    found = [(rp.money_text(r.values[idx]), r.label) for r in p.rows if r.kind in ("subtotal", "total") and r.label.strip().lower() == "total checking/savings" and idx < len(r.values)]
    return found[-1] if found else (None, None)


def _bank_lines(p: rp.ParsedReport) -> list:
    out, on = [], False
    idx = p.total_index if p.columns else 0
    for r in p.rows:
        if r.kind == "text":
            on = r.label.strip().lower() in ("checking/savings", "bank accounts", "bank")
        elif on and r.kind == "data" and idx < len(r.values):
            out.append({"label": r.label, "amount": rp.money_text(r.values[idx])})
        elif r.kind != "data":
            on = False
    return out


@_safe
def what_were_worth(session, as_of_date=None, period=None, basis="Accrual", max_rows=None, _ctx=None) -> ToolOutput:
    cap = _cap_for(max_rows, _ctx)
    p = rq.resolve_period(period, as_of_date=as_of_date, default="today", balance_style=True)
    f = _fetch(session, "what_were_worth", rq.balance_sheet(p, basis), False, _ctx)
    empty = _no_rows(f, "Balance Sheet")
    if empty:
        return empty
    cash, _ = all_bank_total(f.parsed)
    groups = {lab: _find(f.parsed, lab) for lab in ("Total Assets", "Total Liabilities", "Total Equity", "Total Liabilities & Equity")}
    groups = {k: v for k, v in groups.items() if v is not None}
    rows, partial = _generic_rows(f, cap)
    key = "; ".join("%s %s" % (k, display.dollar(display.money_value(v))) for k, v in groups.items())
    struct = {"cash_total": cash, "groups": groups}
    if cash is None:
        banks = _bank_lines(f.parsed)
        struct["bank_lines"] = banks
        body = sentence("N7") + " Bank lines: %s. Key lines: %s." % (
            "; ".join("%s %s" % (b["label"], display.dollar(display.money_value(b["amount"]))) for b in banks) or "none", key or "none")
    else:
        body = "Total cash (QuickBooks' own bank total row): %s. Key lines: %s." % (display.dollar(display.money_value(cash)), key or "none")
    return _finish(session, f, "Balance Sheet", p, body, struct, rows, groups.get("Total Assets"), partial, cap, ctx=_ctx, lines_in_report=_lines_sent(f),
                   headline_label="Total Assets")




def _ranked(f: Fetched, n: int = FOR_EXCEL_ROWS, rows=None) -> list:
    idx = f.parsed.total_index if f.parsed.columns else 0
    data = [r for r in (f.parsed.rows if rows is None else rows) if r.kind == "data" and idx < len(r.values) and r.values[idx].strip()]
    return sorted(data, key=lambda r: rp.amount_key(r.values[idx]), reverse=True)[:n]


def _ranked_units(units: list, n: int = FOR_EXCEL_ROWS) -> list:
    have = [u for u in units if str(u.get("total") or "").strip()]
    return sorted(have, key=lambda u: rp.amount_key(u["total"]), reverse=True)[:n]


def _ranked_text(f: Fetched, n: int = FOR_EXCEL_ROWS) -> str:
    idx = f.parsed.total_index if f.parsed.columns else 0
    is_money = (not f.parsed.columns) or (idx < len(f.parsed.columns) and f.parsed.columns[idx] in f.parsed.money_titles)
    return "; ".join(
        "%d. %s %s" % (i + 1, r.label, display.dollar(display.money_value(rp.money_text(r.values[idx]))) if is_money else rp.money_text(r.values[idx]))
        for i, r in enumerate(_ranked(f, n))
    ) or "none"


def _rows_for_labels(f: Fetched, labels) -> list:
    idx = f.parsed.total_index if f.parsed.columns else 0
    by_label: dict = {}
    for r in f.parsed.rows:
        if r.kind == "data":
            by_label.setdefault(r.label, []).append(r)
    out = []
    for lab in labels:
        rows = [_row_struct(r, f.parsed.columns, idx) for r in by_label.get(lab, [])]
        out.append({"label": lab, "found": bool(rows), "rows": rows})
    return out


@_safe
def sales_by(session, by="customer", period=None, from_date=None, to_date=None, include_jobs=False,
             basis="Accrual", max_rows=None, want_labels=None, _ctx=None) -> ToolOutput:
    cap = _cap_for(max_rows, _ctx)
    p = rq.resolve_period(period, from_date, to_date, default="last_quarter")
    f = _fetch(session, "sales_by", rq.sales_by(by, p, basis), False, _ctx)
    report = "Sales by %s Summary" % ("Customer" if by == "customer" else "Item")
    empty = _no_rows(f, report)
    if empty:
        return empty
    if by == "item":
        amount_at = next((i for i, c in enumerate(f.parsed.columns) if c.strip().lower().endswith("amount")), None)
        if amount_at is not None:
            f.parsed.figure_index = amount_at
    total = rp.grand_total(f.parsed)
    if by == "customer":
        units = rp.customer_unit(f.parsed, include_jobs)
        rows = [dict(label=u["label"], amount=u["total"], **{k: v for k, v in u.items() if k in ("source_row", "jobs", "values")})
                for u in units[:cap]]
        partial = len(units) > cap
        top_units = _ranked_units(units, cap)
        listing = "; ".join("%d. %s %s" % (i + 1, u["label"], display.dollar(display.money_value(u["total"]))) for i, u in enumerate(top_units)) or "none"
        largest = [{"label": u["label"], "amount": u["total"]} for u in top_units]
    else:
        rows, ranked_of = _largest_rows(f, cap)
        partial = bool(ranked_of)
        listing = _ranked_text(f, cap)
        idx = f.parsed.total_index if f.parsed.columns else 0
        largest = [_row_struct(r, f.parsed.columns, idx) for r in _ranked(f, cap)]
    body = ("Total sales: %s. Largest: %s." % (display.dollar(display.money_value(total)), listing)) if total is not None else (sentence("N7") + " Largest: %s." % listing)
    struct = {"by": by, "largest": largest}
    if by == "item" and want_labels:
        struct["largest_in_this_period"] = _rows_for_labels(f, want_labels)
    return _finish(session, f, report, p, body, struct, rows, total, partial, cap, ctx=_ctx,
                   lines_in_report=_lines_sent(f) if by == "item" else None, of=len(units) if by == "customer" else None, largest_of=(ranked_of, "items by sales amount", "") if by == "item" else (),
                   headline_label="Total sales" + (_figure_suffix(f) if by == "item" else ""))




def _expense_section(rep: rp.ParsedReport) -> list:
    out, on = [], False
    for r in rep.rows:
        if not on:
            if r.kind == "text" and r.label.strip().lower() == "expense":
                on = True
            continue
        if r.kind != "text":
            out.append(r)
        if r.kind in ("subtotal", "total") and r.label.strip().lower() == "total expense":
            return out
    return out if on else []


@_safe
def expenses_by(session, by="vendor", period=None, from_date=None, to_date=None, basis="Accrual",
                max_rows=None, _ctx=None) -> ToolOutput:
    cap = _cap_for(max_rows, _ctx)
    p = rq.resolve_period(period, from_date, to_date, default="last_quarter")
    extra_struct = {}
    if by == "vendor":
        f = _fetch(session, "expenses_by", rq.expenses_by_vendor(p, basis), False, _ctx)
        report = "Expenses by Vendor Summary"
        empty = _no_rows(f, report)
        if empty:
            return empty
        total = rp.grand_total(f.parsed)
        rows, partial = _generic_rows(f, cap)
        rows = [r for r in rows if r.get("kind") != "total"]
        listing = None
        lines_rows = [r for r in f.parsed.rows if r.kind != "total"]
        note = ""
    elif by == "account":
        from decimal import ROUND_HALF_UP, Decimal
        from .calc_parse import _money

        def _find_label_val(parsed: rp.ParsedReport, *labels, section_only: bool = False):
            want = {lab.lower() for lab in labels}
            col_idx = parsed.total_index if parsed.columns else 0
            matches = [
                (r, r.label.strip(), rp.money_text(r.values[col_idx]))
                for r in parsed.rows
                if r.kind in ("subtotal", "total") and r.label.strip().lower() in want and col_idx < len(r.values)
            ]
            if not matches:
                return None, None
            section = [m for m in matches if m[0].row_key is None]
            if section:
                return section[-1][1], section[-1][2]
            return (None, None) if section_only else (matches[-1][1], matches[-1][2])

        f = _fetch(session, "expenses_by", rq.profit_and_loss(p, basis, "standard"), True, _ctx)
        report = "Expenses by Account"
        sect = _expense_section(f.parsed)
        if not sect:
            return ToolOutput(sentence("N5", report=report), None, False)
        exp_label, total = _find_label_val(f.parsed, "Total Expense")
        cogs_label, cogs = _find_label_val(f.parsed, "Total COGS", section_only=True)
        oe_label, other_exp = _find_label_val(f.parsed, "Total Other Expense", section_only=True)
        rows, ranked_of = _largest_rows(f, cap, sect)
        partial = bool(ranked_of)
        idx = f.parsed.total_index
        data = [r for r in sect if r.kind == "data" and idx < len(r.values)]
        data = sorted(data, key=lambda r: rp.amount_key(r.values[idx]), reverse=True)
        listing = "; ".join("%d. %s %s" % (i + 1, r.label, display.dollar(display.money_value(rp.money_text(r.values[idx])))) for i, r in enumerate(data[:cap])) or "none"
        lines_rows = sect
        note = "Taken from the Profit and Loss report."
        parts = []
        exp_dec = _money(total)
        if exp_label and exp_dec is not None:
            parts.append((exp_label, total, exp_dec))
            for lbl, raw in ((cogs_label, cogs), (oe_label, other_exp)):
                dec = _money(raw)
                if lbl and dec is not None and dec != 0:
                    parts.append((lbl, raw, dec))
        if len(parts) >= 2:
            combined_dec = sum((d for _, _, d in parts), Decimal(0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            combined_s = format(combined_dec, "f")
            disp_parts = [(lbl, display.dollar(display.money_value(raw))) for lbl, raw, _ in parts]
            d_comb = display.dollar(display.money_value(combined_s))
            combined_label = " + ".join(lbl for lbl, _, _ in parts)
            summary_line = "; ".join("%s %s" % (lbl, d_val) for lbl, d_val in disp_parts) + "; %s %s." % (combined_label, d_comb)
            extra_struct = {
                "totals_table": display._md_table(
                    ["", "Amount"],
                    [[lbl, d_val] for lbl, d_val in disp_parts] + [["**%s**" % combined_label, "**%s**" % d_comb]],
                ),
                "totals_lines": [summary_line],
            }
            note = "%s %s" % (note, summary_line)
    else:
        raise QbError("B5", raw="bad expenses_by %r" % (by,))
    if listing is None:
        body = ("Total expenses: %s." % display.dollar(display.money_value(total))) if total is not None else sentence("N7")
    else:
        body = ("Total expenses: %s. Largest: %s." % (display.dollar(display.money_value(total)), listing)) if total is not None else (sentence("N7") + " Largest: %s." % listing)
    return _finish(session, f, report, p, body, {"by": by, **extra_struct, **({"total_row": None} if by == "account" and ranked_of else {}), **({"lines_without_totals": sum(r.kind == "data" for r in lines_rows)} if partial else {})}, rows, total, partial, cap, extra_note=note, ctx=_ctx,
                   lines_in_report=_lines_sent(f, lines_rows), largest_of=(ranked_of, "expense accounts by amount", "") if by == "account" else (),
                   headline_label="Total expenses")




@_safe
def job_profitability(session, period=None, from_date=None, to_date=None, customer=None, max_rows=None,
                      _ctx=None) -> ToolOutput:
    cap = _cap_for(max_rows, _ctx)
    p = rq.resolve_period(period, from_date, to_date, default="this_year_to_date")
    f = _fetch(session, "job_profitability", rq.job_profitability(p, customer), False, _ctx)
    empty = _no_rows(f, "Job Profitability")
    if empty:
        return empty
    rows, of = _largest_rows(f, cap)
    idx = f.parsed.total_index if f.parsed.columns else 0
    total = rp.grand_total(f.parsed)
    trow = _total_row(f)
    cols = f.parsed.columns
    data = [r for r in f.parsed.rows if r.kind == "data" and idx < len(r.values) and r.values[idx].strip()]
    data = sorted(data, key=lambda r: rp.amount_key(r.values[idx]), reverse=True)
    ranked = "; ".join("%d. %s %s" % (i + 1, r.name, display.dollar(display.money_value(rp.money_text(r.values[idx])))) for i, r in enumerate(data)) or "none"
    if total is not None and trow:
        cells = ", ".join("%s %s" % (k, display.dollar(display.money_value(v)) if k in f.parsed.money_titles else v) for k, v in trow["values"].items())
        ranking = "Jobs ranked by what they earned minus what they cost, largest first: %s." % ranked
        body = "%s Total: %s." % (ranking, cells)
    else:
        ranking = "Largest: %s." % ranked
        body = sentence("N7") + " " + ranking
    return _finish(session, f, "Job Profitability", p, body, {"ranking": ranking}, rows, total, bool(of), cap, ctx=_ctx, lines_in_report=_lines_sent(f), largest_of=(of, "jobs by profit", " (a customer's work outside any job counts as one)"),
                   headline_label=(cols[idx] if idx < len(cols) and cols[idx] else "Total"))



DETAIL_KINDS = {
    "profit_and_loss_detail": ("Profit and Loss Detail", True),
    "ar_aging_detail": ("A/R Aging Detail", False),
    "ap_aging_detail": ("A/P Aging Detail", False),
}


def _which_party(word: str, names: list, typed: str) -> str:
    key = which_customer_key("WHICH_CUSTOMER", names) if word == "customer" else "WHICH_VENDOR"
    return "%s %s" % (sentence(key, n=len(names), words=typed), "; ".join(names))


def _answer_only(session, company: str, report: str, said: str) -> ToolOutput:
    return ToolOutput("%s - %s" % (company, said),
                      {"company": company, "report": report, "period_label": None, "rows": [], "limited": False, "partial": False,
                       "look_only": bool(session.look_only), "source_request": None, "scope_guard": True, "notices": [said]})


@_safe
def report_detail(session, kind="profit_and_loss_detail", account=None, name=None, period=None, from_date=None,
                  to_date=None, as_of_date=None, basis="Accrual", max_rows=None, _ctx=None) -> ToolOutput:
    cap = _cap_for(max_rows, _ctx)
    if kind not in DETAIL_KINDS:
        raise QbError("B5", raw="bad detail kind %r" % (kind,))
    report, pl = DETAIL_KINDS[kind]
    vendor = None
    if pl:
        p = rq.resolve_period(period, from_date, to_date, default="this_month_to_date")
        xml = rq.general_detail("ProfitAndLossDetail", p, basis, account=account, entity=name)
    elif kind == "ar_aging_detail":
        company = _company(session, "report_detail", _ctx)
        full = None
        if (name or "").strip():
            from . import lookup_tools as lt

            full, problem, names = lt._resolve_party(session, "report_detail", "invoice", name.strip())
            if problem == "N1":
                out = _answer_only(session, company, report, sentence("N1"))
                out.structured["notes_for_claude"] = [sentence("N1_STOP")]
                return out
            if problem == "AMBIGUOUS":
                return _answer_only(session, company, report, _which_party("customer", names, name.strip()))
        p = rq.resolve_period(period, as_of_date=as_of_date, default="today", balance_style=True)
        xml = rq.aging("ARAgingDetail", p, entity=full)
    else:
        p = rq.resolve_period(period, as_of_date=as_of_date, default="today", balance_style=True)
        if (name or "").strip():
            company = _company(session, "report_detail", _ctx)
            from . import lookup_tools as lt

            full, problem, names = lt._resolve_party(session, "report_detail", "bill", name.strip())
            if problem == "N2":
                return _answer_only(session, company, report, sentence("N2"))
            if problem == "AMBIGUOUS":
                return _answer_only(session, company, report, _which_party("vendor", names, name.strip()))
            vendor = full
            xml = rq.aging("APAgingDetail", p, entity=full)
        else:
            xml = rq.aging("APAgingDetail", p)
    f = _fetch(session, "report_detail", xml, pl, _ctx)
    empty = _no_rows(f, report)
    if empty:
        return empty
    rows, partial = _generic_rows(f, cap)
    total = rp.grand_total(f.parsed)
    is_money = (not f.parsed.columns) or (f.parsed.total_index < len(f.parsed.columns) and f.parsed.columns[f.parsed.total_index] in f.parsed.money_titles)
    body = "%d lines shown%s." % (len(rows), (". Total: %s" % (display.dollar(display.money_value(total)) if is_money else total)) if total else "")
    struct = {"kind": kind}
    if vendor:
        struct["vendor"] = vendor
        body = "Vendor %s. %s" % (vendor, body)
    return _finish(session, f, report, p, body, struct, rows, total, partial, cap, ctx=_ctx, lines_in_report=_lines_sent(f))



COMPARABLE = {
    "profit_and_loss": profit_and_loss,
    "what_were_worth": what_were_worth,
    "who_owes_us": who_owes_us,
    "who_do_we_owe": who_do_we_owe,
    "sales_by": sales_by,
    "expenses_by": expenses_by,
}


def _period_args(spec, report: str) -> dict:
    if isinstance(spec, dict):
        d = dict(spec)
        if report in ("what_were_worth", "who_owes_us", "who_do_we_owe") and d.get("to_date") and not d.get("as_of_date"):
            d["as_of_date"] = d.pop("to_date")
            d.pop("from_date", None)
        return d
    if isinstance(spec, str) and spec:
        return {"period": spec}
    raise QbError("E17", raw="missing period for compare")


def _pair_key(r) -> tuple:
    return (getattr(r, "full_name", "") or "", r["label"])


def _keyed(rows: list) -> dict:
    seen, out = {}, {}
    for r in rows:
        k = _pair_key(r)
        seen[k] = seen.get(k, 0) + 1
        out[(k, seen[k])] = r.get("amount", "")
    return out


def _row_path(r, with_sections: bool) -> tuple:
    fn = getattr(r, "full_name", "") or ""
    parts = tuple(fn.split(":")) if fn else ()
    if not with_sections:
        return parts
    return tuple(h for h in (getattr(r, "section_path", None) or ()) if h not in parts) + parts


def _place(ids_a: list, ids_b: list) -> list:
    in_a = set(ids_a)
    after, head, prev = {}, [], None
    for x in ids_b:
        if x in in_a:
            prev = x
        elif prev is None:
            head.append(x)
        else:
            after.setdefault(prev, []).append(x)
    out = list(head)
    for x in ids_a:
        out.append(x)
        out.extend(after.get(x, ()))
    return out


def _blocks(ids: list, path: dict, d: int) -> list:
    out, occ = [], {}
    for k in ids:
        p = path[k]
        if len(p) > d:
            g = p[:d + 1]
            if out and out[-1][0][0] == "g" and out[-1][0][1] == g:
                out[-1][1].append(k)
                continue
            occ[g] = occ.get(g, 0) + 1
            out.append((("g", g, occ[g]), [k]))
        else:
            out.append((("r", k), [k]))
    return out


def _merge_level(ids_a: list, ids_b: list, path: dict, d: int) -> list:
    ba, bb = _blocks(ids_a, path, d), _blocks(ids_b, path, d)
    da, db = dict(ba), dict(bb)
    out = []
    for bid in _place([b for b, _ in ba], [b for b, _ in bb]):
        if bid in da and bid in db and bid[0] == "g":
            out += _merge_level(da[bid], db[bid], path, d + 1)
        else:
            out += da.get(bid) or db[bid]
    return out


def _merge_order(rows_a: list, rows_b: list) -> list:
    ids_a, ids_b = list(_keyed(rows_a)), list(_keyed(rows_b))
    in_a = set(ids_a)
    before = ids_a + [k for k in ids_b if k not in in_a]

    def paths(with_sections):
        return ({k: _row_path(r, with_sections) for k, r in zip(ids_a, rows_a)},
                {k: _row_path(r, with_sections) for k, r in zip(ids_b, rows_b)})

    pa, pb = paths(True)
    if any(pa[k] != pb[k] for k in ids_b if k in pa):
        pa, pb = paths(False)
    merged = _merge_level(ids_a, ids_b, {**pb, **pa}, 0)
    if len(merged) != len(before) or set(merged) != set(before):
        return before
    return merged


def _display_cut(rows: list, kinds: dict, cap: int) -> tuple:
    if len(rows) <= cap:
        return rows, 0, 0
    kept, carried = rows[:cap], 0
    for r in rows[cap:]:
        if kinds.get(r["_key"]) == "key_total" and not r["differs"]:
            kept.append(dict(r, beyond_row_cap=True))
            carried += 1
        elif r["differs"]:
            kept.append(r)
    return kept, len(rows) - len(kept), carried


@_safe
def compare_periods(session, report="profit_and_loss", period_a=None, period_b=None, options=None) -> ToolOutput:
    fn = COMPARABLE.get(report)
    if fn is None:
        raise QbError("B5", raw="bad compare report %r" % (report,))
    opts = dict(options or {})
    opts.pop("_ctx", None)
    for_excel = bool((options or {}).get("_ctx", {}) and (options or {})["_ctx"].get("for_excel"))
    display_cap = None if for_excel else _cap(opts.get("max_rows"))
    ctx = {"no_footer": True, "for_excel": True}
    ctx["company"] = _company(session, "compare_periods", None)
    results = []
    for spec in (period_a, period_b):
        out = fn(session, **{**opts, **_period_args(spec, report)}, _ctx=ctx)
        if out.is_error or out.structured is None:
            return out
        results.append(out)
    a, b = results[0].structured, results[1].structured
    ka, kb = _keyed(a["rows"]), _keyed(b["rows"])
    labels = _merge_order(a["rows"], b["rows"])
    kinds = {}
    for side in (a["rows"], b["rows"]):
        seen = {}
        for r in side:
            k = _pair_key(r)
            seen[k] = seen.get(k, 0) + 1
            if r.get("kind") == "total" or (r.get("kind") == "subtotal" and str(r["label"]).strip().lower() in KEY_TOTAL_LABELS):
                kinds[(k, seen[k])] = "key_total"
    rows = [{"_key": k, "label": k[0][1], "a": ka.get(k), "b": kb.get(k), "differs": ka.get(k) != kb.get(k)} for k in labels]
    if (report in ("who_owes_us", "who_do_we_owe") or (report == "expenses_by" and opts.get("by", "vendor") == "vendor") or (report == "sales_by" and opts.get("by", "customer") == "customer")) and (a.get("total_row") or b.get("total_row")) and not any(r["label"] == (a.get("total_row") or b.get("total_row"))["label"] for r in rows):
        tl = (a.get("total_row") or b.get("total_row"))["label"]
        kinds[(("", tl), 1)] = "key_total"
        rows.append({"_key": (("", tl), 1), "label": tl, "a": a.get("total"), "b": b.get("total"), "differs": a.get("total") != b.get("total"), "kind": "total"})
    n_differ = sum(1 for r in rows if r["differs"])
    n_lines = len(rows)
    if display_cap is not None:
        rows, not_shown, n_carried = _display_cut(rows, kinds, display_cap)
    else:
        not_shown, n_carried = 0, 0
    rows = [{k: v for k, v in r.items() if k != "_key"} for r in rows]
    is_partial = not_shown > 0
    text = ("%s - %s compared across two periods. A: %s. B: %s. %d line(s) differ between the two; both QuickBooks figures "
            "are in each row." % (a["company"], a["report"], a["period_label"], b["period_label"], n_differ))
    cut_sentence = sentence("CMP_CUT", lines_in_comparison=n_lines, rows_not_shown=not_shown) if is_partial else ""
    if cut_sentence:
        text += " " + cut_sentence
    if a["limited"] or b["limited"]:
        text += " " + sentence("L1")
    if _first_report_in_session(session):
        text += " " + sentence("L2")
    return ToolOutput(text, {
        "company": a["company"], "report": a["report"], "report_tool": report,
        "period_a": a["period_label"], "period_b": b["period_label"], "period_label": "%s compared with %s" % (a["period_label"], b["period_label"]), "rows": rows,
        "limited": a["limited"] or b["limited"], "partial": is_partial, "totals_carried_past_cap": n_carried,
        "lines_differ": n_differ, "lines_in_comparison": n_lines, "rows_not_shown": not_shown,
        "look_only": bool(session.look_only), "source_request": a["source_request"],
        **({"notices": [cut_sentence]} if cut_sentence else {}),
    })
