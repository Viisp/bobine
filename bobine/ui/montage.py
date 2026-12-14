"""Fenêtre « Montage » (ouverte après chaque film) : aperçu, mini timeline avec ciseau, sous-titres automatiques
avec les styles de Tom, format TikTok 9:16, export."""
import copy
import json
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QIcon, QImage, QKeySequence, QPainter, QPainterPath,
                           QPen, QShortcut)
try:                                                  # lecteur de Qt (image + son) ; sans lui, aperçu image par image via ffmpeg
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
except ImportError:
    QMediaPlayer = None
from PySide6.QtWidgets import (QAbstractItemView, QStyledItemDelegate, QFrame, QGridLayout, QHBoxLayout, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QScrollArea, QScrollBar, QSlider, QSpinBox, QStackedWidget,
                               QVBoxLayout, QWidget)

from .. import subs, system
from ..config import ASSETS, log
from ..montage import SPLIT_BORDER, WAVE_RATE, Export, find_camera, wave_peaks, crop_box, region_box, silences, split_heights, video_size
from ..recorder import media_duration, video_frame
from . import icons
from .theme import C
from .widgets import Elided, Progress, Segmented, Select, Toggle, button, label

LOCAL_QSS = f"""
QListWidget {{ background: {C.surface}; border: 1px solid {C.line}; border-radius: 2px; padding: 0; outline: 0; }}
QListWidget QLineEdit {{ background: {C.bg}; border: 1px solid {C.accent}; border-radius: 2px; padding: 0 6px; }}
QSpinBox {{ background: {C.raised}; border: 1px solid {C.line2}; border-radius: 3px; padding: 3px 4px;
    min-height: 20px; }}
QScrollArea {{ background: transparent; }}
QSlider::groove:horizontal {{ height: 4px; background: {C.line2}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {C.accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {C.t1}; width: 8px; margin: -7px 0; border-radius: 2px; }}
"""


def fmt_time(s, tenths=False):
    s = max(0.0, s)
    m, sec = divmod(s, 60)
    return f"{int(m)}:{sec:04.1f}".replace(".", ",") if tenths else f"{int(m)}:{int(sec):02d}"


# ====================================================================== aperçu


def stepper(sp):
    """Champ nombre avec de vrais boutons − et + (les flèches de Qt sont invisibles avec le thème)."""
    sp.setButtonSymbols(QSpinBox.NoButtons)
    sp.setAlignment(Qt.AlignCenter)
    sp.setMinimumWidth(44)
    sp.setMaximumWidth(56)
    out = []
    for txt, step, tip in (("−", -1, "Moins"), ("+", 1, "Plus")):
        b = QPushButton(txt)
        b.setFixedSize(26, 26)
        b.setToolTip(tip)
        b.setAutoRepeat(True)
        b.setCursor(Qt.PointingHandCursor)
        b.setStyleSheet(f"QPushButton {{ min-height:0; padding:0; font-size:15px; border-radius:3px; "
                        f"background:{C.raised}; border:1px solid {C.line2}; color:{C.t1}; }}"
                        f"QPushButton:hover {{ border-color:{C.accent}; }}")
        b.clicked.connect(lambda _=False, d=step: sp.stepBy(d))
        out.append(b)
    return out[0], sp, out[1]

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


class _PhraseDelegate(QStyledItemDelegate):
    """Ligne de la liste des phrases : l'heure à gauche, le texte, un trait fin entre les lignes."""
    TIME_W = 46

    def sizeHint(self, option, index):
        from PySide6.QtCore import QSize
        return QSize(option.rect.width(), 34)

    def paint(self, p, option, index):
        from PySide6.QtWidgets import QStyle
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
        f.setPointSizeF(max(7.0, f.pointSizeF() - 1.5))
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

