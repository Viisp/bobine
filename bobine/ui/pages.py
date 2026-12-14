"""Pages : Historique (galerie des captures) et Réglages."""
import os
import time

from PySide6.QtCore import QFile, QMimeData, QThreadPool, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from .. import shortcuts, system
from ..history import ThumbJob, is_video, list_entries, new_signals
from . import icons
from .glass import GlassButton
from .theme import C
from .widgets import Card, Elided, MultiSelect, Row, Segmented, Select, Toggle, button, label, make_folds, make_tabs
from ..version import VERSION

CARD_W, THUMB_W, THUMB_H, GAP = 232, 208, 128, 14
PAGE = 48          # captures construites par paquet


def fmt_size(n):
    return f"{n / 1e6:.1f} Mo".replace(".", ",") if n >= 1e6 else f"{max(1, round(n / 1e3))} Ko"


def day_label(ts):
    day = time.strftime("%Y-%m-%d", time.localtime(ts))
    if day == time.strftime("%Y-%m-%d"):
        return "Aujourd'hui"
    if day == time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400)):
        return "Hier"
    return time.strftime("%d/%m/%Y", time.localtime(ts))


def page(title, desc, action=None):
    w = QWidget()
    outer = QVBoxLayout(w)
    outer.setContentsMargins(40, 36, 40, 0)
    outer.setSpacing(4)
    head = QHBoxLayout()                    # titre et bouton d'action centrés sur la même ligne
    head.addWidget(label(title, "h1"), 1, Qt.AlignVCenter)
    if action is not None:
        head.addWidget(action, 0, Qt.AlignVCenter)
    outer.addLayout(head)
    outer.addWidget(label(desc, "muted", wrap=True))
    outer.addSpacing(20)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    inner = QWidget()
    lay = QVBoxLayout(inner)
    lay.setContentsMargins(0, 0, 20, 32)
    lay.setSpacing(12)
    scroll.setWidget(inner)
    head.setContentsMargins(0, 0, 20, 0)
    # cartes et bouton d'action finissent au même bord, que la barre de défilement soit là ou non
    bar = scroll.verticalScrollBar()
    bar.rangeChanged.connect(lambda _lo, hi: lay.setContentsMargins(0, 0, 10 if hi > 0 else 20, 32))
    outer.addWidget(scroll, 1)
    return w, lay, scroll


class ThumbLabel(QLabel):
    double_clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setFixedSize(THUMB_W, THUMB_H)
        self.setAlignment(Qt.AlignCenter)
        self.setObjectName("thumb")
        self.setCursor(Qt.PointingHandCursor)

    def mouseDoubleClickEvent(self, e):
        self.double_clicked.emit()


class Shot(QFrame):
    """Une capture de l'historique : miniature et actions."""

    def __init__(self, entry, on_delete, on_montage=None):
        super().__init__()
        self.entry = entry
        self.setObjectName("card")
        self.setFixedWidth(CARD_W)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 10)
        lay.setSpacing(8)
        self.thumb = ThumbLabel()
        if is_video(entry.path) and on_montage:      # Bobine : un double-clic ouvre le montage
            self.thumb.double_clicked.connect(lambda: on_montage(entry.path))
            self.thumb.setToolTip("Double-clic : monter cette vidéo")
        else:
            self.thumb.double_clicked.connect(lambda: system.open_path(entry.path))
            self.thumb.setToolTip("Double-clic : ouvrir")
        lay.addWidget(self.thumb)
        when = time.strftime("%H:%M:%S", time.localtime(entry.mtime))
        lay.addWidget(Elided(f"{when}  ·  {fmt_size(entry.size)}", "faint"))
        row = QHBoxLayout()
        row.setSpacing(4)
        if is_video(entry.path) and on_montage:
            cut = button("", "ghost", compact=True, icon="scissors")
            cut.setToolTip("Montage : couper, sous-titres, format TikTok")
            cut.clicked.connect(lambda: on_montage(entry.path))
            row.addWidget(cut)
        for tip, icon, fn in (("Copier le fichier vidéo" if is_video(entry.path) else "Copier l'image", "copy", self._copy),
                              ("Afficher dans le dossier", "folder", lambda: system.reveal(entry.path)),
                              ("Mettre à la corbeille", "trash", lambda: on_delete(entry))):
            b = button("", "ghost", compact=True, icon=icon)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, f=fn: f())
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)

    def _copy(self):
        if is_video(self.entry.path):                  # une vidéo se copie comme un fichier : on la colle dans une conversation, un dossier…
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(self.entry.path)])
            QGuiApplication.clipboard().setMimeData(mime)
            return
        img = QImage(self.entry.path)
        if not img.isNull():
            QGuiApplication.clipboard().setImage(img)

    def set_thumb(self, img):
        pm = QPixmap.fromImage(img)
        pm.setDevicePixelRatio(pm.width() / THUMB_W if pm.width() / THUMB_W > pm.height() / THUMB_H else pm.height() / THUMB_H)
        self.thumb.setPixmap(pm)


