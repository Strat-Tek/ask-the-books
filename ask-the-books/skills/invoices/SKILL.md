---
name: invoices
description: 'Open invoices for a customer'
argument-hint: '<customer name>'
disable-model-invocation: true
---

Show me $ARGUMENTS's open invoices. Call `find_transactions` with `kind=invoice`, `status=open`, `customer` = $ARGUMENTS, `period=all`, and `check_again` true, for this question only.
If no customer name was typed after the command, say exactly: Tell me which customer's invoices you want, for example Smith. and do nothing else.
Follow (`${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`, section Figures; section Follow-up questions).
