"""Transcription de la voix d'une vidéo, sur le PC (faster-whisper), mot par mot.
- Modèle : celui de Flow Local s'il est déjà là (cache Hugging Face, D:\\Cache\\huggingface chez Tom), sinon téléchargé
  une fois au premier usage.
- Carte NVIDIA : il faut les bibliothèques CUDA (cuBLAS, cuDNN, ~1 Go). Celles de Flow Local sont reprises si Flow Local
  est installé ; sinon elles sont téléchargées une fois (sur D si ce disque existe). Sans carte ou en cas de souci :
  calcul sur le processeur, plus lent mais identique."""
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from .config import DATA, log
from .recorder import NO_WINDOW, ffmpeg_path
from .subs import Word

MODEL = "large-v3-turbo"           # même modèle que Flow Local (réglage « Précis »)
SR = 16000
CACHE = Path("D:\\Cache") if os.path.isdir("D:\\") else DATA / "cache"
CUDA_DIR = CACHE / "cadre-cuda"
CUDA_PKGS = (("nvidia-cublas-cu12", 12), ("nvidia-cudnn-cu12", 9))
FLOW_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{B7D1F0C4-5E2A-4C58-9A3E-F10A7C2D6E41}_is1"

if "HF_HOME" not in os.environ and os.path.isdir("D:\\"):     # modèles sur D, comme Flow Local chez Tom
    os.environ["HF_HOME"] = "D:\\Cache\\huggingface"

_model = {"m": None, "device": None}
_dlls = {"done": False}


# ---------------------------------------------------------------- CUDA
def has_nvidia():
    try:
        r = subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True, timeout=8, creationflags=NO_WINDOW)
        return r.returncode == 0 and "GPU" in r.stdout
    except (OSError, subprocess.TimeoutExpired):
        return False


def flow_local_dirs():
    """Dossiers nvidia/*/bin livrés avec Flow Local, s'il est installé."""
    roots = [Path("D:\\Apps\\Flow Local"), Path("D:\\Apps\\FlowLocal")]
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, FLOW_KEY) as k:
            roots.insert(0, Path(winreg.QueryValueEx(k, "InstallLocation")[0]))
    except (OSError, ImportError):
        pass
    for r in roots:
        dirs = sorted((r / "_internal" / "nvidia").glob("*/bin"))
        if any(d.glob("cublas64_*.dll") for d in dirs) and any(d.glob("cudnn64_*.dll") for d in dirs):
            return dirs
    return []


def own_dirs():
    dirs = sorted(CUDA_DIR.glob("nvidia/*/bin"))
    if any(d.glob("cublas64_*.dll") for d in dirs) and any(d.glob("cudnn64_*.dll") for d in dirs):
        return dirs
    return []


def add_dll_dirs(dirs):
    for d in dirs:
        try:
            os.add_dll_directory(str(d))
        except (OSError, AttributeError):
            pass
        os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")


def wheel_url(pkg, major):
    """Dernière version Windows du paquet NVIDIA (PyPI) pour la version majeure voulue : (url, taille)."""
    with urllib.request.urlopen(f"https://pypi.org/pypi/{pkg}/json", timeout=30) as r:
        data = json.load(r)

    def key(v):
        return [int(x) if x.isdigit() else 0 for x in v.split(".")]
    for v in sorted(data["releases"], key=key, reverse=True):
        if key(v)[0] != major:
            continue
        for f in data["releases"][v]:
            if f["filename"].endswith("win_amd64.whl"):
                return f["url"], f["size"]
    raise RuntimeError(f"{pkg} introuvable")


def download_cuda(progress, cancelled):
    """Télécharge cuBLAS et cuDNN (paquets officiels NVIDIA sur PyPI) et n'en garde que les DLL."""
    CUDA_DIR.mkdir(parents=True, exist_ok=True)
    plan = [wheel_url(p, m) for p, m in CUDA_PKGS]
    total, done = sum(s for _, s in plan), 0
    for url, size in plan:
        tmp = CUDA_DIR / "telechargement.whl"
        with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as f:
            while True:
                if cancelled():
                    raise InterruptedError
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                progress(done / total)
        with zipfile.ZipFile(tmp) as z:
            for n in z.namelist():
                if n.startswith("nvidia/") and "/bin/" in n and n.lower().endswith(".dll"):
                    z.extract(n, CUDA_DIR)
        tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------- modèle
def model_path(name, progress, cancelled):
    from faster_whisper.utils import download_model
    try:
        return download_model(name, local_files_only=True)
    except Exception:
        pass
    stop = threading.Event()
    threading.Thread(target=_watch_download, args=(name, stop, progress), daemon=True).start()
    try:
        return download_model(name)
    finally:
        stop.set()


