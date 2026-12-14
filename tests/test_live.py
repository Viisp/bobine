"""Annotation en direct, hors écran : outils, effacement automatique, annuler, zoom, barre d'outils. Données temporaires."""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="cadre-live-")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from bobine.config import Config
from bobine.ui import live
from bobine.ui.record import RecordBar
from bobine.ui.theme import QSS

app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(QSS)
cfg = Config()
results = []


def check(name, cond, info=""):
    results.append(bool(cond))
    print(("OK   " if cond else "ÉCHEC"), name, info)


def drag(w, a, b, steps=4):
    QTest.mousePress(w, Qt.LeftButton, Qt.NoModifier, QPoint(*a))
    for i in range(1, steps + 1):
        QTest.mouseMove(w, QPoint(a[0] + (b[0] - a[0]) * i // steps, a[1] + (b[1] - a[1]) * i // steps))
    QTest.mouseRelease(w, Qt.LeftButton, Qt.NoModifier, QPoint(*b))


region = QRect(100, 100, 600, 400)
canvas, bar = live.LiveCanvas(region, cfg), live.LiveToolbar(cfg["color"], cfg["width"])
canvas.show()
bar.show()
app.processEvents()

# outils
for tool, a, b in (("pen", (50, 50), (150, 60)), ("highlight", (50, 90), (200, 95)), ("arrow", (50, 130), (150, 180)),
                   ("rect", (250, 50), (350, 120)), ("ellipse", (250, 150), (350, 230))):
    canvas.set_tool(tool)
    drag(canvas, a, b)
canvas.set_tool("step")
QTest.mouseClick(canvas, Qt.LeftButton, Qt.NoModifier, QPoint(400, 60))
QTest.mouseClick(canvas, Qt.LeftButton, Qt.NoModifier, QPoint(440, 60))
canvas.set_tool("text")
QTest.mouseClick(canvas, Qt.LeftButton, Qt.NoModifier, QPoint(300, 300))
canvas.edit.setText("Ici")
QTest.keyClick(canvas.edit, Qt.Key_Return)
kinds = [i.kind for i in canvas.items]
check("7 outils : traits créés", kinds == ["pen", "highlight", "arrow", "rect", "ellipse", "step", "step", "text"], kinds)
check("numéros 1 puis 2", [i.n for i in canvas.items if i.kind == "step"] == [1, 2])

# annuler / effacer
canvas.undo()
check("annuler retire le dernier trait", len(canvas.items) == 7 and canvas.items[-1].kind == "step")
canvas.clear()
check("tout effacer", canvas.items == [] and canvas.step_n == 1)

# traits qui s'effacent seuls
canvas.set_fade(True)
canvas.set_tool("pen")
drag(canvas, (50, 50), (150, 60))
it = canvas.items[0]
check("trait « efface seul » : marqué", it.fade is True)
check("opaque pendant les 3 premières secondes", canvas._alpha(it, it.born + 2.0) == 1.0)
check("disparaît en fondu après 3 s", 0 < canvas._alpha(it, it.born + 3.5) < 1 and canvas._alpha(it, it.born + 4.2) == 0)
it.born -= 10
canvas._tick()
check("trait expiré retiré de la liste", canvas.items == [])
canvas.set_fade(False)
drag(canvas, (50, 50), (150, 60))
it = canvas.items[0]
check("trait normal : ne s'efface jamais", canvas._alpha(it, it.born + 999) == 1.0)

# zoom plein cadre
changes = []
canvas.zoom_changed.connect(changes.append)
canvas.toggle_zoom(True)
for _ in range(30):
    app.processEvents()
    time.sleep(0.01)
check("zoom : instantané pris, niveau atteint", canvas.zoom_pm is not None and abs(canvas.zoom_level - canvas.zoom_target) < 0.05, canvas.zoom_level)
canvas.set_tool("rect")
drag(canvas, (60, 60), (160, 120))
check("zoom : un dessin pendant le zoom est à part (ne touche pas aux traits normaux)", len(canvas.zoom_items) == 1 and len(canvas.items) == 1)
QTest.keyClick(canvas, Qt.Key_Escape)
for _ in range(40):
    app.processEvents()
    time.sleep(0.01)
check("Échap : sortie du zoom, instantané libéré, dessins du zoom oubliés", canvas.zoom_pm is None and canvas.zoom_items == [] and changes == [True, False], changes)
canvas.toggle_zoom(True)
from PySide6.QtCore import QPointF
from PySide6.QtGui import QWheelEvent
pos = QPointF(300, 200)
for _ in range(30):
    canvas.wheelEvent(QWheelEvent(pos, pos, QPoint(0, 0), QPoint(0, 120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
check("molette : zoom borné à x6 maximum", canvas.zoom_target == live.ZOOM_MAX, canvas.zoom_target)
canvas.toggle_zoom(False)
for _ in range(40):
    app.processEvents()
    time.sleep(0.01)


def settle(n=40):
    for _ in range(n):
        app.processEvents()
        time.sleep(0.01)


# loupe : le bouton arme le zoom, c'est le clic qui zoome, là où il tombe
canvas.zoom_target = 2.5
canvas.set_lens(True)
settle()
check("loupe armée : pas de zoom tant qu'on n'a pas cliqué", canvas.zoom_pm is None)
n_items = len(canvas.items)
QTest.mouseClick(canvas, Qt.LeftButton, Qt.NoModifier, QPoint(420, 260))
settle()
check("clic en mode loupe : zoom centré sur le clic, sans dessiner", canvas.zoom_pm is not None and canvas.view == QPointF(420, 260)
      and len(canvas.items) == n_items and not canvas.zoom_items, (canvas.view, len(canvas.items)))
QTest.mouseClick(canvas, Qt.LeftButton, Qt.NoModifier, QPoint(300, 200))
settle()
check("reclic : dézoom, la loupe reste armée", canvas.zoom_pm is None and canvas.lens)
canvas.set_lens(False)
QTest.mouseClick(canvas, Qt.MiddleButton, Qt.NoModifier, QPoint(150, 120))
settle()
check("clic molette sans la loupe : zoom à cet endroit", canvas.zoom_pm is not None and canvas.view == QPointF(150, 120))
drag(canvas, (60, 60), (160, 120))
check("zoomé au clic molette : le clic gauche dessine toujours", len(canvas.zoom_items) == 1)
QTest.mouseClick(canvas, Qt.MiddleButton, Qt.NoModifier, QPoint(150, 120))
settle()
check("second clic molette : dézoom", canvas.zoom_pm is None)
canvas.set_lens(True)
canvas.toggle_zoom(True, at=QPointF(100, 100))
settle()
canvas.set_lens(False)
settle()
check("décocher la loupe en plein zoom : dézoom", canvas.zoom_pm is None and not canvas.lens)

# barre d'outils
got = {"tool": [], "interact": [], "zoom": [], "fade": [], "color": [], "width": []}
for k in got:
    getattr(bar, {"tool": "tool_changed", "interact": "interact", "zoom": "zoom", "fade": "fade", "color": "color_changed", "width": "width_changed"}[k]).connect(got[k].append)
bar.mode.setChecked(True)
bar.tools["ellipse"].click()
check("choisir un outil reprend le dessin (désactive « utiliser mes applications »)", got["interact"] == [True, False] and got["tool"] == ["ellipse"] and not bar.mode.isChecked(), got["interact"])
bar.zoom_btn.click()
bar.fade_btn.click()
bar.swatches[3].click()
bar.dots[0].click()
check("zoom, effacement, couleur, épaisseur : signaux émis", got["zoom"] == [True] and got["fade"] == [True] and got["color"] == [bar.swatches[3].color] and got["width"] == [live.WIDTHS[0]])
check("une seule couleur et une seule épaisseur cochées", sum(s.isChecked() for s in bar.swatches) == 1 and sum(d.isChecked() for d in bar.dots) == 1)
bar.place(region)
from PySide6.QtGui import QGuiApplication

screen_rect = QGuiApplication.primaryScreen().geometry()
check("barre plus large que la zone : reste entièrement dans l'écran", screen_rect.contains(bar.geometry()), bar.geometry())

# bouton Annoter de la barre d'enregistrement
rb = RecordBar(lambda: 0)
fired = []
rb.annotate_requested.connect(lambda: fired.append(1))
rb.annot.click()
rb.set_annotating(True)
check("barre d'enregistrement : bouton Annoter, libellé qui change", fired == [1] and rb.annot.text() == "Terminer l'annotation")
rb.set_annotating(False)
check("libellé rétabli", rb.annot.text() == "Annoter")

canvas.hide()
bar.hide()
failed = results.count(False)
print(f"\n{len(results) - failed}/{len(results)} vérifications OK")
sys.exit(1 if failed else 0)
