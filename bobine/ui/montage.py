"""Fenêtre « Montage » (ouverte après chaque film) : aperçu fidèle à l'export, timeline, sous-titres automatiques avec
les styles de Tom, formats TikTok et YouTube, export. La scène est dans stage.py, la timeline dans timeline.py."""
import copy
import json
import math
import threading
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QIcon, QImage, QKeySequence, QShortcut
try:                                                  # lecteur de Qt (image + son) ; sans lui, aperçu image par image via ffmpeg
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
except ImportError:
    QMediaPlayer = None
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLineEdit,
                               QListWidget, QListWidgetItem, QScrollArea, QScrollBar, QSlider, QSpinBox, QStackedWidget,
                               QVBoxLayout, QWidget)

from .. import recents, subs, system
from ..config import ASSETS, log
from ..montage import (WAVE_RATE, Export, find_camera, free_path, group_overlays, music_gain, out_path, video_fps,
                       video_size)
from ..recorder import media_duration, video_frame
from . import motion
from .export_dialog import ExportDialog, ask
from .stage import Preview
from .sub_styles import CONTROLS_QSS, ColorChip, ColorPopup, PhraseDelegate, StyleGrid, stepper, tog
from .theme import C
from .timeline import Timeline, fmt_time
from .widgets import (Bubble, Elided, Progress, Segmented, Select, Toggle, ToolButton, button, label, name_controls)

LOCAL_QSS = f"""
QListWidget {{ background: {C.surface}; border: 1px solid {C.line}; border-radius: 3px; padding: 0; outline: 0; }}
QListWidget QLineEdit {{ background: {C.bg}; border: 1px solid {C.t1}; border-radius: 3px; padding: 0 6px; min-height: 0; }}
QSpinBox {{ background: {C.raised}; border: 1px solid {C.line2}; border-radius: 3px; padding: 3px 4px;
    min-height: 24px; }}
QSpinBox:focus {{ border: 1px solid {C.t1}; }}
QScrollArea {{ background: transparent; }}
QSlider {{ min-height: 32px; }}
QSlider::groove:horizontal {{ height: 4px; background: {C.line2}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {C.t1}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {C.t1}; width: 10px; margin: -7px 0; border-radius: 3px; }}
QSlider::handle:horizontal:focus {{ background: {C.accent}; }}
QFrame#bar_top {{ background: {C.bg}; border: 0; border-bottom: 1px solid {C.line}; }}
QFrame#bar_tools {{ background: {C.bg}; border: 0; border-top: 1px solid {C.line}; border-bottom: 1px solid {C.line}; }}
QFrame#panel {{ background: {C.bg}; border: 0; border-left: 1px solid {C.line}; }}
"""
IMAGES = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
VIDEOS = (".mp4", ".mkv", ".mov", ".webm", ".avi")
EXPORT_TEXT = {"tiktok": "Exporter pour TikTok", "split": "Exporter pour TikTok", "youtube": "Exporter pour YouTube"}
NAMES = {"text": "Texte", "music": "Musique", "media": "Média"}


class _Job(QObject):
    """Résultat d'un calcul fait hors du fil principal (ex. recherche de la caméra)."""
    done = Signal(object)


