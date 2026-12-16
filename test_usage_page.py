"""Local Qt regression checks for inline navigation (no real account required)."""
import unittest
from datetime import date
from PyQt5.QtTest import QTest
from PyQt5.QtCore import Qt
from app import QApplication, QuotaFlyoutWidget, Reading, CodexQuotaSnapshot
from usage import Report


class InlineUsageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def flip_and_wait(self, panel, target):
        panel.flip.turn(target)
        for _ in range(150):
            QTest.qWait(20)
            if panel.flip.motion.state() == panel.flip.motion.Stopped:
                break
        self.assertEqual(panel.flip.motion.state(), panel.flip.motion.Stopped)
        self.assertEqual(panel.on_usage, target)

    def test_navigation(self):
        panel = QuotaFlyoutWidget(lambda: None)
        panel.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(panel.close)
        report = Report(date.today(), total=100)
        report.entries.append((("sid","project",report.day,"model"),(100,90,80,10,5)))
        panel.snap = CodexQuotaSnapshot(True, report=report)
        panel.show()
        page = panel.usage_page
        for count in (3,1):
            panel.rows = [Reading("Codex","Demo"),Reading("Antigravity","Demo"),
                          Reading("Demo","API",balance="10")][:count]
            panel.plan_count = min(2,count)
            panel.fit_rows()
            panel.apply_theme(count==3, True)
            before = panel.geometry()
            visible = set(self.app.topLevelWidgets())
            self.flip_and_wait(panel, True)
            self.assertTrue(panel.on_usage)
            self.assertTrue(page.isVisible())
            self.assertFalse(page.isWindow())
            for tab in page.nav:
                tab.click()
                self.app.processEvents()
                self.assertEqual(panel.geometry(),before)
                self.assertEqual(page.scroll.horizontalScrollBar().maximum(),0)
                self.assertFalse(any(w.isVisible() for w in set(self.app.topLevelWidgets())-visible))
            page.boxes[0].setValue(2)
            self.assertIn("0.00002",page.cost.text())
            self.flip_and_wait(panel, False)
            self.assertFalse(panel.on_usage)
            self.assertEqual(panel.geometry(),before)


    def test_switch_accounts_inline(self):
        panel = QuotaFlyoutWidget(lambda: None)
        self.addCleanup(panel.close)
        panel.setAttribute(Qt.WA_DontShowOnScreen)
        panel.rows = [Reading("Codex", "Plus", uid="codex"),
                      Reading("Antigravity", "Pro", uid="gemini"),
                      Reading("Work", "API", balance="¥20", provider="deepseek", uid="a"),
                      Reading("Home", "API", balance="¥10", provider="deepseek", uid="b")]
        panel.plan_count = 2
        panel.fit_rows()
        panel.show()
        panel.set_face(True)
        page = panel.usage_page
        self.assertEqual(page.sources["codex"].accessibleName(),"ChatGPT")
        self.assertEqual(panel.rows[0].name,"Codex")
        for key,title in [("gemini","Antigravity"), ("b","¥10"), ("a","¥20")]:
            page.sources[key].click()
            self.assertEqual(page.summary.text(),title)
            self.assertFalse(page.sources[key].icon().isNull())
            self.assertTrue(page.pages.isHidden())
        panel.rows.pop(2)
        page.refresh()
        self.assertEqual(page.selected,"codex")
        self.assertNotIn("a",page.sources)
