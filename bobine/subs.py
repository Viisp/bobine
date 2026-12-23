"""Sous-titres : mots horodatés, regroupés en phrases selon un style (modèles de Tom), mise en page, fichiers .ass / .srt.
Aucune interface ici. La même mise en page sert à l'aperçu (QPainter) et à l'incrustation (ffmpeg + libass) :
ce qu'on voit dans la fenêtre est ce qui sort dans la vidéo."""
import copy
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .config import ASSETS

FONTS = ASSETS / "fonts"
# Polices libres (OFL) livrées dans assets/fonts. libass donne à la police une hauteur totale = winAscent + winDescent :
# pour obtenir la même taille de lettres que l'aperçu (taille « em »), la taille ASS est multipliée par k ;
# asc = winAscent / em (place de la ligne de base sous le haut de la boîte libass). Valeurs lues dans les fichiers.
FONT_SET = {
    "montserrat": dict(label="Montserrat", files={900: ("Montserrat-Black.ttf", "Montserrat Black"),
                                                  800: ("Montserrat-ExtraBold.ttf", "Montserrat ExtraBold")},
                       k=1.562, asc=1.109),
    "poppins": dict(label="Poppins", files={900: ("Poppins-Black.ttf", "Poppins Black"),
                                            800: ("Poppins-ExtraBold.ttf", "Poppins ExtraBold")}, k=1.762, asc=1.135),
    "anton": dict(label="Anton (étroite)", files={0: ("Anton-Regular.ttf", "Anton")}, k=1.733, asc=1.404),
    "bebas": dict(label="Bebas Neue (capitales)", files={0: ("BebasNeue-Regular.ttf", "Bebas Neue")}, k=1.3, asc=0.95),
    "bangers": dict(label="Bangers (BD)", files={0: ("Bangers-Regular.ttf", "Bangers")}, k=1.757, asc=1.401),
}


def font_of(font, weight):
    """(fichier, nom de famille, k, asc) pour une police et une graisse."""
    f = FONT_SET.get(font) or FONT_SET["montserrat"]
    files = f["files"]
    file, name = files.get(weight) or files.get(900) or next(iter(files.values()))
    return file, name, f["k"], f["asc"]

# Les 4 modèles de Tom (D:\Claude\shorts-robrun\styles), pensés pour une vidéo 1080 x 1920.
STYLES = {
    "rob-run": dict(label="Contour noir, mot dit en vert", mode="karaoke", accent="#C6F135", size=72, y=1240, width=800, weight=900,
                    stroke=12, max_chars=18, max_words=3),
    "one-word": dict(label="Un mot à la fois", mode="one-word", accent="#C8F53C", size=83, y=1240, width=780, weight=800,
                     stroke=8, max_chars=40, max_words=1, shadow=True),
    "underlined": dict(label="Mot dit souligné", mode="underlined", accent="#FF7A59", size=59, y=1180, width=780, weight=800,
                       stroke=0, max_chars=30, max_words=5, bar=15, upcoming=0.7),
    "documentary": dict(label="Phrase sur fond sombre", mode="documentary", accent="#C8F53C", size=48, y=1240, width=780,
                        weight=800, stroke=0, max_chars=44, max_words=8, box=(12, 12, 12, 0.62)),
    # styles faits pour Bobine (vidéos de tous les jours, pas que des jeux) : une seule couleur par modèle (pas de mots clés en vert), mot dit animé
    "pop": dict(label="Mot dit qui saute (jaune)", mode="pop", font="montserrat", accent="#FFE14D", size=78,
                y=1180, width=860, weight=900, stroke=10, max_chars=20, max_words=3, emoji=True),
    "box": dict(label="Mot dit sur fond orange", mode="box", font="poppins", accent="#F2542D", size=64,
                y=1200, width=860, weight=900, stroke=0, max_chars=24, max_words=4, space=1.5),
    "neon": dict(label="Néon lumineux", mode="neon", font="anton", accent="#22D3EE", size=88, y=1180,
                 width=860, weight=900, stroke=3, max_chars=18, max_words=3, upper=True),
    # inspirés des styles les plus vus sur TikTok / Reels / Shorts (recherche déc. 2026), recréés pour Bobine
    "viral": dict(label="Gros blanc + émoji", mode="pop", font="montserrat", accent="#FFFFFF", size=92,
                  y=1120, width=900, weight=900, stroke=0, glow=True, max_chars=16, max_words=2, upper=True,
                  emoji=True, emoji_below=True, emoji_size=1.7),
    "impact": dict(label="Gros jaune + émoji", mode="pop", font="montserrat", accent="#FFE600",
                   size=84, y=1180, width=880, weight=900, stroke=14, max_chars=16, max_words=2, upper=True, emoji=True),
    "titre": dict(label="BD rouge + émoji", mode="pop", font="bangers", accent="#FF3B30", size=96,
                  y=1180, width=880, weight=900, stroke=16, max_chars=16, max_words=2, upper=True, tilt=True, emoji=True),
    "marker": dict(label="Surligneur jaune", mode="box", font="montserrat", accent="#FFE14D", ink="#111111", size=64,
                   y=1200, width=860, weight=900, stroke=0, max_chars=24, max_words=4, space=1.5),
    "minimal": dict(label="Discret, mots qui s'allument", mode="reveal", font="poppins", accent="#FFFFFF", size=56, y=1240, width=860,
                    weight=800, stroke=0, shadow=True, upcoming=0.45, max_chars=34, max_words=6),
    "cinema": dict(label="Cinéma, mot à mot", mode="reveal", font="bebas", accent="#FFFFFF", size=92, y=1480,
                   width=900, weight=900, stroke=0, shadow=True, upcoming=0.0, spacing=6, max_chars=26, max_words=5,
                   upper=True),
}
for _s in STYLES.values():
    _s.setdefault("font", "montserrat")
