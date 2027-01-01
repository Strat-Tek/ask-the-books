from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from .qb_errors import QbError
from .qb_parse import Reply

MONEY_TYPE = "AMTTYPE"


def column_name(columns: list, i: int) -> str:
    return columns[i] if i < len(columns) and columns[i] else "col%d" % (i + 1)


_KINDS = {"TextRow": "text", "DataRow": "data", "SubtotalRow": "subtotal", "TotalRow": "total"}


@dataclass
class Row:
    kind: str
    label: str
    name: str
    values: list
    row_key: str | None = None


@dataclass
class ParsedReport:
    title: str
    subtitle: str
    basis: str
    columns: list
    rows: list = field(default_factory=list)
    figure_index: int | None = None
    col_types: list = field(default_factory=list)
    col_kinds: list = field(default_factory=list)
    num_rows: int | None = None
    column_period: str = ""

    @property
    def money_titles(self) -> set:
        return {column_name(self.columns, i) for i in range(len(self.columns)) if i < len(self.col_types) and self.col_types[i] == MONEY_TYPE}

    @property
    def total_index(self) -> int:
        if self.figure_index is not None and 0 <= self.figure_index < len(self.columns):
            return self.figure_index
        for i, t in enumerate(self.columns):
            if t.strip().upper() == "TOTAL":
                return i
        return len(self.columns) - 1


def parse(reply: Reply) -> ParsedReport:
    ret = reply.element.find("ReportRet")
    if ret is None:
        raise QbError("E12", raw="no ReportRet in %s" % reply.request_name)
    descs = sorted(ret.findall("ColDesc"), key=lambda c: int(c.get("colID", "0") or 0))
    col_ids = [c.get("colID", "") for c in descs]
    titles, types, kinds = {}, {}, {}
    for c in descs:
        kinds[c.get("colID", "")] = (c.findtext("ColType") or "").strip()
        types[c.get("colID", "")] = (c.get("dataType") or "").strip()
        t = " ".join(x.get("value", "") for x in c.findall("ColTitle") if x.get("value")).strip()
        titles[c.get("colID", "")] = t
    value_ids = col_ids[1:] if col_ids else []
    rows: list[Row] = []
    data = ret.find("ReportData")
    for el in (list(data) if data is not None else []):
        kind = _KINDS.get(el.tag)
        if kind is None:
            continue
        if kind == "text":
            v = el.get("value", "")
            rows.append(Row("text", v, v, []))
            continue
        cols = {c.get("colID", ""): c.get("value", "") for c in el.findall("ColData")}
        rd = el.find("RowData")
        first = cols.get(col_ids[0], "") if col_ids else ""
        if kind == "data" and rd is None and first.startswith("Total ") and not any(
                v.strip() for k, v in cols.items() if k != col_ids[0]):
            kind = "subtotal"
        name = rd.get("value", "") if rd is not None else first
        rows.append(Row(kind, first or name, name or first, [cols.get(i, "") for i in value_ids],
                        row_key=rd.get("value", "") if rd is not None else None))
    return ParsedReport(
        title=ret.findtext("ReportTitle") or "",
        subtitle=ret.findtext("ReportSubtitle") or "",
        basis=ret.findtext("ReportBasis") or "",
        columns=[titles.get(i, "") for i in value_ids],
        rows=rows,
        col_types=[types.get(i, "") for i in value_ids],
        col_kinds=[kinds.get(i, "") for i in value_ids],
        num_rows=_count(ret.findtext("NumRows")),
        column_period=_shared_period(descs[1:]),
    )


def _shared_period(value_descs) -> str:
    tops = set()
    for c in value_descs:
        rows = {x.get("titleRow"): (x.get("value") or "").strip() for x in c.findall("ColTitle")}
        if not rows.get("1") or not rows.get("2"):
            return ""
        tops.add(rows["1"])
    return tops.pop() if len(tops) == 1 else ""


def _count(text) -> int | None:
    t = (text or "").strip()
    return int(t) if t.isdigit() else None


def money_text(s: str) -> str:
    return (s or "").strip()


def amount_key(s: str) -> Decimal:
    t = (s or "").replace(",", "").replace("$", "").strip()
    if t.startswith("(") and t.endswith(")"):
        t = "-" + t[1:-1]
    try:
        return Decimal(t)
    except InvalidOperation:
        return Decimal("-Infinity")


def grand_total(rep: ParsedReport) -> str | None:
    idx = rep.total_index
    for r in reversed(rep.rows):
        if r.kind == "total" and idx < len(r.values) and r.values[idx].strip():
            return r.values[idx].strip()
    return None


def values_by_column(columns: list, values: list) -> dict:
    return {column_name(columns, i): money_text(v) for i, v in enumerate(values)}


def oldest_columns(rep: ParsedReport, n: int = 2) -> list:
    idx = rep.total_index
    names = [column_name(rep.columns, i) for i in range(len(rep.columns))]
    return list(reversed(names[max(0, idx - n):idx]))


def customer_unit(rep: ParsedReport, include_jobs: bool = False) -> list[dict]:
    idx = rep.total_index
    cell = lambda r: r.values[idx] if idx < len(r.values) else ""
    subtotal_names = {r.name for r in rep.rows if r.kind == "subtotal" and ":" not in r.name}
    jobs: dict[str, list[Row]] = {}
    for r in rep.rows:
        if r.kind == "data" and ":" in r.name:
            jobs.setdefault(r.name.split(":", 1)[0], []).append(r)
    items = []
    for r in rep.rows:
        if r.kind == "subtotal" and ":" not in r.name and cell(r).strip():
            items.append((r.name, cell(r), "subtotal", r))
        elif r.kind == "data" and ":" not in r.name and cell(r).strip():
            if r.name in subtotal_names:
                continue
            if any(r.name == n + " - Other" for n in subtotal_names):
                continue
            items.append((r.name, cell(r), "data", r))
    items = sorted(items, key=lambda it: amount_key(it[1]), reverse=True)
    out = []
    for name, amt, src, row in items:
        entry = {"label": name, "total": money_text(amt), "source_row": "Total row" if src == "subtotal" else "single row",
                 "values": values_by_column(rep.columns, row.values)}
        if include_jobs and name in jobs:
            entry["jobs"] = [{"label": j.label, "full_name": j.name, "total": money_text(cell(j))} for j in jobs[name]]
        out.append(entry)
    return out



REFUSED_CODES = {"3260", "3261", "3262"}
_REFUSED_TEXT = re.compile(r"need ['\"]?view['\"]? access|not (?:have )?permission to view|insufficient permission level", re.I)
_LIMITED_TEXT = re.compile(r"permitted to view|out of balance|limited", re.I)


def classify(reply: Reply, has_rows: bool | None = None) -> str:
    code = (reply.status_code or "").strip()
    msg = reply.status_message or ""
    if code in REFUSED_CODES or _REFUSED_TEXT.search(msg):
        return "refused"
    if code in ("", "0"):
        return "limited" if _LIMITED_TEXT.search(msg) else "ok"
    try:
        n = int(code)
    except ValueError:
        return "error"
    if _LIMITED_TEXT.search(msg) and has_rows:
        return "limited"
    if 0 <= n <= 499 and reply.status_severity in ("Info", "Warn", ""):
        if has_rows:
            return "limited" if reply.status_severity == "Warn" else "ok"
        return "empty"
    return "error"
