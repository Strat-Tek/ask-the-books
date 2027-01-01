from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

RN27_PERMISSION_AREA = "Company & Financial Summary"

SENTENCES = {
    "E1": "QuickBooks is not open on this computer, so I cannot look anything up. Open QuickBooks, open your company file, and ask me again.",
    "E2": "QuickBooks is open, but no company file is open in it. Open your company file in QuickBooks and ask me again.",
    "E3": "QuickBooks has not yet been told that Ask the Books may look at this company file. The person who signs in to QuickBooks as the administrator has to approve it once, with the company file open.",
    "E4": "QuickBooks has been told not to let Ask the Books look at this company file. The administrator can change that in QuickBooks under Edit, Preferences, Integrated Applications, Company Preferences.",
    "E5": "The QuickBooks sign-in being used here is not allowed to see that part of the books, so QuickBooks did not give me the answer. Someone who manages QuickBooks sign-ins can change what this sign-in may view.",
    "E6": "QuickBooks stopped answering while I was asking. Check that QuickBooks is still open and the company file is still open, then ask me again.",
    "E7": "QuickBooks on this computer and the office server do not agree about how the company file is open. Close the company file on this computer, open it again, and ask me again.",
    "E8": "This program has read-only access to QuickBooks; it cannot change anything. QuickBooks refused the change and nothing was changed.",
    "E8_NOT_SENT": "This request is not one of the read-only requests this program may send, so it was not sent to QuickBooks. Nothing was changed.",
    "E9": "This computer does not have QuickBooks' connection piece installed, which usually means QuickBooks Enterprise is not installed here, or this is not the 64-bit version.",
    "E10": "The program that talks to QuickBooks started as a 32-bit program, and QuickBooks Desktop Enterprise needs a 64-bit one. It was not started.",
    "E11": "QuickBooks is busy answering another request. Ask me again in a moment.",
    "E12": "This copy of QuickBooks did not accept the way I asked the question. The details are in the log file for support.",
    "E13": "QuickBooks refused this request for a reason I have not seen before. The details were saved in the log file for support, with the time shown here: {hhmm}.",
    "E13_OWN": "I could not finish working this out, because of a fault in the program itself and not because of anything QuickBooks did. The details were saved in the log file for support, with the time shown here: {hhmm}.",
    "E14": "QuickBooks was told not to let this program in. The QuickBooks administrator can allow it the next time the permission window appears.",
    "B1": "This program could not switch QuickBooks into read-only mode for itself, so it did not look anything up. The details are in the log file for support.",
    "B4": "Tell me the period in words, such as this month, last month, this year, or last year. Or tell me the first day and the last day.",
    "B5": "That is not one of the choices for this question. Use one of the choices this question already lists. Nothing was looked up.",
    "B6": "I could not use the question in the form it arrived. Nothing was looked up. Please ask it again.",
    "B7": "The question needs a whole number, such as 10. Nothing was looked up.",
    "B8": "That day is not a real date. Tell me one real day, with the year, the month, and the day.",
    "PY1": "Ask the Books is running on a test version of Python ({version}), which it does not support. If that test version is listed in Settings, Apps, remove it there, then close Claude completely and open it again. If that test version is not listed in Settings, Apps, or if this sentence comes back, give whoever looks after your computers the read-me's Under the hood section and its Troubleshooting notes.",
    "PREP1": "Ask the Books is still being prepared on this computer, so nothing was read from QuickBooks. Ask the same question again. If this keeps coming back, close Claude completely and open it again, which starts the preparation again.",
    "PREP_PY": "Ask the Books needs the 64-bit Python 3.15, or a newer Python that Ask the Books supports, from python.org. Follow Step 1 of the Ask the Books read-me to install Python from python.org with 'Add python.exe to PATH' ticked, then quit Claude completely and open it again.",
    "PREP_PY_NEWER": "Ask the Books was built and tested on Python 3.15. This version of Ask the Books cannot use the newer Python on this computer. You can keep your newer Python. Follow Step 1 of the Ask the Books read-me to install 64-bit Python 3.15 from python.org beside it, with 'Add python.exe to PATH' ticked, then quit Claude completely and open it again.",
    "PREP_UV_MISSING": "Ask the Books needs the free tool uv, which is installed before the plugin: open Windows Terminal, paste winget install --id=astral-sh.uv -e, press Enter, then close Claude completely and open it again.",
    "PREP_UV_OLD": "Your copy of uv is older than Ask the Books needs: open Windows Terminal, paste winget upgrade --id=astral-sh.uv -e, press Enter, then close Claude completely and open it again.",
    "PREP_NET": "Ask the Books could not download the libraries it needs. It needs the internet the first time it starts, and after an update that changes those libraries. It tries again the next time Claude opens. If the download is blocked, follow the Troubleshooting notes in the Ask the Books read-me.",
    "PREP_FAIL": "Ask the Books could not finish being prepared on this computer. It tries again the next time Claude opens. If this comes back, give whoever looks after your computers the read-me's Under the hood section.",
    "PREP_START": "The program that reads QuickBooks for Ask the Books did not start. Close Claude completely and open it again. If this comes back, give whoever looks after your computers the read-me's Under the hood section.",
    "PREP_DATA": "Ask the Books could not find its data folder on this computer. Close Claude completely and open it again. If this comes back, give whoever looks after your computers the read-me's Under the hood section.",
    "PREP_READY": "Ask the Books is installed on this computer, and the tools it needs are in place. This check installed nothing and did not contact QuickBooks.",
    "E15": "QuickBooks did not let this sign-in open the Profit and Loss report. Someone who manages QuickBooks sign-ins can give this sign-in 'View' access under Company & Financial Summary.",
    "E16": "This copy of QuickBooks does not offer that report through the connection, so I cannot show it.",
    "E17": "I need to know which dates you mean. Tell me a start and end date, or say something like this month, last month or this year.",
    "E22": "I could not make a safe file name from that report name, so I did not save anything.",
    "E23": "The Excel file needs exactly two short summary lines, each at most 200 characters, so I did not save anything.",
    "E24": "There is nothing to save, because QuickBooks returned no rows for that report. Nothing was saved.",
    "E25": "QuickBooks has a message window open. If it asks whether to let Ask the Books in, answer it there; otherwise close it. Then ask again.",
    "E26": "Ask the Books did not get an answer from QuickBooks in time. QuickBooks may still be working on this request, so Ask the Books will not send it again on its own. Wait a few minutes, then ask again.",
    "E27": "Ask the Books is still waiting for QuickBooks to finish an earlier request, so it sent nothing new. If QuickBooks shows a message window, answer or close it there. If this keeps coming back for several minutes, quit Claude completely: in the system tray at the bottom-right corner of your screen, near the clock, right-click the Claude icon (if you do not see it, click the small Show hidden icons up arrow first), click Exit, then open Claude again from the Start menu.",
    "E26C": "Ask the Books could not connect to QuickBooks, so nothing was asked of QuickBooks. If QuickBooks shows a window about Ask the Books, answer it there, then ask me again. If QuickBooks is not responding, close QuickBooks, open your company file again, then ask me again.",
    "L1": "QuickBooks says this report only includes the kinds of transactions this sign-in is allowed to view, so the totals may be smaller than what an administrator would see.",
    "L2": "These are QuickBooks' own figures for the QuickBooks sign-in used here. If that sign-in is limited, QuickBooks may leave some transaction types out of a report.",
    "N1": "QuickBooks has no customer whose name contains that.",
    "N2": "QuickBooks has no vendor whose name contains that.",
    "N3": "QuickBooks has no {kind} with that number.",
    "N4": "QuickBooks has no {kind} that match those choices for that period.",
    "N5": "QuickBooks returned the {report} report with no rows for that period.",
    "N6": "None of your items have a reorder point set in QuickBooks, so I cannot tell which are running low.",
    "ASK_CUSTOMER_OPEN": "Which customer's open invoices should I look at? Give me the customer's name and I will list them.",
    "CMP_CUT": "This comparison has {lines_in_comparison} lines. Ask the Books kept every line that differs and QuickBooks' main total lines; {rows_not_shown} line(s) that are the same in both periods were left out.",
    "WHICH_CUSTOMER": "{n} customers have a name that contains {words}. Here they are. Which one do you mean?",
    "WHICH_CUSTOMER_JOBS": "{n} customers or jobs have a name that contains {words}. Here they are. Which one do you mean?",
    "WHICH_VENDOR": "{n} vendors have a name that contains {words}. Here they are. Which one do you mean?",
    "WHICH_VENDOR_MORE": "{n} vendors have a name that contains {words}. Here are ten of them, and {rows_more} more are not listed. Which one do you mean?",
    "N7": "QuickBooks did not give a single total for this on the report, and I do not add numbers up myself. Here are the lines QuickBooks gave.",
    "RN19": "Received, bill not yet entered: QuickBooks shows these goods as received, with no bill and no due date, so they are listed here and not among the bills to pay.",
    "RN27": "QuickBooks would not show the Balance Sheet to this sign-in, so I cannot give one total for all the bank accounts, and I do not add numbers up myself. Here is each bank account's own balance, as QuickBooks lists it. If you need the total, or have any questions, contact your QuickBooks administrator, who can show it to you or give this sign-in 'View' access under " + RN27_PERMISSION_AREA + ".",
    "N8": "{n} pending invoices, not yet posted in QuickBooks, are not counted here. Ask for unpaid invoices to see them.",
    "N9": "1 pending invoice, not yet posted in QuickBooks, is not counted here. Ask for unpaid invoices to see it.",
    "N10": "At least {n} pending invoices, not yet posted in QuickBooks, are not counted here. Ask for unpaid invoices to see them.",
    "N11": "At least 1 pending invoice, not yet posted in QuickBooks, is not counted here. Ask for unpaid invoices to see it.",
    "N8_ALL": "{n} pending invoices, not yet posted in QuickBooks, are not counted here. An Excel file of this list shows them in a table of their own.",
    "N9_ALL": "1 pending invoice, not yet posted in QuickBooks, is not counted here. An Excel file of this list shows it in a table of its own.",
    "N10_ALL": "At least {n} pending invoices, not yet posted in QuickBooks, are not counted here. An Excel file of this list shows them in a table of their own.",
    "N11_ALL": "At least 1 pending invoice, not yet posted in QuickBooks, is not counted here. An Excel file of this list shows it in a table of its own.",
    "N4_ALL": "QuickBooks' Open Invoices report lists no unpaid invoice as of today.",
    "SAID_BY_NOTE": "Do not introduce this sentence with 'QuickBooks said', 'sent' or 'answered'; give it unchanged.",
    "LIMIT_NOTE": "When limit_sentence is present, give the heading, then that sentence, unchanged, and write no sentence of your own before it. When ranking is also present, give ranking first, then limit_sentence.",
    "SETUP_NOTE": "Give every PASS, NOT READY and NOTE sentence the tool returned, word for word. Change no word, add no word, and drop no word.",
    "N1_STOP": "When the lookup says no customer contains the name the person typed, give that sentence and stop. Do not look up one word of it, "
               "a shorter name, or a different spelling, and do not show another customer's account. The tool's own retry that swaps the two words "
               "of a two-word name is not a second lookup.",
    "TOPN1": "The person named how many to list. Write every row in rows, in the order given, even when that is more than ten. "
             "When rows_more_in_chat is above 0, say that number as the count of names on QuickBooks' report that are not listed. "
             "When it is 0, say that these are all of the names on the report. When it is absent, say there are more and give no number. "
             "Ask the Books chose these rows from QuickBooks' whole report: never say that QuickBooks returned or chose only these.",
    "ORDER_LINES_UNREAD": "Purchase order {number} has more lines than were read. Check the rest of that order in QuickBooks.",
    "ORDER_LINES_UNREAD_NONUMBER": "This order has more lines than were read. Check the rest of that order in QuickBooks.",
    "P1":"Ask the Books worked from the first {n} of more than {n}. Ask me to narrow it by date or name.",
    "P2_LINES": "QuickBooks sent every line of this report. It has {total} lines with figures. Ask the Books worked from the first {n} of them, plus QuickBooks' own total lines from further down the report. Ask me to narrow it by date or name.",
    "P4": "Lines left out here; the totals below are QuickBooks' own.",
    "V1": "QuickBooks keeps no paid or unpaid status for that kind of record. Ask for the open ones or for all of them.",
    "RN3": "This is not a forecast. It shows the cash QuickBooks has in the bank today and what is owed to you and by you, grouped by how late QuickBooks says it is. It does not predict when anyone will pay. For a projection, QuickBooks has its own cash forecast among its reports.",
    "RN4": "QuickBooks did not state the report date in a form I could read, so I cannot list what falls due in the coming days. The amounts by age are shown above.",
    "RN5": "I show the cash and the bills side by side and do not add or subtract them.",
    "N12": "QuickBooks shows no overdue invoices.",
    "N13": "QuickBooks shows no unpaid bills that are overdue or due in the next {n} days.",
    "E31": "QuickBooks could not find the account or name I asked for. QuickBooks needs the full name exactly as it is written there. An account can sit inside another account, and a job sits inside its customer, so the full name starts with the outer name, then a colon, then the inner name. Tell me the full name and I will ask again.",
    "E32": "QuickBooks could not open the company file. Check that QuickBooks Desktop Enterprise is open on this computer with your company file open. If the company file is kept on another computer, check that the computer is on and that QuickBooks Database Server Manager is running. If it still does not open, ask whoever looks after your QuickBooks to open the QuickBooks Tool Hub on the computer that stores the file, choose Network Issues, and run QuickBooks Database Server Manager to scan the company-file folder.",
    "RU1": "These are the figures QuickBooks gave at {time}, earlier in this conversation. Say check again and I will ask QuickBooks once more.",
    "SV12": "Your report is open in Excel as a new workbook that is not saved yet. Use Save As in Excel to keep it and to choose where it goes.",
    "XR1": "The Excel file holds all {n} rows QuickBooks sent for this list.",
    "OI_SHEET": "This file lists the unpaid invoices as of today, the same as QuickBooks' Open Invoices report.",
    "SV13": "I could not open Excel, so I saved the file {file_name} in your Downloads folder, {folder}.",
    "SV13_NO_TEMPLATE": "I could not prepare the report to open in Excel, so I saved the file {file_name} in your Downloads folder, {folder}.",
    "SV_DL_REFUSED": "Windows did not let Ask the Books save the file in your Downloads folder, so nothing was saved. The figures are still in this answer.",
    "DEP_SHEET": "The Excel file holds the {n} deposits QuickBooks sent for this list, one row for each deposit. The lines inside each deposit are not in the file.",
    "DEP_SHEET_1": "The Excel file holds the 1 deposit QuickBooks sent for this list, in one row. The lines inside that deposit are not in the file.",
    "XR1_1": "The Excel file holds the 1 row QuickBooks sent for this list.",
    "SCN_NO_COGS": "The profit and loss for this period shows no cost of goods sold, so it gives no gross margin to work from, and I did not work out this what-if.",
    "SCN_MARGIN_ZERO": "The gross profit for this period is zero or below, so this what-if cannot be worked out from it.",
    "SCN_HIRE_NOTE": "The monthly amount is the figure you gave. Payroll taxes and benefits are not included unless you included them in that figure.",
    "SCN_ZERO_TOTAL": "QuickBooks shows {figure} of 0.00 for this period, so there is nothing to work a share or a margin from, and I did not work out this what-if.",
    "PCT_LEAD": "This percent was worked out by Ask the Books' calculator from the two QuickBooks figures shown. QuickBooks did not state it.",
    "PCT_ZERO_BASE": "The percent change is not worked out, because QuickBooks shows 0.00 for {figure} in {period}.",
    "PCT_NEG_BASE": "The percent change is not worked out, because {figure} was below zero in {period}. QuickBooks shows {earlier} for {period} and {later} for {later_period}.",
    "SHARE_LEAD": "This share was worked out by Ask the Books' calculator from QuickBooks' own figures and QuickBooks' own total. QuickBooks did not state it.",
    "SHARE_NEG_WHOLE": "The share is not worked out, because QuickBooks shows {whole} of {amount} for {period}, which is below zero.",
    "CALC_PROJECTION": "This is a projection, not a QuickBooks figure and not a forecast. It was worked out step by step by Ask the Books from the QuickBooks figures and the numbers you gave.",
    "CALC_NOT_READ": "I could not match {figure} for {line} to a figure Ask the Books read from QuickBooks in the last ten minutes, so I did not work this out. Ask me the question again and I will read QuickBooks first.",
    "CALC_SOURCE": "Figures can be worked out here only from the profit and loss and from sales by customer or by item, so I did not work this out.",
    "CALC_MONTHS": "QuickBooks' period for this figure is not a whole number of months, so I did not work out a monthly figure from it.",
}

