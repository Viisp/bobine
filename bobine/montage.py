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


def video_fps(path):
    """Images par seconde (30 si on ne sait pas) : sert à avancer image par image."""
    m = re.search(r"Video:.*?(\d+(?:\.\d+)?) fps", probe(path))
    v = float(m.group(1)) if m else 0.0
    return v if 1.0 <= v <= 1000.0 else 30.0


def video_thumb(path, t, height=88):
    """Petite image de la vidéo au temps t (octets BMP), pour la timeline, ou None."""
    ff = ffmpeg_path()
    if not ff:
        return None
    try:
        r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(path), "-an",
                            "-frames:v", "1", "-vf", f"scale=-2:{height}", "-f", "image2pipe", "-vcodec", "bmp", "-"],
                           capture_output=True, timeout=20, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout or None


LUT_N = 64              # couleurs par canal dans la table d'un effet


def look_table(look):
    """Table de couleurs d'un effet, calculée par ffmpeg avec le même filtre que l'export : l'aperçu montre donc les
    vraies couleurs. Renvoie un tableau numpy (LUT_N ** 3,) de pixels 0xFFRRGGBB, ou None."""
    import numpy as np
    from .subs import LOOKS
    ff = ffmpeg_path()
    if not ff or look not in LOOKS:
        return None
    n = LUT_N
    v = (np.arange(n) * 255 // (n - 1)).astype(np.uint8)
    rgb = np.stack(np.meshgrid(v, v, v, indexing="ij"), -1).reshape(n * 8, n * 8, 3)      # 512 x 512
    try:
        r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s",
                            f"{n * 8}x{n * 8}", "-i", "-", "-vf", f"format=yuv444p,{LOOKS[look][1]},format=rgb24",
                            "-frames:v", "1", "-f", "rawvideo", "-"], input=rgb.tobytes(), capture_output=True,
                           timeout=30, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    if len(r.stdout) != n ** 3 * 3:
        return None
    o = np.frombuffer(r.stdout, np.uint8).reshape(-1, 3).astype(np.uint32)
    return 0xFF000000 | o[:, 0] << 16 | o[:, 1] << 8 | o[:, 2]


def has_audio(path):
    return bool(re.search(r"Stream #.*Audio:", probe(path)))


WAVE_RATE = 50          # points par seconde pour dessiner l'onde du son


