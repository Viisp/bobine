"""Petite notification discrète en bas à droite de l'écran (« Vidéo enregistrée », « Copié »…), qui s'efface d'elle-même.
Elle ne prend pas le focus, laisse passer la souris et n'apparaît pas dans les captures ni les vidéos."""
from PySide6.QtCore import Property, QEasingCurve, QPropertyAnimation, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

from . import icons, motion
from .theme import C


def _exclude_from_capture(widget):
    try:
        import ctypes
        ctypes.windll.user32.SetWindowDisplayAffinity(int(widget.winId()), 0x11)
    except Exception:
        pass


class Notice(QWidget):
    H = 44

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.title, self.detail, self.warn = "", "", False
        self._opacity = 0.0
        self._fade = QPropertyAnimation(self, b"opacity", self)
        self._fade.setEasingCurve(QEasingCurve.OutCubic)
        self._fade.finished.connect(lambda: self._opacity <= 0.01 and self.hide())
        self._timer = QTimer(self, singleShot=True)
        self._timer.timeout.connect(lambda: self._animate(0.0, 260))
        self._ok = icons.pixmap("check", C.accent, 14, stroke=2)

    def _get_opacity(self):
        return self._opacity

    def _set_opacity(self, v):
        self._opacity = v
        self.update()

    opacity = Property(float, _get_opacity, _set_opacity)

    def _animate(self, end, ms):
        self._fade.stop()
        self._fade.setDuration(motion.ms(ms))
        self._fade.setStartValue(self._opacity)
        self._fade.setEndValue(end)
        self._fade.start()

    def _fonts(self):
        a = QFont(self.font())
        a.setPixelSize(13)
        a.setWeight(QFont.DemiBold)
        b = QFont(self.font())
        b.setPixelSize(12)
        return a, b

    def show_text(self, title, detail="", ms=2600, warn=False):
        self.title, self.detail, self.warn = title, detail, warn
        a, b = self._fonts()
        w = 14 + 14 + 10 + QFontMetrics(a).horizontalAdvance(title) + 16
        if detail:
            w += 10 + min(QFontMetrics(b).horizontalAdvance(detail), 320)
        w = max(160, min(w, 520))
        scr = QGuiApplication.primaryScreen().availableGeometry()
        self.setGeometry(scr.right() - w - 18, scr.bottom() - self.H - 18, w, self.H)
        first = not self.isVisible()
        self.show()
        if first:
            _exclude_from_capture(self)
        self.raise_()
        self.update()
        self._animate(1.0, 140)
        self._timer.start(ms)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setOpacity(self._opacity)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(C.line2), 1))
        p.setBrush(QColor("#0a0a0a"))
        p.drawRoundedRect(r, 5, 5)
        x = 14
        cy = self.height() / 2
        if self.warn:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C.accent))
            p.drawEllipse(QRectF(x + 3, cy - 4, 8, 8))
        else:
            p.drawPixmap(int(x), int(cy - 7), self._ok)
        x += 24
        a, b = self._fonts()
        p.setFont(a)
        p.setPen(QColor(C.t1))
        tw = QFontMetrics(a).horizontalAdvance(self.title)
        p.drawText(QRectF(x, 0, tw + 2, self.height()), Qt.AlignVCenter | Qt.AlignLeft, self.title)
        if self.detail:
            p.setFont(b)
            p.setPen(QColor(C.t2))
            rest = QRectF(x + tw + 10, 0, self.width() - x - tw - 10 - 14, self.height())
            txt = QFontMetrics(b).elidedText(self.detail, Qt.ElideMiddle, int(rest.width()))
            p.drawText(rest, Qt.AlignVCenter | Qt.AlignLeft, txt)


_notice = None


def notify(title, detail="", ms=2600, warn=False):
    """Affiche la notification (une seule à la fois : la nouvelle remplace l'ancienne)."""
    global _notice
    if _notice is None:
        _notice = Notice()
    _notice.show_text(title, detail, ms, warn)
