"""Scène du Montage : la vidéo telle qu'elle sortira (cadre, zooms, couleurs, transitions, sous-titres, textes, photos),
et les gestes dessus : glisser pour déplacer, tirer un coin pour agrandir."""
import copy
import threading

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from .. import subs
from ..montage import (LUT_N, SPLIT_BORDER, crop_box, look_table, region_box, split_heights, trans_state)
from ..recorder import video_frame
from .theme import C

HANDLE = 9                 # côté d'une poignée (pixels)
SAFE = (140, 324, 164)     # haut, bas, droite cachés par l'interface de TikTok sur 1080 x 1920 (valeurs indicatives, déc. 2026)


def paint_cue(p, pr, cue, W, H, t, emoji=None):
    """Dessine une phrase au temps t dans une vidéo W x H (p est déjà à cette échelle). Renvoie sa boîte."""
    placed, em, box = subs.layout(pr, cue, W, H, subs.qt_measure)
    view = pr.cue_view(cue)
    st = view.st()
    mode = st["mode"]
    act = subs.active_word(cue, pr.words, t)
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
    if emoji is not None:
        for png, x, y, size, a, b in subs.emoji_items(pr, W, H, subs.qt_measure):
            if a <= t < b:
                img = emoji.get(png)
                if img is None:
                    img = emoji[png] = QImage(png)
                p.drawImage(QRectF(x, y, size, size), img)
    return box


def corners(r):
    return [r.topLeft(), r.topRight(), r.bottomLeft(), r.bottomRight()]