# ordre dans la liste : les plus utiles d'abord
STYLES = {k: STYLES[k] for k in ("viral", "impact", "pop", "titre", "rob-run", "box", "marker", "underlined",
                                  "one-word", "neon", "minimal", "cinema", "documentary")}
DEFAULT_STYLE = "rob-run"
CASES = {"asis": "Comme dit", "first": "Majuscule au début", "words": "Majuscule à chaque mot",
         "upper": "TOUT EN MAJUSCULES", "lower": "tout en minuscules"}
GAP_BREAK = 0.7          # silence qui coupe une phrase (s)
LINGER = 0.3             # une phrase reste un peu après son dernier mot, sans chevaucher la suivante
MIN_WORD = 0.08


@dataclass
class Word:
    t: str
    s: float
    e: float
    o: dict = None       # réglages propres à cette phrase (style, size, accent, case, pos) ; None = ceux de la vidéo
    br: bool = False     # une nouvelle phrase commence à ce mot (Entrée pendant la correction)


@dataclass
class Cue:
    words: list = field(default_factory=list)      # indices dans Project.words
    start: float = 0.0
    end: float = 0.0


MODES = ("full", "tiktok", "split", "youtube")
SPLIT = {"cam": [0.85, 0.82, 3.0], "game": [0.5, 0.5, 1.0], "top": 0.36}     # centre x, centre y, zoom ; part de la caméra


