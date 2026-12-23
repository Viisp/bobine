"""Composants maison : carte, ligne de réglage, interrupteur, contrôle segmenté, sélecteur, progression."""
import re

from PySide6.QtCore import Property, QEasingCurve, QEvent, QPropertyAnimation, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QAbstractSlider, QAbstractSpinBox, QComboBox, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QMenu, QToolTip,
                               QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from . import icons, motion
from .glass import GlassButton
from .theme import C


def label(text, name="", wrap=False):
    lb = QLabel(text)
    if name:
        lb.setObjectName(name)
    lb.setWordWrap(wrap)
    return lb


def button(text, kind="secondary", compact=False, icon=None):
    b = GlassButton(text, kind) if kind in ("primary", "secondary") and text else QPushButton(text)
    b.setObjectName(kind)
    b.setCursor(Qt.PointingHandCursor)
    if compact:
        b.setProperty("compact", True)
    if icon:
        b.setIcon(icons.icon(icon, C.t2 if kind in ("ghost", "secondary") else C.on_accent))
    return b


def name_controls(root, name=""):
    """Donne un nom lisible par les lecteurs d'écran aux contrôles qui n'ont pas de texte : celui de la ligne, ou leur
    info-bulle."""
    kinds = (QAbstractButton, QComboBox, QAbstractSlider, QLineEdit, QAbstractSpinBox, Segmented)
    for w in [root] + root.findChildren(QWidget):
        if not isinstance(w, kinds) or w.accessibleName():
            continue
        text = w.text() if isinstance(w, QAbstractButton) else ""
        own = text or w.toolTip()
        if name and name != own:
            own = f"{name}, {own}" if own else name
        if own:
            w.setAccessibleName(own)


class ToolButton(QAbstractButton):
    """Bouton d'outil plat : icône + texte, fond au survol. compact : icône seule (fenêtre étroite), 32 px au moins."""

    def __init__(self, text, icon, tip="", checkable=False, strong=False):
        super().__init__()
        self.setText(text)
        self.ic, self.strong, self.compact = icon, strong, not text
        self.setToolTip(tip or text)
        self.setAccessibleName(text or tip)
        self.setCheckable(checkable)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAttribute(Qt.WA_Hover)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def set_icon(self, name):
        self.ic = name
        self.update()

    def set_compact(self, on):
        on = on or not self.text()
        if on != self.compact:
            self.compact = on
            self.updateGeometry()
            self.update()

    def sizeHint(self):
        if self.compact:
            return QSize(34, 32)
        return QSize(16 + 7 + QFontMetrics(self.font()).horizontalAdvance(self.text()) + 20, 32)

    minimumSizeHint = sizeHint

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.4)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        on, hover = self.isChecked(), self.underMouse() and self.isEnabled()
        if on or hover or self.isDown() or self.hasFocus():
            p.setPen(QPen(QColor(C.t1), 1.5) if self.hasFocus() else QPen(QColor(C.line2), 1) if on else Qt.NoPen)
            p.setBrush(QColor(C.hover if self.isDown() else C.raised) if on or hover or self.isDown() else Qt.NoBrush)
            p.drawRoundedRect(r, 5, 5)
        color = C.t1 if self.strong or on or hover else C.t2
        y = (self.height() - 16) // 2
        if self.compact:
            p.drawPixmap((self.width() - 16) // 2, y, icons.pixmap(self.ic, color, 16))
            return
        p.drawPixmap(10, y, icons.pixmap(self.ic, color, 16))
        p.setPen(QColor(color))
        p.setFont(self.font())
        p.drawText(self.rect().adjusted(33, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, self.text())


class Bubble(QFrame):
    """Message court affiché à côté du bouton utilisé, avec une action possible (« Annuler »). Il s'efface seul."""

    def __init__(self, window):
        super().__init__(window)
        self.setObjectName("bubble")
        self.setStyleSheet(f"QFrame#bubble {{ background: {C.t1}; border: 0; border-radius: 5px; }}"
                           f"QFrame#bubble QLabel {{ color: {C.on_accent}; font-weight: 500; }}"
                           f"QFrame#bubble QPushButton {{ color: {C.on_accent}; background: transparent; padding: 0 8px;"
                           f" min-height: 32px; font-weight: 700; text-decoration: underline; border: 0; }}")
        h = QHBoxLayout(self)
        h.setContentsMargins(12, 4, 12, 4)
        h.setSpacing(6)
        self.text = QLabel()
        self.text.setMinimumHeight(32)
        h.addWidget(self.text)
        self.act = QPushButton()
        self.act.setCursor(Qt.PointingHandCursor)
        self.act.clicked.connect(self._do)
        h.addWidget(self.act)
        self._fn = self._end = None
        self._timer = QTimer(self, singleShot=True)
        self._timer.timeout.connect(self.dismiss)
        self.hide()

    def say(self, text, anchor=None, action="", fn=None, end=None, ms=4500):
        """anchor : bouton concerné (sinon en bas au centre). fn : appelé par l'action. end : appelé si le message
        disparaît sans que l'action ait servi."""
        self.dismiss()
        self._fn, self._end = fn, end
        self.text.setWordWrap(False)
        self.setMinimumWidth(0)
        self.setMaximumWidth(16777215)
        self.text.setText(text)
        self.setAccessibleName(text)
        self.act.setText(action)
        self.act.setVisible(bool(action))
        win = self.parentWidget()
        if self.sizeHint().width() > win.width() - 24:
            self.text.setWordWrap(True)
            self.setFixedWidth(win.width() - 24)
        self.adjustSize()
        w, h = self.width(), self.height()
        if anchor is not None and anchor.isVisible() and win.isAncestorOf(anchor):
            c = anchor.mapTo(win, anchor.rect().center())
            x, y = c.x() - w // 2, c.y() - anchor.height() // 2 - h - 6
            if y < 6:
                y = c.y() + anchor.height() // 2 + 6
        else:
            x, y = (win.width() - w) // 2, win.height() - h - 20
        self.move(max(12, min(x, win.width() - w - 12)), max(6, y))
        self.show()
        self.raise_()
        motion.fade_in(self)
        self._timer.start(ms)

    def _do(self):
        fn, self._fn, self._end = self._fn, None, None
        self._timer.stop()
        self.hide()
        if fn:
            fn()

    def dismiss(self):
        self._timer.stop()
        self.hide()
        end, self._fn, self._end = self._end, None, None
        if end:
            end()


class Dot(QWidget):
    """Petit point de couleur (enregistrement en cours)."""

    def __init__(self, color):
        super().__init__()
        self.setFixedSize(10, 16)
        self._color = color

    def set_color(self, color):
        self._color = color
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self._color))
        p.drawEllipse(QRectF(1, 4, 8, 8))


