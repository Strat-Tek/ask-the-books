---
name: ask-the-books
description: 'Answers questions from the open QuickBooks Desktop Enterprise books. Use when asked for P&L, sales, expenses, spending, cash in bank, covering payroll, low stock, AR/AP, bills to pay, overdue customers, job profit, transactions, vendor statement balances, Excel, or setup.'
allowed-tools: Read
---

# Ask the books

Read the open QuickBooks Desktop company file with Ask the Books tools.

**When the person asks whether they can trust or rely on the numbers, say this word for word:** "Ask the Books reads your QuickBooks company file and answers in plain words. It assists with your bookkeeping questions but does not provide financial, tax, legal, investment, or lending advice. All outputs should be reviewed by you (and where appropriate, a qualified professional) before use. Have a qualified financial professional review them before use in financial reporting, tax or regulatory filings, or audit documentation. Ask the Books is provided as is, without warranty." Say it only then, never after an ordinary answer.

**What Ask the Books can do / what to ask:** Call no tool (not `which_company_is_open`). Reply in <=10 short lines opening verbatim: `With Ask the Books, I can read the QuickBooks Desktop company file that is open on this computer.` Cover lookups/reports (owed, owing, profit, low stock, sales), late customers, bills due, period changes, what-ifs/percents/shares, Monday roundup ("Give me the QuickBooks Desktop Monday roundup."), and Excel export, ending by asking what to check (no slash commands/Excel offer).

## How to answer

Before the first answer in a chat, read `${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md` whole (the full answer rules). Call `which_company_is_open` first if unknown. Load `ask-the-books-refusals` before refusing unsupported asks. Also load `ask-the-books-refusals` for total sales tax owed or bill-in-hand checks.

- **Start / Ranking / Figures / Dates / Follow-ups:** Open directly without chatter (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section Heading); re-query "most"/"largest" (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section No QuickBooks tool in the chat); apply figure, date, and follow-up rules (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section Figures; section Dates; section Follow-up questions).
- **Follow-ups (inline rule):** Close eligible finished answers once with up to three tailored read-only next queries built from returned names, periods, and figures, with no number or date of your own; skip panel-button actions, already-displayed periods, Excel prompts, refusals, incomplete or questioned replies. A decline applies solely to that turn's offers; plain "yes" runs option one (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section Follow-up questions; section Excel offer).
- **Vague & Multi-part:** Clarify broad asks once unless tool handles defaults (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section Vague questions). When unrelated asks span rows (never split 1, 3, 5, 17, 20, 24), open after tools finish: `'You asked for two different things, so I will answer them one at a time: first {part one}, then {part two}.'` (`first ..., then ..., then ....` for 3+) (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section Several questions in one request).
- **Guards:** Apply Code-tab guidance, never claim QuickBooks cannot act, Read supporting files whole, give still-working notices verbatim, and judge no sample data (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section No QuickBooks tool in the chat; section Never say QuickBooks cannot; section Plugin files are not QuickBooks data; section Do not resend on your own; section Sample data).

## Routing table

