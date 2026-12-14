"""Pendant l'enregistrement vidéo : un cadre vermillon autour de la zone (hors de l'image filmée) et une petite barre minuteur + Arrêter.
Quand la barre est en haut de l'écran (écran entier), elle se range toute seule et laisse un petit témoin (point rouge ou liseré) ;
la souris en haut de l'écran la fait revenir."""
import ctypes
import math
from ctypes import wintypes

from PySide6.QtCore import QEasingCurve, QParallelAnimationGroup, QPoint, QPointF, QPropertyAnimation, QRect, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

from . import icons
from .theme import C
from .wave import MicLevel, Wave
from .widgets import button

_user32 = ctypes.windll.user32
_user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
WDA_EXCLUDEFROMCAPTURE = 0x11


def exclude_from_capture(widget):
    """Windows 10 (2004 et plus) : la fenêtre reste visible à l'écran mais n'apparaît ni dans une capture ni dans la vidéo."""
    try:
        return bool(_user32.SetWindowDisplayAffinity(int(widget.winId()), WDA_EXCLUDEFROMCAPTURE))
    except Exception:
        return False


def include_in_capture(widget):
    """Annule exclude_from_capture : la fenêtre redevient visible dans les captures."""
    try:
        return bool(_user32.SetWindowDisplayAffinity(int(widget.winId()), 0))
    except Exception:
        return False


MARGIN = 3      # le cadre est dessiné à l'extérieur de la zone filmée : il n'apparaît jamais dans la vidéo


class RecordFrame(QWidget):
    def __init__(self, region):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowTransparentForInput |
                         Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setGeometry(region.adjusted(-MARGIN, -MARGIN, MARGIN, MARGIN))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setPen(QPen(QColor(C.accent), 2))
        p.drawRect(1, 1, self.width() - 3, self.height() - 3)


class RecordHint(QWidget):
    """Témoin discret quand la barre est rangée : un point rouge qui pulse en haut au centre, ou un fin liseré en haut de l'écran.
    Jamais filmé, ne gêne pas la souris."""

    def __init__(self, kind, screen_geo):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowTransparentForInput |
                         Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.kind = kind
        g = screen_geo
        if kind == "line":
            self.setGeometry(g.left(), g.top(), g.width(), 3)
        else:
            self.setGeometry(g.center().x() - 11, g.top() + 6, 22, 22)
        self.phase = 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._tick)

    def _tick(self):
        self.phase = (self.phase + 0.05 / 1.6) % 1.0     # une pulsation toutes les 1,6 s
        self.update()

    def showEvent(self, e):
        self.timer.start()
        super().showEvent(e)

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    def level(self):
        return 0.5 + 0.5 * math.sin(self.phase * 2 * math.pi)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        k = self.level()
        c = QColor(C.accent)
        if self.kind == "line":
            c.setAlphaF(0.55 + 0.45 * k)
            p.fillRect(self.rect(), c)
            return
        center = QPointF(self.width() / 2, self.height() / 2)
        halo = QColor(C.accent)
        halo.setAlphaF(0.35 * (1 - k))
        p.setPen(Qt.NoPen)
        p.setBrush(halo)
        p.drawEllipse(center, 5 + 5 * k, 5 + 5 * k)      # onde qui s'élargit en s'effaçant
        p.setPen(QPen(QColor(0, 0, 0, 110), 1))
        p.setBrush(c)
        p.drawEllipse(center, 5, 5)


