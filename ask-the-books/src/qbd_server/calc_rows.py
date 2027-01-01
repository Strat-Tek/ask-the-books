from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Optional

from .calc_parse import _money, _norm, _parse_as_of, _resolve_macro_range

_ACCT_NUMBER = re.compile(r"^\s*\d+\s*\u00b7\s*")


def _bank_key(text) -> str:
    return _norm(":".join(_ACCT_NUMBER.sub("", p) for p in str(text or "").split(":")))


def _parent_key(e: dict):
    if e.get("dep_row"):
        return e["dep_row"]
    if e.get("kind") == "txn":
        return ("txn", e["id_base"], e["dup_ordinal"])
    return None


def _eff_temporal_key(e: dict, qb_day: Optional[date]) -> tuple:
    if e.get("is_live_lookup") and qb_day is not None:
        return ("as_of", qb_day)
    return e["temporal_key"]


def _canon_id(e: dict, qb_day: Optional[date]) -> tuple:
    return (e["id_base"], _eff_temporal_key(e, qb_day), e["dup_ordinal"])


_PL_STANDARD_ROLES = {
    "total income": "total_income",
    "total cogs": "total_cogs",
    "total cost of goods sold": "total_cogs",
    "gross profit": "gross_profit",
    "total expense": "total_expense",
    "net ordinary income": "net_ordinary_income",
    "total other income": "total_other_income",
    "total other expense": "total_other_expense",
    "net other income": "net_other_income",
    "net income": "net_income",
}

_PL_SECTION_MAP = {
    "income": "income",
    "cost of goods sold": "cogs",
    "cogs": "cogs",
    "expense": "expense",
    "other income": "other_income",
    "other expense": "other_expense",
}

_PL_MIXED_SIGNS = {
    "gross_profit": {
        "income": 1,
        "total_income": 1,
        "cogs": -1,
        "total_cogs": -1,
    },
    "net_ordinary_income": {
        "income": 1,
        "total_income": 1,
        "cogs": -1,
        "total_cogs": -1,
        "gross_profit": 1,
        "expense": -1,
        "total_expense": -1,
    },
    "net_other_income": {
        "other_income": 1,
        "total_other_income": 1,
        "other_expense": -1,
        "total_other_expense": -1,
    },
    "net_income": {
        "income": 1,
        "total_income": 1,
        "cogs": -1,
        "total_cogs": -1,
        "gross_profit": 1,
        "expense": -1,
        "total_expense": -1,
        "net_ordinary_income": 1,
        "other_income": 1,
        "total_other_income": 1,
        "other_expense": -1,
        "total_other_expense": -1,
        "net_other_income": 1,
    },
}

_PL_PURE_CHILDREN = {
    "total_income": frozenset({"income"}),
    "total_cogs": frozenset({"cogs"}),
    "total_expense": frozenset({"expense"}),
    "total_other_income": frozenset({"other_income"}),
    "total_other_expense": frozenset({"other_expense"}),
}


def _extract_pl_section(sp) -> str:
    sp_norm = tuple(_norm(x) for x in (sp or ()) if str(x).strip())
    if not sp_norm:
        return ""
    if sp_norm[0] == "ordinary income/expense":
        if "other income/expense" in sp_norm[1:] or len(sp_norm) < 2:
            return ""
        sec = {"income": "income", "cost of goods sold": "cogs", "expense": "expense"}.get(sp_norm[1], "")
        if not sec:
            return ""
        if len(sp_norm) > 2 and sp_norm[2] in ("income", "cost of goods sold", "expense") and sp_norm[2] != sp_norm[1]:
            return ""
        return sec
    if sp_norm[0] == "other income/expense":
        if "ordinary income/expense" in sp_norm[1:] or len(sp_norm) < 2:
            return ""
        sec = {"other income": "other_income", "other expense": "other_expense"}.get(sp_norm[1], "")
        if not sec:
            return ""
        if len(sp_norm) > 2 and sp_norm[2] in ("other income", "other expense") and sp_norm[2] != sp_norm[1]:
            return ""
        return sec
    found_secs = {_PL_SECTION_MAP[h] for h in sp_norm[:2] if h in _PL_SECTION_MAP}
    if len(found_secs) > 1:
        return ""
    return _PL_SECTION_MAP.get(sp_norm[0], "")


def _pl_row_role(r: dict, lab: str, is_sub: bool, is_grand: bool) -> str:
    llow = _norm(lab)
    if is_grand and llow in ("net income", "total", ""):
        return "net_income"
    if is_sub and llow in _PL_STANDARD_ROLES:
        return _PL_STANDARD_ROLES[llow]
    sec = _extract_pl_section(getattr(r, "section_path", None) or r.get("section_path") or ())
    if sec:
        return sec
    if is_grand:
        return "net_income"
    return ""


