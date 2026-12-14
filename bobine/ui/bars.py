"""Barres d'outils flottantes de l'éditeur : outils de dessin (verticale) et couleurs / épaisseur / actions (horizontale)."""
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QButtonGroup, QFrame, QHBoxLayout, QPushButton, QVBoxLayout

from . import icons
from .theme import C
from .widgets import button

PALETTE = ["#f2542d", "#ffd23f", "#3ecf8e", "#4f8cff", "#ffffff", "#111111"]
WIDTHS = [2, 4, 7]

TOOL_DEFS = [
    ("select", "pointer", "Sélection : déplacer ou redimensionner la zone"),
    ("pen", "pen", "Crayon"),
    ("highlight", "highlight", "Surligneur"),
    ("arrow", "arrow", "Flèche (Maj : angle droit)"),
    ("rect", "rect", "Rectangle (Maj : carré)"),
    ("ellipse", "ellipse", "Cercle, pour entourer (Maj : rond parfait)"),
    ("text", "text", "Texte"),
    ("step", "step", "Numéro"),
    ("blur", "blur", "Flouter"),
    ("lens", "lens", "Loupe : agrandit ce qui est dessous. Déplace-la, tire son bord pour la redimensionner, molette pour le zoom"),
]


def sep(vertical):
    f = QFrame()
    f.setObjectName("vsep" if vertical else "hsep")
    return f


class Swatch(QAbstractButton):
    def __init__(self, color):
        super().__init__()
        self.color = color
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFixedSize(24, 24)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QPointF(self.width() / 2, self.height() / 2)
        if self.isChecked():
            p.setPen(QPen(QColor(C.t1), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(c, 11, 11)
        p.setPen(QPen(QColor(C.line2), 1))
        p.setBrush(QColor(self.color))
        p.drawEllipse(c, 7.5, 7.5)


class WidthDot(QAbstractButton):
    def __init__(self, width):
        super().__init__()
        self.w = width
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFixedSize(28, 28)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.isChecked():
            p.setPen(QPen(QColor(C.line2), 1))
            p.setBrush(QColor(C.raised))
            p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 4, 4)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C.t1 if self.isChecked() else C.t2))
        r = 1.6 + self.w * 0.9
        p.drawEllipse(QPointF(self.width() / 2, self.height() / 2), r, r)


class ToolsBar(QFrame):
    tool_changed = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("bar")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(5, 5, 5, 5)
        lay.setSpacing(2)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons = {}
        for key, icon, tip in TOOL_DEFS:
            b = QPushButton()
            b.setObjectName("tool")
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setIcon(icons.icon(icon, C.t2, C.t1, 18))
            b.setIconSize(QSize(18, 18))
            b.clicked.connect(lambda _=False, k=key: self.tool_changed.emit(k))
            self.group.addButton(b)
            lay.addWidget(b)
            self.buttons[key] = b
            if key == "select":
                lay.addWidget(sep(False))
        self.buttons["select"].setChecked(True)

    def set_tool(self, key):
        self.buttons[key].setChecked(True)


class ActionBar(QFrame):
    color_changed = Signal(str)
    width_changed = Signal(int)
    undo = Signal()
    redo = Signal()
    action = Signal(str)        # copy | save | cancel

    def __init__(self, parent, color, width):
        super().__init__(parent)
        self.setObjectName("bar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 5, 5, 5)
        lay.setSpacing(4)
        self.colors = QButtonGroup(self)
        for c in PALETTE:
            s = Swatch(c)
            s.setChecked(c == color)
            s.clicked.connect(lambda _=False, v=c: self.color_changed.emit(v))
            self.colors.addButton(s)
            lay.addWidget(s)
        lay.addSpacing(4)
        lay.addWidget(sep(True))
        lay.addSpacing(4)
        self.widths = QButtonGroup(self)
        for w in WIDTHS:
            d = WidthDot(w)
            d.setChecked(w == width)
            d.clicked.connect(lambda _=False, v=w: self.width_changed.emit(v))
            self.widths.addButton(d)
            lay.addWidget(d)
        lay.addSpacing(4)
        lay.addWidget(sep(True))
        lay.addSpacing(4)
        for name, icon, tip, sig in (("undo", "undo", "Annuler (Ctrl+Z)", self.undo), ("redo", "redo", "Rétablir (Ctrl+Y)", self.redo)):
            b = QPushButton()
            b.setObjectName("tool")
            b.setToolTip(tip)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setIcon(icons.icon(icon, C.t2, C.t1, 18))
            b.setIconSize(QSize(18, 18))
            b.clicked.connect(lambda _=False, s=sig: s.emit())
            lay.addWidget(b)
        lay.addSpacing(4)
        lay.addWidget(sep(True))
        lay.addSpacing(6)
        for text, kind, icon, act, tip in (("Copier", "primary", "copy", "copy", "Copier l'image dans le presse-papiers, sans l'enregistrer (Ctrl+C)"),
                                           ("Enregistrer", "secondary", "save", "save", "Enregistrer (Ctrl+S), Ctrl+Maj+S : choisir l'emplacement")):
            b = button(text, kind, compact=True, icon=icon)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(lambda _=False, a=act: self.action.emit(a))
            lay.addWidget(b)
        x = button("", "ghost", compact=True, icon="x")
        x.setToolTip("Fermer (Échap)")
        x.setFocusPolicy(Qt.NoFocus)
        x.clicked.connect(lambda: self.action.emit("cancel"))
        lay.addWidget(x)


class ConfirmBar(QFrame):
    """Choix de la zone à filmer : démarrer ou annuler."""

    start = Signal()
    cancel = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("bar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 5, 5, 5)
        lay.setSpacing(6)
        go = button("Démarrer l'enregistrement", "primary", compact=True, icon="record")
        go.setToolTip("Entrée")
        go.setFocusPolicy(Qt.NoFocus)
        go.clicked.connect(self.start.emit)
        x = button("Annuler", "ghost", compact=True)
        x.setToolTip("Échap")
        x.setFocusPolicy(Qt.NoFocus)
        x.clicked.connect(self.cancel.emit)
        lay.addWidget(go)
        lay.addWidget(x)
