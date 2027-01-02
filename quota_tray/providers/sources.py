"""Discover local providers and normalize balance / quota responses."""
import json
import math
import os
import shutil
import subprocess
import time
import threading
from queue import Queue, Empty
from dataclasses import dataclass, field, replace
from quota_tray.providers.cli_quota import query, stopping
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import requests
import win32cred
import pywintypes
from PyQt5.QtCore import QThread, pyqtSignal

from quota_tray.providers.codex_reader import WindowQuota

DEEPSEEK = "https://api.deepseek.com/user/balance"
PRODUCTS = {"coding-plan": "Coding Plan", "agent-plan": "Agent Plan",
            "coding-plan-team": "Coding 团队", "agent-plan-team": "Agent 团队"}
KINDS = {"deepseek": "DeepSeek 余额", **PRODUCTS, "money": "自定义 · 账户余额",
         "remaining": "自定义 · 剩余百分比", "used": "自定义 · 已用百分比"}


@dataclass
class Reading:
    name: str
    detail: str
    short: WindowQuota = None
    week: WindowQuota = None
    balance: str = ""
    note: str = ""
    error: str = ""
    uid: str = ""
    provider: str = ""
    breakdown: tuple = ()
    checked_at: str = field(default_factory=lambda: datetime.now().strftime("%H:%M"))
    failure: str = ""

    @property
    def cache_label(self):
        return f"缓存 {self.checked_at}" if self.failure else ""


def with_cache(row, previous):
    if (row.error and previous and not previous.error
            and (previous.balance or previous.short or previous.week)
            and row.error not in ("密钥无效或无权限", "请添加 API Key", "未找到有效订阅",
                                  "请重新登录 arkcli", "未使用原生订阅")):
        return replace(previous, failure=row.error)
    return row


def discover():
    home = Path.home()
    found = {}
    root = Path(os.environ.get("CODEX_HOME") or home / ".codex")
    if ((root / "sessions").is_dir() or (root / "archived_sessions").is_dir()
            or any(root.glob("state_*.sqlite")) or shutil.which("codex")):
        found["codex"] = "Codex"
    roaming = Path(os.environ.get("APPDATA") or home / "AppData/Roaming")
    if (shutil.which("agy") or (home / "AppData/Local/agy/bin/agy.exe").is_file()
            or (home / ".gemini/antigravity").is_dir() or (roaming / "Antigravity").exists()
            or (home / ".gemini/antigravity-cli/conversations").is_dir()):
        found["gemini"] = "Antigravity"
    if (claude_folder().is_dir() or shutil.which("claude")) and native_claude():
        found["claude"] = "Claude Code"
    return found


def credential(uid, value=None):
    target = "AgentQuotaTray/" + uid
    if value is None:
        try:
            return win32cred.CredRead(target, win32cred.CRED_TYPE_GENERIC)["CredentialBlob"].decode("utf-16-le")
        except pywintypes.error as exc:
            if exc.winerror == 1168:
                return ""
            raise
    if value:
        win32cred.CredWrite(dict(Type=win32cred.CRED_TYPE_GENERIC, TargetName=target,
                                 UserName="AgentQuotaTray", CredentialBlob=value,
                                 Persist=win32cred.CRED_PERSIST_LOCAL_MACHINE), 0)
    else:
        try:
            win32cred.CredDelete(target, win32cred.CRED_TYPE_GENERIC)
        except pywintypes.error as exc:
            if exc.winerror != 1168:
                raise


def lookup(data, path):
    for segment in path.strip().split("."):
        data = data[int(segment)] if isinstance(data, list) else data[segment]
    return data


def window(value, weekly, reset=None, used=False):
    if value is None or isinstance(value, bool):
        raise ValueError()
    amount = float(value)
    if not 0 <= amount <= 100:
        raise ValueError()
    remaining = 100 - amount if used else amount
    stamp = None
    if reset:
        stamp = int(reset) if str(reset).isdigit() else int(datetime.fromisoformat(reset).timestamp())
        if stamp > 100000000000:
            stamp //= 1000
        datetime.fromtimestamp(stamp)
    return WindowQuota("每周" if weekly else "5 小时", 100 - remaining, remaining,
                       10080 if weekly else 300, stamp, bool(stamp and stamp <= time.time()))


