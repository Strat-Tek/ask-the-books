from __future__ import annotations

import functools
import logging
import re
from collections import Counter
from decimal import Decimal
from typing import Optional

from . import display
from . import lookup_parse as lp
from .lookup_parse import ACCOUNT_TYPE_NAMES
from . import lookup_requests as lr
from . import qb_parse
from . import qb_requests
from . import report_parse as rp
from . import report_requests as rq
from .qb_errors import QbError, exc_token, put_limit_sentence, sentence_for, which_customer_key
from .tools import ToolOutput, _company, _parse_date

log = logging.getLogger("qbd")




def _sentence(key: str, **kw) -> str:
    return sentence_for(key, **kw)


def _fail(key: str, raw: str = "") -> ToolOutput:
    log.error("lookup tool error key=%s raw=%s", key, raw)
    return ToolOutput(_sentence(key), None, is_error=True)


class _Local(Exception):

    def __init__(self, key: str, raw: str = ""):
        super().__init__(key)
        self.key, self.raw = key, raw


def _guard(fn):

    @functools.wraps(fn)
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except QbError as e:
            return _fail(e.key, e.raw)
        except _Local as e:
            return _fail(e.key, e.raw)
        except Exception as e:
            log.exception("unexpected error in %s", fn.__name__)
            return _fail("E13_OWN", exc_token(e))

    return wrapper



_REFUSED_TEXT = re.compile(r"need[s]?\s+['\"]?view['\"]?\s+access|ask your quickbooks administrator", re.I)
_LIMITED_TEXT = re.compile(r"permitted to view|out of balance|limited", re.I)


_NOT_FOUND_500 = re.compile(r"could not be found in quickbooks", re.I)


def _query(session, xml: str, tool: str, missing_ok: bool = False):
    raw = session.request(xml, tool)
    reply = qb_parse.parse_reply(raw)
    if missing_ok and reply.status_code == "500" and _NOT_FOUND_500.search(reply.status_message or ""):
        log.info("reply status 500 (%s) treated as 'no such number'", reply.status_severity)
        return reply, False
    failed = reply.status_code not in ("", "0") and not qb_parse.is_empty_answer(reply)
    if failed and _REFUSED_TEXT.search(reply.status_message or ""):
        raise QbError("E5", raw="refused: %s" % qb_parse.status_only(reply))
    reply = qb_parse.checked_reply(raw)
    limited = reply.status_severity == "Warn" and bool(_LIMITED_TEXT.search(reply.status_message or ""))
    return reply, limited


def _page_has_rows(reply) -> bool:
    return any(child.tag.endswith("Ret") for child in reply.element)


def _read_all(session, xml: str, tool: str, not_found_ok: bool = False):
    reply, limited = _query(session, qb_requests.iterate(xml, "Start"), tool, missing_ok=not_found_ok)
    if not_found_ok and reply.status_code == "500":
        return reply, limited, True
    if reply.status_code not in ("", "0"):
        has_rows = _page_has_rows(reply)
        if reply.status_code == "1" and not has_rows and not reply.iterator_remaining:
            return reply, limited, False
        if reply.status_code == "1" and has_rows and reply.iterator_remaining == 0:
            return reply, limited, False
        if not limited:
            raise QbError("E13", raw="%s Start page answered %s with rows=%s and iteratorRemainingCount=%s"
                          % (reply.request_name, qb_parse.status_only(reply), has_rows, reply.iterator_remaining))
    merged = reply.element
    page = reply
    while True:
        if page.iterator_remaining is None:
            raise QbError("E13", raw="%s page has no iteratorRemainingCount" % page.request_name)
        if page.iterator_remaining == 0:
            return reply, limited, False
        if not page.iterator_id:
            raise QbError("E13", raw="%s page has iteratorRemainingCount %d and no iteratorID" % (page.request_name, page.iterator_remaining))
        page, page_limited = _query(session, qb_requests.iterate(xml, "Continue", page.iterator_id), tool)
        limited = limited or page_limited
        finished_with_rows = page.status_code == "1" and _page_has_rows(page) and page.iterator_remaining == 0
        if page.status_code not in ("", "0") and not (page_limited and _page_has_rows(page)) and not finished_with_rows:
            raise QbError("E13", raw="%s Continue page answered %s" % (page.request_name, qb_parse.status_only(page)))
        for child in list(page.element):
            merged.append(child)




def _max_rows(value, default: int, hard: int = lr.HARD_CAP) -> int:
    if value is None:
        return default
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise _Local("B7", "bad max_rows %r" % (value,))
    if not 1 <= n <= hard:
        raise _Local("B7", "max_rows out of range %r" % n)
    return n


def _clean_name(name, required: bool = False) -> Optional[str]:
    n = (name or "").strip() if isinstance(name, str) or name is None else str(name).strip()
    if required and not n:
        raise _Local("B6", "name missing")
    return n or None


def _period_args(period, from_date, to_date):
    f = _parse_date(from_date) if from_date else None
    t = _parse_date(to_date) if to_date else None
    if f and t and f > t:
        raise _Local("B4", "from_date after to_date")
    if f or t:
        label = "%s to %s" % (f.isoformat() if f else "the start", t.isoformat() if t else "the end")
        return None, f, t, label
    if not period:
        raise _Local("E17", "no period and no dates")
    p = str(period).strip().lower()
    if p not in lr.PERIOD_WORDS:
        raise _Local("B4", "unknown period word %r" % period)
    return p, None, None, lr.PERIOD_PHRASES[p]


def _cut(rows: list, cap: int, truncated_by_quickbooks: bool = False):
    partial = len(rows) > cap or truncated_by_quickbooks
    return rows[:cap], partial


def _tail(limited: bool, total: int, shown: int) -> str:
    bits = []
    if total > shown:
        bits.append(lr.FIRST_OF.format(shown, total))
    if limited:
        bits.append(_sentence("L1"))
    return " ".join(bits)


_CUT_AND_EMPTY = ("QuickBooks sent no {kind} for this sign-in, and it says that this sign-in may not see every kind of transaction. "
                  "So there may be some that are not shown.")


def _nothing(head: str, kind: str, s: dict, none=None, note: str = "") -> ToolOutput:
    said = _CUT_AND_EMPTY.format(kind=kind) if s["limited"] else _sentence("N4", kind=kind) if none is None else none
    said = [x for x in (said, note) if x]
    return ToolOutput("%s %s" % (head, " ".join(said)), {**s, "notices": said} if s["limited"] or note == PAYMENTS_ONLY else s)


def _with_limit(out: "ToolOutput", total: int, shown: int) -> "ToolOutput":
    put_limit_sentence(out, _tail(False, total, shown))
    return out


def _look_only(session) -> bool:
    return bool(getattr(session, "look_only", False))




def _customer_detail(c: dict) -> str:
    bits = []
    if "balance" in c:
        bits.append("balance %s" % display.dollar(display.money_value(c["balance"])))
    for key, label in (("terms", "terms"), ("phone", "phone"), ("email", "e-mail"), ("bill_to", "bill-to address"), ("contact", "contact")):
        if key in c:
            bits.append("%s %s" % (label, c[key]))
    return "%s: %s" % (c["name"], "; ".join(bits) if bits else "QuickBooks showed no other details to this sign-in")


def _exact_name_rows(session, xml: str, tool: str):
    reply, limited = _query(session, xml, tool, missing_ok=True)
    return reply, limited


def _last_first(name: str) -> Optional[str]:
    words = name.split()
    return "%s, %s" % (words[1], words[0]) if len(words) == 2 and "," not in name else None


_NAMES = {"customers": ("customer", lr.customer_query, lp.parse_customers, True), "vendors": ("vendor", lr.vendor_query, lp.parse_vendors, True),
          "items": ("item", lr.item_query, lp.parse_any_items, True), "accounts": ("account", lr.account_query, lp.parse_accounts, False),
          "classes": ("class", lr.class_query, lp.parse_classes, False), "terms": ("standard terms", lr.terms_query, lp.parse_terms, False),
          "employees": ("employee", lr.employee_query, lp.parse_employees, False)}


def _not_found(session, tool: str, kind: str, head: str, none: str, s: dict, *words) -> ToolOutput:
    one, query, parse, pages = _NAMES[kind]
    for w in words:
        xml = query(w, max_returned=lr.PAGE_ROWS if pages else lr.EXCEL_CAP, for_excel=not pages).replace("<ActiveStatus>ActiveOnly<", "<ActiveStatus>All<", 1)
        reply, cut = (_read_all if pages else _query)(session, xml, tool)[:2]
        rows = parse(reply)
        names = [r["name"] for r in (lp.customer_unit(rows, include_jobs=False) if kind == "customers" else rows)]
        if names:
            said = "QuickBooks has no active %s%s. %s" % (one, " whose name contains that" if w else "", ("%s is marked inactive in QuickBooks." if len(names) == 1 else
                                                                                 "These are marked inactive in QuickBooks: %s.") % "; ".join(names))
            return ToolOutput(" ".join(x for x in (head, said, _tail(cut or s["limited"], 0, 0)) if x), {**s, "limited": bool(cut or s["limited"]), "notices": [said]})
    return ToolOutput("%s %s" % (head, none), s)


