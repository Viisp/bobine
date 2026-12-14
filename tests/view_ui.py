"""Captures d'écran de l'éditeur et des pages (hors écran, données temporaires) pour les regarder."""
import os
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_QPA_FONTDIR"] = "C:/Windows/Fonts"
tmp = Path(tempfile.mkdtemp(prefix="cadre-view-"))
os.environ["APPDATA"] = str(tmp)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from bobine.config import Config
from bobine.history import save_capture
from bobine.ui.overlay import Overlay
from bobine.ui.theme import QSS
from bobine.ui.window import MainWindow

app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(QSS)
cfg = Config()
cfg.set("folder", str(tmp / "caps"))

# faux bureau : fenêtres factices
bg = QPixmap(1920, 1080)
bg.fill(QColor("#1b2430"))
p = QPainter(bg)
p.fillRect(120, 90, 900, 600, QColor("#ffffff"))
p.fillRect(120, 90, 900, 36, QColor("#2b6cb0"))
p.setPen(QColor("#222"))
f = QFont("Segoe UI", 1); f.setPixelSize(20); p.setFont(f)
for i in range(8):
    p.drawText(150, 170 + i * 44, f"Ligne {i + 1} du document : un texte à entourer ou à flouter")
p.fillRect(1100, 300, 500, 320, QColor("#f4f1eb"))
p.end()
virt = QRect(0, 0, 1920, 1080)
o = Overlay(bg, virt, 1.0, [QRect(120, 90, 900, 600), QRect(1100, 300, 500, 320)], cfg)
o.present()
app.processEvents()
QTest.mouseMove(o, QPoint(300, 250))
app.processEvents()
o.grab().save(str(tmp / "1-survol.png"))
QTest.mousePress(o, Qt.LeftButton, Qt.NoModifier, QPoint(140, 140))
for i in range(1, 6):
    QTest.mouseMove(o, QPoint(140 + 140 * i, 140 + 80 * i))
QTest.mouseRelease(o, Qt.LeftButton, Qt.NoModifier, QPoint(840, 540))
o.set_tool("ellipse")
for a, b in (((300, 195), (470, 245)),):
    QTest.mousePress(o, Qt.LeftButton, Qt.NoModifier, QPoint(*a)); QTest.mouseMove(o, QPoint(*b)); QTest.mouseRelease(o, Qt.LeftButton, Qt.NoModifier, QPoint(*b))
o.set_tool("arrow")
QTest.mousePress(o, Qt.LeftButton, Qt.NoModifier, QPoint(600, 400)); QTest.mouseMove(o, QPoint(520, 330)); QTest.mouseRelease(o, Qt.LeftButton, Qt.NoModifier, QPoint(520, 330))
o.set_tool("blur")
QTest.mousePress(o, Qt.LeftButton, Qt.NoModifier, QPoint(180, 330)); QTest.mouseMove(o, QPoint(520, 380)); QTest.mouseRelease(o, Qt.LeftButton, Qt.NoModifier, QPoint(520, 380))
o.set_tool("step")
QTest.mouseClick(o, Qt.LeftButton, Qt.NoModifier, QPoint(440, 215))
o.set_tool("select")
app.processEvents()
QTest.mouseMove(o, QPoint(1500, 800))
o.grab().save(str(tmp / "2-edition.png"))
img = o.result_image()
img.save(str(tmp / "3-resultat.png"))
save_capture(img, cfg["folder"], "png")
o.finish("cancel")

# pages (avec quelques captures dans l'historique)
import time
for k in range(5):
    save_capture(img, cfg["folder"], "png")
    time.sleep(1.05)
win = MainWindow(cfg)
win.set_hotkey_text("Insert")
win.show()
for _ in range(30):
    app.processEvents()
    time.sleep(0.03)
win.grab().save(str(tmp / "4-historique.png"))
win.stack.setCurrentIndex(1)
for _ in range(5):
    app.processEvents()
win.grab().save(str(tmp / "5-reglages.png"))
print(tmp)
