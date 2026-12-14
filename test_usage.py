import json
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3
import tempfile
import unittest

import zstandard
from codex_reader import QuotaReader, WindowQuota
from usage import forecast


class UsageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.logs = self.root / "sessions"
        self.logs.mkdir()
        self.reader = QuotaReader(self.logs)
        self.path = self.logs / "one.jsonl"
        self.now = datetime.now().astimezone()

    def line(self, total, days=0, last=None):
        def usage(x):
            return dict(total_tokens=x, input_tokens=x-2, output_tokens=2,
                        cached_input_tokens=x//2, reasoning_output_tokens=1)
        info = {"total_token_usage":usage(total)}
        if last:
            info["last_token_usage"] = usage(last)
        event = dict(type="event_msg",timestamp=(self.now-timedelta(days=days)).isoformat(),
                     payload=dict(type="token_count",info=info))
        return (json.dumps(event)+"\n").encode()

    def index(self, values):
        db = sqlite3.connect(self.root/"state_5.sqlite")
        db.execute("CREATE TABLE threads(id TEXT,tokens_used INTEGER,cwd TEXT)")
        db.executemany("INSERT INTO threads VALUES (?,?,?)", values)
        db.commit()
        db.close()

    def test_dedup_and_dates(self):
        self.index([("one",150,"folder"),("legacy",60,"old")])
        self.path.write_bytes(self.line(100,8)+self.line(130,1)+self.line(150)*2)
        r = self.reader.read().report
        self.assertEqual([r.select(x).total for x in (1,7,30,0)], [20,50,150,210])
        self.assertEqual(r.select(0).unknown,60)
        self.assertEqual(r.select(0).projects["folder"],150)
        self.assertEqual(r.select(0).parts[1]+r.select(0).parts[3],150)

    def test_compressed_duplicate(self):
        archive = self.root/"archived_sessions"
        archive.mkdir()
        self.path.write_bytes(self.line(100))
        (archive/"one.jsonl.zst").write_bytes(zstandard.ZstdCompressor().compress(self.line(100)))
        self.assertEqual(self.reader.read().report.total,100)
        self.path.unlink()
        self.assertEqual(self.reader.read().today_tokens,100)

    def test_fork(self):
        self.index([("one",120,"a")])
        self.path.write_bytes(b'{"type":"session_meta","payload":{"forked_from_id":"other"}}\n'
                              +self.line(100,last=10)+self.line(120))
        self.assertEqual(self.reader.read().report.total,30)

    def test_append_and_partial(self):
        self.path.write_bytes(self.line(30)+self.line(50)[:-1])
        self.assertEqual(self.reader.read().today_tokens,30)
        with self.path.open("ab") as f:
            f.write(b'\ninvalid\n'+self.line(10))
        self.assertEqual(self.reader.read().today_tokens,60)
        self.assertEqual(self.reader.read().today_tokens,60)

    def test_parts(self):
        self.path.write_bytes(b'{"type":"turn_context","payload":{"model":"demo"}}\n'+self.line(100))
        stats = self.reader.read().report.select(1)
        self.assertEqual(stats.billable["demo"],[48,50,2])
        self.assertEqual(stats.parts,[100,98,50,2,1])

    def test_index_only(self):
        self.index([("legacy",123,"home")])
        r = self.reader.read()
        self.assertEqual((r.report.total,r.today_tokens),(123,0))

    def test_prediction(self):
        w = WindowQuota("5h",90,10,300,10000,False)
        pts = {(10000,i):(5000+i*600,70+i*10) for i in range(3)}
        self.assertIn("耗尽",forecast(pts,w,6200))
        self.assertIn("等待",forecast(pts,w,8000))
        w.resets_at = 11000
        self.assertIn("等待",forecast(pts,w,6200))


if __name__ == "__main__":
    unittest.main()
