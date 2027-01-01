---
name: customer
description: 'A customer: balance, terms, contact'
argument-hint: '<customer name>'
disable-model-invocation: true
---

Look up the customer $ARGUMENTS. Call `look_up_customer` with `name` = $ARGUMENTS and `check_again` true, for this question only.
If no customer name was typed after the command, say exactly: Tell me which customer, for example Smith. and do nothing else.
Follow (`${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`, section Figures).
