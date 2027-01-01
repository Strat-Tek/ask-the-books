from __future__ import annotations

import ast
import calendar
import logging
import re
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, localcontext
from fractions import Fraction
from itertools import combinations
from pathlib import Path
from typing import Optional

from . import display
from .calc_figures import SOURCES as SOURCES
from .calc_figures import FigureList
from .calc_match import (
    _DOCUMENTS, _SMALL_WORDS, _called, _called_all, _known_words, _known_words_of_header, _match_source, _names_read, _on_one_row, _period_of, _plain, _plain_name, _row_id, _somebody_else, _words, more_to_sell, taxed_at,
)
from .calc_parse import (
    CENT, _WHOLE_MONTH_WORDS, _drop_bracket, _fmt, _input_ref_num, _match_count, _match_dollar, _match_percent, _match_too_large, _money, _norm,
    _periods_overlap, _plain_person, _q, _shown_figure, _sum_decimals, month_count,
)
from .calc_parse import _parse_as_of as _parse_as_of
from .calc_parse import _parse_period_range as _parse_period_range
from .calc_rows import _ALL, _all_open, _balance_of, _billed_on, _comes_to, _dated, _eff_temporal_key, _his, _is_cost, _is_order, _is_payroll_bill, _is_payroll_line, _money_of, _no_shared_day, _only_our_costs, _open_credit, _overlap, _paid_on, _still_owed, _top, _written
from .calc_rows import pl_detail_row_amount as pl_detail_row_amount
from .qb_errors import QbError, sentence_for
from .tools import ToolOutput

log = logging.getLogger("qbd")
REPORT = "Worked out by Ask the Books"
LIST_TOOLS = {"look_up_customer", "list_lookup", "find_transactions", "get_transaction"}
LIST_L1 = "QuickBooks says this sign-in may not see every kind of transaction, so these lines may be incomplete."


def _load_report_l1() -> str:
    tree = ast.parse(Path(__file__).with_name("registry.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "WORDING_OVERRIDES" for t in node.targets):
            return ast.literal_eval(node.value)["L1"]
    return ""


REPORT_L1 = _load_report_l1()

CALC_SENTENCES = {
    "CALC_PROJECTION": "This is a projection, an estimate that Ask the Books worked out step by step from your QuickBooks figures and the assumptions you gave. It is not a number recorded in QuickBooks, and it is not a forecast of what will happen. Review it before you base a business decision on it.",
    "CALC_STEPS": "This was worked out step by step by Ask the Books' calculator from your QuickBooks figures. It is not a number recorded in QuickBooks, and it is not a forecast of what will happen. Review it before you base a business decision on it.",
    "PCT_LEAD": "This percent change was worked out by Ask the Books' calculator from the two QuickBooks figures shown. It is not a number recorded in QuickBooks.",
    "CALC_PROJECTION_PERSON": "This is a projection, an estimate that Ask the Books worked out step by step from the figures you gave and the assumptions you gave. It is not a number recorded in QuickBooks, and it is not a forecast of what will happen. Review it before you base a business decision on it.",
    "PCT_LEAD_PERSON": "This percent change was worked out by Ask the Books' calculator from the figures you gave. It is not a number recorded in QuickBooks.",
    "PCT_LEAD_MIXED": "This percent change was worked out by Ask the Books' calculator from a QuickBooks figure and a figure you gave. It is not a number recorded in QuickBooks.",
    "SHARE_LEAD": "This share was worked out by Ask the Books' calculator from the QuickBooks figures and the QuickBooks total shown. It is not a number recorded in QuickBooks.",
    "CALC_NOT_READ": "I did not work this out, because I could not match {figure} for {line} to a money figure I can use from QuickBooks in the last ten minutes. If it was read earlier than that, ask again and I will read it first.",
    "CALC_UNITS": "QuickBooks shows {sold} sold of {line} in that period. To make the same money, you would have to sell {more} more, in whole units, at that period's average price and average cost, after your change.",
    "CALC_NOT_READ_FILES": "I did not work this out, because these figures come from more than one company file. Ask the question again about one company, and I will read QuickBooks first.",
    "CALC_SOURCE": "I did not work this out, because this figure came from a read that the calculator does not accept. Ask the question again using figures from a QuickBooks report, list, transaction or bills read.",
    "CALC_DOUBLE_COUNT": "I did not work this out, because QuickBooks does not show whether {second}, {part}, is already part of {first}, {whole}. Each of them alone is right.",
    "CALC_RECEIPT_OWED": "I did not work this out, because {second}, {part}, was paid on the spot: it pays nothing on {first}, {whole}, which is still owed.",
    "CALC_RECEIPT_APART": "I did not work this out, because {second}, {part}, was a separate sale, paid on the spot: it is no payment on {first}, {whole}.",
    "CALC_SAME_MONEY": "I did not work this out, because {first}, {a}, and {second}, {b}, stand for the same money, so adding them would count it twice.",
    "CALC_PAID_ALREADY": "I did not work this out, because QuickBooks has already taken that {that} off: {amount} is {owes} after that {that}.",
    "CALC_ALREADY_IN": "I did not work this out, because {second}, {part}, is already counted in {first}, {whole}. This sum would count it twice.",
    "CALC_TIMES": "{second}, {part}, counts {n} times in this result.",
    "CALC_OPEN_USED": "{row} comes to {whole}, and {open} of it is still open. I used the {open}.",
    "CALC_OPEN_BESIDE": "{row} comes to {whole}, and {open} of it is still open. On the {open} that is still open, the result is {result}.",
    "CALC_OPEN_WITH_TAX": "{row} comes to {whole} with its sales tax, and all of it is still open. With the sales tax, the result is {result}.",
    "CALC_OPEN_NOW": "{row} comes to {whole}, and {open} of it is still open.",
    "CALC_PAID_IN_FULL": "{row} is paid in full.",
    "CALC_OPEN_UNREAD": "How much of {row} is still open was not read, so this goes by the whole amount.",
    "CALC_OPEN_NOT_READ": "I did not work this out yet, because how much of {row} is still open was not read. QuickBooks' list of what {vendor} is owed shows it.",
    "CALC_OPEN_TWO": "I did not work this out, because QuickBooks lists more than one bill with the vendor and the date of {row}, with {rows} still open, and nothing shows which one it is.",
    "CALC_PART_OF_ORDER": "I did not work this out, because {second}, {part}, belongs to the whole order, and {first}, {whole}, is only what is left of it.",
    "CALC_TAX_MIXED": "I did not work this out, because {net} {are} before sales tax and {gross} {include} it.",
    "CALC_LINE_TAX_UNPROVEN": "I did not work out the sales tax on that one line, because QuickBooks' figures do not show how much of this document's sales tax belongs to it. The document's subtotal, sales tax and total from QuickBooks still stand.",
    "CALC_TAX_BESIDE": "This is with sales tax. Before sales tax, the result is {result}.",
    "CALC_TAX_ADDED": "{row} counts here with its sales tax: {whole}.",
    "CALC_USED_ELSEWHERE": "I did not work this out, because QuickBooks shows {row} used on {used}.",
    "CALC_OTHER_CUSTOMER": "I did not work this out, because {second} is not a payment or a credit of the same customer as {first}.",
    "CALC_CREDIT_COUNTS": "{second}, {part}, comes off here. In QuickBooks it is not used on {kind} yet.",
    "CALC_UNUSED": "{row} comes to {whole}, and {open} of it is not used on an invoice yet. The {open} counts here.",
    "CALC_TAX_BEFORE": "This is before sales tax.",
    "CALC_TAX_TYPED": "The invoices are taken off with their sales tax. If the amount you gave is before sales tax, the result is {result}.",
    "CALC_LINE_OF_OPEN": "The {part} is a line of {first}, on which {whole} is still open. QuickBooks does not show whether that line is still open.",
    "CALC_WHAT_WENT_OUT": "The deposits, sales receipts and customer payments listed after {first} through {last} come to {came_in}. So {went_out} went out, if no other money came in, such as a loan or your own money moved in by transfer.",
    "CALC_PAYROLL_STANDIN": (
        "This uses {period} payroll ({amount}) for the whole month as a stand-in for upcoming payroll, "
        "which is not in QuickBooks yet. If you run payroll more than once a month, one payday is only part of it. "
        "This is not a forecast."
    ),
    "CALC_PAYROLL_STANDIN_PERIOD": (
        "This uses {period} payroll ({amount}) for that period as a stand-in for upcoming payroll, "
        "which is not in QuickBooks yet. If your pay period differs from that range, one payday is a different amount. "
        "This is not a forecast."
    ),
    "CALC_SAME_JOB_SHARE": "{second} is for the same job as {first}. QuickBooks does not show that it bills that estimate.",
    "CALC_CREDIT_ADDED": "I did not work this out, because {second}, {part}, is money off for the customer, so it is not added to {first}.",
    "CALC_OUR_COST": "This is your own cost before markup, not the price the customer pays. It covers only the lines that show a cost in QuickBooks.",
    "CALC_FOUND_AS": "The {figure} is {row} in QuickBooks.",
    "CALC_OTHER_NAME": "I did not work this out, because {figure} in QuickBooks is {row}, and not {line}.",
    "CALC_SHARE_OF": "I did not work this out, because QuickBooks does not show {part} as a part of {whole}.",
    "CALC_REST_OF_QUOTE": "I did not work this out, because QuickBooks shows this invoiced of {row}: {invoiced}. The sum does not take off exactly that.",
    "CALC_MIX_TEMPORAL": "I did not work this out, because an as-of balance and a figure for a period cannot be combined in one calculation.",
    "CALC_AS_OF_MISMATCH": "I did not work this out, because these as-of figures come from different QuickBooks report dates.",
    "CALC_PERIOD_OVERLAP": "I did not work this out, because those two QuickBooks periods overlap, so combining them would count part of the same time twice.",
    "CALC_PERIOD_SHARE": "I did not work this out, because a share or ratio needs figures from the same QuickBooks period.",
    "CALC_BASIS_CONFLICT": "I did not work this out, because one figure is on a Cash basis and another is on an Accrual basis.",
    "CALC_CREDIT_RULE": "I did not work this out, because an open vendor credit can only be added alongside a bill of the same vendor from the same read, and cannot exceed that vendor's bills in the calculation.",
    "CALC_DEPOSIT_LINE": "I did not work this out, because QuickBooks shows a line of a deposit with a minus sign, so taking it off would add it a second time.",
    "CALC_PRINTED_CHANGE": "I did not work this out, because QuickBooks already printed the change on that previous-year report, and a printed change cannot be recomputed or combined with the report's own dollar lines.",
    "PCT_OF_NEG_BASE": "The percent change is not worked out, because {figure} of {amount} is below zero. Ask with a dollar change instead.",
    "CALC_ONE_FIGURE": "I did not work this out, because a percent change compares one figure in two periods. Tell me which one figure to compare: a line of the profit and loss, one customer or one item, and I will work out this what-if.",
    "CALC_SAME_PERIOD": "I did not work this out, because both figures carry the same QuickBooks period. Ask the question again, and I will read QuickBooks for each period on its own.",
    "CALC_WHICH_PERIOD": "I did not work this out, because this figure appears in more than one period that Ask the Books read. Tell me which period you mean, and I will read QuickBooks for that period again.",
    "CALC_MONTHS": "I did not work out a monthly figure, because the QuickBooks period for this figure is not made up of whole months. Ask again with whole months, such as a month, a quarter or a year.",
    "SCN_PERSON_MONEY": "I could not read {figure} as an amount of money, so I did not work this out. Please give it as a plain amount, such as 50,000.00.",
    "SCN_PERSON_PERCENT": "I could not read {figure} as a percent, so I did not work this out. Please give it as a number, such as 10.",
    "SCN_PERSON_COUNT": "I could not read {figure} as a number above zero, so I did not work this out. Please give it as a plain number, such as 12 or 7.5.",
    "SCN_PERSON_LARGE": "I could not use {figure}, because it is larger than 999,999,999.99, the largest amount I work with. Nothing was calculated.",
    "SCN_PERSON_MISSING": "A figure was missing from the request I made, so I did not work this out. Nothing was calculated.",
    "SCN_PERSON_OTHER": "I could not read {figure}, so I did not work this out. Nothing was calculated.",
    "REPORT_L1": REPORT_L1,
    "LIST_L1": LIST_L1,
    "CALC_PARTIAL_READ": "This total covers only the {n} lines read, not the whole list.",
    "CALC_PARTIAL_LISTED": "This total covers only the {n} lines listed, not the whole list.",
    "CALC_BELOW_ZERO_LEFT_OUT": "Left out of this total and shown on its own line: {vendor}, {type} {number}, {amount}.",
    "CALC_BELOW_ZERO_MINUEND": "Nothing was worked out, because the figure to subtract from is below zero.",
    "CALC_BELOW_ZERO_ALL": "Nothing was worked out, because every figure given is below zero.",
    "CALC_COMPANY_UNCHECKED": "I did not work this out, because I first have to check which company file is open in QuickBooks.",
    "CALC_COMPANY_CHANGED": "I did not work this out, because {company} is the company open in QuickBooks now, and I first have to read these figures from it. Tell me if that is the company you mean.",
    "CALC_RATE": "I did not work this out, because {figure} for {line} is the price of one unit, and the amount of that line is in this sum too.",
    "CALC_RATE_PART": "I did not work this out, because the quantity and the amount of that line in QuickBooks do not show that {figure} for {line} is the whole price.",
    "CALC_LIST_TOTAL_ZERO": "I did not work this out, because the {line} is {amount}, and that calculation needs a figure above zero.",
    "CALC_LIST_TOTAL_LEAD": "This was worked out by Ask the Books' calculator from the figures shown. It is not a number recorded in QuickBooks.",
    "B6": "I did not work this out, because the request I made to the calculator was not in a form it can use.",
}


EACH_ORDER_NOTE = " If one of them is the total of all open sales orders, send the open balance of every order in its place."
ONE_MORE_NOTE = (
    "This sum holds one figure twice, as its notices say. If the person did not ask for one more of it, leave it out, call calculate again and show only that result. "
    "If the person asked for one more, give this result with that notice."
)
OPEN_NOTE = (
    "A part of a document in this sum is paid. The result counts all that it comes to, and a notice gives the result on what is still open. If the person's own number is a payment, or a fee or a part of what is still owed, "
    "the figure in that notice is the answer: lead with it. If it is a cost, a discount or anything else, the result is the answer."
)
TAX_OPEN_NOTE = (
    "Nothing is paid on that document yet, and it was sent by its amount before sales tax. If the person's own number is a payment, or a fee or a part of what is owed, the figure with the sales tax in that notice is the answer: "
    "lead with it. For a cost or a discount, lead with the result."
)
PAID_OR_QUOTED_NOTE = (
    "This sum takes an invoice off what the customer owes and off an amount of the person's own together, and the steps do not say which one it comes off. If he pays that invoice, send what is still open on it, not its total, and call again. "
    "If the person's amount is a quote and the invoice was billed on it, take the invoices off the quote in steps of their own first, then add what he owes."
)
MORE_TO_SELL_NOTE = (
    "To answer how many more to sell for the same money, send no number sold, no average price and no average cost. Send the item's sales, cost and gross margin, take the percent off the sales, take the cost off that, "
    "and end with change_percent from that margin to the gross margin QuickBooks shows. The answer then gives the count in whole units itself."
)
LINE_TAX_OFF_NOTE = (
    "Work out the sales tax of that line first, percent_of the line or the pieces and the percentage that stands at it, "
    "add it to them, take any percent of the person's own from that sum, then take it off; or take the line off the document's subtotal. "
    "Where no percentage stands at the line, say that its sales tax is not shown."
)
TAX_ALONE_NOTE = "Send each document by its total or each document by its subtotal, or add sales tax only to the subtotal of the same document, and call again."
OUR_COSTS_NOTE = (
    "Call this our own cost before the markup. When it is for a whole estimate, name each of its lines that shows no cost and say that it is not in this sum. "
    "Do not offer to add a price or a number of the person's: that sum is refused. With costs of two quotes, name both."
)
COST_BEFORE_MARKUP_NOTE = (
    "The cost before markup on an estimate is our own cost. The rate and the amount of that line are the customer's price: never use them for a cost. To total our costs, send only costs: each alone when its line shows the quantity 1 or no quantity, else multiplied by the quantity of its own line, as QuickBooks shows it. A price or a number of the person's cannot be in that sum: do not offer to add one. When it is refused, give the costs line by line, as the estimate shows them. With costs of two quotes, name both."
)
REFUSED_NOTES = {
    "B6": "The request itself had a mistake. Every arg names an input (i1) or an EARLIER step (s1); add, subtract and sum take money only; multiply and divide take money first, then a count; percent_of takes money, then a percent or a ratio, not a share_of. The sales tax on one line of a document: percent_of the line and the percentage that stands at it (from quickbooks, figure with the word percent), never a ratio of the document's sales tax; without a percentage, say that it is not shown. Mend it and call again.",
    "CALC_LINE_TAX_UNPROVEN": "Give the line's amount before sales tax and the whole document's subtotal, sales tax, and total from QuickBooks, and say that QuickBooks does not show the sales tax for that single line on its own.",
    "CALC_MONTHS": (
        "For an average over a period that is still running, such as this year, do not ask the person which months. "
        "Read again by dates, from the first day of its first month to the last day of the last month that is over: "
        "the invoices for what a customer was billed; `kind=invoice`, `item=*` for sales to one customer, whose documents you add up in that call; "
        "`expenses_by` for one vendor; else the same report. "
        "Divide that total by its months (`quickbooks_months`, never a typed number) and call again, with the `period_label` of that read. "
        "In the first sentence give that average with its months (empty months included), naming first month, last month, and month count; never give a second average. "
        "When a complete dated read shows empty months in that finished span, add one plain sentence saying which finished months held activity and which had none, without guessing, reading again, or mixing in the running month. "
        "Then say that this month is not over, with what it holds so far if a read shows it. "
        "If the first month is not over yet, give the total only."
    ),
    "CALC_WHICH_PERIOD": "Do not ask the person. Send the figure again with `period_label`, copied from `period_labels_read`: the period of the question, or for one that is still running the read of its whole months that are over.",
    "CALC_NOT_READ": "No read of the last ten minutes shows this amount. Read the document, list or report that shows it, and send the figure exactly as it stands there, with its sign.",
    "CALC_OTHER_NAME": "Take the figure of the customer, vendor or document the person asked about, and call again.",
    "CALC_SAME_MONEY": "Leave one of the two out and call again. If the person asks for one more of it, such as the same job again before he pays, send the invoice's total once and multiply it by 2; never add the balance and the invoice.",
    "CALC_ALREADY_IN": "The larger figure holds the smaller one. Leave the smaller one out and call again, or give the two side by side.",
    "CALC_DOUBLE_COUNT": "Give each of the two on its own, or read a report that shows both on lines of its own." + EACH_ORDER_NOTE,
    "CALC_RECEIPT_OWED": "What is still owed stays as QuickBooks gives it: a sales receipt never comes off it. To compare what was charged, in two periods or on two documents, send each document's amount before sales tax, named by type, number and the word (subtotal), from find_transactions with kind=invoice, item=*, and call the answer before sales tax.",
    "CALC_RECEIPT_APART": "Do not call the difference an overpayment: sales receipts were never on an invoice. Whether the customer is paid up or overpaid, the balance, the open credits and the unused amount of each payment say: give those, and the sales receipts beside them.",
    "CALC_PAID_ALREADY": "Give the amount in that sentence as the answer. For what was owed before it, add it instead.",
    "CALC_USED_ELSEWHERE": "Say which invoice QuickBooks used that payment on. Only a payment that is not used yet can come off another invoice.",
    "CALC_OTHER_CUSTOMER": "Take the payment or the credit of the same customer as the invoice or the balance, and call again.",
    "CALC_DEPOSIT_LINE": "To take a payment out of its deposit, use add: its line carries the minus sign already.",
    "CALC_RATE": "For more pieces, multiply the price by their number first, then add that step.",
    "CALC_OPEN_NOT_READ": "For a bill, read report_detail with kind ap_aging_detail for that vendor (bills_to_pay shows only bills due soon), then send the same sum again. For an invoice, read the invoice.",
    "CALC_OPEN_TWO": "Ask the person which bill is meant, by what is still open on it, and send that open balance.",
    "CALC_PART_OF_ORDER": "For what is left of an order before sales tax, read get_transaction for that order and give its worked_out_totals as returned; they do not go into calculate. For an order on which nothing is invoiced, it is the subtotal. If no worked_out_totals come back, say only that the open balance includes any sales tax.",
    "CALC_TAX_MIXED": "Read those documents, send every one by its total or every one by its subtotal, and call again.",
    "CALC_REST_OF_QUOTE": "Read the estimate again if a figure changed, then subtract every invoiced amount it shows, in one call.",
    "CALC_ONE_FIGURE": "A percent change takes one line of one report in two periods. To compare two different figures, use subtract, or share_of when the one is a part of the other.",
    "CALC_SHARE_OF": "A share takes a part and the total that holds it." + EACH_ORDER_NOTE,
    "CALC_RATE_PART": "Use the amount of that line instead: divide it by its quantity, then multiply.",
    "CALC_MIX_TEMPORAL": "Give each figure on its own, or read both for the same day or the same period, then call again.",
    "CALC_AS_OF_MISMATCH": "Read both reports for the same date, then call again.",
    "CALC_PERIOD_OVERLAP": "Read periods that share no day, or one period that covers both, then call again.",
    "CALC_PERIOD_SHARE": "Read both figures for the same period, then call again.",
    "CALC_BASIS_CONFLICT": "Read both reports on the same basis, then call again.",
    "CALC_CREDIT_ADDED": "Take the credit off instead, or send it with its minus sign, and call again.",
    "CALC_CREDIT_RULE": "Add the credit to that vendor's bills of the same read first, in one step; then use that step.",
    "CALC_PRINTED_CHANGE": "Give the change QuickBooks printed.",
}


def say(key: str, **fill) -> str:
    text = CALC_SENTENCES.get(key)
    if text is None:
        return sentence_for(key, **fill)
    for k, v in fill.items():
        text = text.replace("{" + k + "}", str(v))
    return text


DESCRIPTION = (
    "Works out one what-if, total, percent change or share, in exact decimals, from recent QuickBooks figures (10m: reports/lists/lookups/transactions/bills/comparisons) "
    "and user numbers; mark QB vs user; one call. It reads only which company file is open (and QuickBooks' date when needed) and never changes QuickBooks. "
    "Never use calculate to work out a figure or report that QuickBooks or Ask the Books refused to show. "
    "Percent change checks 1 figure (ask if 2); list each match and count if ambiguous. "
    "Ask missing what-if inputs, period, or COGS move before reading; state assumptions. "
    "Percent rise on sales pairs percent_of + add; typed percent reads no report (raw digits, tool label verbatim). "
    "For a hire (people only), set is_hire (monthly-cost for profit, sales-needed for sales; no own tax/benefits). "
    'One item\'s share of total sales is QuickBooks\' own "% of Sales" column on the Sales by Item Summary and is not worked out here.'
)

_REF = {"type": "string", "pattern": r"^[is][1-9][0-9]*$"}
SCHEMA = {
    "type": "object",
    "properties": {
        "purpose": {"type": "string", "enum": ["what_if", "percent_change", "share", "total", "left_after_paying"]},
        "is_hire": {"type": "boolean", "default": False, "description": "True when the person's monthly figure is a wage, a salary or a hire."},
        "inputs": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["from"],
                "properties": {
                    "from": {"type": "string", "enum": ["quickbooks", "person", "quickbooks_months"]},
                    "figure": {"type": "string", "maxLength": 32, "description": "A QuickBooks figure exactly as the tool gave it, or the person's own number."},
                    "line": {"type": "string", "description": "For a QuickBooks figure: the line's name exactly as the tool's result wrote it."},
                    "unit": {"type": "string", "enum": ["money", "percent", "count"], "description": "For the person's figure."},
                    "months_of": {
                        "type": "string",
                        "pattern": r"^i[1-9][0-9]*$",
                        "description": (
                            "For quickbooks_months: the QuickBooks input whose finished months are counted. "
                            "Count every finished month in the period asked, empty months included; exclude any running month and state it separately. "
                            "Always name the first month, last month, and month count. "
                            "When a complete read with dates shows empty months in the finished period, state in one plain sentence which finished months held activity "
                            "and which had none (never guess or read again, never mix in the running month, and never give a second average). "
                            "Use it for every average a month; never type the number of months."
                        ),
                    },
                    "label": {"type": "string", "description": "For the person's figure: what it is, in the person's words."},
                    "source": {"type": "string", "description": "Optional tool name or report title of the QuickBooks read this figure came from, used when more than one read holds a matching figure and line."},
                    "period_label": {
                        "type": "string",
                        "description": (
                            "For a QuickBooks figure whose amount and line more than one read in this conversation shows, for different periods: the "
                            "period_label of the read it came from, copied exactly as that tool's result gave it. Without it, a month count of that figure "
                            "is refused and its line names no single period."
                        ),
                    },
                },
            },
        },
        "steps": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["op", "args"],
                "properties": {
                    "op": {"type": "string", "enum": ["add", "subtract", "sum", "multiply", "divide", "percent_of", "ratio", "change_percent", "share_of"]},
                    "args": {"type": "array", "minItems": 1, "items": _REF},
                    "label": {"type": "string"},
                    "result": {"type": "boolean", "default": False},
                },
            },
        },
    },
    "required": ["purpose", "inputs", "steps"],
    "additionalProperties": False,
}


