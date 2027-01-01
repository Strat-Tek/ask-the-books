from __future__ import annotations

import io
import os
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Optional



from .excel_temp import clear_open_files, default_temp_dir, open_with_windows
from .qb_errors import SENTENCES as _ALL, exc_token

SENTENCES = {k: _ALL[k] for k in ("E22", "E23")}

SUMMARY_HEADING = "Written summary (written by Claude from the figures in the Report sheet)"
SUMMARY_MAX = 200
NAME_MAX = 120
MONEY_FORMAT = "$#,##0.00;-$#,##0.00"
RATE_MONEY_FORMAT = "$#,##0.00###;-$#,##0.00###"
PLAIN_DECIMAL_FORMAT = "#,##0.00"

_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {"COM%d" % i for i in range(1, 10)} | {"LPT%d" % i for i in range(1, 10)}
_BAD_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]')
_XML_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_MONEY = re.compile(r"^-?(\d{1,3}(,\d{3})+|\d+)\.\d{2}$")
NUMBER_COLUMNS = frozenset({"quantity", "received quantity", "cost before markup", "rate", "quantity on hand", "reorder point", "build point", "due in days", "discount days", "discount percent", "aging", "days late"})
NUMBER_COLUMN_END = " qty"
UNIT_MONEY_COLUMNS = frozenset({"rate", "cost before markup"})
_PERCENT_TITLES = frozenset({"discount percent", "tax rate"})
_SUBTABLE_MONEY_TITLES = frozenset({"amount", "open balance", "balance", "total", "subtotal", "sales tax"})
_NUMBER = re.compile(r"^-?(0|[1-9][0-9]*|[1-9][0-9]{0,2}(,[0-9]{3})+)(\.[0-9]+)?$")


class ExcelError(Exception):

    def __init__(self, key: str, raw: str = "", fill: Optional[dict] = None):
        super().__init__(key)
        self.key = key
        self.raw = raw
        self.fill = fill or {}

    @property
    def sentence(self) -> str:
        text = SENTENCES[self.key]
        for k, v in self.fill.items():
            text = text.replace("{" + k + "}", str(v))
        return text

    def __str__(self) -> str:
        return self.sentence




def clean_report_name(name: str) -> str:
    s = _BAD_CHARS.sub("", str(name or ""))
    s = re.sub(r"\s+", " ", s).strip().rstrip(". ").strip()
    s = s[:NAME_MAX].rstrip(". ").strip()
    if not s:
        raise ExcelError("E22", raw="empty after cleaning: %r" % (name,))
    stem = s.split(".")[0].strip().upper()
    if stem in _RESERVED:
        raise ExcelError("E22", raw="reserved device name: %r" % (name,))
    return s


def _text(v) -> str:
    return _XML_BAD.sub("", "" if v is None else str(v))


def _set_text(cell, value) -> None:
    cell.value = _text(value)
    cell.data_type = "s"


def _is_number_column(title: str) -> bool:
    t = title.strip().lower()
    return t in NUMBER_COLUMNS or (" " + t).endswith(NUMBER_COLUMN_END)


def _column_kind(title: str, money_set: frozenset, unit_set: frozenset, percent_set: frozenset, has_explicit_money: bool) -> str:
    t = title.strip()
    tl = t.lower()
    if t in percent_set or tl in percent_set or "%" in tl or tl in _PERCENT_TITLES:
        return "percent"
    if t in unit_set or tl in unit_set or tl in UNIT_MONEY_COLUMNS:
        return "unit_money"
    if _is_number_column(title):
        return "number"
    if has_explicit_money:
        return "money" if (t in money_set or tl in money_set) else "text"
    return "auto_money"


