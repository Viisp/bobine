"""À LANCER QUAND LE PC EST LIBRE : simule le clavier (Maj + Insert deux fois, aucune souris) pour filmer l'écran principal 3 secondes
avec l'application réelle (données temporaires), puis vérifie le fichier MP4.
Usage : python tests/e2e_video.py [chemin vers Cadre.exe] [--zone 9:16]   (--zone : filme une zone au format donné, dessinée à la souris)"""
import ctypes
import io
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageGrab, ImageStat

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from bobine import recorder  # noqa: E402


def _autre_instance_ouverte():
    out = subprocess.run(["powershell", "-NoProfile", "-Command", "@(Get-Process Cadre -ErrorAction SilentlyContinue).Count"],
                         capture_output=True, text=True).stdout.strip()
    return out not in ("", "0")


if _autre_instance_ouverte():
    sys.exit("Une instance de Cadre est déjà ouverte : quitte-la (icône près de l'horloge, Quitter) puis relance ce test.")

ZONE = sys.argv[sys.argv.index("--zone") + 1] if "--zone" in sys.argv else None
EXE = [a for i, a in enumerate(sys.argv[1:], 1) if a.lower().endswith(".exe")]
tmp = Path(tempfile.mkdtemp(prefix="cadre-e2evid-"))
(tmp / "Cadre").mkdir()
(tmp / "Cadre" / "config.json").write_text(json.dumps({"folder": str(tmp / "caps"), "rec_target": "zone" if ZONE else "screen", "rec_screen": 0, "rec_ratio": ZONE or "free"}), encoding="utf-8")
cmd = [EXE[0], "--hidden"] if EXE else [str(ROOT / ".venv" / "Scripts" / "pythonw.exe"), str(ROOT / "main.py"), "--hidden"]
proc = subprocess.Popen(cmd, env={**os.environ, "APPDATA": str(tmp)}, cwd=str(ROOT))
log = tmp / "Cadre" / "cadre.log"
u = ctypes.windll.user32
u.SetProcessDPIAware()


def logtext():
    return log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""


def wait_for(text, secs):
    end = time.time() + secs
    while time.time() < end:
        if text in logtext():
            return True
        time.sleep(0.2)
    return False


def maj_insert():
    u.keybd_event(0x10, 0, 0, 0)        # Maj
    time.sleep(0.05)
    u.keybd_event(0x2D, 0, 1, 0)        # Insert (touche étendue)
    time.sleep(0.05)
    u.keybd_event(0x2D, 0, 3, 0)
    u.keybd_event(0x10, 0, 2, 0)


ok = True
try:
    ready = wait_for("raccourci vidéo", 30)
    print(f"1. l'app est prête, raccourci vidéo enregistré : {'raccourci vidéo Maj + Insert : enregistré' in logtext()}")
    ok &= "raccourci vidéo Maj + Insert : enregistré" in logtext() and ready
    before = ImageGrab.grab(bbox=(0, 0, 1920, 1080), all_screens=True)
    time.sleep(0.5)
    maj_insert()
    if ZONE:                                      # l'écran de choix de zone s'ouvre : on dessine la zone à la souris, puis Entrée
        time.sleep(2)
        x0, y0, x1, y1 = 500, 200, 900, 900
        u.SetCursorPos(x0, y0)
        time.sleep(0.2)
        u.mouse_event(0x2, 0, 0, 0, 0)
        for i in range(1, 11):
            u.SetCursorPos(x0 + (x1 - x0) * i // 10, y0 + (y1 - y0) * i // 10)
            time.sleep(0.05)
        u.mouse_event(0x4, 0, 0, 0, 0)
        time.sleep(0.6)
        u.keybd_event(0x0D, 0, 0, 0)
        u.keybd_event(0x0D, 0, 2, 0)
    started = wait_for("enregistrement :", 8)
    print(f"2. Maj + Insert démarre l'enregistrement : {started}")
    ok &= started
    time.sleep(3.5)
    maj_insert()
    done = wait_for("enregistrement terminé", 20)
    print(f"3. Maj + Insert l'arrête et le fichier est finalisé : {done}")
    ok &= done
    files = list((tmp / "caps").glob("*.mp4"))
    print(f"4. fichier MP4 dans l'historique : {len(files)}")
    ok &= len(files) == 1
    if files:
        f = files[0]
        dur = recorder.media_duration(str(f))
        frame = recorder.video_frame(str(f), 1.5)
        im = Image.open(io.BytesIO(frame)) if frame else None
        lum = lambda x: sum(ImageStat.Stat(x.convert("L")).mean)  # noqa: E731
        want = f"format {ZONE}" if ZONE else "1920x1080"
        print(f"5. durée {dur:.1f} s (attendu 3 à 6) | taille image {im.size if im else None} (attendu {want}) | {f.stat().st_size // 1024} Ko")
        if ZONE and im is not None:
            rw, rh = (int(v) for v in ZONE.split(":"))
            ok &= abs(im.size[0] / im.size[1] - rw / rh) < 0.02 * rw / rh
            ok &= bool(dur) and 3 <= dur <= 6
        else:
            ok &= bool(dur) and 3 <= dur <= 6 and im is not None and im.size == (1920, 1080)
        if im is not None:
            if not ZONE:
                print(f"6. la vidéo montre bien l'écran : luminosité {lum(im):.0f} contre {lum(before):.0f} à l'écran")
                ok &= abs(lum(im) - lum(before)) < 0.4 * max(lum(before), 10)
    still = subprocess.run(["powershell", "-NoProfile", "-Command", "@(Get-Process ffmpeg -ErrorAction SilentlyContinue | ? { $_.Path -match 'Cadre|cadre|bin' }).Count"],
                           capture_output=True, text=True).stdout.strip()
    print(f"7. aucun ffmpeg de Cadre ne tourne encore : {still in ('', '0')}")
    ok &= still in ("", "0")
finally:
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
print("journal :", " | ".join(l[20:] for l in logtext().splitlines()[-6:]).encode("ascii", "replace").decode())
print("dossier de test :", tmp)
print("RÉSULTAT :", "OK" if ok else "ÉCHEC")
sys.exit(0 if ok else 1)
