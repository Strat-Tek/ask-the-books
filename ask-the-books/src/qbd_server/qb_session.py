from __future__ import annotations

import logging
import ntpath
import os
import queue
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from . import APP_NAME
from .lock import RequestLock
from .qb_errors import QbError, classify_com_error, exc_token
from .qb_requests import ALLOWED_REQUESTS, request_names
from .steplog import timed_step
from .system_programs import tasklist_exe

log = logging.getLogger("qbd")

CONN_TYPE_LOCAL_QBD = 1
FILE_MODE_DO_NOT_CARE = 2
FIRST_CALL_SECONDS = 900.0
FAST_OPEN_SECONDS = 2.0
APPROVAL_MARKER = "qb-approved.txt"
IDLE_SECONDS = 60.0
SHUTDOWN_BOUND_SECONDS = 5.0

READONLY_OBJECT_CANDIDATES = ("AuthPreferences",)


def apply_read_only_preference(rp) -> str:
    for name in READONLY_OBJECT_CANDIDATES:
        try:
            prefs = getattr(rp, name)
        except Exception as e:
            log.info("read_only_pref candidate %s not present: %s", name, exc_token(e))
            continue
        try:
            prefs.PutIsReadOnly(True)
            log.info("read_only_pref=applied via %s.PutIsReadOnly(True)", name)
            return "applied"
        except Exception as e:
            log.warning("read_only_pref candidate %s present but PutIsReadOnly failed: %s", name, exc_token(e))
    log.warning("read_only_pref=unavailable (no candidate member on the request processor)")
    return "unavailable"


PDP_NOT_NEEDED = 3


def apply_personal_data_pref(rp) -> str:
    try:
        prefs = getattr(rp, "AuthPreferences")
        prefs.PutPersonalDataPref(PDP_NOT_NEEDED)
        log.info("personal_data_pref=applied (PutPersonalDataPref(%d))", PDP_NOT_NEEDED)
        return "applied"
    except Exception as e:
        log.info("personal_data_pref=unavailable (%s); continuing", exc_token(e))
        return "unavailable"


def log_prefs_obeyed(rp, ticket=None) -> None:
    try:
        obeyed = getattr(rp, "AuthPreferences").WasAuthPreferencesObeyed(ticket)
        log.info("WasAuthPreferencesObeyed=%r", obeyed)
    except Exception as e:
        log.info("WasAuthPreferencesObeyed unavailable (%s)", exc_token(e))


def qbw_process_running() -> bool:
    try:
        out = subprocess.run([tasklist_exe(), "/FO", "CSV", "/NH"], capture_output=True, text=True, encoding="oem", errors="replace", timeout=15).stdout
        if out is None:
            raise ValueError("tasklist gave no readable output")
    except Exception as e:
        log.warning("process check failed (%s); assuming QuickBooks is running", exc_token(e))
        return True
    names = {"qbw.exe", "qbw32.exe"}
    return any(line.split('","')[0].strip('"').lower() in names for line in out.splitlines())


def request_timeout() -> float:
    try:
        return float(os.environ.get("QBD_REQUEST_TIMEOUT", "180"))
    except ValueError:
        return 180.0


def approval_marker_path() -> Optional[Path]:
    base = os.environ.get("QBD_DATA_DIR")
    return Path(base) / APPROVAL_MARKER if base else None


def read_approval_marker() -> bool:
    try:
        p = approval_marker_path()
        return bool(p and p.is_file())
    except OSError:
        return False


def write_approval_marker() -> None:
    try:
        p = approval_marker_path()
        if p and p.parent.is_dir() and not p.exists():
            p.write_text("ok", encoding="ascii")
    except OSError as e:
        log.warning("approval marker not written: %s", exc_token(e))


def describe_com_error(e: BaseException) -> tuple[Optional[int], str]:
    hresult = getattr(e, "hresult", None)
    parts = [str(e)]
    exc = getattr(e, "excepinfo", None)
    if exc:
        try:
            if exc[2]:
                parts.append(str(exc[2]))
            if exc[5] is not None and (hresult is None or (hresult & 0xFFFFFFFF) == 0x80020009):
                hresult = exc[5]
        except Exception:
            pass
    return hresult, " | ".join(parts)




