"""Capture du bureau (tous les écrans) et liste des fenêtres visibles, de la plus haute à la plus basse."""
import ctypes
from ctypes import wintypes

from PySide6.QtCore import QRect, QRectF
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPixmap

_user32 = ctypes.windll.user32
_dwm = ctypes.windll.dwmapi
_ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

DWMWA_EXTENDED_FRAME_BOUNDS, DWMWA_CLOAKED = 9, 14
GWL_EXSTYLE, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = -20, 0x80, 0x40000
SKIP_CLASSES = {"Progman", "WorkerW", "Windows.UI.Core.CoreWindow"}


def grab_desktop():
    """Renvoie (pixmap du bureau entier, rectangle logique du bureau virtuel, échelle). Tous les écrans côte à côte."""
    screens = QGuiApplication.screens()
    virt = QRect()
    for s in screens:
        virt = virt.united(s.geometry())
    scale = max(s.devicePixelRatio() for s in screens)
    canvas = QPixmap(round(virt.width() * scale), round(virt.height() * scale))
    canvas.fill(QColor("#000000"))
    p = QPainter(canvas)
    for s in screens:
        shot = s.grabWindow(0)
        g = s.geometry()
        p.drawPixmap(QRectF((g.x() - virt.x()) * scale, (g.y() - virt.y()) * scale, g.width() * scale, g.height() * scale),
                     shot, QRectF(shot.rect()))
    p.end()
    canvas.setDevicePixelRatio(scale)
    return canvas, virt, scale


def window_rects(scale=1.0):
    """Rectangles (en pixels logiques du bureau virtuel) des fenêtres visibles, la plus haute en premier."""
    out = []

    def visit(hwnd, _):
        if not _user32.IsWindowVisible(hwnd) or _user32.IsIconic(hwnd):
            return True
        cloaked = wintypes.DWORD(0)
        _dwm.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), 4)
        if cloaked.value:
            return True
        ex = _user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if ex & WS_EX_TOOLWINDOW and not ex & WS_EX_APPWINDOW:
            return True
        cls = ctypes.create_unicode_buffer(256)
        _user32.GetClassNameW(hwnd, cls, 256)
        if cls.value in SKIP_CLASSES:
            return True
        r = wintypes.RECT()
        if _dwm.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)) != 0:
            _user32.GetWindowRect(hwnd, ctypes.byref(r))
        w, h = r.right - r.left, r.bottom - r.top
        if w >= 40 and h >= 40:
            out.append(QRect(round(r.left / scale), round(r.top / scale), round(w / scale), round(h / scale)))
        return True

    _user32.EnumWindows(_ENUMPROC(visit), 0)
    return out


_kernel32 = ctypes.windll.kernel32
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
_user32.SetForegroundWindow.argtypes = [wintypes.HWND]
_user32.BringWindowToTop.argtypes = [wintypes.HWND]
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]


def force_foreground(hwnd):
    """Donne le focus clavier à la fenêtre même si une autre application (un jeu, par exemple) est au premier plan.
    Sans cela Windows peut refuser, et Échap / Ctrl+C partiraient vers l'autre application. Renvoie True si obtenu."""
    hwnd = wintypes.HWND(hwnd)
    front = _user32.GetForegroundWindow()
    if front == hwnd.value:
        return True
    me = _kernel32.GetCurrentThreadId()
    theirs = _user32.GetWindowThreadProcessId(front, None) if front else 0
    attached = bool(theirs and theirs != me and _user32.AttachThreadInput(me, theirs, True))
    try:
        _user32.ShowWindow(hwnd, 5)
        _user32.BringWindowToTop(hwnd)
        _user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            _user32.AttachThreadInput(me, theirs, False)
    return _user32.GetForegroundWindow() == hwnd.value


def screen_list():
    """[(libellé, rectangle logique, échelle)] pour chaque écran, dans l'ordre de Windows."""
    primary = QGuiApplication.primaryScreen()
    out = []
    for i, s in enumerate(QGuiApplication.screens()):
        g = s.geometry()
        out.append((f"Écran {i + 1}{' (principal)' if s == primary else ''}  ·  {g.width()} × {g.height()}", g, s.devicePixelRatio()))
    return out


_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                  ctypes.POINTER(wintypes.DWORD)]


def _exe_of(hwnd):
    pid = wintypes.DWORD(0)
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = _kernel32.OpenProcess(0x1000, False, pid.value)          # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if _kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value.replace("/", "\\").split("\\")[-1]
        return ""
    finally:
        _kernel32.CloseHandle(h)


def app_windows():
    """Fenêtres d'applications visibles (pour « Une fenêtre ») : [(hwnd, titre, exe)], la plus haute en premier.
    Bobine lui-même est exclu."""
    import os
    out, me = [], os.getpid()

    def visit(hwnd, _):
        if not _user32.IsWindowVisible(hwnd):
            return True
        cloaked = wintypes.DWORD(0)
        _dwm.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), 4)
        if cloaked.value:
            return True
        ex = _user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if ex & WS_EX_TOOLWINDOW and not ex & WS_EX_APPWINDOW:
            return True
        n = _user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        title = ctypes.create_unicode_buffer(n + 1)
        _user32.GetWindowTextW(hwnd, title, n + 1)
        cls = ctypes.create_unicode_buffer(256)
        _user32.GetClassNameW(hwnd, cls, 256)
        if cls.value in SKIP_CLASSES:
            return True
        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == me:
            return True
        out.append((int(hwnd), title.value, _exe_of(hwnd)))
        return True

    _user32.EnumWindows(_ENUMPROC(visit), 0)
    return out


def find_window(exe, title=""):
    """La fenêtre choisie, retrouvée par son programme (stable d'une fois à l'autre), sinon par son titre."""
    wins = app_windows()
    for hwnd, t, e in wins:
        if exe and e.lower() == exe.lower():
            return hwnd, t
    for hwnd, t, e in wins:
        if title and t == title:
            return hwnd, t
    return None, ""


def window_rect(hwnd, scale=1.0):
    """Rectangle de la fenêtre en pixels logiques (pour placer la barre)."""
    r = wintypes.RECT()
    if _dwm.DwmGetWindowAttribute(wintypes.HWND(hwnd), DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        _user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
    return QRect(round(r.left / scale), round(r.top / scale), round((r.right - r.left) / scale), round((r.bottom - r.top) / scale))
