from dataclasses import replace

from PySide6.QtWidgets import QDialog, QFormLayout, QLabel, QPushButton

from ..sequence import TRANSITIONS, ClipLook, Transition, montage
from .dialogs import apply_buttons
from .inspector import options, percent, seconds


class ClipDialog(QDialog):
    def __init__(self, parent, clips, index, fps):
        super().__init__(parent)
        self.clips, self.index, self.fps = clips, index, fps
        self.clip = clips[index]
        self.setWindowTitle(f"Ajustes de clip · {self.clip.media.path.name}")
        self.setMinimumWidth(385)
        form = QFormLayout(self)
        self.brightness = percent(self.clip.look.brightness, -50, 50)
        self.contrast = percent(self.clip.look.contrast, 25, 200)
        self.saturation = percent(self.clip.look.saturation, 0, 200)
        for label, field in (("Brillo", self.brightness), ("Contraste", self.contrast), ("Saturación", self.saturation)):
            form.addRow(label, field)
        reset = QPushButton("Restablecer imagen")
        reset.clicked.connect(self._reset)
        form.addRow(reset)
        self.transition = options([(None, "Corte directo"), *TRANSITIONS.items()])
        stored = self.clip.transition
        self.transition.setCurrentIndex(self.transition.findData(stored.kind if stored else None))
        self.duration = seconds(stored.seconds if stored else 0.35)
        self.duration.setRange(0.05, 3)
        self.actual = QLabel()
        self.transition.currentIndexChanged.connect(self._update_duration)
        self.duration.valueChanged.connect(self._update_duration)
        form.addRow("Transición al siguiente clip", self.transition)
        form.addRow("Duración solicitada", self.duration)
        form.addRow(self.actual)
        form.addRow(apply_buttons(self))
        self._update_duration()

    def _reset(self):
        self.brightness.setValue(0)
        self.contrast.setValue(100)
        self.saturation.setValue(100)

    def _requested(self):
        kind = self.transition.currentData()
        return Transition(kind, self.duration.value()) if kind else None

    def _update_duration(self, *_):
        requested = self._requested()
        has_next = self.index + 1 < len(self.clips)
        self.transition.setEnabled(has_next or requested is not None)
        self.duration.setEnabled(has_next and requested is not None)
        if not has_next:
            self.actual.setText("Añade un clip después de este para aplicar una transición.")
            return
        candidate = replace(self.clip, transition=requested)
        clips = (*self.clips[:self.index], candidate, *self.clips[self.index + 1:])
        if requested:
            overlap = montage(clips, self.fps)[self.index].overlap
            time = f"{overlap / self.fps:.3f}".replace(".", ",")
            self.actual.setText(f"Duración aplicada: {time} s" if overlap else "Los recortes son demasiado breves para la transición.")
        else:
            self.actual.clear()

    def accept(self):
        look = ClipLook(self.brightness.value(), self.contrast.value(), self.saturation.value())
        transition = self._requested() if self.transition.isEnabled() else self.clip.transition
        self.clip = replace(self.clip, look=look, transition=transition)
        super().accept()
