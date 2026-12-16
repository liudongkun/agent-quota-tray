import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

from provider_usage import ProviderUsage


def encode(n):
    return bytes([128 | n & 127]) + encode(n >> 7) if n >= 128 else bytes([n])


def part(k, value):
    if isinstance(value, bytes):
        return encode(8*k+2) + encode(len(value)) + value
    return encode(8*k) + encode(value)


class TestProviders(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.reader = ProviderUsage(self.root)
        self.ag = self.root / ".gemini/antigravity/conversations/demo.db"
        self.ag.parent.mkdir(parents=True)
        self.today = int(datetime.now().timestamp())

    def test_gemini(self):
        usage = (part(2, 400) + part(3, 100) + part(5, 9000)
                 + part(7, b"generation") + part(9, 80))
        step = part(1,part(1,self.today)) + part(9,usage)
        with closing(sqlite3.connect(self.ag)) as db:
            db.execute("CREATE TABLE steps(step_type, metadata)")
            db.execute("CREATE TABLE gen_metadata(data)")
            db.execute("INSERT INTO gen_metadata VALUES(?)",
                       (part(1,part(4,usage)+part(19,b"gemini-test")),))
            db.executemany("INSERT INTO steps VALUES(?,?)",
                           [(15,step),(15,step),(132,step),(15,b'\\xff')])
            db.commit()
        for _ in range(2):
            r = self.reader.read("gemini")
            self.assertEqual(r.select(1).parts, [9500,9400,9000,100,80])
            self.assertEqual(r.total,9500)
            self.assertEqual(r.issues,1)

    def test_deepseek(self):
        cc = self.root / ".cc-switch/cc-switch.db"
        cc.parent.mkdir()
        yesterday = int((datetime.now()-timedelta(days=1)).timestamp())
        with closing(sqlite3.connect(cc)) as db:
            db.execute("""CREATE TABLE proxy_request_logs(request_id,session_id,model,
                created_at,input_tokens,output_tokens,cache_read_tokens,cache_creation_tokens)""")
            db.executemany("INSERT INTO proxy_request_logs VALUES(?,?,?,?,?,?,?,?)",
                           [("req","s","deepseek-v4-pro",yesterday,1,2,80,3)]*2+
                           [("ignored","s","other",yesterday,1,2,80,3)])
            db.commit()
        self.assertEqual(self.reader.read("deepseek").total,86)
        hermes = self.root / ".hermes/state.db"
        hermes.parent.mkdir()
        with closing(sqlite3.connect(hermes)) as db:
            db.execute("""CREATE TABLE sessions(id,model,started_at,input_tokens,output_tokens,
                       cache_read_tokens,cache_write_tokens,reasoning_tokens,billing_base_url)""")
            db.executemany("INSERT INTO sessions VALUES(?,?,?,?,?,?,?,?,?)",
                           [("a","deepseek-chat",self.today,5,6,90,0,0,None),
                            ("b","deepseek-chat",self.today,5,6,90,0,0,"http://localhost")])
            db.commit()
        r = self.reader.read("deepseek")
        self.assertEqual(r.total,187)
        self.assertEqual(r.select(1).total,101)
        self.assertEqual(r.select(7).parts,[187,179,170,8,0])
        self.assertEqual(len(r.select(0).projects),2)

    def test_empty_or_damaged(self):
        self.assertEqual(self.reader.read("gemini").total,0)
        self.ag.write_bytes(b"missing database")
        self.assertEqual(self.reader.read("gemini").issues,1)
        self.assertEqual(self.reader.read("deepseek").total,0)
