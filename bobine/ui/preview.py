"""Aperçu de Bobine, comme celui d'OBS : l'image qui sera (ou qui est) enregistrée, la caméra qu'on place à la souris,
le mélangeur de son et les boutons d'enregistrement. Jamais dans la vidéo (exclue de la capture). Raccourci : F6.

Image :
- pendant l'enregistrement, ffmpeg envoie l'image même qui part à l'encodeur (caméra comprise), à la taille de l'aperçu et
  au rythme de l'enregistrement (30 ou 60 i/s) ;
- avant, l'écran est lu par GDI dans un fil à part et la caméra (Qt) est dessinée par-dessus, à sa place.
La caméra se déplace aussi pendant l'enregistrement (ordres envoyés à ffmpeg) ; sa taille se règle avant."""
import ctypes
import math
import threading
import time
from ctypes import wintypes

from PySide6.QtCore import QObject, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QSlider, QVBoxLayout, QWidget

from ..config import log
from . import icons
from .theme import C, MONO
from .widgets import _StickyMenu, button

GRAB_FPS = 30
CAM_DEFAULT = [0.73, 0.69, 0.25]
SNAP = 8                    # px : la caméra colle aux bords et au centre de l'image
HANDLE = 8
MIN_FW, MAX_FW = 0.08, 0.9
BORDER = 3                  # contour blanc de la caméra dans la vidéo (px de l'image capturée)

# ---------------------------------------------------------------- lecture de l'écran (GDI, fil à part)
_gdi = ctypes.windll.gdi32
_user = ctypes.windll.user32
_gdi.CreateCompatibleDC.restype = wintypes.HDC
_gdi.CreateCompatibleDC.argtypes = [wintypes.HDC]
_gdi.CreateDIBSection.restype = wintypes.HBITMAP
_gdi.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
                                  wintypes.HANDLE, wintypes.DWORD]
_gdi.SelectObject.restype = wintypes.HGDIOBJ
_gdi.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
_gdi.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HDC,
                        ctypes.c_int, ctypes.c_int, wintypes.DWORD]
_gdi.DeleteObject.argtypes = [wintypes.HGDIOBJ]
_gdi.DeleteDC.argtypes = [wintypes.HDC]
_user.GetDC.restype = wintypes.HDC
_user.GetDC.argtypes = [wintypes.HWND]
_user.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
SRCCOPY = 0x00CC0020


