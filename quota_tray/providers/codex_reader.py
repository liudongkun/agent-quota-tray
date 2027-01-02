"""Read live limits from Codex CLI and historical usage from session logs."""

from __future__ import annotations

import io
from quota_tray.providers.cli_quota import codex_limits, stopping
import os
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
import zstandard
from quota_tray.stats.usage import Ledger, Report, build_report, read_index, folder_name
import json
import math
import time
from datetime import datetime
from pathlib import Path
from typing import Optional


@dataclass
class WindowQuota:
    label: str
    used_percent: float
    remaining_percent: float
    window_minutes: int
    resets_at: Optional[int]
    expired: bool

    def reset_countdown(self, now_ts: Optional[float] = None) -> str:
        if not self.resets_at:
            return "--"
        now = now_ts if now_ts is not None else time.time()
        diff = int(self.resets_at - now)
        if diff <= 0:
            return "待更新"
        days, rem = divmod(diff, 86400)
        hours, rem = divmod(rem, 3600)
        mins = rem // 60
        if days > 0:
            return f"{days}d {hours}h"
        if hours > 0:
            return f"{hours}h {mins:02d}m"
        return f"{mins}m" if mins else "<1m"


@dataclass
class CodexQuotaSnapshot:
    available: bool
    plan_type: str = ""
    primary: Optional[WindowQuota] = None
    secondary: Optional[WindowQuota] = None
    today_tokens: int = 0
    today_sessions: int = 0
    snapshot_time: Optional[datetime] = None
    error: str = ""
    report: Optional[Report] = None
    providers: dict = field(default_factory=dict, repr=False)


def _parse_iso_ts(ts_str: str) -> Optional[datetime]:
    if not ts_str:
        return None
    try:
        if ts_str.endswith("Z"):
            ts_str = ts_str[:-1] + "+00:00"
        return datetime.fromisoformat(ts_str).astimezone()
    except Exception:
        return None


def _make_window(label: str, raw: Optional[dict], now_ts: float) -> Optional[WindowQuota]:
    if not isinstance(raw, dict):
        return None
    try:
        used = float(raw["used_percent"])
        window_min = int(raw.get("window_minutes") or 0)
        resets_int = int(raw["resets_at"]) if raw.get("resets_at") else None
        if resets_int:
            datetime.fromtimestamp(resets_int)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None
    if not math.isfinite(used) or not 0 <= used <= 100:
        return None
    expired = resets_int is not None and now_ts >= resets_int
    return WindowQuota(
        label=label,
        used_percent=used,
        remaining_percent=round(100.0 - used, 1),
        window_minutes=window_min,
        resets_at=resets_int,
        expired=expired,
    )


@dataclass
class SessionStats:
    ledger: Ledger = field(default_factory=Ledger)
    forked: bool = False
    offset: int = 0
    modified: int = 0
    file_id: int = 0


@contextmanager
def open_log(path, offset):
    with path.open("rb") as raw:
        if path.suffix == ".zst":
            with io.BufferedReader(zstandard.ZstdDecompressor().stream_reader(raw)) as stream:
                yield stream
        else:
            raw.seek(offset)
            yield raw


