"""Local, read-only Codex usage. Never persist messages, prompts or account data."""
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
import sqlite3
import time


KEYS = ("total_tokens", "input_tokens", "cached_input_tokens",
        "output_tokens", "reasoning_output_tokens")


def folder_name(path):
    return Path(str(path or "")).name or "未知项目"


@dataclass
class Ledger:
    inherited: int = 0
    previous: tuple = (0,) * 5
    model: str = "未知模型"
    project: str = "未知项目"
    days: dict = field(default_factory=dict)
    samples: dict = field(default_factory=dict)

    def add(self, usage, day, fork_last=None):
        values = tuple(v if type(v) is int and v >= 0 else 0
                       for v in (usage.get(k) for k in KEYS))
        delta = tuple(max(0, v - p) for v, p in zip(values, self.previous))
        if values[0] < self.previous[0]:
            delta = values
        if not self.previous[0] and isinstance(fork_last, dict):
            last = fork_last.get("total_tokens")
            if type(last) is int and 0 < last < values[0]:
                self.inherited = values[0] - last
                delta = tuple(min(v, max(0, fork_last[k])) if type(fork_last.get(k)) is int else 0
                              for v, k in zip(values, KEYS))
        self.previous = values
        if delta[0]:
            key = (day, self.model)
            self.days[key] = tuple(a + b for a, b in zip(self.days.get(key, (0,) * 5), delta))

    def sample(self, window, stamp):
        if window and window.resets_at and window.window_minutes == 300 and not window.expired:
            # One point per minute. Old reset cycles cannot affect the forecast.
            if stamp >= time.time() - 5 * 3600:
                self.samples[(window.resets_at, int(stamp // 60))] = (stamp, window.used_percent)


def read_index(root):
    versions = sorted((int(p.stem[6:]), p) for p in root.glob("state_*.sqlite")
                      if p.stem[6:].isdigit())
    for _, path in reversed(versions):
        try:
            db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.25)
            try:
                return {i: (max(0, int(v or 0)), folder_name(cwd))
                        for i, v, cwd in db.execute("SELECT id,tokens_used,cwd FROM threads")}
            finally:
                db.close()
        except (sqlite3.Error, OSError, ValueError, TypeError):
            continue
    return None


def forecast(samples, window, now):
    if not window or window.expired or not window.resets_at or window.window_minutes != 300:
        return "等待有效的 5 小时额度记录"
    reset = window.resets_at
    pts = sorted(v for (r, _), v in samples.items() if r == reset and now-7200 <= v[0] <= now)
    if len(pts) < 3 or now - pts[-1][0] > 1200 or reset <= now:
        return "等待近期同一周期的额度记录"
    elapsed = pts[-1][0] - pts[0][0]
    if elapsed < 900 or any(b[1] < a[1] for a, b in zip(pts, pts[1:])):
        return "需至少 15 分钟的连续有效记录"
    speed = (pts[-1][1] - pts[0][1]) * 3600 / elapsed
    if not window.remaining_percent:
        return "本周期额度已用完"
    if speed <= 0:
        return "近期额度未下降，暂不推算"
    minutes = window.remaining_percent / speed * 60
    result = ("预计可用至重置" if minutes * 60 >= reset - now
              else f"预计约 {int(minutes)//60} 小时 {int(minutes)%60} 分钟后耗尽")
    return f"近 {round(elapsed/60)} 分钟每小时消耗 {speed:.1f} 个百分点  ·  {result}"


@dataclass
class Report:
    day: date
    daily: Counter = field(default_factory=Counter)
    models: Counter = field(default_factory=Counter)
    billable: dict = field(default_factory=dict)
    projects: Counter = field(default_factory=Counter)
    sessions: Counter = field(default_factory=Counter)
    parts: list = field(default_factory=lambda: [0]*5)
    total: int = 0
    unknown: int = 0
    indexed: bool = False
    issues: int = 0
    prediction: str = ""

    def select(self, span):
        start = self.day - timedelta(days=span-1) if span else date.min
        result = Report(self.day, indexed=self.indexed, issues=self.issues, prediction=self.prediction)
        for (uid, project, day, model), counts in self.entries:
            if day is None:
                if span:
                    continue
                result.unknown += counts[0]
            elif start <= day <= self.day:
                result.daily[day] += counts[0]
                result.models[model] += counts[0]
                bucket = result.billable.setdefault(model, [0, 0, 0])
                bucket[0] += max(0, counts[1] - counts[2])
                bucket[1] += counts[2]
                bucket[2] += counts[3]
                result.parts = [a+b for a,b in zip(result.parts, counts)]
            else:
                continue
            result.sessions[uid] += counts[0]
            result.projects[project] += counts[0]
            result.total += counts[0]
        return result

    entries: list = field(default_factory=list)


def build_report(today, index, ledgers, primary, issues=0):
    report = Report(today, indexed=index is not None, issues=issues)
    samples = {}
    index = index or {}
    for uid in sorted(index.keys() | ledgers.keys()):
        ledger = ledgers.get(uid)
        db_total, project = index.get(uid, (0, ledger.project if ledger else "未知项目"))
        detailed = 0
        if ledger:
            db_total = max(0, db_total - ledger.inherited)
            for key, value in ledger.samples.items():
                samples[key] = max(value, samples.get(key, (0, 0)))
            for (day, model), counts in ledger.days.items():
                if day <= today:
                    report.entries.append(((uid, project, day, model), counts))
                    detailed += counts[0]
        if db_total > detailed:
            report.entries.append(((uid, project, None, None), (db_total-detailed, 0, 0, 0, 0)))
        report.total += max(db_total, detailed)
    report.prediction = forecast(samples, primary, time.time())
    return report