_RATE = re.compile(r"(\d+(?:\.\d+)?) ?(?:%|percent)")
_BEFORE_TAX_LABEL_RE = re.compile(r"(?:^|,\s*|\s*\(\s*|\s+-\s+|\s+)(?:before sales tax|excluding sales tax|pre-?tax)(?:\s*\))?", re.IGNORECASE)


def _strip_before_tax_label(label: str) -> str:
    cleaned = re.sub(r"\s{2,}", " ", _BEFORE_TAX_LABEL_RE.sub("", label)).strip(" ,;:-")
    return cleaned or "with sales tax"


def total_of(amounts) -> Optional[str]:
    if amounts is None:
        return None
    vals = [_money(a) for a in amounts]
    if not vals or any(v is None or v < 0 for v in vals):
        return None
    return _fmt(_sum_decimals(vals))


_ORDERED_LISTS = {
    "bills": "That is what was billed, paid or not, before any vendor credits.",
}


def list_totals(s, whose: str = "") -> list:
    if not isinstance(s, dict) or not s.get("rows"):
        return []
    if any(s.get(k) for k in ("partial", "read_cut", "limited", "ambiguous", "scope_guard", "total_row", "rows_more_in_chat", "pending_left_out", "invoice_count")):
        return []
    rows, report, status = s["rows"], _norm(s.get("report")), _norm(s.get("status"))

    def total(what: str, amount: str, one: str, more: str) -> dict:
        return {"what": what, "amount": amount, "text": (more if len(rows) > 1 else one) % display.dollar(amount)}

    if report == "deposits":
        vals = [_money(r.get("amount")) for r in rows]
        if None in vals:
            return []
        t = total("deposits", _fmt(_sum_decimals(vals)), "The amount QuickBooks lists as deposited is %s.", "The amounts QuickBooks lists as deposited total %s.")
        parts: dict = {}
        for r, v in zip(rows, vals):
            parts.setdefault(r.get("account") or "", []).append(v)
        if len(parts) > 1:
            said = ["%s %s" % (display.dollar(_fmt(_sum_decimals(v))), "to " + a if a else "with no account named") for a, v in parts.items()]
            t["text"] = "%s: %s and %s." % (t["text"][:-1], ", ".join(said[:-1]), said[-1])
        return [t]
    if report in _ORDERED_LISTS:
        if status != "all" or any("pending" in _norm(r.get("status")) for r in rows):
            return []
        whole = total_of([r.get("amount") for r in rows])
        if whole is None:
            return []
        label = str(s.get("period_label") or "").strip()
        listed = " ".join(x for x in ("for " + whose if whose else "", "(%s)" % label if label else "") if x)
        text = ("The %s listed %s total %s. %s" if len(rows) > 1 else "The %s listed %s is %s. %s") % (report if len(rows) > 1 else report[:-1], listed, display.dollar(whole), _ORDERED_LISTS[report])
        return [{"what": report.replace(" ", "_"), "amount": whole, "text": text.replace("listed  ", "listed ")}]
    if report != "invoices" or any(_norm(r.get("type")) != "invoice" or "pending" in _norm(r.get("status")) for r in rows):
        return []
    if status in ("open", "unpaid"):
        owed, whole = total_of([r.get("balance") for r in rows]), _money(s.get("customer_total"))
        if owed is None:
            return []
        t = total("open_balances", owed, "The open balance of the invoice listed is %s.", "The open balances of the invoices listed total %s.")
        if whole != _money(owed) or s.get("other_open_items") or s.get("other_open_items_checked") is not True:
            t["text"] += " That covers only the %s listed, not everything on the account." % ("invoices" if len(rows) > 1 else "invoice")
        if whole is not None:
            t["text"] = "QuickBooks' own balance for %s is %s. %s" % (s.get("customer_total_for") or "the whole account", display.dollar(_fmt(whole + 0)), t["text"])
        return [t]
    before, tax, whole = (total_of([r.get(k) for r in rows]) for k in ("subtotal", "sales_tax_total", "total"))
    if before is None:
        return []
    if tax is None or whole is None:
        return [total("before_tax", before, "The subtotal of the invoice listed is %s.", "The subtotals of the invoices listed add up to %s.")]
    said = "The total of the invoice%s listed is %%s: subtotal %s and sales tax %s." % ("s" if len(rows) > 1 else "", display.dollar(before), display.dollar(tax))
    return [{"what": "before_tax", "amount": before}, {"what": "sales_tax", "amount": tax}, total("with_tax", whole, said, said)]