class Preview(QWidget):
    """En mode TikTok, un cadre 9:16 se déplace à la souris. Les sous-titres, textes, photos et zooms se placent dessus."""
    box_moved = Signal()            # cadrage changé (TikTok, Caméra + jeu)
    subs_moved = Signal()           # sous-titres déplacés ou agrandis
    item_picked = Signal(str, int)  # texte ou photo cliqué ("", -1 = à côté)
    item_edited = Signal()          # texte, photo ou zoom déplacé ou agrandi
    edit_text = Signal(int)         # double-clic sur un texte
    cue_picked = Signal(int)        # phrase cliquée (premier mot)
    _lut_ready = Signal()
    M = 8                           # marge autour de la vidéo

    def __init__(self):
        super().__init__()
        self.setAccessibleName("Aperçu de la vidéo")
        self.setMinimumSize(320, 200)
        self.image = QImage()
        self.src_size = None          # taille réelle de la vidéo (pixels)
        self.duration = 0.0
        self.project = None
        self.playing = False
        self.t = 0.0
        self.sel = ("", -1)           # texte, photo / vidéo ou zoom choisi
        self.live = {}                # images en cours des vidéos ajoutées {indice: QImage}
        self.safe = False             # montrer les zones cachées par TikTok
        self.apply_all = True
        self._drag = None
        self._sub_rect = QRectF()     # zone des sous-titres affichés, en coordonnées de la fenêtre
        self._cue = None
        self._boxes = {}              # {(genre, indice): rectangle affiché}
        self._guides = (False, False)
        self._emoji = {}
        self._media_cache = {}
        self._luts = {}               # effet -> table de couleurs (None = en calcul ou impossible)
        self._look_cache = (None, None)
        self._lut_ready.connect(self._lut_done)
        self.setMouseTracking(True)

    # ------------------------------------------------------------------ cadrage (gardé dans le projet)
    @property
    def mode(self):
        return self.project.mode if self.project else "full"

    tiktok = property(lambda self: self.mode == "tiktok")
    split_on = property(lambda self: self.mode == "split")
    show_subs = property(lambda self: bool(self.project and self.project.show_subs))
    vertical = property(lambda self: self.mode in ("tiktok", "split"))

    def set_frame(self, img):
        self.image = img
        self.update()

    def _fit(self, w, h):
        """Plus grand rectangle au format w:h, centré dans la scène."""
        if not w or not h:
            return QRectF()
        aw, ah = max(1, self.width() - 2 * self.M), max(1, self.height() - 2 * self.M)
        k = min(aw / w, ah / h)
        return QRectF((self.width() - w * k) / 2, (self.height() - h * k) / 2, w * k, h * k)

    def _target(self):
        """Rectangle de l'image de la vidéo d'origine."""
        w, h = self.src_size or (self.image.width(), self.image.height())
        r = self._fit(w, h)
        if self.mode == "youtube" and not self._editing_zoom() and not r.isEmpty():
            f = self._fit(16, 9)
            k = min(f.width() / w, f.height() / h)
            return QRectF(f.center().x() - w * k / 2, f.center().y() - h * k / 2, w * k, h * k)
        return r

    def box(self):
        """Cadre 9:16 en pixels de la vidéo (x, y, w, h) ; modèle « Caméra + jeu » : les deux cadres et la hauteur."""
        sw, sh = self.src_size
        if self.split_on:
            cam, game = self.split_boxes()
            return {"cam": cam, "game": game, "top": self.project.frames["top"]}
        return crop_box(sw, sh, *self.project.center)

    def split_boxes(self):
        sw, sh = self.src_size
        fr = self.project.frames
        th, gh = split_heights(fr["top"])
        b = SPLIT_BORDER
        return region_box(sw, sh, 1080 - 2 * b, th - 2 * b, *fr["cam"]), region_box(sw, sh, 1080, gh, *fr["game"])

    def set_camera_hint(self, fr):
        """Place de la caméra notée pendant l'enregistrement (fractions x, y, l, h) : cadre caméra posé dessus."""
        if not fr or not self.src_size:
            return
        sw, sh = self.src_size
        th, _ = split_heights(self.project.frames["top"])
        aw, ah = 1080 - 2 * SPLIT_BORDER, th - 2 * SPLIT_BORDER
        cw, ch = fr[2] * sw, fr[3] * sh
        need_w = min(cw, ch * aw / ah)                      # le cadre reste dans la caméra (pas de bout de jeu)
        full = region_box(sw, sh, aw, ah)
        self.project.frames["cam"] = [fr[0] + fr[2] / 2, fr[1] + fr[3] / 2, max(1.0, full[2] / max(1.0, need_w))]

    def _split_rects(self, rect):
        """Rectangles caméra (sans le contour) et jeu dans la vidéo finale affichée."""
        k = rect.height() / 1920
        th, gh = split_heights(self.project.frames["top"])
        b = SPLIT_BORDER * k
        top = QRectF(rect.x(), rect.y(), rect.width(), th * k)
        return top, top.adjusted(b, b, -b, -b), QRectF(rect.x(), rect.y() + th * k, rect.width(), gh * k)

    def _box_rect(self, t):
        sw = self.src_size[0]
        x, y, w, h = self.box()
        k = t.width() / sw
        return QRectF(t.x() + x * k, t.y() + y * k, w * k, h * k)

    def out_size(self):
        """Taille de la vidéo finale (pixels)."""
        if self.vertical:
            return 1080, 1920
        return (1920, 1080) if self.mode == "youtube" else self.src_size or (0, 0)

    def out_frame(self):
        """(rectangle de la vidéo finale dans la fenêtre, largeur, hauteur de la vidéo finale)."""
        t = self._target()
        if t.isEmpty() or not self.src_size:
            return QRectF(), 0, 0
        w, h = self.out_size()
        if self.split_on:
            return self._fit(9, 16), w, h
        if self.tiktok:
            return self._box_rect(t), w, h
        return (self._fit(16, 9) if self.mode == "youtube" else t), w, h

    # ------------------------------------------------------------------ image : zoom, couleurs, transition
    def _editing_zoom(self):
        """Zoom choisi, vidéo en pause : on montre l'image entière et le cadre à placer."""
        kind, i = self.sel
        fx = self.project.fx if self.project else []
        return kind == "fx" and not self.playing and 0 <= i < len(fx) and fx[i]["kind"] == "zoom"

    def _lut(self, look):
        if look not in self._luts:
            self._luts[look] = None

            def work():
                self._luts[look] = look_table(look)
                try:
                    self._lut_ready.emit()
                except RuntimeError:                     # fenêtre fermée entre-temps
                    pass
            threading.Thread(target=work, daemon=True).start()
        return self._luts[look]

    def _lut_done(self):
        self._look_cache = (None, None)
        self.update()

    def _apply_look(self, img, look, src_h):
        if look == "blur":
            f = 28 * img.height() / max(1, src_h)            # réduit puis agrandi : très proche du flou de l'export
            small = img.scaled(max(2, round(img.width() / f)), max(2, round(img.height() / f)), Qt.IgnoreAspectRatio,
                               Qt.SmoothTransformation)
            return small.scaled(img.size(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        lut = self._lut(look)
        if lut is None:
            return img
        import numpy as np
        img = img.convertToFormat(QImage.Format_RGB32)
        w, h = img.width(), img.height()
        a = np.frombuffer(img.constBits(), np.uint32).reshape(h, img.bytesPerLine() // 4)[:, :w]
        s = {64: 2, 32: 3}[LUT_N]
        idx = ((a >> (16 + s)) & (LUT_N - 1)) * (LUT_N * LUT_N) + ((a >> (8 + s)) & (LUT_N - 1)) * LUT_N + ((a & 255) >> s)
        out = np.ascontiguousarray(lut[idx], dtype=np.uint32)
        return QImage(out.data, w, h, w * 4, QImage.Format_RGB32).copy()

    def shown(self):
        """Image en cours avec le zoom, les effets de couleur et la transition du moment, comme à l'export."""
        img, pr = self.image, self.project
        if img.isNull() or pr is None:
            return img
        z, cx, cy = (1.0, 0.5, 0.5) if self._editing_zoom() else pr.zoom_at(self.t)
        color, alpha, punch = trans_state(self.t, pr.keep_ext(self.duration), pr.trans) if self.duration else (None, 0, 1)
        z += punch - 1
        looks = [f["look"] for f in pr.fx if f["kind"] == "look" and f["a"] <= self.t <= f["b"] and f.get("look") in subs.LOOKS]
        if z <= 1.001 and not looks and not color:
            return img
        key = (img.cacheKey(), round(z, 4), round(cx, 4), round(cy, 4), tuple(looks), color, round(alpha, 3), self.size())
        if self._look_cache[0] == key:
            return self._look_cache[1]
        src_h = img.height()
        if z > 1.001:
            iw, ih = img.width(), img.height()
            w, h = iw / z, ih / z
            x, y = min(max(cx * iw - w / 2, 0), iw - w), min(max(cy * ih - h / 2, 0), ih - h)
            img = img.copy(round(x), round(y), max(1, round(w)), max(1, round(h)))
        if looks or color:
            big = self.size() * self.devicePixelRatioF()       # inutile de traiter plus de pixels que l'écran n'en montre
            if self.split_on:
                big = QSize(big.width() * 2, big.height() * 2)
            if img.width() > big.width() or img.height() > big.height():
                img = img.scaled(big, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            for look in looks:
                img = self._apply_look(img, look, src_h)
        if color:
            img = img.convertToFormat(QImage.Format_RGB32)
            q = QPainter(img)
            c = QColor(color)
            c.setAlphaF(max(0.0, min(1.0, alpha)))
            q.fillRect(img.rect(), c)
            q.end()
        self._look_cache = (key, img)
        return img

    # ------------------------------------------------------------------ dessin
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#0a0a0a"))
        self._boxes = {}
        self._sub_rect = QRectF()
        t = self._target()
        if t.isEmpty():
            return
        img = self.shown()
        if self._editing_zoom():
            p.drawImage(t, img)
            self._paint_zoom(p, t)
            return
        if self.split_on and self.src_size:
            self._paint_split(p, img)
        else:
            if self.mode == "youtube":
                p.fillRect(self._fit(16, 9), QColor("#000000"))
            if not img.isNull():
                p.drawImage(t, img)
        if self.tiktok and self.src_size:
            r = self._box_rect(t)
            shade = QPainterPath()
            shade.addRect(t)
            inner = QPainterPath()
            inner.addRect(r)
            p.fillPath(shade.subtracted(inner), QColor(0, 0, 0, 165))
            p.setPen(QPen(QColor(C.t1), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRect(r.adjusted(0.5, 0.5, -0.5, -0.5))
        pr = self.project
        if not pr or not self.src_size:
            return
        if pr.show_subs and pr.words:
            self._paint_subs(p)
        self._paint_texts(p)                       # même ordre qu'à l'export : photos et vidéos par-dessus tout
        self._paint_media(p)
        if self.safe and self.vertical:
            self._paint_safe(p)
        r, _w, _h = self.out_frame()
        p.setPen(QPen(QColor(C.accent), 1))
        if self._guides[0]:
            p.drawLine(QPointF(r.center().x(), r.top()), QPointF(r.center().x(), r.bottom()))
        if self._guides[1]:
            p.drawLine(QPointF(r.left(), r.center().y()), QPointF(r.right(), r.center().y()))
        if self.sel in self._boxes and not self.playing:
            self._frame(p, self._boxes[self.sel])
        elif self.underMouse() and not self.playing and not self._sub_rect.isEmpty() and self._drag is None:
            self._frame(p, self._sub_rect)

    @staticmethod
    def _frame(p, r):
        """Cadre de sélection avec ses quatre poignées."""
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(0, 0, 0, 140), 3))
        p.drawRect(r)
        p.setPen(QPen(QColor(C.t1), 1.5))
        p.drawRect(r)
        p.setPen(QPen(QColor(C.bg), 1))
        p.setBrush(QColor(C.t1))
        for c in corners(r):
            p.drawRect(QRectF(c.x() - HANDLE / 2, c.y() - HANDLE / 2, HANDLE, HANDLE))

    def _paint_split(self, p, img):
        top, cam_r, game_r = self._split_rects(self._fit(9, 16))
        p.fillRect(top, QColor("#ffffff"))
        if not img.isNull():
            sw, sh = self.src_size
            kx, ky = img.width() / sw, img.height() / sh
            for (x, y, w, h), r in zip(self.split_boxes(), (cam_r, game_r)):
                p.drawImage(r, img, QRectF(x * kx, y * ky, w * kx, h * ky))

    def _zoom_rect(self, t):
        f = self.project.fx[self.sel[1]]
        w, h = t.width() / float(f["scale"]), t.height() / float(f["scale"])
        x = min(max(t.x() + float(f["x"]) * t.width() - w / 2, t.x()), t.right() - w)
        y = min(max(t.y() + float(f["y"]) * t.height() - h / 2, t.y()), t.bottom() - h)
        return QRectF(x, y, w, h)

    def _paint_zoom(self, p, t):
        r = self._zoom_rect(t)
        shade = QPainterPath()
        shade.addRect(t)
        inner = QPainterPath()
        inner.addRect(r)
        p.fillPath(shade.subtracted(inner), QColor(0, 0, 0, 140))
        self._boxes[self.sel] = r
        self._frame(p, r)

    def _media_image(self, i, m):
        """Image d'une photo ; vidéo : image en cours, ou la première tant qu'elle n'est pas lue."""
        if m.get("kind") == "video" and i in self.live:
            return self.live[i]
        key = (m["path"], m.get("trim", 0.0))
        if key not in self._media_cache:
            if m.get("kind") == "video":
                data = video_frame(m["path"], float(m.get("trim", 0.0)))
                self._media_cache[key] = QImage.fromData(data) if data else QImage()
            else:
                self._media_cache[key] = QImage(m["path"])
        return self._media_cache[key]

    def _paint_media(self, p):
        r, _w, _h = self.out_frame()
        p.save()
        p.setClipRect(r)
        for i, m in enumerate(self.project.media):
            if not (m["a"] <= self.t <= m["b"]):
                continue
            img = self._media_image(i, m)
            mw = float(m.get("w", 0.4)) * r.width()
            mh = mw * float(m.get("aspect", 1.0))
            box = QRectF(r.x() + float(m.get("x", 0.5)) * r.width() - mw / 2,
                         r.y() + float(m.get("y", 0.5)) * r.height() - mh / 2, mw, mh)
            self._boxes[("media", i)] = box
            if img.isNull():
                p.fillRect(box, QColor(255, 255, 255, 40))
            else:
                p.drawImage(box, img)
        p.restore()

    def _paint_texts(self, p):
        """Textes libres visibles à ce moment, à leur place dans la vidéo finale (contour noir, comme à l'export)."""
        r, w, h = self.out_frame()
        p.save()
        p.setClipRect(r)
        for i, tx in enumerate(self.project.texts):
            if not (tx["a"] <= self.t <= tx["b"]) or not str(tx.get("text", "")).strip():
                continue
            font = tx.get("font") if tx.get("font") in subs.FONT_SET else "montserrat"
            f = QFont(subs.qt_font((font, next(iter(subs.FONT_SET[font]["files"])))))
            f.setPixelSize(100)
            # libass : la taille demandée est celle de la police entière (montée + descente), pas du « em »
            k = float(tx.get("size", 1.0)) * h * 0.055 / subs.FONT_SET[font]["k"] * r.height() / h / 100
            path = QPainterPath()
            lines = str(tx["text"]).split("\n")
            fm = QFontMetricsF(f)
            lh = subs.FONT_SET[font]["k"] * 100
            top = -lh * len(lines) / 2
            for n, line in enumerate(lines):
                path.addText(QPointF(-fm.horizontalAdvance(line) / 2, top + subs.FONT_SET[font]["asc"] * 100 + n * lh), f, line)
            p.save()
            p.translate(r.x() + float(tx.get("x", 0.5)) * r.width(), r.y() + float(tx.get("y", 0.2)) * r.height())
            p.scale(k, k)
            if self.playing:                                    # entrée et sortie en fondu ; en pause, toujours visible
                p.setOpacity(max(0.0, min(1.0, (self.t - tx["a"]) / 0.15, (tx["b"] - self.t) / 0.15)))
            fs = lh                                             # taille ASS, dans l'unité du tracé
            b = path.boundingRect()
            if tx.get("box"):
                p.strokePath(path, QPen(QColor(0, 0, 0, 190), fs * 0.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            else:
                p.save()                                        # ombre légère décalée, comme à l'export
                p.translate(fs * 0.04, fs * 0.04)
                p.strokePath(path, QPen(QColor(0, 0, 0, 127), fs * 0.14, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.restore()
                p.strokePath(path, QPen(QColor(0, 0, 0), fs * 0.14, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.fillPath(path, QColor(tx.get("color", "#FFFFFF")))
            p.restore()
            ox, oy = r.x() + float(tx.get("x", 0.5)) * r.width(), r.y() + float(tx.get("y", 0.2)) * r.height()
            self._boxes[("text", i)] = QRectF(ox + b.x() * k, oy + b.y() * k, b.width() * k, b.height() * k).adjusted(-8, -6, 8, 6)
        p.restore()

    def _paint_subs(self, p):
        rect, W, H = self.out_frame()
        pr = self.project
        cue = next((c for c in pr.cues() if c.start <= self.t < c.end), None)
        if cue is None or pr.is_removed(self.t):
            return
        self._cue = cue
        k = rect.width() / W
        p.save()
        p.setClipRect(rect)
        p.translate(rect.x(), rect.y())
        p.scale(k, k)
        bx, by, bw, bh = paint_cue(p, pr, cue, W, H, self.t, self._emoji)
        p.restore()
        self._sub_rect = QRectF(rect.x() + bx * k, rect.y() + by * k, bw * k, bh * k).adjusted(-6, -6, 6, 6)

    def _paint_safe(self, p):
        """Repères : ce que l'interface de TikTok recouvre (place approximative)."""
        r, _w, _h = self.out_frame()
        k = r.height() / 1920
        top, bottom, right = SAFE
        p.save()
        p.setClipRect(r)
        veil = QColor(C.accent)
        veil.setAlpha(56)
        for z in (QRectF(r.x(), r.y(), r.width(), top * k),
                  QRectF(r.x(), r.bottom() - bottom * k, r.width(), bottom * k),
                  QRectF(r.right() - right * k, r.y() + 840 * k, right * k, (1920 - 840 - bottom) * k)):
            p.fillRect(z, veil)
        white = QColor(255, 255, 255, 190)
        p.setPen(Qt.NoPen)
        p.setBrush(white)
        for n in range(4):                                       # colonne de boutons
            p.drawEllipse(QPointF(r.right() - right * k / 2, r.y() + (930 + n * 170) * k), 38 * k, 38 * k)
        for n, w in enumerate((330, 640, 520)):                  # nom et légende
            p.drawRect(QRectF(r.x() + 40 * k, r.bottom() - (270 - n * 62) * k, w * k, 24 * k))
        p.restore()

    # ------------------------------------------------------------------ souris
    def _corner(self, r, pos):
        return any(abs(c.x() - pos.x()) <= HANDLE and abs(c.y() - pos.y()) <= HANDLE for c in corners(r))

    def _hit(self, pos):
        """Ce qui est sous la souris : (genre, indice, "corner" | "move"), le plus haut d'abord."""
        if self.sel in self._boxes and self._corner(self._boxes[self.sel], pos):
            return (*self.sel, "corner")
        for (kind, i), r in reversed(list(self._boxes.items())):
            if r.contains(pos):
                return kind, i, "move"
        if not self._sub_rect.isEmpty():
            if self._corner(self._sub_rect, pos):
                return "subs", 0, "corner"
            if self._sub_rect.contains(pos):
                return "subs", 0, "move"
        return None

    def _item(self, kind, i):
        lst = {"text": self.project.texts, "media": self.project.media, "fx": self.project.fx}[kind]
        return lst[i] if 0 <= i < len(lst) else None

    def _split_zone(self, pos):
        rect = self._fit(9, 16)
        if not rect.contains(pos):
            return None
        _top, _cam, game_r = self._split_rects(rect)
        if abs(pos.y() - game_r.top()) < 7:
            return "top"
        return "cam" if pos.y() < game_r.top() else "game"

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton or not self.project:
            return
        pos = e.position()
        hit = self._hit(pos)
        if hit and hit[0] == "subs":
            _rect, W, H = self.out_frame()
            view = self.project.cue_view(self._cue)
            at = view.pos or subs.default_pos(view.st(), W, H)
            self._drag = ("subs", hit[2], pos, list(at), float(view.size), self._cue, self._sub_rect.center())
            self.cue_picked.emit(self._cue.words[0])
        elif hit:
            kind, i, how = hit
            if (kind, i) != self.sel:
                self.item_picked.emit(kind, i)
            self._drag = ("item", how, pos, copy.deepcopy(self._item(kind, i)), kind, i, QRectF(self._boxes[(kind, i)]))
        else:
            if self.sel[0] and not self._editing_zoom():
                self.item_picked.emit("", -1)
            if self.split_on and self.src_size and self._split_zone(pos) == "top":
                self._drag = ("top", "", pos, self.project.frames["top"])
            elif self.tiktok and self.src_size and not self._editing_zoom():
                self._drag = ("box", "", pos, list(self.project.center))
        if self._drag and self._drag[1] != "corner" and self._drag[0] != "top":
            self.setCursor(Qt.ClosedHandCursor)

    def mouseDoubleClickEvent(self, e):
        hit = self._hit(e.position())
        if hit and hit[0] == "text":
            self._drag = None
            self.edit_text.emit(hit[1])

    def _hover(self, pos):
        hit = self._hit(pos)
        tip = ""
        if hit:
            if hit[2] == "corner":
                r = self._sub_rect if hit[0] == "subs" else self._boxes[hit[:2]]
                diag = (pos.x() < r.center().x()) == (pos.y() < r.center().y())
                self.setCursor(Qt.SizeFDiagCursor if diag else Qt.SizeBDiagCursor)
            else:
                self.setCursor(Qt.OpenHandCursor)
                tip = "Glisse pour déplacer, tire un coin pour agrandir"
        elif self.split_on and self._split_zone(pos) == "top":
            self.setCursor(Qt.SizeVerCursor)
        else:
            self.setCursor(Qt.OpenHandCursor if self.tiktok and not self._editing_zoom() else Qt.ArrowCursor)
        if self.toolTip() != tip:
            self.setToolTip(tip)

    @staticmethod
    def _ratio(center, start, pos):
        def dist(q):
            return max(6.0, ((q.x() - center.x()) ** 2 + (q.y() - center.y()) ** 2) ** 0.5)
        return dist(pos) / dist(start)

    def _centered(self, x, y):
        """Aimant au milieu de l'image, avec un trait pour le voir."""
        gx, gy = abs(x - 0.5) < 0.015, abs(y - 0.5) < 0.012
        self._guides = (gx, gy)
        return 0.5 if gx else x, 0.5 if gy else y

    def _set_subs(self, cue, key, value):
        if self.apply_all:
            self.project.set_all(key, value)
        else:
            self.project.set_cue(cue, key, value)

    def mouseMoveEvent(self, e):
        pos = e.position()
        if not self._drag:
            self._hover(pos)
            self.update()
            return
        kind, how, start, c0 = self._drag[:4]
        d = pos - start
        rect, _W, _H = self.out_frame()
        if kind == "subs":
            size0, cue, center = self._drag[4:]
            if how == "corner":
                self._set_subs(cue, "size", round(min(2.0, max(0.5, size0 * self._ratio(center, start, pos))), 2))
            else:
                x, y = self._centered(c0[0] + d.x() / rect.width(), c0[1] + d.y() / rect.height())
                self._guides = (self._guides[0], False)
                y = c0[1] + d.y() / rect.height()
                self._set_subs(cue, "pos", [min(0.95, max(0.05, x)), min(0.97, max(0.03, y))])
            self.subs_moved.emit()
        elif kind == "item":
            self._move_item(how, d, start, pos, c0)
            self.item_edited.emit()
        elif kind == "top":
            self.project.frames["top"] = min(0.6, max(0.2, c0 + d.y() / self._fit(9, 16).height()))
            self.box_moved.emit()
        else:
            t = self._target()
            c = [min(1.0, max(0.0, c0[0] + d.x() / t.width())), min(1.0, max(0.0, c0[1] + d.y() / t.height()))]
            self.project.center = c
            # recentrer la valeur sur la position réelle du cadre (bloqué au bord) : pas de « zone morte » au retour
            sw, sh = self.src_size
            x, y, w, h = self.box()
            self.project.center = [(x + w / 2) / sw, (y + h / 2) / sh]
            self._drag = (kind, how, pos, list(self.project.center))
            self.box_moved.emit()
        self.update()

    def _move_item(self, how, d, start, pos, first):
        kind, i, box = self._drag[4:]
        item = self._item(kind, i)
        if item is None:
            return
        key, lo, hi = {"text": ("size", 0.3, 3.0), "media": ("w", 0.05, 1.0), "fx": ("scale", 1.1, 3.0)}[kind]
        if how == "corner":
            k = self._ratio(box.center(), start, pos)
            v = float(first[key]) / k if kind == "fx" else float(first[key]) * k     # cadre plus petit : zoom plus fort
            item[key] = round(min(hi, max(lo, v)), 3)
            return
        r = self._target() if kind == "fx" else self.out_frame()[0]
        if kind == "fx":                                          # le cadre reste dans l'image
            c = box.center() + d
            hw, hh = box.width() / 2, box.height() / 2
            x = (min(max(c.x(), r.left() + hw), r.right() - hw) - r.x()) / r.width()
            y = (min(max(c.y(), r.top() + hh), r.bottom() - hh) - r.y()) / r.height()
        else:
            x, y = self._centered(float(first["x"]) + d.x() / r.width(), float(first["y"]) + d.y() / r.height())
        item["x"], item["y"] = round(min(1.0, max(0.0, x)), 4), round(min(1.0, max(0.0, y)), 4)

    def mouseReleaseEvent(self, e):
        self._drag = None
        self._guides = (False, False)
        self._hover(e.position())
        self.update()

    def leaveEvent(self, e):
        self.update()


SAMPLE_W, SAMPLE_H = 92, 52


def style_sample(key, dpr=2.0):
    """Vrai rendu d'un modèle de sous-titres, pour la grille de choix."""
    pr = subs.Project(style=key, words=[subs.Word(t, n * 1.0, n + 1.0) for n, t in enumerate(("Ton", "texte"))])
    cue = pr.cues()[-1]
    img = QImage(round(SAMPLE_W * dpr), round(SAMPLE_H * dpr), QImage.Format_RGB32)
    img.fill(QColor("#33444c"))                                 # ni noir ni blanc : contour et ombre se voient
    _placed, _em, (bx, by, bw, bh) = subs.layout(pr, cue, 1080, 1920, subs.qt_measure)
    k = min(img.width() * 0.9 / bw, img.height() * 0.62 / bh)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.translate(img.width() / 2, img.height() / 2)
    p.scale(k, k)
    p.translate(-(bx + bw / 2), -(by + bh / 2))
    paint_cue(p, pr, cue, 1080, 1920, 1.5)
    p.end()
    img.setDevicePixelRatio(dpr)
    return img

