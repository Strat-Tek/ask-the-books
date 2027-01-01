from __future__ import annotations

import json
import re
from decimal import Decimal

from . import display

CEILING = 500_000
ROOM = 1_000
OVER_60_NOTE = "A customer's over-60 invoices are the lines of late_invoices in which over_60 is true."
LINES_STRIPPED_NOTE = "Line quantities, prices and amounts were left out for older documents to fit in one answer: never call the lines complete, never add line quantities or amounts across the list, and state that line detail was left out for those older documents."
CUT_NO_LINES = "To fit in one answer, this is the first {n} of {total} documents, without line quantities, prices and amounts. Their totals and item names are listed. "
MORE = {"rows": "rows_more_in_chat", "over_60_customers": "over_60_more", "over_30_invoices": "over_30_more"}
CUT = "This is the first {n} of {total} {what}, as many as Claude can take in one answer. "
IN_FILE = "An Excel file holds all {total}: ask me to save it."
IN_REPORT = "QuickBooks' own {report} report shows every one."
IN_WORDS = {
    "late_open_items": "Open items not in the late invoices: ", "other_open_items": "Other open items on this customer's account: ",
    "aging_credits": "Credits and unapplied payments, not in these groups: "}
FILED = ("rows", "largest", "customers", "over_60_customers", "bills", "credits", "received_not_billed", "below_zero")
REPORT = {
    "overdue": "A/P Aging Detail", "received": "A/P Aging Detail", "other": "A/P Aging Detail", "over_30_invoices": "Open Invoices", "no_due_date": "Open Invoices",
    "late_open_items": "Open Invoices", "other_open_items": "Open Invoices", "aging_credits": "Open Invoices"}

WHAT = {
    "*": "documents", "invoice": "invoices", "bill": "bills", "estimate": "estimates", "sales_order": "sales orders", "payment_received": "payments", "purchase_order": "purchase orders",
    "deposit": "deposits", "customers": "customers", "vendors": "vendors", "accounts": "accounts", "items": "items", "employees": "employees", "bills": "bills",
    "customer": "customers", "vendor": "vendors", "account": "accounts", "item": "items", "who_owes_us": "customers", "who_do_we_owe": "vendors", "sales_by": "customers", "expenses_by": "vendors",
    "over_60_customers": "customers", "over_30_invoices": "invoices", "overdue": "overdue bills", "credits": "credits", "received_not_billed": "item receipts",
    "received": "item receipts", "no_due_date": "lines with no due date", "late_open_items": "open items", "other_open_items": "open items", "aging_credits": "credits"}


def size(s) -> int:
    return len(json.dumps(s, separators=(",", ":"), ensure_ascii=False).encode("utf-16-le")) // 2


def _rows(v) -> bool:
    return isinstance(v, list) and len(v) > 1 and all(isinstance(r, dict) for r in v)


def _lines_once(s: dict) -> dict:
    for k, words in IN_WORDS.items():
        if s.get(k):
            short = lambda x: _together(words, s[k]) if isinstance(x, str) and len(x) > 5_000 and x.startswith(words) else x
            s = {name: [short(x) for x in v] if name == "notices" and isinstance(v, list) else short(v) for name, v in s.items()}
    if isinstance(s.get("sections"), list):
        lists = [v for k, v in s.items() if k != "sections" and isinstance(v, list) and v]
        s = {**s, "sections": [{k: v for k, v in x.items() if k != "rows" or v not in lists} if isinstance(x, dict) else x for x in s["sections"]]}
    people, over = s.get("customers"), s.get("over_60_customers")
    if not _rows(people) or not isinstance(over, list) or not all(isinstance(o, dict) and "over_60_invoices" in o for o in over):
        return s
    key = lambda x: json.dumps(x, sort_keys=True)
    late = {p.get("name"): [key(x) for x in p.get("late_invoices") or []] for p in people}
    marked = {o.get("name"): [key(x) for x in o["over_60_invoices"]] for o in over}
    if any(name not in late or any(lines.count(x) != late[name].count(x) for x in set(lines)) for name, lines in marked.items()):
        return s
    return {**s,
            "customers": [{**p, "late_invoices": [{**x, "over_60": True} if key(x) in marked.get(p.get("name"), ()) else x for x in p.get("late_invoices") or []]} for p in people],
            "over_60_customers": [{k: v for k, v in o.items() if k != "over_60_invoices"} for o in over],
            "notes_for_claude": [*(s.get("notes_for_claude") or []), OVER_60_NOTE]}