LEADING_SLOT_SENTENCES = {}

STATUS_TO_KEY = {
    "3260": "E5",
    "3261": "E5",
    "3262": "E5",
    "3263": "E8",
    "3250": "E16",
}

HRESULT_TO_KEY = {
    0x80040416: "E1",
    0x80040417: "E2",
    0x80040418: "E3",
    0x8004041A: "E4",
    0x80040420: "E14",
    0x80040400: "E12",
    0x8004041B: "E11",
    0x80040410: "E7",
    0x80040414: "E25",
    0x80040403: "E32",
}

TEXT_PATTERNS = [
    (r"user has denied access|denied access to this application", "E14"),
    (r"modal dialog box is showing", "E25"),
    (r"error when parsing the provided xml", "E12"),
    (r"not accessed this quickbooks company data file before", "E3"),
    (r"only the quickbooks administrator can grant", "E3"),
    (r"must include the (name of the )?data file|data file name", "E2"),
    (r"no company (data )?file (is )?open|company file must be open", "E2"),
    (r"does not have permission to access", "E4"),
    (r"-6190|-816|mode other than the one specified", "E7"),
    (r"could not start quickbooks|quickbooks is not running|cannot start quickbooks", "E1"),
]


@dataclass
class QbError(Exception):

    key: str
    raw: str = field(default="", repr=False)
    extra: dict = field(default_factory=dict, repr=False)

    def __post_init__(self):
        Exception.__init__(self, self.key)

    @property
    def sentence(self) -> str:
        return sentence_for(self.key)

    def __str__(self) -> str:
        return self.sentence


