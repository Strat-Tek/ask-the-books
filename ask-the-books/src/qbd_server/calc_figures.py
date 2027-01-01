from __future__ import annotations

import time
from datetime import date
from decimal import Decimal
from typing import Callable, Optional

from .calc_parse import (
    _LOWER_WORD, _as_of_key, _drop_bracket, _money, _norm, _norm_basis, _norm_iso_date, _parse_as_of, _parse_period_range, _period_key_from_str, _q,
    _read_default_today,
)
from .calc_rows import _bank_key, _bs_side, _canon_id, _top, _jp_metric, _pl_row_role, _sales_item_metric, pl_detail_row_amount

HOLD_SECONDS = 600.0
SOURCES = (
    "profit_and_loss",
    "sales_by",
    "what_were_worth",
    "bills_to_pay",
    "who_owes_us",
    "who_do_we_owe",
    "find_transactions",
    "get_transaction",
    "list_lookup",
    "look_up_customer",
    "late_customers_list",
    "expenses_by",
    "job_profitability",
    "report_detail",
    "compare_periods",
)

def _lines_covered(r: dict, at: int) -> range:
    marks = r.get("subtotal_lines") or [k for k, ln in enumerate(r.get("lines") or [], 1) if isinstance(ln, dict) and ln.get("is_subtotal")]
    start = at
    if at + 1 not in marks:
        return range(0)
    while start and start not in marks:
        start -= 1
    return range(start if start < at else 0, at)


def _jobs_and_own_line(r: dict) -> list:
    return (r.get("jobs") or []) + ([r["not_on_a_job"]] if r.get("not_on_a_job") else [])


_KEY_TOTAL_LABELS = frozenset(
    s.lower()
    for s in (
        "Total Income",
        "Total COGS",
        "Gross Profit",
        "Total Expense",
        "Net Ordinary Income",
        "Net Other Income",
        "Net Income",
        "Total Other Income",
        "Total Other Expense",
        "Total Assets",
        "Total Liabilities",
        "Total Equity",
        "Total Liabilities & Equity",
        "Total Current Assets",
        "Total Current Liabilities",
    )
)


_LIST_TOTAL_NAMES = {
    "before_tax": "subtotal of the invoices listed",
    "sales_tax": "total sales tax",
    "with_tax": "total of the invoices listed",
    "open_balances": "total of open balances",
    "deposits": "total of deposits",
    "bills": "total of the bills listed",
}


def _all_bank_line(s: dict, col: str) -> tuple:
    found = {i: r.get(col) for i, r in enumerate(s.get("rows") or []) if isinstance(r, dict) and _norm(str(r.get("label") or "")) == "total checking/savings"}
    last = max(found, default=None)
    return last, {i for i, amount in found.items() if i != last and amount == found[last]}


def _times_on_the_line(ln: dict) -> Optional[Decimal]:
    if ln.get("quantity"):
        return _money(ln["quantity"])
    cost, amount, markup = _money(ln.get("cost_before_markup")), _money(ln.get("amount")), str(ln.get("markup") or "")
    percent = _money(markup[:-1]) if markup.endswith("%") else None
    if not cost or amount is None or percent is None:
        return None
    return Decimal(1) if (cost * (1 + percent / 100)).quantize(Decimal("0.01"), "ROUND_HALF_UP") == amount else None


