"""Petits sons (sans rien jouer : PlaySound est remplacé), message F12 et réglages. Données temporaires."""
import os
import sys
import tempfile
import wave
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="cadre-snd-")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import winsound

import numpy as np
from PySide6.QtWidgets import QApplication

from bobine import sounds
from bobine.config import ASSETS, Config
from bobine.hotkey import MOD_CONTROL, MOD_SHIFT, refusal_reason
from bobine.ui.pages import SettingsPage

app = QApplication([])
results = []


def check(name, cond, info=""):
    results.append(bool(cond))
    print(("OK   " if cond else "ÉCHEC"), name, info)


for name in ("start", "stop"):
    with wave.open(str(ASSETS / "sounds" / f"{name}.wav")) as w:
        data = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(float) / 32768
        dur, sr = w.getnframes() / w.getframerate(), w.getframerate()
    peak_db = 20 * np.log10(np.abs(data).max())
    check(f"son « {name} » : court ({dur:.2f} s), discret (crête {peak_db:.1f} dBFS), fin sans clic",
          0.2 < dur < 0.8 and peak_db < -12 and abs(data[-1]) < 1e-3 and sr == 48000)

calls = []
real = winsound.PlaySound
winsound.PlaySound = lambda path, flags: calls.append((Path(path).name, flags))
check("play('start') : joue le bon fichier, sans bloquer", sounds.play("start") and calls[-1][0] == "start.wav" and calls[-1][1] & winsound.SND_ASYNC, calls)
check("play d'un son absent : renvoie False", not sounds.play("inexistant"))
winsound.PlaySound = real

check("F12 seule : message clair si le hook échouait", "F12" in refusal_reason(0x7B, 0) and "Ctrl + F12" in refusal_reason(0x7B, 0))
check("Maj + F12 : même message", "F12" in refusal_reason(0x7B, MOD_SHIFT) and "déjà utilisé" not in refusal_reason(0x7B, MOD_SHIFT))
check("Ctrl + F12 : message de conflit", "déjà utilisé" in refusal_reason(0x7B, MOD_CONTROL), refusal_reason(0x7B, MOD_CONTROL))
check("autre touche refusée : message de conflit", "déjà utilisé" in refusal_reason(0x77, 0))

cfg = Config()
page = SettingsPage(cfg)
page.hotkey_result(False, "F12", refusal_reason(0x7B, 0))
check("réglages : le message F12 s'affiche et l'ancien raccourci est conservé", "F12" in page.hk_row.desc.text() and "conservé" in page.hk_row.desc.text())
page.rec_hotkey_result(False, "F12", refusal_reason(0x7B, 0))
check("réglages vidéo : même message", "F12" in page.rec_hk_row.desc.text())
check("sons activés par défaut, son de l'ordinateur désactivé", cfg["rec_sounds"] is True and cfg["rec_system"] is False)

failed = results.count(False)
print(f"\n{len(results) - failed}/{len(results)} vérifications OK")
sys.exit(1 if failed else 0)
