import os
import sys


def _drop_working_folder():
    try:
        cwd = os.path.normcase(os.path.abspath(os.getcwd()))
    except OSError:
        cwd = None
    keep = []
    for entry in sys.path:
        if entry in ("", "."):
            continue
        if cwd is not None:
            try:
                if os.path.normcase(os.path.abspath(entry)) == cwd:
                    continue
            except (TypeError, ValueError):
                pass
        keep.append(entry)
    sys.path[:] = keep


_drop_working_folder()

import hashlib
import json
import re
import shutil
import threading
import time

FORMAT = 1
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DEADLINE_S = 540.0
LOOKUP_S = 15.0
INSTALL_S = 420.0
VERIFY_S = 60.0
UV_DIR_S = 5.0
READER_JOIN_S = 5.0
CLEANUP_START_MIN_S = 30.0
CLEANUP_NEXT_MIN_S = 10.0
LOCK_STALE_S = 90.0
HEARTBEAT_S = 10.0
LOCK_WAIT_S = 120.0
LOCK_POLL_S = 1.0
OWNER_SILENT_S = 15.0
ENV_ASIDE_S = 10.0
UV_FLOOR = (0, 13, 4)
LOG_MAX_BYTES = 256 * 1024
LOG_KEEP_LINES = 2000

REASONS = ("uv-missing", "uv-too-old", "python-missing", "python-newer-uncovered", "download-failed", "install-failed", "timeout", "other")
UV_SYNC_FLAGS = ("--project", "--frozen", "--no-dev", "--no-build", "--no-config", "--no-python-downloads", "--system-certs", "--python", "--quiet")
WINGET_UV = os.path.join("Microsoft", "WinGet", "Packages", "astral-sh.uv_Microsoft.Winget.Source_8wekyb3d8bbwe", "uv.exe")
VERIFY_CODE = "import mcp, openpyxl, jsonschema, win32com.client"
PY_CODE = "import sys, struct; print(sys.executable); print(struct.calcsize('P') * 8); print(sys.version_info.releaselevel); print('%d.%d' % sys.version_info[:2])"
ID_RE = re.compile(r"^[0-9a-f]{16}$")
TRASH_RE = re.compile(r"^.+\.trash-\d+$")

_PYTHON_MISSING_RE = re.compile(r"No interpreter found|incompatible with the project's Python requirement", re.I)
_DOWNLOAD_RE = re.compile(r"Failed to download|Failed to fetch|error sending request|dns error|failed to lookup address|certificate|\btls\b|connect|timed out", re.I)



LOCK_FILE = "uv.lock"


