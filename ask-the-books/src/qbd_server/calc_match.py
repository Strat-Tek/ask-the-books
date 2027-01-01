from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from fractions import Fraction
from math import ceil
from typing import Optional

from .calc_parse import _norm
from .calc_rows import _canon_id, _top

_WORDS = re.compile(r"[a-z0-9]+")
_SMALL_WORDS = frozenset({"the", "of", "for", "on", "a", "an", "and", "in", "to", "from", "total", "open", "s"})
_COLUMN_NAMES = {"open_balance": "open balance", "sales_tax_total": "sales tax", "unused_amount": "unused amount"}


def _words(text) -> set:
    return set(_WORDS.findall(_norm(text)))


def _known_words(e: dict) -> set:
    out = set().union(*(_words(a) for a in e["aliases"])) if e["aliases"] else set()
    return out.union(*(_words(str(e[k]).replace("_", " ")) for k in ("tool", "report", "period_label", "txn_type", "date", "col_norm", "party", "number")), *(_words(p) for p in e["account_path"]))


def _known_words_of_header(e: dict) -> set:
    return set().union(*(_words(str(e[k]).replace("_", " ")) for k in ("tool", "report", "period_label", "txn_type", "date", "col_norm", "party", "number")), *(_words(p) for p in e["account_path"]))


def _names_read(held: list) -> tuple:
    parties = {_norm(e["party"]) for e in held if e["party"] and (e["doc"] or e["line_of"] or e["party_kind"])}
    names = {part for p in parties for part in (p.removeprefix("total ").split(":")[0], p.partition(":")[2]) if part}
    return {_norm(e["number"]) for e in held if e["number"] and (e["doc"] or e["line_of"])}, [(set(w), w[0] if any(p.startswith(x) for p in parties) else "") for x in names if (w := _WORDS.findall(x))]


_DOCUMENTS = frozenset({"invoice", "invoices", "bill", "bills", "estimate", "quote", "payment", "deposit", "credit", "memo", "order", "receipt", "check"})
_SAID_OF_MONEY = frozenset({"amount", "balance", "due", "past", "owed", "unpaid", "paid", "remaining", "left", "final", "first", "last", "current"})
_NAMED = re.compile(r"[A-Z][\w.'&-]*[^\W\d](?:,? [A-Z][\w.'&-]*[^\W\d])+")


def _somebody_else(line: str, want: set, e: dict, read: tuple) -> bool:
    numbers, names = read
    if e["kind"] == "list_total":
        his = _words((e["list_of"] or "").partition(": ")[2])
        more = want - _known_words(e) - his
        return bool(his) and any(words & more and (words <= want or first in more) for words, first in names)
    if not (e["doc"] or e["line_of"] or e["party_kind"]):
        return False
    more = want - _known_words(e)
    alone = not want & _known_words(e) - _DOCUMENTS
    if any(_words(p[0]) <= more - _DOCUMENTS - _SAID_OF_MONEY for p in _NAMED.finditer(line) if alone or "," in p[0]):
        return True
    return bool(more & numbers) or bool(e["number"]) and any(w.isdigit() and len(w) > 2 for w in more) or any(words & more and (words <= want or first in more) for words, first in names)


def _plain_name(party) -> str:
    whose = str(party or "").split(":")
    last, comma, first = whose[0].partition(", ")
    return ":".join(["%s %s" % (first, last) if comma and "," not in first else whose[0]] + whose[1:])


def _called(e: dict, whose: bool = False) -> str:
    if e.get("said"):
        of = (e["list_of"] or "").partition(": ")[2]
        return "%s of %s" % (e["said"], _plain_name(of)) if of else e["said"]
    if e["role"] in ("below_zero", "vendor_credit") and e["doc"]:
        return "%s %s" % (e["txn_type"].capitalize(), e["number"] or "of %s" % e["date"]) + (" (%s)" % _plain_name(e["party"]) if whose or not e["number"] else "")
    if e["kind"] == "bills_total":
        return "%s bills total" % e["what"].replace("_", " ").capitalize()
    if e["kind"] in ("txn_line", "line_rate", "quantity"):
        return e["row_name"]
    column = _COLUMN_NAMES.get(e["col_norm"], e["col_norm"].replace("_", " "))
    if column.startswith("invoiced amount "):
        column = "invoiced amount %d" % (int(column[16:]) + 1)
    if e["kind"] in _TYPE_NAMED_KINDS or e["is_txn_balance"] or e["kind"] == "detail_line" and e["number"]:
        column = column if column != "amount" and not column.startswith("line ") else "total" if any(a.endswith("(total)") for a in e["aliases"]) else ""
        name = " ".join(x for x in (e["txn_type"].capitalize(), e["number"] or "of %s" % e["date"] if e["number"] or e["date"] else "") if x) or e["party"]
        if e["party"] and e["party"] != name and (whose or not e["number"]):
            name += " of %s" % _plain_name(e["party"]) if e["number"] else ", %s" % _plain_name(e["party"])
    else:
        name = e["party"] or min(e["aliases"], key=len, default="figure")
    return "%s (%s)" % (name, column) if column else name


