import os
import shutil
from fractions import Fraction
from pathlib import Path

from PySide6.QtCore import QLocale, Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QLabel,
                               QLineEdit, QPushButton, QVBoxLayout)

from ..edit_settings import EXPORT_FRAME_RATES
from ..media import MediaError
from ..png_sequence import default_rate, estimate_sequence
from ..project_copy import project_folder
from .dialogs import apply_buttons


class PngSequenceDialog(QDialog):
    def __init__(self, parent, media):
        super().__init__(parent)
        self.media = media
        self.directory = None
        self.setWindowTitle("Exportar secuencia PNG con alfa")
        self.resize(510, 300)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit("Secuencia PNG")
        self.name.setMaxLength(100)
        form.addRow("Nombre de la carpeta nueva", self.name)
        self.fps = QComboBox()
        rate = default_rate(media)
        name = f"Del video ({float(rate):.3f} FPS)" if media.fps > 0 else "30 FPS"
        self.fps.addItem(name, rate)
        for value in EXPORT_FRAME_RATES:
            if value != rate:
                self.fps.addItem(f"{value} FPS", Fraction(value))
        form.addRow("Fotogramas por segundo", self.fps)
        self.audio = QCheckBox("Incluir audio en un WAV separado")
        self.audio.setChecked(media.has_audio)
        self.audio.setVisible(media.has_audio)
        form.addRow(self.audio)
        choose = QPushButton("Elegir destino…")
        choose.setAutoDefault(False)
        choose.clicked.connect(self._choose)
        form.addRow(choose)
        layout.addLayout(form)
        self.summary = QLabel()
        self.status = QLabel()
        for label in (self.summary, self.status):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            layout.addWidget(label)
        buttons = apply_buttons(self)
        self.confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm.setText("Exportar secuencia")
        layout.addWidget(buttons)
        self.name.textChanged.connect(self._refresh)
        self.fps.currentIndexChanged.connect(self._refresh)
        self.audio.toggled.connect(self._refresh)
        self._refresh()

    def _choose(self):
        value = QFileDialog.getExistingDirectory(self, "Guardar la carpeta de la secuencia en",
                                                 str(self.directory or ""))
        if value:
            self.directory = Path(value)
            self._refresh()

    def _refresh(self, *_):
        frames, size = estimate_sequence(self.media, self.fps.currentData(), self.audio.isChecked())
        measure = QLocale().formattedDataSize
        self.summary.setText(f"Aproximadamente {frames} fotogramas de {self.media.width} × {self.media.height}. "
                             f"Estimación antes de comprimir los PNG {measure(size)}.")
        self.confirm.setEnabled(False)
        if self.directory is None:
            self.status.setText("Elige dónde crear la carpeta de la secuencia.")
            return
        try:
            target = project_folder(self.directory, self.name.text())
            if os.path.lexists(target):
                raise MediaError("Ya existe una carpeta o archivo con ese nombre.")
            free = shutil.disk_usage(self.directory).free
        except (MediaError, OSError) as error:
            self.status.setText(str(error))
            return
        warning = "\nEl espacio libre es menor que la estimación." if free < size else ""
        self.status.setText(f"{target}\nEspacio libre {measure(free)}.{warning}")
        self.confirm.setEnabled(True)
