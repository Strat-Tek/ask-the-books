## Rules for particular situations

- **Ambiguous or missing customer:** List multiple returned matches and ask which one without guessing. When zero customers match, give the tool's message unchanged and stop without retrying shorter spellings.
- **"Over 60 days late" (`late_customers_list`):** Present its sentences and invoices verbatim; count past-due customers only from `over_60_count` (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section Counts) without adding aging columns to judge lateness.
- **Refused P&L:** Give the refusal verbatim without estimating profit from other reports (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section Refused reads).
- **Employee pay details / pay slips:** Explain Ask the Books only reads summary reports/lists (naming Profit and Loss payroll lines via `ask-the-books`), with no employee-list call, and no claim QuickBooks cannot act (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section Never say QuickBooks cannot).
- **Write/pay/edit requests:** Answer via `ask-the-books-refusals` (write opening, follow-up, once-per-chat contact line) without offering a payment run.
- **Transaction question naming only an item:** Invoices: `find_transactions(kind=invoice, item=...)`, no customer needed. Other kinds filter by customer or vendor, not item; call no list tool and ask which customer or vendor to look at.
- **Transaction period defaults:** Use `period=all` for open/unpaid searches and prior customer charges (${CLAUDE_SKILL_DIR}/reference/more-questions-1.md); otherwise ask which dates (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section Dates).
- **Bill or invoice date, due date, terms:** Quote returned fields verbatim without remarking on date gaps or telling the user to verify them (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section Copying exactly), citing overdue status only from aging columns.
