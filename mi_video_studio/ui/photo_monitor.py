from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QLabel, QSizePolicy

from ..media import Cancelled
from ..thumbnails import read_thumbnail
from .jobs import Jobs


class PhotoMonitor(QLabel):
    idle = Signal()

    def __init__(self):
        super().__init__()
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setObjectName("canvas")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.picture = QPixmap()
        self.request = None
        self.jobs = Jobs(self, discard_cancelled=True)
        self.jobs.finished.connect(self._finished)

    def load(self, tools, media):
        if self.request == (tools, media):
            return
        self.stop()
        self.setText("Preparando imagen…")
        self.request = (tools, media)
        self._start()

    def stop(self):
        self.request = None
        self.picture = QPixmap()
        self.clear()
        if self.jobs.cancel is not None:
            self.jobs.cancel.set()

    def _start(self):
        if self.jobs.cancel is not None or self.request is None:
            return
        tools, media = self.request
        self.jobs.start(lambda cancel, _: read_thumbnail(tools, media, 0, cancel, width=1280, height=1280))

    def _finished(self, data, error):
        cancelled = isinstance(error, Cancelled)
        if cancelled:
            self._start()
        elif error or not self.picture.loadFromData(data):
            self.setText("No se pudo mostrar la imagen.")
            self.request = None
        else:
            self._scale()
        if self.jobs.cancel is None:
            self.idle.emit()

    def _scale(self):
        if not self.picture.isNull():
            self.setPixmap(self.picture.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                               Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._scale()
