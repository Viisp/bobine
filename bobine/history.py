"""Historique des captures : simplement le dossier d'images, avec des miniatures en cache."""
import hashlib
import os
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRunnable, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QImageReader, QPainter, QPolygonF

from .config import THUMBS
from .recorder import media_duration, video_frame

EXTS = {".png", ".jpg", ".jpeg", ".mp4", ".mkv"}
VIDEO_EXTS = {".mp4", ".mkv"}
THUMB_W, THUMB_H = 440, 270       # 2x la taille affichée, pour rester net sur écran dense


@dataclass
class Entry:
    path: str
    name: str
    mtime: float
    size: int


def list_entries(folder):
    try:
        names = os.scandir(folder)
    except OSError:
        return []
    out = []
    with names:
        for e in names:
            if e.is_file() and Path(e.name).suffix.lower() in EXTS:
                st = e.stat()
                out.append(Entry(e.path, e.name, st.st_mtime, st.st_size))
    return sorted(out, key=lambda x: x.mtime, reverse=True)


def thumb_path(entry):
    key = hashlib.sha1(f"{entry.path}|{entry.mtime}|{entry.size}".encode()).hexdigest()[:20]
    return THUMBS / f"{key}.jpg"


def make_thumb(image):
    return image.scaled(THUMB_W, THUMB_H, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def is_video(path):
    return Path(path).suffix.lower() in VIDEO_EXTS


def new_path(folder, ext):
    """Nom libre « Capture AAAA-MM-JJ HH-MM-SS.ext » dans le dossier (un numéro s'ajoute si deux arrivent la même seconde)."""
    os.makedirs(folder, exist_ok=True)
    stem = time.strftime("Vidéo %Y-%m-%d %H-%M-%S")
    path = Path(folder) / f"{stem}{ext}"
    n = 2
    while path.exists():
        path = Path(folder) / f"{stem} ({n}){ext}"
        n += 1
    return path


def video_badge(img, seconds):
    """Miniature de vidéo : bouton lecture au centre et durée en bas à droite."""
    img = img.convertToFormat(QImage.Format_RGB32)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    cx, cy = img.width() / 2, img.height() / 2
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(0, 0, 0, 150))
    p.drawEllipse(QPointF(cx, cy), 30, 30)
    p.setBrush(QColor("#ffffff"))
    p.drawPolygon(QPolygonF([QPointF(cx - 8, cy - 13), QPointF(cx - 8, cy + 13), QPointF(cx + 15, cy)]))
    if seconds:
        s = int(round(seconds))
        text = f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"
        f = QFont("Segoe UI", 1)
        f.setPixelSize(20)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        w = p.fontMetrics().horizontalAdvance(text) + 16
        p.setBrush(QColor(0, 0, 0, 165))
        p.drawRoundedRect(img.width() - w - 10, img.height() - 36, w, 26, 5, 5)
        p.setPen(QColor("#ffffff"))
        p.drawText(img.width() - w - 10, img.height() - 36, w, 26, Qt.AlignCenter, text)
    p.end()
    return img


def save_capture(image, folder, fmt="png", path=None):
    """Enregistre la capture et sa miniature (au chemin donné, sinon un nom libre du dossier). Renvoie le chemin du fichier."""
    if path:
        path = Path(path)
        fmt = "jpg" if path.suffix.lower() in (".jpg", ".jpeg") else "png"
    else:
        path = new_path(folder, ".jpg" if fmt == "jpg" else ".png")
    if not image.save(str(path), "JPG" if fmt == "jpg" else "PNG", 92 if fmt == "jpg" else -1):
        raise OSError(f"Impossible d'écrire {path}")
    st = path.stat()
    THUMBS.mkdir(parents=True, exist_ok=True)
    make_thumb(image).save(str(thumb_path(Entry(str(path), path.name, st.st_mtime, st.st_size))), "JPG", 85)
    return str(path)


class _Signals(QObject):
    done = Signal(str, QImage)


class ThumbJob(QRunnable):
    """Charge ou fabrique une miniature hors du fil principal : la galerie ne se fige jamais."""

    def __init__(self, entry, signals):
        super().__init__()
        self.entry, self.signals = entry, signals

    def run(self):
        tp = thumb_path(self.entry)
        img = QImage(str(tp)) if tp.exists() else QImage()
        if img.isNull() and is_video(self.entry.path):
            frame = video_frame(self.entry.path, 0.3)
            base = QImage.fromData(frame) if frame else QImage()
            if not base.isNull():
                img = video_badge(make_thumb(base), media_duration(self.entry.path))
                THUMBS.mkdir(parents=True, exist_ok=True)
                img.save(str(tp), "JPG", 85)
        elif img.isNull():
            reader = QImageReader(self.entry.path)
            size = reader.size()
            if size.isValid():
                size.scale(THUMB_W, THUMB_H, Qt.KeepAspectRatio)
                reader.setScaledSize(QSize(size))
            img = reader.read()
            if not img.isNull():
                THUMBS.mkdir(parents=True, exist_ok=True)
                img.save(str(tp), "JPG", 85)
        self.signals.done.emit(self.entry.path, img)


def new_signals():
    return _Signals()
