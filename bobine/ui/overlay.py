"""Écran de capture : le bureau figé, une zone à choisir à la souris (ou une fenêtre d'un clic), des annotations en place."""
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QGuiApplication, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QLineEdit, QWidget

from ..annot import Item, paint_item, text_font
from ..screens import force_foreground
from .bars import ActionBar, ConfirmBar, ToolsBar
from .theme import C

HANDLE_HIT = 7
CURSORS = {"tl": Qt.SizeFDiagCursor, "br": Qt.SizeFDiagCursor, "tr": Qt.SizeBDiagCursor, "bl": Qt.SizeBDiagCursor,
           "t": Qt.SizeVerCursor, "b": Qt.SizeVerCursor, "l": Qt.SizeHorCursor, "r": Qt.SizeHorCursor}


class TextEdit(QLineEdit):
    committed = Signal()
    cancelled = Signal()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.committed.emit()
        elif e.key() == Qt.Key_Escape:
            self.cancelled.emit()
        else:
            super().keyPressEvent(e)


class Overlay(QWidget):
    finished = Signal(str, object)     # action (copy | save | saveas | cancel), QImage ou None

    def __init__(self, bg, virt, scale, windows, cfg, mode="capture", ratio=None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.cfg = cfg
        self.record_mode = mode == "record"       # choix de la zone à filmer : ni annotations ni copie
        self.ratio = ratio                        # (largeur, hauteur) imposé, ou None
        self.bg, self.virt, self.scale = bg, virt, scale
        self.windows = [r.translated(-virt.topLeft()) for r in windows]
        self.dim = QPixmap(bg)
        p = QPainter(self.dim)
        p.fillRect(self.dim.rect(), QColor(0, 0, 0, 120))
        p.end()
        self._img = None                       # copie QImage de bg, pour lire la couleur sous le curseur

        self.sel = None                        # QRect (logique, local au bureau virtuel)
        self.hover_win = None
        self.mode = None                       # new | move | resize | draw
        self.items, self.redo_stack, self.cur = [], [], None
        self.tool, self.color, self.pen_w = "select", cfg["color"], cfg["width"]
        self.step_n = 1
        self.edit = None
        self.cur_pos = QPoint(-1, -1)
        self.handle = None
        self.moved = False
        self.closed = False
        self.lens, self.lens_off, self.hover_lens = None, QPointF(), None     # loupe en cours de déplacement / survolée

        self.tools_bar = ToolsBar(self)
        self.action_bar = ActionBar(self, self.color, self.pen_w)
        self.tools_bar.hide()
        self.action_bar.hide()
        self.confirm_bar = ConfirmBar(self)
        self.confirm_bar.hide()
        self.confirm_bar.start.connect(lambda: self.finish("record"))
        self.confirm_bar.cancel.connect(lambda: self.finish("cancel"))
        self.tools_bar.tool_changed.connect(self.set_tool)
        self.action_bar.color_changed.connect(self._set_color)
        self.action_bar.width_changed.connect(self._set_width)
        self.action_bar.undo.connect(self.undo)
        self.action_bar.redo.connect(self.redo)
        self.action_bar.action.connect(self.finish)
        self.setGeometry(virt)

    # ---------- affichage ----------
    def present(self):
        """Affiche l'écran de capture et prend le focus clavier. Renvoie True si Windows l'a donné."""
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()
        return force_foreground(int(self.winId()))

    def paintEvent(self, _):
        p = QPainter(self)
        s = self.scale
        p.drawPixmap(0, 0, self.dim)
        area = self.sel or (self.hover_win if self.mode is None else None)
        if area:
            p.drawPixmap(QRectF(area), self.bg, QRectF(area.x() * s, area.y() * s, area.width() * s, area.height() * s))
            p.setClipRect(area)
            for it in self.items + ([self.cur] if self.cur else []):
                paint_item(p, it, self.bg)
            p.setClipping(False)
            p.setRenderHint(QPainter.Antialiasing, False)
            p.setPen(QPen(QColor(C.accent), 2 if area is self.hover_win and not self.sel else 1))
            p.setBrush(Qt.NoBrush)
            p.drawRect(area.adjusted(-1, -1, 0, 0))
        if self.sel:
            self._paint_handles(p)
            self._paint_size(p)
            self._paint_lens_hint(p)
        elif self.mode is None and not self.hover_win:
            self._paint_hint(p)
        if self.mode in (None, "new", "resize") and (not self.sel or self.mode in ("new", "resize")) and self.cur_pos.x() >= 0:
            self._paint_loupe(p)

    def _handle_points(self):
        r = self.sel
        cx, cy = r.center().x(), r.center().y()
        corners = {"tl": r.topLeft(), "tr": r.topRight(), "br": r.bottomRight(), "bl": r.bottomLeft()}
        if self.ratio:                                           # ratio imposé : seuls les coins redimensionnent
            return corners
        return {**corners, "t": QPoint(cx, r.top()), "r": QPoint(r.right(), cy), "b": QPoint(cx, r.bottom()), "l": QPoint(r.left(), cy)}

    def _paint_handles(self, p):
        p.setRenderHint(QPainter.Antialiasing, False)
        p.setPen(QPen(QColor(C.bg), 1))
        p.setBrush(QColor("#ffffff"))
        for pt in self._handle_points().values():
            p.drawRect(pt.x() - 3, pt.y() - 3, 7, 7)

    def _pill(self, p, text, x, y):
        f = p.font()
        f.setPixelSize(12)
        p.setFont(f)
        w = QFontMetrics(f).horizontalAdvance(text) + 16
        r = QRect(x, y, w, 22)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(C.line2), 1))
        p.setBrush(QColor(C.surface))
        p.drawRoundedRect(r, 5, 5)
        p.setPen(QColor(C.t1))
        p.drawText(r, Qt.AlignCenter, text)

    def _paint_size(self, p):
        r = self.sel
        y = r.top() - 28 if r.top() > 32 else r.top() + 6
        self._pill(p, f"{r.width()} × {r.height()}", max(4, r.left()), y)

    def _paint_lens_hint(self, p):
        """Sous une loupe survolée : son grossissement et le rappel de la molette (jamais dans l'image finale)."""
        it = self.lens or self.hover_lens
        if it is None or self.mode not in (None, "lens_move", "lens_size") or it not in self.items:
            return
        c, r = it.lens()
        text = f"×{it.zoom:g}   ·   molette : zoom   ·   bord : taille"
        f = p.font()
        f.setPixelSize(12)
        w = QFontMetrics(f).horizontalAdvance(text) + 16
        self._pill(p, text, int(min(max(c.x() - w / 2, 4), self.width() - w - 4)), int(min(c.y() + r + 10, self.height() - 28)))

    def _paint_hint(self, p):
        screen = QGuiApplication.screenAt(self.mapToGlobal(self.cur_pos)) or QGuiApplication.primaryScreen()
        g = screen.geometry().translated(-self.virt.topLeft())
        if self.record_mode:
            fmt = f"  ({self.ratio[0]}:{self.ratio[1]})" if self.ratio else ""
            text = f"Glisse pour choisir la zone à filmer{fmt}   ·   Échap pour annuler"
        else:
            text = "Glisse pour choisir une zone, ou clique sur une fenêtre   ·   Échap pour annuler"
        w = QFontMetrics(p.font()).horizontalAdvance(text) + 40
        self._pill(p, text, g.center().x() - w // 2, g.top() + 28)

    def _pixel(self, pos):
        if self._img is None:
            self._img = self.bg.toImage()
        s = self.scale
        x, y = min(max(int(pos.x() * s), 0), self._img.width() - 1), min(max(int(pos.y() * s), 0), self._img.height() - 1)
        return self._img.pixelColor(x, y)

    def _paint_loupe(self, p):
        n, size, s = 15, 120, self.scale
        pos = self.cur_pos
        bx, by = pos.x() + 26, pos.y() + 26
        if bx + size > self.width() - 4:
            bx = pos.x() - 26 - size
        if by + size + 40 > self.height() - 4:
            by = pos.y() - 26 - size - 40
        box = QRect(bx, by, size, size)
        p.setRenderHint(QPainter.SmoothPixmapTransform, False)
        p.drawPixmap(QRectF(box), self.bg, QRectF((pos.x() - n // 2) * s, (pos.y() - n // 2) * s, n * s, n * s))
        cell = size / n
        p.setPen(QPen(QColor("#ffffff"), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(QRectF(box.x() + (n // 2) * cell, box.y() + (n // 2) * cell, cell, cell))
        p.setPen(QPen(QColor(C.line2), 1))
        p.drawRect(box.adjusted(0, 0, -1, -1))
        c = self._pixel(pos)
        info = QRect(bx, by + size, size, 34)
        p.setPen(QPen(QColor(C.line2), 1))
        p.setBrush(QColor(C.surface))
        p.drawRect(info.adjusted(0, 0, -1, -1))
        p.setBrush(c)
        p.drawRect(info.x() + 8, info.y() + 9, 16, 16)
        p.setPen(QColor(C.t1))
        f = p.font()
        f.setPixelSize(12)
        p.setFont(f)
        gx, gy = pos.x() + self.virt.x(), pos.y() + self.virt.y()
        p.drawText(QRect(info.x() + 30, info.y() + 2, size - 34, 16), Qt.AlignVCenter, f"{gx}, {gy}")
        p.setPen(QColor(C.t2))
        p.drawText(QRect(info.x() + 30, info.y() + 16, size - 34, 16), Qt.AlignVCenter, c.name().upper())

    # ---------- barres ----------
    def _layout_bars(self):
        if not self.sel:
            self.tools_bar.hide()
            self.action_bar.hide()
            self.confirm_bar.hide()
            return
        if self.record_mode:
            cb, s = self.confirm_bar, self.sel
            cb.adjustSize()
            y = s.bottom() + 10
            if y + cb.height() > self.height() - 4:
                y = s.top() - cb.height() - 10
            if y < 4:
                y = max(4, s.bottom() - cb.height() - 8)
            cb.move(min(max(4, s.center().x() - cb.width() // 2), max(4, self.width() - cb.width() - 4)), y)
            cb.show()
            cb.raise_()
            return
        s, tb, ab = self.sel, self.tools_bar, self.action_bar
        tb.adjustSize()
        ab.adjustSize()
        x = s.right() + 10
        if x + tb.width() > self.width() - 4:
            x = s.left() - tb.width() - 10
        if x < 4:
            x = max(4, s.right() - tb.width() - 8)
        tb.move(x, min(max(4, s.top()), max(4, self.height() - tb.height() - 4)))
        y = s.bottom() + 10
        if y + ab.height() > self.height() - 4:
            y = s.top() - ab.height() - 10
        if y < 4:
            y = max(4, s.bottom() - ab.height() - 8)
        ab.move(min(max(4, s.right() - ab.width()), max(4, self.width() - ab.width() - 4)), y)
        tb.show()
        ab.show()
        tb.raise_()
        ab.raise_()

    def set_tool(self, key):
        self._commit_text()
        self.tool = key
        self.tools_bar.set_tool(key)

    def _set_color(self, c):
        self.color = c
        self.cfg.set("color", c)

    def _set_width(self, w):
        self.pen_w = w
        self.cfg.set("width", w)

    # ---------- souris ----------
    def _clamp(self, pt):
        return QPoint(min(max(pt.x(), 0), self.width() - 1), min(max(pt.y(), 0), self.height() - 1))

    def _handle_at(self, pos):
        if not self.sel:
            return None
        for name, pt in self._handle_points().items():
            if abs(pos.x() - pt.x()) <= HANDLE_HIT and abs(pos.y() - pt.y()) <= HANDLE_HIT:
                return name
        return None

    def _window_at(self, pos):
        return next((r for r in self.windows if r.contains(pos)), None)

    def mousePressEvent(self, e):
        pos = self._clamp(e.position().toPoint())
        if e.button() == Qt.RightButton:
            if self.sel:
                self.mode, self.lens = None, None        # clic droit en plein tracé : le geste en cours s'arrête aussi
                self._clear_selection()
            else:
                self.finish("cancel")
            return
        if e.button() != Qt.LeftButton:
            return
        self._commit_text()
        h = self._handle_at(pos)
        if self.sel and h:
            self.mode, self.handle = "resize", h
            return
        if self.sel and self.sel.contains(pos):
            it, part = self._lens_hit(pos) if self.tool in ("select", "lens") else (None, None)
            if it is not None:                           # une loupe existante : on la déplace ou on la redimensionne
                c, _ = it.lens()
                self.mode, self.lens, self.lens_off = f"lens_{part}", it, QPointF(pos) - c
                self.setCursor(Qt.SizeAllCursor if part == "move" else CURSORS["br"])
                return
            if self.tool == "select":
                self.mode, self.grab_off = "move", pos - self.sel.topLeft()
                self.setCursor(Qt.SizeAllCursor)
            else:
                self._start_item(pos)
            return
        if self.sel:
            self._clear_selection()
        self.mode, self.origin, self.moved = "new", pos, False

    def mouseMoveEvent(self, e):
        pos = self._clamp(e.position().toPoint())
        self.cur_pos = pos
        if self.mode == "new":
            if (pos - self.origin).manhattanLength() > 3:
                self.moved = True
            if self.moved:
                self.sel = self._ratio_rect(self.origin, pos) if self.ratio else QRect(self.origin, pos).normalized()
        elif self.mode == "move":
            tl = pos - self.grab_off
            tl = QPoint(min(max(tl.x(), 0), self.width() - self.sel.width()), min(max(tl.y(), 0), self.height() - self.sel.height()))
            d = tl - self.sel.topLeft()
            if d != QPoint(0, 0):
                self.sel.moveTopLeft(tl)
                for it in self.items:
                    it.pts = [pt + QPointF(d) for pt in it.pts]
                self._layout_bars()
        elif self.mode == "resize":
            self._resize(pos)
        elif self.mode == "draw":
            self._extend_item(pos)
        elif self.mode in ("lens_move", "lens_size"):
            self._drag_lens(pos)
        else:
            if not self.sel:
                self.hover_win = self._window_at(pos)
            self.hover_lens = self._lens_hit(pos, any_tool=True)[0] if self.sel else None
            self._update_cursor(pos)
        self.update()

    def mouseReleaseEvent(self, e):
        pos = self._clamp(e.position().toPoint())
        mode, self.mode = self.mode, None
        if mode == "new":
            if not self.moved:
                w = self._window_at(pos)
                self.sel = QRect(w & self.rect()) if w else None
            if self.sel and (self.sel.width() < 6 or self.sel.height() < 6):
                self.sel = None
            if self.sel:
                self.set_tool("select")
                self._layout_bars()
        elif mode in ("move", "resize"):
            self._layout_bars()
        elif mode in ("lens_move", "lens_size"):
            self.lens = None
        elif mode == "draw":
            self._finish_item()
        self._update_cursor(pos)
        self.update()

    def mouseDoubleClickEvent(self, e):
        if self.sel and self.tool == "select" and self.sel.contains(e.position().toPoint()):
            self.finish("record" if self.record_mode else "copy")
        else:                                            # deux clics rapides (numéros 1, 2…) : le second compte aussi
            self.mousePressEvent(e)

    def _lens_hit(self, pos, any_tool=False):
        """Loupe sous le curseur : (élément, "move" au centre ou "size" sur le bord), sinon (None, None)."""
        if not any_tool and self.tool not in ("select", "lens"):
            return None, None
        p = QPointF(pos)
        for it in reversed(self.items):
            if it.kind != "lens":
                continue
            c, r = it.lens()
            d = ((p.x() - c.x()) ** 2 + (p.y() - c.y()) ** 2) ** 0.5
            if abs(d - r) <= 8:
                return it, "size"
            if d < r:
                return it, "move"
        return None, None

    def _drag_lens(self, pos):
        it = self.lens
        c, r = it.lens()
        if self.mode == "lens_move":
            new_c = QPointF(pos) - self.lens_off
            new_c = QPointF(min(max(new_c.x(), self.sel.left()), self.sel.right()),
                            min(max(new_c.y(), self.sel.top()), self.sel.bottom()))
            d = new_c - c
            it.pts = [pt + d for pt in it.pts]
        else:
            v = QPointF(pos) - c
            n = (v.x() ** 2 + v.y() ** 2) ** 0.5
            if n > 1:
                radius = min(max(n, 14), 400)
                it.pts = [c, c + QPointF(v.x() / n * radius, v.y() / n * radius)]

    def wheelEvent(self, e):
        """Molette sur une loupe : change son grossissement."""
        it, _ = self._lens_hit(e.position().toPoint(), any_tool=True) if self.sel else (None, None)
        if it is None:
            return super().wheelEvent(e)
        it.zoom = min(max(it.zoom + (0.25 if e.angleDelta().y() > 0 else -0.25), 1.25), 5.0)
        self.hover_lens = it
        self.update()
        e.accept()

    def _update_cursor(self, pos):
        h = self._handle_at(pos)
        it, part = self._lens_hit(pos) if self.sel else (None, None)
        if it is not None:
            self.setCursor(Qt.SizeAllCursor if part == "move" else CURSORS["br"])
        elif h:
            self.setCursor(CURSORS[h])
        elif self.sel and self.sel.contains(pos) and self.tool == "select":
            self.setCursor(Qt.SizeAllCursor)
        else:
            self.setCursor(Qt.CrossCursor)

    def _ratio_rect(self, anchor, pos):
        """Rectangle au ratio imposé, ancré en `anchor`, étiré vers `pos` sans sortir de l'écran."""
        rw, rh = self.ratio
        dx, dy = pos.x() - anchor.x(), pos.y() - anchor.y()
        sx, sy = (1 if dx >= 0 else -1), (1 if dy >= 0 else -1)
        w = min(abs(dx), abs(dy) * rw / rh)
        room_x = (self.width() - 1 - anchor.x()) if sx > 0 else anchor.x()
        room_y = (self.height() - 1 - anchor.y()) if sy > 0 else anchor.y()
        w = min(w, room_x, room_y * rw / rh)
        h = w * rh / rw
        return QRect(anchor, QPoint(round(anchor.x() + sx * w), round(anchor.y() + sy * h))).normalized()

    def _resize(self, pos):
        if self.ratio:
            s = self.sel
            anchor = {"tl": s.bottomRight(), "tr": s.bottomLeft(), "bl": s.topRight(), "br": s.topLeft()}[self.handle]
            r = self._ratio_rect(anchor, pos)
            if r.width() >= 6 and r.height() >= 6:
                self.sel = r
                self._layout_bars()
            return
        r = QRect(self.sel)
        h = self.handle
        if "l" in h:
            r.setLeft(pos.x())
        if "r" in h:
            r.setRight(pos.x())
        if "t" in h:
            r.setTop(pos.y())
        if "b" in h:
            r.setBottom(pos.y())
        r = r.normalized()
        if r.width() >= 6 and r.height() >= 6:
            self.sel = r
            self._layout_bars()

    def _clear_selection(self):
        self._commit_text()
        self.sel, self.hover_win = None, None
        self.items, self.redo_stack, self.cur, self.step_n = [], [], None, 1
        self.set_tool("select")
        self._layout_bars()
        self.update()

    # ---------- annotations ----------
    def _start_item(self, pos):
        if self.tool == "text":
            self._open_text(pos)
            return
        it = Item(self.tool, self.color, self.pen_w, [QPointF(pos)])
        if self.tool == "step":
            it.n = self.step_n
            self.step_n += 1
            self.items.append(it)
            self.redo_stack.clear()
        else:
            self.cur, self.mode = it, "draw"
        self.update()

    def _extend_item(self, pos):
        it = self.cur
        if it.kind in ("pen", "highlight"):
            if (QPointF(pos) - it.pts[-1]).manhattanLength() >= 2:
                it.pts.append(QPointF(pos))
            return
        a, b = it.pts[0], QPointF(pos)
        if QGuiApplication.keyboardModifiers() & Qt.ShiftModifier:
            dx, dy = b.x() - a.x(), b.y() - a.y()
            if it.kind in ("rect", "ellipse", "lens"):
                m = max(abs(dx), abs(dy))
                b = QPointF(a.x() + (m if dx >= 0 else -m), a.y() + (m if dy >= 0 else -m))
            elif it.kind == "arrow":
                b = QPointF(b.x(), a.y()) if abs(dx) >= abs(dy) else QPointF(a.x(), b.y())
        it.pts = [a, b]

    def _finish_item(self):
        it, self.cur = self.cur, None
        if not it:
            return
        ok = len(it.pts) >= 1 if it.kind in ("pen", "highlight") else (len(it.pts) == 2 and
             (it.pts[1] - it.pts[0]).manhattanLength() > 3)
        if ok:
            self.items.append(it)
            self.redo_stack.clear()

    def _open_text(self, pos):
        self._commit_text()
        e = TextEdit(self)
        e.setFont(text_font(self.pen_w))
        e.setStyleSheet(f"QLineEdit {{ color: {self.color}; background: rgba(20,20,20,170); border: 1px dashed {C.accent};"
                        f" border-radius: 3px; padding: 4px; selection-background-color: {C.hover}; }}")
        fm = QFontMetrics(e.font())
        e.setGeometry(pos.x() - 5, pos.y() - 5, 160, fm.height() + 10)
        e.textChanged.connect(lambda t, ed=e: ed.setFixedWidth(max(160, QFontMetrics(ed.font()).horizontalAdvance(t) + 24)))
        e.committed.connect(self._commit_text)
        e.cancelled.connect(self._cancel_text)
        e.show()
        e.setFocus()
        self.edit = e
        self.edit_color, self.edit_width, self.edit_pos = self.color, self.pen_w, QPointF(pos)

    def _commit_text(self):
        e, self.edit = self.edit, None
        if not e:
            return
        text = e.text().strip()
        e.hide()
        e.deleteLater()
        if text:
            self.items.append(Item("text", self.edit_color, self.edit_width, [self.edit_pos], text=text))
            self.redo_stack.clear()
        self.setFocus()
        self.update()

    def _cancel_text(self):
        e, self.edit = self.edit, None
        if e:
            e.hide()
            e.deleteLater()
        self.setFocus()

    def undo(self):
        self._commit_text()
        if self.items:
            it = self.items.pop()
            if it.kind == "step":
                self.step_n = max(1, self.step_n - 1)
            self.redo_stack.append(it)
            self.update()

    def redo(self):
        if self.redo_stack:
            it = self.redo_stack.pop()
            if it.kind == "step":
                self.step_n += 1
            self.items.append(it)
            self.update()

    # ---------- clavier ----------
    def keyPressEvent(self, e):
        key, mods = e.key(), e.modifiers()
        ctrl, shift = bool(mods & Qt.ControlModifier), bool(mods & Qt.ShiftModifier)
        if self.record_mode:                          # choix de la zone à filmer : seulement Entrée (démarrer) et Échap (annuler)
            if key == Qt.Key_Escape:
                self.finish("cancel")
            elif key in (Qt.Key_Return, Qt.Key_Enter) and self.sel:
                self.finish("record")
            return
        if key == Qt.Key_Escape:
            self.finish("cancel")
        elif key in (Qt.Key_Return, Qt.Key_Enter) and self.sel:
            self.finish("copy")
        elif ctrl and key == Qt.Key_C:
            self.finish("copy")
        elif ctrl and key == Qt.Key_S:
            self.finish("saveas" if shift else "save")
        elif ctrl and key == Qt.Key_Z and not shift:
            self.undo()
        elif ctrl and (key == Qt.Key_Y or (key == Qt.Key_Z and shift)):
            self.redo()
        else:
            super().keyPressEvent(e)

    # ---------- résultat ----------
    def result_image(self):
        """La zone choisie avec ses annotations, à la résolution réelle de l'écran."""
        if not self.sel:
            return None
        r, s = self.sel, self.scale
        img = QImage(max(1, round(r.width() * s)), max(1, round(r.height() * s)), QImage.Format_RGB32)
        p = QPainter(img)
        p.scale(s, s)
        p.translate(-r.x(), -r.y())
        p.drawPixmap(QRectF(r), self.bg, QRectF(r.x() * s, r.y() * s, r.width() * s, r.height() * s))
        for it in self.items:
            paint_item(p, it, self.bg)
        p.end()
        return img

    def finish(self, action):
        if self.closed:
            return
        self._commit_text()
        img = None
        if action == "record":
            if not self.sel:
                return
            # la vidéo ne contient pas les annotations : on renvoie la zone (coordonnées du bureau) et l'échelle
            img = (self.sel.translated(self.virt.topLeft()), self.scale)
        elif action != "cancel":
            img = self.result_image()
            if img is None:
                return
        self.closed = True
        self.hide()
        self.finished.emit(action, img)
        self.deleteLater()
