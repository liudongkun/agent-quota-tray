"""Shared quota presentation. Never infer a new balance from an old reset."""
from dataclasses import dataclass
from datetime import datetime
import time

from PyQt5.QtCore import Qt, QRectF
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import QWidget


@dataclass(frozen=True)
class Meter:
    state: str
    label: str
    note: str
    hint: str = ""
    fraction: float = 0

    @property
    def short(self):
        return "待用" if self.state == "pending" else self.label

    def ink(self, light, normal):
        return {
            "pending": "#00775a" if light else "#70e6bd",
            "empty": "#bd2936" if light else "#ff9098",
            "low": "#b74c12" if light else "#ffad75",
            "missing": "#617389" if light else "#a3afc2",
        }.get(self.state, normal)


def meter(win, name="", now=None):
    if win is None:
        return Meter("missing", "—", "暂无数据")
    now = time.time() if now is None else now
    if win.expired or (win.resets_at and win.resets_at <= now):
        hint = ("上一周期已结束，暂未收到新的额度记录。\n"
                + ("使用 Codex 后会自动更新，无需反复刷新。" if name == "Codex"
                   else "收到新记录后会自动更新。"))
        return Meter("pending", "待使用", "等待新会话" if name == "Codex" else "等待新记录", hint)
    value = win.remaining_percent
    state = "empty" if value == 0 else "low" if value < 20 else "active"
    label = "<1%" if 0 < value < 1 else "99%" if 99 < value < 100 else f"{value:.0f}%"
    note = "等待使用" if value == 100 else "暂无重置时间"
    hint = ""
    if win.resets_at:
        at = datetime.fromtimestamp(win.resets_at)
        note = at.strftime("%H:%M 重置" if at.date() == datetime.fromtimestamp(now).date() else "%m/%d %H:%M")
        hint = at.strftime("%Y/%m/%d %H:%M 重置")
    return Meter(state, label, note, hint, value/100)


def paint_track(p, rect, view, light, color, track):
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    radius = rect.height()/2
    if view.state == "pending":
        p.setBrush(QColor("#81d9b5" if light else "#51b491"))
        n = max(1,round(rect.width()/11))
        step = (rect.width()+3)/n
        for i in range(n):
            p.drawRoundedRect(QRectF(rect.x()+step*i,rect.y(),step-3,rect.height()),radius,radius)
    elif view.state == "empty":
        p.setPen(QPen(QColor(view.ink(light,color)),1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(rect.adjusted(.5,.5,-.5,-.5),radius,radius)
    else:
        p.setBrush(QColor(track))
        p.drawRoundedRect(rect,radius,radius)
        if view.fraction:
            p.setBrush(QColor("#e47b34" if view.state=="low" else color))
            fill = QRectF(rect)
            fill.setWidth(max(rect.height(),rect.width()*view.fraction))
            p.drawRoundedRect(fill,radius,radius)
    p.restore()


class QuotaTrack(QWidget):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.view = meter(None)
        self.setFixedHeight(5)

    def set_meter(self, view):
        self.view = view
        self.setToolTip(view.hint)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        light = self.panel.light
        paint_track(painter, QRectF(self.rect()), self.view, light,
                    "#3477e1" if light else "#78adff", self.panel.line)
        painter.end()
