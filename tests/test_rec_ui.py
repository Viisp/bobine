"""Enregistrement vidéo, interface : zone à ratio imposé, page Enregistrer, raccourcis, barre d'arrêt, historique des vidéos.
Données temporaires. (La fenêtre exclue de la capture est testée à part : probe_affinity.py.)"""
import ctypes
import os
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_QPA_FONTDIR"] = "C:/Windows/Fonts"
tmp = Path(tempfile.mkdtemp(prefix="cadre-recui-"))
os.environ["APPDATA"] = str(tmp)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QPoint, QRect, Qt, QThreadPool
from PySide6.QtGui import QColor, QGuiApplication, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from bobine import history, recorder
from bobine.config import Config
from bobine.hotkey import Hotkey
from bobine.ui.overlay import Overlay
from bobine.ui.pages import HotkeyButton, RecordPage, SettingsPage, Shot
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


# ---------- réglages par défaut ----------

# ---------- zone à filmer à ratio imposé ----------
bg = QPixmap(1600, 900)
bg.fill(QColor("#304050"))
virt = QRect(-400, 0, 1600, 900)


def zone(ratio, a, b, steps=5):
    o = Overlay(bg, virt, 1.0, [], cfg, mode="record", ratio=ratio)
    o.present()
    app.processEvents()
    QTest.mousePress(o, Qt.LeftButton, Qt.NoModifier, QPoint(*a))
    for i in range(1, steps + 1):
        QTest.mouseMove(o, QPoint(a[0] + (b[0] - a[0]) * i // steps, a[1] + (b[1] - a[1]) * i // steps))
    QTest.mouseRelease(o, Qt.LeftButton, Qt.NoModifier, QPoint(*b))
    app.processEvents()
    return o


for ratio, a, b in (((16, 9), (200, 100), (800, 500)), ((16, 9), (800, 500), (200, 100)), ((9, 16), (300, 100), (900, 500)),
                    ((1, 1), (300, 300), (700, 650)), ((4, 3), (300, 300), (900, 700))):
    o = zone(ratio, a, b)
    r = o.sel
    got = r.width() / r.height()
    check(f"ratio {ratio[0]}:{ratio[1]} respecté en glissant de {a} à {b}", abs(got - ratio[0] / ratio[1]) < 0.02 * ratio[0] / ratio[1], f"{r.width()}x{r.height()} = {got:.3f}")
    o.finish("cancel")

o = zone((16, 9), (200, 100), (200 + 800, 100 + 600))
tl = o.sel.topLeft()
check("ratio imposé : seuls les 4 coins redimensionnent", sorted(o._handle_points()) == ["bl", "br", "tl", "tr"], sorted(o._handle_points()))
h = o._handle_points()["br"]
QTest.mousePress(o, Qt.LeftButton, Qt.NoModifier, h)
QTest.mouseMove(o, h + QPoint(60, 10))
QTest.mouseRelease(o, Qt.LeftButton, Qt.NoModifier, h + QPoint(60, 10))
r = o.sel
check("ratio imposé : le redimensionnement par un coin garde le format", abs(r.width() / r.height() - 16 / 9) < 0.03 and r.topLeft() == tl, f"{r.width()}x{r.height()}")
check("zone à filmer : barre de confirmation, pas d'outils d'annotation", o.confirm_bar.isVisible() and not o.tools_bar.isVisible() and not o.action_bar.isVisible())
got = []
o.finished.connect(lambda a, i: got.append((a, i)))
QTest.keyClick(o, Qt.Key_C, Qt.ControlModifier)
check("zone à filmer : Ctrl+C est ignoré", not got and not o.closed)
QTest.keyClick(o, Qt.Key_Return)
check("Entrée : démarre avec la zone en coordonnées du bureau", got and got[0][0] == "record" and got[0][1][0] == o.sel.translated(virt.topLeft()) and got[0][1][1] == 1.0,
      got[0][1][0] if got else None)
o = zone(None, (100, 100), (500, 400))
got = []
o.finished.connect(lambda a, i: got.append(a))
QTest.keyClick(o, Qt.Key_Escape)
check("zone libre : Échap annule", got == ["cancel"], got)

# ---------- page Enregistrer ----------
page = RecordPage(cfg)
page.show()
app.processEvents()
page._set_target("screen")
check("source « Écran » : la liste des écrans apparaît", page.screen_sel.isVisibleTo(page) and not page.window_sel.isVisibleTo(page))
page._set_target("window")
check("source « Fenêtre » : la liste des fenêtres apparaît", page.window_sel.isVisibleTo(page) and not page.screen_sel.isVisibleTo(page))
page._set_target("zone")
check("source « Zone » : aucune liste", not page.screen_sel.isVisibleTo(page) and not page.window_sel.isVisibleTo(page))
page._set_target("screen")
if page.screen_sel.findData("all") >= 0:
    page.screen_sel.setCurrentIndex(page.screen_sel.findData("all"))
    check("« Tous les écrans » dans la liste des écrans", cfg["rec_target"] == "all")
    page.screen_sel.setCurrentIndex(0)
    check("retour à un seul écran", cfg["rec_target"] == "screen" and cfg["rec_screen"] == 0)
page.ratio.set_value("9:16")
page.ratio.changed.emit("9:16")
check("format de zone mémorisé", Config()["rec_ratio"] == "9:16")
check("la liste des écrans est remplie", page.screen_sel.count() >= 1, page.screen_sel.itemText(0))

# ---------- deux raccourcis globaux ----------
u = ctypes.windll.user32
a, b = Hotkey(app, lambda: None, 0xAA01), Hotkey(app, lambda: None, 0xAA02)
check("deux raccourcis différents coexistent", a.register(0x87, 0) and b.register(0x86, 0))
check("même combinaison sur le second : refusée", not b.register(0x87, 0))
a.unregister()
b.unregister()
check("raccourcis relâchés", u.RegisterHotKey(None, 0xAA03, 0, 0x87) and u.UnregisterHotKey(None, 0xAA03))

settings = SettingsPage(cfg)
got = []
settings.rec_hotkey_changed.connect(lambda vk, m: got.append((vk, m)))
settings.rec_hk_btn._arm()
from PySide6.QtCore import QEvent
from PySide6.QtGui import QKeyEvent
app.sendEvent(settings.rec_hk_btn, QKeyEvent(QEvent.KeyPress, Qt.Key_F, Qt.ControlModifier | Qt.ShiftModifier, 0, 0x46, 0))
check("réglages : second raccourci modifiable", got == [(0x46, 0x6)], got)
settings.rec_hotkey_result(False, "Ctrl + Maj + F")
check("réglages : conflit expliqué, ancien raccourci conservé", "déjà utilisé" in settings.rec_hk_row.desc.text() and "conservé" in settings.rec_hk_row.desc.text())
settings.set_encoder("h264_nvenc")
check("réglages : l'encodeur est gardé sans ligne affichée", settings.encoder == "h264_nvenc")
isinstance(settings.rec_hk_btn, HotkeyButton)

# ---------- barre d'arrêt ----------
check("minuteur : 5 s -> 00:05", RecordBar.fmt(5) == "00:05" and RecordBar.fmt(125) == "02:05" and RecordBar.fmt(3725) == "1:02:05")
t = [0.0]
bar = RecordBar(lambda: t[0])
bar.show()
t[0] = 7.2
bar._tick()
check("barre : affiche le temps écoulé", bar.time.text() == "00:07", bar.time.text())
bar.set_finishing()
check("barre : « Fin… » pendant la finalisation, bouton désactivé", bar.time.text() == "Fin…" and not bar.stop.isEnabled())
bar.place(QRect(100, 100, 400, 300))
screen = QGuiApplication.primaryScreen().geometry()
check("barre : placée dans l'écran", screen.contains(bar.geometry()), bar.geometry())
bar.place(screen)
check("zone = écran entier : la barre reste dans l'écran", screen.contains(bar.geometry()), bar.geometry())
bar.hide()

# ---------- historique : les vidéos ----------
ff = recorder.ffmpeg_path()
folder = tmp / "caps"
folder.mkdir()
vid = folder / "Capture 2026-12-06 17-00-00.mp4"
subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=10:duration=2",
                "-pix_fmt", "yuv420p", str(vid)], check=True, creationflags=0x08000000)
