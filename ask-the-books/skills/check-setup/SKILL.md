---
name: check-setup
description: 'QuickBooks Desktop Enterprise: check whether Ask the Books is working with the company file open in QuickBooks on this computer. Use when the person asks "is it working", says QuickBooks is not answering, or asks to check their setup.'
allowed-tools: Read
---

# Check setup

Follow the shared answer rules for non-connected sessions and follow-up offers (`${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`, section No QuickBooks tool in the chat; section Follow-up questions).

1. Call `check_setup` with no arguments (sends at most one request to QuickBooks).
2. Output every sentence `check_setup` returned verbatim and in order (every PASS line and every NOT READY line) without shortening them or adding unstated advice.
3. If every check passes, state so in one sentence.

## If `check_setup` is not available

- Outside a local Code-tab session (Chat window or cloud session), give only the non-Code-tab message (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section No QuickBooks tool in the chat).
- In a local Code-tab session when QuickBooks tools are absent, say: "Ask the Books is not running in this chat. Type Set up Ask the Books to get the steps to fix it, or follow the read-me's Troubleshooting notes under Using Ask the Books (It does not start). If that does not help, give whoever looks after your computers the read-me's Under the hood section."

## Next question (examples)

End a passing setup check with a fitting follow-up worded yourself; the row below is an example (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section Follow-up questions).

| The answer you gave | Example question | On yes, one call |
|---|---|---|
| A setup check where every line is PASS and no line is NOT READY (`check_setup`) | "Want me to check who owes us money?" | `who_owes_us` with no other arguments. A check with a NOT READY line prints no question. |

## Supporting files, and when to load each

- `${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`: the full answer rules for setup checks.
