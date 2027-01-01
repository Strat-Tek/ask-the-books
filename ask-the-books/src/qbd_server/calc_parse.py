from __future__ import annotations

import calendar
import re
import unicodedata
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Optional

from . import display

CENT = Decimal("0.01")

def _is_ascii_digits(s: str) -> bool:
    return bool(s) and s.isascii() and s.isdigit()


def _split_signed_decimal(s: str):
    neg = s.startswith("-")
    body = s[1:] if neg else s
    if "." in body:
        parts = body.split(".")
        if len(parts) != 2:
            return None
        return neg, parts[0], parts[1]
    return neg, body, None


def _match_percent(s: str) -> bool:
    parsed = _split_signed_decimal(s)
    if parsed is None:
        return False
    _neg, whole, frac = parsed
    if not (1 <= len(whole) <= 9 and _is_ascii_digits(whole)):
        return False
    if frac is not None and not (1 <= len(frac) <= 4 and _is_ascii_digits(frac)):
        return False
    return True


def _match_dollar(s: str) -> bool:
    parsed = _split_signed_decimal(s)
    if parsed is None:
        return False
    neg, whole, frac = parsed
    if neg and whole == "0" and frac is None:
        return False
    if whole != "0":
        if not (1 <= len(whole) <= 9 and "1" <= whole[0] <= "9" and _is_ascii_digits(whole)):
            return False
    if frac is not None and not _is_ascii_digits(frac):
        return False
    return True


def _match_count(s: str) -> bool:
    whole, dot, part = s.partition(".")
    return _is_ascii_digits(whole) and (not dot or _is_ascii_digits(part)) and (whole[0] != "0" or (whole == "0" and part.strip("0") != ""))


def _match_too_large(s: str) -> bool:
    parsed = _split_signed_decimal(s)
    if parsed is None:
        return False
    _neg, whole, frac = parsed
    if not (len(whole) >= 10 and _is_ascii_digits(whole)):
        return False
    if frac is not None and not (1 <= len(frac) <= 2 and _is_ascii_digits(frac)):
        return False
    return True


def _plain_money_form(fig: str) -> str:
    s = fig
    sign = ""
    if s.startswith("-"):
        sign = "-"
        s = s[1:]
    if s.startswith("$"):
        s = s[1:]
    dec = ""
    if "." in s:
        parts = s.split(".")
        if len(parts) != 2:
            return fig
        whole, frac = parts
        if not _is_ascii_digits(frac):
            return fig
        dec = "." + frac
    else:
        whole = s
    if "," in whole:
        groups = whole.split(",")
        if len(groups) < 2 or not (1 <= len(groups[0]) <= 3 and _is_ascii_digits(groups[0])):
            return fig
        if not all(len(g) == 3 and _is_ascii_digits(g) for g in groups[1:]):
            return fig
        return sign + "".join(groups) + dec
    if not _is_ascii_digits(whole):
        return fig
    return sign + whole + dec


def _plain_percent_form(fig: str) -> str:
    low = fig.lower()
    if fig.endswith("%"):
        head = fig[:-1]
    elif low.endswith("percent"):
        head = fig[:-7]
    else:
        return fig
    if head.endswith(" "):
        head = head[:-1]
    return head if _match_percent(head) else fig


def _plain_person(fig: str, unit: str) -> str:
    if unit == "money":
        return _plain_money_form(fig)
    if unit == "percent":
        return _plain_percent_form(fig)
    return _plain_money_form(fig) if fig[:1].isdigit() else fig


def _is_plain_number(s: str) -> bool:
    body = s[1:] if s.startswith("-") else s
    if not body:
        return False
    if "." in body:
        parts = body.split(".")
        return len(parts) == 2 and all(p and p.isascii() and p.isdigit() for p in parts)
    return body.isascii() and body.isdigit()


def _shown_figure(fig: str) -> str:
    return "".join(c for c in fig if unicodedata.category(c) not in ("Cc", "Cf", "Zl", "Zp"))[:32]


def _money(text) -> Optional[Decimal]:
    if not isinstance(text, str):
        return None
    t = text.strip().replace(" ", "").replace(",", "").replace("$", "")
    neg = t.startswith("(") and t.endswith(")")
    if neg:
        t = t[1:-1]
    if not _is_plain_number(t):
        return None
    v = Decimal(t)
    return -v if neg else v


def _fmt(d: Decimal) -> str:
    plain = format(d.quantize(CENT), "f") if d.as_tuple().exponent >= -2 else format(d, "f")
    return display.money_value(plain)


def _q(d: Decimal) -> Decimal:
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