class QuotaReader:
    """Cache counters only. Read appended complete JSONL lines on subsequent polls."""

    def __init__(self, sessions_dir: Optional[Path] = None):
        root = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        self.base = Path(sessions_dir) if sessions_dir else root / "sessions"
        self.cache: dict[Path, SessionStats] = {}
        self.live = sessions_dir is None
        self.next_check = 0
        self.quota = CodexQuotaSnapshot(False)

    def refresh_limits(self):
        try:
            limits = codex_limits()
            now = datetime.now().astimezone()
            snap = CodexQuotaSnapshot(False, snapshot_time=now,
                                      plan_type=str(limits.get("planType") or "").upper())
            for key in ("primary", "secondary"):
                raw = limits.get(key)
                if not isinstance(raw, dict):
                    continue
                minutes = raw.get("windowDurationMins")
                if minutes not in (300, 10080):
                    continue
                window = _make_window("每周" if minutes == 10080 else "5 小时",
                                      dict(used_percent=raw.get("usedPercent"),
                                           window_minutes=minutes, resets_at=raw.get("resetsAt")),
                                      now.timestamp())
                if minutes == 300:
                    snap.primary = window
                else:
                    snap.secondary = window
            snap.available = bool(snap.primary or snap.secondary)
            if not snap.available:
                snap.error = "Codex 未返回订阅额度"
            self.quota = snap
        except FileNotFoundError:
            self.quota = CodexQuotaSnapshot(False, error="请安装 Codex CLI")
        except (OSError, KeyError, ValueError, TypeError, AttributeError, OverflowError):
            self.quota = CodexQuotaSnapshot(False, error="请检查 codex login 或网络")
        self.next_check = time.monotonic() + 60

    def _scan(self, path, stat):
        state = self.cache.get(path)
        compressed = path.suffix == ".zst"
        if state and state.file_id == stat.st_ino:
            if stat.st_size == state.offset and stat.st_mtime_ns == state.modified:
                return state
            if compressed or stat.st_size <= state.offset:
                state = None
        else:
            state = None
        if state is None:
            state = SessionStats(file_id=stat.st_ino)
        with open_log(path, state.offset) as stream:
            for line in stream:
                if stopping():
                    raise InterruptedError()
                if not line.endswith(b"\n"):
                    break
                state.offset += len(line)
                head = line[:256]
                if b'"token_count"' not in head and b'"turn_context"' not in head and b'"session_meta"' not in head:
                    continue
                try:
                    obj = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(obj, dict):
                    continue
                if obj.get("type") in ("turn_context", "session_meta"):
                    meta = obj.get("payload")
                    if isinstance(meta, dict):
                        if meta.get("forked_from_id"):
                            state.forked = True
                        if meta.get("model"):
                            state.ledger.model = str(meta["model"])
                        if meta.get("cwd"):
                            state.ledger.project = folder_name(meta["cwd"])
                    continue
                if obj.get("type") != "event_msg":
                    continue
                event = obj.get("payload")
                if not isinstance(event, dict) or event.get("type") != "token_count":
                    continue
                stamp = _parse_iso_ts(obj.get("timestamp"))
                if not stamp:
                    continue
                info = event.get("info")
                usage = info.get("total_token_usage") if isinstance(info, dict) else None
                total = usage.get("total_tokens") if isinstance(usage, dict) else None
                if isinstance(total, int) and total >= 0:
                    state.ledger.add(usage, stamp.date(), info.get("last_token_usage") if state.forked else None)
                limits = event.get("rate_limits")
                if not isinstance(limits, dict) or limits.get("limit_id") not in (None, "codex"):
                    continue
                state.ledger.sample(_make_window("5 小时", limits.get("primary"), stamp.timestamp()), stamp.timestamp())
        if compressed:
            state.offset = stat.st_size
        state.modified = stat.st_mtime_ns
        self.cache[path] = state
        return state

    def read(self, *, active=True, force=False) -> CodexQuotaSnapshot:
        if not active:
            self.cache.clear()
            self.next_check = 0
            return CodexQuotaSnapshot(False)
        if self.live and (force or time.monotonic() >= self.next_check):
            self.refresh_limits()
        now = datetime.now().astimezone()
        root = self.base.parent
        result = replace(self.quota)
        for key in ("primary", "secondary"):
            window = getattr(result, key)
            if window and window.resets_at and window.resets_at <= now.timestamp():
                setattr(result, key, replace(window, expired=True))
        files, ledgers = {}, {}
        issues = 0
        folders = [self.base]
        if self.base.name == "sessions":
            folders.append(root / "archived_sessions")
        for folder in folders:
            for path in folder.rglob("*.jsonl*"):
                if stopping():
                    return result
                if not path.name.endswith((".jsonl", ".jsonl.zst")):
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    issues += 1
                    continue
                uid = path.name.split(".jsonl")[0][-36:]
                if uid not in files or stat.st_mtime_ns > files[uid][1].st_mtime_ns:
                    files[uid] = (path, stat)
        live = {path for path, _ in files.values()}
        self.cache = {p: s for p, s in self.cache.items() if p in live}
        for uid, (path, stat) in files.items():
            if stopping():
                return result
            try:
                state = self._scan(path, stat)
            except (OSError, zstandard.ZstdError):
                issues += 1
                continue
            ledgers[uid] = state.ledger
        result.report = build_report(now.date(), read_index(root), ledgers, result.primary, issues)
        today = result.report.select(1)
        result.today_tokens = today.total
        result.today_sessions = len(today.sessions)
        return result


def read_codex_quota(sessions_dir: Optional[Path] = None) -> CodexQuotaSnapshot:
    return QuotaReader(sessions_dir).read()


def format_tokens(n: int) -> str:
    if n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.2f}B"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)


if __name__ == "__main__":
    snap = read_codex_quota()
    print(snap)
