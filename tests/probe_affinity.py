"""Vérifie, sur la vraie plateforme Windows, qu'une fenêtre « exclue de la capture » (comme la barre d'arrêt) n'apparaît pas dans une
capture d'écran, donc pas dans la vidéo. Affiche une petite fenêtre magenta une seconde en haut à gauche de l'écran principal."""
import ctypes
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import ImageGrab
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from bobine.ui.record import exclude_from_capture

ctypes.windll.user32.SetProcessDPIAware()
app = QApplication([])


def magenta(box):
    im = ImageGrab.grab(bbox=box, all_screens=True)
    return sum(1 for r, g, b in im.convert("RGB").get_flattened_data() if r > 240 and g < 15 and b > 240) \
        if hasattr(im, "get_flattened_data") else sum(1 for r, g, b in im.convert("RGB").getdata() if r > 240 and g < 15 and b > 240)


def probe(excluded):
    w = QWidget(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
    w.setAttribute(Qt.WA_ShowWithoutActivating)
    w.setAttribute(Qt.WA_StyledBackground)
    w.setStyleSheet("background: #ff00ff;")
    w.setGeometry(40, 40, 120, 80)
    w.show()
    ok = exclude_from_capture(w) if excluded else None
    for _ in range(20):
        app.processEvents()
        time.sleep(0.05)
    n = magenta((40, 40, 160, 120))
    w.hide()
    w.deleteLater()
    app.processEvents()
    return n, ok


visible, _ = probe(False)
hidden, ok = probe(True)
print(f"fenêtre normale : {visible} pixels magenta dans la capture (témoin, attendu > 5000)")
print(f"fenêtre exclue  : {hidden} pixels magenta, appel réussi : {ok} (attendu : < 100)")
good = visible > 5000 and ok and hidden < 100
print("RÉSULTAT :", "OK" if good else "ÉCHEC")
sys.exit(0 if good else 1)