_EXC_CLASS_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,59}")
_EXC_KEY_RE = re.compile(r"[A-Z][A-Z0-9_]{0,39}")


def exc_token(e: BaseException) -> str:
    try:
        cls_name = type(e).__name__
    except Exception:
        cls_name = "Exception"
    if not isinstance(cls_name, str) or not _EXC_CLASS_RE.fullmatch(cls_name):
        cls_name = "Exception"
    parts = [cls_name]
    try:
        key = getattr(e, "key", None)
        if isinstance(key, str) and _EXC_KEY_RE.fullmatch(key):
            parts.append("key=" + key)
    except Exception:
        pass
    for attr in ("errno", "winerror"):
        try:
            val = getattr(e, attr, None)
            if isinstance(val, int) and not isinstance(val, bool):
                parts.append(f"{attr}={val}")
        except Exception:
            pass
    try:
        hr = getattr(e, "hresult", None)
        if isinstance(hr, int) and not isinstance(hr, bool):
            parts.append(f"hresult=0x{hr & 0xFFFFFFFF:08x}")
    except Exception:
        pass
    try:
        ex = getattr(e, "excepinfo", None)
        if ex is not None and len(ex) > 5:
            sc = ex[5]
            if isinstance(sc, int) and not isinstance(sc, bool):
                parts.append(f"scode=0x{sc & 0xFFFFFFFF:08x}")
    except Exception:
        pass
    return " ".join(parts)