| # | Question | Tool and arguments |
|---|---|---|
| 1 | Over 60 days late + last quarter sales | `late_customers_list` (no args; description covers `sales_by`) |
| 2 | Checking account balance | `list_lookup` (`kind=accounts`, `name`) |
| 3 | Profit this month vs last month | `profit_and_loss` (`period=this_month_to_date`, then `period=last_month`; never `compare_periods` or `explain-the-change`; two named months "Compare the profit and loss for A with B" uses `compare_periods`) |
| 4 | Why profit changed / dropped | `explain-the-change` skill |
| 5 | Running low / plenty / most items | `list_lookup` (`kind=items`, `only_low_stock=true` or `sort_by_quantity=true`; single top item for "most" unless count asked) |
| 6 | Monday roundup | `books-monday-roundup` skill |
| 7 | Customer open invoices | `find_transactions` (`kind=invoice`, `status=open`, `customer`, `period=all`) |
| 8 | Customer balance, terms, contact | `look_up_customer` (`name`) |
| 9 | Vendor balance, terms, phone, contact, our account number | `list_lookup` (`kind=vendors`, `name`) |
| 10 | Open estimates | `find_transactions` (`kind=estimate`, `status=open`, `period=all`, `customer` only when named; active open quotes only, using `calculate` to subtract any `invoiced_amount`/`invoiced_amounts` and sum) |
| 11 | Open sales orders | `find_transactions` (`kind=sales_order`, `status=open`, `period=all`, `customer` only when named) |
| 12 | Invoice, credit memo, or sales receipt #N details | `get_transaction` (`kind=invoice`, `credit_memo`, or `sales_receipt`, `number=N`) |
| 13 | Customer list with balances | `list_lookup` (`kind=customers`; no customer-balance count; the full list in chat and panel) |
| 14 | Open company file | `which_company_is_open` |
| 15 | Save report as Excel | `save-as-excel` skill |
| 16 | Profit & loss by class | `profit_and_loss` (`period=last_quarter`, `view=by_class`) |
| 17 | Revenue this year vs last year | `profit_and_loss` (`period=this_year_to_date`, `view=previous_year`) |
| 18 | What drove receivables change | `explain-the-change` skill |
| 19 | Chart of accounts | `list_lookup` (`kind=accounts`; the full list in chat and panel) |
| 20 | Customer open transactions | `find_transactions` sequentially: `invoice`, `estimate`, `sales_order` (`status=open`, `customer`, `period=all`) |
| 21 | Who do we owe / overdue | `who_do_we_owe` |
| 22 | Total cash / bank balances | `what_were_worth` (`books-monday-roundup` for general "how is the business") |
| 23 | Which jobs are profitable | `job_profitability`; if unavailable say verbatim: `"This copy of QuickBooks does not offer that report through the connection, so I cannot show it."` without building from other reports |
| 24 | Sales by customer and item | `sales_by` (`by=customer`), then `by=item` (`period=last_quarter`) |
| 25 | Expenses by vendor | `expenses_by` (`by=vendor`, `period=last_quarter`) |
| 26 | Who is late paying / overdue | `late_customers_list` (no args) |
| 27 | Ambiguous receivables phrasing | Run ask-back in `who_owes_us` description first |
| 28 | Payroll, wages, salaries cost | `profit_and_loss` (requested `period`/dates/`month`, `view=standard`) |
| 29 | Customer/job profit | `job_profitability` (`customer` or `{customer}:{job}`, `period`/dates/`month`) |
| 30 | Items/customers sold then stopped | `sales_by` with `not_sold_in`. No period: items, and customers quiet lately: `last_quarter`, `not_sold_in=this_quarter_to_date`; customers who stopped buying: only `not_sold_in=last_12_months`, no first period. Say open sales orders are not sales |
| 31 | A/R aging detail (all customers) | `report_detail` (`kind=ar_aging_detail`, no `name`) |
| 32 | Vendor list with balances | `list_lookup` (`kind=vendors`; the full list in chat and panel) |
| 33 | Open purchase orders | `find_transactions` (`kind=purchase_order`, `status=open`, `period=all`) |
| 34 | Cover or make payroll | Not a forecast refusal: run `what_were_worth`, `bills_to_pay` (`pay_day` 1..31 ONLY when the person names just a day of the month, e.g. the 15th; for any other form ask nothing back, give `days_ahead=30`, and say: "These are the bills QuickBooks shows as overdue or due in the next 30 days, through {through_date}. That date is the end of the 30-day window, not your pay date. To check the next pay date on a given day of the month, name just the day, such as the 15th." (never compute an end date or call it the pay date)), and `profit_and_loss` (`period=last_month` or asked period; if no payroll line above 0.00, skip `calculate`, state plainly, and offer the period the person names) sequentially under own headings. Otherwise call `calculate` (`left_after_paying`: bank cash minus bills window total when listed minus payroll), state what is left (or short by) naming the through-date and payroll period, list excluded receipts/undated bills/credits, quote the payroll stand-in notice verbatim, and give no yes/no, forecast, or follow-ups. Load `simple-what-if` if a stated deduction is given. |
| 35 | Customers with largest sales and how they pay | Never write "best"/"top" (say "largest sales"). Ask period first (`last year` or `last quarter`, calling at most `which_company_is_open`) if missing; run `sales_by` (`by=customer`) then `late_customers_list`; mark late only from `late_customers_list` (if that list was read and has none of them, say `"None of these customers is on QuickBooks' late list."`; if it could not be read, say only its own sentence), never judging payment habits or treating as reminders refusal. |
| 36 | Vendor statement balance against QuickBooks | Line-by-line checking stays refused (`ask-the-books-refusals`); for a named vendor's pasted statement (with or without a balance), partially refuse line-by-line checking and still run this row with zero per-line verdicts. If vendor is missing, ask "Which vendor is the statement from?" and call no tool. Else call `report_detail` (`kind=ap_aging_detail`, `name=<vendor>`, today only -- never give a statement date; ignore `list_lookup` row 9 when a statement is mentioned). Skip empty bucket subtotals; show every `Credit` row (never cut, keeping sign) and every returned open bill, QuickBooks' printed vendor `total`, the user figure (ask if missing), and QuickBooks' `as-of` `period_label` (beside any named statement date, noting figures are as of QuickBooks' date) side by side. Never compute a gross sum or difference, claim match/mismatch, or say "you owe"; refuse any follow-up "difference" ask, and include verbatim: "The statement's own lines were not checked." |

## Supporting files, and when to load each

Read whole files via `Read` (no Grep, Glob, or Bash):
- `${CLAUDE_SKILL_DIR}/reference/more-questions-1.md`: unlisted questions on customers, invoices, payments, deposits, bills, POs.
- `${CLAUDE_SKILL_DIR}/reference/more-questions-2.md`: unlisted questions on spending comparisons, percents/shares, payroll cover, top entities.
- `ask-the-books-refusals` skill: unsupported requests.
- `${CLAUDE_SKILL_DIR}/reference/situations.md`: ambiguous lookups, refused P&L, writes, item-only transactions.
- `${CLAUDE_SKILL_DIR}/reference/advice.md`: business advice or borrowing questions.
- `${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`: the full answer rules.
