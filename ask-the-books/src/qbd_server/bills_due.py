from __future__ import annotations

import json
import logging
import re
import time
from datetime import date, datetime
from typing import Optional

from . import due_requests as rr
from . import lookup_parse as lp, lookup_requests as lr, lookup_tools as lt, report_parse as rp, report_tools as rt
from .qb_errors import QbError, sentence_for
from .tools import ToolOutput

log = logging.getLogger("qbd")


PART_REFUSALS = ("E5", "E15", "E16")


_safe = rt._safe


LIST_LINES_IN_TEXT = 10


def _try(fn):
    try:
        return fn(), None
    except QbError as e:
        if e.key in PART_REFUSALS:
            log.info("routine part refused key=%s raw=%s", e.key, e.raw)
            return None, sentence_for(e.key)
        raise


def _iso(s: Optional[str]) -> Optional[date]:
    try:
        return date.fromisoformat((s or "").strip())
    except ValueError:
        return None


_AS_OF = re.compile(r"as of\s+([A-Za-z]+)\s+(\d{1,2}),\s*(\d{4})", re.I)


def as_of_date(subtitle: Optional[str]) -> Optional[date]:
    m = _AS_OF.search(subtitle or "")
    if not m:
        return None
    for fmt in ("%B %d %Y", "%b %d %Y"):
        try:
            return datetime.strptime("%s %s %s" % m.groups(), fmt).date()
        except ValueError:
            continue
    return None


def _cell(rep: rp.ParsedReport, row: rp.Row, title: str) -> str:
    want = title.strip().lower()
    for i, t in enumerate(rep.columns):
        if t.strip().lower() == want:
            return row.values[i].strip() if i < len(row.values) else ""
    return ""


def _limit_cap(max_rows, default: int) -> int:
    return rt._cap(default if max_rows is None else max_rows)


def _cut(rows: list, cap: int):
    return rows[:cap], max(0, len(rows) - cap)


def _line(*parts) -> str:
    return ", ".join(str(p) for p in parts if p not in (None, ""))


def detail_rows(rep: rp.ParsedReport) -> dict:
    bucket, rows, subtotals, total = "", [], [], None
    for r in rep.rows:
        if r.kind == "text":
            bucket = r.label.strip()
        elif r.kind == "data":
            row = {"type": _cell(rep, r, "Type"), "date": _cell(rep, r, "Date"), "number": _cell(rep, r, "Num"),
                   "name": _cell(rep, r, "Name"), "due_date": _cell(rep, r, "Due Date"), "aging": _cell(rep, r, "Aging"),
                   "open_balance": _cell(rep, r, "Open Balance"), "bucket": bucket}
            if row["type"] or row["name"] or row["number"] or row["open_balance"]:
                rows.append(row)
        elif r.kind in ("subtotal", "total"):
            amt = _cell(rep, r, "Open Balance")
            if amt:
                item = {"label": r.label, "amount": amt}
                if r.kind == "total":
                    total = item
                else:
                    subtotals.append(item)
    return {"rows": rows, "subtotals": subtotals, "total": total}


def is_overdue(row: dict, as_of: Optional[date]) -> bool:
    if row["aging"]:
        return True
    b = row["bucket"].strip().lower()
    if b and b != "current":
        return True
    due = _iso(row["due_date"])
    return bool(due and as_of and due < as_of)


def is_received_not_billed(row: dict) -> bool:
    return row["type"].strip().lower() == "item receipt" and not row["due_date"].strip()


def days_to_due(row: dict, as_of: Optional[date]) -> Optional[int]:
    due = _iso(row["due_date"])
    return (due - as_of).days if due and as_of else None


def _sort_key(row: dict):
    due = _iso(row["due_date"])
    return (due is None, due or date.max, row["name"].lower(), row["number"])


BS_REUSE_SECONDS = 120.0


def _forget_balance_sheet(session) -> None:
    try:
        session._bs_reuse = None
    except AttributeError:
        pass


