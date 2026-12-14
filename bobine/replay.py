"""Replay (comme ShadowPlay / OBS) : Bobine filme l'écran en continu en arrière-plan, en ne gardant que les dernières
secondes (morceaux de 2 s réécrits en boucle). Le raccourci enregistre ces dernières secondes dans une vidéo normale.
Le replay se met en pause pendant un enregistrement normal (un seul ffmpeg à la fois sur le micro)."""
import math
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from .config import log
from .recorder import NO_WINDOW, Recorder, ffmpeg_path

SEGMENT = 2.0


def replay_dir():
    base = Path("D:/Cache") if os.path.isdir("D:/") else Path(tempfile.gettempdir())
    return base / "cadre-replay"


class Replay(QObject):
    saved = Signal(str)
    failed = Signal(str)

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.rec = Recorder(cfg)
        self.rec.failed.connect(self._died)
        self.region = None
        self.started_at = 0.0

    @property
    def active(self):
        return self.rec.active

    def start(self, x, y, w, h):
        if self.rec.active:
            return
        folder = replay_dir()
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True, exist_ok=True)
        self.rec.segments = str(folder)
        self.rec.segment_count = int(math.ceil(self.cfg["replay_seconds"] / SEGMENT)) + 4
        self.region = (x, y, w, h)
        self.rec.start(x, y, w, h, str(folder / "replay.mp4"))
        self.started_at = time.time()
        log(f"replay : en marche, {self.cfg['replay_seconds']} s gardées")

    def stop(self):
        if self.rec.active:
            self.rec.stop()
            self.rec.wait(5)
            log("replay : arrêté")

    def _died(self, msg):
        log(f"replay : ffmpeg s'est arrêté ({msg})")
        self.failed.emit(msg)

    def clip_recording(self, src, elapsed, dst):
        """Pendant un film normal : copie ses dernières secondes dans dst, sans l'arrêter. Le MP4 en cours est fragmenté
        (un morceau toutes les 2 s), donc lisible pendant qu'il grossit."""
        seconds = self.cfg["replay_seconds"]

        def work():
            time.sleep(2.3)                              # le morceau en cours (2 s) arrive dans le fichier : rien ne manque à la fin
            start = max(0.0, elapsed - seconds)
            cmd = [ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{start:.2f}", "-i", src,
                   "-t", f"{seconds:.2f}", "-map", "0", "-c", "copy", "-movflags", "+faststart", str(dst)]
            r = subprocess.run(cmd, capture_output=True, text=True, creationflags=NO_WINDOW)
            if r.returncode or not os.path.exists(dst) or os.path.getsize(dst) < 1000:
                log(f"replay pendant le film : échec : {r.stderr[-300:]}")
                self.failed.emit("Le replay n'a pas pu être créé")
                return
            log(f"replay pendant le film : {dst}")
            self.saved.emit(str(dst))

        threading.Thread(target=work, daemon=True).start()

    def save(self, dst):
        """Copie les dernières secondes dans dst (MP4), sans réencoder. En arrière-plan ; saved / failed à la fin."""
        if not self.rec.active:
            self.failed.emit("Le replay n'est pas en marche")
            return
        seconds = self.cfg["replay_seconds"]
        folder = Path(self.rec.segments)

        def work():
            parts = sorted(folder.glob("morceau*.ts"), key=lambda p: p.stat().st_mtime)
            parts = [p for p in parts if p.stat().st_size > 0]
            # le dernier morceau est en cours d'écriture : on le garde (les dernières secondes), il est lisible tel quel
            need = int(math.ceil(seconds / SEGMENT)) + 1
            parts = parts[-need:]
            if not parts:
                self.failed.emit("Rien à enregistrer pour l'instant")
                return
            lst = folder / "liste.txt"
            lst.write_text("".join(f"file '{p.as_posix()}'\n" for p in parts), encoding="utf-8")
            total = len(parts) * SEGMENT
            cmd = [ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
                   "-ss", f"{max(0.0, total - seconds - SEGMENT):.2f}", "-map", "0", "-c", "copy",
                   "-movflags", "+faststart", str(dst)]
            r = subprocess.run(cmd, capture_output=True, text=True, creationflags=NO_WINDOW)
            if r.returncode or not os.path.exists(dst) or os.path.getsize(dst) < 1000:
                log(f"replay : échec de l'enregistrement : {r.stderr[-300:]}")
                self.failed.emit("La vidéo du replay n'a pas pu être créée")
                return
            log(f"replay : {dst} enregistré ({len(parts)} morceaux)")
            self.saved.emit(str(dst))

        threading.Thread(target=work, daemon=True).start()