class Preview(QWidget):
    """Image en cours + sous-titres tels qu'ils sortiront. En mode TikTok, un cadre 9:16 se déplace à la souris.
    Glisser les sous-titres les déplace (pour toute la vidéo)."""
    box_moved = Signal()
    subs_moved = Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumSize(420, 300)
        self.image = QImage()
        self.src_size = None          # taille réelle de la vidéo (pixels)
        self.center = [0.5, 0.5]      # centre du cadre TikTok, en fraction de l'image
        self.tiktok = False
        self.split_on = False         # modèle « Caméra + jeu » : caméra en haut, jeu en bas
        self.split = {"cam": [0.85, 0.82, 3.0], "game": [0.5, 0.5, 1.0], "top": 0.36}
        self.project = None
        self.show_subs = True
        self.t = 0.0
        self._drag = None
        self._sub_rect = QRectF()     # zone des sous-titres affichés, en coordonnées de la fenêtre
        self._cue = None
        self._emoji = {}
        self.apply_all = True
        self.setMouseTracking(True)

    def set_frame(self, img):
        self.image = img
        self.update()

    def _target(self):
        w, h = self.src_size or (self.image.width(), self.image.height())
        if not w or not h:
            return QRectF()
        k = min(self.width() / w, self.height() / h)
        return QRectF((self.width() - w * k) / 2, (self.height() - h * k) / 2, w * k, h * k)

    def box(self):
        """Cadre 9:16 en pixels de la vidéo (x, y, w, h) ; modèle « Caméra + jeu » : les deux cadres et la hauteur."""
        sw, sh = self.src_size
        if self.split_on:
            cam, game = self.split_boxes()
            return {"cam": cam, "game": game, "top": self.split["top"]}
        return crop_box(sw, sh, *self.center)

    def split_boxes(self):
        sw, sh = self.src_size
        th, gh = split_heights(self.split["top"])
        b = SPLIT_BORDER
        return (region_box(sw, sh, 1080 - 2 * b, th - 2 * b, *self.split["cam"]),
                region_box(sw, sh, 1080, gh, *self.split["game"]))

    def set_camera_hint(self, fr):
        """Place de la caméra notée pendant l'enregistrement (fractions x, y, l, h) : cadre caméra posé dessus."""
        if not fr or not self.src_size:
            return
        sw, sh = self.src_size
        th, _ = split_heights(self.split["top"])
        aw, ah = 1080 - 2 * SPLIT_BORDER, th - 2 * SPLIT_BORDER
        cw, ch = fr[2] * sw, fr[3] * sh
        need_w = min(cw, ch * aw / ah)                      # le cadre reste dans la caméra (pas de bout de jeu)
        full = region_box(sw, sh, aw, ah)
        self.split["cam"] = [fr[0] + fr[2] / 2, fr[1] + fr[3] / 2, max(1.0, full[2] / max(1.0, need_w))]

    def _split_rects(self, rect):
        """Rectangles caméra (sans le contour) et jeu dans la vidéo finale affichée."""
        k = rect.height() / 1920
        th, gh = split_heights(self.split["top"])
        b = SPLIT_BORDER * k
        top = QRectF(rect.x(), rect.y(), rect.width(), th * k)
        return top, top.adjusted(b, b, -b, -b), QRectF(rect.x(), rect.y() + th * k, rect.width(), gh * k)

    def _split_frame(self):
        h = self.height() - 8
        w = h * 9 / 16
        if w > self.width() - 8:
            w = self.width() - 8
            h = w * 16 / 9
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def _box_rect(self, t):
        sw, sh = self.src_size
        x, y, w, h = self.box()
        k = t.width() / sw
        return QRectF(t.x() + x * k, t.y() + y * k, w * k, h * k)

    def out_frame(self):
        """(rectangle de la vidéo finale dans la fenêtre, largeur, hauteur de la vidéo finale)."""
        t = self._target()
        if t.isEmpty() or not self.src_size:
            return QRectF(), 0, 0
        if self.split_on:
            return self._split_frame(), 1080, 1920
        if self.tiktok:
            return self._box_rect(t), 1080, 1920
        return t, self.src_size[0], self.src_size[1]

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#000000"))
        t = self._target()
        if self.split_on and self.src_size:
            self._paint_split(p)
        elif not self.image.isNull() and not t.isEmpty():
            img = self.image
            look = self.project.look_at(self.t) if self.project else None
            if look == "bw":
                img = img.convertToFormat(QImage.Format_Grayscale8)
            z, cx, cy = self.project.zoom_at(self.t) if self.project else (1.0, 0.5, 0.5)
            if z > 1.001:                              # zoom : on montre la partie agrandie, comme à l'export
                iw, ih = img.width(), img.height()
                w, h = iw / z, ih / z
                x = min(max(cx * iw - w / 2, 0), iw - w)
                y = min(max(cy * ih - h / 2, 0), ih - h)
                p.drawImage(t, img, QRectF(x, y, w, h))
            else:
                p.drawImage(t, img)
            tint = {"warm": QColor(255, 140, 40, 38), "cold": QColor(60, 140, 255, 38), "dark": QColor(0, 0, 0, 60),
                    "bright": QColor(255, 255, 255, 30), "vintage": QColor(200, 150, 80, 50)}.get(look)
            if tint is not None:
                p.fillRect(t, tint)
        if self.tiktok and not self.split_on and self.src_size and not t.isEmpty():
            r = self._box_rect(t)
            shade = QPainterPath()
            shade.addRect(t)
            inner = QPainterPath()
            inner.addRect(r)
            p.fillPath(shade.subtracted(inner), QColor(0, 0, 0, 160))
            p.setPen(QPen(QColor(C.accent), 2))
            p.drawRect(r.adjusted(1, 1, -1, -1))
        self._sub_rect = QRectF()
        if self.show_subs and self.project and self.project.words:
            self._paint_subs(p)
        if self.project and self.project.media:
            self._paint_media(p)
        if self.project and self.project.texts:
            self._paint_texts(p)

    def _media_image(self, m):
        """Image d'une photo, ou première image d'une vidéo (gardée en mémoire)."""
        cache = self.__dict__.setdefault("_media_cache", {})
        key = (m["path"], m.get("trim", 0.0))
        if key not in cache:
            if m.get("kind") == "video":
                data = video_frame(m["path"], float(m.get("trim", 0.0)))
                cache[key] = QImage.fromData(data) if data else QImage()
            else:
                cache[key] = QImage(m["path"])
        return cache[key]

    def _paint_media(self, p):
        """Photos et vidéos posées par-dessus (une vidéo est montrée par sa première image)."""
        r, _w, _h = self.out_frame()
        if r.isEmpty():
            return
        for m in self.project.media:
            if not (m["a"] <= self.t <= m["b"]):
                continue
            img = self._media_image(m)
            mw = float(m.get("w", 0.4)) * r.width()
            mh = mw * float(m.get("aspect", 1.0))
            box = QRectF(r.x() + float(m.get("x", 0.5)) * r.width() - mw / 2,
                         r.y() + float(m.get("y", 0.5)) * r.height() - mh / 2, mw, mh)
            if img.isNull():
                p.fillRect(box, QColor(255, 255, 255, 40))
            else:
                p.drawImage(box, img)

    def _paint_texts(self, p):
        """Textes libres visibles à ce moment, à leur place dans la vidéo finale (contour noir, comme à l'export)."""
        r, w, h = self.out_frame()
        if r.isEmpty():
            return
        for tx in self.project.texts:
            if not (tx["a"] <= self.t <= tx["b"]) or not str(tx.get("text", "")).strip():
                continue
            f = QFont(subs.FONT_SET.get(tx.get("font") or "montserrat", subs.FONT_SET["montserrat"])["files"][
                next(iter(subs.FONT_SET.get(tx.get("font") or "montserrat", subs.FONT_SET["montserrat"])["files"]))][1])
            f.setPixelSize(max(6, int(float(tx.get("size", 1.0)) * h * 0.055 * r.height() / h)))
            path = QPainterPath()
            lines = str(tx["text"]).split("\n")
            fm = QFontMetricsF(f)
            cx, cy = r.x() + float(tx.get("x", 0.5)) * r.width(), r.y() + float(tx.get("y", 0.2)) * r.height()
            top = cy - fm.height() * len(lines) / 2
            for n, line in enumerate(lines):
                path.addText(QPointF(cx - fm.horizontalAdvance(line) / 2, top + fm.ascent() + n * fm.height()), f, line)
            if tx.get("box"):
                p.fillRect(path.boundingRect().adjusted(-f.pixelSize() * 0.25, -f.pixelSize() * 0.2,
                                                        f.pixelSize() * 0.25, f.pixelSize() * 0.2), QColor(0, 0, 0, 170))
            else:
                p.strokePath(path, QPen(QColor(0, 0, 0), max(1.0, f.pixelSize() * 0.12), Qt.SolidLine, Qt.RoundCap,
                                        Qt.RoundJoin))
            p.fillPath(path, QColor(tx.get("color", "#FFFFFF")))

    def _paint_split(self, p):
        rect = self._split_frame()
        top, cam_r, game_r = self._split_rects(rect)
        p.fillRect(top, QColor("#ffffff"))
        if not self.image.isNull():
            sw, sh = self.src_size
            kx, ky = self.image.width() / sw, self.image.height() / sh
            for (x, y, w, h), r in zip(self.split_boxes(), (cam_r, game_r)):
                p.drawImage(r, self.image, QRectF(x * kx, y * ky, w * kx, h * ky))

    def _split_zone(self, pos):
        rect = self._split_frame()
        if not rect.contains(pos):
            return None
        top, _, game_r = self._split_rects(rect)
        if abs(pos.y() - game_r.top()) < 7:
            return "top"
        return "cam" if pos.y() < game_r.top() else "game"

    def wheelEvent(self, e):
        if not (self.split_on and self.src_size):
            return super().wheelEvent(e)
        # caméra et jeu se cadrent tout seuls (place de la caméra notée à l'enregistrement) : plus de zoom à la main (Tom)

    def _paint_subs(self, p):
        rect, W, H = self.out_frame()
        if rect.isEmpty():
            return
        pr = self.project
        cue = next((c for c in pr.cues() if c.start <= self.t < c.end), None)
        if cue is None or pr.is_removed(self.t):
            return
        placed, em, box = subs.layout(pr, cue, W, H, subs.qt_measure)
        self._cue = cue
        view = pr.cue_view(cue)
        st = view.st()
        k = rect.width() / W
        p.save()
        p.setClipRect(rect)
        p.translate(rect.x(), rect.y())
        p.scale(k, k)
        mode = st["mode"]
        act = subs.active_word(cue, pr.words, self.t)
        scale = subs.scale_for(W, H) * view.size
        if mode == "documentary":
            r, g, b, a = st["box"]
            p.fillRect(QRectF(*box), QColor(r, g, b, int(a * 255)))
        if st.get("bg") and mode != "documentary":
            p.fillRect(QRectF(*box), QColor(st["bg"]))
        if mode == "one-word":
            placed = [placed[act]] if act < len(placed) else placed
            act = 0
        font = QFont(subs.qt_font((st["font"], st["weight"])))
        if st.get("spacing"):
            font.setLetterSpacing(QFont.AbsoluteSpacing, st["spacing"] * subs.scale_for(W, H) * 100 / em)
        text_c, out_c = QColor(st["text"]), QColor(st["outline"])
        key = QColor(st["key"]) if st.get("key") else None
        stroke = st["stroke"] * scale
        cap = subs.cap_of(st["font"])
        for j, w in enumerate(placed):
            if mode == "reveal" and j > act and not st.get("upcoming"):
                continue
            if mode == "underlined" and j == act:
                p.fillRect(QRectF(w.x, w.base + em * 0.12, w.w, st["bar"] * scale), QColor(st["accent"]))
            if mode == "box" and j == act:
                padx, pady = em * 0.1, em * 0.08
                p.fillRect(QRectF(w.x - padx, w.base - em * cap - pady, w.w + 2 * padx, em * cap + 2 * pady + em * 0.06),
                           QColor(st["accent"]))
            if st.get("underline"):
                p.fillRect(QRectF(w.x, w.base + em * 0.1, w.w, em * 0.07), text_c)
            color = QColor(text_c)
            if key is not None and j != act and subs.is_key(pr.words[w.i].t):
                color = QColor(key)
            if j == act and (mode in ("karaoke", "pop") or (mode == "reveal" and st["accent"].upper() != "#FFFFFF")):
                color = QColor(st["accent"])
            if mode == "box" and j == act:
                color = QColor(st.get("ink") or st["text"])
            if mode == "underlined" and j > act:
                color.setAlphaF(st["upcoming"])
            if mode == "reveal" and j > act:
                color.setAlphaF(st["upcoming"])
            path = QPainterPath()
            path.addText(QPointF(0, 0), font, w.text)
            u = 100 / em                                   # 1 pixel de la vidéo, en unités du tracé
            p.save()
            if st.get("tilt") and mode == "pop" and j == act:
                c = QPointF(w.x + w.w / 2, w.base - em * cap / 2)
                p.translate(c)
                p.rotate(3)
                p.translate(-c)
            p.translate(w.x, w.base)
            p.scale(em / 100, em / 100)
            if st.get("italic"):
                p.shear(-0.21, 0)
            if (mode in ("one-word", "box") and not (mode == "box" and j == act)) or (mode == "reveal" and st.get("shadow")):
                p.fillPath(path.translated(em * 0.05 * u, em * 0.05 * u), QColor(0, 0, 0, int(150 * color.alphaF())))
            if mode == "neon":
                glow = QColor(st["accent"])
                for width, alpha in ((em * 0.5, 40), (em * 0.3, 70), (em * 0.12, 160)) if j == act else ((em * 0.08, 110),):
                    glow.setAlpha(alpha)
                    p.strokePath(path, QPen(glow, width * u, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                if j != act:
                    color.setAlpha(210)
            elif st.get("glow") and not stroke:               # ombre douce (approchée du flou de l'export)
                for width, alpha in ((em * 0.22, 35), (em * 0.13, 55), (em * 0.06, 80)):
                    p.strokePath(path.translated(em * 0.02 * u, em * 0.03 * u),
                                 QPen(QColor(0, 0, 0, int(alpha * color.alphaF())), width * u, Qt.SolidLine,
                                      Qt.RoundCap, Qt.RoundJoin))
            elif stroke:
                oc = QColor(out_c)
                oc.setAlpha(color.alpha())
                p.strokePath(path, QPen(oc, stroke * u, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.fillPath(path, color)
            p.restore()
        for png, x, y, size, a, b in subs.emoji_items(pr, W, H, subs.qt_measure):
            if a <= self.t < b:
                img = self._emoji.get(png)
                if img is None:
                    img = self._emoji[png] = QImage(png)
                p.drawImage(QRectF(x, y, size, size), img)
        p.restore()
        bx, by, bw, bh = box
        self._sub_rect = QRectF(rect.x() + bx * k, rect.y() + by * k, bw * k, bh * k).adjusted(-8, -8, 8, 8)
        if self.underMouse() and not self._drag:
            p.setPen(QPen(QColor(255, 255, 255, 110), 1, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(self._sub_rect)

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        if self._sub_rect.contains(e.position()):
            rect, W, H = self.out_frame()
            view = self.project.cue_view(self._cue)
            pos = view.pos or subs.default_pos(view.st(), W, H)
            self._drag = ("subs", e.position(), list(pos), self._cue)
            self.setCursor(Qt.ClosedHandCursor)
        elif self.split_on and self.src_size:
            zone = self._split_zone(e.position())
            if zone == "top":
                self._drag = ("top", e.position(), self.split["top"])
        elif self.tiktok and self.src_size:
            self._drag = ("box", e.position(), list(self.center))
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if not self._drag:
            over = self._sub_rect.contains(e.position())
            if self.split_on and not over:
                zone = self._split_zone(e.position())
                self.setCursor(Qt.SizeVerCursor if zone == "top" else Qt.ArrowCursor)
                self.update()
                return
            self.setCursor(Qt.OpenHandCursor if over or self.tiktok else Qt.ArrowCursor)
            self.setToolTip("Glisse pour déplacer les sous-titres" if over else "")
            self.update()
            return
        kind, start, c0 = self._drag[:3]
        d = e.position() - start
        if kind == "subs":
            rect, W, H = self.out_frame()
            pos = [min(0.95, max(0.05, c0[0] + d.x() / rect.width())),
                   min(0.97, max(0.03, c0[1] + d.y() / rect.height()))]
            if abs(pos[0] - 0.5) < 0.015:                     # aimant : bien centré
                pos[0] = 0.5
            if self.apply_all:
                self.project.set_all("pos", pos)
            else:
                self.project.set_cue(self._drag[3], "pos", pos)
            self.update()
            self.subs_moved.emit()
            return
        if kind == "top":
            self.split["top"] = min(0.6, max(0.2, c0 + d.y() / self._split_frame().height()))
            self.update()
            self.box_moved.emit()
            return
        if kind in ("cam", "game"):
            rect = self._split_frame()
            _, cam_r, game_r = self._split_rects(rect)
            r = cam_r if kind == "cam" else game_r
            sw, sh = self.src_size
            x, y, w, h = self.split_boxes()[0 if kind == "cam" else 1]
            k = w / max(1.0, r.width())                    # pixels de la vidéo par pixel affiché
            # on attrape l'image : la souris vers la droite fait glisser l'image vers la droite
            c = [c0[0] - d.x() * k / sw, c0[1] - d.y() * k / sh, c0[2]]
            self.split[kind] = c
            x, y, w, h = self.split_boxes()[0 if kind == "cam" else 1]
            self.split[kind] = [(x + w / 2) / sw, (y + h / 2) / sh, c0[2]]     # bloqué au bord : pas de zone morte
            self._drag = (kind, e.position(), list(self.split[kind]))
            self.update()
            self.box_moved.emit()
            return
        t = self._target()
        self.center = [min(1.0, max(0.0, c0[0] + d.x() / t.width())), min(1.0, max(0.0, c0[1] + d.y() / t.height()))]
        # recentrer la valeur sur la position réelle du cadre (bloqué au bord) : pas de « zone morte » au retour
        sw, sh = self.src_size
        x, y, w, h = self.box()
        self.center = [(x + w / 2) / sw, (y + h / 2) / sh]
        self._drag = (kind, e.position(), list(self.center))
        self.update()
        self.box_moved.emit()

    def mouseReleaseEvent(self, e):
        self._drag = None
        self.setCursor(Qt.OpenHandCursor if self.tiktok else Qt.ArrowCursor)

    def leaveEvent(self, e):
        self.update()

    def set_split(self, on):
        self.split_on = on
        self.tiktok = False
        self.update()

    def set_tiktok(self, on):
        self.split_on = False
        self.tiktok = on
        self.setCursor(Qt.OpenHandCursor if on else Qt.ArrowCursor)
        self.update()


# ====================================================================== mini timeline
class Timeline(QWidget):
    """Deux pistes : la vidéo (morceaux séparés par le ciseau, morceaux enlevés hachurés) et les sous-titres
    (blocs à glisser, bords à étirer). Molette : avancer ; Ctrl + molette : zoom."""
    seek = Signal(float)
    changed = Signal()            # sous-titres déplacés ou étirés
    selected = Signal(int)        # phrase choisie (indice), -1 = aucune
    seg_selected = Signal()
    cuts_changed = Signal()       # trait de coupe déplacé
    item_selected = Signal(str, int)   # musique / effet / texte choisi ("", -1 = aucun)
    items_changed = Signal()           # musique / effet / texte déplacé ou étiré
    RULER, TRACK_V, TRACK_S, GAP, PAD = 18, 34, 34, 6, 8
    TRACK_E, TRACK_T, TRACK_P, TRACK_M = 22, 22, 24, 30
    waves_ready = Signal()
    view_changed = Signal()            # partie visible changée (zoom, défilement)

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(self.RULER + self.TRACK_V + self.TRACK_E + self.TRACK_S + self.TRACK_T + self.TRACK_P
                            + self.TRACK_M + 6 * self.GAP + 6)
        self.sel_item = ("", -1)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.ClickFocus)
        self.duration = 0.0
        self.pos = 0.0
        self.project = None
        self.cues = []
        self.sel_cue = -1
        self.sel_seg = None
        self.view0, self.view_len = 0.0, 0.0
        self._drag = None
        self.src_path = None
        self.waves = {}                    # fichier -> onde (None = en calcul ou pas de son)
        self.waves_ready.connect(self.update)

    def wave(self, path):
        """Onde du son d'un fichier, calculée une fois en arrière-plan."""
        path = str(path)
        if path not in self.waves:
            self.waves[path] = None

            def work():
                self.waves[path] = wave_peaks(path)
                self.waves_ready.emit()
            threading.Thread(target=work, daemon=True).start()
        return self.waves[path]

    def _draw_wave(self, p, r, peaks, src_t, color):
        """Onde dans le rectangle r : src_t(x) donne le moment du fichier pour la colonne x (None = rien)."""
        if peaks is None or r.width() < 2:
            return
        p.setPen(QPen(color, 1))
        mid, half = r.center().y(), r.height() / 2 - 2
        x, x1 = max(r.left(), 0.0), min(r.right(), float(self.width()))
        while x < x1:
            t = src_t(x)
            if t is not None:
                i = int(t * WAVE_RATE)
                if 0 <= i < len(peaks):
                    h = max(0.5, peaks[i] / 255 * half)
                    p.drawLine(QPointF(x, mid - h), QPointF(x, mid + h))
            x += 2

    def set_duration(self, d):
        self.duration = max(0.0, d)
        self.view0, self.view_len = 0.0, min(self.duration, 60.0) or self.duration
        self.update()
        self.view_changed.emit()

    def set_pos(self, t, follow=False):
        self.pos = t
        if follow and self.view_len and not (self.view0 <= t <= self.view0 + self.view_len):
            self.view0 = min(max(0.0, t - self.view_len * 0.1), max(0.0, self.duration - self.view_len))
            self.view_changed.emit()
        self.update()

    # coordonnées
    def _x(self, t):
        return self.PAD + (self.width() - 2 * self.PAD) * ((t - self.view0) / self.view_len if self.view_len else 0)

    def _t(self, x):
        v = self.view0 + (x - self.PAD) / max(1, self.width() - 2 * self.PAD) * self.view_len
        return min(self.duration, max(0.0, v))

    def _all_rows(self):
        """Pistes de haut en bas : vidéo, effets, sous-titres, textes, musique."""
        out, y = {}, self.RULER + self.GAP
        for key, hgt in (("v", self.TRACK_V), ("e", self.TRACK_E), ("s", self.TRACK_S), ("t", self.TRACK_T), ("p", self.TRACK_P),
                         ("m", self.TRACK_M)):
            out[key] = QRectF(self.PAD, y, self.width() - 2 * self.PAD, hgt)
            y += hgt + self.GAP
        return out

    def _rows(self):
        r = self._all_rows()
        return r["v"], r["s"]

    def _items(self):
        """Blocs des pistes effets / textes / musique : (genre, indice, début, fin, piste, texte) en temps d'origine."""
        if not self.project or not self.duration:
            return []
        pr, d, out = self.project, self.duration, []
        for i, f in enumerate(pr.fx):
            if f["kind"] == "zoom":
                name = f"Zoom ×{float(f['scale']):.1f}"
            elif f["kind"] == "speed":
                name = f"Vitesse ×{float(f['rate']):g}"
            else:
                name = subs.LOOKS.get(f.get("look"), ("Effet",))[0]
            out.append(("fx", i, f["a"], f["b"], "e", name))
        for i, t in enumerate(pr.texts):
            out.append(("text", i, t["a"], t["b"], "t", str(t.get("text", "")).replace("\n", " ")))
        for i, m in enumerate(pr.media):
            out.append(("media", i, m["a"], m["b"], "p", Path(m["path"]).stem))
        for i, m in enumerate(pr.music):
            a = pr.to_src(float(m["at"]), d)
            b = pr.to_src(float(m["at"]) + float(m["len"]), d)
            out.append(("music", i, a, max(a + 0.05, b), "m", Path(m["path"]).stem))
        return out

    def _item_at(self, pos):
        rows = self._all_rows()
        for kind, i, a, b, row, _n in self._items():
            if not rows[row].adjusted(0, -2, 0, 2).contains(pos):
                continue
            x0, x1 = self._x(a), self._x(b)
            if x0 - 4 <= pos.x() <= x1 + 4:
                edge = "l" if abs(pos.x() - x0) <= 6 else "r" if abs(pos.x() - x1) <= 6 else "m"
                return kind, i, edge
        return None

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rv, rs = self._rows()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C.surface))
        for r_ in self._all_rows().values():
            p.drawRoundedRect(r_, 3, 3)
        if not self.duration:
            return
        p.setClipRect(QRectF(self.PAD, 0, self.width() - 2 * self.PAD, self.height()))
        # règle
        step = next(s for s in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1e9) if self.view_len / s <= 12)
        p.setPen(QColor(C.t3))
        f = p.font()
        f.setPixelSize(10)
        p.setFont(f)
        t = (int(self.view0 / step)) * step
        while t <= self.view0 + self.view_len:
            x = self._x(t)
            p.drawLine(QPointF(x, self.RULER - 5), QPointF(x, self.RULER))
            p.drawText(QPointF(x + 3, self.RULER - 6), fmt_time(t))
            t += step
        # piste vidéo
        if self.project:
            for a, b, removed in self.project.segments(self.duration):
                r = QRectF(self._x(a) + 1, rv.y() + 2, self._x(b) - self._x(a) - 2, rv.height() - 4)
                if removed:
                    p.setPen(Qt.NoPen)
                    p.setBrush(QBrush(QColor(C.line2), Qt.BDiagPattern))
                    p.drawRoundedRect(r, 2, 2)
                else:
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(242, 84, 45, 70))
                    p.drawRoundedRect(r, 2, 2)
                if self.sel_seg and abs(self.sel_seg[0] - a) < 1e-6 and abs(self.sel_seg[1] - b) < 1e-6:
                    p.setPen(QPen(QColor(C.accent), 2))
                    p.setBrush(Qt.NoBrush)
                    p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 2, 2)
            if self.src_path:
                pk = self.wave(self.src_path)
                kept = [(a, b) for a, b, removed in self.project.segments(self.duration) if not removed]

                def vt(x):
                    t = self._t(x)
                    return t if any(a <= t < b for a, b in kept) else None
                lo = QRectF(rv.x(), rv.y() + rv.height() * 0.35, rv.width(), rv.height() * 0.62)
                self._draw_wave(p, lo, pk, vt, QColor(255, 255, 255, 70))
            p.setPen(QPen(QColor(C.t1), 2))
            for s in self.project.splits:
                x = self._x(s)
                p.drawLine(QPointF(x, rv.y()), QPointF(x, rv.bottom()))
        # piste sous-titres
        f.setPixelSize(11)
        p.setFont(f)
        for n, c in enumerate(self.cues):
            r = QRectF(self._x(c.start), rs.y() + 3, max(3.0, self._x(c.end) - self._x(c.start) - 1), rs.height() - 6)
            if r.right() < 0 or r.left() > self.width():
                continue
            p.setPen(QPen(QColor(C.accent), 1.5) if n == self.sel_cue else Qt.NoPen)
            p.setBrush(QColor(C.hover) if n != self.sel_cue else QColor(C.raised))
            p.drawRoundedRect(r, 2, 2)
            if r.width() > 18:
                text = " ".join(self.project.words[i].t for i in c.words)
                p.setPen(QColor(C.t1))
                p.drawText(r.adjusted(5, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft,
                           p.fontMetrics().elidedText(text, Qt.ElideRight, int(r.width() - 9)))
        # pistes effets, textes, musique
        rows = self._all_rows()
        colors = {"fx": QColor(124, 58, 237, 150), "text": QColor(56, 189, 248, 120), "music": QColor(34, 197, 94, 120),
                  "media": QColor(245, 158, 11, 130)}
        f.setPixelSize(10)
        p.setFont(f)
        for kind, i, a, b, row, name in self._items():
            rr = rows[row]
            r = QRectF(self._x(a), rr.y() + 2, max(3.0, self._x(b) - self._x(a) - 1), rr.height() - 4)
            sel = self.sel_item == (kind, i)
            p.setPen(QPen(QColor(C.accent), 1.5) if sel else Qt.NoPen)
            p.setBrush(colors[kind])
            p.drawRoundedRect(r, 2, 2)
            if kind == "music" and self.project:
                m, d = self.project.music[i], self.duration

                def mt(x, m=m, d=d):
                    o = self.project.to_out(self._t(x), d) - float(m["at"])
                    return o + float(m.get("trim", 0.0)) if 0 <= o <= float(m["len"]) else None
                self._draw_wave(p, r.adjusted(0, 1, 0, -1), self.wave(m["path"]), mt, QColor(255, 255, 255, 90))
            if r.width() > 16:
                p.setPen(QColor(C.t1))
                p.drawText(r.adjusted(5, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft,
                           p.fontMetrics().elidedText(name, Qt.ElideRight, int(r.width() - 9)))
        if self.project:                           # transitions : losange sur le trait de coupe
            rv = rows["v"]
            for k, kind in self.project.trans.items():
                x = self._x(float(k))
                d = QPainterPath()
                d.moveTo(x, rv.y() - 1)
                d.lineTo(x + 5, rv.y() + 5)
                d.lineTo(x, rv.y() + 11)
                d.lineTo(x - 5, rv.y() + 5)
                d.closeSubpath()
                p.fillPath(d, QColor(C.accent))
        # tête de lecture
        x = self._x(self.pos)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C.t1))
        p.drawRoundedRect(QRectF(x - 1.5, 2, 3, self.height() - 4), 1.5, 1.5)

    def _cue_at(self, pos):
        rv, rs = self._rows()
        if not rs.adjusted(0, -2, 0, 2).contains(pos):
            return -1, None
        for n, c in enumerate(self.cues):
            x0, x1 = self._x(c.start), self._x(c.end)
            if x0 - 5 <= pos.x() <= x1 + 5:
                edge = "l" if abs(pos.x() - x0) <= 6 else "r" if abs(pos.x() - x1) <= 6 else "m"
                return n, edge
        return -1, None

    def _split_at(self, pos):
        """Trait de coupe sous la souris (piste vidéo), ou None."""
        rv, _rs = self._rows()
        if not self.project or not rv.adjusted(0, -2, 0, 2).contains(pos):
            return None
        near = [(abs(self._x(t) - pos.x()), t) for t in self.project.splits]
        near = [x for x in near if x[0] <= 5]
        return min(near)[1] if near else None

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton or not self.duration:
            return
        pos = e.position()
        rv, rs = self._rows()
        cut = self._split_at(pos)
        if cut is not None:
            self._drag = ("split", cut)
            return
        hit = self._item_at(pos)
        if hit:
            kind, i, edge = hit
            self.sel_item = (kind, i)
            self.item_selected.emit(kind, i)
            item = {"fx": self.project.fx, "text": self.project.texts, "music": self.project.music, "media": self.project.media}[kind][i]
            self._drag = ("item", kind, i, edge, pos.x(), dict(item))
            self.update()
            return
        if self.sel_item[0]:
            self.sel_item = ("", -1)
            self.item_selected.emit("", -1)
        n, edge = self._cue_at(pos)
        if n >= 0:
            c = self.cues[n]
            self.sel_cue = n
            self.selected.emit(n)
            self._drag = ("cue", edge, pos.x(), copy.deepcopy(self.project.words), list(c.words), c.start, c.end)
            self.update()
            return
        if rv.contains(pos) and self.project:
            t = self._t(pos.x())
            for a, b, _r in self.project.segments(self.duration):
                if a <= t < b:
                    self.sel_seg = (a, b)
                    self.seg_selected.emit()
            self._drag = ("seek",)
            self.seek.emit(t)
            self.update()
            return
        self._drag = ("seek",)
        self.seek.emit(self._t(pos.x()))

    def mouseMoveEvent(self, e):
        pos = e.position()
        if not self._drag:
            n, edge = self._cue_at(pos)
            hit = self._item_at(pos)
            if hit:
                edge = hit[2]
            self.setCursor(Qt.SizeHorCursor if edge in ("l", "r") or self._split_at(pos) is not None
                           else Qt.OpenHandCursor if edge == "m" else Qt.PointingHandCursor)
            return
        if self._drag[0] == "seek":
            self.seek.emit(self._t(pos.x()))
            return
        if self._drag[0] == "item":
            self._drag_item(pos)
            return
        if self._drag[0] == "split":
            cur = self._drag[1]
            others = [t for t in self.project.splits if abs(t - cur) > 1e-6]
            lo = max([0.0] + [t for t in others if t < cur]) + 0.1
            hi = min([self.duration] + [t for t in others if t > cur]) - 0.1
            new = round(min(max(self._t(pos.x()), lo), hi), 3)
            if lo < hi and abs(new - cur) > 1e-6:
                self.project.move_split(cur, new)
                self._drag = ("split", new)
                self.sel_seg = None
                self.seek.emit(new)
                self.cuts_changed.emit()
            return
        _k, edge, x0, snap, idx, a, b = self._drag
        dt = (pos.x() - x0) / max(1, self.width() - 2 * self.PAD) * self.view_len
        self.project.words = copy.deepcopy(snap)
        cue = subs.Cue(idx, a, b)
        if edge == "m":
            self.project.shift(cue, dt, 0.0, self.duration)
        elif edge == "l":
            self.project.retime(cue, min(max(0.0, a + dt), b - 0.1), b)
        else:
            self.project.retime(cue, a, max(min(self.duration, b + dt), a + 0.1))
        self.changed.emit()

    def mouseReleaseEvent(self, e):
        if self._drag and self._drag[0] == "item":
            self.items_changed.emit()
        was_cue = bool(self._drag and self._drag[0] == "cue")
        if self._drag and self._drag[0] == "split":
            self.seg_selected.emit()
        self._drag = None
        if was_cue:
            self.changed.emit()

    def _drag_item(self, pos):
        _k, kind, i, edge, x0, snap = self._drag
        dt = (pos.x() - x0) / max(1, self.width() - 2 * self.PAD) * self.view_len
        pr, d = self.project, self.duration
        if kind in ("fx", "text", "media"):
            item = {"fx": pr.fx, "text": pr.texts, "media": pr.media}[kind][i]
            a, b = snap["a"], snap["b"]
            if edge == "m":
                dt = min(max(dt, -a), d - b)
                item["a"], item["b"] = round(a + dt, 3), round(b + dt, 3)
            elif edge == "l":
                item["a"] = round(min(max(0.0, a + dt), b - 0.2), 3)
            else:
                item["b"] = round(max(min(d, b + dt), a + 0.2), 3)
        else:
            m = pr.music[i]
            at, ln, trim = float(snap["at"]), float(snap["len"]), float(snap.get("trim", 0))
            flen = float(snap.get("file_len") or 1e9)
            total = pr.out_len(d)
            src_a = pr.to_src(at, d)
            if edge == "m":
                m["at"] = round(min(max(0.0, pr.to_out(src_a + dt, d)), max(0.0, total - 0.2)), 3)
            elif edge == "r":
                end = pr.to_out(pr.to_src(at + ln, d) + dt, d)
                m["len"] = round(min(max(0.3, end - at), flen - trim), 3)
            else:
                new_at = min(max(0.0, pr.to_out(src_a + dt, d)), at + ln - 0.3)
                delta = new_at - at
                if trim + delta < 0:
                    delta = -trim
                    new_at = at + delta
                m["at"], m["trim"], m["len"] = round(new_at, 3), round(trim + delta, 3), round(ln - delta, 3)
        self.update()

    def mouseDoubleClickEvent(self, e):
        n, _ = self._cue_at(e.position())
        if n >= 0:
            self.selected.emit(-2 - n)         # double-clic : corriger le texte (voir MontageWindow._cue_clicked)

    def wheelEvent(self, e):
        if not self.duration:
            return
        d = e.angleDelta().y() / 120
        if e.modifiers() & Qt.ControlModifier:
            t = self._t(e.position().x())
            self.view_len = min(self.duration, max(3.0, self.view_len * (0.8 ** d)))
            self.view0 = t - (e.position().x() - self.PAD) / max(1, self.width() - 2 * self.PAD) * self.view_len
        else:
            self.view0 -= d * self.view_len * 0.15
        self.view0 = min(max(0.0, self.view0), max(0.0, self.duration - self.view_len))
        self.update()
        self.view_changed.emit()

    def scroll_to(self, t0):
        self.view0 = min(max(0.0, t0), max(0.0, self.duration - self.view_len))
        self.update()