def _col_kinds_for(titles: list, width: int, report: dict, subtable: bool = False) -> list:
    if subtable:
        out = []
        for t in titles:
            tl = t.strip().lower()
            if "%" in tl or tl in _PERCENT_TITLES:
                out.append("percent")
            elif tl in UNIT_MONEY_COLUMNS:
                out.append("unit_money")
            elif _is_number_column(t):
                out.append("number")
            elif tl in _SUBTABLE_MONEY_TITLES:
                out.append("money")
            else:
                out.append("text")
        return out + ["text"] * max(0, width - len(out))
    raw_money = report.get("money_columns")
    has_explicit = raw_money is not None
    money_set = frozenset(x for item in (raw_money or ()) if isinstance(item, str) for x in (item.strip(), item.strip().lower()))
    unit_set = frozenset(x for item in (report.get("unit_money_columns") or ()) if isinstance(item, str) for x in (item.strip(), item.strip().lower()))
    percent_set = frozenset(x for item in (report.get("percent_columns") or ()) if isinstance(item, str) for x in (item.strip(), item.strip().lower()))
    out = []
    for idx, t in enumerate(titles):
        if has_explicit and idx in (raw_money or ()):
            out.append("money")
        else:
            out.append(_column_kind(t, money_set, unit_set, percent_set, has_explicit))
    pad = "text" if has_explicit else "auto_money"
    return out + [pad] * max(0, width - len(out))


def _set_value(cell, raw, number: bool = False, col_kind: Optional[str] = None) -> bool:
    if isinstance(raw, date):
        cell.value = raw
        return True
    kind = col_kind if col_kind is not None else ("number" if number else "auto_money")
    s = _text(raw).strip()
    if kind in ("number", "unit_money") and not s:
        return False
    if kind == "unit_money":
        if not s.endswith("%") and _NUMBER.match(s):
            try:
                cell.value = Decimal(s.replace(",", ""))
                frac = s.split(".", 1)[1] if "." in s else ""
                cell.number_format = RATE_MONEY_FORMAT if len(frac) > 2 else MONEY_FORMAT
                return True
            except InvalidOperation:
                pass
        _set_text(cell, raw)
        return False
    money = _MONEY.match(s)
    if kind in ("money", "auto_money"):
        if money:
            try:
                cell.value = Decimal(s.replace(",", ""))
                cell.number_format = MONEY_FORMAT
                return True
            except InvalidOperation:
                pass
    elif kind in ("percent", "number"):
        if money or _NUMBER.match(s):
            try:
                cell.value = Decimal(s.replace(",", ""))
                if money:
                    cell.number_format = PLAIN_DECIMAL_FORMAT
                return True
            except InvalidOperation:
                pass
    _set_text(cell, raw)
    return False




def _rows_of(report: dict) -> list:
    out = []
    for r in report.get("rows") or []:
        if isinstance(r, dict):
            out.append((str(r.get("label", "")), str(r.get("kind", "data")), [("" if v is None else v) for v in (r.get("values") or [])]))
        else:
            r = list(r)
            out.append((str(r[0]) if r else "", "data", r[1:]))
    return out


def check_summary_lines(lines) -> list:
    if not isinstance(lines, (list, tuple)) or len(lines) != 2:
        raise ExcelError("E23", raw="summary lines count: %r" % (lines,))
    out = []
    for ln in lines:
        s = _text(ln).strip()
        if not s or len(s) > SUMMARY_MAX:
            raise ExcelError("E23", raw="summary line length %d" % len(s))
        out.append(s)
    return out