class ComBackend:

    _com_inited = False

    def __init__(self, process_check: Optional[Callable[[], bool]] = None):
        self._process_check = process_check or qbw_process_running
        self._rp = None
        self._ticket = None
        self._com_inited = False
        self.read_only_outcome = None
        self.company_file = None
        self.open_connection_seconds = None

    def open(self) -> None:
        import pythoncom
        import win32com.client

        with timed_step("tasklist_check"):
            running = self._process_check()
        if not running:
            raise QbError("E1", raw="no QBW* process running; SDK not called")
        pythoncom.CoInitialize()
        self._com_inited = True
        try:
            self._open_session(win32com.client)
        except BaseException:
            self._uninit_com()
            raise

    def _open_session(self, win32com_client) -> None:
        try:
            with timed_step("com_dispatch"):
                self._rp = win32com_client.Dispatch("QBXMLRP2.RequestProcessor")
        except Exception as e:
            raise QbError("E9", raw="cannot create QBXMLRP2.RequestProcessor: %s" % exc_token(e))
        with timed_step("read_only_pref"):
            self.read_only_outcome = apply_read_only_preference(self._rp)
        if self.read_only_outcome != "applied":
            self._safe_release()
            raise QbError("B1", raw="read-only preference unavailable; failing closed")
        with timed_step("personal_data_pref"):
            apply_personal_data_pref(self._rp)
        try:
            t_open = time.perf_counter()
            with timed_step("OpenConnection2"):
                self._rp.OpenConnection2("", APP_NAME, CONN_TYPE_LOCAL_QBD)
            with timed_step("BeginSession"):
                self._ticket = self._rp.BeginSession("", FILE_MODE_DO_NOT_CARE)
            self.open_connection_seconds = time.perf_counter() - t_open
            with timed_step("prefs_obeyed_check"):
                log_prefs_obeyed(self._rp, self._ticket)
            self.company_file = self._read_company_file()
        except QbError:
            raise
        except Exception as e:
            h, msg = describe_com_error(e)
            self._safe_release()
            raise QbError(classify_com_error(h, msg), raw="open/begin failed hresult=%r" % (h,))

    def _read_company_file(self) -> Optional[str]:
        try:
            with timed_step("GetCurrentCompanyFileName"):
                name = self._rp.GetCurrentCompanyFileName(self._ticket)
        except Exception as e:
            log.warning("GetCurrentCompanyFileName failed: %r", describe_com_error(e)[0])
            return None
        name = str(name).strip() if name else ""
        return name or None

    def send(self, xml: str) -> str:
        try:
            return self._rp.ProcessRequest(self._ticket, xml)
        except Exception as e:
            h, msg = describe_com_error(e)
            key = classify_com_error(h, msg, after_session=True)
            keep = key in ("E12", "E25")
            raise QbError(key, raw="ProcessRequest failed hresult=%r" % (h,), extra={"keep_session": keep})

    def close(self) -> None:
        rp, ticket = self._rp, self._ticket
        self._rp = self._ticket = None
        if rp is None:
            self._uninit_com()
            return True
        ok = True
        try:
            try:
                if ticket is not None:
                    with timed_step("EndSession"):
                        rp.EndSession(ticket)
            except Exception as e:
                ok = False
                log.warning("EndSession failed: %s", exc_token(e))
            finally:
                try:
                    with timed_step("CloseConnection"):
                        rp.CloseConnection()
                except Exception as e:
                    ok = False
                    log.warning("CloseConnection failed: %s", exc_token(e))
        finally:
            rp = ticket = None
            self._uninit_com()
        return ok

    def _uninit_com(self) -> None:
        self._rp = self._ticket = None
        if not self._com_inited:
            return
        self._com_inited = False
        try:
            import gc

            import pythoncom

            gc.collect()
            pythoncom.CoUninitialize()
        except Exception as e:
            log.warning("CoUninitialize failed: %s", exc_token(e))

    def _safe_release(self):
        rp, self._rp = self._rp, None
        if rp is not None:
            try:
                rp.CloseConnection()
            except Exception:
                pass




class _Job:
    def __init__(self, fn: Callable):
        self.fn = fn
        self.done = threading.Event()
        self.result = None
        self.error: Optional[BaseException] = None
        self.started = False
        self.finished = False
        self.abandoned = False