@_guard
def look_up_customer(session, name=None, for_excel=False) -> ToolOutput:
    n = _clean_name(name, required=True)
    company = _company(session, "look_up_customer")
    exact_reply, limited = _exact_name_rows(session, lr.customer_by_full_name(n), "look_up_customer")
    exact_hit = [r for r in lp.parse_customers(exact_reply) if r["name"].lower() == n.lower()]
    if len(exact_hit) == 1:
        c = exact_hit[0]
        text = "%s - Customer lookup - Search: %s (QuickBooks' own record). %s. %s" % (company, n, _customer_detail(c), _tail(limited, 1, 1))
        return ToolOutput(text, _struct(company, "Customer lookup", "", [c], limited, False, session, "CustomerQueryRq", search=n, search_label="Search: %s" % n))
    reply, limited, _nf = _read_all(session, lr.customer_query(n, max_returned=lr.PAGE_ROWS, active="ActiveOnly"), "look_up_customer")
    allrows = lp.customer_unit(lp.parse_customers(reply), include_jobs=False)
    swapped = _last_first(n) if not allrows else None
    if swapped:
        reply, limited, _nf = _read_all(session, lr.customer_query(swapped, max_returned=lr.PAGE_ROWS, active="ActiveOnly"), "look_up_customer")
        allrows = lp.customer_unit(lp.parse_customers(reply), include_jobs=False)
    if not allrows:
        return _not_found(session, "look_up_customer", "customers", "%s - Customer lookup - Search: %s." % (company, n), _sentence("N1"),
                          _struct(company, "Customer lookup", "", [], limited, False, session, "CustomerQueryRq", search=n, search_label="Search: %s" % n,
                                  notes_for_claude=[_sentence("N1_STOP")]), *filter(None, (n, swapped)))
    if len(allrows) == 1:
        c = allrows[0]
        text = "%s - Customer lookup - Search: %s (QuickBooks' own record). %s. %s" % (company, n, _customer_detail(c), _tail(limited, 1, 1))
        return ToolOutput(text, _struct(company, "Customer lookup", "", [c], limited, False, session, "CustomerQueryRq", search=n, search_label="Search: %s" % n))
    key = which_customer_key("WHICH_CUSTOMER", allrows)
    text = ("%s - Customer lookup - Search: %s. %s Names: %s. %s"
            % (company, n, _sentence(key, n=len(allrows), words=n), "; ".join(r["name"] for r in allrows),
               _tail(limited, 0, 0)))
    s = _struct(company, "Customer lookup", "", allrows, limited, False, session, "CustomerQueryRq", search=n, search_label="Search: %s" % n, rows_more_in_chat=0, matched=len(allrows))
    s["ambiguous"] = True
    return ToolOutput(text.strip(), s)


NO_TOTAL = "The subtotal, the sales tax%s QuickBooks gave for %s do not fit together, so no total is given."


PAYMENTS_ONLY = "Sales receipts are not in this list."


def _no_total(rows) -> list:
    held = [r for r in rows if (r.get("type") or "").lower() in ("invoice", "estimate", "sales order", "sales receipt", "credit memo") and r.get("subtotal") and not r.get("total")]
    if not held:
        return []
    inv = [r for r in held if (r.get("type") or "").lower() == "invoice"]
    other = [r for r in held if (r.get("type") or "").lower() != "invoice"]
    out = []
    if inv:
        out.append(NO_TOTAL % (", the applied amount and the open balance", ", ".join("%s %s" % (r["type"], r.get("number") or "(no number)") for r in inv)))
    if other:
        out.append(NO_TOTAL % (" and the total", ", ".join("%s %s" % (r["type"], r.get("number") or "(no number)") for r in other)))
    return out


def _struct(company, report, period_label, rows, limited, partial, session, source, **extra) -> dict:
    d = {
        "company": company,
        "report": report,
        "period_label": period_label,
        "rows": rows,
        "limited": limited,
        "partial": partial,
        "look_only": _look_only(session),
        "source_request": source,
    }
    d.update(extra)
    return d



LIST_KINDS = ("customers", "vendors", "accounts", "items", "classes", "terms", "employees")
_LIST_TITLES = {
    "customers": "Customer list", "vendors": "Vendor list", "accounts": "Chart of accounts",
    "items": "Item list", "classes": "Class list", "terms": "Standard terms list", "employees": "Employee list (names only)",
}


SALES_MONEY = (("subtotal", "subtotal"), ("sales_tax_total", "sales tax"), ("total", "total"))


def _line_for(kind: str, r: dict) -> str:
    if kind in ("customers", "vendors"):
        return "%s %s" % (r["name"], display.dollar(display.money_value(r["balance"]))) if "balance" in r else r["name"]
    if kind == "accounts":
        bits = [r["name"]]
        if "type" in r:
            bits.append("(%s)" % ACCOUNT_TYPE_NAMES.get(r["type"], r["type"]))
        if "balance" in r:
            bits.append(display.dollar(display.money_value(r["balance"])))
        return " ".join(bits)
    if kind == "items":
        bits = ["%s %s" % (w, r[k]) for k, w in (("quantity_on_hand", "on hand"), ("reorder_point", "reorder point"), ("build_point", "build point")) if k in r]
        if bits:
            return "%s (%s)" % (r["name"], ", ".join(bits))
        return "%s (%s)" % (r["name"], r["type"]) if "type" in r else r["name"]
    if kind == "terms":
        bits = [r["name"]]
        if "due_in_days" in r:
            bits.append("due in %s days" % r["due_in_days"])
        return " ".join(bits) if len(bits) == 1 else "%s (%s)" % (bits[0], ", ".join(bits[1:]))
    if kind == "employees":
        if r.get("is_active") is False:
            return "%s (not active)" % r["name"]
        return r["name"]
    return r["name"]


def _dec(text) -> Decimal:
    return qb_parse.to_decimal(text)


NONE_SHOWN_NOTE = "none_shown names what QuickBooks shows none of for that vendor: say that QuickBooks shows none; do not say why."
BUILD_POINT_NOTE = "An item with build_point is an inventory assembly: call that figure its build point. QuickBooks' own stock report shows it in the reorder point column."
NO_QUANTITY_NOTE = "An item without quantity_on_hand: QuickBooks sent no quantity for it. Say so; never call it 0, and never say whether it is low."
LOW_BY_NAME_NOTE = ("Asked by name: every item that matches is read, low or not, and the low ones stand first. stock_status says of each item whether it is low, measured by QuickBooks' own reorder point "
                    "or build point. Where it says that this cannot be judged, say so and why; never that the item is not low.")
MORE_LOW_NOTE = "More items of that name are low than the rows shown: say so."
NO_POINT_NOTE = "Only if the question is whether an item is running low: for an inventory item without a point say that QuickBooks has no reorder point for it, never that it is not low."


def _stock_status(r: dict) -> str:
    if r.get("type") not in ("Inventory", "InventoryAssembly"):
        return "not a stock item: QuickBooks keeps no quantity for it"
    if "quantity_on_hand" not in r:
        return "cannot be judged: QuickBooks sent no quantity"
    point = r.get("reorder_point", r.get("build_point"))
    if point is None:
        return "cannot be judged: no %s point in QuickBooks" % ("reorder" if r["type"] == "Inventory" else "build")
    return "low" if _dec(r["quantity_on_hand"]) <= _dec(point) else "not low"


