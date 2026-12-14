"""Son de l'ordinateur sans toucher à la carte son : une fausse sortie 96 kHz 7.1 (comme SteelSeries Sonar) envoie un son continu
par paquets irréguliers, avec une pause de 1,5 s où « rien ne joue ». La vidéo produite par le vrai ffmpeg doit avoir un son continu
(pas de hachures), la pause au bon endroit, et une durée égale à celle de l'image. Fichiers temporaires, rien n'est joué."""
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bobine import recorder

results = []


def check(name, cond, info=""):
    results.append(bool(cond))
    print(("OK   " if cond else "ÉCHEC"), name, info)


class FakeLoop(recorder.Loopback):
    def open(self):
        self.rate, self.channels = 96000, 8
        threading.Thread(target=self._feed, daemon=True).start()

    def _feed(self):
        while self.t0 is None and not self.halt.is_set():            # l'horloge part au lancement de ffmpeg
            time.sleep(0.001)
        t0, n = self.t0, 0
        while not self.halt.is_set():
            time.sleep(np.random.uniform(0.005, 0.06))            # paquets irréguliers
            el = time.perf_counter() - t0
            due = int(el * self.rate)
            k = due - n
            if 2.0 <= el < 3.5:                                     # « rien ne joue » : Windows n'envoie rien
                n = due
                continue
            t = (n + np.arange(k)) / self.rate
            tone = 0.3 * np.sin(2 * np.pi * 440 * t).astype(np.float32)
            frame = np.zeros((k, 8), np.float32)
            frame[:, 0] = frame[:, 1] = tone
            n = due
            self._on_audio(frame.tobytes(), k, None, 0)

    def __init__(self):
        super().__init__(1.0)
        self.stream = self.pa = None


ff = recorder.ffmpeg_path()
d = tempfile.mkdtemp(prefix="cadre-loop-")
out = os.path.join(d, "v.mp4")
loop = FakeLoop()
loop.start()
loop.ready.wait(4)
cmd = recorder.build_command(ff, recorder.detect_encoder(), 30, True, 300, 200, 400, 300, out, port=loop.port, sys_rate=loop.rate)
proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=recorder.NO_WINDOW)
time.sleep(6)
loop.close()
proc.stdin.write(b"q\n")
proc.stdin.flush()
proc.wait(15)

r = subprocess.run([ff, "-hide_banner", "-i", out, "-vn", "-af", "silencedetect=n=-40dB:d=0.05", "-f", "null", "-"],
                   capture_output=True, text=True, errors="replace")
starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", r.stderr)]
durs = [float(x) for x in re.findall(r"silence_duration: ([\d.]+)", r.stderr)]
print("silences :", list(zip(starts, durs)))
long_gaps = [(s, dd) for s, dd in zip(starts, durs) if dd > 0.5]
check("pas de hachures : un seul silence (la pause)", len(durs) == 1, len(durs))
check("la pause de 1,5 s est là, vers 2 s", len(long_gaps) == 1 and 1.8 <= long_gaps[0][0] <= 2.3 and 1.2 <= long_gaps[0][1] <= 1.8, long_gaps)
info = subprocess.run([ff, "-hide_banner", "-i", out], capture_output=True, text=True, errors="replace").stderr
check("piste audio présente", "Audio:" in info)
vd = subprocess.run([ff, "-hide_banner", "-i", out, "-map", "0:v", "-f", "null", "-"], capture_output=True, text=True, errors="replace").stderr
ad = subprocess.run([ff, "-hide_banner", "-i", out, "-map", "0:a", "-f", "null", "-"], capture_output=True, text=True, errors="replace").stderr
tv = re.findall(r"time=(\d+):(\d+):([\d.]+)", vd)[-1]
ta = re.findall(r"time=(\d+):(\d+):([\d.]+)", ad)[-1]
sec = lambda t: int(t[0]) * 3600 + int(t[1]) * 60 + float(t[2])
check("durée du son ≈ durée de l'image (écart < 0,4 s)", abs(sec(tv) - sec(ta)) < 0.4, f"image {sec(tv):.2f} s, son {sec(ta):.2f} s")
os.remove(out)
failed = results.count(False)
print(f"\n{len(results) - failed}/{len(results)} vérifications OK")
sys.exit(1 if failed else 0)
