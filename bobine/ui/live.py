"""Annotation pendant l'enregistrement : un calque transparent sur la zone filmée (il apparaît dans la vidéo)
et une barre d'outils exclue de la capture (elle n'apparaît jamais). Zoom plein cadre, traits qui s'effacent seuls."""
import ctypes
import time
from ctypes import wintypes

from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRect, QRectF, QSize, QTimer, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QWidget

from ..annot import Item, paint_item, text_font
from ..screens import grab_desktop
from . import icons, motion
from .bars import PALETTE, WIDTHS, Swatch, WidthDot, sep
from .overlay import TextEdit
from .record import exclude_from_capture
from .theme import C

_user32 = ctypes.windll.user32
_user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
_user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
_user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
GWL_EXSTYLE, WS_EX_TRANSPARENT, WS_EX_LAYERED = -20, 0x20, 0x80000
_user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
HWND_TOPMOST, SWP_KEEP = wintypes.HWND(-1), 0x1 | 0x2 | 0x10           # NOSIZE | NOMOVE | NOACTIVATE

FADE_AFTER, FADE_TIME = 3.0, 1.0
ZOOM_TIME = 450                         # entrée / sortie du zoom (ms), en douceur comme une caméra
FOLLOW = 0.08                           # en zoom, la vue rattrape la souris de 8 % de l'écart toutes les 16 ms (glissé, pas saccadé)        # un trait « qui s'efface » reste 3 s puis disparaît en 1 s
ZOOM_MIN, ZOOM_MAX = 1.5, 6.0


def bring_to_front(*widgets):
    """Remet des fenêtres au premier plan sans les activer. Un clic sur le calque le fait passer devant ses barres :
    sans ça, elles restent visibles au travers mais ne reçoivent plus aucun clic."""
    for w in widgets:
        if w is not None and w.isVisible():
            _user32.SetWindowPos(int(w.winId()), HWND_TOPMOST, 0, 0, 0, 0, SWP_KEEP)


def set_click_through(widget, on):
    """Les clics traversent la fenêtre (on) ou elle les reçoit (off), sans la recréer : pas de scintillement dans la vidéo."""
    hwnd = int(widget.winId())
    style = _user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    style = style | WS_EX_TRANSPARENT | WS_EX_LAYERED if on else style & ~WS_EX_TRANSPARENT
    _user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style)


