---
name: profit
description: 'Profit and loss, this month so far'
argument-hint: '[last_month | by_class | previous_year]'
disable-model-invocation: true
---

The word typed after the command: $ARGUMENTS
- nothing typed: What is our profit and loss so far this month? (`period=this_month_to_date`)
- last_month: What was our profit and loss last month? (`period=last_month`)
- by_class: Show our profit and loss by class for this month so far. (`period=this_month_to_date`, `view=by_class`)
- previous_year: Show our profit and loss for this month so far, compared with the same period last year. (`period=this_month_to_date`, `view=previous_year`)
Call `profit_and_loss` with the matching arguments above and `check_again` true, for this question only.
If the word is any other, say exactly: I did not recognise that. You can ask for last month, by class, or the previous year, or ask with nothing added for this month so far. and do nothing else.
Follow (`${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`, section Figures; section Follow-up questions).
