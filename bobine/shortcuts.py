"""Raccourcis de Bobine, tous réglables (comme OBS). Aucun raccourci global par défaut : c'est à chacun de choisir.
Les raccourcis « Montage » ne marchent que dans la fenêtre Montage ; S (couper), Espace (lecture), Suppr, les flèches
(image par image), Début, Fin, Ctrl + D et Ctrl + 0 y sont mis d'office, comme dans tous les logiciels de montage. Ctrl + C / V / X / Z / Y / A restent réservés."""

# (clé, nom affiché, groupe, global ?)
ACTIONS = [
    ("rec", "Démarrer / arrêter l'enregistrement", "Enregistrement", True),
    ("discard", "Arrêter et jeter la vidéo", "Enregistrement", True),
    ("annotate", "Annoter pendant le film", "Enregistrement", True),
    ("replay", "Enregistrer le replay", "Enregistrement", True),
    ("preview", "Montrer / cacher l'aperçu", "Aperçu et son", True),
    ("camera", "Caméra oui / non", "Aperçu et son", True),
    ("mic_mute", "Couper / remettre le micro", "Aperçu et son", True),
    ("show", "Ouvrir Bobine", "Bobine", True),
    ("last_montage", "Monter la dernière vidéo", "Bobine", True),
    ("m_play", "Lecture / pause", "Montage", False),
    ("m_split", "Couper ici (ciseau)", "Montage", False),
    ("m_remove", "Supprimer ce qui est choisi", "Montage", False),
    ("m_prev", "Image précédente", "Montage", False),
    ("m_next", "Image suivante", "Montage", False),
    ("m_start", "Aller au début", "Montage", False),
    ("m_end", "Aller à la fin", "Montage", False),
    ("m_dup", "Dupliquer le bloc choisi", "Montage", False),
    ("m_fit", "Voir toute la timeline", "Montage", False),
    ("m_snap", "Aimant oui / non", "Montage", False),
    ("m_back", "Reculer de 5 secondes", "Montage", False),
    ("m_fwd", "Avancer de 5 secondes", "Montage", False),
    ("m_export", "Exporter", "Montage", False),
]
NAMES = {k: n for k, n, _g, _w in ACTIONS}
GLOBAL = {k for k, _n, _g, w in ACTIONS if w}
GROUPS = list(dict.fromkeys(g for _k, _n, g, _w in ACTIONS))

# un raccourci : {"vk": touche Windows, "mods": modificateurs Windows, "seq": texte Qt (QKeySequence), "label": affiché}
DEFAULTS = {
    "m_play": {"vk": 0x20, "mods": 0, "seq": "Space", "label": "Espace"},
    "m_split": {"vk": 0x53, "mods": 0, "seq": "S", "label": "S"},
    "m_remove": {"vk": 0x2E, "mods": 0, "seq": "Del", "label": "Suppr"},
    "m_prev": {"vk": 0x25, "mods": 0, "seq": "Left", "label": "Gauche"},
    "m_next": {"vk": 0x27, "mods": 0, "seq": "Right", "label": "Droite"},
    "m_start": {"vk": 0x24, "mods": 0, "seq": "Home", "label": "Début"},
    "m_end": {"vk": 0x23, "mods": 0, "seq": "End", "label": "Fin"},
    "m_dup": {"vk": 0x44, "mods": 0x2, "seq": "Ctrl+D", "label": "Ctrl + D"},
    "m_fit": {"vk": 0x30, "mods": 0x2, "seq": "Ctrl+0", "label": "Ctrl + 0"},
}
RESERVED = {(0x2, ord(c)) for c in "CVXZYA"}        # Ctrl + C, V, X, Z, Y, A
OLD_KEYS = {"rec": "rec_hotkey", "replay": "replay_hotkey", "preview": "preview_hotkey"}   # avant les raccourcis libres


def from_old(saved):
    """Raccourcis déjà choisis dans l'ancien réglage (Cadre ou Bobine 1.0) : gardés tels quels."""
    out = {}
    for key, old in OLD_KEYS.items():
        vk, mods = saved.get(f"{old}_vk"), saved.get(f"{old}_mods", 0)
        if vk:
            label = str(saved.get(f"{old}_label") or "").replace("Maj", "Shift")
            out[key] = {"vk": int(vk), "mods": int(mods or 0), "seq": "", "label": label}
    return out


def get(cfg, key):
    """Raccourci choisi pour cette action, ou None (aucun)."""
    keys = cfg["keys"]
    if key in keys:
        return keys[key] or None
    return DEFAULTS.get(key)


def label(cfg, key):
    k = get(cfg, key)
    return k["label"] if k else ""


def owner(cfg, vk, mods, but=None):
    """Action qui utilise déjà cette combinaison (même famille : globale ou Montage), ou None."""
    scope = but in GLOBAL
    for key in NAMES:
        if key == but or (key in GLOBAL) != scope:
            continue
        k = get(cfg, key)
        if k and k["vk"] == vk and k["mods"] == mods:
            return key
    return None
