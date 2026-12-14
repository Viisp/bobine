"""Icône « verre » : tuile verre vermillon et symbole en verre blanc, générée par Tom (déc. 2026) et enregistrée dans
assets/logo-verre-source.png (fond blanc). On repère la tuile orange, on la recadre en carré, puis on rend
transparent tout ce qui est hors de la tuile (fond et ombre). Écrit le logo PNG (1024 px) et l'icône Windows (16 à 256 px)."""
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter
from scipy import ndimage

ASSETS = Path(__file__).resolve().parent
SOURCE = ASSETS / "logo-verre-source.png"
PNG_NAME, ICO_NAME = "logo.png", "app.ico"
N = 1024


def orange_of(a):
    """Pixels nettement orange (la tuile), pas le fond blanc ni le symbole en verre clair."""
    a = a.astype(np.int16)
    return (a[..., 0] > 150) & (a[..., 0] - a[..., 2] > 80)


def tile_box(img):
    """Cadre de la tuile : lignes et colonnes où l'orange occupe au moins la moitié de la largeur maximale
    (écarte le halo et l'ombre sous la tuile)."""
    o = orange_of(np.asarray(img))
    cols, rows = o.sum(axis=0), o.sum(axis=1)
    xs = np.nonzero(cols > 0.5 * cols.max())[0]
    ys = np.nonzero(rows > 0.5 * rows.max())[0]
    return xs.min(), ys.min(), xs.max() + 1, ys.max() + 1


def main():
    src = Image.open(SOURCE).convert("RGB")
    x0, y0, x1, y1 = tile_box(src)
    side = min(x1 - x0, y1 - y0)          # la tuile est carrée : une ombre orange peut allonger un côté
    cx, cy = x0 + side / 2, y0 + side / 2
    pad = side * 0.04
    box = (cx - side / 2 - pad, cy - side / 2 - pad, cx + side / 2 + pad, cy + side / 2 + pad)
    margin = int(N * 0.04)
    inner = N - 2 * margin
    tile = src.resize((inner, inner), Image.LANCZOS, box=box)

    # masque : la plus grande tache orange, trous bouchés (le symbole en verre reste), limitée au carré
    # de la tuile pour couper l'ombre portée ; contour adouci.
    lab, _ = ndimage.label(orange_of(np.asarray(tile)))
    solid = ndimage.binary_fill_holes(lab == np.argmax(np.bincount(lab.ravel())[1:]) + 1)
    solid = ndimage.binary_opening(solid, iterations=3)
    k = inner / (side + 2 * pad)
    lo, hi = int(pad * k) - 2, int((pad + side) * k) + 2
    keep = np.zeros_like(solid)
    keep[lo:hi, lo:hi] = True
    mask = Image.fromarray(((solid & keep) * 255).astype(np.uint8), "L")
    mask = mask.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(1.2))

    out = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    piece = tile.convert("RGBA")
    piece.putalpha(mask)
    out.alpha_composite(piece, (margin, margin))

    out.save(ASSETS / PNG_NAME)
    small = out.filter(ImageFilter.UnsharpMask(radius=1, percent=40, threshold=2))
    small.save(ASSETS / ICO_NAME, sizes=[(s, s) for s in (16, 20, 24, 32, 40, 48, 64, 128, 256)])
    print("icône écrite :", ASSETS / PNG_NAME, ASSETS / ICO_NAME)


if __name__ == "__main__":
    main()
