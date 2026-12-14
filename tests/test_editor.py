"""Éditeur de capture, hors écran : sélection, fenêtres, chaque outil d'annotation, annuler, déplacer, copier. Données temporaires."""
import os
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_QPA_FONTDIR"] = "C:/Windows/Fonts"
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="cadre-test-")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from bobine.config import Config
from bobine.ui.overlay import Overlay
from bobine.ui.theme import QSS

app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(QSS)
cfg = Config()

# bureau fictif 1600x900, origine (-400, 0) comme un écran à gauche du principal ; motif qui permet de vérifier le recadrage
W, H, OX = 1600, 900, -400
bg = QPixmap(W, H)
bg.fill(QColor("#303a46"))
p = QPainter(bg)
for i in range(0, W, 50):
    p.fillRect(i, 0, 25, H, QColor("#2a3340"))
p.fillRect(300, 200, 40, 40, QColor("#00aa00"))      # repère vert à (300,200) local
p.end()
virt = QRect(OX, 0, W, H)
windows = [QRect(OX + 100, 100, 400, 300), QRect(OX + 0, 0, W, H)]     # coordonnées globales : fenêtre puis bureau


def make():
    o = Overlay(bg, virt, 1.0, windows, cfg)
    o.present()
    app.processEvents()
    return o


