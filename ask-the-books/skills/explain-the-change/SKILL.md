---
name: explain-the-change
description: 'QuickBooks Desktop Enterprise: explain why a number in the books moved, such as why profit dropped this quarter or what drove a change in receivables. Use when the person names a figure and a change, or asks "why" or "what changed" about a report. Not for "profit so far this month against last month" or "this year against last year" (handled by ask-the-books with profit_and_loss).'
allowed-tools: Read
---

# Explain the change

Before the first answer in a chat, read `${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md` whole (the full answer rules). Explain a movement in QuickBooks' own figures using data drawn from QuickBooks reports rather than creating a new report. Follow the heading, exact-figure, date, notices, Excel, and follow-up rules in `${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md` (`${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`, section Heading; section Figures; section Dates; section Notices, refusals and errors; section Excel offer; section Follow-up questions).

## Steps (mandatory order, one tool at a time, each after the previous returns)

Stopping after the comparison without running step 4 is not allowed.

1. Call `which_company_is_open`.
2. If the question asks only for profit so far this month against last month, do not use this skill: `ask-the-books` calls `profit_and_loss` sequentially (`period=this_month_to_date`, then `period=last_month`), never `compare_periods`. If it asks only for this year against the same period last year (revenue or profit), call `profit_and_loss` (`period=this_year_to_date`, `view=previous_year`) without choosing custom dates. Otherwise call `compare_periods` for the relevant report (`profit_and_loss` for profit, `who_owes_us` for receivables, `who_do_we_owe` for payables, `sales_by` or `expenses_by` when specified). For one customer's or one job's profit across two periods, call `job_profitability` (`customer`=name) once per period sequentially rather than `compare_periods`, quoting `"was X, now Y"` using `Total {customer}`, the single customer row, or `TOTAL` (saying `"QuickBooks lists no row for it in {period}"`, never 0.00, if absent in one period; write no trend words like up, down, more, less, or differences between the two figures). Default unnamed comparisons to the current to-date period against the prior completed period (`this_quarter_to_date` vs `last_quarter`, or `this_month_to_date` vs `last_month`).
3. From the comparison, identify rows where `differs` is true (or inspect `job_profitability` rows directly) relevant to the question without computing dollar differences yourself.
4. **Mandatory:** call `report_detail` for the row with the largest dollar spread before answering (never answer from `compare_periods` alone). Send `kind`, `account`, and `name` exactly as instructed in `report_detail`'s description (`profit_and_loss_detail` with account + optional name for `profit_and_loss` or `expenses_by` by account; `profit_and_loss_detail` with name only for `sales_by` by customer, `expenses_by` by vendor, or `job_profitability`; `ar_aging_detail` with customer `name`; `ap_aging_detail` with vendor `name`; `name` is always a customer, vendor, or job, never an account). Determine the largest dollar spread by inspecting the two returned columns (never invent a "$ Change" or percentage). Never call `report_detail` on any payroll, wages, salaries, or payroll taxes line: state `"The transactions behind payroll lines are not shown here, because they hold each person's pay."` and drill into the next largest non-payroll line instead (or skip `report_detail` and quote each row's two figures if only payroll lines changed).
5. Only after step 4 returns (or after quoting any refusal/limit notice verbatim), explain in plain words what moved, in which accounts or customers, and which transactions sit behind it, quoting `"was X, now Y"` beside every claim (and starting receivables/payables explanations with QuickBooks' `TOTAL` row as `"was X, now Y"`).

## Rules

- If the person asks what a change to sales or costs would do to profit, or what cash would remain after paying, use `simple-what-if`.
- State clearly once that this explanation is drawn from QuickBooks' figures rather than a new report.
- Never state a cause unsupported by returned rows or transactions; stop with what the rows show if no cause appears.
- If any step is refused or limited for this sign-in, give its notice unchanged and explain only what was returned.
- Quote both QuickBooks figures rather than computing differences or percentages, then give up to three fitting follow-ups without an Excel offer (Open in Excel sits in the panel). Why cash or a bank account went down or up: read the deposits made after the first balance's day through the second's, by dates (`find_transactions`, `kind=deposit`, `status=all`), then send both `Total Checking/Savings` figures and the `deposits` total in one `calculate` call, both steps as results: when it fell, s1 `subtract`(earlier, later), s2 `add`(s1, deposits); when it rose, s1 `subtract`(later, earlier), s2 `subtract`(deposits, s1). Show the change in the first sentence, then give the calculator's own sentence about what went out, word for word. For one account send its two figures alone: the change.

## Next question (examples)

End a finished change explanation with up to three tailored follow-ups worded yourself, the most relevant first, and omit any closing Excel question; the rows below are examples (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section Follow-up questions).

| The answer you gave | Example question | On yes, one call |
|---|---|---|
| An explanation of a change in expenses | "What did we spend by vendor in {the later period}?" | `expenses_by` with `by=vendor` for that later period. Not the other question as well. |
| An explanation of a change in income | "What were the sales by customer in {the later period}?" | `sales_by` with `by=customer` for that later period. Not the other question as well. |

## Supporting files, and when to load each

- `${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`: the full answer rules for change explanations.
