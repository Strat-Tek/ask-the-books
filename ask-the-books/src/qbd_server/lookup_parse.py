from __future__ import annotations

import xml.etree.ElementTree as ET
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from itertools import combinations
from typing import Optional

from . import display
from .qb_parse import Reply



def _text(el: ET.Element, path: str) -> Optional[str]:
    v = el.findtext(path)
    if v is None:
        return None
    v = v.strip()
    return v or None


def _bool(el: ET.Element, path: str) -> Optional[bool]:
    v = _text(el, path)
    if v is None:
        return None
    return v.lower() == "true"


def _put(d: dict, key: str, value) -> None:
    if value not in (None, ""):
        d[key] = value


def rets(reply: Reply, tag: str) -> list:
    return reply.element.findall(tag)




def _address(el: Optional[ET.Element]) -> Optional[str]:
    if el is None:
        return None
    parts = []
    for tag in ("Addr1", "Addr2", "Addr3", "Addr4", "Addr5"):
        v = _text(el, tag)
        if v:
            parts.append(v)
    city = _text(el, "City")
    state = _text(el, "State")
    zipc = _text(el, "PostalCode")
    tail = " ".join(p for p in (state, zipc) if p)
    if city and tail:
        parts.append("%s, %s" % (city, tail))
    elif city or tail:
        parts.append(city or tail)
    country = _text(el, "Country")
    if country:
        parts.append(country)
    return ", ".join(parts) or None


ACCOUNT_TYPE_NAMES = {
    "AccountsPayable": "Accounts Payable", "AccountsReceivable": "Accounts Receivable", "Bank": "Bank", "CostOfGoodsSold": "Cost of Goods Sold",
    "CreditCard": "Credit Card", "Equity": "Equity", "Expense": "Expense", "FixedAsset": "Fixed Asset", "Income": "Income",
    "LongTermLiability": "Long Term Liability", "NonPosting": "Non-Posting", "OtherAsset": "Other Asset", "OtherCurrentAsset": "Other Current Asset",
    "OtherCurrentLiability": "Other Current Liability", "OtherExpense": "Other Expense", "OtherIncome": "Other Income",
}


def parse_customers(reply: Reply) -> list:
    out = []
    for c in rets(reply, "CustomerRet"):
        full = _text(c, "FullName") or _text(c, "Name")
        if not full:
            continue
        d = {"name": full, "is_job": ":" in full or (_text(c, "Sublevel") not in (None, "0"))}
        _put(d, "balance", _text(c, "TotalBalance") or _text(c, "Balance"))
        _put(d, "terms", _text(c, "TermsRef/FullName"))
        _put(d, "phone", _text(c, "Phone"))
        _put(d, "email", _text(c, "Email"))
        _put(d, "bill_to", _address(c.find("BillAddress")))
        _put(d, "contact", _text(c, "Contact"))
        _put(d, "is_active", _bool(c, "IsActive"))
        out.append(d)
    return out


def parse_vendors(reply: Reply) -> list:
    out = []
    for v in rets(reply, "VendorRet"):
        name = _text(v, "Name") or _text(v, "FullName")
        if not name:
            continue
        d = {"name": name}
        _put(d, "balance", _text(v, "Balance"))
        _put(d, "terms", _text(v, "TermsRef/FullName"))
        _put(d, "phone", _text(v, "Phone"))
        _put(d, "contact", _text(v, "Contact"))
        _put(d, "account_number", _text(v, "AccountNumber"))
        _put(d, "is_active", _bool(v, "IsActive"))
        out.append(d)
    return out


def customer_unit(rows: list, include_jobs: bool) -> list:
    if include_jobs:
        return list(rows)
    names = {r["name"] for r in rows}
    kept = []
    for r in rows:
        if ":" not in r["name"]:
            kept.append(r)
            continue
        parent = r["name"].rsplit(":", 1)[0]
        if parent not in names:
            kept.append(r)
    return kept




def parse_accounts(reply: Reply) -> list:
    out = []
    for a in rets(reply, "AccountRet"):
        name = _text(a, "FullName") or _text(a, "Name")
        if not name:
            continue
        d = {"name": name}
        _put(d, "type", _text(a, "AccountType"))
        _put(d, "balance", _text(a, "TotalBalance") if _text(a, "TotalBalance") is not None else _text(a, "Balance"))
        _put(d, "is_active", _bool(a, "IsActive"))
        out.append(d)
    return out


def parse_inventory_items(reply: Reply) -> list:
    out = []
    for i in rets(reply, "ItemInventoryRet") + rets(reply, "ItemInventoryAssemblyRet"):
        name = _text(i, "FullName") or _text(i, "Name")
        if not name:
            continue
        d = {"name": name}
        _put(d, "quantity_on_hand", _text(i, "QuantityOnHand"))
        _put(d, "reorder_point", _text(i, "ReorderPoint"))
        _put(d, "build_point", _text(i, "BuildPoint"))
        _put(d, "is_active", _bool(i, "IsActive"))
        out.append(d)
    return out


_ITEM_TAGS = (
    "ItemServiceRet", "ItemNonInventoryRet", "ItemOtherChargeRet", "ItemInventoryRet",
    "ItemInventoryAssemblyRet", "ItemFixedAssetRet", "ItemSubtotalRet", "ItemDiscountRet",
    "ItemPaymentRet", "ItemSalesTaxRet", "ItemSalesTaxGroupRet", "ItemGroupRet",
)


