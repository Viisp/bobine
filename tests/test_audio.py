"""Enregistrement vidéo AVEC SON, réel : micro, puis (seulement avec --loopback) son de l'ordinateur et mélange.
ATTENTION : --loopback ouvre une capture du son de la sortie audio et joue un bip ; il a provoqué un parasite dans un casque avec une carte
virtuelle SteelSeries. Ne le lance pas sans l'accord de l'utilisateur. Sans l'option, seul le micro est testé (quelques secondes d'ambiance, fichiers
temporaires effacés, seul le volume est mesuré)."""
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import winsound
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
tmp = Path(tempfile.mkdtemp(prefix="cadre-audio-"))
os.environ["APPDATA"] = str(tmp)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication

from bobine import recorder
from bobine.config import Config

app = QApplication([])
cfg = Config()
results = []


def check(name, cond, info=""):
    results.append(bool(cond))
    print(("OK   " if cond else "ÉCHEC"), name, info)


def audio_info(path):
    """(a un flux audio, volume moyen en dB ou None) lus avec ffmpeg."""
    r = subprocess.run([recorder.ffmpeg_path(), "-hide_banner", "-i", path, "-af", "volumedetect", "-vn", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=0x08000000)
    m = re.search(r"mean_volume:\s*(-?[\d.]+) dB", r.stderr)
    return bool(re.search(r"Stream #\d+:\d+.*Audio:", r.stderr)), float(m.group(1)) if m else None


def record(seconds, beep=False):
    r = recorder.Recorder(cfg)
    out = []
    r.stopped.connect(lambda p, d: out.append(("ok", p)))
    r.failed.connect(lambda m: out.append(("échec", m)))
    path = str(tmp / f"rec_{len(list(tmp.glob('*.mp4')))}.mp4")
    r.start(300, 200, 400, 300, path)
    if beep:
        threading.Timer(0.8, lambda: winsound.Beep(1000, 1000)).start()
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)
    r.stop()
    end = time.time() + 20
    while not out and time.time() < end:
        app.processEvents()
        time.sleep(0.02)
    return (out[0] if out else ("délai dépassé", "")), r


LOOPBACK = "--loopback" in sys.argv
mic_list = recorder.mics(refresh=True)
check("micros détectés", len(mic_list) >= 1, mic_list)
real_mic = next((m for m in mic_list if "Streaming Mic" in m), None) or next((m for m in mic_list if "Sonar" not in m), None) or mic_list[0]

# 1) sans son : aucun flux audio
cfg.set("rec_system", False)
cfg.set("rec_mic", "")
(status, path), r = record(2)
has, _ = audio_info(path) if status == "ok" else (None, None)
check("sans son : la vidéo n'a pas de piste audio", status == "ok" and has is False, status)

vol = None
if LOOPBACK:
    # 2) son de l'ordinateur : le bip doit s'entendre
    cfg.set("rec_system", True)
    (status, path), r = record(3.5, beep=True)
    has, vol = audio_info(path) if status == "ok" else (None, None)
    check("son de l'ordinateur : piste audio présente", status == "ok" and has, status if status != "ok" else r.audio)
    check("son de l'ordinateur : le bip est dans la vidéo (volume moyen > -45 dB)", vol is not None and vol > -45, f"{vol} dB")

    # 3) même durée sans bip : bien plus silencieux (prouve qu'on n'entend pas du bruit parasite)
    (status, path), r = record(3.0, beep=False)
    has, quiet = audio_info(path) if status == "ok" else (None, None)
    check("sans bip : la piste est silencieuse", has and quiet is not None and quiet < (vol or 0) - 8, f"{quiet} dB contre {vol} dB avec bip")


# 4) micro seul
cfg.set("rec_system", False)
cfg.set("rec_mic", real_mic)
(status, path), r = record(2.5)
has, vol_mic = audio_info(path) if status == "ok" else (None, None)
check(f"micro « {real_mic[:34]} » : piste audio présente", status == "ok" and has, status if status != "ok" else r.audio)

if LOOPBACK:
    # 5) micro + son de l'ordinateur mélangés
    cfg.set("rec_system", True)
    (status, path), r = record(3.5, beep=True)
    has, vol_mix = audio_info(path) if status == "ok" else (None, None)
    check("micro + son mélangés : une seule piste, bip audible", status == "ok" and has and vol_mix is not None and vol_mix > -45, f"{vol_mix} dB, {r.audio}")


# 6) micro introuvable : on filme quand même, avec un message
cfg.set("rec_mic", "Micro qui n'existe pas")
cfg.set("rec_system", False)
(status, path), r = record(2)
check("micro introuvable : enregistrement quand même, avec avertissement", status == "ok" and "introuvable" in r.notice, r.notice)

for f in tmp.glob("*.mp4"):
    f.unlink()
failed = results.count(False)
print(f"\n{len(results) - failed}/{len(results)} vérifications OK")
sys.exit(1 if failed else 0)
