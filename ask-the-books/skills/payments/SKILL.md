---
name: payments
description: 'Payments received from a customer'
argument-hint: '<customer name>'
disable-model-invocation: true
---

Show me the payments $ARGUMENTS has made. Call `find_transactions` with `kind=payment_received`, `customer` = $ARGUMENTS, `period=all`, and `check_again` true, for this question only.
If no customer name was typed after the command, say exactly: Tell me which customer's payments you want, for example Smith. and do nothing else.
Follow (`${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`, section Figures; section Follow-up questions).
