
const SERVER_NAMES = ['ask-the-books', 'plugin:ask-the-books:ask-the-books', 'plugin_ask-the-books_ask-the-books']
const PANE_ID = 'qbd-report'
const PANE_NODES_MAX = 1781
const PANE_COLUMNS = 56

const BAND_SETUP = 'Ask the Books is not set up on this computer yet'

const EC1 = "The QuickBooks program that comes with this plugin did not start. Setup is already done. Claude may wait before it tries again, so follow the read-me's Troubleshooting notes under Using Ask the Books (It does not start). If it still does not start, give whoever looks after your computers the read-me's Under the hood section; strict security software is the usual reason."
const DRAW_FAILED = 'The panel could not be drawn this time. The answer in the chat is complete.'
const L1 = 'QuickBooks shows this notice for this sign-in: "This report will only display transaction types that you are permitted to view and report may go out of balance."'
const L1_LIST = 'QuickBooks says this sign-in may not see every kind of transaction, so these lines may be incomplete.'
const LIST_TOOLS = ['look_up_customer', 'list_lookup', 'find_transactions', 'get_transaction']
const NOTHING_TO_SAVE = 'There is nothing to save yet, because no report has been shown.'
const NEED_CUSTOMER = 'Tell me which customer, for example Smith.'
const NEED_CUSTOMER_INV = "Tell me which customer's invoices you want, for example Smith."
const NEED_CUSTOMER_PAY = "Tell me which customer's payments you want, for example Smith."
const PROFIT_WORDS = 'I did not recognise that. You can ask for last month, by class, or the previous year, or ask with nothing added for this month so far.'
const ASK_AGAIN = 'This is a fresh request to read QuickBooks again now, even if the same figures appeared earlier in this conversation.'
const MONTHS = ['january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october', 'november', 'december']
function monthSpan(period) {
  const s0 = String(period || '').trim()
  const m = /^([A-Za-z]+)(?: (\d{1,2}))?(?:,? (\d{4}))? through ([A-Za-z]+)(?: (\d{1,2}))?,? (\d{4})(?![\s\S])/.exec(s0) || /^([A-Za-z]+)()()()()(\d{4})(?![\s\S])/.exec(s0.replace(/ (\d{4})(?![\s\S])/, (x, y) => y))
  if (!m) return 0
  const single = m[4] === ''
  const m1 = MONTHS.indexOf(m[1].toLowerCase())
  const m2 = single ? m1 : MONTHS.indexOf(m[4].toLowerCase())
  if (m1 < 0 || m2 < 0) return 0
  const y2 = +m[6]
  const y1 = m[3] ? +m[3] : m1 > m2 ? y2 - 1 : y2
  if (m[2] && +m[2] !== 1) return 0
  if (!single) {
    const lastDay = new Date(Date.UTC(y2, m2 + 1, 0)).getUTCDate()
    if (m[5] && +m[5] !== lastDay) return 0
    if (!m[5] && m[2]) return 0
  }
  return (y2 - y1) * 12 + (m2 - m1) + 1
}
const datesOf = (n) => (n.dates ? n.dates : n.period)
const WHOLE_MONTH = (n, a) => monthSpan(datesOf(n)) === 1 && (!a || !a.view || a.view === 'standard')
const WHOLE_QUARTER = (n) => monthSpan(datesOf(n)) === 3
const monthName = (i, y) => MONTHS[i][0].toUpperCase() + MONTHS[i].slice(1) + ' ' + y
function compareMonthText(n, args) {
  const m = /([A-Za-z]+)(?: \d{1,2})?,? (\d{4})(?![\s\S])/.exec(String(datesOf(n)).trim())
  if (!m) return ''
  const i = MONTHS.indexOf(m[1].toLowerCase())
  if (i < 0) return ''
  const y = +m[2]
  const reqBasis = String((args && args.basis) || '').toLowerCase()
  const isCash = String((n && n.basis) || reqBasis).toLowerCase() === 'cash'
  const basisTail = isCash ? ' on a cash basis.' : reqBasis === 'accrual' ? ' on an accrual basis.' : '.'
  return 'Compare the profit and loss for ' + monthName(i, y) + ' with ' + monthName((i + 11) % 12, i ? y : y - 1) + basisTail
}
const NEXT_STEPS = {
  who_owes_us: [
    { needsName: true, label: (n) => 'Show ' + n.nextName + "'s open invoices", text: () => 'Show me the open invoices of the customer with the largest balance in this Who owes us report.', again: true },
  ],
  who_do_we_owe: [
    { label: () => 'Which bills to pay this week', text: () => 'What bills should we pay this week?', again: true },
    { needsName: true, label: (n) => 'Show ' + n.nextName + "'s open bills", text: () => 'Show me the open bills from the vendor with the largest balance in this Who we owe report.', again: true },
  ],
  profit_and_loss: [
    { when: WHOLE_MONTH, label: () => 'Compare with the month before', text: compareMonthText, again: true },
    { when: WHOLE_MONTH, label: () => 'What changed the most', text: () => 'In this profit and loss report, which figures changed the most from the month before, and what drove the change?', again: true },
  ],
  sales_by: [
    { when: WHOLE_QUARTER, label: () => 'Compare with the quarter before', text: () => 'Compare this sales report with the same report for the quarter before it.', again: true },
    { needsName: true, label: (n) => 'Show ' + n.nextName + "'s invoices", text: () => 'Show me all the invoices of the top customer in this sales report, paid and unpaid, for the same dates as the report.', again: true },
  ],
  expenses_by: [
    { when: WHOLE_QUARTER, label: () => 'Compare with the quarter before', text: () => 'Compare this expenses report with the same report for the quarter before it.', again: true },
    { needsName: true, label: (n) => 'Show ' + n.nextName + "'s bills", text: () => 'Show me all the bills from the top vendor in this expenses report, paid and unpaid, for the same dates as the report.', again: true },
  ],
}
function nextStepsFor(n, args) {
  return (NEXT_STEPS[n.tool] || []).filter((st) => (!st.needsName || n.nextName) && (!st.when || st.when(n, args))).slice(0, 2)
}

let bandText = ''
let labelText = ''
const FOOTER_SENTENCE = 'Read from QuickBooks by Ask the Books.'
let footerTool = false
let footerText = ''
let sizeDiagDone = false
let sizeOk = false
let versionRaw = ''
function sizeOkFor(v) {
  const m = typeof v === 'string' ? /^(\d+)\.(\d+)\.(\d+)/.exec(v) : null
  if (!m) return false
  const a = [+m[1], +m[2], +m[3]]
  const b = [2, 1, 299]
  for (let i = 0; i < 3; i++) {
    if (a[i] !== b[i]) return a[i] > b[i]
  }
  return true
}
let waitingText = ''
const callWait = new Map()
let waitingCount = 0
let askOpen = false
const NO_QB_TOOLS = ['calculate']
function isNoQbCall(tool, args) {
  return NO_QB_TOOLS.indexOf(tool) >= 0 || (tool === 'check_setup' && Boolean(args && args.prerequisites_only === true))
}
let noQbOpen = 0
let stopRemembered = false
let stillFloor = 0
let chatGen = 0
let sessionGen = 0
const WAIT_CONNECT = 'Ask the Books is waiting for QuickBooks.'
let sessionAnswered = false
const STILL_AFTER_MS = 25000
const WAIT_STILL = 'Ask the Books is still gathering this answer from QuickBooks. The answer appears when it is ready.'
let stillOn = false
let stillGen = 0
let stillTimer = null
function clearStill() {
  const t = stillTimer
  const wasOn = stillOn
  stillTimer = null
  stillOn = false
  stillGen++
  try {
    if (t && typeof t.cancel === 'function') t.cancel()
  } catch (ignore) {}
  return wasOn
}
function runningCalls() {
  let running = 0
  for (const st of callWait.values()) if (st && st.ran) running++
  return running
}
let replySawTool = false
const HELD_CLEAR_MS = 30000
let heldClear = null
let heldToken = null
let turnGen = 0
function cancelHeldClear() {
  const h = heldClear
  heldClear = null
  heldToken = null
  try {
    if (h && typeof h.cancel === 'function') h.cancel()
  } catch (ignore) {}
}
function stillClearAllowed() {
  if (callWait.size !== 0 || waitingCount !== 0 || askOpen) return false
  if (!stopwatch) return false
  if (!stopwatch.hasQbTool) return false
  return !!(stillOn || stillTimer)
}
function clearStillIfIdle() {
  if (runningCalls() > 0 || waitingCount > 0) return false
  return clearStill()
}
async function armStill(io) {
  try {
    if (stillTimer) return
    const sw = stopwatch
    if (!sw) {
      try {
        io.diag('still line not armed: no question is running')
      } catch (ignore) {}
      return
    }
    const now = await io.now()
    if (stillTimer) return
    if (stopwatch !== sw) return
    let begun = typeof sw.start === 'number' ? sw.start : now
    if (stillFloor > begun) begun = stillFloor
    const wait = Math.max(0, STILL_AFTER_MS - (now - begun))
    const gen = stillGen
    stillTimer = io.after(wait, () => {
      if (gen !== stillGen || !stillTimer) return
      stillOn = true
      try {
        io.invalidate()
      } catch (ignore) {}
      io.diag('still line on')
    })
  } catch (ignore) {}
}
const WAIT_OPEN_INVOICES = 'Ask the Books is gathering every open invoice in QuickBooks. This part takes longer than other questions. The answer appears when QuickBooks finishes.'
const WAIT_PAYMENTS = 'Ask the Books is gathering the payments you asked for from QuickBooks.'
const WAIT_EXCEL_ROWS = 'Ask the Books is reading every row of this list from QuickBooks for the Excel file.'
const YEAR_PERIODS = ['this_year_to_date', 'last_year', 'all']
const blank = (v) => v === undefined || v === null || (typeof v === 'string' && v.trim() === '')
const isAllOpenInvoices = (a) =>
  !!a && a.kind === 'invoice' && (blank(a.status) || a.status === 'open') && a.period === 'all' && blank(a.from_date) && blank(a.to_date) && blank(a.customer)
const isLongPayments = (a) => !!a && a.kind === 'payment_received' && YEAR_PERIODS.indexOf(a.period) >= 0 && blank(a.from_date) && blank(a.to_date)

const HOLD_MS = 10 * 60 * 1000
const IDLE_MS = 60 * 1000
const seenReports = new Map()
let lastReturnMs = null
const argsKey = (tool, a) => {
  const o = {}
  for (const k of Object.keys(a || {}).sort()) if (k !== 'check_again') o[k] = a[k]
  return tool + '|' + JSON.stringify(o)
}
const callArgs = (e) => {
  const a = {}
  for (const k of Object.keys(e || {})) if (k !== 'tool' && k !== 'tool_use_id' && k !== 'consent' && k !== 'agentId' && k !== 'requestMeta') a[k] = e[k]
  return a
}
const rememberSeen = (key, partial, at, origin, fromReport) => {
  for (const [k, v] of seenReports) if (at - v.at > HOLD_MS) seenReports.delete(k)
  seenReports.set(key, { at: at, partial: partial === true, origin: origin === 'save' ? 'save' : 'chat', fromReport: fromReport === true })
}
const isWholeUnpaidList = (source, a) =>
  source === 'find_transactions' && a.kind === 'invoice' && (blank(a.status) || a.status === 'unpaid' || a.status === 'open') && a.period === 'all' && blank(a.customer) && blank(a.from_date) && blank(a.to_date)
const heldForExcel = (source, srcArgs, nowMs) => {
  const rec = seenReports.get(argsKey(source, srcArgs))
  if (isWholeUnpaidList(source, srcArgs) && (!rec || (rec.origin !== 'save' && !rec.fromReport))) return false
  if (!rec || rec.partial || typeof nowMs !== 'number' || nowMs - rec.at > HOLD_MS || nowMs < rec.at) return false
  if (typeof lastReturnMs !== 'number' || nowMs - lastReturnMs > IDLE_MS) return false
  return true
}
const WAIT_EXCEL_SOURCES = ['find_transactions', 'list_lookup', 'bills_to_pay', 'look_up_customer']
const excelLineFor = (e, nowMs) => {
  const src = e && e.source
  const a = (e && e.arguments) || {}
  let line = ''
  if (WAIT_EXCEL_SOURCES.indexOf(src) >= 0) line = WAIT_EXCEL_ROWS
  if (!line) return ''
  if (typeof nowMs !== 'number') return ''
  return heldForExcel(src, a, nowMs) ? '' : line
}

function waitsLong(tool, e, nowMs) {
  if (tool === 'find_transactions') return isAllOpenInvoices(e) ? WAIT_OPEN_INVOICES : isLongPayments(e) ? WAIT_PAYMENTS : ''
  if (tool === 'save_report_as_excel') return excelLineFor(e, nowMs)
  return ''
}
let pythonMissing = false
let serverUp = false
let serverMissing = false
const WAIT_ENV_BUILDING = 'Please wait... Ask the Books is getting ready on this computer.'
const ENV_BUILD_POLL_MS = 3000
const ENV_BUILD_POLL_SLOW_MS = 12000
const ENV_BUILD_SLOW_AFTER_MS = 60000
const ENV_BUILD_MARGIN_MS = 30000
let envBuilding = false
let envBuildTimer = null
let envBuildElapsedMs = 0
let envBuildLimitMs = 0
let envPollSeq = 0
let view = null
let reportWaiting = false
let panePlacementLogged = null
let paneColumnsLogged = null
let viewSeq = 0
let drawnSeq = -1
let viewportLogged = false
let bandLogged = false
const SHOW_REPORT_BUTTON = 'Show the report'

function unpackResult(res) {
  if (res == null) return { text: '', structured: null, isError: true }
  let text = ''
  if (typeof res.text === 'string') text = res.text
  else if (Array.isArray(res.content)) {
    text = res.content.filter((c) => c && typeof c.text === 'string').map((c) => c.text).join('')
  } else if (typeof res.result === 'string') text = res.result
  let structured = res.structuredContent || res.structured || null
  let fromJson = false
  if (!structured && res.isError !== true) {
    const parsed = parseJsonObject(text)
    if (parsed) {
      structured = parsed.structuredContent && typeof parsed.structuredContent === 'object' ? parsed.structuredContent : parsed
      fromJson = true
    }
  }
  if (res.isError === true) {
    const parsedErr = parseJsonObject(text)
    if (parsedErr && typeof parsedErr.text === 'string' && parsedErr.text.trim()) {
      text = parsedErr.text
      if (!structured) structured = parsedErr
    }
  }
  return { text, structured, isError: res.isError === true, fromJson: fromJson }
}

function parseJsonObject(text) {
  const t = typeof text === 'string' ? text.trim() : ''
  if (t.charAt(0) !== '{') return null
  try {
    const o = JSON.parse(t)
    return o && typeof o === 'object' && !Array.isArray(o) ? o : null
  } catch (err) {
    return null
  }
}

function textOfNorm(n) {
  const hl = headlineOf(n)
  const totals = Array.isArray(n.totalsLines) ? n.totalsLines : []
  const said = totals.concat(n.notices).join(' ')
  const head = headingOf(n)
  const figure = totals.length ? '' : (hl ? hl.label + ': ' + hl.value + '.' : '')
  return head + (head.slice(-1) === '.' ? '' : '.') + (figure ? ' ' + figure : '') + (said ? ' ' + said : '')
}

function sentenceFor(structured, tool) {
  if (structured && typeof structured.text === 'string' && structured.text.trim()) return structured.text
  let n = null
  try {
    n = normalize(structured, tool)
  } catch (err) {
    n = null
  }
  if (n) return textOfNorm(n)
  if (structured && structured.company) {
    return 'QuickBooks has this company open: ' + structured.company + '.'
  }
}

function logQuiet(io, msg) {
  try {
    io.log('qbd: ' + msg)
  } catch (ignore) {}
}

let engineName = null
const STALE_LINE = 'Your last answer is in the chat. This is the earlier report.'
let pendingPane = []
let callOrderSeq = 0
let turnHadWords = false
let turnSaveCalled = false
const DIAG_MAX = 200 * 1024
const DIAG_KEEP = 100 * 1024

function utf8Length(s) {
  let bytes = 0
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i)
    if (c < 0x80) bytes += 1
    else if (c < 0x800) bytes += 2
    else if (c >= 0xd800 && c <= 0xdbff && i + 1 < s.length) {
      bytes += 4
      i++
    } else bytes += 3
  }
  return bytes
}
function keepLastBytes(s, keep) {
  let bytes = 0
  let i = s.length
  while (i > 0) {
    const c = s.charCodeAt(i - 1)
    let w = c < 0x80 ? 1 : c < 0x800 ? 2 : 3
    let step = 1
    if (c >= 0xdc00 && c <= 0xdfff && i > 1) {
      const hi = s.charCodeAt(i - 2)
      if (hi >= 0xd800 && hi <= 0xdbff) {
        w = 4
        step = 2
      }
    }
    if (bytes + w > keep) break
    bytes += w
    i -= step
  }
  return s.slice(i)
}
const LOG_FLUSH_MS = 2000
let diagBuf = []
let diagIo = null
let diagTimer = null
let logAfter = null
let diagQ = Promise.resolve()

const NOTE_IDS = ['EC1', 'ENV_BUILDING', 'SETUP_BAND']
let shownIds = new Set()
function noteShown(io, id) {
  if (NOTE_IDS.indexOf(id) < 0 || shownIds.has(id)) return
  shownIds.add(id)
  diag(io, 'shown: ' + id).catch(() => {})
}

function reasonWord(r) {
  return typeof r === 'string' && /^[a-z_-]{1,20}$/.test(r) ? r : 'other'
}

function installWord(root) {
  const r = String(root || '').trim()
  if (!r) return 'unknown'
  const s = r.replace(/\\/g, '/').toLowerCase()
  if (s.indexOf('/claude/rpm/') >= 0) return 'uploaded-pkg'
  if (s.indexOf('/.claude/plugins/cache/') >= 0) return 'plugin-list'
  if (s.indexOf('/.claude/plugins/marketplaces/') >= 0) return 'plugin-list-folder'
  return 'other'
}

let pluginVersion = 'pending'
async function readPluginVersion(io, state) {
  if (readPluginVersion.started) return
  readPluginVersion.started = true
  try {
    const r = String((io && io.root) || '').replace(/\\/g, '/').replace(/\/+$/, '')
    if (!r || !io || !io.readFile) {
      pluginVersion = 'unknown'
    } else {
      const raw = await io.readFile(r + '/.claude-plugin/plugin.json')
      const obj = JSON.parse(String(raw || ''))
      const v = obj && typeof obj.version === 'string' ? obj.version.trim() : ''
      pluginVersion = /^\d+(\.\d+){1,3}$/.test(v) ? v : 'unknown'
    }
  } catch (ignore) {
    pluginVersion = 'unknown'
  }
  if (state && state.firstWrote) {
    diag(io, 'session add-on: ' + pluginVersion + ' (' + installWord(io && io.root) + ')').catch(() => {})
  }
}

function flushDiag() {
  if (diagTimer) {
    try {
      if (typeof diagTimer.cancel === 'function') diagTimer.cancel()
    } catch (ignore) {}
    diagTimer = null
  }
  if (!diagBuf.length || !diagIo) return Promise.resolve()
  const lines = diagBuf.splice(0, diagBuf.length)
  const io = diagIo
  diagQ = diagQ.then(() => diagOnce(io, lines)).catch(() => {})
  return diagQ
}

function diag(io, line) {
  if (io && io.storeDiag) diagIo = io
  diagBuf.push({ at: new Date().toISOString(), line: line })
  if (!logAfter) return flushDiag()
  if (!diagTimer) {
    try {
      diagTimer = logAfter(LOG_FLUSH_MS, () => {
        diagTimer = null
        flushDiag()
      }) || { cancel: () => {} }
    } catch (ignore) {
      diagTimer = null
      return flushDiag()
    }
  }
  return Promise.resolve()
}

function diagNow(io, line) {
  if (io && io.storeDiag) diagIo = io
  diagBuf.push({ at: new Date().toISOString(), line: line })
  return flushDiag()
}

let diagStoreText = ''
let diagReadWarned = false
async function diagOnce(io, lines) {
  try {
    if (!Array.isArray(lines) || !lines.length) return
    if (io && typeof io.storeDiag === 'function') {
      const batch = lines.slice()
      let before = diagStoreText
      let warn = ''
      if (typeof io.loadDiag !== 'function') {
        warn = 'diary history not read: no loader'
      } else {
        try {
          const prev = await io.loadDiag()
          if (typeof prev === 'string') {
            before = prev
          } else if (prev === undefined) {
            before = ''
          } else {
            warn = 'diary history not read: ' + errLine(new TypeError('non-string'))
          }
        } catch (err) {
          warn = 'diary history not read: ' + errLine(err)
        }
      }
      if (warn && !diagReadWarned) {
        diagReadWarned = true
        batch.push({ at: new Date().toISOString(), line: warn })
      }
      if (utf8Length(before) > DIAG_MAX) {
        before = keepLastBytes(before, DIAG_KEEP)
        const nl = before.indexOf('\n')
        if (nl >= 0) before = before.slice(nl + 1)
      }
      if (before && !before.endsWith('\n')) before += '\n'
      const body = before + batch.map((x) => x.at + ' ' + x.line + '\n').join('')
      diagStoreText = body
      await io.storeDiag(body)
    }
  } catch (ignore) {}
}

function errText(err) {
  try {
    return String(err)
  } catch (x) {
    return 'unreadable error'
  }
}

const ERR_TOKENS = ['ENOENT', 'EACCES', 'EPERM', 'ETIMEDOUT', 'ECONNREFUSED', 'EPIPE', 'EINVAL']
const APPROVED_CHECK_SENTENCES = ['\x24.mcp.connect is not available in this mode: no session is bound in this process']

function errLine(errOrText) {
  const raw = errOrText && typeof errOrText === 'object' && typeof errOrText.message === 'string' && !(errOrText instanceof Error)
    ? errText(errOrText.message)
    : errText(errOrText == null ? '' : errOrText)
  const isType = errOrText instanceof TypeError || (!!errOrText && typeof errOrText === 'object' && errOrText.name === 'TypeError')
  let kind = 'other'
  if (/gave no verdict/i.test(raw)) kind = 'refused_no_verdict'
  else if (isRefusal(raw)) kind = 'refused_other'
  else if (/no connected MCP tool/i.test(raw)) kind = 'no_connected_tool'
  else if (/\bunlisted\b/i.test(raw)) kind = 'unlisted'
  else if (/host check/i.test(raw)) kind = 'platform_check'
  else if (/\bdropped\b/i.test(raw)) kind = 'dropped'
  else if (isType) kind = 'type_error'
  else if (/\bfailed\b/i.test(raw)) kind = 'failed'
  const parts = [kind]
  if (errOrText && typeof errOrText === 'object' && typeof errOrText.name === 'string' && /^[A-Z][A-Za-z]{0,39}$/.test(errOrText.name)) {
    parts.push(errOrText.name)
  }
  for (const tok of ERR_TOKENS) {
    if (new RegExp('\\b' + tok + '\\b').test(raw)) parts.push(tok)
  }
  const hex = raw.match(/\b0x[0-9a-fA-F]{6,8}\b/g)
  if (hex) {
    for (const h of hex) {
      if (parts.indexOf(h) < 0) parts.push(h)
    }
  }
  for (const s of APPROVED_CHECK_SENTENCES) {
    if (raw.indexOf(s) >= 0) parts.push(s)
  }
  return parts.join(' ')
}

