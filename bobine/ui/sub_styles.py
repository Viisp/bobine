"""Petits contrôles du panneau des sous-titres : grille des modèles, couleurs, champs − / +, liste des phrases."""
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QLineEdit, QPushButton,
                               QSpinBox, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)

from .. import subs
from . import icons
from .stage import SAMPLE_H, SAMPLE_W, style_sample
from .theme import C
from .widgets import label

CONTROLS_QSS = f"""
QPushButton#tog {{ background: {C.raised}; border: 1px solid {C.line2}; border-radius: 3px; min-height: 30px;
    min-width: 34px; padding: 0 8px; color: {C.t1}; font-weight: 600; }}
QPushButton#tog:hover {{ background: {C.hover}; }}
QPushButton#tog:focus {{ border: 1px solid {C.t1}; }}
QPushButton#tog:checked {{ border: 1px solid {C.accent}; background: {C.surface}; }}
"""


def stepper(sp):
    """Champ nombre avec de vrais boutons moins et plus (les flèches de Qt sont invisibles avec le thème)."""
    sp.setButtonSymbols(QSpinBox.NoButtons)
    sp.setAlignment(Qt.AlignCenter)
    sp.setMinimumWidth(48)
    sp.setMaximumWidth(56)
    out = []
    for ic, step, tip in (("minus", -1, "Moins"), ("plus", 1, "Plus")):
        b = tog("", tip, ic)
        b.setCheckable(False)
        b.setAutoRepeat(True)
        b.clicked.connect(lambda _=False, d=step: sp.stepBy(d))
        out.append(b)
    return out[0], sp, out[1]


class StyleTile(QAbstractButton):
    """Un modèle de sous-titres : son vrai rendu, et son nom dessous."""
    NAME_H = 34

    def __init__(self, key, name):
        super().__init__()
        self.key, self.img = key, None
        self.setText(name)
        self.setToolTip(name)
        self.setAccessibleName(f"Modèle {name}")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAttribute(Qt.WA_Hover)
        self.setFixedSize(SAMPLE_W, SAMPLE_H + self.NAME_H)

    def sizeHint(self):
        return QSize(SAMPLE_W, SAMPLE_H + self.NAME_H)

    def paintEvent(self, _):
        if self.img is None:
            self.img = style_sample(self.key)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(0, 0, SAMPLE_W, SAMPLE_H)
        clip = QPainterPath()
        clip.addRoundedRect(r, 3, 3)
        p.setClipPath(clip)
        p.drawImage(r, self.img)
        p.setClipping(False)
        on, lit = self.isChecked(), self.underMouse() or self.hasFocus()
        if on or lit:
            p.setPen(QPen(QColor(C.accent if on and not self.hasFocus() else C.t1), 2))
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 3, 3)
        f = QFont(self.font())
        f.setPixelSize(12)
        p.setFont(f)
        p.setPen(QColor(C.t1 if on or lit else C.t2))
        p.drawText(QRectF(0, SAMPLE_H + 4, SAMPLE_W, self.NAME_H - 4), Qt.AlignTop | Qt.AlignLeft | Qt.TextWordWrap, self.text())


