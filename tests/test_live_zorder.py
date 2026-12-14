"""Annotation en direct, réel : après avoir dessiné (vrais clics souris), la barre d'outils et la barre d'enregistrement
doivent rester cliquables au-dessus du calque. Vérifié avec WindowFromPoint (quelle fenêtre reçoit le clic à cet endroit).
Quelques clics simulés dans une zone de l'écran, rien n'est enregistré. Données temporaires."""
import ctypes
import os
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="cadre-z-"))
os.environ["APPDATA"] = str(tmp)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication

from bobine.config import Config
from bobine.ui.live import open_live
from bobine.ui.theme import QSS

app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(QSS)
cfg = Config()
u = ctypes.windll.user32
u.WindowFromPoint.argtypes = [wintypes.POINT]
u.WindowFromPoint.restype = wintypes.HWND
u.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
u.GetAncestor.restype = wintypes.HWND
results = []


def check(name, cond, info=""):
    results.append(bool(cond))
    print(("OK   " if cond else "ÉCHEC"), name, info)


def pump(t=0.3):
    end = time.time() + t
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def click(x, y, drag=None):
    u.SetCursorPos(x, y)
    pump(0.05)
    u.mouse_event(0x2, 0, 0, 0, 0)
    pump(0.05)
    if drag:
        for i in range(1, 8):
            u.SetCursorPos(x + drag[0] * i // 7, y + drag[1] * i // 7)
            pump(0.02)
    u.mouse_event(0x4, 0, 0, 0, 0)
    pump(0.3)


def owner_at(x, y):
    return u.GetAncestor(u.WindowFromPoint(wintypes.POINT(x, y)), 2)      # GA_ROOT


region = QRect(300, 200, 900, 600)
canvas, bar = open_live(region, cfg)
pump(0.6)
b = bar.geometry().center()
pen = bar.tools["rect"].mapToGlobal(bar.tools["rect"].rect().center())
check("au départ : la barre reçoit les clics", owner_at(b.x(), b.y()) == int(bar.winId()))
click(500, 500, drag=(200, 120))                                         # dessine un trait sur le calque
check("un trait a été dessiné", len(canvas.items) >= 1, len(canvas.items))
check("après le dessin : la barre reçoit toujours les clics", owner_at(b.x(), b.y()) == int(bar.winId()),
      f"{owner_at(b.x(), b.y())} contre barre {int(bar.winId())}, calque {int(canvas.winId())}")
click(pen.x(), pen.y())
check("changer d'outil (rectangle) après avoir dessiné", canvas.tool == "rect", canvas.tool)
click(600, 450, drag=(100, 80))
click(pen.x(), pen.y())
check("encore après un 2e dessin", owner_at(b.x(), b.y()) == int(bar.winId()))
closed = []
bar.closed.connect(lambda: closed.append(1))
click(700, 600)                                                          # le calque a le clavier
u.keybd_event(0x1B, 0, 0, 0)
u.keybd_event(0x1B, 0, 2, 0)
pump(0.4)
check("Échap (hors zoom) demande de quitter l'annotation", closed == [1], closed)
canvas.close()
bar.close()
failed = results.count(False)
print(f"\n{len(results) - failed}/{len(results)} vérifications OK")
sys.exit(1 if failed else 0)
