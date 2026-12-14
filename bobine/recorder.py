"""Enregistrement vidéo d'une zone de l'écran, avec ffmpeg. Encodage par la carte graphique quand c'est possible.
Capture : « duplication du bureau » (ddagrab, comme OBS) quand la zone tient sur un seul écran : l'image reste sur la carte
graphique jusqu'à l'encodeur, sans freiner un jeu. Sinon (zone à cheval sur deux écrans), ancienne capture GDI (gdigrab)."""
import os
import re
import shutil
import socket
import subprocess
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage

from .config import ROOT, log

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_job = {"handle": None}


def _bind_to_app(proc):
    """Lie ffmpeg à Bobine (objet tâche Windows « tuer à la fermeture ») : si Bobine disparaît, ffmpeg s'arrête au lieu de filmer
    seul indéfiniment. Le MP4 fragmenté reste lisible jusqu'à la dernière seconde écrite."""
    import ctypes
    from ctypes import wintypes

    k = ctypes.windll.kernel32
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.OpenProcess.restype = wintypes.HANDLE
    k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    if _job["handle"] is None:
        class Limits(ctypes.Structure):
            _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("flags", wintypes.DWORD), ("c", ctypes.c_size_t),
                        ("d", ctypes.c_size_t), ("e", wintypes.DWORD), ("f", ctypes.c_size_t), ("g", wintypes.DWORD),
                        ("h", wintypes.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("basic", Limits), ("io", ctypes.c_uint64 * 6), ("p", ctypes.c_size_t * 4)]

        job = k.CreateJobObjectW(None, None)
        info = Extended()
        info.basic.flags = 0x2000                         # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
        _job["handle"] = job                             # jamais fermé : Windows le ferme quand Bobine s'arrête
    h = k.OpenProcess(0x0100 | 0x0001, False, proc.pid)  # SET_QUOTA | TERMINATE
    if h:
        ok = k.AssignProcessToJobObject(_job["handle"], h)
        k.CloseHandle(h)
        return bool(ok)
    return False
_encoder = {"name": None}
_dda = {"ok": None}
_mics = {"list": None}
_tqs = {"ok": None}


def queue_args(n):
    """-thread_queue_size n devant une entrée, si ce ffmpeg le connaît encore : les versions 9.1 et suivantes l'ont retiré des
    entrées (elles gèrent leurs files d'attente seules) et refusent tout l'enregistrement s'il est là."""
    if _tqs["ok"] is None:
        ff, ok = ffmpeg_path(), False
        if ff:
            try:
                ok = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-thread_queue_size", "8", "-i",
                                     "anullsrc", "-t", "0.01", "-f", "null", "-"], capture_output=True, timeout=15,
                                    creationflags=NO_WINDOW).returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                pass
        _tqs["ok"] = ok
    return ["-thread_queue_size", str(n)] if _tqs["ok"] else []


def ffmpeg_path():
    """ffmpeg livré avec l'installeur, sinon celui du PATH. None si introuvable."""
    bundled = ROOT / "bin" / "ffmpeg.exe"
    return str(bundled) if bundled.exists() else shutil.which("ffmpeg")


def detect_encoder(force=False):
    """'h264_nvenc' si la carte NVIDIA sait encoder (aucune charge processeur pendant un jeu), sinon 'libx264'."""
    if _encoder["name"] and not force:
        return _encoder["name"]
    ff, name = ffmpeg_path(), "libx264"
    if ff:
        try:
            r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.2",
                                "-c:v", "h264_nvenc", "-f", "null", "-"], capture_output=True, timeout=15, creationflags=NO_WINDOW)
            if r.returncode == 0:
                name = "h264_nvenc"
        except (OSError, subprocess.TimeoutExpired):
            pass
    _encoder["name"] = name
    log(f"encodeur vidéo : {name}")
    return name


def dxgi_outputs():
    """Écrans vus par la duplication du bureau, dans l'ordre de ddagrab (output_idx) : [(gauche, haut, droite, bas, rotation)].
    Lus sur la carte graphique par défaut, celle qu'ouvre ffmpeg. Liste vide si impossible."""
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    class Desc(ctypes.Structure):
        _fields_ = [("name", wintypes.WCHAR * 32), ("rect", wintypes.RECT), ("attached", wintypes.BOOL),
                    ("rotation", ctypes.c_int), ("monitor", wintypes.HANDLE)]

    def call(obj, index, *args, restype=ctypes.c_long, argtypes=()):
        fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0][index])
        return fn(obj, *args)

    out = []
    try:
        iid = GUID(0x770AAE78, 0xF26F, 0x4DBA, (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))  # IDXGIFactory1
        factory = ctypes.c_void_p()
        if ctypes.windll.dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(factory)) != 0:
            return []
        adapter = ctypes.c_void_p()
        if call(factory, 12, 0, ctypes.byref(adapter), argtypes=(ctypes.c_uint, ctypes.c_void_p)) == 0:   # EnumAdapters1(0)
            i = 0
            while True:
                output = ctypes.c_void_p()
                if call(adapter, 7, i, ctypes.byref(output), argtypes=(ctypes.c_uint, ctypes.c_void_p)) != 0:  # EnumOutputs
                    break
                d = Desc()
                if call(output, 7, ctypes.byref(d), argtypes=(ctypes.c_void_p,)) == 0:                     # GetDesc
                    r = d.rect
                    out.append((r.left, r.top, r.right, r.bottom, d.rotation))
                call(output, 2, restype=ctypes.c_ulong)                                                     # Release
                i += 1
            call(adapter, 2, restype=ctypes.c_ulong)
        call(factory, 2, restype=ctypes.c_ulong)
    except (OSError, AttributeError, ValueError):
        return []
    return out


