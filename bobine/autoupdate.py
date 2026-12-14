"""Mise à jour de l'app : regarde sur GitHub s'il existe une version plus récente, la télécharge et l'installe.

Fichier identique dans Cadre, GrabBox, Pince, Flow Local et Mire.
- Réglage « Mettre à jour automatiquement » désactivé : l'app demande « Mettre à jour ? ».
- Activé : elle télécharge en silence puis s'installe dès qu'elle n'est pas occupée, et redémarre toute seule.
Ne fait rien quand l'app tourne depuis le code source (seule la version installée se met à jour).
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QMessageBox, QProgressDialog

OWNER = "Viisp"
API = "https://api.github.com/repos/{owner}/{repo}/releases/latest"
HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "Viisp-app-updater"}
FIRST_CHECK_MS = 8_000              # laisse l'app démarrer tranquillement
EVERY_MS = 6 * 3600 * 1000          # puis toutes les 6 heures (apps qui restent ouvertes près de l'horloge)
BUSY_RETRY_MS = 5 * 60 * 1000       # app occupée (film, dictée, téléchargement) : on réessaie plus tard


def version_tuple(text):
    nums = [int(n) for n in re.findall(r"\d+", str(text))[:3]]
    return tuple(nums + [0] * (3 - len(nums)))


def installed():
    """Vrai pour la version installée (PyInstaller), faux quand l'app tourne depuis le code source."""
    return bool(getattr(sys, "frozen", False))


