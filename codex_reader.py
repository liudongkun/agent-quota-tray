"""Read Codex CLI local session logs (~/.codex/sessions) for rate limits and usage."""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from datetime import datetime, date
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
    day: date
    offset: int = 0
    total: int = 0
    today_tokens: int = 0
    timestamp: Optional[datetime] = None
    limits: Optional[dict] = None
    modified: int = 0
    file_id: int = 0


class QuotaReader:
    """Cache counters only. Read appended complete JSONL lines on subsequent polls."""

    def __init__(self, sessions_dir: Optional[Path] = None):
        self.base = sessions_dir or Path.home() / ".codex" / "sessions"
        self.cache: dict[Path, SessionStats] = {}

    def _scan(self, path, stat, today):
        state = self.cache.get(path)
        if (state is None or state.day != today or stat.st_ino != state.file_id
                or stat.st_size < state.offset
                or (stat.st_size == state.offset and stat.st_mtime_ns != state.modified)):
            state = SessionStats(today, file_id=stat.st_ino)
            self.cache[path] = state
        if stat.st_size == state.offset:
            return state
        with path.open("rb") as stream:
            stream.seek(state.offset)
            for line in stream:
                if not line.endswith(b"\n"):
                    break
                state.offset += len(line)
                if b'"token_count"' not in line:
                    continue
                try:
                    obj = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(obj, dict) or obj.get("type") != "event_msg":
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
                    # Counters are cumulative per conversation, including earlier days.
                    delta = total - state.total if total >= state.total else total
                    if stamp.date() == today:
                        state.today_tokens += delta
                    state.total = total
                limits = event.get("rate_limits")
                if not isinstance(limits, dict) or limits.get("limit_id") not in (None, "codex"):
                    continue
                if state.timestamp and stamp < state.timestamp:
                    continue
                if any(_make_window(key, limits.get(key), stamp.timestamp())
                       for key in ("primary", "secondary")):
                    state.timestamp = stamp
                    state.limits = limits
        state.modified = stat.st_mtime_ns
        return state

    def read(self) -> CodexQuotaSnapshot:
        if not self.base.is_dir():
            return CodexQuotaSnapshot(False, error="未找到 Codex 会话目录")
        now = datetime.now().astimezone()
        files = []
        for path in self.base.rglob("*.jsonl"):
            try:
                files.append((path, path.stat()))
            except OSError:
                continue
        files.sort(key=lambda pair: pair[1].st_mtime, reverse=True)
        result = CodexQuotaSnapshot(False)
        for path, stat in files:
            if result.snapshot_time and stat.st_mtime < min(
                result.snapshot_time.timestamp(), now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
            ):
                break
            try:
                state = self._scan(path, stat, now.date())
            except OSError:
                continue
            if state.today_tokens:
                result.today_sessions += 1
                result.today_tokens += state.today_tokens
            if not state.timestamp or (result.snapshot_time and state.timestamp <= result.snapshot_time):
                continue
            limits = state.limits
            result.snapshot_time = state.timestamp
            result.plan_type = str(limits.get("plan_type") or "").upper()
            result.primary = _make_window("5 小时", limits.get("primary"), now.timestamp())
            result.secondary = _make_window("每周", limits.get("secondary"), now.timestamp())
            result.available = True
        if not result.available:
            result.error = "等待 Codex 写入额度记录"
        return result


def read_codex_quota(sessions_dir: Optional[Path] = None) -> CodexQuotaSnapshot:
    return QuotaReader(sessions_dir).read()


def format_tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)


if __name__ == "__main__":
    snap = read_codex_quota()
    print(snap)
