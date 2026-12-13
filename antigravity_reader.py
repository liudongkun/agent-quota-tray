"""Read quota groups from the current user's running Antigravity desktop hub."""
import http.client
import json
from datetime import datetime
from pathlib import Path
import time

import psutil

from codex_reader import WindowQuota

DAEMON = Path.home() / ".gemini" / "antigravity" / "daemon"
RPC = "/exa.language_server_pb.LanguageServerService/"


def parse_groups(response):
    result = {}
    for group in response.get("groups", []):
        for bucket in group.get("buckets", []):
            key = bucket.get("bucketId")
            if key not in ("gemini-5h", "gemini-weekly"):
                continue
            fraction = bucket.get("remainingFraction")
            if not isinstance(fraction, (float, int)) or not 0 <= fraction <= 1:
                continue
            stamp = bucket.get("resetTime")
            reset = int(datetime.fromisoformat(stamp).timestamp()) if stamp else None
            weekly = key.endswith("weekly")
            remaining = fraction * 100
            result[key] = WindowQuota(
                "每周" if weekly else "5 小时", 100 - remaining, remaining,
                10080 if weekly else 300, reset, bool(reset and reset <= time.time()),
            )
    return result


def request_json(client, method, headers):
    client.request("POST", RPC + method, b"{}", headers)
    reply = client.getresponse()
    data = reply.read()
    return json.loads(data) if reply.status == 200 else {}


def read_plan(client, headers):
    # Quota remains usable even when the optional account metadata is unavailable.
    try:
        status = request_json(client, "GetUserStatus", headers).get("userStatus", {})
        name = status.get("userTier", {}).get("name")
        if isinstance(name, str) and name.strip():
            return name.strip()
    except (OSError, http.client.HTTPException, ValueError, AttributeError):
        pass
    return ""


def read_antigravity():
    error = "请启动 Antigravity"
    for path in DAEMON.glob("hub_*.json"):
        try:
            hub = json.loads(path.read_text(encoding="utf-8"))
            process = psutil.Process(hub["pid"])
            exe = Path(process.exe())
            if exe.name.lower() != "language_server.exe" or "antigravity" not in str(exe).lower():
                continue
            port = int(hub["httpPort"])
            listeners = getattr(process, "net_connections", None) or process.connections
            if not any(c.status == psutil.CONN_LISTEN and c.laddr == ("127.0.0.1", port)
                       for c in listeners("tcp")):
                continue
            # Use the hub's own loopback connection. Never persist authentication headers.
            error = "暂时无法读取额度"
            client = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            try:
                headers = {
                    "Content-Type": "application/json",
                    "Connect-Protocol-Version": "1",
                    "X-Codeium-Csrf-Token": hub["csrfToken"],
                }
                summary = request_json(client, "RetrieveUserQuotaSummary", headers)
                groups = parse_groups(summary.get("response", {}))
                if groups:
                    return groups, "", read_plan(client, headers)
                error = "尚无可用额度记录"
            finally:
                client.close()
        except (OSError, psutil.Error, http.client.HTTPException, KeyError, TypeError,
                ValueError, AttributeError, OverflowError):
            continue
    return {}, error, ""