function isRefusal(text) {
  return /mcp\.call\([^)]*\) refused:/.test(text)
}


function bandFor(structured) {
  return 'Connected to QuickBooks: ' + structured.company
}

function setBand(r) {
  if (!r.isError && r.structured && r.structured.company) {
    bandText = bandFor(r.structured)
  }
}

function bandFromResult(ran) {
  const r = unpackResult({ content: [{ type: 'text', text: ran && typeof ran.text === 'string' ? ran.text : '' }], isError: false })
  const named = companyPart(r.structured)
  if (!named) return false
  sessionAnswered = true
  const before = bandText
  setBand({ isError: false, structured: named })
  return bandText !== before
}

function companyPart(s) {
  if (!s || typeof s !== 'object') return null
  if (s.company) return s
  if (!Array.isArray(s.parts)) return null
  const p = s.parts.find((x) => x && !x.refused && x.structured && typeof x.structured === 'object' && x.structured.company)
  return p ? p.structured : null
}


const LABEL_KEYS = ['label', 'name', 'number', 'ref_number']

function str(v) {
  return v == null ? '' : String(v)
}

function isScalar(v) {
  return typeof v === 'string' || typeof v === 'number'
}

function valuesOf(r, cols, useDict) {
  const v = r.values
  if (Array.isArray(v)) return v.map(str)
  if (v && typeof v === 'object') return (useDict ? cols : Object.keys(v)).map((c) => str(v[c]))
  if (r.amount != null) return [str(r.amount)]
  return []
}

const SHEET_HIDDEN_KEYS = ['amount_field', 'txn_id', 'sales_tax_item', 'customer_tax_code']
function columnTitle(key) {
  if (key === 'sales_tax_total') return 'Sales Tax'
  if (key === 'sales_tax_rate') return 'Tax rate'
  if (key === 'tax_code') return 'Tax'
  const t = String(key == null ? '' : key).replace(/_/g, ' ').trim()
  return t.charAt(0).toUpperCase() + t.slice(1)
}
const REPORT_ROW_KEYS = ['label', 'kind', 'amount', 'values', 'source_row', 'jobs', 'beyond_row_cap']
function hasPlainColumns(r) {
  return Object.keys(r).some((k) => REPORT_ROW_KEYS.indexOf(k) < 0 && isScalar(r[k]))
}

function lookupCell(r, k) {
  const v = r && r[k] == null && r.values && typeof r.values === 'object' && !Array.isArray(r.values) ? r.values : null
  if (v && k === 'number' && 'Num' in v) return str(v.Num)
  if (v && k === 'bill_date' && 'Date' in v) return str(v.Date)
  return str(r && r[k])
}

const hasJobs = (r) => !!r && typeof r === 'object' && Array.isArray(r.jobs) && r.jobs.length > 0
function jobLabel(label, full) {
  const short = full.slice(full.lastIndexOf(':') + 1)
  return short === full ? label : label === short ? full : label === short + ' - Other' ? full + ' - Other' : label
}
function withJobRows(r) {
  if (!hasJobs(r)) return [r]
  const cols = Object.keys(r.values || {})
  const at = cols.filter((c) => c.trim().toUpperCase() === 'TOTAL')[0] || cols[cols.length - 1] || ''
  const rest = cols.filter((c) => c !== at)
  const line = (label, j) => Object.assign({ label: label, kind: 'data', amount: j.total, open: true }, cols.length ? { values: Object.fromEntries((j.aging_columns || []).slice(0, rest.length).map((v, i) => [rest[i], v]).concat([[at, j.total]])) } : {})
  const own = r.not_on_a_job
  return [{ label: r.label, kind: 'text', values: Object.fromEntries(cols.map((c) => [c, ''])), open: true }]
    .concat(r.jobs.filter((j) => !!j && typeof j === 'object').map((j) => line(jobLabel(str(j.label), str(j.full_name)), j)), own ? [line(own.label, own)] : [])
    .concat([Object.assign({}, r, { label: 'Total ' + str(r.label), kind: 'subtotal' })])
}

const TXN_LINE_KEYS = ['item', 'description', 'quantity', 'cost_before_markup', 'markup', 'rate', 'amount', 'tax_code', 'received_quantity']

function buildRows(s, tool) {
  const more = s.rows_more_in_chat
  const cut = typeof s.rows_to_list === 'number' && (more == null || Number(more) > 0)
  const src = s.rows.map((r) => {
    if (r && typeof r === 'object' && !Array.isArray(r) && Array.isArray(r.invoiced_amounts)) {
      const copy = {}
      Object.keys(r).forEach((k) => {
        copy[k === 'invoiced_amounts' ? 'invoiced_amount' : k] = k === 'invoiced_amounts' ? r[k].map((x) => String(x)).join('; ') : r[k]
      })
      return copy
    }
    return r
  }).flatMap(withJobRows)
  let cols = Array.isArray(s.columns) ? s.columns.map(String) : null
  const out = []
  if (src.length && src.every((r) => r && typeof r === 'object' && !Array.isArray(r) && 'a' in r && 'b' in r)) {
    cols = [''].concat([s.period_a || 'A', s.period_b || 'B'].map(String))
    src.forEach((r) => out.push({ label: str(r.label), kind: r.kind === 'total' ? 'total' : 'data', values: [str(r.a), str(r.b)] }))
    return { rows: out, columns: cols, colKeys: ['', 'a', 'b'] }
  } else if (src.length && src.every((r) => Array.isArray(r) || (r && typeof r === 'object' && ('values' in r || 'amount' in r) && !hasPlainColumns(r)))) {
    const keys = []
    src.forEach((r) => {
      if (r && !Array.isArray(r) && r.values && typeof r.values === 'object' && !Array.isArray(r.values)) {
        Object.keys(r.values).forEach((k) => {
          if (keys.indexOf(k) < 0) keys.push(k)
        })
      }
    })
    const useDict = keys.length > 0
    src.forEach((r) => {
      if (Array.isArray(r)) out.push({ label: str(r[0]), kind: 'data', values: r.slice(1).map(str) })
      else out.push(Object.assign({ label: str(r.label), kind: r.kind || 'data', values: valuesOf(r, keys, useDict) }, r.open ? { open: true } : {}))
    })
    if (cols && useDict && cols.length === keys.length) cols = [''].concat(cols)
    if (!cols) {
      if (useDict) cols = [''].concat(keys)
      else if (src.some((r) => r && !Array.isArray(r) && r.amount != null)) cols = ['', 'Amount']
    }
  } else if (src.length) {
    const isCharged = s.report === 'Charges by document'
    const keys = []
    src.forEach((r) => {
      if (r && typeof r === 'object') {
        Object.keys(r).forEach((k) => {
          if (isScalar(r[k]) && keys.indexOf(k) < 0 && SHEET_HIDDEN_KEYS.indexOf(k) < 0 && !(isCharged && k === 'sales_tax_rate')) keys.push(k)
        })
      }
    })
    const labelKey = (s.sheet_label_key && keys.indexOf(s.sheet_label_key) >= 0 ? s.sheet_label_key : null) || LABEL_KEYS.filter((k) => keys.indexOf(k) >= 0)[0] || keys[0]
    const valueKeys = keys.filter((k) => k !== labelKey)
    const txnLines = []
    const one = tool === 'get_transaction' && src.length === 1 && src[0] && typeof src[0] === 'object' && !Array.isArray(src[0]) ? src[0] : null
    if (one && Array.isArray(one.lines) && one.lines.length && one.lines.every((ln) => ln && typeof ln === 'object' && !Array.isArray(ln) && Object.keys(ln).every((k) => TXN_LINE_KEYS.indexOf(k) >= 0))) {
      one.lines.forEach((ln) => {
        const labKey = ln.item ? 'item' : 'description'
        const vals = {}
        Object.keys(ln).forEach((k) => {
          if (k !== labKey && isScalar(ln[k])) vals[k] = ln[k]
        })
        txnLines.push({ label: str(ln[labKey]), vals: vals })
      })
      TXN_LINE_KEYS.forEach((k) => {
        if (valueKeys.indexOf(k) < 0 && txnLines.some((tl) => k in tl.vals)) valueKeys.push(k)
      })
    }
    const colKeys = [labelKey].concat(valueKeys)
    cols = colKeys.map((k) => (tool === 'find_transactions' && isCharged && k === 'item' ? 'Items' : columnTitle(k)))
    src.forEach((r) => out.push({ label: str(r && r[labelKey]), kind: 'data', values: valueKeys.map((k) => lookupCell(r, k)) }))
    txnLines.forEach((tl) => out.push({ label: tl.label, kind: 'data', values: valueKeys.map((k) => str(tl.vals[k])) }))
    if (Array.isArray(s.foot_rows)) {
      s.foot_rows.forEach((fr) => {
        if (fr && typeof fr === 'object') out.push({ label: str(fr.label), kind: fr.kind || 'subtotal', values: valueKeys.map((k) => str(fr[k])), isFoot: true })
      })
    }
    return { rows: out, columns: cols, colKeys: colKeys, rawRows: src }
  }
  if (cut) return { rows: out.filter((r) => r.kind !== 'total' && (r.kind !== 'subtotal' || s.rows.some(hasJobs))), columns: cols }
  const tr = s.total_row
  if (tr && typeof tr === 'object' && out.length && !out.some((r) => r.kind === 'total' && r.label === str(tr.label))) {
    const tv = tr.values
    let vals = []
    if (Array.isArray(tv)) vals = tv.map(str)
    else if (tv && typeof tv === 'object') {
      const names = cols ? cols.slice(1) : []
      vals = names.length && names.some((c) => c in tv) ? names.map((c) => str(tv[c])) : Object.keys(tv).map((k) => str(tv[k]))
    }
    if (vals.some((v) => v.trim())) out.push({ label: str(tr.label || 'Total'), kind: 'total', values: vals })
  }
  return { rows: out, columns: cols }
}


function liftedOf(s) {
  const out = []
  if (Array.isArray(s.sections)) {
    s.sections.forEach((sec) => {
      if (!sec || typeof sec.refused !== 'string' || !sec.refused.trim()) return
      const part = String(sec.report || '').trim()
      const line = part ? part + ': ' + String(sec.refused) : String(sec.refused)
      if (out.indexOf(line) < 0) out.push(line)
    })
  }
  return out
}

function noticesOf(s) {
  const out = Array.isArray(s.notices) ? s.notices.map(String).filter((x) => x.trim()) : []
  liftedOf(s).forEach((line) => {
    if (out.indexOf(line) < 0) out.push(line)
  })
  return out
}

const LABEL_TITLES = { profit_and_loss: 'Account', what_were_worth: 'Account', job_profitability: 'Customer:Job', late_customers_list: 'Customer', who_owes_us: 'Customer', who_do_we_owe: 'Vendor' }
function labelTitleFor(s, tool) {
  const t0 = Array.isArray(s.top) && s.top[0] && typeof s.top[0] === 'object' ? s.top[0] : null
  if (t0 && 'customer' in t0) return 'Customer'
  if (t0 && 'vendor' in t0) return 'Vendor'
  if (tool === 'sales_by') return s.by === 'item' ? 'Item' : 'Customer'
  if (tool === 'expenses_by') return s.by === 'account' ? 'Account' : 'Vendor'
  return LABEL_TITLES[tool] || ''
}

function figureOf(v) {
  const str1 = String(v == null ? '' : v)
  const x = parseFloat(str1.replace(/[^0-9.\-]/g, ''))
  if (isNaN(x)) return NaN
  return /\(.*\)/.test(str1) && x > 0 ? -x : x
}
function nextNameFor(s, tool, rows) {
  const t0 = Array.isArray(s.top) && s.top[0] && typeof s.top[0] === 'object' ? s.top[0] : null
  if (tool === 'who_owes_us' || tool === 'who_do_we_owe') return t0 ? String(t0.customer || t0.vendor || '') : ''
  if (tool === 'sales_by') {
    const l0 = Array.isArray(s.largest) && s.largest[0] && typeof s.largest[0] === 'object' ? s.largest[0] : null
    return (s.by || 'customer') === 'customer' && l0 ? String(l0.label || '') : ''
  }
  if (tool === 'expenses_by' && (s.by || 'vendor') === 'vendor' && s.partial !== true) {
    let best = null
    let bestV = -Infinity
    rows.forEach((r) => {
      if (r.kind !== 'data' || !r.values.length) return
      const v = figureOf(r.values[r.values.length - 1])
      if (!isNaN(v) && v > bestV) {
        best = r
        bestV = v
      }
    })
    return best ? best.label : ''
  }
  return ''
}

function lateInvoiceRows(s, tool) {
  if (tool !== 'late_customers_list' || !Array.isArray(s.customers) || !s.customers.some((c) => c && Array.isArray(c.late_invoices))) return null
  const items = Array.isArray(s.late_open_items) ? s.late_open_items : []
  return s.customers.flatMap((c) => (c.late_invoices || []).map((x) => ({ label: c.name, kind: 'data', values: { Invoice: x.values.Num, 'Days late': x.values['Days Late'], Open: x.open_balance, 'Due date': x.values['Due Date'] } }))
    .concat(items.filter((x) => x.customer === c.name).map((x) => ({ label: c.name + ' - ' + x.values.Type + (x.values.Num ? ' ' + x.values.Num : x.values.Date ? ' of ' + x.values.Date : ''), kind: 'data', values: { Open: x.open_balance } }))))
}
function lateLeftOut(s) {
  const more = Number(s.late_open_items_more) || 0
  return ((s.due_dates && s.due_dates.text) || []).filter((x) => /^The first (customer is|\d+ customers are) listed/.test(x))
    .concat(more > 0 ? [more + ' more other open ' + (more === 1 ? 'item of late customers is' : 'items of late customers are') + ' not listed here.'] : [])
}

function normalize(s, tool) {
  if (!s || typeof s !== 'object' || !s.company) return null
  const late = lateInvoiceRows(s, tool)
  let rows = null
  let columns = Array.isArray(s.columns) ? s.columns.map(String) : null
  let colKeys = null
  let rawRows = null
  if (Array.isArray(s.rows)) {
    const b = buildRows(late ? Object.assign({}, s, { rows: late, total_row: null }) : s, tool)
    rows = b.rows
    columns = b.columns
    colKeys = b.colKeys || null
    rawRows = b.rawRows || null
    if (columns && columns.length && (columns[0] === '' || columns[0] === 'Label')) {
      const word = labelTitleFor(s, tool)
      if (word) columns = [word].concat(columns.slice(1))
    }
  } else if (Array.isArray(s.top)) {
    rows = s.top.map((t) => ({ label: String(t.customer || t.vendor || ''), kind: 'data', values: [String(t.total)] }))
    colKeys = ['customer', 'total']
    if (!columns) columns = ['Customer', 'Owed']
  }
  if (!rows) return null
  const period = s.period_label || s.search_label || (s.period_a && s.period_b ? s.period_a + ' compared with ' + s.period_b : s.as_of ? 'as of ' + s.as_of : 'QuickBooks did not state the period in its reply')
  let total = null
  const h = s.headline && typeof s.headline === 'object' ? s.headline : s.total && typeof s.total === 'object' ? s.total : null
  if (h) total = { label: String(h.label || 'Total'), value: String(h.value) }
  else if (s.total != null) total = { label: 'Total', value: String(s.total) }
  const rawRef = tool === 'get_transaction' && typeof s.record_ref === 'string' ? s.record_ref.trim() : ''
  return {
    tool: tool,
    company: String(s.company),
    report: String(s.report || tool),
    period: String(period),
    reportScope: typeof s.report_scope === 'string' ? s.report_scope.trim() : '',
    notSold: s.not_sold === true,
    totalsLines: Array.isArray(s.totals_lines) ? s.totals_lines.filter((x) => typeof x === 'string' && x.trim() !== '').map((x) => x.trim()) : [],
    savePeriod: s.period_label ? String(s.period_label) : s.period_a && s.period_b ? String(s.period_a) + ' compared with ' + String(s.period_b) : s.as_of ? 'as of ' + String(s.as_of) : '',
    saveRef: rawRef && /^[A-Za-z0-9-]{1,21}(?: - \d{4}-\d{2}-\d{2})?$/.test(rawRef) ? rawRef : '',
    dates: typeof s.report_dates === 'string' ? s.report_dates.trim() : '',
    columnPeriod: typeof s.column_period === 'string' && s.column_period.trim() !== '' && !(s.period_a && s.period_b) ? s.column_period : '',
    columns: columns,
    colKeys: colKeys,
    rawRows: rawRows,
    panelMoneyCols: Array.isArray(s.panel_money_columns) ? s.panel_money_columns : null,
    isLateInvoices: !!late,
    rows: rows,
    total: total,
    notices: noticesOf(s).concat(late ? lateLeftOut(s) : []),
    limited: s.limited === true,
    savesPending: s.report_scope === 'open' && s.pending_left_out > 0,
    partial: s.partial === true,
    over30: Array.isArray(s.over_30_invoices),
    maxRows: s.max_rows || rows.length,
    by: typeof s.by === 'string' ? s.by : '',
    basis: typeof s.basis === 'string' ? s.basis : '',
    nextName: nextNameFor(s, tool, rows),
  }
}

function widthOf(n) {
  let w = 1 + Math.max.apply(null, [0].concat(n.rows.map((r) => r.values.length)))
  if (n.columns) w = Math.max(w, n.columns.length)
  return w
}

function headingOf(n) {
  const same = n.period && n.report && String(n.period).trim().toLowerCase() === String(n.report).trim().toLowerCase()
  const parts = [n.company, n.report]
  if (n.reportScope && !n.notSold) parts.push(n.reportScope)
  if (!same && n.period) parts.push(n.period)
  if (n.reportScope && n.notSold) parts.push(n.reportScope)
  return parts.join(' - ')
}

function headlineOf(n) {
  if (n.total) return n.total
  for (let i = n.rows.length - 1; i >= 0; i--) {
    const r = n.rows[i]
    if (r.kind === 'total' && r.values.length) return { label: r.label || 'Total', value: r.values[r.values.length - 1] }
  }
  return null
}

function headingText(n) {
  const one = (v) => String(v == null ? '' : v).replace(/[\r\n]+/g, ' ')
  const hl = headlineOf(n)
  const same = n.period && n.report && String(n.period).trim().toLowerCase() === String(n.report).trim().toLowerCase()
  const parts = [one(n.company), one(n.report)]
  if (n.reportScope && !n.notSold) parts.push(one(n.reportScope))
  if (!same && n.period) parts.push(one(n.period))
  if (n.reportScope && n.notSold) parts.push(one(n.reportScope))
  const base = parts.join(' - ')
  const hasTotals = Array.isArray(n.totalsLines) && n.totalsLines.length > 0
  return base + (!hasTotals && hl && n.total ? ' - ' + one(hl.label + ': ' + fmtMoneyCell(hl.value, hl.label, 'standard')) : '')
}

const NAME_MIN = 10
const FIG_MIN = 4
const COL_GAP = 2
const ZEBRA_KEY = 'userMessageBackground'
const ZEBRA_KEY_DESKTOP = 'promptBorder'
const zebraKeyFor = (surface) => (surface === 'desktop' ? ZEBRA_KEY_DESKTOP : ZEBRA_KEY)
const HOVER_KEY = 'userMessageBackgroundHover'
const HOVER_TINT_DESKTOP = 'rgba(106,171,241,0.45)'
const hoverKeyFor = (surface) => (surface === 'desktop' ? HOVER_TINT_DESKTOP : surface === 'terminal' ? 'selectionBg' : HOVER_KEY)
function isZero(v) {
  return /^-?\x24?0+(\.0+)?%?(?![\s\S])/.test(String(v == null ? '' : v).trim())
}

function figureStyle(title, v, kind) {
  const p = {}
  if (kind === 'total' || kind === 'subtotal') p.bold = true
  const t = String(title == null ? '' : title).replace(/\s+/g, '')
  if (isZero(v)) p.dimColor = true
  else if (t === '>90' && figureOf(v) > 0) p.color = 'error'
  else if (t === '61-90' && figureOf(v) > 0) p.color = 'warning'
  return p
}

function isNumberText(c) {
  const t = String(c == null ? '' : c).trim()
  if (/^\d{1,4}[-\/]\d{1,2}[-\/]\d{1,4}(?![\s\S])/.test(t)) return true
  return /^[-+]?\(?[-\x24]*[\d,]*\.?\d+\)?%?(?![\s\S])/.test(t)
}

function oneLine(v) {
  return String(v == null ? '' : v).replace(/\r?\n/g, ' ')
}

function countNodes(x) {
  if (x == null) return 0
  if (Array.isArray(x)) return x.reduce((t, c) => t + countNodes(c), 0)
  if (typeof x !== 'object') return 1
  return 1 + countNodes(x.children || [])
}

const WORD_MAX = 24
const TITLE_LINE = 10
const TEXT_MAX = 20
const NAME_MAX = 28
const HELD_PARTS = 100
const ROW_STRIP_PARTS = 10
const sumOf = (list) => list.reduce((a, b) => a + b, 0)
const longestWord = (t) => Math.max(0, ...t.split(/\s+/).map((x) => (x.length > WORD_MAX ? 0 : x.length)))

function linesOf(text, width) {
  if (text.length <= width) return 1
  let lines = 1
  let used = 0
  for (const word of text.split(/\s+/)) {
    if (used > 0 && used + 1 + word.length <= width) used += 1 + word.length
    else {
      if (used > 0) lines++
      if (word.length > WORD_MAX) lines += Math.ceil(word.length / width) - 1
      used = word.length > WORD_MAX ? word.length % width || width : word.length
    }
  }
  return lines
}

function giveWay(widths, least, room) {
  const out = widths.slice()
  let sum = sumOf(out)
  while (sum > Math.max(room, 0)) {
    let widest = -1
    out.forEach((x, k) => {
      if (x > least[k] && (widest < 0 || x > out[widest])) widest = k
    })
    if (widest < 0) break
    out[widest] -= 1
    sum -= 1
  }
  return out
}

