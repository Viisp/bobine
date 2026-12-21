"""Bugs du Montage trouvés à l'audit de décembre : sauvegarde, coupe + transition, Ctrl+Z avec un panneau ouvert,
zoom exporté au bon endroit, export qui échoue sans rester bloqué. Hors écran, données temporaires."""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="bobine-test-")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from bobine import montage, subs
from bobine.montage import Export, video_size
from bobine.recorder import ffmpeg_path
from bobine.ui.montage import MontageWindow

app = QApplication([])
ff = ffmpeg_path()
assert ff, "ffmpeg introuvable"
tmp = Path(tempfile.mkdtemp(prefix="bobine-audit-"))
bad = []


def check(name, cond, info=""):
    print(("OK   " if cond else "ÉCHEC"), name, info)
    if not cond:
        bad.append(name)


def export(exp, limit=60):
    res = {}
    exp.done.connect(lambda p: res.setdefault("ok", p))
    exp.failed.connect(lambda m: res.setdefault("err", m))
    exp.run()
    t0 = time.time()
    while not res and time.time() - t0 < limit:
        app.processEvents()
        time.sleep(0.02)
    return res


def frame(path, t):
    dst = str(tmp / "image.png")
    subprocess.run([ff, "-y", "-loglevel", "error", "-ss", f"{t}", "-i", path, "-frames:v", "1", dst], check=True)
    return QImage(dst)


def color(img, fx, fy):
    c = img.pixelColor(int(img.width() * fx), int(img.height() * fy))
    return "".join(n for n, v in zip("RVB", (c.red(), c.green(), c.blue())) if v > 128) or "noir"


