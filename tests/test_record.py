"""Enregistrement vidéo réel (capture passive d'une zone de l'écran pendant quelques secondes), puis vérification du fichier.
Ne simule ni souris ni clavier. Fichiers temporaires effacés à la fin."""
import io
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
tmp = Path(tempfile.mkdtemp(prefix="cadre-rec-"))
os.environ["APPDATA"] = str(tmp)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageStat
from PySide6.QtWidgets import QApplication

from bobine import recorder
from bobine.config import Config

app = QApplication([])
cfg = Config()
results = []


def check(name, cond, info=""):
    results.append(bool(cond))
    print(("OK   " if cond else "ÉCHEC"), name, info)


check("ffmpeg trouvé", recorder.ffmpeg_path(), recorder.ffmpeg_path())
check("durée lue dans la sortie de ffmpeg", recorder.parse_duration("  Duration: 00:01:02.50, start: 0.000000") == 62.5)
check("dimensions paires (exigées par H.264)", recorder.even(401) == 400 and recorder.even(301) == 300 and recorder.even(1) == 2)
enc = recorder.detect_encoder()
check("encodeur choisi", enc in ("h264_nvenc", "libx264"), enc)


def record(x, y, w, h, seconds):
    r = recorder.Recorder(cfg)
    out = []
    r.stopped.connect(lambda p, d: out.append(("ok", p, d)))
    r.failed.connect(lambda m: out.append(("échec", m, 0)))
    path = str(tmp / f"rec_{x}_{y}.mp4")
    r.start(x, y, w, h, path)
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)
    r.stop()
    end = time.time() + 15
    while not out and time.time() < end:
        app.processEvents()
        time.sleep(0.02)
    return out[0] if out else ("délai dépassé", "", 0), path


def inspect(path):
    dur = recorder.media_duration(path)
    frame = recorder.video_frame(path, 1.0)
    img = Image.open(io.BytesIO(frame)) if frame else None
    return dur, img


import ctypes

from PIL import ImageGrab

ctypes.windll.user32.SetProcessDPIAware()


def lum(im):
    return sum(ImageStat.Stat(im.convert("L")).mean)


def lively_tile(x0, y0, x1, y1):
    """Une zone 401x301 de l'écran (x0..x1, y0..y1) qui contient du contenu, pour que « non noir » ait un sens."""
    best = None
    for x in range(x0, x1 - 401, 200):
        for y in range(y0, y1 - 301, 200):
            v = lum(ImageGrab.grab(bbox=(x, y, x + 401, y + 301), all_screens=True))
            if best is None or v > best[0]:
                best = (v, x, y)
    return best


for label, area in (("écran principal", (0, 0, 1920, 1080)), ("écran de gauche (coordonnées négatives)", (-1920, 0, 0, 1080))):
    v, x, y = lively_tile(*area)
    if v < 8:
        print(f"-    {label} : écran entièrement sombre (luminosité {v:.1f}), comparaison de contenu ignorée")
    (status, p, d), path = record(x, y, 401, 301, 3)
    check(f"{label} : enregistrement terminé", status == "ok", status if status != "ok" else f"{d:.1f} s")
    if status != "ok":
        continue
    shot = ImageGrab.grab(bbox=(x, y, x + 400, y + 300), all_screens=True)
    dur, img = inspect(path)
    check(f"{label} : durée proche de 3 s", dur and 2.0 <= dur <= 4.5, dur)
    check(f"{label} : 400 x 300 (dimensions paires)", img is not None and img.size == (400, 300), img.size if img else None)
    if v >= 8:
        check(f"{label} : la vidéo montre bien la zone (luminosité {lum(img):.0f} contre {lum(shot):.0f} à l'écran)",
              abs(lum(img) - lum(shot)) < 0.35 * max(lum(shot), 10), None)
    check(f"{label} : fichier non vide", os.path.getsize(path) > 3000, os.path.getsize(path))

failed = results.count(False)
for f in tmp.glob("*.mp4"):
    f.unlink()
print(f"\n{len(results) - failed}/{len(results)} vérifications OK")
sys.exit(1 if failed else 0)