def _balance_sheet(session, tool: str, sources: list, company: str = "", reuse: bool = False, keep: bool = False):
    hit = getattr(session, "_bs_reuse", None)
    _forget_balance_sheet(session)
    if reuse and hit is not None and hit[2] == company and time.monotonic() - hit[0] <= BS_REUSE_SECONDS:
        sources.append("GeneralSummaryReportQueryRq (BalanceSheetStandard, reply reused from the answer just before)")
        return hit[1]
    f = rt._fetch(session, tool, rr.balance_sheet_today(), False)
    sources.append("GeneralSummaryReportQueryRq (BalanceSheetStandard)")
    if keep:
        try:
            session._bs_reuse = (time.monotonic(), f, company)
        except AttributeError:
            pass
    return f


def _cash(session, tool: str, sources: list, company: str = "", reuse: bool = False, keep: bool = False) -> dict:
    out = {"total": None, "total_label": None, "lines": [], "source": None, "limited": False, "note": None, "refused": None, "total_refused": None, "permission_refused": False}
    f, refused = _try(lambda: _balance_sheet(session, tool, sources, company, reuse, keep))
    if f is not None:
        out["limited"] = f.limited
        idx = f.parsed.total_index if f.parsed.columns else 0
        for r in f.parsed.rows:
            if r.kind in ("subtotal", "total") and r.label.strip().lower().startswith(rt.BANK_PREFIXES) and idx < len(r.values):
                out.update(total=rp.money_text(r.values[idx]), total_label=r.label, source="Balance Sheet bank total row")
                return out
    reply_lim, refused2 = _try(lambda: lt._query(session, rr.bank_accounts(), tool))
    sources.append("AccountQueryRq (Bank)")
    if reply_lim is not None:
        out["lines"] = [{"name": a["name"], "balance": a.get("balance", "")} for a in lp.parse_accounts(reply_lim[0])]
        out["source"] = "Bank accounts"
        out["limited"] = out["limited"] or reply_lim[1]
        out["note"] = sentence_for("RN27" if refused else "N7")
        if refused and refused == sentence_for("E5") and out["lines"]:
            out["permission_refused"] = True
        else:
            out["total_refused"] = refused
    else:
        out["refused"] = refused2 or refused
    return out


def _cash_text(cash: dict) -> str:
    if cash["total"] is not None:
        return "Cash in the bank (QuickBooks' %s, %s): %s." % (cash["source"], cash["total_label"], cash["total"])
    named = ("Bank total: %s " % cash["total_refused"]) if cash.get("total_refused") else ""
    if cash["lines"]:
        return "%sCash in the bank, account by account. %s %s." % (
            named, cash["note"], "; ".join("%s %s" % (l["name"], l["balance"]) for l in cash["lines"]))
    if cash["refused"]:
        return "Cash in the bank: " + cash["refused"]
    return named + "QuickBooks shows no bank accounts."


def _cash_notices(cash: dict) -> list:
    out = []
    if cash.get("total_refused"):
        out.append("Bank total: " + cash["total_refused"])
    if cash["lines"] and cash["total"] is None and cash.get("note"):
        out.append(cash["note"])
    return out


def _cash_refusals(cash: dict) -> list:
    out = [n for n in _cash_notices(cash) if n.startswith("Bank total: ")]
    if cash.get("permission_refused") and cash.get("note"):
        out.append(cash["note"])
    return out


def _cash_bill_rows(cash: dict) -> list:
    if cash["total"] is not None:
        return [{"label": cash["total_label"], "list": "Cash in the bank", "terms": "", "type": "", "number": "", "bill_date": "",
                 "due_date": "", "aging": "", "open_balance": cash["total"]}]
    return [{"label": l["name"], "list": "Bank account", "terms": "", "type": "", "number": "", "bill_date": "", "due_date": "",
             "aging": "", "open_balance": l["balance"]} for l in cash["lines"]]


def _section(report: str, period_label: str, rows: list, total, limited: bool, partial: bool, refused) -> dict:
    return {"report": report, "period_label": period_label, "rows": rows, "total": total, "limited": limited, "partial": partial, "refused": refused}


