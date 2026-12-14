"""Capture de la loupe (hors écran, données temporaires) : au repos, puis survolée avec son indication."""
import os
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_QPA_FONTDIR"] = "C:/Windows/Fonts"
tmp = Path(tempfile.mkdtemp(prefix="cadre-lens-"))
os.environ["APPDATA"] = str(tmp)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from bobine.config import Config
from bobine.ui.overlay import Overlay
from bobine.ui.theme import QSS

app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(QSS)
bg = QPixmap(1000, 600)
bg.fill(QColor("#f4f1eb"))
p = QPainter(bg)
f = QFont("Segoe UI", 1); f.setPixelSize(15); p.setFont(f); p.setPen(QColor("#222"))
for i in range(12):
    p.drawText(40, 60 + i * 34, f"Ligne {i + 1} : du texte fin et des détails difficiles à lire sans agrandir 0123456789")
p.fillRect(560, 150, 220, 60, QColor("#2b6cb0"))
p.end()
o = Overlay(bg, QRect(0, 0, 1000, 600), 1.0, [], Config())
o.present()
app.processEvents()
for a, b in (((20, 20), (980, 580)),):
    QTest.mousePress(o, Qt.LeftButton, Qt.NoModifier, QPoint(*a)); QTest.mouseMove(o, QPoint(*b)); QTest.mouseRelease(o, Qt.LeftButton, Qt.NoModifier, QPoint(*b))
o.set_tool("lens")
QTest.mousePress(o, Qt.LeftButton, Qt.NoModifier, QPoint(330, 200)); QTest.mouseMove(o, QPoint(410, 200)); QTest.mouseRelease(o, Qt.LeftButton, Qt.NoModifier, QPoint(410, 200))
o.set_tool("select")
QTest.mouseMove(o, QPoint(900, 560))
app.processEvents()
o.grab().save(str(tmp / "repos.png"))
QTest.mouseMove(o, QPoint(330, 200))
app.processEvents()
o.grab().save(str(tmp / "survol.png"))
print(tmp)