@_guard
def list_lookup(session, kind=None, name=None, only_low_stock=False, sort_by_quantity=False,
                include_jobs=False, include_inactive=False, max_rows=None, for_excel=False) -> ToolOutput:
    if kind not in LIST_KINDS:
        raise _Local("B5", "bad kind %r" % (kind,))
    n = _clean_name(name)
    cap = lr.EXCEL_CAP if for_excel else _max_rows(max_rows, lr.DEFAULT_ROWS)
    big = lr.EXCEL_CAP + 1
    company = _company(session, "list_lookup")

    if kind == "customers":
        reply, limited, _nf = _read_all(session, lr.customer_query(n, max_returned=lr.PAGE_ROWS, balances_only=True), "list_lookup")
        raw_rows = lp.parse_customers(reply)
        rows = lp.customer_unit(raw_rows, include_jobs=bool(include_jobs))
        source = "CustomerQueryRq"
    elif kind == "vendors":
        reply, limited, _nf = _read_all(session, lr.vendor_query(n, max_returned=lr.PAGE_ROWS, with_phone=True, with_contact=bool(n)), "list_lookup")
        raw_rows = rows = lp.parse_vendors(reply)
        for r in rows if n else []:
            none = [w for k, w in (("contact", "contact"), ("phone", "phone"), ("account_number", "account number"), ("terms", "terms")) if k not in r]
            if none:
                r["none_shown"] = none
        source = "VendorQueryRq"
    elif kind == "accounts":
        reply, limited = _query(session, lr.account_query(n, max_returned=big, for_excel=True), "list_lookup")
        raw_rows = rows = lp.parse_accounts(reply)
        source = "AccountQueryRq"
    elif kind == "classes":
        reply, limited = _query(session, lr.class_query(n, max_returned=big, for_excel=True), "list_lookup")
        raw_rows = rows = lp.parse_classes(reply)
        source = "ClassQueryRq"
    elif kind == "terms":
        reply, limited = _query(session, lr.terms_query(n, max_returned=big, for_excel=True), "list_lookup")
        raw_rows = rows = lp.parse_terms(reply)
        source = "StandardTermsQueryRq"
    elif kind == "employees":
        active = "All" if include_inactive else "ActiveOnly"
        reply, limited = _query(session, lr.employee_query(n, max_returned=big, for_excel=True, active=active), "list_lookup")
        raw_rows = rows = lp.parse_employees(reply)
        source = "EmployeeQueryRq"
    else:
        low_by_name = bool(n and only_low_stock)
        only_low_stock = bool(only_low_stock and not n)
        stock_view = bool(only_low_stock or sort_by_quantity) and not n
        if stock_view:
            reply, limited, _nf = _read_all(session, lr.item_inventory_query(n, max_returned=lr.PAGE_ROWS), "list_lookup")
            raw_rows = rows = lp.parse_inventory_items(reply)
            source = "ItemQueryRq"
            if only_low_stock:
                with_point = [r for r in rows if "reorder_point" in r or "build_point" in r]
                if not with_point:
                    return ToolOutput("%s - Item list. %s" % (company, _sentence("N6")),
                                      _struct(company, "Item list", "", [], limited, False, session, source, search="low stock", search_label="Items at or below their reorder point"))
                if all("quantity_on_hand" in r for r in with_point):
                    rows = [r for r in with_point if _dec(r["quantity_on_hand"]) <= _dec(r["reorder_point"] if "reorder_point" in r else r["build_point"])]
                else:
                    only_low_stock, sort_by_quantity = False, True
            if sort_by_quantity:
                rows = sorted(rows, key=lambda r: ("quantity_on_hand" in r, _dec(r.get("quantity_on_hand", "0"))), reverse=True)
        else:
            reply, limited, _nf = _read_all(session, (lr.item_inventory_query if n else lr.item_query)(n, max_returned=lr.PAGE_ROWS), "list_lookup")
            raw_rows = rows = lp.parse_any_items(reply)
            source = "ItemQueryRq"
            if n and sort_by_quantity:
                rows = sorted(rows, key=lambda r: ("quantity_on_hand" in r, _dec(r.get("quantity_on_hand", "0"))), reverse=True)
            if low_by_name:
                for r in rows:
                    r["stock_status"] = [_stock_status(r)]
                rows = sorted(rows, key=lambda r: (r["stock_status"] != ["low"], not r["stock_status"][0].startswith("cannot")))
                sort_by_quantity = False

    title = _LIST_TITLES[kind]
    if kind == "items" and only_low_stock:
        title = "Items at or below their reorder point"
    elif kind == "items" and sort_by_quantity:
        title = "Items by quantity on hand"
    label = n if n else "all"
    slabel = ("Search: %s" % n) if n else "All %s%s" % ("" if include_inactive and kind == "employees" else "active ", kind)
    sword = n or "all"
    if kind == "items" and (only_low_stock or sort_by_quantity):
        slabel = "%s, search: %s" % (title, n) if n else title
        sword = n or title
    heading = title if slabel == title else "%s - %s" % (title, slabel)
    if not rows:
        if n and kind == "customers":
            return _not_found(session, "list_lookup", kind, "%s - %s." % (company, heading), _sentence("N1"),
                              _struct(company, title, "", [], limited, False, session, source, search=sword, search_label=slabel, notes_for_claude=[_sentence("N1_STOP")]), n)
        none = _sentence("N2") if n and kind == "vendors" else "QuickBooks has no entries that match. %s" % _tail(limited, 0, 0)
        return _not_found(session, "list_lookup", kind, "%s - %s." % (company, heading), none,
                          _struct(company, title, "", [], limited, False, session, source, search=sword, search_label=slabel),
                          *([n] if not (include_inactive and kind == "employees") and (n or kind in ("classes", "terms", "employees")) else []))

    shown, partial = _cut(rows, cap)
    extra = {"rows_more_in_chat": len(rows) - len(shown)}
    listing = "; ".join(_line_for(kind, r) for r in shown)
    if kind == "vendors" and any("none_shown" in r for r in shown):
        extra["notes_for_claude"] = [NONE_SHOWN_NOTE]
    if kind == "items" and (n or only_low_stock or sort_by_quantity):
        stock = [r for r in rows if r.get("type", "Inventory") in ("Inventory", "InventoryAssembly")]
        extra["notes_for_claude"] = [BUILD_POINT_NOTE] * any("build_point" in r for r in shown) + [NO_QUANTITY_NOTE] * any("quantity_on_hand" not in r for r in stock)
        if low_by_name:
            extra["notes_for_claude"] += [LOW_BY_NAME_NOTE] + [MORE_LOW_NOTE] * any(r["stock_status"] == ["low"] for r in rows[len(shown):])
        elif n and any("reorder_point" not in r and "build_point" not in r for r in stock):
            extra["notes_for_claude"].append(NO_POINT_NOTE)
    text = "%s - %s (QuickBooks' own list, %d shown). %s. %s" % (company, heading, len(shown), listing, _tail(limited, len(rows), len(shown)))
    return _with_limit(ToolOutput(text, _struct(company, title, "", shown, limited, partial, session, source, search=sword, search_label=slabel, **extra)),
                       len(rows), len(shown))



TXN_KINDS = tuple(lr.ALL_KIND_TO_QUERY)
GET_TXN_KINDS = tuple(lr.GET_KIND_TO_QUERY)
TXN_STATUSES = tuple(lr.PAID_STATUS)
_KIND_PLURAL = {"invoice": "invoices", "estimate": "estimates", "sales_order": "sales orders", "bill": "bills",
                "payment_received": "payments received", "deposit": "deposits", "purchase_order": "purchase orders",
                "sales_receipt": "sales receipts", "credit_memo": "credit memos"}
_KIND_TITLE = {"invoice": "Invoices", "estimate": "Estimates", "sales_order": "Sales orders", "bill": "Bills",
               "payment_received": "Payments received", "deposit": "Deposits", "purchase_order": "Purchase orders",
               "sales_receipt": "Sales receipts", "credit_memo": "Credit memos"}
_CLIENT_OPEN_KINDS = ("invoice", "estimate", "sales_order", "purchase_order")


def _resolve_party(session, tool: str, kind: str, name: str):
    is_vendor = kind in lr.VENDOR_KINDS
    exact_reply, _l0 = _exact_name_rows(session, lr.vendor_by_full_name(name) if is_vendor else lr.customer_by_full_name(name, balances_only=True), tool)
    exact_rows = lp.parse_vendors(exact_reply) if is_vendor else lp.parse_customers(exact_reply)
    hit = [r["name"] for r in exact_rows if r["name"].lower() == name.lower()]
    if len(hit) == 1:
        return hit[0], None, []
    if is_vendor:
        reply, _lim, _nf = _read_all(session, lr.vendor_query(name, max_returned=lr.PAGE_ROWS, active="All"), tool)
        names = [r["name"] for r in lp.parse_vendors(reply)]
        none_key = "N2"
    else:
        reply, _lim, _nf = _read_all(session, lr.customer_query(name, max_returned=lr.PAGE_ROWS, active="All", balances_only=True), tool)
        names = [r["name"] for r in lp.customer_unit(lp.parse_customers(reply), include_jobs=False)]
        swapped = _last_first(name) if not names else None
        if swapped:
            reply, _lim, _nf = _read_all(session, lr.customer_query(swapped, max_returned=lr.PAGE_ROWS, active="All", balances_only=True), tool)
            names = [r["name"] for r in lp.customer_unit(lp.parse_customers(reply), include_jobs=False)]
        none_key = "N1"
    if not names:
        return None, none_key, []
    exact = [x for x in names if x.lower() == name.lower()]
    if len(exact) == 1:
        return exact[0], None, []
    if len(names) == 1:
        return names[0], None, []
    return None, "AMBIGUOUS", names


