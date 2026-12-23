"""Timeline du Montage : une piste par sorte d'élément (seulement celles qui servent), avec leur nom à gauche.
Vidéo en petites images + onde du son, aimant, morceaux enlevés hachurés ou masqués."""
import copy
import math
import threading
from pathlib import Path

from PySide6.QtCore import Property, QEasingCurve, QObject, QPointF, QPropertyAnimation, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from .. import subs
from ..montage import WAVE_RATE, video_thumb, wave_peaks
from . import icons, motion
from .theme import C


def fmt_time(s, tenths=False):
    s = max(0.0, s)
    if tenths:
        n = int(round(s * 10))                         # arrondi avant de couper : jamais « 0:60,0 »
        return f"{n // 600}:{n % 600 // 10:02d},{n % 10}"
    m, sec = divmod(s, 60)
    return f"{int(m)}:{int(sec):02d}"


class Thumbs(QObject):
    """Petites images de la vidéo, fabriquées une par une en arrière-plan : d'abord ce qui est visible."""
    ready = Signal()
    KEEP = 1200

    def __init__(self, parent=None):
        super().__init__(parent)
        self.path = None
        self.cache = {}
        self._todo = []
        self._failed = set()
        self._cond = threading.Condition()
        self._thread = None
        self._stop = False

    def nearest(self, t, reach):
        img = self.cache.get(t)
        if img is not None:
            return img
        near = min(self.cache, key=lambda k: abs(k - t), default=None)
        return self.cache[near] if near is not None and abs(near - t) <= reach else None

    def want(self, times):
        """Remplace la liste d'attente par ce qui est affiché maintenant."""
        if not self.path or self._stop:
            return
        todo = [t for t in times if t not in self.cache and t not in self._failed]
        with self._cond:
            self._todo = todo[::-1]
            if todo and self._thread is None:
                self._thread = threading.Thread(target=self._work, daemon=True)
                self._thread.start()
            self._cond.notify()

    def _work(self):
        while True:
            with self._cond:
                while not self._todo and not self._stop:
                    self._cond.wait()
                if self._stop:
                    return
                t = self._todo.pop()
            data = video_thumb(self.path, t)
            img = QImage.fromData(data) if data else QImage()
            if self._stop:
                return
            if img.isNull():
                self._failed.add(t)
                continue
            cache = dict(self.cache)
            if len(cache) >= self.KEEP:
                for k in list(cache)[: self.KEEP // 4]:
                    del cache[k]
            cache[t] = img
            self.cache = cache                         # échangé d'un coup : le dessin ne lit jamais un cache à moitié changé
            try:
                self.ready.emit()
            except RuntimeError:                       # fenêtre fermée entre-temps
                return

    def stop(self):
        with self._cond:
            self._stop = True
            self._cond.notify()


class Timeline(QWidget):
    """Blocs à glisser, bords à étirer, traits de coupe à ajuster. Molette : avancer ; Ctrl + molette : zoom."""
    seek = Signal(float)
    changed = Signal()            # sous-titres déplacés ou étirés
    selected = Signal(int)        # phrase choisie (indice), -1 = aucune
    seg_selected = Signal()
    cuts_changed = Signal()       # trait de coupe déplacé
    item_selected = Signal(str, int)   # musique / effet / texte choisi ("", -1 = aucun)
    items_changed = Signal()           # musique / effet / texte déplacé ou étiré
    waves_ready = Signal()
    view_changed = Signal()            # partie visible changée (zoom, défilement)
    rows_changed = Signal()            # une piste est apparue ou a disparu
    track_clicked = Signal(str)        # bouton d'une piste : "v" (son de la vidéo), "s" (sous-titres visibles)

    HEAD, PAD, RULER, GAP = 122, 12, 22, 6
    THUMB_H, WAVE_H = 40, 18
    # clé -> (nom, icône, hauteur)
    TRACKS = {"v": ("Vidéo", "video", 58), "s": ("Sous-titres", "text", 32), "t": ("Textes", "pen", 28),
              "p": ("Médias", "image", 28), "e": ("Effets", "effect", 28), "m": ("Musique", "audio", 38)}
    # teintes sourdes : la couleur vive est réservée à ce qui est choisi
    COLORS = {"fx": "#37313f", "text": "#28363f", "media": "#3a3426", "music": "#20352b"}
    WAVES = {"music": "#6fa287"}
    MAGNET = 8                          # distance d'accroche (pixels)

    def __init__(self):
        super().__init__()
        self.setAccessibleName("Timeline")
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.ClickFocus)
        self.duration = 0.0
        self.pos = 0.0
        self.project = None
        self.cues = []
        self.sel_item = ("", -1)            # un seul choix à la fois : bloc, phrase ou morceau de vidéo
        self.sel_cue = -1
        self.sel_seg = None
        self.snap_on = True
        self.view0, self.view_len = 0.0, 0.0    # en temps affiché (voir _u)
        self._drag = None
        self.src_path = None
        self.aspect = 16 / 9
        self.waves = {}                    # fichier -> onde (None = en calcul ou pas de son)
        self.waves_ready.connect(self.update)
        self.thumbs = Thumbs(self)
        self.thumbs.ready.connect(self.update)
        self._lanes, self._stacks = {}, {}           # blocs en même temps sur une piste : l'un sous l'autre
        self._layer, self._dirty = None, True       # tout sauf la tête de lecture : redessiné seulement si ça change
        self._shown_rows = None
        self._fold = 0.0                    # 0 : morceaux enlevés visibles, 1 : masqués
        self._fold_anim = self._make_anim(b"fold", motion.SLIDE)
        self._closing, self._close_k = None, 1.0     # morceau en train de se refermer
        self._close_anim = self._make_anim(b"closing", motion.SLIDE)
        self._born, self._born_k = None, 1.0         # bloc qui vient d'être ajouté
        self._born_anim = self._make_anim(b"born", motion.APPEAR)
        self._guide, self._guide_k = None, 1.0       # trait de l'aimant
        self._guide_anim = self._make_anim(b"guide", motion.SNAP)
        self._sync_height()

    def _make_anim(self, prop, ms):
        a = QPropertyAnimation(self, prop, self)
        a.setDuration(motion.ms(ms))
        a.setEasingCurve(QEasingCurve.OutCubic)
        return a

    @staticmethod
    def _run(anim, a, b):
        anim.stop()
        anim.setStartValue(float(a))
        anim.setEndValue(float(b))
        anim.start()

    def _prop(name):                          # noqa: N805  (fabrique de propriétés animées)
        def get(self):
            return getattr(self, name)

        def put(self, v):
            setattr(self, name, v)
            if name in ("_fold", "_close_k"):
                self._clamp_view()
                self.view_changed.emit()
            self.update()
        return Property(float, get, put)

    fold, closing, born, guide = _prop("_fold"), _prop("_close_k"), _prop("_born_k"), _prop("_guide_k")

    def update(self, *_):
        self._dirty = True
        super().update()

    # ------------------------------------------------------------------ ondes
    def wave(self, path):
        """Onde du son d'un fichier, calculée une fois en arrière-plan."""
        path = str(path)
        if path not in self.waves:
            self.waves[path] = None

            def work():
                self.waves[path] = wave_peaks(path)
                try:
                    self.waves_ready.emit()
                except RuntimeError:               # fenêtre fermée entre-temps
                    pass
            threading.Thread(target=work, daemon=True).start()
        return self.waves[path]

    def _draw_wave(self, p, r, peaks, src_t, color):
        """Onde dans le rectangle r : src_t(x) donne le moment du fichier pour la colonne x (None = rien)."""
        if peaks is None or r.width() < 2:
            return
        p.setPen(QPen(color, 1))
        mid, half = r.center().y(), r.height() / 2 - 1
        x, x1 = max(r.left(), float(self.HEAD)), min(r.right(), float(self.width()))
        while x < x1:
            t = src_t(x)
            if t is not None:
                i = int(t * WAVE_RATE)
                if 0 <= i < len(peaks):
                    h = max(0.5, peaks[i] / 255 * half)
                    p.drawLine(QPointF(x, mid - h), QPointF(x, mid + h))
            x += 2

    # ------------------------------------------------------------------ vue
    def set_duration(self, d):
        self.duration = max(0.0, d)
        total = self.total()
        self.view0, self.view_len = 0.0, min(total, 60.0) or total
        self.update()
        self.view_changed.emit()

    def set_pos(self, t, follow=False):
        self.pos = t
        u = self._u(t)
        if follow and self.view_len and not (self.view0 <= u <= self.view0 + self.view_len):
            self.view0 = u - self.view_len * 0.1
            self._clamp_view()
            self._dirty = True
            self.view_changed.emit()
        super().update()                                  # seule la tête de lecture a bougé

    def _cuts(self):
        """Morceaux enlevés, dans l'ordre : (début, fin, part masquée 0..1)."""
        if not self.project:
            return []
        out, end = [], 0.0
        for a, b in sorted(self.project.removed):
            a = max(a, end)
            if b > a:
                k = self._fold
                if self._closing and self._closing[0] - 1e-6 <= a and b <= self._closing[1] + 1e-6:
                    k *= self._close_k
                out.append((a, b, k))
                end = b
        return out

    def _u(self, t):
        """Temps de la vidéo → temps affiché (sans les morceaux masqués)."""
        if self._fold <= 0:
            return t
        return t - sum(k * (min(t, b) - a) for a, b, k in self._cuts() if a < t)

    def _src(self, u):
        """Temps affiché → temps de la vidéo."""
        if self._fold <= 0:
            return u
        t0 = u0 = 0.0
        for a, b, k in self._cuts():
            if u < u0 + (a - t0):
                break
            u0 += a - t0
            ln = (b - a) * (1 - k)
            if ln > 1e-9 and u < u0 + ln:
                return a + (u - u0) / (1 - k)
            u0 += ln
            t0 = b
        return t0 + (u - u0)

    def total(self):
        return max(0.0, self._u(self.duration))

    def _clamp_view(self):
        total = self.total()
        self.view_len = min(self.view_len, total)
        self.view0 = min(max(0.0, self.view0), max(0.0, total - self.view_len))

    def _track_w(self):
        return max(1, self.width() - self.HEAD - self.PAD)

    def _x(self, t):
        return self.HEAD + self._track_w() * ((self._u(t) - self.view0) / self.view_len if self.view_len else 0)

    def _t_free(self, x):
        return self._src(self.view0 + (x - self.HEAD) / self._track_w() * self.view_len)

    def _t(self, x):
        return min(self.duration, max(0.0, self._t_free(x)))

    def hide_cuts(self, on, animate=True):
        if animate and self.isVisible():
            self._run(self._fold_anim, self._fold, 1.0 if on else 0.0)
        else:
            self._fold_anim.stop()
            self.fold = 1.0 if on else 0.0

    def close_gap(self, seg):
        """Morceau qui vient d'être enlevé : s'il est masqué, les blocs suivants glissent à sa place."""
        if self._fold >= 1.0:
            self._closing = seg
            self._run(self._close_anim, 0.0, 1.0)

    def fit(self):
        self.view0, self.view_len = 0.0, self.total()
        self.update()
        self.view_changed.emit()

    MIN_VIEW = 2.0

    def zoom_level(self):
        """0 (toute la vidéo) à 1 (le plus près)."""
        total = self.total()
        if total <= self.MIN_VIEW or not self.view_len:
            return 0.0
        return min(1.0, max(0.0, math.log(total / self.view_len) / math.log(total / self.MIN_VIEW)))

    def set_zoom(self, k):
        """Zoom autour de la tête de lecture si elle est visible, sinon du milieu."""
        total = self.total()
        if total <= self.MIN_VIEW:
            return
        u = self._u(self.pos)
        at = (u - self.view0) / self.view_len if self.view_len else 0.5
        if not 0 <= at <= 1:
            at, u = 0.5, self.view0 + self.view_len / 2
        self.view_len = total * (self.MIN_VIEW / total) ** min(1.0, max(0.0, k))
        self.view0 = u - at * self.view_len
        self._clamp_view()
        self.update()
        self.view_changed.emit()

    def scroll_to(self, u0):
        self.view0 = u0
        self._clamp_view()
        self.update()

    # ------------------------------------------------------------------ pistes
    def _used(self):
        pr, used = self.project, ["v"]
        if pr:
            used += [k for k, on in (("s", pr.words), ("t", pr.texts), ("p", pr.media), ("e", pr.fx), ("m", pr.music)) if on]
        return used

    def _all_rows(self):
        """Pistes affichées, de haut en bas : seulement celles qui contiennent quelque chose."""
        out, y = {}, self.RULER + 4
        for key in self._used():
            h = self._track_h(key)
            out[key] = QRectF(self.HEAD, y, self._track_w(), h)
            y += h + self.GAP
        return out

    def needed_height(self):
        return int(self.RULER + 4 + sum(self._track_h(k) + self.GAP for k in self._used()) + 4)

    def _track_h(self, key):
        return self.TRACKS[key][2] * self._stacks.get(key, 1)

    def _stack_items(self):
        """Range sur plusieurs étages les blocs d'une piste qui se chevauchent : aucun n'en cache un autre."""
        self._lanes, ends = {}, {}
        for kind, i, a, b, row, _n in sorted(self._items(), key=lambda x: (x[2], x[1])):
            floors = ends.setdefault(row, [])
            n = next((n for n, end in enumerate(floors) if a >= end - 1e-3), len(floors))
            if n == len(floors):
                floors.append(b)
            floors[n] = b
            self._lanes[(kind, i)] = n
        self._stacks = {row: max(1, len(f)) for row, f in ends.items()}

    def _item_row(self, rows, kind, i, row):
        """Bande de la piste où se trouve ce bloc."""
        r = rows[row]
        h = self.TRACKS[row][2]
        n = min(self._lanes.get((kind, i), 0), self._stacks.get(row, 1) - 1)
        return QRectF(r.x(), r.y() + n * h, r.width(), h)

    def _sync_height(self):
        if self._drag is None:                       # pendant un glisser, les étages ne bougent pas
            self._stack_items()
        rows = tuple((k, self._track_h(k)) for k in self._used())
        if rows != self._shown_rows:
            self._shown_rows = rows
            self.setMinimumHeight(self.needed_height())
            self.rows_changed.emit()

    def refresh(self):
        """Contenu changé : pistes utiles et dessin."""
        self._sync_height()
        self.update()

    def _track_btn(self, key, row):
        return QRectF(self.HEAD - 34, row.center().y() - 16, 32, 32) if key in ("v", "s") else QRectF()

    def _items(self):
        """Blocs des pistes effets / textes / musique : (genre, indice, début, fin, piste, texte) en temps d'origine."""
        if not self.project or not self.duration:
            return []
        pr, d, out = self.project, self.duration, []
        for i, f in enumerate(pr.fx):
            if f["kind"] == "zoom":
                name = f"Zoom ×{float(f['scale']):.1f}".replace(".", ",")
            elif f["kind"] == "speed":
                name = f"Vitesse ×{float(f['rate']):g}".replace(".", ",")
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

    # ------------------------------------------------------------------ dessin
    def resizeEvent(self, e):
        self._dirty = True
        super().resizeEvent(e)

    def paintEvent(self, _):
        dpr = self.devicePixelRatioF()
        size = self.size() * dpr
        if self._dirty or self._layer is None or self._layer.size() != size:
            self._dirty = False
            self._layer = QPixmap(size)
            self._layer.setDevicePixelRatio(dpr)
            self._layer.fill(Qt.transparent)
            lp = QPainter(self._layer)
            lp.setFont(self.font())
            self._paint_tracks(lp)
            lp.end()
        p = QPainter(self)
        p.drawPixmap(0, 0, self._layer)
        if not self.duration:
            return
        x = self._x(self.pos)
        if self.HEAD - 1 <= x <= self.width():
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C.t1))
            p.drawRect(QRectF(x - 1, 6, 2, self.needed_height() - 8))
            p.drawRoundedRect(QRectF(x - 6, 2, 12, 10), 3, 3)

    def _paint_tracks(self, p):
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        rows = self._all_rows()
        f = QFont(p.font())
        f.setPixelSize(12)
        p.setFont(f)
        pr = self.project
        for key, r in rows.items():
            name, ic, _h = self.TRACKS[key]
            p.drawPixmap(QPointF(2, r.center().y() - 8), icons.pixmap(ic, C.t2, 16))
            p.setPen(QColor(C.t2))
            p.drawText(QRectF(24, r.y(), self.HEAD - 56, r.height()), Qt.AlignVCenter | Qt.AlignLeft, name)
            b = self._track_btn(key, r)
            if not b.isNull() and pr:
                on = pr.voice > 0 if key == "v" else pr.show_subs
                sign = ("volume" if on else "mute") if key == "v" else ("eye" if on else "eye-off")
                p.drawPixmap(QPointF(b.center().x() - 8, b.center().y() - 8), icons.pixmap(sign, C.t2 if on else C.accent, 16))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C.surface))
            p.drawRoundedRect(r, 3, 3)
        if not self.duration:
            return
        p.setClipRect(QRectF(self.HEAD, 0, self._track_w(), self.height()))
        self._paint_ruler(p)
        if pr:
            self._paint_video(p, rows["v"])
            if "s" in rows:
                self._paint_cues(p, rows["s"])
            self._paint_items(p, rows)
        if self._guide is not None:
            x = self._x(self._guide)
            col = QColor(C.accent)
            col.setAlphaF(max(0.0, min(1.0, self._guide_k)))
            p.setPen(QPen(col, 1.5))
            p.drawLine(QPointF(x, self.RULER), QPointF(x, self.needed_height()))

    def _paint_ruler(self, p):
        room = max(2, self._track_w() / 74)
        step = next(s for s in (0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 1e9) if self.view_len / s <= room)
        u = int(self.view0 / step) * step
        while u <= self.view0 + self.view_len:
            x = self.HEAD + self._track_w() * (u - self.view0) / self.view_len
            p.setPen(QColor(C.line2))
            p.drawLine(QPointF(x, self.RULER - 5), QPointF(x, self.RULER))
            p.setPen(QColor(C.t3))
            p.drawText(QPointF(x + 4, self.RULER - 6), fmt_time(u, step < 1))
            u += step

    def _paint_video(self, p, rv):
        tw = self.THUMB_H * min(3.0, max(0.4, self.aspect))
        per_px = self.view_len / self._track_w()
        q = 2.0 ** math.floor(math.log2(max(0.1, tw * per_px)))        # images prises à des moments ronds : réutilisables
        wants = []
        for a, b, removed in self.project.segments(self.duration):
            x0, x1 = self._x(a), self._x(b)
            if x1 - x0 < 0.5:                                # morceau masqué : un petit repère à l'endroit de la coupe
                if removed and self.HEAD <= x0 <= self.width():
                    m = QPainterPath()
                    m.moveTo(x0 - 5, rv.y() - 1)
                    m.lineTo(x0 + 5, rv.y() - 1)
                    m.lineTo(x0, rv.y() + 6)
                    m.closeSubpath()
                    p.fillPath(m, QColor(C.t1))
                continue
            r = QRectF(x0 + 1, rv.y(), max(1.0, x1 - x0 - 2), rv.height())
            if r.right() < self.HEAD or r.left() > self.width():
                continue
            p.save()
            clip = QPainterPath()
            clip.addRoundedRect(r, 3, 3)
            p.setClipPath(clip, Qt.IntersectClip)
            p.fillRect(r, QColor("#1d2326"))
            n = max(0, int((self.HEAD - r.x()) // tw))
            while r.x() + n * tw < min(r.right(), self.width()):
                x = r.x() + n * tw
                t = min(max(a, self._t_free(x + tw / 2)), b)
                k = min(round(t / q) * q, max(0.0, self.duration - 0.1))
                wants.append(k)
                img = self.thumbs.nearest(k, q * 4)
                if img is not None:
                    p.drawImage(QRectF(x, rv.y(), tw, self.THUMB_H), img)
                n += 1
            if self.src_path and self.project.voice > 0:
                self._draw_wave(p, QRectF(r.x(), rv.y() + self.THUMB_H, r.width(), self.WAVE_H), self.wave(self.src_path),
                                self._t, QColor("#7f929c"))
            if removed:
                p.fillRect(r, QColor(20, 20, 20, 200))
                p.fillRect(r, QBrush(QColor(C.t3), Qt.BDiagPattern))
            p.restore()
            if self.sel_seg and abs(self.sel_seg[0] - a) < 1e-6 and abs(self.sel_seg[1] - b) < 1e-6:
                p.setPen(QPen(QColor(C.accent), 2))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 3, 3)
        self.thumbs.want(list(dict.fromkeys(wants)))
        for k in self.project.trans:                          # transitions : losange sur le trait de coupe
            x, y = self._x(float(k)), rv.y() + self.THUMB_H / 2
            d = QPainterPath()
            d.moveTo(x, y - 7)
            d.lineTo(x + 7, y)
            d.lineTo(x, y + 7)
            d.lineTo(x - 7, y)
            d.closeSubpath()
            p.setPen(QPen(QColor(C.bg), 2))
            p.setBrush(QColor(C.t1))
            p.drawPath(d)

    def _paint_cues(self, p, rs):
        p.setOpacity(1.0 if self.project.show_subs else 0.45)
        for n, c in enumerate(self.cues):
            x0, x1 = self._x(c.start), self._x(c.end)
            if x1 < self.HEAD or x0 > self.width() or x1 - x0 < 0.5:
                continue
            r = QRectF(x0, rs.y() + 1, max(3.0, x1 - x0 - 2), rs.height() - 2)
            sel = n == self.sel_cue
            p.setPen(QPen(QColor(C.accent), 2) if sel else Qt.NoPen)
            p.setBrush(QColor(C.line2 if sel else C.hover))
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1) if sel else r, 3, 3)
            self._name(p, r, " ".join(self.project.words[i].t for i in c.words))
        p.setOpacity(1.0)

    @staticmethod
    def _name(p, r, text, top=False):
        if r.width() > 24:
            p.setPen(QColor(C.t1))
            p.drawText(r.adjusted(8, 2 if top else 0, -6, 0), (Qt.AlignTop if top else Qt.AlignVCenter) | Qt.AlignLeft,
                       p.fontMetrics().elidedText(text, Qt.ElideRight, int(r.width() - 14)))

    def _paint_items(self, p, rows):
        for kind, i, a, b, row, name in self._items():
            rr = self._item_row(rows, kind, i, row) if row in rows else None
            x0, x1 = self._x(a), self._x(b)
            if rr is None or x1 < self.HEAD or x0 > self.width():
                continue
            r = QRectF(x0, rr.y() + 1, max(4.0, x1 - x0 - 1), rr.height() - 2)
            if self._born == (kind, i) and self._born_k < 1:
                p.setOpacity(self._born_k)
                r.translate(0, 6 * (1 - self._born_k))
            sel = self.sel_item == (kind, i)
            p.setPen(QPen(QColor(C.accent), 2) if sel else Qt.NoPen)
            p.setBrush(QColor(self.COLORS[kind]))
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1) if sel else r, 3, 3)
            if kind == "music":
                m, d = self.project.music[i], self.duration

                def mt(x, m=m, d=d):
                    o = self.project.to_out(self._t(x), d) - float(m["at"])
                    return o + float(m.get("trim", 0.0)) if 0 <= o <= float(m["len"]) else None
                self._draw_wave(p, r.adjusted(1, 15, -1, -1), self.wave(m["path"]), mt, QColor(self.WAVES["music"]))
            self._name(p, r, name, top=kind == "music")
            p.setOpacity(1.0)

    # ------------------------------------------------------------------ souris
    def _item_at(self, pos):
        rows = self._all_rows()
        for kind, i, a, b, row, _n in reversed(self._items()):
            if row not in rows or not self._item_row(rows, kind, i, row).adjusted(0, -2, 0, 2).contains(pos):
                continue
            x0, x1 = self._x(a), self._x(b)
            if x0 - 4 <= pos.x() <= x1 + 4:
                edge = "l" if abs(pos.x() - x0) <= 6 else "r" if abs(pos.x() - x1) <= 6 else "m"
                return kind, i, edge
        return None

    def _cue_at(self, pos):
        rs = self._all_rows().get("s")
        if rs is None or not rs.adjusted(0, -2, 0, 2).contains(pos):
            return -1, None
        for n, c in enumerate(self.cues):
            x0, x1 = self._x(c.start), self._x(c.end)
            if x1 - x0 >= 0.5 and x0 - 5 <= pos.x() <= x1 + 5:
                edge = "l" if abs(pos.x() - x0) <= 6 else "r" if abs(pos.x() - x1) <= 6 else "m"
                return n, edge
        return -1, None

    def _split_at(self, pos):
        """Trait de coupe sous la souris (piste vidéo), ou None."""
        rv = self._all_rows()["v"]
        if not self.project or not rv.adjusted(0, -2, 0, 2).contains(pos):
            return None
        near = [(abs(self._x(t) - pos.x()), t) for t in self.project.splits]
        near = [x for x in near if x[0] <= 5]
        if not near or (self._fold > 0 and sum(1 for x in near if x[0] <= near[0][0] + 1) > 1):
            return None                                    # morceau masqué : les deux bords sont au même endroit
        return min(near)[1]

    def _list(self, kind):
        return {"fx": self.project.fx, "text": self.project.texts, "music": self.project.music, "media": self.project.media}[kind]

    def choose(self, item=("", -1), cue=-1, seg=None):
        """Un seul élément choisi à la fois : Suppr et Dupliquer agissent toujours sur ce qui est surligné."""
        self.sel_item, self.sel_cue, self.sel_seg = item, cue, seg
        self.update()

    def has_choice(self):
        return bool(self.sel_item[0]) or self.sel_cue >= 0 or self.sel_seg is not None

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton or not self.duration:
            return
        pos = e.position()
        rows = self._all_rows()
        if pos.x() < self.HEAD:
            for key, r in rows.items():
                if self._track_btn(key, r).contains(pos):
                    self.track_clicked.emit(key)
            return
        cut = self._split_at(pos)
        if cut is not None:
            self._drag = ("split", cut)
            return
        hit = self._item_at(pos)
        if hit:
            kind, i, edge = hit
            self.choose(item=(kind, i))
            self.seg_selected.emit()
            self.item_selected.emit(kind, i)
            a, b = next((x[2], x[3]) for x in self._items() if x[:2] == (kind, i))
            self._drag = ("item", kind, i, edge, pos.x(), dict(self._list(kind)[i]), a, b)
            return
        had_item = bool(self.sel_item[0])
        n, edge = self._cue_at(pos)
        if n >= 0:
            c = self.cues[n]
            self.choose(cue=n)
            if had_item:
                self.item_selected.emit("", -1)
            self.seg_selected.emit()
            self.selected.emit(n)
            self._drag = ("cue", edge, pos.x(), copy.deepcopy(self.project.words), list(c.words), c.start, c.end)
            return
        t = self._t(pos.x())
        if rows["v"].contains(pos) and self.project:
            seg = next(((a, b) for a, b, _r in self.project.segments(self.duration)
                        if a <= t < b and self._x(b) - self._x(a) >= 0.5), None)
            self.choose(seg=seg)
        elif pos.y() > self.RULER:                              # à côté : plus rien de choisi
            self.choose()
        if had_item and not self.sel_item[0]:
            self.item_selected.emit("", -1)
        self.seg_selected.emit()
        self._drag = ("seek",)
        self.seek.emit(t)

    def mouseMoveEvent(self, e):
        pos = e.position()
        if not self._drag:
            if pos.x() < self.HEAD:
                self.setCursor(Qt.PointingHandCursor if any(self._track_btn(k, r).contains(pos) for k, r in
                                                            self._all_rows().items()) else Qt.ArrowCursor)
                return
            n, edge = self._cue_at(pos)
            hit = self._item_at(pos)
            if hit:
                edge = hit[2]
            self.setCursor(Qt.SizeHorCursor if edge in ("l", "r") or self._split_at(pos) is not None
                           else Qt.OpenHandCursor if edge == "m" else Qt.PointingHandCursor)
            return
        if self._drag[0] == "seek":
            self.seek.emit(self._t(pos.x()))
        elif self._drag[0] == "item":
            self._drag_item(pos)
        elif self._drag[0] == "split":
            self._drag_split(pos)
        else:
            self._drag_cue(pos)

    # aimant : le bord le plus proche d'un repère s'y colle
    def _marks(self, skip=None, head=True):
        """Repères de l'aimant : bords de la vidéo, coupes, tête de lecture, bords des autres blocs et des phrases."""
        out = [0.0, self.duration] + list(self.project.splits) + ([self.pos] if head else [])
        for x in self._items():
            if x[:2] != skip:
                out += [x[2], x[3]]
        for n, c in enumerate(self.cues):
            if ("cue", n) != skip:
                out += [c.start, c.end]
        return out

    def _snap(self, edges, skip=None, head=True):
        """Décalage (s) à ajouter pour coller l'un des bords au repère le plus proche, 0 sinon."""
        best, mark = None, None
        if self.snap_on:
            marks = self._marks(skip, head)
            for t in edges:
                x = self._x(t)
                for m in marks:
                    d = abs(self._x(m) - x)
                    if d <= self.MAGNET and (best is None or d < best[0]):
                        best, mark = (d, m - t), m
        self._show_guide(mark)
        return best[1] if best else 0.0

    def _show_guide(self, mark):
        if mark != self._guide:
            self._guide = mark
            if mark is not None:
                self._run(self._guide_anim, 0.0, 1.0)
            self.update()

    def _drag_split(self, pos):
        cur = self._drag[1]
        others = [t for t in self.project.splits if abs(t - cur) > 1e-6]
        lo = max([0.0] + [t for t in others if t < cur]) + 0.1
        hi = min([self.duration] + [t for t in others if t > cur]) - 0.1
        want = self._t(pos.x())
        if self._fold <= 0:
            keep, self.project.splits = self.project.splits, others       # ne pas se coller à soi-même
            want += self._snap([want], head=False)
            self.project.splits = keep
        new = round(min(max(want, lo), hi), 3)
        if lo < hi and abs(new - cur) > 1e-6:
            self.project.move_split(cur, new)
            self._drag = ("split", new)
            self.sel_seg = None
            self.seek.emit(new)
            self.cuts_changed.emit()

    def _drag_cue(self, pos):
        _k, edge, x0, snap, idx, a, b = self._drag
        self.project.words = copy.deepcopy(snap)
        dt = self._t_free(pos.x()) - self._t_free(x0)
        dt += self._snap([a + dt, b + dt] if edge == "m" else [a + dt] if edge == "l" else [b + dt], ("cue", self.sel_cue))
        cue = subs.Cue(idx, a, b)
        if edge == "m":
            self.project.shift(cue, dt, 0.0, self.duration)
        elif edge == "l":
            self.project.retime(cue, min(max(0.0, a + dt), b - 0.1), b)
        else:
            self.project.retime(cue, a, max(min(self.duration, b + dt), a + 0.1))
        self.changed.emit()

    def _drag_item(self, pos):
        _k, kind, i, edge, x0, snap, sa, sb = self._drag
        dt = self._t_free(pos.x()) - self._t_free(x0)
        dt += self._snap([sa + dt, sb + dt] if edge == "m" else [sa + dt] if edge == "l" else [sb + dt], (kind, i))
        pr, d = self.project, self.duration
        item = self._list(kind)[i]
        if kind != "music":
            a, b = snap["a"], snap["b"]
            if edge == "m":
                dt = min(max(dt, -a), d - b)
                item["a"], item["b"] = round(a + dt, 3), round(b + dt, 3)
            elif edge == "l":
                item["a"] = round(min(max(0.0, a + dt), b - 0.2), 3)
            else:
                item["b"] = round(max(min(d, b + dt), a + 0.2), 3)
        else:
            at, ln, trim = float(snap["at"]), float(snap["len"]), float(snap.get("trim", 0))
            flen = float(snap.get("file_len") or 1e9)
            total = pr.out_len(d)
            if edge == "m":
                item["at"] = round(min(max(0.0, pr.to_out(sa + dt, d)), max(0.0, total - 0.2)), 3)
            elif edge == "r":
                end = pr.to_out(sb + dt, d)
                item["len"] = round(min(max(0.3, end - at), flen - trim), 3)
            else:
                new_at = min(max(0.0, pr.to_out(sa + dt, d)), at + ln - 0.3)
                delta = new_at - at
                if trim + delta < 0:
                    delta = -trim
                    new_at = at + delta
                item["at"], item["trim"], item["len"] = round(new_at, 3), round(trim + delta, 3), round(ln - delta, 3)
        self.update()

    def mouseReleaseEvent(self, e):
        drag, self._drag = self._drag, None
        self._show_guide(None)
        if not drag:
            return
        if drag[0] == "item":
            self.items_changed.emit()
        elif drag[0] == "split":
            self.seg_selected.emit()
        elif drag[0] == "cue":
            self.changed.emit()

    def mouseDoubleClickEvent(self, e):
        n, _ = self._cue_at(e.position())
        if n >= 0:
            self.selected.emit(-2 - n)         # double-clic : corriger le texte (voir MontageWindow._cue_clicked)

    def wheelEvent(self, e):
        if not self.duration:
            return
        d = (e.angleDelta().y() or e.angleDelta().x()) / 120
        if e.modifiers() & Qt.ControlModifier:
            at = (e.position().x() - self.HEAD) / self._track_w()
            u = self.view0 + at * self.view_len
            self.view_len = min(self.total(), max(self.MIN_VIEW, self.view_len * (0.8 ** d)))
            self.view0 = u - at * self.view_len
        else:
            self.view0 -= d * self.view_len * 0.15
        self._clamp_view()
        self.update()
        self.view_changed.emit()
        e.accept()

    def appear(self, kind, i):
        """Petit fondu du bloc qui vient d'être ajouté."""
        self._born = (kind, i)
        self._run(self._born_anim, 0.0, 1.0)