class QbSession:

    def __init__(
        self,
        backend_factory: Callable[[], object] = ComBackend,
        lock: Optional[RequestLock] = None,
        idle_seconds: float = IDLE_SECONDS,
        allowed: Optional[frozenset] = ALLOWED_REQUESTS,
    ):
        self._factory = backend_factory
        self._lock = lock or RequestLock()
        self._idle = idle_seconds
        self._allowed = allowed
        self._q: "queue.Queue[Optional[_Job]]" = queue.Queue()
        self._state = threading.Lock()
        self._hung = False
        self._current = None
        self._shutdown_started = False
        self._shutdown_done = threading.Event()
        self._backend = None
        self._read_only_outcome = None
        self._ever_opened = False
        self._approval_marker = read_approval_marker()
        self._opening = False
        self._file: Optional[str] = None
        self.hold_epoch = 0
        self._company: Optional[str] = None
        self._bs_reuse = None
        self.on_close: list = []
        self.on_idle: list = []
        self._thread = threading.Thread(target=self._run, name="qb-com-worker", daemon=True)
        self._thread.start()

    def request(self, xml: str, tool: str = "", timeout: Optional[float] = None) -> str:
        if timeout is None:
            timeout = self._first_call_timeout()
        names = request_names(xml)
        if self._allowed is not None:
            bad = [n for n in names if n not in self._allowed]
            if bad:
                log.error("refused to send non-allow-listed request(s) %s (tool=%s)", bad, tool)
                raise QbError("E8_NOT_SENT", raw="request not on the read-only allow-list: %s" % bad)
            if not names:
                log.error("refused to send a request with no request name (tool=%s)", tool)
                raise QbError("E8_NOT_SENT", raw="no request name")
        return self._submit(lambda: self._do_request(xml, tool, names), timeout, tool)

    def _first_call_timeout(self) -> float:
        if self._ever_opened or "QBD_REQUEST_TIMEOUT" in os.environ or self._approval_marker:
            return request_timeout()
        return max(request_timeout(), FIRST_CALL_SECONDS)

    def _submit(self, fn: Callable, timeout: float, tool: str = "") -> object:
        with self._state:
            if self._hung:
                log.error("refused tool=%s: a request is still outstanding in QuickBooks (E27)", tool)
                raise QbError("E27", raw="a request is still outstanding; nothing was sent")
        job = _Job(fn)
        self._q.put(job)
        if not job.done.wait(timeout):
            with self._state:
                job.abandoned = True
                started = job.started
                opening = self._opening and job.started and not job.finished
                if job.started and not job.finished:
                    self._hung = True
            if opening:
                raise QbError("E26C", raw="worker was still opening the QuickBooks connection after %ss" % timeout)
            if started:
                raise QbError("E26", raw="worker did not answer within %ss" % timeout)
            raise QbError("E27", raw="queued behind an outstanding request; gave up after %ss, nothing was sent" % timeout)
        if job.error is not None:
            raise job.error
        return job.result

    def current_file(self) -> Optional[str]:
        timeout = self._first_call_timeout()

        def job():
            with self._lock:
                self._ensure_open("current_file")
            return self._file

        return self._submit(job, timeout, "current_file")

    def open_file_now(self) -> Optional[str]:
        return self._file if self._backend is not None else None

    def shutdown(self, bound: float = SHUTDOWN_BOUND_SECONDS, source: str = "") -> None:
        log.info("exit requested: pid=%d source=%s", os.getpid(), source or "unspecified")
        with self._state:
            if self._shutdown_started:
                later = True
            else:
                later = False
                self._shutdown_started = True
        if later:
            finished = self._shutdown_done.wait(bound)
            log.info("exit requested: later call pid=%d source=%s, first call %s", os.getpid(), source or "unspecified",
                     "had finished" if finished else "was still running at the bound")
            return

        def close_and_log():
            try:
                if self._backend is None:
                    log.info("shutdown: no session open")
                    return
                log.info("shutdown: closing QuickBooks session")
                if self._close_backend():
                    log.info("shutdown: session closed")
                else:
                    log.info("shutdown: close attempted, QuickBooks reported an error (see warning above)")
            except BaseException as e:
                log.error("shutdown: close raised %s", exc_token(e))
                raise
            finally:
                self._shutdown_done.set()

        job = _Job(close_and_log)
        self._q.put(job)
        if not job.done.wait(bound):
            log.warning("shutdown: gave up after %g s", bound)
            log.info("exit requested: close job %s at the bound", "had started" if job.started else "had not started")
            with self._state:
                if not job.started:
                    self._shutdown_done.set()
        self._q.put(None)

    @property
    def company_name(self) -> Optional[str]:
        return self._company if self._backend is not None else None

    def remember_company(self, name: str) -> None:
        if self._backend is not None and name:
            self._company = name

    @property
    def look_only(self) -> bool:
        return self._read_only_outcome == "applied"

    def _run(self):
        while True:
            try:
                job = self._q.get(timeout=self._idle)
            except queue.Empty:
                if self._backend is not None:
                    log.info("idle %ss: closing QuickBooks session", self._idle)
                    log.info("idle close: %s", "session closed" if self._close_backend() else "close attempted, QuickBooks reported an error")
                self._fire(self.on_idle)
                continue
            if job is None:
                return
            with self._state:
                if job.abandoned:
                    job.error = QbError("E27", raw="abandoned before it started; nothing was sent")
                    job.finished = True
                    job.done.set()
                    continue
                job.started = True
                self._current = job
            try:
                job.result = job.fn()
            except BaseException as e:
                job.error = e
            finally:
                with self._state:
                    job.finished = True
                    self._current = None
                    if job.abandoned:
                        self._hung = False
                job.done.set()

    def _fire(self, callbacks) -> None:
        for fn in list(callbacks):
            try:
                fn()
            except Exception:
                log.exception("session callback failed")

    def _close_backend(self):
        b, self._backend = self._backend, None
        self._company = None
        self._file = None
        self.hold_epoch += 1
        self._bs_reuse = None
        self._fire(self.on_close)
        if b is None:
            return True
        try:
            return b.close() is not False
        except Exception as e:
            log.warning("backend close failed: %s", exc_token(e))
            return False

    def _ensure_open(self, tool: str) -> None:
        if self._backend is not None:
            return
        backend = self._factory()
        with self._state:
            self._opening = True
        try:
            backend.open()
        except QbError as e:
            log.error("open failed tool=%s key=%s raw=%s", tool, e.key, e.raw)
            raise
        except Exception as e:
            log.exception("open failed tool=%s", tool)
            raise QbError("E13_OWN", raw=exc_token(e))
        finally:
            with self._state:
                self._opening = False
        secs = getattr(backend, "open_connection_seconds", None)
        if isinstance(secs, (int, float)) and secs < FAST_OPEN_SECONDS:
            write_approval_marker()
        self._backend = backend
        self._ever_opened = True
        self._read_only_outcome = getattr(backend, "read_only_outcome", None)
        self._file = getattr(backend, "company_file", None)
        log.info("session opened read_only_outcome=%s", self._read_only_outcome)

    def _do_request(self, xml: str, tool: str, names: list) -> str:
        with self._lock:
            started = time.time()
            self._ensure_open(tool)
            with self._state:
                cur = self._current
                gone = cur is not None and cur.abandoned
            if gone:
                log.info("abandoned during open tool=%s: nothing sent", tool)
                return ""
            log.info("request tool=%s rq=%s xml=%s", tool, ",".join(names), mask_request(xml))
            try:
                reply = self._backend.send(xml)
            except QbError as e:
                log.error("send failed tool=%s rq=%s key=%s raw=%s", tool, names, e.key, e.raw)
                if e.key != "E12" and not e.extra.get("keep_session"):
                    self._close_backend()
                raise
            except Exception as e:
                log.exception("send failed tool=%s", tool)
                self._close_backend()
                raise QbError("E6", raw=exc_token(e))
            log.info("reply tool=%s elapsed=%.2fs %s", tool, time.time() - started, _reply_summary(reply))
            return reply