def _write_report_sheet(ws, report: dict, now: datetime) -> None:
    from openpyxl.styles import Font

    bold = Font(bold=True)
    retrieved = _text(report.get("retrieved_at") or now.strftime("%Y-%m-%d %H:%M"))
    company = _text(report.get("company") or "")
    name = _text(report.get("report") or "Report")
    period = _period_text(report, "" if report.get("search_label") else "QuickBooks did not state the period in its reply")
    source = "Source: QuickBooks' own %s report, retrieved %s" % (name, retrieved)
    if report.get("lines_of"):
        source = "Source: %s in QuickBooks, retrieved %s" % (report["lines_of"], retrieved)
    if report.get("partial"):
        source += ". Partial: this is the first part of a longer result (the row limit was reached); ask for a narrower date range or name for the rest"
    if report.get("limited"):
        source += ". QuickBooks says this report only includes the kinds of transactions this sign-in is allowed to view"

    _set_text(ws.cell(row=1, column=1), "%s - %s" % (company, name) + ((". " + _ALL["P4"]) if report.get("partial") else ""))
    ws.cell(row=1, column=1).font = bold
    _set_text(ws.cell(row=2, column=1), period)
    _set_text(ws.cell(row=3, column=1), source)
    r = 5
    cols = [_text(c) for c in (report.get("columns") or [])]
    rows = _rows_of(report)
    width = max([len(cols)] + [len(v) + 1 for _, _, v in rows] + [1])
    col_kinds = _col_kinds_for(cols, width, report)
    text_cols = set(report.get("text_columns", ()))
    titles = [r] if len(cols) > 1 or len(cols) == width else []
    if cols:
        for i, t in enumerate(cols):
            c = ws.cell(row=r, column=i + 1)
            _set_text(c, t)
            c.font = bold
        r += 1
    p4 = _ALL["P4"]
    p4_written = any(label == p4 for label, _, _ in rows)
    for label, kind, values in rows:
        is_total = kind in ("total", "subtotal")
        if kind == "total" and report.get("partial") and not p4_written:
            _set_text(ws.cell(row=r, column=1), p4)
            r += 1
            p4_written = True
        c = ws.cell(row=r, column=1)
        _set_text(c, label)
        if is_total:
            c.font = bold
        if kind == "subtotal" and len(values) > 1 and all(v and not re.search(r"\d", _text(v)) for v in values):
            titles.append(r)
            col_kinds = _col_kinds_for([label] + [_text(v) for v in values], width, report, subtable=True)
            text_cols = set()
        for i, v in enumerate(values):
            c = ws.cell(row=r, column=i + 2)
            _set_text(c, v) if i + 1 in text_cols else _set_value(c, v, col_kind=col_kinds[i + 1])
            if is_total:
                c.font = bold
        r += 1
    ws.column_dimensions["A"].width = 44
    for i in range(2, width + 1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = 18
    if titles:
        ws.freeze_panes = ws.cell(row=titles[0] + 1 if len(titles) == 1 else 1, column=2)


def build_workbook(report: dict, summary_lines, now: Optional[datetime] = None, template: bool = False) -> bytes:
    lines = check_summary_lines(summary_lines)
    now = now or datetime.now()
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    wb.template = template
    ws = wb.active
    ws.title = "Report"
    bold = Font(bold=True)
    _write_report_sheet(ws, report, now)
    for title, more in (report.get("more_sheets") or {}).items():
        _write_report_sheet(wb.create_sheet(title), more, now)

    ss = wb.create_sheet("Summary")
    _set_text(ss.cell(row=1, column=1), SUMMARY_HEADING.replace("the Report sheet", "the other sheets") if report.get("more_sheets") else SUMMARY_HEADING)
    ss.cell(row=1, column=1).font = bold
    _set_text(ss.cell(row=2, column=1), lines[0])
    _set_text(ss.cell(row=3, column=1), lines[1])
    ss.column_dimensions["A"].width = 100

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _write_unique(folder: Path, file_name: str, data: bytes) -> Path:
    stem = file_name[: -len(".xlsx")]
    for n in range(1, 1000):
        name = file_name if n == 1 else "%s (%d).xlsx" % (stem, n)
        target = folder / name
        if target.parent.resolve() != folder.resolve() or not name.lower().endswith(".xlsx"):
            raise DownloadsRefused(raw="path escape")
        try:
            with open(target, "xb") as f:
                f.write(data)
            return target
        except FileExistsError:
            continue
        except OSError as e:
            raise DownloadsRefused(raw="write failed: %s" % exc_token(e))
    raise DownloadsRefused(raw="too many files with this name")



_NO_PERIOD = "QuickBooks did not state the period"


class DownloadsRefused(ExcelError):

    def __init__(self, raw: str = ""):
        super().__init__("SV_DL_REFUSED", raw=raw)

    @property
    def sentence(self) -> str:
        return _ALL["SV_DL_REFUSED"]


def downloads_folder() -> Path:
    if os.name != "nt":
        raise DownloadsRefused(raw="not Windows")
    import ctypes
    from ctypes import wintypes

    class _GUID(ctypes.Structure):
        _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]

    guid = _GUID(0x374DE290, 0x123F, 0x4565, (ctypes.c_ubyte * 8)(0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B))
    out = ctypes.c_wchar_p()
    try:
        hr = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out))
        if hr != 0 or not out.value:
            raise DownloadsRefused(raw="SHGetKnownFolderPath hr=%r" % hr)
        return Path(out.value)
    except DownloadsRefused:
        raise
    except Exception as e:
        raise DownloadsRefused(raw="known folder failed: %s" % exc_token(e))
    finally:
        try:
            ctypes.windll.ole32.CoTaskMemFree(out)
        except Exception:
            pass