def pl_detail_row_amount(r: dict) -> Optional[str]:
    vals = r.get("values") if isinstance(r.get("values"), dict) else {}
    amt_val = vals.get("Amount")
    if amt_val is not None:
        return str(amt_val)
    if "Debit" not in vals and "Credit" not in vals:
        return None
    sec = _extract_pl_section(getattr(r, "section_path", None) or r.get("section_path") or ())
    if not sec:
        return None
    deb_s = str(vals.get("Debit") or "").strip()
    crd_s = str(vals.get("Credit") or "").strip()
    if not deb_s and not crd_s:
        return None
    deb = _money(deb_s) if deb_s else Decimal(0)
    crd = _money(crd_s) if crd_s else Decimal(0)
    if deb is None or crd is None:
        return None
    net = (crd - deb) if sec in ("income", "other_income") else (deb - crd)
    return f"{net:.2f}"


def _same_slice(parent: dict, child: dict) -> bool:
    if parent.get("read_id") != child.get("read_id"):
        return False
    pcol = parent.get("col_norm") or ""
    ccol = child.get("col_norm") or ""
    if not pcol and ccol and not parent.get("same_read_group"):
        return True
    if parent.get("temporal_key") != child.get("temporal_key"):
        return False
    return not pcol or pcol == ccol


def _jp_metric(col: str, is_primary: bool) -> str:
    cn = _norm(col)
    if cn == "act. cost" or cn.endswith(" cost"):
        return "cost"
    if cn == "act. revenue" or cn.endswith(" revenue"):
        return "revenue"
    if cn == "($) diff." or cn.endswith("diff.") or (not cn and is_primary):
        return "diff"
    return ""


def _sales_item_metric(col: str, is_primary: bool) -> str:
    cn = _norm(col)
    if "%" in cn or "avg " in cn or cn == "qty" or cn.endswith(" qty"):
        return ""
    if cn == "gross margin" or cn.endswith(" gross margin"):
        return "gross_margin"
    if cn == "cogs" or cn.endswith(" cogs"):
        return "cogs"
    if cn == "amount" or cn.endswith(" amount") or (not cn and is_primary):
        return "amount"
    return ""


def _bs_side(r: dict, lab: str, apath: tuple, arole: str) -> str:
    sp = tuple(_norm(x) for x in (getattr(r, "section_path", None) or r.get("section_path") or ()) if str(x).strip())
    if sp:
        if sp[0] == "assets":
            return "assets"
        if sp[0] in ("liabilities & equity", "liabilities and equity", "liabilities", "equity"):
            return "liabilities_equity"
    llow = _norm(lab)
    if arole in ("bank_total", "bank_line", "ar_total", "ar_line") or llow in ("total assets", "total current assets", "total fixed assets", "total other assets") or llow.startswith(("total checking/savings", "total bank", "total accounts receivable")):
        return "assets"
    if arole in ("ap_total", "ap_line", "cc_total", "cc_line") or llow in ("total liabilities & equity", "total liabilities and equity", "total liabilities", "total equity", "total current liabilities", "total long term liabilities", "total other current liabilities", "net income", "retained earnings", "opening balance equity", "owner's equity", "total owner's equity") or llow.startswith(("total accounts payable", "total credit cards")):
        return "liabilities_equity"
    if apath:
        if apath[0] == "assets":
            return "assets"
        if apath[0] in ("liabilities & equity", "liabilities and equity", "liabilities", "equity", "owner's equity"):
            return "liabilities_equity"
    return ""


def _diff_metric_sign(parent: dict, child: dict, strict_child: bool, same_row: bool, diff_key: str, pos_key: str, neg_key: str) -> Optional[int]:
    pm = parent.get("metric") or ""
    cm = child.get("metric") or ""
    if pm == diff_key:
        table = {diff_key: 1, pos_key: 1, neg_key: -1}
        if strict_child:
            return table.get(cm, 0)
        if same_row and cm != diff_key:
            return {pos_key: 1, neg_key: -1}.get(cm, 0)
        return None
    if pm in (pos_key, neg_key):
        return 1 if (strict_child and cm == pm) else None
    return None


def _dated(e: dict, day: Optional[date]) -> tuple:
    key = _eff_temporal_key(e, day)
    dates = _resolve_macro_range(key[1], day) if key[0] == "period_str" else None
    first, last = dates or (key[1:] if key[0] == "period" else (None, None))
    label = _norm(e["period_label"])
    return ("period", date.min if label.startswith("the start to ") else first, date.max if label.endswith(" to the end") else last) if first else key


def _no_shared_day(a: tuple, b: tuple) -> bool:
    if a[0] == b[0] == "period":
        return max(a[1], b[1]) > min(a[2], b[2])
    return a[0] == b[0] == "period_str" and any(x.startswith("last ") and y.removesuffix(" to date") == "this " + x[5:] for x, y in ((a[1], b[1]), (b[1], a[1])))