@dataclass
class Project:
    words: list = field(default_factory=list)
    style: str = DEFAULT_STYLE
    size: float = 1.0            # multiplicateur de taille
    accent: str = ""             # vide = couleur du modèle
    pos: list = None             # [x, y] centre du bloc, en fraction de l'image ; None = place du modèle
    font: str = ""               # vide = police du style
    color: str = ""              # couleur du texte (vide = celle du style)
    ocolor: str = ""             # couleur du contour
    stroke: float = -1           # épaisseur du contour (pixels pour 1080 de large) ; -1 = celle du style
    bg: str = ""                 # fond derrière la phrase (vide = aucun)
    bold: int = -1               # -1 = selon le style, 0 / 1
    underline: bool = False
    italic: bool = False
    spacing: float = 0.0         # espace entre les lettres (pixels pour 1080 de large)
    align: str = "center"        # left | center | right
    emoji: bool = True           # émojis automatiques au-dessus des phrases (mots clés)
    case: str = "asis"         # asis | first | words | upper | lower (voir CASES)
    splits: list = field(default_factory=list)     # coups de ciseau (s)
    removed: list = field(default_factory=list)    # morceaux de vidéo enlevés [[début, fin], …]
    music: list = field(default_factory=list)      # musiques et sons ajoutés (voir add_music), temps de la vidéo finale
    voice: float = 1.0                             # volume du son de la vidéo (0 = muet, 2 = deux fois plus fort)
    fx: list = field(default_factory=list)         # effets sur un moment (temps d'origine) : zoom, vitesse, look
    texts: list = field(default_factory=list)      # textes libres (temps d'origine), en plus des sous-titres
    media: list = field(default_factory=list)      # photos et vidéos posées par-dessus (temps d'origine)
    # cadrage de la vidéo finale, gardé avec le montage
    mode: str = "full"                             # full | tiktok | split (Caméra + jeu) | youtube
    center: list = field(default_factory=lambda: [0.5, 0.5])        # centre du cadre TikTok (fractions)
    frames: dict = field(default_factory=lambda: copy.deepcopy(SPLIT))    # cadres du modèle « Caméra + jeu »
    show_subs: bool = True                         # sous-titres mis dans la vidéo exportée
    trans: dict = field(default_factory=dict)      # transitions aux coups de ciseau {"12.345": "fade" | "flash" | "zoom"}

    # ---------- ciseau : morceaux de vidéo ----------
    def segments(self, dur):
        pts = [0.0] + [t for t in sorted(self.splits) if 0 < t < dur] + [dur]
        return [(a, b, self.is_removed((a + b) / 2)) for a, b in zip(pts, pts[1:]) if b - a > 1e-3]

    def is_removed(self, t):
        return any(a <= t < b for a, b in self.removed)

    def split(self, t, dur):
        if 0.05 < t < dur - 0.05 and all(abs(t - x) > 0.05 for x in self.splits):
            self.splits.append(round(t, 3))
            self.splits.sort()

    def toggle(self, a, b):
        """Enlève le morceau [a, b] de la vidéo, ou le remet s'il était enlevé."""
        m = (a + b) / 2
        if self.is_removed(m):
            out = []
            for x, y in self.removed:
                if x <= m < y:
                    out += [r for r in ([x, a], [b, y]) if r[1] - r[0] > 1e-3]
                else:
                    out.append([x, y])
            self.removed = out
        else:
            self.removed = merge(self.removed + [[a, b]])

    def cut_silences(self, ranges, dur, pad=0.12, shortest=0.3):
        """Enlève les blancs trouvés (en gardant un petit souffle de pad secondes de chaque côté) : coups de ciseau
        aux bords, morceaux enlevés. Renvoie (nombre de blancs enlevés, secondes enlevées)."""
        n, total = 0, 0.0
        before = (list(self.splits), [list(r) for r in self.removed])
        for a, b in ranges:
            a = 0.0 if a <= 0.05 else a + pad
            b = dur if b >= dur - 0.05 else b - pad
            if b - a < shortest or self.is_removed((a + b) / 2):
                continue
            for t in (a, b):
                if 0 < t < dur:
                    self.splits = [x for x in self.splits if abs(x - t) > 0.05] + [round(t, 3)]
            self.removed = merge(self.removed + [[round(a, 3) if a > 0 else 0.0, round(b, 3) if b < dur else dur]])
            n += 1
            total += b - a
        self.splits.sort()
        if not self.keep(dur):                     # tout était silencieux : on ne vide pas la vidéo
            self.splits, self.removed = before
            return 0, 0.0
        return n, total

    def move_split(self, old, new):
        """Déplace un coup de ciseau (avec sa transition et les bords des morceaux enlevés qui le touchent)."""
        self.trans = {f"{new:.3f}" if abs(float(k) - old) < 0.02 else k: v for k, v in self.trans.items()}
        self.splits = sorted(new if abs(x - old) < 1e-6 else x for x in self.splits)
        self.removed = merge([[new if abs(a - old) < 1e-6 else a, new if abs(b - old) < 1e-6 else b]
                              for a, b in self.removed if (new if abs(b - old) < 1e-6 else b) - (new if abs(a - old) < 1e-6 else a) > 1e-3])

    # ---------- son : musiques ajoutées, placées dans le temps de la vidéo finale (comme CapCut) ----------
    def add_music(self, path, at, length, file_len):
        m = {"path": str(path), "at": round(max(0.0, at), 3), "trim": 0.0, "len": round(max(0.5, length), 3),
             "file_len": round(file_len, 3), "vol": 0.6, "fade_in": True, "fade_out": True, "duck": False}
        self.music.append(m)
        return m

    def rate_at(self, t):
        """Vitesse à ce moment (1 = normale ; ralenti < 1 < accéléré)."""
        for f in self.fx:
            if f["kind"] == "speed" and f["a"] <= t < f["b"]:
                return float(f.get("rate", 1.0))
        return 1.0

    def keep_ext(self, dur):
        """Parties gardées avec leur vitesse : [(début, fin, vitesse)], coupées aux bords des effets de vitesse."""
        cuts = sorted({x for f in self.fx if f["kind"] == "speed" for x in (f["a"], f["b"])})
        out = []
        for a, b in self.keep(dur):
            pts = [a] + [c for c in cuts if a < c < b] + [b]
            for x, y in zip(pts, pts[1:]):
                if y - x > 0.02:
                    out.append((x, y, self.rate_at((x + y) / 2)))
        return out

    def out_len(self, dur):
        return sum((b - a) / r for a, b, r in self.keep_ext(dur))

    def to_out(self, t, dur):
        """Temps de la vidéo d'origine → temps de la vidéo finale (un moment enlevé tombe sur la coupe suivante)."""
        acc = 0.0
        for a, b, r in self.keep_ext(dur):
            if t < a:
                return acc
            if t <= b:
                return acc + (t - a) / r
            acc += (b - a) / r
        return acc

    def to_src(self, t, dur):
        """Temps de la vidéo finale → temps de la vidéo d'origine."""
        acc = 0.0
        keep = self.keep_ext(dur)
        for a, b, r in keep:
            if t <= acc + (b - a) / r:
                return a + max(0.0, t - acc) * r
            acc += (b - a) / r
        return keep[-1][1] if keep else 0.0

    # ---------- effets, textes, transitions ----------
    def add_fx(self, kind, a, b, **params):
        f = {"kind": kind, "a": round(a, 3), "b": round(b, 3), **FX_KINDS[kind]["defaults"], **params}
        if kind == "speed":                        # une seule vitesse à la fois sur un moment
            self.fx = [g for g in self.fx if g["kind"] != "speed" or g["b"] <= a or g["a"] >= b]
        self.fx.append(f)
        return f

    def zoom_at(self, t):
        """(agrandissement, centre x, centre y) à ce moment, comme à l'export (entrée et sortie douces)."""
        z, cx, cy = 1.0, 0.5, 0.5
        for f in self.fx:
            if f["kind"] == "zoom" and f["a"] <= t <= f["b"]:
                r = min(1.0, max(0.0, min((t - f["a"]) / 0.35, (f["b"] - t) / 0.35)))
                z += (float(f["scale"]) - 1) * r
                cx += (float(f["x"]) - 0.5) * r
                cy += (float(f["y"]) - 0.5) * r
        return z, cx, cy

    def look_at(self, t):
        for f in self.fx:
            if f["kind"] == "look" and f["a"] <= t <= f["b"]:
                return f.get("look")
        return None

    def add_media(self, path, kind, a, b, aspect):
        """Photo ou vidéo par-dessus. x, y : centre ; w : largeur (fractions de la vidéo finale) ; aspect : h / l."""
        m = {"path": str(path), "kind": kind, "a": round(a, 3), "b": round(b, 3), "x": 0.5, "y": 0.5, "w": 0.4,
             "aspect": round(aspect, 4), "trim": 0.0}
        self.media.append(m)
        return m

    def add_text(self, a, b, text="Ton texte"):
        t = {"a": round(a, 3), "b": round(b, 3), "text": text, "x": 0.5, "y": 0.2, "size": 1.0, "color": "#FFFFFF",
             "box": False, "font": ""}
        self.texts.append(t)
        return t

    def keep(self, dur):
        """Parties gardées [(début, fin)] dans l'ordre."""
        out, t = [], 0.0
        for a, b in merge(self.removed):
            if a > t:
                out.append((t, min(a, dur)))
            t = max(t, b)
        if t < dur:
            out.append((t, dur))
        return [(a, b) for a, b in out if b - a > 0.02]

    # ---------- annuler (Ctrl+Z) ----------
    LOOK = ("color", "ocolor", "stroke", "bg", "bold", "underline", "italic", "spacing", "align")
    FIELDS = ("style", "size", "accent", "pos", "case", "font", "emoji", "splits", "removed", "music", "voice", "fx", "texts",
              "trans", "media", "mode", "center", "frames", "show_subs") + LOOK

    def snapshot(self):
        return copy.deepcopy(([(w.t, w.s, w.e, w.o, w.br) for w in self.words], [getattr(self, f) for f in self.FIELDS]))

    def restore(self, snap):
        words, vals = copy.deepcopy(snap)
        self.words = [Word(*w) for w in words]
        for f, v in zip(self.FIELDS, vals):
            setattr(self, f, v)

    # ---------- fichier à côté de la vidéo ----------
    @staticmethod
    def path_for(video):
        p = Path(video)
        return p.with_name(p.stem + ".sous-titres.json")

    def save(self, video):
        d = dict(words=[[w.t, round(w.s, 3), round(w.e, 3)] + ([w.o or None, True] if w.br else [w.o] if w.o else [])
                        for w in self.words],
                 **{f: getattr(self, f) for f in self.FIELDS})
        p = self.path_for(video)
        part = p.with_name(p.name + ".tmp")              # écrit à côté puis échangé : jamais de projet à moitié écrit
        part.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        os.replace(part, p)

    @classmethod
    def load(cls, video):
        p = cls.path_for(video)
        if not p.exists():
            return None
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            pr = cls(words=[Word(*w[:3], w[3] if len(w) > 3 else None, bool(w[4]) if len(w) > 4 else False)
                            for w in d.get("words", [])])
            pr.style = d.get("style") if d.get("style") in STYLES else DEFAULT_STYLE
            pr.size = float(d.get("size", 1.0))
            pr.accent = d.get("accent", "")
            pr.pos = d.get("pos")
            pr.case = d.get("case") if d.get("case") in CASES else ("upper" if d.get("upper") else "asis")
            pr.font = d.get("font", "") if d.get("font", "") in FONT_SET or not d.get("font") else ""
            pr.emoji = bool(d.get("emoji", True))
            for f in cls.LOOK:
                if f in d:
                    setattr(pr, f, type(getattr(pr, f))(d[f]))
            pr.splits = [float(x) for x in d.get("splits", [])]
            pr.removed = [[float(a), float(b)] for a, b in d.get("removed", [])]
            pr.music = [dict(m) for m in d.get("music", []) if isinstance(m, dict) and m.get("path")]
            pr.voice = float(d.get("voice", 1.0))
            pr.fx = [dict(f) for f in d.get("fx", []) if isinstance(f, dict) and f.get("kind") in FX_KINDS]
            pr.texts = [dict(t) for t in d.get("texts", []) if isinstance(t, dict)]
            pr.media = [dict(m) for m in d.get("media", []) if isinstance(m, dict) and m.get("path")]
            pr.mode = d.get("mode") if d.get("mode") in MODES else "full"
            pr.center = [min(1.0, max(0.0, float(x))) for x in d.get("center", [0.5, 0.5])][:2]
            fr = d.get("frames") or SPLIT
            pr.frames = {"cam": [float(x) for x in fr["cam"]], "game": [float(x) for x in fr["game"]],
                         "top": float(fr["top"])}
            pr.show_subs = bool(d.get("show_subs", True))
            pr.trans = {str(k): v for k, v in d.get("trans", {}).items() if v in TRANSITIONS}
            return pr
        except (ValueError, TypeError, KeyError, OSError):
            return None

    # ---------- style ----------
    def st(self):
        s = dict(STYLES[self.style])
        if self.accent:
            s["accent"] = self.accent
        if self.font:
            s["font"] = self.font
        s.setdefault("text", "#FFFFFF")
        s.setdefault("outline", "#000000")
        if self.color:
            s["text"] = self.color
        if self.ocolor:
            s["outline"] = self.ocolor
        if self.stroke >= 0:
            s["stroke"] = self.stroke
        if self.bg:
            s["bg"] = self.bg
        if self.bold >= 0:
            s["weight"] = 900 if self.bold else 800
        s["spacing"] = self.spacing + s.get("spacing", 0)
        s["align"] = self.align
        s["underline"], s["italic"] = self.underline, self.italic
        return s

    def cues(self, style=None):
        return group(self, style)

    # ---------- réglages par phrase (« Appliquer à toutes » décoché, comme CapCut) ----------
    OVERRIDES = ("style", "size", "accent", "case", "pos", "font") + LOOK

    def view(self, o):
        """Réglages vus par une phrase : ceux de la vidéo, remplacés par ceux de la phrase."""
        if not o:
            return self
        v = copy.copy(self)
        for k, val in o.items():
            if k in self.OVERRIDES:
                setattr(v, k, val)
        if "style" in o and "accent" not in o:
            v.accent = ""
        return v

    def cue_view(self, cue):
        return self.view(self.words[cue.words[0]].o)

    def set_all(self, key, value):
        """Réglage pour toute la vidéo : il remplace aussi celui des phrases réglées à part."""
        setattr(self, key, value)
        if key == "style":
            self.accent = ""
        for w in self.words:
            if w.o:
                w.o.pop(key, None)
                if key == "style":
                    w.o.pop("accent", None)
                w.o = w.o or None

    def set_cue(self, cue, key, value):
        for i in cue.words:
            w = self.words[i]
            w.o = dict(w.o or {})
            w.o[key] = value
            if key == "style":
                w.o.pop("accent", None)

    # ---------- modifications (les phrases sont recalculées à partir des mots) ----------
    def sort(self):
        self.words.sort(key=lambda w: w.s)

    def set_text(self, cue, text):
        """Remplace le texte d'une phrase. Même nombre de mots : chaque mot garde son moment. Sinon le temps de
        la phrase est réparti selon la longueur des mots. Texte vide : la phrase est supprimée."""
        old = [self.words[i] for i in cue.words]
        lines = [ln.split() for ln in text.split("\n")]
        tokens = [t for ln in lines for t in ln]
        breaks, n = set(), 0                          # Entrée : une nouvelle phrase commence à ce mot
        for ln in lines:
            if ln and n:
                breaks.add(n)
            n += len(ln)
        start, end = old[0].s, old[-1].e
        for i in sorted(cue.words, reverse=True):
            del self.words[i]
        if not tokens:
            return
        if len(tokens) == len(old):
            new = [Word(t, w.s, w.e, w.o) for t, w in zip(tokens, old)]
        else:
            new = spread(tokens, start, end)
            for w in new:
                w.o = copy.deepcopy(old[0].o)
        for k, w in enumerate(new):
            w.br = k in breaks or (k == 0 and (old[0].br or bool(breaks)))
        self.words.extend(new)
        self.sort()
        if breaks:                                    # les deux morceaux restent seuls : la phrase suivante
            i = next(i for i, w in enumerate(self.words) if w is new[-1]) + 1     # ne se colle pas au 2e
            if i < len(self.words):
                self.words[i].br = True

    def count(self, word, exclude=()):
        k = norm(word)
        return sum(1 for n, w in enumerate(self.words) if n not in exclude and norm(w.t) == k)

    def replace_all(self, old, new):
        """Remplace un mot partout (même mot sans tenir compte des majuscules ni de la ponctuation) ;
        la ponctuation de chaque endroit est gardée. Renvoie le nombre de remplacements."""
        k, n = norm(old), 0
        core = new.strip(PUNCT)
        for w in self.words:
            if norm(w.t) == k and w.t.strip(PUNCT) != core:
                end = w.t[len(w.t.rstrip(PUNCT)):]
                w.t = core + end
                n += 1
        return n

    def shift(self, cue, dt, lo=0.0, hi=None):
        ws = [self.words[i] for i in cue.words]
        dt = max(dt, lo - ws[0].s)
        if hi is not None:
            dt = min(dt, hi - ws[-1].e)
        for w in ws:
            w.s += dt
            w.e += dt
        self.sort()

    def retime(self, cue, start, end):
        """Étire ou resserre une phrase : ses mots gardent leurs proportions."""
        ws = [self.words[i] for i in cue.words]
        a, b = ws[0].s, ws[-1].e
        end = max(end, start + MIN_WORD * len(ws))
        k = (end - start) / max(1e-3, b - a)
        for w in ws:
            w.s, w.e = start + (w.s - a) * k, start + (w.e - a) * k
        self.sort()

    def add(self, t, text="Texte", dur=1.2):
        self.words.extend(spread(text.split() or ["Texte"], t, t + dur))
        self.sort()