_KEEP_TEXT = re.compile(r"(Date|Macro|Type|Basis|Status|Criterion|AsOf|Returned|SummarizeColumnsBy|ActiveOnly|Include\w*)$")


_QUOTED = re.compile(
    r'&quot;.*?&quot;|"(?:\\.|[^"\\\n])*"|&apos;.*?&apos;'
    r"|(?<![A-Za-z0-9])'(?:\\.|(?<=[A-Za-z0-9])'(?=[A-Za-z0-9])|[^'\\\n])*'(?![A-Za-z0-9])"
)
_DRIVE_PATH = re.compile(r'(?<![A-Za-z0-9])[A-Za-z]:[\\/][^"<>|*?\t\r\n]*')
_UNC_PATH = re.compile(r'\\\\[^"<>|*?\t\r\n]*')
_QBW_TOKEN = re.compile(r'[^"=:<>|*?\r\n]*\.qbw(?![A-Za-z0-9])', re.IGNORECASE)

_LOG_FIXED_WORDS = {
    "pid": "setup_logging's format 'pid=%(process)d'; extractor LOG_RE (line 37)",
    "debug": "level name, setup_logging's format '%(levelname)s'; extractor LOG_RE (line 37)",
    "info": "level name, setup_logging's format '%(levelname)s'; extractor LOG_RE (line 37); also QuickBooks' severity in a reply line ('severity=Info', _reply_summary; extractor REP_RE line 39)",
    "warning": "level name, setup_logging's format '%(levelname)s'; extractor LOG_RE (line 37)",
    "error": "level name, setup_logging's format '%(levelname)s'; extractor LOG_RE (line 37); also QuickBooks' severity in a reply line ('severity=Error')",
    "critical": "level name, setup_logging's format '%(levelname)s'; extractor LOG_RE (line 37)",
    "request": "'request tool=%s rq=%s xml=%s' (QbSession._do_request); extractor REQ_RE (line 38)",
    "tool": "'request tool=' and 'reply tool=' (QbSession._do_request); extractor REQ_RE and REP_RE (lines 38, 39)",
    "rq": "'request tool=%s rq=%s' (QbSession._do_request); extractor REQ_RE (line 38)",
    "reply": "'reply tool=%s elapsed=%.2fs %s' (QbSession._do_request); extractor REP_RE (line 39)",
    "elapsed": "'reply tool=%s elapsed=%.2fs' (QbSession._do_request); extractor REP_RE (line 39)",
    "status": "'status=%s' (_reply_summary); extractor REP_RE (line 39)",
    "severity": "'severity=%s' (_reply_summary); extractor REP_RE (line 39)",
    "rows": "'rows=%s' (_reply_summary); extractor REP_RE (line 39)",
    "datarow": "the 'DataRow' count inside rows= (_reply_summary); extractor line 69",
    "server": "'server starting; ...' (__main__.log_start_line) and 'server ready; ...' (server.py); extractor START_RE (line 40)",
    "starting": "'server starting; ...' (__main__.log_start_line); extractor START_RE (line 40)",
}
_LOG_FIXED_AT = re.compile(
    r"^\S+ \S+ pid=\d+ (DEBUG|INFO|WARNING|ERROR|CRITICAL) "
    r"|(?<![A-Za-z0-9_])(pid|tool|rq|elapsed|status|severity|rows)(?==)"
    r"|(?<![A-Za-z0-9_])(request|reply)(?= tool=)"
    r"|(?<![A-Za-z0-9_])(server)(?= (?:starting|ready)\b)"
    r"|(?<=server )(starting)(?![A-Za-z0-9_])"
    r"|(?<=severity=)(Info|Error)(?![A-Za-z0-9_])"
    r"|(?<=')(DataRow)(?=')",
    re.MULTILINE,
)