class Elided(QLabel):
    """Étiquette sur une seule ligne, tronquée avec … quand la place manque."""

    def __init__(self, text="", name=""):
        super().__init__(text)
        if name:
            self.setObjectName(name)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._full = text

    def setText(self, text):
        if text == self._full and self.toolTip() == text:
            return
        self._full = text
        super().setText(text)
        self.setToolTip(text)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setPen(self.palette().color(self.foregroundRole()))
        p.setFont(self.font())
        fm = QFontMetrics(self.font())
        p.drawText(self.rect(), Qt.AlignLeft | Qt.AlignVCenter, fm.elidedText(self._full, Qt.ElideRight, self.width()))

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())


class Card(QFrame):
    """Carte : lignes séparées par des filets, ou contenu libre."""

    def __init__(self, padding=0):
        super().__init__()
        self.setObjectName("card")
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(padding, padding, padding, padding)
        self.box.setSpacing(0)

    def add_row(self, row):
        if self.box.count():
            div = QFrame()
            div.setObjectName("divider")
            div.setFixedHeight(1)
            self.box.addWidget(div)
        self.box.addWidget(row)


class _Note(Elided):
    """Description d'une ligne : cachée (visible au survol) tant qu'elle garde son texte d'origine."""

    def __init__(self, text, name=""):
        super().__init__(text, name)
        self._first = text
        self.always = False

    def show(self):
        self.always = True
        super().show()

    def setText(self, text):
        super().setText(text)
        self.setVisible(self.always or text != self._first)


class Row(QWidget):
    """Titre + description à gauche, contrôle à droite."""

    def __init__(self, title, desc="", control=None, icon=None):
        super().__init__()
        self.title = title          # pour la recherche Ctrl + K
        self.setMinimumHeight(50)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 8, 18, 8)
        lay.setSpacing(12)
        if icon:
            ic = QLabel()
            ic.setPixmap(icons.pixmap(icon, C.t2, 18))
            ic.setFixedSize(18, 18)
            lay.addWidget(ic, 0, Qt.AlignVCenter)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(Elided(title, "h2"))
        if desc:
            # explication au survol : la page reste légère. Un message (ex. raccourci refusé) s'affiche, lui, en clair
            d = _Note(desc, "faint")
            texts.addWidget(d)
            d.hide()
            self.setToolTip(desc)
            self.desc = d
        lay.addLayout(texts, 1)
        if control is not None:
            name_controls(control, title)
            lay.addWidget(control, 0, Qt.AlignRight | Qt.AlignVCenter)


