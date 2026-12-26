from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QVBoxLayout

from ..audio_tracks import audio_track_name
from ..overlay_geometry import overlay_span
from ..subtitles import format_time
from .dialogs import apply_buttons
from .remove_interval import interval_fields


def audio_export_sources(edit):
    """Opciones (valor, etiqueta, explicación) para el WAV del montaje."""
    options = []
    has_primary = any(clip.media.has_audio for clip in edit.clips)
    has_layers = any(layer.media.has_audio and overlay_span(layer, edit.duration) > 0 for layer in edit.overlays)
    tracks = [index for index, track in enumerate(edit.audio_tracks)
              if any(part.media.has_audio for part in track.clips)]
    if has_primary or has_layers or tracks:
        options.append(("mix", "Mezcla completa",
                        "Incluye el volumen de los clips, los fundidos, los silencios de pista, el audio de las "
                        "capas, las velocidades, la reducción de ruido y el limitador; también aplica la normalización "
                        "de mezcla cuando está activa."))
    if has_primary:
        options.append((None, "Video principal",
                        "Incluye el volumen de los clips principales y la reducción de ruido del montaje cuando está "
                        "activa. No incluye capas, pistas adicionales ni la normalización de mezcla."))
    for index in tracks:
        track = edit.audio_tracks[index]
        description = ("Incluye el volumen, el silencio, los fundidos y la reducción de ruido de esta pista cuando "
                       "está activa. No incluye el video principal, otras pistas ni la normalización de mezcla.")
        if track.muted or not track.volume:
            description += " La pista está silenciada: el WAV tendrá silencio."
        options.append((index, f"Pista {index + 1} · {audio_track_name(track, index)}", description))
    return options


class ExportAudioDialog(QDialog):
    def __init__(self, parent, edit, position=0, markers=()):
        super().__init__(parent)
        self.edit = edit
        self.setWindowTitle("Exportar audio WAV")
        self.resize(540, 330)
        layout = QVBoxLayout(self)
        guide = QLabel("Se guardará un WAV estéreo de 48 kHz. Elige la fuente y el intervalo del montaje.")
        guide.setWordWrap(True)
        layout.addWidget(guide)
        form = QFormLayout()
        self.source = QComboBox()
        self.source.setAccessibleName("Fuente del audio a exportar")
        for value, label, _ in audio_export_sources(edit):
            self.source.addItem(label, value)
        form.addRow("Fuente", self.source)
        layout.addLayout(form)
        self.explanation = QLabel()
        self.explanation.setWordWrap(True)
        self.explanation.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.explanation)
        times, self.first, self.last, self.range_controls = interval_fields(edit.duration, position, markers)
        self.first.setValue(0)
        self.last.setValue(edit.duration)
        layout.addLayout(times)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.summary)
        buttons = apply_buttons(self)
        self.confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm.setText("Exportar WAV")
        layout.addWidget(buttons)
        self.source.currentIndexChanged.connect(self._refresh)
        self.first.valueChanged.connect(self._refresh)
        self.last.valueChanged.connect(self._refresh)
        self.valid = False
        self._refresh()

    @property
    def source_value(self):
        return self.source.currentData()

    def fragment(self):
        return self.first.value(), self.last.value()

    def _refresh(self, *_):
        options = {value: description for value, _, description in audio_export_sources(self.edit)}
        description = options.get(self.source_value)
        self.explanation.setText(description or "El montaje no tiene audio para exportar.")
        start, end = self.first.value(), self.last.value()
        valid = (description is not None and 0 <= start < end <= self.edit.duration)
        self.valid = valid
        if description is None:
            self.summary.setText("Añade un video con sonido o una pista de audio al montaje.")
        elif not valid:
            self.summary.setText("Elige un intervalo dentro del montaje con al menos un instante de audio.")
        else:
            self.summary.setText(f"Desde {format_time(start)} hasta {format_time(end)} · duración "
                                 f"{format_time(end - start)}. Se incluirán los ajustes indicados arriba.")
        self.confirm.setEnabled(valid)

    def accept(self):
        self.first.interpretText()
        self.last.interpretText()
        self._refresh()
        if self.valid:
            super().accept()