class _Refuse(Exception):
    def __init__(self, key, data=None, extra_lines=(), **fill):
        super().__init__(key)
        self.key, self.fill = key, fill
        self.extra_lines = tuple(extra_lines)
        self.data = dict(data or {})


def _below_zero_left_out_notices(idxs: list[int], found: dict) -> list[str]:
    notices: list[str] = []
    for idx in idxs:
        hit = found[idx]
        vend = hit.get("party") or "Unknown"
        btype = hit.get("txn_type") or "Transaction"
        num = hit.get("number") or ""
        bdate = hit.get("date") or ""
        num_slot = num if num else ("of %s" % bdate if bdate else "")
        msg = say("CALC_BELOW_ZERO_LEFT_OUT", vendor=vend, type=btype, number=num_slot, amount=display.dollar(_fmt(hit["value"])))
        if not num_slot:
            msg = msg.replace("%s ," % btype, "%s," % btype)
        if msg not in notices:
            notices.append(msg)
    return notices


@dataclass(frozen=True)
class _Ratio:
    num: Decimal
    den: Decimal

    @property
    def percent(self) -> str:
        with localcontext() as c:
            c.prec = 60
            return format((self.num * 100 / self.den).quantize(CENT, rounding=ROUND_HALF_UP), "f")


@dataclass
class _Val:
    kind: str
    value: object
    name: str = ""
    period: str = ""
    person: bool = False


def _kind_of(op, kinds):
    n = len(kinds)
    if op in ("add", "subtract", "sum"):
        return kinds[0] if (n == 2 or op == "sum" and n > 2) and kinds[0] in ("money", "count") and len(set(kinds)) == 1 else None
    if op == "multiply":
        return "money" if kinds == ["money", "count"] else None
    if op == "percent_of":
        return "money" if n == 2 and kinds[0] == "money" and kinds[1] in ("percent", "ratio") else None
    if op == "divide":
        return "money" if n == 2 and kinds[0] == "money" and kinds[1] in ("count", "ratio") else None
    if op == "ratio":
        return "ratio" if kinds == ["money", "money"] else None
    if op in ("change_percent", "share_of"):
        return "pct" if kinds == ["money", "money"] else None
    return None


_AMOUNT = re.compile(r"[\d,]*\d\.\d\d\b")


def _placed(e: dict, inp: dict) -> bool:
    return not (isinstance(inp.get("source"), str) and inp["source"].strip()) or _match_source(e, inp["source"])


def _find(figures: FigureList, held: list, inputs: list, steps: list, qb_day) -> tuple:
    others = _names_read(held)
    used = [(st.get("op"), k, a) for st in steps for k, a in enumerate(st["args"])]
    fits: dict = {}
    missing: list = []
    for n, inp in enumerate(inputs, 1):
        if inp["from"] != "quickbooks":
            continue
        value, line = _money(inp.get("figure")), _norm(inp.get("line"))
        fill = {"figure": inp.get("figure") or "the figure", "line": str(inp.get("line") or "").strip().replace("_", " ") or "the line"}
        rows = [e for e in held if e["value"] == value]
        if not rows:
            missing.append(_Refuse("CALC_SOURCE" if value is not None and figures.held(figures.other, value) else "CALC_NOT_READ", **fill))
            continue
        want = _words(_AMOUNT.sub(" ", line)) - _SMALL_WORDS
        own = [e for e in rows if line in e["aliases"] or not _somebody_else(str(inp.get("line") or ""), want, e, others)]
        if not own:
            other_fill = {**fill, "figure": display.dollar(display.money_value(fill["figure"]))} if rows[-1]["kind"] != "quantity" else fill
            missing.append(_Refuse("CALC_OTHER_NAME", **other_fill, row=_called(rows[-1], True)))
            continue
        uses = {(op, k) for op, k, a in used if a == "i%d" % n}
        times = {op for op, _k in uses} == {"multiply"}
        many = bool(uses) and uses <= {("multiply", 1), ("divide", 1)}
        label = inp.get("period_label")

        a_document = bool(want & _DOCUMENTS) or any(w.isdigit() for w in want)

        has_doc_cand = any(x["doc"] for x in own)

        def fit(e: dict) -> tuple:
            is_line = bool(e["line_of"])
            names_line = is_line and bool(want & (_known_words(e) - _known_words_of_header(e)))
            header_pref = not is_line or names_line
            rate_fit = (e["kind"] == "line_rate") == times if (not times or names_line or not has_doc_cand) else False
            return (line in e["aliases"] and _placed(e, inp), bool(label) and label in (e["period_label"], e["report_dates"]), 99 if line in e["aliases"] else len(want & _known_words(e)), _placed(e, inp),
                    (e["kind"] == "quantity") == many, rate_fit, a_document or not (e["doc"] or is_line), header_pref)

        best = max(fit(e) for e in own)
        fits[n] = ([e for e in own if fit(e) == best], sorted((e for e in own if fit(e)[0] and fit(e)[4:] == best[4:]), key=fit, reverse=True))
    if missing:
        raise missing[0]
    reads, bases, whose = ([x for first, _o in fits.values() for x in {key(e) for e in first} if x] for key in (lambda e: e["read_id"], lambda e: e["basis"], lambda e: _top(e["party"])))
    basis = max(sorted(set(bases)), key=bases.count, default="")

    def order(e: dict, n: int) -> tuple:
        return e["basis"] in ("", basis), whose.count(_top(e["party"])), not e["is_txn_balance"] or "balance" in _words(inputs[n - 1].get("line")), reads.count(e["read_id"]), e["at"], e["col_norm"] == "amount"

    rows = {n: sorted(first, key=lambda e: order(e, n), reverse=True) + [e for e in more if not any(e is x for x in first)] for n, (first, more) in fits.items()}
    added = sorted({n for n in rows if any(a == "i%d" % n for _op, _k, a in used)}, key=lambda n: len({_row_id(e, qb_day) for e in rows[n]}))
    found = {n: r[0] for n, r in rows.items()}
    own_rows = _one_row_each(added, rows, qb_day)
    if own_rows is None:
        own_rows, taken = {}, set()
        for n in added:
            own_rows[n] = next((e for e in rows[n] if _row_id(e, qb_day) not in taken), rows[n][0])
            taken.add(_row_id(own_rows[n], qb_day))
    found.update(own_rows)
    for n, e in found.items():
        part = [x for x in rows[n] if e["kind"] == x["kind"] == "line_rate" and not x["whole_price"]]
        if part and not _only_our_costs(inputs, steps, rows, found):
            cost = any(x["col_norm"].startswith("cost_") for x in part)
            raise _Refuse("CALC_RATE_PART", data={"notes_for_claude": [COST_BEFORE_MARKUP_NOTE]} if cost else None, figure=display.dollar(display.money_value(inputs[n - 1]["figure"])), line=_called(e))
    return dict(sorted(found.items())), {n: fits[n][0] for n in fits}


def _one_row_each(ordered: list, candidates: dict, qb_day) -> Optional[dict]:
    rows: dict = {}
    for idx in ordered:
        rows[idx] = {}
        for cand in candidates[idx]:
            rows[idx].setdefault(_row_id(cand, qb_day), cand)
    owner: dict = {}
    has: dict = {}

    def seat(start: int, taken: set) -> bool:
        via, queue = {}, [start]
        for idx in queue:
            for rid in rows[idx]:
                if rid in taken or rid in via:
                    continue
                via[rid] = idx
                if rid in owner:
                    queue.append(owner[rid])
                    continue
                while True:
                    who = via[rid]
                    left = has.get(who)
                    owner[rid], has[who] = who, rid
                    if who == start:
                        return True
                    rid = left
        return False

    if not all(seat(idx, set()) for idx in ordered):
        return None
    settled: set = set()
    for idx in ordered:
        for rid in rows[idx]:
            mine = has[idx]
            if rid == mine:
                break
            if rid in settled:
                continue
            other = owner.get(rid)
            del owner[mine]
            owner[rid], has[idx] = idx, rid
            if other is None or seat(other, settled | {rid}):
                break
            owner[rid], owner[mine], has[idx] = other, idx, mine
        settled.add(has[idx])
    return {idx: rows[idx][has[idx]] for idx in ordered}


def _one_line(e1: dict, e2: dict, qb_day) -> bool:
    if "list_total" in (e1["kind"], e2["kind"]):
        words = [_norm(e["period_label"]) for e in (e1, e2)]
        return bool(e1.get("list_of")) and all(e1[k] == e2.get(k) for k in ("kind", "number", "list_of", "list_status")) and e1["list_status"] == "all" and _no_shared_day(_dated(e1, qb_day), _dated(e2, qb_day)) and not any(w.startswith("the start to ") or w.endswith(" to the end") for w in words)
    one_path = e1["account_path"] and e1["account_path"] == e2["account_path"] and (e1["account_role"] == "bank_total") == (e2["account_role"] == "bank_total") and (e1["total"] == e2["total"] or e1["account_path"][-1] == "net income")
    if _all_the_bank(e1) and _all_the_bank(e2) or (one_path or e1["is_grand_total"] and e2["is_grand_total"] and _norm(e1["report"]).endswith(" aging summary")) and e1["temporal_kind"] == e2["temporal_kind"] == "as_of" and _norm(e1["report"]) == _norm(e2["report"]):
        return True
    if "bank_total" in (e1["account_role"], e2["account_role"]) and (e1["account_role"], bool(e1["account_path"])) != (e2["account_role"], bool(e2["account_path"])):
        return False
    shared = (e1["aliases"] & e2["aliases"]) - e1["cols"] - e2["cols"]
    if not (e1["total"] and e2["total"]):
        shared.discard("total")
    return e1["tool"] == e2["tool"] and _norm(e1["report"]) == _norm(e2["report"]) and bool(shared) and (e1["read_id"] != e2["read_id"] or e1["cut_row_key"] == e2["cut_row_key"])


def _belong(part: dict, whole: dict, found: dict, qb_day) -> bool:
    p, w = [found[i] for i in part], [found[i] for i in whole]
    if any(_balance_of(b) in ("invoice", "bank") and not b["past"] for b in w):
        p = [a for a in p if not (a["is_txn_balance"] and a["doc"] and a["doc"][0] == "sales order")]
    rows, base = ({(e["read_id"], e["cut_row_key"]) for e in x} for x in (p, w))
    if not p or not w or rows <= base or base <= rows:
        return True

    def inside(a: dict, b: dict) -> bool:
        how, big, _small, _sign, proven = _overlap(b, a, qb_day)
        if proven:
            return bool(how) and big is b and (how != "line" or a["value"] <= b["value"])
        if how == "part" and big is b:
            return True
        return (how != "unknown" or a["read_id"] == b["read_id"]) and b["total"] and not any(e["doc"] or e["line_of"] or e["kind"] == "list_total" for e in (a, b))
    return all(any(inside(a, b) for b in w) for a in p)


def _all_the_bank(e: dict) -> bool:
    path = [p.removeprefix("total ") for p in e["account_path"]]
    return e["temporal_kind"] == "as_of" and isinstance(e["temporal_key"][-1], date) and e["total"] and _norm(e["report"]) in ("balance sheet", "bills to pay") and path[-1:] == ["checking/savings"] and (e["account_role"] == "bank_total" or e["tool"] == "compare_periods") and "checking/savings" not in path[:-2]


def _what_went_out(s: _Sum, rows: dict, held: list, qb_day) -> str:
    cash = sorted((i for i in s.weights if _all_the_bank(rows[i])), key=lambda i: rows[i]["temporal_key"][-1])
    came_in = [rows[i] for i in s.weights if i not in cash]
    if s.typed or len(cash) != 2 or not came_in or any(rows[i]["limited"] for i in s.weights) or any(w != (-1 if i == cash[1] else 1) for i, w in s.weights.items()):
        return ""
    old, new = (rows[i] for i in cash)
    first, last = old["temporal_key"][-1], new["temporal_key"][-1]
    for t in held:
        if t["kind"] != "list_total" or t["number"] != "deposits" or t["list_of"] != "everyone" or t["list_status"] != "all":
            continue
        period, docs = _dated(t, qb_day), {k: d for k, d in t["docs"].items() if d["kind"] == "deposit_header"}
        whole_time = period[0] == "period" and period[1] <= first + timedelta(days=1) and period[2] >= last and all(first.isoformat() < d["date"] <= last.isoformat() for d in docs.values())
        the_same = [set(e["docs"]) for e in came_in] == [set(t["docs"])] if came_in[0]["kind"] == "list_total" else len(came_in) == len(docs) and {e["doc"] for e in came_in} == set(docs)
        went_out = old["value"] + t["value"] - new["value"]
        if whole_time and the_same and went_out >= 0:
            on = ["%s %d, %d" % (calendar.month_name[d.month], d.day, d.year) for d in (first, last)]
            return say("CALC_WHAT_WENT_OUT", first=on[0], last=on[1], came_in=display.dollar(_fmt(t["value"])), went_out=display.dollar(_fmt(went_out)))
    return ""


