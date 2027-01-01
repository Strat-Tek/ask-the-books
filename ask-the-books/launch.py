import os
import sys


def _drop_working_folder():
    try:
        cwd = os.path.normcase(os.path.abspath(os.getcwd()))
    except OSError:
        cwd = None
    kept = []
    for entry in sys.path:
        if not entry:
            continue
        if cwd is not None:
            try:
                if os.path.normcase(os.path.abspath(entry)) == cwd:
                    continue
            except (TypeError, ValueError):
                pass
        kept.append(entry)
    sys.path[:] = kept


_drop_working_folder()

import importlib.util
import json
import subprocess
import threading
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
STANDIN_FILE = "launch_standin.json"
STANDIN_FORMAT = 1
SENTENCE_MARKER = "{{ATB_SENTENCE}}"
READY_WAIT_SECONDS = 60
STATE_POLL_SECONDS = 1.0
END_WAIT_SECONDS = 2.0

READY = "READY"
PREPARING = "PREPARING"
FAILED = "FAILED"
NO_DATA = "NO-DATA"

KEY_PREPARING = "PREP1"
KEY_NO_DATA = "PREP_DATA"
KEY_CHILD_FAILED = "PREP_START"
KEY_FAILED_OTHER = "PREP_FAIL"
REASON_KEYS = {
    "uv-missing": "PREP_UV_MISSING",
    "uv-too-old": "PREP_UV_OLD",
    "python-missing": "PREP_PY",
    "python-newer-uncovered": "PREP_PY_NEWER",
    "download-failed": "PREP_NET",
    "install-failed": "PREP_FAIL",
    "timeout": "PREP_FAIL",
    "other": "PREP_FAIL",
}

_FALLBACK_STANDIN = {
    "format": STANDIN_FORMAT,
    "protocol_versions": [],
    "latest_protocol_version": None,
    "initialize": {"capabilities": {"tools": {}}, "serverInfo": {"name": "qbd", "version": ""}},
    "tools_list": {"tools": []},
    "refusal": {"content": [{"type": "text", "text": SENTENCE_MARKER}], "isError": True},
}

_SAFE_TOKEN_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:-")


def _token(value):
    text = str(value)
    return "".join(c if c in _SAFE_TOKEN_CHARS else "_" for c in text)[:64] or "-"


class StartupLog(object):

    def __init__(self, data):
        self.data = data
        self.lock_id = None
        self._lock = threading.Lock()

    def line(self, event, **fields):
        parts = [time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "launcher", "id=" + _token(self.lock_id or "-"), "event=" + _token(event)]
        for name in sorted(fields):
            parts.append("%s=%s" % (_token(name), _token(fields[name])))
        text = " ".join(parts) + "\n"
        with self._lock:
            try:
                sys.stderr.write(text)
                sys.stderr.flush()
            except (OSError, ValueError, AttributeError):
                pass
            if not self.data:
                return
            try:
                logs = os.path.join(self.data, "logs")
                if not os.path.isdir(logs):
                    os.makedirs(logs)
                with open(os.path.join(logs, "startup.log"), "a", encoding="ascii", errors="replace") as f:
                    f.write(text)
            except OSError:
                pass


def load_module(name, path):
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            return None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module
    except Exception:
        sys.modules.pop(name, None)
        return None


def load_standin(root):
    try:
        with open(os.path.join(root, STANDIN_FILE), "rb") as f:
            data = json.loads(f.read().decode("utf-8"))
        if (isinstance(data, dict) and data.get("format") == STANDIN_FORMAT and isinstance(data.get("initialize"), dict)
                and isinstance(data.get("tools_list"), dict) and isinstance(data.get("refusal"), dict)
                and isinstance(data.get("protocol_versions"), list)):
            return data, True
    except (OSError, ValueError, UnicodeDecodeError):
        pass
    return dict(_FALLBACK_STANDIN), False


