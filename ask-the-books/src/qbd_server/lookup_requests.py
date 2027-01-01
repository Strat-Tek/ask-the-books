from __future__ import annotations

from datetime import date
from typing import Optional
from xml.sax.saxutils import escape

from . import qb_requests
from . import report_requests

LOOKUP_REQUESTS = frozenset(
    {
        "CustomerQueryRq",
        "VendorQueryRq",
        "ItemQueryRq",
        "ItemInventoryQueryRq",
        "EmployeeQueryRq",
        "AccountQueryRq",
        "ClassQueryRq",
        "StandardTermsQueryRq",
        "InvoiceQueryRq",
        "EstimateQueryRq",
        "SalesOrderQueryRq",
        "BillQueryRq",
    }
)

ROUTINE_C_REQUESTS = frozenset(
    {"ReceivePaymentQueryRq", "DepositQueryRq", "PurchaseOrderQueryRq"}
)

EXCEL_CAP = 1_000_000
FIRST_OF = "This is the first {:,} of {:,}."
HARD_CAP = DEFAULT_ROWS = EXCEL_CAP
PAGE_ROWS = 100

PERIOD_MACROS = {
    "today": "Today",
    "this_week_to_date": "ThisWeekToDate",
    "last_week": "LastWeek",
    "this_month_to_date": "ThisMonthToDate",
    "last_month": "LastMonth",
    "this_quarter_to_date": "ThisFiscalQuarterToDate",
    "last_quarter": "LastFiscalQuarter",
    "this_year_to_date": "ThisFiscalYearToDate",
    "last_year": "LastFiscalYear",
}
PERIOD_ALL = "all"
PERIOD_WORDS = tuple(PERIOD_MACROS) + (PERIOD_ALL,)

PERIOD_PHRASES = {
    "today": "today",
    "this_week_to_date": "this week to date",
    "last_week": "last week",
    "this_month_to_date": "this month to date",
    "last_month": "last month",
    "this_quarter_to_date": "this fiscal quarter to date",
    "last_quarter": "last fiscal quarter",
    "this_year_to_date": "this fiscal year to date",
    "last_year": "last fiscal year",
    "all": "all dates",
}

KIND_TO_QUERY = {
    "invoice": "InvoiceQueryRq",
    "estimate": "EstimateQueryRq",
    "sales_order": "SalesOrderQueryRq",
    "bill": "BillQueryRq",
}

ROUTINE_KIND_TO_QUERY = {
    "payment_received": "ReceivePaymentQueryRq",
    "deposit": "DepositQueryRq",
    "purchase_order": "PurchaseOrderQueryRq",
}
ALL_KIND_TO_QUERY = {**KIND_TO_QUERY, **ROUTINE_KIND_TO_QUERY}
ITEM_SALE_QUERY = {"sales_receipt": "SalesReceiptQueryRq", "credit_memo": "CreditMemoQueryRq"}
GET_KIND_TO_QUERY = {**ALL_KIND_TO_QUERY, **ITEM_SALE_QUERY}
VENDOR_KINDS = ("bill", "purchase_order")

PAID_STATUS = {"open": "NotPaidOnly", "unpaid": "NotPaidOnly", "paid": "PaidOnly", "all": "All"}
KINDS_WITH_PAID_STATUS = ("invoice", "bill")


def _t(tag: str, value: str) -> str:
    return "<%s>%s</%s>" % (tag, escape(value), tag)


def _include(*names: str) -> str:
    return "".join(_t("IncludeRetElement", n) for n in names)


def _name_filter(name: Optional[str]) -> str:
    if not name:
        return ""
    return "<NameFilter>%s%s</NameFilter>" % (_t("MatchCriterion", "Contains"), _t("Name", name))


def _list_query(rq: str, *, max_returned: Optional[int], active: str, name: Optional[str], extra: str = "", include: str = "") -> str:
    return qb_requests.envelope(
        '<%s requestID="1">%s%s%s%s%s</%s>'
        % (rq, "" if max_returned is None else _t("MaxReturned", str(max_returned)), _t("ActiveStatus", active), _name_filter(name), extra, include, rq)
    )


