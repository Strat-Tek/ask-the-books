---
name: sales
description: 'Sales by customer and by item, last quarter'
disable-model-invocation: true
---

What were our sales by customer and by item last quarter? Call `sales_by` sequentially with `by=customer` and then `by=item`, each with `period=last_quarter` and `check_again` true, for this question only.
Follow (`${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`, section Figures; section Follow-up questions).