def _payroll_cover(s: _Sum, rows: dict, qb_day, purpose=None) -> str:
    if s.times or s.fees or any(abs(w) != 1 for w in s.weights.values()):
        return ""
    plus = [rows[i] for i, w in s.weights.items() if w > 0]
    minus = [rows[i] for i, w in s.weights.items() if w < 0]
    qb_bank = bool(plus) and all(e["temporal_kind"] == "as_of" and not e["past"] and _balance_of(e) == "bank" for e in plus)
    person_cash = purpose == "left_after_paying" and not plus and s.typed and bool(minus) and set(s.weights) <= s.off_typed and not s.either
    if not (qb_bank or person_cash):
        return ""
    payroll = [e for e in minus if _is_payroll_line(e)]
    bills = [e for e in minus if _is_payroll_bill(e)]
    if not payroll or len(payroll) + len(bills) != len(minus):
        return ""
    if len({_eff_temporal_key(e, qb_day) for e in payroll}) != 1:
        return ""
    span = _dated(payroll[0], qb_day)
    is_whole_month = (
        isinstance(span, tuple) and len(span) >= 3 and span[0] == "period"
        and isinstance(span[1], date) and isinstance(span[2], date)
        and span[1].year == span[2].year and span[1].month == span[2].month
        and span[1].day == 1 and span[2].day == calendar.monthrange(span[2].year, span[2].month)[1]
    )
    period = payroll[0]["period_label"] or payroll[0]["report_dates"] or "that period"
    _q_words = {"1": "first-quarter", "2": "second-quarter", "3": "third-quarter", "4": "fourth-quarter"}
    period = re.sub(r"\bQ([1-4])\s+(\d{4})\b", lambda m: "%s %s" % (_q_words[m.group(1)], m.group(2)), period)
    amount = display.dollar(_fmt(sum((e["value"] for e in payroll), Decimal(0))))
    return say("CALC_PAYROLL_STANDIN" if is_whole_month else "CALC_PAYROLL_STANDIN_PERIOD", period=period, amount=amount)


def _dates_and_basis(op: str, rows: list, qb_day) -> None:
    if len({e["basis"] for e in rows if e["basis"]}) > 1:
        raise _Refuse("CALC_BASIS_CONFLICT")
    for a, b in combinations(rows, 2):
        keys = [_eff_temporal_key(e, qb_day) for e in (a, b)]
        kinds = {a["temporal_kind"], b["temporal_kind"]}
        if len(kinds) == 1 and keys[0] == keys[1] or op == "change_percent" and (kinds == {"period"} or _written(a) and _written(b)) or _overlap(a, b, qb_day)[4] and (op != "ratio" or _overlap(a, b, qb_day)[0]):
            continue
        how, whole, part, *_rest = _overlap(a, b, qb_day)
        if how == "unknown":
            raise _Refuse("CALC_DOUBLE_COUNT", whole=display.dollar(_fmt(whole["value"])), part=display.dollar(_fmt(part["value"])), first=_called(whole), second=_called(part))
        if len(kinds) > 1:
            raise _Refuse("CALC_MIX_TEMPORAL")
        if kinds == {"as_of"}:
            if not (op in ("subtract", "change_percent") and len(rows) == 2 and _one_line(a, b, qb_day)):
                raise _Refuse("CALC_AS_OF_MISMATCH")
        elif op in ("share_of", "ratio"):
            raise _Refuse("CALC_PERIOD_SHARE")
        elif not (a["read_id"] == b["read_id"] and not a["same_read_group"] and bool(a["col_norm"]) != bool(b["col_norm"])) and _periods_overlap(*keys, qb_day):
            raise _Refuse("CALC_PERIOD_OVERLAP")


def _part_of_an_order(rows: list) -> None:
    for a, b in ((a, b) for a in rows for b in rows):
        if a["doc"] and a["doc"] == b["doc"] and a["doc"][0] == "sales order" and a["is_txn_balance"] and not _comes_to(a) and _money_of(b) != _ALL:
            raise _Refuse("CALC_PART_OF_ORDER", first=_called(a), whole=display.dollar(_fmt(a["value"])), second=_called(b), part=display.dollar(_fmt(b["value"])))


def _off_what_he_owes(weights: dict, rows: dict) -> dict:
    owed = [rows[i] for i, c in weights.items() if c > 0 and _balance_of(rows[i]) == "invoice"]
    off = [i for i, c in weights.items() if c < 0 and rows[i].get("unpaid_line") and any(t["is_grand_total"] or _his(t, rows[i]) for t in owed)]
    return {**rows, **{i: {**rows[i], "temporal_kind": "as_of", "temporal_key": ("as_of_unresolved",), "is_live_lookup": True} for i in off}} if off else rows


def _without_what_comes_off(weights: dict, found: dict, qb_day) -> list:
    def off(i: int, j: int) -> bool:
        how, whole, _part, _sign, proven = _overlap(found[i], found[j], qb_day)
        return weights[i] * weights[j] < 0 and proven and how in ("part", "quote", "job") and whole is found[j]
    return [found[i] for i in sorted(weights) if not any(off(i, j) for j in weights if j != i)]


def _printed_change(op: str, rows: list) -> None:
    groups = [e["same_read_group"] for e in rows if e["role"] == "printed_change" and e["same_read_group"]]
    mixed = op in ("add", "subtract", "sum") and any(e["role"] != "printed_change" and e["same_read_group"] in groups for e in rows)
    again = op in ("subtract", "change_percent") and len(rows) == 2 and rows[0]["same_read_group"] and all(rows[0][k] == rows[1][k] for k in ("same_read_group", "label_norm")) and rows[0]["id_base"] != rows[1]["id_base"]
    if mixed or again:
        raise _Refuse("CALC_PRINTED_CHANGE")


def _rest_of_a_quote(held: list, weights: dict, found: dict) -> None:
    for i, c in weights.items():
        quote = found[i]
        off = [(found[j]["value"], w) for j, w in weights.items() if found[j]["doc"] == quote["doc"] and found[j]["col_norm"].startswith("invoiced_amount") and found[j]["value"]] if _is_order(quote) else []
        if not off:
            continue
        now = max((e for e in held if e["doc"] == quote["doc"] and e["col_norm"] == "amount"), key=lambda e: e["at"])
        if sorted(off) != sorted((v, -c) for v in now["invoiced"]) or now["value"] != quote["value"]:
            raise _Refuse("CALC_REST_OF_QUOTE", row=_called(now), amount=display.dollar(_fmt(now["value"])), invoiced=_and([display.dollar(_fmt(v)) for v in now["invoiced"]]) or "nothing")


def _and(names: list) -> str:
    return " and ".join(x for x in (", ".join(names[:-1]), names[-1]) if x) if names else ""


def _owed(balance: dict) -> str:
    everybody, bills = balance["total"] and not balance["party_total"], _balance_of(balance) == "bill"
    return ("what you owe %s" if bills else "what %s") % (("all vendors" if bills else "all customers owe") if everybody else _plain(balance) if bills else "%s owes" % _plain(balance))


def _receipt_off_what_is_owed(weights: dict, found: dict) -> None:
    def docs(figures) -> list:
        return [d for e in figures for d in (e["docs"].values() if e["kind"] == "list_total" else [e])]
    for j, c in weights.items():
        sold = found[j]
        if (sold["doc"] or sold["line_of"] or ("",))[0] != "sales receipt":
            continue
        across, his = [found[i] for i, w in weights.items() if w * c < 0], {_top(sold["party"])}
        beside = [found[i] for i, w in weights.items() if w * c > 0]
        billed = [e for e in beside if "invoice" in _kinds_in(e)]
        charged = {d["doc"]: d for d in docs(billed)} if all(not e["is_txn_balance"] or e["value"] == e["whole"] for e in billed) else {}
        paid = any((e["doc"] or ("",))[0] == "payment" for e in beside) and {_top(d["party"]) for d in docs(found[k] for k in weights)} == his and not any(e["doc"] == sold["doc"] for e in across)
        for owed in across:
            unpaid = "invoice" in _kinds_in(owed) and _all_open(owed) and all(_still_owed(e) or _all_open(e) for e in across)
            if _still_owed(owed):
                if {d["doc"] for d in docs([owed])} <= charged.keys() if _kinds_in(owed) else sum(d["open"] or 0 for d in charged.values()) == owed["value"]:
                    continue
            if _still_owed(owed) or unpaid and not billed and {_top(d["party"]) for d in docs(across)} == his:
                raise _Refuse("CALC_RECEIPT_OWED", whole=display.dollar(_fmt(owed["value"])), part=display.dollar(_fmt(sold["value"])), first=_called(owed), second=_called(sold))
            if paid and "invoice" in _kinds_in(owed) and _money_of(owed) != {"tax"}:
                raise _Refuse("CALC_RECEIPT_APART", whole=display.dollar(_fmt(owed["value"])), part=display.dollar(_fmt(sold["value"])), first=_called(owed), second=_called(sold))


def _money_twice(s: "_Sum", found: dict, qb_day, notices: list, notes: list) -> None:
    weights, told = s.weights, []

    def pieces(n: int) -> bool:
        return n in s.times or abs(weights[n]) != 1
    _receipt_off_what_is_owed(weights, found)
    untaxed_off = [u for u, c in s.untaxed.items() if c < 0 and u in weights]
    gross_i = [
        i for i, c in weights.items()
        if c > 0 and found[i].get("tax_basis") == "with_tax" and (
            _balance_of(found[i]) == "invoice"
            or _still_owed(found[i])
            or any(found[i]["doc"] and found[i]["doc"] == found[u]["line_of"] for u in untaxed_off)
        )
    ]
    if gross_i and untaxed_off:
        raise _Refuse(
            "CALC_TAX_MIXED",
            data={"notes_for_claude": [LINE_TAX_OFF_NOTE]},
            net=_and([_called(found[u]) for u in sorted(untaxed_off)]),
            gross=_and([_called(found[i]) for i in sorted(gross_i)]),
            are="is" if len(untaxed_off) == 1 else "are",
            include="includes" if len(gross_i) == 1 else "include",
        )
    for i, j in combinations(sorted(weights), 2):
        a, b, same_way = found[i], found[j], weights[i] * weights[j] > 0
        if (i in s.fees) != (j in s.fees):
            continue
        how, whole, part, sign, _proven = _overlap(a, b, qb_day)
        same_way = same_way == (sign > 0) if sign else True
        ta, tb = a.get("tax_basis"), b.get("tax_basis")
        if how == "" and "tax_only" in (ta, tb):
            tax_i, other_i = (i, j) if ta == "tax_only" else (j, i)
            tax_e, other_e = found[tax_i], found[other_i]
            if tax_e["value"] != 0:
                tw = weights[tax_i]
                paired_net = any(found[k]["doc"] == tax_e["doc"] and found[k].get("tax_basis") == "before_tax" and weights[k] == tw for k in weights if k != tax_i)
                paired_gross = any(found[k]["doc"] == tax_e["doc"] and found[k].get("tax_basis") == "with_tax" and weights[k] == -tw for k in weights if k != tax_i)
                same_scope = bool(tax_e["doc"] and other_e["doc"] and tax_e["doc"][0] == other_e["doc"][0] and _top(tax_e["party"]) == _top(other_e["party"]))
                if other_e.get("tax_basis") == "with_tax" and same_way and not paired_net and not paired_gross and same_scope:
                    raise _Refuse("B6", data={"notes_for_claude": [TAX_ALONE_NOTE]})
                if other_e.get("tax_basis") == "before_tax" and not same_way and not paired_gross and same_scope:
                    raise _Refuse("B6", data={"notes_for_claude": [TAX_ALONE_NOTE]})
        for due_i, due, paid, w in ((i, a, b, weights[i]), (j, b, a, weights[j])):
            taxed = paid["doc"] and paid["doc"][0] == "sales receipt" and paid["tax"] and "tax" in _money_of(paid)
            paid_with_tax = bool(paid["doc"] and paid["doc"][0] in ("invoice", "sales receipt", "credit memo", "payment") and (paid.get("tax_basis") == "with_tax" or "tax" in _money_of(paid)))
            if (due["doc"] and _money_of(due) == {"net"} and (due["tax"] is None and taxed or due["tax"] != 0 != paid["tax"] and None in (due["tax"], paid["tax"]) and due["doc"][0] == "sales receipt" and paid["doc"] and paid["doc"][0] in ("payment", "invoice") and _money_of(paid) == _ALL)
                    or taxed and due["kind"] == "txn_line" and due["line_of"] != paid["doc"] and (not _is_taxed_line(due) or due_i in s.untaxed)
                    or paid_with_tax and due_i in s.untaxed and due["line_of"] != paid["doc"]):
                if not any(found[k]["doc"] == due["doc"] and _money_of(found[k]) == {"tax"} and v == w for k, v in weights.items()):
                    raise _Refuse("CALC_TAX_MIXED", net=_called(due), gross=_called(paid), are="is", include="includes")
        both = {"whole": display.dollar(_fmt(whole["value"])), "part": display.dollar(_fmt(part["value"])), "first": _called(whole), "second": _called(part)}
        if how == "line" and not same_way:
            told.append(say("CALC_LINE_OF_OPEN", **{**both, "first": _plain(whole)}))
        elif how == "part" and (whole["line_of"] or part["kind"] == "line_rate" and pieces(i if part is a else j)):
            continue
        elif how == "price" and not pieces(i if a["kind"] == "line_rate" else j):
            raise _Refuse("CALC_RATE", figure=display.dollar(_fmt(whole["value"]) if whole["kind"] == "line_rate" else _fmt(part["value"])), line=both["first" if whole["kind"] == "line_rate" else "second"])
        elif how == "paid" and not same_way:
            raise _Refuse("CALC_PAID_ALREADY", that="payment" if part["doc"][0] == "payment" else "credit", amount=both["whole"], owes="open on %s" % _plain(whole) if whole["doc"] else _owed(whole))
        elif how == "part" and not part["value"]:
            continue
        elif how == "part" and _money_of(part) == {"tax"} and _balance_of(whole) == "invoice" and any(found[k]["doc"] == part["doc"] and found[k].get("tax_basis") == "with_tax" and weights[k] * weights[i if part is a else j] < 0 for k in weights if k != (i if part is a else j)):
            continue
        elif how == "part" and part["kind"] == "deposit_line" and part["value"] < 0 and weights[i] * weights[j] < 0:
            raise _Refuse("CALC_DEPOSIT_LINE")
        elif whole["tax"] and _money_of(whole) == {"net"} and (part["col_norm"].startswith("applied_amount") or not same_way and part["doc"] and part["doc"][0] == "payment" and _paid_on(part, whole)):
            raise _Refuse("CALC_TAX_MIXED", net=both["first"], gross=both["second"], are="is", include="includes")
        elif how == "used" and not same_way:
            raise _Refuse("CALC_USED_ELSEWHERE", row=_called(part), used=part["applied_to"])
        elif how == "other" and (not same_way or part["value"] < 0) and not any(_top(x["party"]) == _top(part["party"]) for x in found.values() if x is not part and (_balance_of(x) or x["doc"])):
            raise _Refuse("CALC_OTHER_CUSTOMER", first=_called(whole, True), second=_called(part, True))
        elif not how and _open_credit(part) and _kinds_in(whole) <= {"invoice", "bill"} and _kinds_in(whole) and _money_of(whole) != {"tax"} and not same_way == (part["value"] > 0):
            told.append(say("CALC_CREDIT_COUNTS", second=_called(part, True), part=display.dollar(_fmt(abs(part["value"]))), kind="a bill" if part["role"] == "vendor_credit" else "an invoice"))
        elif not same_way or how in ("", "price", "paid", "used", "other"):
            continue
        elif how == "same":
            raise _Refuse("CALC_SAME_MONEY", a=display.dollar(_fmt(a["value"])), b=display.dollar(_fmt(b["value"])), first=_called(a), second=_called(b))
        elif how in ("unknown", "line"):
            raise _Refuse("CALC_DOUBLE_COUNT", **both)
        elif how == "part" and (part["kind"] == "list_total" or _balance_of(whole) == "bank"):
            raise _Refuse("CALC_PERIOD_OVERLAP" if whole["kind"] == "list_total" else "CALC_SAME_MONEY", a=both["whole"], b=both["part"], first=both["first"], second=both["second"])
        elif how in ("quote", "job") and _money_of(part) == {"tax"}:
            continue
        elif how in ("quote", "job"):
            if not any(w * weights[i] < 0 and found[k]["doc"] == whole["doc"] and found[k]["col_norm"].startswith("invoiced_amount") for k, w in weights.items()):
                if how == "quote":
                    raise _Refuse("CALC_ALREADY_IN", **both)
                if not _all_open(part) and part["open"] != part["whole"]:
                    raise _Refuse("CALC_DOUBLE_COUNT", **both)
        elif how == "credit":
            raise _Refuse("CALC_CREDIT_ADDED", **both)
        else:
            raise _Refuse("CALC_ALREADY_IN", **both)
    once_more = [say("CALC_TIMES", part=display.dollar(_fmt(found[i]["value"])), second=_called(found[i]), n=abs(weights[i])) for i in sorted(s.again) if abs(weights.get(i, 0)) > 1]
    notices += [x for x in dict.fromkeys(told + once_more) if x not in notices]
    notes += [ONE_MORE_NOTE] if once_more and ONE_MORE_NOTE not in notes else []