def _watch_download(name, stop, progress):
    """Progression du téléchargement : taille déjà écrite dans le cache comparée à la taille attendue."""
    try:
        from fnmatch import fnmatch
        from faster_whisper.utils import _MODELS
        from huggingface_hub import HfApi, constants
        repo = name if "/" in name else _MODELS[name]
        wanted = ["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"]
        info = HfApi().model_info(repo, files_metadata=True)
        total = sum((s.size or 0) for s in info.siblings if any(fnmatch(s.rfilename, p) for p in wanted))
        blobs = Path(constants.HF_HUB_CACHE) / ("models--" + repo.replace("/", "--")) / "blobs"
    except Exception:
        return
    while not stop.is_set() and total:
        done = sum(f.stat().st_size for f in blobs.glob("*")) if blobs.exists() else 0
        progress(min(done / total, 0.99))
        time.sleep(0.5)


def load_audio(path):
    """Son de la vidéo en 16 kHz mono (float32), décodé par le ffmpeg de Bobine."""
    import numpy as np
    ff = ffmpeg_path()
    r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(SR),
                        "-f", "f32le", "-"], capture_output=True, creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode("utf-8", "replace").strip()[-200:] or "son illisible")
    return np.frombuffer(r.stdout, np.float32).copy()


# ---------------------------------------------------------------- travail en arrière-plan
class Transcriber(QObject):
    """step(texte, fraction ou -1) pendant le travail ; done(liste de Word, appareil) ; failed(message)."""
    step = Signal(str, float)
    done = Signal(list, str)
    failed = Signal(str)

    def __init__(self, path, language=None):
        super().__init__()
        self.path, self.language = path, language
        self.cancelled = False

    def run(self):
        threading.Thread(target=self._work, daemon=True).start()

    def cancel(self):
        self.cancelled = True

    def _prepare_gpu(self):
        if _dlls["done"]:
            return
        dirs = own_dirs() or flow_local_dirs()
        if not dirs and has_nvidia():
            self.step.emit("Téléchargement des outils pour la carte graphique (une seule fois, ~1 Go)…", 0.0)
            try:
                download_cuda(lambda v: self.step.emit(
                    f"Téléchargement des outils pour la carte graphique (une seule fois) : {int(v * 100)} %", v),
                    lambda: self.cancelled)
                dirs = own_dirs()
            except InterruptedError:
                raise
            except Exception as e:
                log(f"sous-titres : CUDA non téléchargé ({e}), calcul sur le processeur")
        if dirs:
            add_dll_dirs(dirs)
            log(f"sous-titres : bibliothèques CUDA {dirs[0].parent.parent}")
        _dlls["done"] = True

    def _load_model(self):
        if _model["m"] is not None:
            return _model["m"], _model["device"]
        self._prepare_gpu()
        self.step.emit("Chargement du modèle de voix…", -1)
        from faster_whisper import WhisperModel
        path = model_path(MODEL, lambda v: self.step.emit(
            f"Téléchargement du modèle de voix (une seule fois) : {int(v * 100)} %", v), lambda: self.cancelled)
        self.step.emit("Chargement du modèle de voix…", -1)
        m = dev = None
        try:
            m, dev = WhisperModel(path, device="cuda", compute_type="float16"), "carte graphique"
            # essai réel : la carte peut se charger sans savoir calculer (pilote, bibliothèques manquantes)
            import numpy as np
            list(m.transcribe(np.zeros(SR, np.float32), language="fr", vad_filter=False)[0])
        except Exception as e:
            log(f"sous-titres : carte graphique indisponible ({e}), processeur")
            m, dev = WhisperModel(path, device="cpu", compute_type="int8"), "processeur"
        _model["m"], _model["device"] = m, dev
        return m, dev

    def _work(self):
        try:
            self.step.emit("Lecture du son…", -1)
            audio = load_audio(self.path)
            dur = max(0.1, len(audio) / SR)
            model, dev = self._load_model()
            self.step.emit("Écoute de la vidéo… 0 %", 0.0)
            segs, _info = model.transcribe(audio, language=self.language, beam_size=5, word_timestamps=True,
                                           vad_filter=True, condition_on_previous_text=False)
            words = []
            for seg in segs:
                if self.cancelled:
                    return
                for w in seg.words or []:
                    t = w.word.strip()
                    if t:
                        words.append(Word(t, float(w.start), float(max(w.end, w.start + 0.05))))
                v = min(1.0, seg.end / dur)
                self.step.emit(f"Écoute de la vidéo… {int(v * 100)} %", v)
            if not self.cancelled:
                log(f"sous-titres : {len(words)} mots ({dev})")
                self.done.emit(words, dev)
        except InterruptedError:
            return
        except Exception as e:
            log(f"sous-titres : échec : {e!r}")
            if not self.cancelled:
                self.failed.emit(str(e) or e.__class__.__name__)