def mask_quoted(text: str) -> str:
    return _QUOTED.sub('"<masked>"', text)


def _mask_paths_and_users(text: str) -> str:
    text = _DRIVE_PATH.sub('"<masked>"', text)
    text = _UNC_PATH.sub('"<masked>"', text)
    text = _QBW_TOKEN.sub('"<masked>"', text)
    leaves = set()
    u = os.environ.get("USERNAME") or ""
    if len(u) >= 3:
        leaves.add(u)
    up = (os.environ.get("USERPROFILE") or "").rstrip("\\/")
    if up:
        leaf = ntpath.basename(up)
        if len(leaf) >= 3:
            leaves.add(leaf)
    if leaves:
        pat = re.compile(
            r"(?<![A-Za-z0-9_])(?:" + "|".join(re.escape(x) for x in sorted(leaves, key=len, reverse=True)) + r")(?![A-Za-z0-9_])",
            re.IGNORECASE,
        )
        keep = {(m.start(g), m.end(g)) for m in _LOG_FIXED_AT.finditer(text) for g in range(1, _LOG_FIXED_AT.groups + 1) if m.group(g)}

        def one(m):
            return m.group(0) if (m.start(), m.end()) in keep and m.group(0).lower() in _LOG_FIXED_WORDS else '"<masked>"'

        text = pat.sub(one, text)
    return text


