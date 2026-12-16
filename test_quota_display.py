import unittest

from codex_reader import WindowQuota
from quota_display import meter


class QuotaDisplayTests(unittest.TestCase):
    def test_rollover_without_new_snapshot(self):
        first = WindowQuota("5h", 40, 60, 300, 100, False)
        week = WindowQuota("week", 72, 28, 10080, 500, False)
        self.assertEqual(meter(first, "Codex", 99).label, "60%")
        pending = meter(first, "Codex", 100)
        self.assertEqual((pending.label, pending.short), ("待使用", "待用"))
        self.assertIn("无需反复刷新", pending.hint)
        self.assertEqual(meter(week, "Codex", 100).label, "28%")

    def test_new_full_snapshot(self):
        fresh = WindowQuota("5h", 0, 100, 300, 200, False)
        view = meter(fresh, "Codex", 101)
        self.assertEqual(view.label, "100%")
        self.assertIn("重置", view.hint)
        fresh.resets_at = None
        self.assertEqual(meter(fresh).note, "等待使用")

    def test_missing_and_expired(self):
        self.assertEqual(meter(None).state, "missing")
        old = WindowQuota("5h", 100, 0, 300, None, True)
        self.assertEqual(meter(old).note, "等待新记录")

    def test_thresholds(self):
        for value, state in [(0, "empty"), (0.4, "low"), (19, "low"), (20, "active")]:
            win = WindowQuota("5h", 100-value, value, 300, None, False)
            self.assertEqual(meter(win).state, state)