def normalize_state(raw):
    state, reason = raw, ""
    if isinstance(raw, dict):
        state, reason = raw.get("state"), raw.get("reason")
    elif isinstance(raw, (tuple, list)):
        state = raw[0] if len(raw) > 0 else None
        reason = raw[1] if len(raw) > 1 else ""
    state = str(state or "").strip().upper().replace("_", "-")
    if state == "NODATA":
        state = NO_DATA
    if state not in (READY, PREPARING, FAILED, NO_DATA):
        return PREPARING, ""
    reason = str(reason or "").strip().lower()
    if state == FAILED and not reason:
        reason = "other"
    return state, reason


def sentence_key(state, reason, child_failed=False):
    if child_failed:
        return KEY_CHILD_FAILED
    if state == NO_DATA:
        return KEY_NO_DATA
    if state == FAILED:
        return REASON_KEYS.get(reason, KEY_FAILED_OTHER)
    return KEY_PREPARING


def negotiate_version(standin, params):
    requested = params.get("protocolVersion") if isinstance(params, dict) else None
    versions = standin.get("protocol_versions") or []
    if isinstance(requested, str) and requested in versions:
        return requested
    latest = standin.get("latest_protocol_version")
    if isinstance(latest, str) and latest:
        return latest
    return requested


def fill_marker(value, sentence):
    if isinstance(value, str):
        return value.replace(SENTENCE_MARKER, sentence)
    if isinstance(value, dict):
        return dict((k, fill_marker(v, sentence)) for k, v in value.items())
    if isinstance(value, list):
        return [fill_marker(v, sentence) for v in value]
    return value


def child_command(data, lock_id):
    exe = os.path.join(data, "envs", lock_id, "Scripts", "python.exe")
    return [exe, "-B", "-P", "-m", "qbd_server"]


def restore_child_environment(saved):
    prev_ph, prev_dl, prev_pp, prev_dd, prev_uv, prev_nd, prev_bc = saved
    if prev_ph is None:
        os.environ.pop("PYTHONHOME", None)
    else:
        os.environ["PYTHONHOME"] = prev_ph
    if prev_dl is None:
        os.environ.pop("QBD_DIRECT_LAUNCH", None)
    else:
        os.environ["QBD_DIRECT_LAUNCH"] = prev_dl
    if prev_pp is None:
        os.environ.pop("PYTHONPATH", None)
    else:
        os.environ["PYTHONPATH"] = prev_pp
    if prev_dd is None:
        os.environ.pop("QBD_DATA_DIR", None)
    else:
        os.environ["QBD_DATA_DIR"] = prev_dd
    if prev_uv is None:
        os.environ.pop("UV_PROJECT_ENVIRONMENT", None)
    else:
        os.environ["UV_PROJECT_ENVIRONMENT"] = prev_uv
    if prev_nd is None:
        os.environ.pop("NoDefaultCurrentDirectoryInExePath", None)
    else:
        os.environ["NoDefaultCurrentDirectoryInExePath"] = prev_nd
    if prev_bc is None:
        os.environ.pop("PYTHONDONTWRITEBYTECODE", None)
    else:
        os.environ["PYTHONDONTWRITEBYTECODE"] = prev_bc


def apply_child_environment(root, data, lock_id):
    saved = (
        os.environ.get("PYTHONHOME"),
        os.environ.get("QBD_DIRECT_LAUNCH"),
        os.environ.get("PYTHONPATH"),
        os.environ.get("QBD_DATA_DIR"),
        os.environ.get("UV_PROJECT_ENVIRONMENT"),
        os.environ.get("NoDefaultCurrentDirectoryInExePath"),
        os.environ.get("PYTHONDONTWRITEBYTECODE"),
    )
    try:
        os.environ.pop("PYTHONHOME", None)
        os.environ.pop("QBD_DIRECT_LAUNCH", None)
        os.environ["PYTHONPATH"] = os.path.join(root, "src")
        os.environ["QBD_DATA_DIR"] = data
        os.environ["UV_PROJECT_ENVIRONMENT"] = os.path.join(data, "envs", lock_id)
        os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    except BaseException:
        restore_child_environment(saved)
        raise
    return saved