def env_id(root):
    with open(os.path.join(root, LOCK_FILE), "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:16]


def paths(data, eid):
    envs = os.path.join(data, "envs")
    env = os.path.join(envs, eid)
    logs = os.path.join(data, "logs")
    return {
        "envs": envs,
        "env": env,
        "python": os.path.join(env, "Scripts", "python.exe"),
        "cfg": os.path.join(env, "pyvenv.cfg"),
        "state": os.path.join(envs, eid + ".json"),
        "lock": os.path.join(envs, eid + ".lock"),
        "logs": logs,
        "log": os.path.join(logs, "startup.log"),
    }


def read_state(data, eid):
    try:
        with open(paths(data, eid)["state"], "rb") as f:
            st = json.loads(f.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(st, dict) or st.get("id") != eid or st.get("state") not in ("building", "done", "failed"):
        return None
    return st


def read_cfg(cfg_path):
    out = {}
    try:
        with open(cfg_path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if "=" in line:
                    k, v = line.split("=", 1)
                    out[k.strip().lower()] = v.strip()
    except OSError:
        pass
    return out


def env_check(data, eid):
    p = paths(data, eid)
    if not os.path.isfile(p["python"]):
        return "no-python"
    home = read_cfg(p["cfg"]).get("home")
    if not home or not os.path.isfile(os.path.join(home, "python.exe")):
        return "no-home"
    return "ok"


def readiness(root, data):
    if not data:
        return "NO-DATA", None
    try:
        eid = env_id(root)
    except OSError:
        return "FAILED", "other"
    st = read_state(data, eid)
    if st is None or st.get("state") == "building":
        return "PREPARING", None
    if st.get("state") == "failed":
        reason = st.get("reason")
        return "FAILED", reason if reason in REASONS else "other"
    check = env_check(data, eid)
    if check == "ok":
        return "READY", None
    if check == "no-home":
        return "FAILED", "python-missing"
    return "PREPARING", None


def _utc():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def log_event(data, source, fields):
    try:
        p = paths(data, "x")
        os.makedirs(p["logs"], exist_ok=True)
        parts = [_utc(), source]
        for k in sorted(fields):
            v = fields[k]
            parts.append("%s=%s" % (k, "-" if v is None else str(v).replace(" ", "_")))
        with open(p["log"], "a", encoding="utf-8") as f:
            f.write(" ".join(parts) + "\n")
    except OSError:
        pass


def trim_log(data):
    p = paths(data, "x")["log"]
    try:
        if os.path.getsize(p) <= LOG_MAX_BYTES:
            return
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()[-LOG_KEEP_LINES:]
        tmp = p + ".tmp-%d" % os.getpid()
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.writelines(lines)
            os.replace(tmp, p)
        except OSError:
            _unlink_quietly(tmp)
    except OSError:
        pass


def _unlink_quietly(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def write_state(data, eid, state, reason=None, python=None, uv=None):
    p = paths(data, eid)
    body = json.dumps({"format": FORMAT, "id": eid, "state": state, "reason": reason, "python": python, "uv": uv, "updated": _utc()})
    tmp = p["state"] + ".tmp-%d" % os.getpid()
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(body)
        for _ in range(20):
            try:
                os.replace(tmp, p["state"])
                return
            except PermissionError:
                time.sleep(0.05)
        os.replace(tmp, p["state"])
    except BaseException:
        _unlink_quietly(tmp)
        raise



def _norm(p):
    return os.path.normcase(os.path.abspath(p))


def path_dirs(path_value=None, cwd=None):
    if path_value is None:
        path_value = os.environ.get("PATH", "")
    if cwd is None:
        cwd = os.getcwd()
    here = _norm(cwd)
    out = []
    for entry in path_value.split(os.pathsep):
        entry = entry.strip().strip('"')
        if not entry or entry == "." or not os.path.isabs(entry):
            continue
        if _norm(entry) == here:
            continue
        out.append(entry)
    return out


def find_on_path(name, path_value=None, cwd=None):
    for d in path_dirs(path_value, cwd):
        cand = os.path.join(d, name)
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    return None


def find_uv(cwd=None):
    found = find_on_path("uv.exe", os.environ.get("PATH", ""), cwd)
    if found:
        return found
    lad = os.environ.get("LOCALAPPDATA")
    if lad and os.path.isabs(lad):
        cand = os.path.join(lad, WINGET_UV)
        if os.path.isfile(cand):
            return cand
    return None


def parse_uv_version(text):
    m = re.match(r"\s*uv (\d+)\.(\d+)\.(\d+)\b", text or "")
    return tuple(int(x) for x in m.groups()) if m else None


def required_minor(root):
    with open(os.path.join(root, "pyproject.toml"), "r", encoding="utf-8") as f:
        for line in f:
            m = re.match(r'\s*requires-python\s*=\s*"\s*>=\s*3\.(\d+)', line)
            if m:
                return int(m.group(1))
    raise ValueError("requires-python floor not found")


def _wheel_cp3_minors(pkg):
    wheels = pkg.get("wheels") or []
    if not wheels:
        return None
    cp_minors = set()
    for w in wheels:
        url = (w.get("url") if isinstance(w, dict) else "") or ""
        fn = url.rsplit("/", 1)[-1]
        if not fn.endswith(".whl"):
            continue
        parts = fn[:-4].rsplit("-", 3)
        if len(parts) < 4:
            continue
        abi_tag, plat_tag = parts[-2], parts[-1]
        if "any" in plat_tag.split(".") and abi_tag == "none":
            return None
        if "win_amd64" in plat_tag.split("."):
            abis = abi_tag.split(".")
            if "none" in abis or any(a.startswith("abi3") for a in abis):
                return None
            for a in abis:
                m = re.match(r"^cp3(\d+)$", a)
                if m:
                    cp_minors.add(int(m.group(1)))
    return cp_minors if cp_minors else None


def covered_minors(root, floor=None):
    if floor is None:
        floor = required_minor(root)
    try:
        import tomllib
    except ImportError:
        return {floor}
    try:
        with open(os.path.join(root, LOCK_FILE), "rb") as f:
            doc = tomllib.load(f)
    except (OSError, ValueError):
        return set()
    pkgs = doc.get("package") if isinstance(doc, dict) else None
    if not isinstance(pkgs, list):
        return set()
    covered = None
    for pkg in pkgs:
        if not isinstance(pkg, dict):
            continue
        mins = _wheel_cp3_minors(pkg)
        if mins is not None:
            pkg_cov = {m for m in mins if m >= floor}
            covered = pkg_cov if covered is None else (covered & pkg_cov)
    return covered


def under_windowsapps(p):
    return "\\microsoft\\windowsapps\\" in os.path.normcase(os.path.abspath(p)).replace("/", "\\")


def acceptable(path, version, bits, releaselevel, minor, max_minor=None, covered=None, unbounded=False):
    if not path or not os.path.isabs(path) or not os.path.isfile(path):
        return False
    if under_windowsapps(path):
        return False
    if len(version) < 2 or version[0] != 3 or bits != 64 or releaselevel != "final":
        return False
    if unbounded:
        return version[1] >= minor
    if covered is not None:
        return version[1] in covered
    hi = minor if max_minor is None else max_minor
    return minor <= version[1] <= hi


def _same(p):
    return os.path.normcase(os.path.realpath(p))


def uv_python_dirs(printed=None):
    out = []
    if printed:
        out.append(("i", printed))
    app = (os.environ.get("APPDATA") or "").strip().strip('"')
    if app and os.path.isabs(app):
        out.append(("ii", os.path.join(app, "uv", "python")))
        out.append(("iii", os.path.join(app, "uv", "data", "python")))
    own = (os.environ.get("UV_PYTHON_INSTALL_DIR") or "").strip().strip('"')
    if own:
        out.append(("iv", own))
    return [(label, d) for label, d in out if os.path.isabs(d)]


def _folder(p):
    return _same(p).rstrip("\\/")


def inside(path, folder):
    p, f = _folder(path), _folder(folder)
    return p == f or p.startswith(f + os.sep)


def is_wide(folder):
    f = _folder(folder)
    if os.path.dirname(f) == f or f.endswith(":") or os.path.splitdrive(f)[1] in ("", os.sep):
        return True
    for raw_v in (os.environ.get("USERPROFILE"), os.environ.get("APPDATA"), os.environ.get("LOCALAPPDATA")):
        v = (raw_v or "").strip().strip('"')
        if v and os.path.isabs(v) and _folder(v) == f:
            return True
    return False


def belt_folders(uv_dirs, data):
    kept = []
    for label, d in uv_dirs:
        if is_wide(d):
            log_event(data, "hook", {"event": "belt-drop", "slot": label, "reason": "wide"})
            continue
        kept.append((label, d))
    return kept


def folders_for(home, folders):
    kept, dropped = [], []
    for label, d in folders:
        if home and inside(home, d):
            dropped.append(label)
        else:
            kept.append((label, d))
    return kept, dropped


def uv_printed_dir(uv, runner, data):
    why = None
    try:
        res = runner.run([uv, "python", "dir", "--no-config"], _uv_allow_env(), data, UV_DIR_S)
    except LockLost:
        raise
    except Exception:
        res, why = None, "error"
    if res is not None:
        lines = [ln.strip() for ln in res.text().splitlines() if ln.strip()]
        if res.timed_out:
            why = "timeout"
        elif getattr(res, "spawn_error", False):
            why = "error"
        elif not res.started:
            why = "not-started"
        elif res.code != 0:
            why = "exit"
        elif lines and os.path.isabs(lines[-1]):
            return lines[-1]
        else:
            why = "no-folder"
    log_event(data, "hook", {"event": "uv-python-dir-unread", "why": why})
    return None


def _running_python():
    exe = sys.executable
    if getattr(sys, "prefix", None) != getattr(sys, "base_prefix", None):
        exe = getattr(sys, "_base_executable", None) or exe
    if not exe:
        return None, 0
    return os.path.realpath(exe), 64 if sys.maxsize > 2 ** 32 else 32


def running_candidate(minor, max_minor=None, covered=None, unbounded=False):
    real, bits = _running_python()
    if real and acceptable(real, sys.version_info, bits, sys.version_info.releaselevel, minor, max_minor, covered=covered, unbounded=unbounded):
        return real
    return None


def running_newer_uncovered(max_minor):
    real, bits = _running_python()
    if (real and os.path.isabs(real) and os.path.isfile(real) and not under_windowsapps(real)
            and bits == 64 and sys.version_info.releaselevel == "final"
            and sys.version_info[0] == 3 and sys.version_info[1] > max_minor):
        return real
    return None


def _read_pythoncore_minor(w, target_minor):
    sub = "Software\\Python\\PythonCore\\3.%d" % target_minor
    found = []
    for hive in (w.HKEY_CURRENT_USER, w.HKEY_LOCAL_MACHINE):
        try:
            key = w.OpenKey(hive, sub, 0, w.KEY_READ | getattr(w, "KEY_WOW64_64KEY", 0))
        except OSError:
            continue
        try:
            try:
                arch = w.QueryValueEx(key, "SysArchitecture")[0]
            except OSError:
                arch = None
            try:
                ver = w.QueryValueEx(key, "Version")[0]
            except OSError:
                ver = None
            try:
                ipk = w.OpenKey(key, "InstallPath")
            except OSError:
                continue
            try:
                try:
                    exe = w.QueryValueEx(ipk, "ExecutablePath")[0]
                except OSError:
                    exe = None
                try:
                    home = w.QueryValueEx(ipk, "")[0]
                except OSError:
                    home = None
            finally:
                w.CloseKey(ipk)
        finally:
            w.CloseKey(key)
        if arch != "64bit" or not isinstance(ver, str):
            continue
        m = re.match(r"^3\.(\d+)\.(\d+)$", ver.strip())
        if not m or int(m.group(1)) != target_minor:
            continue
        exe = exe if isinstance(exe, str) and os.path.isabs(exe) else None
        home = home if isinstance(home, str) and os.path.isabs(home) else None
        if home is None and exe is not None:
            home = os.path.dirname(exe)
        if exe is not None:
            found.append((exe, home))
        if home is not None:
            alt = os.path.join(home, "python.exe")
            if exe is None or _same(alt) != _same(exe):
                found.append((alt, home))
    return found


def registered_pythons(minor, winreg_module=None, max_minor=None, covered=None):
    if winreg_module is None:
        try:
            import winreg as winreg_module
        except ImportError:
            return []
    hi = minor if max_minor is None else max_minor
    minors = sorted(covered, reverse=True) if covered is not None else range(hi, minor - 1, -1)
    found = []
    for m_try in minors:
        found.extend(_read_pythoncore_minor(winreg_module, m_try))
    return found


def _pythoncore_minors(w, floor, strict_gt=False):
    minors = set()
    for hive in (w.HKEY_CURRENT_USER, w.HKEY_LOCAL_MACHINE):
        try:
            parent = w.OpenKey(hive, "Software\\Python\\PythonCore", 0, w.KEY_READ | getattr(w, "KEY_WOW64_64KEY", 0))
        except OSError:
            continue
        try:
            if hasattr(w, "EnumKey"):
                idx = 0
                while True:
                    try:
                        name = w.EnumKey(parent, idx)
                        idx += 1
                    except OSError:
                        break
                    mm = re.match(r"^3\.(\d+)$", name)
                    if mm and (int(mm.group(1)) > floor if strict_gt else int(mm.group(1)) >= floor):
                        minors.add(int(mm.group(1)))
        finally:
            w.CloseKey(parent)
    start = floor + 1 if strict_gt else floor
    if not minors or not strict_gt:
        minors.update(range(start, start + 10))
    return sorted(minors, reverse=True)


def _unbounded_probe_minors(floor, winreg_module=None):
    if winreg_module is None:
        try:
            import winreg as winreg_module
        except ImportError:
            return set(range(floor, floor + 10))
    return set(_pythoncore_minors(winreg_module, floor, strict_gt=False))


def registered_newer_uncovered(max_minor, winreg_module=None, uv_dirs=()):
    if winreg_module is None:
        try:
            import winreg as winreg_module
        except ImportError:
            return None
    w = winreg_module
    for m_try in _pythoncore_minors(w, max_minor, strict_gt=True):
        for exe, _home in _read_pythoncore_minor(w, m_try):
            if acceptable(exe, (3, m_try), 64, "final", m_try, m_try) and not any(inside(exe, d) for _, d in uv_dirs):
                return exe
    return None


def registry_candidate(minor, winreg_module=None, uv_dirs=(), max_minor=None, covered=None):
    hi = minor if max_minor is None else max_minor
    minors = sorted(covered, reverse=True) if covered is not None else range(hi, minor - 1, -1)
    for m_try in minors:
        for exe, home in registered_pythons(m_try, winreg_module):
            kept = folders_for(home, uv_dirs)[0]
            if acceptable(exe, (3, m_try), 64, "final", minor, hi, covered=covered) and not any(inside(exe, d) for _, d in kept):
                return exe
    return None


def refusal(path, registered, folders):
    home = registered.get(_same(path))
    kept, dropped = folders_for(home, folders)
    for label, d in kept:
        if inside(path, d):
            return "uv-folder", label, dropped
    if home is None:
        return "not-registered", None, dropped
    return None, None, dropped


def parse_py_info(text):
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if len(lines) < 4:
        return None
    path, bits, level, ver_s = lines[-4], lines[-3], lines[-2], lines[-1]
    try:
        bits = int(bits)
    except ValueError:
        return None
    vm = re.match(r"^(\d+)\.(\d+)$", ver_s)
    if not vm:
        return None
    return path, (int(vm.group(1)), int(vm.group(2))), bits, level


def parse_py_output(text, minor, max_minor=None, covered=None, unbounded=False):
    info = parse_py_info(text)
    if info is None:
        return None
    path, ver, bits, level = info
    if acceptable(path, ver, bits, level, minor, max_minor, covered=covered, unbounded=unbounded):
        return path
    return None


def _run_py_env(runner, args, data, limit):
    prev_allow = os.environ.get("PYLAUNCHER_ALLOW_INSTALL")
    prev_always = os.environ.get("PYLAUNCHER_ALWAYS_INSTALL")
    prev_pp = os.environ.get("PYTHONPATH")
    prev_ph = os.environ.get("PYTHONHOME")
    prev_auto = os.environ.get("PYTHON_MANAGER_AUTOMATIC_INSTALL")
    prev_utf8 = os.environ.get("PYTHONUTF8")
    try:
        os.environ.pop("PYLAUNCHER_ALLOW_INSTALL", None)
        os.environ.pop("PYLAUNCHER_ALWAYS_INSTALL", None)
        os.environ.pop("PYTHONPATH", None)
        os.environ.pop("PYTHONHOME", None)
        os.environ["PYTHON_MANAGER_AUTOMATIC_INSTALL"] = "0"
        os.environ["PYTHONUTF8"] = "1"
        return runner.run(args, None, data, limit)
    finally:
        if prev_auto is None:
            os.environ.pop("PYTHON_MANAGER_AUTOMATIC_INSTALL", None)
        else:
            os.environ["PYTHON_MANAGER_AUTOMATIC_INSTALL"] = prev_auto
        if prev_utf8 is None:
            os.environ.pop("PYTHONUTF8", None)
        else:
            os.environ["PYTHONUTF8"] = prev_utf8
        if prev_allow is not None:
            os.environ["PYLAUNCHER_ALLOW_INSTALL"] = prev_allow
        if prev_always is not None:
            os.environ["PYLAUNCHER_ALWAYS_INSTALL"] = prev_always
        if prev_pp is not None:
            os.environ["PYTHONPATH"] = prev_pp
        if prev_ph is not None:
            os.environ["PYTHONHOME"] = prev_ph


def _uv_allow_env(env_dir=None):
    pairs = (
        ("SYSTEMROOT", os.environ.get("SYSTEMROOT")),
        ("WINDIR", os.environ.get("WINDIR")),
        ("PATH", os.environ.get("PATH")),
        ("PATHEXT", os.environ.get("PATHEXT")),
        ("COMSPEC", os.environ.get("COMSPEC")),
        ("TEMP", os.environ.get("TEMP")),
        ("TMP", os.environ.get("TMP")),
        ("LOCALAPPDATA", os.environ.get("LOCALAPPDATA")),
        ("APPDATA", os.environ.get("APPDATA")),
        ("PROGRAMDATA", os.environ.get("PROGRAMDATA")),
        ("USERPROFILE", os.environ.get("USERPROFILE")),
        ("UV_PROJECT_ENVIRONMENT", env_dir if env_dir is not None else os.environ.get("UV_PROJECT_ENVIRONMENT")),
        ("SSL_CERT_FILE", os.environ.get("SSL_CERT_FILE")),
        ("SSL_CERT_DIR", os.environ.get("SSL_CERT_DIR")),
    )
    return {k: v for k, v in pairs if v is not None}


def _run_verify_env(runner, args, data, limit):
    prev_pp = os.environ.get("PYTHONPATH")
    prev_ph = os.environ.get("PYTHONHOME")
    prev_bc = os.environ.get("PYTHONDONTWRITEBYTECODE")
    try:
        os.environ.pop("PYTHONPATH", None)
        os.environ.pop("PYTHONHOME", None)
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
        return runner.run(args, None, data, limit)
    finally:
        if prev_bc is None:
            os.environ.pop("PYTHONDONTWRITEBYTECODE", None)
        else:
            os.environ["PYTHONDONTWRITEBYTECODE"] = prev_bc
        if prev_pp is not None:
            os.environ["PYTHONPATH"] = prev_pp
        if prev_ph is not None:
            os.environ["PYTHONHOME"] = prev_ph


def classify(code, text, timed_out=False):
    if timed_out:
        return "timeout"
    if code == 0:
        return None
    if _PYTHON_MISSING_RE.search(text or ""):
        return "python-missing"
    if _DOWNLOAD_RE.search(text or ""):
        return "download-failed"
    return "install-failed"



class StepResult(object):
    def __init__(self, code, out, timed_out, started, spawn_error=False):
        self.code = code
        self.out = out
        self.timed_out = timed_out
        self.started = started
        self.spawn_error = spawn_error

    def text(self):
        return self.out.decode("utf-8", errors="replace")


_K32 = None


def _kernel32():
    global _K32
    if _K32 is not None:
        return _K32
    import ctypes
    from ctypes import wintypes

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR), ("lpTitle", wintypes.LPWSTR),
                    ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD), ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD),
                    ("dwXCountChars", wintypes.DWORD), ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD),
                    ("lpReserved2", ctypes.c_void_p), ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE),
                    ("hStdError", wintypes.HANDLE)]

    class STARTUPINFOEXW(ctypes.Structure):
        _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE), ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]

    class BASIC_LIMIT(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                    "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class EXTENDED_LIMIT(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC_LIMIT), ("IoInfo", IO_COUNTERS), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    H, B, D = wintypes.HANDLE, wintypes.BOOL, wintypes.DWORD
    k.OpenProcess.argtypes = [D, B, D]
    k.OpenProcess.restype = H
    k.GetProcessTimes.argtypes = [H, ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME),
                                  ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME)]
    k.GetProcessTimes.restype = B
    k.GetCurrentProcess.argtypes = []
    k.GetCurrentProcess.restype = H
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k.CreateJobObjectW.restype = H
    k.SetInformationJobObject.argtypes = [H, ctypes.c_int, ctypes.c_void_p, D]
    k.SetInformationJobObject.restype = B
    k.AssignProcessToJobObject.argtypes = [H, H]
    k.AssignProcessToJobObject.restype = B
    k.TerminateJobObject.argtypes = [H, wintypes.UINT]
    k.TerminateJobObject.restype = B
    k.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, B, D, ctypes.c_void_p,
                                 wintypes.LPCWSTR, ctypes.POINTER(STARTUPINFOEXW), ctypes.POINTER(PROCESS_INFORMATION)]
    k.CreateProcessW.restype = B
    k.ResumeThread.argtypes = [H]
    k.ResumeThread.restype = D
    k.TerminateProcess.argtypes = [H, wintypes.UINT]
    k.TerminateProcess.restype = B
    k.WaitForSingleObject.argtypes = [H, D]
    k.WaitForSingleObject.restype = D
    k.GetExitCodeProcess.argtypes = [H, ctypes.POINTER(D)]
    k.GetExitCodeProcess.restype = B
    k.CloseHandle.argtypes = [H]
    k.CloseHandle.restype = B
    k.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, D, D, ctypes.POINTER(ctypes.c_size_t)]
    k.InitializeProcThreadAttributeList.restype = B
    k.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, D, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
    k.UpdateProcThreadAttribute.restype = B
    k.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    k.DeleteProcThreadAttributeList.restype = None

    class NS(object):
        pass
    ns = NS()
    ns.ctypes, ns.wintypes, ns.k = ctypes, wintypes, k
    ns.STARTUPINFOEXW, ns.PROCESS_INFORMATION, ns.EXTENDED_LIMIT = STARTUPINFOEXW, PROCESS_INFORMATION, EXTENDED_LIMIT
    _K32 = ns
    return ns


JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
CREATE_SUSPENDED = 0x00000004
CREATE_UNICODE_ENVIRONMENT = 0x00000400
CREATE_NO_WINDOW = 0x08000000
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
STARTF_USESTDHANDLES = 0x00000100
PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 0x102
SYNCHRONIZE = 0x00100000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
ERROR_INVALID_PARAMETER = 87


def _process_created(handle):
    try:
        ns = _kernel32()
        ft = ns.wintypes.FILETIME
        ct, et, kt, ut = ft(), ft(), ft(), ft()
        if not ns.k.GetProcessTimes(handle, ns.ctypes.byref(ct), ns.ctypes.byref(et), ns.ctypes.byref(kt), ns.ctypes.byref(ut)):
            return None
        return (ct.dwHighDateTime << 32) | ct.dwLowDateTime
    except Exception:
        return None


def _own_created():
    if os.name != "nt":
        return 0
    try:
        created = _process_created(_kernel32().k.GetCurrentProcess())
        return created if created else 0
    except Exception:
        return 0


class Job(object):

    def __init__(self):
        ns = _kernel32()
        self.ns = ns
        h = ns.k.CreateJobObjectW(None, None)
        if not h:
            raise OSError(0, "", None, ns.ctypes.get_last_error())
        self.handle = h
        info = ns.EXTENDED_LIMIT()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not ns.k.SetInformationJobObject(h, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ns.ctypes.byref(info), ns.ctypes.sizeof(info)):
            err = ns.ctypes.get_last_error()
            ns.k.CloseHandle(h)
            self.handle = None
            raise OSError(0, "", None, err)

    def terminate(self):
        if self.handle:
            self.ns.k.TerminateJobObject(self.handle, 1)

    def close(self):
        if self.handle:
            self.ns.k.CloseHandle(self.handle)
            self.handle = None

    def start(self, args, env, cwd):
        import msvcrt
        import subprocess
        ns = self.ns
        ctypes, k = ns.ctypes, ns.k
        r_fd = w_fd = nul_fd = None
        attr_buf = None
        handed = False
        try:
            r_fd, w_fd = os.pipe()
            nul_fd = os.open(os.devnull, os.O_RDONLY)
            w_h = msvcrt.get_osfhandle(w_fd)
            nul_h = msvcrt.get_osfhandle(nul_fd)
            os.set_handle_inheritable(w_h, True)
            os.set_handle_inheritable(nul_h, True)
            handles = (ctypes.c_void_p * 2)(nul_h, w_h)
            size = ctypes.c_size_t(0)
            k.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
            attr_buf = ctypes.create_string_buffer(size.value)
            if not k.InitializeProcThreadAttributeList(attr_buf, 1, 0, ctypes.byref(size)):
                attr_buf = None
                raise OSError(0, "", None, ctypes.get_last_error())
            if not k.UpdateProcThreadAttribute(attr_buf, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST, handles, ctypes.sizeof(handles), None, None):
                raise OSError(0, "", None, ctypes.get_last_error())
            si = ns.STARTUPINFOEXW()
            si.StartupInfo.cb = ctypes.sizeof(si)
            si.StartupInfo.dwFlags = STARTF_USESTDHANDLES
            si.StartupInfo.hStdInput = nul_h
            si.StartupInfo.hStdOutput = w_h
            si.StartupInfo.hStdError = w_h
            si.lpAttributeList = ctypes.cast(attr_buf, ctypes.c_void_p)
            pi = ns.PROCESS_INFORMATION()
            if env is None:
                env_buf = None
                flags = CREATE_SUSPENDED | CREATE_NO_WINDOW | EXTENDED_STARTUPINFO_PRESENT
            else:
                block = "".join("%s=%s\0" % (key, env[key]) for key in sorted(env, key=lambda s: s.upper())) + "\0"
                env_buf = ctypes.create_unicode_buffer(block)
                flags = CREATE_SUSPENDED | CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO_PRESENT
            cmd_buf = ctypes.create_unicode_buffer(subprocess.list2cmdline(args))
            ok = k.CreateProcessW(args[0], cmd_buf, None, None, True, flags, env_buf, cwd, ctypes.byref(si), ctypes.byref(pi))
            if not ok:
                return None
            if not k.AssignProcessToJobObject(self.handle, pi.hProcess):
                err = ctypes.get_last_error()
                k.TerminateProcess(pi.hProcess, 1)
                k.CloseHandle(pi.hThread)
                k.CloseHandle(pi.hProcess)
                raise OSError(0, "", None, err)
            if k.ResumeThread(pi.hThread) == 0xFFFFFFFF:
                err = ctypes.get_last_error()
                k.TerminateProcess(pi.hProcess, 1)
                k.CloseHandle(pi.hThread)
                k.CloseHandle(pi.hProcess)
                raise OSError(0, "", None, err)
            k.CloseHandle(pi.hThread)
            try:
                child = Child(self, pi.hProcess, pi.dwProcessId, r_fd)
            except BaseException:
                k.TerminateProcess(pi.hProcess, 1)
                k.CloseHandle(pi.hProcess)
                raise
            handed = True
            return child
        finally:
            if attr_buf is not None:
                k.DeleteProcThreadAttributeList(attr_buf)
            for fd in (w_fd, nul_fd) + (() if handed else (r_fd,)):
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass


class Child(object):
    def __init__(self, job, hprocess, pid, r_fd):
        self.job = job
        self.hprocess = hprocess
        self.pid = pid
        self.r_fd = r_fd
        self.chunks = []
        self.size = 0
        self.mutex = threading.Lock()
        self.reader = threading.Thread(target=self._read)
        self.reader.daemon = True
        self.reader.start()

    def _read(self):
        try:
            while True:
                b = os.read(self.r_fd, 65536)
                if not b:
                    break
                with self.mutex:
                    self.chunks.append(b)
                    self.size += len(b)
                    while self.size > 65536 and len(self.chunks) > 1:
                        self.size -= len(self.chunks.pop(0))
        except OSError:
            pass
        finally:
            try:
                os.close(self.r_fd)
            except OSError:
                pass

    def wait(self, limit, abort=None):
        ns = self.job.ns
        end = time.monotonic() + max(0.0, limit)
        rc = WAIT_TIMEOUT
        while True:
            left = end - time.monotonic()
            if left <= 0 or (abort is not None and abort.is_set()):
                break
            rc = ns.k.WaitForSingleObject(self.hprocess, int(min(left, 0.25) * 1000) + 1)
            if rc == WAIT_OBJECT_0:
                break
        timed_out = rc != WAIT_OBJECT_0
        self.job.terminate()
        if timed_out:
            ns.k.WaitForSingleObject(self.hprocess, 5000)
        code = ns.wintypes.DWORD(0)
        ns.k.GetExitCodeProcess(self.hprocess, ns.ctypes.byref(code))
        ns.k.CloseHandle(self.hprocess)
        self.reader.join(READER_JOIN_S)
        with self.mutex:
            out = b"".join(list(self.chunks))
        return StepResult(None if timed_out else int(code.value), out, timed_out, True)