entries = history.list_entries(str(folder))
check("historique : les vidéos MP4 sont listées", [e.name for e in entries] == [vid.name] and history.is_video(entries[0].path))
sig = history.new_signals()
loaded = []
sig.done.connect(lambda path, im: loaded.append((path, im)))
QThreadPool.globalInstance().start(history.ThumbJob(entries[0], sig))
QThreadPool.globalInstance().waitForDone(20000)
app.processEvents()
im = loaded[0][1] if loaded else None
check("historique : miniature de la vidéo créée", im is not None and not im.isNull() and im.width() <= history.THUMB_W, im.size() if im else None)
c = QColor(im.pixel(im.width() // 2, im.height() // 2)) if im else None
check("historique : bouton lecture dessiné au centre (disque sombre)", c is not None and c.red() > 180, c.name() if c else None)
check("durée lue dans la vidéo", 1.5 <= (recorder.media_duration(str(vid)) or 0) <= 2.6, recorder.media_duration(str(vid)))
shot = Shot(entries[0], lambda e: None)
shot._copy()
urls = QGuiApplication.clipboard().mimeData().urls()
check("copier une vidéo = copier le fichier (collable dans une conversation)", len(urls) == 1 and urls[0].toLocalFile().endswith(vid.name), [u.toLocalFile() for u in urls])

failed = results.count(False)
print(f"\n{len(results) - failed}/{len(results)} vérifications OK")
sys.exit(1 if failed else 0)
