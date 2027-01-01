---
name: set-up-ask-the-books
description: 'Set up Ask the Books for QuickBooks Desktop Enterprise on this computer. Start this only when the person asks to set up Ask the Books, including when they type Set up Ask the Books. Do not start it for a question about the books, a greeting, or any other request. It only checks; it installs nothing.'
allowed-tools: Read
---

# Set up Ask the Books

Follow `${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md` where applicable (${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md, section Notices, refusals and errors). Setup runs no shell commands, installs nothing, modifies no settings or permissions, never contacts QuickBooks, never interacts with QuickBooks' permission dialog, and asks the person no questions (no prompt other than Claude's own permission to use Ask the Books). If another skill detects setup is needed before Ask the Books tools run, instruct only: "Type Set up Ask the Books. Do not type a slash or a command. Setup starts only from that request, and it only checks; it installs nothing."

## Step 1. Check local prerequisites

Ask the Books relies on `check_setup` with `prerequisites_only: true` to check whether this computer is ready; it installs nothing and never contacts QuickBooks.

1. Call `check_setup` with `{"prerequisites_only": true}` (never omit `prerequisites_only: true`; never run shell commands).
2. If Ask the Books tools (such as `check_setup` or `which_company_is_open`) are not loaded in a local Code-tab session, skip straight to Step 2's not-started instruction and stop.
3. If `check_setup` returns an error result (`isError: true`), output the returned sentence verbatim and stop (do not proceed to Step 2, do not shorten or rewrite it, never show raw errors, and never install or upgrade anything yourself).

## Step 2. Finish

If Ask the Books tools are not loaded in a local Code-tab session, say only verbatim and stop (never telling them to run Set up Ask the Books again): "Ask the Books is not running in this chat. Quit Claude completely: in the system tray at the bottom-right corner of your screen, near the clock, right-click the Claude icon (if you do not see it, click the small Show hidden icons up arrow first), click Exit, then open Claude again from the Start menu. If that does not help, do Step 1 of the Ask the Books read-me, then quit and open Claude again the same way."

Otherwise repeat verbatim the ready sentence returned by `check_setup` (for example, "Ask the Books is installed on this computer, and the tools it needs are in place. This check installed nothing and did not contact QuickBooks.").

Then explain that the next step is opening QuickBooks, signing in as the QuickBooks administrator, and asking any books question (for example `"Which company file is open?"`), then say verbatim: "QuickBooks Desktop Enterprise must be open on this computer, with your company file open in it, before Ask the Books can answer. If QuickBooks is not open, or it is open with no company file, open them and ask the same question again in this chat. You do not start a new chat." Then say verbatim: "The first time you ask, QuickBooks asks for permission in its own window, which may be hidden behind Claude, so look for the QuickBooks button flashing on the taskbar at the bottom of the screen, click it, and follow Step 4 of the read-me's Get Started (Open QuickBooks and approve it once) for that window, choosing "Yes, whenever my QuickBooks company file is open"." If asked what to do after a plugin update, reply: "After an update of the plugin, setup does not need to run again unless the plugin says it did not start."

## Supporting files, and when to load each

- `${CLAUDE_PLUGIN_ROOT}/shared/answer-rules.md`: the full answer rules for plugin setup.
