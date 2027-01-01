---
name: books-monday-roundup
description: 'QuickBooks Desktop Enterprise: produce the Monday roundup for the open company file - cash in the bank, sales this month compared with the same days last month, who owes us (with invoices more than 30 days overdue), who we owe, and one thing to act on, in one answer. Use when the person asks for the Monday roundup or asks how the business is doing.'
allowed-tools: Read
---

# Monday roundup

Before the first answer in a chat, read `${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md` whole (the full answer rules). An on-demand snapshot from QuickBooks. Follow the heading, figure, rows, notices, and Excel rules in `${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md` (`${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`, section Heading; section Figures; section Rows shown; section Notices, refusals and errors; section Excel offer).

## Exact sequence (ONE call)

Call `monday_brief` once with no arguments. It returns a `parts` list matching the sections below; do not replace it with separate single tool calls:

1. Company name (`which_company_is_open`)
2. `what_were_worth` today (cash in the bank)
3. `what_were_worth` seven days before today
4. `profit_and_loss` with `period=this_month_to_date` (sales this month so far)
5. `profit_and_loss` for the same days of last month (`from` last month's day 1, `to` the same day number, or last month's last day if shorter)
6. `who_owes_us` (every open customer, with A/R Aging Detail)
7. `late_customers_list` with `over_days=30` (Summary plus Open Invoices)
8. `who_do_we_owe` (summary only)

## Output sections, in this order

1. **Cash in the bank** - `"was {cash_before} on {date_before}, now {cash}."`. If the earlier read was refused, give its refusal sentence, then `"now {cash}."`; if the earlier read worked and held no figure, give `"{cash} (no prior baseline)"`.
2. **Sales this month so far** - `"{this month's Total Income}, compared with {prior} for the same days last month."`. If the earlier read was refused, give its refusal sentence, then `"{this month's Total Income}."`; if the earlier read worked and held no figure, give `"{this month's Total Income} (no prior baseline)"`.
3. **Money owed to you** - `"{A/R total} in all, with {n} open invoices."` (one: `"1 open invoice"`), then `"0-30 days: {a}"`, `"31-60 days: {b}"`, `"61+ days: {c}"` (no source label on any group), then when returned: `"Credits and unapplied payments, not in these groups: {customer} {type} {number} {amount}; ... ({total} in all)."` (`"of {date}"` when no number; omit when none). If the part says groups do not add up to QuickBooks' total, give only QuickBooks' total (`"{A/R total}."`, no invoice count) and `"The age groups are not shown, because they do not add up to QuickBooks' total."`.
4. **Overdue > 30 days** - one line each: `"{customer} - {amount} ({days} days overdue)"` for every invoice more than 30 days past due (no fixed number); if the part has `over_30_empty_note`, give that sentence. If it has neither, the list could not be given: give its `notices`, or its `text` when it has none, and never say that no invoice is overdue.
5. **Money you owe** - QuickBooks' A/P total and largest vendors as returned.
6. **One thing to act on** - one item named from the figures above, and why (adds no figure of its own).

## Rules

- If a part has `refused` true (such as profit and loss for this sign-in), place its `text` verbatim under that section and continue with the remaining sections.
- If a part returns a still-working sentence (timeout or QuickBooks busy), or `monday_brief` returns only that sentence without `parts`, make no more requests: deliver any completed parts, include that sentence unchanged, and name the missing report.
- Write `(no prior baseline)` only where a part says its earlier read worked and held no figure.
- Length: aim for one page, two at most; never leave out an Overdue > 30 days line or a figure. If a part says its QuickBooks read was cut, say that part covers only the rows read.
- Ask the Books saves one report at a time; if asked to "save that", ask verbatim: "I can save one part of the roundup at a time as an Excel file. Which part would you like: cash in the bank, money owed to you, late customers, money you owe, this month so far, or last month to the same day?" Then call `save_report_as_excel` with that part's arguments.
- **Stop when QuickBooks is not there.** If a step answers "QuickBooks is not open on this computer", "QuickBooks is open, but no company file is open in it", or any busy/timeout notice, print that single line unchanged once and stop with no partial sections.

## Next question (examples)

End a finished Monday roundup with up to three follow-ups worded yourself, the most relevant first (always include `"What are this week's invoices?"` among them); the rows below are examples (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section Follow-up questions).

| The answer you gave | Example question | On yes, one call |
|---|---|---|
| The Monday roundup, when it finished (`monday_brief`) | "What are this week's invoices?" | `find_transactions` with `kind=invoice`, `status=all`, `period=this_week_to_date`. |
| The Monday roundup, when it finished (`monday_brief`) | "Which customers are late paying us?" | `late_customers_list` with no arguments. |
| The Monday roundup, when it finished (`monday_brief`) | "What are the sales by customer for this month so far?" | `sales_by` with `by=customer`, `period=this_month_to_date`. Do not add the save-part question (that applies only when asked to save). |

## Supporting files, and when to load each

- `${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`: the full answer rules for Monday roundups.
