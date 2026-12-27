from dataclasses import replace

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractButton, QAbstractSpinBox, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox,
                               QFormLayout, QHBoxLayout, QLabel, QLayout, QPushButton, QScrollArea,
                               QSizePolicy, QSpinBox, QTabWidget, QWidget)

from ..media import MediaError
from ..edit_settings import (ASPECTS, DEFAULT_CANVAS_BACKGROUND, EXPORT_EDGES, EXPORT_ENCODERS, EXPORT_FRAME_RATES,
                             MAX_CUSTOM_DIMENSION, MIN_CUSTOM_DIMENSION, PREVIEW_EDGE, H264Encoder)
from ..overlay_geometry import OverlayAnimation, OverlayLoop
from ..render import DEFAULT_CHROMA, Edit
from ..sequence import VideoClip
from ..subtitles import STYLES




def seconds(value=0):
    widget = QDoubleSpinBox()
    widget.setRange(0, 24 * 3600)
    widget.setDecimals(3)
    widget.setSingleStep(0.1)
    widget.setSuffix(" s")
    widget.setValue(value)
    return widget


def percent(value, minimum=0, maximum=100):
    widget = QSpinBox()
    widget.setRange(minimum, maximum)
    widget.setSuffix(" %")
    widget.setValue(value)
    return widget


def options(values):
    widget = QComboBox()
    for value, caption in values:
        widget.addItem(caption, value)
    return widget