class Extras(QObject):
    """Lecteurs des musiques et des vidéos ajoutées : ils suivent la lecture de la vidéo principale."""
    changed = Signal()

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.players = {}                      # (genre, indice, fichier) -> (lecteur, sortie son ou récepteur d'images)

    def _player(self, key):
        if key not in self.players:
            kind, i, path = key
            mp = QMediaPlayer(self)
            if kind == "music":
                end = QAudioOutput(self)
                mp.setAudioOutput(end)
            else:
                end = QVideoSink(self)
                mp.setVideoSink(end)
                end.videoFrameChanged.connect(lambda f, i=i, key=key: self._frame(key, i, f))
            mp.setSource(QUrl.fromLocalFile(path))
            mp.pause()
            self.players[key] = (mp, end)
        return self.players[key]

    def _frame(self, key, i, f):
        if key in self.players:
            img = f.toImage()
            if not img.isNull():
                self.win.preview.live[i] = img
                self.changed.emit()

    def _drop(self, key):
        mp, _end = self.players.pop(key)
        mp.stop()
        mp.setSource(QUrl())
        mp.deleteLater()
        if key[0] == "media":
            self.win.preview.live.pop(key[1], None)

    def voice_level(self, t):
        """Force de la voix à ce moment (0 à 1), lue dans l'onde du son."""
        peaks = self.win.bar.wave(self.win.path)
        if peaks is None or not len(peaks):
            return 0.0
        i = int(t * WAVE_RATE)
        part = peaks[max(0, i - WAVE_RATE // 4): i + 1]
        return max(part) / 255 if len(part) else 0.0

    def sync(self, t, playing):
        pr, d = self.win.project, self.win.bar.duration
        if not d or not (pr.music or pr.media or self.players):
            return
        o = pr.to_out(t, d)
        want = {}
        if playing:
            for i, m in enumerate(pr.music):
                if m["at"] <= o < m["at"] + m["len"]:
                    gain = music_gain(m, o - m["at"])
                    if m.get("duck") and pr.voice > 0 and self.voice_level(t) > 0.12:
                        gain *= 0.35                       # proche de la baisse faite à l'export
                    want[("music", i, m["path"])] = (o - m["at"] + float(m.get("trim", 0.0)), gain)
        for i, m in enumerate(pr.media):
            if m.get("kind") == "video" and m["a"] <= t <= m["b"]:
                want[("media", i, m["path"])] = (o - pr.to_out(m["a"], d) + float(m.get("trim", 0.0)), None)
        for key in list(self.players):
            kind, i, path = key
            lst = pr.music if kind == "music" else pr.media
            if i >= len(lst) or lst[i]["path"] != path:
                self._drop(key)
            elif key not in want and self.players[key][0].playbackState() == QMediaPlayer.PlayingState:
                self.players[key][0].pause()
        for key, (at, gain) in want.items():
            mp, end = self._player(key)
            if gain is not None:
                end.setVolume(max(0.0, min(1.0, gain)))
            ms = int(at * 1000)
            running = mp.playbackState() == QMediaPlayer.PlayingState
            if abs(mp.position() - ms) > (300 if playing and running else 40):
                mp.setPosition(ms)
            if playing and not running:
                mp.play()
            elif not playing and running:
                mp.pause()

    def stop(self):
        for key in list(self.players):
            self._drop(key)


class MontageWindow(QWidget):
    exported = Signal(str)
    open_requested = Signal(str)      # « Ouvrir une autre vidéo »

    def __init__(self, path, cfg=None):
        super().__init__(None, Qt.Window)
        self.path = path
        self.cfg = cfg
        self.export = None
        self.transcriber = None
        self.last = None
        self.dialog = None
        self._export_v = None
        self._pending = None
        self._sync_inspector = []
        loaded = subs.Project.load(path)
        self.project = loaded or subs.Project()
        self.fps = video_fps(path)
        self.setWindowTitle(f"Montage · {Path(path).name}")
        self.setWindowIcon(QIcon(str(ASSETS / "app.ico")))
        self.setObjectName("root")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(f"QWidget#root {{ background: {C.bg}; }}" + LOCAL_QSS + CONTROLS_QSS)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.resize(1280, 840)
        self.setMinimumSize(900, 620)
        self._save_timer = QTimer(self, singleShot=True, interval=700)
        self._save_timer.timeout.connect(self._save)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._top(loaded is not None))
        body = QHBoxLayout()
        body.setSpacing(0)
        self.preview = Preview()
        self.preview.project = self.project
        self.preview.safe = bool(self._cfg("safe_zones", False))
        self.preview.subs_moved.connect(self._subs_moved)
        self.preview.box_moved.connect(self._touched)
        self.preview.item_picked.connect(self._pick_item)
        self.preview.item_edited.connect(self._item_moved)
        self.preview.edit_text.connect(self._edit_text)
        self.preview.cue_picked.connect(self._cue_picked)
        body.addWidget(self.preview, 1)
        self.side_stack = QStackedWidget()
        self.side_stack.addWidget(self._side())
        self.inspector = QWidget()
        self.side_stack.addWidget(self.inspector)
        panel = QFrame()
        panel.setObjectName("panel")
        panel.setFixedWidth(337)
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(16, 14, 8, 12)
        pl.addWidget(self.side_stack)
        body.addWidget(panel)
        lay.addLayout(body, 1)
        self.tools = self._tools()
        lay.addWidget(self.tools)

        self.bar = Timeline()
        self.bar.project = self.project
        self.bar.src_path = str(path)
        self.bar.thumbs.path = str(path)
        self.bar.snap_on = self.snap_btn.isChecked()
        self.bar.hide_cuts(self.gaps_btn.isChecked(), animate=False)
        self.bar.seek.connect(self._seek)
        self.bar.changed.connect(self._timeline_changed)
        self.bar.selected.connect(self._cue_clicked)
        self.bar.seg_selected.connect(self._sync_choice)
        self.bar.cuts_changed.connect(self._cuts_changed)
        self.bar.item_selected.connect(self._item_selected)
        self.bar.items_changed.connect(self._items_changed)
        self.bar.track_clicked.connect(self._track_clicked)
        self.bar.rows_changed.connect(self._fit_timeline)
        self.bar_scroll = QScrollArea()                 # barre sur le côté quand la fenêtre est basse
        self.bar_scroll.setWidget(self.bar)
        self.bar_scroll.setWidgetResizable(True)
        self.bar_scroll.setFrameShape(QFrame.NoFrame)
        self.bar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.bar_scroll.setFocusPolicy(Qt.NoFocus)
        low = QVBoxLayout()
        low.setContentsMargins(12, 6, 0, 4)
        low.setSpacing(0)
        low.addWidget(self.bar_scroll)
        self.hscroll = QScrollBar(Qt.Horizontal)       # barre du bas : défiler dans la timeline
        self.hscroll.valueChanged.connect(lambda v: self.bar.scroll_to(v / 1000))
        self.bar.view_changed.connect(self._sync_view)
        low.addWidget(self.hscroll)
        lay.addLayout(low)

        self.bubble = Bubble(self)
        QShortcut(QKeySequence.Undo, self, self.undo)
        QShortcut(QKeySequence("Ctrl+Y"), self, self.redo)
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self, self.redo)
        QShortcut(QKeySequence(Qt.Key_Escape), self, self.deselect)
        self._keys = []
        self.apply_shortcuts()

        self.player = None
        if QMediaPlayer is not None:
            self.player = QMediaPlayer(self)
            self.audio = QAudioOutput(self)
            self.player.setAudioOutput(self.audio)
            self.sink = QVideoSink(self)
            self.player.setVideoSink(self.sink)
            self.sink.videoFrameChanged.connect(self._frame)
            self._priming = True                      # lecture lancée puis mise en pause dès la première image : aperçu immédiat
            self.audio.setMuted(True)
            self.extras = Extras(self)
            self.extras.changed.connect(self.preview.update)
            self.player.durationChanged.connect(self._duration)
            self.player.positionChanged.connect(self._position)
            self.player.playbackStateChanged.connect(self._state)
            self.player.errorOccurred.connect(lambda _e, msg: self._error(msg))
            self.player.setSource(QUrl.fromLocalFile(path))
        else:
            self.play_btn.hide()
            self._still_t = 0.0
            self._still = QTimer(self, singleShot=True, interval=120)
            self._still.timeout.connect(self._load_still)
            QTimer.singleShot(0, lambda: self._duration(int((media_duration(path) or 0) * 1000)))
        self.preview.src_size = video_size(path)
        if self.preview.src_size:
            self.bar.aspect = self.preview.src_size[0] / max(1, self.preview.src_size[1])
        self._undo, self._redo, self._last_push = [self.project.snapshot()], [], 0.0
        self._apply_mode()
        self._refresh_subs()
        self._sync_choice()
        self._sync_view()
        self._fit_timeline()
        name_controls(self)
        self._tab_only(self)
        self.bar.setFocus()                            # pas de bouton entouré à l'ouverture
        if loaded is not None:
            recents.touch(path)

    def _cfg(self, key, default):
        return self.cfg[key] if self.cfg is not None else default

    def _keep(self, key, value):
        if self.cfg is not None:
            self.cfg.set(key, value)

    def say(self, text, anchor=None, **k):
        """Message court à côté du bouton utilisé."""
        self.bubble.say(text, anchor, **k)

    # ---------- construction ----------
    def _top(self, saved):
        top = QFrame()
        top.setObjectName("bar_top")
        top.setFixedHeight(57)
        h = QHBoxLayout(top)
        h.setContentsMargins(16, 0, 12, 0)
        h.setSpacing(12)
        left = QWidget()
        lh = QHBoxLayout(left)
        lh.setContentsMargins(0, 0, 0, 0)
        lh.setSpacing(4)
        name = Elided(Path(self.path).stem, "h2")
        name.setToolTip(str(self.path))
        name.setMaximumWidth(name.fontMetrics().horizontalAdvance(name.text()) + 12)
        lh.addWidget(name, 1)
        self.saved_lbl = label("Enregistré" if saved else "", "faint")
        self.saved_lbl.setFixedWidth(self.saved_lbl.fontMetrics().horizontalAdvance("Pas enregistré") + 4)
        lh.addSpacing(4)
        lh.addWidget(self.saved_lbl)
        self.undo_btn = ToolButton("", "undo", "Annuler (Ctrl + Z)")
        self.undo_btn.clicked.connect(self.undo)
        lh.addWidget(self.undo_btn)
        self.redo_btn = ToolButton("", "redo", "Rétablir (Ctrl + Y)")
        self.redo_btn.clicked.connect(self.redo)
        lh.addWidget(self.redo_btn)
        lh.addStretch()
        h.addWidget(left, 1)
        self.mode = Segmented([("full", "Original"), ("tiktok", "TikTok"), ("split", "Caméra + jeu"),
                               ("youtube", "YouTube")], self.project.mode, {
            "full": "Le format de ta vidéo", "tiktok": "Vertical 9:16, tu choisis la partie gardée",
            "split": "Vertical 9:16, ta caméra en haut (avec contour) et le jeu en bas", "youtube": "Horizontal 16:9"})
        self.mode.setAccessibleName("Format de la vidéo")
        self.mode.changed.connect(self._mode_changed)
        h.addWidget(self.mode)
        right = QWidget()
        rh = QHBoxLayout(right)
        rh.setContentsMargins(0, 0, 0, 0)
        rh.setSpacing(8)
        rh.addStretch()
        self.safe_btn = ToolButton("", "phone", "Montrer ce que l'interface de TikTok cache (repères approximatifs)", True)
        self.safe_btn.setChecked(bool(self._cfg("safe_zones", False)))
        self.safe_btn.toggled.connect(self._safe_changed)
        rh.addWidget(self.safe_btn)
        other = ToolButton("", "folder", "Monter une autre vidéo de ton PC")
        other.clicked.connect(self._open_other)
        rh.addWidget(other)
        self.export_btn = button("Exporter", "primary", icon="download")
        self.export_btn.clicked.connect(self.start_export)
        rh.addWidget(self.export_btn)
        h.addWidget(right, 1)
        return top

    def _tools(self):
        bar = QFrame()
        bar.setObjectName("bar_tools")
        bar.setFixedHeight(48)
        h = QHBoxLayout(bar)
        h.setContentsMargins(8, 0, 12, 0)
        h.setSpacing(2)
        self.cut_btn = ToolButton("Couper", "scissors", "Coupe la vidéo à la tête de lecture (S)", strong=True)
        self.cut_btn.clicked.connect(self.split_here)
        self.remove_btn = ToolButton("Supprimer", "trash", "", strong=True)
        self.remove_btn.clicked.connect(self.remove_selected)
        self._adders = []
        for text, ic, tip, fn in (
                ("Média", "media", "Ajoute une musique, un son, une photo ou une vidéo de ton PC à la tête de lecture",
                 self.add_media),
                ("Texte", "text", "Un titre ou un texte libre, à placer où tu veux", self.add_text),
                ("Zoom", "lens", "Zoom doux sur une zone, à la tête de lecture (2 s, à étirer)", lambda: self.add_fx("zoom")),
                ("Vitesse", "speed", "Ralenti ou accéléré sur un moment", lambda: self.add_fx("speed")),
                ("Effet", "effect", "Noir et blanc, couleurs, flou… sur un moment", lambda: self.add_fx("look")),
                ("Transition", "transition", "Fondu, flash ou coup de zoom sur la coupe la plus proche",
                 self.add_transition)):
            b = ToolButton(text, ic, tip)
            b.clicked.connect(lambda _=False, f=fn: f())
            self._adders.append(b)
        self.trans_btn = self._adders[-1]
        h.addWidget(self.cut_btn)
        h.addWidget(self.remove_btn)
        sep = QFrame()
        sep.setObjectName("vsep")
        sep.setFixedHeight(20)
        h.addSpacing(6)
        h.addWidget(sep)
        h.addSpacing(6)
        for b in self._adders:
            h.addWidget(b)
        h.addStretch(1)
        self.play_btn = ToolButton("", "play", "Lire / pause (Espace)", strong=True)
        self.play_btn.clicked.connect(self.toggle_play)
        h.addWidget(self.play_btn)
        h.addSpacing(4)
        self.time_lbl = label("", "mono")
        h.addWidget(self.time_lbl)
        h.addStretch(1)
        self.snap_btn = ToolButton("Aimant", "magnet", "Les blocs se collent aux coupes, à la tête de lecture et aux autres blocs",
                                   True)
        self.snap_btn.setChecked(bool(self._cfg("snap", True)))
        self.snap_btn.toggled.connect(self._snap_changed)
        h.addWidget(self.snap_btn)
        self.gaps_btn = ToolButton("", "gaps", "Masquer les morceaux enlevés dans la timeline", True)
        self.gaps_btn.setChecked(bool(self._cfg("hide_cuts", False)))
        self.gaps_btn.toggled.connect(self._gaps_changed)
        h.addWidget(self.gaps_btn)
        fit = ToolButton("", "scan", "Voir toute la vidéo (Ctrl + 0)")
        fit.clicked.connect(lambda: self.bar.fit())
        h.addWidget(fit)
        self.zoom_sl = QSlider(Qt.Horizontal)
        self.zoom_sl.setRange(0, 100)
        self.zoom_sl.setFixedWidth(100)
        self.zoom_sl.setToolTip("Zoom de la timeline (Ctrl + molette)")
        self.zoom_sl.valueChanged.connect(lambda v: self.bar.set_zoom(v / 100))
        h.addWidget(self.zoom_sl)
        return bar

    def _tab_only(self, root):
        """Au clavier (Tab) on atteint tout ; à la souris, un bouton ou un curseur ne garde pas la main : les flèches,
        Espace et Suppr restent pour la vidéo."""
        for w in root.findChildren(QWidget):
            if isinstance(w, (QAbstractButton, QSlider, QComboBox, Segmented)):
                if w.focusPolicy() != Qt.NoFocus:
                    w.setFocusPolicy(Qt.TabFocus)
                w.installEventFilter(self)

    def eventFilter(self, w, e):
        # un contrôle atteint avec Tab garde ses touches (flèches d'un curseur, Espace d'un bouton) avant les raccourcis
        if e.type() == QEvent.ShortcutOverride and w.hasFocus():
            arrows = (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End)
            mine = (Qt.Key_Space,) if isinstance(w, QAbstractButton) else arrows + (
                (Qt.Key_Space,) if isinstance(w, QComboBox) else ())
            if e.key() in mine and not e.modifiers() & Qt.ControlModifier:
                e.accept()
                return True
        return super().eventFilter(w, e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_tools()
        self._fit_timeline()

    def _fit_tools(self):
        """Fenêtre étroite : les boutons d'outils passent en icône seule, les moins utilisés d'abord."""
        groups = ([self.snap_btn], self._adders, [self.cut_btn, self.remove_btn])
        narrow = self.width() < 1080
        self.mode.set_pad(14 if narrow else 36)
        self.saved_lbl.setVisible(not narrow)
        self._export_label(self._export_v)
        for g in groups:
            for b in g:
                b.set_compact(False)
        lay = self.tools.layout()
        for g in groups:
            lay.invalidate()
            if lay.sizeHint().width() <= self.width():
                break
            for b in g:
                b.set_compact(True)

    def _fit_timeline(self):
        """La timeline prend la hauteur de ses pistes ; au-delà de 40 % de la fenêtre, elle défile."""
        if hasattr(self, "bar_scroll"):
            need = self.bar.needed_height()
            self.bar_scroll.setFixedHeight(min(need, max(150, int(self.height() * 0.4))))

    def _open_other(self):
        from .pages import pick_video
        path = pick_video(self, str(Path(self.path).parent))
        if path:
            self.open_requested.emit(path)

    def _safe_changed(self, on):
        self.preview.safe = on
        self._keep("safe_zones", on)
        self.preview.update()

    def _snap_changed(self, on):
        self.bar.snap_on = on
        self._keep("snap", on)

    def _gaps_changed(self, on):
        self.bar.hide_cuts(on)
        self._keep("hide_cuts", on)
        if on and not self.project.removed:
            self.say("Aucun morceau enlevé pour l'instant", self.gaps_btn)

    # ---------- panneau des sous-titres ----------
    def _side(self):
        side = QWidget()
        v = QVBoxLayout(side)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 8, 0)
        top.addWidget(label("Sous-titres", "h2"))
        top.addStretch()
        self.count_lbl = label("", "faint")
        top.addWidget(self.count_lbl)
        top.addSpacing(8)
        self.show_toggle = Toggle(self.project.show_subs)
        self.show_toggle.setToolTip("Mettre les sous-titres dans la vidéo exportée")
        self.show_toggle.toggled.connect(self._show_changed)
        top.addWidget(self.show_toggle)
        v.addLayout(top)
        self.gen_btn = button("Créer les sous-titres", "secondary", icon="text")
        self.gen_btn.setToolTip("Écoute la vidéo et écrit ce qui est dit, sur ce PC (aucun envoi sur internet)")
        self.gen_btn.clicked.connect(self.generate)
        gen = QHBoxLayout()
        gen.setContentsMargins(0, 0, 8, 0)
        gen.addWidget(self.gen_btn)
        v.addLayout(gen)
        self.sub_status = Elided("", "faint")
        self.sub_status.hide()
        v.addWidget(self.sub_status)
        self.sub_progress = Progress()
        self.sub_progress.hide()
        v.addWidget(self.sub_progress)
        self.tabs = Segmented([("style", "Style"), ("text", "Texte"), ("lines", "Phrases")], "style")
        self.tabs.setAccessibleName("Réglages des sous-titres")
        self.tabs.changed.connect(self._show_tab)
        v.addWidget(self.tabs)
        self.stack = QStackedWidget()
        v.addWidget(self.stack, 1)

        def page():
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setFocusPolicy(Qt.NoFocus)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            w = QWidget()
            g = QGridLayout(w)
            g.setContentsMargins(0, 4, 8, 4)
            g.setHorizontalSpacing(12)
            g.setVerticalSpacing(10)
            g.setColumnStretch(1, 1)
            scroll.setWidget(w)
            self.stack.addWidget(scroll)
            return g

        def line(g, title, w):
            n = g.rowCount()
            g.addWidget(label(title, "muted"), n, 0)
            g.addWidget(w, n, 1)
            name_controls(w, title)

        def hbox(*ws, spacing=6):
            box = QWidget()
            h = QHBoxLayout(box)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(spacing)
            for w in ws:
                h.addWidget(w)
            h.addStretch()
            return box

        # ----- onglet Style : le modèle, puis ce qu'on change le plus
        g = page()
        self.all_toggle = Toggle(True)
        self.all_toggle.setToolTip("Activé : les réglages changent toutes les phrases. Désactivé : seulement la phrase choisie.")
        self.all_toggle.toggled.connect(self._all_changed)
        line(g, "Appliquer à toutes", hbox(self.all_toggle))
        self.styles = StyleGrid(self.project.style)
        self.styles.chosen.connect(lambda k: self._set("style", k))
        g.addWidget(self.styles, g.rowCount(), 0, 1, 2)
        self.size_sl = QSlider(Qt.Horizontal)
        self.size_sl.setRange(50, 200)
        self.size_sl.setValue(int(self.project.size * 100))
        self.size_sl.valueChanged.connect(self._size_changed)
        self.size_lbl = label("", "mono")
        self.size_lbl.setFixedWidth(46)
        self.size_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        size = QWidget()
        sh = QHBoxLayout(size)
        sh.setContentsMargins(0, 0, 0, 0)
        sh.addWidget(self.size_sl, 1)
        sh.addWidget(self.size_lbl)
        line(g, "Taille", size)
        self.text_btn, self.out_btn, self.color_btn = (
            ColorChip("Couleur du texte"), ColorChip("Couleur du contour"), ColorChip("Couleur du mot en cours"))
        self.text_btn.clicked.connect(lambda: self._pick("color", "text", "Couleur du texte"))
        self.out_btn.clicked.connect(lambda: self._pick("ocolor", "outline", "Couleur du contour"))
        self.color_btn.clicked.connect(lambda: self._pick("accent", "accent", "Couleur du mot en cours"))
        named = []
        for chip, text in ((self.text_btn, "texte"), (self.out_btn, "contour"), (self.color_btn, "mot dit")):
            box = QWidget()
            bv = QVBoxLayout(box)
            bv.setContentsMargins(0, 0, 0, 0)
            bv.setSpacing(2)
            bv.addWidget(chip, 0, Qt.AlignHCenter)
            bv.addWidget(label(text, "faint"), 0, Qt.AlignHCenter)
            named.append(box)
        line(g, "Couleurs", hbox(*named, spacing=12))
        self.stroke_sp = QSpinBox()
        self.stroke_sp.setRange(0, 30)
        self.stroke_sp.setToolTip("Épaisseur du contour")
        self.stroke_sp.valueChanged.connect(lambda v: self._set("stroke", float(v)))
        line(g, "Contour", hbox(*stepper(self.stroke_sp)))
        g.setRowStretch(g.rowCount(), 1)

        # ----- onglet Texte (façon CapCut)
        g = page()
        self.font_sel = Select([("Police du modèle", "")] + [(f["label"], k) for k, f in subs.FONT_SET.items()],
                               self.project.font, 190)
        self.font_sel.currentIndexChanged.connect(lambda: self._set("font", self.font_sel.currentData()))
        line(g, "Police", self.font_sel)
        self.b_btn, self.u_btn, self.i_btn = tog("B", "Gras"), tog("U", "Souligné"), tog("I", "Italique")
        for b, fn in ((self.b_btn, "setBold"), (self.i_btn, "setItalic"), (self.u_btn, "setUnderline")):
            f = b.font()
            getattr(f, fn)(True)
            b.setFont(f)
        self.b_btn.clicked.connect(lambda on: self._set("bold", 1 if on else 0))
        self.u_btn.clicked.connect(lambda on: self._set("underline", on))
        self.i_btn.clicked.connect(lambda on: self._set("italic", on))
        line(g, "Motif", hbox(self.b_btn, self.u_btn, self.i_btn))
        self.case_btns = {"upper": tog("TT", "TOUT EN MAJUSCULES"), "lower": tog("tt", "tout en minuscules"),
                          "first": tog("Tt", "Majuscule au début de chaque phrase")}
        for key, b in self.case_btns.items():
            b.clicked.connect(lambda on, k=key: self._set("case", k if on else "asis"))
        line(g, "Casse", hbox(*self.case_btns.values()))
        self.sp_sp = QSpinBox()
        self.sp_sp.setRange(-5, 40)
        self.sp_sp.setToolTip("Espace entre les lettres")
        self.sp_sp.valueChanged.connect(lambda v: self._set("spacing", float(v)))
        line(g, "Espacement", hbox(*stepper(self.sp_sp)))
        self.align_btns = {"left": tog("", "Aligné à gauche", "align-left"), "center": tog("", "Centré", "align-center"),
                           "right": tog("", "Aligné à droite", "align-right")}
        for key, b in self.align_btns.items():
            b.clicked.connect(lambda _on, k=key: self._set("align", k))
        line(g, "Alignement", hbox(*self.align_btns.values()))
        self.bg_btn = ColorChip("Fond derrière la phrase")
        self.bg_btn.clicked.connect(lambda: self._pick("bg", "bg", "Fond derrière la phrase"))
        bg_off = tog("Aucun", "Pas de fond")
        bg_off.setCheckable(False)
        bg_off.clicked.connect(lambda: self._set("bg", ""))
        line(g, "Fond", hbox(self.bg_btn, bg_off))
        reset = tog("Revenir au modèle", "Efface couleurs, contour, motif… et garde le modèle")
        reset.setCheckable(False)
        reset.clicked.connect(lambda: self._set_many({k: getattr(subs.Project, k) for k in subs.Project.LOOK}
                                                    | {"accent": "", "font": "", "case": "asis"}))
        g.addWidget(reset, g.rowCount(), 0, 1, 2, Qt.AlignLeft)
        g.setRowStretch(g.rowCount(), 1)

        # ----- onglet Phrases
        lines = QWidget()
        lv = QVBoxLayout(lines)
        lv.setContentsMargins(0, 4, 8, 0)
        lv.setSpacing(8)
        lv.addWidget(label("Clique pour corriger. Entrée coupe en deux.", "faint"))
        self.list = QListWidget()
        self.list.setItemDelegate(PhraseDelegate(self.list))
        self.list.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.list.setMouseTracking(True)
        self.list.itemClicked.connect(self.list.editItem)      # un seul clic suffit pour corriger
        self.list.itemChanged.connect(self._item_edited)
        self.list.currentRowChanged.connect(self._row_changed)
        lv.addWidget(self.list, 1)
        self.apply_btn = button("", "secondary", compact=True)
        self.apply_btn.setToolTip("Fait la même correction partout dans la vidéo")
        self.apply_btn.clicked.connect(self._apply_all)
        self.apply_btn.hide()
        lv.addWidget(self.apply_btn)
        r2 = QHBoxLayout()
        add = button("Ajouter", "ghost", compact=True, icon="plus")
        add.setToolTip("Ajoute une phrase à la tête de lecture")
        add.clicked.connect(self._add_cue)
        r2.addWidget(add)
        rm = button("Supprimer", "ghost", compact=True, icon="trash")
        rm.clicked.connect(self._remove_cue)
        r2.addWidget(rm)
        r2.addStretch()
        lv.addLayout(r2)
        self.stack.addWidget(lines)
        self._sync_controls()
        return side

    def _show_tab(self, key):
        self.stack.setCurrentIndex(("style", "text", "lines").index(key))
        self.tabs.set_value(key)
        motion.fade_in(self.stack.currentWidget())

    def _refresh_subs(self, keep_row=True):
        """Recalcule les phrases (à partir des mots) et met à jour la liste, la timeline et l'aperçu."""
        cues = self.project.cues()
        self.bar.cues = cues
        row = self.list.currentRow() if keep_row else -1
        self.list.blockSignals(True)
        self.list.clear()
        for c in cues:
            words = (self.project.words[i].t.rstrip(",.;:…") for i in c.words)
            it = QListWidgetItem(" ".join(w for w in words if w))
            it.setData(Qt.UserRole, fmt_time(c.start))
            it.setToolTip(f"{fmt_time(c.start, True)} → {fmt_time(c.end, True)}")
            it.setFlags(it.flags() | Qt.ItemIsEditable)
            self.list.addItem(it)
        if 0 <= row < len(cues):
            self.list.setCurrentRow(row)
        self.list.blockSignals(False)
        self.bar.sel_cue = min(self.bar.sel_cue, len(cues) - 1)
        has = bool(self.project.words)
        self.gen_btn.setText("Refaire les sous-titres" if has else "Créer les sous-titres")
        n = len(cues)
        self.count_lbl.setText(f"{n} phrase{'s' if n > 1 else ''}" if has else "")
        self.bar.refresh()
        self.preview.update()
        self._update_time()

    def _touched(self):
        """Après chaque modification : sauvegarde différée et point d'annulation (une série rapide, comme un
        glisser, ne compte qu'une fois)."""
        self._save_timer.start()
        self.saved_lbl.setText("Enregistrement…")
        snap = self.project.snapshot()
        if snap == self._undo[-1]:
            return
        now = time.monotonic()
        if now - self._last_push < 0.6 and len(self._undo) > 1:
            self._undo[-1] = snap
        else:
            self._undo.append(snap)
            del self._undo[:-200]
        self._last_push = now
        self._redo.clear()
        self._sync_history()

    def _sync_history(self):
        self.undo_btn.setEnabled(len(self._undo) > 1)
        self.redo_btn.setEnabled(bool(self._redo))

    def _step(self):
        """Changement net (un bloc ajouté, un format choisi…) : toujours un point d'annulation à lui."""
        self._last_push = 0.0
        self._touched()
        self._last_push = 0.0

    def undo(self):
        if len(self._undo) > 1:
            self._redo.append(self._undo.pop())
            self._restore(self._undo[-1])

    def redo(self):
        if self._redo:
            self._undo.append(self._redo.pop())
            self._restore(self._undo[-1])

    def _restore(self, snap):
        self.project.restore(snap)
        self._last_push = 0.0
        kind, i = self.bar.sel_item                  # panneau ouvert : ses réglages visaient l'élément d'avant
        if kind:
            n = len({"fx": self.project.fx, "text": self.project.texts, "music": self.project.music,
                     "media": self.project.media}[kind])
            if i < n:
                self._item_selected(kind, i)
            else:
                self._close_inspector()
        self._sync_controls()
        self.apply_btn.hide()
        self.bar.sel_seg = None
        self._apply_mode()
        self._refresh_subs()
        self._sync_choice()
        self._sync_history()
        self._save_timer.start()
        self.saved_lbl.setText("Enregistrement…")

    def _save(self):
        """Appelé seulement après une modification : tout ce qui se règle ici est gardé, retour à zéro compris."""
        try:
            self.project.save(self.path)
        except OSError as e:
            log(f"montage : sauvegarde impossible : {e}")
            self.saved_lbl.setText("Pas enregistré")
            self.say("Montage pas enregistré : le dossier de la vidéo refuse l'écriture", self.saved_lbl, ms=8000)
            return
        self.saved_lbl.setText("Enregistré")
        recents.touch(self.path)

    def generate(self):
        if self.transcriber is not None:
            self.transcriber.cancel()
            self._gen_end("Annulé.")
            return
        if self.project.words and not getattr(self, "_redo_ok", False):
            self._redo_ok = True
            self.say("Clique encore pour tout réécrire (tes corrections seront perdues)", self.gen_btn, ms=5000)
            QTimer.singleShot(5000, lambda: setattr(self, "_redo_ok", False))
            return
        self._redo_ok = False
        from ..transcribe import Transcriber         # faster-whisper chargé seulement quand on s'en sert
        self.transcriber = Transcriber(self.path)
        self.transcriber.step.connect(self._gen_step)
        self.transcriber.done.connect(self._gen_done)
        self.transcriber.failed.connect(lambda m: self._gen_end(f"Échec : {m}"))
        self.sub_progress.set_value(None, True)
        self.sub_progress.show()
        self.sub_status.show()
        self.gen_btn.setText("Annuler")
        self.transcriber.run()

    def _gen_step(self, text, v):
        self.sub_status.setText(text)
        self.sub_progress.set_value(v * 100 if v >= 0 else None, v < 0)

    def _gen_done(self, words, device):
        self.project.words = words
        self._gen_end(f"{len(words)} mots trouvés (calcul : {device}).")
        self._refresh_subs(False)
        self._step()

    def _gen_end(self, text):
        self.transcriber = None
        self.sub_progress.hide()
        self.sub_status.hide()
        self._refresh_subs()
        self.say(text, self.gen_btn)

    # réglages : toute la vidéo (« Appliquer à toutes ») ou seulement la phrase choisie, comme CapCut
    def _sel_cue(self):
        cues = self.bar.cues
        return cues[self.bar.sel_cue] if 0 <= self.bar.sel_cue < len(cues) else None

    def _cur_view(self):
        cue = None if self.all_toggle.isChecked() else self._sel_cue()
        return self.project.cue_view(cue) if cue else self.project

    def _set(self, key, value):
        if self.all_toggle.isChecked():
            self.project.set_all(key, value)
        else:
            cue = self._sel_cue()
            if cue is None:
                self.say("Choisis d'abord une phrase, dans la liste ou sur la timeline", self.all_toggle)
                self._sync_controls()
                return
            self.project.set_cue(cue, key, value)
        self._sync_controls()
        self._refresh_subs()
        self._touched()

    def _sync_controls(self):
        v = self._cur_view()
        st = v.st()
        self.styles.set_value(v.style)
        self.font_sel.blockSignals(True)
        self.font_sel.set_data(v.font)
        self.font_sel.blockSignals(False)
        self.size_lbl.setText(f"{int(v.size * 100)} %")
        for w, val in ((self.size_sl, int(v.size * 100)), (self.stroke_sp, int(st["stroke"])),
                       (self.sp_sp, int(st.get("spacing", 0)))):
            w.blockSignals(True)
            w.setValue(val)
            w.blockSignals(False)
        self.b_btn.setChecked(st["weight"] >= 900)
        self.u_btn.setChecked(bool(st.get("underline")))
        self.i_btn.setChecked(bool(st.get("italic")))
        for k, b in self.case_btns.items():
            b.setChecked(v.case == k or (k == "upper" and v.case == "asis" and bool(st.get("upper"))))
        for k, b in self.align_btns.items():
            b.setChecked(st.get("align", "center") == k)
        self._update_color_btn()

    def _all_changed(self, on):
        self.preview.apply_all = on
        self._sync_controls()

    def _size_changed(self, v):
        self._set("size", v / 100)

    def _pick(self, key, st_key, title):
        btn = {"color": self.text_btn, "ocolor": self.out_btn, "accent": self.color_btn, "bg": self.bg_btn}[key]
        pop = ColorPopup(title, self._cur_view().st().get(st_key) or "#000000", self)
        pop.chosen.connect(lambda c: self._set(key, c))
        pop.move(btn.mapToGlobal(btn.rect().bottomLeft()) - QPoint(pop.sizeHint().width() // 2, -6))
        pop.show()

    def _set_many(self, values):
        for k, val in values.items():
            if self.all_toggle.isChecked():
                self.project.set_all(k, val)
            else:
                cue = self._sel_cue()
                if cue is None:
                    self.say("Choisis d'abord une phrase, dans la liste ou sur la timeline", self.all_toggle)
                    return
                self.project.set_cue(cue, k, val)
        self._sync_controls()
        self._refresh_subs()
        self._touched()

    def _update_color_btn(self):
        st = self._cur_view().st()
        for b, c in ((self.text_btn, st["text"]), (self.out_btn, st["outline"]), (self.color_btn, st["accent"]),
                     (self.bg_btn, st.get("bg") or "")):
            b.set_color(c)

    def _show_changed(self, on):
        self.project.show_subs = on
        self.bar.update()
        self.preview.update()
        self._step()

    def _track_clicked(self, key):
        """Boutons des pistes : couper le son de la vidéo, cacher les sous-titres."""
        if key == "s":
            self.show_toggle.setChecked(not self.project.show_subs)
        else:
            self._voice = self.project.voice or getattr(self, "_voice", 1.0)
            self.project.voice = 0.0 if self.project.voice > 0 else self._voice
            self.bar.update()
            self._step()

    def _item_edited(self, item):
        row = self.list.row(item)
        cues = self.project.cues()
        if 0 <= row < len(cues):
            old = [self.project.words[i].t for i in cues[row].words]
            new = item.text().split()
            self._pending = None
            if len(old) == len(new):                 # un mot corrigé : proposer la même correction partout
                for a, b in zip(old, new):
                    if subs.norm(a) != subs.norm(b) and subs.norm(a):
                        n = self.project.count(a, set(cues[row].words))
                        if n:
                            self._pending = (a, b)
                            self.apply_btn.setText(f"Appliquer à tous : « {a.strip(subs.PUNCT)} » → "
                                                   f"« {b.strip(subs.PUNCT)} » ({n} autre{'s' if n > 1 else ''})")
                        break
            self.apply_btn.setVisible(bool(self._pending))
            self.project.set_text(cues[row], item.text())
            QTimer.singleShot(0, self._refresh_subs)
            self._touched()

    def _apply_all(self):
        if getattr(self, "_pending", None):
            n = self.project.replace_all(*self._pending)
            self.say(f"{n} mot{'s' if n > 1 else ''} corrigé{'s' if n > 1 else ''}", self.apply_btn)
            self._pending = None
            self.apply_btn.hide()
            self._refresh_subs()
            self._touched()

    def _row_changed(self, row):
        cues = self.bar.cues
        if 0 <= row < len(cues):
            self._choose(cue=row)
            self.bar.set_pos(cues[row].start, follow=True)
            self._seek(cues[row].start + 0.01)
            if not self.all_toggle.isChecked():
                self._sync_controls()

    def _cue_clicked(self, n):
        if n <= -2:                                   # double-clic sur la timeline : corriger
            n = -2 - n
            self._show_tab("lines")
            self.list.setCurrentRow(n)
            self.list.editItem(self.list.item(n))
            return
        self.list.blockSignals(True)
        self.list.setCurrentRow(n)
        self.list.blockSignals(False)
        if not self.all_toggle.isChecked():
            self._sync_controls()

    def _timeline_changed(self):
        self.bar.cues = self.project.cues()
        self.bar.update()
        self.preview.update()
        if not self.bar._drag:
            self._refresh_subs()
        self._touched()

    def _add_cue(self):
        self.project.add(self.bar.pos)
        self._refresh_subs(False)
        for n, c in enumerate(self.bar.cues):
            if c.start <= self.bar.pos + 0.01 < c.end:
                self.list.setCurrentRow(n)
                self.list.editItem(self.list.item(n))
        self._step()

    def _remove_cue(self):
        row = self.list.currentRow()
        cues = self.project.cues()
        if 0 <= row < len(cues):
            self.project.set_text(cues[row], "")
            self._choose()
            self._refresh_subs(False)
            self._step()
            self.say("Phrase supprimée", self.remove_btn, action="Annuler", fn=self.undo)
        else:
            self.say("Choisis d'abord une phrase", self.remove_btn)

    def _subs_moved(self):
        """Sous-titres déplacés ou agrandis dans l'image."""
        self._sync_controls()
        self._touched()

    def _cue_picked(self, word):
        n = next((n for n, c in enumerate(self.bar.cues) if word in c.words), -1)
        if n >= 0:
            self._choose(cue=n)
            self._cue_clicked(n)

    # ---------- choix : un seul élément à la fois ----------
    def _choose(self, item=("", -1), cue=-1, seg=None):
        had = bool(self.bar.sel_item[0])
        self.bar.choose(item, cue, seg)
        if item[0] or had:
            self._item_selected(*item)
        self._sync_choice()

    def _sync_choice(self):
        """Bouton Supprimer et poignées de l'image d'après ce qui est choisi."""
        kind, i = self.bar.sel_item
        self.preview.sel = (kind, i) if kind in ("text", "media", "fx") else ("", -1)
        seg = self.bar.sel_seg
        back = bool(seg and self.project.is_removed((seg[0] + seg[1]) / 2))
        self.remove_btn.setText("Remettre" if back else "Supprimer")
        self.remove_btn.set_icon("undo" if back else "trash")
        what = {"text": "ce texte", "music": "cette musique", "media": "ce média", "fx": "cet effet"}.get(kind) or (
            "cette phrase" if self.bar.sel_cue >= 0 else "ce morceau de vidéo" if seg else "ce qui est choisi")
        tip = f"{'Remettre' if back else 'Supprimer'} {what} (Suppr)"
        self.remove_btn.setToolTip(tip)
        self.remove_btn.setAccessibleName(tip)
        self.remove_btn.updateGeometry()
        self.preview.update()

    def deselect(self):
        """Échap : lâche ce qui est choisi. Ne ferme jamais la fenêtre."""
        self.bubble.dismiss()
        self.list.blockSignals(True)
        self.list.setCurrentRow(-1)
        self.list.blockSignals(False)
        self._choose()
        self.setFocus()

    def remove_selected(self):
        """Suppr : agit sur ce qui est surligné, quel que soit son genre."""
        kind, i = self.bar.sel_item
        if kind:
            self._delete_item(kind, i)
        elif self.bar.sel_cue >= 0:
            self.list.blockSignals(True)
            self.list.setCurrentRow(self.bar.sel_cue)
            self.list.blockSignals(False)
            self._remove_cue()
        elif self.bar.sel_seg:
            self.toggle_segment()
        else:
            self.say("Clique d'abord sur ce que tu veux supprimer", self.remove_btn)

    def duplicate(self):
        """Ctrl + D : le même bloc, juste après."""
        kind, i = self.bar.sel_item
        if not kind:
            self.say("Choisis d'abord un texte, un média, un effet ou une musique")
            return
        lst = self._items(kind)
        new = copy.deepcopy(lst[i])
        d = self.bar.duration
        if kind == "music":
            total = self.project.out_len(d)
            new["at"] = round(new["at"] + new["len"], 3)
            new["len"] = round(min(new["len"], total - new["at"]), 3)
            room = new["len"]
        else:
            ln = new["b"] - new["a"]
            new["a"] = round(new["b"], 3)
            new["b"] = round(min(d, new["a"] + ln), 3)
            room = new["b"] - new["a"]
            if new.get("kind") == "speed" and any(f["kind"] == "speed" and f["a"] < new["b"] and f["b"] > new["a"] + 1e-3
                                                  for f in lst):
                room = 0
        if room < 0.2:
            self.say("Pas de place juste après ce bloc")
            return
        lst.append(new)
        self._select_new(kind, len(lst) - 1)

    def _items(self, kind):
        return {"fx": self.project.fx, "text": self.project.texts, "music": self.project.music,
                "media": self.project.media}[kind]

    # ---------- ciseau ----------
    def split_here(self):
        d = self.bar.duration
        if not d:
            return
        n = len(self.project.splits)
        self.project.split(self.bar.pos, d)
        self._choose(seg=next(((a, b) for a, b, _r in self.project.segments(d) if a <= self.bar.pos < b), None))
        if len(self.project.splits) == n:
            self.say("Avance un peu : il y a déjà une coupe ou un bord ici", self.cut_btn)
            return
        self.bar.update()
        self._step()

    def toggle_segment(self):
        sel = self.bar.sel_seg
        if not sel:
            return
        gone = self.project.is_removed((sel[0] + sel[1]) / 2)
        if not gone and self.project.keep(self.bar.duration) == [(sel[0], sel[1])]:
            self.say("Il faut garder au moins un morceau", self.remove_btn)
            return
        self.project.toggle(*sel)
        if not gone:
            self.bar.close_gap(sel)
            if self.bar._fold >= 1:                       # morceau masqué : plus rien à surligner
                self.bar.sel_seg = None
        self._sync_choice()
        self.bar.update()
        self._update_time()
        self._step()

    def apply_shortcuts(self):
        """Raccourcis du Montage choisis dans Réglages (voir shortcuts.py)."""
        from .. import shortcuts
        for sc in self._keys:
            sc.setEnabled(False)
            sc.deleteLater()
        self._keys = []
        acts = {"m_play": self.toggle_play, "m_split": self.split_here, "m_remove": self.remove_selected,
                "m_prev": lambda: self.step(-1), "m_next": lambda: self.step(1), "m_start": lambda: self._seek(0.0),
                "m_end": lambda: self._seek(max(0.0, self.bar.duration - 1 / self.fps)), "m_dup": self.duplicate,
                "m_fit": lambda: self.bar.fit(), "m_snap": self.snap_btn.toggle,
                "m_back": lambda: self._seek(max(0.0, self.bar.pos - 5)),
                "m_fwd": lambda: self._seek(min(self.bar.duration, self.bar.pos + 5)), "m_export": self.start_export}
        repeat = ("m_prev", "m_next", "m_back", "m_fwd")
        for key, fn in acts.items():
            k = shortcuts.get(self.cfg, key) if self.cfg is not None else shortcuts.DEFAULTS.get(key)
            seq = (k or {}).get("seq") or ""
            if seq:
                # clavier français : la touche 0 écrit « à » sans Shift
                for s in (seq, "Ctrl+À") if seq == "Ctrl+0" else (seq,):
                    sc = QShortcut(QKeySequence(s), self, fn)
                    sc.setAutoRepeat(key in repeat)
                    self._keys.append(sc)

    def _cuts_changed(self):
        self._sync_choice()
        self.bar.update()
        self.preview.update()
        self._update_time()
        self._touched()

    # ---------- musique, effets, textes, transitions (comme CapCut) ----------
    def _range_here(self, length=2.0):
        d = self.bar.duration
        a = min(self.bar.pos, max(0.0, d - 0.5))
        return a, min(d, a + length)

    def add_media(self):
        if not self.bar.duration:
            return
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(
            self, "Choisir une musique, une photo ou une vidéo", str(Path(self.path).parent),
            "Médias (*.mp3 *.wav *.m4a *.aac *.ogg *.flac *.opus *.wma *.png *.jpg *.jpeg *.webp *.bmp *.gif "
            "*.mp4 *.mkv *.mov *.webm *.avi);;Sons (*.mp3 *.wav *.m4a *.aac *.ogg *.flac *.opus *.wma);;"
            "Photos (*.png *.jpg *.jpeg *.webp *.bmp *.gif);;Vidéos (*.mp4 *.mkv *.mov *.webm *.avi)")
        if path:
            self.add_media_file(path)

    def add_media_file(self, path):
        """Photo ou vidéo : posée par-dessus ; son (ou vidéo sans image) : piste musique."""
        ext = Path(path).suffix.lower()
        if ext in IMAGES:
            img = QImage(path)
            if img.isNull():
                self.say("Cette image ne s'ouvre pas", self._adders[0])
                return
            a, b = self._range_here(4.0)
            m = self.project.add_media(path, "image", a, b, img.height() / max(1, img.width()))
            self._select_new("media", self.project.media.index(m))
            return
        if ext in VIDEOS:
            sz = video_size(path)
            if sz and sz[0]:
                flen = media_duration(path) or 4.0
                a, b = self._range_here(min(flen, 10.0))
                m = self.project.add_media(path, "video", a, b, sz[1] / sz[0])
                self._select_new("media", self.project.media.index(m))
                return
        self.add_music(path)

    def add_music(self, path):
        flen = media_duration(path) or 0.0
        if flen <= 0.2:
            self.say("Ce fichier n'a pas de son lisible", self._adders[0])
            return
        d = self.bar.duration
        at = self.project.to_out(self.bar.pos, d)
        total = self.project.out_len(d)
        if total - at < 1.0:                       # tête de lecture à la fin : il n'y aurait presque rien à entendre
            at = 0.0
        m = self.project.add_music(path, at, min(flen, max(0.5, total - at)), flen)
        self._select_new("music", self.project.music.index(m))

    def add_fx(self, kind):
        if not self.bar.duration:
            return
        a, b = self._range_here(2.0 if kind != "look" else 4.0)
        f = self.project.add_fx(kind, a, b)
        self._select_new("fx", self.project.fx.index(f))

    def add_text(self):
        if not self.bar.duration:
            return
        a, b = self._range_here(3.0)
        t = self.project.add_text(a, b)
        self._select_new("text", self.project.texts.index(t))

    def add_transition(self):
        cuts = [t for t in self.project.splits if 0 < t < self.bar.duration]
        if not cuts:
            self.say("Coupe d'abord la vidéo (S) : une transition se pose sur une coupe", self.trans_btn)
            return
        cut = min(cuts, key=lambda t: abs(t - self.bar.pos))
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        cur = next((v for k, v in self.project.trans.items() if abs(float(k) - cut) < 0.02), None)
        for k, name in list(subs.TRANSITIONS.items()) + [("", "Aucune")]:
            a = menu.addAction(name)
            a.setCheckable(True)
            a.setChecked((cur or "") == k)
            a.triggered.connect(lambda _=False, k=k: self._set_transition(cut, k))
        menu.exec(self.trans_btn.mapToGlobal(QPoint(0, -menu.sizeHint().height() - 4)))

    def _set_transition(self, cut, kind):
        self.project.trans = {k: v for k, v in self.project.trans.items() if abs(float(k) - cut) >= 0.02}
        if kind:
            self.project.trans[f"{cut:.3f}"] = kind
        self.say(f"{subs.TRANSITIONS[kind]} à {fmt_time(cut, True)}" if kind else "Transition enlevée", self.trans_btn)
        self._last_push = 0.0
        self._items_changed()

    def _select_new(self, kind, i):
        self._choose(item=(kind, i))
        self.bar.refresh()
        self.bar.appear(kind, i)
        self._last_push = 0.0
        self._items_changed()
        self._last_push = 0.0

    def _items_changed(self):
        self.bar.refresh()
        self.preview.update()
        self._update_time()
        self._touched()

    def _pick_item(self, kind, i):
        """Texte ou média cliqué dans l'image."""
        self._choose(item=(kind, i))

    def _item_moved(self):
        """Bloc déplacé ou agrandi dans l'image : les curseurs du panneau suivent."""
        for fn in self._sync_inspector:
            fn()
        self.bar.update()
        self._touched()

    def _edit_text(self, i):
        self._choose(item=("text", i))
        ed = self.inspector.findChild(QLineEdit)
        if ed is not None:
            ed.setFocus()
            ed.selectAll()

    def _item_selected(self, kind, i):
        """Panneau de droite : réglages de la musique / de l'effet / du texte choisi (sinon les sous-titres)."""
        old = self.inspector
        self._sync_inspector = []
        self.inspector = self._build_inspector(kind, i) if kind else QWidget()
        self.side_stack.insertWidget(1, self.inspector)
        self.side_stack.removeWidget(old)
        old.deleteLater()
        self.side_stack.setCurrentIndex(1 if kind else 0)
        name_controls(self.inspector)
        self._tab_only(self.inspector)
        motion.fade_in(self.side_stack.currentWidget())
        self._sync_choice()

    def _close_inspector(self):
        self._choose()

    def _delete_item(self, kind, i):
        lst = self._items(kind)
        name = subs.FX_KINDS[lst[i]["kind"]]["name"] if kind == "fx" and 0 <= i < len(lst) else NAMES.get(kind, "Effet")
        if 0 <= i < len(lst):
            del lst[i]
        self._choose()
        self._last_push = 0.0
        self._items_changed()
        self._last_push = 0.0
        self.say(f"{name} : supprimé", self.remove_btn, action="Annuler", fn=self.undo)

    def _build_inspector(self, kind, i):
        lst = self._items(kind)
        if not 0 <= i < len(lst):
            return QWidget()
        item = lst[i]
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 8, 0)
        v.setSpacing(10)
        head = QHBoxLayout()
        title = {"music": "Musique", "text": "Texte",
                 "media": "Vidéo" if item.get("kind") == "video" else "Photo"}.get(kind) or subs.FX_KINDS[item["kind"]]["name"]
        head.addWidget(label(title, "h2"))
        head.addStretch()
        back = ToolButton("", "x", "Fermer (Échap)")
        back.clicked.connect(self._close_inspector)
        head.addWidget(back)
        v.addLayout(head)
        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(10)
        g.setColumnStretch(1, 1)
        rows = [0]

        def line(name, widget):
            g.addWidget(label(name, "muted"), rows[0], 0)
            g.addWidget(widget, rows[0], 1)
            name_controls(widget, name)
            rows[0] += 1

        def slider(lo, hi, val, fn, fmt=lambda x: f"{x}", read=None):
            box = QWidget()
            hl = QHBoxLayout(box)
            hl.setContentsMargins(0, 0, 0, 0)
            sl = QSlider(Qt.Horizontal)
            sl.setRange(lo, hi)
            sl.setValue(int(val))
            txt = label(fmt(int(val)), "mono")
            txt.setFixedWidth(46)
            sl.valueChanged.connect(lambda x: (txt.setText(fmt(x)), fn(x), self._items_changed()))
            if read is not None:                    # bloc bougé dans l'image : le curseur suit sans rien changer
                def follow():
                    sl.blockSignals(True)
                    sl.setValue(round(float(item.get(read, 0)) * 100))
                    sl.blockSignals(False)
                    txt.setText(fmt(sl.value()))
                self._sync_inspector.append(follow)
            hl.addWidget(sl, 1)
            hl.addWidget(txt)
            return box

        def check(text, on, fn):
            c = Toggle(bool(on))
            c.toggled.connect(lambda x: (fn(x), self._items_changed()))
            box = QWidget()
            hl = QHBoxLayout(box)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.addWidget(c)
            hl.addStretch()
            line(text, box)

        def setter(key, k=1.0):
            return lambda x: item.__setitem__(key, round(x * k, 4))

        if kind == "music":
            v.addWidget(Elided(Path(item["path"]).name, "faint"))
            line("Volume", slider(0, 150, float(item.get("vol", 0.6)) * 100, setter("vol", 0.01), lambda x: f"{x} %"))
            check("Fondu au début", item.get("fade_in"), lambda x: item.__setitem__("fade_in", x))
            check("Fondu à la fin", item.get("fade_out"), lambda x: item.__setitem__("fade_out", x))
            check("Baisser quand tu parles", item.get("duck"), lambda x: item.__setitem__("duck", x))
            line("Son de la vidéo", slider(0, 200, self.project.voice * 100,
                                           lambda x: setattr(self.project, "voice", round(x / 100, 3)), lambda x: f"{x} %"))
            v.addLayout(g)
            v.addWidget(label("Au-dessus de 100 %, le volume monte seulement dans la vidéo exportée.", "faint", wrap=True))
        elif kind == "media":
            v.addWidget(Elided(Path(item["path"]).name, "faint"))
            line("Taille", slider(5, 100, float(item.get("w", 0.4)) * 100, setter("w", 0.01), lambda x: f"{x} %", "w"))
            line("Horizontal", slider(0, 100, float(item.get("x", 0.5)) * 100, setter("x", 0.01), lambda x: f"{x} %", "x"))
            line("Vertical", slider(0, 100, float(item.get("y", 0.5)) * 100, setter("y", 0.01), lambda x: f"{x} %", "y"))
            v.addLayout(g)
            v.addWidget(label("Dans l'image : glisse pour déplacer, tire un coin pour agrandir."
                              + (" Le son de cette vidéo n'est pas repris." if item.get("kind") == "video" else ""),
                              "faint", wrap=True))
        elif kind == "fx" and item["kind"] == "zoom":
            line("Force", slider(110, 300, float(item["scale"]) * 100, setter("scale", 0.01), lambda x: f"×{x / 100:.1f}".replace(".", ","), "scale"))
            line("Horizontal", slider(0, 100, float(item["x"]) * 100, setter("x", 0.01), lambda x: f"{x} %", "x"))
            line("Vertical", slider(0, 100, float(item["y"]) * 100, setter("y", 0.01), lambda x: f"{x} %", "y"))
            v.addLayout(g)
            v.addWidget(label("En pause, place le cadre directement dans l'image. Lance la lecture pour voir le zoom.",
                              "faint", wrap=True))
        elif kind == "fx" and item["kind"] == "speed":
            seg = Segmented([(str(r), f"×{r:g}".replace(".", ",")) for r in subs.SPEEDS], str(float(item["rate"])))
            seg.changed.connect(lambda k: (item.__setitem__("rate", float(k)), self._items_changed()))
            v.addWidget(seg)
            v.addWidget(label("Ralenti (× 0,25 à 0,75) ou accéléré (× 1,5 à 3). Le son suit, sans voix de robot. "
                              "Les sous-titres se recalent tout seuls.", "faint", wrap=True))
        elif kind == "fx":
            sel = Select([(n, k) for k, (n, _f) in subs.LOOKS.items()], item.get("look", "bw"), 200)
            sel.currentIndexChanged.connect(lambda _i: (item.__setitem__("look", sel.currentData()), self._items_changed()))
            line("Effet", sel)
            v.addLayout(g)
        else:                                       # texte libre
            ed = QLineEdit(str(item.get("text", "")))
            ed.setPlaceholderText("Ton texte")
            ed.textChanged.connect(lambda x: (item.__setitem__("text", x), self._items_changed()))
            v.addWidget(ed)
            line("Taille", slider(30, 300, float(item.get("size", 1.0)) * 100, setter("size", 0.01), lambda x: f"{x} %", "size"))
            line("Horizontal", slider(0, 100, float(item.get("x", 0.5)) * 100, setter("x", 0.01), lambda x: f"{x} %", "x"))
            line("Vertical", slider(0, 100, float(item.get("y", 0.2)) * 100, setter("y", 0.01), lambda x: f"{x} %", "y"))
            fonts = Select([(f["label"], k if k != "montserrat" else "") for k, f in subs.FONT_SET.items()],
                           item.get("font", ""), 200)
            fonts.currentIndexChanged.connect(lambda _i: (item.__setitem__("font", fonts.currentData()),
                                                          self._items_changed()))
            line("Police", fonts)
            chips = QWidget()
            cl = QHBoxLayout(chips)
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setSpacing(4)
            for c in ("#FFFFFF", "#111111", "#FFE600", "#F2542D", "#22C55E", "#38BDF8", "#C084FC")[:6]:
                chip = ColorChip(c, 32)
                chip.setAccessibleName(f"Couleur {c}")
                chip.set_color(c)
                chip.clicked.connect(lambda _=False, c=c: (item.__setitem__("color", c), self._items_changed()))
                cl.addWidget(chip)
            cl.addStretch()
            line("Couleur", chips)
            check("Fond sombre", item.get("box"), lambda x: item.__setitem__("box", x))
            v.addLayout(g)
        v.addStretch()
        rm = button("Supprimer", "secondary", compact=True, icon="trash")
        rm.clicked.connect(lambda: self._delete_item(kind, i))
        v.addWidget(rm)
        return w

    # ---------- lecture ----------
    def _duration(self, ms):
        self.bar.set_duration(ms / 1000)
        self._update_time()
        if self.player is None:
            self._seek(0.0)
            return
        if self._priming:
            self.player.play()

    def _frame(self, f):
        if self._priming:
            self._priming = False
            self.player.pause()
            self.player.setPosition(0)
            self.audio.setMuted(False)
        img = f.toImage()
        if not self.preview.src_size and not img.isNull():       # taille illisible par ffmpeg : celle de l'image
            self.preview.src_size = (img.width(), img.height())
        self.preview.set_frame(img)
        self._tick(self.player.position() / 1000)

    def _tick(self, t):
        playing = self.player is not None and self.player.playbackState() == QMediaPlayer.PlayingState
        if playing:
            for a, b in self.project.removed:                  # lecture : on saute les morceaux enlevés
                if a <= t < b - 0.02:
                    if b >= self.bar.duration - 0.05:
                        self.player.pause()
                    else:
                        self.player.setPosition(int(b * 1000) + 1)
                    return
        if playing:
            r = self.project.rate_at(t)
            if abs(self.player.playbackRate() - r) > 0.01:
                self.player.setPlaybackRate(r)
            self.audio.setVolume(max(0.0, min(1.0, self.project.voice)))
        self.extras.sync(t, playing)
        self.preview.t = t
        self.preview.playing = playing
        self.preview.update()
        self.bar.set_pos(t, follow=playing)
        self._update_time()

    def _position(self, ms):
        self._tick(ms / 1000)

    def _state(self, st):
        on = st == QMediaPlayer.PlayingState
        self.play_btn.set_icon("pause" if on else "play")
        self.preview.playing = on
        self.preview.update()
        if not on:
            self.extras.sync(self.bar.pos, False)

    def toggle_play(self):
        if self.player is None:
            return
        self._priming = False
        self.audio.setMuted(False)
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
            return
        if self.bar.pos >= self.bar.duration - 0.05:
            self.player.setPosition(0)
        self.player.play()

    def step(self, n):
        """Avance ou recule de n images."""
        if not self.bar.duration:
            return
        if self.player is not None and self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        last = max(0, math.ceil(self.bar.duration * self.fps) - 1)
        k = min(last, max(0, math.floor(self.bar.pos * self.fps + 0.05) + n))
        self._seek(math.ceil(k * 1000 / self.fps) / 1000)
        self.bar.set_pos(self.bar.pos, follow=True)

    def _seek(self, t):
        self.preview.t = t
        self.preview.update()
        if self.player is None:
            self._still_t = t
            self.bar.set_pos(t)
            self._update_time()
            self._still.start()
            return
        self.player.setPosition(round(t * 1000))
        self.bar.set_pos(t)
        self._update_time()

    def _load_still(self):
        data = video_frame(self.path, self._still_t)
        img = QImage.fromData(data) if data else QImage()
        if not img.isNull():
            self.preview.src_size = self.preview.src_size or (img.width(), img.height())
            self.preview.set_frame(img)

    def _sync_view(self):
        b, sb = self.bar, self.hscroll
        sb.blockSignals(True)
        sb.setRange(0, int(max(0.0, b.total() - b.view_len) * 1000))
        sb.setPageStep(max(1, int(b.view_len * 1000)))
        sb.setSingleStep(max(1, int(b.view_len * 50)))
        sb.setValue(int(b.view0 * 1000))
        sb.blockSignals(False)
        sb.setVisible(b.total() - b.view_len > 0.01)
        self.zoom_sl.blockSignals(True)
        self.zoom_sl.setValue(round(b.zoom_level() * 100))
        self.zoom_sl.blockSignals(False)

    def _update_time(self):
        d = self.bar.duration
        total = self.project.out_len(d) if d else 0.0
        text = f"{fmt_time(self.bar.pos, True)} / {fmt_time(d, True)}"
        if abs(total - d) > 0.05:
            text += f"  finale {fmt_time(total, True)}"
        if text != self.time_lbl.text():
            self.time_lbl.setText(text)
            self.time_lbl.setToolTip(f"Durée de la vidéo exportée : {fmt_time(total, True)}")

    def _error(self, msg):
        log(f"montage : lecture impossible : {msg}")
        self.say("Aperçu indisponible, l'export reste possible", ms=8000)

    # ---------- format ----------
    mode_key = property(lambda self: self.project.mode)

    def _mode_changed(self, key):
        self.project.mode = key
        if key == "split" and not getattr(self, "_cam_hint_done", False) and self.project.frames == subs.SPLIT \
                and self.preview.src_size:
            self._cam_hint_done = True
            try:
                fr = json.loads(Path(self.path).with_suffix(".camera.json").read_text(encoding="utf-8")).get("cam")
            except (OSError, ValueError):
                fr = None
            if fr:
                self.preview.set_camera_hint(fr)
            else:
                self._find_camera()
        self._apply_mode()
        self._step()

    def _apply_mode(self):
        """Montre le format gardé dans le projet (à l'ouverture, au changement, après Ctrl + Z)."""
        key = self.project.mode
        self.mode.set_value(key)
        self.safe_btn.setVisible(key in ("tiktok", "split"))
        self.show_toggle.blockSignals(True)
        self.show_toggle.setChecked(self.project.show_subs)
        self.show_toggle.blockSignals(False)
        self.show_toggle.knob = 1.0 if self.project.show_subs else 0.0
        self._export_label()
        self.preview.update()

    def _find_camera(self):
        """Pas de place notée (vidéo d'OBS…) : on cherche la caméra dans l'image, en arrière-plan."""
        self.say("Je cherche ta caméra dans la vidéo…", self.mode, ms=15000)
        job = _Job(self)
        self._cam_job = job
        dur = self.bar.duration or (media_duration(self.path) or 0)

        def found(fr):
            if fr:
                self.preview.set_camera_hint(fr)
                self.preview.update()
                self._touched()
                self.say("Caméra trouvée et placée en haut", self.mode)
            else:
                self.say("Caméra pas trouvée : glisse le bord entre les deux images pour régler la hauteur", self.mode)
        job.done.connect(found)
        threading.Thread(target=lambda: job.done.emit(find_camera(self.path, dur)), daemon=True).start()

    # ---------- export ----------
    def _export_label(self, v=None):
        """Le bouton montre l'avancement pendant l'export : on peut fermer la petite fenêtre et continuer."""
        self._export_v = v
        full = "Exporter" if self.width() < 1080 else EXPORT_TEXT.get(self.project.mode, "Exporter")
        self.export_btn.setText(f"Export {int(v * 100)} %" if v is not None else full)

    def _open_dialog(self):
        if self.dialog is None:
            self.dialog = ExportDialog(self, self.cfg)
            self.dialog.start.connect(self._run_export)
            self.dialog.cancel.connect(self._cancel_export)
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()
        return self.dialog

    def start_export(self):
        if self.export is not None:                     # déjà en cours : on remontre l'avancement
            self._open_dialog()
            return
        if not self.bar.duration:
            self.say("La vidéo n'est pas encore chargée", self.export_btn)
            return
        if self.player is not None:
            self.player.pause()
        pr = self.project
        suffix = {"youtube": "YouTube", "tiktok": "TikTok", "split": "TikTok"}.get(pr.mode, "montage")
        w, h = self.preview.out_size() if self.preview.src_size else (0, 0)
        about = " · ".join(x for x in (
            {"tiktok": "TikTok", "split": "TikTok, caméra + jeu", "youtube": "YouTube"}.get(pr.mode, "Format d'origine"),
            f"{w} × {h}" if w else "", fmt_time(pr.out_len(self.bar.duration), True)) if x)
        self._open_dialog().prepare(Path(out_path(self.path, suffix)).stem, str(Path(self.path).parent), about,
                                    bool(pr.words))

    def _run_export(self, opts):
        pr = self.project
        keep = pr.keep_ext(self.bar.duration)
        if pr.mode == "youtube":
            box = "youtube"
        else:
            box = self.preview.box() if self.preview.vertical and self.preview.src_size else None
        cues = bool(pr.show_subs and pr.words)
        ass, overlays = None, []
        if cues or pr.texts:
            w, h = (1920, 1080) if box == "youtube" else (1080, 1920) if box else (self.preview.src_size or (0, 0))
            if w and h:
                ass = subs.to_ass(pr, w, h, subs.qt_measure, keep, with_cues=cues)
                if cues:
                    for png, x, y, size, a, b in subs.emoji_items(pr, w, h, subs.qt_measure):
                        for pa, pb in subs.pieces(a, b, keep):
                            overlays.append((png, x, y, size, pa, pb))
        media_ov = []
        if pr.media:                                  # photos / vidéos par-dessus, en pixels de la vidéo finale
            W, H = (1920, 1080) if box == "youtube" else (1080, 1920) if box else (self.preview.src_size or (0, 0))
            for m in pr.media:
                if not (W and H):
                    break
                mw = float(m.get("w", 0.4)) * W
                mh = mw * float(m.get("aspect", 1.0))
                x, y = float(m.get("x", 0.5)) * W - mw / 2, float(m.get("y", 0.5)) * H - mh / 2
                ps = subs.pieces(m["a"], m["b"], keep)
                for pa, pb in ps:
                    opt = {"h": mh}
                    if m.get("kind") == "video":
                        opt.update(video=True, trim=float(m.get("trim", 0.0)) + pa - ps[0][0])
                    media_ov.append((m["path"], x, y, mw, pa, pb, opt))
        extra = dict(fx=pr.fx, trans=pr.trans, music=pr.music, voice=pr.voice, size=self.preview.src_size)
        self.export = Export(self.path, keep, box, ass, subs.FONTS, overlays=group_overlays(overlays)[:150] + media_ov,
                             extra=copy.deepcopy(extra), dst=opts["dst"], quality=opts["quality"], fps=opts["fps"])
        self._export_info = (pr.out_len(self.bar.duration),
                             subs.to_srt(pr, pr.keep(self.bar.duration)) if opts["srt"] and pr.words else None)
        self.export.progress.connect(self._export_progress)
        self.export.done.connect(self._done)
        self.export.failed.connect(self._export_failed)
        self._export_label(0.0)
        self.export.run()

    def _export_progress(self, v):
        if self.export is not None:
            self._export_label(v)
            self.dialog.progress(v)

    def _done(self, path):
        self.last = path
        self.export = None
        self._export_label()
        recents.add_export(path)
        seconds, srt = self._export_info
        note = ""
        if srt is not None:
            dst = free_path(Path(path).with_suffix(".srt"))
            try:
                Path(dst).write_text(srt, encoding="utf-8-sig")
                note = f"Sous-titres : {Path(dst).name}"
            except OSError as e:
                note = f"Fichier de sous-titres pas enregistré : {e}"
        self.dialog.finished_ok(path, seconds, note)
        if not self.dialog.isVisible():
            self.say("Ta vidéo est prête", self.export_btn, action="Voir la vidéo", fn=lambda: system.open_path(path), ms=10000)
        self.exported.emit(path)

    def _export_failed(self, message):
        if self.export is None:                          # arrêté exprès
            return
        self.export = None
        self._export_label()
        self.dialog.failed(message)
        if not self.dialog.isVisible():
            self.say(f"L'export a échoué : {message}"[:160], self.export_btn, ms=10000)

    def _cancel_export(self):
        if self.export is not None:
            exp, self.export = self.export, None
            exp.cancel()
        self._export_label()
        self.dialog.close()
        self.say("Export arrêté", self.export_btn)

    # ---------- fermeture ----------
    def showEvent(self, e):
        super().showEvent(e)
        system.style_titlebar(int(self.winId()))
        self._fit_tools()

    def busy(self):
        return self.export is not None or self.transcriber is not None

    def _confirm_close(self):
        """Vrai si on peut fermer malgré un travail en cours."""
        if self.export is not None:
            return ask(self, "Export en cours", "Export en cours. Continuer ou annuler ?", "Continuer l'export",
                       "Annuler et fermer")
        return ask(self, "Sous-titres en cours", "Les sous-titres sont en cours de création. Continuer ou annuler ?",
                   "Continuer", "Annuler et fermer")

    def closeEvent(self, e):
        if self.busy() and not self._confirm_close():
            e.ignore()
            return
        if self.export is not None:
            exp, self.export = self.export, None
            exp.cancel()
        if self.transcriber is not None:
            self.transcriber.cancel()
        self.bar.thumbs.stop()
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._save()
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())
            self.extras.stop()
        super().closeEvent(e)