def _deposit_text(r: dict) -> str:
    bits = ["%s %s" % (r["type"], r["number"]) if r.get("number") else r["type"]]
    for k in ("date", "name"):
        if r.get(k):
            bits.append(r[k])
    if r.get("account"):
        bits.append("account %s" % r["account"])
    if r.get("amount"):
        bits.append("amount %s" % display.dollar(display.money_value(r["amount"])))
    return ", ".join(bits)


def _deposit_detail(session, company, cap, per, f, t, period_label) -> ToolOutput:
    p = _report_period(per, f, t)
    reply, _lim = _query(session, lr.deposit_detail(p), "find_transactions")
    parsed = rp.parse(reply) if reply.element.find("ReportRet") is not None else rp.ParsedReport("", "", "", [])
    rows = lp.parse_deposit_detail(parsed)
    limited = rp.classify(reply, bool(rows)) == "limited"
    source = "GeneralDetailReportQueryRq"
    if not rows:
        return _nothing("%s - Deposits." % company, "deposits", _struct(company, "Deposits", period_label, [], limited, False, session, source, status="all"))
    shown, partial = _cut(rows, cap)
    when = period_label if (f or t or per == "all") else "%s (QuickBooks works out those dates itself)" % period_label
    text = "%s - Deposits (QuickBooks' own Deposit Detail report), period: %s (%d shown). %s. %s" % (
        company, when, len(shown), "; ".join(_deposit_text(r) for r in shown), _tail(limited, len(rows), len(shown)))
    return _with_limit(ToolOutput(text, _struct(company, "Deposits", period_label, shown, limited, partial, session, source, status="all",
                                                 sheet_label_key="type")), len(rows), len(shown))


def _report_period(per, f, t) -> "rq.Period":
    if f or t:
        if not (f and t):
            raise _Local("E17", "only one of from/to given")
        return rq.Period(None, f, t)
    return rq.Period(per)


def _po_text(r: dict) -> str:
    bits = ["%s %s" % (r.get("type", "Purchase Order"), r["number"]) if r.get("number") else r.get("type", "Purchase Order")]
    for k, lab in (("date", ""), ("name", ""), ("memo", "memo "), ("deliv_date", "delivery "), ("amount", "amount "), ("open_balance", "open balance ")):
        if r.get(k):
            bits.append(lab + (display.dollar(display.money_value(r[k])) if k in ("amount", "open_balance") else r[k]))
    return ", ".join(bits)


def _txn_scope(party_name, kind: str, status: str) -> str:
    if status == "all":
        st = ""
    elif kind == "bill" and status in ("open", "unpaid"):
        st = "unpaid"
    else:
        st = status
    who = (party_name or "").strip()
    if who and st:
        return "%s (%s)" % (who, st)
    return who or st


def _open_purchase_orders(session, company, cap, vendor, per, f, t, period_label) -> ToolOutput:
    reply, _lim = _query(session, lr.open_purchase_orders(_report_period(per, f, t)), "find_transactions")
    parsed = rp.parse(reply) if reply.element.find("ReportRet") is not None else rp.ParsedReport("", "", "", [])
    rows, total = lp.parse_open_pos(parsed)
    if vendor:
        rows = [r for r in rows if vendor.lower() in r.get("name", "").lower()]
        total = None
    if vendor:
        uniq = {r.get("name", "").strip() for r in rows if r.get("name", "").strip()}
        who_po = next(iter(uniq)) if len(uniq) == 1 else 'vendor name contains "%s"' % vendor
        scope = "%s (open)" % who_po
    else:
        scope = "open"
    limited = rp.classify(reply, bool(rows)) == "limited"
    source = "GeneralDetailReportQueryRq"
    if not rows:
        return _nothing("%s - Purchase orders." % company, "purchase orders that match those choices",
                        _struct(company, "Purchase orders", period_label, [], limited, False, session, source, status="open", report_scope=scope), _sentence("N4", kind="purchase orders"))
    shown, partial = _cut(rows, cap)
    when = period_label if (f or t or per == "all") else "%s (QuickBooks works out those dates itself)" % period_label
    tail = ""
    if total and not partial:
        po_money = set(lp.open_pos_money_columns(parsed))
        tail = " Total line (QuickBooks' own): %s." % ", ".join(
            "%s %s" % (k.lower(), display.dollar(display.money_value(v)) if k in po_money else v) for k, v in total["values"].items())
    text = "%s - Purchase orders (QuickBooks' own Open Purchase Orders report), period: %s (%d shown). %s.%s %s" % (
        company, when, len(shown), "; ".join(_po_text(r) for r in shown), tail, _tail(limited, len(rows), len(shown)))
    extra = {"total_row": total, "money_columns": lp.open_pos_money_columns(parsed)} if total and not partial else {}
    return _with_limit(ToolOutput(text, _struct(company, "Purchase orders", period_label, shown, limited, partial, session, source,
                                                 status="open", sheet_label_key="type", report_scope=scope, **extra)), len(rows), len(shown))


SESSION_ERRORS = ("E1", "E6", "E8", "E8_NOT_SENT", "E9", "E10", "E11", "E25", "E26", "E26C", "E27")

TOTAL_COUNTS_OTHER_ROWS = "This total also counts the open credits and payments on that report."
PENDING_SHEET = "This file ends with QuickBooks' own Pending Sales report, all dates (%s). Pending sales are not yet posted in QuickBooks and are not counted in what customers owe."
PENDING_PART = "; QuickBooks did not send all of it, so there is no total"
PENDING_NO_TOTAL = " The pending sales have no total here, because QuickBooks gave no total for just these lines."


_REPORTS_REFUSED = object()


SO_COLUMNS = ["TxnType", "Date", "RefNumber", "Name", "Amount", "OpenBalance", "TxnID"]
SO_BALANCE = "The balance is what QuickBooks still has open on %s, any sales tax included; the total is the whole order."
SO_NO_BALANCE = "QuickBooks gave no open balance for %s: the total shown there is the whole order, and part of it may be invoiced already."


def _open_order_balances(session, tool: str, customer=None) -> tuple:
    try:
        reply, limited = _query(session, rq.general_detail("OpenSalesOrderByCustomer", rq.Period("all"), basis=None, entity=customer, with_children=bool(customer),
                                                           columns=SO_COLUMNS), tool)
        left, total = lp.parse_open_sales_orders(rp.parse(reply))
        return left, None if limited or rp.classify(reply, True) == "limited" else total
    except Exception as e:
        log.warning("open sales orders report failed (%s); the orders are given without an open balance", getattr(e, "key", type(e).__name__))
        return {}, None


def _with_open_balances(session, rows: list, customer) -> tuple:
    left, total = _open_order_balances(session, "find_transactions", customer)
    ids = [r.get("txn_id") for r in rows]
    without = [r for r in rows if r.get("txn_id") not in left]
    said = [SO_BALANCE % "each order"] if len(without) < len(rows) else []
    if without:
        said.append(SO_NO_BALANCE % (("these orders" if len(rows) > 1 else "this order") if not said else ", ".join("sales order %s" % (r.get("number") or "(no number)") for r in without)))
    if said and len(without) < len(rows):
        last = ("status", "txn_id")
        rows = [{**{k: v for k, v in r.items() if k not in last}, "balance": left.get(r.get("txn_id"), ""), **{k: r[k] for k in last if k in r}} for r in rows]
    return rows, said, total if sorted(left) == sorted(str(i) for i in ids) else None


def _pending_sales(session, pend_reply, pend_rep) -> dict:
    found = lp.parse_pending_sales(pend_rep)
    rows, total = found["rows"], found["total"]
    if rp.classify(pend_reply, True) == "limited":
        total = None
    elif rows and found["others"]:
        total = None
        try:
            reply, _l = _query(session, rq.general_detail("PendingSales", rq.Period("all"), basis=None, txn_types=list(lp.PENDING_FORMS)), "find_transactions")
            again = lp.parse_pending_sales(rp.parse(reply))
            if rp.classify(reply, True) != "limited" and not again["others"] and again["rows"] == rows and again["total"] != found["total"]:
                total = again["total"]
        except Exception as e:
            log.warning("Pending Sales by type failed (%s); the pending rows are given without a total", getattr(e, "key", type(e).__name__))
    return {"rows": rows, "total": total}


