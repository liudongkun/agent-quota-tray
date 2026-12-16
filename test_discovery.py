"""Subscription discovery with no real client accounts or API calls."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app import QuotaTrayApp
from sources import discover, auto_plans, discover_plans


class DiscoveryTests(unittest.TestCase):
    def test_custom_client_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            with patch("sources.Path.home", return_value=home), patch("sources.shutil.which", return_value=None), \
                    patch.dict(os.environ, {"CODEX_HOME":str(home/"custom"), "APPDATA":str(home/"apps"),
                                            "CLAUDE_CONFIG_DIR":str(home/"cc")}, clear=True):
                self.assertEqual(discover(), {})
                (home/"custom/archived_sessions").mkdir(parents=True)
                (home/"apps/Antigravity").mkdir(parents=True)
                (home/"cc").mkdir()
                self.assertEqual(set(discover()), {"codex","gemini","claude"})
                (home/"cc/settings.json").write_text('{"env":{"ANTHROPIC_BASE_URL":"https://example.org"}}')
                self.assertNotIn("claude", discover())

    @patch("sources.ark_executable", return_value="arkcli.exe")
    @patch("sources.ark_query")
    def test_active_plans_and_manual_override(self, query, exe):
        query.side_effect = [{"logged_in":True}, {"items":[
            {"product":"coding-plan","subscribed":True,"periods":[{"label":"5h","percent":35}]},
            {"product":"agent-plan","subscribed":False},
            {"product":"agent-plan-team","subscribed":True,"periods":[{"label":"weekly","percent":12}]}
        ]}]
        plans, note = discover_plans()
        self.assertEqual(note, "")
        self.assertEqual(plans["coding-plan"].short.remaining_percent,65)
        self.assertEqual(plans["agent-plan-team"].week.remaining_percent,88)
        cfg = {"sources":[{"kind":"coding-plan","id":"manual"}]}
        self.assertEqual(list(auto_plans(plans,cfg)),["ark:agent-plan-team"])
        query.side_effect = [{"logged_in":False}]
        self.assertEqual(discover_plans(),({}, "方舟未登录"))

    @patch("app.QTimer.singleShot")
    @patch("app.discover",return_value={"codex":"Codex","gemini":"Antigravity"})
    def test_refresh_rescans_without_overwriting_preferences(self, scan, timer):
        tray=Mock()
        tray.flyout.buttons = {"refresh":Mock()}
        tray.cfg={"hidden":["gemini"],"slots":["codex",""]}
        tray.detected={}
        tray.dialog=None
        tray.plan_scan.isRunning.return_value=False
        tray.worker.isRunning.return_value=False
        tray.ag_worker.isRunning.return_value=False
        QuotaTrayApp.refresh(tray,force=True)
        scan.assert_called_once()
        self.assertIn("gemini",tray.detected)
        self.assertEqual(tray.cfg,{"hidden":["gemini"],"slots":["codex",""]})
        tray.ag_worker.start.assert_not_called()
        tray.plan_scan.start.assert_called_once()
        tray.worker.start.assert_called_once()