def _containment_sign(parent: dict, child: dict, qb_day: Optional[date] = None) -> Optional[int]:
    pr, cr = parent.get("account_role"), child.get("account_role")
    if parent.get("kind") == "bills_total":
        if _canon_id(child, qb_day) in (parent.get("contains") or ()):
            return 1
        if (
            parent.get("what") == "window"
            and child.get("kind") == "bills_total"
            and child.get("what") == "past_due"
            and parent.get("read_id") == child.get("read_id")
        ):
            return 1
    if parent.get("kind") == "aging_group":
        if _canon_id(child, qb_day) in (parent.get("contains") or ()):
            return 1
    if pr == "bank_total" and cr == "bank_line":
        return 1
    if pr == "ar_total" and cr == "ar_line":
        return 1
    if pr == "ap_total" and cr in ("ap_line", "ap_worked_total"):
        return 1
    if pr == "cc_total" and cr == "cc_line":
        return 1
    if pr == cr and pr in ("bank_total", "ar_total", "ap_total", "cc_total") and parent.get("read_id") != child.get("read_id"):
        if not (parent.get("kind") == "account_balance" and child.get("kind") == "account_balance"):
            return 1
    pp, cp = parent.get("account_path") or (), child.get("account_path") or ()

    if parent.get("tool") == "job_profitability" and child.get("tool") == "job_profitability" and parent.get("read_id") == child.get("read_id"):
        if parent.get("temporal_key") != child.get("temporal_key"):
            return None
        strict_child = bool(
            (parent.get("is_grand_total") and not child.get("is_grand_total"))
            or ((parent.get("is_subtotal") or parent.get("party_total")) and pp and len(cp) > len(pp) and cp[:len(pp)] == pp)
            or (parent.get("party_total") and not child.get("party_total") and parent.get("party_norm") and parent["party_norm"] == child.get("party_norm"))
        )
        same_row = bool((pp and cp and pp == cp) or (parent.get("is_grand_total") and child.get("is_grand_total")))
        return _diff_metric_sign(parent, child, strict_child, same_row, "diff", "revenue", "cost")

    if parent.get("report_subtype") == "sales_by_item" and child.get("report_subtype") == "sales_by_item" and parent.get("read_id") == child.get("read_id"):
        if parent.get("temporal_key") != child.get("temporal_key"):
            return None
        strict_child = bool(
            (parent.get("is_grand_total") and not child.get("is_grand_total"))
            or (parent.get("is_subtotal") and pp and len(cp) > len(pp) and cp[:len(pp)] == pp)
        )
        same_row = bool((pp and cp and pp == cp) or (parent.get("is_grand_total") and child.get("is_grand_total")))
        return _diff_metric_sign(parent, child, strict_child, same_row, "gross_margin", "amount", "cogs")

    if parent.get("tool") == "what_were_worth" and parent.get("bs_side_total"):
        same_bs_read = child.get("tool") == "what_were_worth" and parent.get("read_id") == child.get("read_id")
        if same_bs_read and not _same_slice(parent, child):
            return None
        if child.get("bs_side_total"):
            return None
        pside = parent.get("bs_side") or ""
        cside = child.get("bs_side") or _bs_side({}, child.get("party_norm") or "", child.get("account_path") or (), child.get("account_role") or "")
        if same_bs_read:
            if pside and cside:
                return 1 if pside == cside else None
            if not cside:
                return 0
            return None
        pb, cb = parent.get("basis") or "", child.get("basis") or ""
        basis_match = not (pb and cb and pb != cb)
        if (
            basis_match
            and parent.get("temporal_kind") == "as_of"
            and child.get("temporal_kind") == "as_of"
            and _eff_temporal_key(parent, qb_day) == _eff_temporal_key(child, qb_day)
            and pside
            and cside
        ):
            return 1 if pside == cside else None

    if parent.get("party_total") and not child.get("party_total") and parent.get("party_norm") and parent["party_norm"] == child.get("party_norm"):
        if not parent.get("party_kind") or not child.get("party_kind") or parent["party_kind"] == child.get("party_kind"):
            return 1
    if parent.get("is_txn_header") and (child.get("is_txn_line") or child.get("is_txn_balance")) and parent.get("txn_group") and parent["txn_group"] == child.get("txn_group"):
        return 1
    if (parent.get("is_txn_header") or parent.get("is_txn_balance")) and child.get("is_txn_line") and child.get("parent_row") and child["parent_row"] == _parent_key(parent):
        return 1

    if parent.get("is_pl_report") and child.get("is_pl_report"):
        if parent.get("read_id") == child.get("read_id"):
            if not _same_slice(parent, child):
                return None
            prole = parent.get("pl_role") or ""
            crole = child.get("pl_role") or ""
            if not (parent.get("col_norm") or "") and (child.get("col_norm") or ""):
                if prole and prole == crole and (prole in _PL_MIXED_SIGNS or prole in _PL_PURE_CHILDREN):
                    return 1
                if parent.get("account_path") and parent["account_path"] == child.get("account_path"):
                    return 1
            if prole in _PL_MIXED_SIGNS:
                if crole == prole:
                    return None
                if crole in _PL_MIXED_SIGNS[prole]:
                    return _PL_MIXED_SIGNS[prole][crole]
                if crole == "":
                    return 0
                return None
            if prole in _PL_PURE_CHILDREN and crole in _PL_PURE_CHILDREN[prole] and crole != prole:
                return 1
        else:
            pb, cb = parent.get("basis") or "", child.get("basis") or ""
            basis_match = not (pb and cb and pb != cb)
            if (
                basis_match
                and parent.get("temporal_kind") == "period"
                and child.get("temporal_kind") == "period"
                and _eff_temporal_key(parent, qb_day) == _eff_temporal_key(child, qb_day)
            ):
                prole = parent.get("pl_role") or ""
                crole = child.get("pl_role") or ""
                if prole in _PL_MIXED_SIGNS:
                    if crole == prole:
                        return 1 if parent.get("tool") != child.get("tool") else None
                    if crole in _PL_MIXED_SIGNS[prole]:
                        return _PL_MIXED_SIGNS[prole][crole]
                    if crole == "":
                        return 0
                    return None
                if prole in _PL_PURE_CHILDREN:
                    if crole == prole:
                        return 1 if parent.get("tool") != child.get("tool") else None
                    if crole in _PL_PURE_CHILDREN[prole]:
                        return 1
                p_pl = pp[1:] if pp and pp[0] in ("ordinary income/expense", "other income/expense") else pp
                c_pl = cp[1:] if cp and cp[0] in ("ordinary income/expense", "other income/expense") else cp
                if p_pl and c_pl:
                    p_is_summary = parent.get("tool") != "report_detail"
                    c_is_detail = child.get("tool") == "report_detail"
                    parent_contains_detail = bool(
                        parent.get("is_subtotal")
                        or parent.get("is_grand_total")
                        or (p_is_summary and c_is_detail)
                    )
                    if parent_contains_detail and (
                        (len(c_pl) > len(p_pl) and c_pl[:len(p_pl)] == p_pl)
                        or (
                            c_pl == p_pl
                            and c_is_detail
                            and (
                                (not child.get("is_subtotal") and not child.get("is_grand_total"))
                                or p_is_summary
                            )
                        )
                    ):
                        return 1
    elif parent.get("is_grand_total") and not child.get("is_grand_total") and _same_slice(parent, child):
        return 1

    parent_is_container = bool(
        parent.get("is_subtotal")
        or parent.get("is_grand_total")
        or parent.get("party_total")
        or parent.get("kind") == "account_balance"
    )
    same_path_sub = bool(
        parent.get("is_subtotal")
        and not child.get("is_subtotal")
        and not child.get("is_grand_total")
        and parent.get("read_id") == child.get("read_id")
        and cp == pp
    )
    if parent_is_container and pp and ((len(cp) > len(pp) and cp[:len(pp)] == pp) or same_path_sub):
        if parent.get("read_id") == child.get("read_id"):
            if _same_slice(parent, child):
                return 1
        elif (
            (
                _norm(parent.get("report")) == _norm(child.get("report"))
                and parent.get("temporal_key") == child.get("temporal_key")
            )
            or (parent.get("party_kind") and parent.get("party_kind") == child.get("party_kind"))
            or (parent.get("kind") == "account_balance" or child.get("kind") == "account_balance")
        ):
            return 1
    return None