class FigureList:

    def __init__(self, clock: Callable[[], float] = time.monotonic, today: Callable[[], date] = date.today):
        self.clock, self.today = clock, today
        self.entries: list = []
        self.other: list = []
        self.totals: list = []
        self.rates: list = []
        self.company: Optional[str] = None
        self._read_seq: int = 0
        self._last_read_id: str = ""
        self._noted_books_day: Optional[tuple[float, date, date]] = None

    def clear(self) -> None:
        self.entries.clear()
        self.other.clear()
        self.totals.clear()
        self.rates.clear()
        self.company = None
        self._last_read_id = ""
        self._noted_books_day = None

    def mark_lines_stripped(self, read_id: str, stripped_doc_keys: list, kept_line_count: int) -> None:
        if not read_id or not stripped_doc_keys:
            return
        with_party = {(_norm(t), _norm(n), _norm(d), _norm(p)) for t, n, d, p in stripped_doc_keys if _norm(p)}
        no_party = {(_norm(t), _norm(n), _norm(d)) for t, n, d, p in stripped_doc_keys if not _norm(p)}

        def is_stripped(e: dict) -> bool:
            if e.get("read_id") != read_id or not e.get("line_of"):
                return False
            t, n, d, p = _norm(e.get("txn_type")), _norm(e.get("number")), _norm(e.get("date")), _norm(e.get("party"))
            return (t, n, d, p) in with_party or (t, n, d) in no_party

        self.entries = [e for e in self.entries if not is_stripped(e)]
        self.rates = [e for e in self.rates if not is_stripped(e)]
        stripped_key = read_id + ":stripped_lines"
        for e in self.entries:
            if e.get("read_id") == read_id and e.get("kind") == "txn_line":
                e["cut"] = True
                e["cut_list_key"] = stripped_key
                e["cut_list_shown"] = kept_line_count

    def observe_company(self, company) -> None:
        if company and self.company and company != self.company:
            self.clear()

    def any_held(self) -> bool:
        return bool(self.entries or self.other or self.totals or self.rates)

    def held(self, pool=None, value=None) -> list:
        now, day = self.clock(), self.today()
        return [e for e in (self.entries + self.totals + self.rates if pool is None else pool) if e["day"] == day and now - e["at"] <= HOLD_SECONDS and value in (None, e["value"])]

    def _prune(self) -> None:
        self.entries, self.other, self.totals, self.rates = (self.held(pool) for pool in (self.entries, self.other, self.totals, self.rates))
        if self._noted_books_day is not None:
            at, wall_day, _qb_d = self._noted_books_day
            if wall_day != self.today() or self.clock() - at > HOLD_SECONDS:
                self._noted_books_day = None

    def note_books_day(self, qb_date: Optional[date], company=None, read_at: Optional[float] = None) -> None:
        if not isinstance(qb_date, date):
            return
        self.observe_company(company)
        self._prune()
        if company:
            self.company = company
        at = self.clock() if read_at is None else read_at
        wall_day = self.today()
        if self._noted_books_day is None or at >= self._noted_books_day[0]:
            self._noted_books_day = (at, wall_day, qb_date)

    def books_day_for_months(self) -> Optional[date]:
        qb = self.qb_today()
        if qb is not None:
            return qb
        if self._noted_books_day is not None:
            at, wall_day, qb_date = self._noted_books_day
            if wall_day == self.today() and self.clock() - at <= HOLD_SECONDS:
                return qb_date
        return None

    def qb_today(self) -> Optional[date]:
        now, day = self.clock(), self.today()
        best: Optional[tuple[float, date]] = None
        for e in self.entries:
            if e["day"] != day or now - e["at"] > HOLD_SECONDS:
                continue
            if e.get("is_default_today"):
                tk = e.get("temporal_key")
                if isinstance(tk, tuple) and len(tk) == 2 and tk[0] == "as_of" and isinstance(tk[1], date):
                    if best is None or e["at"] >= best[0]:
                        best = (e["at"], tk[1])
        return best[1] if best is not None else None

    def record(self, tool: str, s, company=None, default_today: Optional[bool] = None, read_at: Optional[float] = None, list_of: Optional[str] = None) -> None:
        if tool in SOURCES:
            self._record(tool, s, company, "entries", default_today=default_today, read_at=read_at, list_of=list_of)

    def record_other(self, tool: str, s, company=None, read_at: Optional[float] = None) -> None:
        if tool not in SOURCES:
            self._record(tool, s, company, "other", default_today=False, read_at=read_at)

    def _record(self, tool: str, s, company, pool: str, default_today: Optional[bool] = None, read_at: Optional[float] = None, list_of: Optional[str] = None) -> None:
        if not isinstance(s, dict):
            return
        company = company or s.get("company")
        self.observe_company(company)
        self._prune()
        into = getattr(self, pool)
        if company:
            self.company = company
        self._read_seq += 1
        read_id = "r%d" % self._read_seq
        if pool == "entries":
            self._last_read_id = read_id
        cols = set(s.get("money_columns") or [])
        cols_norm = {_norm(c) for c in cols}
        now_t, day_t = self.clock() if read_at is None else read_at, self.today()
        is_def_today = _read_default_today(tool, s, default_today) if pool == "entries" else False
        top_basis = _norm_basis(s.get("basis"))
        read_cut = bool(s.get("read_cut"))
        report_name = str(s.get("report") or "")
        period_label = str(s.get("period_label") or "")
        report_dates = str(s.get("report_dates") or "")

        by_merge: dict = {}
        ord_counts: dict = {}
        first, rates = len(into), len(self.rates)
        data_cut_items: dict = {}

        def emit(
            text,
            aliases,
            total: bool = False,
            *,
            kind: str = "report_line",
            txn_type: str = "",
            number: str = "",
            party: str = "",
            txn_date: str = "",
            column: str = "",
            temporal_kind: str = "period",
            temporal_key: Optional[tuple] = None,
            is_live_lookup: bool = False,
            basis: str = top_basis,
            role: str = "",
            account_role: str = "",
            account_path: tuple = (),
            party_total: bool = False,
            party_kind: str = "",
            is_grand_total: bool = False,
            is_subtotal: bool = False,
            subtotal_name: str = "",
            is_txn_header: bool = False,
            is_txn_line: bool = False,
            is_txn_balance: bool = False,
            txn_group: str = "",
            same_read_group: str = "",
            cut_list_key: str = "",
            cut_row_key: str = "",
            merge_key: Optional[str] = None,
            entry_period_label: str = period_label,
            entry_report_dates: str = report_dates,
            entry_is_default_today: bool = is_def_today,
            pl_role: str = "",
            is_pl_report: bool = False,
            metric: str = "",
            report_subtype: str = "",
            bs_side: str = "",
            bs_side_total: bool = False,
            ap_list: str = "",
            pending: bool = False,
            tax_basis: str = "",
        ) -> Optional[dict]:
            v = _money(text)
            if v is None:
                return None
            tk = temporal_key
            if tk is None:
                tk = _as_of_key(s.get("as_of"), entry_report_dates, entry_period_label) if temporal_kind == "as_of" else _period_key_from_str(entry_report_dates, entry_period_label)
            p_norm = _norm(party)
            c_norm_id = _norm(column)
            id_base = (kind, _norm(txn_type), _norm(number), p_norm, _norm_iso_date(txn_date), c_norm_id, v)
            clean_aliases = {_norm(a) for a in aliases if a and str(a).strip()}
            if merge_key and (merge_key, id_base, tk) in by_merge:
                existing = by_merge[(merge_key, id_base, tk)]
                existing["aliases"].update(clean_aliases)
                if total:
                    existing["total"] = True
                if is_grand_total:
                    existing["is_grand_total"] = True
                if party_total:
                    existing["party_total"] = True
                if account_role and not existing["account_role"]:
                    existing["account_role"] = account_role
                if role and not existing["role"]:
                    existing["role"] = role
                if account_path and not existing["account_path"]:
                    existing["account_path"] = account_path
                if same_read_group and not existing["same_read_group"]:
                    existing["same_read_group"] = same_read_group
                if entry_is_default_today:
                    existing["is_default_today"] = True
                if pl_role and not existing["pl_role"]:
                    existing["pl_role"] = pl_role
                if is_pl_report:
                    existing["is_pl_report"] = True
                if metric and not existing["metric"]:
                    existing["metric"] = metric
                if report_subtype and not existing["report_subtype"]:
                    existing["report_subtype"] = report_subtype
                if bs_side and not existing["bs_side"]:
                    existing["bs_side"] = bs_side
                if bs_side_total:
                    existing["bs_side_total"] = True
                if ap_list and not existing["ap_list"]:
                    existing["ap_list"] = ap_list
                return existing

            ok = (id_base, tk)
            dup_ord = ord_counts.get(ok, 0)
            ord_counts[ok] = dup_ord + 1
            row_key = cut_row_key or txn_group or ("entry", len(into))
            if cut_list_key:
                data_cut_items.setdefault((read_id, cut_list_key), set()).add(row_key)
            if not tax_basis:
                if c_norm_id in ("sales_tax_total", "sales_tax"):
                    tax_basis = "tax_only"
                elif c_norm_id in ("subtotal", "before_tax"):
                    tax_basis = "before_tax" if party_kind != "vendor" else "neutral"
                elif c_norm_id.startswith(("invoiced_amount", "applied_amount", "unused_amount")):
                    tax_basis = "with_tax"
                elif kind in ("customer_balance", "customer_balance_job", "customer_balance_total", "customer_bucket", "customer_bucket_total", "ar_total", "aging_group") or account_role in ("ar_line", "ar_total"):
                    tax_basis = "with_tax"
                elif kind == "list_total":
                    tax_basis = {"before_tax": "before_tax", "sales_tax": "tax_only", "with_tax": "with_tax", "open_balances": "with_tax"}.get(number, "neutral")
                elif tool == "sales_by":
                    tax_basis = "before_tax"
                elif tool == "profit_and_loss" or (tool == "report_detail" and is_pl_report):
                    tax_basis = "before_tax" if (pl_role and not pl_role.endswith(("expense", "cogs"))) else "neutral"
                elif tool == "job_profitability":
                    tax_basis = "before_tax" if metric in ("", "revenue", "diff") else "neutral"
                elif party_kind == "customer" and kind in ("txn", "below_zero"):
                    tax_basis = "with_tax"
                elif kind in ("deposit_header", "deposit_line") and _norm(txn_type) in ("sales receipt", "payment", "payment received"):
                    tax_basis = "with_tax"
                else:
                    tax_basis = "neutral"
            entry = {
                "tool": tool,
                "report": report_name,
                "period_label": entry_period_label,
                "report_dates": entry_report_dates,
                "company": company,
                "company_name": str(s.get("company") or ""),
                "day": day_t,
                "at": now_t,
                "limited": bool(s.get("limited")),
                "read_cut": read_cut,
                "cut": bool(cut_list_key),
                "cut_list_key": cut_list_key,
                "cut_row_key": row_key,
                "cut_list_shown": 0,
                "cols": cols_norm,
                "col_norm": c_norm_id,
                "value": v,
                "text": str(text),
                "aliases": clean_aliases,
                "total": bool(total),
                "read_id": read_id,
                "kind": kind,
                "id_base": id_base,
                "dup_ordinal": dup_ord,
                "temporal_kind": temporal_kind,
                "temporal_key": tk,
                "is_live_lookup": bool(is_live_lookup),
                "is_default_today": bool(entry_is_default_today and temporal_kind == "as_of" and not is_live_lookup),
                "basis": basis,
                "role": role,
                "account_role": account_role,
                "account_path": account_path,
                "pl_role": pl_role,
                "is_pl_report": bool(is_pl_report),
                "metric": metric,
                "report_subtype": report_subtype,
                "bs_side": bs_side,
                "bs_side_total": bool(bs_side_total),
                "party_total": bool(party_total),
                "party_norm": p_norm,
                "party_kind": party_kind,
                "is_grand_total": bool(is_grand_total),
                "is_subtotal": bool(is_subtotal),
                "subtotal_name": subtotal_name,
                "is_txn_header": bool(is_txn_header),
                "is_txn_line": bool(is_txn_line),
                "is_txn_balance": bool(is_txn_balance),
                "txn_group": txn_group,
                "same_read_group": same_read_group,
                "label_norm": _norm(p_norm),
                "ap_list": ap_list,
                "pending": pending,
                "tax_basis": tax_basis,
                "party": str(party or ""),
                "txn_type": str(txn_type or ""),
                "number": str(number or ""),
                "date": str(txn_date or ""),
                "doc": None,
                "line_of": None, "line_at": None, "covers": (),
                "whole": None, "net": None, "tax": None, "open": None, "open_read": None,
                "invoiced": (),
                "applied_to": "",
                "unused": None,
                "past": False,
                "docs": {},
            }
            into.append(entry)
            if merge_key:
                by_merge[(merge_key, id_base, tk)] = entry
            return entry

        if pool == "other" or tool in ("profit_and_loss", "sales_by", "expenses_by", "job_profitability"):
            self._record_summary_report(tool, s, cols, read_id, report_name, period_label, report_dates, emit)
        elif tool == "what_were_worth":
            self._record_balance_sheet(s, cols, read_id, report_name, emit)
        elif tool == "bills_to_pay":
            self._record_bills_to_pay(s, read_id, report_name, emit)
        elif tool in ("who_owes_us", "who_do_we_owe"):
            if tool == "who_do_we_owe" and (s.get("kind") == "ap_aging_detail" or _norm(report_name) == "a/p aging detail"):
                self._record_report_detail(s, cols, read_id, report_name, emit)
            else:
                self._record_aging_summary(tool, s, read_id, report_name, emit)
        elif tool == "late_customers_list":
            self._record_late_customers(s, read_id, report_name, emit)
        elif tool == "look_up_customer":
            self._record_look_up_customer(s, read_id, emit)
        elif tool == "list_lookup":
            self._record_list_lookup(s, read_id, report_name, emit)
        elif tool in ("find_transactions", "get_transaction"):
            self._record_transactions(tool, s, cols, read_id, report_name, emit)
        elif tool == "report_detail":
            self._record_report_detail(s, cols, read_id, report_name, emit)
        elif tool == "compare_periods":
            self._record_compare_periods(s, read_id, emit)

        self._name_documents(into, first, rates)
        if tool == "find_transactions" and _norm(report_name) == "sales orders" and _norm(s.get("status")) == "open":
            self._all_open_orders(s, into, first, str(s.get("report_scope") or "").rpartition(" (open)")[0], emit)
        for wt in s.get("worked_out_totals") or [] if tool == "find_transactions" else []:
            what, said = wt["what"], _LIST_TOTAL_NAMES.get(wt["what"])
            if said:
                lt_entry = emit(wt["amount"], [what, what.replace("_", " "), said, wt.get("text") or what], True, kind="list_total", number=what)
                lt_entry["said"], lt_entry["list_status"], lt_entry["list_of"] = said, _norm(s.get("status")), list_of
                lt_entry["docs"] = {e["doc"]: e for e in into[first:] if e["doc"] and not e["is_txn_balance"]}
                docs = list(lt_entry["docs"].values())
                lt_entry["tax"] = sum((d["tax"] or 0 for d in docs), Decimal(0))
                lt_entry["whole"] = sum((d["whole"] for d in docs), Decimal(0)) if all(d["whole"] is not None for d in docs) else None
                self.totals.append(into.pop())
        if data_cut_items:
            for e in into:
                ck = e.get("cut_list_key")
                rk = (e.get("read_id"), ck)
                if ck and rk in data_cut_items:
                    e["cut_list_shown"] = len(data_cut_items[rk])

    def _all_open_orders(self, s: dict, into: list, first: int, whose: str, emit) -> None:
        orders, cut = {e["doc"]: e for e in into[first:] if e["doc"]}, bool(s.get("partial") or s.get("read_cut"))
        names = ["Total", "Total (Balance)", "Total (open balance)", "total of open balances", "all open sales orders", "open sales orders"]
        amount = ((s.get("total_row") or {}).get("values") or {}).get("Balance")
        if len(orders) == 1 and not cut and amount:
            for e in into[first:]:
                e["aliases"].update(map(_norm, names if e["is_txn_balance"] else ()))
            return
        held = emit(amount, names, True, kind="txn", txn_type="all open sales orders", party=whose, column="open_balance",
                    temporal_kind="as_of", temporal_key=("as_of_unresolved",), is_live_lookup=True, party_kind="customer", is_txn_balance=True)
        if held:
            held.update(doc=("sales order", "all open", _norm(whose)), holds=frozenset(orders), holds_more=cut, tax=held["value"] if cut else sum((e["tax"] or 0 for e in orders.values()), Decimal(0)))

    def _name_documents(self, into: list, first: int, rates: int) -> None:
        seen: dict = {}
        names: dict = {}
        for e in into[first:] + self.rates[rates:]:
            line = e["kind"] in ("txn_line", "line_rate", "quantity") or e["kind"] == "detail_line" and e["col_norm"] == "amount" and bool(e["number"])
            if e["metric"] == "sold" or not (line or e["kind"] in ("txn", "deposit_header", "deposit_line", "below_zero", "vendor_credit") or e["is_txn_balance"]):
                continue
            kind = _norm(e["txn_type"]) or "invoice"
            kind = "payment" if kind.startswith("payment") else kind
            group = e["txn_group"] if e["kind"] != "deposit_line" else ""
            if e.get("dep_row"):
                name = (kind, *e["dep_row"])
            elif group and group in names:
                name = names[group]
            else:
                own = kind != "bill" and bool(e["number"])
                name = (kind, _norm(e["number"]), _top(e["party"])) + (() if own else (_norm_iso_date(e["date"]), e.get("parent_row") or e["whole"]))
                seen[name] = seen.get(name, 0) + 1
                name += (seen[name],) if seen[name] > 1 or not own else ()
                if group:
                    names[group] = name
            e["line_of" if line else "doc"] = name

    def settle_open(self) -> None:
        today = self.qb_today() or self.today()
        held = sorted(self.held(), key=lambda e: e["at"])
        shown: dict = {}
        alike: dict = {}
        for e in held:
            e["past"] = e["temporal_key"][0] == "as_of" and not e["is_live_lookup"] and e["temporal_key"][1] != today
            e.pop("open_rows", None)
            if e["doc"] and len(e["doc"]) > 4 and not e["past"]:
                rows, docs = alike.setdefault(e["doc"][:4], ({}, {}))
                if e["whole"] is None:
                    rows.setdefault(e["read_id"], []).append(e)
                elif e["open_read"] is None:
                    docs.setdefault(e["doc"], []).append(e)
        for rows, docs in alike.values():
            most = max(rows.values(), key=len, default=[])
            if len(docs) == len(most) == 1 and most[0]["value"] <= (bill := next(iter(docs.values()))[0])["whole"]:
                for e in (x for r in rows.values() for x in r):
                    e["doc"] = bill["doc"]
            elif most:
                for e in (x for d in docs.values() for x in d):
                    e["open_rows"] = [x["value"] for x in most]
        for e in held:
            if e["doc"] and not e["past"] and (e["is_txn_balance"] or e["open_read"] is not None):
                shown[e["doc"]] = e["value"] if e["is_txn_balance"] else e["open_read"]
        for e in held:
            if e["doc"]:
                e["open"] = shown.get(e["doc"])
        for e in self.totals:
            opens = [d["open"] for d in e["docs"].values()]
            e["open"] = sum(opens, Decimal(0)) if opens and None not in opens else None

    def _report_account_path(self, r: dict, lab: str) -> tuple:
        fn = getattr(r, "full_name", None) or r.get("full_name") or ""
        sp = getattr(r, "section_path", None) or r.get("section_path") or ()
        parts = [_norm(x) for x in sp if str(x).strip()]
        if fn:
            fparts = [_norm(x) for x in str(fn).split(":") if str(x).strip()]
        else:
            llow = _norm(lab)
            if r.get("kind") == "subtotal" and llow in ("total cogs", "total cost of goods sold"):
                fparts = ["cost of goods sold"]
            elif r.get("kind") == "subtotal" and llow.startswith("total "):
                fparts = [llow[len("total "):].strip()]
            else:
                fparts = [llow] if llow else []
        for fp in fparts:
            if not parts or parts[-1] != fp:
                parts.append(fp)
        return tuple(parts)

    def _record_summary_report(self, tool: str, s: dict, cols: set, read_id: str, report_name: str, period_label: str, report_dates: str, emit) -> None:
        by = _norm(s.get("by") or "")
        is_pl = tool == "profit_and_loss"
        is_jp = tool == "job_profitability"
        is_sales_item = tool == "sales_by" and by == "item"
        rsub = "job_profitability" if is_jp else ("sales_by_item" if is_sales_item else "")
        prim_metric = "diff" if is_jp else ("amount" if is_sales_item else "")
        is_prev_year = is_pl and _norm(s.get("view")) == "previous_year"
        same_grp = ("pl_prev:" + read_id) if is_prev_year else ""
        cut_key = (read_id + ":rows") if (s.get("partial") or s.get("read_cut")) else ""
        h = s.get("headline") if isinstance(s.get("headline"), dict) else None
        tr = s.get("total_row") if isinstance(s.get("total_row"), dict) else None
        grand_names = ["Total"]
        if h and h.get("label"):
            grand_names += [h["label"], _drop_bracket(h["label"])]
        grand_lab_norm = _norm((h or {}).get("label") or (tr or {}).get("label") or "")

        for idx, r in enumerate(s.get("rows") or []):
            if not isinstance(r, dict):
                continue
            lab = str(r.get("label") or "")
            llow = _norm(lab)
            rkind = r.get("kind") or "data"
            beyond = bool(r.get("beyond_row_cap"))
            is_sub = rkind in ("subtotal", "total") or beyond
            is_grand = (
                (rkind == "total")
                or (is_sub and grand_lab_norm and llow == grand_lab_norm)
                or (tool == "profit_and_loss" and llow == "net income")
                or (tool == "expenses_by" and by == "account" and is_sub and llow == "total expense")
            )
            tot = is_sub
            apath = self._report_account_path(r, lab)
            row_pl_role = _pl_row_role(r, lab, is_sub, is_grand) if is_pl else ""
            is_cust_row = tool == "sales_by" and by == "customer" and not is_sub
            is_vend_row = tool == "expenses_by" and by == "vendor" and not is_sub
            is_jp_cust_tot = tool == "job_profitability" and rkind == "subtotal" and llow.startswith("total ")
            pname = llow[len("total "):].strip() if is_jp_cust_tot else lab
            pkind = "customer" if (is_cust_row or is_jp_cust_tot or (tool == "job_profitability" and ":" in str(getattr(r, "full_name", "") or r.get("full_name") or ""))) else ("vendor" if is_vend_row else "")
            if tool == "job_profitability" and pkind == "customer" and not is_jp_cust_tot:
                fn = getattr(r, "full_name", None) or r.get("full_name") or ""
                pname = str(fn).split(":", 1)[0] if ":" in str(fn) else lab
            row_cut = "" if (tot or is_grand) else cut_key
            sub_name = llow[len("total "):].strip() if (rkind == "subtotal" and llow.startswith("total ")) else llow
            mkey = "grand_total" if is_grand else ("row:" + _norm(getattr(r, "full_name", None) or r.get("full_name") or lab))

            jp_fn = str(getattr(r, "full_name", None) or r.get("full_name") or "") if is_jp or tool == "expenses_by" else ""
            jp_short = ""
            if ":" in jp_fn:
                _s = jp_fn.rsplit(":", 1)[1]
                if lab == jp_fn:
                    jp_short = _s
                elif lab == "%s - Other" % jp_fn:
                    jp_short = "%s - Other" % _s
                elif lab == "Total %s" % jp_fn:
                    jp_short = "Total %s" % _s
            jp_grand_diff = []
            if is_jp and is_grand and r.get("amount") is not None:
                _dv = _money(str(r.get("amount")))
                if _dv is not None:
                    jp_grand_diff = ["Total loss"] if _dv < 0 else ["Total profit"]
            prim_aliases = [lab] + ([jp_short] if jp_short else []) + (grand_names if is_grand else []) + jp_grand_diff
            if is_cust_row:
                emit(
                    r.get("amount"),
                    prim_aliases,
                    tot,
                    kind="customer_balance" if False else "report_line",
                    txn_type=report_name,
                    party=lab,
                    temporal_kind="period",
                    account_path=apath,
                    party_total=True,
                    party_kind="customer",
                    is_grand_total=is_grand,
                    is_subtotal=rkind == "subtotal",
                    subtotal_name=sub_name,
                    same_read_group=same_grp,
                    cut_list_key=row_cut,
                    cut_row_key="row:%d" % idx,
                    merge_key=mkey,
                )
            else:
                emit(
                    r.get("amount"),
                    prim_aliases,
                    tot,
                    kind="report_line",
                    txn_type=report_name,
                    party=getattr(r, "full_name", None) or r.get("full_name") or lab,
                    temporal_kind="period",
                    account_path=apath,
                    party_total=is_vend_row or is_jp_cust_tot,
                    party_kind=pkind,
                    is_grand_total=is_grand,
                    is_subtotal=rkind == "subtotal",
                    subtotal_name=sub_name,
                    same_read_group=same_grp,
                    cut_list_key=row_cut,
                    cut_row_key="row:%d" % idx,
                    merge_key=mkey,
                    pl_role=row_pl_role,
                    is_pl_report=is_pl,
                    metric=prim_metric,
                    report_subtype=rsub,
                )
                for c, sold in (r.get("values") or {}).items() if is_sales_item and isinstance(r.get("values"), dict) else ():
                    many = emit(str(sold), [lab, "%s (%s)" % (lab, c)], kind="quantity", party=lab, column=c, cut_row_key="row:%d" % idx, metric="sold") if _norm(c).endswith("qty") else None
                    if many:
                        many["row_name"] = "%s (%s)" % (lab, c)
                        self.rates.append(self.entries.pop())
                if is_jp_cust_tot and r.get("amount"):
                    pass

            for jidx, j in enumerate(_jobs_and_own_line(r)):
                if isinstance(j, dict):
                    jlab = str(j.get("label") or "")
                    jfn = str(j.get("full_name") or ("%s:%s" % (lab, jlab)))
                    jpath = tuple(_norm(x) for x in jfn.split(":") if x)
                    emit(
                        j.get("total") if "total" in j else j.get("amount"),
                        [jfn, jlab, "%s (%s)" % (lab, jlab)],
                        False,
                        kind="report_line",
                        txn_type=report_name,
                        party=lab,
                        temporal_kind="period",
                        account_path=jpath,
                        party_total=False,
                        party_kind="customer",
                        cut_list_key=cut_key,
                        cut_row_key="row:%d:job:%d" % (idx, jidx),
                        merge_key="job:" + _norm(jfn),
                    )

            vals = r.get("values")
            if isinstance(vals, dict):
                v_items = list(vals.items())
                for ci, (col, cell) in enumerate(v_items):
                    c_norm = _norm(col)
                    if cols and col not in cols:
                        continue
                    if not cols and ("%" in c_norm or c_norm in ("qty", "avg price", "cogs", "avg cogs", "gross margin")):
                        continue
                    is_printed_chg = is_prev_year and (c_norm in ("$ change", "change") or c_norm.endswith("$ change"))
                    if is_printed_chg:
                        emit(
                            cell,
                            ["%s (%s)" % (lab, col)],
                            False,
                            kind="printed_change",
                            txn_type=report_name,
                            party=getattr(r, "full_name", None) or r.get("full_name") or lab,
                            column=col,
                            temporal_kind="period",
                            role="printed_change",
                            account_path=apath,
                            same_read_group=same_grp,
                            merge_key="chg:" + mkey + ":" + c_norm,
                        )
                        continue
                    is_primary_col = (
                        c_norm == "total"
                        or (len(v_items) == 1)
                        or (tool == "sales_by" and c_norm.endswith("amount") and (not cols or len(cols) == 1 or "Amount" in cols))
                        or (is_prev_year and ci == 0)
                        or (is_jp and (c_norm == "($) diff." or (r.get("amount") == cell and ci == len(v_items) - 1)))
                    )
                    cell_metric = _jp_metric(col, is_primary_col) if is_jp else (_sales_item_metric(col, is_primary_col) if is_sales_item else "")
                    has_col_period = bool(is_prev_year or _parse_period_range(col) is not None)
                    col_tk = _period_key_from_str(col) if has_col_period else None
                    col_key_for_id = "" if is_primary_col else col
                    jp_col_aliases = ([jp_short, "%s (%s)" % (jp_short, col)] if jp_short else [])
                    if is_jp and is_grand:
                        if c_norm == "act. revenue":
                            jp_col_aliases.append("Total revenue")
                        elif c_norm == "act. cost":
                            jp_col_aliases.append("Total cost")
                        elif c_norm == "($) diff.":
                            _cv = _money(str(cell))
                            if _cv is not None:
                                jp_col_aliases.append("Total loss" if _cv < 0 else "Total profit")
                    cal = [lab, "%s (%s)" % (lab, col)] + jp_col_aliases + (grand_names if (is_grand and is_primary_col) else [])
                    emit(
                        cell,
                        cal,
                        tot,
                        kind="report_line",
                        txn_type=report_name,
                        party=getattr(r, "full_name", None) or r.get("full_name") or lab,
                        column=col_key_for_id,
                        temporal_kind="period",
                        temporal_key=col_tk,
                        account_path=apath,
                        party_total=is_vend_row or is_jp_cust_tot,
                        party_kind=pkind,
                        is_grand_total=is_grand,
                        is_subtotal=rkind == "subtotal",
                        subtotal_name=sub_name,
                        same_read_group=same_grp,
                        cut_list_key=row_cut,
                        cut_row_key="row:%d" % idx,
                        entry_period_label=col if has_col_period else period_label,
                        entry_report_dates=col if has_col_period else report_dates,
                        merge_key=(mkey + ("" if is_primary_col else ":" + c_norm)),
                        pl_role=row_pl_role,
                        is_pl_report=is_pl,
                        metric=cell_metric,
                        report_subtype=rsub,
                    )

        for lidx, e in enumerate(s.get("largest") or []):
            if isinstance(e, dict):
                elab = str(e.get("label") or "")
                emit(
                    e.get("amount"),
                    [elab],
                    False,
                    kind="report_line",
                    txn_type=report_name,
                    party=elab,
                    temporal_kind="period",
                    party_total=(tool == "sales_by" and by == "customer"),
                    party_kind="customer" if (tool == "sales_by" and by == "customer") else "",
                    cut_list_key=(read_id + ":largest") if (s.get("partial") or s.get("read_cut")) else "",
                    cut_row_key="largest:%d" % lidx,
                    merge_key="row:" + _norm(elab),
                    pl_role="",
                    is_pl_report=is_pl,
                    metric=prim_metric if is_sales_item else "",
                    report_subtype=rsub,
                )

        gt_pl_role = "net_income" if is_pl else ""
        total = s.get("total")
        if isinstance(total, dict):
            total = total.get("value")
        emit(
            total,
            grand_names,
            True,
            kind="report_line",
            txn_type=report_name,
            party=(h or {}).get("label") or (tr or {}).get("label") or "Net Income",
            temporal_kind="period",
            is_grand_total=True,
            same_read_group=same_grp,
            merge_key="grand_total",
            pl_role=gt_pl_role,
            is_pl_report=is_pl,
            metric=prim_metric,
            report_subtype=rsub,
        )
        if h:
            emit(
                h.get("value"),
                grand_names,
                True,
                kind="report_line",
                txn_type=report_name,
                party=h.get("label") or "Net Income",
                temporal_kind="period",
                is_grand_total=True,
                same_read_group=same_grp,
                merge_key="grand_total",
                pl_role=gt_pl_role,
                is_pl_report=is_pl,
                metric=prim_metric,
                report_subtype=rsub,
            )
        if tr and isinstance(tr.get("values"), dict) and not (tool == "expenses_by" and by == "account"):
            for ci, (col, cell) in enumerate(tr["values"].items()):
                c_norm = _norm(col)
                if cols and col not in cols:
                    continue
                if not cols and "%" in c_norm:
                    continue
                is_printed_chg = is_prev_year and (c_norm in ("$ change", "change") or c_norm.endswith("$ change"))
                if is_printed_chg:
                    emit(
                        cell,
                        ["%s (%s)" % (tr.get("label") or "Total", col)],
                        False,
                        kind="printed_change",
                        txn_type=report_name,
                        party=tr.get("label") or "Total",
                        column=col,
                        temporal_kind="period",
                        role="printed_change",
                        same_read_group=same_grp,
                        merge_key="chg:grand_total:" + c_norm,
                    )
                    continue
                is_prim = (
                    c_norm == "total"
                    or len(tr["values"]) == 1
                    or (is_prev_year and ci == 0)
                    or (tool == "sales_by" and c_norm.endswith("amount"))
                    or (is_jp and c_norm == "($) diff.")
                )
                tr_metric = _jp_metric(col, is_prim) if is_jp else (_sales_item_metric(col, is_prim) if is_sales_item else "")
                emit(
                    cell,
                    grand_names + ([tr.get("label")] if tr.get("label") else []) + ["%s (%s)" % (tr.get("label") or "Total", col)],
                    True,
                    kind="report_line",
                    txn_type=report_name,
                    party=(h or {}).get("label") or tr.get("label") or "Total",
                    column="" if is_prim else col,
                    temporal_kind="period",
                    temporal_key=_period_key_from_str(col) if is_prev_year else None,
                    is_grand_total=True,
                    same_read_group=same_grp,
                    entry_period_label=col if is_prev_year else period_label,
                    entry_report_dates=col if is_prev_year else report_dates,
                    merge_key="grand_total" + ("" if is_prim else ":" + c_norm),
                    pl_role=gt_pl_role,
                    is_pl_report=is_pl,
                    metric=tr_metric,
                    report_subtype=rsub,
                )

    def _record_balance_sheet(self, s: dict, cols: set, read_id: str, report_name: str, emit) -> None:
        cut_key = (read_id + ":rows") if (s.get("partial") or s.get("read_cut")) else ""
        h = s.get("headline") if isinstance(s.get("headline"), dict) else None
        tr = s.get("total_row") if isinstance(s.get("total_row"), dict) else None
        grand_names = ["Total"]
        if h and h.get("label"):
            grand_names += [h["label"], _drop_bracket(h["label"])]
        grand_lab_norm = _norm((h or {}).get("label") or (tr or {}).get("label") or "total assets")
        bank_aliases = ["Total Checking/Savings", "Total Bank", "Total cash", "Cash total", "Cash", "Bank total", "Cash in the bank"]

        bank_tot_idx, inner_same = _all_bank_line(s, "amount")
        for ridx, r in enumerate(s.get("rows") or []):
            if not isinstance(r, dict) or ridx in inner_same:
                continue
            lab = str(r.get("label") or "")
            llow = _norm(lab)
            rkind = r.get("kind") or "data"
            is_sub = rkind in ("subtotal", "total") or bool(r.get("beyond_row_cap"))
            apath = self._report_account_path(r, lab)
            is_bank_tot = is_sub and ridx == bank_tot_idx and s.get("cash_total") in (None, r.get("amount"))
            is_bank_line = rkind == "data" and any(p in ("checking/savings", "bank accounts", "bank") for p in apath[:-1])
            is_ar_tot = "accounts receivable" in llow
            is_ap_tot = "accounts payable" in llow
            is_cc_tot = is_sub and llow.startswith(("total credit cards", "total credit card"))
            arole = "bank_total" if is_bank_tot else ("bank_line" if is_bank_line else ("ar_total" if is_ar_tot else ("ap_total" if is_ap_tot else ("cc_total" if is_cc_tot else ""))))
            bside = _bs_side(r, lab, apath, arole)
            is_assets_tot = llow == "total assets"
            is_le_tot = llow in ("total liabilities & equity", "total liabilities and equity")
            is_grand = is_assets_tot or (rkind == "total" and llow == grand_lab_norm and not is_le_tot)
            is_side_tot = is_assets_tot or is_le_tot
            if is_bank_tot:
                emit(
                    r.get("amount"),
                    bank_aliases + [lab],
                    True,
                    kind="bank_total",
                    temporal_kind="as_of",
                    account_role="bank_total",
                    account_path=apath,
                    merge_key="bank_total",
                    bs_side="assets",
                )
            else:
                emit(
                    r.get("amount"),
                    [lab] + (grand_names if is_grand else []),
                    is_sub,
                    kind="report_line",
                    txn_type=report_name,
                    party=getattr(r, "full_name", None) or r.get("full_name") or lab,
                    temporal_kind="as_of",
                    account_role=arole,
                    account_path=apath,
                    is_grand_total=is_grand,
                    is_subtotal=(rkind == "subtotal") or is_le_tot,
                    cut_list_key="" if is_sub else cut_key,
                    cut_row_key="row:%d" % ridx,
                    merge_key="grand_total" if is_grand else ("row:" + llow),
                    bs_side=bside,
                    bs_side_total=is_side_tot,
                )
            vals = r.get("values")
            if isinstance(vals, dict):
                for col, cell in vals.items():
                    if cols and col not in cols:
                        continue
                    is_prim = _norm(col) == "total" or len(vals) == 1
                    if is_bank_tot and is_prim:
                        emit(cell, bank_aliases + [lab, "%s (%s)" % (lab, col)], True, kind="bank_total", temporal_kind="as_of", account_role="bank_total", account_path=apath, merge_key="bank_total", bs_side="assets")
                    else:
                        emit(
                            cell,
                            ([lab] if is_prim else []) + ["%s (%s)" % (lab, col)] + (grand_names if (is_grand and is_prim) else []),
                            is_sub,
                            kind="report_line",
                            txn_type=report_name,
                            party=getattr(r, "full_name", None) or r.get("full_name") or lab,
                            column="" if is_prim else col,
                            temporal_kind="as_of",
                            account_role=arole,
                            account_path=apath,
                            is_grand_total=is_grand,
                            is_subtotal=(rkind == "subtotal") or is_le_tot,
                            cut_list_key="" if is_sub else cut_key,
                            cut_row_key="row:%d" % ridx,
                            merge_key=("grand_total" if is_grand else "row:" + llow) + ("" if is_prim else ":" + _norm(col)),
                            bs_side=bside,
                            bs_side_total=is_side_tot,
                        )

        if s.get("cash_total") is not None:
            emit(s.get("cash_total"), bank_aliases, True, kind="bank_total", temporal_kind="as_of", account_role="bank_total", merge_key="bank_total", bs_side="assets")

        groups = s.get("groups")
        if isinstance(groups, dict):
            for k, v in groups.items():
                klow = _norm(k)
                is_le = klow in ("total liabilities & equity", "total liabilities and equity")
                is_g = (klow == "total assets") or (klow == grand_lab_norm and not is_le)
                gside = _bs_side({}, k, (), "")
                emit(
                    v,
                    [k] + (grand_names if is_g else []),
                    True,
                    kind="report_line",
                    txn_type=report_name,
                    party=k,
                    temporal_kind="as_of",
                    is_grand_total=is_g,
                    is_subtotal=not is_g,
                    merge_key="grand_total" if is_g else ("row:" + klow),
                    bs_side=gside,
                    bs_side_total=is_g or is_le,
                )

        total = s.get("total")
        if isinstance(total, dict):
            total = total.get("value")
        emit(total, grand_names, True, kind="report_line", txn_type=report_name, party=(h or {}).get("label") or "Total Assets", temporal_kind="as_of", is_grand_total=True, merge_key="grand_total", bs_side="assets", bs_side_total=True)
        if h:
            emit(h.get("value"), grand_names, True, kind="report_line", txn_type=report_name, party=h.get("label") or "Total Assets", temporal_kind="as_of", is_grand_total=True, merge_key="grand_total", bs_side="assets", bs_side_total=True)
        if tr and isinstance(tr.get("values"), dict):
            tr_lab = str(tr.get("label") or "")
            tr_low = _norm(tr_lab)
            tr_is_le = tr_low in ("total liabilities & equity", "total liabilities and equity")
            for col, cell in tr["values"].items():
                if cols and col not in cols:
                    continue
                if tr_is_le:
                    emit(cell, [tr_lab, "%s (%s)" % (tr_lab, col)], True, kind="report_line", txn_type=report_name, party=tr_lab, temporal_kind="as_of", is_grand_total=False, is_subtotal=True, merge_key="row:" + tr_low, bs_side="liabilities_equity", bs_side_total=True)
                else:
                    emit(cell, grand_names + ([tr_lab] if tr_lab else []), True, kind="report_line", txn_type=report_name, party=(h or {}).get("label") or tr_lab or "Total Assets", temporal_kind="as_of", is_grand_total=True, merge_key="grand_total", bs_side="assets", bs_side_total=True)

    def _record_bills_to_pay(self, s: dict, read_id: str, report_name: str, emit) -> None:
        as_of_tk = _as_of_key(s.get("as_of"), s.get("report_dates"), s.get("period_label"))
        sec_partial: dict = {}
        for sec in s.get("sections") or []:
            if not isinstance(sec, dict):
                continue
            sr = _norm(sec.get("report"))
            if sr == "a/p aging detail":
                sec_partial["bills"] = bool(sec.get("partial"))
            elif "received" in sr:
                sec_partial["received"] = bool(sec.get("partial"))
            elif "no due date" in sr:
                sec_partial["no_due"] = bool(sec.get("partial"))
            elif "vendor credits" in sr:
                sec_partial["credits"] = bool(sec.get("partial"))
            elif "below zero" in sr:
                sec_partial["below_zero"] = bool(sec.get("partial"))

        cash = s.get("cash") if isinstance(s.get("cash"), dict) else None
        if cash:
            if cash.get("total") is not None:
                c_aliases = ["Cash", "Cash in the bank", "Cash total", "Total cash", "Bank total", "Total Checking/Savings"]
                if cash.get("total_label"):
                    c_aliases.append(cash["total_label"])
                emit(
                    cash.get("total"),
                    c_aliases,
                    True,
                    kind="bank_total",
                    temporal_kind="as_of",
                    temporal_key=as_of_tk,
                    account_role="bank_total",
                    account_path=(_norm(cash["total_label"]).removeprefix("total "),) if cash.get("total_label") else (),
                    merge_key="bank_total",
                    bs_side="assets",
                )
            else:
                for bl in cash.get("lines") or []:
                    if isinstance(bl, dict):
                        bname = str(bl.get("name") or bl.get("label") or "")
                        emit(
                            bl.get("balance") or bl.get("open_balance"),
                            [bname, "%s balance" % bname],
                            False,
                            kind="bank_line",
                            party=bname,
                            temporal_kind="as_of",
                            temporal_key=as_of_tk,
                            account_role="bank_line",
                            bs_side="assets",
                        )

        past_due_counts: dict = {}
        for g in s.get("bills") or []:
            if not isinstance(g, dict):
                continue
            vend = str(g.get("vendor") or "").strip()
            for b in g.get("bills") or []:
                if isinstance(b, dict) and b.get("past_due"):
                    pk = (_norm(vend), _norm(b.get("type") or "Bill"), _norm(b.get("number") or ""), _norm_iso_date(b.get("date") or ""), _money(b.get("open_balance")))
                    past_due_counts[pk] = past_due_counts.get(pk, 0) + 1

        seen_lists: set = set()
        bill_entries: list = []
        for r in s.get("rows") or []:
            if not isinstance(r, dict):
                continue
            rl = _norm(r.get("list") or "")
            if rl in ("cash in the bank", "bank account"):
                continue
            if rl == "bill to pay" or not rl:
                lkey = "bills"
            elif "received" in rl:
                lkey = "received"
            elif "no due date" in rl:
                lkey = "no_due"
            else:
                continue
            seen_lists.add(lkey)
            party = str(r.get("label") or r.get("name") or r.get("vendor") or "").strip()
            vals = r.get("values") if isinstance(r.get("values"), dict) else {}
            num = str(r.get("number") or vals.get("Num") or "").strip()
            bdate = str(r.get("bill_date") or r.get("date") or vals.get("Date") or "").strip()
            btype = str(r.get("type") or vals.get("Type") or "Bill").strip()
            ttype_norm = "bill" if "bill" in _norm(btype) or lkey != "received" else _norm(btype)
            aliases = [
                party,
                "%s (%s)" % (party, num) if num else "",
                ("%s %s" % (btype, num)).strip() if num else "",
                ("%s %s %s" % (party, btype, num)).strip() if num else "",
                "%s bill" % party if party else "",
                "%s open balance" % party if party else "",
            ]
            e_row = emit(
                r.get("open_balance"),
                aliases,
                False,
                kind="txn",
                txn_type=ttype_norm,
                number=num,
                party=party,
                txn_date=bdate,
                column="open_balance",
                temporal_kind="as_of",
                temporal_key=as_of_tk,
                account_role="ap_line",
                party_total=False,
                party_kind="vendor",
                is_txn_balance=True,
                cut_list_key=(read_id + ":" + lkey) if sec_partial.get(lkey) else "",
                ap_list=lkey,
            )
            if lkey == "bills" and e_row is not None:
                if "past_due" in r:
                    is_pd = bool(r.get("past_due"))
                else:
                    pk = (_norm(party), _norm(btype), _norm(num), _norm_iso_date(bdate), _money(r.get("open_balance")))
                    is_pd = past_due_counts.get(pk, 0) > 0
                    if is_pd:
                        past_due_counts[pk] -= 1
                bill_entries.append((e_row, is_pd))

        if "bills" not in seen_lists:
            for g in s.get("bills") or []:
                if not isinstance(g, dict):
                    continue
                vend = str(g.get("vendor") or "")
                for b in g.get("bills") or []:
                    if not isinstance(b, dict):
                        continue
                    num, bdate, btype = str(b.get("number") or ""), str(b.get("date") or ""), str(b.get("type") or "Bill")
                    e_row = emit(
                        b.get("open_balance"),
                        [vend, "%s (%s)" % (vend, num) if num else "", ("%s %s" % (btype, num)).strip() if num else "", "%s bill" % vend],
                        False,
                        kind="txn",
                        txn_type="bill",
                        number=num,
                        party=vend,
                        txn_date=bdate,
                        column="open_balance",
                        temporal_kind="as_of",
                        temporal_key=as_of_tk,
                        account_role="ap_line",
                        party_kind="vendor",
                        is_txn_balance=True,
                        cut_list_key=(read_id + ":bills") if sec_partial.get("bills") else "",
                        ap_list="bills",
                    )
                    if e_row is not None:
                        bill_entries.append((e_row, bool(b.get("past_due"))))
        if "received" not in seen_lists:
            for x in s.get("received_not_billed") or []:
                if isinstance(x, dict):
                    vend, num, xdate, xtype = str(x.get("name") or x.get("vendor") or ""), str(x.get("number") or ""), str(x.get("date") or ""), str(x.get("type") or "Item Receipt")
                    emit(
                        x.get("open_balance"),
                        [vend, ("%s %s" % (xtype, num)).strip() if num else "", "%s receipt" % vend],
                        False,
                        kind="txn",
                        txn_type=_norm(xtype),
                        number=num,
                        party=vend,
                        txn_date=xdate,
                        column="open_balance",
                        temporal_kind="as_of",
                        temporal_key=as_of_tk,
                        account_role="ap_line",
                        party_kind="vendor",
                        cut_list_key=(read_id + ":received") if sec_partial.get("received") else "",
                        ap_list="received",
                    )
        if "no_due" not in seen_lists:
            for x in s.get("no_due_date") or []:
                if isinstance(x, dict):
                    vals = x.get("values") if isinstance(x.get("values"), dict) else {}
                    vend, num, xdate, xtype = str(x.get("vendor") or ""), str(vals.get("Num") or ""), str(vals.get("Date") or ""), str(vals.get("Type") or "Bill")
                    emit(
                        x.get("open_balance"),
                        [vend, ("%s %s" % (xtype, num)).strip() if num else "", "%s (%s)" % (vend, num) if num else ""],
                        False,
                        kind="txn",
                        txn_type="bill",
                        number=num,
                        party=vend,
                        txn_date=xdate,
                        column="open_balance",
                        temporal_kind="as_of",
                        temporal_key=as_of_tk,
                        account_role="ap_line",
                        party_kind="vendor",
                        cut_list_key=(read_id + ":no_due") if sec_partial.get("no_due") else "",
                        ap_list="no_due",
                    )

        for c in s.get("credits") or []:
            if not isinstance(c, dict):
                continue
            ov = _money(c.get("open_amount"))
            if ov is None or ov >= 0:
                continue
            vend, num, cdate = str(c.get("vendor") or ""), str(c.get("number") or ""), str(c.get("date") or "")
            c_aliases = [
                vend,
                "%s credit" % vend if vend else "",
                "credit %s" % num if num else "",
                "Vendor credit %s" % num if num else "",
                "%s (%s)" % (vend, num) if (vend and num) else "",
                "%s credit %s" % (vend, num) if (vend and num) else "",
            ]
            emit(
                c.get("open_amount"),
                c_aliases,
                False,
                kind="vendor_credit",
                txn_type="vendor credit",
                number=num,
                party=vend,
                txn_date=cdate,
                column="open_amount",
                temporal_kind="as_of",
                temporal_key=as_of_tk,
                role="vendor_credit",
                account_role="ap_line",
                party_kind="vendor",
                cut_list_key=(read_id + ":credits") if sec_partial.get("credits") else "",
                ap_list="credits",
            )

        for bz in s.get("below_zero") or []:
            if not isinstance(bz, dict):
                continue
            amt_raw = bz.get("open_amount") if bz.get("open_amount") is not None else bz.get("open_balance")
            ov = _money(amt_raw)
            if ov is None or ov >= 0:
                continue
            vend = str(bz.get("vendor") or bz.get("name") or bz.get("label") or "").strip()
            btype = str(bz.get("type") or "Bill").strip()
            num = str(bz.get("number") or "").strip()
            bdate = str(bz.get("date") or bz.get("bill_date") or "").strip()
            bz_aliases = [
                vend,
                "%s (%s)" % (vend, num) if (vend and num) else "",
                ("%s %s" % (btype, num)).strip() if num else "",
                ("%s %s %s" % (vend, btype, num)).strip() if (vend and num) else "",
                "%s bill" % vend if vend else "",
                "%s open balance" % vend if vend else "",
                "%s %s" % (btype, bdate) if (btype and bdate) else "",
                "%s %s of %s" % (vend, btype, bdate) if (vend and btype and bdate) else "",
            ]
            emit(
                amt_raw,
                bz_aliases,
                False,
                kind="below_zero",
                txn_type=btype,
                number=num,
                party=vend,
                txn_date=bdate,
                column="open_balance",
                temporal_kind="as_of",
                temporal_key=as_of_tk,
                role="below_zero",
                account_role="ap_line",
                party_kind="vendor",
                cut_list_key=(read_id + ":below_zero") if sec_partial.get("below_zero") else "",
                ap_list="below_zero",
            )

        for wt in s.get("worked_out_totals") or []:
            if not isinstance(wt, dict):
                continue
            what = str(wt.get("what") or "").strip()
            wt_amt = wt.get("amount")
            wt_text = str(wt.get("text") or "").strip()
            wt_count = wt.get("count")
            targets = [e for e, pd in bill_entries if pd] if what == "past_due" else [e for e, _ in bill_entries]
            contains_ids = {_canon_id(ce, None) for ce in targets}
            if isinstance(wt.get("contains"), (list, tuple, set)):
                contains_ids.update(wt["contains"])
            wt_aliases = ["Bills total", "Bills due total"]
            if wt_text:
                wt_aliases.append(wt_text)
            if what == "past_due":
                wt_aliases += ["Past due bills total", "Overdue bills total", "Past due total"]
            elif what == "window":
                wt_aliases += ["Window bills total", "Bills in window total"]
            e_wt = emit(
                wt_amt,
                wt_aliases,
                True,
                kind="bills_total",
                txn_type=report_name or "Bills to pay",
                number=what,
                party=what or "bills_total",
                temporal_kind="as_of",
                temporal_key=as_of_tk,
                account_role="ap_worked_total",
                is_grand_total=False,
            )
            if e_wt is not None:
                e_wt["what"] = what
                e_wt["count"] = wt_count
                e_wt["contains"] = frozenset(contains_ids)

    def _record_aging_summary(self, tool: str, s: dict, read_id: str, report_name: str, emit) -> None:
        emit = self._aging_emit(emit)
        is_ar = tool == "who_owes_us"
        pkind = "customer" if is_ar else "vendor"
        b_kind = "customer_balance" if is_ar else "vendor_balance"
        l_role = "ar_line" if is_ar else "ap_line"
        t_role = "ar_total" if is_ar else "ap_total"
        sum_cut = (read_id + ":summary") if (s.get("partial") or s.get("read_cut")) else ""
        h = s.get("headline") if isinstance(s.get("headline"), dict) else None
        grand_names = ["Total"]
        if h and h.get("label"):
            grand_names += [h["label"], _drop_bracket(h["label"])]

        for ridx, r in enumerate(s.get("rows") or []):
            if not isinstance(r, dict):
                continue
            lab = str(r.get("label") or "")
            llow = _norm(lab)
            if r.get("kind") == "total" or llow == "total":
                emit(r.get("amount"), grand_names, True, kind=b_kind + "_total", txn_type=report_name, party=lab, temporal_kind="as_of", account_role=t_role, is_grand_total=True, merge_key="grand_total")
                continue
            emit(
                r.get("amount"),
                [lab, "%s total" % lab, "%s balance" % lab],
                False,
                kind=b_kind,
                party=lab,
                temporal_kind="as_of",
                account_role=l_role,
                account_path=(llow,),
                party_total=True,
                party_kind=pkind,
                cut_list_key=sum_cut,
                cut_row_key="row:%d" % ridx,
                merge_key="party:" + llow,
            )
            for jidx, j in enumerate(_jobs_and_own_line(r)):
                if isinstance(j, dict):
                    jlab = str(j.get("label") or "")
                    jfn = str(j.get("full_name") or ("%s:%s" % (lab, jlab)))
                    jpath = tuple(_norm(x) for x in jfn.split(":") if x)
                    emit(
                        j.get("total") if "total" in j else j.get("amount"),
                        [jfn, jlab, "%s (%s)" % (lab, jlab)],
                        False,
                        kind=b_kind + "_job",
                        party=lab,
                        temporal_kind="as_of",
                        account_role=l_role,
                        account_path=jpath,
                        party_total=False,
                        party_kind=pkind,
                        cut_list_key=sum_cut,
                        cut_row_key="row:%d:job:%d" % (ridx, jidx),
                        merge_key="job:" + _norm(jfn),
                    )
            vals = r.get("values")
            if isinstance(vals, dict):
                for col, cell in vals.items():
                    cn = _norm(col)
                    if cn == "total":
                        emit(cell, [lab, "%s (%s)" % (lab, col)], False, kind=b_kind, party=lab, temporal_kind="as_of", account_role=l_role, account_path=(llow,), party_total=True, party_kind=pkind, cut_list_key=sum_cut, cut_row_key="row:%d" % ridx, merge_key="party:" + llow)
                    else:
                        emit(cell, ["%s (%s)" % (lab, col)], False, kind=pkind + "_bucket", party=lab, column=col, temporal_kind="as_of", account_role=l_role, account_path=(llow, cn), party_total=False, party_kind=pkind, cut_list_key=sum_cut, cut_row_key="row:%d" % ridx, merge_key="bucket:" + llow + ":" + cn)

        for tidx, tp in enumerate(s.get("top") or []):
            if isinstance(tp, dict):
                tname = str(tp.get(pkind) or tp.get("label") or "")
                emit(tp.get("total"), [tname], False, kind=b_kind, party=tname, temporal_kind="as_of", account_role=l_role, account_path=(_norm(tname),), party_total=True, party_kind=pkind, cut_list_key=sum_cut, cut_row_key="top:%d" % tidx, merge_key="party:" + _norm(tname))

        ag_cols = s.get("aging_columns")
        if isinstance(ag_cols, dict):
            for col, cell in ag_cols.items():
                cn = _norm(col)
                if cn == "total":
                    emit(cell, grand_names, True, kind=t_role, txn_type=report_name, party="Total", temporal_kind="as_of", account_role=t_role, is_grand_total=True, merge_key="grand_total")
                else:
                    emit(cell, [col, "Total (%s)" % col], False, kind=pkind + "_bucket_total", txn_type=report_name, column=col, temporal_kind="as_of", account_role=l_role, merge_key="ag_col:" + cn)

        total = s.get("total")
        if isinstance(total, dict):
            total = total.get("value")
        emit(total, grand_names, True, kind=t_role, txn_type=report_name, party=(h or {}).get("label") or "Total", temporal_kind="as_of", account_role=t_role, is_grand_total=True, merge_key="grand_total")
        if h:
            emit(h.get("value"), grand_names, True, kind=t_role, txn_type=report_name, party=h.get("label") or "Total", temporal_kind="as_of", account_role=t_role, is_grand_total=True, merge_key="grand_total")

        if is_ar:
            ar_tk = _as_of_key(s.get("as_of"), s.get("report_dates"), s.get("period_label"))
            ag_groups = s.get("aging_groups")
            grp_items = []
            if isinstance(ag_groups, dict):
                grp_items = list(ag_groups.items())
            elif isinstance(ag_groups, list):
                for g in ag_groups:
                    if isinstance(g, dict) and g.get("what"):
                        grp_items.append((str(g["what"]), g))
            for what_raw, gval in grp_items:
                what = str(what_raw)
                if isinstance(gval, dict):
                    g_amt = gval.get("amount") if gval.get("amount") is not None else gval.get("total")
                    g_label = str(gval.get("label") or "").strip()
                    g_rows = gval.get("rows")
                    g_contains = gval.get("contains")
                else:
                    g_amt, g_label, g_rows, g_contains = gval, "", None, None
                c_ids: set = set(g_contains) if isinstance(g_contains, (list, tuple, set, frozenset)) else set()
                if isinstance(g_rows, list):
                    for gr in g_rows:
                        if not isinstance(gr, dict):
                            continue
                        gvals = gr.get("values") if isinstance(gr.get("values"), dict) else {}
                        gcname = str(gr.get("name") or gr.get("customer") or gvals.get("Name") or gr.get("label") or "").strip()
                        gnum = str(gr.get("number") or gr.get("num") or gvals.get("Num") or gvals.get("num") or "").strip()
                        gdate = str(gr.get("date") or gvals.get("Date") or gvals.get("date") or "").strip()
                        gtype = str(gr.get("type") or gr.get("txn_type") or gvals.get("Type") or gvals.get("type") or "Invoice").strip()
                        gamt_s = gr.get("open_balance") if gr.get("open_balance") is not None else (gvals.get("Open Balance") or gvals.get("Amount") or gr.get("amount"))
                        gv = _money(gamt_s)
                        if gv is not None:
                            tt = "invoice" if _norm(gtype) in ("", "invoice") else _norm(gtype)
                            gnames = {_norm(gcname)}
                            if ":" in gcname:
                                gnames.add(_norm(gcname.split(":", 1)[0]))
                            gdts = {_norm_iso_date(gdate)}
                            if gdate:
                                gdts.add("")
                            for gn_c in gnames:
                                for gd_c in gdts:
                                    c_ids.add((("txn", tt, _norm(gnum), gn_c, gd_c, _norm("open_balance"), gv), ar_tk, 0))
                grp_aliases = [what, "%s days" % what, "AR %s" % what, "A/R %s" % what, "%s aging" % what]
                if g_label:
                    grp_aliases.append(g_label)
                e_grp = emit(
                    g_amt,
                    grp_aliases,
                    False,
                    kind="aging_group",
                    txn_type=report_name,
                    party=what,
                    temporal_kind="as_of",
                    temporal_key=ar_tk,
                    account_role="ar_line",
                    party_kind="customer",
                    merge_key="aging_group:" + what,
                )
                if e_grp is not None:
                    e_grp["what"] = what
                    e_grp["contains"] = frozenset(c_ids)

            for c in s.get("aging_credits") or s.get("credits") or s.get("ar_credits") or []:
                if not isinstance(c, dict):
                    continue
                cvals = c.get("values") if isinstance(c.get("values"), dict) else {}
                cname = str(c.get("customer") or c.get("name") or cvals.get("Name") or c.get("label") or "").strip()
                ctype = str(c.get("type") or c.get("txn_type") or cvals.get("Type") or "Credit Memo").strip()
                cnum = str(c.get("number") or c.get("num") or cvals.get("Num") or "").strip()
                cdate = str(c.get("date") or cvals.get("Date") or "").strip()
                camt = c.get("open_balance") if c.get("open_balance") is not None else (c.get("open_amount") if c.get("open_amount") is not None else c.get("amount"))
                cv = _money(camt)
                if cv is None:
                    continue
                c_aliases = [
                    cname,
                    "%s (%s)" % (cname, cnum) if (cname and cnum) else "",
                    ("%s %s" % (ctype, cnum)).strip() if cnum else "",
                    ("%s %s %s" % (cname, ctype, cnum)).strip() if (cname and cnum) else "",
                    "%s %s" % (ctype, cdate) if (ctype and cdate) else "",
                    "%s %s of %s" % (cname, ctype, cdate) if (cname and ctype and cdate) else "",
                    "%s of %s" % (ctype, cdate) if (ctype and cdate) else "",
                ]
                emit(
                    camt,
                    c_aliases,
                    False,
                    kind="below_zero",
                    txn_type=ctype,
                    number=cnum,
                    party=cname,
                    txn_date=cdate,
                    column="open_balance",
                    temporal_kind="as_of",
                    temporal_key=ar_tk,
                    role="below_zero",
                    account_role="ar_line",
                    party_kind="customer",
                )

            oic = s.get("open_invoice_count")
            if oic is not None and not isinstance(oic, bool):
                emit(
                    str(oic),
                    ["open_invoice_count", "open invoice count", "open invoices"],
                    False,
                    kind="open_invoice_count",
                    party="open_invoice_count",
                    temporal_kind="as_of",
                    temporal_key=ar_tk,
                    account_role="",
                    party_kind="customer",
                )

        due = s.get("due_dates")
        if not is_ar and isinstance(due, dict) and due.get("verdict") == "read":
            due_tk = _as_of_key(due.get("as_of"), s.get("report_dates"))
            overdue_entries: list = []
            for key in ("overdue", "received", "other"):
                ap_lkey = "owe_overdue" if key == "overdue" else ("received" if key == "received" else "other")
                cut_key = (read_id + ":due_" + key) if due.get(key + "_more") else ""
                for item in due.get(key) or []:
                    if not isinstance(item, dict):
                        continue
                    vend = str(item.get("vendor") or "")
                    vals = item.get("values") if isinstance(item.get("values"), dict) else {}
                    vtype = str(vals.get("Type") or ("Bill" if key == "overdue" else "")).strip()
                    num = str(vals.get("Num") or "").strip()
                    dt = str(vals.get("Date") or item.get("date") or "").strip()
                    amt = _money(item.get("open_balance"))
                    is_credit = _norm(vtype) in ("bill credit", "credit")
                    is_below_zero = (not is_credit) and (amt is not None and amt < 0)
                    aliases = [vend, "%s (%s)" % (vend, num) if num else "", ("%s %s" % (vtype, num)).strip() if num else "", ("%s %s %s" % (vend, vtype, num)).strip() if num else ""]
                    if is_credit:
                        aliases += ["%s credit" % vend, "Vendor credit %s" % num if num else ""]
                        emit(
                            item.get("open_balance"),
                            aliases,
                            False,
                            kind="vendor_credit",
                            txn_type="vendor credit",
                            number=num,
                            party=vend,
                            txn_date=dt,
                            column="open_amount",
                            temporal_kind="as_of",
                            temporal_key=due_tk,
                            role="vendor_credit",
                            account_role="ap_line",
                            party_kind="vendor",
                            cut_list_key=cut_key,
                            ap_list="credits",
                        )
                    elif is_below_zero:
                        btype_raw = vtype or ("Bill" if key == "overdue" else "Transaction")
                        bz_aliases = aliases + [
                            "%s %s" % (btype_raw, dt) if (btype_raw and dt) else "",
                            "%s %s of %s" % (vend, btype_raw, dt) if (vend and btype_raw and dt) else "",
                        ]
                        emit(
                            item.get("open_balance"),
                            bz_aliases,
                            False,
                            kind="below_zero",
                            txn_type=btype_raw,
                            number=num,
                            party=vend,
                            txn_date=dt,
                            column="open_balance",
                            temporal_kind="as_of",
                            temporal_key=due_tk,
                            role="below_zero",
                            account_role="ap_line",
                            party_kind="vendor",
                            cut_list_key=cut_key,
                            ap_list="below_zero",
                        )
                    else:
                        e_row = emit(
                            item.get("open_balance"),
                            aliases,
                            False,
                            kind="txn",
                            txn_type="bill" if _norm(vtype) == "bill" else _norm(vtype),
                            number=num,
                            party=vend,
                            txn_date=dt,
                            column="open_balance",
                            temporal_kind="as_of",
                            temporal_key=due_tk,
                            account_role="ap_line",
                            party_kind="vendor",
                            is_txn_balance=True,
                            cut_list_key=cut_key,
                            ap_list=ap_lkey,
                        )
                        if key == "overdue" and e_row is not None:
                            overdue_entries.append(e_row)
            wt_list = list(s.get("worked_out_totals") or []) + list(due.get("worked_out_totals") or [])
            for wt in wt_list:
                if not isinstance(wt, dict):
                    continue
                what = str(wt.get("what") or "overdue").strip()
                wt_amt = wt.get("amount")
                wt_text = str(wt.get("text") or "").strip()
                wt_count = wt.get("count")
                contains_ids = {_canon_id(ce, None) for ce in overdue_entries}
                if isinstance(wt.get("contains"), (list, tuple, set)):
                    contains_ids.update(wt["contains"])
                wt_aliases = ["Bills total", "Bills due total", "Overdue bills total", "Past due bills total"]
                if wt_text:
                    wt_aliases.append(wt_text)
                e_wt = emit(
                    wt_amt,
                    wt_aliases,
                    True,
                    kind="bills_total",
                    txn_type=report_name or "A/P Aging Summary",
                    number=what,
                    party=what or "overdue",
                    temporal_kind="as_of",
                    temporal_key=due_tk,
                    account_role="ap_worked_total",
                    is_grand_total=False,
                )
                if e_wt is not None:
                    e_wt["what"] = what
                    e_wt["count"] = wt_count
                    e_wt["contains"] = frozenset(contains_ids)

    @staticmethod
    def _aging_emit(emit):
        def _emit(*args, **kwargs):
            kwargs["basis"] = ""
            return emit(*args, **kwargs)
        return _emit

    def _record_late_customers(self, s: dict, read_id: str, report_name: str, emit) -> None:
        emit = self._aging_emit(emit)
        due = s.get("due_dates") if isinstance(s.get("due_dates"), dict) else {}
        tk = _as_of_key(due.get("as_of"), s.get("report_dates"), s.get("period_label"))
        h = s.get("headline") if isinstance(s.get("headline"), dict) else None
        grand_names = ["Total"]
        if h and h.get("label"):
            grand_names += [h["label"], _drop_bracket(h["label"])]
        cust_cut = (read_id + ":customers") if (s.get("partial") or s.get("customers_more") or s.get("read_cut")) else ""

        for r in s.get("rows") or []:
            if not isinstance(r, dict):
                continue
            cname = str(r.get("label") or "")
            emit(
                r.get("amount"),
                [cname, "%s total" % cname],
                False,
                kind="customer_balance",
                party=cname,
                temporal_kind="as_of",
                temporal_key=tk,
                account_role="ar_line",
                account_path=(_norm(cname),),
                party_total=True,
                party_kind="customer",
                cut_list_key=cust_cut,
                merge_key="party:" + _norm(cname),
            )

        for ci, c in enumerate(s.get("customers") or []):
            if not isinstance(c, dict):
                continue
            cname = str(c.get("name") or "")
            if c.get("customer_total") is not None:
                emit(
                    c.get("customer_total"),
                    [cname, "%s total" % cname],
                    False,
                    kind="customer_balance",
                    party=cname,
                    temporal_kind="as_of",
                    temporal_key=tk,
                    account_role="ar_line",
                    account_path=(_norm(cname),),
                    party_total=True,
                    party_kind="customer",
                    cut_list_key=cust_cut,
                    merge_key="party:" + _norm(cname),
                )
            inv_cut = (read_id + ":late_inv:%d" % ci) if c.get("late_invoices_more") else ""
            for inv in c.get("late_invoices") or []:
                if not isinstance(inv, dict):
                    continue
                vals = inv.get("values") if isinstance(inv.get("values"), dict) else {}
                num, dt, itype = str(vals.get("Num") or ""), str(vals.get("Date") or ""), str(vals.get("Type") or "Invoice")
                emit(
                    inv.get("open_balance"),
                    [cname, "%s %s" % (itype, num) if num else "", "%s (%s)" % (cname, num) if num else "", "%s %s %s" % (cname, itype, num) if num else ""],
                    False,
                    kind="txn",
                    txn_type=_norm(itype) or "invoice",
                    number=num,
                    party=cname,
                    txn_date=dt,
                    column="open_balance",
                    temporal_kind="as_of",
                    temporal_key=tk,
                    account_role="ar_line",
                    party_kind="customer",
                    is_txn_balance=True,
                    cut_list_key=inv_cut,
                    merge_key="inv:%s:%s:%s" % (_norm(cname), _norm(num), _norm_iso_date(dt)),
                )

        o60_cut = (read_id + ":over_60") if s.get("over_60_more") else ""
        for oi, oc in enumerate(s.get("over_60_customers") or []):
            if not isinstance(oc, dict):
                continue
            cname = str(oc.get("name") or "")
            if oc.get("customer_total") is not None:
                emit(
                    oc.get("customer_total"),
                    [cname, "%s total" % cname],
                    False,
                    kind="customer_balance",
                    party=cname,
                    temporal_kind="as_of",
                    temporal_key=tk,
                    account_role="ar_line",
                    account_path=(_norm(cname),),
                    party_total=True,
                    party_kind="customer",
                    cut_list_key=o60_cut,
                    merge_key="party:" + _norm(cname),
                )
            oinv_cut = (read_id + ":over_60_inv:%d" % oi) if oc.get("over_60_invoices_more") else ""
            for inv in oc.get("over_60_invoices") or []:
                if not isinstance(inv, dict):
                    continue
                vals = inv.get("values") if isinstance(inv.get("values"), dict) else {}
                num, dt, itype = str(vals.get("Num") or ""), str(vals.get("Date") or ""), str(vals.get("Type") or "Invoice")
                emit(
                    inv.get("open_balance"),
                    [cname, "%s %s" % (itype, num) if num else "", "%s (%s)" % (cname, num) if num else ""],
                    False,
                    kind="txn",
                    txn_type=_norm(itype) or "invoice",
                    number=num,
                    party=cname,
                    txn_date=dt,
                    column="open_balance",
                    temporal_kind="as_of",
                    temporal_key=tk,
                    account_role="ar_line",
                    party_kind="customer",
                    is_txn_balance=True,
                    cut_list_key=oinv_cut,
                    merge_key="inv:%s:%s:%s" % (_norm(cname), _norm(num), _norm_iso_date(dt)),
                )

        nodue_cut = (read_id + ":no_due_date") if s.get("no_due_date_more") else ""
        for item in s.get("no_due_date") or []:
            if not isinstance(item, dict):
                continue
            cname = str(item.get("customer") or "")
            vals = item.get("values") if isinstance(item.get("values"), dict) else {}
            num, dt, itype = str(vals.get("Num") or ""), str(vals.get("Date") or ""), str(vals.get("Type") or "Invoice")
            emit(
                item.get("open_balance"),
                [cname, "%s %s" % (itype, num) if num else "", "%s (%s)" % (cname, num) if num else ""],
                False,
                kind="txn",
                txn_type=_norm(itype) or "invoice",
                number=num,
                party=cname,
                txn_date=dt,
                column="open_balance",
                temporal_kind="as_of",
                temporal_key=tk,
                account_role="ar_line",
                party_kind="customer",
                is_txn_balance=True,
                cut_list_key=nodue_cut,
                merge_key="inv:%s:%s:%s" % (_norm(cname), _norm(num), _norm_iso_date(dt)),
            )

        o30_cut = (read_id + ":over_30") if s.get("over_30_more") else ""
        for inv in s.get("over_30_invoices") or []:
            if not isinstance(inv, dict):
                continue
            cname = str(inv.get("customer") or inv.get("name") or "").strip()
            vals = inv.get("values") if isinstance(inv.get("values"), dict) else {}
            num = str(inv.get("number") or vals.get("num") or vals.get("Num") or "").strip()
            dt = str(inv.get("date") or vals.get("date") or vals.get("Date") or "").strip()
            itype = str(inv.get("type") or vals.get("type") or vals.get("Type") or "Invoice").strip()
            amt_val = inv.get("open_balance") if inv.get("open_balance") is not None else inv.get("amount")
            emit(
                amt_val,
                [cname, "%s %s" % (itype, num) if num else "", "%s (%s)" % (cname, num) if (cname and num) else "", "%s %s %s" % (cname, itype, num) if (cname and num) else ""],
                False,
                kind="txn",
                txn_type=_norm(itype) or "invoice",
                number=num,
                party=cname,
                txn_date=dt,
                column="open_balance",
                temporal_kind="as_of",
                temporal_key=tk,
                account_role="ar_line",
                party_kind="customer",
                is_txn_balance=True,
                cut_list_key=o30_cut,
                merge_key="inv:%s:%s:%s" % (_norm(cname), _norm(num), _norm_iso_date(dt)),
            )

        oic = s.get("open_invoice_count")
        if oic is not None and not isinstance(oic, bool):
            emit(
                str(oic),
                ["open_invoice_count", "open invoice count", "open invoices"],
                False,
                kind="open_invoice_count",
                party="open_invoice_count",
                temporal_kind="as_of",
                temporal_key=tk,
                account_role="",
                party_kind="customer",
            )

        total = s.get("total")
        if isinstance(total, dict):
            total = total.get("value")
        emit(total, grand_names, True, kind="ar_total", txn_type=report_name, party=(h or {}).get("label") or "Total", temporal_kind="as_of", temporal_key=tk, account_role="ar_total", is_grand_total=True, merge_key="grand_total")
        if h:
            emit(h.get("value"), grand_names, True, kind="ar_total", txn_type=report_name, party=h.get("label") or "Total", temporal_kind="as_of", temporal_key=tk, account_role="ar_total", is_grand_total=True, merge_key="grand_total")

    def _record_look_up_customer(self, s: dict, read_id: str, emit) -> None:
        cut_key = (read_id + ":rows") if (s.get("partial") or s.get("read_cut")) else ""
        for r in s.get("rows") or []:
            if not isinstance(r, dict) or "balance" not in r:
                continue
            cname = str(r.get("name") or "")
            emit(
                r.get("balance"),
                [cname, "%s balance" % cname, "%s (balance)" % cname],
                False,
                kind="customer_balance",
                party=cname,
                temporal_kind="as_of",
                temporal_key=("as_of_unresolved",),
                is_live_lookup=True,
                account_role="ar_line",
                account_path=(_norm(cname),),
                party_total=True,
                party_kind="customer",
                cut_list_key=cut_key,
            )

    def _record_list_lookup(self, s: dict, read_id: str, report_name: str, emit) -> None:
        cut_key = (read_id + ":rows") if (s.get("partial") or s.get("read_cut")) else ""
        rep_low = _norm(report_name)
        for r in s.get("rows") or []:
            if not isinstance(r, dict) or "balance" not in r:
                continue
            name = str(r.get("name") or "")
            is_job = ":" in name
            apath = tuple(_norm(x) for x in name.split(":") if x)
            if "customer" in rep_low:
                emit(
                    r.get("balance"),
                    [name, "%s balance" % name, "%s (balance)" % name],
                    False,
                    kind="customer_balance" if not is_job else "customer_balance_job",
                    party=name.split(":", 1)[0] if is_job else name,
                    temporal_kind="as_of",
                    temporal_key=("as_of_unresolved",),
                    is_live_lookup=True,
                    account_role="ar_line",
                    account_path=apath,
                    party_total=not is_job,
                    party_kind="customer",
                    cut_list_key=cut_key,
                )
            elif "vendor" in rep_low:
                emit(
                    r.get("balance"),
                    [name, "%s balance" % name, "%s (balance)" % name],
                    False,
                    kind="vendor_balance",
                    party=name,
                    temporal_kind="as_of",
                    temporal_key=("as_of_unresolved",),
                    is_live_lookup=True,
                    account_role="ap_line",
                    account_path=apath,
                    party_total=True,
                    party_kind="vendor",
                    cut_list_key=cut_key,
                )
            elif "account" in rep_low:
                atype = _norm(r.get("type") or "").replace(" ", "")
                arole = {
                    "bank": "bank_line",
                    "accountsreceivable": "ar_total",
                    "accountspayable": "ap_total",
                    "creditcard": "cc_line",
                }.get(atype, "")
                emit(
                    r.get("balance"),
                    [name, "%s balance" % name, "%s (balance)" % name],
                    False,
                    kind="account_balance",
                    party=name,
                    temporal_kind="as_of",
                    temporal_key=("as_of_unresolved",),
                    is_live_lookup=True,
                    account_role=arole,
                    account_path=apath,
                    cut_list_key=cut_key,
                )

    def _record_transactions(self, tool: str, s: dict, cols: set, read_id: str, report_name: str, emit) -> None:
        if s.get("scope_guard"):
            return
        rows = s.get("rows") or []
        rep_low = _norm(report_name)
        status_top = _norm(s.get("status") or "")
        part_cut = bool(s.get("partial") or s.get("read_cut"))
        by_item = "line_places" in s
        if by_item:
            invoices: dict = {}
            for place, r in zip(s["line_places"], rows):
                own = {"type": r["type"], **{k: r.get(k) for k in ("number", "date", "name")}}
                invoices.setdefault(tuple(own.values()), {**own, "lines": []})["lines"].append({"line": place, "unpaid": {"unpaid", "applied", "pending"} & set(_LOWER_WORD.findall(str(r.get("status") or "").lower())) in ({"unpaid"}, {"applied"}), **{k: r[k] for k in ("item", "description", "quantity", "rate", "amount") if r.get(k)}, **(r.get("on_line") or {})})
            rows = list(invoices.values())

        is_charged = rep_low == "charges by document"
        unpaid_rows = set(s.get("_unpaid_rows") or ()) if is_charged else set()
        if rep_low == "deposits" or not by_item and not is_charged and any(isinstance(r, dict) and (_norm(r.get("type")) == "deposit" and ("lines" in r or "deposit_to" in r) or tool != "get_transaction" and _norm(r.get("type")) == "sales receipt" and ("deposit_to" in r or "account" in r)) for r in rows):
            per_tk = _period_key_from_str(s.get("report_dates"), s.get("period_label"))
            hdr_cut = (read_id + ":rows") if (tool == "find_transactions" and part_cut) else ""
            lines_cut = (read_id + ":lines") if (tool == "get_transaction" and part_cut) else ""
            dep_seen: dict = {}
            for idx, r in enumerate(rows):
                if not isinstance(r, dict):
                    continue
                tgrp = "%s:dep:%d" % (read_id, idx)
                rtype, rnum, rdate, rname = str(r.get("type") or "deposit"), str(r.get("number") or ""), str(r.get("date") or ""), str(r.get("name") or r.get("deposit_to") or "")
                r_acct = str(r.get("account") or r.get("deposit_to") or "")
                r_apath = tuple(_norm(p) for p in r_acct.split(":") if p.strip())
                hdesc = ("%s %s" % (rtype, rnum)).strip() if rnum else ("%s %s" % (rtype, rdate)).strip()
                lines = r.get("lines") if isinstance(r.get("lines"), list) else []
                has_lines = len(lines) > 0
                h_aliases = [hdesc, ("%s %s" % (hdesc, r_acct)).strip() if r_acct else "", rname, "%s %s" % (rtype, rname) if rname else "", "%s amount" % hdesc, "Deposit" if tool == "get_transaction" else "", "Deposit total" if has_lines else "", rtype]
                hdr = emit(
                    r.get("amount"),
                    h_aliases,
                    False,
                    kind="deposit_header",
                    txn_type=_norm(rtype),
                    number=rnum,
                    party=rname,
                    txn_date=rdate,
                    column="amount",
                    temporal_kind="period",
                    temporal_key=per_tk,
                    role="deposit_total" if has_lines else "",
                    account_path=r_apath,
                    is_txn_header=True,
                    txn_group=tgrp,
                    cut_list_key=hdr_cut,
                )
                if hdr is not None:
                    f7 = (_norm(rtype), _norm(rnum), _norm_iso_date(rdate), "amount", hdr["value"],
                          _bank_key(r.get("account") or r.get("deposit_to")), _norm(r.get("name")))
                    k7 = dep_seen.get(f7, 0)
                    dep_seen[f7] = k7 + 1
                    hdr["dep_row"] = f7 + (k7,)
                ln_seen: dict = {}
                for lidx, ln in enumerate(lines):
                    if not isinstance(ln, dict):
                        continue
                    l_name = str(ln.get("name") or ln.get("item") or ln.get("account") or "")
                    l_desc = str(ln.get("description") or "")
                    l_type = str(ln.get("type") or "")
                    l_num = str(ln.get("number") or "")
                    l_date = str(ln.get("date") or "")
                    l_aliases = [
                        l_name,
                        l_desc,
                        ("%s %s" % (l_type, l_num)).strip() if (l_type or l_num) else "",
                        ("%s %s %s" % (l_name, l_type, l_num)).strip() if (l_name and (l_type or l_num)) else "",
                        str(ln.get("account") or ""),
                    ]
                    ln_e = emit(
                        ln.get("amount"),
                        l_aliases,
                        False,
                        kind="deposit_line",
                        txn_type=_norm(l_type or "deposit line"),
                        number=l_num,
                        party=l_name or l_desc,
                        txn_date=l_date or rdate,
                        column="line_%d" % lidx if not (l_name or l_num) else "amount",
                        temporal_kind="period",
                        temporal_key=per_tk,
                        role="deposit_line",
                        is_txn_line=True,
                        txn_group=tgrp,
                        cut_list_key=lines_cut,
                    )
                    if ln_e is not None and hdr is not None and hdr.get("dep_row"):
                        lk = ln_e["id_base"]
                        ln_e["parent_row"] = hdr["dep_row"]
                        ln_e["parent_k"] = ln_seen.get(lk, 0)
                        ln_seen[lk] = ln_e["parent_k"] + 1
            return

        if rep_low == "purchase orders" and status_top == "open":
            po_tk = _as_of_key(s.get("report_dates")) if _parse_as_of(s.get("report_dates")) is not None else ("as_of_unresolved",)
            is_live = _parse_as_of(s.get("report_dates")) is None
            po_cut = (read_id + ":rows") if part_cut else ""
            for idx, r in enumerate(rows):
                if not isinstance(r, dict):
                    continue
                tgrp = "%s:po:%d" % (read_id, idx)
                num, pdate, name, ptype = str(r.get("number") or ""), str(r.get("date") or ""), str(r.get("name") or ""), str(r.get("type") or "Purchase Order")
                bdesc = ("%s %s" % (ptype, num)).strip() if num else ptype
                has_both = "amount" in r and "open_balance" in r
                if "open_balance" in r:
                    po_bal_aliases = [bdesc, "%s %s" % (name, bdesc), "%s (%s)" % (name, num) if num else "", "%s (open balance)" % bdesc, "%s open balance" % name]
                    if _norm(ptype) == "purchase order":
                        po_bal_aliases.append(ptype)
                    emit(
                        r.get("open_balance"),
                        po_bal_aliases,
                        False,
                        kind="txn",
                        txn_type="purchase order",
                        number=num,
                        party=name,
                        txn_date=pdate,
                        column="open_balance",
                        temporal_kind="as_of",
                        temporal_key=po_tk,
                        is_live_lookup=is_live,
                        party_kind="vendor",
                        is_txn_balance=True,
                        txn_group=tgrp,
                        cut_list_key=po_cut,
                    )
                if "amount" in r:
                    amt_aliases = ["%s (amount)" % bdesc, "%s %s (amount)" % (name, bdesc), "%s amount" % bdesc]
                    if not has_both:
                        amt_aliases += [bdesc, name]
                        if _norm(ptype) == "purchase order":
                            amt_aliases.append(ptype)
                    emit(
                        r.get("amount"),
                        amt_aliases,
                        False,
                        kind="txn",
                        txn_type="purchase order",
                        number=num,
                        party=name,
                        txn_date=pdate,
                        column="amount",
                        temporal_kind="as_of",
                        temporal_key=po_tk,
                        is_live_lookup=is_live,
                        party_kind="vendor",
                        is_txn_header=True,
                        txn_group=tgrp,
                        cut_list_key=po_cut,
                    )
            tr = s.get("total_row")
            if isinstance(tr, dict) and isinstance(tr.get("values"), dict):
                tlab = tr.get("label") or "Total"
                for col, cell in tr["values"].items():
                    emit(cell, ["%s (%s)" % (tlab, col), "Total (%s)" % col, "Total %s" % col], True, kind="po_total", txn_type=report_name, party=tlab, column=col, temporal_kind="as_of", temporal_key=po_tk, is_live_lookup=is_live)
            return

        hdr_cut = (read_id + ":rows") if (tool == "find_transactions" and part_cut) else ""
        lines_cut = (read_id + ":lines") if ((tool == "get_transaction" or by_item) and part_cut) else ""
        per_tk = _period_key_from_str(s.get("report_dates"), s.get("period_label"))
        explicit_asof = _parse_as_of(s.get("report_dates"))

        for idx, r in enumerate(rows):
            if not isinstance(r, dict):
                continue
            tgrp = "%s:txn:%d" % (read_id, idx)
            rtype = str(r.get("type") or "")
            ttype_norm = _norm(rtype) or "transaction"
            num = str(r.get("number") or "")
            tdate = str(r.get("date") or "")
            party = str(r.get("name") or "")
            tokens = set(_LOWER_WORD.findall(str(r.get("status") or "").lower()))
            if "payment" in ttype_norm or "receipt" in ttype_norm:
                row_tkind = "period"
            elif tokens & {"open", "unpaid", "applied"}:
                row_tkind = "as_of"
            elif tokens & {"paid", "closed", "invoiced", "received", "inactive"}:
                row_tkind = "period"
            elif status_top in ("open", "unpaid"):
                row_tkind = "as_of"
            else:
                row_tkind = "period"

            if row_tkind == "as_of":
                row_tk = ("as_of", explicit_asof) if explicit_asof is not None else ("as_of_unresolved",)
                row_live = explicit_asof is None
            else:
                row_tk = per_tk
                row_live = False

            pkind = "vendor" if ttype_norm in ("bill", "purchase order") else "customer"
            bdesc = ("%s %s" % (rtype, num)).strip() if num else rtype
            has_bal = "balance" in r and _money(r.get("balance")) is not None
            has_lines = isinstance(r.get("lines"), list) and len(r["lines"]) > 0
            before = len(self.entries)
            whole_read = "" if (tool == "get_transaction" or by_item or is_charged) else read_id

            if has_bal:
                arole = "ar_line" if (ttype_norm == "invoice" and row_tkind == "as_of") else ""
                b_aliases = [
                    bdesc,
                    "%s %s" % (party, bdesc) if party else "",
                    "%s (%s)" % (party, num) if (party and num) else "",
                    "%s (balance)" % bdesc,
                    "%s (open balance)" % bdesc,
                    "%s balance" % party if party else "",
                    party,
                ]
                emit(
                    r.get("balance"),
                    b_aliases,
                    False,
                    kind="txn",
                    txn_type=ttype_norm,
                    number=num,
                    party=party,
                    txn_date=tdate,
                    column="open_balance",
                    temporal_kind=row_tkind,
                    temporal_key=row_tk,
                    is_live_lookup=row_live,
                    account_role=arole,
                    party_kind=pkind,
                    is_txn_balance=True,
                    txn_group=tgrp,
                    cut_list_key=hdr_cut,
                )

            t_hdr = None
            amount = r.get("total") or r.get("amount")
            if amount is not None and str(amount).strip():
                is_open_bill_amt = ttype_norm == "bill" and row_tkind == "as_of" and not has_bal
                col_key = "open_balance" if is_open_bill_amt else "amount"
                arole = "ap_line" if is_open_bill_amt else ""
                if has_bal:
                    a_aliases = [
                        "%s (total)" % bdesc,
                        "%s (amount)" % bdesc,
                        "%s %s (total)" % (party, bdesc) if party else "",
                        "%s %s (amount)" % (party, bdesc) if party else "",
                        "%s (%s) amount" % (party, num) if (party and num) else "",
                    ]
                    if num and _money(amount) != _money(r.get("balance")):
                        a_aliases += [bdesc, "%s %s" % (party, bdesc), "%s (%s)" % (party, num)]
                else:
                    a_aliases = [
                        bdesc,
                        "%s %s" % (party, bdesc) if party else "",
                        "%s (%s)" % (party, num) if (party and num) else "",
                        "%s (amount)" % bdesc,
                        "%s (total)" % bdesc if "total" in r else "",
                        "%s open balance" % party if is_open_bill_amt and party else "",
                        party,
                    ]
                r1 = tool == "find_transactions" and status_top == "all" and ttype_norm == "invoice" and not is_open_bill_amt
                t_hdr = emit(
                    amount,
                    a_aliases,
                    False,
                    kind="txn",
                    txn_type=ttype_norm,
                    number=num,
                    party=party,
                    txn_date=tdate,
                    column=col_key,
                    temporal_kind="period" if r1 else row_tkind,
                    temporal_key=per_tk if r1 else row_tk,
                    is_live_lookup=False if r1 else row_live,
                    account_role=arole,
                    party_kind=pkind,
                    is_txn_header=(not is_open_bill_amt or has_lines),
                    is_txn_balance=is_open_bill_amt,
                    txn_group=tgrp,
                    cut_list_key=hdr_cut,
                    pending="pending" in tokens,
                )

            for sub_key, sub_lab in (("applied_amount", "applied amount"), ("invoiced_amount", "invoiced amount"), ("subtotal", "subtotal"), ("sales_tax_total", "sales tax"), ("unused_amount", "unused"), ("credit_remaining", "credit remaining")):
                if r.get(sub_key) is not None and str(r.get(sub_key)).strip():
                    in_list = sub_key in ("subtotal", "sales_tax_total") and tool == "find_transactions" and status_top == "all" and ttype_norm == "invoice"
                    emit(
                        r.get(sub_key),
                        ["%s (%s)" % (bdesc, sub_lab), "%s %s (%s)" % (party, bdesc, sub_lab) if party else ""],
                        False,
                        kind="txn",
                        txn_type=ttype_norm,
                        number=num,
                        party=party,
                        txn_date=tdate,
                        column=sub_key,
                        temporal_kind="period" if in_list else row_tkind,
                        temporal_key=per_tk if in_list else row_tk,
                        is_live_lookup=False if in_list else row_live,
                        is_txn_header=sub_key == "subtotal",
                        party_kind=pkind,
                        txn_group=tgrp,
                        cut_list_key=hdr_cut,
                        pending="pending" in tokens,
                    )
            inv_list = r.get("invoiced_amounts")
            if isinstance(inv_list, list):
                for inv_idx, inv_val in enumerate(inv_list):
                    if inv_val is not None and str(inv_val).strip():
                        emit(
                            inv_val,
                            [
                                "%s (invoiced amount %d)" % (bdesc, inv_idx + 1),
                                "%s (invoiced amount)" % bdesc,
                                "%s %s (invoiced amount %d)" % (party, bdesc, inv_idx + 1) if party else "",
                                "%s %s (invoiced amount)" % (party, bdesc) if party else "",
                            ],
                            False,
                            kind="txn",
                            txn_type=ttype_norm,
                            number=num,
                            party=party,
                            txn_date=tdate,
                            column="invoiced_amount_%d" % inv_idx,
                            temporal_kind=row_tkind,
                            temporal_key=row_tk,
                            is_live_lookup=row_live,
                            party_kind=pkind,
                            txn_group=tgrp,
                            cut_list_key=hdr_cut,
                        )
            owes, tax, net, whole = (_money(r.get(k)) for k in ("balance", "sales_tax_total", "subtotal", "total"))
            billed = [_money(x) for x in [r.get("invoiced_amount"), *(inv_list if isinstance(inv_list, list) else [])]]
            for e in self.entries[before:]:
                if e is t_hdr and is_open_bill_amt:
                    e.update(col_norm="amount", is_txn_balance=False, is_txn_header=True)
                e.update(whole=whole if whole is not None else _money(amount), net=net if net is not None else _money(amount), tax=tax, invoiced=tuple(x for x in billed if x), applied_to=str(r.get("applied_to") or ""), waits="pending" in tokens, unused=_money(r.get("unused_amount") or r.get("credit_remaining")),
                         open_read=owes if owes is not None else Decimal(0) if "paid" in tokens else None)

            if has_lines:
                t_row = ("txn", t_hdr["id_base"], t_hdr["dup_ordinal"]) if t_hdr is not None else None
                row_unpaid_inv = ttype_norm == "invoice" and (tokens & {"unpaid", "applied", "pending"}) in ({"unpaid"}, {"applied"})
                for lidx, ln in enumerate(r["lines"]):
                    if not isinstance(ln, dict) or not ("amount" in ln or "rate" in ln):
                        continue
                    lidx = ln.get("line", lidx + 1) - 1
                    taxed = str(ln.get("sales_tax") or next((v for k, v in (r.get("sales_tax_on_lines") or {}).get("by_line", {}).items() if k.startswith("line %d," % (lidx + 1))), "")).strip()
                    if taxed == "none":
                        ln_tax, ln_tax_exact, ln_basis = Decimal(0), Decimal(0), "tax_free_line"
                    elif taxed.endswith(" percent") and taxed[:1].isdigit():
                        ln_tax, ln_tax_exact, ln_basis = Decimal(taxed.split()[0]), None, "before_tax"
                    elif "(whole document tax)" in taxed:
                        ln_tax, ln_tax_exact, ln_basis = None, _money(taxed.split()[0]), "before_tax"
                    else:
                        ln_tax, ln_tax_exact, ln_basis = None, None, ("before_tax" if pkind == "customer" else "neutral")
                    it = str(ln.get("item") or "")
                    ds = str(ln.get("description") or "")
                    ln_label = it or ds or ("line %d" % (lidx + 1))
                    tl_e = emit(
                        ln.get("amount"),
                        [ln_label, it, ds, "%s (%s)" % (bdesc, ln_label)],
                        False,
                        kind="txn_line",
                        txn_type=ttype_norm,
                        number=num,
                        party=party or ln_label,
                        txn_date=tdate,
                        column="line_%d_%s" % (lidx, _norm(ln_label)),
                        temporal_kind=row_tkind,
                        temporal_key=row_tk,
                        is_live_lookup=row_live,
                        party_kind=pkind,
                        is_txn_line=True,
                        txn_group=tgrp,
                        cut_list_key=lines_cut,
                        cut_row_key="%s:%d" % (tgrp, lidx),
                        tax_basis=ln_basis,
                    )
                    if tl_e is not None and t_row is not None:
                        tl_e["parent_row"] = t_row
                    names = [x for x in (ln_label, ds, "%s (%s)" % (bdesc, ln_label)) if x]
                    rate = emit(ln.get("rate"), names + ["%s (rate)" % x for x in names], kind="line_rate", txn_type=ttype_norm, number=num, party=party,
                                txn_date=tdate, column="rate_%d" % lidx, party_kind=pkind, txn_group=tgrp, tax_basis=ln_basis)
                    is_unpaid = bool(ln.get("unpaid")) or row_unpaid_inv or (is_charged and idx in unpaid_rows)
                    if tl_e is not None:
                        tl_e.update(row_name="%s (%s)" % (bdesc[:1].upper() + bdesc[1:], ds or ln_label), line_at=(whole_read, lidx), covers={(whole_read, k) for k in _lines_covered(r, lidx)}, unpaid_line=is_unpaid, line_tax=ln_tax, line_tax_exact=ln_tax_exact)
                    for key, said in (("quantity", "quantity"), ("received_quantity", "quantity received")):
                        many = emit(ln.get(key), names + ["%s (%s)" % (x, said) for x in names], kind="quantity", txn_type=ttype_norm, number=num, party=party, txn_date=tdate, column="%s_%d" % (key, lidx), txn_group=tgrp)
                        if many:
                            many["row_name"] = "%s (%s)" % (ds or ln_label, said)
                            self.rates.append(self.entries.pop())
                    if rate:
                        rate.update(row_name="%s (rate)" % (ds or ln_label), is_txn_line=True, line_at=(whole_read, lidx), unpaid_line=is_unpaid, line_tax=ln_tax, line_tax_exact=ln_tax_exact)
                        qty = _money(ln.get("quantity", "1"))
                        expected = abs(tl_e["value"]) if (tl_e and ttype_norm == "credit memo" and not ln.get("quantity")) else (tl_e["value"] if tl_e else None)
                        rate["whole_price"] = bool(tl_e and qty) and _q(rate["value"] * qty) == expected
                        self.rates.append(rate)
                        del self.entries[next(k for k in range(len(self.entries) - 1, -1, -1) if self.entries[k] is rate)]
                    cost = emit(ln.get("cost_before_markup"), names + ["%s (cost before markup)" % x for x in names], kind="line_rate", txn_type=ttype_norm, number=num, party=party,
                                txn_date=tdate, column="cost_%d" % lidx, txn_group=tgrp)
                    if cost:
                        cost.update(row_name="%s (cost before markup)" % (ds or ln_label), is_txn_line=True, line_at=(whole_read, lidx), whole_price=False, many=_times_on_the_line(ln))
                        self.rates.append(self.entries.pop())

        tr = s.get("total_row")
        if isinstance(tr, dict) and isinstance(tr.get("values"), dict) and (rep_low, status_top) != ("sales orders", "open"):
            counts_other = bool(s.get("total_counts_other_rows"))
            is_ar_oi = rep_low == "invoices" and status_top == "open"
            tr_tk = (("as_of", explicit_asof) if explicit_asof is not None else ("as_of_unresolved",)) if is_ar_oi else per_tk
            tr_tkind = "as_of" if is_ar_oi else "period"
            tlab = tr.get("label") or "Total"
            for col, cell in tr["values"].items():
                if cols and col not in cols:
                    continue
                t_aliases = [tlab, "%s (%s)" % (tlab, col), "Total (%s)" % col] + ([] if counts_other else ["Total"])
                emit(
                    cell,
                    t_aliases,
                    not counts_other,
                    kind="ar_total" if is_ar_oi else "report_total",
                    txn_type=report_name,
                    party=tlab,
                    column=col,
                    temporal_kind=tr_tkind,
                    temporal_key=tr_tk,
                    is_live_lookup=(is_ar_oi and explicit_asof is None),
                    account_role="ar_total" if is_ar_oi else "",
                    is_grand_total=not counts_other,
                )

    def _record_report_detail(self, s: dict, cols: set, read_id: str, report_name: str, emit) -> None:
        dkind = _norm(s.get("kind") or "")
        rep_low = _norm(report_name)
        is_pl = (dkind == "profit_and_loss_detail") or ("profit and loss" in rep_low)
        is_ar = (dkind == "ar_aging_detail") or ("a/r" in rep_low)
        cut_key = (read_id + ":rows") if (s.get("partial") or s.get("read_cut")) else ""
        h = s.get("headline") if isinstance(s.get("headline"), dict) else None
        tr = s.get("total_row") if isinstance(s.get("total_row"), dict) else None
        grand_names = ["Total"]
        if h and h.get("label"):
            grand_names += [h["label"], _drop_bracket(h["label"])]

        if is_pl:
            for r in s.get("rows") or []:
                if not isinstance(r, dict):
                    continue
                rkind = r.get("kind") or "data"
                if rkind == "total":
                    vals = r.get("values") if isinstance(r.get("values"), dict) else {}
                    t_lab = str(r.get("label") or "")
                    t_sp = tuple(_norm(x) for x in (getattr(r, "section_path", None) or r.get("section_path") or ()) if str(x).strip())
                    t_role = _pl_row_role(r, t_lab, True, True)
                    emit(vals.get("Amount") or r.get("amount"), grand_names + ([t_lab] if t_lab else []), True, kind="report_total", txn_type=report_name, party=t_lab or "Total", temporal_kind="period", account_path=t_sp, pl_role=t_role, is_pl_report=True, is_grand_total=True, merge_key="grand_total")
                    continue
                vals = r.get("values") if isinstance(r.get("values"), dict) else {}
                amt_val = pl_detail_row_amount(r)
                if amt_val is None:
                    continue
                name = str(vals.get("Name") or "")
                num = str(vals.get("Num") or "")
                dtype = str(vals.get("Type") or "")
                ddate = str(vals.get("Date") or "")
                rlab = str(r.get("label") or "")
                sp = getattr(r, "section_path", None) or r.get("section_path") or ()
                apath = tuple(_norm(x) for x in sp if str(x).strip())
                is_sub = (rkind == "subtotal")
                row_pl_role = _pl_row_role(r, rlab, is_sub, False)
                aliases = [
                    name,
                    rlab,
                    ("%s %s" % (dtype, num)).strip() if num else "",
                    "%s (%s)" % (name, num) if (name and num) else "",
                    ("%s %s %s" % (name, dtype, num)).strip() if (name and num) else "",
                    "%s (Amount)" % name if name else "",
                    "%s (Amount)" % rlab if rlab else "",
                ]
                emit(
                    amt_val,
                    aliases,
                    is_sub,
                    kind="detail_line",
                    txn_type=_norm(dtype) or report_name,
                    number=num,
                    party=name or rlab,
                    txn_date=ddate,
                    column="amount",
                    temporal_kind="period",
                    account_path=apath,
                    pl_role=row_pl_role,
                    is_pl_report=True,
                    is_subtotal=is_sub,
                    cut_list_key="" if is_sub else cut_key,
                )
            total = s.get("total")
            if isinstance(total, dict):
                total = total.get("value")
            emit(total, grand_names, True, kind="report_total", txn_type=report_name, party="Total", temporal_kind="period", pl_role="net_income", is_pl_report=True, is_grand_total=True, merge_key="grand_total")
            if h:
                emit(h.get("value"), grand_names, True, kind="report_total", txn_type=report_name, party=h.get("label") or "Total", temporal_kind="period", pl_role="net_income", is_pl_report=True, is_grand_total=True, merge_key="grand_total")
            if tr and isinstance(tr.get("values"), dict):
                tr_lab = str(tr.get("label") or "")
                t_val = tr["values"].get("Amount") if "Amount" in tr["values"] else (tr["values"].get("TOTAL") or next(iter(tr["values"].values()), None))
                emit(t_val, grand_names + ([tr_lab] if tr_lab else []), True, kind="report_total", txn_type=report_name, party=tr_lab or "Total", temporal_kind="period", pl_role="net_income", is_pl_report=True, is_grand_total=True, merge_key="grand_total")
            return

        pkind = "customer" if is_ar else "vendor"
        l_role = "ar_line" if is_ar else "ap_line"
        t_role = "ar_total" if is_ar else "ap_total"
        for r in s.get("rows") or []:
            if not isinstance(r, dict):
                continue
            rkind = r.get("kind") or "data"
            rlab = str(r.get("label") or "")
            vals = r.get("values") if isinstance(r.get("values"), dict) else {}
            if rkind == "total":
                amt_val = vals.get("Open Balance") or vals.get("Amount") or r.get("amount")
                emit(amt_val, grand_names + [rlab], True, kind=t_role, txn_type=report_name, party=rlab or "Total", temporal_kind="as_of", basis="", account_role=t_role, is_grand_total=True, merge_key="grand_total")
                continue
            if rkind == "subtotal":
                amt_val = vals.get("Open Balance") or vals.get("Amount") or r.get("amount")
                emit(amt_val, [rlab], False, kind=pkind + "_bucket_total", txn_type=report_name, party=rlab, temporal_kind="as_of", basis="", account_role=l_role)
                continue
            amt_str = vals.get("Open Balance") or vals.get("Amount") or r.get("open_balance") or r.get("amount")
            name = str(vals.get("Name") or rlab or s.get("vendor") or "").strip()
            num = str(vals.get("Num") or "").strip()
            dtype = str(vals.get("Type") or "").strip()
            ddate = str(vals.get("Date") or r.get("date") or "").strip()
            amt_num = _money(amt_str)
            is_credit = (not is_ar) and (_norm(dtype) in ("bill credit", "credit"))
            is_below_zero = (not is_credit) and (amt_num is not None and amt_num < 0)
            aliases = [name, ("%s %s" % (dtype, num)).strip() if num else "", "%s (%s)" % (name, num) if (name and num) else "", ("%s %s %s" % (name, dtype, num)).strip() if (name and num) else ""]
            if is_credit:
                aliases += ["%s credit" % name, "Vendor credit %s" % num if num else ""]
                emit(amt_str, aliases, False, kind="vendor_credit", txn_type="vendor credit", number=num, party=name, txn_date=ddate, column="open_amount", temporal_kind="as_of", basis="", role="vendor_credit", account_role="ap_line", party_kind="vendor", cut_list_key=cut_key, ap_list="credits")
            elif is_below_zero:
                btype_raw = dtype or ("Credit Memo" if is_ar else "Bill")
                bz_aliases = aliases + [
                    "%s %s" % (btype_raw, ddate) if (btype_raw and ddate) else "",
                    "%s %s of %s" % (name, btype_raw, ddate) if (name and btype_raw and ddate) else "",
                    "%s of %s" % (btype_raw, ddate) if (btype_raw and ddate) else "",
                ]
                emit(amt_str, bz_aliases, False, kind="below_zero", txn_type=btype_raw, number=num, party=name, txn_date=ddate, column="open_balance", temporal_kind="as_of", basis="", role="below_zero", account_role=l_role, party_kind=pkind, cut_list_key=cut_key, ap_list="" if is_ar else "below_zero")
            else:
                ttype = "invoice" if (is_ar and _norm(dtype) in ("", "invoice")) else ("bill" if (not is_ar and _norm(dtype) in ("", "bill")) else _norm(dtype))
                emit(amt_str, aliases, False, kind="txn", txn_type=ttype, number=num, party=name, txn_date=ddate, column="open_balance", temporal_kind="as_of", basis="", account_role=l_role, party_kind=pkind, is_txn_balance=True, cut_list_key=cut_key, ap_list="" if is_ar else "other")

        total = s.get("total")
        if isinstance(total, dict):
            total = total.get("value")
        emit(total, grand_names, True, kind=t_role, txn_type=report_name, party="Total", temporal_kind="as_of", basis="", account_role=t_role, is_grand_total=True, merge_key="grand_total")
        if h:
            emit(h.get("value"), grand_names, True, kind=t_role, txn_type=report_name, party=h.get("label") or "Total", temporal_kind="as_of", basis="", account_role=t_role, is_grand_total=True, merge_key="grand_total")
        if tr and isinstance(tr.get("values"), dict):
            t_val = tr["values"].get("Open Balance") or tr["values"].get("Amount") or tr["values"].get("TOTAL") or next(iter(tr["values"].values()), None)
            emit(t_val, grand_names + ([tr.get("label")] if tr.get("label") else []), True, kind=t_role, txn_type=report_name, party=tr.get("label") or "Total", temporal_kind="as_of", basis="", account_role=t_role, is_grand_total=True, merge_key="grand_total")

    def _record_compare_periods(self, s: dict, read_id: str, emit) -> None:
        rep_tool = _norm(s.get("report_tool") or "")
        rep_title = _norm(s.get("report") or "")
        is_pl_cmp = (rep_tool == "profit_and_loss") or (rep_title == "profit and loss")
        is_as_of = rep_tool in ("what_were_worth", "who_owes_us", "who_do_we_owe") or rep_title in ("balance sheet", "a/r aging summary", "a/p aging summary")
        tkind = "as_of" if is_as_of else "period"
        pa = str(s.get("period_a") or "")
        pb = str(s.get("period_b") or "")
        cut_key = (read_id + ":rows") if (s.get("partial") or s.get("read_cut")) else ""

        for side_col, pstr in (("a", pa), ("b", pb)):
            side_tk = _as_of_key(pstr) if is_as_of else _period_key_from_str(pstr)
            inner_same = _all_bank_line(s, side_col)[1]
            for ridx, r in enumerate(s.get("rows") or []):
                if not isinstance(r, dict) or ridx in inner_same:
                    continue
                lab = str(r.get("label") or "")
                llow = _norm(lab)
                beyond = bool(r.get("beyond_row_cap"))
                is_kt = (r.get("kind") == "total") or beyond or (llow in _KEY_TOTAL_LABELS) or llow.startswith("total ")
                is_grand = (r.get("kind") == "total") or llow in ("net income", "total assets", "total")
                row_pl_role = _pl_row_role(r, lab, is_kt and not is_grand, is_grand) if is_pl_cmp else ""
                apath = self._report_account_path(r, lab)
                full_name = getattr(r, "full_name", None) or r.get("full_name") or ""
                aliases = [lab, "%s (%s)" % (lab, pstr) if pstr else "", "%s (%s)" % (lab, side_col)]
                if is_grand:
                    aliases += ["Total", "Total (%s)" % pstr if pstr else "", "Total (%s)" % side_col]
                emit(
                    r.get(side_col),
                    aliases,
                    is_kt,
                    kind="report_line",
                    txn_type=s.get("report") or rep_title,
                    party=full_name or lab,
                    temporal_kind=tkind,
                    temporal_key=side_tk,
                    account_path=apath,
                    is_grand_total=is_grand,
                    is_subtotal=is_kt and not is_grand,
                    entry_period_label=pstr,
                    entry_report_dates=pstr,
                    entry_is_default_today=False,
                    cut_list_key="" if is_kt else cut_key,
                    cut_row_key="cmp:%d" % ridx,
                    merge_key="cmp:%s:%s" % (side_col, _norm(full_name or lab)),
                    pl_role=row_pl_role,
                    is_pl_report=is_pl_cmp,
                )

    def find(self, text, line, pool=None) -> Optional[dict]:
        hits = self.find_all(text, line, pool=pool)
        return max(hits, key=lambda e: e["at"]) if hits else None

    def find_all(self, text, line, pool=None) -> list:
        v, n = _money(text), _norm(line)
        if v is None:
            return []
        return [e for e in self.held(self.entries if pool is None else pool, v) if n in e["aliases"]]
