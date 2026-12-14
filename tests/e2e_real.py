"""À LANCER SEULEMENT QUAND LE PC EST LIBRE (pas de jeu ni d'enregistrement en cours) : il simule la souris et le clavier.
Test réel sur le bureau : lance Cadre (données temporaires), Insert, glisser à la souris, Ctrl+C, lecture du presse-papiers.
Déplace brièvement la vraie souris. Usage : python tests/e2e_real.py"""
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PIL import ImageChops, ImageGrab, ImageStat

ROOT = Path(__file__).resolve().parent.parent


def _autre_instance_ouverte():
    """Cadre ne tolère qu'une instance : si la tienne tourne, le test s'effacerait devant elle et mentirait."""
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "@(Get-Process Cadre -ErrorAction SilentlyContinue).Count"], capture_output=True, text=True).stdout.strip()
    return out not in ("", "0")


if _autre_instance_ouverte():
    sys.exit("Une instance de Cadre est déjà ouverte : quitte-la (icône près de l'horloge, Quitter) puis relance ce test.")
tmp = Path(tempfile.mkdtemp(prefix="cadre-e2e-"))
(tmp / "Cadre").mkdir()
(tmp / "Cadre" / "config.json").write_text(json.dumps({"folder": str(tmp / "caps")}), encoding="utf-8")
env = {**os.environ, "APPDATA": str(tmp)}

u = ctypes.windll.user32
u.SetProcessDPIAware()
KEYUP = 2


def key(vk, up=False):
    u.keybd_event(vk, 0, KEYUP if up else 0, 0)


def tap(vk):
    key(vk)
    time.sleep(0.05)
    key(vk, up=True)


def brightness(img):
    return sum(ImageStat.Stat(img.convert("L")).mean)


def change(a, b):
    """Écart moyen entre deux captures d'écran (0 = identiques)."""
    return sum(ImageStat.Stat(ImageChops.difference(a.convert("L"), b.convert("L"))).mean)


if len(sys.argv) > 1:                          # python tests/e2e_real.py chemin\vers\Cadre.exe : teste l'exécutable fabriqué
    cmd = [sys.argv[1], "--hidden"]
else:
    cmd = [str(ROOT / ".venv" / "Scripts" / "pythonw.exe"), str(ROOT / "main.py"), "--hidden"]
proc = subprocess.Popen(cmd, env=env, cwd=str(ROOT))
ok = True
try:
    time.sleep(5)
    before = ImageGrab.grab(all_screens=True)
    tap(0x2D)                                  # Insert
    time.sleep(2)
    after = ImageGrab.grab(all_screens=True)
    after.save(tmp / "overlay.png")
    d = change(before, after)
    print(f"1. Insert ouvre l'écran de capture : l'écran a changé (écart moyen {d:.2f}, attendu > 0,3 : {d > 0.3})")
    ok &= d > 0.3

    x0, y0, x1, y1 = 500, 300, 900, 600
    u.SetCursorPos(x0, y0)
    time.sleep(0.2)
    u.mouse_event(0x2, 0, 0, 0, 0)             # bouton gauche enfoncé
    for i in range(1, 11):
        u.SetCursorPos(x0 + (x1 - x0) * i // 10, y0 + (y1 - y0) * i // 10)
        time.sleep(0.05)
    u.mouse_event(0x4, 0, 0, 0, 0)             # relâché
    time.sleep(0.8)
    ImageGrab.grab(all_screens=True).save(tmp / "selection.png")

    key(0x11)                                   # Ctrl+C
    tap(0x43)
    key(0x11, up=True)
    time.sleep(1.5)
    clip = ImageGrab.grabclipboard()
    size = clip.size if hasattr(clip, "size") else None
    print(f"2. Ctrl+C copie la zone : presse-papiers = {size} (attendu environ 401 x 301)")
    ok &= bool(size) and abs(size[0] - 401) <= 3 and abs(size[1] - 301) <= 3
    if size:
        clip.save(tmp / "presse-papiers.png")

    caps = list((tmp / "caps").glob("*.png")) if (tmp / "caps").exists() else []
    print(f"3. historique : {len(caps)} fichier(s) enregistré(s) automatiquement")
    ok &= len(caps) == 1
    final = ImageGrab.grab(all_screens=True)
    d2 = change(before, final)
    print(f"4. l'écran de capture s'est refermé : écart avec l'écran d'origine {d2:.2f} (attendu < 0,3 : {d2 < 0.3})")
    ok &= d2 < 0.3
finally:
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
print("dossier de test :", tmp)
print("RÉSULTAT :", "OK" if ok else "ÉCHEC")
sys.exit(0 if ok else 1)