PUNCT = ",.;:!?…«»\"'()"

# effets sur un moment de la vidéo (comme CapCut), tous faits par ffmpeg à l'export, sans internet
FX_KINDS = {
    "zoom": {"name": "Zoom", "defaults": {"scale": 1.6, "x": 0.5, "y": 0.5}},
    "speed": {"name": "Vitesse", "defaults": {"rate": 2.0}},
    "look": {"name": "Effet", "defaults": {"look": "bw"}},
}
LOOKS = {   # nom affiché, filtre ffmpeg
    "bw": ("Noir et blanc", "hue=s=0"),
    "vivid": ("Couleurs vives", "eq=saturation=1.45:contrast=1.08"),
    "warm": ("Chaud", "colorbalance=rs=0.12:gs=0.03:bs=-0.12"),
    "cold": ("Froid", "colorbalance=rs=-0.1:bs=0.14"),
    "vintage": ("Vintage", "curves=preset=vintage"),
    "bright": ("Plus clair", "eq=brightness=0.08:gamma=1.1"),
    "dark": ("Plus sombre", "eq=brightness=-0.06:contrast=1.12"),
    "blur": ("Flou", "gblur=sigma=14"),
}
SPEEDS = [0.25, 0.5, 0.75, 1.5, 2.0, 3.0]
TRANSITIONS = {"fade": "Fondu au noir", "flash": "Flash blanc", "zoom": "Coup de zoom"}