def parse_any_items(reply: Reply) -> list:
    out = []
    for el in reply.element:
        if el.tag not in _ITEM_TAGS:
            continue
        name = _text(el, "FullName") or _text(el, "Name")
        if not name:
            continue
        d = {"name": name, "type": el.tag[len("Item"):-len("Ret")]}
        for key, tag in (("quantity_on_hand", "QuantityOnHand"), ("reorder_point", "ReorderPoint"), ("build_point", "BuildPoint")):
            _put(d, key, _text(el, tag))
        _put(d, "is_active", _bool(el, "IsActive"))
        out.append(d)
    return out


def parse_classes(reply: Reply) -> list:
    out = []
    for c in rets(reply, "ClassRet"):
        name = _text(c, "FullName") or _text(c, "Name")
        if name:
            d = {"name": name}
            _put(d, "is_active", _bool(c, "IsActive"))
            out.append(d)
    return out


def parse_terms(reply: Reply) -> list:
    out = []
    for t in rets(reply, "StandardTermsRet"):
        name = _text(t, "Name")
        if not name:
            continue
        d = {"name": name}
        _put(d, "due_in_days", _text(t, "StdDueDays"))
        _put(d, "discount_days", _text(t, "StdDiscountDays"))
        _put(d, "discount_percent", _text(t, "DiscountPct"))
        out.append(d)
    return out


def parse_employees(reply: Reply) -> list:
    out = []
    for e in rets(reply, "EmployeeRet"):
        name = _text(e, "Name")
        if not name:
            continue
        d = {"name": name}
        active = _bool(e, "IsActive")
        if active is not None:
            d["is_active"] = active
        out.append(d)
    return out



_TXN = {
    "invoice": ("InvoiceRet", ("InvoiceLineRet",), "CustomerRef", (), "BalanceRemaining"),
    "estimate": ("EstimateRet", ("EstimateLineRet",), "CustomerRef", (), None),
    "sales_order": ("SalesOrderRet", ("SalesOrderLineRet",), "CustomerRef", (), None),
    "bill": ("BillRet", ("ItemLineRet", "ExpenseLineRet"), "VendorRef", ("AmountDue", "TotalAmount"), None),
    "payment_received": ("ReceivePaymentRet", ("AppliedToTxnRet",), "CustomerRef", ("TotalAmount",), None),
    "deposit": ("DepositRet", ("DepositLineRet",), None, ("DepositTotal",), None),
    "purchase_order": ("PurchaseOrderRet", ("PurchaseOrderLineRet",), "VendorRef", ("TotalAmount",), None),
    "sales_receipt": ("SalesReceiptRet", ("SalesReceiptLineRet",), "CustomerRef", (), None),
    "credit_memo": ("CreditMemoRet", ("CreditMemoLineRet",), "CustomerRef", (), None),
}
KIND_LABELS = {"invoice": "invoice", "estimate": "estimate", "sales_order": "sales order", "bill": "bill",
               "payment_received": "payment received", "deposit": "deposit", "purchase_order": "purchase order",
               "sales_receipt": "sales receipt", "credit_memo": "credit memo"}


def _invoice_applied(kind: str, t: ET.Element) -> Optional[str]:
    if kind != "invoice" or _bool(t, "IsPaid") is not False:
        return None
    v = _text(t, "AppliedAmount")
    if v is None:
        return None
    try:
        d = Decimal(v)
    except InvalidOperation:
        return None
    return v if d.is_finite() and d != 0 else None


def _estimate_invoiced_amounts(t: ET.Element) -> tuple:
    raw: list = []
    missing = False
    for linked in t.findall("LinkedTxn"):
        if _text(linked, "TxnType") != "Invoice":
            continue
        amt = _text(linked, "Amount")
        if amt is None:
            missing = True
            continue
        try:
            d = Decimal(amt)
        except InvalidOperation:
            missing = True
            continue
        if not d.is_finite():
            missing = True
            continue
        raw.append(amt)
    return raw, missing


def _estimate_remaining_is_nonzero(t: ET.Element) -> bool:
    inv_raw, missing = _estimate_invoiced_amounts(t)
    if missing:
        return False
    tot_raw = _text(t, "TotalAmount") or _text(t, "Subtotal")
    if tot_raw is None:
        return not inv_raw
    try:
        rem = Decimal(tot_raw) + sum((Decimal(a) for a in inv_raw), Decimal(0))
    except InvalidOperation:
        return False
    return rem.is_finite() and rem != 0


def _txn_status(kind: str, t: ET.Element) -> str:
    bits = []
    if kind in ("invoice", "bill"):
        paid = _bool(t, "IsPaid")
        if paid is not None:
            bits.append("paid" if paid else "applied" if _invoice_applied(kind, t) is not None else "unpaid")
        if _bool(t, "IsPending"):
            bits.append("pending")
    if kind in ("sales_receipt", "credit_memo") and _bool(t, "IsPending"):
        bits.append("pending")
    if kind == "sales_order":
        if _bool(t, "IsManuallyClosed"):
            bits.append("manually closed")
        if _bool(t, "IsFullyInvoiced"):
            bits.append("fully invoiced")
    if kind == "estimate":
        if _bool(t, "IsActive") is False:
            bits.append("inactive")
        elif _estimate_remaining_is_nonzero(t):
            bits.append("open")
        else:
            inv_raw, missing = _estimate_invoiced_amounts(t)
            if inv_raw or missing:
                bits.append("invoiced")
    if kind == "purchase_order":
        closed, received = _bool(t, "IsManuallyClosed"), _bool(t, "IsFullyReceived")
        if closed:
            bits.append("manually closed")
        if received:
            bits.append("fully received")
        if not closed and not received:
            bits.append("open")
    return ", ".join(bits)


