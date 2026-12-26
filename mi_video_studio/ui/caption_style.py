import json
import math
from dataclasses import replace

from PySide6.QtCore import QSettings, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QColor, QFontDatabase, QPixmap
from PySide6.QtWidgets import (QColorDialog, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QGridLayout, QHBoxLayout, QInputDialog, QLabel, QMessageBox, QPushButton,
                               QScrollArea, QSizePolicy, QSlider, QSpinBox, QVBoxLayout, QWidget)

from ..media import Cancelled
from ..render import caption_frame_time, render_frame
from ..subtitles import (CAPTION_FONTS, MAX_CAPTION_BOUNCE_MS, MAX_CAPTION_BOUNCE_SCALE, MAX_CAPTION_FADE_MS,
                         MAX_CAPTION_SLIDE_MS, MAX_CAPTION_SLIDE_OFFSET, MAX_CAPTION_WRITING_MS, MAX_CAPTION_ZOOM_MS,
                         MIN_CAPTION_ZOOM_SCALE, STYLES, CaptionStyle, caption_intervals, format_time)
from .jobs import Jobs


SETTINGS_KEY = "captions/styles"
PROGRESSIVE_MODE = "Resaltado progresivo"


def saved_styles(settings):
    if settings is None:
        return {}
    try:
        data = json.loads(settings.value(SETTINGS_KEY, "[]", str))
    except (ValueError, TypeError):
        return {}
    result = {}
    for entry in data if isinstance(data, list) else ():
        try:
            style = CaptionStyle(**entry)
        except (ValueError, TypeError):
            continue
        result[style.name.casefold()] = style
    return result