def _shape(session, company, routine, period_label, sources, sections, rows, total, limited, partial, **extra) -> dict:
    d = {"company": company, "routine": routine, "report": routine, "period_label": period_label, "sections": sections, "rows": rows,
         "total": total, "limited": limited, "partial": partial, "look_only": bool(session.look_only), "source_requests": list(sources)}
    d.update(extra)
    return d


HELD_REUSE_ADDITION = 361


def _cash_target() -> int:
    from qbd_server.server import RESULT_SIZE_CHARS
    return RESULT_SIZE_CHARS


def _compact_size(out: ToolOutput) -> int:
    from qbd_server.server import _result
    text = json.dumps(_result(out).structured_content, separators=(",", ":"), ensure_ascii=False)
    return len(text.encode("utf-16-le")) // 2


def _result_size(out: ToolOutput) -> int:
    return _compact_size(out) + HELD_REUSE_ADDITION


def _blocks(*blocks):
    return [b for b in blocks if b is not None]


def _kept(*blocks) -> int:
    return max((len(v) for b in _blocks(*blocks) for k, v in b["lists"].items() if b["more"][k] > 0), default=0)


def _limit_block(block, k: int):
    if block is None:
        return None
    lists, more = {}, {}
    for name, rows in block["lists"].items():
        lists[name], more[name] = rows[:k], block["more"][name] + max(0, len(rows) - k)
    return {**block, "lists": lists, "more": more}


def _fit_result(assemble, blocks, for_excel: bool) -> ToolOutput:
    out = assemble(*blocks)
    if for_excel or _result_size(out) <= _cash_target():
        return out
    longest = max((len(v) for b in _blocks(*blocks) for v in b["lists"].values()), default=0)
    lo, hi, best = 1, longest - 1, None
    while lo <= hi:
        mid = (lo + hi) // 2
        trial = assemble(*[_limit_block(b, mid) for b in blocks])
        if _result_size(trial) <= _cash_target():
            best, lo = trial, mid + 1
        else:
            hi = mid - 1
    if best is None:
        best = assemble(*[_limit_block(b, 1) for b in blocks])
        log.warning("one row per list is still over the declared size (%d characters counted); the one-row result is returned with its partial-list sentence", _result_size(best))
    return best


def open_credits(reply) -> list:
    out = []
    for c in reply.element.findall("VendorCreditRet"):
        open_amt = (c.findtext("OpenAmount") or "").strip()
        credit_amt = (c.findtext("CreditAmount") or "").strip()
        shown = open_amt or credit_amt
        amt = rp.amount_key(shown) if shown else None
        if amt is None or not amt.is_finite() or (amt == 0 if open_amt else amt <= 0):
            continue
        out.append({"vendor": (c.findtext("VendorRef/FullName") or "").strip(), "number": (c.findtext("RefNumber") or "").strip(),
                    "date": (c.findtext("TxnDate") or "").strip(), "open_amount": shown, "credit_amount": credit_amt})
    out.sort(key=lambda x: (x["vendor"].lower(), x["date"]))
    return out


