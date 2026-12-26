"""Diagnóstico local y soporte desde el editor."""

from pathlib import Path
from tempfile import NamedTemporaryFile

from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout)

from .. import diagnostics
from ..media import Cancelled
from .jobs import Jobs

SAMPLE_FIELDS = (
    ("speech", "Voz y alineación", "Video con voz (*.mp4 *.mov *.mkv *.webm *.m4v);;Todos los archivos (*)"),
    ("background", "Fondo", "Video (*.mp4 *.mov *.mkv *.webm *.m4v);;Todos los archivos (*)"),
    ("export", "Exportación",
     "Video o imagen (*.mp4 *.mov *.mkv *.webm *.png *.jpg *.jpeg *.webp);;Todos los archivos (*)"),
)


class DiagnosticsDialog(QDialog):
    preferences_reset = Signal(str, str)

    def __init__(self, parent, tools, settings=None, *, samples=None):
        super().__init__(parent)
        self.setWindowTitle("Diagnóstico y soporte")
        self.setMinimumWidth(740)
        self.resize(900, 700)
        self.tools = tools
        self.settings = settings
        self.jobs = Jobs(self)
        self.jobs.progress.connect(self._progress)
        self.jobs.finished.connect(self._finished)
        self.report = None
        self.report_text = ""
        self.job_kind = None
        self.closing = False
        self.sample_edits = {}
        self.sample_choose = {}
        self.sample_clear = {}

        layout = QVBoxLayout(self)
        intro = QLabel("Comprueba el equipo, los componentes y los modelos sin enviar datos a internet. "
                       "El informe se muestra con rutas personales y detalles sensibles ocultos; puedes "
                       "copiarlo o guardarlo, pero nunca se envía automáticamente.")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        samples_box = QGroupBox("Prueba ampliada con muestras autorizadas")
        samples_layout = QVBoxLayout(samples_box)
        sample_hint = QLabel("Elegir un archivo autoriza su lectura local durante esta prueba. No se modifica "
                             "ni se incluye en el informe. Sin muestra, la prueba correspondiente indica «Sin probar».")
        sample_hint.setWordWrap(True)
        samples_layout.addWidget(sample_hint)
        grid = QGridLayout()
        for row, (key, label, media_filter) in enumerate(SAMPLE_FIELDS):
            name = QLabel(label)
            grid.addWidget(name, row, 0)
            field = QLineEdit()
            field.setReadOnly(True)
            field.setPlaceholderText("Sin muestra seleccionada · Sin probar")
            field.setAccessibleName(f"Muestra autorizada para {label}")
            grid.addWidget(field, row, 1)
            choose = QPushButton("Elegir…")
            choose.setAutoDefault(False)
            choose.setAccessibleName(f"Elegir muestra para {label}")
            choose.clicked.connect(lambda _checked=False, item=key: self._choose_sample(item))
            grid.addWidget(choose, row, 2)
            clear = QPushButton("Quitar")
            clear.setAutoDefault(False)
            clear.setAccessibleName(f"Quitar muestra para {label}")
            clear.clicked.connect(lambda _checked=False, item=key: self._clear_sample(item))
            grid.addWidget(clear, row, 3)
            self.sample_edits[key] = field
            self.sample_choose[key] = choose
            self.sample_clear[key] = clear
        grid.setColumnStretch(1, 1)
        samples_layout.addLayout(grid)
        layout.addWidget(samples_box)
        if samples is not None:
            for key, _label, _filter in SAMPLE_FIELDS:
                value = getattr(samples, key, None)
                if value:
                    self.sample_edits[key].setText(str(value))
        self._sample_filters = {key: media_filter for key, _label, media_filter in SAMPLE_FIELDS}
        self._sample_labels = {key: label for key, label, _filter in SAMPLE_FIELDS}

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        layout.addWidget(self.progress)
        report_label = QLabel("Vista previa del informe")
        report_label.setObjectName("heading")
        layout.addWidget(report_label)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setAccessibleName("Informe de diagnóstico")
        self.preview.setPlaceholderText("El informe aparecerá al terminar el diagnóstico.")
        layout.addWidget(self.preview, 1)

        primary = QHBoxLayout()
        self.run_button = QPushButton("Ejecutar diagnóstico")
        self.run_button.setAutoDefault(False)
        self.run_button.clicked.connect(self._run)
        primary.addWidget(self.run_button)
        self.cancel_button = QPushButton("Cancelar diagnóstico")
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(self._cancel)
        primary.addWidget(self.cancel_button)
        primary.addStretch()
        self.copy_button = QPushButton("Copiar informe")
        self.copy_button.setAutoDefault(False)
        self.copy_button.clicked.connect(self.copy_report)
        primary.addWidget(self.copy_button)
        self.save_button = QPushButton("Guardar informe…")
        self.save_button.setAutoDefault(False)
        self.save_button.clicked.connect(self.save_report)
        primary.addWidget(self.save_button)
        self.close_button = QPushButton("Cerrar")
        self.close_button.setAutoDefault(False)
        self.close_button.clicked.connect(self.reject)
        primary.addWidget(self.close_button)
        layout.addLayout(primary)

        support = QHBoxLayout()
        self.reset_button = QPushButton("Restablecer preferencias…")
        self.reset_button.setAutoDefault(False)
        self.reset_button.setToolTip("Guarda primero una copia verificada de settings.ini y pide confirmación.")
        self.reset_button.clicked.connect(self._reset_preferences)
        support.addWidget(self.reset_button)
        support.addStretch()
        support.addWidget(QLabel("El informe no se envía automáticamente."))
        layout.addLayout(support)
        self._set_busy()
        self._run()

    def _set_busy(self):
        busy = self.jobs.cancel is not None
        for control in (*self.sample_edits.values(), *self.sample_choose.values(), *self.sample_clear.values()):
            control.setEnabled(not busy)
        self.run_button.setEnabled(not busy)
        self.cancel_button.setVisible(busy)
        self.cancel_button.setEnabled(busy and not self.jobs.cancel.is_set())
        self.copy_button.setEnabled(not busy and bool(self.report_text))
        self.save_button.setEnabled(not busy and bool(self.report_text))
        self.reset_button.setEnabled(not busy and self.settings is not None)
        self.close_button.setEnabled(True)

    def _current_samples(self):
        values = {}
        for key, edit in self.sample_edits.items():
            text = edit.text().strip()
            values[key] = Path(text) if text else None
        return diagnostics.DiagnosticSamples(**values)

    def _choose_sample(self, key):
        current = self.sample_edits[key].text().strip()
        initial = str(Path(current).parent) if current else ""
        path, _selected = QFileDialog.getOpenFileName(
            self, f"Elegir muestra para {self._sample_labels[key]}", initial, self._sample_filters[key])
        if path:
            self.sample_edits[key].setText(str(Path(path).resolve()))
            self.status.setText("Muestra autorizada para la próxima ejecución del diagnóstico.")

    def _clear_sample(self, key):
        self.sample_edits[key].clear()

    def _progress(self, value):
        self.progress.setValue(value)

    def _run(self):
        if self.jobs.cancel is not None:
            return
        samples = self._current_samples()
        tools = self.tools
        self.job_kind = "diagnostic"
        self.status.setText("Ejecutando diagnóstico local…")
        self.progress.setValue(0)
        self.jobs.start(lambda cancel, progress: diagnostics.run_diagnostics(
            tools, cancel=cancel, progress=progress, samples=samples), phase="diagnóstico")
        self._set_busy()

    def _cancel(self):
        if self.jobs.cancel is not None:
            self.jobs.cancel.set()
            self.status.setText("Cancelando diagnóstico…")
            self._set_busy()

    def reject(self):
        if self.jobs.cancel is not None:
            self.closing = True
            self._cancel()
        else:
            super().reject()

    def _finished(self, result, error):
        self.job_kind = None
        if self.closing:
            super().reject()
            return
        if isinstance(error, Cancelled):
            self.status.setText("Diagnóstico cancelado.")
            self._set_busy()
            return
        if error is not None:
            self.status.setText(f"No se pudo completar el diagnóstico: {error}")
            self._set_busy()
            return
        self.report = result
        self.report_text = result.as_text()
        self.preview.setPlainText(self.report_text)
        self.progress.setValue(100)
        counts = {key: 0 for key in diagnostics.STATUS_LABELS}
        for check in result.checks:
            counts[check.status] = counts.get(check.status, 0) + 1
        self.status.setText(
            f"Diagnóstico completado. Correctos: {counts['ok']} · Avisos: {counts['warn']} · "
            f"Errores: {counts['error']} · Sin probar: {counts['untested']}.")
        self._set_busy()

    def copy_report(self):
        if not self.report_text:
            return
        QApplication.clipboard().setText(self.report_text)
        self.status.setText("Informe copiado al portapapeles.")

    def save_report(self):
        if not self.report_text:
            return
        path, _selected = QFileDialog.getSaveFileName(
            self, "Guardar informe de diagnóstico", "diagnostico-mi-video-studio.txt",
            "Informe de texto (*.txt);;Todos los archivos (*)")
        if not path:
            return
        target = Path(path)
        if not target.suffix:
            target = target.with_suffix(".txt")
        try:
            target = target.resolve()
        except OSError as error:
            QMessageBox.warning(self, "Guardar informe", f"No se pudo guardar el informe. {error}")
            return
        if target.exists():
            answer = QMessageBox.question(
                self, "Reemplazar archivo", f"¿Reemplazar {target.name}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        staging = None
        try:
            with NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=target.parent, delete=False) as file:
                file.write(self.report_text)
                staging = Path(file.name)
            staging.replace(target)
        except OSError as error:
            if staging is not None:
                staging.unlink(missing_ok=True)
            QMessageBox.warning(self, "Guardar informe", f"No se pudo guardar el informe. {error}")
        else:
            self.status.setText(f"Informe guardado como {target.name}.")

    def _reset_preferences(self):
        if self.settings is None or self.jobs.cancel is not None:
            return
        settings_path = Path(self.settings.fileName())
        if not settings_path.is_file():
            QMessageBox.information(self, "Restablecer preferencias",
                                    "No hay preferencias guardadas para restablecer.")
            return
        answer = QMessageBox.question(
            self, "Restablecer preferencias",
            "¿Restablecer las preferencias guardadas?\n\nSe guardará una copia de seguridad verificada en la "
            "carpeta local de respaldos y después se borrarán los ajustes de este equipo. "
            "Esta acción no se puede deshacer.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            backup = diagnostics.reset_preferences(settings_path)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Restablecer preferencias",
                                f"No se restablecieron las preferencias. {error}")
            return
        self.settings.clear()
        self.settings.sync()
        self.preferences_reset.emit(str(settings_path), str(backup))
        QMessageBox.information(
            self, "Preferencias restablecidas",
            f"Se restablecieron las preferencias. Se conserva una copia de seguridad en:\n{backup}")
        self.status.setText("Preferencias restablecidas con respaldo verificado.")
