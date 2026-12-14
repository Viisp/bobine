"""Mini montage, hors écran : calcul du cadre 9:16, export coupé (copie et réencodage), export TikTok, fenêtre. Données temporaires."""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="cadre-test-")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication

from bobine.montage import Export, crop_box, out_path, parse_size, video_size
from bobine.recorder import ffmpeg_path, media_duration

app = QApplication([])

# cadre 9:16
assert crop_box(1920, 1080) == (656, 0, 608, 1080), crop_box(1920, 1080)
assert crop_box(1920, 1080, 0.0) == (0, 0, 608, 1080)
assert crop_box(1920, 1080, 1.0) == (1312, 0, 608, 1080)
assert crop_box(1080, 1920) == (0, 0, 1080, 1920)
x, y, w, h = crop_box(800, 2000, 0.5, 0.0)
assert (x, y, w) == (0, 0, 800) and h == 1422, (x, y, w, h)
assert parse_size("Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p(tv, bt709, progressive), 2560x1440 [SAR 1:1 DAR 16:9]") == (2560, 1440)

ff = ffmpeg_path()
assert ff, "ffmpeg introuvable"
tmp = Path(tempfile.mkdtemp(prefix="cadre-montage-"))
src = str(tmp / "Capture test.mp4")
subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=6", "-f", "lavfi",
                "-i", "sine=f=440:d=6", "-c:v", "libx264", "-g", "60", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", src], check=True)
assert video_size(src) == (1280, 720)


def run(exp):
    res = {}
    exp.done.connect(lambda p: res.setdefault("ok", p))
    exp.failed.connect(lambda m: res.setdefault("err", m))
    exp.run()
    t0 = time.time()
    while not res and time.time() - t0 < 60:
        app.processEvents()
        time.sleep(0.02)
    assert "ok" in res, res
    return res["ok"]


from bobine import subs

a = run(Export(src, [(0.0, 3.0)]))                 # début à zéro : copie
assert a.endswith("(coupé).mp4") and abs(media_duration(a) - 3.0) < 0.3, media_duration(a)
b = run(Export(src, [(1.5, 4.0)]))                 # vrai début coupé : réencodage précis
assert b.endswith("(coupé 2).mp4") and abs(media_duration(b) - 2.5) < 0.15, media_duration(b)
c = run(Export(src, [(1.0, 3.0)], crop_box(1280, 720, 0.2)))
assert c.endswith("(TikTok).mp4") and video_size(c) == (1080, 1920) and abs(media_duration(c) - 2.0) < 0.15
assert out_path(src, "TikTok").endswith("(TikTok 2).mp4")

# ciseau : deux morceaux enlevés au milieu + sous-titres incrustés
pr = subs.Project(words=[subs.Word("Bonjour", 0.2, 0.6), subs.Word("tout", 0.7, 1.0), subs.Word("le", 1.0, 1.1),
                         subs.Word("monde.", 1.1, 1.6), subs.Word("Fin", 4.5, 5.0)])
pr.split(2.0, 6.0); pr.split(4.0, 6.0); pr.split(5.5, 6.0)
segs = pr.segments(6.0)
pr.toggle(*segs[1][:2]); pr.toggle(*segs[3][:2])
assert pr.keep(6.0) == [(0.0, 2.0), (4.0, 5.5)], pr.keep(6.0)
assert subs.pieces(4.5, 5.0, pr.keep(6.0)) == [(2.5, 3.0)]
for style in subs.STYLES:
    pr.style = style
    ass = subs.to_ass(pr, 1080, 1920, subs.qt_measure, pr.keep(6.0))
    assert "bonjour" in ass.lower() and "fin" in ass.lower()
pr.style = "documentary"
d = run(Export(src, pr.keep(6.0), crop_box(1280, 720), ass, subs.FONTS))
assert d.endswith("(TikTok 2).mp4") and abs(media_duration(d) - 3.5) < 0.2, media_duration(d)
srt = subs.to_srt(pr, pr.keep(6.0))
assert "00:00:02,500 --> 00:00:03,300" in srt and "Bonjour tout le monde." in srt, srt
# corrections : même nombre de mots -> même moments ; sinon répartition
cue = pr.cues()[0]
pr.set_text(cue, "Bonsoir tout le monde.")
assert pr.words[0].t == "Bonsoir" and pr.words[0].s == 0.2
pr.set_text(pr.cues()[0], "Salut")
assert [w.t for w in pr.words] == ["Salut", "Fin"]
pr.save(src); assert subs.Project.load(src).removed == pr.removed

# fenêtre : se construit, mode TikTok, ciseau
from bobine.ui.montage import MontageWindow
from bobine.ui.theme import QSS
app.setStyleSheet(QSS)
win = MontageWindow(src)
win.show()
t0 = time.time()
while not win.bar.duration and time.time() - t0 < 10:
    app.processEvents()
    time.sleep(0.02)
print("durée lue par le lecteur :", win.bar.duration)
assert win.list.count() == len(pr.cues())
win.mode.changed.emit("tiktok")
assert win.preview.tiktok and win.export_btn.text() == "Exporter pour TikTok"
win._seek(4.6)
for _ in range(30):
    app.processEvents()
    time.sleep(0.02)
