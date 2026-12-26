from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QBuffer, QIODevice, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..media import Cancelled
from ..render import extract_edit_voice
from .jobs import Jobs


MAX_LISTEN_SECONDS = 30


class CaptionAudioPreview(QWidget):
    idle = Signal()

    def __init__(self, parent, tools, edit, sources, *, mixer=False):
        super().__init__(parent)
        self.tools = tools
        self.edit = edit
        self.mixer = mixer
        self.interval = None
        self.active = False
        self.buffer = None
        self.jobs = Jobs(self, discard_cancelled=True)
        self.jobs.finished.connect(self._prepared)

        self.player = QMediaPlayer(self)
        self.output = QAudioOutput(self)
        self.player.setAudioOutput(self.output)
        self.player.mediaStatusChanged.connect(self._media_status)
        self.player.errorOccurred.connect(self._play_error)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.play = QPushButton("Escuchar fila")
        self.play.setAutoDefault(False)
        self.play.setToolTip(f"Reproduce hasta {MAX_LISTEN_SECONDS} segundos desde el inicio de la fila.")
        if mixer:
            self.play.setToolTip("Escucha diez segundos de la mezcla desde el punto elegido.")
        self.play.clicked.connect(self._toggle)
        row.addWidget(self.play)
        self.source = QComboBox()
        self.source.setAccessibleName("Fuente de audio para escuchar")
        self.source.setToolTip("La mezcla usa los ajustes del montaje. Una pista se escucha sola.")
        self.source.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for value, label in sources:
            self.source.addItem(label, value)
        self.source.setCurrentIndex(max(0, self.source.findData("mix")))
        self.source.currentIndexChanged.connect(self.stop)
        self.source.setVisible(not mixer)
        row.addWidget(self.source, 1)
        layout.addLayout(row)
        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        self.feedback.hide()
        layout.addWidget(self.feedback)
        self._controls()

    def set_interval(self, interval):
        if self.interval != interval:
            self.interval = interval
            self.stop()

    def _controls(self):
        self.play.setText("Detener" if self.active else "Escuchar mezcla" if self.mixer else "Escuchar fila")
        self.play.setEnabled(self.active or (self.interval is not None and self.jobs.cancel is None))

    def _message(self, message):
        self.feedback.setText(message)
        self.feedback.setVisible(bool(message))

    def _toggle(self):
        if self.active:
            self.stop()
            return
        if self.jobs.cancel is not None or self.interval is None:
            return
        start, end = self.interval
        limit = min(end, start + MAX_LISTEN_SECONDS)
        tools, edit, source = self.tools, self.edit, self.source.currentData()
        options = {"stereo": True} if self.mixer else {}
        self.active = True
        self._message("Preparando audio…")
        self._controls()

        def work(cancel, _):
            with TemporaryDirectory(prefix="mvs-escuchar-") as directory:
                target = Path(directory) / "fragmento.wav"
                extract_edit_voice(tools, edit, source, target, cancel, fragment=(start, limit), **options)
                return target.read_bytes(), limit < end

        self.jobs.start(work)

    def stop(self):
        self.active = False
        if self.jobs.cancel is not None:
            self.jobs.cancel.set()
        if self.buffer is not None:
            self.player.stop()
            self.player.setSource(QUrl())
            self.buffer.deleteLater()
            self.buffer = None
        self._message("")
        self._controls()

    def _prepared(self, result, error):
        if self.active and error is None:
            data, limited = result
            self.buffer = QBuffer(self)
            self.buffer.setData(data)
            self.buffer.open(QIODevice.OpenModeFlag.ReadOnly)
            self._message(f"Escuchando los primeros {MAX_LISTEN_SECONDS} segundos." if limited else "")
            self.player.setSourceDevice(self.buffer, QUrl("fragmento.wav"))
            if self.active:
                self.player.play()
        else:
            was_active = self.active
            self.stop()
            if was_active and error and not isinstance(error, Cancelled):
                self._message(f"No se pudo preparar el audio. {error}")
        self._controls()
        self.idle.emit()

    def _media_status(self, status):
        if self.active and status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.stop()

    def _play_error(self, _error, message):
        if self.active:
            self.stop()
            self._message(f"No se pudo reproducir el audio. {message}")
