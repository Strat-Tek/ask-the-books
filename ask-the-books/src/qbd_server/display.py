import re
from typing import Any, Callable

_A = re.ASCII
_WHOLE = re.compile(r"^(-?)(\d{4,})(\.\d+)\Z", _A)
_IN_TEXT = re.compile(r"(?<![\w.,-])(-?)(\d{4,})(\.\d+)(?![\w%]|[.,]\d)", _A)
_GROUP = re.compile(r"\B(?=(\d{3})+(?!\d))", _A)

MONEY_KEYS = frozenset({"a", "amount", "applied_amount", "b", "balance", "bank_balance", "cash_total", "cost_before_markup", "credit_amount", "credit_remaining", "current", "customer_total", "invoiced_amount",
                        "invoiced_amounts", "net_income", "open_amount", "open_balance", "rate", "sales_tax_total", "subtotal", "total", 
                        "unused_amount", "value", "vendor_total"})
MONEY_DICTS = frozenset({"aging_columns", "groups"})
PROSE_KEYS = frozenset({"text", "notices", "ranking", "limit_sentence"})
COLUMNS_KEY = "money_columns"
PERCENT_COLUMNS_KEY = "percent_columns"
_DOLLAR_NUM = re.compile(r"^-?[\d,]+(?:\.\d+)?\Z", _A)

MONEY, PROSE, OTHER = "money", "prose", "other"


def _group(digits: str) -> str:
    return _GROUP.sub(",", digits)


def money_value(s: Any) -> Any:
    if not isinstance(s, str):
        return s
    m = _WHOLE.match(s)
    return m.group(1) + _group(m.group(2)) + m.group(3) if m else s


def tokens(s: str) -> list:
    return [m.group(0) for m in _IN_TEXT.finditer(s)]


def _walk(obj: Any, fn: Callable[[str, str], str], key: Any = None, cols: frozenset = frozenset(), money_dict: bool = False) -> Any:
    if isinstance(obj, dict):
        if isinstance(obj.get(COLUMNS_KEY), (list, tuple, set, frozenset)):
            cols = frozenset(obj[COLUMNS_KEY])
        out = {}
        for k, v in obj.items():
            if k in (COLUMNS_KEY, PERCENT_COLUMNS_KEY):
                continue
            if k == "values" and isinstance(v, dict):
                out[k] = {t: (fn(MONEY if t in cols else OTHER, c) if isinstance(c, str) else _walk(c, fn, t, cols)) for t, c in v.items()}
            else:
                cell = key == "rows" and isinstance(v, str) and k in cols
                out[k] = _walk(v, fn, k, cols, money_dict or k in MONEY_DICTS or cell)
        return out
    if isinstance(obj, list):
        return [_walk(v, fn, key, cols, money_dict) for v in obj]
    if isinstance(obj, str):
        return fn(MONEY if money_dict or key in MONEY_KEYS else PROSE if key in PROSE_KEYS else OTHER, obj)
    return obj


def sets(structured: Any) -> tuple:
    money: set = set()
    other: set = set()

    def note(kind: str, s: str) -> str:
        if kind == MONEY:
            money.add(s)
        elif kind == OTHER:
            other.add(s)
            other.update(tokens(s))
        return s

    _walk(structured, note)
    return money, other


def sentence(s: Any, money: set, other: set) -> Any:
    if not isinstance(s, str):
        return s

    def one(m: "re.Match") -> str:
        if m.group(0) in other and m.group(0) not in money:
            return m.group(0)
        return m.group(1) + _group(m.group(2)) + m.group(3)

    return _IN_TEXT.sub(one, s)


def for_claude(obj: Any, money: set, other: set) -> Any:
    return _walk(obj, lambda kind, s: money_value(s) if kind == MONEY else sentence(s, money, other) if kind == PROSE else s)


def _md_cell(val: Any) -> str:
    return str(val if val is not None else "").replace("\r", " ").replace("\n", " ").replace("|", "\\|")


def _md_table(headers: list[str], body_rows: list[list[str]]) -> str:
    head_line = "| " + " | ".join(_md_cell(h) for h in headers) + " |"
    sep_line = "| " + " | ".join(["---"] * len(headers)) + " |"
    lines = [head_line, sep_line]
    for row in body_rows:
        lines.append("| " + " | ".join(_md_cell(c) for c in row) + " |")
    return "\n".join(lines)


def dollar(val: Any) -> Any:
    if not isinstance(val, str):
        return val
    s = val.strip()
    if not s or s.endswith("%"):
        return val
    neg = False
    while s.startswith(("-", "$")):
        if s.startswith("-"):
            neg = not neg
        s = s[1:]
    if not _DOLLAR_NUM.match(s):
        return val
    plain = s.replace(",", "")
    if plain.replace(".", "").strip("0") == "":
        return "$0.00"
    formatted = (money_value(plain) if "." in plain else _group(plain)) if "," not in s else s
    return ("-$" if neg else "$") + formatted