def which_customer_key(key: str, matches) -> str:
    for m in matches:
        if (m.get("is_job") or ":" in str(m.get("name", ""))) if isinstance(m, dict) else ":" in str(m):
            return key + "_JOBS"
    return key


def sentence_for(key: str, now: float | None = None, **fill) -> str:
    text = SENTENCES.get(key) or LEADING_SLOT_SENTENCES.get(key) or SENTENCES["E13_OWN"]
    if "{hhmm}" in text:
        text = text.replace("{hhmm}", time.strftime("%H:%M", time.localtime(now)))
    for k, v in fill.items():
        text = text.replace("{" + k + "}", str(v))
    return text


_REGEXES: dict = {}
MODEL_ONLY = frozenset({"SAID_BY_NOTE", "LIMIT_NOTE", "SETUP_NOTE", "TOPN1", "N1_STOP"})


def _sentence_regexes() -> dict:
    if not _REGEXES:
        for key, t in SENTENCES.items():
            if key == "E13" or "{hhmm}" in t:
                continue
            core = t
            parts = re.split(r"\{([a-z_]+)\}", core)
            rx = ""
            for i, piece in enumerate(parts):
                if i % 2 == 0:
                    if i == len(parts) - 1 and piece == "." and len(parts) > 1 and parts[-2] not in ("n", "year"):
                        rx = rx[: -len(r"[^\n]+?")] + r"(?:[^\n.]|\.(?!\s[A-Z]))+?\.(?=\s[A-Z]|\s*$)"
                    else:
                        rx += re.escape(piece)
                else:
                    rx += r"\d+" if piece in ("n", "year") else r"[^\n]+?"
            _REGEXES[key] = re.compile(rx)
    return _REGEXES


