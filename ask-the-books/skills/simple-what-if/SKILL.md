---
name: simple-what-if
description: 'Simple what-if questions from QuickBooks figures already shown (profit and sales, bank balances, bills, who owes us and who we owe, deposits, late invoices, and transactions) in the open QuickBooks Desktop Enterprise company file: a figure that changes, a monthly cost that rises, the sales needed to cover a new monthly cost, a quarter like last year, a percent change, a percent of a figure the person gave, gross margin, a share of sales or income, and one customer''s share of sales.'
allowed-tools: Read
---

# Simple what-if

Before the first answer in a chat, read `${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md` whole (the full answer rules). Answers the simple what-if kinds in `${CLAUDE_SKILL_DIR}/reference/kinds-and-rules.md` from QuickBooks reports and `calculate` in exact decimals. Follow the answer rules (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section Heading; section Figures; section Dates; section Notices, refusals and errors; section Follow-up questions).

## The written guards

1. **State assumptions.** Before reading QuickBooks, ask once for any missing amount, percent, period, or whether COGS moves with sales; state the chosen assumption in one sentence before results (`"Costs stay the same, as you said."`), marking user-supplied figures as `person`; a `total` or `left_after_paying` result takes no assumption sentence (step 6).
2. **Show each step.** Send all steps in one `calculate` call and show inputs, steps, and results without mental arithmetic; a `total` or `left_after_paying` result shows no inputs or steps (step 6).
3. **Check that the parts add up.** Divide shares by QuickBooks' own total rather than a partial row sum; beside QuickBooks' total, show returned lines without claiming a cut list equals the whole.
4. **Label a projection.** Include the tool's label sentence verbatim when it gives one (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section Notices, refusals and errors) without calling the result a QuickBooks figure or forecast. A `total` or `left_after_paying` result is not a projection: add no label, estimate, caution or "worked out by" line to it.
5. **Never fill a gap with a guess.** Name any missing line and stop without inventing 0.00 or swapping periods.

## Exact sequence

1. Match the kind in `${CLAUDE_SKILL_DIR}/reference/kinds-and-rules.md`. Holding off or delaying paying a vendor, or one of its bills, for a time is a stated change and never a cash outlook: use the further rule "Holding off or delaying a payment", even when the refusal skill is already loaded. For a pure forecast with no specified change, load `ask-the-books-refusals` ("A forecast or projection"); cash left after paying named or overdue bills is not a forecast (kind "Cash left after paying named bills"). Cash on a later date, a future period's figures and when customers will pay stay forecasts even when the question also states a change. For one item's share of total sales, read `sales_by` (`by=item`) and quote QuickBooks' own `"% of Sales"` column without calling `calculate`; only for share of income, call `calculate` (`share_of` against `profit_and_loss` `Total Income`) and label it as share of income.
2. Ask once for missing parameters (guard 1). Map named quarters/seasons to QuickBooks period words (`last_quarter`), or ask for explicit dates without inventing dates or examples. **A what-if on a quarter of last year** ("the same quarter last year", "last year's third quarter"): do not ask for its dates, QuickBooks' own dates give them. Read `profit_and_loss` with `period=this_quarter_to_date` for the same quarter, or `period=last_year` for a numbered one; the dates it returns show the month in which QuickBooks' quarter or fiscal year starts. Then read that whole quarter of last year, all three months, with `from_date` and `to_date`, and say its dates in the answer.
3. Use QuickBooks figures already shown in this chat (period rules in `${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`, section Dates). Read any missing report first (bank total from `what_were_worth`; cold item sales from `sales_by(by=item)`, not `list_lookup`).
4. Call `which_company_is_open`, then `calculate` once using exact returned labels (step 5 allows the only further calls) (e.g., `"Total sales"`, `"Total"`, or returned total label).
5. On refusal, return the tool sentence verbatim (`${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`, section Notices, refusals and errors), unless its `notes_for_claude` says what to change: do that and call `calculate` again, at most twice, and show a refusal only when the last call fails too. When a successful result holds `notes_for_claude`, do what it says before you answer.
6. For a `total` or `left_after_paying` result, reply with the kind's sentence, its notices, the left-out lines (`kinds-and-rules.md`, Further rules) and the follow-ups named at the end of this list, and nothing else from this step; otherwise reply in order: heading, assumption sentence, `calculate` inputs/steps/results with label sentences, sources and omitted-item disclosures (bills window (seven-day default unless pay day or days named, 30 days on payroll unless a day of the month is named), A/P total if shown, no Payroll Liabilities stand-in), and up to three follow-ups worded yourself (using `calculate` note rows as examples; use only names QuickBooks returned and periods it can read, with no number or date of your own or sales copy, rank best match first, and skip empty-report row asks, declined offers, or reads already shown in this chat for that period). For an item price rise, clarify sales reflect same quantity; quote printed `compare_periods` / `previous_year` changes cleanly without double-stacking.

Special cases before calling tools:

- **Sales needed to cover a cost:** if COGS is absent on P&L, say `"The profit and loss for this period shows no cost of goods sold, so it gives no gross margin to work from, and I did not work out this what-if."` and stop; if Gross Profit or Total Income <= `0.00`, say `"The gross profit for this period is zero or below, so this what-if cannot be worked out from it."` and stop.
- **Percent change in company sales (no customer/item):** read `profit_and_loss` for both periods and send `Total Income`.
- **Percent change with one earlier period named ("from last year", "from last quarter", "from last month"):** pair with the matching to-date period (`last_year` + `this_year_to_date`, `last_quarter` + `this_quarter_to_date`, `last_month` + `this_month_to_date`), using `Net Income` for profit and `Total Income` for sales, and precede results with `"I compared {earlier period label} with {later period label}."` (give refusals verbatim; `${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`, section Notices, refusals and errors).
- **Percent of a figure the person typed:** call only `calculate` once with raw digits (`unit="money"`) first and percent (`unit="percent"`) second to `percent_of` (`purpose="what_if"`); send non-numeric input raw so its refusal runs verbatim (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section Notices, refusals and errors).
- **A hire:** pick monthly-cost or sales-needed kind; set `is_hire=true` only for people/wages/salaries (quoting its payroll-tax/benefits sentence verbatim) and `false` for non-hire costs without inventing taxes/benefits.
- **One item's share of total sales:** follow step 1 above (quote `"% of Sales"` without `calculate`).
- **A missing line:** name the absent line and stop (guard 5).

## Supporting files, and when to load each

- `${CLAUDE_SKILL_DIR}/reference/kinds-and-rules.md`: kinds, inputs, steps, and further rules; load at step 1.
- `${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`: the full answer rules for simple what-ifs.