def _open_invoices_by_report(session, company, cap, period_label, for_excel=False):
    try:
        open_reply, _l1 = _query(session, rq.general_detail("OpenInvoices", rq.Period("today"), basis=None), "find_transactions")
        pend_reply, _l2 = _query(session, rq.general_detail("PendingSales", rq.Period("all"), basis=None), "find_transactions")
        open_rep = rp.parse(open_reply)
        pend_rep = rp.parse(pend_reply)
    except QbError as e:
        if e.key in SESSION_ERRORS:
            raise
        log.warning("open-invoice reports failed (%s)", e.key)
        return _REPORTS_REFUSED if e.key == "E5" else None
    n_pending = lp.count_pending_invoice_rows(pend_rep)
    if n_pending is None:
        log.warning("PendingSales has no Type column; the open-invoice report route is not used (the invoices are read)")
        return None
    rows = lp.parse_open_invoices(open_rep)
    pending = _pending_sales(session, pend_reply, pend_rep)
    out = _build_open_invoices(session, company, cap, period_label, for_excel, open_reply, pend_reply, open_rep, rows, n_pending, pending)
    if not for_excel:
        out.excel_twin = _build_open_invoices(session, company, cap, period_label, True, open_reply, pend_reply, open_rep, rows, n_pending, pending)
    return out


def _build_open_invoices(session, company, cap, period_label, for_excel, open_reply, pend_reply, open_rep, rows, n_pending, pending):
    cut = rp.classify(open_reply, bool(rows)) == "limited"
    pend_cut = rp.classify(pend_reply, True) == "limited"
    source = "GeneralDetailReportQueryRq"
    extra = {"pending_left_out": n_pending, "report_scope": "open"}
    pending_note = ""
    if n_pending:
        if pend_cut:
            pending_note = _sentence("N11_ALL") if n_pending == 1 else _sentence("N10_ALL", n=n_pending)
        else:
            pending_note = _sentence("N9_ALL") if n_pending == 1 else _sentence("N8_ALL", n=n_pending)
    pending = pending if for_excel else {}
    if pending.get("rows"):
        n = len(pending["rows"])
        extra["pending_sales"] = pending
        kinds = ", ".join("%d %s" % (c, k) for k, c in Counter(r["type"] for r in pending["rows"]).most_common())
        extra["pending_note"] = PENDING_SHEET % ("%d %s: %s%s" % (n, "line" if n == 1 else "lines", kinds, PENDING_PART if pend_cut else "")) + ("" if pend_cut or pending["total"] else PENDING_NO_TOTAL)
    if not rows:
        alone = pending.get("rows")
        return _nothing("%s - %s." % (company, _KIND_TITLE["invoice"]), "posted invoices" if n_pending else "invoices",
                        _struct(company, _KIND_TITLE["invoice"], period_label, [], cut, False, session, source, **extra),
                        _sentence("N4_ALL") if alone or pending_note else None, "" if alone else pending_note)
    shown, partial = _cut(rows, cap)
    if for_excel:
        extra["sheet_note"] = _sentence("OI_SHEET")
    count_note = ""
    if not cut:
        extra["invoice_count"] = len(rows)
        extra["rows_more_in_chat"] = max(0, len(rows) - len(shown))
        count_note = " QuickBooks' Open Invoices report lists %d %s." % (len(rows), "invoice" if len(rows) == 1 else "invoices")
    lines = []
    for r in shown:
        bits = ["%s %s" % (r["type"], r.get("number", "(no number)"))]
        for k in ("date", "name"):
            if k in r:
                bits.append(r[k])
        if "balance" in r:
            bits.append("balance %s" % display.dollar(display.money_value(r["balance"])))
        lines.append(", ".join(bits))
    total = None if cut else lp.open_invoices_total(open_rep)
    tail_total = ""
    if total:
        tail_total = " Total line (QuickBooks' own): balance %s." % display.dollar(total["values"]["Balance"])
        if lp.open_invoices_has_other_rows(open_rep):
            tail_total += " " + TOTAL_COUNTS_OTHER_ROWS
            extra["total_counts_other_rows"] = True
        extra["total_row"] = total
        extra["money_columns"] = ["Balance"]
    text = "%s - %s, open, period: %s (%d shown).%s %s.%s %s%s" % (
        company, _KIND_TITLE["invoice"], period_label, len(shown), count_note, "; ".join(lines), tail_total,
        pending_note + " " if pending_note else "", _tail(cut, len(rows), len(shown)))
    return _with_limit(ToolOutput(text, _struct(company, _KIND_TITLE["invoice"], period_label, rows if for_excel else shown, cut, False if for_excel else partial,
                                                 session, source, status="open", **extra)), 0 if for_excel else len(rows), len(shown))


def _sort_newest_first(reply, tag: str) -> None:
    el = reply.element
    slots = [i for i, c in enumerate(el) if c.tag == tag]
    ordered = sorted((el[i] for i in slots), key=lambda c: ((c.findtext("TxnDate") or ""), (c.findtext("TimeCreated") or "")), reverse=True)
    for i, c in zip(slots, ordered):
        el[i] = c


def _doc_words(r: dict) -> list:
    return [
        "%s %s" % (k.replace("_total", "").replace("_", " "), display.dollar(display.money_value(v)) if k in ("sales_tax_total", "total", "credit_remaining") else v)
        for k, v in r.get("on_document", {}).items()
    ]


def _lines_with_item(session, company, replies, refused, limited, words, full_name, status, period_label, cap_rows) -> ToolOutput:
    rows, n_read, names = lp.item_lines(replies, words)
    shown, partial = _cut(rows, cap_rows)
    title = "Sales lines for one item" if status == "all" else "Invoice lines for one item"
    papers = " and ".join(", ".join(lp.KIND_LABELS[k] + "s" for k, _reply in replies).rsplit(", ", 1))
    said = [] if rows else ["No line with that name on the %s read (%d)." % (papers, n_read)]
    if refused:
        said.append("This QuickBooks sign-in may not see %s, so they are not in these lines." % " and ".join(refused))
    extra = {"status": status, "line_places": [r.pop("line") for r in shown], "lines_of": "the lines of " + papers, "rows_more_in_chat": len(rows) - len(shown), "sheet_label_key": "number",
             "items_on_these_invoices": names, "report_scope": " - ".join(x for x in (words, _txn_scope(full_name, "invoice", status), "before sales tax") if x),
             **({"notices": said, "sheet_note": " ".join(said)} if said else {})}
    lines = ["; ".join(["%s %s" % (r["type"].lower(), r.get("number") or "(no number)")] + [r[k] for k in ("date", "name", "item", "description") if r.get(k)]
                       + ["%s %s" % (k, display.dollar(display.money_value(r[k])) if k in ("rate", "amount") else r[k]) for k in ("quantity", "rate", "amount") if r.get(k)] + ([r["status"]] if r.get("status") else [])
                       + (["sales tax on this line: " + (display.dollar(display.money_value(r["on_line"]["sales_tax"][:-21])) + " (whole document tax)" if r["on_line"]["sales_tax"].endswith(" (whole document tax)") else r["on_line"]["sales_tax"])] if r.get("on_line") else [])
                       + (["the whole document: " + ", ".join(_doc_words(r))] if r.get("on_document") else [])) + "." for r in shown]
    text = " ".join(["%s - %s%s, %s, period: %s (%s read: %d; lines: %d)." % (company, words, " for %s" % full_name if full_name else "", status, period_label, papers, n_read, len(rows)),
                     *lines, *said, _tail(limited, len(rows), len(shown))]).strip()
    return _with_limit(ToolOutput(text, _struct(company, title, period_label, shown, limited or bool(refused), partial, session, lr.ALL_KIND_TO_QUERY["invoice"], **extra)), len(rows), len(shown))


_ISO_SPAN_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2}) to (\d{4})-(\d{2})-(\d{2})\Z")
_ISO_FROM_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2}) to the end\Z")
_ISO_TO_RE = re.compile(r"^the start to (\d{4})-(\d{2})-(\d{2})\Z")
_CHARGED_KIND_PLURAL = {"invoice": "Invoices", "sales_receipt": "Sales receipts", "credit_memo": "Credit memos"}
_CHARGED_KIND_COL = {"invoice": "Invoice", "sales_receipt": "Sales receipt", "credit_memo": "Credit memo"}


def _period_tail(period_label: str) -> str:
    p = (period_label or "").strip()
    if not p or p == "all dates":
        return ""
    m = _ISO_SPAN_RE.match(p)
    if m:
        if (m.group(1), m.group(2), m.group(3)) == (m.group(4), m.group(5), m.group(6)):
            return " on %s/%s/%s" % (m.group(2), m.group(3), m.group(1))
        return " from %s/%s/%s to %s/%s/%s" % (m.group(2), m.group(3), m.group(1), m.group(5), m.group(6), m.group(4))
    m = _ISO_FROM_RE.match(p)
    if m:
        return " from %s/%s/%s on" % (m.group(2), m.group(3), m.group(1))
    m = _ISO_TO_RE.match(p)
    if m:
        return " through %s/%s/%s" % (m.group(2), m.group(3), m.group(1))
    return " " + p


def _bare_money(d: Decimal) -> str:
    return "0.00" if d == 0 else "{:,.2f}".format(d)


