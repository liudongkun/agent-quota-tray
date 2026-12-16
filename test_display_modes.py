"""Regression checks for display changes without touching Explorer."""
import unittest
from unittest.mock import Mock, patch
from app import QuotaTrayApp


class DisplayModes(unittest.TestCase):
    def setUp(self):
        self.c = Mock()
        self.c.mode = "bar"
        self.c._retry_dock = 0
        self.c._resume_panel = False
        self.c.flyout.isVisible.return_value = False
        self.c.button.isVisible.return_value = False
        self.c.tray.isVisible.return_value = True
        self.c.tray.hide.side_effect = lambda: setattr(self.c.tray.isVisible, "return_value", False)
        self.c.dock.supported.return_value = True
        self.c._closing = self.c._syncing = False
        self.c._mode_timer.isActive.return_value = False
        self.c._sync_windows.side_effect = lambda: QuotaTrayApp._sync_windows(self.c)
        full = patch("app.fullscreen_on_monitor",return_value=False)
        full.start()
        self.addCleanup(full.stop)

    def test_detach_tray_before_windows_parenting(self):
        c = self.c

        def place(widget):
            self.assertFalse(c.tray.isVisible())
            QuotaTrayApp.sync_visibility(c)  # native messages may re-enter the timer
            return True

        c.dock.place.side_effect = place
        QuotaTrayApp.sync_visibility(c)
        c.tray.hide.assert_called_once()
        c.button.show.assert_called_once()
        c._sync_windows.assert_called_once()
        c.tray.show.assert_not_called()

    def test_second_placement_failure_restores_tray(self):
        c = self.c
        c.dock.place.side_effect = [True, False]
        c.tray.show.side_effect = lambda: setattr(c.tray.isVisible, "return_value", True)
        QuotaTrayApp.sync_visibility(c)
        c.dock.release.assert_called_once()
        c.tray.show.assert_called_once()
        QuotaTrayApp.sync_visibility(c)
        c.tray.hide.assert_called_once()
        self.assertEqual(c.dock.place.call_count, 2)

    def test_unsupported_bar_keeps_icon(self):
        c = self.c
        c.dock.supported.return_value = False
        QuotaTrayApp.sync_visibility(c)
        c.dock.place.assert_not_called()
        c.tray.hide.assert_not_called()

    @patch("app.save_config")
    def test_pinned_panel_collapses_on_switch(self, save):
        c = self.c
        c.cfg = {"pinned": True}
        c.flyout.isVisible.return_value = True
        c._resume_panel = True
        c.modes.checkedAction.return_value.data.return_value = "icon"
        QuotaTrayApp.apply_mode(c)
        c.hide_flyout.assert_called_once()
        self.assertEqual(c.cfg, {"pinned":True,"mode":"icon"})
        self.assertFalse(c._resume_panel)
        save.assert_called_once()
