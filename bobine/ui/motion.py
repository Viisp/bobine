"""Durées des animations. Quand Windows est réglé pour réduire les animations (Paramètres > Accessibilité > Effets
visuels), toutes valent zéro : les changements sont immédiats."""
import functools
import sys

from PySide6.QtCore import QEasingCurve, QPropertyAnimation
from PySide6.QtWidgets import QGraphicsOpacityEffect

FADE, APPEAR, SNAP, SLIDE = 160, 180, 120, 200


@functools.lru_cache(maxsize=1)
def reduced():
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        on = ctypes.c_int(1)
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)      # SPI_GETCLIENTAREAANIMATION
        return not on.value
    except Exception:
        return False


def ms(duration):
    return 0 if reduced() else duration


def fade_in(widget, duration=FADE):
    """Fondu d'apparition d'un panneau. L'effet est retiré à la fin : il ne coûte rien ensuite."""
    if reduced() or not widget.isVisible():
        return
    eff = QGraphicsOpacityEffect(widget)
    eff.setOpacity(0.0)
    widget.setGraphicsEffect(eff)
    a = QPropertyAnimation(eff, b"opacity", eff)
    a.setDuration(duration)
    a.setStartValue(0.0)
    a.setEndValue(1.0)
    a.setEasingCurve(QEasingCurve.OutCubic)
    a.finished.connect(lambda: widget.graphicsEffect() is eff and widget.setGraphicsEffect(None))
    a.start()
