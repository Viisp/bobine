"""Annotations : modèle et dessin. Les mêmes fonctions servent à l'aperçu en direct et à l'image finale."""
import math
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPolygonF

TOOLS = ("pen", "highlight", "arrow", "rect", "ellipse", "text", "step", "blur", "lens")
BLUR_CELL = 10   # taille des carrés du flou, en pixels logiques


@dataclass
class Item:
    kind: str
    color: str
    width: float
    pts: list = field(default_factory=list)     # QPointF, coordonnées logiques du bureau virtuel
    text: str = ""
    n: int = 0
    zoom: float = 2.0                           # grossissement de la loupe

    def lens(self):
        """(centre, rayon) d'une loupe : le premier point est le centre, le dernier fixe le rayon."""
        c = self.pts[0]
        return c, math.hypot(self.pts[-1].x() - c.x(), self.pts[-1].y() - c.y())

    def rect(self):
        a, b = self.pts[0], self.pts[-1]
        return QRectF(a, b).normalized()


def _contrast(color):
    c = QColor(color)
    return QColor("#111111") if (0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()) > 150 else QColor("#ffffff")


def text_font(width):
    f = QFont("Segoe UI", 1)
    f.setPixelSize(int(12 + width * 3.5))
    f.setWeight(QFont.DemiBold)
    return f


def paint_item(p, it, bg):
    """Dessine un élément. `bg` : pixmap du bureau (dpr = échelle), sert au flou et à la loupe."""
    if not it.pts:
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    col = QColor(it.color)
    pen = QPen(col, it.width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)

    if it.kind in ("pen", "highlight"):
        if it.kind == "highlight":
            col.setAlpha(95)
            pen = QPen(col, it.width * 4.5, Qt.SolidLine, Qt.FlatCap, Qt.RoundJoin)
        path = QPainterPath(it.pts[0])
        if len(it.pts) == 1:
            path.lineTo(it.pts[0] + QPointF(0.01, 0))
        for a, b in zip(it.pts[1:], it.pts[2:]):            # courbe lissée par les milieux
            path.quadTo(a, (a + b) / 2)
        path.lineTo(it.pts[-1])
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

    elif it.kind == "arrow":
        a, b = it.pts[0], it.pts[-1]
        d = b - a
        length = math.hypot(d.x(), d.y())
        if length > 1:
            ux, uy = d.x() / length, d.y() / length
            head = max(12.0, it.width * 4.5)
            base = QPointF(b.x() - ux * head * 0.8, b.y() - uy * head * 0.8)
            p.setPen(pen)
            p.drawLine(a, base)
            side = QPointF(-uy, ux) * head * 0.5
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            p.drawPolygon(QPolygonF([b, base + side, base - side]))

    elif it.kind in ("rect", "ellipse"):
        p.setPen(QPen(col, it.width, Qt.SolidLine, Qt.SquareCap, Qt.MiterJoin if it.kind == "rect" else Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        r = it.rect()
        p.drawRect(r) if it.kind == "rect" else p.drawEllipse(r)

    elif it.kind == "text":
        p.setFont(text_font(it.width))
        p.setPen(col)
        fm = QFontMetricsF(p.font())
        for i, line in enumerate(it.text.split("\n")):
            p.drawText(QPointF(it.pts[0].x(), it.pts[0].y() + fm.ascent() + i * fm.lineSpacing()), line)

    elif it.kind == "step":
        r = 11 + it.width * 1.6
        c = it.pts[0]
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawEllipse(c, r, r)
        f = QFont("Segoe UI", 1)
        f.setPixelSize(int(r * 1.15))
        f.setWeight(QFont.Bold)
        p.setFont(f)
        p.setPen(_contrast(it.color))
        p.drawText(QRectF(c.x() - r, c.y() - r, r * 2, r * 2), Qt.AlignCenter, str(it.n))

    elif it.kind == "blur" and bg is not None:
        r = it.rect()
        if r.width() >= 2 and r.height() >= 2:
            s = bg.devicePixelRatio()
            src = bg.copy(int(r.x() * s), int(r.y() * s), max(1, int(r.width() * s)), max(1, int(r.height() * s))).toImage()
            small = src.scaled(max(1, int(r.width() / BLUR_CELL)), max(1, int(r.height() / BLUR_CELL)),
                               Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            p.setRenderHint(QPainter.SmoothPixmapTransform, False)
            p.drawImage(r, small.scaled(src.size(), Qt.IgnoreAspectRatio, Qt.FastTransformation))

    elif it.kind == "lens" and bg is not None:
        c, radius = it.lens()
        if radius >= 6:
            s = bg.devicePixelRatio()
            half = radius / it.zoom                              # on lit une zone `zoom` fois plus petite que la loupe
            path = QPainterPath()
            path.addEllipse(c, radius, radius)
            p.setClipPath(path)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawPixmap(QRectF(c.x() - radius, c.y() - radius, radius * 2, radius * 2), bg,
                         QRectF((c.x() - half) * s, (c.y() - half) * s, half * 2 * s, half * 2 * s))
            p.setClipping(False)
            p.setBrush(Qt.NoBrush)                               # liseré neutre : blanc fin sur filet sombre, lisible partout
            p.setPen(QPen(QColor(0, 0, 0, 110), 4))
            p.drawEllipse(c, radius + 1, radius + 1)
            p.setPen(QPen(QColor(255, 255, 255, 240), 2))
            p.drawEllipse(c, radius, radius)
    p.restore()