def latest(repo, timeout=10):
    """Dernière version publiée : {version, url, name, size, sha256} ou None."""
    req = urllib.request.Request(API.format(owner=OWNER, repo=repo), headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    asset = next((a for a in data.get("assets", [])
                  if a.get("name", "").lower().endswith(".exe") and "setup" in a["name"].lower()), None)
    if not asset or data.get("draft") or data.get("prerelease"):
        return None
    digest = asset.get("digest") or ""
    return {"version": data.get("tag_name", "").lstrip("v"), "url": asset["browser_download_url"], "name": asset["name"],
            "size": int(asset.get("size") or 0), "sha256": digest.split(":", 1)[1] if digest.startswith("sha256:") else ""}


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _valid(path, info):
    try:
        if info["size"] and path.stat().st_size != info["size"]:
            return False
        return not info["sha256"] or _sha256(path) == info["sha256"].lower()
    except OSError:
        return False


def download(info, folder, progress=None, cancelled=lambda: False):
    """Télécharge l'installeur (reprend celui déjà téléchargé s'il est complet) et vérifie son empreinte."""
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / info["name"]
    if dest.exists() and _valid(dest, info):
        return dest
    for old in folder.glob("*"):                 # anciens installeurs : inutile de les garder
        try:
            old.unlink()
        except OSError:
            pass
    part = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(info["url"], headers={"User-Agent": HEADERS["User-Agent"]})
    with urllib.request.urlopen(req, timeout=30) as r, open(part, "wb") as f:
        total = int(r.headers.get("Content-Length") or info["size"] or 0)
        done = 0
        while True:
            if cancelled():
                raise InterruptedError("annulé")
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    os.replace(part, dest)
    if not _valid(dest, info):
        dest.unlink(missing_ok=True)
        raise ValueError("installeur incomplet ou abîmé")
    return dest


def launch_installer(path, relaunch_args=""):
    """Lance l'installeur en mode discret (petite fenêtre de progression), qui rouvre l'app à la fin."""
    args = [str(path), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/CLOSEAPPLICATIONS", "/update=1"]
    if relaunch_args:
        args.append(f"/relaunch={relaunch_args}")
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(args, creationflags=flags, close_fds=True)


class Updater(QObject):
    """Vérifie au démarrage puis régulièrement. Tout le réseau se fait hors de l'interface."""
    _found = Signal(dict)
    _ready = Signal(dict, str)
    _progress = Signal(int, int)
    _failed = Signal(str)

    def __init__(self, app_name, repo, version, auto, quit_app, data_dir, busy=lambda: False,
                 relaunch_args=lambda: "", parent_window=lambda: None, log=lambda m: None):
        super().__init__()
        self.app_name, self.repo, self.version = app_name, repo, version
        self.auto, self.quit_app, self.busy = auto, quit_app, busy
        self.relaunch_args, self.parent_window, self.log = relaunch_args, parent_window, log
        # à côté de l'app installée (même disque qu'elle), pas dans %APPDATA%
        self.folder = (Path(sys.executable).parent if installed() else Path(data_dir)) / "mises-a-jour"
        self.old_folder = Path(data_dir) / "mises-a-jour"   # ancien emplacement (%APPDATA%, disque C)
        self.asking = self.working = False
        self.declined = None                     # version refusée : on ne redemande pas avant la suivante
        self.dialog = None
        self._cancel = False
        self._found.connect(self._on_found)
        self._ready.connect(self._on_ready)
        self._progress.connect(self._on_progress)
        self._failed.connect(self._on_failed)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check)

    def start(self):
        if not installed():
            return
        if self.old_folder != self.folder and self.old_folder.is_dir():   # vieux installeurs restés sur C
            for old in self.old_folder.glob("*"):
                try:
                    old.unlink()
                except OSError:
                    pass
            try:
                self.old_folder.rmdir()
            except OSError:
                pass
        for old in self.folder.glob("*"):        # installeur d'une mise à jour déjà faite : inutile de le garder
            if version_tuple(old.name) <= version_tuple(self.version):
                try:
                    old.unlink()
                except OSError:
                    pass
        QTimer.singleShot(FIRST_CHECK_MS, self.check)
        self.timer.start(EVERY_MS)

    # --- vérification ---
    def check(self):
        if self.asking or self.working:
            return
        threading.Thread(target=self._check_worker, daemon=True).start()

    def _check_worker(self):
        try:
            info = latest(self.repo)
        except Exception as e:                   # hors ligne, GitHub indisponible… : on réessaiera plus tard
            self.log(f"mise à jour : vérification impossible ({e})")
            return
        if info and version_tuple(info["version"]) > version_tuple(self.version):
            self._found.emit(info)

    def _on_found(self, info):
        if self.auto():
            self.log(f"mise à jour : {info['version']} trouvée, téléchargement discret")
            self._download(info, silent=True)
        elif self.declined != info["version"]:
            self._ask(info)

    # --- mode « demander » ---
    def _ask(self, info):
        self.asking = True
        box = QMessageBox(self.parent_window())
        box.setWindowTitle(self.app_name)
        box.setIcon(QMessageBox.Question)
        box.setText(f"Une nouvelle version de {self.app_name} est disponible ({info['version']}).\n\nMettre à jour ?")
        box.setInformativeText(f"{self.app_name} va se fermer quelques secondes puis se rouvrir tout seul.")
        yes = box.addButton("Mettre à jour", QMessageBox.AcceptRole)
        box.addButton("Plus tard", QMessageBox.RejectRole)
        box.setDefaultButton(yes)
        box.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        box.exec()
        self.asking = False
        if box.clickedButton() is not yes:
            self.declined = info["version"]
            return
        if self.busy():
            QMessageBox.information(self.parent_window(), self.app_name,
                                    f"{self.app_name} est occupé. La mise à jour se fera dès qu'il aura fini.")
        self._download(info, silent=False)

    # --- téléchargement puis installation ---
    def _download(self, info, silent):
        self.working, self._cancel = True, False
        self.silent = silent
        if not silent:
            self.dialog = QProgressDialog(f"Téléchargement de {self.app_name} {info['version']}…", "Annuler", 0, 100,
                                          self.parent_window())
            self.dialog.setWindowTitle(self.app_name)
            self.dialog.setWindowModality(Qt.WindowModal)
            self.dialog.setMinimumDuration(0)
            self.dialog.canceled.connect(self._on_cancel)
            self.dialog.show()

        def work():
            try:
                path = download(info, self.folder, progress=None if silent else self._progress.emit,
                                cancelled=lambda: self._cancel)
                self._ready.emit(info, str(path))
            except Exception as e:
                self._failed.emit(str(e))
        threading.Thread(target=work, daemon=True).start()

    def _on_cancel(self):
        self._cancel = True

    def _on_progress(self, done, total):
        if self.dialog and total:
            self.dialog.setValue(min(99, done * 100 // total))

    def _on_failed(self, why):
        self.working = False
        self._close_dialog()
        self.log(f"mise à jour : échec du téléchargement ({why})")
        if not self.silent and not self._cancel:
            QMessageBox.warning(self.parent_window(), self.app_name,
                                "La mise à jour n'a pas pu être téléchargée. Elle sera reproposée plus tard.")

    def _on_ready(self, info, path):
        self._close_dialog()
        self._install_when_free(info, path)

    def _install_when_free(self, info, path):
        if self.busy():                          # jamais pendant un film, une dictée ou un téléchargement
            QTimer.singleShot(BUSY_RETRY_MS, lambda: self._install_when_free(info, path))
            return
        self.log(f"mise à jour : installation de {info['version']}")
        try:
            launch_installer(path, self.relaunch_args())
        except OSError as e:
            self.working = False
            self.log(f"mise à jour : l'installeur n'a pas démarré ({e})")
            return
        self.quit_app()

    def _close_dialog(self):
        if self.dialog:
            self.dialog.close()
            self.dialog = None