# ====================================================================== petits réglages du panneau Texte
TOG_QSS = f"""
QPushButton#tog {{ background: {C.raised}; border: 1px solid {C.line2}; border-radius: 3px; min-height: 28px;
    min-width: 34px; padding: 0 8px; color: {C.t1}; font-weight: 600; }}
QPushButton#tog:hover {{ background: {C.hover}; }}
QPushButton#tog:checked {{ border: 1px solid {C.accent}; color: {C.accent}; background: {C.surface}; }}
"""

PALETTE = ["#FFFFFF", "#D4D4D4", "#737373", "#111111", "#FFE14D", "#FFE600", "#FF9F0A", "#F2542D", "#FF3B30",
           "#F472B6", "#C084FC", "#7C3AED", "#38BDF8", "#22D3EE", "#0A84FF", "#4ADE80", "#22C55E", "#C6F135"]


def tog(text, tip):
    b = QPushButton(text)
    b.setObjectName("tog")
    b.setCheckable(True)
    b.setCursor(Qt.PointingHandCursor)
    b.setToolTip(tip)
    return b


class ColorChip(QPushButton):
    """Carré de couleur (vide = barré : aucune couleur)."""

    def __init__(self, tip, size=28):
        super().__init__()
        self.setFixedSize(size, size)
        self.setStyleSheet("QPushButton { min-height: 0px; min-width: 0px; padding: 0px; border: 0px; }")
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
        p.setPen(QPen(QColor(C.t1 if self.underMouse() else C.line2), 1))
        p.setBrush(QColor(self.color) if self.color else QColor(C.raised))
        p.drawRoundedRect(r, 3, 3)
        if not self.color:
            p.setPen(QPen(QColor(C.t3), 1.5))
            p.drawLine(r.bottomLeft() + QPointF(5, -5), r.topRight() + QPointF(-5, 5))