def _sum_decimals(vals) -> Decimal:
    with localcontext() as c:
        c.prec = 60
        vals_list = list(vals)
        if not vals_list:
            return Decimal("0.00")
        return sum(vals_list, Decimal(0))


def _norm(s) -> str:
    return " ".join(str(s or "").lower().split())


_TRAILING_PAREN = re.compile(r"\s*\([^)]*\)\s*\Z")
_MACRO_WORD = re.compile(r"macro\s+([A-Za-z0-9_]+)")
_LOWER_WORD = re.compile(r"[a-z]+")


def _input_ref_num(val) -> Optional[int]:
    s = str(val or "")
    if len(s) >= 2 and s[0] == "i" and s[1:].isascii() and s[1:].isdigit():
        return int(s[1:])
    return None


def _drop_bracket(s: str) -> str:
    return _TRAILING_PAREN.sub("", str(s or "")).strip()


_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
_MONTH_MAP = {name: i + 1 for i, name in enumerate(_MONTHS)}
_MONTH_MAP.update({name[:3]: i + 1 for i, name in enumerate(_MONTHS)})

_RANGE = re.compile(r"^([A-Za-z]+)(?: (\d{1,2}))?(?:,? (\d{4}))? through ([A-Za-z]+)(?: (\d{1,2}))?,? (\d{4})\Z")
_SAME_MONTH_HYPHEN = re.compile(r"^([A-Za-z]+)\s+(\d{1,2})\s*[-\u2013]\s*(\d{1,2}),?\s+(\d{2,4})\Z")
_GEN_RANGE = re.compile(
    r"^([A-Za-z]+)(?:\s+(\d{1,2}))?(?:,?\s+(\d{2,4}))?\s+(?:through|to|[-\u2013])\s+([A-Za-z]+)(?:\s+(\d{1,2}))?,?\s+(\d{2,4})\Z",
    re.I,
)
_ISO_RANGE = re.compile(r"^(\d{4}-\d{2}-\d{2})\s+(?:to|through|[-\u2013])\s+(\d{4}-\d{2}-\d{2})\Z", re.I)
_ONE = re.compile(r"^([A-Za-z]+) (\d{2,4})\Z")
_AS_OF_WORDS = re.compile(r"(?:\bas\s+of\s+)?([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{2,4})", re.I)
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_US_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b")


def _expand_year(y_str: str) -> int:
    y = int(y_str)
    return 2000 + y if y < 100 else y


def _safe_date(y: int, m: int, d: int) -> Optional[date]:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _parse_as_of(text) -> Optional[date]:
    s = str(text or "").strip()
    if not s:
        return None
    m = _ISO_DATE.search(s)
    if m:
        return _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = _AS_OF_WORDS.search(s)
    if m:
        mon = _MONTH_MAP.get(m.group(1).lower())
        if mon:
            return _safe_date(_expand_year(m.group(3)), mon, int(m.group(2)))
    m = _US_DATE.search(s)
    if m:
        return _safe_date(_expand_year(m.group(3)), int(m.group(1)), int(m.group(2)))
    return None


def _norm_iso_date(text) -> str:
    d = _parse_as_of(text)
    return d.isoformat() if d is not None else _norm(text)


def _parse_period_range(text) -> Optional[tuple[date, date]]:
    s0 = _drop_bracket(str(text or "")).strip()
    if not s0:
        return None
    m = _ISO_RANGE.match(s0)
    if m:
        d1, d2 = _parse_as_of(m.group(1)), _parse_as_of(m.group(2))
        if d1 and d2 and d1 <= d2:
            return (d1, d2)
    m = _SAME_MONTH_HYPHEN.match(s0)
    if m:
        mon = _MONTH_MAP.get(m.group(1).lower())
        if mon:
            ye = _expand_year(m.group(4))
            d1, d2 = _safe_date(ye, mon, int(m.group(2))), _safe_date(ye, mon, int(m.group(3)))
            if d1 and d2 and d1 <= d2:
                return (d1, d2)
    m = _GEN_RANGE.match(s0)
    if m:
        a, dd1, yy1, b, dd2, yy2 = m.groups()
        m1, m2 = _MONTH_MAP.get(a.lower()), _MONTH_MAP.get(b.lower())
        if m1 and m2:
            ye = _expand_year(yy2)
            ys = _expand_year(yy1) if yy1 else (ye - 1 if m1 > m2 else ye)
            day1 = int(dd1) if dd1 else 1
            day2 = int(dd2) if dd2 else calendar.monthrange(ye, m2)[1]
            d1, d2 = _safe_date(ys, m1, day1), _safe_date(ye, m2, day2)
            if d1 and d2 and d1 <= d2:
                return (d1, d2)
    m = _ONE.match(s0)
    if m:
        mon = _MONTH_MAP.get(m.group(1).lower())
        if mon:
            y = _expand_year(m.group(2))
            return (date(y, mon, 1), date(y, mon, calendar.monthrange(y, mon)[1]))
    d_single = _parse_as_of(s0) if " - " not in s0 else None
    if d_single is not None:
        return (d_single, d_single)
    return None


