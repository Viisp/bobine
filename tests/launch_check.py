"""Lancement visible de l'exécutable (sans simuler souris ni clavier) : l'app doit rester ouverte, avec sa fenêtre et un journal sans erreur.
Usage : python tests/launch_check.py [chemin/vers/Cadre.exe]"""
import ctypes
import os
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _autre_instance_ouverte():
    """Cadre ne tolère qu'une instance : si la tienne tourne, le test s'effacerait devant elle et mentirait."""
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "@(Get-Process Cadre -ErrorAction SilentlyContinue).Count"], capture_output=True, text=True).stdout.strip()
    return out not in ("", "0")


if _autre_instance_ouverte():
    sys.exit("Une instance de Cadre est déjà ouverte : quitte-la (icône près de l'horloge, Quitter) puis relance ce test.")
tmp = Path(tempfile.mkdtemp(prefix="cadre-launch-"))
(tmp / "Cadre").mkdir()
cmd = [sys.argv[1]] if len(sys.argv) > 1 else [str(ROOT / ".venv" / "Scripts" / "pythonw.exe"), str(ROOT / "main.py")]
proc = subprocess.Popen(cmd, env={**os.environ, "APPDATA": str(tmp)}, cwd=str(ROOT))
u = ctypes.windll.user32
found = []
ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def visit(h, _):
    buf = ctypes.create_unicode_buffer(64)
    u.GetWindowTextW(h, buf, 64)
    if buf.value == "Cadre" and u.IsWindowVisible(h):
        found.append(h)
    return True


time.sleep(6)
u.EnumWindows(ENUM(visit), 0)
alive = proc.poll() is None
log = (tmp / "Cadre" / "cadre.log").read_text(encoding="utf-8", errors="replace") if (tmp / "Cadre" / "cadre.log").exists() else ""
subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
ok = alive and bool(found) and "ERREUR" not in log
print(f"processus vivant : {alive} | fenêtre « Cadre » visible : {bool(found)} | erreur au journal : {'ERREUR' in log}")
print("RÉSULTAT :", "OK" if ok else "ÉCHEC")
sys.exit(0 if ok else 1)
