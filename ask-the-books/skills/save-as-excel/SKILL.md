---
name: save-as-excel
description: 'QuickBooks Desktop Enterprise: save a report or list from the open company file as an Excel workbook opened on this computer. Use when the person says save this as Excel, export to Excel, or asks for a spreadsheet of a report such as unpaid invoices.'
allowed-tools: Read
---

# Save as Excel

Writes one tidy `.xlsx` file on this computer without uploading anything. Follow the heading and notices rules in `${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md` (`${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`, section Heading; section Notices, refusals and errors).

## Steps

1. Confirm the underlying data tool ran with the exact requested arguments (calling it now if not already just shown), except for whole-company unpaid/open invoices (`kind=invoice`, `status=unpaid` or `open`, `period=all`, no customer, no dates): do not call `find_transactions` first, because `save_report_as_excel` reads QuickBooks' Open Invoices report directly (using prior rows if already shown, or reading fresh otherwise). Call `which_company_is_open` first if the company is not yet known.
2. Draft two `summary_lines` (each at most 200 characters, using only numbers returned by the tool): line 1 names the company, report, and period; line 2 states the headline figure as QuickBooks returned it (or for the whole-company unpaid-invoices exception in both shown and unshown cases, `"The unpaid invoices as QuickBooks lists them."` with no figure or count).
3. Call `save_report_as_excel` once with `source`, matching arguments, and `summary_lines` (for whole-company open invoices, always follow `save_report_as_excel`'s description for sending `find_transactions` with `kind=invoice`, `status=unpaid`, `period=all`).
4. Give the tool's output sentence verbatim in your reply, including any full folder and file path returned for a Downloads save.

## Rules

- **"The A/R aging report" asked for by name is `who_owes_us` for every customer,** also after the late customers list. "A/R Aging Summary, late customers" is the late customers list. "Save that" is the list shown last.
- **Never put row counts or "first" in `summary_lines`:** the save tool reads the full count and puts it in `notices` (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section Notices, refusals and errors). Never describe sheet columns in `summary_lines`, as export columns can differ from chat columns.
- **After the Monday roundup, "save that" means one part:** ask which part to export and save only that part.
- **A pack or multiple reports in one workbook** ("monthly report pack", "accountant pack", "put P&L, balance sheet, and aging in one file"): load `ask-the-books-refusals` and answer from its "Several reports in one workbook" row.
- **A save of what changed since a date** ("customers who changed last week"): load `ask-the-books-refusals` and answer from its "What changed in the books" row.
- **One file per ask:** if asked for several separate files in one turn, export only the first and note the others can be saved one at a time.
- **No folder prompt by default:** call `save_report_as_excel` without `folder`; it opens in Excel as a new unsaved workbook for the person to keep with Save As (unless Excel cannot open, in which case it writes to Downloads and gives the full path - never claim Downloads is protected or exempt from folder protection, and give any permission-block sentence unchanged). Even if the person names a folder, pass no `folder` argument, quote `"Use Save As in Excel to keep it and to choose where it goes"` unchanged, and never choose, remember, or list folders.
- **Quote the status line in chat itself** (never only in a recap or button box), refuse nothing silently if a data read was refused/limited (save no empty file), and never say the file was uploaded, sent, or shared.

## Supporting files, and when to load each

- `${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`: the full answer rules for Excel exports.