def _credits(weights: dict, found: dict) -> None:
    left: dict = {}
    for i, c in weights.items():
        e = found[i]
        if e["role"] == "vendor_credit" and any(_balance_of(found[j]) == "bill" and _overlap(found[j], e, None)[0] == "paid" for j in weights):
            continue
        if e["role"] == "vendor_credit" or e["party_kind"] == "vendor" and not e["party_total"] and e["account_role"] == "ap_line":
            key = (e["party_norm"], e["read_id"] if e["past"] else "", c > 0)
            left[key] = left.get(key, 0) + (-1 if e["role"] == "vendor_credit" else 1) * abs(c * Fraction(e["value"]))
    cash = {c > 0 for i, c in weights.items() if found[i]["account_role"] in ("bank_total", "bank_line")}
    if any(v < 0 for v in left.values()) or cash & {c > 0 for i, c in weights.items() if found[i]["role"] == "vendor_credit"}:
        raise _Refuse("CALC_CREDIT_RULE")


def _is_taxed_line(e: dict) -> bool:
    return bool(e["line_of"]) and (bool(e.get("line_tax")) or bool(e.get("line_tax_exact")))


@dataclass
class _Sum:
    weights: dict = field(default_factory=dict)
    amount: Fraction = Fraction(0)
    typed: bool = False
    fees: set = field(default_factory=set)
    again: set = field(default_factory=set)
    off_typed: set = field(default_factory=set)
    off: set = field(default_factory=set)
    times: set = field(default_factory=set)
    either: set = field(default_factory=set)
    tax_basis: str = ""
    untaxed: dict = field(default_factory=dict)
    taxed_for: dict = field(default_factory=dict)


def _made_of(plan: list, vals: dict, kinds: dict, found: dict, rate_inputs: frozenset = frozenset()) -> dict:
    made = {
        k: _Sum(
            {int(k[1:]): Fraction(1)} if int(k[1:]) in found else {},
            Fraction(v.value),
            v.person and v.kind != "count",
            tax_basis=found[int(k[1:])].get("tax_basis", "") if int(k[1:]) in found else "",
            untaxed={int(k[1:]): Fraction(1)} if int(k[1:]) in found and _is_taxed_line(found[int(k[1:])]) else {},
        )
        for k, v in vals.items()
    }
    for n, op, a, _label, _res in plan:
        x, out = [made[k] for k in a], _Sum()
        if op == "ratio":
            out.amount = x[0].amount / x[1].amount if x[1].amount else Fraction(0)
        elif op in ("add", "subtract", "sum"):
            u: dict = {}
            t: dict = {}
            for k, s in enumerate(x):
                sign = -1 if op == "subtract" and k else 1
                out.amount += sign * s.amount
                out.again |= s.again | {i for i in s.weights if any(i in r.weights and i not in r.fees for r in x[:k]) and i not in s.fees}
                out.off_typed |= s.off_typed
                for i, c in s.weights.items():
                    out.weights[i] = out.weights.get(i, 0) + sign * c
                for i, c in s.untaxed.items():
                    u[i] = u.get(i, 0) + sign * c
                for i, c in s.taxed_for.items():
                    t[i] = t.get(i, 0) + sign * c
            had_untaxed = any(s.untaxed for s in x)
            for i in list(u):
                if u.get(i, 0) * t.get(i, 0) > 0:
                    m = min(abs(u[i]), abs(t[i])) * (1 if u[i] > 0 else -1)
                    u[i] -= m
                    t[i] -= m
            for i in list(u):
                if abs(u.get(i, 0)) == 1 and found[i].get("line_tax_exact"):
                    for k, wk in out.weights.items():
                        if (found[k].get("tax_basis") == "tax_only" and found[k]["doc"] == found[i]["line_of"]
                                and abs(found[k]["value"]) == found[i]["line_tax_exact"] and abs(wk) == 1
                                and wk * Fraction(found[k]["value"]) * u[i] * Fraction(found[i]["value"]) > 0):
                            u[i] = 0
                            break
            for k, wk in out.weights.items():
                if abs(wk) != 1 or found[k].get("tax_basis") != "tax_only" or not found[k]["doc"]:
                    continue
                own = [i for i, c in u.items() if c and found[i].get("line_tax") and found[i]["line_of"] == found[k]["doc"]]
                tax = sum((u[i] * Fraction(found[i]["value"]) * Fraction(found[i]["line_tax"]) / 100 for i in own), Fraction(0))
                if own and abs(tax - wk * Fraction(found[k]["value"])) <= Fraction(1, 200):
                    u.update(dict.fromkeys(own, 0))
            out.untaxed = {i: c for i, c in u.items() if c}
            out.taxed_for = {i: c for i, c in t.items() if c}
            out.fees = {i for i in out.weights if all(i in s.fees for s in x if i in s.weights)}
            out.off = set().union(*(s.off for s in x), x[1].weights if op == "subtract" else ())
            out.either, out.times = (set().union(*(getattr(s, k) for s in x)) for k in ("either", "times"))
            if op == "subtract" and x[0].typed:
                (out.off_typed if x[0].weights.keys() <= x[0].off_typed else out.either).update(x[1].weights)
            out.typed = any(s.typed for s in x)
            if op == "add" and (
                (len(x) == 2 and {x[0].tax_basis, x[1].tax_basis} == {"before_tax", "tax_only"} and x[0].weights.keys() == x[1].weights.keys())
                or (had_untaxed and not out.untaxed)
            ):
                out.tax_basis = "with_tax"
            else:
                bases = {s.tax_basis for s in x if s.tax_basis and s.tax_basis != "tax_free_line"}
                out.tax_basis = next(iter(bases)) if len(bases) == 1 else ""
        elif op not in ("share_of", "change_percent"):
            by = x[1].amount / (100 if kinds[a[1]] == "percent" else 1)
            by = (1 / by if by else Fraction(0)) if op == "divide" else by
            is_qb_rate = op == "percent_of" and a[1][0] == "i" and int(a[1][1:]) in rate_inputs
            if is_qb_rate:
                tb, u_map, t_map = "tax_only", {}, dict(x[0].untaxed)
            else:
                tb = x[0].tax_basis
                u_map = {i: c * by for i, c in x[0].untaxed.items() if c * by}
                t_map = {i: c * by for i, c in x[0].taxed_for.items() if c * by}
            out = _Sum({i: c * by for i, c in x[0].weights.items()}, x[0].amount * by, x[0].typed or x[1].typed or op == "multiply", set(x[0].weights) if op == "percent_of" else x[0].fees, x[0].again, x[0].off_typed, x[0].off, x[0].times | (x[0].weights.keys() if op == "multiply" else set()), x[0].either, tb, u_map, t_map)
        out.weights = {i: c for i, c in out.weights.items() if c}
        made["s%d" % n] = out
    return made


def _kinds_in(e: dict) -> set:
    return {d[0] for d in e["docs"]} if e["kind"] == "list_total" else {e["doc"][0]} if e["doc"] else set()


def _invoices_and_bills(weights: dict, found: dict) -> list:
    out: dict = {}
    for i in weights:
        e = found[i]
        if _kinds_in(e) in ({"invoice"}, {"bill"}) and e["number"] != "open_balances" and (e["kind"] == "list_total" or e["col_norm"] == "sales_tax_total" or _comes_to(e)):
            out.setdefault(frozenset(e["docs"]) if e["docs"] else e["doc"], []).append(i)
    groups = [sorted(g, key=lambda i: "net" not in _money_of(found[i])) for g in out.values()]
    return [g for g in groups if "net" in _money_of(found[g[0]]) and all(_money_of(found[i]) == {"tax"} and weights[i] == weights[g[0]] for i in g[1:])]


def _counts_with(group: list, s: _Sum, found: dict, paying: bool) -> str:
    e, c = found[group[0]], s.weights[group[0]]
    beside = [(found[j], w) for j, w in s.weights.items() if j not in group]
    invoice = "invoice" in _kinds_in(e)
    if invoice and (group[0] in s.off_typed or any(w * c < 0 and _is_order(x) and _billed_on(e, x) for x, w in beside)):
        return "whole"
    paid = sum(found[i]["value"] for i in group) - e["open"] if e["open"] is not None else 0
    left = s.amount - sum(w * Fraction(found[i]["value"]) for i, w in s.weights.items())
    if any(w * c < 0 and (_paid_on(x, e) if x["doc"][0] == "payment" else x["doc"] == e["doc"] and x["col_norm"].startswith("applied_amount")) for x, w in beside if x["doc"] and not _open_credit(x)) or paid > (e["open"] or 0) and left == -c * Fraction(paid):
        return "whole"
    if e["kind"] != "list_total" and any(_balance_of(x) == ("invoice" if invoice else "bill") or x["number"] == "open_balances" and _kinds_in(x) == _kinds_in(e) or _open_credit(x) for x, _w in beside):
        if invoice and paid and group[0] in s.either and left >= sum(found[i]["value"] for i in group) and any(_balance_of(x) and w > 0 for x, w in beside):
            raise _Refuse("B6", data={"notes_for_claude": [PAID_OR_QUOTED_NOTE]}, extra_lines=[say("CALC_OPEN_NOW" if e["open"] else "CALC_PAID_IN_FULL", row=_plain(e), whole=display.dollar(_fmt(e["whole"])), open=display.dollar(_fmt(e["open"])))])
        return "both" if group[0] in s.fees and c > 0 and not any(w < 0 for w in s.weights.values()) else "open"
    if paying and (s.typed or s.off and e["kind"] != "list_total") or any(_balance_of(x) == "bank" and (w * c > 0) == invoice for x, w in beside):
        return "open"
    return "both" if s.typed else ""


def _open_instead(group: list, found: dict) -> dict:
    e = found[group[0]]
    if e["open"] is None:
        if e.get("open_rows"):
            raise _Refuse("CALC_OPEN_TWO", row=_plain(e), rows=_and([display.dollar(_fmt(v)) for v in e["open_rows"]]))
        raise _Refuse("CALC_OPEN_NOT_READ", row=_plain(e), vendor=_plain_name(e["party"]))
    left = {**e, "value": e["open"], "temporal_kind": "as_of", "temporal_key": ("as_of_unresolved",), "is_live_lookup": True, "basis": "", "aliases": set(), "tax_basis": "with_tax" if "invoice" in _kinds_in(e) else e.get("tax_basis", "neutral")}
    left.update({"number": "open_balances", "said": "total still open on the %ss listed" % _kinds_in(e).pop()} if e["kind"] == "list_total" else {"col_norm": "open_balance", "is_txn_balance": True})
    return {group[0]: left, **{i: {**found[i], "value": Decimal(0), "gone": True, "tax": None, "aliases": set()} for i in group[1:]}}


def _leave_below_zero_out(plan: list, made: dict, found: dict) -> tuple:
    below = {"i%d" % n for n, e in found.items() if e["role"] == "below_zero"}

    def meant(credit: str, args: list) -> bool:
        e, others = found[int(credit[1:])], [x for a in args if a != credit for x in ([found[i] for i in made[a].weights] or [None])]
        owed = [x for x in others if x and _balance_of(x) != "bank"]
        return bool(e["doc"] and owed) and None not in others and (len({x["doc"] for x in owed}) == 1 and bool(owed[0]["doc"]) and owed[0]["doc"][0] == "invoice" or any(_balance_of(x) for x in owed))
    out, left_out = [], []
    for n, op, args, label, is_result in plan:
        gone = [int(a[1:]) for a in dict.fromkeys(args) if a in below and not meant(a, args)] if op in ("add", "sum") or op == "subtract" and args[0] not in below else []
        rest = [a for a in args if a[0] != "i" or int(a[1:]) not in gone]
        if gone and not rest or op == "subtract" and args[0] in below:
            told = _below_zero_left_out_notices(gone, found)
            raise _Refuse("CALC_BELOW_ZERO_MINUEND" if rest else "CALC_BELOW_ZERO_ALL", data={"notices": told}, extra_lines=told)
        left_out += [i for i in gone if i not in left_out]
        out.append((n, "sum" if len(rest) == 1 else op, rest, label, is_result))
    return out, left_out


def _label_for(purpose, plan: list, inputs: list) -> str:
    done, ops = {p[1] for p in plan if p[4]}, {p[1] for p in plan}
    typed = any(i["from"] == "person" for i in inputs)
    fits = {"percent_change": "change_percent" in done, "share": "share_of" in done, "what_if": done & {"change_percent", "share_of"} == set() or typed,
            "total": ops <= {"add", "sum", "subtract"}, "left_after_paying": ops <= {"add", "sum", "subtract"}}
    if fits.get(purpose):
        return purpose
    return "percent_change" if "change_percent" in done and not typed else "share" if "share_of" in done and not typed else "what_if"