class Toggle(QAbstractButton):
    def __init__(self, checked=False):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFocusPolicy(Qt.TabFocus)          # contour de sélection : seulement au clavier
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(40, 24)
        self._x = 1.0 if checked else 0.0
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(motion.ms(160))
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._slide)

    def _slide(self, on):
        self._anim.stop()
        self._anim.setStartValue(self._x)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def _get(self):
        return self._x

    def _set(self, v):
        self._x = v
        self.update()

    knob = Property(float, _get, _set)

    def paintEvent(self, _):
        # interrupteur façon Geist (référence de Tom) : piste pilule, rond clair avec une ombre fine, accent quand activé
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.45)
        w, h = self.width(), self.height()
        off, on = QColor("#0a0a0a"), QColor(C.accent)
        mix = QColor(*(int(off.getRgb()[i] + (on.getRgb()[i] - off.getRgb()[i]) * self._x) for i in range(3)))
        p.setBrush(mix)
        p.setPen(QPen(QColor(C.t1), 2) if self.hasFocus() else QPen(QColor(255, 255, 255, 36), 1))
        e_ = 1.0 if self.hasFocus() else 0.5
        p.drawRoundedRect(QRectF(e_, e_, w - 2 * e_, h - 2 * e_), h / 2 - e_, h / 2 - e_)
        d = h - 2
        x = 1 + (w - d - 2) * self._x
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 70))
        p.drawEllipse(QRectF(x - 0.5, 1.5, d + 1, d + 1))
        p.setBrush(QColor("#ededed"))
        p.drawEllipse(QRectF(x, 1, d, d))