def _charged_totals_table(present: list, sub_sums: dict, tax_sums: dict, total_sums: dict, all_have_total: bool) -> str:
    dsub = display.dollar(_bare_money(sum(sub_sums.values(), Decimal(0))))
    if all_have_total:
        dtax = display.dollar(_bare_money(sum(tax_sums.values(), Decimal(0))))
        dtot = display.dollar(_bare_money(sum(total_sums.values(), Decimal(0))))
        body = [
            [_CHARGED_KIND_PLURAL[k], display.dollar(_bare_money(sub_sums[k])), display.dollar(_bare_money(tax_sums.get(k, Decimal(0)))), display.dollar(_bare_money(total_sums[k]))]
            for k in present
        ]
        body.append(["**Total**", "**%s**" % dsub, "**%s**" % dtax, "**%s**" % dtot])
        return display._md_table(["", "Subtotal", "Sales Tax", "Total"], body)
    body = [[_CHARGED_KIND_PLURAL[k], display.dollar(_bare_money(sub_sums[k]))] for k in present]
    body.append(["**Total**", "**%s**" % dsub])
    return display._md_table(["", "Subtotal"], body)


def _charged_foot_rows(present: list, sub_sums: dict, tax_sums: dict, total_sums: dict, all_have_total: bool, total_count: int, partial: bool) -> list:
    if total_count < 2:
        return []
    kind_word = (lp.KIND_LABELS[present[0]] + "s") if len(present) == 1 else "documents"
    tot_label = ("Total (all %s %s)" % (format(total_count, ","), kind_word)) if partial else "Total"
    out = []
    if len(present) >= 2:
        for k in present:
            r = {"label": _CHARGED_KIND_PLURAL[k], "kind": "subtotal", "subtotal": _bare_money(sub_sums[k])}
            if all_have_total:
                r["sales_tax_total"] = _bare_money(tax_sums.get(k, Decimal(0)))
                r["total"] = _bare_money(total_sums[k])
            out.append(r)
    tot_row = {"label": tot_label, "kind": "total", "subtotal": _bare_money(sum(sub_sums.values(), Decimal(0)))}
    if all_have_total:
        tot_row["sales_tax_total"] = _bare_money(sum(tax_sums.values(), Decimal(0)))
        tot_row["total"] = _bare_money(sum(total_sums.values(), Decimal(0)))
    out.append(tot_row)
    return out


def _what_was_charged(session, company, replies, refused, limited, full_name, period_label, cap_rows) -> ToolOutput:
    rows, sub_sums, tax_sums, total_sums, all_have_total = lp.charged_documents(replies)
    unpaid_all = [r.pop("_unpaid", False) for r in rows]
    shown, partial = _cut(rows, cap_rows)
    unpaid_rows = [i for i, u in enumerate(unpaid_all[:len(shown)]) if u]
    papers = " and ".join(", ".join(lp.KIND_LABELS[k] + "s" for k, _reply in replies).rsplit(", ", 1))
    none, total = "posted " + papers.replace(" and ", " or "), False
    more: list = []
    totals_table = None
    totals_row = None
    foot_rows: list = []
    tail = _period_tail(period_label)
    if refused or limited and rows:
        said = "This QuickBooks sign-in may not see %s, so no total of what was charged is given." % (" and ".join(refused) or "every kind of transaction")
    elif not rows:
        said = _CUT_AND_EMPTY.format(kind=none) if limited else "No %s in that period." % none
    else:
        present = list(sub_sums.keys())
        p_words = (lp.KIND_LABELS[present[0]] + "s") if len(present) == 1 else " and ".join(", ".join(lp.KIND_LABELS[k] + "s" for k in present).rsplit(", ", 1))
        sub_s = _bare_money(sum(sub_sums.values(), Decimal(0)))
        dsub = display.dollar(sub_s)
        total = True
        if all_have_total:
            tax_s = _bare_money(sum(tax_sums.values(), Decimal(0)))
            tot_s = _bare_money(sum(total_sums.values(), Decimal(0)))
            dtax, dtot = display.dollar(tax_s), display.dollar(tot_s)
            if len(present) == 1 and present[0] == "credit_memo":
                said = ("With sales tax, credit memos for %s total %s%s." % (full_name, dtot, tail)) if full_name else ("With sales tax, the credit memos total %s%s." % (dtot, tail))
            elif full_name:
                said = "With sales tax, %s was charged %s%s." % (full_name, dtot, tail)
            else:
                said = "With sales tax, the %s come to %s%s." % (p_words, dtot, tail)
        else:
            if len(present) == 1 and present[0] == "credit_memo":
                said = ("Before sales tax, credit memos for %s total %s%s." % (full_name, dsub, tail)) if full_name else ("Before sales tax, the credit memos total %s%s." % (dsub, tail))
            elif full_name:
                said = "Before sales tax, %s was charged %s%s." % (full_name, dsub, tail)
            else:
                said = "Before sales tax, the %s come to %s%s." % (papers, dsub, tail)
            more.append("QuickBooks did not give a verified total for every document, so only subtotals are totaled here.")
            for k in present:
                k_label = lp.KIND_LABELS[k]
                k_rows = [r for r in rows if r["type"].lower() == k_label]
                if k_rows and all(r.get("total") for r in k_rows) and k in total_sums:
                    d_ktot = display.dollar(_bare_money(total_sums[k]))
                    has_tax = any((r.get("sales_tax_total") or "").strip("-0.") for r in k_rows)
                    if k == "credit_memo" and (len(k_rows) > 1 or has_tax):
                        more.append("With sales tax, the credit memos total %s." % d_ktot)
                    elif len(k_rows) > 1:
                        more.append("With sales tax, the %ss come to %s." % (k_label, d_ktot))
                    elif has_tax:
                        more.append("With sales tax, the %s comes to %s." % (k_label, d_ktot))
        if len(rows) >= 2:
            foot_rows = _charged_foot_rows(present, sub_sums, tax_sums, total_sums, all_have_total, len(rows), partial)
            if len(present) >= 2:
                totals_table = _charged_totals_table(present, sub_sums, tax_sums, total_sums, all_have_total)
            else:
                k0 = present[0]
                distinct_names = {r.get("name") for r in rows if r.get("name")}
                cols_1 = [_CHARGED_KIND_COL[k0], "Date"]
                if len(distinct_names) > 1:
                    cols_1.append("Customer/Job")
                cols_1.append("Subtotal")
                if any("sales_tax_total" in r for r in rows):
                    cols_1.append("Sales Tax")
                if any("total" in r for r in rows):
                    cols_1.append("Total")
                if any(r.get("item") for r in rows):
                    cols_1.append("What it was for")
                tot_lbl = foot_rows[-1]["label"]
                tr_vals = {"Subtotal": dsub}
                if all_have_total:
                    tr_vals["Sales Tax"] = dtax
                    tr_vals["Total"] = dtot
                totals_row = {"label": "**%s**" % tot_lbl, "columns": cols_1, "values": tr_vals}
    row_lines = []
    for r in shown:
        bits = [display.dollar(display.money_value(v)) if k == "subtotal" else v for k, v in r.items() if v and isinstance(v, str) and k not in ("sales_tax_total", "total", "sales_tax_rate", "sales_tax_item", "customer_tax_code")]
        if r.get("sales_tax_total"):
            bits.append("sales tax %s" % display.dollar(display.money_value(r["sales_tax_total"])))
        if r.get("total"):
            bits.append("total %s" % display.dollar(display.money_value(r["total"])))
        bits.extend(_doc_words(r))
        row_lines.append("%s." % "; ".join(bits))
    no_tot = _no_total(rows) if (total and not all_have_total) else []
    text = " ".join(["%s - Charges by document%s, period: %s." % (company, " for %s" % full_name if full_name else "", period_label), said, *more, *row_lines, *no_tot,
                     _tail(limited, len(rows), len(shown))]).strip()
    scope_parts = [_txn_scope(full_name, "invoice", "all")] + ([] if (total and all_have_total) else ["before sales tax"])
    extra_s = {"totals_lines": [said, *more], **({"notices": no_tot} if no_tot else {})} if total else {"notices": [said], "sheet_note": said}
    if totals_table is not None:
        extra_s["totals_table"] = totals_table
    if totals_row is not None:
        extra_s["totals_row"] = totals_row
    if foot_rows:
        extra_s["foot_rows"] = foot_rows
    if unpaid_rows:
        extra_s["_unpaid_rows"] = unpaid_rows
    s = _struct(company, "Charges by document", period_label, shown, limited or bool(refused), partial, session, lr.ALL_KIND_TO_QUERY["invoice"], status="all", rows_more_in_chat=len(rows) - len(shown), lines_of=papers,
                sheet_label_key="number", report_scope=" - ".join(x for x in scope_parts if x), **extra_s)
    return _with_limit(ToolOutput(text, s), len(rows), len(shown))