VIDEO_FILTER = "Vidéos (*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.wmv *.flv *.ts *.mts)"


def pick_video(parent, folder=""):
    path, _ = QFileDialog.getOpenFileName(parent, "Choisir une vidéo à monter", folder, VIDEO_FILTER)
    return path


VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".wmv", ".flv", ".ts", ".mts"}


class DropZone(QFrame):
    """Grande zone en tête de la page Montage : glisser une vidéo dessus, ou cliquer pour la choisir."""
    picked = Signal(str)
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(250)
        self._hot = False
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)
        lay.setSpacing(8)
        ic = QLabel()
        ic.setPixmap(icons.pixmap("scissors", C.accent, 34, stroke=1.4))
        ic.setAlignment(Qt.AlignCenter)
        lay.addWidget(ic)
        lay.addSpacing(4)
        t = QLabel("Monte ta vidéo")
        t.setStyleSheet("font-size: 28px; font-weight: 600; background: transparent;")
        t.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)
        d = label("Glisse une vidéo ici. Coupes, blancs enlevés, vertical et sous-titres en quelques secondes.", "muted")
        d.setAlignment(Qt.AlignCenter)
        lay.addWidget(d)
        lay.addSpacing(10)
        go = button("Choisir une vidéo", "primary", icon="folder")
        go.clicked.connect(self.clicked.emit)
        lay.addWidget(go, 0, Qt.AlignCenter)
        self._style()

    def _style(self):
        self.setStyleSheet(f"DropZone {{ background: {C.surface if not self._hot else C.raised}; "
                           f"border: 1px dashed {C.accent if self._hot else C.line2}; border-radius: 4px; }}")

    def enterEvent(self, e):
        self._hot = True
        self._style()

    def leaveEvent(self, e):
        self._hot = False
        self._style()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit()

    def _video(self, e):
        for u in e.mimeData().urls():
            if u.isLocalFile() and os.path.splitext(u.toLocalFile())[1].lower() in VIDEO_EXT:
                return u.toLocalFile()
        return None

    def dragEnterEvent(self, e):
        if self._video(e):
            e.acceptProposedAction()
            self._hot = True
            self._style()

    def dragLeaveEvent(self, e):
        self._hot = False
        self._style()

    def dropEvent(self, e):
        path = self._video(e)
        self._hot = False
        self._style()
        if path:
            e.acceptProposedAction()
            self.picked.emit(os.path.normpath(path))


class Tile(QFrame):
    """Raccourci de la page d'accueil : icône, titre, une ligne. Tout le carré est cliquable."""
    clicked = Signal()

    def __init__(self, icon, title, desc):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(92)
        self._hot = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(4)
        ic = QLabel()
        ic.setPixmap(icons.pixmap(icon, C.accent, 18))
        ic.setStyleSheet("background: transparent;")
        lay.addWidget(ic)
        t = label(title, "h2")
        t.setStyleSheet("background: transparent;")
        lay.addWidget(t)
        d = label(desc, "faint", wrap=True)
        d.setStyleSheet("background: transparent;")
        lay.addWidget(d)
        self._style()

    def _style(self):
        self.setStyleSheet(f"Tile {{ background: {C.raised if self._hot else C.surface}; border: 1px solid "
                           f"{C.line2 if self._hot else C.line}; border-radius: 4px; }}")

    def enterEvent(self, e):
        self._hot = True
        self._style()

    def leaveEvent(self, e):
        self._hot = False
        self._style()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit()