def _is_one_party_list(entry: dict) -> bool:
    return entry.get("kind") == "list_total" and (entry.get("list_of") or "").startswith(("customer: ", "vendor: "))


def _last_finished_month_end(books_day: date) -> date:
    if books_day.day == calendar.monthrange(books_day.year, books_day.month)[1]:
        return books_day
    return date(books_day.year, books_day.month, 1) - timedelta(days=1)


def _period_end_past_books_day(period_text: str, books_day: Optional[date]) -> bool:
    return books_day is not None and month_count(period_text, None) > 0 and month_count(period_text, books_day) == 0


def _calc_months_note_data(period_text: str, books_day: Optional[date]) -> Optional[dict]:
    if not _period_end_past_books_day(period_text, books_day):
        return None
    last_end = _last_finished_month_end(books_day)
    rng = _parse_period_range(period_text)
    if rng is not None and rng[0] <= last_end:
        extra = "QuickBooks' own date is %s (last finished month ends %s). Read %s to %s instead." % (
            books_day.isoformat(), last_end.isoformat(), rng[0].isoformat(), last_end.isoformat(),
        )
    else:
        extra = "QuickBooks' own date is %s (last finished month ends %s); that month is not over yet, so give the total only." % (
            books_day.isoformat(), last_end.isoformat(),
        )
    return {"notes_for_claude": [REFUSED_NOTES["CALC_MONTHS"], extra]}


def _run(figures: FigureList, args: dict, company_now, books_day: Optional[date] = None) -> ToolOutput:
    inputs, steps = args.get("inputs"), args.get("steps")
    if not (isinstance(inputs, list) and inputs and isinstance(steps, list) and steps):
        raise _Refuse("B6")
    if any(not isinstance(i, dict) or i.get("from") not in ("quickbooks", "person", "quickbooks_months") for i in inputs):
        raise _Refuse("B6")
    known = {"i%d" % n for n in range(1, len(inputs) + 1)}
    for n, st in enumerate(steps, 1):
        if not isinstance(st, dict) or not isinstance(st.get("args"), list) or not st["args"] or any(not isinstance(a, str) or a not in known for a in st["args"]):
            raise _Refuse("B6")
        known.add("s%d" % n)
    if company_now and figures.company and company_now != figures.company:
        figures.clear()
    qb_day = figures.qb_today()
    figures.settle_open()
    held = figures.held()
    inputs = [{**i, "from": "rate"} if i["from"] == "quickbooks" and _RATE.fullmatch(str(i.get("figure") or "").strip()) else i for i in inputs]
    named_company = company_now or figures.company
    if any(e["company"] == named_company for e in held):
        held = [e for e in held if e["company"] == named_company]
    found, alike = _find(figures, held, inputs, steps, qb_day)
    if len({e["company"] for e in found.values()}) > 1:
        raise _Refuse("CALC_NOT_READ_FILES")

    vals: dict = {}
    names: dict = {}
    month_books_day = figures.books_day_for_months() or books_day
    month_result_notes: list = []
    several = {n for n, rows in alike.items() if len({_dated(e, qb_day) for e in rows if not (e["doc"] or e["line_of"])}) > 1}
    for n, inp in enumerate(inputs, 1):
        key = "i%d" % n
        if inp["from"] == "quickbooks":
            e = found[n]
            clean = _norm(inp.get("line")) in e["aliases"] and e["kind"] != "bills_total"
            names[n] = e.get("said") or inp["line"] if clean else _called_all(sorted(alike[n], key=lambda x: x is not e))
            vals[key] = _Val("count" if e["kind"] == "quantity" else "money", e["value"], name=names[n], period="" if n in several else e["period_label"])
        elif inp["from"] == "rate":
            vals[key] = _Val("percent", Decimal(_RATE.fullmatch(str(inp["figure"]).strip())[1]))
        elif inp["from"] == "person":
            fig, unit = inp.get("figure"), inp.get("unit")
            if not isinstance(fig, str) or not fig:
                raise _Refuse("SCN_PERSON_MISSING")
            shown = _shown_figure(fig)
            if unit not in ("money", "percent", "count"):
                raise _Refuse("SCN_PERSON_OTHER", figure=shown)
            fig = _plain_person(fig, unit)
            if not {"money": _match_dollar, "percent": _match_percent, "count": _match_count}[unit](fig):
                if unit == "money" and _match_too_large(fig):
                    raise _Refuse("SCN_PERSON_LARGE", figure=shown)
                raise _Refuse({"money": "SCN_PERSON_MONEY", "percent": "SCN_PERSON_PERCENT", "count": "SCN_PERSON_COUNT"}[unit], figure=shown)
            vals[key] = _Val(unit, Decimal(fig), name=str(inp.get("label") or ""), person=True)
        else:
            ref = _input_ref_num(inp.get("months_of"))
            if ref not in found:
                raise _Refuse("B6")
            if ref in several:
                labels = [_period_of(e) and (e["period_label"] or e["report_dates"]) for e in sorted(alike[ref], key=lambda e: e["at"])]
                raise _Refuse("CALC_WHICH_PERIOD", data={"period_labels_read": list(dict.fromkeys(x for x in labels if x))})
            period_text = found[ref]["report_dates"] or found[ref]["period_label"]
            months = month_count(period_text, month_books_day)
            if not months:
                raise _Refuse("CALC_MONTHS", data=_calc_months_note_data(period_text, month_books_day))
            if month_books_day is None and _norm(_drop_bracket(period_text)) not in _WHOLE_MONTH_WORDS:
                n_un = (
                    "QuickBooks' own date could not be read, so Ask the Books did not check whether the last month of %s is over. "
                    "Name the months counted and say that it was not checked whether the last month is over." % period_text
                )
                if n_un not in month_result_notes:
                    month_result_notes.append(n_un)
            entry = found[ref]
            if _is_one_party_list(entry) and entry.get("docs") and not entry.get("limited") and not entry.get("read_cut") and not entry.get("cut"):
                req_rng = _parse_period_range(period_text)
                if req_rng is not None:
                    req_start, _req_end = req_rng
                    doc_dates = [
                        d_parsed for d in entry["docs"].values()
                        if d.get("date") and (d_parsed := _parse_as_of(d["date"])) is not None
                    ]
                    if doc_dates:
                        first_d = min(doc_dates)
                        if (first_d.year, first_d.month) > (req_start.year, req_start.month):
                            first_ym = "%04d-%02d" % (first_d.year, first_d.month)
                            n_ctx = (
                                "No documents on this complete list fall before %s. Keep this %d-month figure as the single average across all finished months of %s, "
                                "and state in one plain sentence which finished months held the documents and that earlier months had none "
                                "(do not mix in any running month, do not read again, and do not give a second average)."
                                % (first_ym, months, period_text)
                            )
                            if n_ctx not in month_result_notes:
                                month_result_notes.append(n_ctx)
            vals[key] = _Val("count", Decimal(months), name="months in the period")

    kinds = {k: v.kind for k, v in vals.items()}
    plan = []
    for n, st in enumerate(steps, 1):
        op, a, last = st.get("op"), list(st["args"]), bool(st.get("result")) or n == len(steps)
        if len(a) == 2 and (op == "percent_of" and kinds[a[0]] in ("percent", "ratio") or op == "multiply" and kinds[a[0]] == "count"):
            a.reverse()
        if op == "ratio" and last:
            op = "share_of"
        kinds["s%d" % n] = _kind_of(op, [kinds[x] for x in a])
        if kinds["s%d" % n] is None:
            raise _Refuse("B6", data={"notes_for_claude": [MORE_TO_SELL_NOTE]} if any(e["metric"] == "sold" for e in found.values()) else None)
        plan.append((n, op, a, str(st.get("label") or "").strip() or "step %d" % n, last))
    purpose = _label_for(args.get("purpose"), plan, inputs)
    rate_inputs = frozenset(n for n, inp in enumerate(inputs, 1) if inp["from"] == "rate")
    plan, left_out = _leave_below_zero_out(plan, _made_of(plan, vals, kinds, found, rate_inputs), found)

    made = _made_of(plan, vals, kinds, found, rate_inputs)
    for n, op, a, _l, _r in plan:
        for i in {int(x[1:]) for x in a if x[0] == "i" and inputs[int(x[1:]) - 1]["from"] == "rate"}:
            target = made[a[0]]
            if op != "percent_of" or not taxed_at(vals["i%d" % i].value, target, found):
                t_lines = [found[k] for k in target.weights]
                if op == "percent_of" and t_lines and not target.fees and all(e["line_of"] for e in t_lines) and len({e["line_of"] for e in t_lines}) == 1 and any(e.get("line_tax") is None for e in t_lines):
                    raise _Refuse("CALC_LINE_TAX_UNPROVEN")
                raise _Refuse("B6", data=None)
    adds = ("add", "subtract", "sum")
    inner = {a for _n, op, args_, _l, _r in plan if op in adds for a in args_} - {a for _n, op, args_, _l, _r in plan if op not in adds for a in args_}
    asked: dict = {}
    for n, _op, a, _l, _r in plan:
        joined = {asked[int(x[1:])] for x in a if x[0] == "s"} | {n}
        asked = {**{k: min(joined) if q in joined else q for k, q in asked.items()}, n: min(joined)}
    judged = [(n, op, a, made["s%d" % n] if op in adds + ("multiply", "divide", "percent_of") else _Sum({**{i: -c for i, c in made[a[0]].weights.items()}, **made[a[1]].weights}))
              for n, op, a, _l, is_result in plan if is_result or "s%d" % n not in inner]
    counts: dict = {}
    for n, _op, _a, s in judged:
        for group in _invoices_and_bills(s.weights, found):
            counts.setdefault(asked[n], {}).setdefault(tuple(group), set()).add(_counts_with(group, s, found, args.get("purpose") == "left_after_paying"))
    use: dict = {q: {} for q in asked.values()}
    beside: list = []
    told = _below_zero_left_out_notices(left_out, found)
    for q in use:
        both = []
        sums = [(s, [made[x] for x in _a] if _op in ("ratio", "share_of", "change_percent") else [s]) for n, _op, _a, s in judged if asked[n] == q]
        as_sent = any(_compares_the_tax(pair, found, inputs) for _s, pair in sums)
        if as_sent:
            sums = [(s, [x]) for s, pair in sums for x in pair]
        for i, e in _unused_part([s for n, _op, _a, s in judged if asked[n] == q], found).items():
            use[q][i] = {**e, "value": e["unused"] if e["value"] > 0 else -e["unused"], "aliases": set()}
            told.append(say("CALC_UNUSED", row=_plain(e), whole=display.dollar(_fmt(abs(e["value"]))), open=display.dollar(_fmt(e["unused"]))))
        for group, how in counts.get(q, {}).items():
            e = found[group[0]]
            if "open" in how and "whole" not in how:
                use[q].update(_open_instead(group, found))
                told += _open_used(e, group, found)
            elif "both" in how and "whole" not in how:
                both.append(group)
            elif e["open"] and e["whole"] and e["open"] < e["whole"] and any(group[0] in s.off_typed and any(_balance_of(found[i]) == "invoice" for i in s.weights) for n, _op, _a, s in judged if asked[n] == q):
                told.append(say("CALC_OPEN_NOW", row=_begins(_all_it_comes_to(e)), whole=display.dollar(_fmt(e["whole"])), open=display.dollar(_fmt(e["open"]))))
        for s, pair in sums:
            beside += [x for x in _one_tax_side([] if as_sent else held, s, pair, {**found, **use[q]}, q, use) if x not in beside]
        beside = _one_tax_sentence(held, [t for _s, pair in sums for t in pair], beside, q, use[q], found)
        if as_sent:
            told += {_tax_doc(e): say("CALC_OPEN_NOW", row=_begins(_all_it_comes_to(e)), whole=display.dollar(_fmt(e["whole"])), open=display.dollar(_fmt(e["open"]))) for e in (found[g[0]] for g in both) if e["open"] and e["open"] < e["whole"]}.values()
        elif any(found[g[0]]["open"] != sum(found[i]["value"] for i in g) for g in both):
            beside.append(_on_what_is_open(q, both, found, all(i in g for g in both for n, _op, _a, s in judged if asked[n] == q for i in s.weights)))
    now = {q: {**found, **use[q]} for q in use}

    notices, notes, cuts, payroll_cover_qs = [], [], {}, set()
    for n, op, a, s in judged:
        rows = now[asked[n]]
        _part_of_an_order([rows[i] for i in sorted(s.weights)])
        if op in ("ratio", "share_of", "change_percent"):
            _pair(op, a, rows, made, alike, vals, qb_day, notices)
        else:
            rows = _off_what_he_owes(s.weights, rows)
        standing = [rows[i] for i in sorted(s.weights)]
        went_out = _what_went_out(s, rows, held, qb_day) if op in adds else ""
        payroll_standin = "" if went_out else (_payroll_cover(s, rows, qb_day, args.get("purpose")) if op in adds else "")
        if went_out:
            notices.append(went_out)
            _dates_and_basis("subtract", [e for e in standing if _all_the_bank(e)], qb_day)
        elif payroll_standin:
            if len({e["basis"] for e in standing if e["basis"]}) > 1:
                raise _Refuse("CALC_BASIS_CONFLICT")
            notices.append(payroll_standin)
            payroll_cover_qs.add(asked[n])
            _dates_and_basis("subtract", [e for e in standing if e["temporal_kind"] == "as_of"], qb_day)
        else:
            _dates_and_basis(op if op not in ("multiply", "divide", "percent_of") else "add", standing if op in ("ratio", "share_of", "change_percent") else _without_what_comes_off(s.weights, rows, qb_day), qb_day)
        _printed_change(op, standing)
        for x in a if op in ("ratio", "share_of", "change_percent") else ["s%d" % n]:
            _rest_of_a_quote(held, made[x].weights, rows)
        if op not in ("ratio", "share_of", "change_percent"):
            _credits(s.weights, rows)
            if not went_out:
                _money_twice(s, rows, qb_day, notices, notes)
            _whole_cut_list(s.weights, rows, cuts)

    swapped_to_gross = {q for q in use if any("tax" in _money_of(e) and "tax" not in _money_of(found[i]) for i, e in use[q].items())}
    rows, res, vals = _worked(plan, vals, now, asked, args.get("purpose"), swapped_to_gross, payroll_cover_qs)
    for _n, op, a, _label, is_result in plan:
        own = any(v.person and v.kind == "money" for v in vals.values())
        if op in ("change_percent", "share_of") and is_result and not own and (count := more_to_sell(*(made[x].weights for x in (a if op == "change_percent" else a[::-1])), found, held)):
            line, sold, more = count
            res.append({"label": "more to sell of %s, in whole units" % line, "count": "{:,}".format(more)})
            notices.append(say("CALC_UNITS", line=line, sold="{:,f}".format(sold), more="{:,}".format(more)))
    for q, other, sentence in beside:
        got = _worked([p for p in plan if asked[p[0]] == q], vals, {q: {**now[q], **other}}, asked, "")[1] if other else []
        got = [display.dollar(r["amount"]) if r.get("amount") is not None else (r.get("count") or "%s percent" % r["percent"]) for r in got]
        if sentence[0] == "CALC_OPEN_BESIDE" and other:
            if any(x.startswith("-") for x in got):
                sentence = ("CALC_OPEN_NOW", sentence[1])
        notes += [x for k, x in (("CALC_OPEN_BESIDE", OPEN_NOTE), ("CALC_OPEN_WITH_TAX", TAX_OPEN_NOTE)) if k == sentence[0] and x not in notes]
        told.append(_say_beside(sentence[0], {**sentence[1], "result": _and(got)}))
    if any(map(_is_cost, found.values())):
        told.append(say("CALC_OUR_COST"))
        notes.append(OUR_COSTS_NOTE)
    told += [
        say(
            "CALC_FOUND_AS",
            figure=(display.dollar(display.money_value(inputs[n - 1]["figure"])) if vals["i%d" % n].kind == "money" and found[n]["kind"] != "quantity" else inputs[n - 1]["figure"]),
            row=_called_all(alike[n]) if len(alike[n]) > 1 else names[n],
        )
        for n in found if _another_name(inputs[n - 1], found[n], alike[n], purpose)
    ]
    limited = [x["tool"] for n, e in found.items() for x in (alike[n] if n in several else [e]) if x["limited"]]
    notices = told + notices + [x for x, on in ((REPORT_L1, any(t not in LIST_TOOLS for t in limited)), (LIST_L1, any(t in LIST_TOOLS for t in limited))) if on]
    notices += [say("CALC_PARTIAL_READ" if cut else "CALC_PARTIAL_LISTED", n=count) for count, cut in cuts.values()]
    for q in use:
        for i, e in use[q].items():
            if len({asked[n] for n, _op, a, _l, _r in plan if "i%d" % i in a}) == 1:
                found[i], names[i] = e, "%s, in what is open" % _called(e) if e.get("gone") else _called(e)
                vals["i%d" % i] = replace(vals["i%d" % i], value=e["value"])
    out = _answer(purpose, bool(args.get("is_hire")), inputs, vals, found, names, rows, res, several, list(dict.fromkeys(notices)), bool(limited), bool(cuts))
    for mn in month_result_notes:
        if mn not in notes:
            notes.append(mn)
    if notes:
        out.structured["notes_for_claude"] = notes
    return out


