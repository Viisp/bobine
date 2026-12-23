"""Point d'entrée : raccourcis globaux, capture, enregistrement vidéo, historique, icône de la zone de notification."""
import ctypes
import json
import sys
import threading
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QFile, QObject, QRect, QTimer, Signal
from PySide6.QtGui import QAction, QFont, QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import autoupdate, system
from .config import ASSETS, DATA, ROOT, Config, log
from .history import new_path
from .hotkey import Hotkey, label_for
from . import shortcuts
from . import sounds
from .hotkey import refusal_reason
from .replay import Replay
from .recorder import Recorder, detect_dda, detect_encoder, ffmpeg_path, find_mic, list_cameras, mics, pick_camera
from .screens import grab_desktop, screen_list, window_rects
from .ui.overlay import Overlay
from .ui.live import bring_to_front, open_live
from .ui.record import RecordBar, RecordFrame, exclude_from_capture, include_in_capture
from .ui.theme import QSS
from .ui.notice import notify
from .ui.window import MainWindow
from .version import VERSION

SERVER_NAME = "Bobine-single-instance"
HOTKEY_BASE_ID = 0xCB10              # un identifiant Windows par action (voir shortcuts.py)


class _Encoder(QObject):
    ready = Signal(object)


class _Mics(QObject):
    ready = Signal(list)