@_guard
def find_transactions(session, kind=None, status="open", customer=None, vendor=None,
                      period=None, from_date=None, to_date=None, max_rows=None, for_excel=False, summary_part=False, item=None) -> ToolOutput:
    if kind not in TXN_KINDS:
        raise _Local("B5", "bad kind %r" % (kind,))
    if status not in TXN_STATUSES:
        raise _Local("B5", "bad status %r" % (status,))
    if kind not in lr.KINDS_WITH_PAID_STATUS and status in ("paid", "unpaid"):
        raise _Local("V1", "no paid status for %s" % kind)
    cap = _max_rows(max_rows, lr.DEFAULT_ROWS)
    per, f, t, period_label = _period_args(period, from_date, to_date)
    if kind in lr.VENDOR_KINDS:
        if customer:
            raise _Local("B6", "customer given for %s" % kind)
        party = _clean_name(vendor)
    elif kind == "deposit":
        if customer or vendor:
            raise _Local("B6", "name given for deposits")
        party = None
    else:
        if vendor:
            raise _Local("B6", "vendor given for %s" % kind)
        party = _clean_name(customer)
    words = _clean_name(item)
    if words and kind != "invoice":
        raise _Local("B6", "item given for %s" % kind)
    if words and (status == "open" or words == "*"):
        status = "all"
    if kind in ("payment_received", "deposit") and status == "open":
        status = "all"

    company = _company(session, "find_transactions")
    if kind == "purchase_order" and status == "open":
        return _open_purchase_orders(session, company, lr.EXCEL_CAP if for_excel else cap, party, per, f, t, period_label)
    if kind == "deposit":
        return _deposit_detail(session, company, lr.EXCEL_CAP if for_excel else cap, per, f, t, period_label)
    if kind == "invoice" and status in ("open", "unpaid") and per == "all" and not f and not t and not party and not words:
        by_report = _open_invoices_by_report(session, company, cap, period_label, for_excel)
        if by_report is _REPORTS_REFUSED and not summary_part:
            said = [_sentence("E5"), _sentence("ASK_CUSTOMER_OPEN")]
            return ToolOutput("%s - %s" % (company, " ".join(said)),
                              _struct(company, _KIND_TITLE[kind], period_label, [], False, False, session, lr.ALL_KIND_TO_QUERY[kind],
                                      scope_guard=True, reports_refused=True, notices=said))
        if by_report is not None and by_report is not _REPORTS_REFUSED:
            return by_report
    full_name = None
    if party:
        full_name, problem, names = _resolve_party(session, "find_transactions", kind, party)
        if problem in ("N1", "N2"):
            return ToolOutput("%s - %s" % (company, _sentence(problem)),
                              _struct(company, _KIND_TITLE[kind], period_label, [], False, False, session, "find_transactions",
                                      not_found=True,
                                      **({"notes_for_claude": [_sentence("N1_STOP")]} if problem == "N1" else {})))
        if problem == "AMBIGUOUS":
            is_v = kind in lr.VENDOR_KINDS
            key = "WHICH_VENDOR" if is_v else "WHICH_CUSTOMER"
            if not is_v:
                key = which_customer_key(key, names)
            text = "%s - %s Names: %s." % (company, _sentence(key, n=len(names), words=party), "; ".join(names))
            s = _struct(company, _KIND_TITLE[kind], period_label, [], False, False, session, "find_transactions", ambiguous=True, candidates=names,
                        rows_more_in_chat=0, matched=len(names))
            return ToolOutput(text, s)

    client_open = status == "open" and kind in _CLIENT_OPEN_KINDS
    cap_rows = lr.EXCEL_CAP if for_excel else cap
    xml = lr.transaction_search(kind, max_returned=lr.PAGE_ROWS, period=per, from_date=f, to_date=t,
                                entity_full_name=full_name, status=status, with_lines=bool(words))
    reply, limited, _nf = _read_all(session, xml, "find_transactions")
    if words:
        replies, refused = [(kind, reply)], []
        for k in lr.ITEM_SALE_QUERY if status == "all" else ():
            try:
                more, cut_short, _nf = _read_all(session, lr.transaction_search(k, max_returned=lr.PAGE_ROWS, period=per, from_date=f, to_date=t, entity_full_name=full_name, with_lines=True), "find_transactions")
            except QbError as e:
                if e.key != "E5":
                    raise
                refused.append(lp.KIND_LABELS[k] + "s")
                continue
            replies, limited = replies + [(k, more)], limited or cut_short
        if words == "*":
            return _what_was_charged(session, company, replies, refused, limited, full_name, period_label, cap_rows)
        return _lines_with_item(session, company, replies, refused, limited, words, full_name, status, period_label, cap_rows)
    if summary_part:
        _sort_newest_first(reply, lp._TXN[kind][0])
    rows = lp.parse_transactions(kind, reply, open_only=client_open)
    extra = {}
    scope = _txn_scope(full_name, kind, status)
    if scope:
        extra["report_scope"] = scope
    pending_note = ""
    if kind == "payment_received":
        extra["sheet_note"] = PAYMENTS_ONLY
    if kind == "invoice" and status == "open":
        n_pending = lp.count_pending_unpaid_invoices(reply)
        extra["pending_left_out"] = n_pending
        if n_pending:
            pending_note = _sentence("N9") if n_pending == 1 else _sentence("N8", n=n_pending)
    if not rows:
        none = _KIND_PLURAL[kind]
        sent = "posted invoices" if pending_note else "%s that match those choices" % none if client_open and kind != "invoice" else none
        return _nothing("%s - %s." % (company, _KIND_TITLE[kind]), sent,
                        _struct(company, _KIND_TITLE[kind], period_label, [], limited, False, session, lr.ALL_KIND_TO_QUERY[kind], rows_more_in_chat=0, **extra),
                        "" if pending_note else _sentence("N4", kind=none), pending_note or extra.get("sheet_note", ""))
    said = []
    if kind == "sales_order" and client_open:
        rows, said, order_total = _with_open_balances(session, rows, full_name)
        extra["sheet_note"] = " ".join(said)
        if order_total and not limited:
            extra.update({"total_row": {"label": "Total", "values": {"Balance": order_total}}, "money_columns": ["Balance"]})
            if len(rows) > 1:
                said.append("Together %s is still open on all %d orders, QuickBooks' own total." % (display.dollar(order_total), len(rows)))
    shown, partial = _cut(rows, cap_rows)
    shown = lp.with_total_slot(shown)
    shown = lp.with_applied_slot(shown)
    shown = lp.with_invoiced_slot(shown)
    extra["rows_more_in_chat"] = max(0, len(rows) - len(shown))
    if party and full_name:
        who = " for %s" % full_name
    else:
        who = ""
    lines = []
    for r in shown:
        bits = ["%s %s" % (r["type"], r.get("number", "(no number)"))]
        for k in ("date", "name"):
            if k in r:
                bits.append(r[k])
        if "amount" in r:
            bits.append("amount %s" % display.dollar(display.money_value(r["amount"])))
        bits += ["%s %s" % (word, display.dollar(display.money_value(r[k]))) for k, word in SALES_MONEY if r.get(k)]
        if r.get("applied_to"):
            bits.append("applied to %s" % r["applied_to"])
        if r.get("unused_amount"):
            bits.append("unused %s" % display.dollar(display.money_value(r["unused_amount"])))
        if r.get("payment_method"):
            bits.append("paid by %s" % r["payment_method"])
        if r.get("deposit_to"):
            bits.append("deposited to %s" % r["deposit_to"])
        if r.get("applied_amount"):
            bits.append("applied amount %s" % display.dollar(display.money_value(r["applied_amount"])))
        if r.get("invoiced_amount"):
            bits.append("invoiced amount %s" % display.dollar(display.money_value(r["invoiced_amount"])))
        elif r.get("invoiced_amounts"):
            bits.append("invoiced amounts %s" % ", ".join(display.dollar(display.money_value(x)) for x in r["invoiced_amounts"]))
        if r.get("balance"):
            bits.append("balance %s" % display.dollar(display.money_value(r["balance"])))
        if r.get("status"):
            bits.append(r["status"])
        lines.append(", ".join(bits))
    no_total = (_no_total(shown) or [PAYMENTS_ONLY] * (kind == "payment_received")) + said
    if no_total:
        extra["notices"] = no_total
    when = period_label if f or t or per == "all" else "%s (QuickBooks works out those dates itself)" % period_label
    text = "%s - %s%s, %s, period: %s (%d shown). %s. %s%s" % (
        company, _KIND_TITLE[kind], who, status, when, len(shown), "; ".join(lines),
        " ".join([pending_note, *no_total, ""]).lstrip(), _tail(limited, len(rows), len(shown)))
    return _with_limit(ToolOutput(text, _struct(company, _KIND_TITLE[kind], period_label, shown, limited, partial, session,
                                                 lr.ALL_KIND_TO_QUERY[kind], status=status, **extra)), len(rows), len(shown))