class Runner(object):

    def __init__(self, clock, abort=None, data=None):
        self.clock = clock
        self.abort = abort
        self.data = data
        self.job = None

    def run(self, args, env, cwd, limit):
        if self.abort is not None and self.abort.is_set():
            raise LockLost()
        limit = min(limit, self.clock.left())
        if limit <= 0:
            return StepResult(None, b"", True, False)
        self.close()
        self.job = Job()
        try:
            child = self.job.start(args, env, cwd)
        except OSError as e:
            log_dir = self.data or os.environ.get("CLAUDE_PLUGIN_DATA")
            if log_dir:
                log_event(log_dir, "hook", {
                    "event": "spawn-error",
                    "kind": type(e).__name__,
                    "errno": e.errno,
                    "winerror": getattr(e, "winerror", None),
                })
            return StepResult(None, b"", False, False, spawn_error=True)
        if child is None:
            return StepResult(None, b"", False, False)
        res = child.wait(limit, self.abort)
        if self.abort is not None and self.abort.is_set():
            raise LockLost()
        return res

    def close(self):
        if self.job is not None:
            self.job.close()
            self.job = None


class LockLost(Exception):
    ...


class Clock(object):
    def __init__(self, deadline):
        self.t0 = time.monotonic()
        self.deadline = deadline

    def left(self):
        return self.deadline - (time.monotonic() - self.t0)

    def spent(self):
        return time.monotonic() - self.t0