def report_date_text(report: dict, today: Optional[date] = None) -> str:
    for key in ("as_of", "period_label", "report_dates"):
        v = str(report.get(key) or "").strip()
        if key == "period_label" and not re.search(r"\d", v):
            continue
        if v and not v.startswith(_NO_PERIOD):
            try:
                return clean_report_name(v)
            except ExcelError:
                continue
    return "retrieved %s" % (today or date.today()).isoformat()


def dated_file_name(title: str, report: dict, today: Optional[date] = None) -> str:
    return "%s %s.xlsx" % (clean_report_name(title), report_date_text(report, today))


def _open_with_windows(path: str) -> None:
    open_with_windows(path)


def _write_template(tdir: Path, file_name: str, data: bytes) -> Path:
    stem = file_name[: -len(".xlsx")]
    for n in range(1, 1000):
        tmp = tdir / ("%s Book.xltx" % stem if n == 1 else "%s (%d) Book.xltx" % (stem, n))
        try:
            with open(tmp, "xb") as f:
                f.write(data)
            return tmp
        except FileExistsError:
            continue
    raise OSError("too many templates with this name")


def _bytes(x) -> bytes:
    return x() if callable(x) else x


def deliver_bytes(data_open, data_save, file_name: str, opener, downloads_dir, temp_dir) -> dict:
    tdir = Path(temp_dir) if temp_dir is not None else default_temp_dir()
    clear_open_files(tdir)
    reason = "no_template"
    try:
        tdir.mkdir(parents=True, exist_ok=True)
        tmp = _write_template(tdir, file_name, _bytes(data_open))
        reason = "no_excel"
        (opener or _open_with_windows)(str(tmp))
        return {"ok": True, "outcome": "opened", "reason": None, "path": str(tmp), "file_name": tmp.name, "folder": None}
    except OSError:
        pass
    dl = Path(downloads_dir) if downloads_dir is not None else downloads_folder()
    if not dl.is_dir():
        raise DownloadsRefused(raw="downloads folder missing")
    path = _write_unique(dl, file_name, _bytes(data_save))
    return {"ok": True, "outcome": "saved_downloads", "reason": reason, "path": str(path), "file_name": path.name, "folder": str(dl)}


def deliver(report: dict, summary_lines, *, today: Optional[date] = None,
            now: Optional[datetime] = None, opener=None, downloads_dir=None, temp_dir=None) -> dict:
    check_summary_lines(summary_lines)
    name = dated_file_name(_text(report.get("report") or "Report"), report, today)
    return deliver_bytes(lambda: build_workbook(report, summary_lines, now=now, template=True), lambda: build_workbook(report, summary_lines, now=now),
                         name, opener, downloads_dir, temp_dir)


def _period_text(report: dict, fallback: str) -> str:
    label = _text(report.get("search_label") or "")
    if label.casefold() == _text(report.get("report") or "Report").casefold():
        label = ""
    return _text(report.get("period_label") or label or fallback)