class StyleGrid(QWidget):
    """Tous les modèles d'un coup d'œil : un clic applique."""
    chosen = Signal(str)

    def __init__(self, value):
        super().__init__()
        g = QGridLayout(self)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(6)
        self.group = QButtonGroup(self)
        self.tiles = {}
        for n, (key, st) in enumerate(subs.STYLES.items()):
            t = StyleTile(key, st["label"])
            t.clicked.connect(lambda _=False, k=key: self.chosen.emit(k))
            self.group.addButton(t)
            self.tiles[key] = t
            g.addWidget(t, n // 3, n % 3)
        g.setColumnStretch(3, 1)
        self.set_value(value)

    def set_value(self, key):
        if key in self.tiles:
            self.tiles[key].setChecked(True)


class _SplitEdit(QLineEdit):
    """Correction d'une phrase : Entrée au milieu du texte la coupe en deux au curseur."""
    split = Signal()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            pos, t = self.cursorPosition(), self.text()
            self.value = t[:pos].rstrip() + "\n" + t[pos:].lstrip() if t[:pos].strip() and t[pos:].strip() else t
            self.split.emit()
            return
        super().keyPressEvent(e)


class PhraseDelegate(QStyledItemDelegate):
    """Ligne de la liste des phrases : l'heure à gauche, le texte, un trait fin entre les lignes."""
    TIME_W = 46

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), 36)

    def paint(self, p, option, index):
        r = option.rect
        p.save()
        sel = bool(option.state & QStyle.State_Selected)
        if sel:
            p.fillRect(r, QColor(C.raised))
            p.fillRect(r.x(), r.y(), 2, r.height(), QColor(C.accent))
        elif option.state & QStyle.State_MouseOver:
            p.fillRect(r, QColor(255, 255, 255, 8))
        p.fillRect(r.x(), r.bottom(), r.width(), 1, QColor(C.line))
        f = QFont(option.font)
        f.setPixelSize(12)
        p.setFont(f)
        p.setPen(QColor(C.accent if sel else C.t3))
        p.drawText(r.adjusted(10, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, index.data(Qt.UserRole) or "")
        p.setFont(option.font)
        p.setPen(QColor(C.t1))
        tr = r.adjusted(self.TIME_W + 8, 0, -8, 0)
        p.drawText(tr, Qt.AlignVCenter | Qt.AlignLeft,
                   option.fontMetrics.elidedText(index.data() or "", Qt.ElideRight, tr.width()))
        p.restore()

    def createEditor(self, parent, option, index):
        ed = _SplitEdit(parent)
        ed.split.connect(lambda: (self.commitData.emit(ed), self.closeEditor.emit(ed)))
        return ed

    def updateEditorGeometry(self, ed, option, index):
        ed.setGeometry(option.rect.adjusted(self.TIME_W + 2, 3, -4, -4))

    def setEditorData(self, ed, index):
        ed.setText(index.data() or "")
        ed.end(False)

    def setModelData(self, ed, model, index):
        model.setData(index, getattr(ed, "value", None) or ed.text())

PALETTE = ["#FFFFFF", "#D4D4D4", "#737373", "#111111", "#FFE14D", "#FFE600", "#FF9F0A", "#F2542D", "#FF3B30",
           "#F472B6", "#C084FC", "#7C3AED", "#38BDF8", "#22D3EE", "#0A84FF", "#4ADE80", "#22C55E", "#C6F135"]


def tog(text, tip, icon=None):
    """Petit bouton à cocher ; icon : dessin au lieu du texte."""
    b = QPushButton(text)
    b.setObjectName("tog")
    b.setCheckable(True)
    b.setCursor(Qt.PointingHandCursor)
    b.setFocusPolicy(Qt.TabFocus)
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    if icon:
        b.setIcon(icons.icon(icon, C.t1))
    return b


class ColorChip(QPushButton):
    """Carré de couleur (vide = barré : aucune couleur)."""

    def __init__(self, tip, size=32):
        super().__init__()
        self.setStyleSheet(f"QPushButton {{ min-height: {size}px; max-height: {size}px; min-width: {size}px;"
                           f" max-width: {size}px; padding: 0px; border: 0px; }}")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tip)
        self.color = ""

    def set_color(self, c):
        self.color = c or ""
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        lit = self.underMouse() or self.hasFocus()
        p.setPen(QPen(QColor(C.t1 if lit else C.line2), 2 if self.hasFocus() else 1))
        p.setBrush(QColor(self.color) if self.color else QColor(C.raised))
        p.drawRoundedRect(r, 3, 3)
        if not self.color:
            p.setPen(QPen(QColor(C.t3), 1.5))
            p.drawLine(r.bottomLeft() + QPointF(5, -5), r.topRight() + QPointF(-5, 5))


class ColorPopup(QFrame):
    """Choix de couleur moderne : pastilles + code couleur (remplace la boîte de Windows)."""
    chosen = Signal(str)

    def __init__(self, title, current, parent):
        super().__init__(parent, Qt.Popup)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setObjectName("pop")
        self.setStyleSheet(f"QFrame#pop {{ background: {C.surface}; border: 1px solid {C.line2}; border-radius: 5px; }}"
                           f"QLineEdit {{ background: {C.bg}; border: 1px solid {C.line2}; border-radius: 3px;"
                           f" padding: 4px 6px; font-family: Consolas; }}")
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 12)
        v.setSpacing(8)
        v.addWidget(label(title, "muted"))
        grid = QGridLayout()
        grid.setSpacing(6)
        for n, c in enumerate(PALETTE):
            chip = ColorChip(c)
            chip.setAccessibleName(f"Couleur {c}")
            chip.set_color(c)
            chip.clicked.connect(lambda _=False, col=c: self._pick(col))
            grid.addWidget(chip, n // 6, n % 6)
        v.addLayout(grid)
        h = QHBoxLayout()
        self.prev = ColorChip("Couleur choisie")
        self.prev.set_color(current)
        h.addWidget(self.prev)
        self.hex = QLineEdit(current.upper())
        self.hex.setMaxLength(7)
        self.hex.setPlaceholderText("#RRGGBB")
        self.hex.textChanged.connect(self._typed)
        self.hex.returnPressed.connect(lambda: self._pick(self.hex.text()))
        h.addWidget(self.hex, 1)
        ok = QPushButton("OK")
        ok.setObjectName("tog")
        ok.setCursor(Qt.PointingHandCursor)
        ok.clicked.connect(lambda: self._pick(self.hex.text()))
        h.addWidget(ok)
        v.addLayout(h)

    def _typed(self, t):
        t = t if t.startswith("#") else "#" + t
        if QColor.isValidColorName(t) and len(t) == 7:
            self.prev.set_color(t)

    def _pick(self, c):
        c = c if c.startswith("#") else "#" + c
        if QColor.isValidColorName(c) and len(c) == 7:
            self.chosen.emit(QColor(c).name().upper())
            self.close()