def txn_is_open(kind: str, t: ET.Element) -> bool:
    if kind == "invoice":
        return _bool(t, "IsPaid") is not True and not _bool(t, "IsPending")
    if kind == "estimate":
        if _bool(t, "IsActive") is False:
            return False
        return _estimate_remaining_is_nonzero(t)
    if kind == "sales_order":
        return not (_bool(t, "IsManuallyClosed") or _bool(t, "IsFullyInvoiced"))
    if kind == "purchase_order":
        return not (_bool(t, "IsManuallyClosed") or _bool(t, "IsFullyReceived"))
    return True


def count_pending_unpaid_invoices(reply: Reply) -> int:
    return sum(1 for t in rets(reply, "InvoiceRet") if _bool(t, "IsPending") and _bool(t, "IsPaid") is not True)


def parse_open_invoices(parsed) -> list:
    keys = [c.strip().lower() for c in parsed.columns]
    rows = []
    for r in parsed.rows:
        if r.kind != "data":
            continue
        cells = {k: v.strip() for k, v in zip(keys, r.values) if k}
        if cells.get("type") != "Invoice":
            continue
        d = {"type": KIND_LABELS["invoice"]}
        _put(d, "number", cells.get("num"))
        _put(d, "date", cells.get("date"))
        _put(d, "name", r.name)
        _put(d, "balance", cells.get("open balance"))
        rows.append(d)
    return rows


def open_invoices_total(parsed):
    keys = [c.strip().lower() for c in parsed.columns]
    if "open balance" not in keys:
        return None
    i = keys.index("open balance")
    for r in reversed(parsed.rows):
        if r.kind == "total" and i < len(r.values) and r.values[i].strip():
            return {"label": r.label or "Total", "values": {"Balance": r.values[i].strip()}}
    return None


def open_invoices_has_other_rows(parsed) -> bool:
    keys = [c.strip().lower() for c in parsed.columns]
    if "type" not in keys:
        return False
    i = keys.index("type")
    return any(r.kind == "data" and i < len(r.values) and r.values[i].strip() not in ("", "Invoice") for r in parsed.rows)


def count_pending_invoice_rows(parsed):
    keys = [c.strip().lower() for c in parsed.columns]
    if "type" not in keys:
        return None
    i = keys.index("type")
    return sum(1 for r in parsed.rows if r.kind == "data" and r.values[i].strip() == "Invoice")


PENDING_FORMS = {"Invoice": "Invoice", "CreditMemo": "Credit Memo", "SalesReceipt": "Sales Receipt"}


def parse_pending_sales(parsed) -> dict:
    keys = [c.strip().lower() for c in parsed.columns]
    rows, others = [], False
    for r in parsed.rows:
        if r.kind == "data":
            cells = {k: v.strip() for k, v in zip(keys, r.values) if k}
            if cells.get("type") not in PENDING_FORMS.values():
                others = True
                continue
            rows.append({"name": cells.get("name", ""), "type": cells.get("type", ""), "number": cells.get("num", ""), "date": cells.get("date", ""), "amount": cells.get("amount", "")})
    at = keys.index("amount") if "amount" in keys else None
    total = next((r.values[at].strip() for r in reversed(parsed.rows) if at is not None and r.kind == "total" and at < len(r.values) and r.values[at].strip()), None)
    return {"rows": rows, "others": others, "total": total}


SALES_FORMS = ("invoice", "estimate", "sales_order", "sales_receipt", "credit_memo")


def _sales_money(kind: str, t: ET.Element) -> dict:
    def number(tag):
        try:
            return Decimal(_text(t, tag) or "0")
        except InvalidOperation:
            return Decimal("NaN")

    d: dict = {}
    sub, tax, total = _text(t, "Subtotal"), _text(t, "SalesTaxTotal"), _text(t, "TotalAmount")
    if sub:
        made = number("Subtotal") + number("SalesTaxTotal")
        fits = bool(_text(t, "BalanceRemaining")) and made + number("AppliedAmount") == number("BalanceRemaining") if kind == "invoice" else bool(total) and made == number("TotalAmount")
        total = (total or format(made, ".2f")) if fits else ""
        tax = tax or ("0.00" if fits else "")
    _put(d, "subtotal", sub)
    _put(d, "sales_tax_total", tax)
    _put(d, "total", total)
    return d