def norm(t):
    return t.strip(PUNCT).lower()


def merge(ranges):
    out = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1] + 1e-6:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def pieces(a, b, keep):
    """Moments de [a, b] (temps de la vidéo d'origine) qui restent après les coups de ciseau, en temps de la vidéo
    exportée : [(début, fin)]. keep : [(début, fin)] ou [(début, fin, vitesse)] (ralenti, accéléré)."""
    out, offset = [], 0.0
    for k in keep:
        ka, kb = k[0], k[1]
        r = k[2] if len(k) > 2 else 1.0
        x, y = max(a, ka), min(b, kb)
        if y - x > 0.01:
            out.append(((x - ka) / r + offset, (y - ka) / r + offset))
        offset += (kb - ka) / r
    return out


def spread(tokens, start, end):
    total = sum(len(t) + 1 for t in tokens)
    out, t = [], start
    for tok in tokens:
        d = (end - start) * (len(tok) + 1) / total
        out.append(Word(tok, t, t + d))
        t += d
    return out


def group(project, force=None):
    """Phrases affichées ensemble : coupées par le nombre de mots, de lettres, un silence, une fin de phrase,
    ou un changement de réglages propres. force : style imposé (fichier .srt)."""
    words = project.words
    cues, cur, chars = [], [], 0
    st = force or project.st()
    for i, w in enumerate(words):
        if cur:
            prev = words[cur[-1]]
            if (w.br or len(cur) >= st["max_words"] or (not force and w.o != words[cur[0]].o) or chars + 1 + len(w.t) > st["max_chars"] or w.s - prev.e > GAP_BREAK
                    or re.search(r"[.!?…]$", prev.t)):
                cues.append(cur)
                cur, chars = [], 0
        if not cur and not force:
            st = project.view(w.o).st()
        cur.append(i)
        chars += len(w.t) + (1 if chars else 0)
    if cur:
        cues.append(cur)
    out = []
    for k, idx in enumerate(cues):
        first, last = words[idx[0]], words[idx[-1]]
        nxt = words[cues[k + 1][0]].s if k + 1 < len(cues) else last.e + LINGER
        out.append(Cue(idx, first.s, max(last.e, min(nxt, last.e + LINGER))))
    return out


# ---------------------------------------------------------------- mise en page
def scale_for(w, h):
    """Les modèles sont faits pour 1080 x 1920 : on garde la même taille par rapport au petit côté."""
    return min(w, h) / 1080


def default_pos(st, w, h):
    return [0.5, st["y"] / 1920 if h >= w else 0.80]


