"""Mini-barre d'enregistrement : onde du micro qui défile et niveau lu par Qt (le micro reste partagé avec ffmpeg)."""
from array import array
from collections import deque

from PySide6.QtCore import QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from .theme import C


class MicLevel:
    """Niveau crête du micro choisi (0..1). Sans QtMultimedia ou sans micro : toujours 0."""

    def __init__(self, name):
        self.level = 0.0
        self._src = self._io = None
        if not name:
            return
        try:
            from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices
        except ImportError:
            return
        devs = QMediaDevices.audioInputs()
        want = name.casefold()
        dev = next((d for d in devs if d.description().casefold() == want), None) or \
            next((d for d in devs if want in d.description().casefold() or d.description().casefold() in want), None)
        if dev is None:
            return
        fmt = QAudioFormat()
        fmt.setSampleRate(16000)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.Int16)
        if not dev.isFormatSupported(fmt):
            fmt = dev.preferredFormat()
        self._fmt = fmt
        self._kind = {QAudioFormat.Int16: ("h", 32768.0), QAudioFormat.Int32: ("i", 2147483648.0),
                      QAudioFormat.Float: ("f", 1.0)}.get(fmt.sampleFormat())
        if self._kind is None:
            return
        self._src = QAudioSource(dev, fmt)
        self._io = self._src.start()

    def read(self):
        if self._io is None:
            return 0.0
        data = bytes(self._io.readAll())
        code, scale = self._kind
        n = len(data) - len(data) % array(code).itemsize
        if n <= 0:
            self.level *= 0.8
            return self.level
        a = array(code)
        a.frombytes(data[:n])
        peak = max(abs(min(a)), abs(max(a))) / scale
        self.level = min(1.0, peak * 1.6)
        return self.level

    def close(self):
        if self._src is not None:
            self._src.stop()
            self._src = self._io = None


class Wave(QWidget):
    """20 barres qui défilent vers la gauche toutes les 50 ms ; les plus anciennes sont plus pâles. Le trait vermillon
    marque « maintenant », le pointillé à sa droite ce qui reste à venir."""

    BARS = 20
    STEP = 5

    def __init__(self, level_fn):
        super().__init__()
        self._level = level_fn
        self.levels = deque([0.0] * self.BARS, maxlen=self.BARS)
        self.setFixedSize(self.BARS * self.STEP + 40, 34)
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._push)
        self.timer.start()

    def _push(self):
        try:
            v = float(self._level())
        except Exception:
            v = 0.0
        self.levels.append(max(0.0, min(1.0, v)))
        self.update()

    def stop(self):
        self.timer.stop()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(C.line), 1))
        p.setBrush(QColor("#0a0a0a"))                   # petit écran « creusé »
        p.drawRoundedRect(r, 4, 4)
        mid = self.height() / 2
        now = 8 + self.BARS * self.STEP
        p.setPen(Qt.NoPen)
        for i, v in enumerate(self.levels):
            h = max(2.0, v * (self.height() - 10))
            c = QColor(C.t1)
            c.setAlphaF(0.25 + 0.75 * (i + 1) / self.BARS)
            p.setBrush(c)
            p.drawRect(QRectF(8 + i * self.STEP, mid - h / 2, 2, h))
        dots = QPen(QColor(C.line2), 1, Qt.DotLine)
        p.setPen(dots)
        p.drawLine(int(now + 4), int(mid), self.width() - 8, int(mid))
        p.setPen(QPen(QColor(C.accent), 1.5))
        p.drawLine(int(now), 5, int(now), self.height() - 5)