def _txn_row(kind: str, t: ET.Element) -> dict:
    _tag, _lines, party_tag, amount_fields, balance_field = _TXN[kind]
    d = {"type": KIND_LABELS[kind]}
    _put(d, "number", _text(t, "RefNumber"))
    _put(d, "date", _text(t, "TxnDate"))
    if party_tag:
        _put(d, "name", _text(t, party_tag + "/FullName"))
    if kind == "payment_received":
        applied = []
        for a in t.findall("AppliedToTxnRet"):
            kind_word, num = _text(a, "TxnType"), _text(a, "RefNumber")
            if kind_word or num:
                applied.append(" ".join(x for x in (kind_word, num) if x))
        _put(d, "applied_to", "; ".join(applied))
        _put(d, "unused_amount", _text(t, "UnusedPayment"))
        _put(d, "payment_method", _text(t, "PaymentMethodRef/FullName"))
        _put(d, "deposit_to", _text(t, "DepositToAccountRef/FullName"))
    if kind == "deposit":
        _put(d, "deposit_to", _text(t, "DepositToAccountRef/FullName"))
    for f in amount_fields:
        v = _text(t, f)
        if v is not None:
            d["amount"] = v
            d["amount_field"] = f
            break
    if kind in SALES_FORMS:
        d.update(_sales_money(kind, t))
    if kind == "sales_receipt":
        _put(d, "payment_method", _text(t, "PaymentMethodRef/FullName"))
        _put(d, "check_number", _text(t, "CheckNumber"))
        _put(d, "deposit_to", _text(t, "DepositToAccountRef/FullName"))
    if kind == "credit_memo":
        _put(d, "credit_remaining", _text(t, "CreditRemaining"))
    applied = _invoice_applied(kind, t)
    if applied is not None:
        _put(d, "applied_amount", applied[1:] if applied.startswith("-") else applied)
    if kind == "estimate":
        inv_raw, _missing = _estimate_invoiced_amounts(t)
        inv_shown = [a[1:] if a.startswith("-") else a for a in inv_raw]
        if len(inv_shown) == 1:
            _put(d, "invoiced_amount", inv_shown[0])
        elif len(inv_shown) > 1:
            d["invoiced_amounts"] = inv_shown
    if balance_field:
        for bf in ((balance_field,) if isinstance(balance_field, str) else balance_field):
            v = _text(t, bf)
            if v is not None:
                _put(d, "balance", v)
                break
    _put(d, "status", _txn_status(kind, t))
    _put(d, "txn_id", _text(t, "TxnID"))
    return d


def with_total_slot(rows: list) -> list:
    three = [k for k in ("subtotal", "sales_tax_total", "total") if any(k in r for r in rows)]
    if all(k in r for r in rows for k in three):
        return rows
    out = []
    for r in rows:
        d: dict = {}
        for k, v in r.items():
            if k in (*three, "applied_amount", "balance", "status", "item", "txn_id") and three[-1] not in d:
                d.update((x, r.get(x, "")) for x in three)
            if k not in three:
                d[k] = v
        out.append(d)
    return out


def with_applied_slot(rows: list) -> list:
    if not any(isinstance(r, dict) and r.get("type") == "invoice" and "applied_amount" in r for r in rows):
        return rows
    out = []
    for r in rows:
        if not isinstance(r, dict) or r.get("type") != "invoice" or "applied_amount" in r:
            out.append(r)
            continue
        d: dict = {}
        for k, v in r.items():
            if k in ("balance", "status", "txn_id") and "applied_amount" not in d:
                d["applied_amount"] = ""
            d[k] = v
        d.setdefault("applied_amount", "")
        out.append(d)
    return out


def with_invoiced_slot(rows: list) -> list:
    if not any(isinstance(r, dict) and r.get("type") == "estimate" and ("invoiced_amount" in r or "invoiced_amounts" in r) for r in rows):
        return rows
    out = []
    for r in rows:
        if not isinstance(r, dict) or r.get("type") != "estimate" or "invoiced_amount" in r or "invoiced_amounts" in r:
            out.append(r)
            continue
        d: dict = {}
        for k, v in r.items():
            if k in ("status", "txn_id") and "invoiced_amount" not in d:
                d["invoiced_amount"] = ""
            d[k] = v
        d.setdefault("invoiced_amount", "")
        out.append(d)
    return out


def parse_transactions(kind: str, reply: Reply, open_only: bool = False) -> list:
    tag = _TXN[kind][0]
    out = []
    for t in rets(reply, tag):
        if open_only and not txn_is_open(kind, t):
            continue
        out.append(_txn_row(kind, t))
    return out


def _line(el: ET.Element) -> dict:
    d = {}
    _put(d, "item", _text(el, "ItemRef/FullName") or _text(el, "AccountRef/FullName"))
    _put(d, "description", _text(el, "Desc") or _text(el, "Memo"))
    _put(d, "quantity", _text(el, "Quantity"))
    rp = _text(el, "RatePercent")
    d.update(_marked_up(el) or {"rate": _text(el, "Rate") or (rp + "%" if rp else None)})
    _put(d, "amount", _text(el, "Amount"))
    _put(d, "tax_code", _text(el, "SalesTaxCodeRef/FullName"))
    return {k: v for k, v in d.items() if v}


def _marked_up(el: ET.Element) -> dict:
    if el.tag != "EstimateLineRet":
        return {}
    cost, amount, many = (_number(el, k) for k in ("Rate", "Amount", "Quantity"))
    many = many if _text(el, "Quantity") else Decimal(1)
    if cost is None or amount is None or not many or (cost * many).quantize(_CENT, ROUND_HALF_UP) == amount:
        return {}
    d = {"cost_before_markup": _text(el, "Rate")}
    if _text(el, "MarkupRatePercent"):
        d["markup"] = _text(el, "MarkupRatePercent") + "%"
    price = (amount / many).quantize(Decimal("0.00001"), ROUND_HALF_UP)
    d["rate"] = format(price.quantize(_CENT) if price == price.quantize(_CENT) else price.normalize(), "f")
    return d


def _routine_line(kind: str, el: ET.Element) -> dict:
    if kind == "payment_received":
        d = {}
        _put(d, "item", " ".join(x for x in (_text(el, "TxnType"), _text(el, "RefNumber")) if x))
        bits = []
        if _text(el, "TxnDate"):
            bits.append("dated %s" % _text(el, "TxnDate"))
        if _text(el, "BalanceRemaining") is not None:
            bits.append("balance remaining %s" % display.dollar(display.money_value(_text(el, "BalanceRemaining"))))
        _put(d, "description", ", ".join(bits))
        _put(d, "amount", _text(el, "Amount"))
        return d
    if kind == "deposit":
        d = {}
        _put(d, "item", _text(el, "EntityRef/FullName") or _text(el, "AccountRef/FullName"))
        bits = [b for b in (_text(el, "PaymentTxnType"), ("check number %s" % _text(el, "CheckNumber")) if _text(el, "CheckNumber") else None, _text(el, "Memo")) if b]
        _put(d, "description", ", ".join(bits))
        _put(d, "amount", _text(el, "Amount"))
        return d
    d = _line(el)
    if kind == "purchase_order":
        _put(d, "received_quantity", _text(el, "ReceivedQuantity"))
    return d


