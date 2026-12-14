"""Cœur de l'app, hors écran : changement de raccourci, conflit de raccourci, historique et miniatures."""
import ctypes
import os
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
tmp = Path(tempfile.mkdtemp(prefix="cadre-core-"))
os.environ["APPDATA"] = str(tmp)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QEvent, Qt, QThreadPool
from PySide6.QtGui import QColor, QImage, QKeyEvent
from PySide6.QtWidgets import QApplication

from bobine import history
from bobine.config import Config, log
from bobine.hotkey import Hotkey, label_for
from bobine.ui.pages import HotkeyButton

app = QApplication([])
results = []


def check(name, cond, info=""):
    results.append(bool(cond))
    print(("OK   " if cond else "ÉCHEC"), name, info)


# 1) libellés de raccourci
check("libellé : Insert", label_for(0x2D, 0) == "Insert", label_for(0x2D, 0))
check("libellé : Ctrl + Maj + S", label_for(0x53, 0x2 | 0x4) == "Ctrl + Maj + S", label_for(0x53, 0x6))
check("libellé : F8", label_for(0x77, 0) == "F8")

# 2) bouton « Modifier » : la prochaine combinaison devient le raccourci, Échap annule, une touche seule de modification est ignorée
b = HotkeyButton()
got = []
b.chosen.connect(lambda vk, mods: got.append((vk, mods)))
b._arm()
app.sendEvent(b, QKeyEvent(QEvent.KeyPress, Qt.Key_Control, Qt.ControlModifier, 0, 0x11, 0))
check("touche Ctrl seule ignorée", got == [] and b.armed)
app.sendEvent(b, QKeyEvent(QEvent.KeyPress, Qt.Key_S, Qt.ControlModifier | Qt.ShiftModifier, 0, 0x53, 0))
check("Ctrl+Maj+S pris en compte", got == [(0x53, 0x2 | 0x4)] and not b.armed, got)
b._arm()
app.sendEvent(b, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier, 0, 0x1B, 0))
check("Échap annule la saisie", len(got) == 1 and not b.armed)

# 3) enregistrement du raccourci et détection d'un conflit avec une autre application
u = ctypes.windll.user32
u.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
hk = Hotkey(app, lambda: None)
ok1 = hk.register(0x87, 0)                                  # F24 : touche que personne n utilise
other = u.RegisterHotKey(None, 4242, 0, 0x86)                # une « autre application » prend F23
ok2 = hk.register(0x86, 0)                                   # même touche : doit être refusé
u.UnregisterHotKey(None, 4242)
check("raccourci libre : accepté", ok1)
check("raccourci déjà pris : refusé", other and not ok2, f"autre={bool(other)} cadre={ok2}")
hk.unregister()

# 4) historique : enregistrement, liste triée, miniatures
img = QImage(1200, 700, QImage.Format_RGB32)
img.fill(QColor("#336699"))
folder = tmp / "caps"
p1 = history.save_capture(img, str(folder), "png")
time.sleep(1.1)
p2 = history.save_capture(img, str(folder), "jpg")
entries = history.list_entries(str(folder))
check("historique : 2 captures, la plus récente d'abord", [e.path for e in entries] == [p2, p1], [e.name for e in entries])
check("format : PNG et JPG", p1.endswith(".png") and p2.endswith(".jpg"))
tp = history.thumb_path(entries[0])
check("miniature créée à l'enregistrement", tp.exists() and QImage(str(tp)).width() <= history.THUMB_W)
tp.unlink()
sig = history.new_signals()
loaded = []
sig.done.connect(lambda path, im: loaded.append((path, im.isNull())))
QThreadPool.globalInstance().start(history.ThumbJob(entries[0], sig))
QThreadPool.globalInstance().waitForDone(5000)
app.processEvents()
check("miniature manquante : refabriquée hors du fil principal", loaded == [(p2, False)] and tp.exists(), loaded)
p3 = history.save_capture(img, str(folder), "png")
p4 = history.save_capture(img, str(folder), "png")
check("deux captures la même seconde : noms distincts", p3 != p4 and Path(p4).exists())

# 5) réglages et journal
cfg = Config()
cfg.set("fps", 30)
check("réglages : valeur conservée après relecture", Config()["fps"] == 30)
log("test")
check("journal : écrit", (tmp / "Cadre" / "cadre.log").read_text(encoding="utf-8").strip().endswith("test"))

# 6) fenêtre : l'historique se rafraîchit plusieurs fois (affichage, retour au premier plan), vide puis plein, sans erreur
from bobine.ui.theme import QSS
from bobine.ui.window import MainWindow

app.setStyleSheet(QSS)
cfg.set("folder", str(tmp / "vide"))
win = MainWindow(cfg)
win.set_hotkey_text("Insert")
errors = []
sys.excepthook = lambda k, v, tb: errors.append(f"{k.__name__}: {v}")
win.show()                      # premier rafraîchissement (showEvent), historique vide
win.history.refresh()           # deuxième : c'est ce qui plantait au lancement visible
cfg.set("folder", str(folder))
for _ in range(3):
    win.history.refresh()
    app.processEvents()
win.history.shown = 1
win.history.refresh()           # « Afficher plus »
app.processEvents()
check("historique : rafraîchissements successifs sans erreur", not errors, errors)
check("historique : cartes affichées", len(win.history.cards) == 1, len(win.history.cards))

print(f"\n{sum(results)}/{len(results)} vérifications OK")
sys.exit(0 if all(results) else 1)
