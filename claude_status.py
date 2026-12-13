"""Claude Code statusLine adapter. Only numeric rate limits go to disk."""
import json
import os
from pathlib import Path
import sys
import tempfile


def record(raw, folder):
    payload = json.loads(raw)
    limits = payload.get("rate_limits") or {}
    values = {}
    for key in ("five_hour", "seven_day"):
        item = limits.get(key) or {}
        used, reset = item.get("used_percentage"), item.get("resets_at")
        if isinstance(used, (int, float)) and 0 <= used <= 100 and isinstance(reset, (float, int)):
            values[key] = {"used_percentage": used, "resets_at": reset}
    with tempfile.NamedTemporaryFile(mode="w", dir=folder, delete=False) as stream:
        json.dump(values, stream)
    Path(stream.name).replace(folder / "quota-tray-limits.json")
    return values


if __name__ == "__main__":
    data = sys.stdin.buffer.read()
    try:
        snapshot = record(data, Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"))
    except (ValueError, OSError, TypeError, AttributeError):
        snapshot = {}
    if "--forward" in sys.argv:
        sys.stdout.buffer.write(data)
    else:
        print(" · ".join(f"{key} {100 - item['used_percentage']:.0f}%" for key, item in snapshot.items()) or "Claude Code")