@dataclass
class Placed:
    i: int            # indice du mot dans Project.words
    text: str
    x: float          # gauche
    base: float       # ligne de base
    w: float


def layout(project, cue, w, h, measure):
    """Place les mots d'une phrase. measure(texte, em, weight) -> largeur en pixels. Renvoie (mots, em, boîte)."""
    project = project.cue_view(cue)
    st = project.st()
    k = scale_for(w, h)
    em = st["size"] * k * project.size
    weight = (st["font"], st["weight"])
    limit = st["width"] * k * max(1.0, project.size)
    space = measure(" ", em, weight) * st.get("space", 1.0)
    texts = [(i, shown(project, project.words[i].t, k == 0)) for k, i in enumerate(cue.words)]
    lines, cur, cur_w = [], [], 0.0
    lsp = st.get("spacing", 0) * k
    for i, t in texts:
        tw = measure(t, em, weight) + lsp * len(t)
        if cur and cur_w + space + tw > limit:
            lines.append((cur, cur_w))
            cur, cur_w = [], 0.0
        cur_w += (space if cur else 0) + tw
        cur.append((i, t, tw))
    if cur:
        lines.append((cur, cur_w))
    lh = em * (1.25 if st["mode"] == "documentary" else 1.12)
    cx, cy = project.pos or default_pos(st, w, h)
    cx, cy = cx * w, cy * h
    top = cy - lh * len(lines) / 2
    placed = []
    bw = max(lw for _items, lw in lines)
    for n, (items, lw) in enumerate(lines):
        x = cx - bw / 2 if st.get("align") == "left" else cx + bw / 2 - lw if st.get("align") == "right" else cx - lw / 2
        base = top + n * lh + em * (0.86 + (cap_of(st["font"]) - 0.7) / 2)   # capitales centrées dans la ligne
        for i, t, tw in items:
            placed.append(Placed(i, t, x, base, tw))
            x += tw + space
    left = min(p.x for p in placed)
    right = max(p.x + p.w for p in placed)
    box = (left - em * 0.35, top - em * 0.05, right - left + em * 0.7, lh * len(lines) + em * 0.1)
    return placed, em, box


def shown(project, t, first=False):
    """Texte affiché : sans virgules ni points en fin de mot (style TikTok), « ? » « ! » et « … » gardés ;
    un nombre comme 3,5 reste intact."""
    t = t.replace("{", "(").replace("}", ")")
    if not t.endswith("..."):
        t = re.sub(r"[,.;:]+$", "", t) or t
    c = project.case
    if c == "upper" or (c == "asis" and project.st().get("upper")):
        return t.upper()
    if c == "lower":
        return t.lower()
    if c == "words" or (c == "first" and first):
        return t[:1].upper() + t[1:]
    return t


def active_word(cue, words, t):
    """Indice (dans cue.words) du mot en cours au temps t : le dernier mot déjà commencé."""
    n = 0
    for k, i in enumerate(cue.words):
        if words[i].s <= t + 1e-6:
            n = k
    return n


# ---------------------------------------------------------------- fichiers
def ass_time(t):
    cs = max(0, int(round(t * 100)))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def ass_color(hexcolor):
    c = hexcolor.lstrip("#")
    return f"&H{c[4:6]}{c[2:4]}{c[0:2]}&".upper()


def ass_alpha(opacity):
    return f"&H{int(round((1 - opacity) * 255)):02X}&"


