"""Génère les deux petits sons de l'enregistrement (début : deux notes qui montent ; fin : deux notes qui descendent).
Sons synthétisés, doux et courts (crête à -16 dBFS) : aucun fichier extérieur, aucune licence."""
from pathlib import Path
import wave

import numpy as np

OUT = Path(__file__).parent / "sounds"
SR = 48000


def note(freq, dur, decay):
    t = np.arange(int(SR * dur)) / SR
    env = np.minimum(t / 0.006, 1.0) * np.exp(-t / decay)                      # attaque 6 ms, puis extinction douce
    tone = np.sin(2 * np.pi * freq * t) + 0.18 * np.sin(2 * np.pi * freq * 2 * t) * np.exp(-t / (decay * 0.5))
    return tone * env


def chime(freqs, gap=0.115, dur=0.30, decay=0.075, peak_db=-16.0):
    total = int(SR * (gap * (len(freqs) - 1) + dur)) + 1
    out = np.zeros(total)
    for i, f in enumerate(freqs):
        n = note(f, dur, decay)
        s = int(SR * gap * i)
        out[s:s + len(n)] += n
    out *= 10 ** (peak_db / 20) / np.max(np.abs(out))
    fade = int(SR * 0.012)
    out[-fade:] *= np.linspace(1, 0, fade)                                      # sortie sans clic
    return out


def save(name, data):
    OUT.mkdir(exist_ok=True)
    with wave.open(str(OUT / f"{name}.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((data * 32767).astype("<i2").tobytes())


if __name__ == "__main__":
    save("start", chime([784.0, 1174.7]))          # sol5 -> ré6 : ça démarre
    save("stop", chime([1174.7, 784.0]))           # ré6 -> sol5 : c'est fini
    print("sons générés :", sorted(p.name for p in OUT.glob("*.wav")))
