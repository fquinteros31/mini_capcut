from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import math

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout,
                               QLabel, QProgressBar, QPushButton, QSpinBox, QVBoxLayout)

from ..ai_runtime import MODES, preview_background
from ..matte_settings import DEFAULT_MATTE_SETTINGS, MATTE_SAMPLE_SECONDS, MAX_STABILIZATION, MatteSettings
from ..media import Cancelled
from ..overlay_geometry import overlay_at
from ..render import Overlay
from .dialogs import apply_buttons
from .jobs import Jobs
from .matte_review_dialog import MatteReviewDialog


class MatteSettingsDialog(QDialog):
    def __init__(self, parent, tools, media, destination=None):
        super().__init__(parent)
        self.setWindowTitle("Quitar fondo de una persona")
        self.tools, self.media, self.destination = tools, media, destination
        self.jobs = Jobs(self, discard_cancelled=True)
        self.jobs.finished.connect(self._finished)
        self.temporary = self.closing = None
        self.sample_start = 0

        layout = QVBoxLayout(self)
        intro = QLabel("La iluminación y el movimiento influyen en el recorte.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.mode = QComboBox()
        self.mode.addItems(tuple(MODES))
        self.mode.setCurrentText("Equilibrado")
        form.addRow("Modo de salida", self.mode)
        self.edge_smoothing = QSpinBox()
        self.edge_smoothing.setRange(0, 100)
        self.edge_smoothing.setSuffix(" %")
        self.edge_smoothing.setToolTip("Suaviza la transición entre el fondo y el borde del recorte.")
        form.addRow("Suavizado de bordes", self.edge_smoothing)
        self.stabilization = QSpinBox()
        self.stabilization.setRange(0, MAX_STABILIZATION)
        self.stabilization.setSuffix(" %")
        self.stabilization.setToolTip("Reduce las variaciones entre fotogramas.")
        form.addRow("Estabilización temporal", self.stabilization)
        self.start = QDoubleSpinBox()
        self.start.setDecimals(3)
        self.start.setSuffix(" s")
        self.start.setSingleStep(0.5)
        last = max(0, self.media.duration - 1 / max(1, self.media.fps or 30))
        self.start.setRange(0, math.floor(last * 1000) / 1000)
        self.start.setEnabled(self.start.maximum() > 0)
        form.addRow("Inicio de la prueba", self.start)
        layout.addLayout(form)
        controls = QHBoxLayout()
        self.reset = QPushButton("Restablecer ajustes")
        self.reset.clicked.connect(self._defaults)
        self.preview = QPushButton(f"Probar hasta {MATTE_SAMPLE_SECONDS} s")
        self.preview.clicked.connect(self._preview)
        for button in (self.reset, self.preview):
            button.setAutoDefault(False)
            controls.addWidget(button)
        layout.addLayout(controls)
        self.progress = QProgressBar()
        self.progress.hide()
        self.jobs.progress.connect(self.progress.setValue)
        layout.addWidget(self.progress)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        buttons = apply_buttons(self)
        self.confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm.setText("Procesar video completo")
        layout.addWidget(buttons)
        self._defaults()

    def settings(self):
        return MatteSettings(self.edge_smoothing.value(), self.stabilization.value())

    def _defaults(self):
        self.edge_smoothing.setValue(DEFAULT_MATTE_SETTINGS.edge_smoothing)
        self.stabilization.setValue(DEFAULT_MATTE_SETTINGS.stabilization)

    def _busy(self, active):
        for widget in (self.mode, self.edge_smoothing, self.stabilization, self.reset, self.confirm):
            widget.setEnabled(not active)
        self.start.setEnabled(not active and self.start.maximum() > 0)
        self.preview.setText("Cancelar prueba" if active else f"Probar hasta {MATTE_SAMPLE_SECONDS} s")
        self.progress.setVisible(active)

    def _preview(self):
        if self.jobs.cancel is not None:
            self.jobs.cancel.set()
            return
        try:
            self.temporary = TemporaryDirectory(prefix="mvs-prueba-recorte-")
        except OSError as error:
            self.status.setText(str(error))
            return
        target = Path(self.temporary.name) / "recorte.webm"
        self.sample_start = self.start.value()
        tools, media = self.tools, self.media
        mode, settings, start = self.mode.currentText(), self.settings(), self.sample_start
        self.status.setText("Procesando prueba corta…")
        self.progress.setValue(0)
        self.jobs.start(lambda cancel, progress: preview_background(tools, media, mode, settings, start, target,
                                                                    cancel, progress))
        self._busy(True)

    def _finished(self, matte, error):
        try:
            if self.closing is not None:
                return
            self._busy(False)
            if error is not None:
                self.status.setText("Prueba cancelada." if isinstance(error, Cancelled) else str(error))
                return
            self.status.clear()
            composition = None
            if self.destination is not None:
                edit, position = self.destination
                full = overlay_at(Overlay(self.media, 0, self.media.duration), position, edit.duration, edit.fps)
                trial = replace(full, media=matte, start=full.start + self.sample_start, duration=matte.duration)
                composition = edit, trial
            dialog = MatteReviewDialog(self, self.tools, self.media, matte, composition, sample_start=self.sample_start)
            dialog.exec()
            dialog.deleteLater()
        finally:
            self.temporary.cleanup()
            self.temporary = None
            if self.closing is not None:
                super().done(self.closing)

    def done(self, result):
        if self.closing is not None:
            return
        if self.jobs.cancel is not None:
            self.closing = result
            self.jobs.cancel.set()
            self.setEnabled(False)
            return
        super().done(result)