def dda_target(x, y, w, h, outputs=None):
    """(output_idx, décalage x, décalage y) si la zone tient entière sur un seul écran non pivoté, sinon None."""
    for i, (left, top, right, bottom, rot) in enumerate(dxgi_outputs() if outputs is None else outputs):
        if rot in (0, 1) and left <= x and top <= y and x + w <= right and y + h <= bottom:
            return i, x - left, y - top
    return None


def detect_dda(enc, force=False):
    """La duplication du bureau marche-t-elle ici avec cet encodeur (ffmpeg 6+, Windows 8+, carte compatible) ? Testé une fois.
    Vérifie aussi si l'image peut être réduite sur la carte graphique (scale_d3d11), pour les définitions 1080p / 720p."""
    if _dda["ok"] is not None and not force:
        return _dda["ok"]
    ff, ok = ffmpeg_path(), False
    _dda["gpu_scale"] = False

    def probe(vf, pix=()):
        r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", *HW_DEVICE, "-filter_complex",
                            ",".join(["ddagrab=framerate=30:video_size=256x256", *vf]) + "[v]", "-map", "[v]",
                            "-frames:v", "5", *encoder_args(enc), *pix, "-f", "null", "-"],
                           capture_output=True, timeout=20, creationflags=NO_WINDOW)
        return r.returncode == 0, r.stderr.decode("utf-8", "replace").strip()[-200:]

    if ff and dxgi_outputs():
        try:
            ok, err = probe([] if is_hw(enc) else ["hwdownload", "format=bgra"], () if is_hw(enc) else ("-pix_fmt", "yuv420p"))
            if not ok:
                log(f"duplication du bureau indisponible : {err}")
            elif is_hw(enc):
                _dda["gpu_scale"] = probe(["scale_d3d11=width=128:height=128"])[0]
        except (OSError, subprocess.TimeoutExpired):
            pass
    _dda["ok"] = ok
    log(f"capture : {'duplication du bureau (ddagrab)' if ok else 'GDI (gdigrab)'}"
        + (", réduction sur la carte graphique" if _dda.get("gpu_scale") else ""))
    return ok


def is_hw(enc):
    return enc.endswith("_nvenc")


def scaled_size(w, h, max_h):
    """Taille de sortie pour une définition maximale (1080, 720…) ; 0 = taille d'origine. Jamais agrandie, toujours paire."""
    if not max_h or h <= max_h:
        return None
    return even(round(w * max_h / h)), even(max_h)


# carte graphique ouverte par ffmpeg avant tout le reste : la créer prend ~0,2 s (bien plus quand un jeu l'occupe), et si
# ddagrab le faisait lui-même au départ, l'image commencerait d'autant après le son
HW_DEVICE = ["-init_hw_device", "d3d11va=cadre", "-filter_hw_device", "cadre"]


def video_filters(enc, dda, size=None):
    """Avec ddagrab, l'image arrive sur la carte graphique : NVENC la prend telle quelle (réduite sur place si besoin) ;
    l'encodage par le processeur doit d'abord la rapatrier."""
    scale = f"scale={size[0]}:{size[1]}:flags=fast_bilinear" if size else None     # bicubique : 2,3 fois plus de processeur
    if dda and is_hw(enc):
        if not size:
            return []
        if _dda.get("gpu_scale"):
            return [f"scale_d3d11=width={size[0]}:height={size[1]}"]
        return ["hwdownload", "format=bgra", scale]
    return [c for c in ("hwdownload,format=bgra" if dda else None, scale) if c]


def video_codec_args(enc, dda, codec="h264", quality="normal"):
    return encoder_args(enc, codec, quality) + ([] if dda and is_hw(enc) else ["-pix_fmt", "yuv420p"])


QUALITY = {"light": 28, "normal": 23, "high": 19, "max": 16}     # plus petit = plus net (et plus lourd)


def encoder_args(name, codec="h264", quality="normal"):
    """Réglages façon OBS : qualité constante (CQ / CRF), la taille du fichier suit ce qui se passe à l'écran.
    H.265 : même qualité pour des fichiers environ deux fois plus légers, lu par Windows 10/11 et les téléphones récents."""
    q = QUALITY.get(quality, 23)
    hevc = codec == "hevc"
    tag = ["-tag:v", "hvc1"] if hevc else []
    if is_hw(name):
        preset = "p5" if q <= 19 else "p4"
        return ["-c:v", "hevc_nvenc" if hevc else "h264_nvenc", "-preset", preset, "-rc", "vbr", "-cq", str(q), "-b:v", "0", *tag]
    if hevc:
        return ["-c:v", "libx265", "-preset", "fast", "-crf", str(q + 2), *tag]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(q)]