def _as_subtotals(blocks: list, items: set, whole: Decimal) -> list:
    found, n, last, every = [], 0, Decimal(0), Decimal(0)
    for block in blocks:
        group = Decimal(0)
        for item, amount, _bare in block:
            n += 1
            if item in items and amount:
                if amount not in (last, group, every):
                    return []
                found, last = found + [n], Decimal(0)
            else:
                last, group, every = last + amount, group + amount, every + amount
    return found if every == whole else []


_PRICED = ("Quantity", "Rate", "RatePercent", "MarkupRatePercent", "SalesTaxCodeRef/FullName")


def _subtotal_lines(kind: str, t: ET.Element) -> list:
    line = _TXN[kind][1][0]
    try:
        whole = Decimal(_text(t, "Subtotal") or "")
        blocks = [[(_text(el, "ItemRef/FullName"), Decimal(_text(el, "Amount") or "0"), not any(_text(el, k) for k in _PRICED)) for el in child.iter(line)
                   if _line(el)] for child in t]
    except InvalidOperation:
        return []
    lines = [x for block in blocks for x in block if x[1]]
    items = sorted({i for i, _a, bare in lines if i and bare} - {i for i, _a, bare in lines if not bare})
    found: list = []
    proven: set = set()
    if sum(a for _i, a, _b in lines) != whole and len(items) <= 8:
        fits = [(set(some), f) for k in range(1, len(items) + 1) for some in combinations(items, k) if (f := _as_subtotals(blocks, set(some), whole))]
        if len(fits) == 1:
            proven, found = fits[0]
    found_set = set(found)
    n, last, every = 0, Decimal(0), Decimal(0)
    zero_marks: list = []
    for block in blocks:
        group = Decimal(0)
        for item, amount, bare in block:
            n += 1
            if n in found_set:
                last = Decimal(0)
            elif bare and amount == 0 and item and (item in proven or item.strip().lower() == "subtotal") and Decimal(0) in (last, group, every):
                zero_marks.append(n)
                last = Decimal(0)
            else:
                last, group, every = last + amount, group + amount, every + amount
    return sorted(found_set | set(zero_marks))


def parse_transaction_detail(kind: str, reply: Reply) -> list:
    tag, line_tags, _party, _amt, _bal = _TXN[kind]
    out = []
    for t in rets(reply, tag):
        row = _txn_row(kind, t)
        if kind in ("invoice", "bill"):
            _put(row, "due_date", _text(t, "DueDate"))
        _put(row, "expected_date", _text(t, "ExpectedDate"))
        _put(row, "terms", _text(t, "TermsRef/FullName"))
        _put(row, "memo", _text(t, "Memo"))
        lines = []
        for lt in line_tags:
            for el in t.iter(lt):
                ln = _routine_line(kind, el) if kind in ("payment_received", "deposit", "purchase_order") else _line(el)
                if ln:
                    lines.append(ln)
        row["lines"] = lines
        marks = _subtotal_lines(kind, t)
        if marks:
            row["subtotal_lines"] = marks
        if kind in SALES_FORMS:
            _put(row, "sales_tax_item", _text(t, "ItemSalesTaxRef/FullName"))
            _put(row, "customer_tax_code", _text(t, "CustomerSalesTaxCodeRef/FullName"))
            rate_raw = _text(t, "SalesTaxPercentage")
            tax_raw = _text(t, "SalesTaxTotal")
            if rate_raw and tax_raw:
                try:
                    if Decimal(tax_raw) != 0 and any(v == "%s percent" % rate_raw for v in _line_tax(kind, t, marks).values()):
                        _put(row, "sales_tax_rate", "%s%%" % rate_raw)
                except InvalidOperation:
                    pass
        out.append(row)
    return out