PO_TO_COME_NOTE = ("When asked what is still to come in, give the worked_out_totals text and its line amounts as returned; do not work them out again and do not send "
                   "them to calculate. For a calculation with that total, ")
PO_NOT_SETTLED_NOTE = "This read does not settle what is still to come in on this purchase order; do not work it out from the lines. When it is asked, "
PO_OPEN_LIST_NOTE = ("first read find_transactions with kind=purchase_order, status=open, period=all and this vendor, and use the open_balance of the order "
                     "with this number and date.")
SO_BALANCE_NOTE = ("When asked what is left to invoice, give the balance of this order: it is QuickBooks' own open balance, any sales tax included. The "
                   "worked_out_totals, when there are any, say the same by line, before sales tax. Do not work those before-tax amounts out again and do not send "
                   "them to calculate, also not to add them to other orders: give them order by order and say that they are not added up. The balance itself may go to "
                   "calculate.")
SO_LEFT_NOTE = ("When asked what is left to invoice, give the worked_out_totals text and its line amounts as returned; do not work them out again and do not send "
                "them to calculate.")
SO_TAX_NOTE = (" Do not add the sales tax yourself; say in the same answer that QuickBooks' Open Sales Orders by Customer report shows the open balance with "
               "sales tax.")
SO_NOT_SETTLED_NOTE = ("This read does not settle what is left to invoice on this sales order; do not work it out from the lines and do not give the order's total "
                       "as what is left. When it is asked, say that the Open Balance column of QuickBooks' Open Sales Orders by Customer report shows it.")


@_guard
def get_transaction(session, kind=None, number=None, txn_id=None, date=None, max_lines=None) -> ToolOutput:
    if kind not in GET_TXN_KINDS:
        raise _Local("B5", "bad kind %r" % (kind,))
    num = _clean_name(number)
    tid = _clean_name(txn_id)
    day = _parse_date(date, "B8") if date else None
    if kind == "deposit":
        if not tid and not day:
            raise _Local("B6", "a deposit is found by its date or QuickBooks' id, not by number")
    elif not num and not tid:
        raise _Local("B6", "neither number nor txn_id")
    word = num or tid or (day.isoformat() if day else "")
    company = _company(session, "get_transaction")
    if tid:
        xml = lr.transaction_by_id(kind, tid)
    elif kind == "deposit":
        xml = lr.deposit_by_date(day)
    else:
        xml = lr.transaction_by_number(kind, num)
    reply, limited = _query(session, xml, "get_transaction", missing_ok=True)
    found = lp.parse_transaction_detail(kind, reply)
    title = _KIND_TITLE[kind]
    if not found:
        own = {"not_found": True, "search": "", "search_label": ""} if tid else {"search": word, "search_label": word}
        return _nothing("%s -" % company, "%s with that number" % lp.KIND_LABELS[kind], _struct(company, title, "", [], limited, False, session, lr.GET_KIND_TO_QUERY[kind], **own),
                        _sentence("N3", kind=lp.KIND_LABELS[kind]))
    if len(found) > 1:
        heads = "; ".join("%s %s, %s, %s" % (r["type"], r.get("number", ""), r.get("date", ""), r.get("name", "")) for r in found)
        text = "%s - %s - Search: %s. More than one %s has that number: %s. Which one do you mean?" % (company, title, word, lp.KIND_LABELS[kind], heads)
        s = _struct(company, title, "", [{k: v for k, v in r.items() if k != "lines"} for r in found], limited, False, session, lr.GET_KIND_TO_QUERY[kind], ambiguous=True, search=word, search_label="Search: %s" % word)
        return ToolOutput(text, s)
    r = found[0]
    if kind == "sales_order" and lp.txn_is_open(kind, lp.rets(reply, lp._TXN[kind][0])[0]):
        balance = _open_order_balances(session, "get_transaction", r.get("name"))[0].get(r.get("txn_id"))
        if balance:
            r = {k: v for x in r for k, v in ((("balance", balance), (x, r[x])) if x == "txn_id" else ((x, r[x]),))}
    cut = bool(max_lines) and len(r["lines"]) > max_lines
    if cut:
        r = dict(r, lines=list(r["lines"][:max_lines]))
    head = ["%s %s" % (r["type"], r.get("number", ""))]
    head_money = {"amount", *(k for k, _w in SALES_MONEY), "applied_amount", "invoiced_amount", "balance", "unused_amount", "credit_remaining"}
    for k, label in (("date", "dated"), ("name", "for"), ("due_date", "due"), ("expected_date", "expected"), ("terms", "terms"),
                     ("amount", "amount"), *SALES_MONEY, ("sales_tax_rate", "tax rate"),
                     ("applied_amount", "applied amount"), ("invoiced_amount", "invoiced amount"), ("invoiced_amounts", "invoiced amounts"),
                     ("balance", "balance"), ("unused_amount", "unused"), ("credit_remaining", "credit remaining"),
                     ("payment_method", "paid by"), ("check_number", "check number"), ("deposit_to", "deposited to"),
                     ("status", "status"), ("memo", "memo")):
        if k in r:
            if k == "invoiced_amounts" and isinstance(r[k], list):
                val = ", ".join(display.dollar(display.money_value(x)) for x in r[k])
            elif k in head_money:
                val = display.dollar(display.money_value(r[k]))
            else:
                val = r[k]
            head.append("%s %s" % (label, val))
    lines = []
    for i, ln in enumerate(r["lines"], 1):
        bits = [ln.get(k) for k in ("item", "description")]
        nums = [
            "%s %s" % (lab, display.dollar(display.money_value(ln[k])) if k in ("cost_before_markup", "rate", "amount") else ln[k])
            for k, lab in (("quantity", "quantity"), ("received_quantity", "received"), ("cost_before_markup", "cost before markup"), ("markup", "markup"), ("rate", "rate"), ("amount", "amount"), ("tax_code", "tax"))
            if k in ln
        ]
        lines.append("%d. %s" % (i, ", ".join([b for b in bits if b] + nums)))
    body = " Lines: %s." % " ".join(lines) if lines else " QuickBooks shows no lines on it."
    taxed = lp.taxed_lines(kind, reply) if kind in lp.SALES_FORMS else {}
    if taxed:
        r = {**r, "sales_tax_on_lines": {"by_line": taxed}}
        body += " Sales tax on the lines: %s." % "; ".join(
            "%s: %s" % (k, (display.dollar(display.money_value(v[:-21])) + " (whole document tax)") if v.endswith(" (whole document tax)") else v)
            for k, v in taxed.items()
        )
    cut_say = (_sentence("ORDER_LINES_UNREAD", number=r["number"]) if r.get("number") else _sentence("ORDER_LINES_UNREAD_NONUMBER")) if cut else ""
    extra = {}
    if _no_total([r]):
        extra["notices"] = _no_total([r])
        body += " " + extra["notices"][0]
    if kind in ("purchase_order", "sales_order"):
        order = lp.rets(reply, lp._TXN[kind][0])[0]
        wt = lp.still_to_come(order, kind)
        if wt:
            extra["worked_out_totals"] = wt
            body += " " + wt[0]["text"]
        if r.get("balance") and kind == "sales_order":
            extra["notes_for_claude"] = [SO_BALANCE_NOTE]
            extra["notices"] = [*extra.get("notices", ()), SO_BALANCE % "this order"]
            body += " " + SO_BALANCE % "this order"
        elif kind == "sales_order" and lp.txn_is_open(kind, order):
            extra["notes_for_claude"] = [SO_LEFT_NOTE + (SO_TAX_NOTE if "before sales tax" in wt[0]["text"] else "") if wt else SO_NOT_SETTLED_NOTE]
        elif r.get("status") == "open":
            extra["notes_for_claude"] = [(PO_TO_COME_NOTE if wt else PO_NOT_SETTLED_NOTE) + PO_OPEN_LIST_NOTE]
    text = "%s - %s - Search: %s (QuickBooks' own record). %s.%s %s" % (company, title, word, ", ".join(head), body, " ".join(b for b in (_tail(limited, 1, 1), cut_say) if b))
    num_val = str(r.get("number") or "").strip()
    date_val = str(r.get("date") or "").strip()
    name_val = str(r.get("name") or "").strip()
    ref_val = num_val or date_val
    label_parts = [p for p in (ref_val, name_val) if p]
    if tid and num_val and date_val:
        ref_val = "%s - %s" % (num_val, date_val)
        label_parts.append(date_val)
    rec_label = " - ".join(label_parts) if label_parts else (date_val or ("" if tid else word))
    rec_search = ref_val or date_val
    if ref_val:
        extra["record_ref"] = ref_val
    return ToolOutput(text, _struct(company, title, "", [r], limited, cut, session, lr.GET_KIND_TO_QUERY[kind], search=rec_search, search_label=rec_label, **extra))