def list_mics():
    """Noms des micros (DirectShow) lus dans la sortie de ffmpeg ; liste vide si ffmpeg est introuvable."""
    ff = ffmpeg_path()
    if not ff:
        return []
    try:
        r = subprocess.run([ff, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"], capture_output=True, text=True,
                           timeout=15, creationflags=NO_WINDOW, encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return []
    return list(dict.fromkeys(re.findall(r'"([^"]+)"\s+\(audio\)', r.stderr)))


def list_cameras():
    """Noms DirectShow des caméras (pour les mettre dans le film avec ffmpeg)."""
    ff = ffmpeg_path()
    if not ff:
        return []
    try:
        r = subprocess.run([ff, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"], capture_output=True, text=True,
                           timeout=15, creationflags=NO_WINDOW, encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return []
    return list(dict.fromkeys(re.findall(r'"([^"]+)"\s+\(video\)', r.stderr)))


def pick_camera(names, want=""):
    """La caméra voulue si elle est là ; sinon la première vraie webcam, pas une caméra virtuelle (OBS, Elgato Virtual…),
    qui n'envoie souvent rien."""
    if not names:
        return None
    if want:
        hit = next((n for n in names if n == want), None) or \
            next((n for n in names if want.lower() in n.lower() or n.lower() in want.lower()), None)
        if hit:
            return hit
    return next((n for n in names if "virtual" not in n.lower()), names[0])


def mics(refresh=False):
    """Micros disponibles, lus une fois puis gardés en mémoire."""
    if refresh or _mics["list"] is None:
        _mics["list"] = list_mics()
    return _mics["list"]


def _mic_key(name):
    """Nom simplifié : Windows ajoute parfois « 2- » ou « 3- » devant un micro rebranché ou après un redémarrage."""
    return re.sub(r"\s+", " ", re.sub(r"(^|\()\s*\d+\s*-\s*", r"\1", name)).strip().casefold()


def find_mic(saved, names):
    """Nom actuel du micro choisi : le même nom, ou le même micro renommé par Windows (« 2- … »). None s'il n'est pas là."""
    if not saved:
        return None
    if saved in names:
        return saved
    key = _mic_key(saved)
    return next((n for n in names if _mic_key(n) == key), None)


def build_command(ff, enc, fps, cursor, x, y, w, h, path, mic=None, mic_gain=1.0, port=None, sys_gain=1.0, sys_rate=48000, dda=None,
                  codec="h264", quality="normal", max_h=0, audio_kbps=160, loops=None, cam=None, preview=None, cam_delay=0):
    """Ligne de commande ffmpeg : image de l'écran, micro (DirectShow) et son de l'ordinateur (flux local), mixés dans un seul MP4.
    dda = (output_idx, x, y) : capture par duplication du bureau sur cet écran ; None : capture GDI.
    loops = [(port, fréquence)] : une entrée par sortie son enregistrée (port/sys_rate : une seule, ancienne forme)."""
    if loops is None:
        loops = [(port, sys_rate)] if port else []
    # ffmpeg ouvre ses entrées l'une après l'autre et chacune démarre à zéro. Le son d'abord (le micro met ~0,4 s à s'ouvrir),
    # l'image ensuite : avec ddagrab, c'est une source du graphe de filtres, qui démarre au moment où tout est ouvert, sur une
    # carte graphique déjà prête. L'image ouverte en premier donnait une première image figée puis un trou au début, et un son
    # décalé d'autant.
    # -stats_period : ffmpeg ne regarde la touche q (arrêt) qu'à ce rythme (0,5 s par défaut, le fichier finissait après la barre)
    cmd = [ff, "-hide_banner", "-loglevel", "level+info", "-nostats", "-stats_period", "0.05", "-y", *(HW_DEVICE if dda else [])]
    inputs = []                                          # (indice d'entrée, volume)
    # caméra + micro : une seule entrée DirectShow pour les deux (comme OBS, une seule horloge pour toutes les sources).
    # Deux entrées séparées repartaient chacune de zéro à leur ouverture : la webcam s'ouvre ~0,5 s après le micro,
    # et la voix arrivait en retard sur les lèvres d'autant.
    together = bool(cam and mic)
    if together:
        cmd += ["-f", "dshow", *queue_args(1024), "-rtbufsize", "256M", "-audio_buffer_size", "50",
                "-i", f"video={cam[0]}:audio={mic}"]
        inputs.append((len(inputs), mic_gain))
    elif mic:
        # horodatage par l'horloge du micro lui-même, et non au moment où ffmpeg le lit : pendant l'enregistrement de l'image,
        # ffmpeg lit le micro par paquets irréguliers, et l'heure de lecture faisait couper le son ~3 fois par seconde
        cmd += ["-f", "dshow", *queue_args(1024), "-rtbufsize", "16M", "-audio_buffer_size", "50", "-i", f"audio={mic}"]
        inputs.append((len(inputs), mic_gain))
    for lport, lrate in loops:
        # flux continu (les silences sont comblés à la source) : l'horodatage suit le nombre d'échantillons, à partir de la
        # connexion de ffmpeg, qui démarre l'image aussitôt après
        cmd += ["-f", "s16le", *queue_args(1024), "-ar", str(lrate), "-ac", "2", "-i", f"tcp://127.0.0.1:{lport}"]
        inputs.append((len(inputs), sys_gain))
    chain = video_filters(enc, bool(dda), scaled_size(w, h, max_h))
    size = scaled_size(w, h, max_h)
    if dda and dda[0] == "gfx":
        # une seule fenêtre (comme la « capture de jeu » d'OBS) : Windows.Graphics.Capture, image sur la carte graphique
        source = (f"gfxcapture=hwnd={dda[1]}:max_framerate={fps}:capture_cursor={1 if cursor else 0}"
                  f":width=-2:height=-2")
    elif dda:
        idx, dx, dy = dda
        source = f"ddagrab=output_idx={idx}:framerate={fps}:draw_mouse={1 if cursor else 0}:offset_x={dx}:offset_y={dy}:video_size={w}x{h}"
    else:
        cmd += ["-f", "gdigrab", *queue_args(64), "-framerate", str(fps), "-draw_mouse", "1" if cursor else "0",
                "-offset_x", str(x), "-offset_y", str(y), "-video_size", f"{w}x{h}", "-i", "desktop"]
        source = f"[{len(inputs)}:v]null"
    on_gpu = False                                       # l'image finale est-elle encore sur la carte graphique ?
    if cam:
        # caméra incrustée (comme une source caméra d'OBS) : cam = (nom DirectShow, x, y, largeur, hauteur) en fractions.
        # Ses horodatages sont gardés tels quels : même horloge que le micro (DirectShow), donc la bouche reste calée sur la voix.
        # Les filtres nommés (@cam) reçoivent des ordres pendant l'enregistrement : la caméra se déplace en direct.
        name, fx, fy, fw, fh = cam[:5]
        flip = "hflip," if len(cam) > 5 and cam[5] else ""
        if together:
            ci = 0                                       # la caméra est l'image de l'entrée du micro
        else:
            ci = len(inputs) + (0 if dda else 1)
            cmd += ["-f", "dshow", *queue_args(64), "-rtbufsize", "256M", "-i", f"video={name}"]
        # décalage réglable (comme le « décalage de synchronisation » d'OBS) : positif = la caméra arrive plus tard
        delay = f"setpts=PTS+{cam_delay / 1000:g}/TB," if cam_delay else ""
        cw, ch = max(16, round(w * fw) // 2 * 2), max(16, round(h * fh) // 2 * 2)
        scr = (source + ",hwdownload") if dda else source
        tail = f",scale={size[0]}:{size[1]}:flags=fast_bilinear" if size else ""
        parts = [f"{scr},format=bgra[scr]",
                 f"[{ci}:v]{delay}{flip}scale={cw}:{ch}:force_original_aspect_ratio=increase,crop={cw}:{ch},"
                 f"pad={cw + 6}:{ch + 6}:3:3:white,format=bgra[cam]",
                 f"[scr][cam]overlay@cam=x={round(w * fx) - 3}:y={round(h * fy) - 3}:eof_action=repeat:repeatlast=1{tail}"]
    else:
        parts = [",".join([source, *chain])]
        on_gpu = bool(dda) and not any(c.startswith("hwdownload") for c in chain)
    if preview:
        # aperçu (comme OBS) : l'image même qui part à l'encodeur, caméra comprise, à la taille de la fenêtre d'aperçu.
        # Rapatriée de la carte graphique seulement à ce rythme-là, réduite sur le processeur, lue en continu par Bobine.
        pw, ph, pfps = preview
        get = "hwdownload,format=bgra," if on_gpu else ""
        parts[-1] += (f",split=2[v][p];[p]fps={pfps},{get}scale={pw}:{ph}:flags=bilinear,format=bgra[pv]")
    else:
        parts[-1] += "[v]"
    graphs = [";".join(parts)]                           # l'image seule dans son graphe : elle démarre sans attendre le son
    maps = ["-map", "[v]"]
    if inputs:
        # micro et son de l'ordinateur calés sur l'image : une petite dérive d'horloge est rattrapée en douceur
        # le micro (entrée 0) a un volume nommé : le mélangeur le change en direct (ordre « volume » envoyé à ffmpeg)
        parts = [f"[{i}:a]volume{'@mic' if mic and i == 0 else ''}={g:g},aresample=48000:async=1000[a{i}]" for i, g in inputs]
        if len(inputs) >= 2:
            parts.append("".join(f"[a{i}]" for i, _ in inputs) + f"amix=inputs={len(inputs)}:duration=longest:normalize=0[aout]")
            out = "[aout]"
        else:
            out = f"[a{inputs[0][0]}]"
        graphs.append(";".join(parts))
        maps += ["-map", out, "-c:a", "aac", "-b:a", f"{audio_kbps}k"]
    # MP4 fragmenté, une image clé toutes les 2 s : lisible même si l'enregistrement est interrompu brutalement. En-tête écrit
    # avec le premier fragment (delay_moov) et non vide d'avance : il peut alors dire que l'image commence à 0 malgré le décalage
    # des images B de l'encodeur, sinon l'image partait 83 ms après le son.
    vca = video_codec_args(enc, bool(dda), codec, quality)
    if cam and "-pix_fmt" not in vca:
        vca += ["-pix_fmt", "yuv420p"]                   # image revenue sur le processeur pour l'incrustation
    # MKV (au choix) : lisible lui aussi même après une coupure brutale. Toujours 5 arguments en fin (le replay les remplace).
    tail = (["-f", "matroska", "-flush_packets", "1", path] if str(path).lower().endswith(".mkv") else
            ["-movflags", "+frag_keyframe+delay_moov+default_base_moof", "-flush_packets", "1", path])
    extra = ["-map", "[pv]", "-c:v", "rawvideo", "-f", "rawvideo", "pipe:1"] if preview else []
    return cmd + [a for g in graphs for a in ("-filter_complex", g)] + [*maps, *vca, "-g", str(fps * 2), *tail, *extra]


def preview_size(w, h, max_h, width):
    """Taille de l'image d'aperçu envoyée par ffmpeg : celle de la fenêtre d'aperçu (jamais plus que la vidéo), paire."""
    size = scaled_size(w, h, max_h) or (w, h)
    width = max(320, min(size[0], int(width)))
    return width // 2 * 2, max(2, round(width * size[1] / size[0]) // 2 * 2)


def output_gain(cfg, device):
    """Volume réglé dans le mélangeur pour cette sortie (muet = 0). Ancien réglage commun en repli."""
    key = device or ""
    if cfg["rec_mutes"].get(key):
        return 0.0
    return float(cfg["rec_output_gains"].get(key, cfg["rec_sys_gain"]))


def mic_volume(cfg):
    return 0.0 if cfg["rec_mutes"].get("@mic") else float(cfg["rec_mic_gain"])


class OutputMeter:
    """Niveau crête d'une sortie son (0..1), lu à part (WASAPI loopback) pour les vu-mètres du mélangeur."""

    def __init__(self, device=None):
        self.level = 0.0
        self._pa = self._stream = None
        try:
            import numpy as np
            import pyaudiowpatch as pa

            self._np = np
            self._pa = pa.PyAudio()
            dev = None
            if device:
                dev = next((d for d in self._pa.get_loopback_device_info_generator()
                            if d["name"].replace(" [Loopback]", "") == device), None)
            else:
                dev = self._pa.get_default_wasapi_loopback()
            if dev is None:
                raise OSError(f"sortie « {device} » introuvable")
            ch = max(1, int(dev["maxInputChannels"]))
            rate = int(dev["defaultSampleRate"])
            self._stream = self._pa.open(format=pa.paFloat32, channels=ch, rate=rate, input=True,
                                         input_device_index=dev["index"], frames_per_buffer=int(rate * 0.02),
                                         stream_callback=self._on_audio)
        except Exception as e:
            log(f"vu-mètre indisponible ({device or 'sortie par défaut'}) : {e}")
            self.close()

    def _on_audio(self, data, frames, _info, _status):
        x = self._np.frombuffer(data, dtype=self._np.float32)
        self.level = float(min(1.0, self._np.abs(x).max())) if x.size else 0.0
        return (None, 0)

    def read(self):
        v = self.level
        self.level *= 0.85                               # retombe doucement quand Windows n'envoie plus rien
        return v

    def close(self):
        try:
            if self._stream is not None:
                self._stream.stop_stream()
                self._stream.close()
            if self._pa is not None:
                self._pa.terminate()
        except Exception:
            pass
        self._stream = self._pa = None


def list_outputs():
    """Sorties son de Windows qu'on peut enregistrer (ex. les sorties Game, Chat, Media de SteelSeries Sonar). Liste vide si
    impossible."""
    try:
        import pyaudiowpatch as pa

        p = pa.PyAudio()
        try:
            names = [d["name"].replace(" [Loopback]", "") for d in p.get_loopback_device_info_generator()]
        finally:
            p.terminate()
    except Exception as e:
        log(f"sorties son illisibles : {e}")
        return []
    return list(dict.fromkeys(names))


class Loopback(threading.Thread):
    """Son de l'ordinateur (WASAPI loopback, comme OBS) envoyé à ffmpeg par une connexion locale (ffmpeg vient s'y brancher).
    Le périphérique est lu dans son propre format (souvent 48 ou 96 kHz, 2 à 8 canaux), ramené en stéréo. Windows n'envoie rien
    quand rien ne joue : le flux est alors complété par du silence, calé sur l'horloge, pour que le son reste continu et synchrone."""

    BEHIND = 0.12                                      # retard toléré avant de combler par du silence (s)

    def __init__(self, gain=1.0, device=None):
        super().__init__(daemon=True)
        self.gain, self.device = gain, device              # device : nom de la sortie, None = sortie par défaut
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(1)
        self.server.settimeout(0.05)
        self.port = self.server.getsockname()[1]
        self.ready, self.error = threading.Event(), None
        self.halt = threading.Event()
        self.sock = None
        self.rate = 48000
        self.channels = 2
        self.chunks = []
        self.lock = threading.Lock()
        self.t0 = None
        self.last = 0.0                                  # heure du dernier paquet reçu de Windows

    def mark_start(self):
        """Le son compte à partir d'ici : quand ffmpeg se branche, juste avant d'ouvrir l'image."""
        with self.lock:
            self.chunks.clear()
            self.t0 = time.perf_counter()

    def open(self):
        """Ouvre le périphérique (dans le thread appelant) : lève une exception s'il est indisponible."""
        import pyaudiowpatch as pa

        self.pa = pa.PyAudio()
        dev = None
        if self.device:
            dev = next((d for d in self.pa.get_loopback_device_info_generator()
                        if d["name"].replace(" [Loopback]", "") == self.device), None)
            if dev is None:
                raise OSError(f"sortie « {self.device} » introuvable")
        else:
            dev = self.pa.get_default_wasapi_loopback()
        self.rate, self.channels = int(dev["defaultSampleRate"]), max(1, int(dev["maxInputChannels"]))
        self.stream = self.pa.open(format=pa.paFloat32, channels=self.channels, rate=self.rate, input=True,
                                   input_device_index=dev["index"], frames_per_buffer=int(self.rate * 0.02),
                                   stream_callback=self._on_audio)
        log(f"son de l'ordinateur : {dev['name']} {self.rate} Hz {self.channels} canaux")

    def _on_audio(self, data, frames, _info, _status):
        with self.lock:
            self.chunks.append(data)
            self.last = time.perf_counter()
        return (None, 0)                                 # paContinue

    def _stereo(self, raw):
        import numpy as np

        x = np.frombuffer(raw, dtype=np.float32).reshape(-1, self.channels)
        if self.channels == 1:
            st = np.repeat(x, 2, axis=1)
        else:
            st = x[:, :2].copy()
            if self.channels >= 3:                       # centre (dialogues)
                st += 0.707 * x[:, 2:3]
            if self.channels >= 6:                       # arrière / côtés : 5.1 et 7.1
                for left, right in ((4, 5), (6, 7)):
                    if right < self.channels:
                        st[:, 0] += 0.5 * x[:, left]
                        st[:, 1] += 0.5 * x[:, right]
        st = np.clip(st * self.gain, -1.0, 1.0)
        return (st * 32767).astype("<i2").tobytes()

    def run(self):
        try:
            self.open()
            self.ready.set()                             # ffmpeg peut démarrer avec le bon format
            end = time.perf_counter() + 15                # ffmpeg ouvre d'abord le micro (~0,4 s)
            while self.sock is None:
                if self.halt.is_set():
                    return
                if time.perf_counter() > end:
                    raise OSError("ffmpeg ne s'est pas branché")
                try:
                    self.sock, _ = self.server.accept()
                except (socket.timeout, BlockingIOError):
                    pass
            self.sock.settimeout(None)
            self.mark_start()                            # ffmpeg ouvre l'image aussitôt : même point de départ
            t0, sent = self.t0, 0
            while not self.halt.is_set():
                time.sleep(0.02)
                with self.lock:
                    chunks, self.chunks = self.chunks, []
                for raw in chunks:
                    out = self._stereo(raw)
                    self.sock.sendall(out)
                    sent += len(out) // 4
                now = time.perf_counter()
                due = int((now - t0) * self.rate)
                # silence seulement si Windows n'envoie vraiment plus rien : un simple retard (jeu qui charge le processeur,
                # horloge de la carte son un peu plus lente) ne doit pas glisser de trou au milieu du son
                if due - sent > self.BEHIND * self.rate and now - self.last > self.BEHIND:
                    gap = due - sent - int(0.04 * self.rate)
                    self.sock.sendall(bytes(gap * 4))
                    sent += gap
        except Exception as e:                           # ffmpeg qui se ferme, périphérique retiré…
            if not self.halt.is_set():
                self.error = str(e) or type(e).__name__
                log(f"son de l'ordinateur : {self.error}")
        finally:
            self.ready.set()
            self.close()
            try:
                self.stream.stop_stream()
                self.stream.close()
                self.pa.terminate()
            except Exception:
                pass

    def close(self):
        self.halt.set()
        for s in (self.sock, self.server):
            try:
                if s:
                    s.close()
            except OSError:
                pass


def even(n):
    return max(2, n - n % 2)


def parse_duration(text):
    """Durée en secondes depuis la sortie de `ffmpeg -i fichier` (« Duration: 00:00:03.04 »), ou None."""
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else None


def media_duration(path):
    ff = ffmpeg_path()
    if not ff:
        return None
    try:
        r = subprocess.run([ff, "-hide_banner", "-i", path], capture_output=True, text=True, timeout=15,
                           creationflags=NO_WINDOW, encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return None
    return parse_duration(r.stderr)


def video_frame(path, seconds=0.3):
    """Une image de la vidéo (octets PNG) pour la miniature, ou None."""
    ff = ffmpeg_path()
    if not ff:
        return None
    try:
        r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-ss", str(seconds), "-i", path, "-frames:v", "1",
                            "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, timeout=20, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout or None


class Recorder(QObject):
    stopped = Signal(str, float)        # chemin, durée en secondes
    failed = Signal(str)
    preview_image = Signal(QImage)      # image d'aperçu envoyée par ffmpeg (fil de lecture → fenêtre d'aperçu)

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.proc = None
        self.path = None
        self.t0 = 0.0
        self.active = False
        self._thread = None
        self.loop = None
        self.cam = None                 # caméra incrustée par ffmpeg : (nom, x, y, l, h) en fractions de l'image
        self.preview_width = 0          # largeur voulue par la fenêtre d'aperçu (0 : pas d'aperçu envoyé par ffmpeg)
        self.preview = None             # (l, h, i/s) de l'image d'aperçu que ffmpeg envoie
        self._cmd_lock = threading.Lock()                # écriture sur l'entrée de ffmpeg (ordres, q)
        self._cmd_cv = threading.Condition()
        self._cmds = {}                 # ordres en attente : (filtre, ordre) → valeur, seule la dernière compte
        self._acked = threading.Event()
        self._size = (0, 0)             # taille capturée (avant réduction) : repère des ordres envoyés à la caméra
        self.window = None              # fenêtre seule (hwnd), sinon l'écran ou une zone
        self.segments = None            # replay : dossier où ffmpeg écrit en boucle des morceaux de 2 s (sinon un MP4)
        self.segment_count = 0
        self.loops = []
        self.audio = ""              # « micro + son », « micro », « son » ou vide
        self.notice = ""             # message à montrer si une source audio a dû être abandonnée

    def start(self, x, y, w, h, path):
        """Enregistre la zone (pixels physiques du bureau virtuel) vers `path`. Lève RuntimeError si impossible."""
        ff = ffmpeg_path()
        if not ff:
            raise RuntimeError("ffmpeg est introuvable")
        w, h = even(w), even(h)
        self._size = (w, h)
        self.preview = None
        if self.preview_width and not self.segments:
            self.preview = (*preview_size(w, h, self.cfg["rec_height"], self.preview_width), min(60, self.cfg["fps"]))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        enc = detect_encoder()
        saved = self.cfg["rec_mic"]
        mic = find_mic(saved, mics())
        if saved and not mic:                          # liste lue trop tôt (démarrage de Windows) : on la relit avant d'abandonner
            mic = find_mic(saved, mics(refresh=True))
        if saved and not mic:
            log(f"micro « {saved} » introuvable : enregistrement sans micro")
            self.notice = f"Micro « {saved} » introuvable : enregistré sans micro."
        elif saved and mic != saved:
            log(f"micro renommé par Windows : « {saved} » devient « {mic} »")
            self.cfg.set("rec_mic", mic)
        self.loops = []
        if self.cfg["rec_system"]:
            for device in (self.cfg["rec_outputs"] or [None]):     # une ou plusieurs sorties, ou celle par défaut
                loop = Loopback(output_gain(self.cfg, device), device)
                loop.start()
                loop.ready.wait(4)
                if loop.error or not loop.ready.is_set() or not loop.is_alive():
                    log(f"son de l'ordinateur indisponible ({device or 'par défaut'}) : {loop.error}")
                    self.notice = f"Son « {device or 'par défaut'} » indisponible : enregistré sans."
                    loop.close()
                else:
                    self.loops.append(loop)
        self.loop = self.loops[0] if self.loops else None
        self.audio = " + ".join(t for t, on in (("micro", bool(mic)), ("son", bool(self.loops))) if on)
        dda = ("gfx", self.window) if self.window else dda_target(x, y, w, h) if detect_dda(enc) else None
        cmd = build_command(ff, enc, self.cfg["fps"], self.cfg["cursor"], x, y, w, h, path, mic=mic, mic_gain=mic_volume(self.cfg),
                            loops=[(lp.port, lp.rate) for lp in self.loops], dda=dda, codec=self.cfg["rec_codec"],
                            quality=self.cfg["rec_quality"], max_h=self.cfg["rec_height"], audio_kbps=self.cfg["rec_audio_kbps"],
                            cam=None if self.segments else self.cam, preview=self.preview,
                            cam_delay=self.cfg["cam_delay"])
        log(f"enregistrement : {w}x{h} en ({x},{y}), {self.cfg['fps']} i/s, {enc}, "
            f"capture {'fenêtre (gfxcapture)' if dda and dda[0] == 'gfx' else 'ddagrab écran ' + str(dda[0]) if dda else 'gdigrab'}, {self.cfg['rec_codec']} {self.cfg['rec_quality']} "
            f"{self.cfg['rec_height'] or 'origine'}, audio : {self.audio or 'aucun'}")
        if self.segments:
            # replay : morceaux MPEG-TS de 2 s (une image clé toutes les 2 s), réécrits en boucle, rien ne grossit
            cmd = cmd[:-5] + ["-f", "segment", "-segment_time", "2", "-segment_wrap", str(self.segment_count),
                              "-segment_format", "mpegts", "-reset_timestamps", "1",
                              os.path.join(self.segments, "morceau%03d.ts")]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW,
                                     stdout=subprocess.PIPE if self.preview else subprocess.DEVNULL)
        if self.preview:
            threading.Thread(target=self._read_preview, args=(self.proc, self.preview), daemon=True).start()
        self._cmds.clear()
        threading.Thread(target=self._send_loop, args=(self.proc,), daemon=True).start()
        if not _bind_to_app(self.proc):
            log("ffmpeg n'a pas pu être lié à Bobine (objet tâche)")
        self.path, self.t0, self.active = path, None, True
        self._launched = time.time()
        self._stderr = []
        threading.Thread(target=self._read_log, args=(self.proc,), daemon=True).start()
        self._poll = QTimer(self)                       # ffmpeg qui s'arrête seul = problème à signaler
        self._poll.setInterval(500)
        self._poll.timeout.connect(self._check)
        self._poll.start()

    def _read_log(self, proc):
        """Lit ce que dit ffmpeg : le film commence vraiment quand toutes les entrées sont ouvertes (« Press [q] »), c'est là que
        le chronomètre de la barre démarre, pour qu'il corresponde à la durée du fichier. Garde les erreurs."""
        for raw in proc.stderr:
            line = raw.decode("utf-8", "replace").strip()
            if self.t0 is None and "Press [q]" in line and proc is self.proc:
                self.t0 = time.time()
                log(f"ffmpeg prêt en {self.t0 - self._launched:.2f} s")
            elif "Enter command" in line:
                self._acked.set()                        # ffmpeg a pris l'ordre : le suivant peut partir
            elif line.startswith(("[error]", "[fatal]", "[panic]")):
                self._stderr.append(line.split("]", 1)[1].strip())

    def _read_preview(self, proc, size):
        """Lit sans arrêt les images d'aperçu (sinon ffmpeg attendrait et l'enregistrement en souffrirait) et les passe à la
        fenêtre d'aperçu dès qu'elles arrivent : pas de minuterie, pas d'image en retard."""
        pw, ph = size[:2]
        n = pw * ph * 4
        try:
            while True:
                data = proc.stdout.read(n)
                if not data or len(data) < n:
                    break
                if proc is self.proc:
                    self.preview_image.emit(QImage(data, pw, ph, pw * 4, QImage.Format_RGB32).copy())
        except (OSError, ValueError):
            pass

    # ---------- ordres envoyés à ffmpeg pendant l'enregistrement ----------
    def send(self, target, command, arg):
        """Touche « C » de ffmpeg : ordre à un filtre nommé, appliqué à l'image ou au son suivant.
        ffmpeg ne lit qu'une touche toutes les 0,1 s : envoyés d'un coup, les ordres faisaient la queue (mesuré : la coupure
        du micro arrivait 2,5 s en retard derrière un glisser de caméra). Ils attendent donc ici, un seul à la fois chez
        ffmpeg, seule la dernière valeur de chaque sorte compte, et le son passe avant l'image."""
        if not self.active or self.proc is None:
            return
        with self._cmd_cv:
            self._cmds[(target, command)] = arg
            self._cmd_cv.notify()

    def _send_loop(self, proc):
        while True:
            with self._cmd_cv:
                while not self._cmds and self.active and proc is self.proc:
                    self._cmd_cv.wait(0.5)
                if not self.active or proc is not self.proc:
                    self._cmds.clear()
                    return
                key = next((k for k in self._cmds if k[0].startswith("volume")), next(iter(self._cmds)))
                arg = self._cmds.pop(key)
                self._acked.clear()
            with self._cmd_lock:
                try:
                    proc.stdin.write(f"C{key[0]} -1 {key[1]} {arg}\n".encode())
                    proc.stdin.flush()
                except OSError:
                    return
            self._acked.wait(0.4)

    def move_cam(self, fx, fy):
        """Déplace la caméra incrustée (fractions de l'image capturée)."""
        if not self.cam:
            return
        w, h = self._size
        self.cam = (self.cam[0], fx, fy, *self.cam[3:])
        self.send("overlay@cam", "x", round(w * fx) - 3)
        self.send("overlay@cam", "y", round(h * fy) - 3)

    def set_mic_gain(self, gain):
        self.send("volume@mic", "volume", f"{gain:.3f}")

    def set_output_gain(self, device, gain):
        for loop in self.loops:
            if (loop.device or "") == (device or ""):
                loop.gain = gain

    def elapsed(self):
        return time.time() - self.t0 if self.active and self.t0 else 0.0

    def _check(self):
        if self.active and self.proc.poll() is not None:
            self.active = False
            self._poll.stop()
            err = "\n".join(self._stderr).strip()
            log(f"ffmpeg s'est arrêté seul (code {self.proc.returncode}) : {err[-300:]}")
            self.failed.emit(err.splitlines()[-1] if err else "ffmpeg s'est arrêté")

    def stop(self):
        """Arrête proprement (touche q : ffmpeg termine le fichier MP4), sans bloquer l'interface."""
        if not self.active:
            return
        self.active = False
        self._poll.stop()
        duration = time.time() - (self.t0 or time.time())
        proc, path = self.proc, self.path
        for loop in self.loops:
            loop.close()                                 # fin du flux audio, puis arrêt propre de ffmpeg

        def finish():
            with self._cmd_lock:
                try:
                    proc.stdin.write(b"q\n")
                    proc.stdin.flush()
                except OSError:
                    pass
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
            if self.segments:
                self.stopped.emit(path, duration)
                return
            ok = os.path.exists(path) and os.path.getsize(path) > 1000
            log(f"enregistrement terminé : {'ok' if ok else 'ÉCHEC'} {duration:.1f} s {os.path.getsize(path) if os.path.exists(path) else 0} octets")
            (self.stopped if ok else self.failed).emit(*((path, duration) if ok else ("Le fichier vidéo est vide",)))

        self._thread = threading.Thread(target=finish, daemon=True)
        self._thread.start()

    def wait(self, timeout=12):
        """À la fermeture de l'app : laisse ffmpeg terminer proprement le fichier."""
        if self._thread:
            self._thread.join(timeout)