class LiveCanvas(QWidget):
    zoom_changed = Signal(bool)
    touched = Signal()                 # le calque vient de passer au premier plan : remettre les barres devant
    exit_requested = Signal()          # Échap hors du zoom : quitter l'annotation
    TOOLS = ("pen", "highlight", "arrow", "rect", "ellipse", "text", "step")

    def __init__(self, region, cfg):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.region = QRect(region)
        self.setGeometry(self.region)
        self.cfg = cfg
        self.tool, self.color, self.pen_w = "pen", cfg["color"], cfg["width"]
        self.items, self.zoom_items, self.redo_stack, self.cur = [], [], [], None
        self.step_n, self.fade, self.interact = 1, False, False
        self.edit = None
        self.zoom_pm, self.zoom_level, self.zoom_target, self.view = None, 1.0, 2.5, QPointF(0, 0)
        self.zooming = False                               # vrai de l'entrée en zoom jusqu'à la demande de sortie
        self.lens = False                                  # mode loupe : le prochain clic zoome là où il tombe
        self.drawing = False
        self.anim = QVariantAnimation(self)
        self.anim.setDuration(motion.ms(ZOOM_TIME))
        self.anim.setEasingCurve(QEasingCurve.InOutCubic)
        self.view_goal = QPointF(0, 0)                     # où la souris veut amener la vue ; self.view y glisse peu à peu
        self.glide = QTimer(self)
        self.glide.setInterval(16)
        self.glide.timeout.connect(self._glide)
        self.anim.valueChanged.connect(self._set_level)
        self.anim.finished.connect(self._anim_done)
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._tick)
        self.timer.start()

    # ---------- réglages ----------
    def present(self):
        self.show()
        self.raise_()

    def set_tool(self, key):
        self._commit_text()
        self.tool = key

    def set_color(self, c):
        self.color = c
        self.cfg.set("color", c)

    def set_width(self, w):
        self.pen_w = w
        self.cfg.set("width", w)

    def set_interact(self, on):
        """True : les clics traversent le calque (tu utilises tes applications, les dessins restent visibles)."""
        self.interact = on
        self._commit_text()
        set_click_through(self, on)
        self.update()

    def set_fade(self, on):
        self.fade = on

    def current(self):
        return self.zoom_items if self.zoom_pm is not None else self.items

    # ---------- zoom plein cadre ----------
    def set_lens(self, on):
        """Bouton loupe : arme le zoom sans zoomer. Un clic zoome à cet endroit, un autre clic dézoome."""
        self.lens = on
        if on:
            self.setCursor(QCursor(icons.pixmap("lens", "#ffffff", 22), 9, 9))
        else:
            self.unsetCursor()
            self.toggle_zoom(False)

    def toggle_zoom(self, on=None, at=None):
        want = (self.zoom_pm is None) if on is None else on
        if want and self.zoom_pm is None:
            self._commit_text()
            bg, virt, scale = grab_desktop()                       # le calque (dessins compris) est dans l'image, la barre non
            r = self.region.translated(-virt.topLeft())
            self.zoom_pm = bg.copy(round(r.x() * scale), round(r.y() * scale), round(r.width() * scale), round(r.height() * scale))
            self.zoom_pm.setDevicePixelRatio(scale)
            self.zoom_items, self.redo_stack = [], []
            self.view = QPointF(at) if at is not None else QPointF(self.mapFromGlobal(QCursor.pos()))   # zoom là où tu vises
            self.view_goal = QPointF(self.view)
            self.zooming = True
            self._animate(self.zoom_target)
            self.zoom_changed.emit(True)
        elif not want and self.zoom_pm is not None:
            self._commit_text()
            self.zooming = False
            self._animate(1.0)
            self.zoom_changed.emit(False)
        return self.zoom_pm is not None

    def _animate(self, target):
        self.anim.stop()
        self.anim.setStartValue(float(self.zoom_level))
        self.anim.setEndValue(float(target))
        self.anim.start()

    def _glide(self):
        d = self.view_goal - self.view
        if self.zoom_pm is None or d.manhattanLength() < 0.5:
            self.view = QPointF(self.view_goal)
            self.glide.stop()
        else:
            self.view += d * FOLLOW
        self.update()

    def _set_level(self, v):
        self.zoom_level = float(v)
        self.update()

    def _anim_done(self):
        if self.zoom_level <= 1.001:                               # retour à la vue normale : on libère l'instantané
            self.zoom_pm, self.zoom_items, self.zoom_level = None, [], 1.0
            self.update()

    def wheelEvent(self, e):
        if self.zoom_pm is not None and self.zooming:
            self.zoom_target = min(max(self.zoom_target + (0.5 if e.angleDelta().y() > 0 else -0.5), ZOOM_MIN), ZOOM_MAX)
            self._animate(self.zoom_target)
            e.accept()
        else:
            super().wheelEvent(e)

    # ---------- dessin ----------
    def _alpha(self, it, now):
        if not getattr(it, "fade", False):
            return 1.0
        age = now - it.born
        return 1.0 if age < FADE_AFTER else max(0.0, 1.0 - (age - FADE_AFTER) / FADE_TIME)

    def _tick(self):
        now = time.time()
        changed = False
        for lst in (self.items, self.zoom_items):
            keep = [it for it in lst if self._alpha(it, now) > 0]
            if len(keep) != len(lst):
                lst[:] = keep
                changed = True
        if changed or any(getattr(it, "fade", False) for it in self.current()):
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        w, h = self.width(), self.height()
        if self.zoom_pm is not None:
            lv = max(self.zoom_level, 1.0)
            vw, vh = w / lv, h / lv
            sx = min(max(self.view.x() - vw / 2, 0), w - vw)
            sy = min(max(self.view.y() - vh / 2, 0), h - vh)
            s = self.zoom_pm.devicePixelRatio()
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawPixmap(QRectF(0, 0, w, h), self.zoom_pm, QRectF(sx * s, sy * s, vw * s, vh * s))
        elif not self.interact:
            p.fillRect(self.rect(), QColor(0, 0, 0, 2))           # invisible, mais la fenêtre reçoit les clics
        now = time.time()
        for it in self.current() + ([self.cur] if self.cur else []):
            p.setOpacity(self._alpha(it, now))
            paint_item(p, it, None)
        p.setOpacity(1.0)

    # ---------- souris ----------
    def mousePressEvent(self, e):
        QTimer.singleShot(0, self.touched.emit)
        pos = e.position()
        if e.button() == Qt.RightButton:
            self.toggle_zoom(False)
            return
        if e.button() == Qt.MiddleButton or (e.button() == Qt.LeftButton and self.lens):
            self.toggle_zoom(not self.zooming, at=pos)        # clic molette (ou clic en mode loupe) : zoom / dézoom ici
            return
        if e.button() != Qt.LeftButton:
            return
        self._commit_text()
        self.setFocus()
        if self.tool == "text":
            self._open_text(pos)
        elif self.tool == "step":
            it = self._new(Item("step", self.color, self.pen_w, [QPointF(pos)], n=self.step_n))
            self.step_n += 1
            self.current().append(it)
            self.redo_stack.clear()
        else:
            self.cur = self._new(Item(self.tool, self.color, self.pen_w, [QPointF(pos)]))
            self.drawing = True
        self.update()

    def _new(self, it):
        it.born, it.fade = time.time(), self.fade
        return it

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self.cur is not None:
            self._extend(pos)
        elif self.zoom_pm is not None and not self.drawing:
            self.view_goal = QPointF(pos)                          # en zoom, la vue suit la souris, en glissant
            if not self.glide.isActive():
                self.glide.start()
        self.update()

    def _extend(self, pos):
        it = self.cur
        if it.kind in ("pen", "highlight"):
            if (QPointF(pos) - it.pts[-1]).manhattanLength() >= 2:
                it.pts.append(QPointF(pos))
            return
        a, b = it.pts[0], QPointF(pos)
        if QGuiApplication.keyboardModifiers() & Qt.ShiftModifier:
            dx, dy = b.x() - a.x(), b.y() - a.y()
            if it.kind in ("rect", "ellipse"):
                m = max(abs(dx), abs(dy))
                b = QPointF(a.x() + (m if dx >= 0 else -m), a.y() + (m if dy >= 0 else -m))
            elif it.kind == "arrow":
                b = QPointF(b.x(), a.y()) if abs(dx) >= abs(dy) else QPointF(a.x(), b.y())
        it.pts = [a, b]

    def changeEvent(self, e):
        if e.type() == QEvent.ActivationChange and self.isActiveWindow():
            QTimer.singleShot(0, self.touched.emit)
        super().changeEvent(e)

    def mouseReleaseEvent(self, e):
        it, self.cur, self.drawing = self.cur, None, False
        if it is None:
            return
        ok = len(it.pts) >= 1 if it.kind in ("pen", "highlight") else (len(it.pts) == 2 and (it.pts[1] - it.pts[0]).manhattanLength() > 3)
        if ok:
            it.born = time.time()
            self.current().append(it)
            self.redo_stack.clear()
        self.update()

    # ---------- texte ----------
    def _open_text(self, pos):
        e = TextEdit(self)
        e.setFont(text_font(self.pen_w))
        e.setStyleSheet(f"QLineEdit {{ color: {self.color}; background: rgba(20,20,20,170); border: 1px dashed {C.accent};"
                        f" border-radius: 3px; padding: 4px; }}")
        e.setGeometry(int(pos.x()) - 5, int(pos.y()) - 5, 200, e.fontMetrics().height() + 10)
        e.textChanged.connect(lambda t, ed=e: ed.setFixedWidth(max(200, ed.fontMetrics().horizontalAdvance(t) + 24)))
        e.committed.connect(self._commit_text)
        e.cancelled.connect(self._cancel_text)
        e.show()
        e.setFocus()
        self.edit, self.edit_color, self.edit_width, self.edit_pos = e, self.color, self.pen_w, QPointF(pos)

    def _commit_text(self):
        e, self.edit = self.edit, None
        if not e:
            return
        text = e.text().strip()
        e.hide()
        e.deleteLater()
        if text:
            self.current().append(self._new(Item("text", self.edit_color, self.edit_width, [self.edit_pos], text=text)))
            self.redo_stack.clear()
        self.update()

    def _cancel_text(self):
        e, self.edit = self.edit, None
        if e:
            e.hide()
            e.deleteLater()

    # ---------- annuler / effacer / clavier ----------
    def undo(self):
        self._commit_text()
        lst = self.current()
        if lst:
            it = lst.pop()
            if it.kind == "step":
                self.step_n = max(1, self.step_n - 1)
            self.redo_stack.append(it)
            self.update()

    def clear(self):
        self._commit_text()
        self.current().clear()
        self.redo_stack.clear()
        self.step_n = 1
        self.update()

    def keyPressEvent(self, e):
        ctrl = bool(e.modifiers() & Qt.ControlModifier)
        if e.key() == Qt.Key_Escape:
            if self.zooming:
                self.toggle_zoom(False)
            elif self.edit is None:
                self.exit_requested.emit()
        elif ctrl and e.key() == Qt.Key_Z:
            self.undo()
        elif e.key() == Qt.Key_Delete:
            self.clear()
        else:
            super().keyPressEvent(e)