def _set_binary(fd):
    if os.name == "nt":
        try:
            import msvcrt
            msvcrt.setmode(fd, os.O_BINARY)
        except (ImportError, OSError, ValueError):
            pass


def _hard_exit(code):
    os._exit(code)


class Launcher(object):

    def __init__(self, root, data, in_stream, out_stream, exit_fn=None, popen=None):
        self.root = root
        self.data = data or ""
        self._in = in_stream
        self._out = out_stream
        self._exit_fn = exit_fn or _hard_exit
        self._popen = popen or subprocess.Popen
        self.ready_wait = READY_WAIT_SECONDS
        self.poll_seconds = STATE_POLL_SECONDS
        self.end_wait = END_WAIT_SECONDS
        self._send_lock = threading.Lock()
        self._lock = threading.Lock()
        self._finish_lock = threading.Lock()
        self._finished = False
        self._wake = threading.Event()
        self._settled = threading.Event()
        self._stopping = False
        self._init_line = None
        self._init_msg = None
        self._initialized_line = None
        self._proc = None
        self._child_ready = False
        self._child_failed = False
        self._last_state = None
        self.log = StartupLog(self.data)
        self._env = load_module("atb_launch_prepare_env", os.path.join(root, "hooks", "prepare_env.py"))
        self._errors = load_module("atb_launch_qb_errors", os.path.join(root, "src", "qbd_server", "qb_errors.py"))
        self._standin, standin_ok = load_standin(root)
        self.lock_id = None
        if self._env is not None:
            try:
                self.lock_id = str(self._env.env_id(root))
            except Exception:
                self.lock_id = None
        self.log.lock_id = self.lock_id
        self.log.line("start", mode="standin", python="%d.%d.%d" % tuple(sys.version_info[:3]),
                      standin="ok" if standin_ok else "unreadable", rules="ok" if self._env is not None else "unreadable",
                      sentences="ok" if self._errors is not None else "unreadable", data="set" if self.data else "absent")
        self._starter = threading.Thread(target=self._start_when_ready, name="starter")
        self._starter.daemon = True
        self._starter.start()


    def state(self):
        if not self.data:
            result = (NO_DATA, "")
        elif self._env is None:
            result = (FAILED, "other")
        else:
            try:
                result = normalize_state(self._env.readiness(self.root, self.data))
            except Exception:
                result = (PREPARING, "")
        if result != self._last_state:
            self._last_state = result
            self.log.line("state", state=result[0], reason=result[1] or "-")
        return result


    def _write_line(self, body):
        with self._send_lock:
            try:
                self._out.write(body + b"\n")
                self._out.flush()
            except (OSError, ValueError):
                pass

    def _send(self, message):
        self._write_line(json.dumps(message, ensure_ascii=True, separators=(",", ":")).encode("utf-8"))

    def _reply(self, msg_id, result):
        self._send({"jsonrpc": "2.0", "id": msg_id, "result": result})

    def _error(self, msg_id, code, message, data=None):
        err = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        self._send({"jsonrpc": "2.0", "id": msg_id, "error": err})

    def _to_child(self, body):
        proc = self._proc
        try:
            proc.stdin.write(body + b"\n")
            proc.stdin.flush()
        except (OSError, ValueError, AttributeError):
            pass


    def initialize_result(self, msg):
        result = {"protocolVersion": negotiate_version(self._standin, msg.get("params"))}
        for name, value in self._standin.get("initialize", {}).items():
            if name != "protocolVersion":
                result[name] = value
        return result

    def refusal_result(self, key):
        if self._errors is None:
            return None
        try:
            sentence = self._errors.sentence_for(key)
        except Exception:
            return None
        return fill_marker(self._standin.get("refusal", {}), sentence)


    def run(self):
        while True:
            try:
                line = self._in.readline()
            except (OSError, ValueError):
                line = b""
            if not line:
                break
            try:
                self._handle(line)
            except Exception as e:
                self.log.line("handle-error", kind=type(e).__name__)
        return self._end()

    def _handle(self, line):
        body = line.rstrip(b"\r\n")
        if not body.strip():
            return
        try:
            msg = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            with self._lock:
                if self._child_ready:
                    self._to_child(body)
                    return
            self._error(None, -32700, "Parse error")
            return
        method = msg.get("method") if isinstance(msg, dict) else None
        has_id = isinstance(msg, dict) and "id" in msg
        if method == "server/discover":
            if has_id:
                self._error(msg["id"], -32601, "Method not found", method)
            return
        with self._lock:
            if self._child_ready:
                self._to_child(body)
                return
            if not isinstance(msg, dict):
                self._error(None, -32600, "Invalid Request")
                return
            if method == "initialize" and has_id:
                if self._init_line is None:
                    self._init_line, self._init_msg = body, msg
                self._reply(msg["id"], self.initialize_result(msg))
                self._wake.set()
                return
            if method == "notifications/initialized" and not has_id:
                if self._initialized_line is None:
                    self._initialized_line = body
                return
        if not isinstance(method, str) or not has_id:
            return
        self._request(body, msg, method)

    def _request(self, body, msg, method):
        msg_id = msg["id"]
        if method == "ping":
            self._reply(msg_id, {})
            return
        if method == "tools/list":
            self._reply(msg_id, self._standin.get("tools_list", {"tools": []}))
            return
        if method != "tools/call":
            self._error(msg_id, -32601, "Method not found", method)
            return
        state, reason = self.state()
        if state in (READY, PREPARING) and self._init_line is not None and not self._child_failed:
            waiter = threading.Thread(target=self._call_when_ready, args=(body, msg_id, state, reason), name="waiter")
            waiter.daemon = True
            waiter.start()
            return
        self._refuse(msg_id, sentence_key(state, reason, self._child_failed))

    def _call_when_ready(self, body, msg_id, state, reason):
        outcome, cur_state, cur_reason = self._wait_for_child()
        if outcome == "ready":
            with self._lock:
                self._to_child(body)
            return
        if outcome == "timeout":
            self.log.line("request-waited", seconds=self.ready_wait)
            self._refuse(msg_id, KEY_PREPARING)
            return
        if outcome == "state_failed":
            self._refuse(msg_id, sentence_key(cur_state, cur_reason, self._child_failed))
            return
        self._refuse(msg_id, sentence_key(state, reason, self._child_failed))

    def _refuse(self, msg_id, key):
        result = self.refusal_result(key)
        if result is None:
            self._error(msg_id, -32603, "Internal error")
        else:
            self._reply(msg_id, result)

    def _wait_for_child(self):
        deadline = time.monotonic() + self.ready_wait
        while True:
            with self._lock:
                if self._child_ready:
                    return "ready", READY, ""
                if self._child_failed:
                    return "child_failed", READY, ""
                proc = self._proc
            if proc is not None and proc.poll() is not None:
                self._mark_child_failed("exited-before-ready")
                continue
            if proc is None:
                cur_state, cur_reason = self.state()
                if cur_state in (FAILED, NO_DATA):
                    return "state_failed", cur_state, cur_reason
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return "timeout", PREPARING, ""
            self._wake.set()
            self._settled.wait(min(0.2, remaining))


    def _start_when_ready(self):
        while not self._stopping:
            self._wake.clear()
            if self._init_line is not None and self.state()[0] == READY:
                self._start_child()
                return
            self._wake.wait(self.poll_seconds)

    def _mark_child_failed(self, why, code=None):
        with self._lock:
            if self._child_ready or self._child_failed:
                return
            self._child_failed = True
        self._settled.set()
        self.log.line("child-failed", mode="child-failed", why=why, code="-" if code is None else code)

    def _start_child(self):
        if self.lock_id is None:
            self._mark_child_failed("no-lock-id")
            return
        started = time.monotonic()
        try:
            saved = apply_child_environment(self.root, self.data, self.lock_id)
            try:
                proc = self._popen(child_command(self.data, self.lock_id), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None, close_fds=True)
            finally:
                restore_child_environment(saved)
        except (OSError, ValueError) as e:
            self._mark_child_failed("start-error-" + type(e).__name__)
            return
        for stream in (getattr(proc, "stdin", None), getattr(proc, "stdout", None)):
            try:
                _set_binary(stream.fileno())
            except (AttributeError, OSError, ValueError):
                pass
        with self._lock:
            self._proc = proc
        self.log.line("child-start")
        try:
            proc.stdin.write(self._init_line + b"\n")
            proc.stdin.flush()
        except (OSError, ValueError):
            pass
        init_id = self._init_msg.get("id")
        queued = []
        reply = None
        while reply is None:
            try:
                raw = proc.stdout.readline()
            except (OSError, ValueError):
                raw = b""
            if not raw:
                self._mark_child_failed("exited-before-ready", proc.poll())
                return
            body = raw.rstrip(b"\r\n")
            if not body.strip():
                continue
            try:
                child_msg = json.loads(body.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                child_msg = None
            if isinstance(child_msg, dict) and "method" not in child_msg and child_msg.get("id") == init_id and "id" in child_msg:
                reply = child_msg
            else:
                queued.append(body)
        if reply.get("result") != self.initialize_result(self._init_msg):
            self.log.line("initialize-differs")
        with self._lock:
            if self._child_failed:
                return
            if self._initialized_line is not None:
                self._to_child(self._initialized_line)
            self._switch_pause()
            self._child_ready = True
            with self._send_lock:
                for body in queued:
                    try:
                        self._out.write(body + b"\n")
                    except (OSError, ValueError):
                        pass
                try:
                    self._out.flush()
                except (OSError, ValueError):
                    pass
                pump = threading.Thread(target=self._pump, args=(proc,), name="pump")
                pump.daemon = True
                pump.start()
        self._settled.set()
        self.log.line("child-ready", mode="child", seconds="%.2f" % (time.monotonic() - started), queued=len(queued))

    def _switch_pause(self):
        ...

    def _pump(self, proc):
        while True:
            try:
                raw = proc.stdout.readline()
            except (OSError, ValueError):
                raw = b""
            if not raw:
                break
            body = raw.rstrip(b"\r\n")
            if body.strip():
                self._write_line(body)
        code = proc.wait()
        self.log.line("child-exit", code=code)
        self.finish(code)


    def _end(self):
        self._stopping = True
        self._wake.set()
        with self._lock:
            proc = self._proc
        code = 0
        if proc is not None:
            try:
                proc.stdin.close()
            except (OSError, ValueError, AttributeError):
                pass
            try:
                proc.wait(timeout=self.end_wait)
            except subprocess.TimeoutExpired:
                pass
            if proc.poll() is not None:
                code = proc.returncode
        self.log.line("end", code=code)
        return code

    def finish(self, code):
        with self._finish_lock:
            if self._finished:
                return
            self._finished = True
        try:
            self._out.flush()
        except (OSError, ValueError):
            pass
        self._exit_fn(code)


def main():
    out_fd = os.dup(1)
    try:
        os.dup2(2, 1)
    except OSError:
        pass
    sys.stdout = sys.stderr
    _set_binary(out_fd)
    _set_binary(0)
    out = os.fdopen(out_fd, "wb")
    source = sys.stdin.buffer if sys.stdin is not None else open(os.devnull, "rb")
    data = os.environ.get("CLAUDE_PLUGIN_DATA", "")
    if not data.strip():
        data = ""
    launcher = Launcher(ROOT, data, source, out)
    launcher.finish(launcher.run())


if __name__ == "__main__":
    main()
