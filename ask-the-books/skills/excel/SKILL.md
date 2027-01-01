---
name: excel
description: 'Save the report on screen as an Excel file'
disable-model-invocation: true
---

Save the report you showed last in this conversation as an Excel file: call `save_report_as_excel` with that report's `source`, matching arguments, and two `summary_lines`, for this question only.
If you have not shown a report in this conversation, say exactly: There is nothing to save yet, because no report has been shown. and do nothing else.
Follow (`${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`, section Figures; section Notices, refusals and errors).
