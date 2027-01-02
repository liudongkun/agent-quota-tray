"""Windows Taskbar Pill + Flyout Popover for local AI Agent quota monitoring."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from datetime import datetime
import json
import os
import sys
import time
from pathlib import Path
from typing import Optional

from PyQt5.QtCore import QEvent, QThread, pyqtSignal, QLockFile, QPoint, QRectF, Qt, QTimer
from PyQt5.QtGui import QColor, QCursor, QFont, QIcon, QLinearGradient, QPainter, QPen, QPixmap, QPainterPath
from PyQt5.QtWidgets import (
    QAction,
    QActionGroup,
    QApplication,
    QToolButton,
    QToolTip,
    QMenu,
    QSystemTrayIcon,
    QWidget,
)

from PyQt5.QtNetwork import QLocalServer, QLocalSocket
from quota_tray.providers.antigravity_reader import read_antigravity
from quota_tray.ui.taskbar import TaskbarDock
from quota_tray.providers.cli_quota import cancel_queries
from quota_tray.providers.sources import Reading, with_cache, SourceWorker, discover, PlanScan, auto_plans
from quota_tray.ui.source_dialog import SourceDialog
from quota_tray.ui.usage_page import UsagePage, Flip
from quota_tray.ui.quota_display import meter, paint_track
from quota_tray.ui.brands import paint_logo, compact
from quota_tray.stats.provider_usage import ProviderUsage
from quota_tray.providers.codex_reader import CodexQuotaSnapshot, WindowQuota, format_tokens, QuotaReader

APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
CONFIG_PATH = APP_DIR / "config.json"
STARTUP_VBS = (
    Path(os.environ.get("APPDATA", ""))
    / "Microsoft"
    / "Windows"
    / "Start Menu"
    / "Programs"
    / "Startup"
    / "AgentQuotaTray.vbs"
)

REFRESH_INTERVAL_MS = 10_000


def status_color(remaining: float) -> str:
    if remaining >= 50:
        return "#4ade80"  # crisp green matching preview
    if remaining >= 20:
        return "#facc15"  # warm amber matching preview
    return "#fb923c" if remaining > 0 else "#f87171"


def make_tray_icon(win, symbol="") -> QIcon:
    icon = QIcon()
    view = meter(win)
    text = view.label.rstrip("%") if win else "--"
    if symbol:
        text = symbol
        accent = QColor("#ffc369" if symbol == "缓" else "#81d9b5")
    elif view.state == "pending":
        text = "待"
        accent = QColor("#81d9b5")
    else:
        accent = QColor(status_color(win.remaining_percent) if win else "#a1a1aa")

    for size in (16, 24, 32, 48, 64):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)

        path = QPainterPath()
        radius = max(3.0, size * 0.22)
        path.addRoundedRect(QRectF(1, 1, size - 2, size - 2), radius, radius)
        p.fillPath(path, accent)

        px_size = int(size * (0.44 if len(text) >= 3 else 0.54))
        font = QFont("Microsoft YaHei UI" if text == "待" else "Segoe UI")
        font.setPixelSize(max(8, int(size*.66) if text in ("待", "缓") else px_size))
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor("#09090b"))
        p.drawText(pm.rect(), Qt.AlignCenter, text)
        p.end()
        icon.addPixmap(pm)

    return icon


def load_config() -> dict:
    default = {
        "pill_x": None,
        "pill_y": None,
        "pinned": False,
    }
    if not CONFIG_PATH.exists():
        return default
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        default.update(data)
    except Exception:
        pass
    return default


def save_config(cfg: dict) -> bool:
    try:
        temporary = CONFIG_PATH.with_suffix(".tmp")
        temporary.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        temporary.replace(CONFIG_PATH)
    except OSError:
        ok = False
    else:
        ok = True
    notify = getattr(QApplication.instance(), "config_status", None)
    if notify:
        notify(ok)
    return ok


def is_autostart_enabled() -> bool:
    return STARTUP_VBS.exists()


def set_autostart(enabled: bool) -> None:
    if enabled:
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        exe = str(pythonw if pythonw.exists() else sys.executable)
        script = str(APP_DIR / "app.py")
        vbs = (
            'Set WshShell = CreateObject("WScript.Shell")\n'
            f'WshShell.Run """{exe}"" ""{script}""", 0, False\n'
        )
        if getattr(sys, "frozen", False):
            vbs = vbs.splitlines(True)[0] + f'WshShell.Run """{sys.executable}""", 0, False\n'
        STARTUP_VBS.parent.mkdir(parents=True, exist_ok=True)
        STARTUP_VBS.write_text(vbs, encoding="utf-16")
    else:
        if STARTUP_VBS.exists():
            try:
                STARTUP_VBS.unlink()
            except OSError:
                pass


def system_appearance(cfg):
    import winreg
    path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
    light, transparent = True, False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            light = bool(winreg.QueryValueEx(key, "SystemUsesLightTheme")[0])
            transparent = bool(winreg.QueryValueEx(key, "EnableTransparency")[0])
    except OSError:
        pass
    theme = cfg.get("theme", "auto")
    if theme in ("light", "dark"):
        light = theme == "light"
    return light, cfg.get("transparent", transparent)


def snap_point(point, size, enabled=True):
    screen = QApplication.screenAt(point + QPoint(size.width() // 2, size.height() // 2))
    area = (screen or QApplication.primaryScreen()).availableGeometry().adjusted(6, 6, -6, -6)
    def align(value, lo, hi):
        if enabled and abs(value - lo) <= 18:
            return lo
        if enabled and abs(value - hi) <= 18:
            return hi
        return max(lo, min(hi, value))
    return QPoint(align(point.x(), area.left(), area.right() - size.width() + 1),
                  align(point.y(), area.top(), area.bottom() - size.height() + 1))


def percent(win):
    return meter(win).label


def draw_text(p, rect, label, color, size=12, bold=False, align=Qt.AlignLeft):
    font = QFont("Microsoft YaHei UI")
    font.setPixelSize(size)
    font.setBold(bold)
    p.setFont(font)
    p.setPen(QColor(color))
    p.drawText(QRectF(*rect), align | Qt.AlignVCenter, label)


class QuotaFlyoutWidget(QWidget):
    """A draggable panel with matching columns for the two reset windows."""

    def __init__(self, on_deactivate):
        super().__init__()
        self._on_deactivate = on_deactivate
        self._shared_menu = None
        self.drag_offset = None
        self.snap_enabled = True
        self.snap = CodexQuotaSnapshot(False)
        self.groups = {}
        self.ag_error = "读取中…"
        self.ag_time = ""
        self.setCursor(Qt.OpenHandCursor)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setFixedSize(358, 302)
        self.rows = []
        self.plan_count = 0
        self.offset = 0
        self.buttons = {}
        tools = [
            ("add", "\ue710", "添加和管理监控项"),
            ("refresh", "\ue72c", "识别本地订阅并刷新额度"),
            ("usage", "\ue9d2", "用量统计与趋势"),
            ("pin", "\ue718", "固定面板"),
            ("snap", "\ue8a7", "吸附到屏幕边缘"),
            ("settings", "\ue713", "外观和显示方式"),
            ("close", "\ue711", "收起面板"),
        ]
        for index, (key, glyph, hint) in enumerate(tools):
            button = QToolButton(self)
            button.setText(glyph)
            button.setToolTip(hint)
            button.setAccessibleName(hint)
            button.setCursor(Qt.PointingHandCursor)
            button.setGeometry(136 + index * 30, 10, 27, 27)
            button.setCheckable(key in ("pin", "snap"))
            self.buttons[key] = button
        self.meter_hints = []
        self.save_warning = ""
        self.scan_status = ""
        self.on_usage = False
        self.usage_page = UsagePage(self)
        self.flip = Flip(self)
        self.apply_theme(*system_appearance({}))

    def apply_theme(self, light, transparent):
        self.light, self.transparent = light, transparent
        self.ink = "#172334" if light else "#f1f5f9"
        self.muted = "#536478" if light else "#b2bfce"
        self.line = "#d8e0e9" if light else "#384354"
        self.accent = "#0069bb" if light else "#89c7ff"
        fill = "#d9ecfc" if light else "#234668"
        self.setStyleSheet(f"""
            QToolButton {{ font: 13px 'Segoe MDL2 Assets'; color: {self.muted};
                           border: 0; border-radius: 6px; background: transparent; }}
            QToolButton:hover {{ background: {self.line}; color: {self.ink}; }}
            QToolButton:checked {{ background: {fill}; color: {self.accent}; }}
            QToolButton:pressed {{ background: {self.line}; }}
        """)
        self.usage_page.theme()
        self.update()

    def set_face(self, usage):
        self.on_usage = usage
        button = self.buttons["usage"]
        button.setText("\ue72b" if usage else "\ue9d2")
        hint = "返回剩余额度" if usage else "用量统计与趋势"
        button.setToolTip(hint)
        button.setAccessibleName(hint)
        if usage:
            self.usage_page.theme()
            self.usage_page.setGeometry(17, 45, self.width()-34, self.height()-55)
            self.usage_page.refresh()
        self.usage_page.setVisible(usage)
        if not usage:
            self.fit_rows()
        self.update()

    def keyPressEvent(self, event):
        if self.on_usage and event.key() == Qt.Key_Escape:
            self.flip.turn(False)
            return
        super().keyPressEvent(event)

    def update_snapshot(self, snap):
        self.snap = snap
        if self.on_usage:
            self.usage_page.refresh()
        self.update()

    def update_ag(self, groups, error):
        self.groups, self.ag_error = groups, error
        self.ag_time = datetime.now().strftime("%H:%M") if not error else ""
        self.update()

    def draw_meter(self, p, x, y, win, color, name):
        view = meter(win, name)
        ink = view.ink(self.light,self.ink)
        draw_text(p, (x,y,104,21), view.label, ink, 13 if view.state=="pending" else 15, True)
        paint_track(p, QRectF(x,y+24,98,4),view,self.light,color,self.line)
        draw_text(p,(x,y+31,110,18),view.note,self.muted,11)
        if view.hint:
            self.meter_hints.append((QRectF(x,y,104,50).toRect(),view.hint))

    def event(self, event):
        if event.type() == QEvent.ToolTip and not self.on_usage:
            for rect, hint in self.meter_hints:
                if rect.contains(event.pos()):
                    QToolTip.showText(event.globalPos(), hint, self, rect)
                    return True
            QToolTip.hideText()
            event.ignore()
            return True
        return super().event(event)

    def paintEvent(self, event):
        self.meter_hints.clear()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bg = QColor("#f8fbff" if self.light else "#151d29")
        bg.setAlpha(238 if self.transparent else 255)
        p.setBrush(bg)
        p.setPen(QPen(QColor(self.line), 1))
        p.drawRoundedRect(QRectF(.5, .5, self.width()-1, self.height()-1), 14, 14)
        if self.on_usage:
            draw_text(p, (17, 8, 115, 30), self.scan_status.split(" · ")[0] or "用量统计", self.ink, 12 if self.scan_status else 16, True)
            return
        draw_text(p, (17, 8, 115, 30), "剩余额度", self.ink, 16, True)
        snap = self.snap
        y = 46
        for i, row in enumerate(self.rows[self.offset:self.offset + 6], self.offset):
            is_api = i >= self.plan_count
            if i == self.offset or i == self.plan_count:
                draw_text(p, (17, y, 104, 22), "API 余额" if is_api else "订阅额度", self.accent, 12, True)
                if not is_api:
                    draw_text(p, (126, y, 100, 22), "5 小时", self.muted, 12)
                    draw_text(p, (239, y, 100, 22), "每周", self.muted, 12)
                y += 30
            p.setPen(QColor(self.line))
            p.drawLine(17, y - 6, 340, y - 6)
            if row.failure:
                self.meter_hints.append((QRectF(17,y,323,50).toRect(),
                                         row.cache_label + " · " + row.failure))
            if is_api:
                shift = paint_logo(p, row, self.light, 17, y+5, 18)
                draw_text(p, (17+shift, y+1, 158-shift, 26), row.name, self.ink, 13, True)
                draw_text(p, (178, y+1, 162, 26), row.error or row.balance or "读取中…",
                          self.muted if row.error else self.ink, 12 if row.error else 16, True, Qt.AlignRight)
                if (row.note or row.failure) and not row.error:
                    draw_text(p, (17, y+26, 323, 18), row.cache_label or row.note, self.muted, 11, False, Qt.AlignRight)
                y += 52
                continue
            shift = paint_logo(p, row, self.light, 17, y+5, 17)
            draw_text(p, (17+shift, y+3, 107-shift, 22), row.name, self.ink, 13, True)
            draw_text(p, (17, y+26, 107, 19), row.cache_label or row.detail, self.muted, 11)
            if row.error:
                draw_text(p, (126, y+6, 216, 36), row.error, self.muted, 12)
            else:
                colors = ("#0b987a", "#3477e1", "#965cc7") if self.light else ("#44d7ac", "#78adff", "#c697ff")
                color = colors[i % len(colors)]
                self.draw_meter(p, 126, y, row.short, color, row.name)
                self.draw_meter(p, 239, y, row.week, color, row.name)
            y += 63
        if not self.rows:
            draw_text(p, (17, 80, 324, 40), "点击上方 ＋ 添加监控项", self.muted, 13, False, Qt.AlignCenter)
        bottom = self.height() - 39
        p.setPen(QColor(self.line))
        p.drawLine(17, bottom, 340, bottom)
        footer = f"Codex 今日 {snap.today_sessions} 个会话 · {format_tokens(snap.today_tokens)} tokens"
        if snap.report:
            footer = f"Codex 今日 {format_tokens(snap.today_tokens)}  ·  累计 {format_tokens(snap.report.total)} tokens"
        if len(self.rows) > 6:
            footer = f"滚轮查看更多    {self.offset+1}–{self.offset+6} / {len(self.rows)}"
        elif not any(r.name.startswith("Codex") for r in self.rows):
            footer = f"{len(self.rows)} 个监控项"
        draw_text(p, (17, bottom+5, 265, 26), self.save_warning or self.scan_status or footer, self.accent if self.save_warning or self.scan_status else self.muted, 11)
        draw_text(p, (283, bottom+5, 57, 26), self.ag_time, self.muted, 11, False, Qt.AlignRight)

    def fit_rows(self):
        if self.on_usage:
            return
        self.offset = min(self.offset, max(0, len(self.rows) - 6))
        count = min(len(self.rows), 6)
        plans = min(count, max(0, self.plan_count - self.offset))
        balances = count - plans
        sections = int(plans > 0) + int(balances > 0)
        self.setFixedHeight(85 + 30 * sections + 63 * plans + 52 * balances if count else 170)
        self.update()

    def wheelEvent(self, event):
        if self.on_usage:
            event.accept()
            return
        delta = -1 if event.angleDelta().y() > 0 else 1
        self.offset = max(0, min(self.offset + delta, len(self.rows) - 6))
        self.fit_rows()
        event.accept()

    moved = pyqtSignal(QPoint)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.drag_start = self.pos()
            self.drag_offset = event.globalPos() - self.pos()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event):
        if self.drag_offset is not None:
            self.move(snap_point(event.globalPos() - self.drag_offset, self.size(), self.snap_enabled))
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.drag_offset is not None:
            if self.pos() != self.drag_start:
                self.moved.emit(self.pos())
            self.drag_offset = None
            self.setCursor(Qt.OpenHandCursor)
            event.accept()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.ActivationChange and not self.isActiveWindow():
            self._on_deactivate()
        super().changeEvent(event)

    def contextMenuEvent(self, event) -> None:
        if self._shared_menu is not None:
            self._shared_menu.exec_(QCursor.pos())


class TaskbarPillWidget(QWidget):
    """Two quota rows shared by docked and floating modes."""

    dock_requested = pyqtSignal()

    def __init__(self, cfg: dict, on_click, on_moved, docked=False) -> None:
        super().__init__()
        self.cfg = cfg
        self.docked = docked
        self._on_click = on_click
        self._on_moved = on_moved
        self._shared_menu: Optional[QMenu] = None
        self._active = False
        self._hovered = False
        self._press_global: Optional[QPoint] = None
        self._drag_offset: Optional[QPoint] = None
        self._moved = False

        flags = Qt.FramelessWindowHint | Qt.Tool
        if not docked:
            self.setAttribute(Qt.WA_TranslucentBackground)
            flags |= Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("左键展开额度面板 · 右键切换显示方式")

        self.selected = []
        self.manage = None
        self.setFixedSize(205, 34)
        self.apply_theme(*system_appearance(cfg))
        if not docked:
            self.restore_position()

    def set_active(self, active: bool) -> None:
        self._active = active
        self.update()

    def apply_theme(self, light, transparent):
        self.light, self.transparent = light, transparent
        self.blend = None
        self.update()

    def match_taskbar(self):
        if not self.docked or not self.transparent or not self.isVisible():
            return
        from quota_tray.ui.taskbar import bounds, user
        rect = bounds(int(self.winId()))
        if rect.isEmpty():
            return
        user.GetDC.restype = wintypes.HDC
        dc = user.GetDC(None)
        if not dc:
            return
        try:
            colors = []
            for x in (rect.left() - 3, rect.right() + 3):
                rgb = ctypes.windll.gdi32.GetPixel(wintypes.HDC(dc), x, rect.center().y())
                if rgb < 0:
                    return
                colors.append(QColor(rgb & 255, (rgb >> 8) & 255, (rgb >> 16) & 255))
            if self.blend != colors:
                self.blend = colors
                self.update()
        finally:
            user.ReleaseDC(None, wintypes.HDC(dc))

    def reset_position(self) -> None:
        self.cfg["pill_x"] = None
        self.cfg["pill_y"] = None
        save_config(self.cfg)
        self.restore_position()

    def restore_position(self) -> None:
        screen = QApplication.primaryScreen()
        if not screen:
            return
        full = screen.geometry()
        avail = screen.availableGeometry()

        x = self.cfg.get("pill_x")
        y = self.cfg.get("pill_y")
        if isinstance(x, int) and isinstance(y, int):
            screen = QApplication.screenAt(QPoint(x, y)) or screen
            full = screen.geometry()
            nx = max(full.left(), min(x, full.right() - self.width()))
            ny = max(full.top(), min(y, full.bottom() - self.height()))
            self.move(snap_point(QPoint(nx, ny), self.size(), self.cfg.get("snap", True)))
            return

        self.move(avail.right() - self.width() - 6, avail.bottom() - self.height() - 6)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        light = self.light
        if self.docked and self.blend:
            gradient = QLinearGradient(0, 0, self.width(), 0)
            gradient.setColorAt(0, self.blend[0])
            gradient.setColorAt(1, self.blend[1])
            p.fillRect(self.rect(), gradient)
            light = sum(c.lightness() for c in self.blend) > 260
        else:
            bg = QColor("#f4f8fd" if light else "#192230")
            if self.docked:
                p.fillRect(self.rect(), bg)
            else:
                bg.setAlpha(232 if self.transparent else 255)
                p.setPen(QColor("#b7c8de" if light else "#45576e"))
                p.setBrush(bg)
                p.drawRoundedRect(QRectF(.5, .5, self.width()-1, self.height()-1), 8, 8)
        if self._hovered or self._active:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(60, 140, 230, 25))
            p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 6, 6)
        ink = "#142438" if light else "#f5f8ff"
        muted = "#41556a" if light else "#bdcce0"
        if not self.selected:
            draw_text(p, (0, 0, 205, 34), "＋ 管理额度", ink, 12, True, Qt.AlignCenter)
        for i, row in enumerate(self.selected):
            windows = (row.short, row.week)
            y = 1 + i * 16 if len(self.selected) > 1 else 9
            shift = paint_logo(p, row, light, 6, y+1, 14)
            name = ("缓·" if row.failure else "") + compact(row)
            name = p.fontMetrics().elidedText(name, Qt.ElideRight, 77-shift) if row.failure else name
            color = ("#007560" if light else "#51dfb9") if not i else ("#185bb7" if light else "#8bbcff")
            if row.balance or row.error:
                draw_text(p, (6+shift, y, 77-shift, 16), name, color, 11, True)
                draw_text(p, (86, y, 112, 16), row.balance or "待连接", ink, 11, True, Qt.AlignRight)
                continue
            draw_text(p, (6+shift, y, 77-shift, 16), name, color, 11, True)
            for x, label, win in ((83, "5h", windows[0]), (146, "周", windows[1])):
                draw_text(p, (x, y, 17, 16), label, muted, 10)
                view = meter(win)
                draw_text(p, (x+15,y,37,16),view.short,view.ink(light,ink),11,True,Qt.AlignRight)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._press_global = event.globalPos()
            self._drag_offset = event.globalPos() - self.frameGeometry().topLeft()
            self._moved = False
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if not self.docked and self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            if (event.globalPos() - self._press_global).manhattanLength() > 5:
                self._moved = True
                self.move(snap_point(event.globalPos() - self._drag_offset, self.size(), self.cfg.get("snap", True)))
                self._on_moved()
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            was_moved = self._moved
            self._drag_offset = None
            self._press_global = None
            self._moved = False
            if was_moved:
                screen = QApplication.primaryScreen()
                if (self.cfg.get("snap", True) and screen.geometry().contains(event.globalPos())
                        and event.globalPos().y() > screen.availableGeometry().bottom()):
                    self.dock_requested.emit()
                    event.accept()
                    return
                pos = self.pos()
                self.cfg["pill_x"] = pos.x()
                self.cfg["pill_y"] = pos.y()
                save_config(self.cfg)
            else:
                if not self.selected and self.manage:
                    self.manage()
                else:
                    self._on_click()
            event.accept()

    def contextMenuEvent(self, event) -> None:
        if self._shared_menu is not None:
            self._shared_menu.exec_(QCursor.pos())


class MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("rect", wintypes.RECT),
        ("work", wintypes.RECT),
        ("flags", wintypes.DWORD),
    ]


class AntigravityWorker(QThread):
    ready = pyqtSignal(dict, str, str)

    def run(self):
        self.ready.emit(*read_antigravity())


class RefreshWorker(QThread):
    ready = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.reader = QuotaReader()
        self.codex_active = True
        self.force = False
        self.providers = ProviderUsage()
        self.keys = set()

    def run(self):
        try:
            snapshot = self.reader.read(active=self.codex_active, force=self.force)
        except Exception as exc:
            snapshot = CodexQuotaSnapshot(False, error=f"读取失败 · {type(exc).__name__}")
        for key in self.keys:
            if self.isInterruptionRequested():
                return
            try:
                snapshot.providers[key] = self.providers.read(key)
            except (OSError, ValueError, RuntimeError):
                snapshot.providers[key] = None
        self.ready.emit(snapshot)


def fullscreen_on_monitor(widget):
    user = ctypes.windll.user32
    user.GetForegroundWindow.restype = wintypes.HWND
    foreground = user.GetForegroundWindow()
    if not foreground:
        return False
    hwnd = wintypes.HWND(foreground)
    name = ctypes.create_unicode_buffer(128)
    user.GetClassNameW(hwnd, name, len(name))
    if name.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
        return False
    bounds = wintypes.RECT()
    if not user.GetWindowRect(hwnd, ctypes.byref(bounds)):
        return False
    info = MonitorInfo()
    info.size = ctypes.sizeof(info)
    user.MonitorFromWindow.restype = wintypes.HANDLE
    monitor = user.MonitorFromWindow(wintypes.HWND(int(widget.winId())), 2)
    if not user.GetMonitorInfoW(wintypes.HANDLE(monitor), ctypes.byref(info)):
        return False
    rect = info.rect
    return (bounds.left <= rect.left and bounds.top <= rect.top
            and bounds.right >= rect.right and bounds.bottom >= rect.bottom)


class QuotaTrayApp:
    def __init__(self) -> None:
        self.cfg = load_config()
        self._manual = False
        self._queued = False
        self._history_sources = None
        self._next_history = 0
        self.dialog = None
        self.detected = discover()
        self.plans = {}
        self.plan_scan = PlanScan()
        self.plan_scan.ready.connect(self.finish_plans)
        self.plan_note = ""
        self.last_plan_scan = None
        self.status_timer = QTimer()
        self.status_timer.setSingleShot(True)
        self.status_timer.timeout.connect(lambda: self.show_scan_status(""))
        self.readings = {}
        self.jobs = {}
        self.checked = {}
        self._pinned = bool(self.cfg.get("pinned", False))
        self.ag_worker = AntigravityWorker()
        self.ag_worker.ready.connect(self.render_ag)
        self.last_ag = -100
        self.ag_groups = {}
        self.ag_plan = ""
        self.ag_error = "正在读取"
        self.worker = RefreshWorker()
        self.worker.ready.connect(self.render)
        self._resume_panel = False
        self._syncing = False
        self._closing = False
        self._retry_dock = 0
        self._mode_timer = QTimer()
        self._mode_timer.setSingleShot(True)
        self._mode_timer.timeout.connect(self.apply_mode)
        self.dock = TaskbarDock()
        self.mode = self.cfg.get("mode", "bar")
        if self.mode not in ("bar", "icon", "float"):
            self.mode = "bar"
        self.button = TaskbarPillWidget(self.cfg, self.toggle_flyout, None, docked=True)
        self.button.setAttribute(Qt.WA_ShowWithoutActivating)

        self.pill = TaskbarPillWidget(
            self.cfg,
            on_click=self.toggle_flyout,
            on_moved=self.position_flyout,
        )
        self.flyout = QuotaFlyoutWidget(on_deactivate=self._handle_flyout_deactivate)
        QApplication.instance().config_status = self.config_status
        self.flyout.usage_page.load_prices(self.cfg, lambda: save_config(self.cfg))
        self.pill.manage = self.button.manage = self.manage_sources

        self.flyout.moved.connect(self.save_panel_position)
        self.flyout.setWindowTitle("Codex 额度详情")
        self.button.setWindowTitle("Codex 额度条")
        # Shared right-click menu
        self.menu = QMenu()
        self.act_toggle = QAction("展开额度面板", self.menu)
        self.act_toggle.triggered.connect(self.toggle_flyout)

        self.act_pin = QAction("固定面板（点击外部不收起）", self.menu)
        self.act_pin.setCheckable(True)
        self.act_pin.setChecked(self._pinned)
        self.act_pin.triggered.connect(self._on_toggle_pin)

        self.modes = QActionGroup(self.menu)
        self.modes.setExclusive(True)
        for key, text in (("bar", "显示额度条"), ("icon", "仅显示图标"), ("float", "桌面悬浮")):
            action = self.modes.addAction(text)
            action.setCheckable(True)
            action.setData(key)
            action.setChecked(key == self.mode)
        self.modes.triggered.connect(self.change_mode)
        self.pill.dock_requested.connect(self.modes.actions()[0].trigger)
        self.act_reset_pos = QAction("重置面板和悬浮位置", self.menu)
        self.act_reset_pos.triggered.connect(self._on_reset_pos)

        self.act_refresh = QAction("识别本地订阅并刷新", self.menu)
        self.act_refresh.triggered.connect(lambda: self.refresh(force=True))

        self.act_autostart = QAction("开机自启", self.menu)
        self.act_autostart.setCheckable(True)
        self.act_autostart.setChecked(is_autostart_enabled())
        self.act_autostart.triggered.connect(self._on_toggle_autostart)

        self.act_quit = QAction("退出", self.menu)
        self.act_quit.triggered.connect(QApplication.quit)

        self.menu.addAction(self.act_toggle)
        self.menu.addActions(self.modes.actions())
        self.menu.addSeparator()
        self.menu.addAction(self.act_pin)
        self.menu.addAction(self.act_reset_pos)
        self.act_snap = self.menu.addAction("吸附屏幕边缘")
        self.act_snap.setCheckable(True)
        self.act_snap.setChecked(self.cfg.get("snap", True))
        self.flyout.snap_enabled = self.act_snap.isChecked()
        self.act_snap.triggered.connect(self.set_snapping)
        self.appearance = self.menu.addMenu("外观")
        self.themes = QActionGroup(self.appearance)
        for key, name in (("auto", "跟随 Windows"), ("light", "浅色"), ("dark", "深色")):
            action = self.themes.addAction(name)
            action.setData(key)
            action.setCheckable(True)
            action.setChecked(key == self.cfg.get("theme", "auto"))
            self.appearance.addAction(action)
        self.themes.triggered.connect(self.select_theme)
        self.appearance.addSeparator()
        self.transparency = self.appearance.addAction("融入任务栏底色 · 面板半透明")
        self.transparency.setCheckable(True)
        self.transparency.setChecked(system_appearance(self.cfg)[1])
        self.transparency.triggered.connect(self.set_transparency)
        self.current_appearance = None
        self.apply_appearance()
        buttons = self.flyout.buttons
        buttons["usage"].clicked.connect(lambda: self.flyout.flip.turn(not self.flyout.on_usage))
        self.menu.addAction("用量统计…", self.show_usage)
        buttons["add"].clicked.connect(self.manage_sources)
        self.menu.addAction("添加和管理监控项…", self.manage_sources)
        buttons["refresh"].clicked.connect(self.act_refresh.trigger)
        buttons["pin"].setChecked(self._pinned)
        buttons["pin"].clicked.connect(self.act_pin.trigger)
        buttons["snap"].setChecked(self.flyout.snap_enabled)
        buttons["snap"].clicked.connect(self.act_snap.trigger)
        buttons["close"].clicked.connect(self.hide_flyout)
        buttons["settings"].clicked.connect(self.open_settings)
        self.menu.addSeparator()
        self.menu.addAction(self.act_refresh)
        self.menu.addAction(self.act_autostart)
        self.menu.addSeparator()
        self.menu.addAction(self.act_quit)

        self.button._shared_menu = self.menu
        self.pill._shared_menu = self.menu
        self.flyout._shared_menu = self.menu

        # System tray icon as companion
        self._tray_icon = make_tray_icon(None)
        self.tray = QSystemTrayIcon(self._tray_icon, QApplication.instance())
        self.tray.setToolTip("AI 额度中心")
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.setContextMenu(self.menu)
        QApplication.instance().aboutToQuit.connect(self.cleanup)

        self.pill.setAttribute(Qt.WA_ShowWithoutActivating)
        self.flyout.setAttribute(Qt.WA_ShowWithoutActivating)

        self.scan_timer = QTimer()
        self.scan_timer.timeout.connect(self.detect_changes)
        self.scan_timer.start(60000)
        self.theme_timer = QTimer()
        self.theme_timer.timeout.connect(self.apply_appearance)
        self.theme_timer.start(2000)
        self.z_timer = QTimer()
        self.z_timer.timeout.connect(self.sync_visibility)
        self.z_timer.start(350)
        self.timer = QTimer()
        self.timer.timeout.connect(self.refresh)
        self.timer.start(REFRESH_INTERVAL_MS)
        self.refresh()
        self.sync_visibility()
        if self._pinned and self.mode == "bar":
            self.show_flyout()

    def source_category(self, uid):
        for spec in self.cfg.get("sources", []):
            if spec["id"] == uid and spec["kind"] in ("deepseek", "money"):
                return "API"
        return "订阅"

    def subscription_names(self):
        tier = self.flyout.snap.plan_type.strip()
        codex = f"ChatGPT {tier.title()}" if tier else ""
        return {"codex": codex, "gemini": self.ag_plan}

    def source_names(self):
        names = dict(self.detected)
        for uid, plan in self.subscription_names().items():
            if uid in names and plan:
                names[uid] += " · " + plan
        names.update({uid:row.name for uid,row in auto_plans(self.plans,self.cfg).items()})
        names.update({spec["id"]: spec["name"] for spec in self.cfg.get("sources", [])})
        return names

    def slot_ids(self):
        names = self.source_names()
        visible = [uid for uid in names if uid not in self.cfg.get("hidden", [])]
        if "claude" in visible:
            cl = self.readings.get("claude")
            if not cl or not (cl.short or cl.week):
                visible.remove("claude")
        default = (visible + ["", ""])[:2]
        selected = self.cfg.get("slots", default)
        if "third" in selected:
            selected = ["gemini" if uid == "third" and "gemini" not in selected else uid for uid in selected]
        return [uid if uid in visible else "" for uid in selected]

    def show_usage(self):
        if not self.flyout.isVisible():
            self.show_flyout()
        self.flyout.flip.turn(True)

    def manage_sources(self):
        if self.dialog:
            self.dialog.raise_()
            return
        self.dialog = SourceDialog(self)
        area = self.flyout.screen().availableGeometry()
        self.dialog.move(max(area.left(), min(self.flyout.x(), area.right() - self.dialog.width() - 10)),
                         max(area.top() + 36, area.center().y() - self.dialog.height() // 2))
        self.dialog.exec_()
        self.dialog.deleteLater()
        self.dialog = None

    def scan_sources(self):
        self.refresh(force=True)

    def config_status(self, ok):
        warning = "" if ok else "设置未保存 · 请检查目录写入权限"
        self.flyout.save_warning = warning
        self.flyout.update()
        if warning and self.dialog:
            self.dialog.message.setText(warning)
        if warning and self.tray.isVisible():
            self.tray.showMessage("AI 额度中心", warning)

    def apply_sources(self):
        saved = save_config(self.cfg)
        if not saved:
            return False
        self.render_rows()
        self.refresh()
        return saved

    def poll_sources(self, force=False):
        specs = {s["id"]: s for s in self.cfg.get("sources", [])}
        if "claude" in self.detected:
            specs["claude"] = None
        for uid, spec in specs.items():
            if uid in self.jobs or uid in self.cfg.get("hidden", []):
                continue
            previous = self.readings.get(uid)
            interval = 300 if spec or (previous and previous.error) else 60
            if not force and time.monotonic() - self.checked.get(uid, -1000) < interval:
                continue
            self.checked[uid] = time.monotonic()
            job = SourceWorker(uid, spec.copy() if spec else None)
            self.jobs[uid] = job
            job.ready.connect(self.finish_source)
            job.start()

    def finish_source(self, uid, result):
        job = self.jobs.pop(uid)
        job.wait()
        job.deleteLater()
        if uid in self.source_names() and (uid == "claude" or job.spec in self.cfg.get("sources", [])):
            self.readings[uid] = with_cache(result, self.readings.get(uid))
            self.render_rows()

    def render_rows(self):
        snap = self.flyout.snap
        plans_by_id = self.subscription_names()
        codex = Reading("Codex", plans_by_id["codex"] or "套餐待确认",
                        snap.primary, snap.secondary, error=snap.error)
        if snap.snapshot_time:
            codex.checked_at = snap.snapshot_time.strftime("%H:%M")
        gemini = Reading("Antigravity", plans_by_id["gemini"] or "套餐待确认",
                         self.ag_groups.get("gemini-5h"), self.ag_groups.get("gemini-weekly"),
                         error=self.ag_error, checked_at=self.flyout.ag_time)
        for uid, current in (("codex", codex), ("gemini", gemini)):
            self.readings[uid] = with_cache(current, self.readings.get(uid))
        names = self.source_names()
        self.readings.update(auto_plans(self.plans,self.cfg))
        visible = {}
        kinds = {spec["id"]:spec["kind"] for spec in self.cfg.get("sources", [])}
        for uid, title in names.items():
            if uid in self.cfg.get("hidden", []):
                continue
            row = self.readings.get(uid, Reading(title, "", error="读取中…"))
            if uid == "claude" and not (row.short or row.week):
                continue
            row.uid = uid
            row.provider = kinds.get(uid,uid)
            visible[uid] = row
        plans = [row for uid, row in visible.items() if self.source_category(uid) == "订阅"]
        balances = [row for uid, row in visible.items() if self.source_category(uid) == "API"]
        self.flyout.rows = plans + balances
        self.flyout.plan_count = len(plans)
        if self.flyout.on_usage:
            self.flyout.usage_page.refresh()
        if self.dialog and not self.dialog.job:
            for index in range(self.dialog.items.count()):
                item = self.dialog.items.item(index)
                uid = item.data(Qt.UserRole)
                if uid in visible:
                    for box in self.dialog.slots:
                        index_in_box = box.findData(uid)
                        if index_in_box >= 0:
                            box.setItemText(index_in_box, names[uid])
                    self.dialog.items.blockSignals(True)
                    origin = self.source_category(uid)
                    status = visible[uid].error or visible[uid].cache_label
                    item.setText(f"{origin}    {names[uid]}    {status}")
                    self.dialog.items.blockSignals(False)
        self.flyout.fit_rows()
        selected = [visible[uid] for uid in self.slot_ids() if uid in visible]
        for widget in (self.pill, self.button):
            widget.selected = selected
            widget.update()
        tips = []
        for row in visible.values():
            usage = row.error or row.balance or f"5h {percent(row.short)} · 周 {percent(row.week)}"
            title = f"{row.name} · {row.detail}" if row in plans and row.detail else row.name
            if row.failure:
                usage += f" · {row.cache_label} · {row.failure}"
            tips.append(f"{title}  {usage}")
        tooltip = "\n".join(tips) or "点击添加监控项"
        self.tray.setToolTip(tooltip)
        self.pill.setToolTip(tooltip)
        self.button.setToolTip(tooltip)
        first = selected[0] if selected else None
        win, symbol = None, ""
        if first and not first.error:
            win = first.short or first.week
            if first.failure:
                symbol = "缓"
            elif first.balance:
                symbol = first.balance[0] if first.balance[0] in "¥$€£" else "金"
        self.tray.setIcon(make_tray_icon(win, symbol))
        if self.flyout.isVisible():
            self.position_flyout()

    def detect_changes(self):
        detected = discover()
        if detected != self.detected:
            self.detected = detected
            self.render_rows()
            self.poll_sources()

    def open_settings(self):
        button = self.flyout.buttons["settings"]
        self.menu.popup(button.mapToGlobal(QPoint(0, button.height())))

    def select_theme(self, action):
        self.cfg["theme"] = action.data()
        if action.data() == "auto":
            self.cfg.pop("transparent", None)
        else:
            self.cfg["transparent"] = False
        save_config(self.cfg)
        self.apply_appearance()

    def set_transparency(self, enabled):
        self.cfg["transparent"] = enabled
        save_config(self.cfg)
        self.apply_appearance()

    def apply_appearance(self):
        appearance = system_appearance(self.cfg)
        if self.current_appearance != appearance:
            self.current_appearance = appearance
            self.transparency.setChecked(appearance[1])
            for widget in (self.flyout, self.pill, self.button):
                widget.apply_theme(*appearance)
        if not fullscreen_on_monitor(self.button if self.button.isVisible() else self.pill):
            self.button.match_taskbar()

    def set_snapping(self, enabled):
        self.cfg["snap"] = enabled
        self.flyout.snap_enabled = enabled
        self.flyout.buttons["snap"].setChecked(enabled)
        save_config(self.cfg)
        if enabled:
            self.pill.restore_position()
            if self.flyout.isVisible() and "panel_x" in self.cfg:
                self.save_panel_position(snap_point(self.flyout.pos(), self.flyout.size()))

    def cleanup(self):
        self._closing = True
        cancel_queries()
        self.worker.requestInterruption()
        self._mode_timer.stop()
        self.timer.stop()
        self.scan_timer.stop()
        self.theme_timer.stop()
        self.z_timer.stop()
        self.button.hide()
        self.dock.release()
        self.tray.hide()

    def change_mode(self, action):
        # Let Qt finish the menu / mouse callback before changing native windows.
        self._mode_timer.start(0)

    def apply_mode(self):
        action = self.modes.checkedAction()
        if self._closing or not action:
            return
        requested = action.data()
        self._resume_panel = False
        if self.flyout.isVisible():
            self.hide_flyout()
        if self.mode != requested:
            self.mode = requested
            self.cfg["mode"] = requested
            save_config(self.cfg)
        self._retry_dock = 0
        self.sync_visibility()

    def sync_visibility(self):
        if self._closing or self._syncing or self._mode_timer.isActive():
            return
        self._syncing = True
        try:
            self._sync_windows()
        finally:
            self._syncing = False

    def _sync_windows(self):
        docked = False
        if self.mode == "bar" and time.monotonic() >= self._retry_dock:
            # Shell_NotifyIcon can block while SetParent joins our input queue
            # to Explorer. Remove the tray icon BEFORE parenting, then remeasure.
            if not self.tray.isVisible() or self.dock.supported(self.button):
                if self.tray.isVisible():
                    self.tray.hide()
                docked = self.dock.place(self.button)
                if docked and not self.button.isVisible():
                    self.button.show()
                    docked = self.dock.place(self.button)
                    if docked:
                        self.button.match_taskbar()
                        self.button.update()
            if not docked:
                self._retry_dock = time.monotonic() + 5
        if not docked:
            self.button.hide()
            self.dock.release()
            if not self.tray.isVisible():
                self.tray.show()
        full = fullscreen_on_monitor(self.button if docked else self.pill)
        self.pill.setVisible(self.mode == "float" and not full)
        if full and self.flyout.isVisible():
            self._resume_panel = self._pinned
            self.hide_flyout()
        elif not full and self._resume_panel:
            self._resume_panel = False
            self.show_flyout()
        if self.flyout.isVisible():
            self.position_flyout()

    def save_panel_position(self, point):
        self.cfg.update(panel_x=point.x(), panel_y=point.y())
        save_config(self.cfg)
        self.position_flyout()

    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.toggle_flyout()

    def position_flyout(self) -> None:
        if self.flyout.drag_offset is not None:
            return
        if self.mode == "float":
            anchor = self.pill.geometry()
        elif self.button.isVisible():
            anchor = self.dock.anchor
        else:
            anchor = self.tray.geometry()
        x, y = self.cfg.get("panel_x"), self.cfg.get("panel_y")
        custom = isinstance(x, int) and isinstance(y, int)
        point = QPoint(x, y) if custom else anchor.center()
        screen = QApplication.screenAt(point) or QApplication.primaryScreen()
        area = screen.availableGeometry().adjusted(6, 6, -6, -6)
        width, height = self.flyout.width(), self.flyout.height()
        if not custom:
            x = (anchor.right() if anchor.isValid() else area.right()) - width + 1
            y = anchor.top() - height - 8 if anchor.isValid() else area.bottom() - height
            if y < area.top():
                y = anchor.bottom() + 8
        point = QPoint(max(area.left(), min(x, area.right() - width + 1)),
                       max(area.top(), min(y, area.bottom() - height + 1)))
        self.flyout.move(snap_point(point, self.flyout.size(), custom and self.flyout.snap_enabled))

    def toggle_flyout(self) -> None:
        if self.flyout.isVisible():
            self.hide_flyout()
        else:
            self.show_flyout()

    def show_flyout(self) -> None:
        self.refresh()
        self.position_flyout()
        self.flyout.show()
        self.flyout.raise_()
        if not self._pinned:
            self.flyout.activateWindow()
        self.button.set_active(True)
        self.pill.set_active(True)
        self.act_toggle.setText("收起额度面板")

    def hide_flyout(self) -> None:
        self.flyout.hide()
        self.flyout.flip.motion.stop()
        self.flyout.flip.setEnabled(False)
        if self.flyout.on_usage:
            self.flyout.set_face(False)
        self.button.set_active(False)
        self.pill.set_active(False)
        self.act_toggle.setText("展开额度面板")

    def _handle_flyout_deactivate(self) -> None:
        if self._pinned or self.menu.isVisible() or self.dialog:
            return
        # If user clicked the pill itself, let mouseReleaseEvent toggle cleanly
        cursor = self.pill.cursor().pos()
        if self.button.isVisible() and self.dock.anchor.contains(cursor):
            return
        if self.pill.isVisible() and self.pill.geometry().contains(cursor):
            return
        if self.tray.isVisible() and self.tray.geometry().contains(cursor):
            return
        self.hide_flyout()

    def _on_toggle_pin(self, checked: bool) -> None:
        self._pinned = checked
        self.flyout.buttons["pin"].setChecked(checked)
        if not checked and self.flyout.isVisible():
            self.flyout.activateWindow()
        self.cfg["pinned"] = checked
        save_config(self.cfg)

    def _on_reset_pos(self) -> None:
        self.cfg.pop("panel_x", None)
        self.cfg.pop("panel_y", None)
        self.pill.reset_position()
        if self.flyout.isVisible():
            self.position_flyout()

    def _on_toggle_autostart(self, checked: bool) -> None:
        set_autostart(checked)
        self.act_autostart.setChecked(is_autostart_enabled())

    def show_scan_status(self, text):
        self.flyout.scan_status = text
        self.flyout.update()

    def finish_plans(self, rows, message):
        self.plan_note = message
        if rows is not None:
            self.plans = {k: with_cache(v, self.plans.get(k)) for k,v in rows.items()}
        else:
            self.plans = {k: with_cache(Reading(v.name, v.detail, error=message), v)
                          for k,v in self.plans.items()}
        self.render_rows()
        if self.dialog:
            self.dialog.reload()

    def scan_result(self):
        if self._closing:
            return
        if (self.worker.isRunning() or self.ag_worker.isRunning() or self.plan_scan.isRunning()
                or self.jobs):
            QTimer.singleShot(150, self.scan_result)
            return
        if self._queued:
            self._queued = False
            self._start_queries(True)
            QTimer.singleShot(200, self.scan_result)
            return
        self._manual = False
        valid = sum(not row.error and not row.failure and any(w for w in (row.short,row.week))
                    for row in self.flyout.rows[:self.flyout.plan_count])
        notes = [f"已识别订阅 {valid} 项"]
        if "claude" in self.detected and "claude" not in self.cfg.get("hidden", []):
            if not any(row.uid == "claude" for row in self.flyout.rows):
                notes.append("Claude 请在＋中接入状态栏")
        if self.plan_note:
            notes.append(self.plan_note)
        if "gemini" in self.detected and self.ag_error and "gemini" not in self.cfg.get("hidden", []):
            notes.append(self.ag_error)
        if "codex" in self.detected and "codex" not in self.cfg.get("hidden", []) and self.flyout.snap.error:
            notes.append(self.flyout.snap.error)
        message = " · ".join(notes)
        self.show_scan_status(self.flyout.fontMetrics().elidedText(message,Qt.ElideRight,260))
        self.flyout.buttons["refresh"].setToolTip("识别本地订阅并刷新额度\n"+message)
        if self.dialog:
            self.dialog.message.setText(message)
        self.status_timer.start(4500)
        self.act_refresh.setEnabled(True)
        self.flyout.buttons["refresh"].setEnabled(True)

    def refresh(self, force=False) -> None:
        if self._closing or (not force and self._manual):
            return
        if force:
            if not self.act_refresh.isEnabled():
                return
            self.act_refresh.setEnabled(False)
            self.flyout.buttons["refresh"].setEnabled(False)
            self.status_timer.stop()
            self.show_scan_status("识别订阅中…")
            self.detected = discover()
            self.render_rows()
            if self.dialog:
                self.dialog.reload()
            self._manual = True
            self._queued = bool(self.worker.isRunning() or self.ag_worker.isRunning()
                                or self.plan_scan.isRunning() or self.jobs)
            QTimer.singleShot(200, self.scan_result)
            if self._queued:
                return
        self._start_queries(force)

    def _start_queries(self, force):
        if (force or self.last_plan_scan is None or time.monotonic()-self.last_plan_scan >= 300):
            if not self.plan_scan.isRunning():
                self.last_plan_scan = time.monotonic()
                self.plan_scan.start()
        self.poll_sources(force)
        active = set(self.detected).difference(self.cfg.get("hidden", []))
        if "gemini" in active and not self.ag_worker.isRunning() and (force or time.monotonic() - self.last_ag >= 60):
            self.last_ag = time.monotonic()
            self.ag_worker.start()
        if not self.worker.isRunning():
            keys = {"gemini"} if "gemini" in active else set()
            if any(spec["kind"] == "deepseek" and spec["id"] not in self.cfg.get("hidden", [])
                   for spec in self.cfg.get("sources", [])):
                keys.add("deepseek")
            codex_active = "codex" in active
            signature = (codex_active, frozenset(keys))
            now = time.monotonic()
            if (not force and signature == self._history_sources
                    and now < self._next_history):
                return
            self._history_sources = signature
            self._next_history = now + 60
            self.worker.codex_active = codex_active
            # This scheduler already throttles live reads. Avoid a second cooldown.
            self.worker.force = True
            self.worker.keys = keys
            self.worker.start()

    def render(self, snap: CodexQuotaSnapshot) -> None:
        self.flyout.update_snapshot(snap)
        self.render_rows()

    def render_ag(self, groups, error, plan):
        self.ag_plan = plan
        self.ag_groups, self.ag_error = groups, error
        self.flyout.update_ag(groups, error)
        self.flyout.buttons["refresh"].setToolTip("识别本地订阅并刷新额度" + (" · " + error if error else ""))
        self.render_rows()


def main() -> int:
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setFont(QFont("Microsoft YaHei UI", 9))

    if "--test" in sys.argv:
        snap = QuotaReader().read()
        panel = QuotaFlyoutWidget(lambda: None)
        panel.update_snapshot(snap)
        from quota_tray.ui.brands import FILES, logo
        if any(logo(key, light).pixmap(16, 16).isNull() for key in FILES for light in (True, False)):
            return 2
        panel.set_face(True)
        panel.grab()
        if snap.report and snap.report.issues:
            return 3
        print("SELF_TEST_OK")
        return 0

    lock = QLockFile(str(APP_DIR / ".quota.lock"))
    lock.setStaleLockTime(0)
    endpoint = "AgentQuotaTray-" + os.environ.get("USERNAME", "user")
    if not lock.tryLock(0):
        socket = QLocalSocket()
        socket.connectToServer(endpoint)
        socket.waitForConnected(600)
        return 0
    controller = QuotaTrayApp()
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.UserAccessOption)
    def activate():
        connection = server.nextPendingConnection()
        if connection:
            connection.deleteLater()
            controller.toggle_flyout()
    server.newConnection.connect(activate)
    server.listen(endpoint)
    result = app.exec_()
    controller.worker.wait()
    controller.ag_worker.wait()
    controller.plan_scan.wait()
    for job in controller.jobs.values():
        job.wait()
    controller.tray.hide()
    return result


if __name__ == "__main__":
    sys.exit(main())