def _check_max(max_returned: int, for_excel: bool = False) -> int:
    if not 1 <= int(max_returned) <= (EXCEL_CAP if for_excel else HARD_CAP) + 1:
        raise ValueError("max_returned out of range")
    return int(max_returned)


def _check_active(active: str) -> str:
    if active not in ("ActiveOnly", "InactiveOnly", "All"):
        raise ValueError("bad active status")
    return active



CUSTOMER_FIELDS = (
    "ListID", "FullName", "IsActive", "Sublevel", "Contact", "Phone", "Email",
    "BillAddress", "TermsRef", "TotalBalance", "Balance",
)


def customer_query(name: Optional[str], *, max_returned: int, for_excel: bool = False, active: str = "ActiveOnly", balances_only: bool = False) -> str:
    if balances_only:
        inc = _include("ListID", "FullName", "IsActive", "Sublevel", "TotalBalance", "Balance")
    else:
        inc = _include(*CUSTOMER_FIELDS)
    return _list_query("CustomerQueryRq", max_returned=_check_max(max_returned, for_excel), active=_check_active(active), name=name, include=inc)


def customer_by_full_name(name: str, balances_only: bool = False) -> str:
    if balances_only:
        inc = _include("ListID", "FullName", "IsActive", "Sublevel", "TotalBalance", "Balance")
    else:
        inc = _include(*CUSTOMER_FIELDS)
    return qb_requests.envelope('<CustomerQueryRq requestID="1">%s%s</CustomerQueryRq>' % (_t("FullName", name), inc))


def vendor_by_full_name(name: str) -> str:
    inc = _include("ListID", "FullName", "Name", "IsActive", "Balance", "TermsRef")
    return qb_requests.envelope('<VendorQueryRq requestID="1">%s%s</VendorQueryRq>' % (_t("FullName", name), inc))


def vendor_query(name: Optional[str], *, max_returned: int, for_excel: bool = False, active: str = "ActiveOnly", with_phone: bool = False, with_contact: bool = False) -> str:
    fields = ["ListID", "FullName", "Name", "IsActive", "Balance", "TermsRef"]
    if with_phone:
        fields.append("Phone")
    if with_contact:
        fields += ["Contact", "AccountNumber"]
    inc = _include(*fields)
    return _list_query("VendorQueryRq", max_returned=_check_max(max_returned, for_excel), active=_check_active(active), name=name, include=inc)


def item_query(name: Optional[str], *, max_returned: int, for_excel: bool = False) -> str:
    inc = _include("ListID", "FullName", "Name", "IsActive")
    return _list_query("ItemQueryRq", max_returned=_check_max(max_returned, for_excel), active="ActiveOnly", name=name, include=inc)


def item_inventory_query(name: Optional[str], *, max_returned: int, for_excel: bool = False) -> str:
    inc = _include("ListID", "FullName", "Name", "IsActive", "QuantityOnHand", "ReorderPoint", "BuildPoint")
    return _list_query("ItemQueryRq", max_returned=_check_max(max_returned, for_excel), active="ActiveOnly", name=name, include=inc)


def account_query(name: Optional[str], *, max_returned: Optional[int], for_excel: bool = False) -> str:
    inc = _include("ListID", "FullName", "Name", "IsActive", "AccountType", "Balance", "TotalBalance")
    return _list_query("AccountQueryRq", max_returned=None if max_returned is None else _check_max(max_returned, for_excel), active="ActiveOnly", name=name, include=inc)


def class_query(name: Optional[str], *, max_returned: int, for_excel: bool = False) -> str:
    inc = _include("ListID", "FullName", "Name", "IsActive")
    return _list_query("ClassQueryRq", max_returned=_check_max(max_returned, for_excel), active="ActiveOnly", name=name, include=inc)