class _MaskingFormatter(logging.Formatter):

    def formatException(self, ei) -> str:
        frames = []
        tb = ei[2] if ei and len(ei) > 2 else None
        while tb is not None:
            code = tb.tb_frame.f_code
            fn = code.co_filename
            if Path(fn).parent.name == "qbd_server":
                frames.append(f"qbd_server/{Path(fn).name}:{tb.tb_lineno}:{code.co_name}")
            tb = tb.tb_next
        exc = ei[1] if ei and len(ei) > 1 and isinstance(ei[1], BaseException) else Exception()
        return f"Traceback (frames inside qbd_server): {' | '.join(frames)}; {exc_token(exc)}"

    def format(self, record):
        if record.exc_info:
            record.exc_text = self.formatException(record.exc_info)
        text = super().format(record)
        if not record.getMessage().startswith(("request tool=", "reply tool=")):
            text = mask_quoted(text)
        return _mask_paths_and_users(text)


def mask_request(xml: str) -> str:
    def one(m):
        tag, text = m.group(1), m.group(2)
        return m.group(0) if _KEEP_TEXT.search(tag) else "<%s>***</%s>" % (tag, tag)

    return re.sub(r"<(\w+)>([^<>]+)</\1>", one, " ".join(xml.split()))


def _reply_summary(reply: str) -> str:
    m = re.search(r'statusCode="(\d+)"', reply)
    sev = re.search(r'statusSeverity="(\w+)"', reply)
    rows: dict = {}
    for k in ("DataRow", "SubtotalRow", "TotalRow", "TextRow"):
        n = len(re.findall("<" + k + r"[ >/]", reply))
        if n:
            rows[k] = n
    for k in re.findall(r"<(\w+Ret)[ >/]", reply):
        if k != "ReportRet":
            rows[k] = rows.get(k, 0) + 1
    out = "status=%s severity=%s rows=%s" % (m.group(1) if m else "?", sev.group(1) if sev else "?", rows)
    msg = re.search(r'statusMessage="([^"]*)"', reply)
    if msg and msg.group(1).strip() and msg.group(1).strip() != "Status OK":
        out += " has_message=yes" + (" limited_in_message=yes" if re.search(r"limited|permitted to view|out of balance", msg.group(1), re.I) else "")
    body = re.sub(r'statusMessage="[^"]*"', "", reply)
    where = [k for k in ("TextRow", "ColData", "ReportTitle", "ReportSubtitle")
             if re.search(r'<%s\b[^>]*value="[^"]*(?:limited|permitted to view|out of balance)' % k, body, re.I)
             or re.search(r"<%s>[^<]*(?:limited|permitted to view|out of balance)" % k, body, re.I)]
    if where:
        out += " limited_word_in_body=%s" % ",".join(where)
    return out




LOG_MAX_BYTES = 200 * 1024
LOG_KEEP_BYTES = 100 * 1024


def log_dir() -> Path:
    base = os.environ.get("QBD_LOG_DIR")
    if base:
        return Path(base)
    data = os.environ.get("QBD_DATA_DIR")
    if data:
        return Path(data) / "logs"
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "AskTheBooks" / "logs"


def trim_log(path: Path, max_bytes: int = LOG_MAX_BYTES, keep_bytes: int = LOG_KEEP_BYTES) -> bool:
    try:
        if path.stat().st_size <= max_bytes:
            return False
        data = path.read_bytes()
        tail = data[-keep_bytes:]
        if data[-keep_bytes - 1:-keep_bytes] != b"\n":
            nl = tail.find(b"\n")
            tail = tail[nl + 1:] if nl >= 0 else b""
        path.write_bytes(tail)
        return True
    except Exception:
        return False


def setup_logging() -> Path:
    d = log_dir()
    d.mkdir(parents=True, exist_ok=True)
    path = d / "server.log"
    trim_log(path)
    logger = logging.getLogger("qbd")
    logger.setLevel(logging.INFO)
    if not any(isinstance(h, logging.FileHandler) and getattr(h, "baseFilename", "") == str(path.resolve()) for h in logger.handlers):
        h = logging.FileHandler(path, encoding="utf-8")
        h.setFormatter(_MaskingFormatter("%(asctime)s pid=%(process)d %(levelname)s %(message)s"))
        logger.addHandler(h)
    logger.propagate = False
    return path