def _worked(plan: list, base: dict, now: dict, asked: dict, purpose, swapped_to_gross=frozenset(), payroll_cover_qs=frozenset()) -> tuple:
    vals, rows, res, ratio_of = dict(base), [], [], {}
    rises = {x for _n, op, a, _l, _r in plan if op in ("add", "subtract") for x, y in (a, a[::-1]) if any("s%d" % p[0] == x and p[1] == "percent_of" and p[2][0] == y for p in plan)} if all(len(p[2]) == 2 for p in plan if p[1] in ("add", "subtract")) else set()
    with localcontext() as c:
        c.prec = 60
        for n, op, a, label, is_result in plan:
            if asked[n] in swapped_to_gross:
                label = _strip_before_tax_label(label)
            name, found = "s%d" % n, now[asked[n]]
            av = [replace(vals[x], value=found[int(x[1:])]["value"]) if x[0] == "i" and int(x[1:]) in found else vals[x] for x in a]
            v, row = _work(op, a, av, label, name in rises, found, ratio_of, any(e["kind"] == "list_total" for e in found.values()))
            vals[name] = v
            if row is not None:
                rows.append({"id": name, "op": op, "label": label, "args": a, "rounded": False, **row})
            if op == "ratio":
                ratio_of[name] = a
            if is_result:
                res.append({"label": label, "percent": v.value} if v.kind == "pct" else {"label": label, "count": format(v.value, "f")} if v.kind == "count" else {"label": label, "amount": _fmt(v.value)})
                if purpose == "left_after_paying" and n == plan[-1][0] and v.kind == "money" and v.value < 0:
                    res.append({"label": "short_by" if asked[n] in payroll_cover_qs or 1 not in found or found[1]["account_role"] in ("bank_total", "bank_line") else "paid beyond what is open", "amount": _fmt(-v.value)})
    return rows, res, vals


def _unused_part(sums: list, found: dict) -> dict:
    out: dict = {}
    for s in sums:
        off = {i for i, c in s.weights.items() if c * Fraction(found[i]["value"]) < 0}
        invoices = [found[i] for i in s.weights if i not in off and found[i]["doc"] and found[i]["doc"][0] == "invoice"]
        out.update({i: found[i] for i in off if found[i]["unused"] and found[i]["unused"] < abs(found[i]["value"]) and found[i]["col_norm"] == "amount"
                    and any(_paid_on(found[i], x) is False and _top(x["party"]) == _top(found[i]["party"]) for x in invoices) and not any(_paid_on(found[i], x) for x in invoices)})
    return out


def _all_it_comes_to(e: dict) -> str:
    if e["kind"] != "list_total" or e["number"] != "before_tax" or e["whole"] in (None, e["value"]):
        return _plain(e) if e["doc"] else _called(e)
    return _called({**e, "said": "the total with sales tax of the invoices listed"})


def _begins(row: str) -> str:
    return "The" + row[3:] if row.startswith("the total with") else row


def _open_used(e: dict, group: tuple, found: dict) -> list:
    if e["open"] == sum(found[i]["value"] for i in group):
        return []
    fill = {"row": _plain(e) if e["doc"] else _called(e), "whole": display.dollar(_fmt(e["value"] if e["whole"] is None else e["whole"])), "open": display.dollar(_fmt(e["open"]))}
    if e["open"] and e["open"] != e["whole"]:
        return [say("CALC_OPEN_USED", **{**fill, "row": _begins(_all_it_comes_to(e))})]
    return [say("CALC_TAX_ADDED" if e["open"] else "CALC_PAID_IN_FULL", **fill)]


def _say_beside(key: str, fill: dict) -> str:
    if key == "CALC_OPEN_UNREAD":
        return say("CALC_OPEN_UNREAD", **fill)
    if key == "CALC_PAID_IN_FULL":
        return say("CALC_PAID_IN_FULL", **fill)
    if key == "CALC_OPEN_WITH_TAX":
        return say("CALC_OPEN_WITH_TAX", **fill)
    if key == "CALC_OPEN_BESIDE":
        return say("CALC_OPEN_BESIDE", **fill)
    if key == "CALC_OPEN_NOW":
        return say("CALC_OPEN_NOW", **fill)
    if key == "CALC_TAX_BEFORE":
        return say("CALC_TAX_BEFORE", **fill)
    if key == "CALC_TAX_TYPED":
        return say("CALC_TAX_TYPED", **fill)
    if key == "CALC_TAX_BESIDE":
        return say("CALC_TAX_BESIDE", **fill)
    if key == "CALC_TAX_ADDED":
        return say("CALC_TAX_ADDED", **fill)
    raise ValueError(key)


def _on_what_is_open(q: int, groups: list, found: dict, alone: bool) -> tuple:
    first = [found[g[0]] for g in groups]
    if any(e["open"] is None for e in first):
        return q, {}, ("CALC_OPEN_UNREAD", {"row": _and([_plain(e) for e in first if e["open"] is None])})
    fill = {"whole": display.dollar(_fmt(sum(e["value"] if e["whole"] is None else e["whole"] for e in first))), "open": display.dollar(_fmt(sum(e["open"] for e in first)))}
    paid = alone and not any(e["open"] for e in first)
    key = "CALC_PAID_IN_FULL" if paid else "CALC_OPEN_WITH_TAX" if fill["open"] == fill["whole"] else "CALC_OPEN_BESIDE"
    names = [_all_it_comes_to(e) if key == "CALC_OPEN_BESIDE" else _plain(e) if e["doc"] else _called(e) for e in first]
    fill["row"] = _begins(names[0]) if len(first) < 2 else "The sum of %s" % (_and(names) if len(first) < 4 else "%d invoices and bills" % len(first))
    return q, {} if paid else {i: x for g in groups for i, x in _open_instead(g, found).items()}, (key, fill)


def _another_name(inp: dict, e: dict, alike: list, purpose: str) -> bool:
    line, documents = _norm(inp.get("line")), {x["doc"] or x["line_of"] for x in alike if x["doc"] or x["line_of"]}
    if len(documents) > 1:
        return True
    more = _words(line) - _SMALL_WORDS - _known_words(e)
    return line not in e["aliases"] and (bool(documents) and not _words(line) & (_words(e["number"]) | _words(e["party"])) or bool(more) and (bool(documents) or purpose in ("total", "left_after_paying")))


def _tax_doc(e: dict):
    return frozenset(e["docs"]) if e["kind"] == "list_total" else e["doc"]


def _net_and_tax(sums: list, found: dict) -> dict:
    out: dict = {}
    for n, i, c in ((n, i, c) for n, s in enumerate(sums) for i, c in s.weights.items()):
        e = found[i]
        if e["tax"] and (doc := _tax_doc(e)):
            held = out.setdefault((n, doc), [0, 0, []])
            for k, what in enumerate(("net", "tax")):
                held[k] += c if what in _money_of(e) else 0
            held[2].append(i)
    return out


def _compares_the_tax(sums: list, found: dict, inputs: list) -> bool:
    if sorted(str({bool(tax) for net, tax, _m in _net_and_tax([s], found).values() if net}) for s in sums) != ["{False}", "{True}"]:
        return False
    billed = [[(i, found[i], c) for i, c in s.weights.items() if "net" in _money_of(found[i])] for s in sums]
    if any(e["doc"] and e["doc"][0] in ("invoice", "sales receipt", "credit memo", "payment") and e["tax"] is None for side in billed for _i, e, _c in side):
        return False
    kinds = {k for side in billed for _i, e, _c in side if e["tax"] for k in _kinds_in(e)}
    times: list = [{}, {}]
    for side, held in zip(billed, times):
        for i, e, c in side:
            if _kinds_in(e) & kinds:
                named = e["doc"] and e["value"] == e["open"] and _words(inputs[i - 1].get("line")) & {"balance", "open"}
                if named or not _comes_to(e) and e["number"] not in ("before_tax", "with_tax"):
                    return False
                held.update({d: held.get(d, 0) + c for d in (e["docs"] if e["kind"] == "list_total" else [e["doc"]])})
    one, other = ({d: c for d, c in held.items() if c} for held in times)
    parts = {Fraction(c) / other[d] for d, c in one.items()} if one.keys() == other.keys() else set()
    return len(parts) == 1 and min(parts) > 0


def _other_side(held: list, docs: dict, found: dict, want: set) -> Optional[dict]:
    use: dict = {}
    stays = {i for net, tax, mine in docs.values() if not net or bool(tax) == ("tax" in want) for i in mine}
    for (_n, doc), (net, tax, mine) in docs.items():
        if not net or bool(tax) == ("tax" in want):
            continue
        e = found[mine[0]]
        rows = [x for x in held if _tax_doc(x) == doc and _money_of(x) == want and x["kind"] == e["kind"] and not x["is_txn_balance"] and x["col_norm"] in ("", "amount", "subtotal")]
        if not rows or len(mine) > 1 or mine[0] in stays or e["is_txn_balance"] and e["value"] != e["whole"]:
            return None
        use[mine[0]] = rows[-1]
    return use


def _one_tax_side(held: list, s: _Sum, sums: list, found: dict, q: int, use: dict) -> list:
    docs = _net_and_tax(sums, found)
    before, whole = ([m[0] for net, tax, m in docs.values() if net and bool(tax) == side] for side in (False, True))
    if not before:
        return []
    quotes = [i for i, c in s.weights.items() if _is_order(found[i]) and not found[i]["tax"] and any(s.weights[j] * c < 0 and _billed_on(found[j], found[i]) for j in before)]
    typed = not whole and not quotes and all(j in s.off_typed and "invoice" in _kinds_in(found[j]) for j in before)
    if not (whole or quotes or typed):
        return []
    paid = any(found[i]["doc"] and found[i]["doc"][0] == "payment" for i in s.weights)
    gross, net = _other_side(held, docs, found, _ALL), None if quotes or paid else _other_side(held, docs, found, {"net"})
    if gross is None and net is None:
        if typed:
            return []
        gives = [i for i in whole + quotes if i not in before] or whole
        raise _Refuse("CALC_TAX_MIXED", net=_and([_called(found[i]) + (" less its sales tax" if "tax" in _money_of(found[i]) else "") for i in before]), gross=_and([_called(found[i]) for i in gives]), are="is" if len(before) == 1 else "are", include="includes" if len(gives) == 1 else "include")
    use[q].update(net if gross is None else gross)
    if gross is None:
        return [(q, {}, ("CALC_TAX_BEFORE", {}))]
    if net is None:
        return _tax_added(q, gross, found)
    return [(q, {**{i: found[i] for i in gross}, **net}, ("CALC_TAX_TYPED" if typed else "CALC_TAX_BESIDE", {}))]


def _tax_added(q: int, gross: dict, found: dict) -> list:
    return [(q, {}, ("CALC_TAX_ADDED", {"row": _plain(found[i]) if found[i]["doc"] else _called(found[i]), "whole": display.dollar(_fmt(e["value"]))})) for i, e in gross.items()]


def _one_tax_sentence(held: list, sums: list, beside: list, q: int, use: dict, found: dict) -> list:
    said = [x for x in beside if x[0] == q and x[1]]
    if not said or len(sums) < 2:
        return beside
    rows = {**found, **use}
    paid = any(rows[i]["doc"] and rows[i]["doc"][0] == "payment" for s in sums for i in s.weights)
    net = None if paid else _other_side(held, _net_and_tax(sums, rows), rows, {"net"})
    added = {i: e for i, e in use.items() if "tax" in _money_of(e) and "tax" not in _money_of(found[i])}
    return [x for x in beside if x not in said] + ([(q, net, said[0][2])] if net else _tax_added(q, added, found))


