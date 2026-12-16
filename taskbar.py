"""Reserve the trailing end of the Windows 10 horizontal task band."""
import ctypes as ct
from ctypes import wintypes as win

from PyQt5.QtCore import QPoint, QRect
from PyQt5.QtWidgets import QApplication

user = ct.WinDLL("user32", use_last_error=True)
user.FindWindowW.restype = user.FindWindowExW.restype = win.HWND
user.SetParent.restype = win.HWND
user.GetParent.restype = win.HWND
user.WindowFromPoint.restype = win.HWND
user.FindWindowExW.argtypes = (win.HWND, win.HWND, win.LPCWSTR, win.LPCWSTR)
user.SetParent.argtypes = (win.HWND, win.HWND)
user.GetParent.argtypes = (win.HWND,)
user.GetWindowRect.argtypes = (win.HWND, ct.POINTER(win.RECT))
user.SetWindowPos.argtypes = (win.HWND, win.HWND, ct.c_int, ct.c_int, ct.c_int, ct.c_int, win.UINT)
GWL_STYLE = -16
WS_CHILD = 0x40000000

NO_ACTIVATE = 0x10
KEEP_Z = 0x04
KEEP_POSITION = 0x02


def bounds(hwnd):
    rect = win.RECT()
    if not hwnd or not user.GetWindowRect(hwnd, ct.byref(rect)):
        return QRect()
    return QRect(rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)


def resize_band(hwnd, width, height):
    return user.SetWindowPos(hwnd, None, 0, 0, width, height,
                             KEEP_POSITION | KEEP_Z | NO_ACTIVATE)


class TaskbarDock:
    def __init__(self):
        self.band = None
        self.bar = None
        self.host = None
        self.reserved_edge = None
        self.button = None
        self.anchor = QRect()

    def release(self):
        if self.button and user.GetParent(self.button) == self.host:
            user.SetParent(self.button, None)
            user.SetWindowLongW(self.button, GWL_STYLE, self.original_style)
        if self.band and user.GetParent(self.band) == self.bar:
            band = bounds(self.band)
            bar = bounds(self.bar)
            if band.right() == self.reserved_edge and bar.right() > band.right():
                resize_band(self.band, bar.right() - band.left() + 1, band.height())
        self.band = self.bar = self.host = self.button = self.reserved_edge = None
        self.anchor = QRect()

    def _layout(self, widget):
        host = user.FindWindowW("Shell_TrayWnd", None)
        if not host:
            return False
        bar = user.FindWindowExW(host, None, "ReBarWindow32", None)
        tray = user.FindWindowExW(host, None, "TrayNotifyWnd", None)
        band = user.FindWindowExW(bar, None, "MSTaskSwWClass", None) if bar else None
        if not band or not tray:
            return False
        outer, area, tasks, notify = map(bounds, (host, bar, band, tray))
        screen = QApplication.primaryScreen()
        if not screen:
            return False
        scale = screen.devicePixelRatio()
        width = round(widget.width() * scale)
        height = round(widget.height() * scale)
        gap = round(6 * scale)
        if (outer.width() <= outer.height() or tasks.height() < height
                or abs(area.right() + 1 - notify.left()) > gap
                or area.width() < width + 4 * gap + 120
                or abs(tasks.right() - area.right()) > gap and tasks.right() != self.reserved_edge):
            return False
        return host, bar, band, outer, area, tasks, screen, scale, width, height, gap

    def supported(self, widget):
        return bool(self._layout(widget))

    def place(self, widget):
        layout = self._layout(widget)
        if not layout:
            return False
        host, bar, band, outer, area, tasks, screen, scale, width, height, gap = layout
        if self.band and (band != self.band or host != self.host):
            self.release()
            return False
        left = area.right() + 1 - gap - width
        top = outer.top() + (outer.height() - height) // 2
        edge = left - gap - 1
        if tasks.right() != edge:
            if not resize_band(band, edge - tasks.left() + 1, tasks.height()):
                return False
            if bounds(band).right() != edge:
                resize_band(band, tasks.width(), tasks.height())
                return False
        self.band, self.bar, self.host, self.reserved_edge = band, bar, host, edge
        hwnd = int(widget.winId())
        if user.GetParent(hwnd) != host:
            self.original_style = user.GetWindowLongW(hwnd, GWL_STYLE)
            style = (self.original_style & 0x7fffffff) | WS_CHILD
            user.SetWindowLongW(hwnd, GWL_STYLE, style)
            user.SetParent(hwnd, host)
            if user.GetParent(hwnd) != host:
                user.SetWindowLongW(hwnd, GWL_STYLE, self.original_style)
                return False
            self.button = hwnd
        target = QRect(left, top, width, height)
        if bounds(hwnd) != target or user.WindowFromPoint(win.POINT(left + width // 2, top + height // 2)) == bar:
            user.SetWindowPos(hwnd, None, left - outer.left(), top - outer.top(),
                              width, height, NO_ACTIVATE)
        origin = screen.geometry().topLeft()
        point = QPoint(round((left - origin.x()) / scale), round((top - origin.y()) / scale))
        self.anchor = QRect(origin + point, widget.size())
        return bounds(hwnd) == target
