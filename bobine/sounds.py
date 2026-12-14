"""Petits sons de début et de fin d'enregistrement (fichiers dans assets/sounds, générés par assets/build_sounds.py)."""
import winsound

from .config import ASSETS, log


def play(name):
    """Joue le son sans bloquer. Renvoie False s'il est introuvable ou si Windows le refuse."""
    path = ASSETS / "sounds" / f"{name}.wav"
    try:
        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        return path.exists()
    except (RuntimeError, OSError) as e:
        log(f"son « {name} » : {e}")
        return False