def to_ass(project, w, h, measure, keep, with_cues=True):
    """Fichier ASS (libass) pour une vidéo w x h. keep : parties gardées de la vidéo (voir Project.keep_ext).
    with_cues : sous-titres compris ; les textes libres (project.texts) y sont toujours."""
    head = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {w}", f"PlayResY: {h}", "WrapStyle: 2",
        "ScaledBorderAndShadow: yes", "YCbCr Matrix: TV.709", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding",
    ]
    for fk, f in FONT_SET.items():
        for wt, (_file, name) in f["files"].items():
            head.append(f"Style: {fk}{wt},{name},100,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,"
                        "1,0,0,7,0,0,0,1")
    head += ["", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    ev = []
    cur = {}

    def add(layer, a, b, tags, text):
        for x, y in pieces(a, b, keep):
            ev.append(f"Dialogue: {layer},{ass_time(x)},{ass_time(y)},{cur['sname']},,0,0,0,,{{{tags}}}{text}")

    for cue in (project.cues() if with_cues else []):
        placed, em, box = layout(project, cue, w, h, measure)
        view = project.cue_view(cue)
        st = view.st()
        _file, _name, fk_, asc = font_of(st["font"], st["weight"])
        wt = st["weight"] if st["weight"] in FONT_SET.get(st["font"], FONT_SET["montserrat"])["files"] else \
            next(iter(FONT_SET.get(st["font"], FONT_SET["montserrat"])["files"]))
        cur["sname"] = f"{st['font'] if st['font'] in FONT_SET else 'montserrat'}{wt}"
        accent = ass_color(st["accent"])
        white = ass_color(st["text"])
        outline = ass_color(st["outline"])
        key = ass_color(st["key"]) if st.get("key") else white
        look = (f"\\fsp{st['spacing'] * scale_for(w, h):.1f}" if st.get("spacing") else "") + \
            ("\\i1" if st.get("italic") else "")
        if st.get("glow") and not st["stroke"]:       # ombre douce tout autour, sans contour dur
            look += (f"\\bord{em * 0.06:.1f}\\3c&H000000&\\3a&H50&\\blur{em * 0.09:.1f}"
                     f"\\shad{em * 0.035:.1f}\\4c&H000000&\\4a&H70&")
        fs = em * fk_
        sc = view.size * scale_for(w, h)
        bord = st["stroke"] * sc / 2

        def word_tags(p, color, extra="", center=False):
            if center:          # \an5 : même place qu'en \an7, mais un agrandissement part du centre du mot
                return (f"\\an5\\pos({p.x + p.w / 2:.1f},{p.base - em * asc + fs / 2:.1f})\\fs{fs:.1f}"
                        f"\\bord{bord:.1f}\\shad0\\1c{color}\\3c{outline}{look}{extra}")
            return (f"\\an7\\pos({p.x:.1f},{p.base - em * asc:.1f})\\fs{fs:.1f}\\bord{bord:.1f}\\shad0"
                    f"\\1c{color}\\3c{outline}{look}{extra}")

        def base_color(p):
            return key if st.get("key") and is_key(project.words[p.i].t) else white

        mode = st["mode"]
        if st.get("bg") and mode != "documentary":            # fond derrière toute la phrase
            bx, by, bw_, bh_ = box
            add(0, cue.start, cue.end, f"\\an7\\pos({bx:.1f},{by:.1f})\\p1\\bord0\\shad0\\1c{ass_color(st['bg'])}",
                rect_path(bw_, bh_, em * 0.04))
        if st.get("underline"):
            for p in placed:
                add(1, cue.start, cue.end, f"\\an7\\pos({p.x:.1f},{p.base + em * 0.1:.1f})\\p1\\bord0\\shad0\\1c{white}",
                    rect_path(p.w, em * 0.07))
        if mode == "documentary":
            bx, by, bw, bh = box
            r, g, b, a = st["box"]
            add(0, cue.start, cue.end, f"\\an7\\pos({bx:.1f},{by:.1f})\\p1\\bord0\\shad0\\1c{ass_color(f'#{r:02x}{g:02x}{b:02x}')}"
                f"\\1a{ass_alpha(a)}", rect_path(bw, bh))
            for p in placed:
                add(1, cue.start, cue.end, word_tags(p, white), p.text)
            continue
        if mode == "one-word":
            sh = max(1.0, em * 0.05)
            for p in placed:
                y = p.base - em * asc
                add(1, cue.start, cue.end, f"\\an7\\move({p.x:.1f},{y + em * 0.22:.1f},{p.x:.1f},{y:.1f},0,120)"
                    f"\\fs{fs:.1f}\\bord{bord:.1f}\\shad{sh:.1f}\\4c&H000000&\\4a&H60&\\1c{white}\\3c{outline}{look}"
                    f"\\alpha&HFF&\\t(0,120,\\alpha&H00&)", p.text)
            continue
        # un état par mot dit
        times = [project.words[i].s for i in cue.words]
        times[0] = cue.start
        sh = max(1.0, em * 0.06)
        for k in range(len(placed)):
            a = times[k]
            b = times[k + 1] if k + 1 < len(placed) else cue.end
            for j, p in enumerate(placed):
                if mode == "karaoke":
                    add(1, a, b, word_tags(p, accent if j == k else white), p.text)
                elif mode == "underlined":
                    extra = "" if j <= k else f"\\1a{ass_alpha(st['upcoming'])}\\3a{ass_alpha(st['upcoming'])}"
                    add(1, a, b, word_tags(p, white, extra), p.text)
                elif mode == "pop":             # le mot dit grossit d'un coup puis se pose, en couleur
                    if j == k:
                        tilt = "\\frz4\\t(0,110,\\frz-3)" if st.get("tilt") else ""
                        add(2, a, b, word_tags(p, accent, "\\fscx122\\fscy122\\t(0,110,\\fscx100\\fscy100)" + tilt,
                                               center=True), p.text)
                    else:
                        add(1, a, b, word_tags(p, base_color(p)), p.text)
                elif mode == "box":             # le mot dit sur un fond de couleur (coins presque droits)
                    color = (ass_color(st["ink"]) if st.get("ink") else white) if j == k else base_color(p)
                    add(1, a, b, word_tags(p, color, f"\\shad{sh:.1f}\\4c&H000000&\\4a&H70&" if j != k else ""),
                        p.text)
                elif mode == "reveal":           # les mots apparaissent quand ils sont dits
                    shad = f"\\shad{sh:.1f}\\4c&H000000&\\4a&H70&" if st.get("shadow") else ""
                    if j < k:
                        add(1, a, b, word_tags(p, base_color(p), shad), p.text)
                    elif j == k:
                        add(1, a, b, word_tags(p, accent if st["accent"].upper() != "#FFFFFF" else base_color(p),
                                               shad + "\\1a&HFF&\\3a&HFF&\\t(0,90,\\1a&H00&\\3a&H00&)"), p.text)
                    elif st.get("upcoming"):
                        op = ass_alpha(st["upcoming"])
                        add(1, a, b, word_tags(p, base_color(p), f"\\1a{op}\\3a{op}"), p.text)
                elif mode == "neon":            # contour lumineux ; le mot dit brille plus fort
                    glow = ass_color(st["accent"])
                    if j == k:
                        add(0, a, b, word_tags(p, glow, f"\\bord{bord * 4:.1f}\\3c{glow}\\blur{em * 0.18:.1f}"
                                                        "\\1a&HFF&"), p.text)
                        add(2, a, b, word_tags(p, white, f"\\3c{glow}\\blur{em * 0.03:.1f}"
                                                         "\\fscx112\\fscy112\\t(0,120,\\fscx104\\fscy104)",
                                               center=True), p.text)
                    else:
                        add(1, a, b, word_tags(p, base_color(p), f"\\3c{glow}\\3a&H50&\\blur{em * 0.035:.1f}"),
                            p.text)
            if mode == "underlined":
                p = placed[k]
                bh = st["bar"] * sc
                add(0, a, b, f"\\an7\\pos({p.x:.1f},{p.base + em * 0.12:.1f})\\p1\\bord0\\shad0\\1c{accent}"
                    f"\\fscx0\\t(0,200,\\fscx100)", rect_path(p.w, bh))
            if mode == "box":
                p = placed[k]
                padx, pady = em * 0.1, em * 0.08
                top = p.base - em * cap_of(st["font"]) - pady
                add(0, a, b, f"\\an7\\pos({p.x - padx:.1f},{top:.1f})\\p1\\bord0\\shad0\\1c{accent}",
                    rect_path(p.w + 2 * padx, em * cap_of(st["font"]) + 2 * pady + em * 0.06, em * 0.04))
    # textes libres : posés où on les a placés, au-dessus des sous-titres
    for t in project.texts:
        txt = str(t.get("text", "")).replace("\n", "\\N").replace("{", "(").replace("}", ")")
        if not txt.strip():
            continue
        font = t.get("font") if t.get("font") in FONT_SET else "montserrat"
        wt = next(iter(FONT_SET[font]["files"]))
        cur["sname"] = f"{font}{wt}"
        fs = float(t.get("size", 1.0)) * h * 0.055
        tags = (f"\\an5\\pos({float(t.get('x', 0.5)) * w:.1f},{float(t.get('y', 0.2)) * h:.1f})\\fs{fs:.1f}"
                f"\\1c{ass_color(t.get('color', '#FFFFFF'))}\\fad(150,150)")
        if t.get("box"):
            tags += f"\\bord{fs * 0.25:.1f}\\3c&H000000&\\3a&H40&\\shad0"
        else:
            tags += f"\\bord{fs * 0.07:.1f}\\3c&H000000&\\shad{fs * 0.04:.1f}\\4a&H80&"
        add(5, float(t["a"]), float(t["b"]), tags, txt)
    return "\n".join(head + ev) + "\n"


def rect_path(w, h, r=0.0):
    """Rectangle en dessin ASS ; r : petit rayon de coin (Tom : pas de « bulles »)."""
    if r <= 0:
        return f"m 0 0 l {w:.1f} 0 {w:.1f} {h:.1f} 0 {h:.1f}"
    c = r * 0.45
    return (f"m {r:.1f} 0 l {w - r:.1f} 0 b {w - c:.1f} 0 {w:.1f} {c:.1f} {w:.1f} {r:.1f} l {w:.1f} {h - r:.1f} "
            f"b {w:.1f} {h - c:.1f} {w - c:.1f} {h:.1f} {w - r:.1f} {h:.1f} l {r:.1f} {h:.1f} "
            f"b {c:.1f} {h:.1f} 0 {h - c:.1f} 0 {h - r:.1f} l 0 {r:.1f} b 0 {c:.1f} {c:.1f} 0 {r:.1f} 0")


CAP = {"montserrat": 0.70, "poppins": 0.71, "anton": 0.86, "bebas": 0.70, "bangers": 0.72}


def cap_of(font):
    return CAP.get(font, 0.7)


def is_key(word):
    """Mot clé mis en couleur : un mot qui a un émoji, un nombre, ou un mot long."""
    from .emojis import match, plain
    w = plain(word)
    return bool(match(word)) or any(ch.isdigit() for ch in w) or len(w) >= 8


EMOJI_DIR = ASSETS / "emoji"


def emoji_items(project, w, h, measure):
    """Émojis à afficher : [(fichier png, x, y, taille, début, fin)] en pixels de la vidéo finale et en temps de la
    vidéo d'origine. Posé au-dessus de la phrase, il apparaît quand le mot clé est dit."""
    if not project.words:
        return []
    from .emojis import pick
    cues = project.cues()
    out = []
    for n, (code, i) in pick(project, cues).items():
        cue = cues[n]
        if not project.cue_view(cue).st().get("emoji"):       # émojis : seulement les modèles faits pour
            continue
        _placed, em, box = layout(project, cue, w, h, measure)
        st = project.cue_view(cue).st()
        size = em * st.get("emoji_size", 1.25)
        bx, by, bw, bh = box
        y = by + bh + em * 0.1 if st.get("emoji_below") else by - size - em * 0.1
        out.append((str(EMOJI_DIR / f"{code}.png"), bx + bw / 2 - size / 2, y, size, project.words[i].s, cue.end))
    return out


def srt_time(t):
    ms = max(0, int(round(t * 1000)))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def to_srt(project, keep):
    """Fichier .srt classique (phrases de 44 lettres au plus), lisible par YouTube, TikTok, Premiere, VLC…"""
    out, n = [], 0
    for cue in group(project, STYLES["documentary"]):
        p = pieces(cue.start, cue.end, keep)
        if not p or p[-1][1] - p[0][0] < 0.05:
            continue
        n += 1
        text = " ".join(project.words[i].t for i in cue.words)
        out.append(f"{n}\n{srt_time(p[0][0])} --> {srt_time(p[-1][1])}\n{text}\n")
    return "\n".join(out)


# ---------------------------------------------------------------- polices (Qt), pour mesurer et dessiner l'aperçu
_qt = {}


def qt_font(spec):
    """Police chargée depuis assets/fonts, en taille 100 px (on met à l'échelle ensuite). spec = (police, graisse)."""
    from PySide6.QtGui import QFont, QFontDatabase
    if isinstance(spec, int):
        spec = ("montserrat", spec)
    font, weight = spec
    if spec not in _qt:
        file, name, _k, _a = font_of(font, weight)
        fid = QFontDatabase.addApplicationFont(str(FONTS / file))
        fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
        f = QFont(fams[0] if fams else "Arial")
        f.setPixelSize(100)
        if len((FONT_SET.get(font) or FONT_SET["montserrat"])["files"]) > 1:
            f.setWeight(QFont.Weight(weight))
        f.setKerning(True)
        f.setHintingPreference(QFont.PreferNoHinting)
        _qt[spec] = f
    return _qt[spec]


def qt_measure(text, em, spec):
    from PySide6.QtGui import QFontMetricsF
    key = ("fm", spec)
    if key not in _qt:
        _qt[key] = QFontMetricsF(qt_font(spec))
    return _qt[key].horizontalAdvance(text) * em / 100
