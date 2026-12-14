"""F12 comme raccourci, réel : Windows refuse RegisterHotKey pour F12, Cadre passe par un hook clavier.
Appuis simulés (keybd_event) avalés par le hook : ils n'atteignent pas l'application au premier plan. Rien n'est écrit sur le disque."""
import ctypes
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication

from bobine.hotkey import MOD_SHIFT, Hotkey, _user32

app = QApplication([])
results = []


def check(name, cond, info=""):
    results.append(bool(cond))
    print(("OK   " if cond else "ÉCHEC"), name, info)


def press(vk, shift=False):
    kb = ctypes.windll.user32.keybd_event
    if shift:
        kb(0x10, 0, 0, 0)
    kb(vk, 0, 0, 0)
    kb(vk, 0, 2, 0)
    if shift:
        kb(0x10, 0, 2, 0)
    end = time.time() + 0.6
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


check("Windows refuse bien F12 à RegisterHotKey (sinon le hook est inutile)", not _user32.RegisterHotKey(None, 0x1F12, 0x4000, 0x7B))
hits, shift_hits = [], []
cap = Hotkey(app, lambda: hits.append(1), 0xCAD1)
vid = Hotkey(app, lambda: shift_hits.append(1), 0xCAD2)
check("F12 accepté comme raccourci de capture", cap.register(0x7B, 0))
check("Maj + F12 accepté comme raccourci vidéo", vid.register(0x7B, MOD_SHIFT))
press(0x7B)
check("F12 déclenche la capture une fois", len(hits) == 1 and not shift_hits, f"{len(hits)} / {len(shift_hits)}")
press(0x7B, shift=True)
check("Maj + F12 déclenche la vidéo, pas la capture", len(shift_hits) == 1 and len(hits) == 1, f"{len(hits)} / {len(shift_hits)}")
cap.register(0x7B, 0)          # ré-enregistrer remplace l'ancien hook, sans doublon
press(0x7B)
check("après ré-enregistrement : un seul déclenchement", len(hits) == 2, len(hits))
cap.unregister()
vid.unregister()
check("désenregistré : hooks retirés", cap._hook is None and vid._hook is None and not cap.registered)

failed = results.count(False)
print(f"\n{len(results) - failed}/{len(results)} vérifications OK")
sys.exit(1 if failed else 0)
