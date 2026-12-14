"""Réel : on filme une zone de l'écran 4 s ; à 1,5 s un cercle vermillon est dessiné sur le calque d'annotation, et une barre magenta
(exclue de la capture, comme la vraie barre d'outils) est affichée dans la zone. Vérifie : le cercle est dans la vidéo, la barre non.
Pas de son. Affiche brièvement ces éléments sur l'écran principal."""
import io
import os
import sys
import tempfile
import time
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="cadre-livereal-"))
os.environ["APPDATA"] = str(tmp)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image
from PySide6.QtCore import QPointF, QRect, Qt
from PySide6.QtWidgets import QApplication, QWidget

from bobine import recorder
from bobine.annot import Item
from bobine.config import Config
from bobine.ui.live import LiveCanvas
from bobine.ui.record import exclude_from_capture

app = QApplication([])
cfg = Config()
cfg.set("rec_system", False)
cfg.set("rec_mic", "")
results = []


def check(name, cond, info=""):
    results.append(bool(cond))
    print(("OK   " if cond else "ÉCHEC"), name, info)


def count(img, rgb, tol=40):
    px = img.convert("RGB").load()
    w, h = img.size
    return sum(1 for x in range(0, w, 2) for y in range(0, h, 2)
               if all(abs(px[x, y][i] - rgb[i]) <= tol for i in range(3)))


region = QRect(300, 200, 400, 300)
canvas = LiveCanvas(region, cfg)
canvas.present()
bar = QWidget(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
bar.setAttribute(Qt.WA_ShowWithoutActivating)
bar.setStyleSheet("background: #ff00ff;")
bar.setGeometry(330, 220, 200, 50)
bar.show()
excluded = exclude_from_capture(bar)
for _ in range(10):
    app.processEvents()
    time.sleep(0.03)

rec = recorder.Recorder(cfg)
out = []
rec.stopped.connect(lambda p, d: out.append(("ok", p)))
rec.failed.connect(lambda m: out.append(("échec", m)))
path = str(tmp / "live.mp4")
rec.start(region.x(), region.y(), region.width(), region.height(), path)
t0 = time.time()
drawn = False
while time.time() - t0 < 4.0:
    if not drawn and time.time() - t0 > 1.5:
        pts = [QPointF(200, 150), QPointF(320, 150)]                     # cercle de 60 px de rayon, centré (200,150) dans la zone
        canvas.items.append(Item("ellipse", "#f2542d", 6, [QPointF(140, 90), QPointF(260, 210)]))
        canvas.update()
        drawn = True
    app.processEvents()
    time.sleep(0.02)
rec.stop()
end = time.time() + 20
while not out and time.time() < end:
    app.processEvents()
    time.sleep(0.02)
canvas.hide()
bar.hide()
check("enregistrement terminé", out and out[0][0] == "ok", out[0] if out else None)
if out and out[0][0] == "ok":
    def frame(sec):
        data = recorder.video_frame(path, sec)
        return Image.open(io.BytesIO(data)) if data else None
    before, after = frame(0.6), frame(3.0)
    red = (242, 84, 45)
    nb, na = count(before, red), count(after, red)
    check("avant le dessin : pas (ou très peu) de vermillon dans l'image", nb < 60, nb)
    check("après le dessin : le cercle vermillon est dans la vidéo", na - nb > 150, f"{nb} -> {na}")
    mag = (255, 0, 255)
    check("barre exclue de la capture : appel réussi", excluded)
    check("la barre magenta n'est dans aucune image de la vidéo", count(before, mag) < 30 and count(after, mag) < 30, f"{count(before, mag)} / {count(after, mag)}")

failed = results.count(False)
print(f"\n{len(results) - failed}/{len(results)} vérifications OK")
sys.exit(1 if failed else 0)
