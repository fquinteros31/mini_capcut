from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QFormLayout, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QWidget)

from ..edit_settings import PREVIEW_EDGE
from ..media import MediaError
from ..sequence import (CLIP_EFFECTS, CLIP_FIT_MODES, CLIP_SPEEDS, MAX_CLIP_SCALE, MIN_CLIP_SCALE, TRANSITIONS, ClipLook,
                        ClipTransform, Transition, montage)
from ..subtitles import format_time
from .dialogs import apply_buttons
from .inspector import options, percent, seconds
from .layer_canvas import LayerCanvas


class ClipDialog(QDialog):
    def __init__(self, parent, edit, index, tools, position):
        super().__init__(parent)
        self.edit, self.index, self.tools, self.position = edit, index, tools, position
        self.clips = edit.clips
        self.clip = self.clips[index]
        self.preview = self.closing = None
        self.setWindowTitle(f"Ajustes de clip · {self.clip.media.path.name}")
        self.setMinimumWidth(385)
        layout = QHBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        self.brightness = percent(self.clip.look.brightness, -50, 50)
        self.contrast = percent(self.clip.look.contrast, 25, 200)
        self.saturation = percent(self.clip.look.saturation, 0, 200)
        for label, field in (("Brillo", self.brightness), ("Contraste", self.contrast), ("Saturación", self.saturation)):
            form.addRow(label, field)
        self.effect = options(CLIP_EFFECTS.items())
        self.effect.setCurrentIndex(self.effect.findData(self.clip.look.effect))
        self.effect_intensity = percent(self.clip.look.effect_intensity)
        self.effect_intensity.setEnabled(bool(self.clip.look.effect))
        form.addRow("Efecto", self.effect)
        form.addRow("Intensidad del efecto", self.effect_intensity)
        self.effect.currentIndexChanged.connect(self._effect_changed)
        transform = self.clip.transform
        self.rotation = options([(0, "Orientación original"), (90, "90° a la derecha"), (180, "180°"),
                                 (270, "90° a la izquierda")])
        self.rotation.setCurrentIndex(self.rotation.findData(transform.rotation))
        self.flip_horizontal = QCheckBox("Voltear horizontalmente")
        self.flip_vertical = QCheckBox("Voltear verticalmente")
        self.flip_horizontal.setChecked(transform.flip_horizontal)
        self.flip_vertical.setChecked(transform.flip_vertical)
        for field in (self.flip_horizontal, self.flip_vertical):
            field.setToolTip("Se aplica después de la rotación, según los ejes de la imagen orientada.")
        form.addRow("Rotación", self.rotation)
        form.addRow(self.flip_horizontal)
        form.addRow(self.flip_vertical)
        margins = QWidget()
        grid = QGridLayout(margins)
        grid.setContentsMargins(0, 0, 0, 0)
        self.crop_left, self.crop_top, self.crop_right, self.crop_bottom = (
            percent(value, 0, 99) for value in transform.crop_margins)
        for i, (label, field) in enumerate((("Izquierda", self.crop_left), ("Derecha", self.crop_right),
                                             ("Arriba", self.crop_top), ("Abajo", self.crop_bottom))):
            grid.addWidget(QLabel(label), i // 2, i % 2 * 2)
            grid.addWidget(field, i // 2, i % 2 * 2 + 1)
            field.setAccessibleName(f"Recorte · {label}")
        margins.setToolTip("Porcentaje que se retira de cada borde de la imagen antes del giro y los volteos.")
        form.addRow("Recortar bordes", margins)
        self.fit_mode = options(CLIP_FIT_MODES.items())
        self.fit_mode.setCurrentIndex(self.fit_mode.findData(transform.fit_mode))
        self.fit_mode.setToolTip("Ajustar muestra todo el recorte. Rellenar cubre el lienzo y recorta los bordes sobrantes.")
        form.addRow("Ajuste al lienzo", self.fit_mode)
        placement = QWidget()
        position_grid = QGridLayout(placement)
        position_grid.setContentsMargins(0, 0, 0, 0)
        self.scale = percent(transform.scale, MIN_CLIP_SCALE, MAX_CLIP_SCALE)
        self.opacity = percent(transform.opacity)
        self.offset_x = percent(transform.offset_x, -100, 100)
        self.offset_y = percent(transform.offset_y, -100, 100)
        self.offset_x.setToolTip("Desplazamiento desde el centro en porcentaje del ancho. Positivo hacia la derecha.")
        self.offset_y.setToolTip("Desplazamiento desde el centro en porcentaje de la altura. Positivo hacia abajo.")
        for i, (label, field) in enumerate((("Escala", self.scale), ("Opacidad", self.opacity),
                                             ("Horizontal", self.offset_x), ("Vertical", self.offset_y))):
            position_grid.addWidget(QLabel(label), i // 2, i % 2 * 2)
            position_grid.addWidget(field, i // 2, i % 2 * 2 + 1)
            field.setAccessibleName(label if i < 2 else f"Desplazamiento {label.lower()}")
        form.addRow("Colocación", placement)
        for first, second in ((self.crop_left, self.crop_right), (self.crop_top, self.crop_bottom)):
            first.setMaximum(99 - second.value())
            second.setMaximum(99 - first.value())
            first.valueChanged.connect(lambda value, opposite=second: opposite.setMaximum(99 - value))
            second.valueChanged.connect(lambda value, opposite=first: opposite.setMaximum(99 - value))
        reset = QPushButton("Restablecer imagen")
        reset.clicked.connect(self._reset)
        form.addRow(reset)
        self.speed = options(CLIP_SPEEDS.items())
        self.speed.setCurrentIndex(self.speed.findData(self.clip.speed))
        self.speed.setToolTip("La velocidad también cambia el tono del audio del clip.")
        self.speed_info = QLabel()
        self.speed_info.setWordWrap(True)
        if not self.clip.media.still:
            form.addRow("Velocidad", self.speed)
            form.addRow(self.speed_info)
        self.transition = options([(None, "Corte directo"), *TRANSITIONS.items()])
        stored = self.clip.transition
        self.transition.setCurrentIndex(self.transition.findData(stored.kind if stored else None))
        self.duration = seconds(stored.seconds if stored else 0.35)
        self.duration.setRange(0.05, 3)
        self.actual = QLabel()
        self.transition.currentIndexChanged.connect(self._update_duration)
        self.duration.valueChanged.connect(self._update_duration)
        self.speed.currentIndexChanged.connect(self._update_duration)
        form.addRow("Transición al siguiente clip", self.transition)
        form.addRow("Duración solicitada", self.duration)
        form.addRow(self.actual)
        self.validation = QLabel()
        self.validation.setWordWrap(True)
        self.validation.hide()
        form.addRow(self.validation)
        form.addRow(apply_buttons(self))
        self._update_duration()
        if self.tools is not None:
            self.preview = LayerCanvas()
            self.preview.setMinimumSize(235, 180)
            self.preview.setAccessibleName("Vista previa del encuadre del clip")
            self.preview.setToolTip("")
            self.preview.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.preview.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self.preview.idle.connect(self._preview_idle)
            layout.addWidget(self.preview, 1)
            self.resize(735, self.sizeHint().height())
            for field in (self.brightness, self.contrast, self.saturation, self.effect_intensity, self.crop_left,
                          self.crop_top, self.crop_right, self.crop_bottom, self.scale, self.offset_x, self.offset_y,
                          self.opacity, self.duration):
                field.valueChanged.connect(self._refresh_preview)
            for field in (self.rotation, self.fit_mode, self.transition, self.speed, self.effect):
                field.currentIndexChanged.connect(self._refresh_preview)
            self.flip_horizontal.toggled.connect(self._refresh_preview)
            self.flip_vertical.toggled.connect(self._refresh_preview)
            self._refresh_preview()

    def _effect_changed(self, *_):
        active = bool(self.effect.currentData())
        self.effect_intensity.setEnabled(active)
        if not active and self.effect_intensity.value() != 50:
            self.effect_intensity.setValue(50)

    def _reset(self):
        self.brightness.setValue(0)
        self.contrast.setValue(100)
        self.saturation.setValue(100)
        self.effect.setCurrentIndex(self.effect.findData(""))
        self.effect_intensity.setValue(50)
        self.rotation.setCurrentIndex(self.rotation.findData(0))
        self.flip_horizontal.setChecked(False)
        self.flip_vertical.setChecked(False)
        for field in (self.crop_left, self.crop_top, self.crop_right, self.crop_bottom):
            field.setValue(0)
        self.fit_mode.setCurrentIndex(self.fit_mode.findData("fit"))
        self.scale.setValue(100)
        self.offset_x.setValue(0)
        self.offset_y.setValue(0)
        self.opacity.setValue(100)

    def _requested(self):
        kind = self.transition.currentData()
        return Transition(kind, self.duration.value()) if kind else None

    def _update_duration(self, *_):
        requested = self._requested()
        has_next = self.index + 1 < len(self.clips)
        candidate = replace(self.clip, transition=requested, speed=self.speed.currentData())
        clips = (*self.clips[:self.index], candidate, *self.clips[self.index + 1:])
        span = montage(clips, self.edit.fps)[self.index]
        self.speed_info.setVisible(candidate.speed != self.clip.speed)
        if candidate.speed != self.clip.speed:
            end = format_time((span.start + span.frames) / self.edit.fps)
            self.speed_info.setText(f"Nuevo fin del clip {end}. Cambia el tono del audio del clip. "
                                    "Capas, subtítulos y pistas de audio adicionales conservan sus tiempos.")
        self.transition.setEnabled(has_next or requested is not None)
        self.duration.setEnabled(has_next and requested is not None)
        if not has_next:
            self.actual.setText("Añade un clip después de este para aplicar una transición.")
            return
        if requested:
            overlap = span.overlap
            time = f"{overlap / self.edit.fps:.3f}".replace(".", ",")
            self.actual.setText(f"Duración aplicada: {time} s" if overlap else "Los recortes son demasiado breves para la transición.")
        else:
            self.actual.clear()

    def _draft(self):
        effect = self.effect.currentData() or ""
        look = ClipLook(self.brightness.value(), self.contrast.value(), self.saturation.value(),
                        effect=effect, effect_intensity=self.effect_intensity.value() if effect else 50)
        transform = ClipTransform(self.rotation.currentData(), self.flip_horizontal.isChecked(),
                                  self.flip_vertical.isChecked(), crop_left=self.crop_left.value(),
                                  crop_top=self.crop_top.value(), crop_right=self.crop_right.value(),
                                  crop_bottom=self.crop_bottom.value(), fit_mode=self.fit_mode.currentData(),
                                  scale=self.scale.value(), offset_x=self.offset_x.value(), offset_y=self.offset_y.value(),
                                  opacity=self.opacity.value())
        transition = self._requested() if self.transition.isEnabled() else self.clip.transition
        return replace(self.clip, look=look, transform=transform, transition=transition, speed=self.speed.currentData())

    def _refresh_preview(self, *_):
        if self.closing is not None:
            return
        clips = (*self.clips[:self.index], self._draft(), *self.clips[self.index + 1:])
        draft = replace(self.edit.with_clips(clips), edge=PREVIEW_EDGE)
        self.validation.hide()
        if clips[self.index].duration < 1 / draft.fps - 1e-9:
            self.preview.stop()
            self.preview.update()
            self.validation.setText("El clip debe durar al menos un fotograma del montaje.")
            self.validation.show()
            return
        span = draft.spans[self.index]
        incoming = draft.spans[self.index - 1].overlap if self.index else 0
        first = span.start + incoming
        last = span.start + span.frames - span.overlap - 1
        frame = round(self.position * draft.fps)
        if not first <= frame <= last:
            frame = (first + last) // 2 if first <= last else span.start + span.frames // 2
        self.preview.show_scene(self.tools, draft, frame / draft.fps, None)

    def accept(self):
        candidate = self._draft()
        clips = (*self.clips[:self.index], candidate, *self.clips[self.index + 1:])
        try:
            self.edit.with_clips(clips).validate(project=True)
        except MediaError as error:
            self.validation.setText(str(error))
            self.validation.show()
            return
        self.clip = candidate
        super().accept()

    def done(self, result):
        if self.preview is not None:
            self.preview.stop()
            if self.preview.jobs.cancel is not None:
                self.closing = result
                self.setEnabled(False)
                return
        super().done(result)

    def _preview_idle(self):
        if self.closing is not None:
            super().done(self.closing)