class _BMI(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class Grabber(QObject):
    """Copie une zone de l'écran (pixels réels) GRAB_FPS fois par seconde, réduite à la largeur demandée."""
    frame = Signal(QImage)

    def __init__(self, box, width):
        super().__init__()
        self.box = box
        self.width = width
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        x, y, w, h = self.box
        screen = _user.GetDC(None)
        mem = _gdi.CreateCompatibleDC(screen)
        bmi = _BMI(ctypes.sizeof(_BMI), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        bmp = _gdi.CreateDIBSection(mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        if not bmp or not bits:
            log("aperçu : image impossible à préparer")
            _gdi.DeleteDC(mem)
            _user.ReleaseDC(None, screen)
            return
        old = _gdi.SelectObject(mem, bmp)
        warned = False
        try:
            while not self._stop.is_set():
                t0 = time.perf_counter()
                if _gdi.BitBlt(mem, 0, 0, w, h, screen, x, y, SRCCOPY):
                    raw = QImage(ctypes.string_at(bits.value, w * h * 4), w, h, w * 4, QImage.Format_RGB32)
                    tw = min(w, max(160, self.width))
                    self.frame.emit(raw.scaledToWidth(tw, Qt.SmoothTransformation) if tw < w else raw.copy())
                elif not warned:
                    warned = True
                    log(f"aperçu : lecture de l'écran refusée pour {self.box}")
                self._stop.wait(max(0.0, 1 / GRAB_FPS - (time.perf_counter() - t0)))
        except Exception as e:                          # sinon le fil meurt sans rien dire et l'aperçu reste figé
            log(f"aperçu : erreur {e!r}")
        finally:
            _gdi.SelectObject(mem, old)
            _gdi.DeleteObject(bmp)
            _gdi.DeleteDC(mem)
            _user.ReleaseDC(None, screen)


# ---------------------------------------------------------------- image + caméra à placer
class Canvas(QWidget):
    """L'image enregistrée, dans ses proportions, et la caméra qu'on glisse (et agrandit, hors enregistrement)."""
    cam_moving = Signal(float, float)        # pendant le glisser (fractions x, y)
    cam_changed = Signal()                   # au lâcher : place (et taille) à garder
    menu_requested = Signal(object)          # clic droit (position globale)

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.setMouseTracking(True)
        self.setMinimumSize(320, 180)
        self.frame = QImage()
        self.aspect = 16 / 9                 # de l'image capturée
        self.src_w = 1920                    # largeur capturée : épaisseur du contour de la caméra à l'échelle
        self.cam_on = False
        self.cam_img = QImage()
        self.cam_text = "Caméra…"
        self.cam_ratio = 16 / 9
        self.live = False                    # l'image vient de ffmpeg : la caméra y est déjà
        self.resizable = True
        self.frac = list(cfg["cam_frac"]) if len(cfg["cam_frac"]) == 3 else list(CAM_DEFAULT)
        self._drag = None
        self._hover = None                   # None | "move" | indice du coin
        self._guides = []                    # lignes d'aimantation affichées pendant le glisser

    # -- géométrie
    def view(self):
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        w = r.width()
        h = w / self.aspect
        if h > r.height():
            h = r.height()
            w = h * self.aspect
        return QRectF(r.x() + (r.width() - w) / 2, r.y() + (r.height() - h) / 2, w, h)

    def cam_rect(self, frac=None):
        fx, fy, fw = frac or self.frac
        v = self.view()
        w = fw * v.width()
        return QRectF(v.x() + fx * v.width(), v.y() + fy * v.height(), w, w / self.cam_ratio)

    @staticmethod
    def _corners(r):
        return [r.topLeft(), r.topRight(), r.bottomLeft(), r.bottomRight()]

    def _hit(self, pos):
        if not self.cam_on:
            return None
        r = self.cam_rect()
        if self.resizable:
            for i, c in enumerate(self._corners(r)):
                if abs(pos.x() - c.x()) <= HANDLE and abs(pos.y() - c.y()) <= HANDLE:
                    return i
        return "move" if r.adjusted(-2, -2, 2, 2).contains(pos) else None

    # -- images
    def set_frame(self, img):
        self.frame = img
        self.update()

    def set_cam_image(self, img):
        self.cam_img = img
        if not self.live:
            self.update()

    # -- dessin
    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0a0a0a"))
        v = self.view()
        if self.frame.isNull():
            p.fillRect(v, QColor("#111111"))
            p.setPen(QColor(C.t3))
            p.drawText(v, Qt.AlignCenter, "Aperçu…")
        else:
            # même taille que l'image : copie pixel pour pixel (le plus net, le plus rapide), sinon réduction douce
            exact = abs(v.width() * self.devicePixelRatioF() - self.frame.width()) < 2
            p.setRenderHint(QPainter.SmoothPixmapTransform, not exact)
            p.drawImage(v, self.frame)
        p.setPen(QPen(QColor(C.line2), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(v.adjusted(-0.5, -0.5, 0.5, 0.5))
        if not self.cam_on:
            return
        r = self.cam_rect()
        if not self.live:                                 # avant l'enregistrement : la caméra lue par Qt, à sa place
            k = max(1.0, BORDER * v.width() / max(1, self.src_w))
            p.fillRect(r.adjusted(-k, -k, k, k), QColor("#ffffff"))
            if self.cam_img.isNull():
                p.fillRect(r, QColor("#1c1c1c"))
                p.setPen(QColor(C.t2))
                p.drawText(r, Qt.AlignCenter | Qt.TextWordWrap, self.cam_text)
            else:
                iw, ih = self.cam_img.width(), self.cam_img.height()
                s = max(r.width() / iw, r.height() / ih)      # remplit le cadre, comme ffmpeg (crop au centre)
                sw, sh = r.width() / s, r.height() / s
                p.setRenderHint(QPainter.SmoothPixmapTransform)
                p.drawImage(r, self.cam_img, QRectF((iw - sw) / 2, (ih - sh) / 2, sw, sh))
        if self._drag or self._hover is not None:
            if self._guides:
                p.setPen(QPen(QColor(C.accent), 1, Qt.DashLine))
                for x1, y1, x2, y2 in self._guides:
                    p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
            o = r.adjusted(-4.5, -4.5, 4.5, 4.5)
            p.setPen(QPen(QColor(C.accent), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRect(o)
            if self.resizable:
                p.setBrush(QColor(C.t1))
                for c in self._corners(o):
                    p.drawRect(QRectF(c.x() - 3.5, c.y() - 3.5, 7, 7))

    # -- souris
    def mousePressEvent(self, e):
        pos = e.position()
        if e.button() == Qt.RightButton:
            self.menu_requested.emit(e.globalPosition().toPoint())
            return
        hit = self._hit(pos)
        if e.button() == Qt.LeftButton and hit is not None:
            self._drag = (hit, pos, list(self.frac))
            self.update()

    def mouseMoveEvent(self, e):
        pos = e.position()
        if not self._drag:
            hit = self._hit(pos)
            if hit != self._hover:
                self._hover = hit
                self.update()
            cursors = {None: Qt.ArrowCursor, "move": Qt.SizeAllCursor, 0: Qt.SizeFDiagCursor, 3: Qt.SizeFDiagCursor,
                       1: Qt.SizeBDiagCursor, 2: Qt.SizeBDiagCursor}
            self.setCursor(cursors[hit])
            if hit is not None and not self.resizable:
                self.setToolTip("Glisse pour déplacer. La taille se règle avant l'enregistrement")
            elif hit is not None:
                self.setToolTip("Glisse pour déplacer, coins ou molette pour la taille. Clic droit : options")
            else:
                self.setToolTip("")
            return
        kind, start, f0 = self._drag
        v = self.view()
        dx, dy = (pos.x() - start.x()) / v.width(), (pos.y() - start.y()) / v.height()
        if kind == "move":
            self.frac = self._snap_move([f0[0] + dx, f0[1] + dy, f0[2]])
            self.cam_moving.emit(self.frac[0], self.frac[1])
        else:
            self.frac = self._resize(kind, f0, pos)
        self.update()

    def mouseReleaseEvent(self, e):
        if self._drag:
            self._drag = None
            self._guides = []
            self.update()
            self.cam_changed.emit()

    def leaveEvent(self, e):
        if not self._drag and self._hover is not None:
            self._hover = None
            self.update()

    def wheelEvent(self, e):
        if not (self.cam_on and self.resizable and self._hit(e.position()) is not None):
            return
        fx, fy, fw = self.frac
        k = 1.06 if e.angleDelta().y() > 0 else 1 / 1.06
        nw = min(MAX_FW, max(MIN_FW, fw * k))
        cx, cy = fx + fw / 2, fy + self._hfrac(fw) / 2
        self.frac = self._clamp([cx - nw / 2, cy - self._hfrac(nw) / 2, nw])
        self.update()
        self.cam_changed.emit()

    # -- calculs
    def _hfrac(self, fw):
        """Hauteur de la caméra en fraction de la hauteur de l'image."""
        return fw * self.aspect / self.cam_ratio

    def _clamp(self, f):
        fx, fy, fw = f
        fw = min(MAX_FW, max(MIN_FW, fw))
        hf = self._hfrac(fw)
        if hf > 1:                                       # caméra plus haute que l'image : on la réduit
            fw /= hf
            hf = 1.0
        return [min(max(0.0, fx), 1 - fw), min(max(0.0, fy), 1 - hf), fw]

    def _snap_move(self, f):
        """Aimante la caméra aux bords et au centre de l'image (comme OBS), et montre la ligne."""
        v = self.view()
        fx, fy, fw = self._clamp(f)
        hf = self._hfrac(fw)
        tx, ty = SNAP / v.width(), SNAP / v.height()
        self._guides = []
        for target, where in ((0.0, 0.0), (1 - fw, 1.0), (0.5 - fw / 2, 0.5)):
            if abs(fx - target) < tx:
                fx = target
                gx = v.x() + where * v.width()
                self._guides.append((gx, v.top(), gx, v.bottom()))
                break
        for target, where in ((0.0, 0.0), (1 - hf, 1.0), (0.5 - hf / 2, 0.5)):
            if abs(fy - target) < ty:
                fy = target
                gy = v.y() + where * v.height()
                self._guides.append((v.left(), gy, v.right(), gy))
                break
        return [fx, fy, fw]

    def _resize(self, corner, f0, pos):
        """Agrandit depuis un coin, le coin opposé reste en place, la caméra garde ses proportions."""
        v = self.view()
        anchor = self._corners(self.cam_rect(f0))[3 - corner]
        nw = min(MAX_FW, max(MIN_FW, abs(pos.x() - anchor.x()) / v.width()))
        pw, ph = nw * v.width(), nw * v.width() / self.cam_ratio
        x = anchor.x() - pw if corner in (0, 2) else anchor.x()
        y = anchor.y() - ph if corner in (0, 1) else anchor.y()
        return self._clamp([(x - v.x()) / v.width(), (y - v.y()) / v.height(), nw])


# ---------------------------------------------------------------- mélangeur
def to_db(g):
    return -math.inf if g <= 1e-6 else 20 * math.log10(g)


def db_text(g):
    d = to_db(g)
    if d == -math.inf:
        return "−∞ dB"
    return "0.0 dB" if abs(d) < 0.05 else f"{d:+.1f} dB".replace("-", "−")


FADER_MAX = 700                      # 0 = silence ; 1..700 = −60 dB .. +10 dB ; 600 = 0 dB


def fader_to_gain(p):
    return 0.0 if p <= 0 else 10 ** ((-60 + p / 10) / 20)


def gain_to_fader(g):
    return 0 if g <= 0.001 else max(1, min(FADER_MAX, round((to_db(g) + 60) * 10)))


class Meter(QWidget):
    """Vu-mètre crête de −60 à 0 dB, vert / jaune / rouge comme une table de mixage, avec maintien du pic."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(6)
        self.level = 0.0
        self.peak = 0.0
        self.peak_t = 0.0
        self.dim = False

    @staticmethod
    def pos(level):
        d = to_db(level)
        return 0.0 if d == -math.inf else min(1.0, max(0.0, (d + 60) / 60))

    def push(self, level):
        self.level = level if level > self.level else self.level * 0.82 + level * 0.18
        now = time.monotonic()
        if level >= self.peak or now - self.peak_t > 1.2:
            self.peak, self.peak_t = level, now
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        w, h = self.width(), self.height()
        zones = ((0.0, 40 / 60, "#3fae5a"), (40 / 60, 54 / 60, "#d4a22c"), (54 / 60, 1.0, C.accent))
        lv = self.pos(self.level)
        for a, b, col in zones:
            c = QColor(col)
            c.setAlphaF(0.16)
            p.fillRect(QRectF(a * w, 0, (b - a) * w, h), c)
            if lv > a:
                c = QColor(col)
                c.setAlphaF(0.45 if self.dim else 1.0)
                p.fillRect(QRectF(a * w, 0, (min(lv, b) - a) * w, h), c)
        pk = self.pos(self.peak)
        if pk > 0:
            p.fillRect(QRectF(pk * w - 1, 0, 2, h), QColor(C.t1))
        p.setPen(QColor(0, 0, 0, 120))                   # graduations tous les 10 dB
        for i in range(1, 6):
            x = round(i / 6 * w)
            p.drawLine(x, 0, x, h)


class Channel(QWidget):
    """Une source du mélangeur : nom, niveau en dB, vu-mètre, curseur de volume, bouton muet."""
    changed = Signal(str, float)             # clé, volume effectif (0 si muet)

    def __init__(self, key, name, gain, muted, level_fn):
        super().__init__()
        self.key, self.level_fn = key, level_fn
        self.gain, self.muted = gain, muted
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        self.name = QLabel(name)
        self.name.setFixedWidth(120)
        self.db = QLabel()
        self.db.setStyleSheet(f"color: {C.t2}; font-family: {MONO}; font-size: 11px;")
        self.db.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.db.setFixedWidth(64)
        self.mute = QPushButton()
        self.mute.setCheckable(True)
        self.mute.setChecked(muted)
        self.mute.setCursor(Qt.PointingHandCursor)
        self.mute.setFocusPolicy(Qt.NoFocus)
        self.mute.setFixedSize(26, 22)
        self.mute.setIconSize(QSize(15, 15))
        self.mute.setStyleSheet(f"QPushButton {{ background: transparent; border: 1px solid {C.line2}; border-radius: 4px; }}"
                                f"QPushButton:hover {{ background: {C.hover}; }}"
                                f"QPushButton:checked {{ background: rgba(242, 84, 45, 0.14); border-color: {C.accent}; }}")
        self.mute.toggled.connect(self._on_mute)
        mid = QVBoxLayout()
        mid.setContentsMargins(0, 0, 0, 0)
        mid.setSpacing(4)
        self.meter = Meter()
        mid.addWidget(self.meter)
        self.fader = QSlider(Qt.Horizontal)
        self.fader.setRange(0, FADER_MAX)
        self.fader.setValue(gain_to_fader(gain))
        self.fader.setCursor(Qt.PointingHandCursor)
        self.fader.setFocusPolicy(Qt.NoFocus)
        self.fader.setFixedHeight(14)
        self.fader.setStyleSheet(
            f"QSlider::groove:horizontal {{ height: 3px; background: {C.line2}; border-radius: 1px; }}"
            f"QSlider::sub-page:horizontal {{ background: {C.t2}; border-radius: 1px; }}"
            f"QSlider::handle:horizontal {{ width: 10px; height: 14px; margin: -6px 0; background: {C.t1};"
            f" border: 1px solid #0a0a0a; border-radius: 2px; }}"
            f"QSlider::handle:horizontal:hover {{ background: #ffffff; }}")
        self.fader.valueChanged.connect(self._on_fader)
        self.fader.setToolTip("Volume. Double-clic : 0 dB")
        self.fader.mouseDoubleClickEvent = lambda _e: self.fader.setValue(600)
        mid.addWidget(self.fader)
        lay.addWidget(self.name)
        lay.addLayout(mid, 1)
        lay.addWidget(self.db)
        lay.addWidget(self.mute)
        self._style()

    def _style(self):
        self.mute.setIcon(icons.icon("mute" if self.muted else "volume", C.accent if self.muted else C.t2))
        self.mute.setToolTip("Rétablir le son" if self.muted else "Couper ce son")
        self.name.setStyleSheet(f"color: {C.t3 if self.muted else C.t1}; font-size: 12px; font-weight: 600;")
        self.meter.dim = self.muted
        self.db.setText("muet" if self.muted else db_text(self.gain))

    def _on_fader(self, v):
        self.gain = fader_to_gain(v)
        self._style()
        self.changed.emit(self.key, 0.0 if self.muted else self.gain)

    def _on_mute(self, on):
        self.muted = on
        self._style()
        self.changed.emit(self.key, 0.0 if on else self.gain)

    def tick(self):
        try:
            v = float(self.level_fn())
        except Exception:
            v = 0.0
        self.meter.push(0.0 if self.muted else min(1.0, v * self.gain))


# ---------------------------------------------------------------- fenêtre
class PreviewWindow(QWidget):
    record_clicked = Signal()
    discard_clicked = Signal()
    camera_toggled = Signal(bool)
    cam_moved = Signal(float, float)         # pendant l'enregistrement : à envoyer à ffmpeg
    gain_changed = Signal(str, float)        # "@mic" ou nom de sortie, volume effectif
    closed = Signal()
    sources_changed = Signal()               # micro, sons du PC ou caméra choisis ici

    def __init__(self, cfg, hotkey_text="F6"):
        super().__init__(None, Qt.Window)
        self.setWindowTitle("Bobine · Aperçu")
        self.setObjectName("studio")
        self.cfg = cfg
        self.recording = False
        self._elapsed = lambda: 0.0
        self.grabber = None
        self.box = None
        self.recorder = None
        self.meters = []
        self.cam_ratio = 16 / 9
        self.setStyleSheet(f"QWidget#studio {{ background: {C.bg}; }}")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        stage = QWidget()
        stage.setObjectName("stage")
        stage.setStyleSheet("QWidget#stage { background: #0a0a0a; }")
        sl = QVBoxLayout(stage)
        sl.setContentsMargins(10, 10, 10, 10)
        self.canvas = Canvas(cfg)
        self.canvas.cam_moving.connect(self._cam_moving)
        self.canvas.cam_changed.connect(self._cam_changed)
        self.canvas.menu_requested.connect(self._menu)
        sl.addWidget(self.canvas)
        root.addWidget(stage, 1)

        panel = QFrame()
        panel.setObjectName("panel")
        panel.setStyleSheet(f"QFrame#panel {{ background: {C.surface}; border-top: 1px solid {C.line}; }}")
        pl = QHBoxLayout(panel)
        pl.setContentsMargins(16, 12, 16, 12)
        pl.setSpacing(18)
        mix = QVBoxLayout()
        mix.setSpacing(8)
        heads = QHBoxLayout()
        heads.setSpacing(8)
        head = QLabel("SON")
        head.setStyleSheet(f"color: {C.t3}; font-size: 10px; font-weight: 700; letter-spacing: 1px;")
        self.src_btn = QPushButton("Sources")
        self.src_btn.setIcon(icons.icon("sliders", C.t2))
        self.src_btn.setCursor(Qt.PointingHandCursor)
        self.src_btn.setFocusPolicy(Qt.NoFocus)
        self.src_btn.setToolTip("Choisir le micro, les sons du PC et la caméra")
        self.src_btn.setStyleSheet(f"QPushButton {{ background: transparent; border: none; color: {C.t2}; font-size: 11px;"
                                   f" padding: 2px 4px; }} QPushButton:hover {{ color: {C.t1}; }}"
                                   f" QPushButton:disabled {{ color: {C.t3}; }}")
        self.src_btn.clicked.connect(self._sources_menu)
        heads.addWidget(head)
        heads.addStretch()
        heads.addWidget(self.src_btn)
        mix.addLayout(heads)
        self.mix_box = QVBoxLayout()
        self.mix_box.setSpacing(10)
        mix.addLayout(self.mix_box)
        mix.addStretch()
        pl.addLayout(mix, 1)
        sep = QFrame()
        sep.setFixedWidth(1)
        sep.setStyleSheet(f"background: {C.line};")
        pl.addWidget(sep)

        side = QVBoxLayout()
        side.setSpacing(8)
        status = QHBoxLayout()
        status.setSpacing(8)
        self.dot = QLabel("●")
        self.dot.setStyleSheet(f"color: {C.t3}; font-size: 11px;")
        self.state = QLabel("Prêt")
        self.state.setStyleSheet(f"color: {C.t2}; font-size: 12px;")
        status.addWidget(self.dot)
        status.addWidget(self.state)
        status.addStretch()
        side.addLayout(status)
        self.time = QLabel("00:00")
        self.time.setStyleSheet(f"color: {C.t1}; font-family: {MONO}; font-size: 28px; font-weight: 700;")
        side.addWidget(self.time)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.rec_btn = button("Enregistrer", "primary", compact=True, icon="record")
        self.rec_btn.clicked.connect(self.record_clicked.emit)
        self.trash = button("", "secondary", compact=True, icon="trash")
        self.trash.setToolTip("Arrêter et jeter la vidéo (elle va dans la corbeille)")
        self.trash.clicked.connect(self.discard_clicked.emit)
        self.trash.hide()
        self.cam_btn = button("Caméra", "secondary", compact=True, icon="camera")
        self.cam_btn.setCheckable(True)
        self.cam_btn.setToolTip("Mettre la caméra dans la vidéo")
        self.cam_btn.toggled.connect(self.camera_toggled.emit)
        btns.addWidget(self.rec_btn)
        btns.addWidget(self.trash)
        btns.addWidget(self.cam_btn)
        btns.addStretch()
        side.addLayout(btns)
        self.hint = QLabel(f"{hotkey_text} : cacher / montrer l'aperçu")
        self.hint.setStyleSheet(f"color: {C.t3}; font-size: 11px;")
        side.addWidget(self.hint)
        side.addStretch()
        pl.addLayout(side)
        root.addWidget(panel)

        self.timer = QTimer(self)                     # chrono et vu-mètres
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._tick)
        self._pending = {}                            # ordres à ffmpeg regroupés (glisser, curseurs)
        self.flush = QTimer(self)
        self.flush.setInterval(45)
        self.flush.timeout.connect(self._flush)
        self._sources_key = None
        self.resize(1100, 760)

    # ---------- place à l'écran
    def place(self, anchor):
        """Là où on l'a laissée la dernière fois (si cet écran est toujours là), sinon sur la fenêtre de Bobine."""
        screens = [s.availableGeometry() for s in QGuiApplication.screens()]
        g = self.cfg["preview_geom"]
        if len(g) == 4 and any(f.intersects(QRect(*g)) for f in screens):
            self.setGeometry(QRect(*g))
            return
        c = anchor.center() if anchor is not None and not anchor.isEmpty() else \
            QGuiApplication.primaryScreen().availableGeometry().center()
        self.setGeometry(c.x() - 550, c.y() - 380, 1100, 760)

    def _save_geom(self):
        g = self.geometry()
        self.cfg.set("preview_geom", [g.x(), g.y(), g.width(), g.height()])

    def preview_width(self):
        """Largeur en pixels réels de l'image dans l'aperçu : ffmpeg l'envoie à cette taille, rien à réduire ici."""
        self.layout().activate()                     # juste après show() : tailles à jour
        return max(640, round(self.canvas.view().width() * self.canvas.devicePixelRatioF()))

    # ---------- sources
    def set_source(self, box):
        """Zone filmée (pixels réels) : proportions de l'image, et lecture de l'écran hors enregistrement."""
        self.box = box
        self.canvas.aspect = box[2] / max(1, box[3])
        self.canvas.src_w = box[2]
        self.canvas.frac = self.canvas._clamp(self.canvas.frac)
        if not self.canvas.live:
            self._grab(box)
        self.canvas.update()

    def _grab(self, box):
        self._stop_grab()
        if not self.isVisible() or box is None:
            return
        self.grabber = Grabber(box, self.preview_width())
        self.grabber.frame.connect(self.canvas.set_frame)
        self.grabber.start()

    def _stop_grab(self):
        if self.grabber is not None:
            self.grabber.frame.disconnect()
            self.grabber.stop()
            self.grabber = None

    def set_camera(self, on, text="Caméra…"):
        self.canvas.cam_on = on
        self.canvas.cam_ratio = 1.0 if self.cfg["cam_square"] else self.cam_ratio
        self.canvas.cam_text = text
        self.canvas.frac = self.canvas._clamp(self.canvas.frac)
        self.cam_btn.blockSignals(True)
        self.cam_btn.setChecked(on)
        self.cam_btn.blockSignals(False)
        if not on:
            self.canvas.cam_img = QImage()
        self.canvas.update()

    def set_cam_ratio(self, ratio):
        self.cam_ratio = ratio
        self.set_camera(self.canvas.cam_on, self.canvas.cam_text)

    def set_cam_image(self, img):
        self.canvas.set_cam_image(img)

    def cam_fractions(self):
        """Place de la caméra pour ffmpeg : (x, y, largeur, hauteur) en fractions de l'image."""
        fx, fy, fw = self.canvas.frac
        return fx, fy, fw, self.canvas._hfrac(fw)

    def _build_mixer(self):
        from ..recorder import OutputMeter
        from .wave import MicLevel
        cfg = self.cfg
        key = (cfg["rec_mic"], cfg["rec_system"], tuple(cfg["rec_outputs"]))
        if key == self._sources_key:
            return
        self._close_meters()
        while self.mix_box.count():
            w = self.mix_box.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self._sources_key = key
        mutes = cfg["rec_mutes"]
        if cfg["rec_mic"]:
            m = MicLevel(cfg["rec_mic"])
            self.meters.append(m)
            ch = Channel("@mic", "Micro", float(cfg["rec_mic_gain"]), bool(mutes.get("@mic")), m.read)
            ch.setToolTip(cfg["rec_mic"])
            ch.changed.connect(self._gain)
            self.mix_box.addWidget(ch)
        if cfg["rec_system"]:
            for dev in (cfg["rec_outputs"] or [None]):
                k = dev or ""
                m = OutputMeter(dev)
                self.meters.append(m)
                gain = float(cfg["rec_output_gains"].get(k, cfg["rec_sys_gain"]))
                ch = Channel(k, short_name(dev) if dev else "Son du PC", gain, bool(mutes.get(k)), m.read)
                ch.setToolTip(dev or "Sortie son par défaut de Windows")
                ch.changed.connect(self._gain)
                self.mix_box.addWidget(ch)
        if self.mix_box.count() == 0:
            empty = QLabel("Aucun son enregistré. Choisis le micro et le son du PC dans Enregistrer.")
            empty.setWordWrap(True)
            empty.setStyleSheet(f"color: {C.t3}; font-size: 12px;")
            self.mix_box.addWidget(empty)

    def _close_meters(self):
        for m in self.meters:
            try:
                m.close()
            except Exception:
                pass
        self.meters = []

    def _channels(self):
        return [self.mix_box.itemAt(i).widget() for i in range(self.mix_box.count())
                if isinstance(self.mix_box.itemAt(i).widget(), Channel)]

    def toggle_mute(self, key):
        """Raccourci « Couper / remettre le micro » : comme un clic sur le bouton muet. False si la source n'est pas là."""
        ch = next((c for c in self._channels() if c.key == key), None)
        if ch is None:
            return False
        ch.mute.setChecked(not ch.muted)
        return True

    # ---------- réglages en direct
    def _gain(self, key, effective):
        ch = next(c for c in self._channels() if c.key == key)
        mutes = dict(self.cfg["rec_mutes"])
        mutes[key] = ch.muted
        self.cfg.set("rec_mutes", {k: v for k, v in mutes.items() if v})
        if key == "@mic":
            self.cfg.set("rec_mic_gain", round(ch.gain, 4))
        else:
            gains = dict(self.cfg["rec_output_gains"])
            gains[key] = round(ch.gain, 4)
            self.cfg.set("rec_output_gains", gains)
        self._queue(("gain", key), effective)

    def _cam_moving(self, fx, fy):
        if self.recording:
            self._queue(("cam",), (fx, fy))

    def _cam_changed(self):
        self.cfg.set("cam_frac", [round(v, 4) for v in self.canvas.frac])
        self._cam_moving(*self.canvas.frac[:2])

    def _queue(self, key, value):
        self._pending[key] = value
        if not self.flush.isActive():
            self._flush()
            self.flush.start()

    def _flush(self):
        """Un ordre à la fois vers ffmpeg (il en lit un toutes les 20 ms) : seule la dernière valeur compte."""
        if not self._pending:
            self.flush.stop()
            return
        k, v = next(iter(self._pending.items()))
        del self._pending[k]
        if k[0] == "cam":
            self.cam_moved.emit(*v)
        else:
            self.gain_changed.emit(k[1], v)

    def _sources_menu(self):
        """Les sources, comme dans OBS, sans passer par les réglages : un micro, une ou plusieurs sorties son, la caméra.
        Fixées pendant l'enregistrement (ffmpeg les a déjà ouvertes)."""
        from ..recorder import list_outputs, mics
        from .camera import cameras
        cfg = self.cfg
        m = _StickyMenu(self)
        m.setMinimumWidth(320)
        m.addSection("Micro")
        mic_names = mics()
        for name in [""] + list(dict.fromkeys(mic_names + ([cfg["rec_mic"]] if cfg["rec_mic"] else []))):
            a = m.addAction(name.replace("SteelSeries ", "") if name else "Aucun")
            a.setToolTip(name)
            a.setCheckable(True)
            a.setChecked(cfg["rec_mic"] == name)
            a.triggered.connect(lambda _=False, n=name: self._set_source("rec_mic", n, m))
        m.addSection("Son du PC")
        outs = list_outputs()
        off = m.addAction("Aucun")
        off.setCheckable(True)
        off.setChecked(not cfg["rec_system"])
        off.triggered.connect(lambda: self._set_outputs(None, m))
        default = m.addAction("Sortie par défaut de Windows")
        default.setCheckable(True)
        default.setChecked(cfg["rec_system"] and not cfg["rec_outputs"])
        default.triggered.connect(lambda: self._set_outputs([], m))
        for name in list(dict.fromkeys(outs + cfg["rec_outputs"])):
            a = m.addAction(short_name(name))
            a.setToolTip(name)
            a.setCheckable(True)
            a.setChecked(cfg["rec_system"] and name in cfg["rec_outputs"])
            a.toggled.connect(lambda on, n=name: self._toggle_output(n, on, m))
        m.addSection("Caméra")
        for name in [""] + cameras():
            a = m.addAction(name or "Automatique")
            a.setCheckable(True)
            a.setChecked(cfg["cam_device"] == name)
            a.triggered.connect(lambda _=False, n=name: self._set_source("cam_device", n, m))
        m.exec(self.src_btn.mapToGlobal(self.src_btn.rect().bottomLeft()))

    def _set_source(self, key, value, menu):
        self.cfg.set(key, value)
        menu.close()
        self._sources_changed()

    def _set_outputs(self, outputs, menu):
        if outputs is None:
            self.cfg.set("rec_system", False)
        else:
            self.cfg.set("rec_system", True)
            self.cfg.set("rec_outputs", outputs)
        menu.close()
        self._sources_changed()

    def _toggle_output(self, name, on, _menu):
        outs = [o for o in self.cfg["rec_outputs"] if o != name] + ([name] if on else [])
        self.cfg.set("rec_outputs", outs)
        self.cfg.set("rec_system", True)
        self._sources_changed()

    def _sources_changed(self):
        self._build_mixer()
        self.sources_changed.emit()

    def _menu(self, gpos):
        m = QMenu(self)
        acts = {}
        if self.canvas.cam_on:
            acts["mirror"] = a = m.addAction("Miroir")
            a.setCheckable(True)
            a.setChecked(self.cfg["cam_mirror"])
            a.setEnabled(not self.recording)
            acts["square"] = a = m.addAction("Format carré")
            a.setCheckable(True)
            a.setChecked(self.cfg["cam_square"])
            a.setEnabled(not self.recording)
            acts["reset"] = m.addAction("Remettre en bas à droite")
            m.addSeparator()
            acts["off"] = a = m.addAction("Retirer la caméra")
            a.setEnabled(not self.recording)
        else:
            acts["on"] = a = m.addAction("Ajouter la caméra")
            a.setEnabled(not self.recording)
        act = m.exec(gpos)
        name = next((k for k, a in acts.items() if a is act), None)
        if name == "on":
            self.camera_toggled.emit(True)
        elif name == "off":
            self.camera_toggled.emit(False)
        elif name == "mirror":
            self.cfg.set("cam_mirror", act.isChecked())
        elif name == "square":
            self.cfg.set("cam_square", act.isChecked())
            self.set_camera(True, self.canvas.cam_text)
            self._cam_changed()
        elif name == "reset":
            self.canvas.frac = self.canvas._clamp(list(CAM_DEFAULT))
            self.canvas.update()
            self._cam_changed()

    # ---------- enregistrement
    def enter_recording(self, recorder):
        self.recording = True
        self.recorder = recorder
        self._elapsed = recorder.elapsed
        self.canvas.resizable = False
        if recorder.preview:
            # ffmpeg met ~0,5 à 1 s à ouvrir micro et webcam : en attendant sa première image, l'écran continue d'être lu
            # ici (pas d'image figée), la caméra garde sa dernière image
            recorder.preview_image.connect(self._live_frame)
        else:
            self.canvas.cam_img = QImage()
            self.canvas.live = False
            self._grab(self.box)
        self.rec_btn.setText("Arrêter")
        self.rec_btn.setIcon(icons.icon("stop", C.on_accent))
        self.rec_btn.setEnabled(True)
        self.trash.show()
        self.trash.setEnabled(True)
        self.cam_btn.setEnabled(False)
        self.src_btn.setEnabled(False)
        self.src_btn.setToolTip("Les sources se changent avant l'enregistrement")
        self.dot.setStyleSheet(f"color: {C.accent}; font-size: 11px;")
        self.state.setText("Enregistrement")
        self.canvas.update()

    def _live_frame(self, img):
        if not self.canvas.live:
            self._stop_grab()
            self.canvas.live = True
            self.canvas.cam_img = QImage()
        self.canvas.set_frame(img)

    def set_finishing(self):
        self.state.setText("Fin de l'enregistrement…")
        self.rec_btn.setEnabled(False)
        self.trash.setEnabled(False)

    def leave_recording(self):
        if self.recorder is not None:
            try:
                self.recorder.preview_image.disconnect(self._live_frame)
            except (RuntimeError, TypeError):
                pass
        self.recorder = None
        self.recording = False
        self._elapsed = lambda: 0.0
        self.canvas.live = False
        self.canvas.resizable = True
        self.rec_btn.setText("Enregistrer")
        self.rec_btn.setIcon(icons.icon("record", C.on_accent))
        self.rec_btn.setEnabled(True)
        self.trash.hide()
        self.cam_btn.setEnabled(True)
        self.src_btn.setEnabled(True)
        self.src_btn.setToolTip("Choisir le micro, les sons du PC et la caméra")
        self.dot.setStyleSheet(f"color: {C.t3}; font-size: 11px;")
        self.dot.setVisible(True)
        self.state.setText("Prêt")
        self.time.setText("00:00")
        self._grab(self.box)

    # ---------- vie de la fenêtre
    def _tick(self):
        if self.recording:
            t = int(self._elapsed())
            self.time.setText(f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60:02d}:{t % 60:02d}")
            self.dot.setVisible(int(time.monotonic() * 2) % 2 == 0)
        for ch in self._channels():
            ch.tick()

    def showEvent(self, e):
        super().showEvent(e)
        self._build_mixer()
        self.timer.start()
        if self.grabber is None and not self.canvas.live:
            QTimer.singleShot(0, lambda: self._grab(self.box))

    def hideEvent(self, e):                      # cachée (F6) : elle ne lit plus rien, l'enregistrement continue
        self.timer.stop()
        self._stop_grab()
        self._save_geom()
        super().hideEvent(e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.grabber is not None:
            self.grabber.width = self.preview_width()

    def dispose(self):
        self.timer.stop()
        self.flush.stop()
        self._stop_grab()
        self._close_meters()
        self._save_geom()
        self.hide()
        self.deleteLater()

    def closeEvent(self, e):
        self.timer.stop()
        self._stop_grab()
        self._close_meters()
        self._sources_key = None
        self._save_geom()
        super().closeEvent(e)
        self.closed.emit()


def short_name(name):
    """« Haut-parleurs (Realtek Audio) » → « Haut-parleurs » ; « SteelSeries Sonar - Gaming (…) » → « Sonar - Gaming »."""
    base = name.split(" (")[0].strip()
    return base.replace("SteelSeries ", "") or name