_ALL = frozenset({"net", "tax"})
_MONEY_OF = {"subtotal": {"net"}, "sales_tax_total": {"tax"}, "before_tax": {"net"}, "sales_tax": {"tax"}}
_ORDERS = ("estimate", "sales order")
_CUSTOMERS = ("invoice", "payment", "deposit", "sales receipt", "credit memo", *_ORDERS)
_MONEY_OFF = {"invoice": ("payment", "credit memo"), "bill": ("vendor credit",)}


def _money_of(e: dict) -> set:
    return _MONEY_OF.get(e["number"] if e["kind"] == "list_total" else e["col_norm"], _ALL)


def _top(party) -> str:
    return _norm(party).removeprefix("total ").split(":")[0].strip()


def _written(e: dict) -> bool:
    return bool(e["doc"] or e["line_of"]) and (not e["is_txn_balance"] or _comes_to(e)) and not e["pending"]


def _comes_to(e: dict) -> bool:
    return bool(e["doc"]) and (e["col_norm"] in ("amount", "subtotal") or e["is_txn_balance"] and e["value"] == e["whole"])


def _all_open(e: dict) -> bool:
    return not e["past"] and (e["is_txn_balance"] or e["number"] == "open_balances" or e["open"] is not None and e["value"] == e["open"] == e["whole"])


def _is_money_off(e: dict) -> bool:
    return bool(e["doc"]) and e["doc"][0] in _MONEY_OFF["invoice"] + _MONEY_OFF["bill"]


def _open_credit(e: dict) -> bool:
    return _is_money_off(e) and not e["past"] and (e["role"] in ("below_zero", "vendor_credit") or e["is_txn_balance"] or bool(e["value"]) and abs(e["value"]) == e["unused"])


