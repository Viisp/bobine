"""Fenêtre principale : barre latérale + pages."""
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QHBoxLayout, QLabel, QMainWindow, QPushButton, QStackedWidget,
                               QVBoxLayout, QWidget)

from .. import system
from ..config import ASSETS
from . import icons, motion
from .pages import HistoryPage, RecordPage, SettingsPage
from .palette import install as install_palette
from .theme import C
from .widgets import label


class MainWindow(QMainWindow):
    hidden_to_tray = Signal()

    def __init__(self, cfg):
        super().__init__()
        self.setWindowTitle("Bobine")
        self.setWindowIcon(QIcon(str(ASSETS / "app.ico")))
        self.resize(980, 700)
        self.setMinimumSize(780, 540)
        self.quitting = False

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        side = QWidget()
        side.setObjectName("sidebar")
        side.setFixedWidth(184)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(16, 20, 16, 16)
        sl.setSpacing(2)

        brand = QHBoxLayout()
        brand.setContentsMargins(4, 0, 0, 0)
        brand.setSpacing(10)
        logo = QLabel()
        pm = QPixmap(str(ASSETS / "logo.png")).scaled(56, 56, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        pm.setDevicePixelRatio(2)
        logo.setPixmap(pm)
        logo.setFixedSize(28, 28)
        brand.addWidget(logo)
        name = label("Bobine", "h2")
        name.setStyleSheet("font-size: 15px;")
        brand.addWidget(name)
        brand.addStretch()
        sl.addLayout(brand)
        sl.addSpacing(24)

        self.stack = QStackedWidget()
        self.history = HistoryPage(cfg)
        self.record = RecordPage(cfg)
        self.settings = SettingsPage(cfg)
        pages = [("Montage", "scissors", self.history), ("Enregistrer", "record", self.record), ("Réglages", "sliders", self.settings)]
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        for i, (text, ic, pg) in enumerate(pages):
            b = QPushButton(text)
            b.setObjectName("nav")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setIcon(icons.icon(ic, C.t2, C.t1))
            b.setIconSize(QSize(16, 16))
            b.setChecked(i == 0)
            b.clicked.connect(lambda _=False, idx=i: self._show(idx))
            self.group.addButton(b)
            sl.addWidget(b)
            self.stack.addWidget(pg)
        sl.addStretch()
        self.footer = label("", "faint")
        sl.addWidget(self.footer)

        lay.addWidget(side)
        lay.addWidget(self.stack, 1)
        install_palette(self)

    def _show(self, i):
        if i != self.stack.currentIndex():
            self.stack.setCurrentIndex(i)
            motion.fade_in(self.stack.currentWidget())

    def set_hotkey_text(self, rec_text):
        self.footer.setText(f"Enregistrer : {rec_text}" if rec_text else "")
        self.history.set_hotkey_text(rec_text)
        self.record.set_hotkey_text(rec_text)

    def showEvent(self, e):
        super().showEvent(e)
        system.style_titlebar(int(self.winId()))

    def closeEvent(self, e):
        if self.quitting:
            e.accept()
        else:
            e.ignore()
            self.hide()
            self.hidden_to_tray.emit()
