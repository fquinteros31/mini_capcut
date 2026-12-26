from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QLabel, QVBoxLayout

from ..sequence import montage
from ..subtitles import format_time
from .dialogs import apply_buttons
from .inspector import options, seconds


class FreezeDialog(QDialog):
    def __init__(self, parent, edit, index, position):
        super().__init__(parent)
        self.edit, self.index, self.clip = edit, index, edit.clips[index]
        self.setWindowTitle("Congelar fotograma")
        self.resize(490, 270)
        layout = QVBoxLayout(self)
        guide = QLabel("El fotograma se extrae del archivo original sin capas ni subtítulos del proyecto y se "
                       "guarda como una imagen derivada.")
        guide.setWordWrap(True)
        layout.addWidget(guide)
        form = QFormLayout()
        self.moment = seconds(self._initial_moment(position))
        maximum = max(self.clip.start, self.clip.end - 0.001)
        self.moment.setRange(self.clip.start, maximum)
        self.duration = seconds(2)
        self.duration.setRange(0.05, 24 * 3600)
        form.addRow("Momento del archivo", self.moment)
        form.addRow("Duración de la imagen", self.duration)
        layout.addLayout(form)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.summary)
        buttons = apply_buttons(self)
        self.confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm.setText("Congelar")
        layout.addWidget(buttons)
        self.moment.valueChanged.connect(self._refresh)
        self.duration.valueChanged.connect(self._refresh)
        self._refresh()

    def _initial_moment(self, position):
        fps = self.edit.fps
        span = montage(self.edit.clips, fps)[self.index]
        elapsed = max(0.0, min(position - span.start / fps, self.clip.duration))
        moment = self.clip.source_time(elapsed)
        return max(self.clip.start, min(max(self.clip.start, self.clip.end - 0.001), moment))

    def _refresh(self, *_):
        note = ("Se insertará una imagen fija después de este clip, con el mismo ajuste de imagen aplicado una sola vez. "
                "La imagen no tendrá sonido; las capas, los subtítulos y las demás pistas conservan sus tiempos y el "
                "video principal se alarga.")
        if self.clip.transition is not None:
            note += " La transición hacia el siguiente clip pasará a la imagen congelada."
        self.summary.setText(f"Fotograma en {format_time(self.moment.value())} · duración "
                             f"{format_time(self.duration.value())}.\n{note}")

    def values(self):
        return self.moment.value(), self.duration.value()


class ReverseDialog(QDialog):
    def __init__(self, parent, clip):
        super().__init__(parent)
        self.clip = clip
        self.setWindowTitle("Invertir clip")
        self.resize(490, 250)
        layout = QVBoxLayout(self)
        guide = QLabel("Se procesará solo el tramo seleccionado del clip en fragmentos con memoria acotada. "
                       "El archivo original no se modifica y el montaje conserva duración, transiciones y ajustes.")
        guide.setWordWrap(True)
        layout.addWidget(guide)
        form = QFormLayout()
        self.audio = options([(True, "Invertir también el audio"), (False, "Silenciar el clip")])
        self.audio.setEnabled(clip.media.has_audio)
        form.addRow("Audio", self.audio)
        layout.addLayout(form)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.summary)
        buttons = apply_buttons(self)
        self.confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm.setText("Invertir clip")
        layout.addWidget(buttons)
        self.audio.currentIndexChanged.connect(self._refresh)
        self._refresh()

    @property
    def reverse_audio(self):
        return bool(self.audio.currentData()) and self.clip.media.has_audio

    def _refresh(self, *_):
        if not self.clip.media.has_audio:
            audio = "Este clip no tiene audio."
        elif self.reverse_audio:
            audio = "El audio del clip también se invertirá y conservará su sincronía."
        else:
            audio = "El clip invertido no tendrá sonido."
        self.summary.setText(f"Tramo del archivo: {format_time(self.clip.start)} a {format_time(self.clip.end)} "
                             f"({format_time(self.clip.source_duration)}). Se añadirá una copia derivada al proyecto. "
                             f"{audio}")
