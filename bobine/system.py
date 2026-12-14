"""Intégration Windows : démarrage automatique, barre de titre sombre, explorateur."""
import ctypes
import os
import subprocess

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "Bobine"


def autostart_enabled():
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_NAME)
            return True
    except OSError:
        return False


def autostart_command():
    """Commande inscrite au démarrage de Windows, ou None."""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return winreg.QueryValueEx(k, RUN_NAME)[0]
    except OSError:
        return None


def set_autostart(enabled, command):
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except OSError:
                pass


def style_titlebar(hwnd, caption_rgb=(0x14, 0x14, 0x14), text_rgb=(0xEC, 0xEC, 0xEC)):
    """Barre de titre sombre, couleur unie (Windows 11)."""
    try:
        dwm = ctypes.windll.dwmapi
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(ctypes.c_int(1)), 4)
        for attr, rgb in ((35, caption_rgb), (34, caption_rgb), (36, text_rgb)):
            c = ctypes.c_int(rgb[0] | (rgb[1] << 8) | (rgb[2] << 16))
            dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(c), 4)
    except Exception:
        pass


def reveal(path):
    """Ouvre l'explorateur avec le fichier sélectionné."""
    if os.path.exists(path):
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])


def open_path(path):
    if os.path.exists(path):
        os.startfile(path)
