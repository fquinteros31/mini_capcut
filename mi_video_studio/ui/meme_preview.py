"""Vista temporal y ajustes de inserción del meme seleccionado."""

import math
from dataclasses import replace
from pathlib import Path
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import QSignalBlocker, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (QCheckBox, QDoubleSpinBox, QFormLayout, QLabel, QPushButton, QSpinBox,
                               QStackedWidget, QVBoxLayout, QWidget)

from ..library import asset_path, chroma_available
from ..media import Cancelled, MediaError
from ..render import MAX_TIMELINE_TIME, MEME_PREVIEW_SECONDS, Overlay, render_meme_preview
from ..session_cleanup import RETRY_INTERVAL_MS, RETRY_SECONDS, TemporarySession, log_cleanup_failure
from .jobs import Jobs


class MemePreview(QWidget):
    controls_changed = Signal()
    idle = Signal()

    def __init__(self, tools, fps, can_overlay, parent=None):
        super().__init__(parent)
        self.tools = tools
        self.fps = fps
        self.can_overlay = can_overlay
        self.card = self.media = self.path = None
        self.saved_overlay = None
        self.timing_edited = False
        self.revision = 0
        self.running = None
        self.probe_pending = False
        self.stopping = False
        self.session = None
        self.retired = set()
        self.cleanup_deadline = None
        self.jobs = Jobs(self, discard_cancelled=True)
        self.jobs.finished.connect(self._finished)
        self.debounce = QTimer(self, interval=120, singleShot=True)
        self.debounce.timeout.connect(self._probe)
        self.cleanup_timer = QTimer(self, interval=RETRY_INTERVAL_MS, singleShot=True)
        self.cleanup_timer.timeout.connect(self.idle)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        self.image = QLabel("Selecciona un meme")
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setMinimumSize(220, 126)
        self.video = QVideoWidget()
        self.video.setMinimumSize(220, 126)
        self.video.setAccessibleName("Vista previa del meme")
        self.stack.addWidget(self.image)
        self.stack.addWidget(self.video)
        layout.addWidget(self.stack, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.player.playbackStateChanged.connect(self._controls)
        self.player.errorOccurred.connect(lambda _, message: self.status.setText(message))
        self.play = QPushButton()
        self.play.clicked.connect(self._play)
        layout.addWidget(self.play)

        form = QFormLayout()
        self.source_start = QDoubleSpinBox()
        self.source_end = QDoubleSpinBox()
        self.duration = QDoubleSpinBox()
        for name, field in (("Inicio de origen", self.source_start), ("Fin de origen", self.source_end),
                            ("Duración", self.duration)):
            field.setDecimals(3)
            field.setSingleStep(0.1)
            field.setSuffix(" s")
            field.setKeyboardTracking(False)
            field.setAccessibleName(name)
            form.addRow(name, field)
            field.valueChanged.connect(lambda _, widget=field: self._timing_changed(widget))
        self.opacity, self.volume = QSpinBox(), QSpinBox()
        for name, field, maximum in (("Opacidad", self.opacity, 100), ("Volumen", self.volume, 200)):
            field.setRange(0, maximum)
            field.setValue(100)
            field.setSuffix(" %")
            field.setAccessibleName(name)
            form.addRow(name, field)
            field.valueChanged.connect(self._settings_changed)
        self.chroma = QCheckBox("Quitar fondo verde")
        self.chroma.toggled.connect(self._settings_changed)
        form.addRow(self.chroma)
        layout.addLayout(form)
        self._controls()

    def select(self, card):
        if card == self.card:
            return
        self.revision += 1
        self.card, self.media = card, None
        self.saved_overlay = None
        self.timing_edited = False
        self.debounce.stop()
        if self.jobs.cancel is not None:
            self.jobs.cancel.set()
        self._release_video()
        settings = card.entry.settings if card else None
        key = settings.chroma_settings if settings else None
        self.chroma.setText(f"Aplicar chroma {key.color}" if key else "Quitar fondo verde")
        with QSignalBlocker(self.chroma), QSignalBlocker(self.opacity), QSignalBlocker(self.volume):
            self.chroma.setChecked(bool(card and card.entry.chroma))
            self.opacity.setValue(settings.opacity if settings else 100)
            self.volume.setValue(settings.volume if settings else 100)
        self.image.clear()
        pixmap = QPixmap(str(card.thumbnail)) if card and card.thumbnail is not None else QPixmap()
        if pixmap.isNull():
            self.image.setText("Selecciona un meme" if card is None else "Vista previa del meme")
        else:
            self.image.setPixmap(pixmap.scaled(260, 144, Qt.AspectRatioMode.KeepAspectRatio,
                                              Qt.TransformationMode.SmoothTransformation))
        self.probe_pending = bool(card and not card.asset_error and self.tools)
        self.status.setText(card.asset_error if card and card.asset_error else
                            "Comprobando el medio…" if self.probe_pending else "")
        if self.probe_pending:
            self.debounce.start()
        self._controls()

    def _probe(self):
        if self.stopping or not self.probe_pending or self.jobs.cancel or self.debounce.isActive():
            return
        self.probe_pending = False
        self.running = "probe", self.revision
        entry, tools = self.card.entry, self.tools

        def inspect(cancel, _):
            media = tools.probe(asset_path(entry), cancel)
            if not media.has_video or not media.still and media.duration <= 0:
                raise MediaError("El recurso necesita una pista de video o una imagen.")
            saved = entry.settings.overlay(media, chroma=entry.chroma) if entry.settings else None
            return media, saved

        self.jobs.start(inspect)

    def _set_media(self, media, saved):
        self.media, self.saved_overlay = media, saved
        maximum = MAX_TIMELINE_TIME if media.still else min(media.duration, MAX_TIMELINE_TIME)
        with (QSignalBlocker(self.source_start), QSignalBlocker(self.source_end), QSignalBlocker(self.duration),
              QSignalBlocker(self.chroma)):
            minimum = min(maximum, math.ceil(1000 / self.fps - 1e-7) / 1000)
            self.source_start.setRange(0, 0 if media.still else max(0, maximum - minimum))
            self.source_start.setValue(saved.source_start if saved else 0)
            self.source_end.setRange(0 if media.still else minimum, 0 if media.still else maximum)
            source_length = (saved.loop.seconds if saved.loop else saved.duration) if saved else maximum
            end = min(maximum, saved.source_start + source_length) if saved else maximum
            self.source_end.setValue(0 if media.still else end)
            loop = saved is not None and saved.loop is not None
            self.duration.setRange(minimum, MAX_TIMELINE_TIME if loop else maximum)
            if loop or media.still:
                self.duration.setValue(saved.duration if saved else 3)
            else:
                self.duration.setValue(self.source_end.value() - self.source_start.value())
            if not self.can_apply_chroma():
                self.chroma.setChecked(False)
        self._hint()

    def _timing_changed(self, field):
        self.timing_edited = True
        if self.media is not None and not self.media.still and not (self.saved_overlay and self.saved_overlay.loop):
            start = self.source_start.value()
            end = self.source_end.value()
            maximum = self.source_end.maximum()
            minimum = self.duration.minimum()
            if field is self.duration:
                end = min(maximum, start + self.duration.value())
            end = max(minimum, end)
            start = min(start, max(0, end - minimum))
            with QSignalBlocker(self.source_start), QSignalBlocker(self.source_end), QSignalBlocker(self.duration):
                self.source_start.setValue(start)
                self.source_end.setValue(end)
                self.duration.setValue(end - start)
        self._settings_changed()

    def draft(self):
        media = self.media
        if media is None:
            return None
        saved = self.saved_overlay
        opacity = self.opacity.value() if self.can_overlay else 100
        if saved is not None and saved.loop is not None:
            duration = self.duration.value() if self.timing_edited else saved.duration
            return replace(saved, duration=duration, opacity=opacity, volume=self.volume.value(),
                           chroma=self.chroma.isChecked())
        if saved is not None and not self.timing_edited:
            return replace(saved, opacity=opacity, volume=self.volume.value(), chroma=self.chroma.isChecked())
        start = 0 if media.still else self.source_start.value()
        if self.source_end.value() == self.source_end.maximum():
            end = min(media.duration, MAX_TIMELINE_TIME)
        else:
            end = min(self.source_end.value(), media.duration)
        length = self.duration.value() if media.still else end - start
        if length <= 0:
            return None
        base = saved if saved is not None else Overlay(media, 0, length)
        return replace(base, duration=length, opacity=opacity, volume=self.volume.value(),
                       chroma=self.chroma.isChecked(), source_start=start)

    def _hint(self):
        if self.media is None:
            return
        detail = "El medio ya tiene transparencia. " if self.media.alpha else ""
        if self.chroma.isChecked() and not self.can_overlay:
            detail += "Añade un video principal al proyecto para insertar con chroma."
        else:
            detail += f"Hasta {MEME_PREVIEW_SECONDS} s sobre un fondo de muestra."
        if self.saved_overlay and self.saved_overlay.loop:
            detail += (" Como primer clip se usa un solo ciclo." if not self.can_overlay
                       else " El inicio y la duración del ciclo se ajustan en Superposición.")
        self.status.setText(detail)

    def _settings_changed(self, *_):
        if self.media is not None:
            self.revision += 1
            if self.running and self.running[0] == "render" and self.jobs.cancel is not None:
                self.jobs.cancel.set()
            self._release_video()
            self._hint()
        self._controls()

    def can_apply_chroma(self):
        return self.media is None or chroma_available(self.media, self.card.entry.settings)

    def _controls(self, *_):
        ready = self.media is not None
        video = ready and not self.media.still and not (self.saved_overlay and self.saved_overlay.loop)
        self.source_start.setEnabled(video)
        self.source_end.setEnabled(video)
        self.duration.setEnabled(ready)
        self.opacity.setEnabled(ready and self.can_overlay)
        self.volume.setEnabled(ready and self.media.has_audio)
        self.chroma.setEnabled(bool(self.card and not self.card.asset_error and self.can_apply_chroma()))
        rendering = self.running is not None and self.running[0] == "render"
        self.play.setEnabled(rendering or (self.draft() is not None and self.jobs.cancel is None))
        self.play.setText("Cancelar vista previa" if rendering else "Pausar" if self.player.isPlaying()
                          else "Reproducir muestra")
        self.controls_changed.emit()

    def _play(self):
        if self.jobs.cancel is not None:
            if self.running[0] == "render":
                self.jobs.cancel.set()
            return
        if self.path is not None:
            if self.player.isPlaying():
                self.player.pause()
            else:
                if self.player.mediaStatus() == QMediaPlayer.MediaStatus.EndOfMedia:
                    self.player.setPosition(0)
                self.player.play()
            return
        layer = self.draft()
        if layer is None:
            return
        try:
            if self.session is None:
                self.session = TemporarySession(prefix="mvs-meme-previo-")
                self.cleanup_deadline = None
        except OSError as error:
            self.status.setText(str(error))
            return
        target = Path(self.session.name) / f"{uuid4().hex}.mp4"
        tools, fps = self.tools, self.fps
        self.running = "render", self.revision
        self.status.setText("Preparando la muestra…")
        self.jobs.start(lambda cancel, progress: render_meme_preview(tools, layer, fps, target, cancel, progress))
        self._controls()

    def _finished(self, result, error):
        (action, revision), self.running = self.running, None
        if revision != self.revision or self.stopping or error:
            if action == "render" and result is not None:
                self.retired.add(result)
            if revision == self.revision and not self.stopping and error:
                if isinstance(error, Cancelled):
                    self._hint()
                else:
                    self.status.setText(str(error))
        elif action == "probe":
            self._set_media(*result)
        else:
            self.path = result
            self.stack.setCurrentWidget(self.video)
            self.player.setSource(QUrl.fromLocalFile(str(result)))
            self.player.play()
            self._hint()
        self._reap()
        self._probe()
        self._controls()
        if self.jobs.cancel is None:
            self.idle.emit()

    def _release_video(self):
        self.player.stop()
        self.player.setSource(QUrl())
        self.stack.setCurrentWidget(self.image)
        if self.path is not None:
            self.retired.add(self.path)
            self.path = None
        self._reap()

    def _reap(self):
        for path in tuple(self.retired):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                continue
            self.retired.remove(path)

    def stop(self):
        if not self.stopping:
            self.stopping = True
            self.debounce.stop()
            self._release_video()
            self.player.setVideoOutput(None)
            self.player.setAudioOutput(None)
        if self.jobs.cancel is not None:
            self.jobs.cancel.set()
            return False
        if self.session is not None:
            if self.cleanup_deadline is None:
                self.cleanup_deadline = monotonic() + RETRY_SECONDS
            error = self.session.cleanup()
            if self.session.path.exists():
                if monotonic() < self.cleanup_deadline:
                    self.cleanup_timer.start()
                    return False
                log_cleanup_failure(self.session.path, error)
            self.cleanup_timer.stop()
            self.session = None
            self.cleanup_deadline = None
        return True
