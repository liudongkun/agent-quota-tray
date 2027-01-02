"""Run independent quota commands without opening desktop or console windows."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading

FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TIMEOUT = 25


_lock = threading.Lock()
_stopping = threading.Event()
_commands = set()


def stopping():
    return _stopping.is_set()


def cancel_queries():
    """Stop only the quota commands owned by this application."""
    _stopping.set()
    with _lock:
        for proc in tuple(_commands):
            try:
                proc.kill()
            except OSError:
                pass


@contextmanager
def command(args, **kwargs):
    with _lock:
        if _stopping.is_set():
            raise InterruptedError()
        proc = subprocess.Popen(args, creationflags=FLAGS, **kwargs)
        _commands.add(proc)
    try:
        with proc:
            try:
                yield proc
            finally:
                if proc.poll() is None:
                    proc.kill()
    finally:
        with _lock:
            _commands.discard(proc)


def query(args, timeout, **kwargs):
    with command(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, **kwargs) as proc:
        out, err = proc.communicate(timeout=timeout)
        return subprocess.CompletedProcess(args, proc.returncode, out, err)


def executable(name):
    if os.name == "nt":
        if name == "agy":
            path = Path.home() / "AppData/Local/agy/bin/agy.exe"
            if path.is_file():
                return str(path)
        else:
            # Prefer the native npm binary over a desktop-injected PATH or cmd shim.
            npm = Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming")) / "npm"
            shim = shutil.which("codex.cmd")
            for root in dict.fromkeys([Path(shim).parent if shim else npm, npm]):
                vendor = root / "node_modules/@openai/codex"
                for pattern in ("node_modules/@openai/codex-win32-*/vendor/*/bin/codex.exe",
                                "node_modules/@openai/codex-win32-*/vendor/*/codex/codex.exe",
                                "vendor/*/codex/codex.exe"):
                    for path in vendor.glob(pattern):
                        if path.is_file():
                            return str(path)
        path = shutil.which(name + ".exe")
    else:
        path = shutil.which(name)
    if not path:
        raise FileNotFoundError(name)
    return path


def agy_usage():
    result = query([executable("agy"), "--no-server", "usage", "--json"],
                   TIMEOUT, stderr=subprocess.DEVNULL)
    result.check_returncode()
    body = json.loads(result.stdout)
    if body.get("status") != "SUCCESS":
        raise ValueError("usage")
    return body["command"]["data"]


def codex_limits():
    # Keep stdin open until the server replies. Do not start a session or a turn.
    with command([executable("codex"), "app-server"], stdin=subprocess.PIPE,
                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        deadline = threading.Timer(TIMEOUT, proc.kill)
        deadline.start()
        try:
            def send(**message):
                proc.stdin.write((json.dumps(message) + "\n").encode())
                proc.stdin.flush()

            def reply(request_id):
                for line in proc.stdout:
                    msg = json.loads(line)
                    if msg.get("id") == request_id and "method" not in msg:
                        if "error" in msg:
                            raise ValueError("account")
                        return msg["result"]
                raise OSError("server closed")

            send(id=1, method="initialize", params={"clientInfo": {
                "name": "agent_quota_tray", "version": "1.0"}})
            reply(1)
            send(method="initialized")
            send(id=2, method="account/rateLimits/read", params={})
            return reply(2)["rateLimits"]
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
            finally:
                deadline.cancel()