def money(value, currency):
    amount = float(value)
    if not math.isfinite(amount):
        raise ValueError()
    symbol = {"CNY": "¥", "USD": "$"}.get(currency, currency + " ")
    return f"{symbol}{amount:,.2f}"


def parse_response(spec, data):
    kind = spec["kind"]
    result = Reading(spec["name"], "API 余额")
    if kind == "deepseek":
        balances = data["balance_infos"]
        first = balances[0]
        result.provider = "deepseek"
        result.breakdown = tuple((label, money(first[key], first["currency"]))
                                 for label, key in (("充值余额","topped_up_balance"),("赠送余额","granted_balance"))
                                 if first.get(key) is not None)
        result.balance = money(first["total_balance"], first["currency"])
        if len(balances) > 1:
            result.note = " · ".join(money(x["total_balance"], x["currency"]) for x in balances[1:])
        elif "granted_balance" in first:
            result.note = "含赠送 " + money(first["granted_balance"], first["currency"])
    elif kind == "money":
        result.balance = money(lookup(data, spec["field"]), spec["currency"])
    elif kind in PRODUCTS:
        result.detail = "火山方舟"
        items = data.get("data", data)["items"]
        item = next((item for item in items if item.get("product") == kind), None)
        if not item or not item.get("subscribed"):
            result.error = "未找到有效订阅"
            return result
        for period in item["periods"]:
            label = period["label"]
            if label in ("5h", "weekly"):
                win = window(period["percent"], label == "weekly", period.get("reset_at"), True)
                if label == "5h":
                    result.short = win
                else:
                    result.week = win
    else:
        result.detail = "自定义套餐"
        for key in ("short", "week"):
            if spec.get(key):
                reset_path = spec.get(key + "_reset")
                reset = lookup(data, reset_path) if reset_path else None
                setattr(result, key, window(lookup(data, spec[key]), key == "week", reset, kind == "used"))
    if not (result.balance or result.short or result.week):
        raise ValueError()
    return result


def ark_executable():
    # The release may be started in Downloads. Never launch a CLI from the working directory.
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        root = Path(folder.strip('"'))
        if not root.is_absolute() or root == Path.cwd():
            continue
        for name in ("arkcli.exe", "arkcli.cmd"):
            candidate = root / name
            if candidate.is_file():
                return str(candidate)
    return None


def ark_query(exe, *args):
    env = dict(os.environ, ARKCLI_NO_UPDATE_NOTIFIER="1")
    task = query([exe, *args, "--format", "json"], 12, env=env, stderr=subprocess.PIPE)
    if task.returncode:
        if args == ("auth", "status") and b"auth login" in (task.stderr+task.stdout).lower():
            return {"logged_in":False}
        raise ValueError("arkcli failed")
    response = json.loads(task.stdout)
    return response.get("data", response)


def ark_plan(spec):
    exe = ark_executable()
    if not exe:
        return Reading(spec["name"], "火山方舟", error="未安装 arkcli")
    if not ark_query(exe, "auth", "status").get("logged_in"):
        return Reading(spec["name"], "火山方舟", error="请重新登录 arkcli")
    return parse_response(spec, ark_query(exe, "usage", "plan", "--product", spec["kind"]))


def discover_plans():
    exe = ark_executable()
    if not exe:
        return {}, ""
    if not ark_query(exe, "auth", "status").get("logged_in"):
        return {}, "方舟未登录"
    data = ark_query(exe, "usage", "plan")
    found = {}
    for item in data["items"]:
        kind = item.get("product")
        if kind not in PRODUCTS or not item.get("subscribed"):
            continue
        spec = {"name": PRODUCTS[kind], "kind": kind}
        try:
            found[kind] = parse_response(spec, {"items": [item]})
        except (KeyError, AttributeError, ValueError, TypeError, OverflowError, OSError):
            found[kind] = Reading(PRODUCTS[kind], "火山方舟", error="暂无周期数据")
    return found, ""


def auto_plans(plans, config):
    manual = {s["kind"] for s in config.get("sources", [])}
    return {"ark:" + kind: row for kind, row in plans.items() if kind not in manual}


