"""Fenêtre d'export : ce qu'on veut (nom, dossier, qualité), puis l'avancement, puis la vidéo prête."""
import os
import re
import time
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QDialog, QFileDialog, QGridLayout, QHBoxLayout, QLineEdit, QSizePolicy,
                               QStackedWidget, QVBoxLayout, QWidget)

from .. import system
from ..montage import free_path
from . import motion
from .theme import C
from .timeline import fmt_time
from .widgets import Elided, Progress, Segmented, Toggle, button, label, name_controls

QUALITIES = [("light", "Légère"), ("normal", "Normale"), ("high", "Haute"), ("max", "Maximale")]
QUALITY_TIPS = {"light": "Petit fichier, facile à envoyer", "normal": "Bon compromis",
                "high": "Conseillée pour TikTok et YouTube", "max": "Très gros fichier, presque sans perte"}


def clean_name(name):
    """Nom de fichier accepté par Windows."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name).strip(" .")
    return re.sub(r"\s+", " ", name)[:150]


def remaining(seconds):
    if seconds < 5:
        return "Presque fini"
    if seconds < 60:
        return f"Encore {int(seconds // 5 * 5 + 5)} s environ"
    m = round(seconds / 60)
    return f"Encore {m} min environ"


def ask(parent, title, text, stay, leave):
    """Question à deux boutons. Vrai si on choisit leave ; Échap et la croix = stay."""
    d = QDialog(parent)
    d.setWindowTitle(title)
    d.setObjectName("root")
    d.setStyleSheet(f"QDialog#root {{ background: {C.bg}; }}")
    v = QVBoxLayout(d)
    v.setContentsMargins(24, 20, 24, 20)
    v.setSpacing(18)
    v.addWidget(label(text, wrap=True))
    h = QHBoxLayout()
    h.setSpacing(8)
    h.addStretch()
    no = button(leave, "secondary")
    no.clicked.connect(d.accept)
    h.addWidget(no)
    yes = button(stay, "primary")
    yes.clicked.connect(d.reject)
    yes.setDefault(True)
    h.addWidget(yes)
    v.addLayout(h)
    d.setMinimumWidth(400)
    system.style_titlebar(int(d.winId()))
    return d.exec() == QDialog.Accepted


class ExportDialog(QDialog):
    start = Signal(dict)            # {"dst", "quality", "fps", "srt"}
    cancel = Signal()

    def __init__(self, parent, cfg=None):
        super().__init__(parent)
        self.cfg = cfg
        self.path = None
        self._t0 = 0.0
        self.setWindowTitle("Exporter")
        self.setObjectName("root")
        self.setStyleSheet(f"QDialog#root {{ background: {C.bg}; }}")
        self.setFixedWidth(660)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack)
        for page in (self._form(), self._running(), self._ready()):
            self.stack.addWidget(page)

    def _get(self, key, default):
        return self.cfg[key] if self.cfg is not None else default

    # ---------- 1. choix
    def _form(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(18)
        self.about = label("", "muted")
        v.addWidget(self.about)
        g = QGridLayout()
        g.setHorizontalSpacing(16)
        g.setVerticalSpacing(12)
        g.setColumnStretch(1, 1)
        self.name = QLineEdit()
        self.name.textChanged.connect(self._check)
        folder = QWidget()
        h = QHBoxLayout(folder)
        h.setContentsMargins(0, 0, 0, 0)
        self.folder_lbl = Elided("")
        h.addWidget(self.folder_lbl, 1)
        change = button("Changer", "secondary", compact=True)
        change.setAutoDefault(False)
        change.clicked.connect(self._choose_folder)
        h.addWidget(change)
        self.quality = Segmented(QUALITIES, self._get("exp_quality", "high"), QUALITY_TIPS, pad=24)
        self.fps = Segmented([("0", "Comme la vidéo"), ("30", "30"), ("60", "60")], str(self._get("exp_fps", 0)), pad=24)
        self.srt = Toggle(bool(self._get("exp_srt", False)))
        self.srt.setToolTip("Pour YouTube : les sous-titres dans un fichier à part, à côté de la vidéo")
        self.srt_row = label("Fichier de sous-titres (.srt)", "muted")
        for n, (text, ctl) in enumerate((("Nom", self.name), ("Dossier", folder), ("Qualité", self.quality),
                                         ("Images par seconde", self.fps), (self.srt_row, self.srt))):
            g.addWidget(label(text, "muted") if isinstance(text, str) else text, n, 0)
            g.addWidget(ctl, n, 1, Qt.AlignLeft if ctl not in (self.name, folder) else Qt.Alignment())
            name_controls(ctl, text if isinstance(text, str) else text.text())
        v.addLayout(g)
        self.warn = label("", "err")
        v.addWidget(self.warn)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch()
        no = button("Annuler", "secondary")
        no.setAutoDefault(False)
        no.clicked.connect(self.close)
        row.addWidget(no)
        self.go = button("Exporter", "primary", icon="download")
        self.go.setDefault(True)
        self.go.clicked.connect(self._start)
        row.addWidget(self.go)
        v.addLayout(row)
        return w

    def prepare(self, name, folder, about, has_subs):
        """Affiche les choix. folder : dossier de la vidéo, pris si aucun autre n'a été choisi avant."""
        saved = self._get("exp_folder", "")
        self.folder = saved if saved and os.path.isdir(saved) else folder
        self.folder_lbl.setText(self.folder)
        self.about.setText(about)
        self.srt_row.setVisible(has_subs)
        self.srt.setVisible(has_subs)
        self.name.setText(clean_name(name))
        self.warn.setText("")
        self._check()
        self._page(0)
        self.name.setFocus()
        self.name.selectAll()

    def _choose_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Dossier de la vidéo exportée", self.folder)
        if d:
            self.folder = os.path.normpath(d)
            self.folder_lbl.setText(self.folder)
            self._check()

    def _check(self):
        """Dit avant de lancer sous quel nom la vidéo sera enregistrée si celui-ci est déjà pris."""
        name = clean_name(self.name.text())
        self.go.setEnabled(bool(name))
        want = Path(getattr(self, "folder", "")) / f"{name}.mp4"
        real = free_path(want) if name else ""
        self.warn.setText(f"Ce nom existe déjà : la vidéo s'appellera « {Path(real).stem} »."
                          if name and Path(real) != want else "" if name else "Donne un nom à la vidéo.")

    def _start(self):
        name = clean_name(self.name.text())
        if not name:
            return
        opts = {"dst": str(Path(self.folder) / f"{name}.mp4"), "quality": self.quality.value(),
                "fps": int(self.fps.value()) or None, "srt": self.srt.isVisibleTo(self) and self.srt.isChecked()}
        if self.cfg is not None:
            self.cfg.set("exp_folder", self.folder)
            self.cfg.set("exp_quality", opts["quality"])
            self.cfg.set("exp_fps", opts["fps"] or 0)
            if self.srt.isVisibleTo(self):
                self.cfg.set("exp_srt", opts["srt"])
        self.running(name)
        self.start.emit(opts)

    # ---------- 2. en cours
    def _running(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)
        self.run_name = Elided("", "h2")
        v.addWidget(self.run_name)
        h = QHBoxLayout()
        self.pct = label("0 %", "h1")
        h.addWidget(self.pct)
        h.addStretch()
        self.left = label("", "muted")
        h.addWidget(self.left)
        v.addLayout(h)
        self.bar = Progress()
        v.addWidget(self.bar)
        v.addSpacing(16)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(label("Tu peux continuer ton montage.", "faint"))
        row.addStretch()
        stop = button("Arrêter l'export", "secondary")
        stop.setAutoDefault(False)
        stop.clicked.connect(self.cancel.emit)
        row.addWidget(stop)
        hide = button("Masquer", "primary")
        hide.clicked.connect(self.close)
        row.addWidget(hide)
        v.addLayout(row)
        return w

    def running(self, name):
        self._t0 = time.monotonic()
        self.run_name.setText(name)
        self.pct.setText("0 %")
        self.left.setText("Préparation…")
        self.bar.set_value(0)
        self._page(1)

    def progress(self, v):
        v = max(0.0, min(1.0, v))
        self.bar.set_value(v * 100)
        self.pct.setText(f"{int(v * 100)} %")
        spent = time.monotonic() - self._t0
        if v > 0.03 and spent > 1.5:                    # trop tôt, l'estimation serait fausse
            self.left.setText(remaining(spent / v * (1 - v)))

    # ---------- 3. fini
    def _ready(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)
        self.end_title = label("", "h1")
        v.addWidget(self.end_title)
        self.end_text = label("", "muted", wrap=True)
        v.addWidget(self.end_text)
        v.addSpacing(16)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch()
        self.folder_btn = button("Ouvrir le dossier", "secondary", icon="folder")
        self.folder_btn.clicked.connect(lambda: system.reveal(self.path))
        row.addWidget(self.folder_btn)
        self.see_btn = button("Voir la vidéo", "primary", icon="play")
        self.see_btn.clicked.connect(lambda: system.open_path(self.path))
        row.addWidget(self.see_btn)
        self.again_btn = button("Fermer", "secondary")
        self.again_btn.clicked.connect(self.close)
        row.addWidget(self.again_btn)
        v.addLayout(row)
        return w

    def finished_ok(self, path, seconds, note=""):
        self.path = path
        try:
            size = f"{os.path.getsize(path) / 1e6:.1f} Mo".replace(".", ",")
        except OSError:
            size = ""
        self.end_title.setText("Ta vidéo est prête")
        self.end_text.setText("\n".join(x for x in (Path(path).name, " · ".join(
            y for y in (fmt_time(seconds, True), size) if y), note) if x))
        self._end(True)

    def failed(self, message):
        self.end_title.setText("L'export a échoué")
        self.end_text.setText(message)
        self._end(False)

    def _end(self, ok):
        self.see_btn.setVisible(ok)
        self.folder_btn.setVisible(ok)
        self._page(2)

    def _page(self, n):
        changed = self.stack.currentIndex() != n
        self.stack.setCurrentIndex(n)
        for i in range(self.stack.count()):             # la fenêtre prend la hauteur de la page affichée
            pol = QSizePolicy.Preferred if i == n else QSizePolicy.Ignored
            self.stack.widget(i).setSizePolicy(pol, pol)
        self.adjustSize()
        if changed:
            motion.fade_in(self.stack.currentWidget())

    def showEvent(self, e):
        super().showEvent(e)
        system.style_titlebar(int(self.winId()))