class CaptionStyleDialog(QDialog):
    def __init__(self, parent, tools, edit, cue):
        super().__init__(parent)
        self.setWindowTitle("Estilo de subtítulos")
        self.resize(650, 530)
        self.tools = tools
        self.edit = edit
        self.cue = cue
        self.request = self.running = None
        self.closing = None
        self.picture = QPixmap()
        self.jobs = Jobs(self, discard_cancelled=True)
        self.jobs.finished.connect(self._complete)

        layout = QVBoxLayout(self)
        self.settings = getattr(parent, "style_settings", None)
        self.saved = saved_styles(self.settings)
        self.delay = QTimer(self, singleShot=True, interval=180)
        self.delay.timeout.connect(self._start)
        form = QHBoxLayout()
        self.choice = QComboBox()
        self.choice.setMinimumContentsLength(11)
        self.choice.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.choice.setAccessibleName("Estilo de toda la pista")
        form.addWidget(self.choice, 1)
        self.customize = QPushButton("Personalizar")
        self.customize.setCheckable(True)
        form.addWidget(self.customize)
        self.save_button = QPushButton("Guardar como…")
        self.save_button.setToolTip("Guarda el diseño en este equipo para usarlo en otros proyectos. "
                                    "La altura se ajusta por separado en cada video.")
        self.save_button.setEnabled(self.settings is not None)
        self.save_button.clicked.connect(self._save)
        form.addWidget(self.save_button)
        self.remove_button = QPushButton("Eliminar estilo…")
        self.remove_button.clicked.connect(self._remove)
        form.addWidget(self.remove_button)
        layout.addLayout(form)
        self.panel = QWidget()
        grid = QGridLayout(self.panel)
        grid.setContentsMargins(0, 0, 0, 0)
        self.font_choice = QComboBox()
        self.font_choice.addItems(CAPTION_FONTS)
        self.size_value = QDoubleSpinBox()
        self.size_value.setDecimals(1)
        self.size_value.setRange(2, 15)
        self.size_value.setSingleStep(0.5)
        self.size_value.setSuffix(" %")
        self.size_value.setToolTip("Porcentaje del lado más corto del video.")
        self.outline = QSpinBox()
        self.shadow = QSpinBox()
        for field in (self.outline, self.shadow):
            field.setRange(0, 10)
        self.mode = QComboBox()
        self.mode.addItems(["Frase", "Por palabra", "Resaltado", PROGRESSIVE_MODE])
        self.alignment = QComboBox()
        for text, value in (("Izquierda", "left"), ("Centro", "center"), ("Derecha", "right")):
            self.alignment.addItem(text, value)
        self.text_opacity = QSpinBox()
        self.background_opacity = QSpinBox()
        self.horizontal_position = QSpinBox()
        self.character_spacing = QSpinBox()
        for field in (self.text_opacity, self.background_opacity, self.horizontal_position, self.character_spacing):
            field.setRange(0, 100)
            field.setSuffix(" %")
        self.background_opacity.setSpecialValueText("Sin fondo")
        self.text_opacity.setToolTip("Ajusta la opacidad del texto, el contorno y su sombra.")
        self.horizontal_position.setSpecialValueText("Automática")
        self.horizontal_position.setToolTip("Anclaje desde el borde izquierdo. Cerca de los bordes se reserva espacio para el texto.")
        self.character_spacing.setRange(-10, 30)
        self.character_spacing.setToolTip("Separación adicional entre letras como porcentaje del tamaño de la fuente.")
        self.shadow.setToolTip("La sombra se usa cuando el subtítulo no tiene fondo.")
        self.words_per_line = QSpinBox()
        self.max_lines = QSpinBox()
        self.words_per_group = QSpinBox()
        for field, maximum in ((self.words_per_line, 20), (self.max_lines, 6), (self.words_per_group, 60)):
            field.setRange(0, maximum)
            field.setSpecialValueText("Automático")
        self.max_lines.setToolTip("Divide el texto en grupos con saltos de línea fijos. Ajusta el tamaño si una línea queda ancha.")
        self.letter_case = QComboBox()
        for text, value in (("Original", "original"), ("Mayúsculas", "upper"), ("Minúsculas", "lower")):
            self.letter_case.addItem(text, value)
        self.fade_in_ms = QSpinBox()
        self.fade_out_ms = QSpinBox()
        for field in (self.fade_in_ms, self.fade_out_ms):
            field.setRange(0, MAX_CAPTION_FADE_MS)
            field.setSingleStep(50)
            field.setSuffix(" ms")
            field.setSpecialValueText("Sin efecto")
            field.setToolTip("Los fundidos se acortan en grupos breves para dejar un fotograma a la opacidad del estilo.")
        self.zoom_in_ms = QSpinBox()
        self.zoom_in_ms.setRange(0, MAX_CAPTION_ZOOM_MS)
        self.zoom_in_ms.setSingleStep(50)
        self.zoom_in_ms.setSuffix(" ms")
        self.zoom_in_ms.setSpecialValueText("Sin efecto")
        self.zoom_in_ms.setToolTip("Tiempo que tarda cada grupo en alcanzar el tamaño del estilo.")
        self.zoom_start = QSpinBox()
        self.zoom_start.setRange(MIN_CAPTION_ZOOM_SCALE, 100)
        self.zoom_start.setSuffix(" %")
        self.bounce_in_ms = QSpinBox()
        self.bounce_in_ms.setRange(0, MAX_CAPTION_BOUNCE_MS)
        self.bounce_in_ms.setSingleStep(50)
        self.bounce_in_ms.setSuffix(" ms")
        self.bounce_in_ms.setSpecialValueText("Sin efecto")
        self.bounce_in_ms.setToolTip("Si también hay zoom de entrada, el rebote empieza después del zoom.")
        self.bounce_peak = QSpinBox()
        self.bounce_peak.setRange(100, MAX_CAPTION_BOUNCE_SCALE)
        self.bounce_peak.setSuffix(" %")
        self.slide_in_ms = QSpinBox()
        self.slide_in_ms.setRange(0, MAX_CAPTION_SLIDE_MS)
        self.slide_in_ms.setSingleStep(50)
        self.slide_in_ms.setSuffix(" ms")
        self.slide_in_ms.setSpecialValueText("Sin efecto")
        self.slide_offset = QSpinBox()
        self.slide_offset.setRange(-MAX_CAPTION_SLIDE_OFFSET, MAX_CAPTION_SLIDE_OFFSET)
        self.slide_offset.setSuffix(" %")
        self.slide_offset.setToolTip("Porcentaje de la altura del video. Negativo entra desde arriba y positivo desde abajo.")
        self.type_on_ms = QSpinBox()
        self.type_on_ms.setRange(0, MAX_CAPTION_WRITING_MS)
        self.type_on_ms.setSingleStep(50)
        self.type_on_ms.setSuffix(" ms")
        self.type_on_ms.setSpecialValueText("Sin efecto")
        self.type_on_ms.setToolTip("Tiempo para mostrar todas las letras del grupo. Se acorta si el grupo dura menos.")
        self.colors = {}
        for key in ("color", "border", "highlight", "background_color"):
            button = QPushButton()
            button.clicked.connect(lambda checked=False, key=key: self._choose_color(key))
            self.colors[key] = button
        for i, (label, field) in enumerate((
                ("Fuente", self.font_choice), ("Tamaño", self.size_value),
                ("Texto", self.colors["color"]), ("Contorno", self.colors["border"]),
                ("Grosor", self.outline), ("Sombra", self.shadow),
                ("Mostrar", self.mode), ("Resaltado", self.colors["highlight"]),
                ("Color de fondo", self.colors["background_color"]), ("Opacidad del fondo", self.background_opacity),
                ("Opacidad del texto", self.text_opacity), ("Alineación", self.alignment),
                ("Posición horizontal", self.horizontal_position), ("Espaciado entre letras", self.character_spacing),
                ("Palabras por línea", self.words_per_line), ("Máximo de líneas", self.max_lines),
                ("Palabras por grupo", self.words_per_group), ("Mayúsculas y minúsculas", self.letter_case),
                ("Aparición", self.fade_in_ms), ("Desvanecimiento", self.fade_out_ms),
                ("Zoom de entrada", self.zoom_in_ms), ("Escala inicial del zoom", self.zoom_start),
                ("Rebote de entrada", self.bounce_in_ms), ("Escala máxima del rebote", self.bounce_peak),
                ("Duración del desplazamiento", self.slide_in_ms), ("Desplazamiento vertical inicial", self.slide_offset),
                ("Animación de escritura", self.type_on_ms))):
            row, col = i // 2, (i % 2) * 2
            field.setAccessibleName(label)
            grid.addWidget(QLabel(label), row, col)
            grid.addWidget(field, row, col + 1)
            if isinstance(field, QComboBox):
                field.currentIndexChanged.connect(self._custom_changed)
            elif isinstance(field, (QSpinBox, QDoubleSpinBox)):
                field.valueChanged.connect(self._custom_changed)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.panel)
        scroll.setMinimumHeight(84)
        scroll.setMaximumHeight(min(245, self.panel.sizeHint().height() + 8))
        scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        scroll.hide()
        self.customize.toggled.connect(scroll.setVisible)
        layout.addWidget(scroll)
        self.frame = QLabel()
        self.frame.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.frame.setMinimumSize(180, 95)
        self.frame.setObjectName("canvas")
        self.frame.setAccessibleName("Fotograma con el estilo de subtítulos")
        self.frame.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        layout.addWidget(self.frame, 1)
        self.animation_controls = QWidget()
        animation = QHBoxLayout(self.animation_controls)
        animation.setContentsMargins(0, 0, 0, 0)
        animation.addWidget(QLabel("Fotograma de la animación"))
        self.animation_position = QSlider(Qt.Orientation.Horizontal)
        self.animation_position.setRange(0, 100)
        self.animation_position.setValue(50)
        self.animation_position.setAccessibleName("Fotograma de la animación")
        self.animation_position.valueChanged.connect(lambda: self._refresh(delayed=True))
        animation.addWidget(self.animation_position, 1)
        layout.addWidget(self.animation_controls)
        self.font_notice = QLabel()
        self.font_notice.setWordWrap(True)
        self.font_notice.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.font_notice)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Usar estilo")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.choice.currentIndexChanged.connect(self._select)
        self._populate(edit.style)

    def _populate(self, current):
        with QSignalBlocker(self.choice):
            self.choice.clear()
            for base in STYLES:
                self.choice.addItem(base, base)
            for style in self.saved.values():
                self.choice.addItem(f"Mis estilos · {style.name}", style)
            if isinstance(current, CaptionStyle) and current not in self.saved.values():
                self.choice.addItem(f"Proyecto · {current.name}", current)
            self.choice.setCurrentIndex(next(i for i in range(self.choice.count())
                                             if self.choice.itemData(i) == current))
        self._select()

    def _select(self):
        self.selected_style = self.choice.currentData()
        style = self.selected_style
        self.remove_button.setEnabled(style in self.saved.values())
        if isinstance(style, str):
            style = CaptionStyle.from_base(style)
        self.loading = True
        self.font_choice.setCurrentText(style.font)
        self.size_value.setValue(style.size)
        self.outline.setValue(style.outline)
        self.shadow.setValue(style.shadow)
        mode = style.base if style.base in ("Por palabra", "Resaltado") else "Frase"
        self.mode.setCurrentText(PROGRESSIVE_MODE if style.progressive_highlight else mode)
        self.alignment.setCurrentIndex(self.alignment.findData(style.alignment))
        self.letter_case.setCurrentIndex(self.letter_case.findData(style.letter_case))
        for name in ("background_opacity", "text_opacity", "horizontal_position", "character_spacing",
                     "words_per_line", "max_lines", "words_per_group", "fade_in_ms", "fade_out_ms",
                     "zoom_in_ms", "zoom_start", "bounce_in_ms", "bounce_peak", "slide_in_ms", "slide_offset",
                     "type_on_ms"):
            getattr(self, name).setValue(getattr(style, name))
        for key in self.colors:
            self._set_color(key, getattr(style, key))
        self.loading = False
        self._update_controls()
        self._refresh()

    def _update_controls(self):
        self.colors["highlight"].setEnabled(self.mode.currentText() in ("Resaltado", PROGRESSIVE_MODE))
        self.colors["background_color"].setEnabled(self.background_opacity.value() > 0)
        self.shadow.setEnabled(self.background_opacity.value() == 0)
        progressive = self.cue and self.cue.words and self.mode.currentText() == PROGRESSIVE_MODE
        self.zoom_start.setEnabled(self.zoom_in_ms.value() > 0)
        self.bounce_peak.setEnabled(self.bounce_in_ms.value() > 0)
        self.slide_offset.setEnabled(self.slide_in_ms.value() > 0)
        zoom = self.zoom_in_ms.value() and self.zoom_start.value() < 100
        bounce = self.bounce_in_ms.value() and self.bounce_peak.value() > 100
        slide = self.slide_in_ms.value() and self.slide_offset.value()
        self.animation_controls.setVisible(bool(self.cue and (self.fade_in_ms.value() or self.fade_out_ms.value()
                                                              or progressive or zoom or bounce or slide
                                                              or self.type_on_ms.value())))
        font = self.font_choice.currentText()
        missing = font.casefold() not in {name.casefold() for name in QFontDatabase.families()}
        self.font_notice.setText(f"No se encontró la fuente «{font}». FFmpeg usará una fuente de sustitución "
                                 "en la vista previa y la exportación." if missing else "")
        self.font_notice.setVisible(missing)

    def _set_color(self, key, value):
        button = self.colors[key]
        button.setText(value)
        button.setStyleSheet(f"border-left: 16px solid {value}")

    def _choose_color(self, key):
        color = QColorDialog.getColor(QColor(self.colors[key].text()), self, "Elegir color")
        if color.isValid():
            self._set_color(key, color.name().upper())
            self._custom_changed()

    def _custom_changed(self):
        if self.loading:
            return
        mode = self.mode.currentText()
        self._update_controls()
        previous = self.selected_style
        base = previous.base if isinstance(previous, CaptionStyle) else previous
        if mode != "Frase":
            base = "Resaltado" if mode == PROGRESSIVE_MODE else mode
        elif base in ("Por palabra", "Resaltado"):
            base = "Clásico"
        self.selected_style = CaptionStyle(
            "Personalizado", base, self.font_choice.currentText(), self.size_value.value(),
            self.colors["color"].text(), self.outline.value(), self.shadow.value(),
            self.colors["highlight"].text(), self.colors["border"].text(),
            background_color=self.colors["background_color"].text(), background_opacity=self.background_opacity.value(),
            text_opacity=self.text_opacity.value(), alignment=self.alignment.currentData(),
            horizontal_position=self.horizontal_position.value(), character_spacing=self.character_spacing.value(),
            words_per_line=self.words_per_line.value(), max_lines=self.max_lines.value(),
            words_per_group=self.words_per_group.value(), letter_case=self.letter_case.currentData(),
            fade_in_ms=self.fade_in_ms.value(), fade_out_ms=self.fade_out_ms.value(),
            progressive_highlight=mode == PROGRESSIVE_MODE,
            zoom_in_ms=self.zoom_in_ms.value(), zoom_start=self.zoom_start.value(),
            bounce_in_ms=self.bounce_in_ms.value(), bounce_peak=self.bounce_peak.value(),
            slide_in_ms=self.slide_in_ms.value(), slide_offset=self.slide_offset.value(),
            type_on_ms=self.type_on_ms.value())
        self.remove_button.setEnabled(False)
        with QSignalBlocker(self.choice):
            self.choice.setCurrentIndex(-1)
            self.choice.setPlaceholderText("Personalizado · sin guardar")
        self._refresh(delayed=True)

    def _store(self, saved, current):
        self.settings.setValue(SETTINGS_KEY, json.dumps([s.to_record() for s in saved.values()], ensure_ascii=False))
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            QMessageBox.warning(self, "Mis estilos", "No se pudieron guardar los estilos en este equipo.")
            return
        self.saved = saved
        self._populate(current)

    def _save(self):
        name, ok = QInputDialog.getText(self, "Guardar en Mis estilos", "Nombre del estilo (hasta 32 caracteres)")
        if not ok:
            return
        name = name.strip()
        current = self.selected_style
        if isinstance(current, str):
            current = CaptionStyle.from_base(current)
        try:
            style = replace(current, name=name)
        except ValueError:
            QMessageBox.warning(self, "Mis estilos", "Usa de 1 a 32 caracteres y evita nombres de estilos incluidos.")
            return
        key = name.casefold()
        if key in self.saved and QMessageBox.question(
                self, "Mis estilos", f"¿Reemplazar «{self.saved[key].name}» en tu lista? Los proyectos guardados "
                "conservarán su diseño.") != QMessageBox.StandardButton.Yes:
            return
        self._store(self.saved | {key: style}, style)

    def _remove(self):
        style = self.selected_style
        if style in self.saved.values() and QMessageBox.question(
                self, "Mis estilos", f"¿Eliminar «{style.name}» de tu lista? El diseño seguirá en el proyecto."
                ) == QMessageBox.StandardButton.Yes:
            self._store({k: s for k, s in self.saved.items() if s != style}, style)

    def _refresh(self, delayed=False):
        self.delay.stop()
        self.request = None
        self.picture = QPixmap()
        self.frame.clear()
        if self.jobs.cancel is not None:
            self.jobs.cancel.set()
        if self.tools is None:
            self.status.setText("Configura FFmpeg para ver el estilo sobre el video.")
            return
        if self.cue is None:
            self.status.setText("Selecciona una fila con texto y tiempos válidos para ver el estilo sobre el video.")
            return
        edit = replace(self.edit, style=self.selected_style, cues=(self.cue,))
        end = min(self.cue.end, edit.duration)
        if not self.animation_controls.isHidden():
            first_frame = math.ceil(self.cue.start * edit.fps - 1e-7)
            last_frame = math.ceil(end * edit.fps - 1e-7) - 1
            if first_frame > last_frame:
                self.status.setText("La fila no aparece en un fotograma del video con estos tiempos.")
                return
            frame = round(first_frame + (last_frame - first_frame) * self.animation_position.value() / 100)
            time = frame / edit.fps
        else:
            time = caption_frame_time(edit, (self.cue.start + end) / 2)
            if not any(start <= time < last for start, last in caption_intervals(edit.cues, edit.style)):
                self.status.setText("La fila no aparece en un fotograma del video con estos tiempos.")
                return
        self.request = edit, time
        self.status.setText("Preparando fotograma…")
        if delayed:
            self.delay.start()
        else:
            self._start()

    def _start(self):
        if self.request is None or self.jobs.cancel is not None or self.delay.isActive():
            return
        self.running = self.request
        edit, time = self.running
        tools = self.tools
        self.jobs.start(lambda cancel, _: render_frame(tools, edit, time, cancel))

    def _complete(self, data, error):
        if self.closing is not None:
            super().done(self.closing)
        elif self.request != self.running or isinstance(error, Cancelled):
            self._start()
        elif error:
            self.status.setText(f"No se pudo mostrar el fotograma. {error}")
        elif self.picture.loadFromData(data):
            self._scale_picture()
            edit, time = self.running
            mode = edit.style.base if isinstance(edit.style, CaptionStyle) else edit.style
            message = f"Fotograma del proyecto · {format_time(time)}"
            if mode in ("Por palabra", "Resaltado") and not self.cue.words:
                message += " · Esta fila se verá como frase porque no tiene tiempos por palabra."
            self.status.setText(message)
        else:
            self.status.setText("No se pudo abrir el fotograma.")

    def _scale_picture(self):
        if not self.picture.isNull():
            self.frame.setPixmap(self.picture.scaled(self.frame.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                      Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._scale_picture()

    def done(self, result):
        self.delay.stop()
        if self.jobs.cancel is not None:
            self.closing = result
            self.jobs.cancel.set()
            self.setEnabled(False)
        else:
            super().done(result)