def _together(words: str, items: list) -> str:
    try:
        amount = sum((Decimal(str(x.get("open_balance", x.get("amount"))).replace(",", "")) for x in items), Decimal(0))
        total = ", together %s" % display.dollar(format(amount, ",.2f")) if amount.is_finite() else ""
    except (ArithmeticError, AttributeError):
        total = ""
    return "%s%s%s." % (words, format(len(items), ","), total)


def _part_text(p: dict) -> str:
    text = str(p.get("text") or "")
    return text if len(text) < 5_000 else " ".join(str(x) for x in p["structured"].get("notices") or [])


def _is_total(r: dict) -> bool:
    return r.get("kind") in ("total", "subtotal")


def _first_bills(groups: list, n: int) -> list:
    out = []
    for g in groups:
        if n > 0:
            out.append({**g, "bills": g["bills"][:n]})
            n -= len(g["bills"])
    return out


def _cut(n: int, total: int, k: str, kind: str, filed: bool, no_lines: bool = False) -> str:
    what, total = WHAT.get(kind if k in ("rows", "largest") else k, "lines"), format(total, ",")
    end = IN_FILE.format(total=total) if filed else IN_REPORT.format(report=REPORT[k]) if k in REPORT else "QuickBooks itself holds every one."
    if no_lines and k == "rows" and what == "documents":
        return CUT_NO_LINES.format(n=format(n, ","), total=total) + end
    return CUT.format(n=format(n, ","), total=total, what=what) + end


def _all_of(text: str, total: int) -> str:
    return re.sub(r"(?:only )?\b([Tt])he ([a-z]+(?: [a-z]+)?) listed\b", lambda m: "%s %s %s" % ("All" if m.group(1) == "T" else "all", format(total, ","), m.group(2)), text)


def _told_before(notice, h: dict) -> int:
    m = re.match(r"This is the first [\d,]+ of ([\d,]+)\.$|The first ([\d,]+) \w+ are listed, and ([\d,]+) more are not listed\.|QuickBooks sent every line of this report\. (?:It has|These are the [\d,]+ largest of) ([\d,]+) ", str(notice))
    return (h.get("lines_without_totals") or sum(int(x.replace(",", "")) for x in m.groups() if x)) if m else 0