def deliver_required_sentences(text: str, structured) -> list:
    if not text or not isinstance(structured, dict):
        return []
    notices = structured.get("notices")
    if notices is not None and not isinstance(notices, list):
        return []
    found = []
    for rx in _sentence_regexes().values():
        for m in rx.finditer(text):
            found.append((m.start(), m.end()))
    found.sort(key=lambda f: (f[0], -(f[1] - f[0])))
    kept: list = []
    for s, e in found:
        if any(k[0] <= s and e <= k[1] and (k[1] - k[0]) > (e - s) for k in kept):
            continue
        if (s, e) not in kept:
            kept.append((s, e))
    import json
    hay = json.dumps(structured, ensure_ascii=False)
    added: list = []
    for s, e in sorted(kept):
        frag = text[s:e]
        if json.dumps(frag, ensure_ascii=False)[1:-1] in hay or frag in added:
            continue
        added.append(frag)
    for frag in added:
        key = next((k for k, rx in _sentence_regexes().items() if rx.fullmatch(frag)), None)
        field = "notes_for_claude" if key in MODEL_ONLY else "notices"
        structured.setdefault(field, []).append(frag)
    return added


def put_limit_sentence(out, cut: str) -> None:
    s = getattr(out, "structured", None)
    if not cut or not isinstance(s, dict) or getattr(out, "is_error", False):
        return
    notices = list(s.get("notices") or [])
    if cut not in notices:
        notices.append(cut)
    notes = list(s.get("notes_for_claude") or [])
    note = sentence_for("LIMIT_NOTE")
    if note not in notes:
        notes.append(note)
    new: dict = {}
    if "ranking" in s:
        new["ranking"] = s["ranking"]
    new["limit_sentence"] = cut
    for k, v in s.items():
        if k in ("ranking", "limit_sentence"):
            continue
        new[k] = notices if k == "notices" else notes if k == "notes_for_claude" else v
    if "notices" not in new:
        new["notices"] = notices
    if "notes_for_claude" not in new:
        new["notes_for_claude"] = notes
    out.structured = new


def classify_com_error(hresult: int | None, message: str, after_session: bool = False) -> str:
    msg = message or ""
    for pattern, key in TEXT_PATTERNS:
        if re.search(pattern, msg, re.IGNORECASE):
            return key
    if hresult is not None:
        h = hresult & 0xFFFFFFFF
        if h in HRESULT_TO_KEY:
            return HRESULT_TO_KEY[h]
    return "E6" if after_session else "E13"


def classify_status(status_code) -> str | None:
    s = str(status_code).strip() if status_code is not None else ""
    if s in ("", "0"):
        return None
    return STATUS_TO_KEY.get(s, "E13")
