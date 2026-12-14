"""Vérifie sur Windows, avec le vrai ffmpeg de Cadre, l'aperçu façon OBS : 8 s d'enregistrement de l'écran principal
(ddagrab + NVENC si possible), aperçu envoyé par ffmpeg, caméra incrustée si une webcam est branchée, ordres en direct
(déplacer la caméra, couper le micro). Affiche ce qu'il faut savoir : images perdues, rythme de l'aperçu, ordres acceptés.

    .venv\\Scripts\\python.exe tests\\check_preview_win.py [dossier de sortie]
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication

from bobine import recorder as r

app = QApplication(sys.argv[:1])
out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.gettempdir())
out_dir.mkdir(parents=True, exist_ok=True)
out = str(out_dir / "verif-apercu.mp4")
ff = r.ffmpeg_path()
enc = r.detect_encoder()
dda_ok = r.detect_dda(enc)
fps = 60
scr = app.primaryScreen()
g, k = scr.geometry(), scr.devicePixelRatio()
x, y, w, h = round(g.x() * k), round(g.y() * k), r.even(round(g.width() * k)), r.even(round(g.height() * k))
dda = r.dda_target(x, y, w, h) if dda_ok else None
names = r.mics(refresh=True)
mic = next((n for n in names if "Sonar - Microphone" in n), names[0] if names else None)
cams = r.list_cameras()
cam = (cams[0], 0.73, 0.69, 0.25, 0.25 * (w / h) / (16 / 9), True) if cams else None
pw, ph = r.preview_size(w, h, 0, 960)
cmd = r.build_command(ff, enc, fps, True, x, y, w, h, out, mic=mic, dda=dda, cam=cam, preview=(pw, ph, fps))
report = {"ffmpeg": ff, "encodeur": enc, "ddagrab": bool(dda), "micro": mic, "caméra": cams[0] if cams else None,
          "écran": f"{w}x{h}", "aperçu": f"{pw}x{ph}"}
p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
frames, log = [], []


def read_preview():
    n = pw * ph * 4
    while True:
        d = p.stdout.read(n)
        if len(d) < n:
            break
        frames.append(time.perf_counter())


threading.Thread(target=read_preview, daemon=True).start()
threading.Thread(target=lambda: [log.append(line.decode("utf-8", "replace").rstrip()) for line in p.stderr], daemon=True).start()


def send(target, command, arg):
    p.stdin.write(f"C{target} -1 {command} {arg}\n".encode())
    p.stdin.flush()


t_ready = time.perf_counter() + 20
while not any("Press [q]" in line for line in log) and time.perf_counter() < t_ready and p.poll() is None:
    time.sleep(0.05)
start = time.perf_counter()
time.sleep(3)
if cam:
    for i in range(12):                                  # glisser la caméra vers la gauche, comme dans l'aperçu
        fx = 0.73 - i * 0.05
        send("overlay@cam", "x", round(w * fx) - 3)
        time.sleep(0.03)
        send("overlay@cam", "y", round(h * 0.69) - 3)
        time.sleep(0.03)
if mic:
    send("volume@mic", "volume", "0")
time.sleep(4)
p.stdin.write(b"q\n")
p.stdin.flush()
p.wait(20)
dur = time.perf_counter() - start
if len(frames) > 2:
    gaps = [b - a for a, b in zip(frames, frames[1:])]
    report["aperçu_ips"] = round((len(frames) - 1) / (frames[-1] - frames[0]), 1)
    report["aperçu_trou_max_ms"] = round(max(gaps) * 1000, 1)
else:
    report["aperçu_ips"] = 0
report["ordres_ok"] = sum("ret:0" in line for line in log)
# chaque ordre va aux deux graphes (image et son) : celui qui n'a pas ce filtre répond ENOSYS, c'est normal
report["ordres_refusés"] = len([line for line in log if "Command reply" in line and "ret:0" not in line])
report["erreurs"] = [line for line in log if line.startswith(("[error]", "[fatal]"))][-5:]
stats = [line for line in log if "frame=" in line or "drop=" in line or "dup=" in line][-2:]
report["stats_ffmpeg"] = stats
try:
    probe = re.sub(r"ffmpeg(\.exe)?$", "ffprobe.exe", ff, flags=re.I)
    probe = probe if Path(probe).exists() else shutil.which("ffprobe")
    pr = subprocess.run([probe, "-v", "error", "-select_streams", "v:0", "-count_frames",
                         "-show_entries", "stream=nb_read_frames,avg_frame_rate:format=duration", "-of", "json", out],
                        capture_output=True, text=True, timeout=60)
    report["fichier"] = json.loads(pr.stdout)
except Exception as e:
    report["fichier"] = f"ffprobe indisponible : {e}"
report["code_ffmpeg"] = p.returncode
print(json.dumps(report, ensure_ascii=False, indent=2))
