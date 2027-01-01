from __future__ import annotations

from typing import Optional

from . import lookup_requests as lr
from . import qb_requests, report_requests as rq

ROUTINE_REQUESTS = frozenset({"VendorCreditQueryRq"})


def aging(report_type: str, entity: Optional[str] = None) -> str:
    if report_type not in ("ARAgingSummary", "APAgingSummary", "ARAgingDetail", "APAgingDetail"):
        raise ValueError(report_type)
    tag = "FullNameWithChildren" if report_type.startswith("AR") else "FullName"
    flt = ("<ReportEntityFilter>%s</ReportEntityFilter>" % lr._t(tag, entity)) if entity else ""
    return qb_requests.envelope(
        '<AgingReportQueryRq requestID="1"><AgingReportType>%s</AgingReportType>%s'
        "<ReportAgingAsOf>Today</ReportAgingAsOf></AgingReportQueryRq>" % (report_type, flt))


def balance_sheet_today() -> str:
    return rq.balance_sheet(rq.Period("today"), "Accrual")


def bank_accounts() -> str:
    return qb_requests.envelope('<AccountQueryRq requestID="1"><AccountType>Bank</AccountType></AccountQueryRq>')


def vendor_credits() -> str:
    return qb_requests.envelope(
        '<VendorCreditQueryRq requestID="1">%s%s</VendorCreditQueryRq>'
        % (lr._t("MaxReturned", str(lr.PAGE_ROWS)), lr._t("IncludeLineItems", "false")))


def vendor_terms() -> str:
    return lr.vendor_query(None, max_returned=lr.PAGE_ROWS, active="All")
