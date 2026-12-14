"""Cadre fermé brutalement pendant un enregistrement : ffmpeg doit s'arrêter avec lui, et la vidéo rester lisible.
Un petit programme enfant démarre un vrai enregistrement d'une zone puis est tué net. Fichiers temporaires."""
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from bobine import recorder

results = []


def check(name, cond, info=""):
    results.append(bool(cond))
    print(("OK   " if cond else "ÉCHEC"), name, info)


tmp = Path(tempfile.mkdtemp(prefix="cadre-orphan-"))
out = tmp / "v.mp4"
child = f"""
import os, sys, time
os.environ["QT_QPA_PLATFORM"] = "offscreen"; os.environ["APPDATA"] = r"{tmp}"
sys.path.insert(0, r"{ROOT}")
from PySide6.QtWidgets import QApplication
from bobine import recorder
from bobine.config import Config
app = QApplication([])
r = recorder.Recorder(Config())
r.start(300, 200, 400, 300, r"{out}")
print(r.proc.pid, flush=True)
time.sleep(60)
"""
p = subprocess.Popen([sys.executable, "-c", child], stdout=subprocess.PIPE, text=True)
ff_pid = int(p.stdout.readline())
time.sleep(4)
p.kill()                                                        # Cadre « plante »
end = time.time() + 5
alive = True
while time.time() < end and alive:
    alive = str(ff_pid) in subprocess.run(["tasklist", "/FI", f"PID eq {ff_pid}"], capture_output=True, text=True).stdout
    time.sleep(0.2)
check("ffmpeg s'arrête quand Cadre disparaît", not alive)
info = subprocess.run([recorder.ffmpeg_path(), "-hide_banner", "-i", str(out), "-f", "null", "-"], capture_output=True, text=True, errors="replace").stderr
t = re.findall(r"time=(\d+):(\d+):([\d.]+)", info)
secs = int(t[-1][0]) * 3600 + int(t[-1][1]) * 60 + float(t[-1][2]) if t else 0
check("la vidéo interrompue reste lisible (au moins 2 s)", "moov atom not found" not in info and secs >= 2, f"{secs:.1f} s")
failed = results.count(False)
print(f"\n{len(results) - failed}/{len(results)} vérifications OK")
sys.exit(1 if failed else 0)