def _norm_macro_str(text) -> str:
    raw = str(text or "").strip()
    low = raw.lower()
    if low.startswith("[period not given]") or low.startswith("quickbooks did not state the period in its reply"):
        m = _MACRO_WORD.search(raw)
        if m:
            raw = m.group(1)
    s = _drop_bracket(raw).strip()
    return " ".join(s.replace("_", " ").lower().split())


def _period_key_from_str(*candidates) -> tuple:
    for raw in candidates:
        rng = _parse_period_range(raw)
        if rng is not None:
            return ("period", rng[0], rng[1])
    for raw in candidates:
        txt = _norm_macro_str(raw)
        if txt:
            return ("period_str", txt)
    return ("period_str", "")


def _as_of_key(*candidates) -> tuple:
    for raw in candidates:
        d = _parse_as_of(raw)
        if d is not None:
            return ("as_of", d)
    for raw in candidates:
        txt = _norm(_drop_bracket(str(raw or "")))
        if txt:
            return ("as_of_str", txt)
    return ("as_of_unresolved",)


_MACRO_CONTAINERS = {
    "this year to date": frozenset({"this quarter", "this quarter to date", "this fiscal quarter", "this fiscal quarter to date", "this month", "this month to date", "this week", "this week to date", "today"}),
    "year to date": frozenset({"this quarter", "this quarter to date", "this fiscal quarter", "this fiscal quarter to date", "this month", "this month to date", "this week", "this week to date", "today"}),
    "this year": frozenset({"this quarter", "this quarter to date", "this fiscal quarter", "this fiscal quarter to date", "this month", "this month to date", "this week", "this week to date", "today"}),
    "this fiscal year to date": frozenset({"this quarter", "this quarter to date", "this fiscal quarter", "this fiscal quarter to date", "last fiscal quarter", "this month", "this month to date", "this week", "this week to date", "today"}),
    "last fiscal year": frozenset({"last fiscal quarter"}),
    "this quarter to date": frozenset({"this month", "this month to date", "this week", "this week to date", "today"}),
    "this quarter": frozenset({"this month", "this month to date", "this week", "this week to date", "today"}),
    "this fiscal quarter to date": frozenset({"this month", "this month to date", "this week", "this week to date", "today"}),
    "this fiscal quarter": frozenset({"this month", "this month to date", "this week", "this week to date", "today"}),
    "this month to date": frozenset({"this week", "this week to date", "today"}),
    "this month": frozenset({"this week", "this week to date", "today"}),
    "this week to date": frozenset({"today"}),
    "this week": frozenset({"today"}),
}


def _shift_month_start(d: date, delta_months: int) -> date:
    m_idx = (d.year * 12 + (d.month - 1)) + delta_months
    y, m0 = divmod(m_idx, 12)
    return date(y, m0 + 1, 1)