def drag(o, a, b, steps=4):
    QTest.mousePress(o, Qt.LeftButton, Qt.NoModifier, QPoint(*a))
    for i in range(1, steps + 1):
        QTest.mouseMove(o, QPoint(a[0] + (b[0] - a[0]) * i // steps, a[1] + (b[1] - a[1]) * i // steps))
    QTest.mouseRelease(o, Qt.LeftButton, Qt.NoModifier, QPoint(*b))
    app.processEvents()


def px(img, x, y):
    c = QColor(img.pixel(x, y))
    return (c.red(), c.green(), c.blue())


results = []


def check(name, cond, info=""):
    results.append((name, bool(cond)))
    print(("OK   " if cond else "ÉCHEC"), name, info)


# 1) clic sur une fenêtre : sélectionne son rectangle (converti en coordonnées locales)
o = make()
QTest.mouseMove(o, QPoint(150, 150))
check("survol : la fenêtre sous le curseur est repérée", o.hover_win == QRect(100, 100, 400, 300), o.hover_win)
QTest.mouseClick(o, Qt.LeftButton, Qt.NoModifier, QPoint(150, 150))
check("clic : la fenêtre devient la sélection", o.sel == QRect(100, 100, 400, 300), o.sel)
o.finish("cancel")

# 2) sélection à la souris + image recadrée sans décalage
o = make()
drag(o, (280, 180), (520, 380))
check("glisser : zone choisie", o.sel is not None and o.sel.width() > 200 and o.sel.height() > 150, o.sel)
img = o.result_image()
check("image : même taille que la zone", img.width() == o.sel.width() and img.height() == o.sel.height(), f"{img.width()}x{img.height()}")
check("image : recadrage exact (repère vert à (20,20))", px(img, 20, 20) == (0, 170, 0) and px(img, 19, 19) != (0, 170, 0), px(img, 20, 20))

# 3) chaque outil
ox, oy = o.sel.x(), o.sel.y()
red = (242, 84, 45)
o.set_tool("rect")
drag(o, (ox + 20, oy + 60), (ox + 120, oy + 120))
o.set_tool("ellipse")
drag(o, (ox + 140, oy + 60), (ox + 220, oy + 120))
o.set_tool("arrow")
drag(o, (ox + 20, oy + 150), (ox + 120, oy + 150))
o.set_tool("pen")
drag(o, (ox + 20, oy + 10), (ox + 100, oy + 10))
o.set_tool("highlight")
drag(o, (ox + 20, oy + 40), (ox + 100, oy + 40))
o.set_tool("step")
QTest.mouseClick(o, Qt.LeftButton, Qt.NoModifier, QPoint(ox + 200, oy + 160))
QTest.mouseClick(o, Qt.LeftButton, Qt.NoModifier, QPoint(ox + 230, oy + 160))
o.set_tool("text")
QTest.mouseClick(o, Qt.LeftButton, Qt.NoModifier, QPoint(ox + 20, oy + 175))
o.edit.setText("Salut")
QTest.keyClick(o.edit, Qt.Key_Return)
app.processEvents()
o.set_tool("blur")
drag(o, (ox + 150, oy + 10), (ox + 220, oy + 40))
o.set_tool("lens")
drag(o, (ox + 40, oy + 100), (ox + 70, oy + 100))
kinds = [i.kind for i in o.items]
check("outils : 9 éléments créés", kinds == ["rect", "ellipse", "arrow", "pen", "highlight", "step", "step", "text", "blur", "lens"], kinds)
check("numéros : 1 puis 2", [i.n for i in o.items if i.kind == "step"] == [1, 2])
img = o.result_image()
check("rectangle : trait vermillon sur le bord haut", px(img, 70, 60) == red, px(img, 70, 60))
check("pen : trait vermillon", px(img, 50, 10) == red, px(img, 50, 10))
check("surligneur : teinte l'image sans la cacher", px(img, 50, 40) != (0, 170, 0) and px(img, 50, 40)[1] > 100 and px(img, 50, 40)[0] > 40, px(img, 50, 40))
check("numéro : pastille pleine", px(img, 200, 160) == red or px(img, 205, 160) == red, px(img, 205, 160))

# 4) annuler / rétablir
n = len(o.items)
o.undo()
o.undo()
check("annuler : 2 éléments retirés", len(o.items) == n - 2, len(o.items))
o.redo()
check("rétablir : 1 élément revient", len(o.items) == n - 1)
o.set_tool("step")
QTest.mouseClick(o, Qt.LeftButton, Qt.NoModifier, QPoint(ox + 200, oy + 120))
check("numéro : continue sans trou après annulation", [i.n for i in o.items if i.kind == "step"] == [1, 2, 3], [i.n for i in o.items if i.kind == "step"])

# 5) déplacer la zone avec l'outil Sélection : les annotations suivent
o.set_tool("select")
before = o.items[0].pts[0]
old_sel = QRect(o.sel)
drag(o, (ox + 5, oy + 190), (ox + 55, oy + 220))
d = o.sel.topLeft() - old_sel.topLeft()
check("déplacement : zone et annotations bougent ensemble", d != QPoint(0, 0) and (o.items[0].pts[0] - before).x() == d.x(), d)

# 6) redimensionner par une poignée
sel = QRect(o.sel)
h = o._handle_points()["br"]
drag(o, (h.x(), h.y()), (h.x() + 40, h.y() + 30))
check("poignée : la zone s'agrandit", o.sel.width() == sel.width() + 40 and o.sel.height() == sel.height() + 30, o.sel)

# 7) copier : l'action renvoie l'image
got = []
o.finished.connect(lambda a, i: got.append((a, i)))
QTest.keyClick(o, Qt.Key_C, Qt.ControlModifier)
check("Ctrl+C : action 'copy' avec image", got and got[0][0] == "copy" and got[0][1].width() == o.sel.width(), got[0][0] if got else None)

# 8) échap et clic droit
o = make()
got = []
o.finished.connect(lambda a, i: got.append(a))
QTest.keyClick(o, Qt.Key_Escape)
check("Échap : annule", got == ["cancel"], got)
o = make()
drag(o, (100, 100), (300, 300))
QTest.mouseClick(o, Qt.RightButton, Qt.NoModifier, QPoint(150, 150))
check("clic droit : efface la sélection", o.sel is None)
o.finish("cancel")
o = make()
QTest.keyClick(o, Qt.Key_C, Qt.ControlModifier)
check("Ctrl+C sans zone : ne fait rien", not o.closed)
o.finish("cancel")

# 9) loupe : aspect neutre, vrai grossissement, déplacement, redimensionnement, molette
from PySide6.QtCore import QPointF
from PySide6.QtGui import QWheelEvent

o = make()
drag(o, (200, 150), (700, 500))
sx, sy = o.sel.x(), o.sel.y()
o.set_tool("lens")
drag(o, (320, 220), (350, 220))                       # centre (320,220) : sur le repère vert, rayon 30
lens = o.items[-1]
c, r = lens.lens()
check("loupe : créée, rayon 30, grossissement x2", lens.kind == "lens" and abs(r - 30) < 1 and lens.zoom == 2.0, (r, lens.zoom))
with_lens = o.result_image()
o.items.pop()
without = o.result_image()
o.items.append(lens)
edge = (int(c.x() + 25 - sx), int(c.y() - sy))        # à 25 px du centre : hors du repère vert (±20) sans loupe, dedans avec x2
check("loupe : agrandit vraiment (vert visible à 25 px du centre)", px(with_lens, *edge) == (0, 170, 0) and px(without, *edge) != (0, 170, 0), (px(with_lens, *edge), px(without, *edge)))
ring = px(with_lens, int(c.x() + r - sx), int(c.y() - sy))
check("loupe : liseré neutre (blanc, sans couleur d'outil)", min(ring) >= 200 and max(ring) - min(ring) < 40, ring)

o.set_tool("select")
old_sel = QRect(o.sel)
drag(o, (320, 220), (420, 320))
c2, r2 = lens.lens()
check("loupe : se déplace à la souris", abs(c2.x() - 420) < 2 and abs(c2.y() - 320) < 2 and o.sel == old_sel, (c2, o.sel))
check("loupe : garde sa taille en se déplaçant", abs(r2 - 30) < 1, r2)
drag(o, (int(c2.x() + 30), int(c2.y())), (int(c2.x() + 60), int(c2.y())))
check("loupe : se redimensionne en tirant son bord", abs(lens.lens()[1] - 60) < 2, lens.lens()[1])
n = len(o.items)
o.set_tool("lens")
drag(o, (int(c2.x()), int(c2.y())), (int(c2.x() + 20), int(c2.y())))
check("outil Loupe sur une loupe existante : déplace, ne crée pas une seconde loupe", len(o.items) == n and lens.lens()[0] != c2, len(o.items))
pos = QPointF(lens.lens()[0])
o.wheelEvent(QWheelEvent(pos, pos, QPoint(0, 0), QPoint(0, 120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
check("molette : le grossissement augmente (x2,25)", lens.zoom == 2.25, lens.zoom)
for _ in range(30):
    o.wheelEvent(QWheelEvent(pos, pos, QPoint(0, 0), QPoint(0, -120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
check("molette : grossissement borné à x1,25 minimum", lens.zoom == 1.25, lens.zoom)
o.finish("cancel")

failed = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(failed)}/{len(results)} vérifications OK")
sys.exit(1 if failed else 0)