def _billed_on(e: dict, order: dict) -> str:
    if e["kind"] == "list_total":
        hows = {_billed_on(d, order) for d in e["docs"].values()}
        return "" if not hows or "" in hows else "job" if "job" in hows else "quote"
    if not e["doc"] or e["doc"][0] != "invoice" or order["doc"][0] not in _ORDERS or _top(e["party"]) != _top(order["party"]):
        return ""
    return "quote" if {e["whole"], e["net"]} & set(order["invoiced"]) else "job" if _norm(e["party"]) == _norm(order["party"]) else ""


def _is_order(e: dict) -> bool:
    return bool(e["doc"]) and e["doc"][0] in _ORDERS and e["col_norm"] in ("amount", "subtotal")


def _paid_on(e: dict, invoice: dict) -> Optional[bool]:
    if _top(e["party"]) != _top(invoice["party"]):
        return False
    if e["applied_to"]:
        return "invoice %s" % _norm(invoice["number"]) in [_norm(x) for x in e["applied_to"].split(";")]
    return True if abs(e["value"]) in (invoice["whole"], invoice["net"]) and not invoice["is_txn_balance"] else None


def _of_one_document(a: dict, b: dict) -> tuple:
    own = [e for e in (a, b) if e["col_norm"].startswith(("invoiced_amount", "applied_amount", "unused_amount", "credit_remaining"))]
    if len(own) == 1:
        whole = b if own[0] is a else a
        return ("" if not _comes_to(whole) else "same" if whole["doc"][0] == "payment" else "part"), whole, own[0], 1
    ma, mb = _money_of(a), _money_of(b)
    if own or not ma & mb:
        return ("same" if own and a["col_norm"] == b["col_norm"] else ""), a, b, 1
    if ma == mb or a["is_txn_balance"] or b["is_txn_balance"] or not a["tax"]:
        return "same", a, b, 1 if a["value"] * b["value"] > 0 else -1
    sign = 1 if a["value"] * b["value"] >= 0 else -1
    return ("part", a, b, sign) if mb < ma else ("part", b, a, sign)


def _line_and_other(line: dict, e: dict) -> Optional[tuple]:
    if e["line_of"]:
        for whole, part in ((line, e), (e, line)):
            if part["line_at"] in whole["covers"]:
                return "part", whole, part, 1
        if "line_rate" in (line["kind"], e["kind"]):
            priced = line["kind"] != e["kind"] and line["line_at"] == e["line_at"] and "txn_line" in (line["kind"], e["kind"])
            return ("price" if priced else ""), line, e, 1
        same_val = line["value"] == e["value"] or (
            line["line_of"][0] == "credit memo"
            and line["line_at"] is not None
            and line["line_at"] == e["line_at"]
            and abs(line["value"]) == abs(e["value"])
        )
        same_place = line["line_at"] is not None and line["line_at"] == e["line_at"]
        distinct_place = (
            line["line_at"] is not None
            and e["line_at"] is not None
            and line["line_at"][0] == e["line_at"][0] == ""
            and line["line_at"] != e["line_at"]
        )
        if same_val and (same_place or (line["read_id"] != e["read_id"] and not distinct_place)):
            sign = 1 if line["value"] * e["value"] > 0 else -1
            both_none_cross = line["line_at"] is None and e["line_at"] is None and line["read_id"] != e["read_id"]
            return ("same" if same_place or both_none_cross or line["aliases"] & e["aliases"] - {line["label_norm"]} else "unknown"), line, e, sign
        return "", line, e, 1
    if e["col_norm"] not in ("amount", "subtotal", "open_balance"):
        return "", e, line, 1
    return ("part" if not e["is_txn_balance"] or e["value"] == e["whole"] else "line"), e, line, 1


def _receipt_apart(a: dict, b: dict) -> bool:
    docs = [list(e["docs"].values()) if e["kind"] == "list_total" else [e] if e["doc"] else [] for e in (a, b)]
    return all(docs) and (_money_of(a) == _money_of(b) == _ALL or all(d["doc"][0] == "payment" or d["tax"] is not None for d in docs[0] + docs[1]))


def _is_cost(e: dict) -> bool:
    return e["kind"] == "line_rate" and e["col_norm"].startswith("cost_")


def _only_our_costs(inputs: list, steps: list, rows: dict, found: dict) -> bool:
    if len(found) != len(inputs) or not all(_is_cost(e) or e["kind"] == "quantity" for e in found.values()):
        return False
    made = {}
    for n, e in found.items():
        if _is_cost(e) and all(_is_cost(x) and x["many"] == 1 for x in rows[n]):
            made["i%d" % n] = {(e["line_of"], e["col_norm"])}
    for k, st in enumerate(steps, 1):
        a = st["args"]
        if st.get("op") == "multiply" and len(a) == 2 and all(x[0] == "i" for x in a):
            one, many = sorted((int(x[1:]) for x in a), key=lambda n: not _is_cost(found[n]))
            e = found[one]
            own = [x for x in rows[many] if (x["txn_group"], x["col_norm"]) == (e["txn_group"], "quantity" + e["col_norm"][4:])]
            if not all(_is_cost(x) for x in rows[one]) or found[many]["kind"] != "quantity" or not own:
                return False
            found[many] = own[0]
            made["s%d" % k] = {(e["line_of"], e["col_norm"])}
        elif st.get("op") in ("add", "sum") and len(a) > 1 and all(x in made for x in a) and len(set().union(*(made[x] for x in a))) == sum(len(made[x]) for x in a):
            made["s%d" % k] = set().union(*(made[x] for x in a))
        else:
            return False
    return all(any("i%d" % n in st["args"] for st in steps) for n in found)