def wave_peaks(path, rate=WAVE_RATE):
    """Onde du son pour la timeline : un niveau 0..1 tous les 1/rate s (numpy uint8 0..255), ou None."""
    import numpy as np
    ff = ffmpeg_path()
    if not ff or not has_audio(path):
        return None
    try:
        r = subprocess.run([ff, "-hide_banner", "-nostats", "-loglevel", "error", "-i", str(path), "-vn", "-sn", "-dn",
                            "-map", "0:a:0", "-ac", "1", "-ar", str(rate * 40), "-f", "s16le", "-"],
                           capture_output=True, timeout=1800, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    a = np.frombuffer(r.stdout[: len(r.stdout) // 2 * 2], dtype="<i2")
    n = len(a) // 40
    if not n:
        return None
    pk = np.abs(a[: n * 40].astype(np.int32)).reshape(n, 40).max(axis=1)
    top = max(1, int(np.percentile(pk, 99.5)))
    return np.clip(pk * 255 // top, 0, 255).astype(np.uint8)


def find_rect(frames, thr=18):
    """Cadre fixe (bords nets présents sur presque toutes les images) au format d'une webcam : (x, y, l, h) en
    fractions de l'image, ou None. frames : images en gris (H, W) uint8."""
    import numpy as np
    H, W = frames[0].shape
    hp = np.zeros((H - 1, W)); vp = np.zeros((H, W - 1))
    for f in frames:
        f = f.astype(np.int16)
        hp += np.abs(np.diff(f, axis=0)) > thr
        vp += np.abs(np.diff(f, axis=1)) > thr
    n = len(frames)
    hp = (hp >= n * 0.6).astype(np.int32); vp = (vp >= n * 0.6).astype(np.int32)
    hp = np.maximum(hp[:-1], hp[1:]); vp = np.maximum(vp[:, :-1], vp[:, 1:])      # trait sur 2 px
    hc = np.concatenate([np.zeros((hp.shape[0], 1), np.int32), hp.cumsum(1)], 1)   # sommes par ligne
    vc = np.concatenate([np.zeros((1, vp.shape[1]), np.int32), vp.cumsum(0)], 0)   # sommes par colonne
    rows = np.argsort(-hp.sum(1))[:30]; cols = np.argsort(-vp.sum(0))[:30]
    rows.sort(); cols.sort()
    best, best_score = None, 0.0
    for i, y0 in enumerate(rows):
        for y1 in rows[i + 1:]:
            h = y1 - y0
            if h < H * 0.08 or h > H * 0.6:
                continue
            for j, x0 in enumerate(cols):
                for x1 in cols[j + 1:]:
                    w = x1 - x0
                    if w < W * 0.08 or w > W * 0.6 or not 1.25 <= w / h <= 2.1:
                        continue
                    top = (hc[y0, x1] - hc[y0, x0]) / w
                    bot = (hc[y1, x1] - hc[y1, x0]) / w
                    lef = (vc[y1, x0] - vc[y0, x0]) / h
                    rig = (vc[y1, x1] - vc[y0, x1]) / h
                    score = round(min(top, bot, lef, rig), 1) + w * h / (W * H)   # bords nets d'abord, puis taille
                    if min(top, bot, lef, rig) >= 0.6 and score > best_score:
                        best, best_score = (x0, y0, w, h), score
    if not best:
        return None
    x, y, w, h = best
    return (round(float(x + 1) / W, 4), round(float(y + 1) / H, 4), round(float(w) / W, 4), round(float(h) / H, 4))

def find_camera(path, duration, count=8):
    """Place d'une caméra incrustée (par OBS ou autre) dans une vidéo, sans rien envoyer sur internet : on cherche
    un cadre qui ne bouge pas sur plusieurs images. (x, y, l, h) en fractions, ou None."""
    import numpy as np
    ff = ffmpeg_path()
    if not ff or duration <= 0:
        return None
    frames = []
    for k in range(count):
        t = duration * (k + 0.5) / count
        try:
            r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(path),
                                "-frames:v", "1", "-vf", "scale=320:180", "-pix_fmt", "gray", "-f", "rawvideo", "-"],
                               capture_output=True, timeout=60, creationflags=NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            continue
        if len(r.stdout) == 320 * 180:
            frames.append(np.frombuffer(r.stdout, dtype=np.uint8).reshape(180, 320))
    return find_rect(frames) if len(frames) >= 3 else None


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


def free_path(path):
    """Ce chemin, ou le même avec un numéro si le fichier existe déjà (jamais d'écrasement)."""
    p = Path(path)
    n = 2
    while p.exists():
        p = Path(path).with_name(f"{Path(path).stem} {n}{Path(path).suffix}")
        n += 1
    return str(p)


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


def atempo(rate):
    """Chaîne atempo pour une vitesse quelconque (chaque maillon entre 0,5 et 2)."""
    out, r = [], float(rate)
    while r > 2.0 + 1e-6:
        out.append("atempo=2.0")
        r /= 2.0
    while r < 0.5 - 1e-6:
        out.append("atempo=0.5")
        r /= 0.5
    if abs(r - 1.0) > 1e-6:
        out.append(f"atempo={r:.4f}")
    return out


ZOOM_RAMP = 0.35          # secondes pour entrer dans un zoom et en sortir (doux, comme CapCut)
TRANS_D = 0.25            # durée d'une transition (fondu, flash) de chaque côté de la coupe


def _zoom_chain(a, b, fx, size, punch):
    """Zoom sur un morceau [a, b] (temps d'origine) : agrandi puis recadré à la taille d'origine. punch : petit coup de
    zoom au début du morceau (transition « Coup de zoom »). Renvoie [] si rien à faire."""
    zs = [f for f in fx if f["kind"] == "zoom" and f["a"] < b and f["b"] > a]
    if not zs and not punch:
        return []
    w, h = size
    T = f"(t+{a:.3f})"
    zterm, xterm, yterm = ["1"], ["0.5"], ["0.5"]
    for f in zs:
        r = f"clip(min(({T}-{f['a']:.3f})/{ZOOM_RAMP},({f['b']:.3f}-{T})/{ZOOM_RAMP}),0,1)"
        zterm.append(f"{float(f['scale']) - 1:.3f}*{r}")
        xterm.append(f"{float(f['x']) - 0.5:.3f}*{r}")
        yterm.append(f"{float(f['y']) - 0.5:.3f}*{r}")
    if punch:
        zterm.append("0.25*clip(1-t/0.3,0,1)")
    z = "+".join(zterm)
    cx, cy = "+".join(xterm), "+".join(yterm)
    # crop garde pour in_w / in_h la taille du tout début (pas celle de l'image agrandie) : on la recalcule ici,
    # sinon tous les zooms partent en haut à gauche
    zw, zh = f"2*trunc({w}*({z})/2)", f"2*trunc({h}*({z})/2)"
    return [f"scale=w='{zw}':h='{zh}':eval=frame",
            f"crop=w={w}:h={h}:x='clip(({cx})*{zw}-{w}/2,0,{zw}-{w})':y='clip(({cy})*{zh}-{h}/2,0,{zh}-{h})'"]


def _look_chain(a, b, fx):
    from .subs import LOOKS
    out = []
    for f in fx:
        if f["kind"] == "look" and f["a"] < b and f["b"] > a and f.get("look") in LOOKS:
            out.append(f"{LOOKS[f['look']][1]}:enable='between(t,{max(0.0, f['a'] - a):.3f},{f['b'] - a:.3f})'")
    return out


def _trans_at(t, trans):
    for k, v in trans.items():
        if abs(float(k) - t) < 0.02:
            return v
    return None


def keep_trans(keep, trans):
    """(transition à l'entrée, transition à la sortie) de chaque morceau gardé. Une transition est notée sur un coup de
    ciseau : quand un morceau a été enlevé à cet endroit, elle peut être sur l'un ou l'autre bord."""
    out, n = [], len(keep)
    for i, k in enumerate(keep):
        a, b = k[0], k[1]
        before = _trans_at(a, trans) if i > 0 else None
        after = _trans_at(b, trans) if i < n - 1 else None
        if i > 0 and before is None and keep[i - 1][1] < a - 0.02:
            before = _trans_at(keep[i - 1][1], trans)
        if i < n - 1 and after is None and keep[i + 1][0] > b + 0.02:
            after = _trans_at(keep[i + 1][0], trans)
        out.append((before, after))
    return out


def trans_state(t, keep, trans):
    """Ce que les transitions font à l'image au temps t (vidéo d'origine), pour l'aperçu :
    (couleur "black" | "white" | None, opacité 0..1, agrandissement)."""
    if not trans:
        return None, 0.0, 1.0
    for (a, b, r), (before, after) in zip(keep, keep_trans(keep, trans)):
        if not a <= t < b:
            continue
        d = min(TRANS_D * r, (b - a) / 2)
        if before in ("fade", "flash") and t - a < d:
            return "black" if before == "fade" else "white", 1 - (t - a) / d, 1.0
        if after in ("fade", "flash") and b - t < d:
            return "black" if after == "fade" else "white", 1 - (b - t) / d, 1.0
        if before == "zoom" and t - a < 0.3:
            return None, 0.0, 1 + 0.25 * (1 - (t - a) / 0.3)
    return None, 0.0, 1.0


def music_gain(m, at):
    """Volume 0..1 d'une musique, at secondes après son début (fondus compris, comme à l'export)."""
    ln, g = float(m["len"]), 1.0
    if m.get("fade_in"):
        g = min(g, at / max(0.01, min(1.5, ln / 3)))
    if m.get("fade_out"):
        g = min(g, (ln - at) / max(0.01, min(2.0, ln / 3)))
    return max(0.0, min(1.0, g)) * float(m.get("vol", 0.6))


def group_overlays(items):
    """Émojis [(png, x, y, taille, début, fin)] : le même au même endroit n'est posé qu'une fois, avec tous ses moments
    (une longue vidéo a des centaines d'émojis, et chaque image posée ralentit l'export)."""
    groups = {}
    for png, x, y, size, a, b in items:
        groups.setdefault((png, int(round(x)), int(round(y)), int(round(size))), []).append((a, b))
    return [(*k, t[0][0], t[-1][1], {"times": t}) for k, t in groups.items()]


GRAPH_MAX = 20000         # au-delà, les filtres passent par un fichier : Windows refuse une commande de plus de 32 767 caractères


def graph_option(ff):
    """Option de ffmpeg pour lire les filtres dans un fichier (elle a changé de nom avec ffmpeg 7)."""
    try:
        r = subprocess.run([ff, "-version"], capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW,
                           encoding="utf-8", errors="replace")
        m = re.match(r"ffmpeg version n?(\d+)\.", r.stdout)
    except (OSError, subprocess.SubprocessError):
        m = None
    return "-filter_complex_script" if m and int(m.group(1)) < 7 else "-/filter_complex"


def shorten(cmd, folder):
    """Commande trop longue : filtres écrits dans folder/filtres.txt."""
    i = cmd.index("-filter_complex") if "-filter_complex" in cmd else -1
    if i < 0 or len(cmd[i + 1]) <= GRAPH_MAX:
        return cmd
    path = Path(folder, "filtres.txt")
    path.write_text(cmd[i + 1], encoding="utf-8")
    return cmd[:i] + [graph_option(cmd[0]), str(path)] + cmd[i + 2:]


def edit_command(ff, src, keep, dst, enc="libx264", box=None, ass=False, audio=True, overlays=(), extra=None,
                 quality="high", fps=None):
    """Commande ffmpeg du montage. keep : parties gardées [(début, fin)] ou [(début, fin, vitesse)] ; box : cadre 9:16
    (x, y, w, h) à agrandir en 1080x1920, {"cam", "game", "top"} (Caméra + jeu) ou "youtube" (1920x1080) ;
    ass : incruster subs.ass (dossier de travail de ffmpeg, polices dans ./fonts) ; overlays : images posées par-dessus
    (émojis) [(png, x, y, taille, début, fin)], temps de la vidéo finale ; extra : {fx, trans, music, voice, size}
    (effets, transitions, musiques, volume de la vidéo, taille de la vidéo d'origine).
    quality : light | normal | high | max ; fps : images par seconde (None = comme la vidéo).
    Une seule partie qui commence au début, sans rien d'autre : simple copie (instantané, sans perte)."""
    extra = extra or {}
    fx, trans, music = extra.get("fx") or [], extra.get("trans") or {}, extra.get("music") or []
    voice, size = float(extra.get("voice", 1.0)), extra.get("size")
    keep = [(k[0], k[1], k[2] if len(k) > 2 else 1.0) for k in keep]
    base = [ff, "-hide_banner", "-y", "-nostats", "-progress", "pipe:1", "-loglevel", "error"]
    enc_args = [*encoder_args(enc, "h264", quality), "-pix_fmt", "yuv420p"]
    aud = ["-c:a", "aac", "-b:a", "192k"]
    tail = ["-movflags", "+faststart", dst]
    post = []
    if box == "youtube":
        post.append("scale=1920:1080:force_original_aspect_ratio=decrease:flags=lanczos,"
                    "pad=1920:1080:(ow-iw)/2:(oh-ih)/2:black,setsar=1")
    elif isinstance(box, dict):               # modèle « Caméra + jeu » : {"cam": cadre, "game": cadre, "top": fraction}
        post.append(split_filter(box["cam"], box["game"], box["top"]))
    elif box:
        x, y, w, h = box
        post.append(f"crop={w}:{h}:{x}:{y},scale={TIKTOK_W}:{TIKTOK_H}:flags=lanczos,setsar=1")
    if ass:
        post.append("subtitles=subs.ass:fontsdir=fonts")
    if fps:
        post.append(f"fps={float(fps):g}")
    zoomy = any(f["kind"] == "zoom" for f in fx) or "zoom" in trans.values()
    plain = quality in ("high", "max") and not post and not overlays and not fx and not trans and not music and abs(voice - 1.0) < 1e-6
    if len(keep) == 1 and keep[0][0] <= COPY_TOLERANCE and keep[0][2] == 1.0 and plain:
        a, b, _r = keep[0]
        return base + ["-i", src, "-t", _ts(b - a), "-map", "0", "-c", "copy", "-movflags", "+faststart", dst]
    if zoomy and not size:
        size = video_size(src)

    parts, labels = [], ""
    n = len(keep)
    edges = keep_trans(keep, trans)
    for i, (a, b, r) in enumerate(keep):
        before, after = edges[i]
        L = b - a
        v = [f"trim=start={_ts(a)}:end={_ts(b)}", "setpts=PTS-STARTPTS"]
        if size:
            v += _zoom_chain(a, b, fx, size, before == "zoom")
        v += _look_chain(a, b, fx)
        d = min(TRANS_D * r, L / 2)
        if before in ("fade", "flash"):
            v.append(f"fade=t=in:st=0:d={d:.3f}:color={'black' if before == 'fade' else 'white'}")
        if after in ("fade", "flash"):
            v.append(f"fade=t=out:st={L - d:.3f}:d={d:.3f}:color={'black' if after == 'fade' else 'white'}")
        if r != 1.0:
            v.append(f"setpts=PTS/{r:.4f}")
        parts.append(f"[0:v:0]{','.join(v)}[v{i}]")
        labels += f"[v{i}]"
        if audio:
            ach = [f"atrim=start={_ts(a)}:end={_ts(b)}", "asetpts=PTS-STARTPTS"] + atempo(r)
            parts.append(f"[0:a:0]{','.join(ach)}[a{i}]")
            labels += f"[a{i}]"
    if n > 1:
        parts.append(f"{labels}concat=n={n}:v=1:a={1 if audio else 0}[vc]" + ("[ac]" if audio else ""))
    else:
        parts.append("[v0]null[vc]")
        if audio:
            parts.append("[a0]anull[ac]")
    parts.append(f"[vc]{','.join(post) if post else 'null'}[o0]")
    ins = ["-i", src]
    k0 = 1
    for k, ov in enumerate(overlays):
        png, x, y, sz, ta, tb = ov[:6]
        opt = ov[6] if len(ov) > 6 else {}               # photo / vidéo ajoutée : {"h": hauteur, "video": True, "trim": s}
        s_ = max(2, int(round(sz)))
        h_ = max(2, int(round(opt.get("h", sz))))
        if opt.get("video"):                             # la vidéo démarre à ta (temps de la vidéo finale)
            ins += ["-ss", f"{float(opt.get('trim', 0.0)):.3f}", "-i", png]
            parts.append(f"[{k0 + k}:v]setpts=PTS-STARTPTS+{ta:.3f}/TB,scale={s_ // 2 * 2}:{h_ // 2 * 2},format=rgba[e{k}]")
            eof = ":eof_action=pass"
        else:
            ins += ["-i", png]
            parts.append(f"[{k0 + k}:v]scale={s_}:{h_},format=rgba[e{k}]")
            eof = ""
        when = "+".join(f"between(t,{p:.3f},{q:.3f})" for p, q in opt.get("times") or [(ta, tb)])
        parts.append(f"[o{k}][e{k}]overlay=x={int(round(x))}:y={int(round(y))}{eof}:enable='{when}'[o{k + 1}]")
    vout = f"[o{len(overlays)}]"
    total = sum((b - a) / r for a, b, r in keep)
    # son : la vidéo (volume) + musiques (fondus, baisse sous la voix)
    k0 += len(overlays)
    mus = []
    for m_i, m in enumerate(music):
        ins += ["-i", m["path"]]
        ln = max(0.1, min(float(m["len"]), total - float(m["at"])))
        if ln <= 0.1:
            continue
        ch = [f"atrim=start={float(m.get('trim', 0)):.3f}:duration={ln:.3f}", "asetpts=PTS-STARTPTS",
              "aformat=sample_rates=48000:channel_layouts=stereo", f"volume={float(m.get('vol', 0.6)):.3f}"]
        if m.get("fade_in"):
            ch.append(f"afade=t=in:st=0:d={min(1.5, ln / 3):.3f}")
        if m.get("fade_out"):
            fo = min(2.0, ln / 3)
            ch.append(f"afade=t=out:st={ln - fo:.3f}:d={fo:.3f}")
        at = int(round(float(m["at"]) * 1000))
        ch.append(f"adelay={at}|{at}")
        parts.append(f"[{k0 + m_i}:a:0]{','.join(ch)}[m{m_i}]")
        mus.append((f"[m{m_i}]", bool(m.get("duck"))))
    amap = []
    if audio or mus:
        voice_lbl = None
        if audio:
            parts.append(f"[ac]aformat=sample_rates=48000:channel_layouts=stereo,volume={voice:.3f}[vo0]")
            voice_lbl = "[vo0]"
        duck = [l for l, d in mus if d]
        free = [l for l, d in mus if not d]
        mixed = []
        if duck and voice_lbl:
            parts.append(f"{voice_lbl}asplit=2[vo1][key]")
            parts.append(f"{''.join(duck)}amix=inputs={len(duck)}:normalize=0:duration=longest[dk]" if len(duck) > 1
                         else f"{duck[0]}anull[dk]")
            parts.append("[dk][key]sidechaincompress=threshold=0.02:ratio=10:attack=15:release=450[dkd]")
            voice_lbl = "[vo1]"
            mixed.append("[dkd]")
        else:
            free += duck
        srcs = ([voice_lbl] if voice_lbl else []) + mixed + free
        if len(srcs) > 1:
            parts.append(f"{''.join(srcs)}amix=inputs={len(srcs)}:normalize=0:duration=longest,"
                         f"apad,atrim=duration={total:.3f}[aout]")
        else:
            parts.append(f"{srcs[0]}apad,atrim=duration={total:.3f}[aout]")
        amap = ["-map", "[aout]", *aud]
    graph = ";".join(parts)
    return base + ins + ["-filter_complex", graph, "-map", vout, *amap, *enc_args, "-t", _ts(total), *tail]


class Export(QObject):
    """Lance un export en arrière-plan. progress : 0..1. done : chemin du fichier. failed : message."""
    progress = Signal(float)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, src, keep, box=None, ass=None, fonts=None, suffix=None, overlays=(), extra=None,
                 dst=None, quality="high", fps=None):
        """keep : parties gardées ; ass : texte du fichier de sous-titres ; fonts : dossier des polices ;
        extra : effets, transitions, musiques ; quality, fps (voir edit_command) ; dst : fichier voulu (un numéro s'ajoute
        s'il existe déjà), sinon à côté de la vidéo."""
        super().__init__()
        self.src, self.keep, self.box, self.ass, self.fonts = src, list(keep), box, ass, fonts
        self.overlays = list(overlays)
        self.extra = extra or {}
        self.want, self.quality, self.fps = dst, quality, fps
        self.suffix = suffix or ("YouTube" if box == "youtube" else "TikTok" if box else "montage" if self.extra.get("fx")
                                 or self.extra.get("music") or ass else "coupé")
        self.total = max(0.1, sum((k[1] - k[0]) / (k[2] if len(k) > 2 else 1.0) for k in self.keep))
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
        self.dst = free_path(self.want) if self.want else out_path(self.src, self.suffix)
        Path(self.dst).parent.mkdir(parents=True, exist_ok=True)
        cmd = edit_command(ff, self.src, self.keep, self.dst, enc, self.box, bool(self.ass), self.audio,
                           self.overlays, self.extra, self.quality, self.fps)
        if self.cwd is None and sum(map(len, cmd)) > GRAPH_MAX:
            self.cwd = tempfile.mkdtemp(prefix="cadre-st-")
        return shorten(cmd, self.cwd) if self.cwd else cmd

    def _attempt(self, cmd):
        log("montage : " + " ".join(f'"{a}"' if " " in a else a for a in cmd[1:]))
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW,
                                     cwd=self.cwd)
        if self.cancelled:                           # annulé pendant le lancement : cancel() n'avait encore rien à arrêter
            self.proc.kill()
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
        try:
            self._export(ff)
        except Exception as e:                       # disque plein, dossier protégé… : le dire, sans rester sur « en cours »
            log(f"montage échoué : {type(e).__name__} : {e}")
            self._clean()
            self._remove()
            if not self.cancelled:
                self.failed.emit(str(e) or type(e).__name__)

    def _clean(self):
        if self.cwd:
            shutil.rmtree(self.cwd, ignore_errors=True)

    def _export(self, ff):
        enc = detect_encoder()
        if self.cancelled:                           # « Annuler » avant même le départ de ffmpeg
            return
        ok, errors = self._attempt(self._command(ff, enc))
        if not ok and not self.cancelled and is_hw(enc):          # carte occupée ou pilote capricieux : le processeur prend le relais
            log(f"montage : échec avec {enc}, nouvel essai sur le processeur : {' '.join(errors)[-300:]}")
            self._remove()
            ok, errors = self._attempt(self._command(ff, "libx264"))
        self._clean()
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
