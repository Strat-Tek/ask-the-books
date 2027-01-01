---
name: purchaseorders
description: 'Open purchase orders'
disable-model-invocation: true
---

Which purchase orders are still open? Call `find_transactions` with `kind=purchase_order`, `status=open`, `period=all`, and `check_again` true, for this question only.
Follow (`${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`, section Figures; section Follow-up questions).