win.grab().save(str(tmp / "montage.png"))
win.close()
print("OK", tmp)

# « Appliquer à tous »
pr = subs.Project(words=[subs.Word(t, i, i + 0.5) for i, t in enumerate(["Mbape,", "a", "marqué.", "mbape!", "oui"])])
assert pr.count("Mbape", {0}) == 1
assert pr.replace_all("Mbape", "Mbappé") == 2 and [w.t for w in pr.words][:4] == ["Mbappé,", "a", "marqué.", "Mbappé!"]
print("OK remplacer partout")

# Ctrl+Z
win = MontageWindow(src)
n0 = len(win.project.words)
win.project.add(1.0, "Nouveau"); win._touched(); win._last_push = 0
win.project.split(2.5, 6.0); win._touched()
win.undo(); assert 2.5 not in win.project.splits and len(win.project.words) == n0 + 1
win.undo(); assert len(win.project.words) == n0
win.redo(); assert len(win.project.words) == n0 + 1
win.close()
print("OK annuler")

# réglages par phrase (Appliquer à toutes décoché)
pr = subs.Project(words=[subs.Word(t, i * 0.4, i * 0.4 + 0.3) for i, t in enumerate("un deux trois. quatre cinq six.".split())])
c = pr.cues()
pr.set_cue(c[1], "style", "documentary"); pr.set_cue(c[1], "size", 1.4)
c = pr.cues()
assert pr.cue_view(c[-1]).style == "documentary" and pr.cue_view(c[0]).style == "rob-run"
ass = subs.to_ass(pr, 1080, 1920, subs.qt_measure, [(0, 3)])
assert "\\p1" in ass                                   # boîte du style documentaire pour la 2e phrase seulement
pr.set_all("style", "underlined")
assert all(not w.o or "style" not in w.o for w in pr.words) and pr.cue_view(pr.cues()[-1]).size == 1.4
pr.save(src); assert subs.Project.load(src).words[-1].o == {"size": 1.4}
win = MontageWindow(src)
win.all_toggle.setChecked(False); win.bar.sel_cue = 0; win.size_sl.setValue(120)
assert win.project.cue_view(win.project.cues()[0]).size == 1.2 and win.project.size == 1.0
win.close()
print("OK par phrase")

# nouveaux styles, polices, émojis incrustés
pr = subs.Project(words=[subs.Word("Gagner", 0.2, 0.6), subs.Word("de", 0.6, 0.7), subs.Word("l'argent", 0.7, 1.2),
                         subs.Word("voiture", 4.2, 4.8)], style="pop")
keep = [(0.0, 2.0), (4.0, 5.5)]
for st in ("pop", "box", "neon"):
    for font in ("", "anton", "bebas", "bangers", "poppins"):
        pr.style, pr.font = st, font
        assert "Gagner" in subs.to_ass(pr, 1080, 1920, subs.qt_measure, keep).replace("GAGNER", "Gagner")
pr.style, pr.font = "pop", ""
items = subs.emoji_items(pr, 1080, 1920, subs.qt_measure)
assert len(items) == 2 and all(Path(i[0]).exists() for i in items), items
ov = [(png, x, y, s, a, b) for png, x, y, s, a0, b0 in items for a, b in subs.pieces(a0, b0, keep)]
e = run(Export(src, keep, crop_box(1280, 720), subs.to_ass(pr, 1080, 1920, subs.qt_measure, keep), subs.FONTS,
               overlays=ov))
assert video_size(e) == (1080, 1920) and abs(media_duration(e) - 3.5) < 0.2, media_duration(e)
e1 = run(Export(src, [(1.0, 3.0)], None, None, None, overlays=ov[:1]))
assert abs(media_duration(e1) - 2.0) < 0.2
print("OK styles + émojis")

# Entrée pendant la correction : la phrase est coupée en deux
from bobine import subs as _s
_pr = _s.Project(words=[_s.Word("braquage", 0.0, 0.4), _s.Word("je", 0.4, 0.6), _s.Word("pars", 0.6, 0.9)])
_pr.style = "documentary"
_n = len(_pr.cues())
_pr.set_text(_pr.cues()[0], "braquage\nje pars")
assert len(_pr.cues()) == _n + 1, (_n, [c.words for c in _pr.cues()])
_pr = _s.Project(words=[_s.Word(t, i * 0.3, i * 0.3 + 0.25) for i, t in enumerate("braquage je pars vite ici".split())])
_pr.style = "documentary"
_c = _pr.cues()[0]
_pr.set_text(_c, " ".join(_pr.words[i].t for i in _c.words[:1]) + "\n" + " ".join(_pr.words[i].t for i in _c.words[1:2]))
assert [len(c.words) for c in _pr.cues()][:2] == [1, 1], [c.words for c in _pr.cues()]
assert all("key" not in v for v in _s.STYLES.values())
print("OK Entrée coupe la phrase / une couleur par modèle")
