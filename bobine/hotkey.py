"""Raccourci clavier global (RegisterHotKey) : fonctionne depuis n'importe quelle application. F12 est réservée par Windows
(touche du débogueur) : RegisterHotKey la refuse, elle passe alors par un hook clavier bas niveau limité à cette touche."""
import ctypes
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, QTimer

WM_HOTKEY = 0x0312
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
HOTKEY_ID = 0xCAD1

_user32 = ctypes.windll.user32
_user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
_user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]

WH_KEYBOARD_LL, WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 13, 0x100, 0x101, 0x104, 0x105
VK_F12 = 0x7B
_HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
_user32.SetWindowsHookExW.argtypes = [ctypes.c_int, _HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
_user32.SetWindowsHookExW.restype = wintypes.HHOOK
_user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
_user32.CallNextHookEx.restype = ctypes.c_ssize_t
_user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
_user32.GetAsyncKeyState.restype = ctypes.c_short


class _KBD(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


def _mods_now():
    down = lambda *vks: any(_user32.GetAsyncKeyState(v) & 0x8000 for v in vks)
    return ((MOD_CONTROL if down(0x11) else 0) | (MOD_ALT if down(0x12) else 0) |
            (MOD_SHIFT if down(0x10) else 0) | (MOD_WIN if down(0x5B, 0x5C) else 0))


class _KeyHook:
    """Hook WH_KEYBOARD_LL pour une seule combinaison : la touche est avalée (elle n'ouvre pas les outils de développement
    du navigateur) et l'action part hors du hook, qui doit répondre en quelques millisecondes."""

    def __init__(self, vk, mods, callback):
        self.vk, self.mods, self.callback = vk, mods, callback
        self.held = False
        self._proc = _HOOKPROC(self._on_key)          # garder la référence : sinon le ramasse-miettes la libère
        self.handle = _user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, None, 0)

    def _on_key(self, code, wparam, lparam):
        if code == 0:
            kb = _KBD.from_address(lparam)
            if kb.vkCode == self.vk:
                if wparam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    if self.held or _mods_now() == self.mods:
                        if not self.held:
                            self.held = True
                            QTimer.singleShot(0, self.callback)
                        return 1
                elif wparam in (WM_KEYUP, WM_SYSKEYUP) and self.held:
                    self.held = False
                    return 1
        return _user32.CallNextHookEx(None, code, wparam, lparam)

    def remove(self):
        if self.handle:
            _user32.UnhookWindowsHookEx(self.handle)
            self.handle = None


class _Filter(QAbstractNativeEventFilter):
    def __init__(self, callback, ident):
        super().__init__()
        self.callback, self.ident = callback, ident

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type) == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == self.ident:
                self.callback()
        return False, 0


class Hotkey:
    def __init__(self, app, callback, ident=HOTKEY_ID):
        self.ident = ident
        self.callback = callback
        self._filter = _Filter(callback, ident)
        app.installNativeEventFilter(self._filter)
        self.registered = False
        self._hook = None

    def register(self, vk, mods=0):
        """Renvoie False si une autre application utilise déjà cette combinaison."""
        self.unregister()
        self.registered = bool(_user32.RegisterHotKey(None, self.ident, mods | MOD_NOREPEAT, vk))
        if not self.registered and vk == VK_F12:      # refus de Windows (débogueur), pas un conflit : on écoute la touche
            hook = _KeyHook(vk, mods, self.callback)
            if hook.handle:
                self._hook, self.registered = hook, True
        return self.registered

    def unregister(self):
        if self._hook:
            self._hook.remove()
            self._hook = None
        elif self.registered:
            _user32.UnregisterHotKey(None, self.ident)
        self.registered = False


def refusal_reason(vk, mods):
    """Pourquoi Windows refuse cette combinaison (message pour l'utilisateur)."""
    if vk == 0x7B and not mods & (MOD_CONTROL | MOD_ALT | MOD_WIN):
        return ("Windows n'a pas laissé Bobine écouter F12. Essaie Ctrl + F12, ou une autre touche (F11, Pause, Impr. écran)")
    return f"{label_for(vk, mods)} est déjà utilisé par une autre application ou par l'autre raccourci de Bobine"


# noms lisibles des touches les plus courantes pour l'affichage du raccourci
VK_NAMES = {0x2D: "Insert", 0x2C: "Impr. écran", 0x13: "Pause", 0x91: "Arrêt défil.", 0x24: "Début", 0x23: "Fin",
            0x21: "Page haut", 0x22: "Page bas", 0x2E: "Suppr"}
VK_NAMES.update({0x70 + i: f"F{i + 1}" for i in range(12)})


def label_for(vk, mods, fallback=""):
    parts = [n for flag, n in ((MOD_CONTROL, "Ctrl"), (MOD_ALT, "Alt"), (MOD_SHIFT, "Shift"), (MOD_WIN, "Win")) if mods & flag]
    key = VK_NAMES.get(vk) or (chr(vk) if 0x30 <= vk <= 0x5A else fallback or f"0x{vk:X}")
    return " + ".join(parts + [key])
