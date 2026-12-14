"""Caméra (webcam) : lue par Qt pour l'aperçu tant qu'on n'enregistre pas. Pendant l'enregistrement, ffmpeg la prend
(une webcam ne s'ouvre qu'une fois) et l'incruste dans la vidéo à la place choisie dans l'aperçu, comme une source d'OBS.
Elle n'apparaît jamais sur l'écran filmé."""
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from ..config import log


def cameras():
    """Noms des caméras branchées (Windows)."""
    try:
        from PySide6.QtMultimedia import QMediaDevices
        return [d.description() for d in QMediaDevices.videoInputs()]
    except Exception as e:                                  # QtMultimedia absent ou sans pilote
        log(f"caméras illisibles : {e}")
        return []


class CameraFeed(QObject):
    """La webcam choisie, lue par Qt : envoie chaque image (déjà en miroir si demandé)."""
    frame = Signal(QImage)
    failed = Signal(str)

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.ratio = 16 / 9
        self.error = ""
        self.camera = None
        self.running = False
        try:
            from PySide6.QtMultimedia import QCamera, QMediaCaptureSession, QMediaDevices, QVideoSink
        except ImportError as e:
            self.error = f"Caméra indisponible ({e.name})"
            return
        from ..recorder import pick_camera
        devs = QMediaDevices.videoInputs()
        name = pick_camera([d.description() for d in devs], cfg["cam_device"])
        dev = next((d for d in devs if d.description() == name), None)
        if dev is None:
            self.error = "Aucune caméra trouvée"
            return
        self.camera = QCamera(dev)
        fmts = [f for f in dev.videoFormats() if f.resolution().height() <= 1080]
        if fmts:              # la plus proche de 1280x720 à 30 i/s : nette sans charger le PC
            best = min(fmts, key=lambda f: (abs(f.resolution().height() - 720), -f.maxFrameRate()))
            self.camera.setCameraFormat(best)
            r = best.resolution()
            if r.height():
                self.ratio = r.width() / r.height()
        self.session = QMediaCaptureSession()
        self.sink = QVideoSink()
        self.session.setCamera(self.camera)
        self.session.setVideoSink(self.sink)
        self.sink.videoFrameChanged.connect(self._frame)
        self.camera.errorOccurred.connect(lambda _e, msg: self._fail(msg))
        log(f"caméra : {dev.description()}")

    def device_name(self):
        return self.camera.cameraDevice().description() if self.camera is not None else ""

    def start(self):
        if self.camera is not None and not self.running:
            self.camera.start()
            self.running = True

    def stop(self):
        """Libère la webcam (avant que ffmpeg l'ouvre pour l'enregistrement)."""
        if self.camera is not None and self.running:
            self.camera.stop()
            self.running = False

    def _fail(self, msg):
        self.error = msg or "Caméra indisponible"
        log(f"caméra : {self.error}")
        self.failed.emit(self.error)

    def _frame(self, frame):
        img = frame.toImage()
        if not img.isNull():
            self.frame.emit(img.mirrored(True, False) if self.cfg["cam_mirror"] else img)