# quatre quarts de couleur : on sait toujours quel endroit de l'image on regarde
src = str(tmp / "quarts.mp4")
q = "color={}:s=320x180:r=30:d=4[{}]"
subprocess.run([ff, "-y", "-loglevel", "error", "-filter_complex",
                ";".join(q.format(c, n) for c, n in (("red", "a"), ("lime", "b"), ("blue", "c"), ("white", "d")))
                + ";[a][b]hstack[h];[c][d]hstack[g];[h][g]vstack[v];sine=f=440:d=4[s]",
                "-map", "[v]", "-map", "[s]", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", src], check=True)

# --- zoom : l'export montre le même endroit que l'aperçu
for name, x, y, want in (("haut gauche", 0.0, 0.0, "R"), ("haut droite", 1.0, 0.0, "V"),
                         ("bas gauche", 0.0, 1.0, "B"), ("bas droite", 1.0, 1.0, "RVB")):
    pr = subs.Project()
    pr.add_fx("zoom", 1.0, 3.0, scale=2.5, x=x, y=y)
    r = export(Export(src, pr.keep_ext(4.0), extra=dict(fx=pr.fx, size=(640, 360))))
    img = frame(r["ok"], 2.0) if "ok" in r else QImage()
    got = {color(img, a, b) for a in (0.1, 0.9) for b in (0.1, 0.9)} if not img.isNull() else r
    check(f"zoom exporté {name}", got == {want}, got)
pr = subs.Project()
pr.add_fx("zoom", 1.0, 3.0, scale=2.0, x=0.5, y=0.5)
r = export(Export(src, pr.keep_ext(4.0), extra=dict(fx=pr.fx, size=(640, 360))))
img = frame(r["ok"], 2.0)
got = [color(img, a, b) for b in (0.4, 0.6) for a in (0.4, 0.6)]
check("zoom exporté au centre", got == ["R", "V", "B", "RVB"], got)

# --- chaque effet et chaque transition s'exporte
for look in subs.LOOKS:
    r = export(Export(src, [(0.0, 1.0, 1.0)], extra=dict(fx=[{"kind": "look", "look": look, "a": 0.2, "b": 0.8}], size=(640, 360))))
    check(f"effet {look}", "ok" in r, r.get("err", ""))
for tr in subs.TRANSITIONS:
    r = export(Export(src, [(0.0, 1.0, 1.0), (1.0, 2.0, 2.0)], extra=dict(trans={"1.000": tr}, size=(640, 360))))
    check(f"transition {tr}", "ok" in r, r.get("err", ""))

# --- coupe déplacée : la transition suit
pr = subs.Project()
pr.split(2.0, 4.0)
pr.trans = {"2.000": "fade"}
pr.move_split(2.0, 2.5)
check("la transition suit la coupe déplacée", pr.trans == {"2.500": "fade"}, pr.trans)

# --- fenêtre : ce qui est ajouté est sauvé
win = MontageWindow(src)
win.bar.set_duration(4.0)
file = Path(subs.Project.path_for(src)) if hasattr(subs.Project, "path_for") else None
for name, act, field in (("un zoom", lambda: win.add_fx("zoom"), "fx"), ("un texte", win.add_text, "texts"),
                         ("une photo", lambda: win.add_media_file(str(tmp / "image.png")), "media")):
    act()
    win._save()
    check(f"{name} est sauvé", len(getattr(subs.Project.load(src) or subs.Project(), field)) == 1)
    while len(win._undo) > 1:
        win.undo()
    win._save()
    check(f"{name} annulé ne revient pas", not getattr(subs.Project.load(src) or subs.Project(), field))

# --- Ctrl+Z avec le panneau d'un élément ouvert
win._last_push = 0
win.add_fx("zoom")
win.undo()
check("Ctrl+Z ferme le panneau de l'élément disparu", win.side_stack.currentIndex() == 0 and win.bar.sel_item == ("", -1), win.bar.sel_item)
win.redo()
check("Ctrl+Y remet l'élément", len(win.project.fx) == 1)
win._item_selected("fx", 0)
win.bar.sel_item = ("fx", 0)
win._last_push = 0
win.project.fx[0]["scale"] = 2.2
win._touched()
win.undo()
win.bar.grab()

# --- un export impossible à lancer dit pourquoi au lieu de tourner sans fin
real = subprocess.Popen


def broken(*a, **k):
    raise OSError(206, "Nom de fichier ou extension trop long")


montage.subprocess.Popen = broken
try:
    r = export(Export(src, [(1.0, 2.0, 1.0)]), 6)
finally:
    montage.subprocess.Popen = real
check("export impossible : message", "err" in r, r)

# --- beaucoup de coupes : la commande reste sous la limite de Windows (32 767 caractères)
size = {}


def spy(cmd, *a, **k):
    if "-progress" in cmd:
        size["n"] = len(subprocess.list2cmdline(cmd))
    return real(cmd, *a, **k)


montage.subprocess.Popen = spy
try:
    keep = [(round(i * 0.02, 3), round(i * 0.02 + 0.01, 3), 1.0) for i in range(190)]
    r = export(Export(src, keep, extra=dict(fx=[{"kind": "zoom", "scale": 1.5, "x": 0.5, "y": 0.5, "a": 0, "b": 4}], size=(640, 360))))
finally:
    montage.subprocess.Popen = real
check("190 coupes : commande courte", size.get("n", 1e9) < 32000, size)

# --- émojis : le même au même endroit n'est posé qu'une fois, et réapparaît à chaque moment
png = str(tmp / "carre.png")
im = QImage(60, 60, QImage.Format_RGB32)
im.fill(0x000000)
im.save(png)
ov = montage.group_overlays([(png, 20, 20, 60, 0.5, 1.0), (png, 20, 20, 60, 2.0, 2.5), (png, 400, 20, 60, 2.0, 2.5)])
r = export(Export(src, [(0.0, 4.0, 1.0)], overlays=ov))
seen = ["noir" == color(frame(r["ok"], t), 50 / 640, 50 / 360) for t in (0.2, 0.7, 1.5, 2.2, 3.0)] if "ok" in r else r
check("émoji répété", len(ov) == 2 and seen == [False, True, False, True, False], seen)

win.close()
print("\n" + ("tout est bon" if not bad else f"{len(bad)} échec(s) : " + " · ".join(bad)))
sys.stdout.flush()
os._exit(1 if bad else 0)