def _by_record(a: dict, b: dict) -> Optional[tuple]:
    if a is b:
        return "" if a["kind"] in ("line_rate", "quantity") else "same", a, b, 1
    if a.get("gone") or b.get("gone"):
        return "", a, b, 1
    ka, kb = a["doc"] or a["line_of"], b["doc"] or b["line_of"]
    for whole, part, key in ((a, b, kb), (b, a, ka)):
        docs = part.get("holds") or part["docs"].keys() or {key} - {None}
        if "holds" not in whole or not docs:
            continue
        still_open = _all_open(part) and not part.get("waits")
        if docs <= whole["holds"] and still_open:
            return "part", whole, part, 1
        if not still_open or docs & whole["holds"] and not whole["holds"] <= docs or whole["holds_more"] and "sales order" in {d[0] for d in docs}:
            return "unknown", whole, part, 0
        if part["docs"]:
            return "", whole, part, 1
    if "list_total" in (a["kind"], b["kind"]):
        whole, part = (a, b) if a["kind"] == "list_total" else (b, a)
        kinds = {d[0] for d in whole["docs"]}
        if part["kind"] == "list_total":
            shared, others = whole["docs"].keys() & part["docs"].keys(), {d[0] for d in part["docs"]}
            one_measure = _all_open(whole) and _all_open(part) or "open_balances" not in (whole["number"], part["number"])
            if shared:
                if whole["docs"].keys() < part["docs"].keys():
                    whole, part = part, whole
                inside = one_measure and part["docs"].keys() <= whole["docs"].keys()
                return ("" if not _money_of(whole) & _money_of(part) else "part" if inside and _money_of(part) <= _money_of(whole) else "unknown"), whole, part, 1
            return ("" if kinds == others and len(kinds) == 1 and one_measure or kinds | others == {"invoice", "bill"} and kinds != others else "unknown"), whole, part, 1
        key = part["doc"] or part["line_of"]
        if not key:
            return None if _balance_of(part) else ("unknown", whole, part, 1)
        if key in whole["docs"]:
            return ("part" if part["line_of"] or _all_open(part) or not _all_open(whole) else "unknown"), whole, part, 1 if part["value"] * whole["value"] >= 0 else -1
        if key[0] in _ORDERS and part["doc"] and (how := _billed_on(whole, part)):
            return how if _is_order(part) else "", part, whole, 1
        if _open_credit(part) and _all_open(whole) and len(kinds) == 1 and key[0] in _MONEY_OFF.get(*kinds, ()) and {_top(d["party"]) for d in whole["docs"].values()} == {_top(part["party"])}:
            return "", whole, part, 1
        same_kind = {key[0]} == kinds and (_all_open(part) if whole["number"] == "open_balances" else _written(part))
        sold = kinds | {key[0]} == {"invoice", "sales receipt"} and _receipt_apart(whole, part)
        return ("" if same_kind or sold or kinds | {key[0]} == {"invoice", "bill"} else "unknown"), whole, part, 1
    if not ka or not kb:
        return None
    if ka == kb and (a["kind"] == "deposit_line") != (b["kind"] == "deposit_line"):
        whole, part = (b, a) if a["kind"] == "deposit_line" else (a, b)
        return "paid" if whole["is_txn_balance"] else "same", whole, part, 1 if part["value"] > 0 else -1
    if ka == kb:
        return _of_one_document(a, b) if a["doc"] and b["doc"] else _line_and_other(*((a, b) if a["line_of"] else (b, a)))
    if a["kind"] == "deposit_line" and a["parent_row"] == b.get("dep_row") or b["kind"] == "deposit_line" and b["parent_row"] == a.get("dep_row"):
        whole, part = (b, a) if a["kind"] == "deposit_line" else (a, b)
        return "part", whole, part, 1 if part["value"] * whole["value"] > 0 or part["tool"] == "get_transaction" else -1
    if a.get("dep_row") and b.get("dep_row"):
        return "", a, b, 1
    if ka[0] == kb[0] == "sales receipt" and bool(a.get("dep_row")) != bool(b.get("dep_row")) and _norm(a["number"]) == _norm(b["number"]) and _top(a["party"]) == _top(b["party"]) and (_norm(a["number"]) or (a["date"], a["value"]) == (b["date"], b["value"])):
        return "same", a, b, 1
    if ka[0] == kb[0] == "bill" and ka[1:4] == kb[1:4] and None in (ka[4], kb[4]):
        return "unknown", a, b, 1
    for whole, part, kw, kp in ((a, b, ka, kb), (b, a, kb, ka)):
        if kp[0] == "deposit" and kw[0] == "invoice" and whole["doc"] and _top(whole["party"]) == _top(part["party"]) and part["value"] in (whole["whole"], whole["net"]):
            return "same", whole, part, 1
        if kp[0] in _ORDERS and part["doc"] and not _is_order(part) and kw[0] == "invoice" and whole["doc"]:
            return "same" if part["col_norm"].startswith("invoiced_amount") and _top(whole["party"]) == _top(part["party"]) and part["value"] in (whole["whole"], whole["net"]) else "", whole, part, 1
        if kp[0] in _MONEY_OFF.get(kw[0], ()) and whole["doc"] and part["doc"]:
            if _open_credit(part) and _top(whole["party"]) == _top(part["party"]):
                return "" if part["value"] < 0 or kp[0] == "payment" else "credit", whole, part, 1
            if _top(whole["party"]) != _top(part["party"]):
                return "other", whole, part, 1 if part["value"] > 0 else -1
            if kp[0] == "payment":
                on = _paid_on(part, whole)
                return None if on is None else ("used" if not on else "unknown" if part["unused"] else "paid" if whole["is_txn_balance"] else "same", whole, part, 1 if part["value"] > 0 else -1)
            if kp[0] == "credit memo" and part["value"] > 0 and _top(whole["party"]) == _top(part["party"]):
                return "credit", whole, part, 1
        if kw[0] == "invoice" and whole["doc"] and part["doc"]:
            if _is_order(part) and (_comes_to(whole) or _money_of(whole) == {"tax"}):
                return _billed_on(whole, part), part, whole, 1
    if "sales receipt" in (ka[0], kb[0]) and {ka[0], kb[0]} & {"payment", "invoice"} and _receipt_apart(a, b):
        return "", a, b, 1
    if ka[0] != kb[0] and ("deposit" in (ka[0], kb[0]) or (ka[0] in _CUSTOMERS) == (kb[0] in _CUSTOMERS) and _top(a["party"]) == _top(b["party"])):
        return None
    return ("", a, b, 1) if (_written(a) or _all_open(a)) and (_written(b) or _all_open(b)) and (_all_open(a) == _all_open(b) or _written(a) and _written(b)) else None