def _line_tax(kind: str, t: ET.Element, subtotals: list) -> dict:
    if kind not in SALES_FORMS:
        return {}
    line_tag = _TXN[kind][1][0]
    try:
        all_lines = [(k, _text(el, "SalesTaxCodeRef/FullName"), Decimal(_text(el, "Amount") or "0"))
                     for k, el in enumerate((x for x in t.iter(line_tag) if _line(x)), 1) if k not in subtotals]
    except InvalidOperation:
        return {}
    if not all_lines:
        return {}
    tax_raw, rate_raw, sub_raw, tot_raw = (_text(t, x) for x in ("SalesTaxTotal", "SalesTaxPercentage", "Subtotal", "TotalAmount"))
    cust_code = (_text(t, "CustomerSalesTaxCodeRef/FullName") or "").strip().lower()
    try:
        doc_tax = Decimal(tax_raw) if tax_raw is not None else None
        rate = Decimal(rate_raw) if rate_raw is not None else None
        sub_val = Decimal(sub_raw) if sub_raw is not None else None
        tot_val = Decimal(tot_raw) if tot_raw is not None else None
    except InvalidOperation:
        return {}
    if ((doc_tax is not None and doc_tax == 0)
            or (doc_tax is None and (rate is None or rate == 0) and sub_val is not None and tot_val is not None and sub_val == tot_val)
            or (cust_code == "non" and (doc_tax is None or doc_tax == 0))):
        return {k: "none" for k, _c, _a in all_lines}
    if doc_tax is None:
        return {}
    priced = [(k, (c or "").strip(), amt) for k, c, amt in all_lines if amt != 0]
    if not priced:
        return {}
    abs_tax = abs(doc_tax)
    all_coded = all(bool(c) for _k, c, _a in priced)
    non_exempt = [x for x in priced if x[1].lower() != "non"] if all_coded else []
    single_line = non_exempt[0] if (all_coded and len(non_exempt) == 1) else (priced[0] if len(priced) == 1 else None)
    if single_line is not None:
        k1, _c1, amt1 = single_line
        if abs_tax < abs(amt1):
            if rate is not None and rate > 0 and (abs(amt1) * rate / Decimal(100)).quantize(_CENT, ROUND_HALF_UP) == abs_tax:
                return {k: ("%s percent" % rate_raw if k == k1 else "none") for k, _c, _a in all_lines}
            return {k: ("%.2f (whole document tax)" % abs_tax if k == k1 else "none") for k, _c, _a in all_lines}
    if not all_coded or rate is None or rate <= 0:
        return {}
    cand_codes = sorted({c for _k, c, _a in priced if c.lower() != "non"})
    if not cand_codes or len(cand_codes) > 8:
        return {}
    sums = {c: sum((amt for _k, code, amt in priced if code == c), Decimal(0)) for c in cand_codes}
    fits = [some for n in range(1, len(cand_codes) + 1) for some in combinations(cand_codes, n)
            if (abs(sum((sums[c] for c in some), Decimal(0))) * rate / Decimal(100)).quantize(_CENT, ROUND_HALF_UP) == abs_tax]
    if len(fits) != 1:
        return {}
    taxable = set(fits[0])
    return {k: ("%s percent" % rate_raw if (c or "").strip() in taxable else "none") for k, c, _a in all_lines}


def taxed_lines(kind: str, reply: Reply) -> dict:
    found = rets(reply, _TXN[kind][0])
    if not found:
        return {}
    t = found[0]
    doc, taxed = parse_transaction_detail(kind, reply)[0], _line_tax(kind, t, _subtotal_lines(kind, t))
    return {"line %d, %s" % (k, ln.get("item") or ln.get("description")): taxed[k] for k, ln in enumerate(doc["lines"], 1) if k in taxed and (ln.get("amount") or "").strip("-0.")}


def _on_document(kind: str, t: ET.Element) -> dict:
    d = {k: ("0.00" if Decimal(v) == 0 else "{:,.2f}".format(-Decimal(v) if kind == "credit_memo" else Decimal(v))) for k, v in _sales_money(kind, t).items() if k != "subtotal"}
    if kind == "sales_receipt":
        _put(d, "check_number", _text(t, "CheckNumber"))
        _put(d, "payment_method", _text(t, "PaymentMethodRef/FullName"))
    if kind == "credit_memo" and _text(t, "CreditRemaining"):
        d["credit_remaining"] = "{:,.2f}".format(Decimal(_text(t, "CreditRemaining")))
    return d


def charged_documents(replies) -> tuple:
    tagged, sub_sums, tax_sums, total_sums, all_have_total = [], {}, {}, {}, True
    for kind, reply in replies:
        for t, doc in zip(rets(reply, _TXN[kind][0]), parse_transaction_detail(kind, reply)):
            if _bool(t, "IsPending"):
                continue
            neg = kind == "credit_memo"
            sub_d = Decimal(_text(t, "Subtotal"))
            sub_d = -sub_d if (neg and sub_d != 0) else sub_d
            sub_sums[kind] = sub_sums.get(kind, Decimal(0)) + sub_d
            sm = _sales_money(kind, t)
            tax_raw, tot_raw = sm.get("sales_tax_total"), sm.get("total")
            tax_fmt = tot_fmt = None
            if tax_raw is not None:
                tax_d = Decimal(tax_raw)
                tax_d = -tax_d if (neg and tax_d != 0) else tax_d
                tax_fmt = "0.00" if tax_d == 0 else "{:,.2f}".format(tax_d)
                tax_sums[kind] = tax_sums.get(kind, Decimal(0)) + tax_d
            if tot_raw is not None:
                tot_d = Decimal(tot_raw)
                tot_d = -tot_d if (neg and tot_d != 0) else tot_d
                tot_fmt = "0.00" if tot_d == 0 else "{:,.2f}".format(tot_d)
                total_sums[kind] = total_sums.get(kind, Decimal(0)) + tot_d
            else:
                all_have_total = False
            sub_marks = set(doc.get("subtotal_lines") or [])
            billed = [ln for k, ln in enumerate(doc["lines"], 1) if k not in sub_marks and (ln.get("amount") or "").strip("-0.")]
            row = {"type": KIND_LABELS[kind].capitalize(), **{k: doc.get(k, "") for k in ("number", "date", "name")},
                   "subtotal": "0.00" if sub_d == 0 else "{:,.2f}".format(sub_d)}
            if tax_fmt is not None:
                row["sales_tax_total"] = tax_fmt
            if tot_fmt is not None:
                row["total"] = tot_fmt
            row["item"] = ", ".join(filter(None, dict.fromkeys(ln.get("item") or ln.get("description") for ln in billed)))
            for meta_k in ("sales_tax_rate", "sales_tax_item", "customer_tax_code"):
                if doc.get(meta_k):
                    row[meta_k] = doc[meta_k]
            taxed_map = _line_tax(kind, t, list(sub_marks))
            by_line = {"line %d, %s" % (k, ln.get("item") or ln.get("description")): taxed_map[k]
                       for k, ln in enumerate(doc["lines"], 1) if k in taxed_map and (ln.get("amount") or "").strip("-0.")}
            if by_line:
                row["sales_tax_on_lines"] = {"by_line": by_line}
            more = {k: v for k, v in _on_document(kind, t).items() if k not in ("sales_tax_total", "total")}
            if more:
                row["on_document"] = more
            out_lines = []
            for k, ln in enumerate(doc["lines"], 1):
                entry = dict(ln)
                if neg:
                    for x in ("quantity", "amount"):
                        if entry.get(x) and entry[x].strip("-0."):
                            entry[x] = ("-" + entry[x]).replace("--", "")
                if k in sub_marks:
                    entry["is_subtotal"] = True
                out_lines.append(entry)
            row["lines"] = out_lines
            if kind == "invoice" and doc.get("status") in ("unpaid", "applied"):
                row["_unpaid"] = True
            sort_key = (t.findtext("TxnDate") or "", t.findtext("TimeCreated") or "", kind, doc.get("number") or "")
            tagged.append((sort_key, row))
    tagged.sort(key=lambda pair: pair[0], reverse=True)
    rows = [r for _sk, r in tagged]
    has_tax_col = any("sales_tax_total" in r for r in rows)
    has_tot_col = any("total" in r for r in rows)
    if has_tax_col or has_tot_col:
        aligned = []
        for r in rows:
            d = {"type": r["type"], "number": r["number"], "date": r["date"], "name": r["name"], "subtotal": r["subtotal"]}
            if has_tax_col:
                d["sales_tax_total"] = r.get("sales_tax_total", "")
            if has_tot_col:
                d["total"] = r.get("total", "")
            d["item"] = r["item"]
            for extra_k in ("sales_tax_rate", "sales_tax_item", "customer_tax_code", "sales_tax_on_lines", "on_document", "lines", "_unpaid"):
                if extra_k in r:
                    d[extra_k] = r[extra_k]
            aligned.append(d)
        rows = aligned
    return rows, sub_sums, tax_sums, total_sums, bool(rows) and all_have_total


