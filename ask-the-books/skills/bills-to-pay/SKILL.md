---
name: bills-to-pay
description: 'QuickBooks Desktop Enterprise: list the bills to pay this week for the open company file - overdue bills and bills due in the next 7 days by vendor, with vendor credits shown separately and the cash in the bank beside them. Use when the person says "pay the bills" or asks what bills to pay, who needs to get paid this week, or whether they can afford to pay the bills. It pays nothing. For who we owe or A/P aging, ask-the-books answers.'
allowed-tools: Read
---

# Bills to pay

Before the first answer in a chat, read `${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md` whole (the full answer rules). Lists bills that are overdue or due soon by vendor, each vendor's usual terms, open vendor credits on their own lines, and cash in the bank beside them. It pays nothing; the person pays chosen bills in QuickBooks. Follow the heading, exact-copy, notices, and Excel rules in `${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md` (`${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`, section Heading; section Copying exactly; section Notices, refusals and errors; section Excel offer).

## Exact sequence (up to four QuickBooks requests on the normal path, or five with bank fallback, one after another)

1. `which_company_is_open`, if the company is not yet known.
2. `bills_to_pay` (default `days_ahead=7`; use the number of days the person names; for a weekday the person names, such as "this Friday", send `due_by_weekday`).
3. Present in this order: **Cash in the bank**, then **Bills by vendor** (each vendor with "the vendor's usual terms in QuickBooks", then its bills with type, number, dates, and open balance as returned, calling a bill past its due date only when `past_due` is true), then **Credits** (each on its own line with its open amount), then QuickBooks' own lines from the A/P Aging Detail report if returned, then each `worked_out_totals` text as given, then any below-zero lines on their own lines.
4. When the person asks whether they can afford to pay the bills, or what is left after paying them, with no stated change (when the person gives the cash figure, that figure is the cash), load `simple-what-if`, which works out what is left with `calculate` (kind "Cash left after paying named bills"), and give its one sentence: "leaves" when the cash covers the bills, "short by" when it does not. When no bill is listed, give the tool's sentence and the cash; do not call `calculate`.

## Rules

- If the person states a change and asks its effect, load `simple-what-if` to work it out with `calculate` from the figures shown.
- Reply to an afford ask using step 4's sentence, which carries the numbers. You may state in plain words whether cash covers the bills, yet never answer yes or no alone without that sentence; never pair "leaves" with a minus sign, and never use "shortfall". Payroll cover questions follow `ask-the-books` routing row 34 (subtract bills and prior payroll via `calculate` `left_after_paying`, name the bills' through-date and payroll period, quote the payroll stand-in notice verbatim, and give no yes/no, forecast, or follow-ups).
- Never add up the bills yourself or subtract a credit from a bill or from cash; never send a `worked_out_totals` amount to `calculate` alongside any bill inside it or alongside another total; give each `worked_out_totals` text exactly; credits and below-zero lines stay on their own lines.
- Quote each credit's `open_amount` exactly as returned, minus sign included.
- A bill's own terms may differ from the vendor's usual terms; state "usual terms" without discussing or computing discounts.
- If the tool says nothing is overdue or due in that window, give that sentence unchanged while still showing credits and cash; if one part was refused, give its sentence unchanged and continue with the rest.
- Never offer to pay, send, or schedule bills.

## Next question (examples)

End a finished bills-to-pay reply with up to three follow-ups worded yourself, the most relevant first; the rows below are examples (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section Follow-up questions).

| The answer you gave | Example question | On yes, one call |
|---|---|---|
| Any finished bills-to-pay answer | "What do we owe our vendors?" | `who_do_we_owe` with no other arguments. |
| Any finished bills-to-pay answer | "Who owes us money?" | `who_owes_us` with no other arguments. |

## Supporting files, and when to load each

- `${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`: the full answer rules for bills to pay.