class Lock(object):
    def __init__(self, path):
        self.path = path
        self.guard = path + ".takeover"
        self.owner_mark = "%d %s %s %d" % (os.getpid(), _utc(), hashlib.sha256(os.urandom(16)).hexdigest()[:16], _own_created())
        self.stop = threading.Event()
        self.lost = threading.Event()
        self.thread = None
        self.held = False

    @staticmethod
    def _excl(path, text):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return False
        try:
            os.write(fd, (text + "\n").encode("ascii"))
        finally:
            os.close(fd)
        return True

    def _create(self):
        return self._excl(self.path, self.owner_mark)

    @staticmethod
    def _text(path):
        try:
            with open(path, "r", encoding="ascii", errors="replace") as f:
                return f.read().strip()
        except OSError:
            return None

    def is_mine(self):
        return self._text(self.path) == self.owner_mark

    def _drop_own_guard(self):
        if self._text(self.guard) == self.owner_mark:
            _unlink_quietly(self.guard)

    def _remove_stale_guard(self):
        seen = self._text(self.guard)
        try:
            if seen is None:
                return
            age = time.time() - os.stat(self.guard).st_mtime
            if age < LOCK_STALE_S and not owner_is_dead(seen, age):
                return
            aside = "%s.stale-%d" % (self.guard, os.getpid())
            os.replace(self.guard, aside)
        except OSError:
            return
        aside_text = self._text(aside)
        try:
            age = time.time() - os.stat(aside).st_mtime
            old = age >= LOCK_STALE_S or owner_is_dead(aside_text, age)
        except OSError:
            old = False
        if old and aside_text == seen:
            _unlink_quietly(aside)
            return
        try:
            os.rename(aside, self.guard)
        except OSError:
            _unlink_quietly(aside)

    def acquire(self):
        if self._create():
            self.held = True
            return True
        if not lock_can_be_taken(self.path):
            return False
        if not self._excl(self.guard, self.owner_mark):
            self._remove_stale_guard()
            return False
        try:
            if os.path.exists(self.path):
                if not lock_can_be_taken(self.path):
                    return False
                aside = "%s.stale-%d" % (self.path, os.getpid())
                try:
                    os.replace(self.path, aside)
                except OSError:
                    return False
                young = not lock_can_be_taken(aside)
                if young:
                    try:
                        os.rename(aside, self.path)
                    except OSError:
                        _unlink_quietly(aside)
                    return False
                try:
                    os.unlink(aside)
                except OSError:
                    pass
            if self._create():
                self.held = True
                return True
            return False
        finally:
            self._drop_own_guard()

    def refresh(self):
        if not self.is_mine():
            return False
        try:
            os.utime(self.path, None)
        except OSError:
            pass
        return True

    def start_heartbeat(self):
        def beat():
            while not self.stop.wait(HEARTBEAT_S):
                if not self.refresh():
                    self.lost.set()
                    break
        self.thread = threading.Thread(target=beat)
        self.thread.daemon = True
        self.thread.start()

    def release(self):
        self.stop.set()
        if self.thread is not None:
            self.thread.join(2)
        if self.held:
            for attempt in range(20):
                if not self.is_mine():
                    break
                try:
                    os.unlink(self.path)
                    break
                except FileNotFoundError:
                    break
                except PermissionError:
                    if attempt == 19:
                        break
                    time.sleep(0.05)
                except OSError:
                    break
            self.held = False


def owner_is_dead(text, age):
    try:
        pid_s, _utc_s, _mark, created_s = (text or "").split(" ")
        pid, created = int(pid_s), int(created_s)
    except ValueError:
        return False
    if os.name != "nt" or not (0 < pid <= 0xFFFFFFFF) or created <= 0:
        return False
    try:
        ns = _kernel32()
        h = ns.k.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return ns.ctypes.get_last_error() == ERROR_INVALID_PARAMETER and age > OWNER_SILENT_S
        try:
            now = _process_created(h)
            if now is not None and now != created:
                return True
            return ns.k.WaitForSingleObject(h, 0) == WAIT_OBJECT_0
        finally:
            ns.k.CloseHandle(h)
    except Exception:
        return False


def lock_is_fresh(path):
    try:
        return time.time() - os.stat(path).st_mtime < LOCK_STALE_S
    except OSError:
        return False


def lock_can_be_taken(path):
    if not lock_is_fresh(path):
        return True
    try:
        age = time.time() - os.stat(path).st_mtime
    except OSError:
        return True
    return owner_is_dead(Lock._text(path), age)


def _waited(data, eid, clock, t0, outcome, res):
    log_event(data, "hook", {"id": eid, "event": "lock-wait", "outcome": outcome, "secs": round(clock.spent() - t0, 1)})
    return res


def wait_for_lock(root, data, eid, clock, lock):
    t0 = clock.spent()
    st0 = read_state(data, eid) or {}
    seen = (st0.get("state"), st0.get("updated"))
    while clock.spent() < LOCK_WAIT_S and clock.left() > 0:
        time.sleep(min(LOCK_POLL_S, max(0.0, min(LOCK_WAIT_S - clock.spent(), clock.left()))))
        try:
            if readiness(root, data)[0] == "READY":
                return _waited(data, eid, clock, t0, "ready", None)
            st = read_state(data, eid) or {}
            if st.get("state") == "failed" and not os.path.exists(lock.path) and not os.path.exists(lock.guard):
                return _waited(data, eid, clock, t0, "failed", None)
            if lock.acquire():
                st = read_state(data, eid) or {}
                if st.get("state") == "failed" and (st.get("state"), st.get("updated")) != seen:
                    lock.release()
                    return _waited(data, eid, clock, t0, "failed", None)
                return _waited(data, eid, clock, t0, "taken", lock)
        except OSError:
            continue
    return _waited(data, eid, clock, t0, "gave-up", None)



TEMP_RES = (re.compile(r"^[0-9a-f]{16}\.json\.tmp-\d+$"), re.compile(r"^[0-9a-f]{16}\.lock\.stale-\d+$"),
            re.compile(r"^[0-9a-f]{16}\.lock\.takeover\.stale-\d+$"))
LOG_TEMP_RE = re.compile(r"^startup\.log\.tmp-\d+$")


def remove_old_temporaries(data, eid):
    p = paths(data, eid)
    for folder, patterns in ((p["envs"], TEMP_RES), (p["logs"], (LOG_TEMP_RE,))):
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            if not any(r.match(name) for r in patterns):
                continue
            full = os.path.join(folder, name)
            try:
                if os.path.isfile(full) and time.time() - os.stat(full).st_mtime >= LOCK_STALE_S:
                    os.unlink(full)
            except OSError:
                pass

