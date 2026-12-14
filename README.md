# Bobine

Enregistrement d'écran et montage vidéo pour Windows, tout sur ton PC, sans abonnement. Bobine reprend la partie vidéo de Cadre (Cadre ne fait plus que les captures d'écran).

## Fonctions

- **Enregistrer l'écran** (Shift + Insert, modifiable) : un écran, tous les écrans, une fenêtre ou une zone. Carte NVIDIA quand elle est là, micro et sons du PC au choix.
- **Aperçu façon OBS** (F6) : l'image filmée, la caméra à placer à la souris, le mélangeur son.
- **Replay** (F11) : garde les dernières secondes.
- **Annoter pendant le film**.
- **Montage** : timeline, ciseau, sous-titres automatiques (faster-whisper, sur la carte graphique), styles TikTok, émojis, format vertical.
- **Historique** de tes vidéos.

Au premier lancement, Bobine reprend les réglages vidéo de Cadre (micro, caméra, raccourcis, qualité).

## Données

Réglages et journal : `%APPDATA%\Bobine`. Vidéos : `D:\Bobine` (ou `Vidéos\Bobine` sans disque D).

## Installation depuis le code

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install PySide6-Essentials PySide6-Addons pillow numpy pyaudiowpatch faster-whisper
.\.venv\Scripts\pythonw main.py
```

Installeur : `build.ps1` (PyInstaller + Inno Setup 6) ; GitHub le fabrique et le publie à chaque envoi.