def _first(h: dict, n: int, kind: str = "", filed: bool = True, no_lines: bool = False) -> tuple:
    out, said, inner = dict(h), {}, []
    cut_rows_sync = None
    named = max([_told_before(x, h) for x in h.get("notices") or []] or [0])
    bills = h.get("bills")
    by_vendor = isinstance(bills, list) and bool(bills) and all(isinstance(g, dict) and isinstance(g.get("bills"), list) for g in bills)
    for k, rows in h.items():
        if isinstance(rows, dict):
            out[k], more_said = _first(rows, n, filed=False)
            inner += more_said
        if k == "bills" and by_vendor:
            total = sum(len(g["bills"]) for g in bills)
            if total > n:
                out[k], said[k] = _first_bills(bills, n), _cut(n, max(total, named), k, "", filed)
            continue
        if k in ("parts", "top", "foot_rows") or not _rows(rows):
            continue
        if k == "rows" and by_vendor:
            seen: dict = {}
            out[k] = []
            for x in rows:
                seen[x.get("list")] = seen.get(x.get("list"), 0) + 1
                if seen[x.get("list")] <= n:
                    out[k].append(x)
            continue
        last = rows[-1:] if rows[-1].get("kind") == "total" else []
        body = rows[:len(rows) - len(last)]
        if len(body) <= n:
            continue
        shown, lines = sum(not _is_total(r) for r in body[:n]), sum(not _is_total(r) for r in body)
        more = MORE.get(k, k + "_more")
        before = h.get(more) or 0
        out[k] = body[:n] + last
        if more in h:
            out[more] = before + lines - shown
        for of_list, count in (("rows", "rows_to_list"), ("customers", "customers_listed")):
            if k == of_list and count in h:
                out[count] = shown
        if k == "rows" and isinstance(h.get("worked_out_totals"), list):
            out["worked_out_totals"] = [{**w, "text": _all_of(str(w["text"]), lines + before)} if isinstance(w, dict) and w.get("text") else w for w in h["worked_out_totals"]]
        if k == "rows" and isinstance(h.get("top"), list):
            out["top"] = h["top"][:n]
        if k == "rows" and isinstance(h.get("ranking"), str):
            first = re.split(r"; (?=\d+\. )", h["ranking"])
            out["ranking"] = "; ".join(first[:n]) + "." * (len(first) > n)
        if k == "rows" and (isinstance(h.get("totals_row"), dict) or isinstance(h.get("foot_rows"), list)):
            whole_n = lines + before
            if len(h.get("foot_rows") or []) > 1 or h.get("totals_table") is not None:
                what_w = WHAT.get(kind, "documents")
            else:
                row_types = {str(r.get("type") or "").strip().lower() for r in body if isinstance(r, dict) and r.get("type")}
                what_w = (next(iter(row_types)) + "s") if len(row_types) == 1 else WHAT.get(kind, "documents")
            cut_rows_sync = "Total (all %s %s)" % (format(whole_n, ","), what_w)
        said[k] = _cut(shown, max(lines + before, named) if k in ("rows", "customers") else lines + before, k, kind, filed and (k in FILED or k == "no_due_date" and "received_not_billed" in h), no_lines=no_lines)
    if cut_rows_sync:
        if isinstance(out.get("totals_row"), dict):
            out["totals_row"] = {**out["totals_row"], "label": "**%s**" % cut_rows_sync}
        if isinstance(out.get("foot_rows"), list) and out["foot_rows"]:
            fr = [dict(x) if isinstance(x, dict) else x for x in out["foot_rows"]]
            if isinstance(fr[-1], dict) and fr[-1].get("kind") == "total":
                fr[-1]["label"] = cut_rows_sync
            out["foot_rows"] = fr
    main = [said[k] for k in ("customers", "bills") if k in said]
    if main or by_vendor:
        said = {k: x for k, x in said.items() if k not in ("rows", "over_60_customers")}
    if "rows" in said:
        said.pop("largest", None)
    return out, list(dict.fromkeys(main + list(said.values()) + inner))


def _strip_oldest_lines(whole: dict, limit: int) -> tuple:
    if whole.get("report") != "Charges by document" or not isinstance(whole.get("rows"), list):
        return whole, False, [], 0
    rows = whole["rows"]
    with_lines = [idx for idx, r in enumerate(rows) if isinstance(r, dict) and "lines" in r]
    if not with_lines:
        return whole, False, [], 0
    total = len(rows)
    base_notes = list(whole.get("notes_for_claude") or [])
    notes_with_guard = base_notes + ([LINES_STRIPPED_NOTE] if LINES_STRIPPED_NOTE not in base_notes else [])

    def stripped_notice(k: int) -> str:
        t_fmt = format(total, ",")
        if k == 1 and 1 < total:
            return "To fit in one answer, line quantities, prices and amounts were left out for the oldest of %s documents. Its total and item names are still listed. Ask for a shorter period, or for one document by number, to see its lines." % t_fmt
        if k < total:
            return "To fit in one answer, line quantities, prices and amounts were left out for the oldest %s of %s documents. Their totals and item names are still listed. Ask for a shorter period, or for one document by number, to see its lines." % (format(k, ","), t_fmt)
        return "To fit in one answer, line quantities, prices and amounts were left out for all %s documents. Their totals and item names are still listed. Ask for a shorter period, or for one document by number, to see its lines." % t_fmt

    def candidate(k: int, with_notice: bool = True) -> dict:
        drop_set = set(with_lines[-k:])
        new_rows = [{rk: rv for rk, rv in r.items() if rk != "lines"} if idx in drop_set else r for idx, r in enumerate(rows)]
        out = {**whole, "rows": new_rows, "notes_for_claude": notes_with_guard}
        if with_notice:
            msg = stripped_notice(k)
            old = list(whole.get("notices") or [])
            out["notices"] = old + ([msg] if msg not in old else [])
        return out

    all_bare = candidate(len(with_lines), with_notice=False)
    all_keys = [(str(rows[idx].get("type") or ""), str(rows[idx].get("number") or ""), str(rows[idx].get("date") or ""), str(rows[idx].get("name") or "")) for idx in with_lines]
    if size(candidate(len(with_lines), with_notice=True)) > limit:
        return all_bare, False, all_keys, 0
    lo, hi = 1, len(with_lines)
    while lo < hi:
        mid = (lo + hi) // 2
        lo, hi = (lo, mid) if size(candidate(mid, with_notice=True)) <= limit else (mid + 1, hi)
    drop_indices = with_lines[-lo:]
    drop_set = set(drop_indices)
    stripped_keys = [(str(rows[idx].get("type") or ""), str(rows[idx].get("number") or ""), str(rows[idx].get("date") or ""), str(rows[idx].get("name") or "")) for idx in drop_indices]
    kept_count = sum(len(rows[idx].get("lines") or []) for idx in with_lines if idx not in drop_set)
    return candidate(lo, with_notice=True), True, stripped_keys, kept_count