def _plain(e: dict) -> str:
    return _called(e).rpartition(" (")[0] or _called(e) if e["doc"] else _plain_name(":".join(p.title() for p in e["account_path"]) if ":" not in e["party"] and len(e["account_path"]) > 1 and e["party_kind"] == "customer" else e["party"]) or _called(e)


def _called_all(rows: list) -> str:
    whose = len({_top(e["party"]) for e in rows}) > 1
    names: dict = {}
    for name in dict.fromkeys(_called(e, whose) for e in rows):
        names.setdefault(name.rpartition(" (")[0] or name, []).append(name)
    return " or ".join(one if len(n) > 1 else n[0] for one, n in names.items())


_TYPE_NAMED_KINDS = frozenset({"txn", "deposit_header", "deposit_line"})


def _row_id(e: dict, qb_day: Optional[date]) -> tuple:
    if e.get("dep_row"):
        return ("deposit_row",) + e["dep_row"]
    if e["kind"] == "deposit_line" and e.get("parent_row"):
        return ("deposit_line_of",) + e["parent_row"] + (e["id_base"], e.get("parent_k", 0))
    if e["kind"] in _TYPE_NAMED_KINDS:
        return (e["id_base"], e["dup_ordinal"])
    if e["kind"] == "list_total":
        return (e["number"], frozenset(e["docs"]) or e["read_id"])
    return _canon_id(e, qb_day)


def _period_of(e: dict) -> str:
    return e["report_dates"] or e["period_label"]


def _match_source(e: dict, want_source: str) -> bool:
    wn = _norm(want_source)
    return _norm(e.get("tool")) == wn or _norm(e.get("report")) == wn


def _on_one_row(cands1: list, cands2: list, e1: dict, e2: dict):
    def copies(cands, e):
        return sorted((c for c in cands if all(c[k] == e[k] for k in ("temporal_key", "basis", "company"))), key=lambda c: c["at"], reverse=True)

    for a in copies(cands1, e1):
        for b in copies(cands2, e2):
            if a["read_id"] == b["read_id"] and a["cut_row_key"] == b["cut_row_key"] and a["temporal_key"] != b["temporal_key"]:
                return a, b
    return None


def taxed_at(rate: Decimal, s, found: dict) -> bool:
    lines = [found[i] for i in s.weights]
    return bool(lines) and not s.fees and {e.get("line_tax") for e in lines} == {rate} and len({e["line_of"] for e in lines}) == 1 and s.amount == sum(c * Fraction(found[i]["value"]) for i, c in s.weights.items())


def more_to_sell(after: dict, now: dict, found: dict, held: list) -> Optional[tuple]:
    rows = {(found[i]["read_id"], found[i]["cut_row_key"]) for w in (after, now) for i in w}
    row = {e["metric"]: e for e in held if rows == {(e["read_id"], e["cut_row_key"])}}
    if not {"sold", "amount", "cogs", "gross_margin"} <= row.keys():
        return None
    sold, sales, cost, margin = (Fraction(row[k]["value"]) for k in ("sold", "amount", "cogs", "gross_margin"))
    new, old = ({found[i]["metric"]: Fraction(c) for i, c in w.items()} for w in (after, now))
    if "gross_margin" in new:
        kept = new.pop("gross_margin")
        new.update(amount=new.get("amount", 0) + kept, cogs=new.get("cogs", 0) - kept)
    price = new.get("amount", 0)
    if new != {"amount": price, "cogs": -1} or old != {"gross_margin": 1} or not price < 1 or sold <= 0 or price * sales <= cost:
        return None
    return row["sold"]["party"], row["sold"]["value"], ceil(sold * (margin / (price * sales - cost) - 1))
