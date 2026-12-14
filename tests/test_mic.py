"""Micro choisi : gardé au redémarrage, même si Windows le renomme (« 2- … ») ou le présente en retard."""
import os
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="cadre-mic-")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication

from bobine.config import Config
from bobine.recorder import find_mic
from bobine.ui.pages import RecordPage

app = QApplication([])
results = []


def check(name, cond, info=""):
    results.append(bool(cond))
    print(("OK   " if cond else "ÉCHEC"), name, info)


SONAR = "SteelSeries Sonar - Microphone (SteelSeries Sonar Virtual Audio Device)"
check("même nom", find_mic(SONAR, ["Autre", SONAR]) == SONAR)
check("renommé « 2- »", find_mic("Microphone (Blue Yeti)", ["Microphone (2- Blue Yeti)"]) == "Microphone (2- Blue Yeti)")
check("« 2- » disparu", find_mic("Microphone (2- Blue Yeti)", ["Microphone (Blue Yeti)"]) == "Microphone (Blue Yeti)")
check("absent", find_mic(SONAR, ["Microphone (Realtek)"]) is None)
check("aucun choisi", find_mic("", [SONAR]) is None)

cfg = Config()
cfg.set("rec_mic", SONAR)
page = RecordPage(cfg)
check("page créée", page is not None)
sel = page.mic_sel
check("micro affiché avant la liste", sel.currentData() == SONAR, sel.currentText())
page.set_mics([])                                   # démarrage de Windows : micros pas encore prêts
check("liste vide : choix gardé", sel.currentData() == SONAR and Config()["rec_mic"] == SONAR, sel.currentText())
page.set_mics(["Microphone (Realtek)", SONAR])      # quelques secondes plus tard
check("liste arrivée : micro choisi", sel.currentData() == SONAR and sel.currentText() == SONAR)
cfg.set("rec_mic", "Microphone (Blue Yeti)")
page.set_mics(["Microphone (2- Blue Yeti)"])
check("renommé : suivi", sel.currentData() == "Microphone (2- Blue Yeti)" and Config()["rec_mic"] == "Microphone (2- Blue Yeti)")

# avant chaque film : si le micro n'était pas dans la liste lue au démarrage, la liste est relue
from bobine import recorder
calls = []
recorder.list_mics = lambda: calls.append(1) or ([] if len(calls) == 1 else [SONAR])
recorder._mics["list"] = None
check("démarrage : liste vide", recorder.find_mic(SONAR, recorder.mics()) is None)
check("avant le film : relue, micro trouvé", recorder.find_mic(SONAR, recorder.mics(refresh=True)) == SONAR and len(calls) == 2)

print(f"\n{sum(results)}/{len(results)} réussis")
sys.exit(0 if all(results) else 1)
