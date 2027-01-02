"""Local usage only. No network, prompts, API credentials or disk cache."""
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
import os
import re
import sqlite3

from quota_tray.stats.usage import Report
from quota_tray.providers.cli_quota import stopping


def varint(buf, pos):
    value = 0
    for shift in range(0, 70, 7):
        if pos >= len(buf):
            break
        b = buf[pos]
        pos += 1
        value |= (b & 127) << shift
        if b < 128:
            return value, pos
    raise ValueError("invalid varint")


def fields(buf, wanted):
    """Read only selected scalar / bytes fields from a local protobuf record."""
    if not isinstance(buf, bytes):
        raise ValueError("invalid metadata")
    result = {}
    pos = 0
    while pos < len(buf):
        tag, pos = varint(buf, pos)
        key, wire = divmod(tag, 8)
        if not key:
            raise ValueError("invalid tag")
        if wire == 0:
            val, pos = varint(buf, pos)
            if key in wanted:
                result[key] = val
            continue
        if wire == 2:
            size, pos = varint(buf, pos)
        elif wire in (1, 5):
            size = 8 if wire == 1 else 4
        else:
            raise ValueError("unsupported wire type")
        if size > len(buf) - pos:
            raise ValueError("truncated field")
        if key in wanted and wire == 2:
            result[key] = buf[pos:pos+size]
        pos += size
    return result


def local_day(timestamp):
    if timestamp > 10**12:
        timestamp /= 1000
    return datetime.fromtimestamp(timestamp).date()


def entry(uid, source, day, model, fresh, cached, output, reasoning=0, written=0):
    if not all(type(x) is int and 0 <= x < 10**12
               for x in (fresh, cached, output, reasoning, written)):
        raise ValueError("invalid counts")
    inputs = fresh + cached + written
    if not inputs + output or reasoning > output:
        raise ValueError("invalid total")
    return ((uid, source, day, model), (inputs+output, inputs, cached, output, reasoning))


INVALID = (KeyError, ValueError, TypeError, OverflowError, OSError)


def gemini(db, path):
    # The generation and the planner step contain the SAME usage message.
    # Match them to obtain the model and local day, never sum both copies.
    usage_models = {}
    errors = 0
    for (data,) in db.execute("SELECT data FROM gen_metadata"):
        try:
            model = fields(fields(data, {1})[1], {4, 19})
            usage_models[model[4]] = model[19].decode()
        except INVALID:
            errors += 1
    rows = {}
    for (meta,) in db.execute("SELECT metadata FROM steps WHERE step_type=15"):
        try:
            step = fields(meta, {1, 9})
            if 9 not in step:
                continue
            model = usage_models[step[9]]
            if not model.lower().startswith("gemini"):
                continue
            day = local_day(fields(step[1], {1})[1])
            u = fields(step[9], {2, 3, 4, 5, 7, 9})
            key = u.get(7) or (path.stem, step[1], step[9])
            rows[key] = entry(path.stem, "Antigravity", day, model,
                              u.get(2, 0), u.get(5, 0), u.get(3, 0), u.get(9, 0), u.get(4, 0))
        except INVALID:
            errors += 1
    return rows, errors


def deepseek(db, path):
    # Both clients normalize input to exclude cache reads and writes.
    hermes = path.name == "state.db"
    if hermes:
        source = "Hermes"
        query = """SELECT id, id, model, started_at, input_tokens, output_tokens,
                          cache_read_tokens, cache_write_tokens, reasoning_tokens
                   FROM sessions WHERE lower(model) LIKE '%deepseek%'
                   AND (input_tokens + output_tokens + cache_read_tokens) > 0
                   AND (billing_base_url IS NULL OR
                       (billing_base_url NOT LIKE '%127.0.0.1%' AND billing_base_url NOT LIKE '%localhost%'))"""
    else:
        source = "CC Switch"
        query = """SELECT request_id, session_id, model, created_at, input_tokens,
                          output_tokens, cache_read_tokens, cache_creation_tokens, 0
                   FROM proxy_request_logs WHERE lower(model) LIKE '%deepseek%'
                   AND (input_tokens + output_tokens + cache_read_tokens) > 0"""
    rows = {}
    errors = 0
    for rid, sid, model, ts, inp, out, cached, written, why in db.execute(query):
        if not re.search(r"(^|/|:)deepseek([.:-]|$)", model, re.I):
            continue
        try:
            rows[(source, rid)] = entry(sid or rid, source, local_day(ts), model,
                                        inp or 0, cached or 0, out or 0, why or 0, written or 0)
        except INVALID:
            errors += 1
    return rows, errors


class ProviderUsage:
    def __init__(self, home=None):
        self.home = home or Path.home()
        self.cache = {}

    def files(self, key):
        if key == "gemini":
            for app in ("antigravity", "antigravity-cli"):
                yield from (self.home / ".gemini" / app / "conversations").glob("*.db")
        elif key == "deepseek":
            yield self.home / ".cc-switch/cc-switch.db"
            yield self.home / "AppData/Local/hermes/state.db"
            yield self.home / ".hermes/state.db"
            if self.home == Path.home() and os.getenv("HERMES_HOME"):
                yield Path(os.environ["HERMES_HOME"]) / "state.db"

    def read(self, key):
        report = Report(date.today(), indexed=True)
        seen = {}
        for path in self.files(key):
            if stopping():
                break
            if not path.is_file():
                continue
            try:
                path = path.resolve()
                wal = Path(str(path)+"-wal")
                stamp = tuple((s.st_size,s.st_mtime_ns) for s in
                              (f.stat() for f in (path,wal) if f.exists()))
                if path not in self.cache or self.cache[path][0] != stamp:
                    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=.2)) as db:
                        db.set_progress_handler(stopping, 2000)
                        db.execute("PRAGMA query_only=ON")
                        db.execute("BEGIN")
                        rows, issues = (gemini if key == "gemini" else deepseek)(db, path)
                    self.cache[path] = stamp, rows, issues
                _, rows, issues = self.cache[path]
                seen.update(rows)
                report.issues += issues
            except (sqlite3.Error, OSError, ValueError):
                report.issues += 1
        report.entries = list(seen.values())
        report.total = sum(counts[0] for _, counts in report.entries)
        return report