class RecordBar(QFrame):
    stop_requested = Signal()
    discard_requested = Signal()
    annotate_requested = Signal()

    LEAVE_DELAY = 400          # ms après que la souris l'a quittée
    REVEAL_BAND = 6            # px en haut de l'écran qui font revenir la barre

    def __init__(self, elapsed, hint="dot", mic=""):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.setObjectName("bar")
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self._elapsed = elapsed
        self.finishing = False
        self.annotating = False
        self.hint_kind = hint      # dot | line | off (barre toujours visible)
        self.auto_hide = False     # vrai seulement quand la barre est en haut de l'écran
        self.tucked = False
        self.home = QPoint()
        self.screen_geo = QRect()
        self.hint = None
        self._anim = None
        self._away = 0             # ms passées souris hors de la barre
        self.watch = QTimer(self)  # la souris est lue régulièrement : marche aussi au-dessus d'un jeu
        self.watch.setInterval(30)
        self.watch.timeout.connect(self._watch_mouse)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 6, 6, 6)
        lay.setSpacing(10)
        self.dot = QLabel("●")
        self.dot.setStyleSheet(f"color: {C.accent}; font-size: 12px;")
        self.mic = MicLevel(mic)
        self.wave = Wave(self.mic.read)
        self.time = QLabel("00:00")
        self.time.setStyleSheet(f"color: {C.t1}; font-family: Consolas, 'Cascadia Mono'; font-size: 18px; font-weight: 700;")
        self.time.setMinimumWidth(62)
        self.info = QLabel("")
        self.info.setObjectName("faint")
        self.annot = button("Annoter", "secondary", compact=True, icon="pen")
        self.annot.setToolTip("Dessiner et zoomer")
        self.annot.setFocusPolicy(Qt.NoFocus)
        self.annot.clicked.connect(self.annotate_requested.emit)
        self.stop = QPushButton()
        self.stop.setToolTip("Arrêter et garder la vidéo")
        self.stop.setIcon(icons.icon("stop", C.on_accent))
        self.stop.setStyleSheet(f"QPushButton {{ background: {C.accent}; border: 1px solid {C.accent}; border-radius: 5px;"
                                f" min-width: 34px; max-width: 34px; min-height: 34px; max-height: 34px; padding: 0; }}"
                                f"QPushButton:hover {{ background: #ff6a45; }} QPushButton:disabled {{ background: {C.raised};"
                                f" border-color: {C.line2}; }}")
        self.stop.setFocusPolicy(Qt.NoFocus)
        self.stop.setCursor(Qt.PointingHandCursor)
        self.stop.clicked.connect(self.stop_requested.emit)
        self.trash = QPushButton()
        self.trash.setToolTip("Arrêter et jeter la vidéo (elle va dans la corbeille)")
        self.trash.setIcon(icons.icon("trash", C.t2))
        self.trash.setStyleSheet(f"QPushButton {{ background: #0a0a0a; border: 1px solid {C.line2}; border-radius: 5px;"
                                 f" min-width: 34px; max-width: 34px; min-height: 34px; max-height: 34px; padding: 0; }}"
                                 f"QPushButton:hover {{ background: {C.raised}; }}")
        self.trash.setFocusPolicy(Qt.NoFocus)
        self.trash.setCursor(Qt.PointingHandCursor)
        self.trash.clicked.connect(self.discard_requested.emit)
        for w in (self.dot, self.wave, self.time, self.info, self.annot, self.trash, self.stop):
            lay.addWidget(w)
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self._tick)
        self.timer.start()

    @staticmethod
    def fmt(seconds):
        s = int(seconds)
        return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"

    def _tick(self):
        if self.finishing:
            return
        t = self._elapsed()
        self.time.setText(self.fmt(t))
        self.dot.setVisible(int(t * 2) % 2 == 0)        # le point clignote doucement : l'enregistrement tourne

    def set_annotating(self, on):
        self.annotating = on
        self.annot.setText("Terminer l'annotation" if on else "Annoter")
        self.adjustSize()
        if on:
            self.reveal()

    def set_info(self, text):
        self.info.setText(text)
        self.info.setVisible(bool(text))

    def set_finishing(self):
        self.finishing = True
        self.dot.setVisible(True)
        self.time.setText("Fin…")
        self.stop.setEnabled(False)
        self.trash.setEnabled(False)
        self.wave.stop()
        self.mic.close()
        self.reveal()

    def place(self, region):
        """En dessous de la zone si la place existe, sinon au-dessus, sinon à l'intérieur en haut (alors filmée)."""
        self.adjustSize()
        screen = QGuiApplication.screenAt(region.center()) or QGuiApplication.primaryScreen()
        g = screen.geometry()
        x = min(max(region.center().x() - self.width() // 2, g.left() + 4), g.right() - self.width() - 4)
        y = region.bottom() + MARGIN + 10
        if y + self.height() > g.bottom() - 4:
            y = region.top() - MARGIN - 10 - self.height()
        top = y < g.top() + 4
        if top:
            y = region.top() + 10
        self.move(x, y)
        self.home, self.screen_geo = QPoint(x, y), g
        self.auto_hide = top and self.hint_kind != "off"
        if self.auto_hide:
            self.hint = RecordHint(self.hint_kind, g)
            self._away = 0
            self.tucked = True                           # elle démarre rangée : seul le témoin est visible
            self.hint.show()
            exclude_from_capture(self.hint)
            self.watch.start()

    # ---------- barre qui se range ----------
    def _hovered(self, pos, margin=24):
        return self.frameGeometry().adjusted(-margin, -margin, margin, margin).contains(pos)

    def _watch_mouse(self):
        pos = QCursor.pos()
        if self.tucked:
            g = self.screen_geo
            near_top = g.top() <= pos.y() <= g.top() + self.REVEAL_BAND
            under_bar = self.home.x() - 120 <= pos.x() <= self.home.x() + self.width() + 120
            if near_top and under_bar:
                self.reveal()
            return
        if self.annotating or self.finishing or self._hovered(pos):
            self._away = 0
            return
        self._away += self.watch.interval()
        if self._away >= self.LEAVE_DELAY:
            self.tuck()

    def _animate(self, end_pos, end_opacity, duration, done=None):
        if self._anim:
            self._anim.stop()
        group = QParallelAnimationGroup(self)
        for prop, end in ((b"pos", end_pos), (b"windowOpacity", end_opacity)):
            a = QPropertyAnimation(self, prop, group)
            a.setDuration(duration)
            a.setEasingCurve(QEasingCurve.InCubic if end_opacity == 0 else QEasingCurve.OutCubic)
            a.setEndValue(end)
            group.addAnimation(a)
        if done:
            group.finished.connect(done)
        self._anim = group
        group.start()

    def tuck(self):
        """Range la barre vers le haut (glisse et s'efface), puis montre le témoin."""
        if not self.auto_hide or self.tucked or self.annotating or self.finishing:
            return
        self.tucked = True
        self._away = 0
        up = QPoint(self.home.x(), self.screen_geo.top() - self.height())

        def done():
            if self.tucked:
                self.hide()
                if self.hint:
                    self.hint.show()
                    exclude_from_capture(self.hint)
        self._animate(up, 0.0, 170, done)

    def reveal(self):
        """Fait redescendre la barre."""
        if not self.tucked:
            return
        self.tucked = False
        self._away = 0
        if self.hint:
            self.hint.hide()
        if not self.isVisible():
            self.move(self.home.x(), self.screen_geo.top() - self.height())
            self.setWindowOpacity(0.0)
            self.show()
            exclude_from_capture(self)
        self.raise_()
        self._animate(self.home, 1.0, 140)

    def dispose(self):
        """Fin de l'enregistrement : la barre et son témoin disparaissent ensemble."""
        self.auto_hide = False
        self.watch.stop()
        self.wave.stop()
        self.mic.close()
        if self._anim:
            self._anim.stop()
        if self.hint:
            self.hint.hide()
            self.hint.deleteLater()
            self.hint = None
        self.hide()
        self.deleteLater()


_ = (QPointF, QRect)