def _pair(op: str, a: list, found: dict, made: dict, alike: dict, vals: dict, qb_day, notices: list) -> None:
    part, whole = (made[x].weights for x in a)
    if part and whole and {"avg " in found[i]["col_norm"] for i in part} != {"avg " in found[i]["col_norm"] for i in whole}:
        raise _Refuse("B6", data={"notes_for_claude": [MORE_TO_SELL_NOTE]})
    if op == "share_of":
        if not _belong(part, whole, found, qb_day):
            one = [_called(found[next(iter(w))]) if len(w) == 1 else "the sum of %s" % _and([_called(found[i]) for i in w]) for w in (part, whole)]
            raise _Refuse("CALC_SHARE_OF", part=one[0], whole=one[1])
        notices += dict.fromkeys(say("CALC_SAME_JOB_SHARE", first=_plain(found[j]), second=_plain(found[i]) if found[i]["doc"] else _called(found[i])) for i in part for j in whole if _overlap(found[j], found[i], qb_day)[0] == "job")
    alone = [next(iter(made[x].weights)) if list(made[x].weights.values()) == [1] and not (made[x].typed and x[0] == "s") else None for x in a]
    if op == "change_percent" and any(len({found[i]["doc"] for i in w}) == 1 and len(w) > 1 and found[next(iter(w))]["doc"] for w in (part, whole)) and not part.keys() & whole.keys():
        raise _Refuse("CALC_ONE_FIGURE")
    if op != "change_percent" or None in alone:
        return
    n1, n2 = alone
    if found[n1]["tool"] != found[n2]["tool"] and (pair := _on_one_row(alike[n1], alike[n2], found[n1], found[n2])):
        found[n1], found[n2] = pair
    e1, e2 = found[n1], found[n2]
    lists = [e["kind"] for e in (e1, e2)] == ["list_total"] * 2 and all(e1[k] == e2[k] for k in ("number", "list_of", "list_status"))
    if e1 is not e2 and not lists and _dated(e1, qb_day) == _dated(e2, qb_day) and not (e1["doc"] and e2["doc"]):
        raise _Refuse("CALC_SAME_PERIOD")
    if not _one_line(e1, e2, qb_day):
        raise _Refuse("CALC_PERIOD_OVERLAP" if lists else "CALC_ONE_FIGURE")


def _whole_cut_list(weights: dict, found: dict, cuts: dict) -> None:
    groups: dict = {}
    for i, c in weights.items():
        e = found[i]
        if e["cut_list_key"] and not e["total"]:
            groups.setdefault((e["cut_list_key"], c > 0), {})[e["cut_row_key"]] = e
    for (key, _sign), lines in groups.items():
        shown, count = next(iter(lines.values()))["cut_list_shown"], len(lines)
        if count >= 2 and (key.endswith(":stripped_lines") or 0 < shown <= count or shown > 10 and count >= 10):
            old = cuts.get(key, (0, False))
            cuts[key] = (max(old[0], count), old[1] or any(e["read_cut"] for e in lines.values()))


def _work(op: str, a: list, av: list, label: str, rise: bool, found: dict, ratio_of: dict, listed: bool) -> tuple:
    if op in ("add", "subtract", "sum"):
        if len(av) == 1:
            return _Val(av[0].kind, av[0].value), None
        out = av[0].value - av[1].value if op == "subtract" else sum((x.value for x in av), Decimal(0))
        shown = _fmt if av[0].kind == "money" else lambda d: format(d, "f")
        parts = {"operands": [shown(x.value) for x in av]} if op == "sum" else {"a": shown(av[0].value), "b": shown(av[1].value)}
        return _Val(av[0].kind, out), {**parts, "amount": shown(out)}
    x, y = av
    if listed and op in ("ratio", "share_of", "change_percent"):
        low = next((v for v in ((x, y) if op == "ratio" else (y,) if op == "share_of" else (x,)) if v.value <= 0), None)
        if low is not None:
            raise _Refuse("CALC_LIST_TOTAL_ZERO", line="number you gave" if low.person else low.name or "figure from an earlier step", amount=display.dollar(_fmt(low.value + 0)))
    if op in ("multiply", "percent_of", "divide"):
        by, shown = y.value, y.value.percent if isinstance(y.value, _Ratio) else format(y.value, "f")
        if op == "percent_of" and rise and x.value < 0:
            raise _Refuse("PCT_OF_NEG_BASE", figure=x.name or "this figure", amount=display.dollar(_fmt(x.value)))
        if op == "divide" and isinstance(by, _Ratio):
            if ratio_of.get(a[1]) and all(_input_ref_num(k) in found for k in ratio_of[a[1]]):
                g, t = (found[int(k[1:])] for k in ratio_of[a[1]])
                if "gross profit" in g["aliases"] and "total income" in t["aliases"] and g["value"] == t["value"]:
                    raise _Refuse("SCN_NO_COGS")
            if by.num <= 0 or by.den <= 0:
                raise _Refuse("SCN_MARGIN_ZERO")
        elif op == "divide" and by == 0:
            raise _Refuse("SCN_ZERO_TOTAL", figure="the divisor")
        num, den = (by.num, by.den) if isinstance(by, _Ratio) else (by, 100 if op == "percent_of" else 1)
        exact = x.value * den / num if op == "divide" else x.value * num / den
        out = _q(exact)
        return _Val("money", out), {"a": _fmt(x.value), "factor": shown, "amount": _fmt(out), "rounded": out != exact}
    if op == "ratio":
        if y.value == 0:
            raise _Refuse("SCN_ZERO_TOTAL", figure=y.name or "a total")
        r = _Ratio(x.value, y.value)
        return _Val("ratio", r), {"a": _fmt(x.value), "b": _fmt(y.value), "factor": r.percent}
    if op == "change_percent":
        fill = {"figure": x.name or label, "period": x.period or "the earlier period"}
        if x.value == 0:
            raise _Refuse("PCT_ZERO_BASE", **fill)
        if x.value < 0:
            raise _Refuse("PCT_NEG_BASE", earlier=display.dollar(_fmt(x.value)), later=display.dollar(_fmt(y.value)), later_period=y.period or "the later period", **fill)
        pct = _Ratio(y.value - x.value, x.value).percent
    else:
        if y.value == 0:
            raise _Refuse("SCN_ZERO_TOTAL", figure=y.name or "the total")
        if y.value < 0:
            raise _Refuse("SHARE_NEG_WHOLE", whole=y.name or "the total", amount=display.dollar(_fmt(y.value)), period=y.period or "this period")
        pct = _Ratio(x.value, y.value).percent
    return _Val("pct", pct), {"a": _fmt(x.value), "b": _fmt(y.value), "percent": pct}


def _answer(purpose, is_hire, inputs, vals, found, names, rows, res, several=frozenset(), extra_notices=(), limited: bool = False, partial: bool = False) -> ToolOutput:
    def _show(kind, val_text):
        return display.dollar(val_text) if kind == "money" else val_text

    lines = [] if purpose in ("total", "left_after_paying") else ["Worked out by Ask the Books from the figures below."]
    s_inputs = []
    quotes = {e["line_of"] for e in found.values()} if any(map(_is_cost, found.values())) else ()
    for n, inp in enumerate(inputs, 1):
        v = vals["i%d" % n]
        if inp["from"] == "quickbooks":
            hit = found[n]
            line, origin, amount = names[n], "added up from QuickBooks" if "said" in hit else "from QuickBooks", format(v.value, "f") if v.kind == "count" else _fmt(v.value)
            t_amount = _show(v.kind, amount)
            own = "(cost before markup)" if _is_cost(hit) else "(rate)"
            if hit["kind"] == "line_rate" and not _norm(line).endswith(own):
                line += " " + own
            if len(quotes) > 1 and (quote := "%s %s" % (hit["txn_type"].capitalize(), hit["number"])).lower() not in line.lower():
                line += ", " + quote
            if n in several:
                lines.append("Input %d, %s: %s, in more than one period that was read, company %s: %s." % (n, origin, line, hit["company_name"] or "name not given by QuickBooks", t_amount))
                s_inputs.append({"id": "i%d" % n, "from": "quickbooks", "line": line, "period": "more than one period that was read", "company": hit["company_name"], "amount": amount})
                continue
            when = (" for %s" % hit["period_label"]) if hit["period_label"] else ""
            if hit.get("kind") == "aging_group":
                lines.append("Input %d, %s: %s%s, company %s: %s." % (n, origin, line, when, hit["company_name"] or "name not given by QuickBooks", t_amount))
                s_inputs.append({"id": "i%d" % n, "from": "quickbooks", "line": line, "period": hit["period_label"], "company": hit["company_name"], "amount": amount})
            else:
                lines.append("Input %d, %s: %s on the %s%s, company %s: %s." % (n, origin, line, hit["report"], when, hit["company_name"] or "name not given by QuickBooks", t_amount))
                s_inputs.append({"id": "i%d" % n, "from": "quickbooks", "line": line, "report": hit["report"], "period": hit["period_label"], "company": hit["company_name"], "amount": amount})
        elif inp["from"] == "rate":
            lines.append("Input %d, from QuickBooks: the sales tax percentage on that line: %s percent." % (n, v.value))
            s_inputs.append({"id": "i%d" % n, "from": "quickbooks", "line": "the sales tax percentage on that line", "figure": "%s percent" % v.value})
        elif inp["from"] == "person":
            if v.kind == "percent":
                lines.append("Input %d, your number: %s percent%s." % (n, format(v.value, "f"), ", " + v.name if v.name else ""))
                s_inputs.append({"id": "i%d" % n, "from": "person", "label": v.name, "figure": format(v.value, "f") + " percent"})
            elif v.kind == "count":
                lines.append("Input %d, your number: %s%s." % (n, format(v.value, "f"), ", " + v.name if v.name else ""))
                s_inputs.append({"id": "i%d" % n, "from": "person", "label": v.name, "figure": format(v.value, "f")})
            else:
                lines.append("Input %d, your number: %s%s." % (n, display.dollar(_fmt(v.value)), ", " + v.name if v.name else ""))
                s_inputs.append({"id": "i%d" % n, "from": "person", "label": v.name, "amount": _fmt(v.value)})
        else:
            lines.append("Input %d, the number of whole months in that period: %s." % (n, format(v.value, "f")))
            s_inputs.append({"id": "i%d" % n, "from": "quickbooks_months", "label": "months in the period", "figure": format(v.value, "f")})
    words = {"add": "plus", "subtract": "minus"}
    for i, r in enumerate(rows, 1):
        op, tail, a_ids, out_kind = r["op"], " (rounded to the cent)" if r["rounded"] else "", r["args"], vals[r["id"]].kind
        if op in ("add", "subtract"):
            body = "%s %s %s = %s" % (_show(vals[a_ids[0]].kind, r["a"]), words[op], _show(vals[a_ids[1]].kind, r["b"]), _show(out_kind, r["amount"]))
        elif op == "sum":
            body = "%s = %s" % (" plus ".join(_show(vals[aid].kind, op_s) for aid, op_s in zip(a_ids, r["operands"])), _show(out_kind, r["amount"]))
        elif op == "multiply":
            body = "%s times %s = %s" % (_show(vals[a_ids[0]].kind, r["a"]), r["factor"], _show(out_kind, r["amount"]))
        elif op == "percent_of":
            body = "%s times %s percent = %s" % (_show(vals[a_ids[0]].kind, r["a"]), r["factor"], _show(out_kind, r["amount"]))
        elif op == "divide":
            ta, tout = _show(vals[a_ids[0]].kind, r["a"]), _show(out_kind, r["amount"])
            body = "%s divided by %s percent = %s" % (ta, r["factor"], tout) if vals[a_ids[1]].kind == "ratio" else "%s divided by %s = %s" % (ta, r["factor"], tout)
        elif op == "ratio":
            body = "%s as a share of %s = %s percent" % (_show(vals[a_ids[0]].kind, r["a"]), _show(vals[a_ids[1]].kind, r["b"]), r["factor"])
        elif op == "change_percent":
            body = "change from %s to %s = %s percent" % (_show(vals[a_ids[0]].kind, r["a"]), _show(vals[a_ids[1]].kind, r["b"]), r["percent"])
        else:
            body = "%s of %s = %s percent" % (_show(vals[a_ids[0]].kind, r["a"]), _show(vals[a_ids[1]].kind, r["b"]), r["percent"])
        lab = "" if r["label"] == "step %d" % i else ", " + r["label"]
        lines.append("Step %d%s: %s%s." % (i, lab, body, tail))
    lines.append("Results: " + "; ".join("%s %s" % (x["label"], display.dollar(x["amount"]) if "amount" in x else (x.get("count") or x["percent"] + " percent")) for x in res) + ".")
    if purpose in ("total", "left_after_paying"):
        notices = []
    else:
        label = {"what_if": "CALC_PROJECTION", "percent_change": "PCT_LEAD", "share": "SHARE_LEAD"}[purpose]
        has_qb = any(i.get("from") in ("quickbooks", "quickbooks_months") for i in inputs)
        has_person = any(i.get("from") == "person" for i in inputs)
        if label == "CALC_PROJECTION" and not has_person:
            label = "CALC_STEPS"
        elif label in ("CALC_PROJECTION", "PCT_LEAD") and not has_qb:
            label += "_PERSON"
        elif label != "CALC_PROJECTION" and any("said" in e for e in found.values()):
            label = "CALC_LIST_TOTAL_LEAD"
        elif label == "PCT_LEAD" and has_person:
            label = "PCT_LEAD_MIXED"
        notices = [say(label)] + ([say("SCN_HIRE_NOTE")] if is_hire else [])
    for n_msg in extra_notices:
        if n_msg not in notices:
            notices.append(n_msg)
    text = "\n".join(lines + notices)
    structured = {
        "report": REPORT,
        "purpose": purpose,
        "inputs": s_inputs,
        "steps": rows,
        "results": res,
        "notices": notices,
        "text": text,
        "local_only": True,
        "limited": bool(limited),
        "partial": bool(partial),
    }
    return ToolOutput(text, structured)


def run(figures: FigureList, args, company_now=None, books_day: Optional[date] = None) -> ToolOutput:
    try:
        return _run(figures, args if isinstance(args, dict) else {}, company_now, books_day=books_day)
    except _Refuse as r:
        body = "\n".join([say(r.key, **r.fill), *r.extra_lines]) if r.extra_lines else say(r.key, **r.fill)
        return ToolOutput(body, {"refusal": True, **({"notes_for_claude": [REFUSED_NOTES[r.key]]} if r.key in REFUSED_NOTES else {}), **r.data}, True)
    except QbError as e:
        return ToolOutput(sentence_for(e.key), None, True)
    except Exception:
        log.exception("unexpected error in calculate")
        return ToolOutput(sentence_for("E13_OWN"), None, True)