def cleanup(data, eid, clock):
    removed, kept = 0, 0
    try:
        st = read_state(data, eid)
        if st is None or st.get("state") != "done":
            return removed, kept
        if clock.left() < CLEANUP_START_MIN_S:
            return removed, kept
        envs = paths(data, eid)["envs"]
        targets = []
        for name in sorted(os.listdir(envs)):
            full = os.path.join(envs, name)
            if not os.path.isdir(full):
                continue
            if ID_RE.match(name) and name != eid and not lock_is_fresh(os.path.join(envs, name + ".lock")):
                targets.append((full, os.path.join(envs, name + ".json")))
            elif TRASH_RE.match(name):
                targets.append((full, None))
        old_venv = os.path.join(data, "venv")
        if os.path.isdir(old_venv):
            targets.append((old_venv, None))
        remove_old_temporaries(data, eid)
        for full, state_file in targets:
            if clock.left() < CLEANUP_NEXT_MIN_S:
                break
            base = os.path.basename(full)
            if TRASH_RE.match(base):
                trash = full
            else:
                trash = os.path.join(envs, "%s.trash-%d" % (base, os.getpid()))
                try:
                    os.rename(full, trash)
                except OSError:
                    kept += 1
                    log_event(data, "hook", {"event": "cleanup-held", "folder": base})
                    continue
                if state_file:
                    try:
                        os.unlink(state_file)
                    except OSError:
                        pass
            shutil.rmtree(trash, ignore_errors=True)
            if os.path.exists(trash):
                kept += 1
                log_event(data, "hook", {"event": "cleanup-partial", "folder": base})
            else:
                removed += 1
    except Exception:
        pass
    return removed, kept




def previous_env_bases(data, eid):
    if not data:
        return []
    envs = paths(data, eid or "x")["envs"]
    try:
        names = os.listdir(envs)
    except OSError:
        return []
    found = []
    for name in names:
        if not ID_RE.match(name) or name == eid:
            continue
        cfg_path = os.path.join(envs, name, "pyvenv.cfg")
        if not os.path.isfile(cfg_path):
            continue
        cfg = read_cfg(cfg_path)
        home = cfg.get("home")
        if not home:
            continue
        ver = cfg.get("version_info") or cfg.get("version") or ""
        st = read_state(data, name)
        done_rank = 0 if (isinstance(st, dict) and st.get("state") == "done") else 1
        try:
            mt = os.stat(cfg_path).st_mtime
        except OSError:
            mt = 0.0
        found.append((done_rank, -mt, name, os.path.join(home, "python.exe"), ver))
    found.sort(key=lambda item: (item[0], item[1], item[2]))
    return [(exe, ver) for _, _, _, exe, ver in found]


def find_python_result(root, runner, data, cwd, uv=None, eid=None):
    floor = required_minor(root)
    covered = covered_minors(root, floor)
    if covered is not None and not covered:
        return None, "other"
    unbounded = covered is None
    if unbounded:
        probe_minors = _unbounded_probe_minors(floor)
        ceiling = None
    else:
        probe_minors = set(covered)
        ceiling = max(covered)
    if eid is None:
        try:
            eid = env_id(root)
        except OSError:
            eid = None
    uv_dirs = belt_folders(uv_python_dirs(uv_printed_dir(uv, runner, data) if uv else None), data)
    registered = {}
    for exe, home in registered_pythons(floor, covered=probe_minors):
        registered.setdefault(_same(exe), home)

    def take(cand, step):
        if not cand:
            return None
        why, slot, dropped = refusal(cand, registered, uv_dirs)
        for label in dropped:
            log_event(data, "hook", {"event": "belt-drop", "slot": label, "reason": "holds-install", "step": step})
        if why == "uv-folder":
            log_event(data, "hook", {"event": "refused", "slot": slot, "step": step})
            return None
        if why:
            log_event(data, "hook", {"event": "refused", "reason": why, "step": step})
            return None
        return cand

    def in_uv_dir(cand):
        return any(inside(cand, d) for _, d in uv_dirs)

    for prev_exe, cfg_ver in previous_env_bases(data, eid):
        m = re.match(r"^3\.(\d+)\.\d+$", cfg_ver.strip())
        if not m:
            continue
        prev_minor = int(m.group(1))
        if acceptable(prev_exe, (3, prev_minor), 64, "final", floor, ceiling, covered=covered, unbounded=unbounded):
            found = take(prev_exe, "previous")
            if found:
                return found, None

    run_cand = take(running_candidate(floor, ceiling, covered=covered, unbounded=unbounded), "running")
    if not unbounded and len(covered) == 1 and floor in covered and run_cand:
        return run_cand, None
    reg_best = None
    reg_minor = -1
    for m_try in sorted(probe_minors, reverse=True):
        cand = registry_candidate(m_try, uv_dirs=uv_dirs)
        found = take(cand, "registry")
        if found:
            reg_best = found
            reg_minor = m_try
            break
    if run_cand and (reg_best is None or sys.version_info[1] >= reg_minor):
        return run_cand, None
    if reg_best:
        return reg_best, None

    py = find_on_path("py.exe", os.environ.get("PATH", ""), cwd)
    py_spawn_failed = False
    if py:
        if unbounded:
            res = _run_py_env(runner, [py, "-B", "-P", "-c", PY_CODE], data, LOOKUP_S)
            if getattr(res, "spawn_error", False):
                py_spawn_failed = True
            elif res.code == 0:
                found = take(parse_py_output(res.text(), floor, ceiling, covered=covered, unbounded=True), "py")
                if found:
                    return found, None
        if not py_spawn_failed:
            for m_try in sorted(probe_minors, reverse=True):
                res = _run_py_env(runner, [py, "-V:3.%d" % m_try, "-B", "-P", "-c", PY_CODE], data, LOOKUP_S)
                if getattr(res, "spawn_error", False):
                    py_spawn_failed = True
                    break
                if res.code == 0:
                    found = take(parse_py_output(res.text(), floor, ceiling, covered=covered, unbounded=unbounded), "py")
                    if found:
                        return found, None

    if not unbounded:
        rn = running_newer_uncovered(ceiling)
        if rn and not in_uv_dir(rn):
            return None, "python-newer-uncovered"
        reg_new = registered_newer_uncovered(ceiling, uv_dirs=uv_dirs)
        if reg_new:
            return None, "python-newer-uncovered"
        if py and not py_spawn_failed:
            res = _run_py_env(runner, [py, "-B", "-P", "-c", PY_CODE], data, LOOKUP_S)
            if res.code == 0:
                info = parse_py_info(res.text())
                if info:
                    p_exe, p_ver, p_bits, p_lvl = info
                    if p_ver[0] == 3 and p_ver[1] > ceiling and acceptable(p_exe, p_ver, p_bits, p_lvl, p_ver[1], p_ver[1]) and not in_uv_dir(p_exe):
                        return None, "python-newer-uncovered"
    return None, "python-missing"