class LiveToolbar(QFrame):
    """Barre d'outils de l'annotation en direct. Exclue de la capture : jamais dans la vidéo."""

    tool_changed = Signal(str)
    color_changed = Signal(str)
    width_changed = Signal(int)
    undo = Signal()
    clear = Signal()
    interact = Signal(bool)
    zoom = Signal(bool)
    fade = Signal(bool)
    closed = Signal()

    DEFS = [("pen", "pen", "Crayon"), ("highlight", "highlight", "Surligneur"), ("arrow", "arrow", "Flèche (Shift : droite)"),
            ("rect", "rect", "Rectangle (Shift : carré)"), ("ellipse", "ellipse", "Cercle"), ("text", "text", "Texte"),
            ("step", "step", "Numéro")]

    def __init__(self, color, width):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.setObjectName("bar")
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 5, 6, 5)
        lay.setSpacing(2)
        self.mode = self._button("pointer", "Souris libre (dessins gardés)", checkable=True)
        self.mode.toggled.connect(self.interact.emit)
        lay.addWidget(self.mode)
        lay.addWidget(sep(True))
        self.tools = {}
        for key, icon, tip in self.DEFS:
            b = self._button(icon, tip, checkable=True)
            b.clicked.connect(lambda _=False, k=key: self._pick(k))
            lay.addWidget(b)
            self.tools[key] = b
        self.tools["pen"].setChecked(True)
        lay.addWidget(sep(True))
        self.zoom_btn = self._button("lens", "Zoom : clic pour zoomer, molette pour régler", checkable=True)
        self.zoom_btn.toggled.connect(self.zoom.emit)
        self.fade_btn = self._button("clock", "Traits effacés après 3 s", checkable=True)
        self.fade_btn.toggled.connect(self.fade.emit)
        lay.addWidget(self.zoom_btn)
        lay.addWidget(self.fade_btn)
        lay.addWidget(sep(True))
        self.swatches = []
        for c in PALETTE:
            s = Swatch(c)
            s.setChecked(c == color)
            s.clicked.connect(lambda _=False, v=c: self._color(v))
            lay.addWidget(s)
            self.swatches.append(s)
        lay.addWidget(sep(True))
        self.dots = []
        for w in WIDTHS:
            d = WidthDot(w)
            d.setChecked(w == width)
            d.clicked.connect(lambda _=False, v=w: self._width(v))
            lay.addWidget(d)
            self.dots.append(d)
        lay.addWidget(sep(True))
        undo = self._button("undo", "Annuler (Ctrl+Z)")
        undo.clicked.connect(self.undo.emit)
        clear = self._button("trash", "Tout effacer")
        clear.clicked.connect(self.clear.emit)
        done = self._button("x", "Terminer l'annotation (l'enregistrement continue)")
        done.clicked.connect(self.closed.emit)
        for b in (undo, clear):
            lay.addWidget(b)
        lay.addWidget(sep(True))
        lay.addWidget(done)

    @staticmethod
    def _button(icon, tip, checkable=False):
        b = QPushButton()
        b.setObjectName("tool")
        b.setCheckable(checkable)
        b.setToolTip(tip)
        b.setCursor(Qt.PointingHandCursor)
        b.setFocusPolicy(Qt.NoFocus)
        b.setIcon(icons.icon(icon, C.t2, C.t1, 18))
        b.setIconSize(QSize(18, 18))
        return b

    def _pick(self, key):
        for k, b in self.tools.items():
            b.setChecked(k == key)
        if self.mode.isChecked():
            self.mode.setChecked(False)                            # choisir un outil = reprendre le dessin
        self.tool_changed.emit(key)

    def _color(self, c):
        for s in self.swatches:
            s.setChecked(s.color == c)
        self.color_changed.emit(c)

    def _width(self, w):
        for d in self.dots:
            d.setChecked(d.w == w)
        self.width_changed.emit(w)

    def place(self, region):
        """En haut au centre de la zone filmée (invisible dans la vidéo, comme toute la barre)."""
        self.adjustSize()
        screen = QGuiApplication.screenAt(region.center()) or QGuiApplication.primaryScreen()
        sg = screen.geometry()
        vis = sg.intersected(region) if sg.intersects(region) else sg      # partie de la zone qui est sur cet écran
        x = min(max(vis.center().x() - self.width() // 2, sg.left() + 4), sg.right() - self.width() - 4)   # jamais hors de l'écran
        self.move(x, vis.top() + 12)


def open_live(region, cfg):
    """Crée le calque et sa barre, les relie, et renvoie (calque, barre)."""
    canvas, bar = LiveCanvas(region, cfg), LiveToolbar(cfg["color"], cfg["width"])
    bar.tool_changed.connect(canvas.set_tool)
    bar.color_changed.connect(canvas.set_color)
    bar.width_changed.connect(canvas.set_width)
    bar.interact.connect(canvas.set_interact)
    bar.zoom.connect(canvas.set_lens)
    bar.fade.connect(canvas.set_fade)
    bar.undo.connect(canvas.undo)
    bar.clear.connect(canvas.clear)
    canvas.touched.connect(lambda: bring_to_front(bar))
    canvas.exit_requested.connect(bar.closed.emit)
    canvas.present()
    bar.show()
    exclude_from_capture(bar)
    bar.place(region)
    return canvas, bar


_ = (QPen, set_click_through)