class Inspector(QTabWidget):
    validation_failed = Signal(str)
    accepted_change = Signal()
    title_changed = Signal(str, int)
    audio_stream_changed = Signal(int)

    def __init__(self, changed, remove_layer, remove_audio, select_layer, reorder_layer):
        super().__init__()
        self.accepted_change.connect(changed)
        self.setMinimumWidth(244)
        self.clips = ()
        self.clip_index = 0
        self.layers = ()
        self.layer_index = 0
        self.audio_tracks = ()
        self.audio_index = 0
        self.audio_part_index = 0
        self.normalize_audio = False
        self.noise_reduction = 0
        self.ducking = None
        self.caption_height = 0
        composition = QWidget()
        layout = QFormLayout(composition)
        self.clip_name = QLabel()
        self.clip_name.setWordWrap(True)
        layout.addRow(self.clip_name)
        self.start = seconds()
        self.end = seconds()
        self.photo_duration = seconds(5)
        self.photo_duration.setMinimum(0.05)
        self.photo_duration.setKeyboardTracking(False)
        self.fit_audio = QPushButton("Ajustar al audio")
        self.fit_audio.setToolTip("Con una sola imagen de fondo, ajusta su duración hasta el final de las pistas audibles.")
        self.clip_form = layout
        self.volume = percent(100, maximum=200)
        self.aspect = options((value, value) for value in ASPECTS)
        self.background_color = QPushButton()
        self.background_color.setAccessibleName("Color de fondo del lienzo")
        self.set_background_color(DEFAULT_CANVAS_BACKGROUND)
        self.background_color.clicked.connect(self._choose_background_color)
        self.edge = options([(0, "Original"), *((edge, f"{edge} px") for edge in EXPORT_EDGES)])
        self.edge.setCurrentIndex(2)
        self.fps = options((value, str(value)) for value in EXPORT_FRAME_RATES)
        self.fps.setCurrentIndex(2)
        self.custom_size = QCheckBox("Tamaño personalizado")
        self.custom_width = QSpinBox()
        self.custom_width.setRange(MIN_CUSTOM_DIMENSION, MAX_CUSTOM_DIMENSION)
        self.custom_width.setSingleStep(2)
        self.custom_width.setSuffix(" px")
        self.custom_width.setValue(1080)
        self.custom_width.setKeyboardTracking(False)
        self.custom_width.setAccessibleName("Ancho personalizado")
        self.custom_height = QSpinBox()
        self.custom_height.setRange(MIN_CUSTOM_DIMENSION, MAX_CUSTOM_DIMENSION)
        self.custom_height.setSingleStep(2)
        self.custom_height.setSuffix(" px")
        self.custom_height.setValue(1920)
        self.custom_height.setKeyboardTracking(False)
        self.custom_height.setAccessibleName("Alto personalizado")
        self.custom_width.setEnabled(False)
        self.custom_height.setEnabled(False)
        self.export_encoder = options((encoder.value, label) for encoder, label in EXPORT_ENCODERS.items())
        self.export_encoder.setToolTip("Quick Sync se comprueba al exportar. Si falla, el editor usa la CPU.")
        self.style = options((value, value) for value in STYLES)
        layout.addRow("Duración de la imagen", self.photo_duration)
        layout.addRow(self.fit_audio)
        layout.setRowVisible(self.photo_duration, False)
        layout.setRowVisible(self.fit_audio, False)
        for label, widget in (("Inicio del recorte", self.start), ("Fin del recorte", self.end),
                              ("Volumen del clip", self.volume), ("Relación de aspecto", self.aspect),
                              ("Fondo del lienzo", self.background_color),
                              ("Lado corto", self.edge), ("Tamaño personalizado", self.custom_size),
                              ("Ancho personalizado", self.custom_width), ("Alto personalizado", self.custom_height),
                              ("FPS", self.fps), ("Codificador MP4", self.export_encoder),
                              ("Subtítulos", self.style)):
            layout.addRow(label, widget)
        self.clip_audio_stream = QComboBox()
        self.clip_audio_stream.setToolTip("Elige el flujo de audio de este medio para todo el proyecto.")
        self.clip_audio_stream.setAccessibleName("Flujo de audio del clip principal")
        self.clip_audio_stream.currentIndexChanged.connect(
            lambda _index: self._audio_stream_changed(self.clip_audio_stream))
        layout.addRow("Flujo de audio", self.clip_audio_stream)
        layout.setRowVisible(self.clip_audio_stream, False)
        self.clip_adjustments = QPushButton("Imagen y transición…")
        layout.addRow(self.clip_adjustments)
        self._add_scroll_tab(composition, "Lienzo")
        overlay = QWidget()
        form = QFormLayout(overlay)
        self.layer_selector = QComboBox()
        self.layer_selector.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.layer_selector.currentIndexChanged.connect(select_layer)
        self.layer_start = seconds()
        self.layer_duration = seconds()
        self.scale = percent(32, minimum=5)
        self.x = percent(95)
        self.y = percent(85)
        self.layer_volume = percent(100, maximum=200)
        self.opacity = percent(100)
        self.layer_loop = QCheckBox("Repetir capa")
        self.layer_loop.toggled.connect(lambda value: self._update_loop(enabled=value))
        self.loop_origin = seconds()
        self.loop_cycle = seconds()
        self.loop_cycle.setToolTip("El ciclo se ajusta a fotogramas completos según los FPS del proyecto.")
        self.loop_origin.setKeyboardTracking(False)
        self.loop_cycle.setKeyboardTracking(False)
        self.loop_origin.valueChanged.connect(lambda value: self._update_loop(source_start=value))
        self.loop_cycle.valueChanged.connect(lambda value: self._update_loop(cycle=value))
        self.layer_animation = QCheckBox("Animar capa")
        self.layer_animation.setToolTip("Interpola posición, tamaño y opacidad desde los valores actuales hasta el "
                                        "segundo punto durante la duración de la capa.")
        self.layer_animation.toggled.connect(self._toggle_animation)
        self.animate_x = percent(50)
        self.animate_y = percent(50)
        self.animate_scale = percent(32, minimum=5)
        self.animate_opacity = percent(100)
        animation_form = QFormLayout()
        for name, widget, label in (("x", self.animate_x, "Posición horizontal final"),
                                    ("y", self.animate_y, "Posición vertical final"),
                                    ("scale", self.animate_scale, "Tamaño final"),
                                    ("opacity", self.animate_opacity, "Opacidad final")):
            widget.setKeyboardTracking(False)
            widget.setAccessibleName(label)
            widget.valueChanged.connect(lambda value, key=name: self._update_animation(key, value))
            animation_form.addRow(label, widget)
        self.animation_options = QWidget()
        self.animation_options.setLayout(animation_form)
        animation_form.setContentsMargins(0, 0, 0, 0)
        animation_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.animation_options.hide()
        self.chroma = QCheckBox("Aplicar chroma")
        self.chroma_color = QPushButton()
        self.chroma_color.setAccessibleName("Elegir color de chroma")
        self.chroma_color.clicked.connect(self._choose_chroma_color)
        self.chroma_similarity = percent(DEFAULT_CHROMA.similarity, minimum=1)
        self.chroma_blend = percent(DEFAULT_CHROMA.blend)
        for name, field in (("similarity", self.chroma_similarity), ("blend", self.chroma_blend)):
            field.setKeyboardTracking(False)
            field.valueChanged.connect(lambda value, key=name: self._adjust_chroma(**{key: value}))
        self.chroma_reset = QPushButton("Restablecer chroma")
        self.chroma_reset.clicked.connect(lambda: self._update_layer("chroma_settings", None))
        self.layer_audio_stream = QComboBox()
        self.layer_audio_stream.setToolTip("Elige el flujo de audio de este medio para todo el proyecto.")
        self.layer_audio_stream.setAccessibleName("Flujo de audio de la capa")
        self.layer_audio_stream.currentIndexChanged.connect(
            lambda _index: self._audio_stream_changed(self.layer_audio_stream))
        remove = QPushButton("Quitar superposición")
        remove.clicked.connect(remove_layer)
        self.layer_form = form
        form.addRow("Capa", self.layer_selector)
        for label, widget in (("Aparición", self.layer_start), ("Duración", self.layer_duration),
                              ("Tamaño", self.scale), ("Posición horizontal", self.x), ("Posición vertical", self.y),
                              ("Opacidad", self.opacity), ("Volumen de capa", self.layer_volume)):
            form.addRow(label, widget)
        form.addRow("Flujo de audio", self.layer_audio_stream)
        form.setRowVisible(self.layer_audio_stream, False)
        form.addRow(self.layer_loop)
        self.loop_options = QWidget()
        loop_form = QFormLayout(self.loop_options)
        loop_form.setContentsMargins(0, 0, 0, 0)
        loop_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        loop_form.addRow("Inicio de origen", self.loop_origin)
        loop_form.addRow("Duración del ciclo", self.loop_cycle)
        self.loop_options.hide()
        form.addRow(self.loop_options)
        form.addRow(self.layer_animation)
        form.addRow(self.animation_options)
        form.addRow(self.chroma)
        self.chroma_options = QWidget()
        chroma_form = QFormLayout(self.chroma_options)
        chroma_form.setContentsMargins(0, 0, 0, 0)
        chroma_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        chroma_form.addRow("Color que se quitará", self.chroma_color)
        chroma_form.addRow("Tolerancia", self.chroma_similarity)
        chroma_form.addRow("Suavidad", self.chroma_blend)
        chroma_form.addRow(self.chroma_reset)
        self.chroma_options.hide()
        form.addRow(self.chroma_options)
        order = QHBoxLayout()
        self.lower_layer = QPushButton("Atrás")
        self.lower_layer.setToolTip("Enviar una posición hacia atrás")
        self.lower_layer.clicked.connect(lambda: reorder_layer(-1))
        self.raise_layer = QPushButton("Adelante")
        self.raise_layer.setToolTip("Traer una posición hacia delante")
        self.raise_layer.clicked.connect(lambda: reorder_layer(1))
        order.addWidget(self.lower_layer)
        order.addWidget(self.raise_layer)
        form.addRow("Orden", order)
        form.addRow(remove)
        self._add_scroll_tab(overlay, "Superposición")
        self.setTabEnabled(1, False)
        audio = QWidget()
        audio_form = QFormLayout(audio)
        self.audio_selector = QComboBox()
        self.audio_selector.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.sound_name = QLabel()
        self.sound_name.setWordWrap(True)
        self.sound_start = seconds()
        self.sound_source_start = seconds()
        self.sound_duration = seconds()
        self.sound_volume = percent(100, maximum=200)
        self.fade_in = seconds()
        self.fade_out = seconds()
        self.track_audio_stream = QComboBox()
        self.track_audio_stream.setToolTip("Elige el flujo de audio de este medio para todo el proyecto.")
        self.track_audio_stream.setAccessibleName("Flujo de audio de la pista")
        self.track_audio_stream.currentIndexChanged.connect(
            lambda _index: self._audio_stream_changed(self.track_audio_stream))
        audio_form.addRow("Pista", self.audio_selector)
        audio_form.addRow(self.sound_name)
        for label, widget in (("Aparición", self.sound_start), ("Inicio en el archivo", self.sound_source_start),
                              ("Duración", self.sound_duration), ("Volumen", self.sound_volume),
                              ("Fundido de entrada", self.fade_in), ("Fundido de salida", self.fade_out)):
            audio_form.addRow(label, widget)
        self.audio_form = audio_form
        audio_form.addRow("Flujo de audio", self.track_audio_stream)
        audio_form.setRowVisible(self.track_audio_stream, False)
        remove_sound = QPushButton("Quitar clip de audio")
        remove_sound.clicked.connect(lambda: remove_audio())
        audio_form.addRow(remove_sound)
        self.remove_sound = remove_sound
        self._add_scroll_tab(audio, "Audio")
        self.setTabEnabled(2, False)
        text = QWidget()
        text_form = QFormLayout(text)
        self.selection_text = QLabel()
        self.selection_text.setTextFormat(Qt.TextFormat.PlainText)
        self.selection_text.setWordWrap(True)
        self.selection_edit = QPushButton("Editar texto…")
        self.selection_canvas = QPushButton("Editar sobre el video")
        for widget in (self.selection_text, self.selection_edit, self.selection_canvas):
            text_form.addRow(widget)
        self.title_fields = (("x", percent(50)), ("y", percent(23)), ("size", percent(9, 2, 30)))
        for (name, field), label in zip(self.title_fields, ("Posición horizontal", "Posición vertical", "Tamaño")):
            text_form.addRow(label, field)
            field.setKeyboardTracking(False)
            field.valueChanged.connect(lambda value, key=name: self.title_changed.emit(key, value))
        self.selection_design = QPushButton("Diseño y duración…")
        text_form.addRow(self.selection_design)
        self._add_scroll_tab(text, "Texto")
        self.selection_panel = self.widget(3)
        self.setTabVisible(3, False)
        for widget, name in ((self.start, "start"), (self.end, "end"), (self.volume, "volume"),
                             (self.photo_duration, "duration")):
            widget.setKeyboardTracking(False)
            widget.valueChanged.connect(lambda value, name=name: self._update_clip(name, value))
        self.layer_fields = (("start", self.layer_start), ("duration", self.layer_duration), ("scale", self.scale),
                             ("x", self.x), ("y", self.y), ("volume", self.layer_volume), ("opacity", self.opacity),
                             ("chroma", self.chroma))
        for name, widget in self.layer_fields:
            if isinstance(widget, QAbstractSpinBox):
                widget.setKeyboardTracking(False)
            signal = widget.toggled if name == "chroma" else widget.valueChanged
            signal.connect(lambda value, name=name: self._update_layer(name, value))
        self.audio_fields = (("start", self.sound_start), ("source_start", self.sound_source_start),
                             ("duration", self.sound_duration), ("volume", self.sound_volume),
                             ("fade_in", self.fade_in), ("fade_out", self.fade_out))
        for name, widget in self.audio_fields:
            widget.setKeyboardTracking(False)
            widget.valueChanged.connect(lambda value, name=name: self._update_audio(name, value))
        self.canvas_fields = (self.aspect, self.edge, self.fps)
        self.canvas_indices = tuple(field.currentIndex() for field in self.canvas_fields)
        self.custom_state = (False, 1080, 1920)
        for field in self.canvas_fields:
            field.currentIndexChanged.connect(self._canvas_changed)
        self.custom_size.toggled.connect(self._canvas_changed)
        self.custom_width.valueChanged.connect(self._canvas_changed)
        self.custom_height.valueChanged.connect(self._canvas_changed)
        self.style.currentIndexChanged.connect(changed)

    def _valid(self, edit):
        try:
            edit.validate(project=True)
        except MediaError as error:
            self.validation_failed.emit(str(error))
            return False
        return True

    def _sync_custom_controls(self):
        enabled = self.custom_size.isChecked()
        self.custom_width.setEnabled(enabled)
        self.custom_height.setEnabled(enabled)
        self.aspect.setEnabled(not enabled)
        self.edge.setEnabled(not enabled)

    def custom_size_values(self):
        if not self.custom_size.isChecked():
            return 0, 0
        return self.custom_width.value(), self.custom_height.value()

    def _preview_custom_size(self):
        width, height = self.custom_size_values()
        if not width:
            return 0, 0
        edge = min(width, height)
        if edge > PREVIEW_EDGE:
            factor = PREVIEW_EDGE / edge
            width = max(2, 2 * round(width * factor / 2))
            height = max(2, 2 * round(height * factor / 2))
        return width, height

    def _canvas_changed(self, *_):
        if self.clips and not self._valid(self.snapshot(())):
            for field, index in zip(self.canvas_fields, self.canvas_indices):
                with QSignalBlocker(field):
                    field.setCurrentIndex(index)
            checked, width, height = self.custom_state
            with QSignalBlocker(self.custom_size), QSignalBlocker(self.custom_width), QSignalBlocker(self.custom_height):
                self.custom_size.setChecked(checked)
                self.custom_width.setValue(width)
                self.custom_height.setValue(height)
            self._sync_custom_controls()
            return
        self.canvas_indices = tuple(field.currentIndex() for field in self.canvas_fields)
        self.custom_state = (self.custom_size.isChecked(), self.custom_width.value(), self.custom_height.value())
        self._sync_custom_controls()
        if self.clips:
            self.accepted_change.emit()

    def set_canvas(self, edit):
        for field, value in zip(self.canvas_fields, (edit.aspect, edit.edge, edit.fps)):
            with QSignalBlocker(field):
                field.setCurrentIndex(field.findData(value))
        with QSignalBlocker(self.custom_size), QSignalBlocker(self.custom_width), QSignalBlocker(self.custom_height):
            custom = bool(edit.custom_width or edit.custom_height)
            self.custom_size.setChecked(custom)
            self.custom_width.setValue(edit.custom_width or 1080)
            self.custom_height.setValue(edit.custom_height or 1920)
        self._sync_custom_controls()
        self.canvas_indices = tuple(field.currentIndex() for field in self.canvas_fields)
        self.custom_state = (self.custom_size.isChecked(), self.custom_width.value(), self.custom_height.value())
        self.set_background_color(edit.canvas_background)

    def set_background_color(self, color):
        self.background_color.setText(color)
        self.background_color.setStyleSheet(f"border-left: 16px solid {color}")

    def _choose_background_color(self):
        previous = self.background_color.text()
        color = QColorDialog.getColor(QColor(previous), self, "Elegir fondo del lienzo")
        if color.isValid() and color.name().upper() != previous.upper():
            self.set_background_color(color.name().upper())
            self.accepted_change.emit()

    def set_text_selection(self, title, cue, canvas_enabled):
        text = title or cue
        self.setTabVisible(3, text is not None)
        if text is not None:
            self.setTabText(3, "Texto" if title else "Subtítulo")
            self.selection_text.setText(text.text[:140])
            self.selection_edit.setText("Editar texto…" if title else "Editar subtítulo…")
            self.selection_canvas.setText("Editar sobre el video" if title else "Mover subtítulos")
            self.selection_canvas.setEnabled(canvas_enabled)
            self.selection_design.setVisible(title is not None)
            form = self.selection_text.parentWidget().layout()
            for name, field in self.title_fields:
                form.setRowVisible(field, title is not None)
                if title is not None:
                    with QSignalBlocker(field):
                        field.setValue(getattr(title, name))

    def _add_scroll_tab(self, panel, name):
        form = panel.layout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        for widget in panel.findChildren(QWidget):
            if isinstance(widget, (QAbstractButton, QAbstractSpinBox, QComboBox)):
                policy = widget.sizePolicy()
                policy.setVerticalPolicy(QSizePolicy.Policy.Fixed)
                widget.setSizePolicy(policy)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.verticalScrollBar().setAccessibleName(f"Desplazar panel {name}")
        scroll.setWidget(panel)
        self.addTab(scroll, name)
        self._fit_scroll_controls()

    def _fit_scroll_controls(self):
        for index in range(self.count()):
            scroll = self.widget(index)
            if not isinstance(scroll, QScrollArea) or scroll.widget() is None:
                continue
            for widget in scroll.widget().findChildren(QWidget):
                if isinstance(widget, (QAbstractButton, QAbstractSpinBox, QComboBox)):
                    hint = max(widget.sizeHint().height(), widget.minimumSizeHint().height())
                    if widget.minimumHeight() != hint:
                        widget.setMinimumHeight(hint)

    def showEvent(self, event):
        super().showEvent(event)
        self._fit_scroll_controls()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.FontChange, QEvent.Type.Polish):
            self._fit_scroll_controls()

    def _audio_stream_changed(self, combo):
        value = combo.currentData()
        if type(value) is int:
            self.audio_stream_changed.emit(value)

    def _fill_audio_stream(self, form, combo, media):
        streams = media.audio_streams if media is not None and media.has_audio else 0
        visible = streams > 1
        with QSignalBlocker(combo):
            combo.clear()
            for index in range(streams):
                combo.addItem(f"Audio {index + 1} de {streams}", index)
            if streams:
                combo.setCurrentIndex(max(0, combo.findData(media.audio_index)))
            combo.setEnabled(visible)
        form.setRowVisible(combo, visible)
        if visible:
            self._fit_scroll_controls()

    def _hide_audio_stream(self, form, combo):
        with QSignalBlocker(combo):
            combo.clear()
        combo.setEnabled(False)
        form.setRowVisible(combo, False)

    def sync_audio_streams(self):
        self._fill_audio_stream(self.clip_form, self.clip_audio_stream,
                                self.clips[self.clip_index].media if self.clips else None)
        self._fill_audio_stream(self.layer_form, self.layer_audio_stream,
                                self.layers[self.layer_index].media if self.layers else None)
        self._fill_audio_stream(self.audio_form, self.track_audio_stream,
                                self.sound if self.audio_tracks else None)

    def valid_clips(self, clips):
        return self._valid(self.snapshot((), clips=clips))

    @property
    def base(self):
        return self.clips[0].media if self.clips else None

    def set_clips(self, clips, selected=0):
        self.clips = tuple(clips)
        self.clip_index = 0
        if self.clips:
            self.select_clip(selected)
        else:
            self.clip_name.clear()
            self._hide_audio_stream(self.clip_form, self.clip_audio_stream)

    def select_clip(self, index):
        self.clip_index = index
        clip = self.clips[index]
        self.clip_name.setText(f"Clip {index + 1} de {len(self.clips)} · {clip.media.path.name}")
        self._fill_audio_stream(self.clip_form, self.clip_audio_stream, clip.media)
        still = clip.media.still
        self.clip_form.setRowVisible(self.photo_duration, still)
        self.clip_form.setRowVisible(self.fit_audio, still and len(self.clips) == 1)
        for widget in (self.start, self.end, self.volume):
            self.clip_form.setRowVisible(widget, not still)
        if still:
            with QSignalBlocker(self.photo_duration):
                self.photo_duration.setMinimum(min(0.05, clip.duration))
                self.photo_duration.setValue(clip.duration)
            return
        for widget, value in ((self.start, clip.start), (self.end, clip.end), (self.volume, clip.volume)):
            with QSignalBlocker(widget):
                if widget is not self.volume:
                    widget.setMaximum(clip.media.duration)
                widget.setValue(value)

    def _update_clip(self, name, value):
        if not self.clips:
            return
        index = self.clip_index
        previous = self.clips[index]
        if previous.media.still:
            if name != "duration":
                return
            clip = replace(previous, start=0, end=value)
        else:
            clip = replace(previous, **{name: value if name == "volume" else min(value, previous.media.duration)})
        if clip == previous:
            return
        if self.valid_clips((*self.clips[:index], clip, *self.clips[index + 1:])):
            self.replace_clip(index, clip)
            self.accepted_change.emit()
        else:
            self.select_clip(index)

    def replace_clip(self, index, clip):
        self.clips = (*self.clips[:index], clip, *self.clips[index + 1:])

    @property
    def layer(self):
        return self.layers[self.layer_index].media if self.layers else None

    def set_layers(self, layers, selected=0):
        self.layers = tuple(layers)
        with QSignalBlocker(self.layer_selector):
            self.layer_selector.clear()
            self.layer_selector.addItems([f"{number}. {layer.media.path.name}" for number, layer in enumerate(self.layers, 1)])
        self.layer_index = 0
        self.setTabEnabled(1, bool(self.layers))
        if self.layers:
            self.select_layer(min(selected, len(self.layers) - 1))
        else:
            self._hide_audio_stream(self.layer_form, self.layer_audio_stream)
            if self.currentIndex() == 1:
                self.setCurrentIndex(0)

    def select_layer(self, index):
        self.layer_index = index
        with QSignalBlocker(self.layer_selector):
            self.layer_selector.setCurrentIndex(index)
        layer = self.layers[index]
        self._fill_audio_stream(self.layer_form, self.layer_audio_stream, layer.media)
        for name, widget in self.layer_fields:
            with QSignalBlocker(widget):
                if name == "chroma":
                    widget.setChecked(layer.chroma)
                else:
                    widget.setValue(getattr(layer, name))
        self.lower_layer.setEnabled(index > 0)
        self.raise_layer.setEnabled(index + 1 < len(self.layers))
        self._show_loop_settings(layer)
        self._show_animation_settings(layer)
        self._show_chroma_settings(layer)

    def _show_loop_settings(self, layer):
        available = max(0, min(86400, layer.media.duration - layer.source_start))
        enabled = layer.loop is not None
        self.layer_loop.setEnabled(not layer.media.still and available >= 0.001)
        with QSignalBlocker(self.layer_loop), QSignalBlocker(self.loop_origin), QSignalBlocker(self.loop_cycle):
            self.layer_loop.setChecked(enabled)
            self.loop_origin.setRange(0, max(0, min(86400, layer.media.duration - 0.001)))
            self.loop_origin.setValue(layer.source_start)
            self.loop_cycle.setRange(0.001, max(0.001, available))
            self.loop_cycle.setValue(layer.loop.seconds if enabled else min(available, layer.duration))
        self.loop_options.setVisible(enabled)
        if enabled:
            self._fit_scroll_controls()

    def _update_loop(self, *, enabled=True, source_start=None, cycle=None):
        if not self.layers:
            return
        layer = self.layers[self.layer_index]
        if not enabled:
            self._update_layer("loop", None)
        elif not layer.media.still:
            start = layer.source_start if source_start is None else source_start
            available = min(86400, layer.media.duration - start)
            current = layer.loop.seconds if layer.loop is not None else layer.duration
            seconds = min(available, current if cycle is None else cycle)
            if seconds > 0:
                self._commit_layer(replace(layer, source_start=start, loop=OverlayLoop(seconds)))

    def _show_animation_settings(self, layer):
        enabled = layer.animation is not None
        target = layer.animation or OverlayAnimation(layer.x, layer.y, layer.scale, layer.opacity)
        with QSignalBlocker(self.layer_animation):
            self.layer_animation.setChecked(enabled)
        self.layer_animation.setEnabled(layer.loop is None)
        for widget, value in ((self.animate_x, target.x), (self.animate_y, target.y),
                              (self.animate_scale, target.scale), (self.animate_opacity, target.opacity)):
            with QSignalBlocker(widget):
                widget.setValue(value)
        self.animation_options.setVisible(enabled)
        if enabled:
            self._fit_scroll_controls()

    def _toggle_animation(self, enabled):
        if not self.layers or not self.clips:
            return
        layer = self.layers[self.layer_index]
        if enabled:
            if layer.animation is None:
                self._commit_layer(replace(layer, animation=OverlayAnimation(layer.x, layer.y, layer.scale, layer.opacity)))
        elif layer.animation is not None:
            self._commit_layer(replace(layer, animation=None))
        if self.layers:
            self._show_animation_settings(self.layers[self.layer_index])

    def _update_animation(self, name, value):
        if not self.layers or not self.clips:
            return
        layer = self.layers[self.layer_index]
        if layer.animation is None:
            return
        self._commit_layer(replace(layer, animation=replace(layer.animation, **{name: value})))

    def _show_chroma_settings(self, layer):
        settings = layer.chroma_settings or DEFAULT_CHROMA
        self.chroma_color.setText(settings.color)
        with QSignalBlocker(self.chroma_similarity), QSignalBlocker(self.chroma_blend):
            self.chroma_similarity.setValue(settings.similarity)
            self.chroma_blend.setValue(settings.blend)
        for widget in (self.chroma_color, self.chroma_similarity, self.chroma_blend):
            widget.setEnabled(layer.chroma)
        self.chroma_reset.setEnabled(layer.chroma and layer.chroma_settings is not None)
        self.chroma_options.setVisible(layer.chroma)
        if layer.chroma:
            self._fit_scroll_controls()

    def _choose_chroma_color(self):
        color = QColorDialog.getColor(QColor(self.chroma_color.text()), self, "Elegir color de chroma")
        if color.isValid():
            self._adjust_chroma(color=color.name())

    def _adjust_chroma(self, **changes):
        if self.layers:
            layer = self.layers[self.layer_index]
            settings = replace(layer.chroma_settings or DEFAULT_CHROMA, **changes)
            self._update_layer("chroma_settings", None if settings == DEFAULT_CHROMA else settings)

    def update_layer(self, index, layer):
        self.layers = (*self.layers[:index], layer, *self.layers[index + 1:])

    def _update_layer(self, name, value):
        if self.layers:
            self._commit_layer(replace(self.layers[self.layer_index], **{name: value}))

    def _commit_layer(self, layer):
        index = self.layer_index
        if not self.layers or not self.clips:
            return
        previous = self.layers[index]
        if layer == previous:
            return
        layers = (*self.layers[:index], layer, *self.layers[index + 1:])
        if self._valid(self.snapshot((), layers=layers)):
            self.layers = layers
            if (layer.chroma, layer.chroma_settings) != (previous.chroma, previous.chroma_settings):
                self._show_chroma_settings(layer)
            if (layer.loop, layer.source_start) != (previous.loop, previous.source_start):
                self._show_loop_settings(layer)
            if layer.animation != previous.animation:
                self._show_animation_settings(layer)
            self.accepted_change.emit()
        else:
            self.select_layer(index)

    @property
    def sound(self):
        return self.audio_tracks[self.audio_index].clips[self.audio_part_index].media if self.audio_tracks else None

    def set_audio_tracks(self, tracks, selected=0, part=0):
        self.audio_tracks = tuple(tracks)
        with QSignalBlocker(self.audio_selector):
            self.audio_selector.clear()
            self.audio_selector.addItems([sound.name or sound.media.path.name for sound in self.audio_tracks])
        self.audio_index = 0
        self.audio_part_index = 0
        self.setTabEnabled(2, bool(self.audio_tracks))
        if self.audio_tracks:
            self.select_audio(min(selected, len(self.audio_tracks) - 1), part)
        else:
            self._hide_audio_stream(self.audio_form, self.track_audio_stream)
            if self.currentIndex() == 2:
                self.setCurrentIndex(0)

    def select_audio(self, index, part=0):
        self.audio_index = index
        track = self.audio_tracks[index]
        self.audio_part_index = min(part, len(track.clips) - 1)
        sound = track.clips[self.audio_part_index]
        self._fill_audio_stream(self.audio_form, self.track_audio_stream, sound.media)
        with QSignalBlocker(self.audio_selector):
            self.audio_selector.setCurrentIndex(index)
        self.sound_name.setText(sound.media.path.name)
        with QSignalBlocker(self.sound_source_start):
            self.sound_source_start.setMaximum(sound.media.duration)
        for name, field in self.audio_fields:
            with QSignalBlocker(field):
                field.setValue(track.volume if name == "volume" else getattr(sound, name))
            field.setEnabled(not track.locked)
        self.remove_sound.setEnabled(not track.locked)

    def _update_audio(self, name, value):
        index = self.audio_index
        if self.clips and self.audio_tracks and not self.audio_tracks[index].locked:
            track = self.audio_tracks[index]
            if name == "volume":
                changed = replace(track, volume=value)
            else:
                part = self.audio_part_index
                clips = track.clips
                changes = {name: value}
                if name in ("fade_in", "fade_out"):
                    changes[f"{name}_phase"] = None
                clip = replace(clips[part], **changes)
                changed = track.with_clips((*clips[:part], clip, *clips[part + 1:]))
            if changed == track:
                return
            tracks = (*self.audio_tracks[:index], changed, *self.audio_tracks[index + 1:])
            if self._valid(self.snapshot((), tracks=tracks)):
                self.audio_tracks = tracks
                self.accepted_change.emit()
            else:
                self.select_audio(index, self.audio_part_index)

    def snapshot(self, cues, preview=False, *, titles=(), clips=None, layers=None, tracks=None):
        clips = self.clips if clips is None else clips
        layers = self.layers if layers is None else layers
        tracks = self.audio_tracks if tracks is None else tracks
        custom_width, custom_height = self._preview_custom_size() if preview else self.custom_size_values()
        return Edit.from_clips(clips, aspect=self.aspect.currentData(),
                               edge=PREVIEW_EDGE if preview else self.edge.currentData(), fps=self.fps.currentData(),
                               canvas_background=self.background_color.text(),
                               overlay=layers[0] if layers else None, extra_overlays=layers[1:],
                               cues=cues, style=self.style.currentData(), titles=titles, caption_height=self.caption_height,
                               sound=tracks[0] if tracks else None, extra_audio=tracks[1:],
                               normalize_audio=self.normalize_audio, noise_reduction=self.noise_reduction,
                               ducking=self.ducking, custom_width=custom_width, custom_height=custom_height)

    def set_caption_style(self, style):
        with QSignalBlocker(self.style):
            while self.style.count() > len(STYLES):
                self.style.removeItem(self.style.count() - 1)
            if isinstance(style, str):
                self.style.setCurrentIndex(self.style.findData(style))
            else:
                self.style.addItem(str(style), style)
                self.style.setCurrentIndex(self.style.count() - 1)

    def restore(self, edit):
        self.normalize_audio = edit.normalize_audio
        self.noise_reduction = edit.noise_reduction
        self.ducking = edit.ducking
        self.caption_height = edit.caption_height
        self.set_clips(edit.clips)
        self.set_caption_style(edit.style)
        self.set_canvas(edit)
        self.set_layers(edit.overlays)
        self.set_audio_tracks(edit.audio_tracks)