def find_python(root, runner, data, cwd, uv=None, eid=None):
    return find_python_result(root, runner, data, cwd, uv, eid)[0]


def build(root, data, eid, clock, cwd, abort=None):
    p = paths(data, eid)
    runner = Runner(clock, abort, data)
    try:
        uv = find_uv(cwd=cwd)
        if not uv:
            return "failed", "uv-missing", None, None
        res = runner.run([uv, "--version"], _uv_allow_env(), data, LOOKUP_S)
        if res.timed_out:
            return "failed", "timeout", None, None
        if getattr(res, "spawn_error", False):
            return "failed", "other", None, None
        if not res.started or res.code != 0:
            return "failed", "uv-missing", None, None
        uv_ver = parse_uv_version(res.text())
        if uv_ver is None or uv_ver < UV_FLOOR:
            return "failed", "uv-too-old", None, None
        uv_s = "%d.%d.%d" % uv_ver
        py, py_reason = find_python_result(root, runner, data, cwd, uv, eid)
        if not py:
            return "failed", py_reason or "python-missing", None, uv_s
        if os.path.exists(p["env"]):
            trash = os.path.join(p["envs"], "%s.trash-%d" % (eid, os.getpid()))
            if os.path.exists(trash):
                trash = os.path.join(p["envs"], "%s.trash-%d%06d" % (eid, os.getpid(), time.monotonic_ns() % 1000000))
            moved = False
            aside_end = time.monotonic() + ENV_ASIDE_S
            while os.path.exists(p["env"]):
                try:
                    os.rename(p["env"], trash)
                    moved = True
                    break
                except OSError:
                    if time.monotonic() >= aside_end or clock.left() <= 0:
                        break
                    time.sleep(min(0.5, max(0.0, min(aside_end - time.monotonic(), clock.left()))))
            if not os.path.exists(p["env"]):
                if moved:
                    shutil.rmtree(trash, ignore_errors=True)
            else:
                log_event(data, "hook", {"id": eid, "event": "env-held"})
                shutil.rmtree(p["env"], ignore_errors=True)
        args = [uv, "sync", "--project", root, "--frozen", "--no-dev", "--no-build", "--no-config", "--no-python-downloads",
                "--system-certs", "--python", py, "--quiet"]
        t = time.monotonic()
        res = runner.run(args, _uv_allow_env(p["env"]), data, INSTALL_S)
        install_s = round(time.monotonic() - t, 1)
        reason = classify(res.code, res.text(), res.timed_out)
        if reason is None and not res.started:
            reason = "install-failed"
        if reason:
            log_event(data, "hook", {"id": eid, "step": "install", "reason": reason, "secs": install_s})
            return "failed", reason, None, uv_s
        res = _run_verify_env(runner, [p["python"], "-B", "-P", "-c", VERIFY_CODE], data, VERIFY_S)
        if res.timed_out:
            return "failed", "timeout", None, uv_s
        if res.code != 0:
            return "failed", "install-failed", None, uv_s
        cfg = read_cfg(p["cfg"])
        py_ver = cfg.get("version_info") or cfg.get("version")
        log_event(data, "hook", {"id": eid, "step": "install", "reason": None, "secs": install_s})
        return "done", None, py_ver, uv_s
    finally:
        runner.close()


def _silence():
    try:
        devnull = open(os.devnull, "w")
        sys.stdout = devnull
        sys.stderr = devnull
        fd = os.open(os.devnull, os.O_WRONLY)
        os.dup2(fd, 1)
        os.dup2(fd, 2)
        if fd not in (1, 2):
            os.close(fd)
    except OSError:
        pass


def _exception_fields(eid, e):
    fields = {"id": eid, "event": "exception", "kind": type(e).__name__}
    if isinstance(e, OSError):
        fields["errno"] = e.errno
        fields["winerror"] = getattr(e, "winerror", None)
    return fields


def main():
    _silence()
    clock = Clock(DEADLINE_S)
    data = os.environ.get("CLAUDE_PLUGIN_DATA")
    if not data:
        return
    root = ROOT
    try:
        cwd = os.getcwd()
    except OSError:
        cwd = root
    lock = None
    eid = None
    try:
        p0 = paths(data, "x")
        os.makedirs(p0["envs"], exist_ok=True)
        os.makedirs(p0["logs"], exist_ok=True)
        trim_log(data)
        env_root = os.environ.get("CLAUDE_PLUGIN_ROOT")
        if env_root and _norm(env_root) != _norm(root):
            log_event(data, "hook", {"event": "root-differs"})
        eid = env_id(root)
        if readiness(root, data)[0] == "READY":
            removed, kept = cleanup(data, eid, clock)
            log_event(data, "hook", {"id": eid, "state": "done", "mode": "fast", "removed": removed, "kept": kept,
                                     "secs": round(clock.spent(), 2)})
            return
        lock = Lock(paths(data, eid)["lock"])
        try:
            acquired = lock.acquire()
        except OSError:
            acquired = False
        if not acquired:
            log_event(data, "hook", {"id": eid, "event": "lock-busy"})
            lock = wait_for_lock(root, data, eid, clock, lock)
            if lock is None:
                return
        if readiness(root, data)[0] == "READY":
            lock.release()
            lock = None
            log_event(data, "hook", {"id": eid, "event": "ready-after-lock"})
            return
        write_state(data, eid, "building")
        lock.start_heartbeat()
        try:
            state, reason, py_ver, uv_ver = build(root, data, eid, clock, cwd, lock.lost)
        except LockLost:
            state, reason, py_ver, uv_ver = None, None, None, None
        except Exception as e:
            log_event(data, "hook", _exception_fields(eid, e))
            state, reason, py_ver, uv_ver = "failed", "other", None, None
        if state is None or lock.lost.is_set() or not lock.is_mine():
            log_event(data, "hook", {"id": eid, "event": "lock-lost", "secs": round(clock.spent(), 1)})
            lock.release()
            lock = None
            return
        write_state(data, eid, state, reason, py_ver, uv_ver)
        lock.release()
        lock = None
        removed, kept = cleanup(data, eid, clock) if state == "done" else (0, 0)
        log_event(data, "hook", {"id": eid, "state": state, "reason": reason, "python": py_ver, "uv": uv_ver, "mode": "build",
                                 "removed": removed, "kept": kept, "secs": round(clock.spent(), 1)})
    except Exception as e:
        try:
            if lock is not None and eid is not None and not lock.lost.is_set() and lock.is_mine():
                write_state(data, eid, "failed", "other")
            log_event(data, "hook", _exception_fields(eid, e))
        except Exception:
            pass
    finally:
        if lock is not None:
            lock.release()


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        pass
    os._exit(0)
