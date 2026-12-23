"""Montages récents, où que soit la vidéo (dossier de Bobine, d'OBS…), et liste des vidéos exportées par Bobine.
Un petit fichier recents.json dans le dossier de données ; aucune vidéo n'est copiée ni déplacée."""
import json
import os
import re
import time
from pathlib import Path

from .config import DATA, log

FILE = "recents.json"
KEEP = 60
EXPORT_NAME = re.compile(r" \((TikTok|YouTube|montage|coupé)( \d+)?\)( \d+)?$")      # noms donnés avant la liste des exports


def _read():
    try:
        d = json.loads((DATA / FILE).read_text(encoding="utf-8"))
        return {"montages": {str(k): float(v) for k, v in d.get("montages", {}).items()},
                "exports": [str(x) for x in d.get("exports", [])]}
    except (OSError, ValueError, TypeError, AttributeError):
        return {"montages": {}, "exports": []}


def _write(d):
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        tmp = DATA / (FILE + ".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, DATA / FILE)
    except OSError as e:
        log(f"montages récents : écriture impossible : {e}")


def _key(path):
    return os.path.normpath(str(path))


def touch(path):
    """Un montage vient d'être modifié : il passe en tête."""
    d = _read()
    d["montages"][_key(path)] = time.time()
    d["montages"] = dict(sorted(d["montages"].items(), key=lambda x: -x[1])[:KEEP])
    _write(d)


def forget(path):
    d = _read()
    if d["montages"].pop(_key(path), None) is not None:
        _write(d)


def add_export(path):
    d = _read()
    d["exports"] = ([_key(path)] + [x for x in d["exports"] if x != _key(path)])[:500]
    _write(d)


def is_export(path, known=None):
    known = _read()["exports"] if known is None else known
    return _key(path) in known or bool(EXPORT_NAME.search(Path(path).stem))


def exports():
    return set(_read()["exports"])


def montages(folder=None):
    """[(chemin, date)] du plus récent au plus ancien ; seulement les vidéos qui existent encore. folder : dossier des
    vidéos, pour retrouver aussi les montages faits avant cette liste (fichier .sous-titres.json à côté)."""
    found = dict(_read()["montages"])
    if folder and os.path.isdir(folder):
        by_stem = {}
        with os.scandir(folder) as it:
            names = [(e.name, e.path) for e in it if e.is_file()]
        for name, path in names:
            if name.lower().endswith((".mp4", ".mkv", ".mov")):
                by_stem[Path(name).stem] = _key(path)
        for name, path in names:
            stem = name[: -len(".sous-titres.json")] if name.endswith(".sous-titres.json") else None
            if stem in by_stem and by_stem[stem] not in found:
                found[by_stem[stem]] = os.path.getmtime(path)
    return sorted(((p, t) for p, t in found.items() if os.path.isfile(p)), key=lambda x: -x[1])