class HistoryPage(QWidget):
    """Page d'accueil de Bobine (comme une page de présentation) : monter une vidéo d'abord, puis tes vidéos."""
    record_requested = Signal()
    montage_requested = Signal(str)
    short_requested = Signal(str)       # « Short en 1 clic » sur une vidéo choisie
    last_requested = Signal()

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.shown = PAGE
        self.cards = {}
        self.sections = []
        self.signals = new_signals()
        self.signals.done.connect(self._thumb_ready)
        self.pool = QThreadPool.globalInstance()
        self.cap_btn = button("Enregistrer l'écran", "secondary", icon="record")
        self.cap_btn.clicked.connect(self.record_requested.emit)
        w, self.lay, self.scroll = page("Bobine", "Filme, coupe, sous-titre. Tout reste sur ton PC.")
        QVBoxLayout(self).addWidget(w)
        self.layout().setContentsMargins(0, 0, 0, 0)
        self.drop = DropZone()
        self.drop.clicked.connect(self._open_video)
        self.drop.picked.connect(self.montage_requested.emit)
        self.lay.addWidget(self.drop)
        tiles = QHBoxLayout()
        tiles.setSpacing(12)
        for icon, title, desc, fn in (
                ("phone", "Short en 1 clic", "Choisis une vidéo : blancs enlevés, vertical, sous-titres.", self._short),
                ("retry", "Reprendre", "Rouvre ta dernière vidéo là où tu l'as laissée.", self.last_requested.emit),
                ("record", "Filmer l'écran", "Un écran, une fenêtre ou une zone, avec ta caméra.", self.record_requested.emit)):
            t = Tile(icon, title, desc)
            t.clicked.connect(fn)
            tiles.addWidget(t, 1)
        self.lay.addLayout(tiles)
        self.lay.addSpacing(14)
        self.lay.addWidget(label("Tes vidéos", "h2"))
        self.holder = QVBoxLayout()
        self.holder.setSpacing(10)
        self.lay.addLayout(self.holder)
        self.lay.addStretch()

    def _open_video(self):
        path = pick_video(self, self.cfg["folder"])
        if path:
            self.montage_requested.emit(path)

    def _short(self):
        path = pick_video(self, self.cfg["folder"])
        if path:
            self.short_requested.emit(path)

    def set_hotkey_text(self, text):
        self.hotkey_text = text
        self.cap_btn.setToolTip(f"Raccourci : {text}")         # le bouton reste « Capturer », le raccourci est au survol

    def showEvent(self, e):
        super().showEvent(e)
        self.shown = PAGE
        self.refresh()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._reflow()

    def refresh(self):
        self.setUpdatesEnabled(False)
        while self.holder.count():
            w = self.holder.takeAt(0).widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self.cards, self.sections = {}, []
        entries = [e for e in list_entries(self.cfg["folder"]) if is_video(e.path)]
        if not entries:
            text = getattr(self, "hotkey_text", "")
            hint = f"Appuie sur {text}, où que tu sois, pour filmer l'écran." if text else \
                "Filme ton écran depuis la page Enregistrer."
            self.holder.addWidget(label(f"Aucune vidéo pour l'instant. {hint}", "faint"))
            self.setUpdatesEnabled(True)
            return
        current, grid = None, None
        for entry in entries[: self.shown]:
            day = day_label(entry.mtime)
            if day != current:
                current = day
                self.holder.addWidget(label(day, "muted"))
                box = QWidget()
                grid = QGridLayout(box)
                grid.setContentsMargins(0, 0, 0, 0)
                grid.setSpacing(GAP)
                grid.setAlignment(Qt.AlignLeft | Qt.AlignTop)
                self.holder.addWidget(box)
                self.sections.append((grid, []))
            card = Shot(entry, self._delete, self.montage_requested.emit)
            self.cards[entry.path] = card
            self.sections[-1][1].append(card)
            self.pool.start(ThumbJob(entry, self.signals))
        if len(entries) > self.shown:
            more = button(f"Afficher plus ({len(entries) - self.shown} restantes)", "secondary", compact=True)
            more.clicked.connect(self._more)
            self.holder.addWidget(more, 0, Qt.AlignLeft)
        self._reflow()
        self.setUpdatesEnabled(True)

    def _reflow(self):
        width = max(CARD_W, self.scroll.viewport().width() - 10)
        cols = max(1, (width + GAP) // (CARD_W + GAP))
        for grid, cards in self.sections:
            for c in cards:
                grid.removeWidget(c)
            for i, c in enumerate(cards):
                grid.addWidget(c, i // cols, i % cols)

    def _more(self):
        self.shown += PAGE
        self.refresh()

    def _thumb_ready(self, path, img):
        card = self.cards.get(path)
        if card is not None and not img.isNull():
            card.set_thumb(img)

    def _delete(self, entry):
        QFile.moveToTrash(entry.path)
        self.refresh()


class KeyCap(QWidget):
    """Raccourci affiché touche par touche : « Shift + F12 » donne deux petites touches."""

    def __init__(self, text=""):
        super().__init__()
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(4)
        self.setText(text)

    def setText(self, text):
        while self._lay.count():
            w = self._lay.takeAt(0).widget()
            if w:
                w.deleteLater()
        for k in [k.strip() for k in text.split("+") if k.strip()] or ["—"]:
            lb = QLabel(k)
            lb.setObjectName("key")
            self._lay.addWidget(lb)


class HotkeyButton(GlassButton):
    """Bouton « Modifier » : à l'activation, la prochaine combinaison pressée devient le raccourci."""

    chosen = Signal(int, int)           # touche virtuelle, modificateurs

    MODS_VK = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5}

    def __init__(self):
        super().__init__("Modifier", "secondary")
        self.setObjectName("secondary")
        self.setProperty("compact", True)
        self.setCursor(Qt.PointingHandCursor)
        self.armed = False
        self.clicked.connect(self._arm)

    def _arm(self):
        self.armed = True
        self.setText("Appuie sur la touche…")
        self.setFocus()

    def _disarm(self):
        self.armed = False
        self.setText("Modifier")

    def focusOutEvent(self, e):
        self._disarm()
        super().focusOutEvent(e)

    def keyPressEvent(self, e):
        if not self.armed:
            return super().keyPressEvent(e)
        if e.key() == Qt.Key_Escape:
            return self._disarm()
        vk = e.nativeVirtualKey()
        if vk in self.MODS_VK or not vk:
            return
        m = e.modifiers()
        mods = (0x2 if m & Qt.ControlModifier else 0) | (0x1 if m & Qt.AltModifier else 0) | \
               (0x4 if m & Qt.ShiftModifier else 0) | (0x8 if m & Qt.MetaModifier else 0)
        from PySide6.QtGui import QKeySequence
        self.last_seq = QKeySequence(e.keyCombination()).toString()     # pour les raccourcis de la fenêtre Montage
        self._disarm()
        self.chosen.emit(vk, mods)


class MicMeter(QWidget):
    """Petit niveau du micro à côté de la liste : 6 barres, pour voir tout de suite que le micro marche."""

    BARS = 6

    def __init__(self):
        super().__init__()
        self.setFixedSize(self.BARS * 7, 18)
        self.mic = None
        self.value = 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(80)
        self.timer.timeout.connect(self._tick)

    def open(self, name):
        from .wave import MicLevel
        self.close()
        if name:
            try:
                self.mic = MicLevel(name)
            except Exception:
                self.mic = None
            self.timer.start()

    def close(self):
        self.timer.stop()
        if self.mic:
            self.mic.close()
            self.mic = None
        self.value = 0.0
        self.update()

    def _tick(self):
        self.value = self.mic.read() if self.mic else 0.0
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        lit = round(self.value * self.BARS)
        for i in range(self.BARS):
            p.fillRect(i * 7, 2, 5, self.height() - 4, QColor(C.accent if i < lit else C.line2))


def _pair(*widgets):
    """Plusieurs contrôles côte à côte, à droite d'une ligne."""
    box = QWidget()
    h = QHBoxLayout(box)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(10)
    for w in widgets:
        h.addWidget(w, 0, Qt.AlignVCenter)
    return box


class RecordPage(QWidget):
    """Page « Enregistrer l'écran », comme le mode simple d'OBS : 5 lignes, le reste replié dans « Avancé »."""

    start_requested = Signal()
    refresh_mics = Signal()
    camera_toggled = Signal(bool)
    replay_toggled = Signal(bool)
    studio_requested = Signal()
    TARGETS = [("screen", "Écran"), ("window", "Fenêtre"), ("zone", "Zone")]     # « Tous les écrans » est dans la liste des écrans
    RATIOS = [("free", "Libre"), ("16:9", "16:9"), ("9:16", "9:16"), ("4:3", "4:3"), ("1:1", "1:1")]

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.keycap = KeyCap(shortcuts.label(cfg, "rec"))
        self.keycap.setToolTip("Démarre, puis arrête. Se change dans Réglages")
        self.go = button("Démarrer", "primary", icon="record")
        self.go.clicked.connect(self.start_requested.emit)
        w, self.lay, _ = page("Enregistrer l'écran",
                              "Filme un écran, une fenêtre (un jeu par exemple) ou une zone.", _pair(self.keycap, self.go))
        QVBoxLayout(self).addWidget(w)
        self.layout().setContentsMargins(0, 0, 0, 0)

        main = Card()
        target = "screen" if cfg["rec_target"] == "all" else cfg["rec_target"]
        self.target = Segmented(self.TARGETS, target,
                                {"screen": "Un écran entier, ou tous", "window": "Seulement une fenêtre, même si tu vas sur le bureau",
                                 "zone": "Un rectangle que tu dessines"})
        self.target.changed.connect(self._set_target)
        self.screen_sel = Select([], None, 230)
        self.screen_sel.currentIndexChanged.connect(self._screen_chosen)
        self.window_sel = Select([], None, 230)
        self.window_sel.currentIndexChanged.connect(self._window_chosen)
        main.add_row(Row("Quoi", "Ce qui sera filmé", _pair(self.target, self.screen_sel, self.window_sel), icon="scan"))

        # le micro choisi est affiché tout de suite : la vraie liste arrive quelques secondes plus tard (set_mics)
        self.mic_sel = Select([("Aucun micro", "")] + ([(cfg["rec_mic"], cfg["rec_mic"])] if cfg["rec_mic"] else []), cfg["rec_mic"], 300)
        self.mic_sel.currentIndexChanged.connect(self._mic_chosen)
        self.meter = MicMeter()
        main.add_row(Row("Micro", "Ta voix pendant l'enregistrement", _pair(self.mic_sel, self.meter), icon="audio"))

        self.system_sound = system_sound = Toggle(cfg["rec_system"])
        system_sound.toggled.connect(lambda v: self.cfg.set("rec_system", v))
        main.add_row(Row("Son du PC", "Ce que tu entends sur ton PC (le jeu)", system_sound, icon="audio"))

        self.cam_sel = Select([("Automatique", "")] + ([(cfg["cam_device"], cfg["cam_device"])] if cfg["cam_device"] else []),
                              cfg["cam_device"], 230)
        self.cam_sel.currentIndexChanged.connect(lambda _: self.cfg.set("cam_device", self.cam_sel.currentData() or ""))
        self.cam_toggle = Toggle(False)
        self.cam_toggle.toggled.connect(self.camera_toggled.emit)
        # Le choix de la webcam se fait dans l'aperçu (bouton Sources) : la liste reste en
        # mémoire ici pour garder le réglage à jour, mais n'est plus affichée.
        self.cam_sel.setParent(self)
        self.cam_sel.hide()
        place = button("Ouvrir l'aperçu", "secondary", compact=True)
        place.setToolTip("Choisis ta webcam et glisse-la où tu veux dans la vidéo")
        place.clicked.connect(self.studio_requested.emit)
        main.add_row(Row("Caméra", "Dans la vidéo, pas sur ton écran",
                         _pair(place, self.cam_toggle), icon="video"))

        self.replay_info = QLabel()
        self.replay_info.setObjectName("faint")
        self.replay_keycap = KeyCap(shortcuts.label(cfg, "replay"))
        self.replay_toggle = Toggle(cfg["replay_on"])
        self.replay_toggle.toggled.connect(lambda v: (self.cfg.set("replay_on", v), self.replay_toggled.emit(v)))
        main.add_row(Row("Replay", "Garde les dernières secondes même sans enregistrer",
                         _pair(self.replay_info, self.replay_keycap, self.replay_toggle), icon="record"))
        self.lay.addWidget(main)
        self.lay.addSpacing(4)

        # ---------- Avancé (replié) ----------
        self.lay.addWidget(label("Avancé", "h2"))
        adv = Card()
        fps = Segmented([("30", "30"), ("60", "60"), ("120", "120")], str(cfg["fps"]),
                        {"30": "Pour un écran qui bouge peu", "60": "Fluide, bien pour les jeux", "120": "Très fluide, plus lourd"})
        fps.changed.connect(lambda v: cfg.set("fps", int(v)))
        adv.add_row(Row("Images par seconde", "Plus il y en a, plus c'est fluide", fps))
        size = Segmented([("0", "Écran"), ("1080", "1080p"), ("720", "720p")], str(cfg["rec_height"]),
                         {"0": "La taille de ton écran", "1080": "Plus léger à partager", "720": "Encore plus léger"})
        size.changed.connect(lambda v: cfg.set("rec_height", int(v)))
        adv.add_row(Row("Taille de la vidéo", "Plus petite : fichier plus léger", size))
        quality = Segmented([("light", "Légère"), ("normal", "Normale"), ("high", "Haute"), ("max", "Max")], cfg["rec_quality"],
                            {"light": "Petit fichier, un peu moins net", "normal": "Le bon équilibre",
                             "high": "Plus net, fichier plus gros", "max": "Le plus net, très gros fichier"})
        quality.changed.connect(lambda v: cfg.set("rec_quality", v))
        adv.add_row(Row("Qualité de l'image", "Plus haute : plus net, fichier plus gros", quality))
        vfmt = Segmented([("mp4", "MP4"), ("mkv", "MKV")], cfg["rec_container"],
                         {"mp4": "Se lit partout", "mkv": "Comme OBS : rien n'est perdu si le PC plante"})
        vfmt.changed.connect(lambda v: cfg.set("rec_container", v))
        adv.add_row(Row("Format du fichier", "MP4 se lit partout", vfmt))
        self.ratio = Segmented(self.RATIOS, cfg["rec_ratio"])
        self.ratio.changed.connect(lambda v: self.cfg.set("rec_ratio", v))
        adv.add_row(Row("Forme de la zone", "Pour « Zone » : libre, ou verrouillée", self.ratio))
        from ..recorder import list_outputs
        self.outputs = outputs = MultiSelect(list_outputs, cfg["rec_outputs"], "Sortie par défaut")
        outputs.changed.connect(lambda v: self.cfg.set("rec_outputs", v))
        adv.add_row(Row("Sorties son", "Une ou plusieurs (ex. Sonar Game + Chat + Media)", outputs))
        self.replay_len = Select([("15 s", 15), ("30 s", 30), ("1 min", 60), ("2 min", 120)], cfg["replay_seconds"], 110)
        self.replay_len.currentIndexChanged.connect(self._replay_len)
        adv.add_row(Row("Durée du replay", "Ce que contient la vidéo du replay", self.replay_len))
        steps = [-300, -200, -100, -50, 0, 50, 100, 200, 300]
        delay = Select([(("Aucun" if v == 0 else f"{v:+d} ms".replace("-", "−")), v) for v in steps],
                       cfg["cam_delay"] if cfg["cam_delay"] in steps else 0, 160)
        delay.currentIndexChanged.connect(lambda _: self.cfg.set("cam_delay", delay.currentData()))
        adv.add_row(Row("Décalage caméra", "Si les lèvres bougent avant la voix : plus. Après la voix : moins", delay))
        cursor = Toggle(cfg["cursor"])
        cursor.toggled.connect(lambda v: cfg.set("cursor", v))
        adv.add_row(Row("Montrer le curseur", "La souris apparaît dans la vidéo", cursor))
        preview = Toggle(cfg["rec_preview"])
        preview.toggled.connect(lambda v: cfg.set("rec_preview", v))
        adv.add_row(Row("Ouvrir l'aperçu en enregistrant", "L'image, la caméra et le son, comme OBS. Jamais dans la vidéo",
                        preview))
        montage = Toggle(cfg["rec_open_montage"])
        montage.toggled.connect(lambda v: cfg.set("rec_open_montage", v))
        adv.add_row(Row("Montage après l'enregistrement", "Couper, sous-titres, version TikTok", montage))
        self.lay.addWidget(adv)
        self.lay.addStretch()
        make_folds(self.lay, cfg)
        self._replay_text()
        self._sync()

    def set_hotkey_text(self, text):
        self.keycap.setText(text)

    def set_replay_hotkey_text(self, text):
        self.replay_keycap.setText(text)

    def showEvent(self, e):
        super().showEvent(e)
        self.sync_sources()
        self.reload_screens()
        self.reload_windows()
        self.reload_cameras()
        self.refresh_mics.emit()
        self.meter.open(self.cfg["rec_mic"])

    def hideEvent(self, e):
        self.meter.close()
        super().hideEvent(e)

    def _mic_chosen(self, _):
        self.cfg.set("rec_mic", self.mic_sel.currentData() or "")
        if self.isVisible():
            self.meter.open(self.cfg["rec_mic"])

    def _replay_text(self):
        n = self.cfg["replay_seconds"]
        self.replay_info.setText({60: "La dernière minute", 120: "Les 2 dernières minutes"}.get(n, f"Les {n} dernières secondes"))

    def _replay_len(self, _):
        self.cfg.set("replay_seconds", self.replay_len.currentData())
        self._replay_text()
        if self.cfg["replay_on"]:                      # redémarre avec la nouvelle durée
            self.replay_toggled.emit(False)
            self.replay_toggled.emit(True)

    def sync_sources(self):
        """Sources changées depuis l'aperçu : son du PC, sorties, caméra (le micro est relu par refresh_mics)."""
        self.system_sound.blockSignals(True)
        self.system_sound.setChecked(self.cfg["rec_system"])
        self.system_sound.blockSignals(False)
        self.outputs.value = list(self.cfg["rec_outputs"])
        self.outputs._refresh()
        self.cam_sel.blockSignals(True)
        self.cam_sel.set_data(self.cfg["cam_device"])
        self.cam_sel.blockSignals(False)

    def set_camera_shown(self, on):
        self.cam_toggle.blockSignals(True)
        self.cam_toggle.setChecked(on)
        self.cam_toggle.blockSignals(False)

    def reload_cameras(self):
        from .camera import cameras
        saved = self.cfg["cam_device"]
        names = cameras()
        self.cam_sel.blockSignals(True)
        self.cam_sel.clear()
        self.cam_sel.addItem("Automatique", "")
        for n in names:
            self.cam_sel.addItem(n, n)
        if saved and saved not in names:
            self.cam_sel.addItem(f"{saved} (absente)", saved)
        self.cam_sel.set_data(saved)
        self.cam_sel.blockSignals(False)

    def set_mics(self, names):
        """Liste des micros (lue en arrière-plan) ; le micro choisi reste sélectionnable même s'il est débranché."""
        from ..recorder import find_mic
        saved = self.cfg["rec_mic"]
        found = find_mic(saved, names)
        if found and found != saved:                  # même micro, renommé par Windows : on garde le choix sous son nouveau nom
            self.cfg.set("rec_mic", found)
            saved = found
        self.mic_sel.blockSignals(True)
        self.mic_sel.clear()
        self.mic_sel.addItem("Aucun micro", "")
        for n in names:
            self.mic_sel.addItem(n, n)
        if saved and saved not in names:
            self.mic_sel.addItem(f"{saved} (absent)", saved)
        self.mic_sel.set_data(saved)
        self.mic_sel.blockSignals(False)
        if self.isVisible() and saved and (self.meter.mic is None or found):
            self.meter.open(saved)

    def reload_windows(self):
        from ..screens import app_windows
        try:
            wins = app_windows()
        except Exception:
            wins = []
        exe, title = self.cfg["rec_window_exe"], self.cfg["rec_window_title"]
        self.window_sel.blockSignals(True)
        self.window_sel.clear()
        seen = set()
        for _, t, e in wins:
            key = e or t
            if key in seen:
                continue
            seen.add(key)
            self.window_sel.addItem(f"{t}  ·  {e}" if e else t, (e, t))
        if exe and exe not in seen:
            self.window_sel.addItem(f"{title or exe} (fermée)", (exe, title))
        idx = next((i for i in range(self.window_sel.count()) if (self.window_sel.itemData(i) or ("", ""))[0] == exe), -1)
        if idx >= 0:
            self.window_sel.setCurrentIndex(idx)
        elif self.window_sel.count():
            self.window_sel.setCurrentIndex(0)
            self._window_chosen(0)
        self.window_sel.blockSignals(False)

    def _window_chosen(self, _):
        data = self.window_sel.currentData()
        if data:
            self.cfg.set("rec_window_exe", data[0])
            self.cfg.set("rec_window_title", data[1])

    def reload_screens(self):
        """Les écrans peuvent changer (branchement) : la liste est relue à chaque affichage. Dernier choix : tous les écrans."""
        from ..screens import screen_list
        self.screen_sel.blockSignals(True)
        self.screen_sel.clear()
        screens = screen_list()
        for i, (text, _, _) in enumerate(screens):
            self.screen_sel.addItem(text, i)
        if len(screens) > 1:
            self.screen_sel.addItem("Tous les écrans", "all")
        if self.cfg["rec_target"] == "all" and len(screens) > 1:
            self.screen_sel.setCurrentIndex(self.screen_sel.count() - 1)
        else:
            self.screen_sel.setCurrentIndex(min(self.cfg["rec_screen"], max(0, len(screens) - 1)))
        self.screen_sel.blockSignals(False)

    def _screen_chosen(self, _):
        data = self.screen_sel.currentData()
        if data == "all":
            self.cfg.set("rec_target", "all")
        elif data is not None:
            self.cfg.set("rec_screen", int(data))
            if self.cfg["rec_target"] == "all":
                self.cfg.set("rec_target", "screen")

    def _set_target(self, key):
        if key == "screen" and self.screen_sel.currentData() == "all":
            key = "all"
        self.cfg.set("rec_target", key)
        self._sync()

    def _sync(self):
        self.screen_sel.setVisible(self.cfg["rec_target"] in ("screen", "all"))
        self.window_sel.setVisible(self.cfg["rec_target"] == "window")


class SettingsPage(QWidget):
    key_changed = Signal(str, int, int, str)   # action, touche, modificateurs, texte Qt ; touche 0 = effacer
    autostart_changed = Signal(bool)
    folder_changed = Signal()

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        w, self.lay, _ = page("Réglages", "Tes raccourcis, le dossier des vidéos et Windows.")
        QVBoxLayout(self).addWidget(w)
        self.layout().setContentsMargins(0, 0, 0, 0)

        # Raccourcis : tous libres, comme OBS (rien par défaut, sauf S / Espace / Suppr dans le Montage)

        self.lay.addWidget(label("Raccourcis", "h2"))
        self.key_rows = {}
        for group in shortcuts.GROUPS:
            self.lay.addWidget(label(group if group != "Montage" else "Montage (dans la fenêtre Montage)", "muted"))
            card = Card()
            for key, name, g, _glob in shortcuts.ACTIONS:
                if g != group:
                    continue
                holder = QWidget()
                hl = QHBoxLayout(holder)
                hl.setContentsMargins(0, 0, 0, 0)
                hl.setSpacing(8)
                cap = KeyCap(shortcuts.label(cfg, key))
                btn = HotkeyButton()
                btn.chosen.connect(lambda vk, mods, k=key, b=btn: self.key_changed.emit(k, vk, mods, getattr(b, "last_seq", "")))
                clear = button("", "ghost", compact=True, icon="x")
                clear.setToolTip("Aucun raccourci")
                clear.clicked.connect(lambda _=False, k=key: self.key_changed.emit(k, 0, 0, ""))
                hl.addWidget(cap)
                hl.addWidget(btn)
                hl.addWidget(clear)
                row = Row(name, " ", holder)        # ligne de message (refus) cachée tant qu'il n'y a rien à dire
                row.setToolTip("")
                card.add_row(row)
                self.key_rows[key] = (cap, row)
            self.lay.addWidget(card)
        self.lay.addSpacing(8)

        self.lay.addWidget(label("Fichiers", "h2"))
        card2 = Card()
        btn = button("Changer…", "secondary", compact=True)
        btn.clicked.connect(self._pick)
        open_btn = button("", "ghost", compact=True, icon="folder")
        open_btn.setToolTip("Ouvrir ce dossier")
        open_btn.clicked.connect(self._open)
        box = QWidget()
        bl = QHBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(6)
        bl.addWidget(open_btn)
        bl.addWidget(btn)
        self.dir_row = Row("Dossier des vidéos", cfg["folder"], box, icon="folder")
        self.dir_row.desc.show()                         # le chemin reste visible
        card2.add_row(self.dir_row)
        self.lay.addWidget(card2)
        self.lay.addSpacing(8)

        self.lay.addWidget(label("Windows", "h2"))
        card3 = Card()
        self.boot = Toggle(system.autostart_enabled())
        self.boot.toggled.connect(self.autostart_changed.emit)
        card3.add_row(Row("Lancer avec Windows", "Bobine démarre réduit près de l'horloge", self.boot))
        upd = Toggle(cfg["auto_update"])
        upd.toggled.connect(lambda v: cfg.set("auto_update", v))
        card3.add_row(Row("Mettre à jour automatiquement",
                          f"Activé : s'installe tout seul. Désactivé : Bobine demande d'abord. Version {VERSION}", upd))
        self.lay.addWidget(card3)
        self.lay.addStretch()
        make_tabs(self.lay, cfg, "settings", side=True)

    def set_encoder(self, name):
        """L'encodeur détecté (carte NVIDIA ou processeur) n'est plus affiché : gardé pour le journal et les tests."""
        self.encoder = name

    def key_result(self, action, ok, text):
        """Réponse au choix d'une touche : affichée sur la ligne de l'action (raison du refus en rouge sinon)."""
        cap, row = self.key_rows.get(action, (None, None))
        if cap is None:
            return
        if ok:
            cap.setText(text)
            row.desc.hide()
        else:
            row.desc.setText(f"{text}. Rien n'a changé.")
            row.desc.setStyleSheet(f"color: {C.accent};")
            row.desc.show()

    def _pick(self):
        start = self.cfg["folder"]
        path = QFileDialog.getExistingDirectory(self, "Dossier des vidéos", start if os.path.isdir(start) else "")
        if path:
            path = os.path.normpath(path)
            self.cfg.set("folder", path)
            self.dir_row.desc.setText(path)
            self.folder_changed.emit()

    def _open(self):
        os.makedirs(self.cfg["folder"], exist_ok=True)
        system.open_path(self.cfg["folder"])


_ = (icons, C)  # icônes et thème utilisés via les styles