def item_lines(replies, words: str) -> tuple:
    want = [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words.lower().split()]
    rows, groups, names = [], [], {}
    docs = [(kind, t, doc) for kind, reply in replies for t, doc in zip(rets(reply, _TXN[kind][0]), parse_transaction_detail(kind, reply))]
    docs.sort(key=lambda d: (d[1].findtext("TxnDate") or "", d[1].findtext("TimeCreated") or ""), reverse=True)
    for kind, t, doc in docs:
        tag, whole = _TXN[kind][1][0], {} if kind == "invoice" else _on_document(kind, t)
        found = [(rows, k, ln) for k, ln in enumerate(doc["lines"], 1) if k not in doc.get("subtotal_lines", [])]
        for g in t.iter(tag.replace("LineRet", "LineGroupRet")):
            found.append((groups, 0, {"item": _text(g, "ItemGroupRef/FullName") or "", "amount": _text(g, "TotalAmount") or ""}))
        taxed = _line_tax(kind, t, doc.get("subtotal_lines", []))
        for to, k, ln in found:
            names[ln.get("item") or ln.get("description") or ""] = None
            if all(w in ("%s %s" % (ln.get("item", ""), ln.get("description", ""))).lower() for w in want):
                if kind == "credit_memo":
                    ln = {**ln, **{x: ("-" + ln[x]).replace("--", "") for x in ("quantity", "amount") if ln.get(x) and ln[x].strip("-0.")}}
                to.append({**{x: doc[x] for x in ("number", "date", "name", "status") if x in doc}, "line": k, "type": KIND_LABELS[kind].capitalize(), **ln,
                           "on_document": whole if not to or to[-1]["doc"] is not doc else {},
                           "on_line": {"sales_tax": taxed[k]} if k in taxed else {}, "doc": doc})
    found = rows or groups
    order = [k for k in ("line", "number", "amount", "rate", "quantity", "type", "date", "name", "item", "description", "status") if any(k in r for r in found)]
    return [{**{k: r.get(k, "") for k in order}, **{k: r[k] for k in ("on_document", "on_line") if r[k]}} for r in found], len(docs), sorted(n for n in names if n)


_CENT = Decimal("0.01")
_ORDER_OPEN = {"purchase_order": ("ReceivedQuantity", "still_to_come", "still to come in"), "sales_order": ("Invoiced", "left_to_invoice", "left to invoice")}


def _number(el: ET.Element, path: str) -> Optional[Decimal]:
    try:
        d = Decimal(_text(el, path) or "")
    except InvalidOperation:
        return None
    return d if d.is_finite() and d >= 0 else None


def _line_to_come(el: ET.Element, done: str = "ReceivedQuantity") -> Optional[tuple]:
    closed, qty, got, amount = _bool(el, "IsManuallyClosed"), _number(el, "Quantity"), _number(el, done), _number(el, "Amount")
    if closed:
        return None if _text(el, "Amount") and amount is None else (Decimal(0), Decimal(0))
    if closed is None or got is None or amount is None or (qty is None and _text(el, "Quantity")):
        return None
    if got == 0:
        return qty, amount
    if qty is None or _text(el, "UnitOfMeasure"):
        return None
    if got >= qty and done != "Invoiced":
        return Decimal(0), Decimal(0)
    rate = _number(el, "Rate")
    if rate is None or (rate * qty).quantize(_CENT, ROUND_HALF_UP) != amount:
        return None
    if done == "Invoiced":
        if rate * Decimal(1).scaleb(min(0, qty.normalize().as_tuple().exponent, got.normalize().as_tuple().exponent)) % _CENT:
            return None
        if got >= qty:
            return Decimal(0), Decimal(0)
    return qty - got, (rate * (qty - got)).quantize(_CENT, ROUND_HALF_UP)


