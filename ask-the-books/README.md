<h1 align="center"><img src="assets/icon.svg" alt="Ask the Books icon" width="28"> Ask the Books™ for QuickBooks Desktop Enterprise</h1>

<p align="center"><b>Claude, Anthropic's AI, can already talk to QuickBooks Online. Now it can talk to QuickBooks Desktop Enterprise too!</b></p>

<p align="center"><i>No QuickBooks customer left behind.</i></p>

<p align="center"><a href="#get-started"><b>Get started</b></a> &nbsp;|&nbsp; Free &nbsp;|&nbsp; Your company file stays on your own computer or office network</p>

## Why Ask the Books?

You may have heard that Claude can now connect to QuickBooks Online. That inspired us. We believe no QuickBooks customer should be left behind in the AI era, so we built **Ask the Books™** for QuickBooks Desktop Enterprise.

**So, if you could talk to QuickBooks about your company's finances, what would you ask?**

Go ahead and ask. Type your question in plain English in the Claude desktop app, and Ask the Books answers from the QuickBooks Desktop Enterprise company file that is open on your Windows computer.

> "Who owes us money?"
>
> "What bills do we have to pay this week, and how much cash do we have?"
>
> "What was our profit last month?"
>
> "Which customers had the largest sales last quarter?"
>
> "What are our top ten selling products and services this month?"


## Overview

**What you get**

- **Fast answers, not reports.** Ask in plain words instead of hunting through report menus.
- **See the details.** Ask about a customer or vendor in the answer, and Claude shows their open invoices or bills.
- **Keep QuickBooks on-site, and put AI to work on it.** Your QuickBooks Desktop Enterprise and its company file stay right where they are, and now Claude works with them.
- **Straight into Excel.** Click Open in Excel in the side panel, or ask Claude, and the report on screen opens in Excel with QuickBooks' figures already filled in, ready to work on. Use Save As in Excel to keep it. The Excel file of the late customers list has a sheet with each late invoice and its days late.
- **Try a decision before you make it.** Ask "what if" and Claude works it out from the figures it just read and the numbers you give it.

**How it works**

1. You ask a plain question about your QuickBooks data in the Claude desktop app.
2. Ask the Books, running on your computer, reads what it needs from QuickBooks. QuickBooks gives it read-only access.
3. Claude answers in plain words. A report, a full list, or one invoice, bill, estimate, order, payment or deposit also opens in a side panel with buttons for next steps, such as Open in Excel. After an answer that has nothing to show there, such as a balance or a calculation, the panel keeps the earlier report and says so. One click on a next-step button sends its request to Claude. If Excel is not on the computer, the file goes to your Downloads folder.
4. You keep the conversation going: talk through the figures with Claude and ask follow-up questions to dig deeper. After an answer, Claude suggests up to three follow-up questions. In the desktop app, click one above the message box to ask it, or ask something else.



**Built to be safe with your books**

- **Your company file stays on your own computer or office network.** Your questions, and just the QuickBooks information needed to answer them, are sent to your Claude account at Anthropic.
- **Each person sees only what QuickBooks lets them see.** QuickBooks continues to manage every user's permissions. Ask the Books shows each person only what their own QuickBooks sign-in is allowed to see.
- **You stay in charge of the numbers.** A money figure in an answer is one QuickBooks returned, one Ask the Books worked out, or one you gave. All outputs should be reviewed by you (and where appropriate, a qualified professional) before use. Have a qualified financial professional review them before use in financial reporting, tax or regulatory filings, or audit documentation.
- **This plugin is a mod: it loads its own code inside Claude Code.** To turn it off, click Plugins in the left sidebar of the Claude app and disable or remove Ask the Books for QuickBooks Desktop Enterprise.

Ask the Books assists with your bookkeeping questions but does not provide financial, tax, legal, investment, or lending advice.

## Get Started