class PlanScan(QThread):
    ready = pyqtSignal(object, str)

    def run(self):
        try:
            rows, message = discover_plans()
        except Exception:
            rows, message = None, "方舟查询失败"
        self.ready.emit(rows, message)


def fetch(spec, key=None):
    failed = Reading(spec["name"], KINDS[spec["kind"]])
    try:
        if spec["kind"] in PRODUCTS:
            return ark_plan(spec)
        url = DEEPSEEK if spec["kind"] == "deepseek" else spec["url"]
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.query or parsed.fragment:
            failed.error = "需要无查询参数的 HTTPS 地址"
            return failed
        if key is None:
            key = credential(spec["id"])
        if not key and spec["kind"] == "deepseek":
            failed.error = "请添加 API Key"
            return failed
        headers = {"Authorization": "Bearer " + key} if key else {}
        with requests.get(url, headers=headers, timeout=(4, 8), allow_redirects=False) as response:
            if response.status_code != 200:
                failed.error = ("密钥无效或无权限" if response.status_code in (401, 403)
                                else f"请求失败 HTTP {response.status_code}")
                return failed
            return parse_response(spec, response.json())
    except (requests.RequestException, subprocess.TimeoutExpired, OSError):
        failed.error = "连接失败，请检查网络"
    except pywintypes.error:
        failed.error = "无法读取 Windows 凭据"
    except (ValueError, KeyError, IndexError, AttributeError, TypeError, OverflowError):
        failed.error = "请检查返回字段和数值"
    return failed


def claude_folder():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def native_claude():
    settings = claude_folder() / "settings.json"
    try:
        env = json.loads(settings.read_text("utf-8-sig")).get("env", {}) if settings.exists() else {}
        base = env.get("ANTHROPIC_BASE_URL", os.getenv("ANTHROPIC_BASE_URL", ""))
        return (not base or urlsplit(base).hostname == "api.anthropic.com") and not any(
            env.get(k) or os.getenv(k) for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
        )
    except (ValueError, OSError, AttributeError, TypeError):
        return False


def claude_code():
    folder = claude_folder()
    result = Reading("Claude Code", "原生订阅")
    if not native_claude():
        result.error = "未使用原生订阅"
        return result
    try:
        result.error = "等待状态栏额度数据"
        snapshot = folder / "quota-tray-limits.json"
        if snapshot.is_file():
            data = json.loads(snapshot.read_text("utf-8"))
            for key, attr in (("five_hour", "short"), ("seven_day", "week")):
                if data.get(key):
                    row = data[key]
                    setattr(result, attr, window(row["used_percentage"], attr == "week", row["resets_at"], True))
            if result.short or result.week:
                result.error = ""
    except (ValueError, OSError, AttributeError, TypeError, KeyError, OverflowError):
        result.error = "无法读取 Claude Code 配置"
    return result


def fetch_interruptibly(spec, key):
    # requests may block in DNS or a socket read. Keep the network thread free
    # of Qt objects so the UI and its QThreads can shut down independently.
    results = Queue(maxsize=1)

    def request():
        try:
            results.put(fetch(spec, key))
        except Exception:
            results.put(Reading(spec["name"], "读取失败", error="请检查服务配置"))

    threading.Thread(target=request, daemon=True).start()
    deadline = time.monotonic() + 20
    while not stopping():
        if time.monotonic() >= deadline:
            return Reading(spec["name"], "", error="查询超时")
        try:
            return results.get(timeout=.1)
        except Empty:
            continue
    return Reading(spec["name"], "", error="已取消")


class SourceWorker(QThread):
    ready = pyqtSignal(str, object)

    def __init__(self, uid, spec=None, key=None):
        super().__init__()
        self.uid, self.spec, self.key = uid, spec, key

    def run(self):
        try:
            if self.uid == "claude":
                result = claude_code()
            elif self.spec["kind"] in PRODUCTS:
                result = fetch(self.spec, self.key)
            else:
                result = fetch_interruptibly(self.spec, self.key)
        except Exception:
            result = Reading("Claude Code" if self.uid == "claude" else self.spec["name"],
                             "读取失败", error="请检查服务配置")
        finally:
            self.key = None
        self.ready.emit(self.uid, result)
