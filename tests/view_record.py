"""Captures de la page Enregistrer et des réglages (hors écran, données temporaires)."""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_QPA_FONTDIR"] = "C:/Windows/Fonts"
tmp = Path(tempfile.mkdtemp(prefix="cadre-viewrec-"))
os.environ["APPDATA"] = str(tmp)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication

from bobine.config import Config
from bobine.ui.theme import QSS
from bobine.ui.window import MainWindow

app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(QSS)
cfg = Config()
cfg.set("folder", str(tmp / "caps"))
win = MainWindow(cfg)
win.set_hotkey_text("Insert", "Maj + Insert")
win.settings.set_encoder("h264_nvenc")
win.resize(980, 720)
win.show()
for name, idx in (("enregistrer", 1), ("reglages", 2)):
    win.stack.setCurrentIndex(idx)
    for b in win.group.buttons():
        b.setChecked(win.group.buttons().index(b) == idx)
    for _ in range(10):
        app.processEvents()
        time.sleep(0.03)
    win.grab().save(str(tmp / f"{name}.png"))
win.record._set_target("zone")
win.stack.setCurrentIndex(1)
for _ in range(10):
    app.processEvents()
win.grab().save(str(tmp / "enregistrer-zone.png"))
print(tmp)