def still_to_come(t: ET.Element, kind: str = "purchase_order") -> list:
    (done, what, words), label, sales = _ORDER_OPEN[kind], KIND_LABELS[kind], kind == "sales_order"
    if not txn_is_open(kind, t):
        return [{"what": what, "count": 0, "amount": "0.00",
                 "text": "QuickBooks marks this %s as %s, so nothing on it is counted as %s." % (label, _txn_status(kind, t), words)}]
    tax = _number(t, "SalesTaxTotal") if sales and _text(t, "SalesTaxTotal") else Decimal(0)
    els = [el for el in t.iter(_TXN[kind][1][0]) if _text(el, "Amount") or _text(el, "Quantity")]
    left = [_line_to_come(el, done) for el in els]
    if None in left or tax is None or (sales and not els) or sum(_number(el, "Amount") or 0 for el in els) + tax != _number(t, "TotalAmount"):
        return []
    begun = any(_number(el, done) or (sales and _bool(el, "IsManuallyClosed")) for el in els)
    if begun and any(not _bool(el, "IsManuallyClosed") and (_number(el, "Quantity") is None or sales and (
            _text(el, "RatePercent") or _number(el, "Quantity") == 0 != _number(el, "Amount"))) for el in els):
        return []
    lines = []
    for el, (qty, amount) in zip(els, left):
        d = {k: v for k, v in _line(el).items() if k in ("item", "description")}
        if qty is not None:
            d["quantity"] = format(qty, "f")
        d["amount"] = format(amount, ",.2f")
        if _bool(el, "IsManuallyClosed"):
            d["status"] = "manually closed"
        lines.append(d)
    total = format(sum(a for _q, a in left), ",.2f")
    taxed = tax and any(a for _q, a in left)
    text = "What is %s on this %s totals %s%s at the order's own prices.%s" % (words, label, display.dollar(total), " before sales tax," if taxed else "",
                                                                              " Any sales tax comes on top." if taxed else "")
    if sales and not begun:
        total = format(_number(t, "TotalAmount"), ",.2f")
        text = "Nothing on this sales order is invoiced yet, so all of it is left to invoice: %s%s." % (display.dollar(total), ", sales tax of %s included" % display.dollar(format(tax, ",.2f")) if tax else "")
    return [{"what": what, "count": sum(1 for q, a in left if q or a), "amount": total, "text": text},
            {"what": what + "_by_line", "text": "What is %s on each line%s." % (words, ", before sales tax" if taxed else ""), "lines": lines}]




def _dd_cells(parsed, row) -> dict:
    d = {"number": "", "date": "", "name": "", "account": "", "amount": ""}
    for title, key in (("Num", "number"), ("Date", "date"), ("Name", "name"), ("Account", "account"), ("Amount", "amount")):
        for i, col in enumerate(parsed.columns):
            if col.strip().lower() == title.lower() and i < len(row.values) and row.values[i].strip():
                d[key] = row.values[i].strip()
    return d


def parse_deposit_detail(parsed) -> list:
    rows: list = []
    cur = None
    expect_top = True
    for r in parsed.rows:
        if r.kind == "text":
            continue
        if r.kind in ("subtotal", "total") or (r.kind == "data" and r.label.strip().upper() == "TOTAL"):
            expect_top = True
            continue
        if expect_top and r.label.strip():
            cur = {"type": r.label.strip(), **_dd_cells(parsed, r), "lines": []}
            rows.append(cur)
            expect_top = False
        elif cur is not None:
            line = _dd_cells(parsed, r)
            if r.label.strip():
                line = {"type": r.label.strip(), **line}
            cur["lines"].append(line)
    return rows




def open_pos_money_columns(parsed) -> list:
    return sorted({parsed.columns[i].strip().replace(" ", "_").lower().replace("_", " ").capitalize()
                   for i in range(len(parsed.columns)) if i < len(parsed.col_types) and parsed.col_types[i] == "AMTTYPE" and parsed.columns[i].strip()})


def parse_open_pos(parsed) -> tuple:
    keys = []
    for col in parsed.columns:
        k = col.strip().lower().replace(" ", "_")
        keys.append("number" if k == "num" else k)
    rows: list = []
    total = None
    for r in parsed.rows:
        if r.kind == "data":
            d = {k: v.strip() for k, v in zip(keys, r.values) if k}
            if any(d.values()):
                rows.append(d)
        elif r.kind == "total" and any(v.strip() for v in r.values):
            total = {"label": r.label or "Total", "values": {k.replace("_", " ").capitalize(): v.strip() for k, v in zip(keys, r.values) if k and v.strip()}}
    return rows, total


def parse_open_sales_orders(parsed) -> tuple:
    kinds = parsed.col_kinds
    if "TxnID" not in kinds or "OpenBalance" not in kinds:
        return {}, None
    at, amount = kinds.index("TxnID"), kinds.index("OpenBalance")
    total = next((r.values[amount].strip() for r in reversed(parsed.rows) if r.kind == "total"), None)
    return {r.values[at].strip(): r.values[amount].strip() for r in parsed.rows if r.kind == "data" and r.values[at].strip() and r.values[amount].strip()}, total or None