def _resolve_macro_range(macro: str, qb_day: Optional[date]) -> Optional[tuple[date, date]]:
    if macro in ("all dates", "all"):
        return (date.min, date.max)
    if qb_day is None or not macro:
        return None
    if macro == "today":
        return (qb_day, qb_day)
    if macro == "yesterday":
        prev = qb_day - timedelta(days=1)
        return (prev, prev)
    if macro in ("this week to date", "this week"):
        sun = qb_day - timedelta(days=(qb_day.weekday() + 1) % 7)
        end = qb_day if macro.endswith("to date") else sun + timedelta(days=6)
        return (sun, end)
    if macro == "last week":
        this_sun = qb_day - timedelta(days=(qb_day.weekday() + 1) % 7)
        return (this_sun - timedelta(days=7), this_sun - timedelta(days=1))
    if macro in ("this month to date", "this month"):
        end = qb_day if macro.endswith("to date") else date(qb_day.year, qb_day.month, calendar.monthrange(qb_day.year, qb_day.month)[1])
        return (date(qb_day.year, qb_day.month, 1), end)
    if macro == "last month":
        start = _shift_month_start(qb_day, -1)
        return (start, date(start.year, start.month, calendar.monthrange(start.year, start.month)[1]))
    if macro in ("this quarter to date", "this calendar quarter to date", "this quarter", "this calendar quarter"):
        q_start_m = ((qb_day.month - 1) // 3) * 3 + 1
        q_end_m = q_start_m + 2
        end = qb_day if macro.endswith("to date") else date(qb_day.year, q_end_m, calendar.monthrange(qb_day.year, q_end_m)[1])
        return (date(qb_day.year, q_start_m, 1), end)
    if macro in ("last quarter", "last calendar quarter"):
        cur_q_start = date(qb_day.year, ((qb_day.month - 1) // 3) * 3 + 1, 1)
        start = _shift_month_start(cur_q_start, -3)
        end_m = _shift_month_start(cur_q_start, -1)
        return (start, date(end_m.year, end_m.month, calendar.monthrange(end_m.year, end_m.month)[1]))
    if macro in ("this year to date", "year to date", "this calendar year to date", "this year", "this calendar year"):
        end = qb_day if macro.endswith("to date") else date(qb_day.year, 12, 31)
        return (date(qb_day.year, 1, 1), end)
    if macro in ("last year", "last calendar year"):
        return (date(qb_day.year - 1, 1, 1), date(qb_day.year - 1, 12, 31))
    return None


def _periods_overlap(k1: tuple, k2: tuple, qb_day: Optional[date] = None) -> bool:
    if k1 == k2:
        return False
    r1 = k1 if k1[0] == "period" else (("period",) + rng if (rng := _resolve_macro_range(k1[1], qb_day)) is not None else k1)
    r2 = k2 if k2[0] == "period" else (("period",) + rng if (rng := _resolve_macro_range(k2[1], qb_day)) is not None else k2)
    if r1[0] == "period" and r2[0] == "period":
        if r1 == r2:
            return False
        return r1[1] <= r2[2] and r2[1] <= r1[2]
    if r1[0] == "period_str" and r2[0] == "period_str":
        a, b = r1[1], r2[1]
        if a in ("all dates", "all") or b in ("all dates", "all"):
            return True
        return b in _MACRO_CONTAINERS.get(a, ()) or a in _MACRO_CONTAINERS.get(b, ())
    return True


_WHOLE_MONTH_WORDS = {"last month": 1, "last fiscal quarter": 3, "last fiscal year": 12}


def month_count(words, books_day: Optional[date] = None) -> int:
    s0 = _drop_bracket(words)
    if _norm(s0) in _WHOLE_MONTH_WORDS:
        return _WHOLE_MONTH_WORDS[_norm(s0)]
    if _ISO_RANGE.match(s0):
        rng = _parse_period_range(s0)
        if not rng or rng[0].day != 1 or rng[1].day != calendar.monthrange(rng[1].year, rng[1].month)[1]:
            return 0
        if books_day is not None and rng[1] > books_day:
            return 0
        return (rng[1].year - rng[0].year) * 12 + rng[1].month - rng[0].month + 1
    m = _RANGE.match(s0)
    if m:
        a, d1, y1, b, d2, y2 = m.groups()
    else:
        m = _ONE.match(s0)
        if not m:
            return 0
        a, y1, d1, d2 = m.group(1), None, None, None
        b, y2 = a, m.group(2)
    if a.lower() not in _MONTHS or b.lower() not in _MONTHS:
        return 0
    m1, m2, ye = _MONTHS.index(a.lower()), _MONTHS.index(b.lower()), _expand_year(y2)
    ys = int(y1) if y1 else (ye - 1 if m1 > m2 else ye)
    if d1 and int(d1) != 1:
        return 0
    last_day = calendar.monthrange(ye, m2 + 1)[1]
    if d2 and int(d2) != last_day:
        return 0
    if d1 and not d2 and a != b:
        return 0
    if books_day is not None and date(ye, m2 + 1, last_day) > books_day:
        return 0
    count = (ye - ys) * 12 + (m2 - m1) + 1
    return count if count > 0 else 0


def _norm_basis(val) -> str:
    b = _norm(val)
    if b in ("accrual", "cash"):
        return b
    return ""


def _read_default_today(tool: str, s: dict, default_today: Optional[bool]) -> bool:
    if default_today is not None:
        return bool(default_today)
    if tool in ("bills_to_pay", "late_customers_list"):
        return True
    if tool in ("what_were_worth", "who_owes_us", "who_do_we_owe"):
        return not (s.get("as_of_date") or s.get("historical"))
    if tool == "report_detail" and s.get("kind") in ("ar_aging_detail", "ap_aging_detail"):
        return not (s.get("as_of_date") or s.get("historical"))
    return False