function columnPages(costs, nameW, least, avail) {
  const pagesIn = (room) => {
    const pages = []
    for (let from = 0, to; from < costs.length; from = to) {
      to = from + 1
      while (to < costs.length && sumOf(costs.slice(from, to + 1)) <= room) to++
      if (to === costs.length) while (from > 0 && sumOf(costs.slice(from - 1)) <= room) from--
      pages.push([from, to])
    }
    return pages
  }
  const most = Math.min(nameW, Math.max(least, Math.min(NAME_MAX, Math.floor(avail * 0.45))))
  let beside = null
  for (let name = most; name >= Math.min(most, Math.max(least, TEXT_MAX)); name--) {
    const pages = Math.max(...costs) > avail - name ? null : pagesIn(avail - name)
    if (pages && (!beside || pages.length < beside.pages.length)) beside = { name: name, pages: pages, above: false }
  }
  const above = { name: avail, pages: pagesIn(avail + COL_GAP), above: true }
  const [b, a] = [beside && beside.pages, above.pages]
  return b && (b[0][1] > 2 || b.length < a.length || (b.length === a.length && b[0][1] >= a[0][1])) ? beside : above
}

function multiColOf(n) {
  if (!n || n.tool !== 'find_transactions' || !Array.isArray(n.colKeys)) return null
  const spec = n.report === 'Charges by document' ? ['item', 'charge'] : n.report === 'Payments received' ? ['applied_to', 'pay'] : n.report === 'Estimates' ? ['invoiced_amount', 'est'] : null
  if (!spec) return null
  const col = n.colKeys.indexOf(spec[0])
  return col >= 0 ? { col: col, kind: spec[1] } : null
}
function billedCount(lines) {
  let c = 0
  for (const ln of lines) {
    if (!ln || typeof ln !== 'object' || ln.is_subtotal || !(String(ln.item || '').trim() || String(ln.description || '').trim())) continue
    if (String(ln.amount || '').replace(/[,\x24\s-]/g, '').replace(/^0+(?:\.0+)?(?![\s\S])/, '') !== '') c++
  }
  return c
}
function multiLabel(kind, raw, cell, narrow) {
  if (kind === 'charge') {
    if (raw && Array.isArray(raw.lines)) {
      const c = billedCount(raw.lines)
      return c > 0 ? (narrow ? c + ' >' : c + (c === 1 ? ' item >' : ' items >')) : raw.lines.length > 0 ? 'Lines >' : ''
    }
    return String((raw && raw.item) || cell || '').trim() ? 'Items >' : ''
  }
  const parts = String(cell || '').split('; ').filter((x) => x.trim())
  if (parts.length < 2) return ''
  return parts.length + (kind === 'pay' ? ' invoices >' : ' amounts >')
}
function fmtMDY(d) {
  const m = /^(\d{4})-(\d{2})-(\d{2})(?![\s\S])/.exec(String(d || '').trim())
  return m ? m[2] + '/' + m[3] + '/' + m[1] : String(d || '')
}
function docTitle(r) {
  const rawTp = str(r && r.type).trim() || 'Document'
  const tp = rawTp.charAt(0).toUpperCase() + rawTp.slice(1)
  const num = str(r && r.number).trim()
  if (num) return tp + ' ' + num
  const dt = str(r && r.date).trim()
  return dt ? tp + ' of ' + fmtMDY(dt) : tp
}
function fmtRate(v) {
  const s = str(v).trim()
  if (!s || s.endsWith('%') || !/^-?[\d,]+(?:\.\d+)?(?![\s\S])/.test(s)) return s
  const neg = s.charAt(0) === '-' ? '-' : ''
  const [ip, fp = ''] = s.replace(/^-/, '').replace(/,/g, '').split('.')
  const whole = ip.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  return neg + whole + '.' + (fp.length >= 2 ? fp : (fp + '00').slice(0, 2))
}
function showDesc(ln) {
  const d = str(ln && ln.description).trim()
  const it = str(ln && ln.item).trim()
  if (!d || !it) return ''
  const dl = d.toLowerCase()
  const il = it.toLowerCase()
  return dl === il || dl === il.split(':').pop().trim() ? '' : d
}

const MONEY_COL_KEYS = ['a', 'b', 'amount', 'applied_amount', 'balance', 'bank_balance', 'cash_total', 'credit_amount', 'credit_left', 'credit_remaining', 'current', 'customer_total', 'invoiced_amount', 'invoiced_amounts', 'net_income', 'open_amount', 'open_balance', 'sales_tax_total', 'subtotal', 'subtotal_line', 'total', 'total_on_1099_report', 'unused_amount', 'value', 'vendor_total']
const UNIT_MONEY_COL_KEYS = ['rate', 'cost_before_markup']
function isNonMoneyTitle(title) {
  const t = String(title || '').trim()
  return t.indexOf('%') >= 0 || (' ' + t.toLowerCase()).endsWith(' qty')
}
function moneyModeFor(n, j, title) {
  if (j <= 0 || isNonMoneyTitle(title)) return ''
  const t = String(title || '').trim()
  if (n.isLateInvoices) return t === 'Open' ? 'standard' : ''
  if (Array.isArray(n.colKeys) && j < n.colKeys.length) {
    const ck = n.colKeys[j]
    if (UNIT_MONEY_COL_KEYS.indexOf(ck) >= 0) return 'unit'
    if (MONEY_COL_KEYS.indexOf(ck) >= 0) return 'standard'
  }
  if (Array.isArray(n.panelMoneyCols) && n.panelMoneyCols.indexOf(t) >= 0) return 'standard'
  return ''
}
function fmtMoneyVal(v, mode) {
  const raw = String(v == null ? '' : v).trim()
  if (!raw || raw.endsWith('%')) return raw
  if (raw.indexOf('; ') >= 0) return raw.split('; ').map((p) => fmtMoneyVal(p, mode)).join('; ')
  let neg = false
  let s = raw
  while (s.charAt(0) === '-' || s.charAt(0) === '\x24') {
    if (s.charAt(0) === '-') neg = !neg
    s = s.slice(1)
  }
  if (mode === 'unit') {
    if (!/^[\d,]+(?:\.\d+)?(?![\s\S])/.test(s)) return raw
    if (s.replace(/[,.0]/g, '') === '') return '\x240.00'
    return (neg ? '-\x24' : '\x24') + fmtRate(s)
  }
  if (!/^[\d,]+\.\d{2}(?![\s\S])/.test(s)) return raw
  if (s.replace(/[,.0]/g, '') === '') return '\x240.00'
  return (neg ? '-\x24' : '\x24') + s
}
function fmtMoneyCell(v, title, mode) {
  return isNonMoneyTitle(title) ? String(v == null ? '' : v) : fmtMoneyVal(v, mode)
}

function tableRows(n, i, avail, ui, budget, surface, first, strip, firstRow, onOpen, lastRow) {
  const { Box, Text, Button } = ui
  const w = widthOf(n)
  const head = []
  for (let j = 0; j < w; j++) head.push(n.columns && n.columns[j] ? n.columns[j] : j === 0 ? '' : 'Value')
  const colModes = head.map((h, j) => moneyModeFor(n, j, h))
  const body = n.rows.map((r) => {
    const cells = [oneLine(r.label)].concat(r.values.map((v, idx) => {
      const raw = oneLine(v)
      const mode = colModes[idx + 1]
      return mode ? fmtMoneyVal(raw, mode) : raw
    }))
    while (cells.length < w) cells.push('')
    return cells
  })
  const mc = onOpen ? multiColOf(n) : null
  const btnLabels = mc ? n.rows.map((r, k) => (r.kind === 'data' ? multiLabel(mc.kind, n.rawRows && n.rawRows[k], body[k][mc.col], avail < 40) : '')) : null
  const dispOf = (k, j) => (mc && j === mc.col && btnLabels[k] ? btnLabels[k] : body[k][j])
  const widthCell = (k, j) => (mc && j === mc.col && btnLabels[k] ? btnLabels[k].length + 3 : body[k][j].length)
  const titleWord = (t) => Math.max.apply(null, [0].concat(String(t).split(/\s+/).map((x) => x.length)))
  const isFig = []
  const colW = []
  const textCols = []
  let fixed = 0
  for (let j = 0; j < w; j++) {
    const nonBtn = body.map((c, k) => (mc && j === mc.col && btnLabels[k] ? '' : c[j])).filter((x) => String(x).trim() !== '')
    const anyBtn = !!(mc && j === mc.col && btnLabels.some(Boolean))
    isFig[j] = j > 0 && (nonBtn.length > 0 || !anyBtn) && nonBtn.every(isNumberText)
    const cellMax = Math.max.apply(null, [0].concat(body.map((c, k) => widthCell(k, j))))
    if (isFig[j]) {
      colW[j] = Math.max(FIG_MIN, cellMax, titleWord(head[j]))
      fixed += colW[j] + COL_GAP
    } else if (anyBtn && nonBtn.length === 0) {
      colW[j] = Math.max(FIG_MIN, cellMax, titleWord(head[j]))
      fixed += colW[j] + COL_GAP
    } else {
      colW[j] = Math.max(NAME_MIN, titleWord(head[j]), cellMax, j === 0 ? head[0].length : 0)
      if (j > 0) fixed += COL_GAP
      textCols.push(j)
    }
  }
  const floorOf = (j) => Math.max(NAME_MIN, titleWord(head[j]))
  const room = avail - fixed
  giveWay(textCols.map((j) => colW[j]), textCols.map(floorOf), room).forEach((x, k) => { colW[textCols[k]] = x })
  const alignedW = colW.reduce((t, x) => t + x, 0) + COL_GAP * (w - 1)
  const isWhole = (j) => isFig[j] || (mc && j === mc.col && btnLabels.some(Boolean)) || body.every((c, k) => longestWord(dispOf(k, j)) <= colW[j])
  const fits = alignedW <= avail && head.every((h, j) => isWhole(j))
  const wrapRows = n.tool === 'get_transaction' && alignedW > avail
  let plan = null
  let list = head.map((h, j) => j).slice(1)
  let nameOf = (cells) => cells[0]
  let hideZeroOnEmptyOwn = -1
  if (!fits && !wrapRows && w > 1) {
    const own = head.indexOf('Name')
    if (own > 0 && (head[0] !== '' || body.every((c) => c[0] === '' || c[own] === ''))) {
      nameOf = (cells) => (head[0] === '' ? cells[0] || cells[own] : cells[own] || cells[0])
      if (head[0] !== '') hideZeroOnEmptyOwn = own
      list = (head[0] === '' ? [] : [0]).concat(list.filter((j) => j !== own))
    }
    if (mc && mc.kind === 'charge' && avail < 60 && Array.isArray(n.colKeys)) {
      const pref = ['number', 'total', 'item', 'subtotal', 'sales_tax_total', 'type', 'date'].map((k) => n.colKeys.indexOf(k)).filter((j) => list.indexOf(j) >= 0)
      list = pref.concat(list.filter((j) => pref.indexOf(j) < 0))
    }
    const names = [nameOf(head)].concat(body.map(nameOf))
    const least = [Math.max(NAME_MIN, ...names.map(longestWord))]
    const most = [Math.max(NAME_MIN, ...names.map((x) => x.length))]
    for (const j of list) {
      const title = Math.max(FIG_MIN, head[j].length <= TITLE_LINE ? head[j].length : titleWord(head[j]))
      const isBtnCol = !!(mc && j === mc.col && btnLabels.some(Boolean))
      most.push(Math.min(avail, Math.max(title, ...body.map((c, k) => widthCell(k, j)))))
      least.push(isFig[j] || isBtnCol ? most[most.length - 1] : Math.min(avail, Math.max(title, ...body.map((c, k) => longestWord(dispOf(k, j))))))
    }
    const isOne = sumOf(least) + COL_GAP * list.length <= avail
    const wide = isOne ? giveWay(most, least, avail - COL_GAP * list.length) : most.map((x, k) => Math.max(least[k], Math.min(x, k === 0 ? x : isFig[list[k - 1]] || (mc && list[k - 1] === mc.col) ? x : TEXT_MAX)))
    list.forEach((j, k) => { colW[j] = wide[k + 1] })
    plan = isOne ? { name: wide[0], pages: [[0, list.length]], above: false } : columnPages(list.map((j) => colW[j] + COL_GAP), wide[0], least[0], avail)
    plan.at = Math.max(0, plan.pages.findLastIndex((p) => p[0] <= first))
    plan.most = Math.max(...plan.pages.map((p) => p[1] - p[0]))
    plan.shown = list.slice(plan.pages[plan.at][0], plan.pages[plan.at][1])
  }
  const above = !!plan && plan.above
  const hasFigures = (cells) => list.some((j) => cells[j] !== '')
  const markCol = head.indexOf('Name') >= 0 ? head.indexOf('Name') : 0
  const drawRow = (key, cells, kind, isHead, k) => {
    const props = { key: key, flexDirection: 'row', columnGap: COL_GAP }
    if (isHead) props.backgroundColor = 'suggestion'
    else {
      if (k % 2 === 1) props.backgroundColor = zebraKeyFor(surface)
      props.hover = { backgroundColor: hoverKeyFor(surface) }
    }
    const isMarked = !isHead && typeof k === 'number' && lastRow === k
    const cell = (c, j, width) => {
      if (!isHead && typeof k === 'number' && mc && j === mc.col && btnLabels[k]) {
        return Box({ width: width === undefined ? colW[j] : width, flexShrink: 0, justifyContent: 'flex-end', children: [Button({ key: 'qbd-open-' + i + '-' + k, label: btnLabels[k], variant: 'secondary', onPress: () => onOpen(k) })] })
      }
      const mark = isMarked && (width !== undefined || (!plan && j === markCol))
      const inner = isHead
        ? { bold: true, color: 'inverseText', wrap: 'wrap' }
        : !isFig[j] || width !== undefined
          ? (kind === 'total' || kind === 'subtotal' || mark ? { bold: true, wrap: 'wrap' } : { wrap: 'wrap' })
          : figureStyle(head[j], c, kind)
      return Box({ width: width === undefined ? colW[j] : width, flexShrink: 0, justifyContent: (isFig[j] || (isHead && mc && j === mc.col)) && width === undefined ? 'flex-end' : 'flex-start', children: [Text(Object.assign(inner, { children: [mark ? '> ' + c : c] }))] })
    }
    if (!plan) {
      props.children = cells.map((c, j) => cell(c, j))
      return Box(props)
    }
    const name = nameOf(cells)
    const figVal = (j) => (!isHead && hideZeroOnEmptyOwn > 0 && j === 0 && cells[hideZeroOnEmptyOwn] === '' ? '' : cells[j])
    const figures = plan.shown.map((j) => cell(figVal(j), j))
    const left = avail - sumOf(plan.shown.map((j) => colW[j] + COL_GAP))
    if (!above) props.children = [cell(name, 0, plan.name)].concat(figures)
    else if (isHead && name.length <= left) Object.assign(props, { justifyContent: 'flex-end', children: [cell(name, 0, left)].concat(figures) })
    else {
      props.flexDirection = 'column'
      props.columnGap = 0
      props.children = (name === '' ? [] : [cell(name, 0, avail)]).concat(hasFigures(cells) ? [Box({ flexDirection: 'row', columnGap: COL_GAP, justifyContent: 'flex-end', children: figures })] : [])
    }
    const high = hasFigures(cells) ? Math.max(...list.map((j) => linesOf(typeof k === 'number' ? dispOf(k, j) : cells[j], colW[j]))) : 0
    if (!isHead) props.minHeight = above ? (name === '' ? 0 : linesOf(name, avail)) + high : Math.max(high, linesOf(name, plan.name))
    return Box(props)
  }
  const pairTitle = (j) => (head[j] === '' || (head[j] === 'Value' && !(n.columns && n.columns[j])) ? '' : head[j])
  const pairsOf = (cells) => {
    const kids = []
    for (let j = 1; j < w; j++) if (String(cells[j]).trim() !== '') kids.push(j)
    return kids
  }
  const wrappedCost = (cells) => 4 + 2 * pairsOf(cells).length
  const drawWrapped = (key, cells, kind, k) => {
    const props = { key: key, flexDirection: 'column' }
    if (k % 2 === 1) props.backgroundColor = zebraKeyFor(surface)
    props.hover = { backgroundColor: hoverKeyFor(surface) }
    const name = Text(Object.assign(kind === 'total' || kind === 'subtotal' ? { bold: true } : {}, { wrap: 'wrap', children: [cells[0]] }))
    const pairs = pairsOf(cells).map((j) => {
      const title = pairTitle(j)
      return Text(Object.assign({}, figureStyle(head[j], cells[j], kind), { wrap: 'wrap', children: [title ? title + ' ' + cells[j] : cells[j]] }))
    })
    props.children = [name, Box({ flexDirection: 'row', flexWrap: 'wrap', columnGap: COL_GAP, children: pairs })]
    return Box(props)
  }
  const headRow = drawRow('qbd-row-' + i + '-head', head, 'head', true)
  const out = wrapRows || plan ? [] : [headRow]
  const TOP_COPY_MIN_ROWS = 10
  let topAt = -1
  n.rows.forEach((r, k) => {
    if (r.kind === 'total') topAt = k
  })
  if (topAt > 0 && topAt <= TOP_COPY_MIN_ROWS) topAt = -1
  let topRow = null
  if (topAt > 0) {
    if (!fits) {
      const P = n.columnPeriod || ''
      const shortTitle = (t) => (P && t.slice(0, P.length + 1) === P + ' ' && t.slice(P.length + 1).trim() !== '' ? t.slice(P.length + 1) : t)
      const kids = [Text({ bold: true, wrap: 'wrap', children: [body[topAt][0]] })]
      for (let j = 1; j < w; j++) {
        const cell = body[topAt][j]
        if (String(cell).trim() === '') continue
        const title = head[j] === '' || (head[j] === 'Value' && !(n.columns && n.columns[j])) ? '' : head[j]
        kids.push(Text(Object.assign({}, figureStyle(head[j], cell, 'total'), { wrap: 'wrap', children: ['  ' + (title ? shortTitle(title) + ': ' + cell : cell)] })))
      }
      kids.push(Text({ dimColor: true, children: ['-'.repeat(Math.max(10, Math.min(avail, 31)))] }))
      topRow = Box({ key: 'qbd-row-' + i + '-top', flexDirection: 'column', hover: { backgroundColor: hoverKeyFor(surface) }, children: kids })
    } else topRow = drawRow('qbd-row-' + i + '-top', body[topAt], 'total', false)
    out.push(topRow)
  }
  const lead = countNodes(out)
  if (plan) out.push(...strip(plan.pages, plan.at, list.length), headRow)
  const headAt = out.indexOf(headRow)
  const perRow = 1 + 3 * (plan ? plan.most + 1 : w)
  const fixedRows = lead + (plan ? Math.max(...plan.pages.map((p, k) => countNodes(strip(plan.pages, k, list.length)))) + 5 + 3 * plan.most : 0)
  const spare = fixedRows - countNodes(out)
  const wrapsRow = (k) => wrapRows
  const costOf = (k) => (wrapsRow(k) ? wrappedCost(body[k]) : perRow + (above ? 1 : 0))
  const rowsCost = sumOf(body.map((x, k) => costOf(k)))
  const range = (from, to) => Array.from({ length: to - from }, (x, k) => from + k)
  const pageOf = (from) => {
    if (budget === undefined || fixedRows + rowsCost <= budget) return { from: 0, to: body.length, rows: range(0, body.length) }
    const isOpen = (k) => k >= from && !!n.rows[k].open
    let to = from
    for (let used = fixedRows + ROW_STRIP_PARTS; to < body.length && used + costOf(to) <= budget; to++) used += costOf(to)
    if (to === body.length - 1 && to > from + 1) to--
    let whole = to
    while (to < body.length && isOpen(whole - 1)) whole--
    if (whole > from && (whole - from) * 4 >= to - from) return { from: from, to: whole, rows: range(from, whole) }
    if (to === from) return { from: from, to: from, rows: [] }
    const total = n.rows.findIndex((r, k) => k >= to && !r.open)
    let need = costOf(total)
    while (need > 0 && to > from) need -= costOf(--to)
    return { from: from, to: to, rows: to > from ? range(from, to).concat(total) : [] }
  }
  const rowPages = [pageOf(0)]
  for (let p = rowPages[0]; p.to > p.from && p.to < body.length; rowPages.push(p)) p = pageOf(p.to)
  const rowAt = Math.max(0, rowPages.findLastIndex((p) => p.from <= firstRow && p.rows.length))
  const picked = rowPages[rowAt].rows
  let footCount = 0
  for (let k = n.rows.length - 1; k >= 0; k--) {
    if (n.rows[k].isFoot || (footCount === 0 && n.rows[k].kind === 'total')) footCount++
    else break
  }
  const lines = body.length - footCount
  picked.forEach((k) => out.push(wrapsRow(k) ? drawWrapped('qbd-row-' + i + '-' + k, body[k], n.rows[k].kind, k) : drawRow('qbd-row-' + i + '-' + k, body[k], n.rows[k].kind, false, k)))
  return { rows: out, shown: picked.length, total: body.length, lines: lines, rowsCost: rowsCost, spare: spare, rowPages: rowPages, rowAt: rowAt, headAt: headAt, head: (key) => drawRow(key, head, 'head', true), pages: plan ? plan.pages : [], at: plan ? plan.at : 0, columns: list.length }
}


function fresh(io) {
  try {
    io.invalidate('ui.render')
  } catch (ignore) {}
}

