from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from xml.sax.saxutils import escape

from .qb_errors import QbError
from .qb_requests import envelope


JOB_REQUEST = "JobReportQueryRq"
REPORT_REQUESTS = frozenset({"AgingReportQueryRq", "GeneralSummaryReportQueryRq", "GeneralDetailReportQueryRq", JOB_REQUEST})

MACROS = {
    "today": "Today",
    "this_week_to_date": "ThisWeekToDate",
    "last_week": "LastWeek",
    "this_month_to_date": "ThisMonthToDate",
    "last_month": "LastMonth",
    "this_quarter_to_date": "ThisQuarterToDate",
    "last_quarter": "LastQuarter",
    "this_year_to_date": "ThisYearToDate",
    "last_year": "LastYear",
    "all": "All",
}
FISCAL_WORDS = {"this_quarter_to_date", "last_quarter", "this_year_to_date", "last_year"}

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_date(s: str, key: str = "B4") -> date:
    if not _DATE_RE.match(s or ""):
        raise QbError(key, raw="bad date %r" % (s,))
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise QbError(key, raw="bad date %r" % (s,))


@dataclass(frozen=True)
class Period:

    word: str | None = None
    from_date: date | None = None
    to_date: date | None = None

    @property
    def explicit(self) -> bool:
        return self.from_date is not None

    @property
    def macro(self) -> str | None:
        return MACROS[self.word] if self.word else None


def resolve_period(period=None, from_date=None, to_date=None, as_of_date=None, default: str | None = None,
                   balance_style: bool = False) -> Period:
    ft, tt = from_date, to_date
    if balance_style and as_of_date:
        ft, tt = as_of_date, as_of_date
    if ft or tt:
        if not (ft and tt):
            raise QbError("E17", raw="only one of from/to given")
        if balance_style and as_of_date:
            f = t = parse_date(as_of_date, "B8")
        else:
            f, t = parse_date(ft), parse_date(tt)
        if f > t:
            raise QbError("B4", raw="from after to")
        return Period(None, f, t)
    word = period or default
    if not word:
        raise QbError("E17", raw="no period and no default")
    if word not in MACROS:
        raise QbError("B4", raw="unknown period word %r" % (word,))
    return Period(word)


def _period_xml(p: Period) -> str:
    if p.explicit:
        return "<ReportPeriod><FromReportDate>%s</FromReportDate><ToReportDate>%s</ToReportDate></ReportPeriod>" % (
            p.from_date.isoformat(), p.to_date.isoformat())
    return "<ReportDateMacro>%s</ReportDateMacro>" % p.macro


def _basis(basis: str | None) -> str:
    if basis is None:
        return ""
    if basis not in ("Accrual", "Cash"):
        raise QbError("B5", raw="bad basis %r" % (basis,))
    return "<ReportBasis>%s</ReportBasis>" % basis


def aging(report_type: str, p: Period, entity: str | None = None) -> str:
    if report_type not in ("ARAgingSummary", "APAgingSummary", "ARAgingDetail", "APAgingDetail"):
        raise ValueError(report_type)
    tag = "FullNameWithChildren" if report_type.startswith("AR") else "FullName"
    flt = ("<ReportEntityFilter><%s>%s</%s></ReportEntityFilter>" % (tag, escape(entity), tag)) if entity else ""
    if p.explicit:
        body = _period_xml(p) + flt + "<ReportAgingAsOf>ReportEndDate</ReportAgingAsOf>"
    elif p.word == "today":
        body = flt + "<ReportAgingAsOf>Today</ReportAgingAsOf>"
    else:
        body = _period_xml(p) + flt + "<ReportAgingAsOf>ReportEndDate</ReportAgingAsOf>"
    return envelope('<AgingReportQueryRq requestID="1"><AgingReportType>%s</AgingReportType>%s</AgingReportQueryRq>'
                    % (report_type, body))


