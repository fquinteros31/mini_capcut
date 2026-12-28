from PySide6.QtCore import QSignalBlocker, Qt, QUrl, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider,
                               QStackedWidget, QVBoxLayout, QWidget)

from ..subtitles import format_time
from .layer_canvas import LayerCanvas
from .photo_monitor import PhotoMonitor
from .workspace import OverflowRow


class Preview(QFrame):
    photo_seek = Signal(float)

    def __init__(self, error, play_original, play_edit, play_quick, edit_layers, edit_captions):
        super().__init__()
        self.setObjectName("panel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        self.mode = QLabel("Monitor")
        self.mode.setObjectName("monitorMode")
        self.mode.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.mode.setWordWrap(True)
        self.title = QLabel()
        self.title.setObjectName("muted")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.title.hide()
        heading = QHBoxLayout()
        heading.addWidget(self.mode, 1)
        self.layers = QPushButton("Editar sobre el video")
        self.layers.setCheckable(True)
        self.layers.toggled.connect(edit_layers)
        heading.addWidget(self.layers)
        self.captions = QPushButton("Mover subtítulos")
        self.captions.setCheckable(True)
        self.captions.setToolTip("Arrastra los subtítulos arriba o abajo. La altura se aplica a todos.")
        self.captions.toggled.connect(edit_captions)
        heading.addWidget(self.captions)
        layout.addLayout(heading)
        layout.addWidget(self.title)
        editing = QHBoxLayout()
        self.title_whole = QPushButton("Todo el video")
        self.title_whole.setToolTip("Extiende el texto seleccionado hasta el final del montaje.")
        self.title_whole.hide()
        editing.addWidget(self.title_whole)
        self.caption_scope = QLabel("La altura se aplica a todos los subtítulos.")
        self.caption_scope.setWordWrap(True)
        self.caption_scope.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.caption_scope.hide()
        editing.addWidget(self.caption_scope, 1)
        self.guides = QPushButton("Márgenes")
        self.guides.setCheckable(True)
        self.guides.setToolTip("Muestra un margen interior del 10 % como referencia. No aparece en el MP4.")
        self.guides.hide()
        editing.addWidget(self.guides)
        self.chroma_comparison = QPushButton("Ver sin chroma")
        self.chroma_comparison.setCheckable(True)
        self.chroma_comparison.setToolTip("Compara el fotograma de la capa seleccionada sin cambiar la edición.")
        self.chroma_comparison.hide()
        editing.addWidget(self.chroma_comparison)
        editing.addStretch()
        layout.addLayout(editing)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        empty = QLabel("Importa un video o una imagen para empezar")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.setObjectName("canvas")
        self.video = QVideoWidget()
        self.video.setMinimumSize(200, 126)
        self.stack.addWidget(empty)
        self.stack.addWidget(self.video)
        self.canvas = LayerCanvas()
        self.canvas.setMinimumHeight(126)
        self.canvas.setAccessibleName("Lienzo del monitor")
        self.canvas.setAccessibleDescription("Las flechas mueven el texto o la capa seleccionada.")
        self.guides.toggled.connect(self._show_guides)
        self.chroma_comparison.toggled.connect(self.canvas.set_chroma_comparison)
        self.canvas.chroma_comparison_changed.connect(self._set_chroma_comparison)
        self.stack.addWidget(self.canvas)
        self.photo = PhotoMonitor()
        self.stack.addWidget(self.photo)
        self.edit_pending = QLabel("Preparando fotograma de la edición…")
        self.edit_pending.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stack.addWidget(self.edit_pending)
        self.player = QMediaPlayer(self)
        self.audio_index = 0
        self.pending_position = None
        self.pending_play = False
        self.exact_seek = False
        self.edition = False
        self.edit_source = False
        self.segment = None
        self.segment_finished = False
        self.montage_duration = 0
        self.changing_source = False
        self.original_name = ""
        self.original_is_photo = False
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.player.errorOccurred.connect(lambda _, message: error(f"Vista previa: {message}"))
        self.player.mediaStatusChanged.connect(self._media_status)
        self.player.tracksChanged.connect(self._apply_audio_track)
        self.player.seekableChanged.connect(self._apply_seek)
        self.play = QPushButton("Original")
        self.play.setAccessibleName("Reproducir original")
        self.play.setToolTip("Reproduce el archivo original del clip seleccionado")
        self.play.clicked.connect(play_original)
        self.edited = QPushButton("Edición")
        self.edited.setAccessibleName("Reproducir edición")
        self.edited.setToolTip("Reproduce el montaje y genera la vista previa cuando hace falta")
        self.edited.clicked.connect(play_edit)
        self.quick = QPushButton("Vista rápida")
        self.quick.setToolTip("Previsualiza hasta cinco segundos desde el cabezal.")
        self.quick.clicked.connect(play_quick)
        self.interval = QPushButton("Ver tramo…")
        self.interval.setToolTip("Previsualiza solo una parte de la edición. Puedes usar marcadores y repetirla.")
        self.transport = []
        for label, seconds in (("−5 s", -5), ("+5 s", 5)):
            button = QPushButton(label)
            button.clicked.connect(lambda checked=False, delta=seconds: self.jump(delta))
            self.transport.append(button)
        self.time = QLabel("00:00:00.000 / 00:00:00.000")
        self.time.setObjectName("time")
        full = QPushButton("Pantalla completa")
        full.setToolTip("Muestra el video en pantalla completa. Pulsa Esc para volver al editor.")
        self.video.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        full.clicked.connect(self._toggle_fullscreen)
        self.fullscreen_escape = QShortcut(QKeySequence("Esc"), self.video,
                                           activated=lambda: self.video.setFullScreen(False))
        self.fullscreen_escape.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self.fullscreen_escape.setEnabled(False)
        self.video.fullScreenChanged.connect(self.fullscreen_escape.setEnabled)
        self.transport.append(full)
        self.transport_row = OverflowRow((self.play, self.edited, self.time), (self.quick, self.interval, *self.transport))
        self.transport_row.more.setAccessibleName("Más opciones de reproducción")
        layout.addWidget(self.transport_row)
        self.seek = QSlider(Qt.Orientation.Horizontal)
        self.seek.setAccessibleName("Posición del video en el monitor")
        self.seek.setToolTip("Busca una posición en el video mostrado en el monitor")
        self.seek.setRange(0, 0)
        self.seek.sliderMoved.connect(self._request_position)
        self.seek.actionTriggered.connect(lambda _: self._request_position(self.seek.sliderPosition()))
        self.player.durationChanged.connect(self._duration_changed)
        self.player.positionChanged.connect(self._position)
        self.player.playbackStateChanged.connect(self._playback)

    def load(self, path=None, label="", position=0, *, edition=False, autoplay=False, exact=False,
             segment=None, montage_duration=0, edit_source=False, audio_index=0):
        self.exact_seek = exact
        if self.photo_mode or self.photo.request:
            self.photo.stop()
            self.seek.setRange(0, 0)
            for control in (*self.transport, self.seek):
                control.setEnabled(True)
        if self.canvas_mode:
            self.show_canvas(False)
        self.edition = edition
        self.edit_source = edit_source
        self.segment = segment
        self.segment_finished = False
        self.montage_duration = montage_duration
        self.pending_play = False
        self.audio_index = audio_index
        url = QUrl.fromLocalFile(str(path)) if path else QUrl()
        if self.player.source() != url:
            self.pending_position = None
            self.changing_source = True
            try:
                self.player.stop()
                self.player.setSource(url)
            finally:
                self.changing_source = False
        if path:
            self._apply_audio_track()
            self.seek_to(position, exact=exact)
        self.pending_play = autoplay and not self._seekable()
        if autoplay and not self.pending_play:
            self.player.play()
        self.stack.setCurrentIndex(int(path is not None))
        self.original_name = label
        self.update_monitor()
        self._playback(self.player.playbackState())
        if segment:
            self._position(position)

    def detach(self):
        self.load()
        self.player.stop()
        self.player.setSource(QUrl())
        self.player.setVideoOutput(None)
        self.player.setAudioOutput(None)
        self.photo.stop()
        self.canvas.stop()

    def detach_segment(self):
        if not self.segment:
            return
        if not self.canvas_mode:
            self.load()
            return
        self.segment = None
        self.segment_finished = False
        self.pending_position = None
        self.pending_play = False
        self.edition = False
        self.player.stop()
        self.player.setSource(QUrl())

    @property
    def photo_mode(self):
        return self.stack.currentWidget() is self.photo

    def show_photo(self, tools, clip, elapsed, *, edit_source=False):
        if not self.photo_mode:
            self.load()
            self.stack.setCurrentWidget(self.photo)
        self.photo.load(tools, clip.media)
        self.edit_source = edit_source
        self.original_name = clip.media.path.name
        self.set_photo_time(elapsed, clip.duration)
        self.transport[-1].setEnabled(False)
        self.update_monitor()

    def wait_for_edit(self, position, duration):
        self.edit_pending.setText("Preparando fotograma de la edición…")
        if self.stack.currentWidget() is not self.edit_pending:
            self.load()
            self.stack.setCurrentWidget(self.edit_pending)
            self.update_monitor()
        self.set_time(position, duration)

    def _toggle_fullscreen(self):
        enabled = not self.video.isFullScreen()
        self.video.setFullScreen(enabled)
        if enabled:
            self.video.activateWindow()
            self.video.setFocus()

    def set_original_type(self, photo):
        self.original_is_photo = photo
        self._playback(self.player.playbackState())
        self.play.setToolTip("Muestra la imagen original. Usa Edición para ver el montaje."
                             if photo else "Reproduce el archivo original del clip seleccionado")

    def set_photo_time(self, elapsed, duration):
        self.seek.setRange(0, round(duration * 1000))
        if not self.seek.isSliderDown():
            self.seek.setValue(round(elapsed * 1000))
        self.set_time(elapsed, duration)

    def _request_position(self, ms):
        if self.photo_mode:
            self.photo_seek.emit(ms / 1000)
        else:
            self.seek_to(ms)

    def _duration_changed(self, duration):
        if not self.photo_mode:
            self.seek.setMaximum(duration)
            self._apply_seek()

    @property
    def canvas_mode(self):
        return self.stack.currentWidget() is self.canvas

    def _show_guides(self, enabled):
        self.canvas.safe_area = enabled
        self.canvas.update()

    def _set_chroma_comparison(self, available, active):
        with QSignalBlocker(self.chroma_comparison):
            self.chroma_comparison.setChecked(active)
        self.chroma_comparison.setText("Volver al chroma" if active else "Ver sin chroma")
        self.chroma_comparison.setVisible(available)

    def show_canvas(self, enabled, *, captions=False):
        if enabled:
            self.player.pause()
            self.canvas.set_caption_mode(captions)
            self.stack.setCurrentWidget(self.canvas)
        else:
            self.canvas.stop()
            self.stack.setCurrentIndex(int(not self.player.source().isEmpty()))
            self._position(self.player.position())
        for control, active, text in ((self.layers, enabled and not captions, "Editar sobre el video"),
                                      (self.captions, enabled and captions, "Mover subtítulos")):
            with QSignalBlocker(control):
                control.setChecked(active)
            control.setText("Volver al video" if active else text)
        for control in (*self.transport, self.seek):
            control.setEnabled(not enabled)
        self.guides.setVisible(enabled)
        self.update_monitor()

    def update_monitor(self):
        detail = ""
        if self.canvas_mode:
            mode = "Posición de subtítulos" if self.canvas.caption_mode else "Edición sobre el video"
        elif self.stack.currentWidget() is self.edit_pending:
            mode = "Preparando edición"
        elif self.photo_mode:
            mode, detail = ("Edición actual" if self.edit_source else "Imagen original"), self.original_name
        elif self.segment:
            mode = "Edición actual" if self.edit_source else "Vista rápida"
            detail = f"{format_time(self.segment[0])} a {format_time(self.segment[1])} del montaje"
        elif self.edition:
            mode = "Edición actual"
        elif not self.player.source().isEmpty():
            mode, detail = ("Edición actual" if self.edit_source else "Original"), self.original_name
        else:
            mode = "Monitor"
        self.mode.setText(mode)
        self.mode.setToolTip(detail or mode)
        self.title.setText(detail)
        self.title.setToolTip(detail)
        self.title.setVisible(bool(detail))

    def seek_to(self, position, *, exact=False):
        self.exact_seek = exact
        if self.segment_finished:
            self.segment_finished = False
        self.pending_position = position
        if exact:
            self.pending_play = False
            if self.player.playbackState() != QMediaPlayer.PlaybackState.PausedState:
                self.player.pause()
        self._apply_seek()

    def _apply_seek(self, *_):
        if self.pending_position is None or not self._seekable():
            return
        position, self.pending_position = self.pending_position, None
        self.player.setPosition(position)

    def _seekable(self):
        # Qt puede indicar que se puede buscar antes de publicar la duración del medio nuevo.
        return (not self.changing_source and self.player.isSeekable() and self.player.duration() > 0
                and self.player.mediaStatus() != QMediaPlayer.MediaStatus.LoadingMedia)

    def jump(self, seconds):
        if self.photo_mode:
            self._request_position(max(0, min(self.seek.maximum(), self.seek.value() + seconds * 1000)))
            return
        position = max(0, min(self.player.duration(), self.player.position() + seconds * 1000))
        self._request_position(position)

    def toggle(self):
        if self.canvas_mode:
            return
        if self.player.isPlaying():
            self.player.pause()
        else:
            self.player.play()

    def _apply_audio_track(self):
        if self.audio_index >= len(self.player.audioTracks()):
            return
        active = self.player.activeAudioTrack()
        if active == self.audio_index or (active < 0 and self.audio_index == 0):
            return
        self.player.setActiveAudioTrack(self.audio_index)

    def _media_status(self, status):
        if status == QMediaPlayer.MediaStatus.LoadedMedia:
            self._apply_audio_track()
            self._apply_seek()
            if self.pending_play:
                self.pending_play = False
                self.player.play()
            elif not self.player.isPlaying():
                self.player.pause()
        elif self.segment and not self.changing_source and status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.segment_finished = True
            self._position(self.player.duration())

    def timeline_position(self, ms):
        if not self.segment:
            return ms / 1000
        start, end = self.segment
        return end if self.segment_finished else min(end, start + ms / 1000)

    def _position(self, position):
        if self.changing_source or self.canvas_mode or self.photo_mode:
            return
        if not self.seek.isSliderDown():
            self.seek.setValue(position)
        duration = self.montage_duration if self.segment else self.player.duration() / 1000
        self.set_time(self.timeline_position(position), duration)

    def set_time(self, position, duration):
        self.time.setText(f"{format_time(position)} / {format_time(duration)}")

    def _playback(self, state):
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        if playing:
            self.exact_seek = False
        pause_original = playing and not (self.edition or self.edit_source)
        pause_edit = playing and self.edition and not self.segment
        self.play.setText("Pausar" if pause_original else "Original")
        self.edited.setText("Pausar" if pause_edit else "Edición")
        self.play.setAccessibleName("Ver imagen original" if self.original_is_photo else
                                    "Pausar original" if pause_original else "Reproducir original")
        self.edited.setAccessibleName("Pausar edición" if pause_edit else "Reproducir edición")