def fit(structured, text: str, note: str = "", untrue: str = "", args=None, tool: str = "", on_stripped=None) -> tuple:
    limit = CEILING - ROOM
    if not isinstance(structured, dict) or size(structured) <= limit:
        return structured, text

    def told(h: dict, n: int, asked, tool: str, filed: bool, no_lines: bool = False) -> dict:
        asked = asked if isinstance(asked, dict) else {}
        out, said = _first(h, n, "*" if str(asked.get("item") or "").strip() == "*" else "" if asked.get("item") or asked.get("include_detail") else str(asked.get("kind") or asked.get("by") or tool), filed, no_lines=no_lines)
        if not said:
            return h
        notes = [x for x in h.get("notes_for_claude") or [] if not (untrue and str(x).startswith(untrue))]
        return {**out, "partial": True, "limit_sentence": said[0], "notices": [*(x for x in h.get("notices") or [] if not (_told_before(x, h) and format(_told_before(x, h), ",") in said[0])), *said],
                "notes_for_claude": notes + ([note] if note and note not in notes else [])}

    whole = _lines_once(structured)
    if isinstance(whole.get("parts"), list):
        whole = {**whole, "parts": [{**p, "structured": _lines_once(p["structured"])} if isinstance(p, dict) and isinstance(p.get("structured"), dict) else p for p in whole["parts"]]}
    if size(whole) <= limit:
        return whole, text
    whole, stage1_fit, stripped_keys, kept_count = _strip_oldest_lines(whole, limit)
    lines_stripped = bool(stripped_keys)
    if lines_stripped and on_stripped is not None:
        on_stripped(stripped_keys, kept_count)
    if stage1_fit:
        said = [str(x) for x in whole.get("notices") or []]
        return whole, " ".join([" - ".join(str(whole[k]) for k in ("company", "report", "period_label") if whole.get(k)), *said]).strip()

    def answer(n: int) -> dict:
        out = told(whole, n, args, tool, tool != "monday_brief", no_lines=lines_stripped)
        if isinstance(whole.get("parts"), list):
            out = {**out, "parts": [{**p, "structured": told(p["structured"], n, p.get("arguments"), p.get("tool"), False), "text": _part_text(p)} if isinstance(p, dict) and isinstance(p.get("structured"), dict) else p for p in whole["parts"]]}
        return out

    lo, hi = 1, CEILING
    while lo < hi:
        mid = (lo + hi + 1) // 2
        lo, hi = (mid, hi) if size(answer(mid)) <= limit else (lo, mid - 1)
    s = answer(lo)
    said = [str(x) for h in [s, *(p["structured"] for p in s.get("parts") or [] if isinstance(p, dict) and isinstance(p.get("structured"), dict))] for x in h.get("notices") or []]
    return s, " ".join([" - ".join(str(s[k]) for k in ("company", "report", "period_label") if s.get(k)), *said]).strip()
