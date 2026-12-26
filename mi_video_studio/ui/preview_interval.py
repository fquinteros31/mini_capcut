from pathlib import Path
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import QTimer, Qt, QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QProgressBar, QPushButton, QSizePolicy, QSlider

from ..media import Cancelled, MediaError
from ..render import export_mp4, preview_bounds
from ..session_cleanup import RETRY_INTERVAL_MS, RETRY_SECONDS, TemporarySession, log_cleanup_failure
from ..subtitles import format_time
from .jobs import Jobs
from .remove_interval import IntervalDialog


class PreviewIntervalDialog(IntervalDialog):
    def __init__(self, parent, tools, edit, position, markers=()):
        super().__init__(parent, edit, position, markers, title="Previsualizar tramo",
                         description="Revisa la edición entre dos puntos. El proyecto y la exportación completa "
                                     "se mantienen intactos.")
        self.resize(670, 510)
        self.tools = tools
        self.jobs = Jobs(self, discard_cancelled=True)
        self.jobs.finished.connect(self._finished)
        self.closing = None
        self.session = None
        self.cleanup_deadline = None
        self.cleanup_result = None
        self.cleanup_timer = QTimer(self, interval=RETRY_INTERVAL_MS, singleShot=True)
        self.cleanup_timer.timeout.connect(self._retry_cleanup_done)
        self.path = None
        self.bounds = None
        if round(position * edit.fps) >= round(edit.duration * edit.fps):
            self.first.setValue(max(0, edit.duration - 5))
        self.last.setValue(min(self.first.value() + 5, edit.duration))
        self.video = QVideoWidget()
        self.video.setMinimumSize(150, 85)
        self.video.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.layout().addWidget(self.video, 1)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.player.errorOccurred.connect(lambda _, message: self.summary.setText(f"No se pudo reproducir. {message}"))
        self.player.positionChanged.connect(self._position)
        self.player.playbackStateChanged.connect(self._label)
        self.progress = QProgressBar()
        self.progress.hide()
        self.jobs.progress.connect(self.progress.setValue)
        self.layout().addWidget(self.progress)
        self.seek = QSlider(Qt.Orientation.Horizontal)
        self.seek.setAccessibleName("Posición dentro del tramo")
        self.seek.sliderMoved.connect(self.player.setPosition)
        self.seek.actionTriggered.connect(lambda _: self.player.setPosition(self.seek.sliderPosition()))
        self.player.durationChanged.connect(self.seek.setMaximum)
        self.layout().addWidget(self.seek)
        controls = QHBoxLayout()
        self.play = QPushButton()
        self.play.clicked.connect(self._play)
        self.repeat = QCheckBox("Repetir")
        self.repeat.toggled.connect(lambda active: self.player.setLoops(-1 if active else 1))
        self.time = QLabel()
        close = QPushButton("Cerrar")
        close.clicked.connect(self.reject)
        for widget in (self.play, self.repeat, self.time, close):
            controls.addWidget(widget)
        self.layout().addLayout(controls)
        self.first.valueChanged.connect(self._review)
        self.last.valueChanged.connect(self._review)
        self._review()

    def _position(self, ms):
        if not self.seek.isSliderDown():
            self.seek.setValue(ms)
        if self.bounds:
            self.time.setText(format_time(min(self.bounds[1], self.bounds[0] + ms / 1000)))

    def _label(self):
        self.play.setText("Cancelar preparación" if self.jobs.cancel else
                          "Pausar" if self.player.isPlaying() else "Reproducir tramo")

    def _review(self):
        self.player.stop()
        self.player.setSource(QUrl())
        self.seek.setEnabled(False)
        if self.path:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass  # Qt puede retener el archivo hasta cerrar la ventana.
            self.path = None
        self._label()
        try:
            self.bounds = preview_bounds(self.edit, self.first.value(), self.last.value())
        except MediaError as error:
            self.bounds = None
            self.summary.setText(str(error))
            self.play.setEnabled(False)
            self.time.clear()
            return
        start, end = self.bounds
        self._summary()
        self.play.setEnabled(True)
        self._position(0)

    def _summary(self):
        start, end = self.bounds
        self.summary.setText(f"{format_time(start)} a {format_time(end)} · Duración {format_time(end - start)}")

    def _play(self):
        if self.jobs.cancel:
            self.jobs.cancel.set()
            return
        if self.path:
            if self.player.isPlaying():
                self.player.pause()
            else:
                if self.player.mediaStatus() == QMediaPlayer.MediaStatus.EndOfMedia:
                    self.player.setPosition(0)
                self.player.play()
            return
        if not self.bounds:
            return
        try:
            if self.session is None:
                self.session = TemporarySession(prefix="mvs-tramo-")
                self.cleanup_deadline = None
        except OSError as error:
            self.summary.setText(str(error))
            return
        target = Path(self.session.name) / f"{uuid4().hex}.mp4"
        tools, edit, bounds = self.tools, self.edit, self.bounds
        self.progress.setValue(0)
        self.progress.show()
        self._summary()
        for field in self.range_controls:
            field.setEnabled(False)
        self.jobs.start(lambda cancel, progress: export_mp4(tools, edit, target, cancel, progress,
                                                           preview=True, fragment=bounds))
        self._label()

    def _finished(self, path, error):
        cancelled = isinstance(error, Cancelled)
        if self.closing is not None:
            self.done(self.closing)
            return
        self.progress.hide()
        for field in self.range_controls:
            field.setEnabled(True)
        self._label()
        if cancelled:
            if path is not None:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass  # La sesión vuelve a retirar el archivo al cerrarse.
            self.summary.setText("Preparación cancelada. Puedes elegir otro tramo.")
        elif error:
            self.summary.setText(str(error))
        else:
            self.path = path
            self.seek.setEnabled(True)
            self.player.setSource(QUrl.fromLocalFile(str(path)))
            self.player.play()

    def _finish_done(self, result):
        if self.session is not None:
            if self.cleanup_deadline is None:
                self.cleanup_deadline = monotonic() + RETRY_SECONDS
            error = self.session.cleanup()
            if self.session.path.exists():
                if monotonic() < self.cleanup_deadline:
                    self.cleanup_result = result
                    self.cleanup_timer.start()
                    return
                log_cleanup_failure(self.session.path, error)
            self.cleanup_timer.stop()
            self.session = None
            self.cleanup_deadline = None
            self.cleanup_result = None
        super().done(result)

    def _retry_cleanup_done(self):
        if self.cleanup_result is not None:
            self._finish_done(self.cleanup_result)

    def done(self, result):
        if self.jobs.cancel:
            self.closing = result
            self.jobs.cancel.set()
            self.setEnabled(False)
            return
        self.player.stop()
        self.player.setSource(QUrl())
        self._finish_done(result)