def run():
    # identité propre dans la barre des tâches : sans elle, Windows affiche l'icône de pythonw.exe
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Viisp.Bobine")
    except Exception:
        pass

    def excepthook(kind, value, tb):
        log("ERREUR " + "".join(traceback.format_exception(kind, value, tb)).strip())

    sys.excepthook = excepthook
    log(f"démarrage (instance {'cachée' if '--hidden' in sys.argv else 'visible'})")
    app = QApplication(sys.argv)
    app.setApplicationName("Bobine")
    app.setWindowIcon(QIcon(str(ASSETS / "app.ico")))
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    font = QFont("Segoe UI Variable Text")
    font.setPixelSize(14)
    app.setFont(font)
    app.setStyleSheet(QSS)

    # une seule instance : un second lancement rouvre la fenêtre de la première
    probe = QLocalSocket()
    probe.connectToServer(SERVER_NAME)
    if probe.waitForConnected(400):
        probe.write(b"show")
        probe.waitForBytesWritten(400)
        sys.exit(0)
    QLocalServer.removeServer(SERVER_NAME)
    server = QLocalServer()
    server.listen(SERVER_NAME)

    cfg = Config()
    win = MainWindow(cfg)
    tray = QSystemTrayIcon(QIcon(str(ASSETS / "app.ico")), app)
    tray.setToolTip("Bobine")
    recorder = Recorder(cfg)
    replay = Replay(cfg)
    state = {"overlay": None, "restore": False, "rec_restore": False, "rec_asked": -10.0}
    rec_ui = {"frame": None, "bar": None, "live": None, "region": None, "box": None}
    montages = {}

    def key_text(action):
        return shortcuts.label(cfg, action)

    def with_key(text, action):
        k = key_text(action)
        return f"{text}  ({k})" if k else text

    def rec_hotkey_text():
        return key_text("rec")

    def show_window():
        if win.isMinimized():
            win.showNormal()
        win.show()
        win.raise_()
        win.activateWindow()
        win.history.refresh()

    def on_finished(action, image):
        """Fin du choix de la zone à filmer."""
        log(f"zone choisie : {action}")
        state["overlay"] = None
        if action == "record":                           # choix de la zone à filmer terminé
            rect, scale = image
            state["rec_asked"] = time.monotonic()
            QTimer.singleShot(150, lambda: start_recording(rect, scale, frame=True))
            return
        if action == "cancel" and state["rec_restore"]:
            state["rec_restore"] = False
            show_window()
            return
        if state["rec_restore"]:
            state["rec_restore"] = False
            show_window()

    # ---------- enregistrement vidéo ----------
    def toggle_recording():
        if recorder.active:
            stop_recording()
        elif state["overlay"] is None and time.monotonic() - state["rec_asked"] > 1.0:
            begin_recording()                            # double appui : le premier est encore en train de démarrer

    def begin_recording():
        if not ffmpeg_path():
            tray.showMessage("Enregistrement indisponible", "ffmpeg est introuvable.", QSystemTrayIcon.Warning, 5000)
            return
        state["rec_asked"] = time.monotonic()
        state["rec_restore"] = False                     # Bobine reste ouvert : visible à l'écran, jamais dans la vidéo
        exclude_from_capture(win)
        target = cfg["rec_target"]
        recorder.window = None
        log(f"enregistrement demandé : {target}")
        if target == "zone":
            QTimer.singleShot(150, pick_zone)
        else:
            QTimer.singleShot(300, lambda: start_fullscreen(target))

    def pick_zone():
        bg, virt, scale = grab_desktop()
        ratio = None if cfg["rec_ratio"] == "free" else tuple(int(v) for v in cfg["rec_ratio"].split(":"))
        ov = Overlay(bg, virt, scale, [] if ratio else window_rects(scale), cfg, mode="record", ratio=ratio)
        state["overlay"] = ov
        ov.finished.connect(on_finished)
        ov.present()

    def start_fullscreen(target):
        recorder.window = None
        if target == "window":
            from .screens import find_window, window_rect
            hwnd, title = find_window(cfg["rec_window_exe"], cfg["rec_window_title"])
            if not hwnd:
                tray.showMessage("Fenêtre introuvable", f"« {cfg['rec_window_title'] or cfg['rec_window_exe']} » n'est pas "
                                 "ouverte. Lance-la, ou choisis une autre source.", QSystemTrayIcon.Warning, 5000)
                if state["rec_restore"]:
                    state["rec_restore"] = False
                    show_window()
                return
            scale = max(s for _, _, s in screen_list())
            recorder.window = hwnd
            log(f"fenêtre filmée : {title} ({cfg['rec_window_exe']})")
            start_recording(window_rect(hwnd, scale), scale, frame=False)
            return
        screens = screen_list()
        if target == "all":
            rect = QRect()
            for _, g, _ in screens:
                rect = rect.united(g)
            scale = max(s for _, _, s in screens)
        else:
            _, rect, scale = screens[min(cfg["rec_screen"], len(screens) - 1)]
        start_recording(rect, scale, frame=False)

    def start_recording(rect, scale, frame):
        if cfg["rec_sounds"]:
            # le film se prépare pendant le « ding » (0,42 s) : ffmpeg met ~0,45 s à ouvrir le micro et ne prend le son de
            # l'ordinateur qu'une fois prêt, donc le ding n'est pas enregistré, et on ne perd plus ~1 s de voix au début
            sounds.play("start")
            QTimer.singleShot(60, lambda: begin_film(rect, scale, frame))
        else:
            begin_film(rect, scale, frame)

    def begin_film(rect, scale, frame):
        x, y, w, h = (round(rect.x() * scale), round(rect.y() * scale), round(rect.width() * scale), round(rect.height() * scale))
        recorder.cam = None
        state["rec_starting"] = True                     # la webcam ne doit plus être rouverte par Qt : ffmpeg la prend
        st = state.get("studio")
        if cfg["rec_preview"] and (st is None or not st.isVisible()) and not state.get("studio_hidden"):
            st = open_studio(box=(x, y, w, h))
        if cfg["cam_on"]:
            # comme OBS : la caméra est une source de la vidéo, à la place choisie dans l'aperçu ; ffmpeg l'incruste, calée sur
            # le micro (même entrée DirectShow). Qt la libère d'abord : une webcam ne s'ouvre qu'une fois.
            feed = state.pop("cam_feed", None)
            desc = cfg["cam_device"] or (feed.device_name() if feed is not None else "")
            ratio = 1.0 if cfg["cam_square"] else (feed.ratio if feed is not None else st.cam_ratio if st is not None else 16 / 9)
            if feed is not None:
                feed.stop()
                feed.deleteLater()
            names = state.get("dshow_cams") or list_cameras()
            if names:
                name = pick_camera(names, desc)
                fx, fy, fw = (cfg["cam_frac"] if len(cfg["cam_frac"]) == 3 else [0.73, 0.69, 0.25])
                fh = min(1.0, fw * (w / max(1, h)) / ratio)
                fx, fy = min(max(0.0, fx), 1 - fw), min(max(0.0, fy), 1 - fh)
                recorder.cam = (name, fx, fy, fw, fh, cfg["cam_mirror"])
                log(f"caméra dans la vidéo : {name}")
            else:
                notify("Caméra introuvable", "Enregistrement sans caméra", 3000)
        recorder.preview_width = st.preview_width() if st is not None and st.isVisible() else 0
        if replay.active:                                # un seul ffmpeg sur le micro : le replay reprend après le film
            replay.rec.stop()
        path = new_path(cfg["folder"], ".mkv" if cfg["rec_container"] == "mkv" else ".mp4")
        try:
            recorder.start(x, y, w, h, str(path))
        except (RuntimeError, OSError) as e:
            state["rec_starting"] = False
            QTimer.singleShot(400, cam_feed_sync)
            tray.showMessage("Enregistrement impossible", str(e), QSystemTrayIcon.Warning, 5000)
            if state["rec_restore"]:
                state["rec_restore"] = False
                show_window()
            return
        state["rec_starting"] = False
        if frame:
            rec_ui["frame"] = RecordFrame(rect)
            rec_ui["frame"].show()
            exclude_from_capture(rec_ui["frame"])
        bar = RecordBar(recorder.elapsed, cfg["rec_hint"], cfg["rec_mic"])
        bar.set_info(recorder.audio)
        if recorder.notice:
            tray.showMessage("Enregistrement", recorder.notice, QSystemTrayIcon.Warning, 5000)
            recorder.notice = ""
        bar.stop_requested.connect(stop_recording)
        bar.discard_requested.connect(discard_recording)
        bar.annotate_requested.connect(toggle_annotation)
        rec_ui["region"] = rect
        bar.place(rect)                                  # en haut de l'écran : elle démarre rangée, seul le témoin s'affiche
        if not bar.tucked:
            bar.show()
            exclude_from_capture(bar)                     # la barre reste visible à l'écran mais n'apparaît jamais dans la vidéo
        rec_ui["bar"] = bar
        rec_ui["box"] = (x, y, w, h)
        if st is not None:
            st.enter_recording(recorder)
            st.set_source((x, y, w, h))
        rec_act.setText("Arrêter l'enregistrement")
        tray.setToolTip("Bobine : enregistrement en cours")

    def toggle_annotation():
        """Ouvre ou ferme l'annotation en direct : un calque filmé et une barre d'outils jamais filmée."""
        if rec_ui["live"] is not None:
            close_live()
        elif recorder.active and rec_ui["region"] is not None:
            rec_ui["live"] = open_live(rec_ui["region"], cfg)
            rec_ui["live"][1].closed.connect(toggle_annotation)
            # la barre « Arrêter / Annoter » doit rester cliquable au-dessus du calque, elle aussi
            rec_ui["live"][0].touched.connect(lambda: bring_to_front(rec_ui["bar"], rec_ui["live"] and rec_ui["live"][1]))
            if rec_ui["bar"]:
                rec_ui["bar"].set_annotating(True)

    def close_live():
        if rec_ui["live"] is not None:
            for w in rec_ui["live"]:
                w.hide()
                w.deleteLater()
            rec_ui["live"] = None
        if rec_ui["bar"]:
            rec_ui["bar"].set_annotating(False)

    def stop_recording():
        if recorder.active:
            if rec_ui["bar"]:
                rec_ui["bar"].set_finishing()
            if state.get("studio") is not None:
                state["studio"].set_finishing()
            recorder.stop()

    def discard_recording():
        """Bouton corbeille de la barre : arrête et jette la vidéo (dans la corbeille Windows, donc récupérable)."""
        if not recorder.active:                          # déjà arrêté : ne pas jeter la prochaine vidéo
            return
        state["discard"] = True
        stop_recording()

    def close_rec_ui():
        close_live()
        if rec_ui["frame"] is not None:
            rec_ui["frame"].hide()
            rec_ui["frame"].deleteLater()
        if rec_ui["bar"] is not None:
            rec_ui["bar"].dispose()                      # la barre et son témoin (point rouge ou liseré)
        st = state.get("studio")
        if st is not None:
            st.leave_recording()
            st.set_source(source_box())
        QTimer.singleShot(400, cam_feed_sync)            # la webcam revient dans l'aperçu une fois libérée par ffmpeg
        rec_ui["frame"] = rec_ui["bar"] = rec_ui["box"] = None
        include_in_capture(win)
        rec_act.setText(with_key("Enregistrer l'écran", "rec"))
        tray.setToolTip("Bobine")
        if state["rec_restore"]:
            state["rec_restore"] = False
            show_window()
        elif win.isVisible():
            win.history.refresh()

    # ---------- replay ----------
    def replay_text():
        return key_text("replay")

    def start_replay():
        if not cfg["replay_on"] or replay.active or recorder.active:
            return
        screens = screen_list()
        if not screens:
            return
        _, rect, scale = screens[min(cfg["rec_screen"], len(screens) - 1)]
        try:
            replay.start(round(rect.x() * scale), round(rect.y() * scale), round(rect.width() * scale),
                         round(rect.height() * scale))
        except (RuntimeError, OSError) as e:
            log(f"replay impossible : {e}")
            tray.showMessage("Replay indisponible", str(e), QSystemTrayIcon.Warning, 5000)

    def set_replay(on):
        if on:
            start_replay()
        else:
            replay.stop()
        replay_act.setText(with_key("Enregistrer le replay", "replay"))

    def save_replay():
        if recorder.active and recorder.t0:             # pendant un film : ses dernières secondes, le film continue
            dst = Path(cfg["folder"]) / time.strftime("Replay %Y-%m-%d %H-%M-%S.mp4")
            replay.clip_recording(recorder.path, recorder.elapsed(), str(dst))
            return
        if not replay.active:
            tray.showMessage("Replay", "Pendant un enregistrement, ce raccourci garde les dernières secondes. Hors "
                             "enregistrement, active « Replay » dans Enregistrer l'écran.", QSystemTrayIcon.Information, 5000)
            return
        dst = Path(cfg["folder"]) / time.strftime("Replay %Y-%m-%d %H-%M-%S.mp4")
        replay.save(str(dst))

    def on_replay_saved(path):
        if cfg["rec_sounds"]:
            sounds.play("stop")
        notify("Replay enregistré", f"{cfg['replay_seconds']} dernières secondes", 3000)
        if win.isVisible():
            win.history.refresh()

    replay.saved.connect(on_replay_saved)
    replay.failed.connect(lambda m: tray.showMessage("Replay", m, QSystemTrayIcon.Warning, 5000))

    # ---------- caméra ----------
    def set_camera(on):
        """Caméra dans la vidéo (oui / non). Elle se place dans l'aperçu, jamais sur l'écran filmé."""
        on = bool(on)
        if not win.quitting:
            cfg.set("cam_on", on)
        if on and not state.get("dshow_cams"):
            threading.Thread(target=lambda: state.__setitem__("dshow_cams", list_cameras()), daemon=True).start()
        cam_act.blockSignals(True)
        cam_act.setChecked(on)
        cam_act.blockSignals(False)
        win.record.set_camera_shown(on)
        st = state.get("studio")
        if st is not None:
            st.set_camera(on)
        if on and not recorder.active and (st is None or not st.isVisible()):
            open_studio()                                # pour la placer
        cam_feed_sync()

    def cam_feed_sync():
        """La webcam n'est lue par Qt que pour l'aperçu visible, caméra demandée, hors enregistrement."""
        st = state.get("studio")
        want = bool(cfg["cam_on"] and st is not None and st.isVisible() and not recorder.active
                    and not state.get("rec_starting"))
        feed = state.get("cam_feed")
        if want and feed is None:
            from .ui.camera import CameraFeed
            feed = state["cam_feed"] = CameraFeed(cfg)
            feed.frame.connect(on_cam_frame)
            feed.failed.connect(lambda msg: state.get("studio") and state["studio"].set_camera(cfg["cam_on"], msg))
            st.set_cam_ratio(feed.ratio)
            st.set_camera(True, feed.error or "Caméra…")
            feed.start()
        elif not want and feed is not None:
            state["cam_feed"] = None
            feed.stop()
            feed.deleteLater()

    def on_cam_frame(img):
        st = state.get("studio")
        if st is not None:
            st.set_cam_image(img)

    # ---------- aperçu (comme OBS) ----------
    def source_box():
        """Ce qui sera filmé (pixels réels), pour l'aperçu avant l'enregistrement. Zone : l'écran choisi."""
        screens = screen_list()
        if cfg["rec_target"] == "window":
            from .screens import find_window, window_rect
            hwnd, _ = find_window(cfg["rec_window_exe"], cfg["rec_window_title"])
            if hwnd:
                scale = max(s for _, _, s in screens)
                r = window_rect(hwnd, scale)
                return (round(r.x() * scale), round(r.y() * scale), round(r.width() * scale), round(r.height() * scale))
        if cfg["rec_target"] == "all":
            r = QRect()
            for _, g, _ in screens:
                r = r.united(g)
            scale = max(s for _, _, s in screens)
        else:
            _, r, scale = screens[min(cfg["rec_screen"], len(screens) - 1)]
        return (round(r.x() * scale), round(r.y() * scale), round(r.width() * scale), round(r.height() * scale))

    def open_studio(box=None):
        st = state.get("studio")
        if st is None:
            from .ui.preview import PreviewWindow
            st = state["studio"] = PreviewWindow(cfg, preview_text())
            st.record_clicked.connect(toggle_recording)
            st.discard_clicked.connect(discard_recording)
            st.camera_toggled.connect(set_camera)
            st.cam_moved.connect(recorder.move_cam)
            st.gain_changed.connect(on_gain)
            st.closed.connect(lambda: QTimer.singleShot(0, cam_feed_sync))
            st.sources_changed.connect(on_sources_changed)
            st.place(win.geometry() if win.isVisible() else None)
        state["studio_hidden"] = False
        st.set_camera(cfg["cam_on"])
        st.show()
        exclude_from_capture(st)                         # visible à l'écran, jamais dans la vidéo
        st.raise_()
        if recorder.active and not st.recording:
            st.enter_recording(recorder)
        st.set_source(box or rec_ui["box"] or source_box())
        cam_feed_sync()
        return st

    def on_sources_changed():
        """Micro, sons du PC ou caméra choisis dans l'aperçu : la page Enregistrer suit, la webcam est rouverte."""
        feed = state.pop("cam_feed", None)
        if feed is not None and feed.device_name() != (cfg["cam_device"] or feed.device_name()):
            feed.stop()
            feed.deleteLater()
        elif feed is not None:
            state["cam_feed"] = feed
        cam_feed_sync()
        win.record.sync_sources()
        load_mics()

    def toggle_studio():
        """F6 : cache ou montre l'aperçu, même pendant un jeu en plein écran."""
        st = state.get("studio")
        if st is not None and st.isVisible():
            state["studio_hidden"] = True
            st.hide()
            cam_feed_sync()
        else:
            open_studio()

    def on_gain(key, gain):
        if key == "@mic":
            recorder.set_mic_gain(gain)
        else:
            recorder.set_output_gain(key, gain)

    def note_camera(path):
        """Place de la caméra dans la vidéo (fractions de l'image, la dernière si on l'a déplacée) : le Montage s'en sert
        pour « Caméra + jeu »."""
        if not recorder.cam:
            return
        try:
            Path(path).with_suffix(".camera.json").write_text(json.dumps({"cam": list(recorder.cam[1:5])}), encoding="utf-8")
        except OSError as e:
            log(f"place de la caméra non notée : {e}")

    # ---------- mini montage ----------
    def open_montage(path):
        from .ui.montage import MontageWindow       # QtMultimedia chargé seulement quand on s'en sert
        ed = montages.get(path)
        if ed is None:
            ed = MontageWindow(path, cfg)
            montages[path] = ed
            ed.destroyed.connect(lambda: montages.pop(path, None))
            ed.exported.connect(lambda _p: win.history.refresh() if win.isVisible() else None)
            ed.destroyed.connect(lambda: win.history.refresh() if win.isVisible() else None)
            ed.open_requested.connect(open_montage)
            ed.show()
        ed.raise_()
        ed.activateWindow()

    def on_rec_stopped(path, seconds):
        if state.pop("discard", False):
            close_rec_ui()
            QTimer.singleShot(1500, start_replay)
            QFile.moveToTrash(str(path))
            notify("Enregistrement supprimé", "Il est dans la corbeille")
            if win.isVisible():
                win.history.refresh()
            return
        note_camera(path)
        close_rec_ui()
        QTimer.singleShot(1500, start_replay)
        if cfg["rec_sounds"]:                            # le fichier est terminé : le « ding » de fin ne peut pas y figurer
            sounds.play("stop")
        notify("Vidéo enregistrée", f"{Path(path).name}  ·  {int(seconds)} s", 3000)
        if cfg["rec_open_montage"]:
            QTimer.singleShot(200, lambda: open_montage(path))

    def on_rec_failed(message):
        state.pop("discard", None)
        close_rec_ui()
        QTimer.singleShot(1500, start_replay)
        tray.showMessage("L'enregistrement a échoué", message, QSystemTrayIcon.Warning, 6000)

    recorder.stopped.connect(on_rec_stopped)
    recorder.failed.connect(on_rec_failed)

    # ---------- raccourcis globaux (tous réglables, aucun par défaut) ----------
    def toggle_mic():
        """Coupe ou remet le micro, comme le bouton du mélangeur (enregistrement en cours compris)."""
        st = state.get("studio")
        if st is not None and st.toggle_mute("@mic"):
            muted = bool(cfg["rec_mutes"].get("@mic"))
        else:
            mutes = dict(cfg["rec_mutes"])
            muted = not mutes.get("@mic")
            mutes["@mic"] = muted
            cfg.set("rec_mutes", {k: v for k, v in mutes.items() if v})
            if recorder.active:
                recorder.set_mic_gain(0.0 if muted else float(cfg["rec_mic_gain"]))
        notify("Micro coupé" if muted else "Micro remis", "", 1500)

    def open_last_video():
        """Le dernier montage, ou la dernière vidéo filmée si elle est plus récente (jamais une vidéo déjà exportée)."""
        from . import recents
        from .history import is_video, list_entries
        known = recents.exports()
        last = [(e.mtime, e.path) for e in list_entries(cfg["folder"])
                if is_video(e.path) and not recents.is_export(e.path, known)][:1]
        last += [(t, p) for p, t in recents.montages(cfg["folder"])[:1]]
        if last:
            open_montage(max(last)[1])
        else:
            notify("Aucune vidéo", "Rien à monter pour l'instant", 2000)

    def discard_if_active():
        if recorder.active:
            discard_recording()

    def annotate_if_active():
        if recorder.active:
            toggle_annotation()

    actions = {"rec": toggle_recording, "discard": discard_if_active, "annotate": annotate_if_active,
               "replay": save_replay, "preview": toggle_studio, "camera": lambda: set_camera(not cfg["cam_on"]),
               "mic_mute": toggle_mic, "show": show_window, "last_montage": open_last_video}
    hotkeys = {key: Hotkey(app, lambda f=fn: QTimer.singleShot(0, f), HOTKEY_BASE_ID + n)
               for n, (key, fn) in enumerate(actions.items())}

    def preview_text():
        return key_text("preview")

    def register(hk, vk, mods, quiet=False):
        ok = hk.register(vk, mods)
        if not ok and not quiet:
            tray.showMessage("Raccourci indisponible", f"{label_for(vk, mods)} est déjà utilisé par une autre application.",
                             QSystemTrayIcon.Warning, 5000)
        return ok

    def on_key_chosen(action, vk, mods, seq):
        """Réglages > Raccourcis : nouvelle touche pour une action (vk = 0 : effacer)."""
        keys = dict(cfg["keys"])
        if not vk:
            keys[action] = None
            if action in hotkeys:
                hotkeys[action].unregister()
            cfg.set("keys", keys)
            win.settings.key_result(action, True, "")
            refresh_texts()
            for ed in montages.values():
                ed.apply_shortcuts()
            return
        text = label_for(vk, mods)
        if (mods, vk) in shortcuts.RESERVED:
            win.settings.key_result(action, False, f"{text} est réservé (copier, coller, annuler…)")
            return
        other = shortcuts.owner(cfg, vk, mods, but=action)
        if other:
            win.settings.key_result(action, False, f"{text} sert déjà à « {shortcuts.NAMES[other]} »")
            return
        if action in hotkeys:
            old = shortcuts.get(cfg, action)
            if not register(hotkeys[action], vk, mods, quiet=True):
                if old:
                    register(hotkeys[action], old["vk"], old["mods"], quiet=True)
                win.settings.key_result(action, False, refusal_reason(vk, mods))
                return
        keys[action] = {"vk": vk, "mods": mods, "seq": seq, "label": text}
        cfg.set("keys", keys)
        win.settings.key_result(action, True, text)
        refresh_texts()
        for ed in montages.values():
            ed.apply_shortcuts()

    # ---------- fenêtre et zone de notification ----------
    menu = QMenu()
    rec_act = QAction("Enregistrer l'écran", menu)
    replay_act = QAction("Enregistrer le replay", menu)
    cam_act = QAction("Caméra", menu)
    cam_act.setCheckable(True)
    studio_act = QAction("Aperçu", menu)
    open_act = QAction("Ouvrir Bobine", menu)
    quit_act = QAction("Quitter", menu)

    def refresh_texts():
        win.set_hotkey_text(rec_hotkey_text())
        if not recorder.active:
            rec_act.setText(with_key("Enregistrer l'écran", "rec"))
        replay_act.setText(with_key("Enregistrer le replay", "replay"))
        win.record.set_replay_hotkey_text(replay_text())
        studio_act.setText(with_key("Aperçu", "preview"))
        st = state.get("studio")
        if st is not None:
            st.hint.setText(f"{preview_text()} : cacher / montrer l'aperçu" if preview_text() else "")

    def on_second_launch():
        conn = server.nextPendingConnection()
        if conn:
            conn.disconnected.connect(conn.deleteLater)
        show_window()

    def on_hidden_to_tray():
        if not cfg["tray_hint_shown"]:
            cfg.set("tray_hint_shown", True)
            tray.showMessage("Bobine reste active", f"{rec_hotkey_text()} : enregistrer l'écran." if rec_hotkey_text()
                             else "Les raccourcis se choisissent dans Réglages.", QSystemTrayIcon.Information, 5000)

    def boot_command():
        if getattr(sys, "frozen", False):
            return f'"{sys.executable}" --hidden'
        return f'"{Path(sys.executable).with_name("pythonw.exe")}" "{ROOT / "main.py"}" --hidden'

    def set_boot(on):
        system.set_autostart(on, boot_command())

    # l'app a pu être déplacée (C → D:\Apps) : l'entrée de démarrage garderait l'ancien chemin et Windows
    # ne lancerait plus rien. On la remet sur l'exe actuel à chaque lancement de la version installée.
    if getattr(sys, "frozen", False):
        saved = system.autostart_command()
        if saved is not None and saved != boot_command():
            log(f"démarrage de Windows : chemin corrigé ({saved} → {boot_command()})")
            set_boot(True)

    def quit_app():
        for ed in list(montages.values()):               # montage : enregistré, et question si un export tourne
            if not ed.close():
                return
        win.history.flush()
        win.quitting = True
        if recorder.active:                              # laisse ffmpeg terminer proprement le fichier
            recorder.stop()
            recorder.wait()
        for hk in hotkeys.values():
            hk.unregister()
        replay.stop()
        tray.hide()
        app.quit()

    server.newConnection.connect(on_second_launch)
    win.hidden_to_tray.connect(on_hidden_to_tray)
    win.history.record_requested.connect(toggle_recording)
    win.history.montage_requested.connect(open_montage)
    win.history.last_requested.connect(open_last_video)
    win.record.start_requested.connect(toggle_recording)
    win.settings.key_changed.connect(on_key_chosen)
    win.settings.autostart_changed.connect(set_boot)
    rec_act.triggered.connect(toggle_recording)
    open_act.triggered.connect(show_window)
    quit_act.triggered.connect(quit_app)
    cam_act.toggled.connect(set_camera)
    win.record.camera_toggled.connect(set_camera)
    replay_act.triggered.connect(save_replay)
    win.record.replay_toggled.connect(set_replay)
    studio_act.triggered.connect(toggle_studio)
    win.record.studio_requested.connect(open_studio)
    for a in (rec_act, replay_act, studio_act, cam_act, open_act):
        menu.addAction(a)
    menu.addSeparator()
    menu.addAction(quit_act)
    tray.setContextMenu(menu)
    tray.activated.connect(lambda r: show_window() if r == QSystemTrayIcon.Trigger else None)
    tray.show()

    # l'encodeur (carte NVIDIA ou processeur) est détecté en arrière-plan : le démarrage reste instantané
    enc = _Encoder()
    enc.ready.connect(win.settings.set_encoder)
    def detect():
        name = detect_encoder() if ffmpeg_path() else None
        enc.ready.emit(name)
        if name:
            detect_dda(name)                             # testé d'avance : le premier enregistrement démarre sans attendre
    threading.Thread(target=detect, daemon=True).start()

    mic_loader = _Mics()
    mic_loader.ready.connect(win.record.set_mics)

    def load_mics(retries=0):
        def work():
            names = mics(refresh=True) if ffmpeg_path() else []
            mic_loader.ready.emit(names)
            # au démarrage de Windows, les micros (surtout virtuels, comme SteelSeries Sonar) arrivent parfois après Bobine :
            # on relit la liste un peu plus tard tant que le micro choisi n'y est pas
            for _ in range(retries):
                if not ffmpeg_path() or not cfg["rec_mic"] or find_mic(cfg["rec_mic"], names):
                    return
                time.sleep(10)
                names = mics(refresh=True)
                mic_loader.ready.emit(names)
            if cfg["rec_mic"] and not find_mic(cfg["rec_mic"], names):
                log(f"micro « {cfg['rec_mic']} » absent ; micros trouvés : {', '.join(names) or 'aucun'}")
        threading.Thread(target=work, daemon=True).start()

    win.record.refresh_mics.connect(lambda: load_mics())
    load_mics(retries=6)

    refresh_texts()
    for key, hk in hotkeys.items():
        k = shortcuts.get(cfg, key)
        if k:
            ok = register(hk, k["vk"], k["mods"], quiet=True)
            log(f"raccourci « {shortcuts.NAMES[key]} » {k['label']} : {'enregistré' if ok else 'REFUSÉ (déjà utilisé ?)'}")
            if not ok:
                win.settings.key_result(key, False, refusal_reason(k["vk"], k["mods"]))
    QTimer.singleShot(6000, start_replay)
    # caméra gardée d'un lancement à l'autre : elle reste dans la vidéo, sans ouvrir l'aperçu au démarrage
    cam_act.blockSignals(True)
    cam_act.setChecked(cfg["cam_on"])
    cam_act.blockSignals(False)
    win.record.set_camera_shown(cfg["cam_on"])
    if cfg["cam_on"]:
        threading.Thread(target=lambda: state.__setitem__("dshow_cams", list_cameras()), daemon=True).start()
    # mise à jour de Bobine : jamais pendant un film, un choix de zone, un montage ou une annotation (autre fenêtre ouverte)
    def busy():
        return recorder.active or state["overlay"] is not None or any(
            w.isVisible() and w is not win and w is not state.get("studio") for w in QApplication.topLevelWidgets() if w.isWindow() and not isinstance(w, QMenu))

    upd = autoupdate.Updater(
        "Bobine", "bobine", VERSION, auto=lambda: cfg["auto_update"], quit_app=quit_app, data_dir=DATA, busy=busy,
        relaunch_args=lambda: "" if win.isVisible() else "--hidden", parent_window=lambda: win if win.isVisible() else None,
        log=log)
    upd.start()

    if "--hidden" not in sys.argv:
        show_window()
    code = app.exec()
    server.close()
    sys.exit(code)