def general_summary(report_type: str, p: Period, basis: str | None = None, summarize_by: str | None = None) -> str:
    inner = "<GeneralSummaryReportType>%s</GeneralSummaryReportType>%s" % (report_type, _period_xml(p))
    if summarize_by:
        inner += "<SummarizeColumnsBy>%s</SummarizeColumnsBy>" % escape(summarize_by)
    if p.word in FISCAL_WORDS:
        inner += "<ReportCalendar>FiscalYear</ReportCalendar>"
    inner += _basis(basis)
    return envelope('<GeneralSummaryReportQueryRq requestID="1">%s</GeneralSummaryReportQueryRq>' % inner)


PL_TYPES = {
    "standard": ("ProfitAndLossStandard", None),
    "by_class": ("ProfitAndLossByClass", None),
    "by_job": ("ProfitAndLossByJob", None),
    "previous_year": ("ProfitAndLossPrevYearComp", None),
    "by_month": ("ProfitAndLossStandard", "Month"),
}


def profit_and_loss(p: Period, basis: str = "Accrual", view: str = "standard") -> str:
    if view not in PL_TYPES:
        raise QbError("B5", raw="bad view %r" % (view,))
    rtype, summ = PL_TYPES[view]
    return general_summary(rtype, p, basis, summ)


def balance_sheet(p: Period, basis: str = "Accrual") -> str:
    return general_summary("BalanceSheetStandard", p, basis)


def sales_by(by: str, p: Period, basis: str = "Accrual") -> str:
    rtype = {"customer": "SalesByCustomerSummary", "item": "SalesByItemSummary"}.get(by)
    if rtype is None:
        raise QbError("B5", raw="bad sales_by %r" % (by,))
    return general_summary(rtype, p, basis)


def expenses_by_vendor(p: Period, basis: str = "Accrual") -> str:
    return general_summary("ExpenseByVendorSummary", p, basis)


POSTING_STATUSES = ("Either", "NonPosting", "Posting")


def general_detail(report_type: str, p: Period, basis: str = "Accrual", account: str | None = None,
                   entity: str | None = None, entities: list | None = None,
                   with_children: bool = False, txn_types: list | None = None, columns: list | None = None,
                   posting_status: str | None = None) -> str:
    if posting_status is not None and posting_status not in POSTING_STATUSES:
        raise ValueError("posting_status must be one of %s" % ", ".join(POSTING_STATUSES))
    inner = "<GeneralDetailReportType>%s</GeneralDetailReportType>%s" % (report_type, _period_xml(p))
    if account:
        inner += "<ReportAccountFilter><FullName>%s</FullName></ReportAccountFilter>" % escape(account)
    if entity and entities:
        raise ValueError("give entity or entities, not both")
    if entity:
        tag = "FullNameWithChildren" if with_children else "FullName"
        inner += "<ReportEntityFilter><%s>%s</%s></ReportEntityFilter>" % (tag, escape(entity), tag)
    elif entities:
        inner += "<ReportEntityFilter>%s</ReportEntityFilter>" % "".join("<FullName>%s</FullName>" % escape(n) for n in entities)
    if txn_types:
        inner += "<ReportTxnTypeFilter>%s</ReportTxnTypeFilter>" % "".join("<TxnTypeFilter>%s</TxnTypeFilter>" % escape(t) for t in txn_types)
    if posting_status:
        inner += "<ReportPostingStatusFilter>%s</ReportPostingStatusFilter>" % posting_status
    if columns:
        inner += "".join("<IncludeColumn>%s</IncludeColumn>" % escape(c) for c in columns)
    inner += _basis(basis)
    return envelope('<GeneralDetailReportQueryRq requestID="1">%s</GeneralDetailReportQueryRq>' % inner)


def job_profitability(p: Period, customer: str | None = None) -> str:
    inner = "<JobReportType>JobProfitabilitySummary</JobReportType>%s" % _period_xml(p)
    if customer:
        inner += "<ReportEntityFilter><FullNameWithChildren>%s</FullNameWithChildren></ReportEntityFilter>" % escape(customer)
    return envelope('<JobReportQueryRq requestID="1">%s</JobReportQueryRq>' % inner)