def color_btn(tip):
    return ColorChip(tip)


class ColorPopup(QFrame):
    """Choix de couleur moderne : pastilles + code couleur (remplace la boîte de Windows)."""
    chosen = Signal(str)

    def __init__(self, title, current, parent):
        super().__init__(parent, Qt.Popup)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setObjectName("pop")
        self.setStyleSheet(f"QFrame#pop {{ background: {C.surface}; border: 1px solid {C.line2}; border-radius: 4px; }}"
                           f"QLineEdit {{ background: {C.bg}; border: 1px solid {C.line2}; border-radius: 3px;"
                           f" padding: 4px 6px; font-family: Consolas; }}")
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 12)
        v.setSpacing(8)
        v.addWidget(label(title, "muted"))
        grid = QGridLayout()
        grid.setSpacing(6)
        for n, c in enumerate(PALETTE):
            chip = ColorChip(c, 26)
            chip.set_color(c)
            chip.clicked.connect(lambda _=False, col=c: self._pick(col))
            grid.addWidget(chip, n // 6, n % 6)
        v.addLayout(grid)
        h = QHBoxLayout()
        self.prev = ColorChip("", 26)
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


# ====================================================================== fenêtre
class _Job(QObject):
    """Résultat d'un calcul fait hors du fil principal (ex. recherche des blancs)."""
    done = Signal(object)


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
        self.project = subs.Project.load(path) or subs.Project()
        self.setWindowTitle(f"Montage · {Path(path).name}")
        self.setWindowIcon(QIcon(str(ASSETS / "app.ico")))
        self.setObjectName("root")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(f"QWidget#root {{ background: {C.bg}; }}" + LOCAL_QSS + TOG_QSS)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.resize(1200, 800)
        self.setMinimumSize(900, 620)
        self._save_timer = QTimer(self, singleShot=True, interval=700)
        self._save_timer.timeout.connect(self._save)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label("Montage", "h1"))
        head.addStretch()
        other = button("Ouvrir une vidéo", "secondary", compact=True, icon="folder")
        other.setToolTip("Monter une autre vidéo de ton PC")
        other.clicked.connect(self._open_other)
        head.addWidget(other)
        self.mode = Segmented([("full", "Original"), ("tiktok", "TikTok 9:16"), ("split", "Caméra + jeu"),
                               ("youtube", "YouTube 16:9")], "full")
        self.mode.setToolTip("Caméra + jeu : vidéo verticale avec ta caméra en haut (avec contour) et le jeu en bas")
        self.mode_key = "full"
        self.mode.changed.connect(self._mode_changed)
        head.addWidget(self.mode)
        lay.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(14)
        self.preview = Preview()
        self.preview.project = self.project
        self.preview.subs_moved.connect(self._touched)
        body.addWidget(self.preview, 1)
        self.side_stack = QStackedWidget()
        self.side_stack.setFixedWidth(340)
        self.side_stack.addWidget(self._side())
        self.inspector = QWidget()
        self.side_stack.addWidget(self.inspector)
        body.addWidget(self.side_stack)
        lay.addLayout(body, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.play_btn = button("", "secondary", compact=True, icon="play")
        self.play_btn.setToolTip("Lire / pause (Espace)")
        self.play_btn.setFixedWidth(44)
        self.play_btn.clicked.connect(self.toggle_play)
        row.addWidget(self.play_btn)
        cut = button("Couper ici", "secondary", compact=True, icon="scissors")
        cut.setToolTip("Coupe la vidéo à la tête de lecture (S)")
        cut.clicked.connect(self.split_here)
        row.addWidget(cut)
        self.remove_btn = button("Enlever ce morceau", "secondary", compact=True, icon="trash")
        self.remove_btn.setToolTip("Enlève (ou remet) le morceau choisi sur la timeline (Suppr)")
        self.remove_btn.clicked.connect(self.toggle_segment)
        self.remove_btn.setEnabled(False)
        row.addWidget(self.remove_btn)
        self.silence_btn = button("Enlever les blancs", "secondary", compact=True, icon="wave")
        self.silence_btn.setToolTip("Coupe tout seul les moments où l'on ne parle pas (Ctrl + Z pour annuler)")
        self.silence_btn.clicked.connect(lambda: self.cut_silences())
        row.addWidget(self.silence_btn)
        row.addStretch()
        row.addWidget(label("Molette : avancer · Ctrl + molette : zoom · glisser un trait de coupe pour l'ajuster", "faint"))
        self.time_lbl = label("0:00 / 0:00", "mono")
        row.addWidget(self.time_lbl)
        lay.addLayout(row)

        add = QHBoxLayout()
        add.setSpacing(6)
        add.addWidget(label("Ajouter", "faint"))
        for text, ic, tip, fn in (
                ("Média", "audio", "Ajoute une musique, un son, une photo ou une vidéo de ton PC à la tête de lecture",
                 self.add_media),
                ("Zoom", "lens", "Zoom doux sur une zone, à la tête de lecture (2 s, à étirer)", lambda: self.add_fx("zoom")),
                ("Vitesse", "retry", "Ralenti ou accéléré sur un moment", lambda: self.add_fx("speed")),
                ("Effet", "image", "Noir et blanc, couleurs, flou… sur un moment", lambda: self.add_fx("look")),
                ("Texte", "text", "Un titre ou un texte libre, à placer où tu veux", self.add_text),
                ("Transition", "arrow", "Fondu, flash ou coup de zoom sur la coupe la plus proche", self.add_transition)):
            b = button(text, "secondary", compact=True, icon=ic)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, f=fn: f())
            add.addWidget(b)
        add.addStretch()
        lay.addLayout(add)

        self.bar = Timeline()
        self.bar.project = self.project
        self.bar.src_path = str(path)
        self.bar.seek.connect(self._seek)
        self.bar.changed.connect(self._timeline_changed)
        self.bar.selected.connect(self._cue_clicked)
        self.bar.seg_selected.connect(self._seg_selected)
        self.bar.cuts_changed.connect(self._cuts_changed)
        self.bar.item_selected.connect(self._item_selected)
        self.bar.items_changed.connect(self._items_changed)
        self.bar_scroll = QScrollArea()                 # barre sur le côté quand la fenêtre est basse
        self.bar_scroll.setWidget(self.bar)
        self.bar_scroll.setWidgetResizable(True)
        self.bar_scroll.setFrameShape(QFrame.NoFrame)
        self.bar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.bar_scroll.setMinimumHeight(110)
        self.bar_scroll.setMaximumHeight(self.bar.minimumHeight() + 2)
        self.bar_scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        lay.addWidget(self.bar_scroll, 1)
        self.hscroll = QScrollBar(Qt.Horizontal)       # barre du bas : défiler dans la timeline
        self.hscroll.valueChanged.connect(lambda v: self.bar.scroll_to(v / 1000))
        self.bar.view_changed.connect(self._sync_hscroll)
        lay.addWidget(self.hscroll)
        self._sync_hscroll()

        foot = QHBoxLayout()
        foot.setSpacing(10)
        self.keep_lbl = label("", "muted")
        foot.addWidget(self.keep_lbl)
        foot.addStretch()
        self.status = Elided("", "faint")
        foot.addWidget(self.status, 1)
        self.reveal_btn = button("", "ghost", compact=True, icon="folder")
        self.reveal_btn.setToolTip("Afficher dans le dossier")
        self.reveal_btn.hide()
        self.reveal_btn.clicked.connect(lambda: system.reveal(self.last))
        foot.addWidget(self.reveal_btn)
        self.srt_btn = button("Fichier .srt", "secondary", icon="file")
        self.srt_btn.setToolTip("Enregistre les sous-titres dans un fichier à part, à côté de la vidéo")
        self.srt_btn.clicked.connect(self.save_srt)
        foot.addWidget(self.srt_btn)
        self.export_btn = button("Exporter", "primary", icon="download")
        self.export_btn.setMinimumWidth(210)
        self.export_btn.clicked.connect(self.start_export)
        foot.addWidget(self.export_btn)
        lay.addLayout(foot)
        self.progress = Progress()
        self.progress.hide()
        lay.addWidget(self.progress)

        QShortcut(QKeySequence.Undo, self, self.undo)
        QShortcut(QKeySequence("Ctrl+Y"), self, self.redo)
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self, self.redo)
        QShortcut(QKeySequence(Qt.Key_Escape), self, self.close)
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
            self.player.durationChanged.connect(self._duration)
            self.player.positionChanged.connect(self._position)
            self.player.playbackStateChanged.connect(self._state)
            self.player.errorOccurred.connect(lambda _e, msg: self._error(msg))
            self.player.setSource(QUrl.fromLocalFile(path))
            self.music_player = QMediaPlayer(self)        # musique ajoutée : jouée en même temps que l'aperçu
            self.music_out = QAudioOutput(self)
            self.music_player.setAudioOutput(self.music_out)
            self._music_src = None
        else:
            self.play_btn.hide()
            self._still_t = 0.0
            self._still = QTimer(self, singleShot=True, interval=120)
            self._still.timeout.connect(self._load_still)
            QTimer.singleShot(0, lambda: self._duration(int((media_duration(path) or 0) * 1000)))
        from .glass import GlassButton
        for b in self.findChildren(GlassButton):           # « règle anti-IA » de Tom : coins presque droits
            b.setProperty("radius", 5)
        self.preview.src_size = video_size(path)
        self._undo, self._redo, self._last_push = [self.project.snapshot()], [], 0.0
        self._refresh_subs()

    def _open_other(self):
        from .pages import pick_video
        path = pick_video(self, str(Path(self.path).parent))
        if path:
            self.open_requested.emit(path)

    # ---------- panneau des sous-titres ----------
    def _side(self):
        side = QWidget()
        side.setFixedWidth(340)
        v = QVBoxLayout(side)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        top = QHBoxLayout()
        top.addWidget(label("Sous-titres", "h2"))
        top.addStretch()
        self.show_toggle = Toggle(True)
        self.show_toggle.setToolTip("Mettre les sous-titres dans la vidéo exportée")
        self.show_toggle.toggled.connect(self._show_changed)
        top.addWidget(self.show_toggle)
        v.addLayout(top)
        self.gen_btn = button("Créer les sous-titres", "primary", icon="text")
        self.gen_btn.setToolTip("Écoute la vidéo et écrit ce qui est dit, sur ce PC (aucun envoi sur internet)")
        self.gen_btn.clicked.connect(self.generate)
        v.addWidget(self.gen_btn)
        self.sub_status = Elided("", "faint")
        v.addWidget(self.sub_status)
        self.sub_progress = Progress()
        self.sub_progress.hide()
        v.addWidget(self.sub_progress)
        self.tabs = Segmented([("text", "Texte"), ("lines", "Phrases")], "text")
        self.tabs.changed.connect(lambda k: self.stack.setCurrentIndex(0 if k == "text" else 1))
        v.addWidget(self.tabs)
        self.stack = QStackedWidget()
        v.addWidget(self.stack, 1)

        # ----- onglet Texte (façon CapCut)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        page = QWidget()
        g = QGridLayout(page)
        g.setContentsMargins(0, 4, 8, 4)
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(10)
        g.setColumnStretch(1, 1)
        row = 0

        def line(title, w):
            nonlocal row
            g.addWidget(label(title, "muted"), row, 0)
            g.addWidget(w, row, 1)
            row += 1

        def hbox(*ws):
            box = QWidget()
            h = QHBoxLayout(box)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(6)
            for w in ws:
                h.addWidget(w)
            h.addStretch()
            return box

        self.all_toggle = Toggle(True)
        self.all_toggle.setToolTip("Activé : les réglages changent toutes les phrases. Désactivé : seulement la phrase choisie.")
        self.all_toggle.toggled.connect(self._all_changed)
        line("Appliquer à toutes", hbox(self.all_toggle))
        self.style_sel = Select([(s["label"], k) for k, s in subs.STYLES.items()], self.project.style, 210)
        self.style_sel.currentIndexChanged.connect(self._style_changed)
        line("Modèle", self.style_sel)
        self.font_sel = Select([("Police du modèle", "")] + [(f["label"], k) for k, f in subs.FONT_SET.items()],
                               self.project.font, 210)
        self.font_sel.currentIndexChanged.connect(lambda: self._set("font", self.font_sel.currentData()))
        line("Police", self.font_sel)
        self.size_sl = QSlider(Qt.Horizontal)
        self.size_sl.setRange(50, 200)
        self.size_sl.setValue(int(self.project.size * 100))
        self.size_sl.valueChanged.connect(self._size_changed)
        line("Taille", self.size_sl)
        self.b_btn, self.u_btn, self.i_btn = (tog("B", "Gras"), tog("U", "Souligné"), tog("I", "Italique"))
        f = self.b_btn.font()
        f.setBold(True)
        self.b_btn.setFont(f)
        f = self.i_btn.font()
        f.setItalic(True)
        self.i_btn.setFont(f)
        f = self.u_btn.font()
        f.setUnderline(True)
        self.u_btn.setFont(f)
        self.b_btn.clicked.connect(lambda on: self._set("bold", 1 if on else 0))
        self.u_btn.clicked.connect(lambda on: self._set("underline", on))
        self.i_btn.clicked.connect(lambda on: self._set("italic", on))
        line("Motif", hbox(self.b_btn, self.u_btn, self.i_btn))
        self.case_btns = {"upper": tog("TT", "TOUT EN MAJUSCULES"), "lower": tog("tt", "tout en minuscules"),
                          "first": tog("Tt", "Majuscule au début de chaque phrase")}
        for key, b in self.case_btns.items():
            b.clicked.connect(lambda on, k=key: self._set("case", k if on else "asis"))
        line("Casse", hbox(*self.case_btns.values()))
        self.text_btn = color_btn("Couleur du texte")
        self.text_btn.clicked.connect(lambda: self._pick("color", "text", "Couleur du texte"))
        self.out_btn = color_btn("Couleur du contour")
        self.out_btn.clicked.connect(lambda: self._pick("ocolor", "outline", "Couleur du contour"))
        self.color_btn = color_btn("Couleur du mot en cours")
        self.color_btn.clicked.connect(lambda: self._pick("accent", "accent", "Couleur du mot en cours"))
        line("Couleurs", hbox(self.text_btn, self.out_btn, self.color_btn))
        g.addWidget(label("texte · contour · mot dit", "faint"), row, 1)
        row += 1
        self.stroke_sp = QSpinBox()
        self.stroke_sp.setRange(0, 30)
        self.stroke_sp.setToolTip("Épaisseur du contour")
        self.stroke_sp.valueChanged.connect(lambda v: self._set("stroke", float(v)))
        line("Contour", hbox(*stepper(self.stroke_sp)))
        self.sp_sp = QSpinBox()
        self.sp_sp.setRange(-5, 40)
        self.sp_sp.setToolTip("Espace entre les lettres")
        self.sp_sp.valueChanged.connect(lambda v: self._set("spacing", float(v)))
        line("Caractère", hbox(*stepper(self.sp_sp)))
        self.align_btns = {"left": tog("⯇", "Aligné à gauche"), "center": tog("≡", "Centré"),
                           "right": tog("⯈", "Aligné à droite")}
        for key, b in self.align_btns.items():
            b.clicked.connect(lambda _on, k=key: self._set("align", k))
        line("Alignement", hbox(*self.align_btns.values()))
        self.bg_btn = color_btn("Fond derrière la phrase")
        self.bg_btn.clicked.connect(lambda: self._pick("bg", "bg", "Fond derrière la phrase"))
        bg_off = tog("Aucun", "Pas de fond")
        bg_off.setCheckable(False)
        bg_off.clicked.connect(lambda: self._set("bg", ""))
        line("Fond", hbox(self.bg_btn, bg_off))
        reset = tog("Revenir au modèle", "Efface couleurs, contour, motif… et garde le modèle")
        reset.setCheckable(False)
        reset.clicked.connect(lambda: self._set_many({k: getattr(subs.Project, k) for k in subs.Project.LOOK}
                                                    | {"accent": "", "font": "", "case": "asis"}))
        g.addWidget(reset, row, 0, 1, 2, Qt.AlignLeft)
        row += 1
        g.setRowStretch(row, 1)
        scroll.setWidget(page)
        self.stack.addWidget(scroll)

        # ----- onglet Phrases
        lines = QWidget()
        lv = QVBoxLayout(lines)
        lv.setContentsMargins(0, 4, 0, 0)
        lv.setSpacing(8)
        lv.addWidget(label("Clique pour corriger. Entrée coupe en deux.", "faint"))
        self.list = QListWidget()
        self.list.setItemDelegate(_PhraseDelegate(self.list))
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
        add = button("Ajouter", "ghost", compact=True, icon="text")
        add.setToolTip("Ajoute une phrase à la tête de lecture")
        add.clicked.connect(self._add_cue)
        r2.addWidget(add)
        rm = button("Supprimer la phrase", "ghost", compact=True, icon="trash")
        rm.clicked.connect(self._remove_cue)
        r2.addWidget(rm)
        r2.addStretch()
        lv.addLayout(r2)
        self.stack.addWidget(lines)
        self._sync_controls()
        return side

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
        self.srt_btn.setEnabled(has)
        self.bar.update()
        self.preview.update()
        self._update_keep()

    def _touched(self):
        """Après chaque modification : sauvegarde différée et point d'annulation (une série rapide, comme un
        glisser, ne compte qu'une fois)."""
        self._save_timer.start()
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
        self._sync_controls()
        self.apply_btn.hide()
        self.bar.sel_seg = None
        self._seg_selected()
        self._refresh_subs()
        self._save_timer.start()

    def _save(self):
        if self.project.words or self.project.splits or self.project.removed or self.project.music \
                or self.project.voice != 1.0:
            try:
                self.project.save(self.path)
            except OSError as e:
                log(f"montage : sauvegarde impossible : {e}")

    def generate(self):
        if self.transcriber is not None:
            self.transcriber.cancel()
            self._gen_end("Annulé.")
            return
        if self.project.words and not getattr(self, "_redo_ok", False):
            self._redo_ok = True
            self.sub_status.setText("Clique encore pour tout réécrire (tes corrections seront perdues).")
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
        self.gen_btn.setText("Annuler")
        self.transcriber.run()

    def _gen_step(self, text, v):
        self.sub_status.setText(text)
        self.sub_progress.set_value(v * 100 if v >= 0 else None, v < 0)

    def _gen_done(self, words, device):
        self.project.words = words
        self._gen_end(f"{len(words)} mots trouvés (calcul : {device}).")
        self._refresh_subs(False)
        self._touched()

    def _gen_end(self, text):
        self.transcriber = None
        self.sub_progress.hide()
        self.sub_status.setText(text)
        self._refresh_subs()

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
                self.sub_status.setText("Choisis d'abord une phrase (dans la liste ou sur la timeline).")
                self._sync_controls()
                return
            self.project.set_cue(cue, key, value)
        self._sync_controls()
        self._refresh_subs()
        self._touched()

    def _sync_controls(self):
        v = self._cur_view()
        st = v.st()
        for w, val in ((self.style_sel, v.style), (self.font_sel, v.font)):
            w.blockSignals(True)
            w.set_data(val)
            w.blockSignals(False)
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

    def _style_changed(self):
        self._set("style", self.style_sel.currentData())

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
                    self.sub_status.setText("Choisis d'abord une phrase (dans la liste ou sur la timeline).")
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
        self.preview.show_subs = on
        self.preview.update()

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
            self.sub_status.setText(f"{n} mot{'s' if n > 1 else ''} corrigé{'s' if n > 1 else ''}.")
            self._pending = None
            self.apply_btn.hide()
            self._refresh_subs()
            self._touched()

    def _row_changed(self, row):
        cues = self.bar.cues
        if 0 <= row < len(cues):
            self.bar.sel_cue = row
            self.bar.set_pos(cues[row].start, follow=True)
            self._seek(cues[row].start + 0.01)
            if not self.all_toggle.isChecked():
                self._sync_controls()

    def _cue_clicked(self, n):
        if n <= -2:                                   # double-clic sur la timeline : corriger
            n = -2 - n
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
        self._touched()

    def _remove_cue(self):
        row = self.list.currentRow()
        cues = self.project.cues()
        if 0 <= row < len(cues):
            self.project.set_text(cues[row], "")
            self._refresh_subs()
            self._touched()

    # ---------- ciseau ----------
    def split_here(self):
        if not self.bar.duration:
            return
        self.project.split(self.bar.pos, self.bar.duration)
        self.bar.sel_seg = next(((a, b) for a, b, _r in self.project.segments(self.bar.duration)
                                 if a <= self.bar.pos < b), None)
        self._seg_selected()
        self.bar.update()
        self._touched()

    def _seg_selected(self):
        sel = self.bar.sel_seg
        self.remove_btn.setEnabled(bool(sel))
        if sel:
            self.remove_btn.setText("Remettre ce morceau" if self.project.is_removed((sel[0] + sel[1]) / 2)
                                    else "Enlever ce morceau")

    def toggle_segment(self):
        sel = self.bar.sel_seg
        if not sel:
            return
        if not self.project.is_removed((sel[0] + sel[1]) / 2) and len(self.project.keep(self.bar.duration)) == 1 \
                and self.project.keep(self.bar.duration)[0] == (sel[0], sel[1]):
            self.status.setText("Il faut garder au moins un morceau.")
            return
        self.project.toggle(*sel)
        self._seg_selected()
        self.bar.update()
        self.preview.update()
        self._update_keep()
        self._touched()

    def apply_shortcuts(self):
        """Raccourcis du Montage choisis dans Réglages (S, Espace et Suppr d'office ; voir shortcuts.py)."""
        from .. import shortcuts
        for sc in self._keys:
            sc.setEnabled(False)
            sc.deleteLater()
        self._keys = []
        acts = {"m_play": self.toggle_play, "m_split": self.split_here, "m_remove": self.toggle_segment,
                "m_silences": lambda: self.cut_silences(),
                "m_back": lambda: self._seek(max(0.0, self.bar.pos - 5)),
                "m_fwd": lambda: self._seek(min(self.bar.duration, self.bar.pos + 5)), "m_export": self.start_export}
        for key, fn in acts.items():
            k = shortcuts.get(self.cfg, key) if self.cfg is not None else shortcuts.DEFAULTS.get(key)
            seq = (k or {}).get("seq") or ""
            if seq:
                self._keys.append(QShortcut(QKeySequence(seq), self, fn))

    def _cuts_changed(self):
        self._seg_selected()
        self.bar.update()
        self.preview.update()
        self._update_keep()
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
        if ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"):
            img = QImage(path)
            if img.isNull():
                self.status.setText("Cette image ne s'ouvre pas.")
                return
            a, b = self._range_here(4.0)
            m = self.project.add_media(path, "image", a, b, img.height() / max(1, img.width()))
            self._select_new("media", self.project.media.index(m))
            return
        if ext in (".mp4", ".mkv", ".mov", ".webm", ".avi"):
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
            self.status.setText("Ce fichier n'a pas de son lisible.")
            return
        d = self.bar.duration
        at = self.project.to_out(self.bar.pos, d)
        total = self.project.out_len(d)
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
            self.status.setText("Coupe d'abord la vidéo (S) : une transition se pose sur une coupe.")
            return
        cut = min(cuts, key=lambda t: abs(t - self.bar.pos))
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        cur = next((v for k, v in self.project.trans.items() if abs(float(k) - cut) < 0.02), None)
        for k, name in list(subs.TRANSITIONS.items()) + [("", "Aucune")]:
            a = menu.addAction(("✓  " if (cur or "") == k else "    ") + name)
            a.triggered.connect(lambda _=False, k=k: self._set_transition(cut, k))
        menu.exec(self.cursor().pos())

    def _set_transition(self, cut, kind):
        self.project.trans = {k: v for k, v in self.project.trans.items() if abs(float(k) - cut) >= 0.02}
        if kind:
            self.project.trans[f"{cut:.3f}"] = kind
        self.status.setText(f"Transition : {subs.TRANSITIONS.get(kind, 'aucune').lower()} à {fmt_time(cut, True)}.")
        self._items_changed()

    def _select_new(self, kind, i):
        self.bar.sel_item = (kind, i)
        self._item_selected(kind, i)
        self._items_changed()

    def _items_changed(self):
        self.bar.update()
        self.preview.update()
        self._update_keep()
        self._touched()

    def _item_selected(self, kind, i):
        """Panneau de droite : réglages de la musique / de l'effet / du texte choisi (sinon les sous-titres)."""
        old = self.inspector
        self.inspector = self._build_inspector(kind, i) if kind else QWidget()
        self.side_stack.insertWidget(1, self.inspector)
        self.side_stack.removeWidget(old)
        old.deleteLater()
        self.side_stack.setCurrentIndex(1 if kind else 0)

    def _close_inspector(self):
        self.bar.sel_item = ("", -1)
        self.bar.update()
        self._item_selected("", -1)

    def _delete_item(self, kind, i):
        lst = {"fx": self.project.fx, "text": self.project.texts, "music": self.project.music, "media": self.project.media}[kind]
        if 0 <= i < len(lst):
            del lst[i]
        self._close_inspector()
        self._items_changed()

    def _build_inspector(self, kind, i):
        lst = {"fx": self.project.fx, "text": self.project.texts, "music": self.project.music, "media": self.project.media}[kind]
        if not 0 <= i < len(lst):
            return QWidget()
        item = lst[i]
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        head = QHBoxLayout()
        title = {"music": "Musique", "text": "Texte",
                 "media": "Vidéo" if item.get("kind") == "video" else "Photo"}.get(kind) or subs.FX_KINDS[item["kind"]]["name"]
        head.addWidget(label(title, "h2"))
        head.addStretch()
        back = button("", "ghost", compact=True, icon="x")
        back.setToolTip("Fermer (retour aux sous-titres)")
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
            rows[0] += 1

        def slider(lo, hi, val, fn, fmt=lambda x: f"{x}"):
            box = QWidget()
            hl = QHBoxLayout(box)
            hl.setContentsMargins(0, 0, 0, 0)
            sl = QSlider(Qt.Horizontal)
            sl.setRange(lo, hi)
            sl.setValue(int(val))
            txt = label(fmt(int(val)), "mono")
            txt.setFixedWidth(46)
            sl.valueChanged.connect(lambda x: (txt.setText(fmt(x)), fn(x), self._items_changed()))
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
            v.addWidget(label("Glisse la musique sur la timeline pour la déplacer, tire ses bords pour la raccourcir. "
                              "Le son s'entend pendant la lecture.", "faint", wrap=True))
        elif kind == "media":
            v.addWidget(Elided(Path(item["path"]).name, "faint"))
            line("Taille", slider(5, 100, float(item.get("w", 0.4)) * 100, setter("w", 0.01), lambda x: f"{x} %"))
            line("Gauche ↔ droite", slider(0, 100, float(item.get("x", 0.5)) * 100, setter("x", 0.01), lambda x: f"{x} %"))
            line("Haut ↕ bas", slider(0, 100, float(item.get("y", 0.5)) * 100, setter("y", 0.01), lambda x: f"{x} %"))
            v.addLayout(g)
            v.addWidget(label("Posée par-dessus la vidéo. Glisse-la sur la timeline, tire ses bords pour la durée."
                              + (" Le son de cette vidéo n'est pas repris." if item.get("kind") == "video" else ""),
                              "faint", wrap=True))
        elif kind == "fx" and item["kind"] == "zoom":
            line("Force", slider(110, 300, float(item["scale"]) * 100, setter("scale", 0.01), lambda x: f"×{x / 100:.1f}"))
            line("Gauche ↔ droite", slider(0, 100, float(item["x"]) * 100, setter("x", 0.01), lambda x: f"{x} %"))
            line("Haut ↕ bas", slider(0, 100, float(item["y"]) * 100, setter("y", 0.01), lambda x: f"{x} %"))
            v.addLayout(g)
            v.addWidget(label("Le zoom entre et sort en douceur. L'aperçu le montre tel qu'il sera exporté.", "faint",
                              wrap=True))
        elif kind == "fx" and item["kind"] == "speed":
            seg = Segmented([(str(r), f"×{r:g}") for r in subs.SPEEDS], str(float(item["rate"])))
            seg.changed.connect(lambda k: (item.__setitem__("rate", float(k)), self._items_changed()))
            v.addWidget(seg)
            v.addWidget(label("Ralenti (× 0,25 à 0,75) ou accéléré (× 1,5 à 3). Le son suit, sans voix de robot. "
                              "Les sous-titres se recalent tout seuls.", "faint", wrap=True))
        elif kind == "fx":
            sel = Select([(n, k) for k, (n, _f) in subs.LOOKS.items()], item.get("look", "bw"), 200)
            sel.currentIndexChanged.connect(lambda _i: (item.__setitem__("look", sel.currentData()), self._items_changed()))
            line("Effet", sel)
            v.addLayout(g)
            v.addWidget(label("Noir et blanc, chaud, froid, sombre et clair se voient dans l'aperçu ; les autres à "
                              "l'export.", "faint", wrap=True))
        else:                                       # texte libre
            ed = QLineEdit(str(item.get("text", "")))
            ed.setPlaceholderText("Ton texte")
            ed.textChanged.connect(lambda x: (item.__setitem__("text", x), self._items_changed()))
            v.addWidget(ed)
            line("Taille", slider(30, 300, float(item.get("size", 1.0)) * 100, setter("size", 0.01), lambda x: f"{x} %"))
            line("Gauche ↔ droite", slider(0, 100, float(item.get("x", 0.5)) * 100, setter("x", 0.01), lambda x: f"{x} %"))
            line("Haut ↕ bas", slider(0, 100, float(item.get("y", 0.2)) * 100, setter("y", 0.01), lambda x: f"{x} %"))
            fonts = Select([(f["label"], k if k != "montserrat" else "") for k, f in subs.FONT_SET.items()],
                           item.get("font", ""), 200)
            fonts.currentIndexChanged.connect(lambda _i: (item.__setitem__("font", fonts.currentData()),
                                                          self._items_changed()))
            line("Police", fonts)
            chips = QWidget()
            cl = QHBoxLayout(chips)
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setSpacing(4)
            for c in ("#FFFFFF", "#111111", "#FFE600", "#F2542D", "#22C55E", "#38BDF8", "#C084FC"):
                chip = ColorChip(c, 22)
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
        from .glass import GlassButton
        for b in w.findChildren(GlassButton):
            b.setProperty("radius", 5)
        return w

    # ---------- coupes automatiques (comme CapCut) ----------
    def cut_silences(self, then=None):
        """Cherche les blancs (sans internet) puis les enlève. then : suite à lancer après."""
        if not self.bar.duration or getattr(self, "_silence_job", None):
            return
        self.silence_btn.setEnabled(False)
        self.status.setText("Recherche des blancs…")
        job = self._silence_job = _Job(self)
        job.done.connect(lambda found: self._silences_found(found, then))
        path = self.path
        threading.Thread(target=lambda: job.done.emit(silences(path)), daemon=True).start()

    def _silences_found(self, found, then):
        self._silence_job = None
        self.silence_btn.setEnabled(True)
        n, total = self.project.cut_silences(found, self.bar.duration)
        if n:
            self.status.setText(f"{n} blanc{'s' if n > 1 else ''} enlevé{'s' if n > 1 else ''} ({total:.1f} s). "
                                "Ctrl + Z pour annuler.")
            self.bar.sel_seg = None
            self._seg_selected()
            self.bar.update()
            self.preview.update()
            self._update_keep()
            self._touched()
        else:
            self.status.setText("Aucun blanc à enlever.")
        if then:
            then()


    # ---------- lecture ----------
    def _duration(self, ms):
        self.bar.set_duration(ms / 1000)
        self._update_keep()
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
        self.preview.set_frame(f.toImage())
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
        self._sync_music(t, playing)
        self.preview.t = t
        self.preview.update()
        self.bar.set_pos(t, follow=playing)
        self._update_time()

    def _sync_music(self, t, playing):
        mp = getattr(self, "music_player", None)
        if mp is None:
            return
        m, o = None, 0.0
        if playing and self.project.music and self.bar.duration:
            o = self.project.to_out(t, self.bar.duration)
            m = next((x for x in self.project.music if x["at"] <= o < x["at"] + x["len"]), None)
        if m is None:
            if mp.playbackState() == QMediaPlayer.PlayingState:
                mp.pause()
            return
        if self._music_src != m["path"]:
            self._music_src = m["path"]
            mp.setSource(QUrl.fromLocalFile(m["path"]))
        self.music_out.setVolume(max(0.0, min(1.0, m.get("vol", 0.6))))
        want = int((m.get("trim", 0.0) + o - m["at"]) * 1000)
        if mp.playbackState() != QMediaPlayer.PlayingState:
            mp.setPosition(want)
            mp.play()
        elif abs(mp.position() - want) > 300:
            mp.setPosition(want)

    def _position(self, ms):
        self._tick(ms / 1000)

    def _state(self, st):
        self.play_btn.setIcon(icons.icon("pause" if st == QMediaPlayer.PlayingState else "play", C.t2))

    def toggle_play(self):
        if self.player is None:
            return
        self._priming = False
        self.audio.setMuted(False)
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
            self._sync_music(self.bar.pos, False)
            return
        if self.bar.pos >= self.bar.duration - 0.05:
            self.player.setPosition(0)
        self.player.play()

    def _seek(self, t):
        self.preview.t = t
        if self.player is None:
            self._still_t = t
            self.bar.set_pos(t)
            self._update_time()
            self._still.start()
            return
        self.player.setPosition(int(t * 1000))
        self.bar.set_pos(t)
        self._update_time()

    def _load_still(self):
        data = video_frame(self.path, self._still_t)
        img = QImage.fromData(data) if data else QImage()
        if not img.isNull():
            self.preview.set_frame(img)

    def _sync_hscroll(self):
        b, sb = self.bar, self.hscroll
        sb.blockSignals(True)
        sb.setRange(0, int(max(0.0, b.duration - b.view_len) * 1000))
        sb.setPageStep(max(1, int(b.view_len * 1000)))
        sb.setSingleStep(max(1, int(b.view_len * 50)))
        sb.setValue(int(b.view0 * 1000))
        sb.blockSignals(False)
        sb.setVisible(b.duration > 0)

    def _update_time(self):
        self.time_lbl.setText(f"{fmt_time(self.bar.pos)} / {fmt_time(self.bar.duration)}")

    def _update_keep(self):
        if self.bar.duration:
            total = self.project.out_len(self.bar.duration)
            self.keep_lbl.setText(f"Durée finale : {fmt_time(total, True)}")

    def _error(self, msg):
        log(f"montage : lecture impossible : {msg}")
        self.status.setText("Aperçu indisponible, l'export reste possible.")

    def _mode_changed(self, key):
        self.mode_key = key
        tiktok = key in ("tiktok", "split")
        if tiktok and not self.preview.src_size:
            self.preview.src_size = video_size(self.path) or (self.preview.image.width(), self.preview.image.height())
        ok = bool(self.preview.src_size and self.preview.src_size[0])
        if key == "split" and ok:
            if not getattr(self, "_cam_hint_done", False):
                self._cam_hint_done = True
                try:
                    fr = json.loads(Path(self.path).with_suffix(".camera.json").read_text(encoding="utf-8")).get("cam")
                except (OSError, ValueError):
                    fr = None
                if fr:
                    self.preview.set_camera_hint(fr)
                else:
                    self._find_camera()
            self.preview.set_split(True)
        else:
            self.preview.set_tiktok(tiktok and ok)
        self.export_btn.setText("Exporter pour TikTok" if tiktok else "Exporter pour YouTube" if key == "youtube"
                                else "Exporter")

    def _find_camera(self):
        """Pas de place notée (vidéo d'OBS…) : on cherche la caméra dans l'image, en arrière-plan."""
        self.status.setText("Je cherche ta caméra dans la vidéo…")
        job = _Job(self)
        self._cam_job = job
        dur = self.bar.duration or (media_duration(self.path) or 0)

        def found(fr):
            if fr:
                self.preview.set_camera_hint(fr)
                self.preview.update()
                self.status.setText("Caméra trouvée. Tu peux encore déplacer le cadre du haut.")
            else:
                self.status.setText("Caméra pas trouvée : glisse le cadre du haut sur ta caméra.")
        job.done.connect(found)
        threading.Thread(target=lambda: job.done.emit(find_camera(self.path, dur)), daemon=True).start()

    # ---------- export ----------
    def save_srt(self):
        if not self.project.words or not self.bar.duration:
            return
        p = Path(self.path)
        dst = p.with_name(p.stem + ".srt")
        try:
            dst.write_text(subs.to_srt(self.project, self.project.keep(self.bar.duration)), encoding="utf-8-sig")
        except OSError as e:
            self.status.setText(f"Échec : {e}")
            return
        self.last = str(dst)
        self.status.setText(f"Enregistré : {dst.name}")
        self.reveal_btn.show()

    def start_export(self):
        if self.export is not None:                     # deuxième clic : annuler
            self.export.cancel()
            self._export_end("Export annulé.")
            return
        if not self.bar.duration:
            self.status.setText("La vidéo n'est pas encore chargée.")
            return
        if self.player is not None:
            self.player.pause()
        pr = self.project
        keep = pr.keep_ext(self.bar.duration)
        if not self.preview.src_size:
            self.preview.src_size = video_size(self.path) or None
        if self.mode_key == "youtube":
            box = "youtube"
        else:
            box = self.preview.box() if (self.preview.tiktok or self.preview.split_on) else None
        cues = bool(self.preview.show_subs and pr.words)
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
        self.export = Export(self.path, keep, box, ass, subs.FONTS, overlays=overlays[:60] + media_ov, extra=extra)
        self.export.progress.connect(lambda v: self.progress.set_value(v * 100))
        self.export.done.connect(self._done)
        self.export.failed.connect(lambda m: self._export_end(f"Échec : {m}"))
        self.progress.set_value(0)
        self.progress.show()
        self.reveal_btn.hide()
        self.status.setText("Export en cours…")
        self.export_btn.setText("Annuler")
        self.export.run()

    def _done(self, path):
        self.last = path
        self._export_end(f"Enregistré : {Path(path).name}")
        self.reveal_btn.show()
        self.exported.emit(path)

    def _export_end(self, text):
        self.export = None
        self.progress.hide()
        self.status.setText(text)
        self._mode_changed(self.mode_key)

    def showEvent(self, e):
        super().showEvent(e)
        system.style_titlebar(int(self.winId()))

    def closeEvent(self, e):
        if self.export is not None:
            self.export.cancel()
        if self.transcriber is not None:
            self.transcriber.cancel()
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._save()
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())
            self.music_player.stop()
        super().closeEvent(e)