def terms_query(name: Optional[str], *, max_returned: int, for_excel: bool = False) -> str:
    inc = _include("ListID", "Name", "IsActive", "StdDueDays", "StdDiscountDays", "DiscountPct")
    return _list_query("StandardTermsQueryRq", max_returned=_check_max(max_returned, for_excel), active="ActiveOnly", name=name, include=inc)


def employee_query(name: Optional[str], *, max_returned: int, for_excel: bool = False, active: str = "ActiveOnly") -> str:
    inc = _include("ListID", "Name", "IsActive")
    return _list_query("EmployeeQueryRq", max_returned=_check_max(max_returned, for_excel), active=_check_active(active), name=name, include=inc)




def _date_filter(period: Optional[str], from_date: Optional[date], to_date: Optional[date]) -> str:
    if from_date or to_date:
        inner = ""
        if from_date:
            inner += _t("FromTxnDate", from_date.isoformat())
        if to_date:
            inner += _t("ToTxnDate", to_date.isoformat())
        return "<TxnDateRangeFilter>%s</TxnDateRangeFilter>" % inner
    if period and period != PERIOD_ALL:
        return "<TxnDateRangeFilter>%s</TxnDateRangeFilter>" % _t("DateMacro", PERIOD_MACROS[period])
    return ""


def transaction_search(
    kind: str,
    *,
    max_returned: int,
    period: Optional[str] = None,
    from_date: Optional[date] = None,
    to_date: Optional[date] = None,
    entity_full_name: Optional[str] = None,
    status: str = "all",
    for_excel: bool = False,
    with_lines: bool = False,
) -> str:
    rq = ALL_KIND_TO_QUERY.get(kind) or ITEM_SALE_QUERY[kind]
    if period is not None and period not in PERIOD_WORDS:
        raise ValueError("bad period word")
    entity = ""
    if entity_full_name:
        entity = "<EntityFilter>%s</EntityFilter>" % _t("FullNameWithChildren", entity_full_name)
    paid = _t("PaidStatus", PAID_STATUS[status]) if kind in KINDS_WITH_PAID_STATUS else ""
    linked = _t("IncludeLinkedTxns", "true") if kind == "estimate" else ""
    lines = "true" if kind == "payment_received" or with_lines else "false"
    return qb_requests.envelope(
        '<%s requestID="1">%s%s%s%s%s%s</%s>'
        % (rq, _t("MaxReturned", str(_check_max(max_returned, for_excel))), _date_filter(period, from_date, to_date),
           entity, paid, _t("IncludeLineItems", lines), linked, rq)
    )


def transaction_by_number(kind: str, number: str) -> str:
    rq = GET_KIND_TO_QUERY[kind]
    linked = _t("IncludeLinkedTxns", "true") if kind == "estimate" else ""
    return qb_requests.envelope(
        '<%s requestID="1">%s%s%s</%s>' % (rq, _t("RefNumber", number), _t("IncludeLineItems", "true"), linked, rq)
    )


def deposit_by_date(day) -> str:
    d = day.isoformat()
    return qb_requests.envelope(
        '<DepositQueryRq requestID="1"><TxnDateRangeFilter>%s%s</TxnDateRangeFilter>%s</DepositQueryRq>'
        % (_t("FromTxnDate", d), _t("ToTxnDate", d), _t("IncludeLineItems", "true"))
    )


def transaction_by_id(kind: str, txn_id: str) -> str:
    rq = GET_KIND_TO_QUERY[kind]
    linked = _t("IncludeLinkedTxns", "true") if kind == "estimate" else ""
    return qb_requests.envelope(
        '<%s requestID="1">%s%s%s</%s>' % (rq, _t("TxnID", txn_id), _t("IncludeLineItems", "true"), linked, rq)
    )


def deposit_detail(p: report_requests.Period) -> str:
    return report_requests.general_detail("DepositDetail", p, basis=None)


def open_purchase_orders(p: report_requests.Period) -> str:
    return report_requests.general_detail("OpenPOs", p, basis=None)
