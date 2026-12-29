"""Read Gemini quota from the standalone Antigravity CLI."""
from datetime import datetime
import subprocess
import time

from quota_tray.providers.cli_quota import agy_usage
from quota_tray.providers.codex_reader import WindowQuota


def parse_groups(response):
    result = {}
    for group in response.get("groups", []):
        for bucket in group.get("buckets", []):
            key = bucket.get("id")
            if key not in ("gemini-5h", "gemini-weekly"):
                continue
            fraction = bucket.get("remaining_fraction")
            if not isinstance(fraction, (float, int)) or not 0 <= fraction <= 1:
                continue
            stamp = bucket.get("reset_time")
            reset = int(datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()) if stamp else None
            weekly = key.endswith("weekly")
            remaining = fraction * 100
            result[key] = WindowQuota(
                "每周" if weekly else "5 小时", 100 - remaining, remaining,
                10080 if weekly else 300, reset, bool(reset and reset <= time.time()),
            )
    return result


def read_antigravity():
    try:
        groups = parse_groups(agy_usage())
        if groups:
            return groups, "", "Gemini 模型组"
        error = "AGY 未返回 Gemini 额度"
    except FileNotFoundError:
        error = "请安装 AGY CLI"
    except subprocess.TimeoutExpired:
        error = "AGY 查询超时"
    except (OSError, subprocess.SubprocessError, KeyError, TypeError,
            ValueError, AttributeError, OverflowError):
        error = "请检查 agy login 或网络"
    return {}, error, ""