@_safe
def bills_to_pay(session, days_ahead=7, max_rows=lr.DEFAULT_ROWS, for_excel=False) -> ToolOutput:
    tool = "bills_to_pay"
    try:
        days = int(days_ahead)
    except (TypeError, ValueError):
        raise QbError("B7", raw="bad days_ahead %r" % (days_ahead,))
    if not 1 <= days <= 31:
        raise QbError("B7", raw="days_ahead out of range %r" % days)
    cap = rt.FOR_EXCEL_ROWS if for_excel else _limit_cap(max_rows, lr.DEFAULT_ROWS)
    company = rt._company(session, tool, None)
    sources = ["AgingReportQueryRq (APAgingDetail)"]
    det, det_ref = _try(lambda: rt._fetch(session, tool, rr.aging("APAgingDetail"), False))
    cred, cred_ref = _try(lambda: lt._read_all(session, rr.vendor_credits(), tool)[:2])
    sources.append("VendorCreditQueryRq")
    as_of = as_of_date(det.parsed.subtitle) if det is not None else None
    dr = detail_rows(det.parsed) if det is not None else {"rows": [], "subtotals": [], "total": None}
    picked, received = [], []
    for row in sorted(dr["rows"], key=_sort_key):
        if is_received_not_billed(row):
            received.append(row)
            continue
        dtd = days_to_due(row, as_of)
        if is_overdue(row, as_of) or (dtd is not None and 0 <= dtd <= days):
            picked.append(row)
    shown, bills_more = _cut(picked, cap)
    received_shown, received_more = _cut([{k: r_[k] for k in ("type", "number", "date", "name", "bucket", "open_balance")} for r_ in received], cap)
    terms: dict = {}
    vend_ref = None
    if shown:
        vend, vend_ref = _try(lambda: lt._read_all(session, rr.vendor_terms(), tool)[:2])
        sources.append("VendorQueryRq")
        if vend is not None:
            terms = {v["name"]: v.get("terms", "") for v in lp.parse_vendors(vend[0])}
    credits_all = open_credits(cred[0]) if cred is not None else []
    credits, credits_more = _cut(credits_all, cap)
    cash = _cash(session, tool, sources, company, True, False)
    limited = cash["limited"] or bool(det and det.limited) or bool(cred and cred[1])
    for c in credits:
        c["terms"] = terms.get(c["vendor"], "")
    block = {"lists": {"bills": shown, "received": received_shown, "credits": credits},
             "more": {"bills": bills_more, "received": received_more, "credits": credits_more}}

    def assemble(block):
        shown, received_shown, credits = block["lists"]["bills"], block["lists"]["received"], block["lists"]["credits"]
        bills_more, received_more, credits_more = block["more"]["bills"], block["more"]["received"], block["more"]["credits"]
        groups: dict = {}
        for row in shown:
            g = groups.setdefault(row["name"], {"vendor": row["name"], "terms": terms.get(row["name"], ""), "bills": []})
            g["bills"].append({k: row[k] for k in ("type", "number", "date", "due_date", "aging", "open_balance", "bucket")})
        by_vendor = list(groups.values())
        label = "Bills to pay - %s" % ((det.parsed.subtitle.strip() if det is not None else "") or rt.NO_LABEL)
        parts = ["%s - %s (QuickBooks' own reports)." % (company, label), _cash_text(cash)]
        if vend_ref:
            parts.append("Vendor terms: " + vend_ref)
        if det_ref:
            parts.append("Bills: " + det_ref)
        elif not picked:
            parts.append(sentence_for("N13", n=days))
        else:
            parts.append("Bills that are overdue or due in the next %d days, by vendor:" % days)
            shown_lines = 0
            for g in by_vendor:
                parts.append("%s%s:" % (g["vendor"], (" (the vendor's usual terms in QuickBooks: %s)" % g["terms"]) if g["terms"] else ""))
                for b in g["bills"]:
                    shown_lines += 1
                    if shown_lines > LIST_LINES_IN_TEXT * 3:
                        continue
                    parts.append("   " + _line("%s %s" % (b["type"], b["number"]) if b["number"] else b["type"], "dated %s" % b["date"] if b["date"] else "",
                                                "due %s" % b["due_date"] if b["due_date"] else "", "%s days late" % b["aging"] if b["aging"] else
                                                ("in the %s group" % b["bucket"] if b["bucket"] else ""), "open balance %s" % b["open_balance"]))
            if shown_lines > LIST_LINES_IN_TEXT * 3:
                parts.append("   and %d more bill lines (all are in the structured result)." % (shown_lines - LIST_LINES_IN_TEXT * 3))
            if bills_more:
                parts.append("   and %d more bills beyond the row limit." % bills_more)
            if dr["subtotals"] or dr["total"]:
                parts.append("QuickBooks' own lines on the A/P Aging Detail report: %s." % "; ".join(
                    "%s %s" % (x["label"], x["amount"]) for x in dr["subtotals"] + ([dr["total"]] if dr["total"] else [])))
        if received_shown and not det_ref:
            parts.append(sentence_for("RN19"))
            for x in received_shown[:LIST_LINES_IN_TEXT]:
                parts.append("   " + _line("%s %s" % (x["type"], x["number"]) if x["number"] else x["type"], x["name"],
                                           "dated %s" % x["date"] if x["date"] else "", "open balance %s" % x["open_balance"]))
            if len(received_shown) > LIST_LINES_IN_TEXT or received_more:
                parts.append("   and %d more." % (max(0, len(received_shown) - LIST_LINES_IN_TEXT) + received_more))
        if cred_ref:
            parts.append("Vendor credits: " + cred_ref)
        elif credits:
            parts.append("Vendor credits QuickBooks shows as still open, each on its own line and not taken off any bill:")
            for c in credits[:LIST_LINES_IN_TEXT]:
                parts.append("   " + _line(c["vendor"], "credit %s" % c["number"] if c["number"] else "credit", "dated %s" % c["date"] if c["date"] else "",
                                           "open amount %s" % c["open_amount"]))
            if len(credits) > LIST_LINES_IN_TEXT or credits_more:
                parts.append("   and %d more credits." % (max(0, len(credits) - LIST_LINES_IN_TEXT) + credits_more))
        else:
            parts.append("QuickBooks shows no open vendor credits.")
        if det is not None and as_of is None:
            parts.append(sentence_for("RN4"))
        p1_cause = bool(bills_more or credits_more or received_more)
        partial = p1_cause
        says_p1 = p1_cause and _kept(block) > 0
        if says_p1:
            parts.append(sentence_for("P1", n=_kept(block)))
        if limited:
            parts.append(sentence_for("L1"))
        parts.append(sentence_for("RN5"))
        rows = [{"label": g["vendor"], "list": "Bill to pay", "terms": g["terms"], "type": b["type"], "number": b["number"], "bill_date": b["date"],
                 "due_date": b["due_date"], "aging": b["aging"], "open_balance": b["open_balance"]} for g in by_vendor for b in g["bills"]]
        rows += [{"label": x["name"], "list": "Received, bill not yet entered", "terms": "", "type": x["type"], "number": x["number"],
                  "bill_date": x["date"], "due_date": "", "aging": "", "open_balance": x["open_balance"]} for x in received_shown]
        rows += _cash_bill_rows(cash)
        sections = [
            _section("A/P Aging Detail", det.parsed.subtitle.strip() if det is not None else "", [g for g in by_vendor], None, bool(det and det.limited), bool(bills_more), det_ref),
            _section("Received, bill not yet entered", "no due date", received_shown, None, bool(det and det.limited), bool(received_more), None),
            _section("Vendor credits", "open credits", credits, None, bool(cred and cred[1]), bool(credits_more), cred_ref),
            _section("Cash", cash["source"] or "", cash["lines"], cash["total"], cash["limited"], False, cash["refused"]),
            *([_section("Vendor terms", "", [], None, False, False, vend_ref)] if vend_ref else []),
        ]
        said: list = []
        if not det_ref and not picked:
            said.append(sentence_for("N13", n=days))
        if received_shown and not det_ref:
            said.append(sentence_for("RN19"))
        if det is not None and as_of is None:
            said.append(sentence_for("RN4"))
        if says_p1:
            said.append(sentence_for("P1", n=_kept(block)))
        said.append(sentence_for("RN5"))
        structured = _shape(session, company, "Bills to pay", label.partition(" - ")[2], sources, sections=sections, rows=rows, total=None,
                            notices=said + _cash_notices(cash), refusal_notices=_cash_refusals(cash),
                            limited=limited, partial=partial, as_of=(det.parsed.subtitle.strip() or None) if det is not None else None,
                            days_ahead=days, bills=by_vendor, received_not_billed=received_shown, credits=credits, report_lines=dr["subtotals"] + ([dr["total"]] if dr["total"] else []),
                            cash={k: cash[k] for k in ("total", "total_label", "lines", "source", "note", "refused")},
                            terms_label="the vendor's usual terms in QuickBooks")
        return ToolOutput("\n".join(p.rstrip() for p in parts if p.strip()), structured)

    return _fit_result(assemble, (block,), for_excel)
