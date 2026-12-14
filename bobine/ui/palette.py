"""Ctrl + K : une barre de recherche pour aller directement à n'importe quel réglage (page, onglet, ligne)."""
import unicodedata

from PySide6.QtCore import QEvent, QPropertyAnimation, QTimer, Qt
from PySide6.QtGui import QColor, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (QFrame, QGraphicsOpacityEffect, QLineEdit, QListWidget, QListWidgetItem, QScrollArea,
                               QVBoxLayout, QWidget)

from .theme import C
from .widgets import Row


def _norm(t):
    t = unicodedata.normalize("NFD", t or "").casefold()
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def _entries(stack, group):
    """(texte affiché, page, ligne ou None) pour chaque page et chaque ligne de réglage."""
    out = []
    buttons = group.buttons()
    for i in range(stack.count()):
        page = stack.widget(i)
        pname = buttons[i].text() if i < len(buttons) else ""
        out.append((pname, "", i, None))
        for row in page.findChildren(Row):
            title = getattr(row, "title", "")
            if not title:
                continue
            tab, w = "", row.parentWidget()
            while w is not None and w is not page:
                if hasattr(w, "tab_name"):
                    tab = w.tab_name
                    break
                w = w.parentWidget()
            where = f"{pname} · {tab}" if tab else pname
            out.append((title, where, i, row))
    return out


class _Flash(QFrame):
    """Liseré vermillon qui entoure un instant la ligne trouvée."""

    def __init__(self, row):
        super().__init__(row)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setStyleSheet(f"border: 1px solid {C.accent}; border-radius: 5px; background: transparent;")
        self.setGeometry(row.rect().adjusted(2, 1, -2, -1))
        eff = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(eff)
        self.show()
        self.raise_()
        self._a = QPropertyAnimation(eff, b"opacity", self)
        self._a.setDuration(1400)
        self._a.setKeyValueAt(0, 1.0)
        self._a.setKeyValueAt(0.6, 1.0)
        self._a.setKeyValueAt(1, 0.0)
        self._a.finished.connect(self.deleteLater)
        self._a.start()


class Palette(QWidget):
    def __init__(self, window, stack, group):
        super().__init__(window)
        self.win, self.stack, self.group = window, stack, group
        self.hide()
        self.panel = QFrame(self)
        self.panel.setObjectName("palette")
        self.panel.setStyleSheet(
            f"QFrame#palette {{ background: #0a0a0a; border: 1px solid {C.line2}; border-radius: 6px; }}"
            f"QLineEdit {{ background: transparent; border: none; border-bottom: 1px solid {C.line}; border-radius: 0;"
            f" padding: 12px 14px; font-size: 14px; color: {C.t1}; }}"
            f"QListWidget {{ background: transparent; border: none; outline: none; padding: 4px; }}"
            f"QListWidget::item {{ color: {C.t1}; padding: 8px 10px; border-radius: 4px; }}"
            f"QListWidget::item:selected {{ background: {C.raised}; }}")
        pl = QVBoxLayout(self.panel)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(0)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Chercher un réglage…")
        self.edit.textChanged.connect(self._fill)
        self.edit.installEventFilter(self)
        pl.addWidget(self.edit)
        self.list = QListWidget()
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.itemActivated.connect(self._go)
        self.list.itemClicked.connect(self._go)
        pl.addWidget(self.list)
        self._all = []
        sc = QShortcut(QKeySequence("Ctrl+K"), window)
        sc.setContext(Qt.WindowShortcut)
        sc.activated.connect(self.open)
        window.installEventFilter(self)

    def open(self):
        self._all = _entries(self.stack, self.group)
        self.setGeometry(self.win.rect())
        w = min(520, self.width() - 80)
        self.panel.setGeometry((self.width() - w) // 2, 70, w, 400)
        self.edit.clear()
        self._fill("")
        self.show()
        self.raise_()
        self.edit.setFocus()

    def _fill(self, text):
        q = _norm(text).split()
        self.list.clear()
        for title, where, page, row in self._all:
            hay = _norm(f"{title} {where} {row.toolTip() if row else ''}")
            if all(word in hay for word in q):
                it = QListWidgetItem(f"{title}    ·  {where}" if where else title)
                it.setData(Qt.UserRole, (page, row))
                if row is None:
                    it.setForeground(QColor(C.t2))
                self.list.addItem(it)
        if self.list.count():
            self.list.setCurrentRow(0)
        else:
            it = QListWidgetItem("Aucun réglage trouvé")
            it.setFlags(Qt.NoItemFlags)
            it.setForeground(QColor(C.t2))
            self.list.addItem(it)
        g = self.panel.geometry()
        rows = min(self.list.count(), 9)
        self.panel.setGeometry(g.x(), g.y(), g.width(), min(self.edit.sizeHint().height() + 14 + rows * 35,
                                                             self.height() - 120))

    def _go(self, item):
        if item.data(Qt.UserRole) is None:
            return
        page, row = item.data(Qt.UserRole)
        self.hide()
        buttons = self.group.buttons()
        if page < len(buttons):
            buttons[page].setChecked(True)
        self.stack.setCurrentIndex(page)
        if row is None:
            return
        w = row.parentWidget()
        while w is not None:
            if hasattr(w, "reveal_tab"):
                w.reveal_tab()
                break
            w = w.parentWidget()

        def reach():
            a = row.parentWidget()
            while a is not None and not isinstance(a, QScrollArea):
                a = a.parentWidget()
            if a is not None:
                a.ensureWidgetVisible(row, 0, 80)
            _Flash(row)
        QTimer.singleShot(30, reach)

    def eventFilter(self, obj, e):
        if obj is self.win and e.type() == QEvent.Resize and self.isVisible():
            self.open()
        if obj is self.edit and e.type() == QEvent.KeyPress:
            k = e.key()
            if k == Qt.Key_Escape:
                self.hide()
                return True
            if k in (Qt.Key_Down, Qt.Key_Up):
                n = self.list.count()
                if n:
                    self.list.setCurrentRow((self.list.currentRow() + (1 if k == Qt.Key_Down else -1)) % n)
                return True
            if k in (Qt.Key_Return, Qt.Key_Enter):
                if self.list.currentItem():
                    self._go(self.list.currentItem())
                return True
        return False

    def mousePressEvent(self, e):
        if not self.panel.geometry().contains(e.position().toPoint()):
            self.hide()

    def paintEvent(self, e):
        QPainter(self).fillRect(self.rect(), QColor(0, 0, 0, 120))


def install(window):
    """À appeler à la fin de MainWindow.__init__ (fenêtre avec self.stack et self.group)."""
    window.palette = Palette(window, window.stack, window.group)