def _balance_of(total: dict) -> str:
    role = total["account_role"]
    if total["temporal_kind"] != "as_of" or total["doc"] or total["line_of"] or total["role"] or total["kind"] in ("aging_group", "bills_total"):
        return ""
    return "bank" if role in ("bank_total", "bank_line") else "invoice" if role in ("ar_total", "ar_line") or total["kind"].startswith(("customer_", "ar_")) else "bill" if role in ("ap_total", "ap_line") or total["kind"].startswith("vendor_") else ""


def _still_owed(e: dict) -> bool:
    kinds = {d[0] for d in e["docs"]} if e["kind"] == "list_total" else {(e["doc"] or ("",))[0]}
    return not e["doc"] and e["account_role"] in ("ar_line", "ar_total") or "invoice" in kinds and (e["is_txn_balance"] or e["number"] == "open_balances")


def _his(total: dict, e: dict) -> bool:
    path, his = ":".join(total["account_path"]) or _norm(total["party"]).removeprefix("total "), _norm(e["party"])
    if path.endswith(" - other"):
        return his == path.split(":")[-1].removesuffix(" - other")
    return _top(his) == _top(path) and (":" not in path or (his + ":").startswith(path + ":"))


def _holds(total: dict, e: dict) -> bool:
    if e["kind"] == "list_total":
        return bool(e["docs"]) and all(_holds(total, d) for d in e["docs"].values())
    side = _balance_of(total)
    if side == "bank" or e["doc"][0] not in (side, *_MONEY_OFF[side], *(["item receipt"] if side == "bill" else [])):
        return False
    if total["is_grand_total"] or total["account_role"] in ("ar_total", "ap_total"):
        return True
    return _his(total, e)