class Segmented(QWidget):
    """Choix exclusif : une pastille glisse d'une option à l'autre. Options : (clé, texte) ou (clé, texte, icône)."""

    changed = Signal(str)
    PAD = 3

    def __init__(self, options, value, tips=None, pad=36):
        super().__init__()
        self._pad = pad                    # place autour de chaque texte
        self._tips = tips or {}            # explication propre à chaque choix, au survol
        self._opts = [(o[0], o[1], o[2] if len(o) > 2 else None) for o in options]
        self._value = value
        self._hover = -1
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.TabFocus)
        self.setFixedHeight(38)
        self._seg_w = self._measure()
        self.setFixedWidth(self._seg_w * len(self._opts) + 2 * self.PAD)
        self._x = float(self._target_x())
        self._anim = QPropertyAnimation(self, b"thumb", self)
        self._anim.setDuration(motion.ms(180))
        self._anim.setEasingCurve(QEasingCurve.OutCubic)

    def _measure(self):
        fm = QFontMetrics(self.font())
        return max(fm.horizontalAdvance(t) + (26 if ic else 0) + self._pad for _, t, ic in self._opts)

    def set_pad(self, pad):
        """Plus serré dans une fenêtre étroite."""
        if pad != self._pad:
            self._pad = pad
            self._seg_w = self._measure()
            self.setFixedWidth(self._seg_w * len(self._opts) + 2 * self.PAD)
            self._anim.stop()
            self._x = float(self._target_x())
            self.update()

    def _index(self):
        return next((i for i, (k, _, _) in enumerate(self._opts) if k == self._value), 0)

    def _target_x(self):
        return self.PAD + self._index() * self._seg_w

    def value(self):
        return self._value

    def set_value(self, key, animate=True):
        if key == self._value:
            return
        self._value = key
        self._anim.stop()
        if animate:
            self._anim.setStartValue(self._x)
            self._anim.setEndValue(float(self._target_x()))
            self._anim.start()
        else:
            self._x = float(self._target_x())
        self.update()

    def _get_x(self):
        return self._x

    def _set_x(self, v):
        self._x = v
        self.update()

    thumb = Property(float, _get_x, _set_x)

    def _at(self, x):
        i = int((x - self.PAD) // self._seg_w)
        return i if 0 <= i < len(self._opts) else -1

    def mouseMoveEvent(self, e):
        i = self._at(e.position().x())
        if i != self._hover:
            self._hover = i
            self.update()

    def leaveEvent(self, e):
        self._hover = -1
        self.update()

    def event(self, e):
        if e.type() == QEvent.ToolTip:
            i = self._at(e.position().x() if hasattr(e, "position") else e.pos().x())
            tip = self._tips.get(self._opts[i][0]) if i >= 0 else None
            if tip:
                QToolTip.showText(e.globalPos(), tip, self)
                return True
            QToolTip.hideText()
            e.ignore()
            return False                   # pas d'explication propre : celle de la ligne s'affiche
        return super().event(e)

    def mousePressEvent(self, e):
        i = self._at(e.position().x())
        if e.button() == Qt.LeftButton and i >= 0:
            self._choose(i)

    def keyPressEvent(self, e):
        step = {Qt.Key_Left: -1, Qt.Key_Right: 1}.get(e.key())
        if step:
            self._choose(max(0, min(len(self._opts) - 1, self._index() + step)))
        else:
            super().keyPressEvent(e)

    def _choose(self, i):
        key = self._opts[i][0]
        if key != self._value:
            self.set_value(key)
            self.changed.emit(key)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(C.t1) if self.hasFocus() else QColor(C.line), 1))
        p.setBrush(QColor(C.bg))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 5, 5)
        h = self.height() - 2 * self.PAD
        p.setPen(QPen(QColor(C.line2), 1))
        p.setBrush(QColor(C.raised))
        p.drawRoundedRect(QRectF(self._x + 0.5, self.PAD + 0.5, self._seg_w - 1, h - 1), 3, 3)
        fm = QFontMetrics(self.font())
        p.setFont(self.font())
        for i, (key, text, icon) in enumerate(self._opts):
            color = C.t1 if key == self._value or i == self._hover else C.t2
            left = self.PAD + i * self._seg_w
            content = fm.horizontalAdvance(text) + (26 if icon else 0)
            x = left + (self._seg_w - content) / 2
            if icon:
                p.drawPixmap(int(x), (self.height() - 16) // 2, icons.pixmap(icon, color, 16))
                x += 26
            p.setPen(QColor(color))
            p.drawText(QRectF(x, 0, fm.horizontalAdvance(text) + 2, self.height()), Qt.AlignVCenter | Qt.AlignLeft, text)


class Select(QComboBox):
    def __init__(self, items, value=None, width=200):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedWidth(width)
        for text, data in items:
            self.addItem(text, data)
        if value is not None:
            self.set_data(value)
        self._chev = icons.pixmap("chevron", C.t2, 16)

    def set_data(self, data):
        i = self.findData(data)
        self.setCurrentIndex(i if i >= 0 else 0)

    def paintEvent(self, e):
        super().paintEvent(e)
        QPainter(self).drawPixmap(self.width() - 28, (self.height() - 16) // 2, self._chev)

    def wheelEvent(self, e):
        e.ignore()


class _StickyMenu(QMenu):
    """Menu qui reste ouvert quand on coche une case : on peut en choisir plusieurs d'affilée."""

    def mouseReleaseEvent(self, e):
        act = self.activeAction()
        if act is not None and act.isCheckable():
            act.trigger()
            return
        super().mouseReleaseEvent(e)


class MultiSelect(Select):
    """Liste où l'on coche une ou plusieurs entrées. Rien de coché = `empty` (ex. « Sortie par défaut »).
    load() fournit la liste au moment d'ouvrir (elle peut changer : appareil branché, Sonar lancé…)."""
    changed = Signal(list)

    def __init__(self, load, value, empty, width=330):
        super().__init__([], None, width)
        self.load, self.value, self.empty = load, list(value), empty
        self._refresh()

    def _refresh(self):
        self.clear()
        short = [re.sub(r"\s*\(.*\)$", "", v) for v in self.value]      # « … (SteelSeries Sonar Virtual Audio Device) » en moins
        self.addItem(" + ".join(short) if short else self.empty)

    def showPopup(self):
        names = self.load()
        menu = _StickyMenu(self)
        menu.setMinimumWidth(self.width())
        for n in list(dict.fromkeys(names + self.value)):
            act = menu.addAction(n if n in names else f"{n} (absent)")
            act.setCheckable(True)
            act.setChecked(n in self.value)
            act.toggled.connect(lambda on, v=n: self._toggle(v, on))
        if not names:
            menu.addAction("Aucune sortie trouvée").setEnabled(False)
        menu.exec(self.mapToGlobal(self.rect().bottomLeft()))

    def _toggle(self, name, on):
        self.value = [v for v in self.value if v != name] + ([name] if on else [])
        self._refresh()
        self.changed.emit(list(self.value))


class Progress(QWidget):
    """Barre fine ; segment qui défile quand la valeur est inconnue."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(4)
        self.value = None   # None = indéterminé
        self.setAccessibleName("Avancement")
        self._t = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._tick)

    def set_value(self, v, indeterminate=False):
        self.value = None if indeterminate or v is None else max(0.0, min(100.0, v))
        self._sync()
        self.update()

    def _sync(self):
        run = self.value is None and self.isVisible()
        if run and not self._timer.isActive():
            self._timer.start()
        elif not run and self._timer.isActive():
            self._timer.stop()

    def showEvent(self, e):
        super().showEvent(e)
        self._sync()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._sync()

    def _tick(self):
        self._t = (self._t + 0.025) % 1.0
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        w, h = self.width(), self.height()
        p.setBrush(QColor(C.line2))
        p.drawRoundedRect(QRectF(0, 0, w, h), 2, 2)
        p.setBrush(QColor(C.accent))
        if self.value is not None:
            p.drawRoundedRect(QRectF(0, 0, w * self.value / 100, h), 2, 2)
        else:
            seg = w * 0.3
            x = -seg + (w + seg) * self._t
            p.setClipRect(QRectF(0, 0, w, h))
            p.drawRoundedRect(QRectF(x, 0, seg, h), 2, 2)


def make_folds(lay, cfg, keep_open=()):
    """Sections repliables : chaque titre (QLabel « h2 ») devient un bouton (chevron) qui cache ou montre ce qui le suit,
    jusqu'au titre suivant. L'état est gardé dans les réglages (clé folds). keep_open : titres ouverts par défaut."""
    from PySide6.QtWidgets import QLabel, QVBoxLayout as _V
    items, i = [], 0
    while i < lay.count():
        items.append(lay.itemAt(i))
        i += 1
    groups, cur = [], None
    for it in items:
        w = it.widget()
        if isinstance(w, QLabel) and w.objectName() == "h2":
            cur = [w, []]
            groups.append(cur)
        elif cur is not None and w is not None:
            cur[1].append(w)
        elif w is None:
            cur = None                                  # espace ou ressort : fin de la section
    state = dict(cfg["folds"] or {})
    for title, ws in groups:
        if not ws:
            continue
        name = title.text()
        box = QWidget()
        bl = _V(box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(lay.spacing() if lay.spacing() >= 0 else 8)
        pos = lay.indexOf(ws[0])
        for w in ws:
            lay.removeWidget(w)
            bl.addWidget(w)
        lay.insertWidget(pos, box)
        head = QPushButton()
        head.setObjectName("fold")
        head.setCursor(Qt.PointingHandCursor)
        head.setStyleSheet("QPushButton#fold { background: transparent; border: none; text-align: left; padding: 2px 0;"
                           " min-height: 26px; font-size: 14px; font-weight: 500; }"
                           "QPushButton#fold:hover { color: white; }")
        lay.replaceWidget(title, head)
        title.hide()

        def apply(open_, head=head, box=box, name=name):
            head.setText(name)
            head.setIcon(icons.icon("chevron" if open_ else "chevron-right", C.t2))
            head.setAccessibleDescription("ouvert" if open_ else "fermé")
            box.setVisible(open_)

        def flip(_=False, name=name, apply=apply):
            st = dict(cfg["folds"] or {})
            st[name] = not st.get(name, name in keep_open)
            cfg.set("folds", st)
            apply(st[name])

        head.clicked.connect(flip)
        box.reveal_tab = lambda box=box, flip=flip: None if box.isVisible() else flip()     # Ctrl + K ouvre la section
        apply(state.get(name, name in keep_open))


def make_tabs(lay, cfg, page_key, side=False):
    """Onglets en haut de la page : chaque titre (QLabel « h2 ») devient un onglet, une seule partie visible à la
    fois (comme les réglages d'OBS ou de Discord). Le dernier onglet ouvert est gardé (clé tabs)."""
    from PySide6.QtWidgets import QVBoxLayout as _V
    groups, cur = [], None
    for i in range(lay.count()):
        w = lay.itemAt(i).widget()
        if isinstance(w, QLabel) and w.objectName() == "h2":
            cur = [w, []]
            groups.append(cur)
        elif cur is not None and w is not None:
            cur[1].append(w)
        elif w is None:
            cur = None
    groups = [g for g in groups if g[1]]
    if not groups:
        return
    first = lay.indexOf(groups[0][0])
    boxes = {}
    for title, ws in groups:
        box = QWidget()
        bl = _V(box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(lay.spacing() if lay.spacing() >= 0 else 8)
        pos = lay.indexOf(ws[0])
        for w in ws:
            lay.removeWidget(w)
            bl.addWidget(w)
        lay.insertWidget(pos, box)
        lay.removeWidget(title)
        title.hide()
        boxes[title.text()] = box
    names = list(boxes)
    state = dict(cfg["tabs"] or {})
    current = state.get(page_key) if state.get(page_key) in boxes else names[0]
    if side and _side_menu(lay, cfg, page_key, boxes, current):
        return
    tabs = Segmented([(n, n) for n in names], current)

    def show(name):
        for n, b in boxes.items():
            b.setVisible(n == name)
        st = dict(cfg["tabs"] or {})
        st[page_key] = name
        cfg.set("tabs", st)

    tabs.changed.connect(show)
    for n, b in boxes.items():          # Ctrl + K : ouvrir l'onglet qui contient le réglage cherché
        b.tab_name = n
        b.reveal_tab = lambda n=n: (tabs.set_value(n), show(n))
    holder = QWidget()
    hl = QHBoxLayout(holder)
    hl.setContentsMargins(0, 0, 0, 4)
    hl.addWidget(tabs)
    hl.addStretch()
    lay.insertWidget(first, holder)
    for n, b in boxes.items():
        b.setVisible(n == current)


def _side_menu(lay, cfg, page_key, boxes, current):
    """Variante des onglets pour les Réglages : menu des parties à gauche (fixe), la partie choisie à droite, lignes
    sans carte autour, séparées par des filets."""
    from PySide6.QtWidgets import QButtonGroup, QScrollArea, QVBoxLayout as _V
    scroll = lay.parentWidget()
    while scroll is not None and not isinstance(scroll, QScrollArea):
        scroll = scroll.parentWidget()
    outer = scroll.parentWidget().layout() if scroll is not None and scroll.parentWidget() else None
    if outer is None or outer.indexOf(scroll) < 0:
        return False
    idx = outer.indexOf(scroll)
    outer.removeWidget(scroll)
    holder = QWidget()
    hl = QHBoxLayout(holder)
    hl.setContentsMargins(0, 0, 0, 0)
    hl.setSpacing(0)
    menu = QWidget()
    menu.setObjectName("submenu")
    menu.setFixedWidth(150)
    menu.setStyleSheet(
        f"QPushButton {{ background: transparent; color: {C.t2}; border: none; border-radius: 5px; text-align: left;"
        f" padding: 0 10px; min-height: 32px; max-height: 32px; font-size: 14px; }}"
        f"QPushButton:hover {{ color: {C.t1}; }}"
        f"QPushButton:checked {{ background: {C.raised}; color: {C.t1}; }}")
    ml = _V(menu)
    om = outer.contentsMargins()                     # aligné sur le contenu, que la page ait ses marges dehors ou dedans
    ml.setContentsMargins(max(0, 16 - om.left()), lay.contentsMargins().top(), 16, 0)
    ml.setSpacing(2)
    group = QButtonGroup(menu)
    group.setExclusive(True)
    buttons = {}

    def show(name):
        for n, b in boxes.items():
            b.setVisible(n == name)
        buttons[name].setChecked(True)
        scroll.verticalScrollBar().setValue(0)
        st = dict(cfg["tabs"] or {})
        st[page_key] = name
        cfg.set("tabs", st)

    for n in boxes:
        b = QPushButton(n)
        b.setCheckable(True)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(lambda _=False, n=n: show(n))
        group.addButton(b)
        ml.addWidget(b)
        buttons[n] = b
    ml.addStretch()
    line = QFrame()
    line.setFixedWidth(1)
    line.setStyleSheet(f"background: {C.line};")
    hl.addWidget(menu)
    hl.addWidget(line)
    hl.addSpacing(24)
    hl.addWidget(scroll, 1)
    outer.insertWidget(idx, holder, 1)
    for n, box in boxes.items():
        box.tab_name = n
        box.reveal_tab = lambda n=n: show(n)
        for card in box.findChildren(QFrame, "card"):
            card.setStyleSheet("QFrame#card { background: transparent; border: none; }")
        box.setVisible(n == current)
    buttons[current].setChecked(True)
    return True
