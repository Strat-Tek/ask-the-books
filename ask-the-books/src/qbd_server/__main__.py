import atexit
import logging
import os
import signal
import sys
import time
from pathlib import Path

from .qb_errors import QbError, exc_token, sentence_for
from .qb_session import setup_logging


def install_exit_hooks(session) -> None:
    atexit.register(lambda: session.shutdown(source="atexit"))

    def _on_signal(_signum, _frame):
        session.shutdown(source="signal %s" % _signum)
        os._exit(0)

    for name in ("SIGTERM", "SIGINT", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            signal.signal(sig, _on_signal)
        except (ValueError, OSError):
            logging.getLogger("qbd").warning("could not hook %s", name)
    if os.name == "nt":
        try:
            import ctypes

            handler_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)

            def _on_console_event(_event):
                session.shutdown(source="console event %s" % _event)
                return 0

            global _console_handler
            _console_handler = handler_type(_on_console_event)
            ctypes.windll.kernel32.SetConsoleCtrlHandler(_console_handler, True)
        except Exception as e:
            logging.getLogger("qbd").warning("could not hook console events: %s", exc_token(e))


def _safe(read) -> str:
    try:
        text = str(read() or "unknown")
    except Exception:
        return "unknown"
    return text


def _norm_path(path_value) -> str:
    return os.path.normcase(os.path.abspath(str(path_value)))


def _is_under(child: str, parent: str) -> bool:
    try:
        c = _norm_path(child)
        p = _norm_path(parent)
        return os.path.commonpath([c, p]) == p
    except (ValueError, OSError):
        return False


def _install_kind() -> str:
    root = str(plugin_root_for_marker() or "")
    if not root:
        return "unknown"
    norm = root.replace("/", "\\").lower()
    if "\\claude\\rpm\\" in norm:
        return "uploaded-pkg"
    if "\\.claude\\plugins\\cache\\" in norm:
        return "plugin-list"
    if "\\.claude\\plugins\\marketplaces\\" in norm:
        return "plugin-list-folder"
    return "other"


def _log_kind(log_path) -> str:
    if not log_path:
        return "unknown"
    parent = str(Path(log_path).parent)
    log_dir = os.environ.get("QBD_LOG_DIR")
    if log_dir and _is_under(parent, log_dir):
        return "dir-override"
    data_dir = os.environ.get("QBD_DATA_DIR")
    if data_dir and _is_under(parent, str(Path(data_dir) / "logs")):
        return "plugin-data"
    return "local-appdata"


def _cwd_kind() -> str:
    cwd = os.getcwd()
    if not cwd:
        return "unknown"
    root = str(plugin_root_for_marker() or "")
    if not root:
        return "unknown"
    if _norm_path(cwd) == _norm_path(root):
        return "plugin-root"
    if _is_under(cwd, root):
        return "inside-plugin"
    return "outside-plugin"


def _exe_kind() -> str:
    exe = sys.executable
    if not exe:
        return "unknown"
    private_python_dir = os.environ.get("UV_PROJECT_ENVIRONMENT")
    if private_python_dir and _is_under(exe, private_python_dir):
        return "private-python"
    if "\\uv\\python\\" in str(exe).replace("/", "\\").lower():
        return "uv-python"
    return "other-python"


def _utc_offset_str() -> str:
    off = time.localtime().tm_gmtoff
    if off is None:
        return "unknown"
    sign = "+" if off >= 0 else "-"
    mins = abs(int(off)) // 60
    return f"{sign}{mins // 60:02d}:{mins % 60:02d}"


def plugin_root_for_marker() -> Path:
    root_dir = os.environ.get("CLAUDE_PLUGIN_ROOT")
    return Path(root_dir) if root_dir else Path(__file__).resolve().parents[2]


def write_lock_marker() -> bool:
    if os.environ.get("QBD_DIRECT_LAUNCH") != "1":
        return False
    private_python_dir = os.environ.get("UV_PROJECT_ENVIRONMENT")
    if not private_python_dir:
        return False
    try:
        data = (plugin_root_for_marker() / "uv.lock").read_bytes()
        marker = Path(private_python_dir) / ".uv.lock"
        if marker.is_file() and marker.read_bytes() == data:
            return False
        marker.write_bytes(data)
        return True
    except OSError:
        return False


def log_start_line(log, log_path) -> None:
    log.info(
        "server starting; install=%s; log=%s; python=%s releaselevel=%s; cwd=%s; exe=%s; utc_offset=%s",
        _safe(_install_kind),
        _safe(lambda: _log_kind(log_path)),
        sys.version.split()[0],
        sys.version_info.releaselevel,
        _safe(_cwd_kind),
        _safe(_exe_kind),
        _safe(_utc_offset_str),
    )


def main() -> int:
    log_path = setup_logging()
    log = logging.getLogger("qbd")
    from .server import build_server, check_bitness

    try:
        check_bitness()
    except QbError as e:
        log.error("refusing to start: %s", e.raw)
        sys.stderr.write(sentence_for("E10") + "\n")
        return 2
    write_lock_marker()
    from .qb_session import QbSession

    log_start_line(log, log_path)
    if sys.version_info.releaselevel != "final":
        log.error("running on a non-final Python (%s); every tool call will refuse", sys.version.split()[0])
    session = QbSession()
    install_exit_hooks(session)
    mcp = build_server(session)
    try:
        mcp.run_stdio()
    finally:
        session.shutdown(source="stdin closed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
