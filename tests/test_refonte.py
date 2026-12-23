"""Refonte du Montage (décembre 2026) : un seul élément choisi, Échap, format gardé, montages récents, aperçu fidèle, aimant,
morceaux masqués, gestes dans l'image, clavier, export. Hors écran, données temporaires."""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="bobine-test-")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QImage, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from bobine import montage, recents, subs
from bobine.config import Config
from bobine.recorder import ffmpeg_path, media_duration
from bobine.ui.montage import MontageWindow
from bobine.ui.theme import QSS

app = QApplication([])
app.setStyleSheet(QSS)
ff = ffmpeg_path()
assert ff, "ffmpeg introuvable"
tmp = Path(tempfile.mkdtemp(prefix="bobine-refonte-"))
bad = []


def check(name, cond, info=""):
    print(("OK   " if cond else "ÉCHEC"), name, "" if cond else info)
    if not cond:
        bad.append(name)


def spin(until=None, limit=0.3):
    t0 = time.time()
    while time.time() - t0 < limit and not (until and until()):
        app.processEvents()
        time.sleep(0.01)


def make(name, seconds=6, video="testsrc2=s=640x360:r=30"):
    dst = str(tmp / name)
    subprocess.run([ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"{video}:d={seconds}", "-f", "lavfi", "-i",
                    f"sine=f=440:d={seconds}", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", dst], check=True)
    return dst


def window(path, cfg=None):
    w = MontageWindow(path, cfg)
    w.resize(1280, 840)
    w.show()
    spin(lambda: w.bar.duration and not w.preview.image.isNull() and not w._priming, 10)
    spin()
    return w


def mouse(w, kind, pos, down=True):
    e = QMouseEvent(kind, QPointF(pos), w.mapToGlobal(QPointF(pos)), Qt.LeftButton,
                    Qt.LeftButton if down else Qt.NoButton, Qt.NoModifier)
    QApplication.sendEvent(w, e)


def drag(w, a, b):
    mouse(w, QEvent.MouseButtonPress, a)
    for k in (0.4, 0.8, 1.0):
        mouse(w, QEvent.MouseMove, a + (b - a) * k)
    mouse(w, QEvent.MouseButtonRelease, b, False)


src, music = make("Ma partie.mp4"), str(tmp / "zic.wav")
subprocess.run([ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=f=300:d=8", music], check=True)
img = QImage(80, 40, QImage.Format_RGB32)
img.fill(0xFF0000)
photo = str(tmp / "photo.png")
img.save(photo)
subs.Project(words=[subs.Word(t, i * 0.5 + 0.2, i * 0.5 + 0.6) for i, t in enumerate("un deux trois quatre".split())]).save(src)

# ---------- 1. Suppr agit sur ce qui est surligné
w = window(src)
w._seek(3.0)
w.split_here()
w._seek(0.5)
w.add_music(music)
check("musique ajoutée : seul bloc choisi", w.bar.sel_item == ("music", 0) and w.bar.sel_seg is None and w.bar.sel_cue == -1)
QTest.keyClick(w, Qt.Key_Delete)
check("Suppr enlève la musique, pas la vidéo", not w.project.music and not w.project.removed, (w.project.music, w.project.removed))
check("message avec Annuler", w.bubble.isVisible() and w.bubble.act.text() == "Annuler")
w.bubble._do()
check("Annuler remet la musique", len(w.project.music) == 1)
w._choose(cue=0)
n = len(w.project.cues())
QTest.keyClick(w, Qt.Key_Delete)
check("Suppr enlève la phrase choisie", len(w.project.cues()) == n - 1 and not w.project.removed)
w.undo()
w._choose(seg=(3.0, 6.0))
QTest.keyClick(w, Qt.Key_Delete)
check("Suppr enlève le morceau choisi", w.project.removed == [[3.0, 6.0]], w.project.removed)
QTest.keyClick(w, Qt.Key_Delete)
check("Suppr le remet", not w.project.removed)
row = w.bar._all_rows()
mouse(w.bar, QEvent.MouseButtonPress, QPointF(w.bar._x(1.0), row["v"].center().y()))
mouse(w.bar, QEvent.MouseButtonRelease, QPointF(w.bar._x(1.0), row["v"].center().y()), False)
check("clic sur la vidéo : la musique n'est plus choisie", w.bar.sel_item == ("", -1) and w.bar.sel_seg == (0.0, 3.0), w.bar.sel_seg)

# ---------- 2. Échap et fermeture
QTest.keyClick(w, Qt.Key_Escape)
check("Échap lâche le choix", not w.bar.has_choice())
QTest.keyClick(w, Qt.Key_Escape)
check("Échap ne ferme jamais", w.isVisible())
asked = []
w._confirm_close = lambda: asked.append(1) and False
w.export = object()
w.close()
check("fermer pendant un export : question", asked and w.isVisible())
w.export = None

# ---------- 3. format gardé, annulable
w._mode_changed("tiktok")
w.project.center = [0.25, 0.5]
w._step()
w.show_toggle.setChecked(False)
w.close()
spin()
w = window(src)
check("format, cadre et sous-titres retrouvés", (w.project.mode, w.project.center, w.project.show_subs, w.mode.value(),
                                                  w.show_toggle.isChecked()) == ("tiktok", [0.25, 0.5], False, "tiktok", False))
w._mode_changed("youtube")
w.undo()
check("Ctrl+Z remet le format", w.project.mode == "tiktok" and w.mode.value() == "tiktok")
w.show_toggle.setChecked(True)
check("cadre : la photo de l'aperçu est verticale", w.preview.out_size() == (1080, 1920))

# ---------- 4. montages récents
other = tmp / "ailleurs"
other.mkdir()
far = make("ailleurs/OBS.mp4", 2)
subs.Project(splits=[1.0]).save(far)
recents.touch(far)
got = [p for p, _t in recents.montages(str(tmp / "vide"))]
check("montages récents, même hors du dossier de Bobine", got[:2] == [os.path.normpath(far), os.path.normpath(src)], got)
check("un vieux montage du dossier est retrouvé", os.path.normpath(far) in [p for p, _t in recents.montages(str(other))])

# ---------- 5. aperçu = export
w._mode_changed("youtube")
r, W, H = w.preview.out_frame()
check("YouTube : cadre 16:9 en 1920", (W, H) == (1920, 1080) and abs(r.width() / r.height() - 16 / 9) < 0.01)
bars = QImage(256, 144, QImage.Format_RGB32)
for x in range(256):
    for y in range(144):
        bars.setPixel(x, y, 0xFF000000 | (x << 16) | ((y * 255 // 143) << 8) | (255 - x))
raw = str(tmp / "couleurs.png")
bars.save(raw)
for look in subs.LOOKS:
    out = str(tmp / "sortie.png")
    subprocess.run([ff, "-y", "-loglevel", "error", "-i", raw, "-vf", f"format=yuv444p,{subs.LOOKS[look][1]},format=rgb24",
                    "-frames:v", "1", out], check=True)
    want = QImage(out)
    if look != "blur":
        w.preview._lut(look)
        spin(lambda: w.preview._luts.get(look) is not None, 10)
    mine = w.preview._apply_look(bars, look, bars.height())
    gap = [abs(a - b) for x in range(8, 250, 16) for y in range(8, 140, 16)
           for a, b in zip(mine.pixelColor(x, y).getRgb()[:3], want.pixelColor(x, y).getRgb()[:3])]
    check(f"effet {look} : mêmes couleurs qu'à l'export", sum(gap) / len(gap) < 9, sum(gap) / len(gap))
keep = [(0.0, 2.0, 1.0), (2.0, 4.0, 1.0)]
check("fondu au noir dans l'aperçu", montage.trans_state(1.99, keep, {"2.000": "fade"})[0] == "black"
      and montage.trans_state(1.0, keep, {"2.000": "fade"})[0] is None)
m = {"len": 6.0, "vol": 0.5, "fade_in": True, "fade_out": True}
check("fondus de la musique", montage.music_gain(m, 0) == 0 and montage.music_gain(m, 3) == 0.5 and montage.music_gain(m, 6) == 0)
w.project.music = [{"path": music, "at": 0.0, "len": 4.0, "trim": 0.0, "vol": 0.5},
                   {"path": music, "at": 1.0, "len": 4.0, "trim": 0.0, "vol": 0.5}]
w.extras.sync(2.0, True)
check("deux musiques jouées ensemble", len(w.extras.players) == 2)
w.extras.sync(2.0, False)
w.project.music = []
w.extras.sync(2.0, False)
check("musiques enlevées : lecteurs fermés", not w.extras.players)

# ---------- 8. aimant
w._seek(0.0)
w.project.splits = [3.0]
w.project.fx = []
w.project.add_text(0.5, 1.5)
w.bar.refresh()
r = w.bar._item_row(w.bar._all_rows(), "text", 0, "t")
y = r.center().y()
px = w.bar._x(1) - w.bar._x(0)
drag(w.bar, QPointF(w.bar._x(1.0), y), QPointF(w.bar._x(1.0) + 1.5 * px - 5, y))
check("aimant : le bloc se colle à la coupe", abs(w.project.texts[0]["b"] - 3.0) < 0.002, w.project.texts[0])
w.snap_btn.setChecked(False)
drag(w.bar, QPointF(w.bar._x(2.5), y), QPointF(w.bar._x(2.5) - 5, y))
check("aimant coupé : déplacement libre", 0.01 < 3.0 - w.project.texts[0]["b"] < 0.1, w.project.texts[0])
w.project.texts[0].update(a=0.0, b=2.0)
w.project.add_text(1.0, 2.5)
w.bar.refresh()
check("deux textes en même temps : deux étages", {w.bar._lanes[("text", 0)], w.bar._lanes[("text", 1)]} == {0, 1})
del w.project.texts[1]

# ---------- 9. morceaux enlevés masqués
w.project.splits, w.project.removed = [2.0, 4.0], [[2.0, 4.0]]
w.bar.hide_cuts(True, animate=False)
check("morceau masqué : la timeline raccourcit", abs(w.bar.total() - 4.0) < 1e-6)
check("temps affiché et temps de la vidéo", all(abs(w.bar._src(w.bar._u(t)) - t) < 1e-6 for t in (0.0, 1.0, 1.99, 4.5, 5.9)))
w.bar.fit()
w.bar.grab()
w.bar.hide_cuts(False, animate=False)
check("morceau remontré", w.bar.total() == w.bar.duration)
w.project.splits, w.project.removed = [], []

# ---------- 10. gestes dans l'image
w._mode_changed("full")
w.project.texts[0].update(a=0.0, b=6.0, x=0.5, y=0.3)
w._seek(1.0)
w._pick_item("text", 0)
w.preview.grab()
box = w.preview._boxes[("text", 0)]
rect = w.preview.out_frame()[0]
drag(w.preview, box.center(), box.center() + QPointF(rect.width() * 0.2, rect.height() * 0.3))
t = w.project.texts[0]
check("texte glissé dans l'image", abs(t["x"] - 0.7) < 0.01 and abs(t["y"] - 0.6) < 0.01, t)
w.preview.grab()
box = w.preview._boxes[("text", 0)]
drag(w.preview, box.bottomRight(), box.center() + (box.bottomRight() - box.center()) * 1.5)
check("texte agrandi par un coin", abs(t["size"] - 1.5) < 0.06, t["size"])
w.add_media_file(photo)
w.preview.grab()
box = w.preview._boxes[("media", 0)]
drag(w.preview, box.center(), box.center() + QPointF(rect.width() * 0.1, 0))
check("photo glissée dans l'image", abs(w.project.media[0]["x"] - 0.6) < 0.01, w.project.media[0])
w.add_fx("zoom")
w.preview.grab()
box = w.preview._boxes[("fx", 0)]
check("zoom choisi : cadre à placer", abs(box.width() / w.preview._target().width() - 1 / w.project.fx[0]["scale"]) < 0.01)
drag(w.preview, box.center(), box.center() + QPointF(-1000, 0))
check("cadre du zoom : reste dans l'image", abs(w.project.fx[0]["x"] - 0.5 / w.project.fx[0]["scale"]) < 0.01, w.project.fx[0])

# ---------- 12. clavier
w.deselect()
w._seek(1.0)
for _ in range(3):
    QTest.keyClick(w, Qt.Key_Right)
check("flèche droite : une image", abs(w.bar.pos - 1.1) < 0.004, w.bar.pos)
QTest.keyClick(w, Qt.Key_Left)
check("flèche gauche : une image", abs(w.bar.pos - 32 / 30) < 0.004, w.bar.pos)
QTest.keyClick(w, Qt.Key_End)
check("Fin", w.bar.pos > 5.9, w.bar.pos)
QTest.keyClick(w, Qt.Key_Home)
check("Début", w.bar.pos == 0)
w._pick_item("text", 0)
w.project.texts[0].update(a=0.0, b=1.0)
QTest.keyClick(w, Qt.Key_D, Qt.ControlModifier)
check("Ctrl+D : copie juste après", len(w.project.texts) == 2 and w.project.texts[1]["a"] == 1.0 and w.bar.sel_item == ("text", 1))
w.undo()
check("Ctrl+Z enlève la copie", len(w.project.texts) == 1)
w.size_sl.setFocus(Qt.TabFocusReason)
pos, v = w.bar.pos, w.size_sl.value()
w._show_tab("style")
w.deselect()
w.size_sl.setFocus(Qt.TabFocusReason)
QTest.keyClick(w.size_sl, Qt.Key_Right)
check("flèche sur un curseur : le curseur bouge, pas la vidéo", w.size_sl.value() == v + 1 and w.bar.pos == pos, (w.size_sl.value(), w.bar.pos))
w.setFocus()

# ---------- 14. messages
w.project.splits = []
w.add_transition()
check("transition sans coupe : message près du bouton", w.bubble.isVisible() and "Coupe d'abord" in w.bubble.text.text())

# ---------- 16. grille de styles
w.styles.tiles["pop"].click()
check("un clic sur un modèle l'applique", w.project.style == "pop")

# ---------- 22. noms pour les lecteurs d'écran
from PySide6.QtWidgets import QAbstractButton, QAbstractSlider
nameless = [x for x in w.findChildren(QAbstractButton) + w.findChildren(QAbstractSlider) if not x.isHidden()
            and type(x).__name__ not in ("QScrollBar",) and not (x.accessibleName() or getattr(x, "text", str)())]
check("tous les boutons ont un nom", not nameless, [(type(x).__name__, x.toolTip()) for x in nameless])

# ---------- 11. export
w.project.fx, w.project.media, w.project.texts, w.project.trans = [], [], [], {}
w._mode_changed("tiktok")
w.start_export()
d = w.dialog
d.name.setText("Mon: clip?")
d.folder = str(tmp / "ailleurs")
d.quality.set_value("light")
d.srt.setChecked(True)
d._start()
spin(lambda: w.export is None, 60)
out = tmp / "ailleurs" / "Mon clip.mp4"
check("export : nom et dossier choisis", out.exists() and montage.video_size(str(out)) == (1080, 1920), w.last)
check("export : durée", out.exists() and abs(media_duration(str(out)) - 6.0) < 0.2)
check("export : sous-titres à part", (tmp / "ailleurs" / "Mon clip.srt").exists())
check("export : boutons de fin", d.see_btn.isVisible() and d.folder_btn.isVisible() and "prête" in d.end_title.text())
check("export noté", recents.is_export(str(out)))
d.close()
w.close()
spin()

# ---------- 4 et 20. accueil
from bobine.history import list_entries
from bobine.ui.pages import HistoryPage
cfg = Config()
cfg.set("folder", str(tmp))
page = HistoryPage(cfg)
page.resize(900, 700)
page.show()
spin()
check("accueil : montages récents d'abord", len(page.sections[0][1]) >= 2 and page.sections[0][1][0].entry.path == os.path.normpath(src),
      [c.entry.path for c in page.sections[0][1]])
opened = []
page.montage_requested.connect(opened.append)
QTest.mouseClick(page.sections[0][1][0].thumb, Qt.LeftButton, pos=QPoint(20, 20))
check("un clic ouvre le montage", opened == [os.path.normpath(src)], opened)
entry = page.cards[os.path.normpath(far)].entry
page._delete(entry)
check("corbeille : disparaît tout de suite, encore là sur le disque", entry.path not in page.cards and os.path.exists(far))
page.bubble._do()
check("corbeille : Annuler la garde", entry.path in page.cards and os.path.exists(far))
page.close()

print("\n" + ("tout est bon" if not bad else f"{len(bad)} échec(s) : " + " · ".join(bad)))
sys.stdout.flush()
os._exit(1 if bad else 0)
