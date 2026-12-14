"""Mini montage : couper des morceaux d'une vidéo (ciseau), la mettre en 9:16 pour TikTok, incruster des sous-titres.
Tout passe par le ffmpeg livré avec Bobine ; ce module ne contient que les commandes et leur exécution (sans interface)."""
import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from .config import log
from .recorder import NO_WINDOW, detect_encoder, encoder_args, ffmpeg_path, is_hw

TIKTOK_W, TIKTOK_H = 1080, 1920
COPY_TOLERANCE = 0.05      # début à moins de 50 ms de zéro : simple copie, sans réencodage


def even(n):
    return max(2, int(n) - int(n) % 2)


def probe(path):
    """Sortie texte de `ffmpeg -i` (description des pistes), ou ""."""
    ff = ffmpeg_path()
    if not ff:
        return ""
    try:
        r = subprocess.run([ff, "-hide_banner", "-i", path], capture_output=True, text=True, timeout=15,
                           creationflags=NO_WINDOW, encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stderr


def video_size(path):
    """(largeur, hauteur) de la vidéo lues dans la sortie de `ffmpeg -i`, ou None."""
    return parse_size(probe(path))


def has_audio(path):
    return bool(re.search(r"Stream #.*Audio:", probe(path)))


def silences(path, noise_db=-35, min_len=0.6):
    """Moments où l'on n'entend presque rien (silencedetect de ffmpeg) : [(début, fin)] en secondes.
    Sert à « Enlever les blancs », comme CapCut. Rien n'est envoyé sur internet."""
    ff = ffmpeg_path()
    if not ff or not has_audio(path):
        return []
    try:
        r = subprocess.run([ff, "-hide_banner", "-nostats", "-i", path, "-vn", "-sn", "-dn", "-af",
                            f"silencedetect=noise={noise_db}dB:d={min_len}", "-f", "null", "-"],
                           capture_output=True, text=True, timeout=1800, creationflags=NO_WINDOW,
                           encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return []
    return parse_silences(r.stderr)


def parse_silences(text, dur=None):
    out, start = [], None
    for m in re.finditer(r"silence_(start|end): (-?[\d.]+)", text):
        t = max(0.0, float(m.group(2)))
        if m.group(1) == "start":
            start = t
        elif start is not None:
            out.append((start, t))
            start = None
    if start is not None and dur:                  # silence jusqu'à la fin de la vidéo
        out.append((start, dur))
    return out


def parse_size(text):
    m = re.search(r"Video:.*?\b(\d{2,5})x(\d{2,5})\b", text)
    return (int(m.group(1)), int(m.group(2))) if m else None


def crop_box(sw, sh, cx=0.5, cy=0.5):
    """Plus grand cadre 9:16 dans une vidéo sw x sh, centré au mieux sur (cx, cy) (fractions 0..1). Renvoie (x, y, w, h), pairs."""
    if sw * 16 >= sh * 9:                     # vidéo plus large que 9:16 (cas courant) : toute la hauteur, on choisit la bande
        h = even(sh)
        w = min(even(round(h * 9 / 16)), even(sw))
    else:                                     # vidéo plus haute que 9:16 : toute la largeur, on choisit la hauteur
        w = even(sw)
        h = min(even(round(w * 16 / 9)), even(sh))
    x = min(max(0, round(cx * sw - w / 2)), sw - w)
    y = min(max(0, round(cy * sh - h / 2)), sh - h)
    return x - x % 2, y - y % 2, w, h


def out_path(src, suffix):
    """« Capture … (coupé).mp4 » à côté de la vidéo d'origine ; un numéro s'ajoute si le nom est pris."""
    p = Path(src)
    path = p.with_name(f"{p.stem} ({suffix}).mp4")
    n = 2
    while path.exists():
        path = p.with_name(f"{p.stem} ({suffix} {n}).mp4")
        n += 1
    return str(path)


def _ts(t):
    return f"{max(0.0, t):.3f}"


def region_box(sw, sh, aw, ah, cx=0.5, cy=0.5, zoom=1.0):
    """Plus grand cadre au format aw:ah dans une vidéo sw x sh, réduit par zoom (1 = le plus grand), centré au mieux sur
    (cx, cy) (fractions 0..1). Renvoie (x, y, w, h), pairs."""
    zoom = max(1.0, zoom)
    if sw * ah >= sh * aw:
        h = sh / zoom
        w = h * aw / ah
    else:
        w = sw / zoom
        h = w * ah / aw
    w, h = max(2, even(round(w))), max(2, even(round(h)))
    w, h = min(w, even(sw)), min(h, even(sh))
    x = min(max(0, round(cx * sw - w / 2)), sw - w)
    y = min(max(0, round(cy * sh - h / 2)), sh - h)
    return x - x % 2, y - y % 2, w, h


SPLIT_BORDER = 8          # contour blanc autour de la caméra (modèle « Caméra + jeu »)


def split_heights(top):
    """Hauteur de la caméra (en haut) et du jeu (en bas) dans la vidéo 1080x1920, top = fraction pour la caméra."""
    th = even(round(TIKTOK_H * min(0.7, max(0.15, top))))
    return th, TIKTOK_H - th


def split_filter(cam, game, top, border=SPLIT_BORDER):
    """Filtre ffmpeg du modèle vertical : la caméra (cadre cam de la vidéo) en haut avec un contour, le jeu en bas."""
    th, gh = split_heights(top)
    b = border
    cx, cy, cw, ch = cam
    gx, gy, gw, gh_ = game
    return (f"split[sc][sg];"
            f"[sc]crop={cw}:{ch}:{cx}:{cy},scale={TIKTOK_W - 2 * b}:{th - 2 * b}:flags=lanczos,setsar=1,"
            f"pad={TIKTOK_W}:{th}:{b}:{b}:white[st];"
            f"[sg]crop={gw}:{gh_}:{gx}:{gy},scale={TIKTOK_W}:{gh}:flags=lanczos,setsar=1[sb];"
            f"[st][sb]vstack")


def edit_command(ff, src, keep, dst, enc="libx264", box=None, ass=False, audio=True, overlays=()):
    """Commande ffmpeg du montage. keep : parties gardées [(début, fin)] ; box : cadre 9:16 (x, y, w, h) à agrandir
    en 1080x1920 ; ass : incruster subs.ass (dossier de travail de ffmpeg, polices dans ./fonts).
    Une seule partie qui commence au début, sans recadrage ni sous-titres : simple copie (instantané, sans perte).
    Sinon réencodage (rapide avec la carte NVIDIA) : une copie ne peut couper que sur une image clé.
    overlays : images posées par-dessus (émojis) [(png, x, y, taille, début, fin)], temps de la vidéo finale."""
    base = [ff, "-hide_banner", "-y", "-nostats", "-progress", "pipe:1", "-loglevel", "error"]
    enc_args = [*encoder_args(enc, "h264", "high"), "-pix_fmt", "yuv420p"]
    aud = ["-c:a", "aac", "-b:a", "192k"] if audio else []
    tail = ["-movflags", "+faststart", dst]
    post = []
    if isinstance(box, dict):                 # modèle « Caméra + jeu » : {"cam": cadre, "game": cadre, "top": fraction}
        post.append(split_filter(box["cam"], box["game"], box["top"]))
    elif box:
        x, y, w, h = box
        post.append(f"crop={w}:{h}:{x}:{y},scale={TIKTOK_W}:{TIKTOK_H}:flags=lanczos,setsar=1")
    if ass:
        post.append("subtitles=subs.ass:fontsdir=fonts")
    if overlays:
        return _overlay_command(base, ff, src, keep, post, enc_args, aud, tail, audio, overlays)
    if len(keep) == 1:
        a, b = keep[0]
        if a <= COPY_TOLERANCE and not post:
            return base + ["-i", src, "-t", _ts(b - a), "-map", "0", "-c", "copy", "-movflags", "+faststart", dst]
        vf = ["-vf", ",".join(post)] if post else []
        return base + ["-ss", _ts(a), "-i", src, "-t", _ts(b - a), "-map", "0:v:0", "-map", "0:a?", *vf,
                       *enc_args, *aud, *tail]
    parts, labels = [], ""
    for n, (a, b) in enumerate(keep):
        parts.append(f"[0:v:0]trim=start={_ts(a)}:end={_ts(b)},setpts=PTS-STARTPTS[v{n}]")
        labels += f"[v{n}]"
        if audio:
            parts.append(f"[0:a:0]atrim=start={_ts(a)}:end={_ts(b)},asetpts=PTS-STARTPTS[a{n}]")
            labels += f"[a{n}]"
    graph = ";".join(parts) + f";{labels}concat=n={len(keep)}:v=1:a={1 if audio else 0}[vc]" + (f"[ao]" if audio else "")
    graph += ";[vc]" + (",".join(post) if post else "null") + "[vo]"
    maps = ["-map", "[vo]"] + (["-map", "[ao]"] if audio else [])
    return base + ["-i", src, "-filter_complex", graph, *maps, *enc_args, *aud, *tail]


def _overlay_command(base, ff, src, keep, post, enc_args, aud, tail, audio, overlays):
    """Même montage, avec en plus des images (émojis) posées à des moments précis : tout dans un seul graphe."""
    ins, parts = [], []
    if len(keep) == 1:
        a, b = keep[0]
        ins = ["-ss", _ts(a), "-t", _ts(b - a), "-i", src]
        vsrc, amap = "[0:v:0]", ["-map", "0:a?"]
    else:
        labels = ""
        for n, (a, b) in enumerate(keep):
            parts.append(f"[0:v:0]trim=start={_ts(a)}:end={_ts(b)},setpts=PTS-STARTPTS[v{n}]")
            labels += f"[v{n}]"
            if audio:
                parts.append(f"[0:a:0]atrim=start={_ts(a)}:end={_ts(b)},asetpts=PTS-STARTPTS[a{n}]")
                labels += f"[a{n}]"
        parts.append(f"{labels}concat=n={len(keep)}:v=1:a={1 if audio else 0}[vc]" + ("[ao]" if audio else ""))
        ins = ["-i", src]
        vsrc, amap = "[vc]", (["-map", "[ao]"] if audio else [])
    parts.append(f"{vsrc}{','.join(post) if post else 'null'}[o0]")
    for k, (png, x, y, size, a, b) in enumerate(overlays):
        ins += ["-i", png]
        s = max(2, int(round(size)))
        parts.append(f"[{k + 1}:v]scale={s}:{s},format=rgba[e{k}]")
        parts.append(f"[o{k}][e{k}]overlay=x={int(round(x))}:y={int(round(y))}:enable='between(t,{a:.3f},{b:.3f})'"
                     f"[o{k + 1}]")
    graph = ";".join(parts)
    return base + ins + ["-filter_complex", graph, "-map", f"[o{len(overlays)}]", *amap, *enc_args, *aud, *tail]


class Export(QObject):
    """Lance un export en arrière-plan. progress : 0..1. done : chemin du fichier. failed : message."""
    progress = Signal(float)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, src, keep, box=None, ass=None, fonts=None, suffix=None, overlays=()):
        """keep : parties gardées ; ass : texte du fichier de sous-titres ; fonts : dossier des polices."""
        super().__init__()
        self.src, self.keep, self.box, self.ass, self.fonts = src, list(keep), box, ass, fonts
        self.overlays = list(overlays)
        self.suffix = suffix or ("TikTok" if box else "sous-titres" if ass else "coupé")
        self.total = max(0.1, sum(b - a for a, b in self.keep))
        self.audio = has_audio(src)
        self.cwd = None
        self.proc = None
        self.cancelled = False

    def run(self):
        ff = ffmpeg_path()
        if not ff:
            self.failed.emit("ffmpeg est introuvable")
            return
        threading.Thread(target=self._work, args=(ff,), daemon=True).start()

    def _command(self, ff, enc):
        if self.ass and self.cwd is None:            # sous-titres + polices dans un dossier de travail : chemins simples
            self.cwd = tempfile.mkdtemp(prefix="cadre-st-")
            Path(self.cwd, "subs.ass").write_text(self.ass, encoding="utf-8")
            shutil.copytree(self.fonts, Path(self.cwd, "fonts"))
        self.dst = out_path(self.src, self.suffix)
        return edit_command(ff, self.src, self.keep, self.dst, enc, self.box, bool(self.ass), self.audio,
                            self.overlays)

    def _attempt(self, cmd):
        log("montage : " + " ".join(f'"{a}"' if " " in a else a for a in cmd[1:]))
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW,
                                     cwd=self.cwd)
        errors = []
        threading.Thread(target=lambda: errors.extend(l.decode("utf-8", "replace").strip() for l in self.proc.stderr),
                         daemon=True).start()
        total = self.total
        for raw in self.proc.stdout:
            line = raw.decode("ascii", "replace").strip()
            if line.startswith("out_time_us=") and line[12:].isdigit():
                self.progress.emit(min(1.0, int(line[12:]) / 1e6 / total))
        self.proc.wait()
        return self.proc.returncode == 0 and os.path.exists(self.dst) and os.path.getsize(self.dst) > 1000, errors

    def _work(self, ff):
        enc = detect_encoder()
        ok, errors = self._attempt(self._command(ff, enc))
        if not ok and not self.cancelled and is_hw(enc):          # carte occupée ou pilote capricieux : le processeur prend le relais
            log(f"montage : échec avec {enc}, nouvel essai sur le processeur : {' '.join(errors)[-300:]}")
            self._remove()
            ok, errors = self._attempt(self._command(ff, "libx264"))
        if self.cwd:
            shutil.rmtree(self.cwd, ignore_errors=True)
        if self.cancelled:
            self._remove()
            return
        if ok:
            log(f"montage terminé : {self.dst}")
            self.done.emit(self.dst)
        else:
            self._remove()
            msg = next((e for e in reversed(errors) if e), "ffmpeg s'est arrêté")
            log(f"montage échoué : {' '.join(errors)[-300:]}")
            self.failed.emit(msg)

    def _remove(self):
        try:
            if getattr(self, "dst", None) and os.path.exists(self.dst):
                os.remove(self.dst)
        except OSError:
            pass

    def cancel(self):
        self.cancelled = True
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