const NEXT_HEADING = 'You could ask next:'
const NEXT_HEADING_RE = /you could ask next:/i
const NEXT_OK = /^(?=.{5,120}$)[\p{L}0-9][\p{L}\p{M}0-9 ,.:;'"()%$&\/#+!\u2018\u2019\u201C\u201D\u2010\u2011\u2013\u2014\u2212\u00B7-]*\?$/u
const NEXT_BAD = /\p{DI}|\p{M}{3}| {2}|\$(?!\d)|&(?:#|\p{L}+;)|www\.|\.[a-z]{2,}\/|\b(?:javascript|vbscript|https?):|(?<![\p{L}\p{M}0-9])\/|\/(?![\p{L}0-9])/iu
const NEXT_ASK = 'What would you like to ask next?'
const NOT_SENT = 'That did not send. Please type your request in the message box.'
let nextRec = { list: [] }
let answeredGen = -1
let plantedGen = -1
let sendLock = false
let maxRowsLogged = false
function nextQuestions(answer) {
  const lines = String(answer).replace(/\r\n/g, '\n').replace(/\s+$/, '').split('\n')
  const at = lines.lastIndexOf(NEXT_HEADING)
  const rows = lines.slice(at + 1)
  if (rows[0] === '') rows.shift()
  if (at < 1 || rows.length < 1 || rows.length > 3) return []
  const list = rows.map((r) => (r.indexOf('- ') === 0 ? r.slice(2) : ''))
  return list.every((q) => NEXT_OK.test(q) && !NEXT_BAD.test(q)) ? list : []
}
function emptyNext(io) {
  if (!nextRec.list.length && !nextRec.line) return false
  nextRec = { list: [] }
  fresh(io)
  return true
}
async function pressAsk(io, label, text) {
  if (sendLock === text) return
  sendLock = text
  const gen = chatGen
  addonSubmit = { label: 'button: ' + label, text: text }
  let ok = false
  try {
    const r = await io.submit({ text: text, asUser: true })
    ok = !(r && typeof r.drop === 'string')
  } catch (err) {
    diagNow(io, label + ' submit rejected: ' + errLine(err)).catch(() => {})
  }
  if (ok || gen !== chatGen) return
  if (sendLock === text) sendLock = false
  addonSubmit = null
  nextRec = { list: [], line: NOT_SENT }
  fresh(io)
}
function askNext(io, rec, i) {
  if (rec !== nextRec || sendLock === rec.list[i]) return
  emptyNext(io)
  diag(io, 'press: next-question ' + (i + 1)).catch(() => {})
  return pressAsk(io, 'next-question', rec.list[i])
}
function nextRows(ui, e, io) {
  const rec = nextRec
  const p = (e && e.props) || {}
  if (!maxRowsLogged && typeof p.maxRows === 'number') {
    maxRowsLogged = true
    diag(io, 'band maxRows: ' + p.maxRows).catch(() => {})
  }
  if (rec.line) return ui.Text({ wrap: 'wrap', children: [rec.line] })
  if (!rec.list.length || !e || e.surface !== 'desktop' || askOpen || p.hasSurvey === true || (p.view && p.view.agentId !== undefined)) return null
  const { Box, Text, Button } = ui
  const row = (q, i) => Button({ key: 'qbd-ask-' + (i + 1), label: q, plain: true, onPress: () => askNext(io, rec, i), children: [
    Box({ key: 'qbd-ask-row-' + (i + 1), flexDirection: 'row', columnGap: 1, width: '100%', hover: { backgroundColor: 'promptBorder' }, children: [
      Box({ flexShrink: 0, alignSelf: 'flex-start', paddingX: 1, backgroundColor: 'promptBorder', hover: { backgroundColor: 'userMessageBackground' }, children: [Text({ color: 'text', bold: true, children: ['ABC'[i]] })] }),
      Box({ flexGrow: 1, flexShrink: 1, minWidth: 0, children: [Text({ color: 'text', wrap: 'wrap', children: [q] })] }),
    ] }),
  ] })
  return Box({ flexDirection: 'column', gap: 'xs', marginBottom: 1, paddingX: 1, borderStyle: 'round', borderColor: 'promptBorder', backgroundColor: 'userMessageBackground', children: [Text({ bold: true, wrap: 'wrap', children: [NEXT_ASK] })].concat(rec.list.map(row)) })
}

let stopwatch = null
let addonSubmit = null

function clockText(ms) {
  try {
    const d = new Date(ms)
    const two = (n) => (n < 10 ? '0' : '') + n
    return two(d.getHours()) + ':' + two(d.getMinutes()) + ':' + two(d.getSeconds())
  } catch (ignore) {
    return '??:??:??'
  }
}

const KIND_PATTERN = /^button: [A-Za-z0-9_-]+(?![\s\S])/
function questionKind(label, text) {
  if (typeof label === 'string' && KIND_PATTERN.test(label)) return label.replace(': ', ' ')
  return typeof text === 'string' && text.trim() !== '' ? 'typed question' : 'continuation'
}
const ORIGIN_KIND_RE = /^[a-z][a-z_-]{0,19}(?![\s\S])/
function originWord(o) {
  if (!o || typeof o.kind !== 'string') return 'none'
  return ORIGIN_KIND_RE.test(o.kind) ? o.kind : 'other'
}

async function stopwatchBegin(io, kind, ownSubmit) {
  try {
    if (stopwatch) return
    const start = await io.now()
    if (stopwatch) return
    stopwatch = { start: start, kind: kind, tools: [], hasQbTool: false, ownSubmit: ownSubmit === true, qbMs: 0 }
  } catch (ignore) {}
}

async function stopwatchEnd(io, books, reason) {
  try {
    if (clearStill() && io && typeof io.invalidate === 'function') io.invalidate('ui.render')
  } catch (ignore) {}
  try {
    const w = stopwatch
    stopwatch = null
    if (!w) return
    if (!w.tools.length && !w.ownSubmit && !books) return
    const end = await io.now()
    const secs = Math.round(Math.max(0, end - w.start) / 100) / 10
    const qb = ((w.qbMs || 0) / 1000).toFixed(1)
    const ended = reason && reason !== 'answer' ? ' - ended: ' + reasonWord(reason) : ''
    await diag(io, 'question timing: ' + secs.toFixed(1) + 's from ' + clockText(w.start) + ' to ' + clockText(end) + ' - ' + w.kind + ' - QuickBooks ' + qb + 's' + ended + ' - tools: ' + (w.tools.length ? w.tools.join(', ') : 'none'))
  } catch (ignore) {}
}

function stopwatchTool(name, noQb) {
  try {
    if (noQb === undefined) noQb = NO_QB_TOOLS.indexOf(name) >= 0
    if (stopwatch && stopwatch.tools.indexOf(name) < 0) stopwatch.tools.push(name)
    if (stopwatch && !noQb) stopwatch.hasQbTool = true
  } catch (ignore) {}
}


const SAVE_SCOPES = ['late customers', 'open', 'unpaid', 'paid', 'before sales tax']
const SPAN = /^(?:(?:January|February|March|April|May|June|July|August|September|October|November|December|through|to|-|\d{1,2},?|\d{4}|\d{4}-\d\d-\d\d)(?: |$)){1,9}(?:\(QuickBooks' (?:last )?fiscal (?:quarter|year)\))?$/
const ORDINALS = ['first', 'second', 'third', 'fourth', 'fifth', 'sixth', 'seventh', 'eighth', 'ninth', 'tenth']
function saveHeadingOf(n) {
  const tail = n.savePeriod ? n.savePeriod : n.saveRef ? n.saveRef : ''
  const span = n.notSold ? n.reportScope.replace('not sold in ', '') : ''
  return n.report + (SAVE_SCOPES.includes(n.reportScope) ? ', ' + n.reportScope : '') + (tail ? ' - ' + tail : '') + (n.notSold ? ' - not sold in ' + (SPAN.test(span) ? span : 'a second period') : '')
}
function saveOrdinalOf(sec, sections) {
  if (!sec || !sec.norm || !Array.isArray(sections)) return ''
  const target = saveHeadingOf(sec.norm)
  const matches = sections.filter((s) => s && s.norm && !isNoSaveSection(s) && saveHeadingOf(s.norm) === target)
  if (matches.length < 2) return ''
  const idx = matches.indexOf(sec)
  return idx >= 0 && idx < ORDINALS.length ? ORDINALS[idx] : ''
}
function saveSentence(sec, sections) {
  const ord = saveOrdinalOf(sec, sections || (view && view.sections))
  return 'Save the ' + (ord ? ord + ' ' : '') + saveHeadingOf(sec.norm || sec.saveHead) + ' report shown in the panel as an Excel file.'
}

function saveSection(io, i) {
  diag(io, 'press: save-to-excel ' + String(view && view.sections && view.sections[i] && view.sections[i].tool) + ' (button)').catch(() => {})
  const sec = view && view.sections[i]
  if (!sec || !(sec.norm || sec.saveHead)) return
  return pressAsk(io, 'save-to-excel', saveSentence(sec, view && view.sections))
}

function nextStep(io, tool, j, text) {
  diag(io, 'press: next-step ' + String(tool) + ' ' + j).catch(() => {})
  return pressAsk(io, 'next-step', text)
}


const NO_PANE_TOOLS = ['which_company_is_open', 'check_setup', 'save_report_as_excel', 'look_up_customer', 'calculate']
function isLookup(tool, args, structured) {
  if (NO_PANE_TOOLS.indexOf(tool) >= 0) return true
  if (structured && typeof structured === 'object' && (structured.ambiguous || structured.scope_guard || structured.not_found === true)) return true
  if (tool === 'list_lookup') {
    const rows = structured && Array.isArray(structured.rows) ? structured.rows : []
    return args && args.name ? rows.length <= 10 : rows.length <= 1
  }
  return false
}

function lastSectionInfo(v) {
  const last = v && v.sections && v.sections.length ? v.sections[v.sections.length - 1] : null
  const rows = last && last.norm && Array.isArray(last.norm.rows) ? last.norm.rows.length : 0
  return { tool: last ? String(last.tool || 'none') : 'none', rows: rows }
}

function markViewSet(io) {
  if (!view) return
  view.seq = ++viewSeq
  const info = lastSectionInfo(view)
  diag(io, 'pane view set: ' + view.seq + ' ' + info.tool + ' rows=' + info.rows).catch(() => {})
}

function roundupSections(parts) {
  const out = []
  for (const p of parts) {
    if (!p || NO_PANE_TOOLS.indexOf(p.tool) >= 0) continue
    const args = p.arguments && typeof p.arguments === 'object' ? Object.assign({}, p.arguments) : {}
    if (p.tool === 'what_were_worth') {
      if (p.refused || !p.structured || typeof p.structured !== 'object') {
        out.push({ tool: p.tool, args: args, norm: null, noSave: true, text: String(p.section) + ': ' + String(p.text == null ? '' : p.text) })
        continue
      }
      const s = p.structured
      const lines = []
      const cash = s.cash_total != null && String(s.cash_total).trim() !== '' ? String(s.cash_total) : null
      const dateLabel = s.as_of ? 'as of ' + String(s.as_of) : (s.period_label ? String(s.period_label) : '')
      if (cash !== null) {
        const cashShown = fmtMoneyVal(cash, 'standard')
        lines.push(dateLabel ? cashShown + ' (' + dateLabel + ')' : cashShown)
      } else if (s.no_prior_baseline === true) {
        lines.push(typeof p.text === 'string' && p.text.trim() ? p.text.trim() : '(no prior baseline)')
      } else {
        const banks = Array.isArray(s.bank_lines) ? s.bank_lines : []
        const bankText = banks.map((b) => String(b && b.label != null ? b.label : '') + ': ' + fmtMoneyVal(b && b.amount != null ? b.amount : '', 'standard')).filter((x) => x !== ': ').join('; ')
        if (bankText) lines.push(dateLabel ? bankText + ' (' + dateLabel + ')' : bankText)
        for (const nt of noticesOf(s)) {
          if (lines.indexOf(nt) < 0) lines.push(nt)
        }
        if (!lines.length && typeof p.text === 'string' && p.text.trim()) lines.push(p.text.trim())
      }
      if (s.limited === true && !lines.some((x) => String(x).indexOf(L1) === 0)) lines.push(L1)
      const saveHead = lines.length && s.no_prior_baseline !== true && s.report && s.period_label && Array.isArray(s.rows) && s.rows.length ? { report: String(s.report), savePeriod: String(s.period_label) } : null
      out.push({ tool: p.tool, args: args, norm: null, noSave: true, title: String(p.section), text: lines.join('\n'), lines: lines, saveHead: saveHead })
      continue
    }
    if (p.tool === 'late_customers_list' && !p.refused && p.structured && Array.isArray(p.structured.over_30_invoices)) {
      const s = p.structured
      const invs = s.over_30_invoices
      const lines = []
      if (invs.length === 0) {
        lines.push(typeof s.over_30_empty_note === 'string' && s.over_30_empty_note.trim() ? s.over_30_empty_note.trim() : 'No invoice is more than 30 days overdue.')
      } else {
        for (const inv of invs) {
          if (!inv || typeof inv !== 'object') continue
          const cust = String(inv.customer != null ? inv.customer : '')
          const bal = fmtMoneyVal(inv.open_balance != null ? inv.open_balance : '', 'standard')
          const days = inv.days_past_due != null ? String(inv.days_past_due) : ''
          lines.push(cust + ' - ' + bal + ' (' + days + ' days overdue)')
        }
      }
      for (const nt of noticesOf(s)) {
        if (lines.indexOf(nt) < 0) lines.push(nt)
      }
      if (s.limited === true && !lines.some((x) => String(x).indexOf(L1) === 0)) lines.push(L1)
      out.push({ tool: p.tool, args: args, norm: null, noSave: true, over30: true, title: String(p.section), text: lines.join('\n'), lines: lines,
        saveHead: invs.length && s.report && s.period_label ? { report: String(s.report), reportScope: 'late customers', savePeriod: String(s.period_label) } : null })
      continue
    }
    let norm = null
    if (!p.refused && p.structured) {
      try {
        norm = normalize(p.structured, p.tool)
      } catch (err) {
        norm = null
      }
    }
    const hasRoundupAr = p.tool === 'who_owes_us' && p.structured && (Array.isArray(p.structured.aging_groups) || typeof p.structured.aging_groups_note === 'string')
    if (!norm || (norm.rows.length === 0 && !hasRoundupAr)) {
      out.push({ tool: p.tool, args: args, norm: null, text: String(p.section) + ': ' + String(p.text == null ? '' : p.text) })
      continue
    }
    const extraLines = []
    if (p.tool === 'who_owes_us' && p.structured) {
      const s = p.structured
      const hasNotice = (prefix) => norm.notices.some((x) => String(x).indexOf(prefix) === 0)
      if (Array.isArray(s.aging_groups)) {
        if (typeof s.open_invoice_count === 'number' && norm.total && !norm.notices.some((x) => String(x).indexOf('open invoice') >= 0)) {
          const invWord = s.open_invoice_count === 1 ? '1 open invoice' : s.open_invoice_count + ' open invoices'
          extraLines.push(fmtMoneyVal(norm.total.value, 'standard') + ' in all, with ' + invWord + '.')
        }
        for (const grp of s.aging_groups) {
          if (grp && typeof grp === 'object' && grp.label != null && grp.amount != null) {
            const line = String(grp.label) + ': ' + fmtMoneyVal(grp.amount, 'standard')
            if (!hasNotice(String(grp.label) + ':') && extraLines.indexOf(line) < 0) extraLines.push(line)
          }
        }
        if (typeof s.aging_credits_line === 'string' && s.aging_credits_line.trim() && !hasNotice('Credits and unapplied payments')) {
          extraLines.push(s.aging_credits_line.trim())
        }
      } else if (typeof s.aging_groups_note === 'string' && s.aging_groups_note.trim() && !hasNotice(s.aging_groups_note.trim())) {
        extraLines.push(s.aging_groups_note.trim())
      }
    }
    if (norm.rows.length === 0 && extraLines.length) {
      const lines = [headingText(norm), ...extraLines, ...norm.notices]
      out.push({ tool: p.tool, args: args, norm: norm, extraLines: extraLines, lines: lines, text: lines.join('\n'), title: String(p.section) })
      continue
    }
    out.push({ tool: p.tool, args: args, norm: norm, extraLines: extraLines.length ? extraLines : undefined, text: sentenceFor(p.structured, p.tool), title: String(p.section) })
  }
  return out
}

function insertPendingSorted(entry) {
  const existing = pendingPane.find((p) => p.key === entry.key)
  if (existing && typeof existing.order === 'number') entry.order = Math.min(existing.order, entry.order)
  pendingPane = pendingPane.filter((p) => p.key !== entry.key).concat([entry]).sort((a, b) => a.order - b.order)
}

function recordIdentity(p) {
  const s = p && p.r && p.r.structured && typeof p.r.structured === 'object' ? p.r.structured : null
  const r0 = s && Array.isArray(s.rows) && s.rows[0] && typeof s.rows[0] === 'object' ? s.rows[0] : null
  if (r0 && r0.txn_id != null && String(r0.txn_id).trim() !== '') return 'id:' + String(r0.txn_id).trim()
  const rep = p && p.section && p.section.norm ? p.section.norm.report : ''
  const ref = s && (s.record_ref || s.search_label) ? String(s.record_ref || s.search_label) : String(p && p.key || '')
  return 'ref:' + rep + '|' + ref
}
function filterPendingRecords(list) {
  const recs = list.filter((p) => p.tool === 'get_transaction')
  if (!recs.length) return list
  const others = list.filter((p) => p.tool !== 'get_transaction')
  const hasTableWithRows = others.some((p) => (p.sections
    ? p.sections.some((s) => s && s.norm && Array.isArray(s.norm.rows) && s.norm.rows.length > 0)
    : (p.section && p.section.norm && Array.isArray(p.section.norm.rows) && p.section.norm.rows.length > 0)))
  if (hasTableWithRows) return others
  const foundMap = new Map()
  const notFound = []
  for (const p of recs) {
    if (p.section && p.section.norm && Array.isArray(p.section.norm.rows) && p.section.norm.rows.length > 0) {
      const id = recordIdentity(p)
      if (foundMap.has(id)) {
        const prev = foundMap.get(id)
        p.order = Math.min(prev.order, p.order)
      }
      foundMap.set(id, p)
    } else {
      notFound.push(p)
    }
  }
  const distinctFound = Array.from(foundMap.values())
  if (distinctFound.length === 1) return others.concat(distinctFound).sort((a, b) => a.order - b.order)
  if (distinctFound.length >= 2) return others
  return others.length ? others : notFound
}

function layoutFromResult(tool, e, ran, callOrder) {
  const order = typeof callOrder === 'number' ? callOrder : ++callOrderSeq
  const r = unpackResult({ content: [{ type: 'text', text: typeof ran.text === 'string' ? ran.text : '' }], isError: false })
  if (!r.structured) return
  if (tool === 'monday_brief' && Array.isArray(r.structured.parts)) {
    const named = companyPart(r.structured)
    insertPendingSorted({ key: tool, tool: tool, order: order, r: { isError: false, structured: named || {} }, sections: roundupSections(r.structured.parts) })
    return
  }
  let norm = null
  try {
    norm = normalize(r.structured, tool)
  } catch (err) {
    norm = null
  }
  if (!norm) return
  const args = {}
  for (const k of Object.keys(e || {})) if (k !== 'tool' && k !== 'tool_use_id' && k !== 'consent' && k !== 'agentId' && k !== 'requestMeta') args[k] = e[k]
  if (isLookup(tool, args, r.structured)) return
  const sec = { tool: tool, args: args, norm: norm, text: sentenceFor(r.structured, tool) }
  const key = tool + JSON.stringify(args)
  insertPendingSorted({ key: key, tool: tool, order: order, r: r, section: sec })
}

async function showPending(io) {
  const list = filterPendingRecords(pendingPane)
  pendingPane = []
  if (!list.length) {
    if (view && !turnSaveCalled && turnHadWords) {
      view.stale = true
      fresh(io)
      diag(io, 'panel kept, earlier-report line on').catch(() => {})
    }
    return
  }
  setBand(list[list.length - 1].r)
  view = { sections: [].concat(...list.map((p) => p.sections || [p.section])), stale: false }
  markViewSet(io)
  let placed = true
  let threw = false
  let line = ''
  try {
    const result = await io.open({ id: PANE_ID, title: 'Ask the Books', closeOnEscape: true, columns: PANE_COLUMNS })
    line = 'turn-end pane open (columns ' + PANE_COLUMNS + '): ' + (result && result.isPlaced === true ? 'placed yes' : 'placed no' + (result && typeof result.reason === 'string' && /^[a-z_-]{1,20}$/.test(result.reason) ? ' reason ' + result.reason : ''))
    placed = !!(result && result.isPlaced === true)
  } catch (err) {
    placed = false
    threw = true
    line = 'turn-end pane open threw: ' + errLine(err)
  }
  reportWaiting = !placed
  fresh(io)
  ;(threw ? diagNow : diag)(io, line).catch(() => {})
}

async function showReport(io) {
  let placed = false
  try {
    const result = await io.open({ id: PANE_ID, title: 'Ask the Books', focus: true, closeOnEscape: true, columns: PANE_COLUMNS })
    await diag(io, 'show the report pane open: ' + (result && result.isPlaced === true ? 'placed yes' : 'placed no' + (result && typeof result.reason === 'string' && /^[a-z_-]{1,20}$/.test(result.reason) ? ' reason ' + result.reason : '')))
    placed = !!(result && result.isPlaced === true)
  } catch (err) {
    await diagNow(io, 'show the report pane open threw: ' + errLine(err))
  }
  if (placed) reportWaiting = false
  fresh(io)
}

const SHORT_NAMES = ['company', 'owed', 'profit', 'customer', 'invoices', 'payables', 'worth', 'jobs', 'sales', 'expenses', 'books-check', 'excel', 'overdue', 'billsdue', 'payments', 'purchaseorders', 'roundup']

const PROFIT_ARGS = ['', 'last_month', 'by_class', 'previous_year']

function isNoSaveSection(sec) {
  if (!sec) return false
  if (sec.noSave === true || sec.over30 === true) return true
  if (sec.tool === 'what_were_worth' && !!sec.title) return true
  if (sec.norm && sec.norm.over30 === true) return true
  return Array.isArray(sec.over_30_invoices)
}
function readableSections() {
  return view && view.sections ? view.sections.map((sec, i) => (sec && sec.norm && Array.isArray(sec.norm.rows) && (sec.norm.rows.length > 0 || sec.norm.savesPending) && !isNoSaveSection(sec) ? i : -1)).filter((i) => i >= 0) : []
}

function shortCommandCheck(name, args) {
  const a = typeof args === 'string' ? args.trim() : ''
  if (name === 'customer') return a ? '' : NEED_CUSTOMER
  if (name === 'invoices') return a ? '' : NEED_CUSTOMER_INV
  if (name === 'payments') return a ? '' : NEED_CUSTOMER_PAY
  if (name === 'profit') return PROFIT_ARGS.indexOf(a.toLowerCase()) >= 0 ? '' : PROFIT_WORDS
  if (name === 'excel') return readableSections().length ? '' : NOTHING_TO_SAVE
  return ''
}

function excelContextSentence() {
  const readable = readableSections()
  if (!readable.length) return ''
  const sec = view.sections[readable[0]]
  const head = saveHeadingOf(sec.norm)
  const ord = saveOrdinalOf(sec, view.sections)
  const sentence = saveSentence(sec, view.sections)
  const place = ord || 'first'
  const note = (readable.length > 1 || !!ord) ? 'First say exactly this: "The panel shows more than one report. Asking Claude to save the ' + place + ' one: ' + head + '." Then ' : ''
  return note + (note ? sentence.charAt(0).toLowerCase() + sentence.slice(1) : sentence)
}

function bareCommand(name, pluginName) {
  const n = typeof name === 'string' ? name : ''
  const at = n.lastIndexOf(':')
  const prefix = at >= 0 ? n.slice(0, at) : ''
  const bare = at >= 0 ? n.slice(at + 1) : n
  return SHORT_NAMES.indexOf(bare) >= 0 && (prefix === '' || prefix === pluginName) ? bare : ''
}

const BOOKS_SKILLS = ['ask-the-books', 'simple-what-if', 'explain-the-change', 'bills-to-pay', 'books-monday-roundup', 'ask-the-books-refusals']
function isBooksCommand(name, pluginName) {
  const n = typeof name === 'string' ? name : ''
  const at = n.lastIndexOf(':')
  const prefix = at >= 0 ? n.slice(0, at) : ''
  const bare = at >= 0 ? n.slice(at + 1) : n
  if (prefix !== '' && prefix !== pluginName) return ''
  if (NO_FIGURE_SKILLS.indexOf(bare) >= 0) return ''
  return SHORT_NAMES.indexOf(bare) >= 0 || BOOKS_SKILLS.indexOf(bare) >= 0 ? bare : ''
}
function ourCommand(name, pluginName) {
  const n = typeof name === 'string' ? name : ''
  const at = n.lastIndexOf(':')
  const prefix = at >= 0 ? n.slice(0, at) : ''
  const bare = at >= 0 ? n.slice(at + 1) : n
  if (prefix !== '' && prefix !== pluginName) return ''
  return SHORT_NAMES.indexOf(bare) >= 0 || BOOKS_SKILLS.indexOf(bare) >= 0 || NO_FIGURE_SKILLS.indexOf(bare) >= 0 ? bare : ''
}


function renderDetail(io, sec, i, ui, avail, left, measure) {
  const { Box, Text, Button } = ui
  const n = sec.norm
  const mc = multiColOf(n)
  const rawList = n.rawRows || []
  const idx = Math.max(0, Math.min(sec.detailRow, rawList.length - 1))
  const r = rawList[idx] || {}
  const narrow = avail < 60
  const tx = (s, p) => Text(Object.assign({ wrap: 'wrap', children: [s] }, p))
  const col = (w, s, p, end) => Box({ width: w, flexShrink: 0, justifyContent: end ? 'flex-end' : 'flex-start', children: [Text(Object.assign({ children: [s] }, p))] })
  const rule = () => Text({ dimColor: true, children: ['-'.repeat(Math.max(10, Math.min(avail, 97)))] })
  const stepTo = (to) => {
    sec.detailRow = to
    sec.lastOpenedRow = to
    sec.detailLine = 0
    io.invalidate('ui.render')
  }
  const nav = (place) => {
    const kids = [Button({ key: 'qbd-det-back-' + place + '-' + i, label: narrow ? '< Back' : 'Back to list', variant: 'secondary', onPress: () => {
      sec.lastOpenedRow = idx
      sec.firstRow = idx
      sec.detailRow = null
      sec.detailLine = 0
      io.invalidate('ui.render')
    } })]
    if (idx > 0) kids.push(Button({ key: 'qbd-det-prev-' + place + '-' + i, label: narrow ? 'Prev' : 'Previous', variant: 'secondary', onPress: () => stepTo(idx - 1) }))
    if (idx < rawList.length - 1) kids.push(Button({ key: 'qbd-det-next-' + place + '-' + i, label: 'Next', variant: 'secondary', onPress: () => stepTo(idx + 1) }))
    return Box({ key: 'qbd-det-nav-' + place + '-' + i, flexDirection: 'row', columnGap: 1, children: kids })
  }
  const head = [nav('top'), rule()]
  const foot = []
  const title = docTitle(r)
  const pos = ' (' + (idx + 1) + ' of ' + rawList.length + ')'
  const meta = (k, v) => v != null && String(v).trim() !== '' && head.push(tx(k + ': ' + str(v)))
  if (mc.kind === 'pay' || mc.kind === 'est') {
    head.push(tx(title + pos, { bold: true }))
    meta('Date', r.date ? fmtMDY(r.date) : '')
    meta('Customer', r.name)
    if (mc.kind === 'pay') {
      meta('Amount', r.amount != null ? fmtMoneyVal(r.amount, 'standard') : '')
      meta('Paid by', r.payment_method)
    } else {
      meta('Subtotal', r.subtotal != null ? fmtMoneyVal(r.subtotal, 'standard') : '')
      meta('Sales Tax', r.sales_tax_total != null ? fmtMoneyVal(r.sales_tax_total, 'standard') : '')
      meta('Total', (r.total || r.amount) != null ? fmtMoneyVal(r.total || r.amount, 'standard') : '')
      meta('Status', r.status)
    }
    const items = str(mc.kind === 'pay' ? r.applied_to : r.invoiced_amount).split('; ').filter((x) => x.trim())
    head.push(rule(), tx((mc.kind === 'pay' ? 'Applied to (' : 'Invoiced amounts (') + items.length + '):', { bold: true }))
    items.forEach((x) => head.push(tx(mc.kind === 'est' ? fmtMoneyVal(x, 'standard') : x)))
    head.push(rule(), nav('bot'))
    head.held = null
    head.rowsCost = 0
    head.spare = 0
    return head
  }
  const isCM = str(r.type).toLowerCase() === 'credit memo'
  const od = r.on_document && typeof r.on_document === 'object' ? r.on_document : {}
  head.push(tx(title + (isCM ? ' (reduces charges)' : '') + pos, { bold: true }))
  meta('Date', r.date ? fmtMDY(r.date) : '')
  meta('Customer', r.name)
  meta('Paid by', od.payment_method)
  meta('Check number', od.check_number)
  const credLeft = od.credit_remaining != null ? od.credit_remaining : od.credit_left
  meta('Credit remaining', credLeft != null && String(credLeft).trim() !== '' ? fmtMoneyVal(credLeft, 'standard') : '')
  head.push(rule())
  const hasNum = !!str(r.number).trim()
  const lines = Array.isArray(r.lines) ? r.lines : null
  const iw = Math.max(16, avail - 38)
  if (lines) {
    const bc = billedCount(lines)
    const lh = 'Line items (' + (bc === lines.length ? bc : (bc === 1 ? '1 item' : bc + ' items') + ', ' + lines.length + ' lines') + (narrow ? '; before tax)' : '; amounts before sales tax):')
    head.push(tx(lh, { bold: true }))
    if (narrow) head.push(Text({ dimColor: true, children: ['Item'] }), Text({ dimColor: true, children: ['  Qty x Price          Amount'] }))
    else head.push(Box({ flexDirection: 'row', columnGap: 2, children: [col(iw, 'Item', { bold: true }), col(8, 'Qty', { bold: true }, 1), col(12, 'Price', { bold: true }, 1), col(12, 'Amount', { bold: true }, 1)] }))
    head.push(rule())
  } else {
    head.push(tx('Line quantities, prices and amounts were left out to fit in one answer. ' + (hasNum ? 'Ask Claude for ' + title + ' to see its lines.' : 'Ask for a shorter period to see its lines.'), { dimColor: true }))
    if (str(r.item).trim()) head.push(tx('Items on this document (each name once):', { bold: true }), tx(str(r.item)))
  }
  foot.push(rule())
  if (r.subtotal) foot.push(tx((r.total ? 'Subtotal: ' : 'Subtotal (before tax): ') + fmtMoneyVal(r.subtotal, 'standard')))
  if (r.sales_tax_total) foot.push(tx('Sales Tax: ' + fmtMoneyVal(r.sales_tax_total, 'standard')))
  if (r.total) foot.push(tx('Total: ' + fmtMoneyVal(r.total, 'standard'), { bold: true }))
  foot.push(rule())
  if (!isNoSaveSection(sec)) {
    foot.push(Button({ key: 'qbd-det-save-' + i, label: 'Open in Excel', variant: 'primary', onPress: () => saveSection(io, i) }))
    foot.push(tx('Open in Excel saves the list: one row per document, with totals and item names, but no quantities or prices.' + (hasNum ? ' To save this document\'s lines, ask Claude for ' + title + ' and use Open in Excel there.' : ''), { dimColor: true }))
    foot.push(rule())
  }
  foot.push(nav('bot'))
  const drawLn = (ln, k) => {
    const it = str(ln && ln.item).trim()
    const desc = showDesc(ln)
    const rate = fmtMoneyVal(ln && ln.rate, 'unit')
    const qty = str(ln && ln.quantity).trim()
    const amt = fmtMoneyVal(ln && ln.amount, 'standard')
    const kids = []
    if (ln && ln.is_subtotal) {
      const subLab = it.toLowerCase() === 'subtotal' ? 'Subtotal' : 'Subtotal: ' + it
      kids.push(rule(), Box({ flexDirection: 'row', justifyContent: 'space-between', children: [Text({ bold: true, dimColor: true, children: [subLab] }), Text({ bold: true, dimColor: true, children: [amt] })] }))
      return Box({ key: 'qbd-det-ln-' + i + '-' + k, flexDirection: 'column', children: kids })
    }
    const primary = it || str(ln && ln.description).trim()
    if (narrow) {
      if (primary) kids.push(tx(primary))
      if (desc) desc.split(/\r?\n/).forEach((p) => kids.push(tx('  ' + p, { dimColor: true })))
      const leftBit = qty && rate ? '  ' + qty + ' x ' + rate : rate ? '  ' + (rate.endsWith('%') ? 'Rate ' : 'Price ') + rate : qty ? '  Qty ' + qty : ''
      if (leftBit || amt) kids.push(Box({ flexDirection: 'row', justifyContent: 'space-between', children: [Text({ children: [leftBit] }), Text({ children: [amt] })] }))
    } else {
      kids.push(Box({ flexDirection: 'row', columnGap: 2, children: [col(iw, primary, { wrap: 'wrap' }), col(8, qty, {}, 1), col(12, rate, {}, 1), col(12, amt, {}, 1)] }))
      if (desc) desc.split(/\r?\n/).forEach((p) => kids.push(tx('  ' + p, { dimColor: true })))
    }
    return Box({ key: 'qbd-det-ln-' + i + '-' + k, flexDirection: 'column', children: kids })
  }
  const fixedNodes = countNodes(head) + countNodes(foot)
  if (!lines || !lines.length) {
    const out = head.concat(foot)
    out.held = null
    out.rowsCost = 0
    out.spare = 0
    return out
  }
  const costs = lines.map((ln) => (ln && ln.is_subtotal ? 9 : (narrow ? 9 : 14) + (showDesc(ln) ? showDesc(ln).split(/\r?\n/).length * 2 : 0)))
  const totalCost = sumOf(costs)
  if (measure) {
    const out = head.concat(foot)
    out.held = null
    out.rowsCost = totalCost
    out.rowCount = lines.length
    out.spare = 0
    return out
  }
  const room = left === undefined ? Infinity : left - fixedNodes
  const pages = []
  if (totalCost <= room) pages.push([0, lines.length])
  else {
    for (let f = 0; f < lines.length;) {
      let t = f
      for (let u = ROW_STRIP_PARTS * 2; t < lines.length && u + costs[t] <= room; t++) u += costs[t]
      if (t === f) t = f + 1
      pages.push([f, t])
      f = t
    }
  }
  const start = sec.detailLine || 0
  const pAt = Math.max(0, pages.findLastIndex((p) => p[0] <= start))
  const [pFrom, pTo] = pages[pAt]
  const pageBar = (place) => {
    if (pages.length < 2) return []
    const btns = []
    if (pAt > 0) btns.push(Button({ key: 'qbd-det-pg-prev-' + place + '-' + i, label: 'Earlier lines', variant: 'secondary', onPress: () => { sec.detailLine = pages[pAt - 1][0]; io.invalidate('ui.render') } }))
    if (pAt < pages.length - 1) btns.push(Button({ key: 'qbd-det-pg-next-' + place + '-' + i, label: 'Later lines', variant: 'secondary', onPress: () => { sec.detailLine = pages[pAt + 1][0]; io.invalidate('ui.render') } }))
    return [Text({ children: ['Lines ' + (pFrom + 1) + ' to ' + pTo + ' of ' + lines.length + '.'] }), Box({ flexDirection: 'row', columnGap: 1, children: btns })]
  }
  const body = []
  for (let k = pFrom; k < pTo; k++) body.push(drawLn(lines[k], k))
  const out = head.concat(pageBar('top'), body, pageBar('bot'), foot)
  out.held = null
  out.rowsCost = totalCost
  out.rowCount = lines.length
  out.spare = 0
  return out
}

function drawSection(io, e, sec, i, ui, left, measure) {
  const { Box, Text, Button } = ui
  const n = sec.norm
  if (n && sec.detailRow != null && multiColOf(n)) {
    const cols = e && e.props && typeof e.props.bodyColumns === 'number' && e.props.bodyColumns > 0 ? e.props.bodyColumns : PANE_COLUMNS
    return renderDetail(io, sec, i, ui, cols, left, measure)
  }
  const out = []
  if (sec.title) out.push(Text({ bold: true, wrap: 'wrap', children: [String(sec.title)] }))
  if (sec.tool === 'what_were_worth' && sec.title) {
    const lines = Array.isArray(sec.lines) ? sec.lines : [sec.text || '']
    lines.forEach((x) => out.push(Text({ wrap: 'wrap', children: [String(x)] })))
    if (sec.saveHead) out.push(Button({ key: 'qbd-save-' + i, label: 'Open in Excel', variant: 'primary', onPress: () => saveSection(io, i) }))
    return out
  }
  if (!n) {
    if (Array.isArray(sec.lines)) sec.lines.forEach((x) => out.push(Text({ wrap: 'wrap', children: [String(x)] })))
    else out.push(Text({ wrap: 'wrap', children: [sec.text || ''] }))
    if (sec.saveHead) out.push(Button({ key: 'qbd-save-' + i, label: 'Open in Excel', variant: 'primary', onPress: () => saveSection(io, i) }))
    return out
  }
  if (n.rows.length === 0) {
    if (Array.isArray(sec.lines)) {
      sec.lines.forEach((x) => out.push(Text({ wrap: 'wrap', children: [String(x)] })))
    } else {
      out.push(Text({ bold: true, wrap: 'wrap', children: [headingText(n)] }))
      if (Array.isArray(n.totalsLines)) n.totalsLines.forEach((x) => out.push(Text({ wrap: 'wrap', children: [String(x)] })))
      n.notices.forEach((x) => out.push(Text({ wrap: 'wrap', children: [String(x)] })))
      if (n.savesPending) out.push(Button({ key: 'qbd-save-' + i, label: 'Open in Excel', variant: 'primary', onPress: () => saveSection(io, i) }))
    }
    return out
  }
  out.push(Text({ bold: true, wrap: 'wrap', children: [headingText(n)] }))
  if (Array.isArray(n.totalsLines)) n.totalsLines.forEach((x) => out.push(Text({ wrap: 'wrap', children: [String(x)] })))
  n.notices.forEach((x) => out.push(Text({ wrap: 'wrap', children: [String(x)] })))
  const btns = isNoSaveSection(sec) ? [] : [
    Button({ key: 'qbd-save-' + i, label: 'Open in Excel', variant: 'primary', onPress: () => saveSection(io, i) }),
  ]
  for (const [j, st] of nextStepsFor(n, sec.args).entries()) {
    btns.push(Button({ key: 'qbd-next-' + i + '-' + j, label: st.label(n), variant: 'secondary', onPress: () => nextStep(io, n.tool, j, st.text(n, sec.args) + (st.again ? ' ' + ASK_AGAIN : '')) }))
  }
  if (btns.length) {
    out.push(Box({ key: 'qbd-btns-' + i, flexDirection: 'column', children: btns }))
  }
  if (Array.isArray(sec.extraLines)) {
    sec.extraLines.forEach((x) => out.push(Text({ wrap: 'wrap', children: [String(x)] })))
  }
  const cols = e && e.props && typeof e.props.bodyColumns === 'number' && e.props.bodyColumns > 0 ? e.props.bodyColumns : PANE_COLUMNS
  const said = (needle) => n.notices.some((x) => String(x).indexOf(needle) === 0)
  const mid = []
  if (n.limited && !said(L1) && !said(L1_LIST)) mid.push(Text({ wrap: 'wrap', children: [LIST_TOOLS.indexOf(n.tool) >= 0 ? L1_LIST : L1] }))
  if (n.partial && !said('This is the first ') && !said('The first ') && !said('Ask the Books worked from the first ') && !said('To fit in one answer,') && !said('This report has ') && !said('QuickBooks sent every line of this report.') && !said('This comparison has ')) {
    const p1 = 'Ask the Books worked from the first ' + n.maxRows + ' of more than ' + n.maxRows + '. Ask me to narrow it by date or name.'
    mid.push(Text({ wrap: 'wrap', children: [p1] }))
  }
  const budget = left === undefined ? undefined : left - countNodes(out) - countNodes(mid)
  const strip = (pages, at, all, isHeld) => {
    const step = (id, label, sign, to) => {
      const shown = cols >= 60 ? label : sign
      const face = Text(to === null ? { dimColor: true, children: [shown] } : { bold: true, children: [shown] })
      const onPress = () => {
        sec.firstColumn = pages[to][0]
        io.invalidate('ui.render')
      }
      const key = 'qbd-cols-' + (isHeld ? 'held-' : '') + id + '-' + i
      return Box({ width: shown.length + 3, flexShrink: 0, justifyContent: 'center', children: [to === null ? face : Button({ key: key, label: label, variant: 'secondary', onPress: onPress, children: [face] })] })
    }
    const last = pages.length - 1
    const steps = last < 1 ? [] : [step('back', 'Earlier columns', '\u2039', at > 0 ? at - 1 : null), step('on', 'Later columns', '\u203a', at < last ? at + 1 : null), step('last', 'Last columns', '\u00bb', at < last ? last : null)]
    const save = isHeld && !isNoSaveSection(sec) ? [Button({ key: 'qbd-held-save-' + i, label: 'Open in Excel', variant: 'primary', onPress: () => saveSection(io, i) })] : []
    if (!steps.length && !save.length) return []
    const [from, to] = pages[at] || [0, 0]
    return [Box({ flexDirection: 'row', columnGap: 1, height: isHeld && e.surface === 'desktop' ? 2.5 : 2, alignItems: 'flex-end', flexShrink: 0, children: save.concat(steps) })]
      .concat(steps.length ? [Text({ wrap: 'truncate-end', children: [(to - from === 1 ? 'Column ' + to : 'Columns ' + (from + 1) + ' to ' + to) + ' of ' + all + '.'] })] : [])
  }
  const openRow = (rowIdx) => {
    sec.detailRow = rowIdx
    sec.lastOpenedRow = rowIdx
    sec.detailLine = 0
    io.invalidate('ui.render')
  }
  const table = tableRows(n, i, cols, ui, budget, e && e.surface, sec.firstColumn || 0, strip, sec.firstRow || 0, openRow, sec.lastOpenedRow)
  const rowStrip = (place) => {
    const { rowPages: pages, rowAt: at } = table
    if (pages.length < 2 || !table.shown) return []
    const step = (id, label, to) => Button({ key: 'qbd-rows-' + id + '-' + place + '-' + i, label: label, variant: 'secondary', onPress: () => {
      sec.firstRow = pages[to].from
      if (((e.props || {}).scroll || {}).offset > 0 && (e.surface === 'desktop' || e.surface === 'terminal')) io.toTop()
      io.invalidate('ui.render')
    } })
    const said = (x) => String(x).replace(/\B(?=(\d{3})+$)/g, ',')
    const steps = (at > 0 ? [step('back', 'Earlier lines', at - 1)] : []).concat(at < pages.length - 1 ? [step('on', 'Later lines', at + 1)] : [])
    return [Text({ wrap: 'wrap', children: ['Lines ' + said(pages[at].from + 1) + ' to ' + said(Math.min(pages[at].to, table.lines)) + ' of ' + said(table.lines) + '.'] }), Box({ flexDirection: cols < 31 ? 'column' : 'row', columnGap: 1, children: steps })]
  }
  out.push(...rowStrip('top'))
  if (table.shown > 0 || table.total === 0 || measure) for (const row of table.rows) out.push(row)
  out.held = { at: table.headAt < 0 ? -1 : out.length - table.rows.length + table.headAt, end: out.length, strip: () => strip(table.pages, table.at, table.columns, true), head: () => table.head('qbd-held-head-' + i) }
  out.rowsCost = table.rowsCost
  out.spare = table.spare
  out.push(...rowStrip('end'))
  for (const x of mid) out.push(x)
  return out
}

function linesHigh(x, width) {
  if (typeof x === 'string') return 1
  const p = x.props || {}
  const w = p.width || width
  if (x.type === 'Text') return linesOf(x.children.join(''), Math.round(w * 1.1))
  if (x.type === 'Button') return 1.5
  const high = x.children.map((c) => linesHigh(c, w))
  return Math.max(p.minHeight || p.height || 0, p.flexDirection === 'column' ? sumOf(high) : p.flexWrap ? linesOf(findTexts(x), w) : Math.max(0, ...high))
}
const findTexts = (x) => (typeof x === 'string' ? x : (x.children || []).map(findTexts).join(' '))

function heldBlock(e, drawn, ui) {
  const offset = (e.props && e.props.scroll && e.props.scroll.offset) || 0
  if (!(offset > 0) || (e.surface !== 'desktop' && e.surface !== 'terminal')) return null
  const high = (list) => sumOf(list.map((x) => linesHigh(x, e.props.bodyColumns)))
  let y = 0
  let bits = []
  for (const parts of drawn) {
    const at = parts.map((x) => {
      const top = y
      y += linesHigh(x, e.props.bodyColumns)
      return top
    })
    const held = parts.held
    const from = held ? parts.findIndex((x) => String((x.props || {}).key).indexOf('qbd-btns-') === 0) : 0
    if (offset < at[0]) break
    bits = held && offset >= at[Math.max(0, from)] ? held.strip() : []
    const titled = held && held.at >= 0 && offset + high(bits) + 1 >= at[held.at] ? bits.concat(held.head()) : bits
    if (held && offset + high(titled) + 1 < (held.end < at.length ? at[held.end] : y)) bits = titled
    if (parts !== drawn[drawn.length - 1] && offset + high(bits) + 1 >= y) bits = []
  }
  return bits.length ? ui.Box({ key: 'qbd-held', position: 'absolute', top: e.surface === 'desktop' ? offset - 0.5 : offset, left: 0, right: 0, flexDirection: 'column', backgroundColor: ZEBRA_KEY, children: bits }) : null
}

const MIN_KEPT_ROWS = 3
function sectionSize(io, e, sec, i, ui) {
  try {
    const parts = drawSection(io, e, sec, i, ui, -1e9, true)
    const fixed = countNodes(parts) + (parts.spare || 0)
    if (!parts.rowsCost) return { full: fixed, floor: fixed }
    const denom = parts.rowCount || sec.norm.rows.length || 1
    return { full: fixed + parts.rowsCost, floor: Math.min(fixed + parts.rowsCost, Math.ceil(fixed + ROW_STRIP_PARTS + (MIN_KEPT_ROWS * parts.rowsCost) / denom)) }
  } catch (err) {
    return { full: 0, floor: 0 }
  }
}
function sharesOf(sizes, room) {
  const out = sizes.map((x) => x.full)
  let long = sizes.map((x, k) => k)
  while (long.length) {
    const fair = Math.floor(room / long.length)
    const settled = long.filter((k) => sizes[k].full <= fair || sizes[k].floor >= fair)
    for (const k of settled.length ? settled : long) {
      out[k] = settled.length ? (sizes[k].full <= fair ? sizes[k].full : sizes[k].floor) : fair
      room -= out[k]
    }
    long = settled.length ? long.filter((k) => settled.indexOf(k) < 0) : []
  }
  return out
}

function venvCandidates(root, dataEnv, pluginName) {
  const out = []
  const slash = (x) => {
    let t = String(x).replace(/\\/g, '/')
    while (t.endsWith('/')) t = t.slice(0, -1)
    return t
  }
  const id = (x) => String(x).replace(/[^a-zA-Z0-9_-]/g, '-')
  if (dataEnv) out.push(slash(dataEnv) + '/envs')
  const parts = slash(root || '').split('/')
  const at = parts.lastIndexOf('plugins')
  if (at > 0) {
    const data = parts.slice(0, at + 1).join('/') + '/data/'
    const kind = parts[at + 1]
    if (kind === 'cache' && parts.length >= at + 4) out.push(data + id(parts[at + 3] + '-' + parts[at + 2]) + '/envs')
    if (kind === 'synced' && parts.length >= at + 4) out.push(data + id(parts[at + 3] + '-synced') + '/envs')
    if (kind === 'marketplaces' && parts.length >= at + 4) out.push(data + id(parts[at + 3] + '-' + parts[at + 2]) + '/envs')
    if (pluginName) {
      out.push(data + id(String(pluginName) + '-synced') + '/envs')
      out.push(data + id(String(pluginName) + '-inline') + '/envs')
    }
  }
  return out
}

async function lockId(io) {
  try {
    let root = String(io.root || '').replace(/\\/g, '/')
    while (root.endsWith('/')) root = root.slice(0, -1)
    const r = await io.readFile(root + '/uv.lock', { as: 'bytes' })
    if (!r || typeof r.base64 !== 'string') return ''
    const bin = atob(r.base64)
    const bytes = new Uint8Array(bin.length)
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i)
    const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))
    let hex = ''
    const HEX = '0123456789abcdef'
    for (let i = 0; i < 8; i++) hex += HEX[digest[i] >> 4] + HEX[digest[i] & 15]
    return hex
  } catch (err) {
    return ''
  }
}

async function isPythonMissing(io) {
  const cands = venvCandidates(io.root, await io.dataEnv(), io.pluginName)
  if (!cands.length) return null
  const id = await lockId(io)
  if (!id) {
    io.lockUnreadable = true
    return true
  }
  for (const c of cands) {
    try {
      if (await io.exists(c + '/' + id)) return false
    } catch (err) {
    }
  }
  return true
}

function stopEnvBuildPoll() {
  if (envBuildTimer) {
    try { envBuildTimer.cancel() } catch (ignore) {}
    envBuildTimer = null
  }
}

async function checkEnvBuilding(io) {
  const cands = venvCandidates(io.root, await io.dataEnv(), io.pluginName)
  if (!cands.length) return false
  const id = await lockId(io)
  if (!id) return false
  for (const c of cands) {
    try {
      if (await io.exists(c + '/' + id + '/Scripts/python.exe')) return false
    } catch (ignore) {}
  }
  let sawState = false
  for (const c of cands) {
    try {
      const raw = await io.readFile(c + '/' + id + '.json')
      const text = typeof raw === 'string' ? raw : raw && typeof raw.text === 'string' ? raw.text : raw && typeof raw.content === 'string' ? raw.content : ''
      if (!text) continue
      const st = JSON.parse(text)
      if (!st || typeof st !== 'object' || (st.id && st.id !== id)) continue
      sawState = true
      if (st.state === 'failed' || st.state === 'done') return false
      if (st.state === 'building') return true
    } catch (ignore) {}
  }
  if (sawState) return false
  return !serverMissing
}

async function readEnvBuildLimitMs(io) {
  try {
    let root = String(io.root || '').replace(/\\/g, '/')
    while (root.endsWith('/')) root = root.slice(0, -1)
    const raw = await io.readFile(root + '/hooks/prepare_env.py')
    const text = typeof raw === 'string' ? raw : raw && typeof raw.text === 'string' ? raw.text : raw && typeof raw.content === 'string' ? raw.content : ''
    const re = /^DEADLINE_S\s*(?::\s*[A-Za-z_]\w*\s*)?=\s*(\d+(?:\.\d+)?)\s*(?:#.*)?$/gm
    let m = null
    let last = null
    while ((m = re.exec(text)) !== null) last = m
    if (!last) return 0
    const secs = Number(last[1])
    return isFinite(secs) && secs >= 60 ? Math.round(secs * 1000) + ENV_BUILD_MARGIN_MS : 0
  } catch (ignore) {
    return 0
  }
}

async function serverConnected(io) {
  let sawNo = false
  for (const name of SERVER_NAMES) {
    try {
      const r = await io.connect(name)
      await diag(io, 'session connect(' + name + '): ' + (r && r.isConnected === true ? 'isConnected true' : r && r.isConnected === false ? 'not connected yet (Claude answered: ' + reasonWord(r.reason) + ')' : 'no usable answer'))
      if (r && r.isConnected === true) {
        if (r.server && !engineName) engineName = r.server
        markServerUp(io)
        return true
      }
      if (r && r.isConnected === false) sawNo = true
    } catch (err) {
      await diagNow(io, 'session connect(' + name + '): threw: ' + errLine(err))
    }
  }
  return sawNo ? false : null
}

function markServerUp(io) {
  const changed = !serverUp && serverMissing
  serverUp = true
  if (changed) {
    try {
      io.invalidate('ui.render')
    } catch (ignore) {}
  }
}

function setupNeeded() {
  return !serverUp && serverMissing && !setupHeld
}

const CONNECT_TRY_MS = [5000, 10000, 15000]
let connectTimer = null
let connectBusy = false
let setupHeld = false
let triesFired = 0
let triesArmed = 0
let busyGen = 0
let lastTryMs = 0
let startWaitMs = 30000
let startWaitHow = 'unset'
function tryTimes() {
  return CONNECT_TRY_MS.concat([startWaitMs + 15000])
}
function releaseHold(io, gen) {
  if (gen !== chatGen || !setupHeld || connectBusy || triesArmed === 0 || triesFired < triesArmed) return
  setupHeld = false
  if (!serverUp && serverMissing) {
    try { io.invalidate('ui.render') } catch (ignore) {}
    diagNow(io, 'setup sentence shown: no try found the program connected (' + triesFired + ' tries) after ' + lastTryMs + ' ms').catch(() => {})
  }
}
let startSeq = 0
async function retryConnect(io, gen, why) {
  if (gen !== chatGen || serverUp || !serverMissing || connectBusy) return
  connectBusy = true
  busyGen = gen
  try {
    const r = await serverConnected(io)
    if (r === true) serverMissing = false
    await diag(io, 'connect retry (' + why + '): connected=' + (r === true ? 'true' : r === false ? 'false' : 'unknown'))
  } catch (ignore) {
  } finally {
    if (busyGen === gen) connectBusy = false
  }
}

function modeDiag(io, line) {
  try {
    diag(io, line).catch(() => {})
  } catch (ignore) {}
}

const KNOWN_MS = 10 * 60 * 1000
const NO_FIGURE_TOOLS = ['which_company_is_open', 'check_setup', 'save_report_as_excel']
let knownFigures = new Map()
let turnFigures = false
let turnQbTool = false
let turnGoodQbTool = false
let turnLabels = []
let turnUntraced = 0
let booksQuestion = false
const NO_FIGURE_SKILLS = ['set-up-ask-the-books', 'check-setup', 'save-as-excel']
const PYTHON_VERSION_RE = /\bPython\s+\d+\.\d+(?:\.\d+)?/g
const EXEMPT_ANSWER_RE = /I did not work (?:this )?out|I can check [^.\n]+ with the current Ask the Books tools, but I can(?:not|['\u2019]t)|I can show you what QuickBooks has for it, but I'm not able to change anything in QuickBooks|I cannot check a bill against it|You open it from QuickBooks' own reports|I work only from the figures already in your QuickBooks reports|I cannot reach QuickBooks from this kind of conversation|Ask the Books is not running in this chat|Set up Ask the Books/
const EXEMPT_WHOLE_RE = /^(?:Nothing was calculated\.|I could not use .{1,32}, because it is larger than 999,999,999\.99, the largest amount I work with\.)$/
const MONEY_RE = /(?<![\d.,])\(\$\s?\d[\d,]*(?:\.\d+)?\)|(?<![\d.,])-\s*\$\s?\d[\d,]*(?:\.\d+)?|\$\s?(?:-?\d[\d,]*(?:\.\d+)?|\(\d[\d,]*(?:\.\d+)?\))|(?<![\d.,])\(\d[\d,]*\.\d{2}\)(?!\d)|(?<![\d.,])-?\(?\d[\d,]*\.\d{2}(?!\d)/g
const PERCENT_RE = /(?:\(\s*-?\d[\d,]*(?:\.\d+)?\s?(?:%|percent)\s*\)|(?<![\d.,])-\d[\d,]*(?:\.\d+)?\s?(?:%|percent)|\b\d[\d,]*(?:\.\d+)?\s?(?:%|percent))/g
const NUMBER_RE = /(?<![\d.,-])\(\s*\$?\s*-?\d[\d,]*(?:\.\d+)?\s*\)|(?<![\d.,-])-\$?\s*\d[\d,]*(?:\.\d+)?|\$\s*-\d[\d,]*(?:\.\d+)?|\$\s*\(\s*\d[\d,]*(?:\.\d+)?\s*\)|\d[\d,]*(?:\.\d+)?/g
const NEG_SIGN_RE = /^\s*(?:-|\(|\$\s*[-(])/
function canonNumber(t) {
  const raw = String(t)
  const neg = NEG_SIGN_RE.test(raw)
  const x = raw.replace(/[,\s$()-]/g, '')
  const parts = x.split('.')
  const whole = parts[0].replace(/^0+(?=\d)/, '')
  const frac = (parts[1] || '').replace(/0+$/, '')
  const mag = frac ? whole + '.' + frac : whole
  if (!mag || mag === '0') return '0'
  return neg ? '-' + mag : mag
}
function stringsOf(v, out) {
  if (typeof v === 'string') out.push(v)
  else if (typeof v === 'number') out.push(String(v))
  else if (Array.isArray(v)) v.forEach((x) => stringsOf(x, out))
  else if (v && typeof v === 'object') Object.keys(v).forEach((k) => stringsOf(v[k], out))
  return out
}
const FREE_TEXT_KEYS = ['label', 'name', 'customer', 'vendor', 'item', 'account', 'job'].concat(['full_name', 'memo', 'description', 'contact', 'phone', 'account_number', 'email', 'bill_to', 'ship_to', 'address', 'company', 'terms', 'search', 'search_label', 'report_scope', 'record_ref', 'candidates', 'ranking', 'payment_method', 'deposit_to', 'tax_code', 'check_number'])
const FREE_TEXT_COLUMNS = ['memo', 'description', 'name', 'terms', 'num', 'aging', 'date', 'due date', 'p. o. #', 'days late']
const FREE_TEXT_MAX = 2000
let readTexts = []
function figureStringsOf(v, out, skipped, keepDescription, key, depth, termsOut) {
  if (key === 'column_period' || key === 'comparison_table' || key === 'months_by_income' || key === 'subtotal_lines' || key === 'quantity' || key === 'panel_money_columns') return out
  const d = depth || 0
  if (d > 12) return out
  if (key === 'rate' && typeof v === 'string' && v.trim().endsWith('%')) {
    if (termsOut) termsOut.push(v)
    return out
  }
  if (key !== undefined && FREE_TEXT_KEYS.indexOf(key) >= 0 && !(keepDescription && key === 'description')) {
    if (key === 'terms' && termsOut) stringsOf(v, termsOut)
    return stringsOf(v, skipped)
  }
  if (typeof v === 'string') out.push(v)
  else if (typeof v === 'number') out.push(String(v))
  else if (Array.isArray(v)) v.forEach((x) => figureStringsOf(x, out, skipped, keepDescription, undefined, d + 1, termsOut))
  else if (v && typeof v === 'object') {
    Object.keys(v).forEach((k) => {
      if (key === 'values' && FREE_TEXT_COLUMNS.indexOf(String(k).toLowerCase()) >= 0) {
        if (String(k).toLowerCase() === 'terms' && termsOut) stringsOf(v[k], termsOut)
        stringsOf(v[k], skipped)
      } else figureStringsOf(v[k], out, skipped, keepDescription, k, d + 1, termsOut)
    })
  }
  return out
}
const TERMS_PERCENT_MARK = 'p'
function knownTermsPercent(termTexts, nowMs) {
  for (const t of termTexts) {
    for (const m of String(t).match(PERCENT_RE) || []) knownFigures.set(TERMS_PERCENT_MARK + canonNumber(m.replace(/\s?(?:%|percent)\s*(\)?)$/i, '$1')), nowMs)
  }
}
function keepReadTexts(skipped, nowMs) {
  for (const t of skipped) {
    const figs = (t.match(MONEY_RE) || []).concat(t.match(PERCENT_RE) || [])
    if (!figs.length) continue
    const rest = figs.reduce((x, f) => x.split(f).join(' '), t)
    if ((rest.match(/[A-Za-z]/g) || []).length >= 3) readTexts.push({ t: t.trim(), at: nowMs })
  }
  if (readTexts.length > FREE_TEXT_MAX) readTexts = readTexts.slice(-FREE_TEXT_MAX)
}
function quotedWholeRemoved(t, nowMs) {
  const live = readTexts.filter((x) => nowMs - x.at <= KNOWN_MS && nowMs >= x.at).map((x) => x.t)
  if (!live.length) return t
  const uniq = Array.from(new Set(live)).sort((a, b) => b.length - a.length)
  for (const v of uniq) {
    if (v.length === 0 || t.indexOf(v) < 0) continue
    const esc = v.replace(/[.*+?^\x24{}()|[\]\\]/g, '\\\x24&')
    t = t.replace(new RegExp('(?<![\\w])' + esc + '(?![\\w])', 'g'), ' ')
  }
  return t
}
function recordFigures(tool, ran, nowMs) {
  if (tool === 'calculate' && ran && (ran.isError === true || isCalcRefusal(tool, ran)) && ran.deny === undefined && typeof ran.text === 'string' && typeof nowMs === 'number') {
    const said = (ran.isError !== true && unpackResult({ content: [{ type: 'text', text: ran.text }], isError: false }).structured || {}).text
    for (const m of (typeof said === 'string' ? said : ran.text).match(NUMBER_RE) || []) knownFigures.set(canonNumber(m), nowMs)
    return
  }
  if (tool === 'save_report_as_excel' && ran && ran.deny === undefined && typeof nowMs === 'number') {
    const sv = unpackResult({ content: [{ type: 'text', text: typeof ran.text === 'string' ? ran.text : '' }], isError: false }).structured
    for (const said of ran.isError === true ? [ran.text] : sv && Array.isArray(sv.notices) ? sv.notices : []) for (const m of String(said).match(NUMBER_RE) || []) knownFigures.set(canonNumber(m), nowMs)
    return
  }
  if (NO_FIGURE_TOOLS.indexOf(tool) >= 0 || !ran || ran.isError === true || ran.deny !== undefined || typeof nowMs !== 'number') return
  const r = unpackResult({ content: [{ type: 'text', text: typeof ran.text === 'string' ? ran.text : '' }], isError: false })
  const skipped = []
  const keepDesc = tool === 'get_transaction' && !!r.structured && r.structured.source_request === 'ReceivePaymentQueryRq'
  const termTexts = []
  const strings = figureStringsOf(r.structured, [], skipped, keepDesc, undefined, 0, termTexts)
  if (!r.structured) strings.push(r.text || '')
  const joined = strings.join('\n')
  for (const m of joined.match(NUMBER_RE) || []) knownFigures.set(canonNumber(m), nowMs)
  try {
    knownTermsPercent(termTexts, nowMs)
  } catch (ignore) {}
  for (const [n, at] of knownFigures) if (nowMs - at > KNOWN_MS) knownFigures.delete(n)
  try {
    keepReadTexts(skipped, nowMs)
  } catch (ignore) {}
  if (((joined + '\n' + skipped.join('\n')).match(MONEY_RE) || []).length) turnFigures = true
  if (tool === 'calculate' && r.structured && Array.isArray(r.structured.notices)) {
    for (const notice of r.structured.notices) if (typeof notice === 'string' && notice.trim()) turnLabels.push(notice)
  }
}
function untracedFigures(answer, nowMs) {
  let text = String(answer).replace(PYTHON_VERSION_RE, '')
  try {
    text = quotedWholeRemoved(text, nowMs)
  } catch (ignore) {}
  const known = new Set([...knownFigures].filter(([, at]) => nowMs - at <= KNOWN_MS && nowMs >= at).map(([n]) => n))
  const unknown = []
  const seen = new Set()
  const check = (written) => {
    const w = written.trim().replace(/,+$/, '')
    const bare = w.replace(/\s?(?:%|percent)\s*(\)?)$/i, '$1')
    const c = canonNumber(bare)
    const key = (bare === w ? 'm' : 'p') + c
    const matched = known.has(c) || (c.charAt(0) !== '-' && known.has('-' + c))
    const termsPercent = bare !== w && (known.has(TERMS_PERCENT_MARK + c) || (c.charAt(0) !== '-' && known.has(TERMS_PERCENT_MARK + '-' + c)))
    if (!matched && !termsPercent && !seen.has(key)) {
      seen.add(key)
      unknown.push(w)
    }
  }
  for (const m of text.match(MONEY_RE) || []) check(m)
  for (const m of text.match(PERCENT_RE) || []) check(m)
  return unknown
}
const CONTACT_SENTENCE = 'To talk about what your business needs from Ask the Books, write to AsktheBooks@strattek.com.'
const BOOKS_STRONG_RE = /\b(?:ask the books|quick ?books|qbd|company file|profit (?:and|&) loss|p ?& ?l|balance sheet|(?:a\/r|a\/p|ar|ap) aging|aging (?:summary|detail|report)|accounts? (?:receivable|payable)|chart of accounts|sales by (?:customer|item)|expenses by (?:vendor|account)|job profitab\w*|open invoices?|unpaid (?:invoices?|bills?)|bills? to pay|sales orders?|purchase orders|(?:open|our|my|show|list|check|find) purchase order\b|purchase order (?:#|\d|num)|owes? us|owed (?:to )?us|owing us|who do we owe|(?:what|how much) do we owe|customers? (?:who )?(?:owe|are late|late paying|overdue|past due)|late[- ]paying customers?|overdue (?:invoices?|bills?)|past due (?:invoices?|bills?)|vendors? we owe|[a-z0-9&.]+'s balance\b|spend (?:with|by vendor)\b|spent (?:with|by vendor)\b)/i
const BOOKS_WEAK_RE = /\b(?:sales|revenue|income|expenses?|spending|spend|spent|vendors?|customers?|cash|bank|deposits?|payments?|paid|bills?|invoices?|estimates?|stock|inventory|reorder|items?|low on|balance|terms|price|budget|forecast|margin|profit|payroll|wages|salar(?:y|ies)|what-if|books|ledger|accounts?|overdue|past due)\b/i
const BOOKS_PERIOD_RE = /\b(?:today|this (?:week|month|quarter|year)|last (?:week|month|quarter|year)|year to date|ytd|fiscal|q[1-4]|(?:january|february|march|april|june|july|august|september|october|november|december),? \d{4})\b/i
const BOOKS_MONEY_RE = /\$\s?\d|\b\d{1,3}(?:,\d{3})+(?:\.\d{2})?\b|\b\d+\.\d{2}\b/
const BOOKS_DESKTOP_EXPLICIT_RE = /\b(?:ask the books|quick ?books\s+(?:desktop|enterprise)|qbd|company file)\b/i
const BOOKS_NON_DESKTOP_RE = /\b(?:quick ?books\s+online|qbo|xero|netsuite|freshbooks|sage(?:\s+(?:50|100|300|intacct|accounting))?|wave(?:\s+(?:accounting|apps?))?|sql query|in (?:my|our|this|the) (?:code|app|repo|project|pdf)|(?:module|section|schema|template) (?:in|of))\b/i
function aboutTheBooks(text, chatHasBooks) {
  if (typeof text !== 'string' || text.trim() === '') return false
  if (BOOKS_NON_DESKTOP_RE.test(text) && !BOOKS_DESKTOP_EXPLICIT_RE.test(text)) return false
  if (BOOKS_STRONG_RE.test(text)) return true
  if (chatHasBooks !== true) return false
  return BOOKS_WEAK_RE.test(text) || BOOKS_PERIOD_RE.test(text) || BOOKS_MONEY_RE.test(text)
}
const chatSessions = new Map()
function chatState(sid) {
  const key = typeof sid === 'string' && sid ? sid : 'default'
  let s = chatSessions.get(key)
  if (!s) {
    s = { booksChat: false, qbToolRan: false, contactShown: false }
    chatSessions.set(key, s)
  }
  return s
}
async function readSessionId(getId) {
  try {
    const sid = await getId()
    if (typeof sid === 'string' && sid) return sid
  } catch (ignore) {}
  return 'default'
}
const SCOPE_REFUSAL_RE = /I can check (?!the other parts\b|the parts Ask the Books reads\b)[^.\n]+ with the current Ask the Books tools, but I can(?:not|['\u2019]t)\b|I can show you what QuickBooks has for it, but I'm not able to change anything in QuickBooks|I work only from the figures already in your QuickBooks reports, so I do not make a forecast|You open it from QuickBooks' own reports|I cannot check a bill against it/i
const NON_B1_REFUSAL_RE = new RegExp(SCOPE_REFUSAL_RE.source.slice(SCOPE_REFUSAL_RE.source.indexOf('I can show')), 'i')
function isScopeRefusal(answer, isTurnFigures) {
  if (typeof answer !== 'string' || !SCOPE_REFUSAL_RE.test(answer)) return false
  if (!NON_B1_REFUSAL_RE.test(answer)) {
    if (isTurnFigures === true) return false
    const body = answer.trim().replace(/^(?:#{1,6}\s+[^\n]+|\*\*[^\n*]+\*\*)(?:\r?\n)+/, '').trim()
    if (!/^I can check\b/i.test(body)) return false
  }
  return true
}
const CALC_REFUSAL_RE = /^(?:I did not work (?:this )?out|I could not (?:read|use) |A figure was missing from the request|One of the figures could not be read|QuickBooks says this sign-in sees only some kinds of transactions|Part of the list this what-if needs was left out|The gross profit for this period is zero or below|QuickBooks shows .{1,80} of 0\.00 for this period|The percent change is not worked out|The share is not worked out)/
function isCalcRefusal(tool, ran) {
  if (tool !== 'calculate' || !ran || ran.deny !== undefined || ran.isError === true || typeof ran.text !== 'string') return false
  const r = unpackResult({ content: [{ type: 'text', text: ran.text }], isError: false })
  if (r.structured && typeof r.structured === 'object') return r.structured.refusal === true
  return CALC_REFUSAL_RE.test(String(r.text).trim())
}
function exemptRemainder(answer) {
  const parts = String(answer).trim().split(/(?<=[.!?])\s+/)
  const kept = parts.filter((x) => !EXEMPT_ANSWER_RE.test(x) && !EXEMPT_WHOLE_RE.test(x.trim()) && x.trim() !== CONTACT_SENTENCE)
  if (!turnFigures && kept.length > 0 && /\?$/.test(kept[kept.length - 1].trim())) kept.pop()
  return kept.join(' ')
}
function turnEndNote(answer, nowMs, cs) {
  turnUntraced = 0
  const s = cs || chatState('default')
  const lines = []
  const flat = (s0) => String(s0).replace(/\s+/g, ' ').trim()
  const said = flat(answer)
  for (const label of turnLabels) if (said.indexOf(flat(label)) < 0 && lines.indexOf(label) < 0) lines.push(label)
  const figureCheck = s.qbToolRan && (booksQuestion || turnQbTool || turnFigures)
  if (typeof nowMs === 'number' && figureCheck) {
    const rest = exemptRemainder(answer)
    const scan = turnFigures ? answer : rest
    const unknown = untracedFigures(scan, nowMs)
    turnUntraced = unknown.length
  }
  const addr = CONTACT_SENTENCE.slice(CONTACT_SENTENCE.lastIndexOf(' ') + 1, -1).toLowerCase()
  if (said.toLowerCase().indexOf(addr) >= 0) s.contactShown = true
  else if (isScopeRefusal(answer, turnFigures) && !s.contactShown) {
    lines.push(CONTACT_SENTENCE)
    s.contactShown = true
  }
  return lines.join('\n')
}

function resetChatState(keepFigures) {
  reportWaiting = false
  waitingText = ''
  turnUntraced = 0
  footerTool = false
  footerText = ''
  labelText = ''
  waitingCount = 0
  askOpen = false
  replySawTool = false
  turnGen++
  cancelHeldClear()
  sessionGen++
  chatGen++
  shownIds = new Set()
  if (!keepFigures) {
    knownFigures = new Map()
    readTexts = []
  }
  turnFigures = false
  turnQbTool = false
  turnGoodQbTool = false
  turnLabels = []
  booksQuestion = false
  turnHadWords = false
  turnSaveCalled = false
  callOrderSeq = 0
  callWait.clear()
  stopRemembered = false
  noQbOpen = 0
  stillFloor = 0
  envBuilding = false
  envBuildElapsedMs = 0
  envBuildLimitMs = 0
  stopEnvBuildPoll()
  const stillWasOn = clearStill()
  const nextWasOn = !!(nextRec.list.length || nextRec.line)
  stopwatch = null
  addonSubmit = null
  sendLock = false
  nextRec = { gen: -1, list: [] }
  answeredGen = -1
  plantedGen = -1
  view = null
  pendingPane = []
  return stillWasOn || nextWasOn
}

export function register(on) {
  let envDeadlineWarnedSeq = 0
  function scheduleEnvPoll(sio, io, afterFn, myEnvSeq) {
    stopEnvBuildPoll()
    if (!envBuilding || myEnvSeq !== envPollSeq) return
    const hasLimit = envBuildLimitMs > 0
    if (hasLimit && envBuildElapsedMs >= envBuildLimitMs) {
      envBuilding = false
      io.invalidate('ui.render')
      return
    }
    if (!hasLimit && envDeadlineWarnedSeq !== myEnvSeq) {
      envDeadlineWarnedSeq = myEnvSeq
      try { diag(io, 'env build deadline unreadable: polling without short cap').catch(() => {}) } catch (ignore) {}
    }
    const stepMs = envBuildElapsedMs < ENV_BUILD_SLOW_AFTER_MS ? ENV_BUILD_POLL_MS : ENV_BUILD_POLL_SLOW_MS
    try {
      envBuildTimer = afterFn(stepMs, () => {
        stopEnvBuildPoll()
        if (myEnvSeq !== envPollSeq) return
        envBuildElapsedMs += stepMs
        if (hasLimit && envBuildElapsedMs >= envBuildLimitMs) {
          envBuilding = false
          io.invalidate('ui.render')
          return
        }
        refreshEnvBuild(sio, io, afterFn, myEnvSeq, true).then(() => {
          if (myEnvSeq === envPollSeq) io.invalidate('ui.render')
        }).catch(() => {})
      })
    } catch (ignore) {
      envBuildTimer = null
    }
  }
  async function refreshEnvBuild(sio, io, afterFn, myEnvSeq, allowPoll) {
    if (myEnvSeq !== envPollSeq) return
    const building = await checkEnvBuilding(sio)
    if (myEnvSeq !== envPollSeq) return
    envBuilding = building
    if (envBuilding && allowPoll) scheduleEnvPoll(sio, io, afterFn, myEnvSeq)
    else stopEnvBuildPoll()
  }
  on('session.start', async ($, e, next) => {
    sessionAnswered = false
    sizeDiagDone = false
    logAfter = (ms, fn) => $.clock.after(ms, fn)
    chatSessions.clear()
    if (resetChatState()) { try { $.ui.invalidate('ui.render') } catch (ignore) {} }
    if (connectTimer) {
      for (const h of connectTimer) {
        try { h.cancel() } catch (ignore) {}
      }
    }
    connectTimer = null
    connectBusy = false
    setupHeld = false
    triesFired = 0
    triesArmed = 0
    startWaitMs = 30000
    startWaitHow = 'unset'
    const startGen = chatGen
    const mySeq = ++startSeq
    const verState = { firstWrote: false }
    try {
      const vio = {
        root: $.plugin.root,
        storeDiag: (body) => $.store.set('modDiagnostics', body), loadDiag: () => $.store.get('modDiagnostics'),
        readFile: (path) => $.fs.read(path),
      }
      readPluginVersion(vio, verState).catch(() => {})
    } catch (ignore) {}
    try {
      const v = await $.session.version()
      sizeOk = sizeOkFor(v && typeof v === 'object' ? v.version : v)
      versionRaw = String(JSON.stringify(v)).slice(0, 120)
    } catch (ignore) {
      sizeOk = false
      versionRaw = 'unavailable'
    }
    try {
      const raw = await $.env.get('MCP_TIMEOUT')
      if (raw === undefined || raw === null) startWaitHow = 'unset'
      else if (/^[0-9]+$/.test(String(raw)) && Number(raw) >= 1000 && Number(raw) <= 600000) {
        startWaitMs = Number(raw)
        startWaitHow = 'accepted'
      } else startWaitHow = 'rejected'
    } catch (ignore) {
      startWaitHow = 'rejected'
    }
    const io = {
      connect: (n) => $.mcp.connect(n),
      root: $.plugin.root,
      storeDiag: (body) => $.store.set('modDiagnostics', body), loadDiag: () => $.store.get('modDiagnostics'),
      log: (m) => $.ui.log(m, { to: 'debug' }),
      invalidate: (a) => $.ui.invalidate(a),
      now: () => $.clock.now(),
    }
    try {
      const ia = e && e.isInteractive === true ? 'true' : e && e.isInteractive === false ? 'false' : 'unknown'
      const offMin = -new Date().getTimezoneOffset()
      const offSign = offMin < 0 ? '-' : '+'
      const offAbs = Math.abs(offMin)
      const offset = offSign + String(Math.floor(offAbs / 60)).padStart(2, '0') + ':' + String(offAbs % 60).padStart(2, '0')
      verState.firstWrote = true
      diag(io, 'session start: chat ' + chatGen + ' since Claude started; add-on ' + pluginVersion + ' (' + installWord(io.root) + '); stamps are UTC, summary clock times are local, UTC offset ' + offset + '; isInteractive=' + ia).catch(() => {})
    } catch (ignore) {}
    try {
      diag(io, 'start wait: ' + startWaitMs + ' (MCP_TIMEOUT ' + startWaitHow + ')').catch(() => {})
    } catch (ignore) {}
    try {
      const sio = {
        root: $.plugin.root,
        pluginName: $.plugin.name,
        dataEnv: () => $.env.get('CLAUDE_PLUGIN_DATA'),
        exists: (p) => $.fs.exists(p),
        readFile: (path, opts) => $.fs.read(path, opts),
      }
      let rawCheck = 'threw'
      try {
        const raw = await isPythonMissing(sio)
        rawCheck = String(raw)
        pythonMissing = raw === true
      } catch (err) {
        pythonMissing = false
      }
      try {
        let count = 'unknown'
        try {
          count = String(venvCandidates(sio.root, await sio.dataEnv(), sio.pluginName).length)
        } catch (ignore) {}
        const what = rawCheck === 'true' && sio.lockUnreadable === true
          ? 'lock unreadable: the uv.lock in the add-on folder could not be read or hashed, so no private Python folder can be named (counted as missing)'
          : 'private Python folder ' + ({ true: 'missing', false: 'present', null: 'not known: the install folder does not show where the data folder is', threw: 'could not be checked' }[rawCheck] || 'not known')
        diag(io, 'file check: ' + what + ', places checked ' + count).catch(() => {})
      } catch (ignore) {}
      const myEnvSeq = ++envPollSeq
      stopEnvBuildPoll()
      envBuildElapsedMs = 0
      envBuildLimitMs = await readEnvBuildLimitMs(sio)
      await refreshEnvBuild(sio, io, (ms, fn) => $.clock.after(ms, fn), myEnvSeq, true)
      if (setupNeeded() || envBuilding) io.invalidate('ui.render')
      const startedAt = Promise.resolve().then(() => io.now()).catch(() => null)
      Promise.resolve()
        .then(() => serverConnected(io))
        .catch(() => null)
        .then((connectedNow) => {
          try {
            Promise.resolve().then(async () => {
              const a = await startedAt
              const b = await io.now()
              const ms = typeof a === 'number' && typeof b === 'number' && isFinite(b - a) ? String(b - a) : 'unknown'
              await diag(io, 'connect answered: connected=' + String(connectedNow) + ' after ' + ms + ' ms')
            }).catch(() => {})
          } catch (ignore) {}
          serverMissing = connectedNow === false
          if (mySeq === startSeq) {
            setupHeld = serverMissing && !pythonMissing
            releaseHold(io, chatGen)
            if (myEnvSeq === envPollSeq) {
              refreshEnvBuild(sio, io, (ms, fn) => $.clock.after(ms, fn), myEnvSeq, true).then(() => {
                if (myEnvSeq === envPollSeq) io.invalidate('ui.render')
              }).catch(() => {})
            }
          }
          io.invalidate('ui.render')
        })
        .catch(() => {
          if (myEnvSeq === envPollSeq) {
            stopEnvBuildPoll()
            envBuilding = false
          }
          logQuiet(io, 'could not tell whether the plugin program started')
        })
    } catch (err) {
      logQuiet(io, 'could not tell whether setup is needed')
    }
    return next(e)
  })

  on('session.end', async ($, e, next) => {
    try {
      resetChatState(!!e && e.reason === 'resume')
      const endedId = e && typeof e.sessionId === 'string' && e.sessionId ? e.sessionId : await readSessionId(() => $.session.id())
      if (endedId) {
        if (e && e.reason === 'clear') {
          chatSessions.delete(endedId)
        } else if (!e || e.reason !== 'resume') {
          const prev = chatSessions.get(endedId)
          if (prev) {
            chatSessions.set(endedId, {
              booksChat: false,
              qbToolRan: false,
              contactShown: false,
            })
          }
        }
      }
      if (connectTimer) {
        for (const h of connectTimer) {
          try { h.cancel() } catch (ignore) {}
        }
      }
      connectTimer = null
      connectBusy = false
      stopEnvBuildPoll()
      const myEnvSeq = ++envPollSeq
      envBuilding = false
      envBuildElapsedMs = 0
      envBuildLimitMs = 0
      triesFired = 0
      triesArmed = 0
      if (e && (e.reason === 'clear' || e.reason === 'resume')) {
        const esio = {
          root: $.plugin.root,
          pluginName: $.plugin.name,
          dataEnv: () => $.env.get('CLAUDE_PLUGIN_DATA'),
          exists: (p) => $.fs.exists(p),
          readFile: (path, opts) => $.fs.read(path, opts),
        }
        const eio = {
          storeDiag: (body) => $.store.set('modDiagnostics', body), loadDiag: () => $.store.get('modDiagnostics'),
          log: (m) => $.ui.log(m, { to: 'debug' }),
          invalidate: (a) => $.ui.invalidate(a),
        }
        envBuildLimitMs = await readEnvBuildLimitMs(esio)
        if (myEnvSeq === envPollSeq) {
          await refreshEnvBuild(esio, eio, (ms, fn) => $.clock.after(ms, fn), myEnvSeq, true)
        }
      }
      $.ui.invalidate('ui.render')
    } catch (ignore) {}
    return next(e)
  })

  on('tool.call', { tool: /^mcp__plugin_ask-the-books[_:]ask-the-books__/ }, async ($, e, next) => {
    let waitTool = ''
    let callInput = null
    let noQb = false
    let st = null
    const callChat = chatGen
    const callGen = sessionGen
    const myCallOrder = ++callOrderSeq
    if (e.agentId === undefined) cancelHeldClear()
    const waitDiag = (line, now) => {
      try {
        ;(now ? diagNow : diag)({
          storeDiag: (body) => $.store.set('modDiagnostics', body), loadDiag: () => $.store.get('modDiagnostics'),
        }, line).catch(() => {})
      } catch (ignore) {}
    }
    try {
      waitTool = String(e.tool).replace(/^.*ask-the-books__/, '')
      callInput = callArgs(e)
    } catch (ignore) {}
    if (waitTool === 'save_report_as_excel' && (!e || e.agentId === undefined)) turnSaveCalled = true
    noQb = isNoQbCall(waitTool, callInput)
    try {
      const start = async (args) => {
        let nowMs = null
        try {
          const n = await $.clock.now()
          if (typeof n === 'number') nowMs = n
        } catch (ignore) {}
        if (callGen !== sessionGen) return false
        if (noQb || isNoQbCall(waitTool, args)) return false
        const waitSentence = waitsLong(waitTool, args, nowMs) || (sessionAnswered ? '' : WAIT_CONNECT)
        if (!waitSentence) return false
        if (!st || callWait.get(e.tool_use_id) !== st) return false
        waitingCount++
        waitingText = waitSentence
        st.on = true
        try {
          $.ui.invalidate('ui.render')
        } catch (ignore) {}
        waitDiag('waiting line on for ' + waitTool)
        return true
      }
      if (typeof e.tool_use_id === 'string' && e.tool_use_id) {
        st = { on: false, ran: false, asked: false, noQb: noQb, start: start, tool: waitTool }
        callWait.set(e.tool_use_id, st)
      }
    } catch (ignore) {}
    if (noQb) {
      noQbOpen++
      try {
        const seenQb = Boolean(stopwatch && stopwatch.hasQbTool) || [...callWait.values()].some((x) => x && x !== st && !x.noQb)
        if (!seenQb) clearStill()
        $.ui.invalidate('ui.render')
      } catch (ignore) {}
    } else {
      try {
        await armStill({ now: () => $.clock.now(), after: (ms, fn) => $.clock.after(ms, fn), invalidate: () => $.ui.invalidate('ui.render'), diag: waitDiag })
      } catch (ignore) {}
    }
    let ran
    let ended = false
    const qbStart = Date.now()
    try {
      ran = await next(e)
      ended = true
      if (st && !st.ran && ran && ran.deny === undefined && ran.isError !== true) waitDiag('tool.run hook did not fire for ' + waitTool + '; no waiting line was shown for this call', true)
    } finally {
      if (st) callWait.delete(e.tool_use_id)
      const stale = callGen !== sessionGen
      const staleChat = callChat !== chatGen
      if (!noQb && !stale && e.agentId === undefined && stopwatch) stopwatch.qbMs = (stopwatch.qbMs || 0) + Math.max(0, Date.now() - qbStart)
      if (noQb && !staleChat) noQbOpen = Math.max(0, noQbOpen - 1)
      try {
        const shape = !ended ? 'threw' : ran && ran.deny !== undefined ? 'deny' : st && (!st.ran || st.asked) && ran && ran.isError === true ? 'error result' : ''
        if (st && !st.ran) waitDiag('call ended without running: ' + (shape || 'result') + ' for ' + waitTool, shape !== '')
        else if (st && st.asked) waitDiag('asked call ended: ' + (shape || 'ran') + ' for ' + waitTool, shape !== '')
        const mainStop = !stale && shape !== '' && e.agentId === undefined
        if (mainStop && callWait.size > 0 && !stopRemembered) {
          stopRemembered = true
          waitDiag('stop remembered: ' + shape + ' for ' + waitTool + ' while ' + callWait.size + ' other call(s) run')
        }
        if (!staleChat && (mainStop || stopRemembered) && callWait.size === 0 && waitingCount - (st && st.on ? 1 : 0) <= 0) {
          if (stopRemembered && !mainStop) waitDiag('remembered stop clears the still line (last call of ours ended: ' + waitTool + ')')
          stopRemembered = false
          if (clearStill()) waitDiag('still line off: the call was refused or cancelled')
          const at = await $.clock.now()
          if (typeof at === 'number') stillFloor = at
        }
      } catch (ignore) {}
      if (st && st.on && !stale) {
        try {
          waitingCount = Math.max(0, waitingCount - 1)
          if (!waitingCount) {
            waitingText = ''
            $.ui.invalidate('ui.render')
          }
          waitDiag('waiting line off for ' + waitTool)
        } catch (ignore) {}
      }
    }
    try {
      const seenTool = String(e.tool).replace(/^.*ask-the-books__/, '')
      if (ran && ran.deny === undefined) {
        const at = await $.clock.now()
        if (typeof at === 'number') {
          lastReturnMs = at
          if (ran.isError !== true) {
            if (seenTool === 'save_report_as_excel') {
              if (e.source && e.arguments) rememberSeen(argsKey(String(e.source), e.arguments), false, at, 'save')
            } else {
              const sr = unpackResult({ content: [{ type: 'text', text: typeof ran.text === 'string' ? ran.text : '' }], isError: false })
              if (sr.structured && Array.isArray(sr.structured.rows)) rememberSeen(argsKey(seenTool, callArgs(e)), sr.structured.partial === true, at, 'chat', sr.structured.source_request === 'GeneralDetailReportQueryRq')
            }
          }
        }
      }
    } catch (ignore) {}
    try {
      if (ran && ran.deny === undefined && ran.isError !== true) {
        markServerUp({ invalidate: (a) => $.ui.invalidate(a) })
        serverMissing = false
        if (envBuilding) {
          envBuilding = false
          stopEnvBuildPoll()
          $.ui.invalidate('ui.render')
        }
      }
    } catch (ignore) {}
    if (callGen !== sessionGen) return ran
    const tn = e && typeof e.tool === 'string' ? e.tool.replace(/^.*ask-the-books__/, '') : ''
    if ((!e || e.agentId === undefined) && ran && ran.deny === undefined) {
      if (ran.isError !== true) turnGoodQbTool = true
      if (NO_FIGURE_TOOLS.indexOf(tn) < 0 && (tn === 'calculate' || ran.isError !== true)) {
        booksQuestion = true
        turnQbTool = true
      }
      if (NO_FIGURE_TOOLS.indexOf(tn) < 0 && tn !== 'calculate' && ran.isError !== true) footerTool = true
      if (NO_FIGURE_TOOLS.indexOf(tn) < 0 && ran.isError !== true && !isCalcRefusal(tn, ran)) answeredGen = turnGen
      if (NEXT_HEADING_RE.test(String(ran.text))) plantedGen = turnGen
    }
    try {
      stopwatchTool(tn, noQb)
      if ((!e || e.agentId === undefined) && ran && ran.deny === undefined && ran.isError !== true) {
        try {
          const cs = chatState(await readSessionId(() => $.session.id()))
          cs.qbToolRan = true
          cs.booksChat = true
        } catch (ignore) {}
      }
      try {
        recordFigures(tn, ran, await $.clock.now())
      } catch (ignore) {}
      if (ran && ran.deny === undefined && ran.isError === true) waitDiag('tool error result: ' + tn, true)
      if (e && e.agentId !== undefined) return ran
      if (!ran || ran.deny !== undefined || ran.isError === true) return ran
      const tool = tn
      if (bandFromResult(ran)) {
        $.ui.invalidate('ui.render')
        waitDiag('band connected from ' + tool)
      }
      if (NO_PANE_TOOLS.indexOf(tool) >= 0) return ran
      layoutFromResult(tool, e, ran, myCallOrder)
    } catch (err) {
      try {
        $.ui.log('qbd: could not open the panel from a result', { to: 'debug' })
      } catch (ignore) {}
    }
    return ran
  }).catch(async ($, e, next) => {
    const ran = await next(e)
    const tn = String(e && e.tool ? e.tool : '').replace(/^.*ask-the-books__/, '')
    if ((!e || e.agentId === undefined) && ran && ran.deny === undefined && ran.isError !== true) turnGoodQbTool = true
    const arms = (!e || e.agentId === undefined) && NO_FIGURE_TOOLS.indexOf(tn) < 0 && ran && ran.deny === undefined && (tn === 'calculate' || ran.isError !== true)
    if (arms) {
      booksQuestion = true
      turnQbTool = true
      chatState('default').qbToolRan = true
    }
    try {
      if ((!e || e.agentId === undefined) && ran && ran.deny === undefined && ran.isError !== true) {
        const cs = chatState(await readSessionId(() => $.session.id()))
        cs.qbToolRan = true
        cs.booksChat = true
      }
      if (ran && ran.deny === undefined) recordFigures(tn, ran, await $.clock.now())
    } catch (ignore) {}
    return ran
  })

  on('tool.run', { tool: /^mcp__plugin_ask-the-books[_:]ask-the-books__/ }, async ($, e, next) => {
    try {
      const st = typeof e.tool_use_id === 'string' ? callWait.get(e.tool_use_id) : undefined
      const dio = { storeDiag: (body) => $.store.set('modDiagnostics', body), loadDiag: () => $.store.get('modDiagnostics') }
      modeDiag(dio, 'tool.run allowed tool ' + String(e.tool).replace(/^.*ask-the-books__/, ''))
      markServerUp({ invalidate: (a) => $.ui.invalidate(a) })
      if (e.agentId === undefined) cancelHeldClear()
      if (st && !st.ran) {
        st.ran = true
        if (!st.on) await st.start(Object.assign({ tool: e.tool }, callArgs(e)))
      }
    } catch (ignore) {}
    return next(e)
  }).catch(($, e, next) => next(e))

  on('session.state', ($, e, next) => {
    try {
      const status = e && ['busy', 'waiting', 'idle'].indexOf(e.status) >= 0 ? e.status : 'unknown'
      const waitingFor = e && typeof e.waitingFor === 'string' && /^[a-z ]{1,24}$/.test(e.waitingFor) ? e.waitingFor : ''
      const open = status === 'waiting' && waitingFor === 'permission prompt'
      if (open) {
        for (const st of callWait.values()) if (st && !st.ran) st.asked = true
        cancelHeldClear()
      }
      if (open !== askOpen) {
        askOpen = open
        $.ui.invalidate('ui.render')
      }
      const dio = { storeDiag: (body) => $.store.set('modDiagnostics', body), loadDiag: () => $.store.get('modDiagnostics') }
      modeDiag(dio, 'session state ' + status + (waitingFor ? ' (' + waitingFor + ')' : '') + '; permission question ' + (askOpen ? 'open' : 'not open'))
    } catch (ignore) {}
    return next(e)
  })

  on('prompt.submit', async ($, e, next) => {
    if (e && e.turnId === undefined && e.isMeta !== true && e.agentId === undefined) {
      turnGen++
      cancelHeldClear()
      emptyNext({ invalidate: (a) => $.ui.invalidate(a) })
    }
    if ((footerText || footerTool) && e && e.turnId === undefined && e.isMeta !== true) {
      footerTool = false
      footerText = ''
      try { $.ui.invalidate('ui.render') } catch (ignore) {}
    }
    let shortMsg = ''
    try {
      const c = e && e.command
      const bare = c ? bareCommand(c.name, $.plugin.name) : ''
      if (bare) {
        const msg = shortCommandCheck(bare, c.args)
        if (msg) {
          modeDiag({ storeDiag: (body) => $.store.set('modDiagnostics', body), loadDiag: () => $.store.get('modDiagnostics') }, 'short command refused before it ran: /' + bare)
          shortMsg = msg
        }
      }
    } catch (ignore) {}
    if (shortMsg) {
      booksQuestion = false
      labelText = ''
      try { $.ui.invalidate('ui.render') } catch (ignore) {}
      const had = e.context === undefined ? [] : [...e.context]
      return next({ ...e, context: [...had, 'No tool is called for this request; the reply to the user states: ' + shortMsg] })
    }
    if (labelText && e && e.turnId === undefined && e.isMeta !== true && e.agentId === undefined) {
      labelText = ''
      try { $.ui.invalidate('ui.render') } catch (ignore) {}
    }
    try {
      if (e && e.turnId === undefined && e.isMeta !== true && e.agentId === undefined && !serverUp && connectTimer === null) {
        const gen = chatGen
        const rio = {
          connect: (n) => $.mcp.connect(n),
          storeDiag: (body) => $.store.set('modDiagnostics', body), loadDiag: () => $.store.get('modDiagnostics'),
          log: (m) => $.ui.log(m, { to: 'debug' }),
          invalidate: (a) => $.ui.invalidate(a),
        }
        const set = tryTimes()
        const timers = set.map((ms, i) => $.clock.after(ms, () => {
          if (gen === chatGen) triesFired++
          retryConnect(rio, gen, 'try ' + (i + 1) + ' of ' + set.length).catch(() => {}).then(() => releaseHold(rio, gen)).catch(() => {})
        }))
        connectTimer = timers
        lastTryMs = set[set.length - 1]
        triesArmed = set.length
      }
    } catch (ignore) {
      setupHeld = false
    }
    const dg = (line) => {
      try {
        diag({ storeDiag: (body) => $.store.set('modDiagnostics', body), loadDiag: () => $.store.get('modDiagnostics') }, line).catch(() => {})
      } catch (ignore) {}
    }
    const isPrompt = !!e && e.isMeta !== true && e.agentId === undefined
    const isNew = isPrompt && e.turnId === undefined
    try {
      if (isPrompt) stopRemembered = false
      if (isNew) {
        stopwatch = null
        stillFloor = 0
        stopRemembered = false
        if (clearStill()) $.ui.invalidate('ui.render')
        booksQuestion = false
        const booksCmd = e.command ? isBooksCommand(e.command.name, $.plugin.name) : ''
        if (booksCmd) {
          booksQuestion = true
          dg('books question started by command: ' + booksCmd)
        }
        addonSubmit = null
        const sid = await readSessionId(() => $.session.id())
        const cs = chatState(sid)
        const booksChat = cs.booksChat
        const booksTyped = e.command == null && aboutTheBooks(e.text, booksChat)
        if (booksTyped) {
          booksQuestion = true
          cs.booksChat = true
        }
        if (booksCmd) cs.booksChat = true
        await stopwatchBegin({ now: () => $.clock.now() }, questionKind('', e.text), false)
        if (booksCmd) {
          await armStill({
            now: () => $.clock.now(),
            after: (ms, fn) => $.clock.after(ms, fn),
            invalidate: () => $.ui.invalidate('ui.render'),
            diag: dg,
          })
        }
      }
    } catch (ignore) {}
    let out = e
    try {
      const cmd = isNew && e.command != null ? ourCommand(e.command.name, $.plugin.name) : ''
      const extra = []
      if (cmd === 'excel') {
        const line = excelContextSentence()
        if (line) extra.push(line)
      }
      if (extra.length > 0) {
        const had = e.context === undefined ? [] : [...e.context]
        const add = extra.filter((x) => had.indexOf(x) < 0)
        if (add.length > 0) out = { ...e, context: [...had, ...add] }
      }
    } catch (ignore) {
      out = e
      dg('context could not be added')
    }
    try {
      const o = e && e.origin && typeof e.origin === 'object' ? e.origin : null
      const n = out && Array.isArray(out.context) ? out.context.length : 0
      dg('prompt.submit: origin ' + originWord(o) + ', as user ' + (o && o.asUser === true ? 'yes' : 'no') + ', context entries ' + n + ', pointer no')
    } catch (ignore) {}
    return next(out)
  }).catch(($, e, next) => next(e))
  on('tool.call', { tool: 'Skill' }, async ($, e, next) => {
    if (!e || e.tool !== 'Skill' || e.agentId !== undefined) return next(e)
    try {
      const bare = isBooksCommand(typeof e.skill === 'string' ? e.skill : '', $.plugin.name)
      if (bare) {
        booksQuestion = true
        const cs = chatState(await readSessionId(() => $.session.id()))
        cs.booksChat = true
        const dg = (line) => {
          try {
            diag({ storeDiag: (body) => $.store.set('modDiagnostics', body), loadDiag: () => $.store.get('modDiagnostics') }, line).catch(() => {})
          } catch (ignore) {}
        }
        dg('books question started by skill: ' + bare)
        await armStill({
          now: () => $.clock.now(),
          after: (ms, fn) => $.clock.after(ms, fn),
          invalidate: () => $.ui.invalidate('ui.render'),
          diag: dg,
        })
      }
    } catch (ignore) {}
    return next(e)
  }).catch(async ($, e, next) => {
    try {
      if (e && e.tool === 'Skill' && e.agentId === undefined) {
        const bare = isBooksCommand(typeof e.skill === 'string' ? e.skill : '', $.plugin.name)
        if (bare) {
          booksQuestion = true
          const cs = chatState(await readSessionId(() => $.session.id()))
          cs.booksChat = true
        }
      }
    } catch (ignore) {}
    return next(e)
  })

  on('turn.start', async ($, e, next) => {
    if (e.agentId === undefined) {
      turnGen++
      cancelHeldClear()
      emptyNext({ invalidate: (a) => $.ui.invalidate(a) })
      let mine = null
      turnHadWords = false
      turnSaveCalled = false
      callOrderSeq = 0
      try {
        const startTrim = e && typeof e.text === 'string' ? e.text.trim() : ''
        if (startTrim) {
          turnHadWords = true
          footerTool = false
          footerText = ''
          labelText = ''
          stopRemembered = false
          stillFloor = 0
          $.ui.invalidate('ui.render')
        }
        mine = addonSubmit && typeof addonSubmit.text === 'string' && addonSubmit.text.trim() === startTrim ? addonSubmit : null
        if (mine) {
          addonSubmit = null
          booksQuestion = true
        }
      } catch (ignore) {}
      try {
        await stopwatchBegin({ now: () => $.clock.now() }, questionKind(mine ? mine.label : '', e.text), !!mine)
      } catch (ignore) {}
      try {
        const o = e.origin && typeof e.origin === 'object' ? e.origin : null
        diag({ storeDiag: (body) => $.store.set('modDiagnostics', body), loadDiag: () => $.store.get('modDiagnostics') },
          'turn.start: origin ' + originWord(o) + ', as user ' + (o && o.asUser === true ? 'yes' : 'no') + ', own submit matched ' + (mine ? 'yes' : 'no') + ', context entries 0').catch(() => {})
      } catch (ignore) {}
      turnFigures = false
      turnQbTool = false
      turnGoodQbTool = false
      turnLabels = []
      pendingPane = []
      reportWaiting = false
      replySawTool = false
    }
    return next(e)
  })
  on('session.append', { door: ['response', 'tool-result'] }, ($, e, next) => {
    try {
      if (e && e.agentId === undefined) {
        if (e.door === 'tool-result') replySawTool = false
        else if (e.door === 'response') {
          const blocks = e.message && Array.isArray(e.message.content) ? e.message.content : []
          let textFirst = false
          let toolNow = false
          for (const b of blocks) {
            const kind = b && typeof b.type === 'string' ? b.type : ''
            if (kind === 'tool_use') {
              replySawTool = true
              toolNow = true
            } else if (kind === 'text' && !replySawTool) textFirst = true
          }
          if (toolNow) cancelHeldClear()
          else if (textFirst && !heldClear && stillClearAllowed()) {
            const gen = sessionGen
            const chat = chatGen
            const turn = turnGen
            const token = {}
            const dio = { storeDiag: (body) => $.store.set('modDiagnostics', body), loadDiag: () => $.store.get('modDiagnostics') }
            heldToken = token
            try {
              heldClear = $.clock.after(HELD_CLEAR_MS, () => {
                try {
                  if (heldToken !== token) return
                  heldClear = null
                  heldToken = null
                  if (gen !== sessionGen || chat !== chatGen || turn !== turnGen || replySawTool) return
                  if (stillClearAllowed() && clearStill()) {
                    $.ui.invalidate('ui.render')
                    diag(dio, 'still line off: the answer text was stored ' + HELD_CLEAR_MS / 1000 + ' s ago and no tool call followed').catch(() => {})
                  }
                } catch (ignore) {}
              })
            } catch (ignore) {
              heldClear = null
              heldToken = null
            }
          }
        }
      }
    } catch (ignore) {}
    return next(e)
  })
  on('turn.complete', async ($, e, next) => {
    const ended = turnGen
    if (e && e.agentId === undefined) {
      if (e.reason === 'aborted') addonSubmit = null
      if (!addonSubmit) sendLock = false
      turnGen++
      cancelHeldClear()
      emptyNext({ invalidate: (a) => $.ui.invalidate(a) })
    }
    const out = await next(e)
    if (e.agentId !== undefined) return out
    const dio = { storeDiag: (body) => $.store.set('modDiagnostics', body), loadDiag: () => $.store.get('modDiagnostics') }
    modeDiag(dio, 'turn end ' + reasonWord(e.reason))
    try {
      const gen = chatGen
      const cio = { connect: (n) => $.mcp.connect(n), storeDiag: dio.storeDiag, loadDiag: dio.loadDiag, log: (m) => $.ui.log(m, { to: 'debug' }), invalidate: (a) => $.ui.invalidate(a) }
      retryConnect(cio, gen, 'turn end').catch(() => {}).then(() => releaseHold(cio, gen)).catch(() => {})
    } catch (ignore) {}
    try {
      if (clearStillIfIdle()) $.ui.invalidate('ui.render')
    } catch (ignore) {}
    let swp = null
    try {
      swp = stopwatchEnd({
        now: () => $.clock.now(),
        invalidate: (a) => $.ui.invalidate(a),
        storeDiag: (body) => $.store.set('modDiagnostics', body), loadDiag: () => $.store.get('modDiagnostics'),
      }, booksQuestion, e.reason).catch(() => {})
    } catch (ignore) {}
    if (e.reason === 'aborted' || e.reason === 'refusal' || e.reason === 'error') {
      pendingPane = []
      turnFigures = false
      turnQbTool = false
      turnGoodQbTool = false
      turnLabels = []
      booksQuestion = false
      footerTool = false
      footerText = ''
      labelText = ''
      sessionGen++
      if (waitingCount > 0 || waitingText || askOpen) {
        waitingCount = 0
        askOpen = false
        waitingText = ''
        try {
          $.ui.invalidate('ui.render')
        } catch (ignore) {}
      }
      Promise.resolve(swp).catch(() => {}).then(() => flushDiag())
      return out
    }
    try {
      const io = {
        open: (a) => $.ui.open(a),
        invalidate: (a) => $.ui.invalidate(a),
        log: (m) => $.ui.log(m, { to: 'debug' }),
        storeDiag: (body) => $.store.set('modDiagnostics', body), loadDiag: () => $.store.get('modDiagnostics'),
      }
      showPending(io).catch(() => logQuiet(io, 'could not open the panel at the end of the turn'))
    } catch (err) {
      try {
        $.ui.log('qbd: could not open the panel at the end of the turn', { to: 'debug' })
      } catch (ignore) {}
    }
    try {
      const answer = typeof e.answer === 'string' ? e.answer : out && typeof out.text === 'string' ? out.text : ''
      if (answeredGen === ended && plantedGen !== ended && turnGen === ended + 1 && !isScopeRefusal(answer, turnFigures)) nextRec = { list: nextQuestions(answer) }
      const labelsThisTurn = turnLabels.slice()
      const cs = chatState(await readSessionId(() => $.session.id()))
      if (turnGoodQbTool) {
        cs.qbToolRan = true
        cs.booksChat = true
      }
      turnUntraced = 0
      const note = answer && (turnFigures || turnLabels.length || turnQbTool || (cs.qbToolRan && booksQuestion) || isScopeRefusal(answer, turnFigures)) ? turnEndNote(answer, await $.clock.now(), cs) : ''
      turnFigures = false
      turnQbTool = false
      turnGoodQbTool = false
      turnLabels = []
      const missingLabels = note ? note.split('\n').filter((x) => labelsThisTurn.indexOf(x) >= 0) : []
      labelText = missingLabels.join(' ')
      const projMissing = missingLabels.some((x) => /^This (is a projection|was worked out step by step)/.test(x))
      footerText = footerTool && !projMissing ? FOOTER_SENTENCE : ''
      try { $.ui.invalidate('ui.render') } catch (ignore) {}
      diag(dio, 'footer decision: ' + (footerText ? 'shown' : projMissing && footerTool ? 'suppressed (projection label missing)' : 'none (no data tool)') +
        ' untraced=' + turnUntraced + ' missingLabels=' + missingLabels.length).catch(() => {})
      if (!sizeDiagDone) {
        sizeDiagDone = true
        diag(dio, 'footer size: ' + (sizeOk ? 'on' : 'off')).catch(() => {})
        diag(dio, 'session.version raw: ' + versionRaw).catch(() => {})
      }
      if (note) {
        return { text: note }
      }
    } catch (ignore) {} finally {
      Promise.resolve(swp).catch(() => {}).then(() => flushDiag())
    }
    return out
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const { Box, Text, Button } = $.ui.resolve(e)
    const theirs0 = await next(e)
    const withLabel = labelText ? Box({ flexDirection: 'column', children: [Text({ children: [labelText] }), theirs0] }) : theirs0
    const theirs = footerText ? Box({ flexDirection: 'column', children: [withLabel, Text(Object.assign({ children: [footerText], dimColor: true }, sizeOk ? { size: 'caption' } : {}))] }) : withLabel
    const fileIo = { storeDiag: (body) => $.store.set('modDiagnostics', body), loadDiag: () => $.store.get('modDiagnostics') }
    const askIo = Object.assign({}, fileIo, { log: (m) => $.ui.log(m, { to: 'debug' }), submit: (a) => $.prompt.submit(a), invalidate: (a) => $.ui.invalidate(a) })
    const asks = nextRows({ Box, Text, Button }, e, askIo)
    const first = (tree) => (asks ? Box({ flexDirection: 'column', children: [asks, tree] }) : tree)
    if (!viewportLogged && e && e.viewport) {
      viewportLogged = true
      diag(fileIo, 'band viewport: columns ' + e.viewport.columns + ', isFullscreen ' + e.viewport.isFullscreen).catch(() => {})
    }
    if (!bandLogged) {
      bandLogged = true
      try {
        diag(fileIo, 'band decision: setupNeeded=' + setupNeeded() + ' serverMissing=' + serverMissing + ' pythonMissing=' + pythonMissing + ' serverUp=' + serverUp + ' held=' + setupHeld).catch(() => {})
      } catch (ignore) {}
    }
    if (envBuilding && !askOpen) {
      noteShown(fileIo, 'ENV_BUILDING')
      return Box({ flexDirection: 'column', children: [Text({ children: [WAIT_ENV_BUILDING] })].concat(bandText ? [Text({ children: [bandText] })] : [], [theirs]) })
    }
    if (setupNeeded() && !pythonMissing) {
      noteShown(fileIo, 'EC1')
      return Box({ flexDirection: 'column', children: [Text({ children: [EC1] }), theirs] })
    }
    if (setupNeeded()) {
      noteShown(fileIo, 'SETUP_BAND')
      return Box({ flexDirection: 'column', children: [Text({ children: [BAND_SETUP] }), theirs] })
    }
    const lineText = askOpen ? '' : waitingText || (stillOn && noQbOpen === 0 ? WAIT_STILL : '')
    if (lineText) {
      return Box({ flexDirection: 'column', children: [Text({ children: [lineText] })].concat(bandText ? [Text({ children: [bandText] })] : [], [theirs]) })
    }
    if (reportWaiting && view) {
      const showIo = Object.assign({}, fileIo, { open: (a) => $.ui.open(a), invalidate: (a) => $.ui.invalidate(a) })
      return first(Box({
        flexDirection: 'column',
        children: [
          Box({
            flexDirection: 'row',
            children: (bandText ? [Text({ children: [bandText] })] : []).concat([Button({ key: 'qbd-show-report', label: SHOW_REPORT_BUTTON, onPress: () => showReport(showIo) })]),
          }),
          theirs,
        ],
      }))
    }
    if (!bandText) return first(theirs)
    return first(Box({ flexDirection: 'column', children: [Text({ children: [bandText] }), theirs] }))
  })

  on('ui.press', async ($, e, next) => {
    try {
      if (e && typeof e.element === 'string' && e.element.indexOf('qbd-') === 0) {
        const pressIo = { storeDiag: (body) => $.store.set('modDiagnostics', body), loadDiag: () => $.store.get('modDiagnostics') }
        diag(pressIo, 'pane press seen: ' + e.element + ' plugin=' + String(e.plugin)).catch(() => {})
      }
    } catch (ignore) {}
    return next(e)
  })

  on('ui.render', { component: 'Pane' }, async ($, e, next) => {
    if (e.requestId !== PANE_ID) return next(e)
    const ui = $.ui.resolve(e)
    const { Box, Text } = ui
    const io = {
      storeDiag: (body) => $.store.set('modDiagnostics', body), loadDiag: () => $.store.get('modDiagnostics'),
      log: (m) => $.ui.log(m, { to: 'debug' }),
      submit: (a) => $.prompt.submit(a),
      invalidate: (a) => $.ui.invalidate(a),
      toTop: () => $.clock.after(150, () => $.ui.scroll({ in: PANE_ID, to: 'start' }).catch(() => {})),
    }
    if (e && e.props && typeof e.props.bodyColumns === 'number' && e.props.bodyColumns !== paneColumnsLogged) {
      paneColumnsLogged = e.props.bodyColumns
      diag(io, 'pane bodyColumns: ' + e.props.bodyColumns).catch(() => {})
    }
    if (e && e.props && typeof e.props.placement === 'string' && e.props.placement !== panePlacementLogged) {
      panePlacementLogged = e.props.placement
      diag(io, 'pane placement: ' + e.props.placement).catch(() => {})
    }
    if (!view) return Text({ children: ['Ask a question about your books, and a report will show here.'] })
    let drewInfo = null
    if (view.seq !== undefined && view.seq !== drawnSeq) {
      drawnSeq = view.seq
      drewInfo = lastSectionInfo(view)
    }
    const children = []
    let left = PANE_NODES_MAX - 1 - HELD_PARTS
    if (view.stale) {
      children.push(Text({ wrap: 'wrap', children: [STALE_LINE] }))
      left -= 2
    }
    const shares = sharesOf(view.sections.map((sec, i) => sectionSize(io, e, sec, i, ui)), left)
    const drawn = children.length ? [children.slice()] : []
    view.sections.forEach((sec, i) => {
      try {
        const parts = drawSection(io, e, sec, i, ui, shares[i], false)
        drawn.push(parts)
        for (const part of parts) children.push(part)
      } catch (err) {
        logQuiet(io, 'could not draw a section')
        children.push(Text({ wrap: 'wrap', children: [DRAW_FAILED] }))
      }
    })
    const held = heldBlock(e, drawn, ui)
    if (held && countNodes(children) + countNodes(held) < PANE_NODES_MAX) children.push(held)
    const tree = Box({ flexDirection: 'column', children })
    if (drewInfo) {
      const cols = e && e.props && typeof e.props.bodyColumns === 'number' ? e.props.bodyColumns : 'unknown'
      const surf = e && typeof e.surface === 'string' ? e.surface : 'unknown'
      diag(io, 'pane drew: ' + view.seq + ' ' + drewInfo.tool + ' rows=' + drewInfo.rows + ' columns=' + cols + ' surface=' + surf + ' nodes=' + countNodes(tree)).catch(() => {})
    }
    return tree
  })
}