Five steps. You install two free programs, type a few short phrases, and click a few buttons. Would you like a hand? Early adopters may be eligible for help with the install: see [Talk to us](#talk-to-us).

**You need:**

1. **QuickBooks Desktop Enterprise 2024, release R18 or later**, 64-bit, US, in US dollars. QuickBooks Pro and Premier are not supported. Multicurrency has not been tested in this version. If you use it, check the figures in QuickBooks.
2. **Windows 11**, 64-bit (x64).
3. **The Claude desktop app, on a paid Claude plan** (Pro, Max, Ultra, Team, or Enterprise). On a Team or Enterprise plan, the organization's owner may have to allow the plugin.
4. **The internet, for the first start.**
5. **The QuickBooks administrator, for a few minutes,** to approve Ask the Books once for each company file (Step 4).

**Just looking?** Try it on one of QuickBooks' sample companies first: in QuickBooks choose File, then Close Company, then Open a sample file.

**Does an IT company manage this computer?** Give them [Under the hood](#under-the-hood) and the Troubleshooting notes under [Using Ask the Books](#using-ask-the-books) first.

### Step 1. Before you add the plugin: install uv and 64-bit Python 3.15 (one time)

This is a prerequisite: a one-time step that gets your computer ready before you add Ask the Books in Step 2.

[uv](https://docs.astral.sh/uv/) is a free, extremely fast Python package manager from Astral, now part of OpenAI, and its Windows program is digitally signed by OpenAI. Ask the Books uses uv to put its libraries into a private folder, using the 64-bit Python 3.15 you install here.

1. Install uv from Astral's install page (https://docs.astral.sh/uv/getting-started/installation/), or open the Start menu, type Terminal, press Enter, and paste:

    ```
    winget install --id=astral-sh.uv -e
    ```

    Press Enter to run it. If it asks you to agree to terms, type Y and press Enter. If Windows asks for permission, allow it.
2. On python.org (https://www.python.org/downloads/windows/), find the newest Python 3.15 release, download its Windows installer (64-bit), not the Python install manager at the top of the page, and run it. On its first window, tick 'Add python.exe to PATH' before you click Install.
3. Quit Claude completely, then open it again. Closing the window with the X is not enough: in the system tray at the bottom-right corner of your screen, near the clock, right-click the Claude icon (if you do not see it, click the small Show hidden icons up arrow first), click Exit, then open Claude again from the Start menu.

Keep Python 3.15 installed after this step: see Python on this computer under Using Ask the Books.

### Step 2. Add Ask the Books in Claude

1. In the Claude app, click Plugins in the left sidebar.
2. Find Ask the Books for QuickBooks Desktop Enterprise, select it, and click Add. If the clicks look different, Anthropic's current steps are at https://support.claude.com/en/articles/13837440-use-plugins-in-claude
3. If Claude says the plugin may include components that run code, choose Continue.
4. If Claude says Restart to apply changes, quit Claude completely and open it again, as in Step 1.

### Step 3. Say "set up Ask the Books"

1. Click the Code icon at the top of the left sidebar (the Claude icon beside it does not run Ask the Books) and start a new session. You do not need to pick a folder.
2. Check that the button under the message box says Local, which means this computer. If it says something else, click it and choose Local.
3. Say: `set up Ask the Books`

Setup checks whether this computer is ready for Ask the Books. It asks QuickBooks for nothing, installs nothing and runs no commands, with no prompt other than Claude's own permission to use Ask the Books if Claude asks.

The first time, Ask the Books gets itself ready before it answers. While it does, Claude may show "Ask the Books is being prepared." If Claude asks you to wait, ask again shortly.

### Step 4. Open QuickBooks and approve it once

QuickBooks' windows, wording, and buttons can vary by version, update, or computer settings.

1. Open QuickBooks, sign in as the QuickBooks administrator, and open your company file. If QuickBooks is already open, click its button on the taskbar, not the pinned QuickBooks icon, which starts a second QuickBooks.
2. In the same Code session you started in Step 3, type "Which company file is open?" and send it. This first question makes QuickBooks ask for your permission.
3. QuickBooks shows its own permission window, Application permission. It may open behind Claude, and QuickBooks' button on the taskbar may flash. Click the QuickBooks button that has a line under it, for the window that already has your company file. Do not click the pinned icon. If QuickBooks shows another message first, answer or close it, then ask your question again.
    1. Check that the program name is Ask the Books. If it is different, stop.
    2. Click the round button "Yes, whenever my QuickBooks company file is open".
       If QuickBooks has pre-selected "Yes, but ask me every time", change it, because that selection can cause QuickBooks to ask you again each time you open the file.
    3. If QuickBooks shows a personal-data box, leave it unticked.
    4. If there is a box near the bottom to type yes in, click into it and type yes yourself.
       If the box does not accept typing, or the letters move the round buttons instead, click the blue link "Learn more about permissions of applications that integrates with QuickBooks". A web page may open: leave it open. Go back to QuickBooks with its taskbar button, click into the box and type yes.
    5. Check that "Yes, whenever my QuickBooks company file is open" is still chosen, then click Continue.
    6. On the next window, Application permission confirmation, click Confirm.

    If the window closes before you answer, ask your question again.
4. If you use more than one company file, open each one in QuickBooks one at a time, signed in as the QuickBooks administrator, and repeat steps 2 and 3 in a Code session set to Local. QuickBooks asks once for each file.

The confirmation window says "to access and modify". Those are QuickBooks' own words. Under Permissions given it says "Read QuickBooks data".

After an update, QuickBooks may show this window once more. The QuickBooks administrator answers it the same way.

### Step 5. Ask away

Ask your first real question. "Who owes us money?" is a good one. We recommend Claude Opus 5.6 or greater for the best results and the most accurate answers. Opus 5.6 is the model we test Ask the Books with. You can see and change the model in the model picker under the message box.

From now on, just keep QuickBooks and your company file open when you ask.

## Using Ask the Books

Ask the way you would ask your bookkeeper: who owes you, who you owe, bills due, profit, sales by customer, late customers, low stock, and how a figure changed from one period to the next. On a whole-month profit report, the side panel also offers Compare with the month before and What changed the most.

Ask the Books updates itself. A new version reaches your Claude account on its own.

<details>
<summary><b>Python on this computer</b></summary>

**Keep Python 3.15 installed.** Ask the Books uses Python 3.15. You can install a newer Python beside it; Windows keeps several versions side by side, so there is no need to remove 3.15. If you remove Python 3.15, Ask the Books stops until Python 3.15 is installed again. Updates to Python 3.15 bring its bug and security fixes and do not require a new Ask the Books.

Ask the Books does not install or update Python. Updating Python 3.15 is up to you, as for any other program on the computer, and the optional step below does it. After Python 3.15 is updated, QuickBooks may ask the QuickBooks administrator to approve Ask the Books again. If it does, follow Step 4 under Get Started.

**Optional: update Python 3.15.** To get the latest bug and security fixes for Python 3.15, open https://www.python.org/downloads/windows/, find the newest Python 3.15 release, download its Windows installer (64-bit) and run it.

After the update, QuickBooks may ask the QuickBooks administrator to approve Ask the Books again, as described above.

**A future version may need a newer Python.** A later version of Ask the Books may need a newer Python than 3.15. If it does, Ask the Books tells you which version when you ask a question, and this read-me tells you how to install it. You install it once, then quit Claude completely and open it again. QuickBooks may then ask the QuickBooks administrator to approve Ask the Books again: follow Step 4 under Get Started.

</details>

<details>
<summary><b>Shortcuts for common questions</b></summary>

Want a common answer in one step? Type a shortcut. Plain questions work just as well. Each shortcut's full name starts with `ask-the-books:`, for example `/ask-the-books:owed`. You can type just a slash and the start of the name, such as `/owed`, then pick it from the list and send it. To see them all at a glance, type `/ask-the-books` and the list shows every one.

| Shortcut | To see |
|---|---|
| `/ask-the-books:owed` | Everyone who owes us, by age (A/R aging) |
| `/ask-the-books:overdue` | Every customer who is late paying us |
| `/ask-the-books:payables` | Everyone we owe, by age (A/P aging) |
| `/ask-the-books:billsdue` | Bills to pay in the next seven days |
| `/ask-the-books:profit` | Profit and loss, this month so far |
| `/ask-the-books:sales` | Sales by customer and by item, last quarter |
| `/ask-the-books:expenses` | Expenses by vendor, last quarter |
| `/ask-the-books:worth` | Balance sheet: what we own and owe |
| `/ask-the-books:jobs` | Which jobs are profitable |
| `/ask-the-books:purchaseorders` | Open purchase orders |
| `/ask-the-books:customer`, then a customer's name | A customer: balance, terms, contact |
| `/ask-the-books:invoices`, then a customer's name | Open invoices for a customer |
| `/ask-the-books:payments`, then a customer's name | Payments received from a customer |
| `/ask-the-books:roundup` | Cash in the bank, sales this month so far compared with the same days last month, who owes you with invoices over 30 days overdue, who you owe, and one thing to act on, in one answer |
| `/ask-the-books:excel`, after a report is on screen | Save the report on screen as an Excel file |
| `/ask-the-books:company` | Which QuickBooks company is open |
| `/ask-the-books:books-check` | Check that QuickBooks and this plugin are working |

</details>

<details>
<summary><b>Troubleshooting</b></summary>

- **It does not start.** Quit Claude completely (Exit from the Claude icon in the system tray, as in Step 1), open it again, and ask again. If uv is missing or too old, the setup check gives you the one line to paste. If Ask the Books says it needs the 64-bit Python 3.15, install 64-bit Python 3.15 from python.org with 'Add python.exe to PATH' ticked (see Step 1), then quit Claude completely and open it again.
- **Ask the Books says it could not download the libraries it needs.** It needs the internet the first time it starts, and after an update that changes its libraries. Connect the computer to the internet, then quit Claude completely and open it again; Ask the Books tries again then. On an office network with a firewall or web filter, allow files.pythonhosted.org, the Python Package Index site that the libraries come from (see Downloads under Under the hood).
- **"Ask the Books could not connect to QuickBooks."** QuickBooks is waiting for you to answer its permission window: answer it, then ask again. If QuickBooks is not responding, close it, open the company file again, and ask again.
- **QuickBooks asks for approval every time.** In its permission window, choose "Yes, whenever my QuickBooks company file is open".
- **Every answer says QuickBooks refused the request for a reason it has not seen before.** QuickBooks may be open twice. Quit Claude, close every QuickBooks window, open QuickBooks once with your file, then open Claude. Open Claude normally, not with "Run as administrator", which can start a second QuickBooks.
- **Security software says it blocked python.exe, uv.exe or the first start.** Allow it from the software's own record, or allow these for that Windows user: the python.exe of the Python on this computer; uv.exe; the folder under `%USERPROFILE%\.claude\plugins\data` whose name starts with `ask-the-books-` (it appears after the first start); uv's download cache, `%LOCALAPPDATA%\uv\cache`; and explorer.exe and tasklist.exe, which Ask the Books uses to open Excel files and to check that QuickBooks is running.
- **QuickBooks says the company file cannot be closed because Ask the Books is using it.** Quit Claude with Exit from the Claude icon in the system tray (as in Step 1), and check that the icon is gone, then close QuickBooks.
- **Another Windows user, or another computer.** Each one does Step 1 and adds Ask the Books once, and the QuickBooks administrator may need to approve it there too. Ask the Books works in single-user and multi-user mode.

</details>

<details>
<summary><b>Known knowns and known unknowns</b></summary>

Known knowns:
- Ask the Books works with one company file at a time: the one open in QuickBooks.
- It only reads. Entries and changes are yours to make in QuickBooks.

Known unknowns:
- Very long lists. In this version, reports and lists with thousands of lines are better suited to QuickBooks' own reports.

Found an unknown unknown? Tell us: AsktheBooks@strattek.com.

</details>

<details>
<summary><b>Removing Ask the Books</b></summary>

If several computers have Ask the Books, do steps 1 to 3 on each one. Step 4 is optional and is normally done once for each company file.

1. In the Claude app, remove the plugin Ask the Books for QuickBooks Desktop Enterprise, then quit Claude completely. Claude may leave the plugin's data folder behind; step 2 removes it. The folder holds Ask the Books' private copy of its libraries, its status files and its logs.
2. In File Explorer, turn on View, Show, Hidden items. Open your user folder (type %USERPROFILE% in File Explorer's address bar and press Enter), open .claude, plugins, data, and delete any folder whose name starts with ask-the-books- that is still there. Go back to the plugins folder, open store, and delete any file whose name starts with ask-the-books_ that is still there. That file is the side panel program's diagnostics log. Go back to your user folder, open AppData, Local, Temp, and delete ask-the-books-excel if it is there.
3. Optional: uninstall Python 3.15 (and Python Launcher, if listed in Windows Installed apps) and uv, which you installed in Step 1, and delete uv's folders under AppData, Local and AppData, Roaming. Other programs on the computer may use Python 3.15 or uv, so remove them only if nothing else needs them.
4. Optional. QuickBooks may keep Ask the Books in its list of approved programs after you remove it. You can leave it there; a later reinstall may then skip the permission window. To remove it: everyone closes the company file; on the computer that holds it (or, if QuickBooks itself is not installed there, on a computer that has it), sign in as the QuickBooks administrator, open the file, switch to single-user mode, remove Ask the Books under Edit, Preferences, Integrated Applications, Company Preferences, and switch back to multi-user mode. QuickBooks' steps and windows may differ or change.

Saved Excel files stay where you saved them.

</details>

## Under the hood

For the curious, for IT, and for anyone who would like to build on Ask the Books.

- **The plugin.** The single package you add in the Claude desktop app, described by `.claude-plugin/plugin.json`.
- **Skills.** 26 plain-English instruction files in `skills/` that Claude follows for QuickBooks questions: 9 full skills, plus the 17 shortcuts you can start by typing a slash.
- **The connector.** A Python program in `src/qbd_server/` that runs on your computer as a local MCP server (MCP is the standard way Claude connects to other software); the Claude app lists it as ask-the-books. It gives Claude 20 tools: 17 that read from QuickBooks, one that checks setup, one that works out figures already read, and one that opens a report in Excel.
- **The link to QuickBooks.** The connector talks to QuickBooks Desktop Enterprise through QuickBooks' own connection on the same computer, and asks only to read.
- **The status line and side panel program.** `hooks/register.js` draws the line above the box where you type, a card of follow-up questions above the message box in the desktop app, and the report panel with its buttons beside the chat. This is everything it does:
    - **What it writes.** Its diagnostics log, which it keeps in the plugin's private storage in Claude (what the log holds is under Privacy and security). It is a log only, and nothing runs it or takes instructions from it. When it starts, it reads its earlier log lines back from that storage, so the log keeps them when Claude is closed and opened again.
    - **Which command it runs, and when.** None directly. If Ask the Books is not connected and its private Python folder is missing, the line above the box where you type says "Ask the Books is not set up on this computer yet." It does not tell you to type anything. To fix it, make sure Step 1 of this read-me is done and the computer is connected to the internet, then quit Claude completely and open it again. If the line is still there, follow the Troubleshooting notes under Using Ask the Books, or write to AsktheBooks@strattek.com.
    - **What it does with Claude's tool calls.** It watches Ask the Books' own tool calls to show and clear its waiting lines, such as "Ask the Books is waiting for QuickBooks.", to show "Read from QuickBooks by Ask the Books." after a data tool returns, to show the connected line when a result names the company, to remember figures from the result for the turn check, and to open the report panel and draw its buttons. While Claude is waiting for you to answer a permission question, for any tool, it hides those lines. It never approves, denies or changes a call.
    - **What it adds to Claude's request.** Nothing. It passes your prompt through unchanged and does not add to or change your request or any of Claude's tool calls.
    - **What it adds to Claude's reply.** Nothing. It never adds to or rewrites Claude's answer. Any calculator notice that Claude left out is shown only in the status line above the typing box, not added to Claude's reply. It reads the end of the finished answer to draw the follow-up card, and it watches for the answer to clear its waiting line.
    - **Which tool it runs itself.** None.
    - **What it sends, and where.** It makes no internet connection of its own and calls none of Ask the Books' tools.
    - **What it sends as if you had typed it.** Only what you click. Open in Excel and the next-step buttons in the side panel each send a short request, which you see in the chat. A row above the message box sends the question written on it, word for word. What you click goes to Claude in your chat, the same way as a message you type. Ask the Books sends it nowhere else. Claude wrote that question in its answer, and it can name a customer, vendor, item or account from your books. Nothing is sent without your click. On a narrow window, the side panel program also draws one button, Show the report, above the box where you type. That button opens the side panel and sends nothing. The buttons that show earlier or later lines or columns of a report, or that open a document's line items, invoices, or amounts inside the panel (such as 3 items >, < Back, Prev, Next, 2 invoices >, and 3 amounts >), only change what is shown in the panel and send nothing. Claude no longer asks in the chat whether to save a report as an Excel file after it shows one, because the panel's Open in Excel button does that. You can still ask in words, or type /ask-the-books:excel.
    - **What it checks in your messages.** When you send a message, it watches the prompt.submit event on your computer (separate from the button click call that sends a request when you click a button or follow-up row) only to clear earlier status lines and the follow-up card, start its waiting and timing clocks, check connection retries, tell whether the question is about your books, and log basic metadata. It keeps none of your words, changes nothing in your prompt, and sends nothing anywhere. It also checks the finished answer in memory for the status line and follow-up card.
    - **What it reads from the message box.** Nothing while you type; it checks a message only after you send it.
    - **Which settings it reads.** The plugin's data folder and Claude's MCP_TIMEOUT setting. Neither is a password or a key. It also reads the plugin's own `uv.lock` file and the small status file of the preparing step, to tell whether Ask the Books is ready.
- **Start-up.** Ask the Books starts in two parts, so that the part Claude talks to never waits on a download. Claude gives a program it starts a short time to answer (30 seconds unless the MCP_TIMEOUT setting says otherwise), and marks it as failed if it does not.
    - **The part that answers Claude.** Claude starts one small file, `launch.py`, with the Python on this computer. It answers Claude at once, every time, and installs nothing. When the private copy of the libraries is ready, it starts the connector from that copy and passes messages between Claude and the connector. Until then it answers each question with a plain sentence saying Ask the Books is still being prepared and nothing in QuickBooks was read.
    - **What the connector runs.** The connector checks with tasklist that QuickBooks is running before it connects. Excel files open through explorer.exe.
    - **The part that installs.** Each time Claude opens a session, a second small file, `hooks/prepare_env.py`, checks whether this version's libraries are already in place. That file only gets the libraries ready: it does not open QuickBooks, reads none of your books and sends none of your data. Only when they are not, it has uv install the exact libraries listed in `uv.lock` (the official MCP library, pywin32, openpyxl, jsonschema and the libraries they need) into the plugin's data folder. To find the Python 3.15 to install them for, it looks first at the Python an earlier private copy was made with, if there is one, then at the Python that Claude started it with, then at the Python entries in the Windows registry, and only if neither finds a suitable one does it ask the Windows Python launcher, `py.exe`, if this computer has it. While it works, Claude may show "Ask the Books is being prepared." It takes longer the first time and after an update that changes `uv.lock`, because the libraries are downloaded then. When it runs uv, it gives uv only the computer settings uv needs for this, such as PATH, the Windows and user folders, and the certificate settings SSL_CERT_FILE and SSL_CERT_DIR. Other uv or pip settings made for every program on the computer, such as a private package source, do not reach uv.
    - **One copy.** Only one private copy is kept. After an update, the new copy is built beside the old one, and the old one is removed once the new one is ready, or at a later start if Windows still has one of its files in use.
    - **What the preparing step leaves alone.** It prints nothing and adds nothing to your chat. It keeps its own notes in startup.log, in the same logs folder. It touches nothing outside the plugin's data folder and uv's download cache.
    - **The side panel program's timers.** If the connector is slow to start, Ask the Books keeps checking for it a little longer than Claude's own wait before it says set-up is needed. When an answer takes longer than usual, the line above the box where you type says "Ask the Books is still gathering this answer from QuickBooks. The answer appears when it is ready."
- **Downloads.** On the first start, and after an update that changes `uv.lock`, uv downloads the plugin's libraries from the Python Package Index (files.pythonhosted.org) into the plugin's data folder: about 17 MB on a first install. No Python is downloaded: Ask the Books uses the Python 3.15 you installed in Step 1. These downloads carry none of your QuickBooks data. Allow files.pythonhosted.org through the firewall.
- **What it leaves alone.** Nothing is installed in the QuickBooks program folder or beside the company file. Ask the Books reads each question in memory and writes no question to a file or log.
- **In Task Manager.** Ask the Books is a Python program, so Task Manager does not show it by name. Look under Background processes for rows named Python or python.exe. Each Claude chat that uses Ask the Books has more than one of them: one runs `launch.py`, the small file that answers Claude, on the Python on this computer; any other row is Ask the Books' private copy, the connector that reads QuickBooks whenever a question needs figures from your books. To confirm they are Ask the Books, open the Details tab and add the Command line column: the first row's command line ends in `launch.py`, the private copy's end in `-m qbd_server`, and the private copy's path includes an `ask-the-books` folder. While Ask the Books is being prepared, a python.exe whose command line ends in `prepare_env.py` and a uv.exe also appear, and they end when the preparing step ends. If these rows are ended by mistake, quit Claude completely and open it again to start them. Exit Claude from the Claude icon in the system tray (as in Step 1) and they all end.

Have an idea for a new skill or tool? We would love your help: see [Contributing](#contributing).

## Privacy and security

Sends: Your company file stays on your own computer or office network. Your questions, and just the QuickBooks information needed to answer them (names, amounts, dates, and any contact details or vendor account numbers you look up), are sent to your Claude account at Anthropic. The connector itself makes no internet connection; the only downloads are the ones described under Downloads.

Keeps, on this computer: two log files, server.log and startup.log, in the logs folder inside the plugin's data folder, and the side panel program's diagnostics log, in the plugin's private storage. They do not hold your question, a person's name, an amount, your Windows user name, a folder path, or the company file's name. At start, server.log records the Windows and Claude app versions. startup.log records each step of getting Ask the Books ready: whether it was ready, being prepared or could not be prepared and why, which version of the libraries, and the Python and uv version numbers. The logs also note how long steps and questions take, and all three are trimmed automatically. Also kept: a one-word file that records the QuickBooks approval; the private copy of the libraries, with a small status file beside it that records whether it is ready and holds no folder path or user name; and an Excel workbook only when you ask for one. Temporary Excel copies are removed the next time you ask for an Excel workbook, once they are old enough that Excel has read them; one that Excel still has open is left.

Read, not kept: the chat's session ID. It is not written to a log.

The setup check looks at whether the connector is 64-bit, whether it is running with administrator rights, and whether the log folder can be used; that folder check writes nothing. During Step 3 set-up, the prerequisites-only check verifies only that the local runtime is 64-bit and contacts neither QuickBooks nor the log folder.

## Talk to us

**Share an idea or report a glitch.** Have a suggestion, or did something not work the way you expected? Email AsktheBooks@strattek.com. You don't need a GitHub account. Tell us what you asked and what you saw.

Early adopters may be eligible to receive free white-glove services to help you get started, with installation and jump-start training. Write to AsktheBooks@strattek.com to ask for it.

For help, or to report a security problem, write to AsktheBooks@strattek.com. Put Security in the subject of a security report. Do not send your company file or any password.

If you would like more features and capabilities, customized and tailored to your business needs, contact us at AsktheBooks@strattek.com to share your requirements and schedule an appointment.

## Contributing

**Help build Ask the Books.** If you use QuickBooks Desktop Enterprise, advise businesses that use it, or write code that works with it, here's your opportunity to help leave no QuickBooks customer behind in the AI era. Build a new skill or tool, sharpen an answer, or tell us what a business needs next. Every suggestion and pull request is welcome. It is open source, so anyone may use it, change it and build on it.

Ask the Books is released under the Apache License, Version 2.0. By submitting a pull request, you agree to license your contribution under the same license, and you affirm that you have the right to submit it.

In plain words: you keep the copyright to what you send. Everyone who receives Ask the Books, including us, gets a permanent, free right to use, change and share it under that license.

## License

Ask the Books is licensed under the Apache License, Version 2.0 (see LICENSE). It is provided as is, without warranty of any kind. It includes short passages adapted from Anthropic's small-business and finance plugins; NOTICE names them.

## Trademarks

Ask the Books is a trademark of Strat-Tek, LLC. The Apache License does not give permission to use the Ask the Books name. Claude is a trademark of Anthropic, PBC. Intuit and QuickBooks are registered trademarks of Intuit Inc. Microsoft and Windows are trademarks of the Microsoft group of companies. Python is a registered trademark of the Python Software Foundation. Ask the Books is an independent product and is not affiliated with Anthropic, Intuit, Microsoft, or the Python Software Foundation.