def _in_balance(e: dict, total: dict, qb_day: Optional[date]) -> Optional[tuple]:
    if not _balance_of(total) or not (e["doc"] or e["kind"] == "list_total"):
        return None
    if e["doc"] and e["doc"][0] in _ORDERS + ("purchase order",):
        return "", 1
    if total["past"] or e["kind"] == "list_total" and e["number"] != "open_balances":
        return ("unknown", 1) if e["kind"] == "list_total" else None
    if e["doc"] and e["doc"][0] in ("credit memo", "sales receipt") and _money_of(e) == {"net"}:
        return None
    if _balance_of(total) == "bank" and e["kind"] == "deposit_header" and total["account_role"] == "bank_line":
        day, account = _parse_as_of(e["date"]), (e["account_path"] or (e["party"],))[-1]
        return ("part", 1) if day and day <= (qb_day or e["day"]) and _bank_key(account) == _bank_key(total["party"]) else None
    if _balance_of(total) == "bank":
        return ("", 1) if _all_open(e) else ("unknown", 1) if e["kind"] == "list_total" else None
    if e["doc"] and e["doc"][0] in _MONEY_OFF[_balance_of(total)] and not _holds(total, e):
        return "other", 1 if e["value"] > 0 else -1
    if not _holds(total, e):
        return ("unknown", 1) if e["kind"] == "list_total" and any(_holds(total, d) for d in e["docs"].values()) else ("", 1) if _all_open(e) or _comes_to(e) else None
    if _is_money_off(e):
        return "paid", 1 if e["value"] > 0 else -1
    if _money_of(e) == {"tax"} and not e["past"] and e["open"] and total["kind"] in ("customer_balance", "customer_balance_job"):
        return "part", 1
    return ("" if total["kind"].endswith("bucket") else "part", 1) if _all_open(e) else ("", 1) if _money_of(e) == {"tax"} or _comes_to(e) else None


def _in_income(e: dict, total: dict, qb_day: Optional[date]) -> Optional[tuple]:
    if not e["doc"] or e["doc"][0] not in ("invoice", "sales receipt") or not _written(e) or _money_of(e) == {"tax"}:
        return None
    if "cash" in total["basis"]:
        if total["is_pl_report"] and total["pl_role"] and not total["pl_role"].endswith(("expense", "cogs")):
            return "unknown", 0
        if total["tool"] in ("sales_by", "job_profitability") and total["metric"] in ("", "amount", "revenue"):
            return "unknown", 0
        return None
    days, day = _dated(total, qb_day), _parse_as_of(e["date"])
    if not day or days[0] != "period" or not days[1] <= day <= days[2]:
        return None
    if e["tax"] and _money_of(e) != {"net"}:
        return "unknown", 1
    if total["is_pl_report"]:
        role = total["pl_role"]
        return ("part" if role in ("total_income", "gross_profit", "net_ordinary_income", "net_income") else "unknown", 1) if role and not role.endswith(("expense", "cogs")) else None
    if total["tool"] not in ("sales_by", "job_profitability") or total["metric"] not in ("", "amount", "revenue"):
        return None
    if not total["is_grand_total"] and total["party_kind"] != "customer" and "by customer" not in _norm(total["report"]):
        return "unknown", 1
    return "part" if total["is_grand_total"] or _his(total, e) else "", 1


def _overlap(a: dict, b: dict, qb_day: Optional[date]) -> tuple:
    known = _by_record(a, b)
    if known:
        return *known, known[0] != "unknown"
    for whole, part in ((a, b), (b, a)):
        inside = _in_balance(part, whole, qb_day) or _in_income(part, whole, qb_day)
        if inside:
            return inside[0], whole, part, inside[1], inside[0] != "unknown"
    twins = _canon_id(a, qb_day) == _canon_id(b, qb_day)
    for whole, part in ((a, b), (b, a)):
        sign = _containment_sign(whole, part, qb_day)
        if sign is not None:
            twin = whole["value"] == part["value"] and (whole["account_role"] and whole["account_role"] == part["account_role"] or whole["pl_role"] and whole["pl_role"] == part["pl_role"])
            return "same" if twin or twins else "part" if sign else "unknown", whole, part, sign, False
    return ("same" if twins else ""), a, b, 1, False


_PAYROLL_LINE_RE = re.compile(r"\b(?:payroll|wages?|salar(?:y|ies))\b", re.IGNORECASE)
_PAYROLL_FEE_RE = re.compile(r"\b(?:processing|payroll\s+services?|service\s+(?:fees?|charges?)|fees?|charges?|software|subscription)\b", re.IGNORECASE)
_PAYROLL_INCOME_RE = re.compile(r"\b(?:income|revenue|sales|reimburs(?:ed|ement))\b", re.IGNORECASE)


def _is_payroll_line(e: dict) -> bool:
    if not (e["is_pl_report"] and not e["is_grand_total"] and e["temporal_kind"] == "period" and e["value"] > 0):
        return False
    role = e["pl_role"]
    segs = (*e["account_path"], e["party_norm"])
    if role:
        if role not in ("expense", "cogs", "other_expense"):
            return False
    else:
        if e["party_norm"] in _PL_STANDARD_ROLES or any(_PAYROLL_INCOME_RE.search(seg) for seg in segs):
            return False
    if e["party_norm"] in ("total expense", "total expenses", "total cogs", "total cost of goods sold"):
        return False
    return any(_PAYROLL_LINE_RE.search(seg) for seg in segs) and not any(_PAYROLL_FEE_RE.search(seg) for seg in segs)


def _is_payroll_bill(e: dict) -> bool:
    if e["temporal_kind"] != "as_of" or e["past"]:
        return False
    if e["kind"] == "bills_total" or e["account_role"] == "ap_total":
        return True
    return e["ap_list"] == "bills" and e["kind"] == "txn" and e["txn_type"] == "bill" and e["is_txn_balance"]
