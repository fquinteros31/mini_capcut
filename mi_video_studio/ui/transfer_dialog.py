"""Traslado sin internet de modelos y preferencias portables."""

from pathlib import Path

from PySide6.QtCore import QSettings, Signal, Qt
from PySide6.QtWidgets import (QDialog, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QMessageBox,
                               QProgressBar, QPushButton, QVBoxLayout)

from ..component_catalog import format_bytes
from ..media import Cancelled, components_root
from ..models import export_models, import_models, plan_model_import
from ..preferences_transfer import (export_preferences, import_preferences, plan_preferences_import)
from .jobs import Jobs


class TransferDialog(QDialog):
    models_changed = Signal()
    preferences_imported = Signal()

    def __init__(self, parent, settings=None):
        super().__init__(parent)
        self.setWindowTitle("Traslado sin internet")
        self.resize(700, 430)
        self.settings = settings or QSettings(str(components_root() / "settings.ini"), QSettings.Format.IniFormat)
        self.jobs = Jobs(self)
        self.jobs.finished.connect(self._finished)
        self.model_plan = None
        self.preferences_plan = None
        self.job_kind = None
        self.closing = False
        self.buttons = []
        layout = QVBoxLayout(self)
        intro = QLabel("Los paquetes se guardan en carpetas o archivos locales separados. Los modelos se "
                       "verifican contra el catálogo confiable antes de copiarlos. Las preferencias excluyen "
                       "rutas personales, recientes y configuración de hardware o codificador de otro equipo.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        models_box = QGroupBox("Modelos de IA")
        model_row = QHBoxLayout(models_box)
        self.export_models_button = self._button(model_row, "Exportar modelos…", self._export_models)
        self.import_models_button = self._button(model_row, "Importar modelos…", self._import_models)
        layout.addWidget(models_box)
        preferences_box = QGroupBox("Preferencias portables")
        preferences_row = QHBoxLayout(preferences_box)
        self.export_preferences_button = self._button(preferences_row, "Exportar preferencias…",
                                                      self._export_preferences)
        self.import_preferences_button = self._button(preferences_row, "Importar preferencias…",
                                                      self._import_preferences)
        layout.addWidget(preferences_box)
        self.status = QLabel("Elige una acción de traslado.")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.jobs.progress.connect(self.progress.setValue)
        layout.addWidget(self.progress)
        actions = QHBoxLayout()
        actions.addStretch()
        self.cancel_button = self._button(actions, "Cancelar operación", self._cancel)
        self.close_button = self._button(actions, "Cerrar", self.reject)
        layout.addLayout(actions)
        self._set_busy()

    def _button(self, row, label, handler):
        button = QPushButton(label)
        button.setAutoDefault(False)
        button.clicked.connect(handler)
        row.addWidget(button)
        self.buttons.append(button)
        return button

    def _set_busy(self):
        busy = self.jobs.cancel is not None
        for button in (self.export_models_button, self.import_models_button,
                       self.export_preferences_button, self.import_preferences_button):
            button.setEnabled(not busy)
        self.cancel_button.setVisible(busy)
        self.cancel_button.setEnabled(busy and not self.jobs.cancel.is_set())
        self.close_button.setEnabled(True)

    def _start(self, kind, label, action, phase):
        if self.jobs.cancel is not None:
            return
        self.job_kind = kind
        self.status.setText(label)
        self.progress.setValue(0)
        self.jobs.start(action, phase=phase)
        self._set_busy()

    def _cancel(self):
        if self.jobs.cancel is not None:
            self.jobs.cancel.set()
            self.status.setText("Cancelando operación…")
            self._set_busy()

    def reject(self):
        if self.jobs.cancel is not None:
            self.closing = True
            self._cancel()
        else:
            super().reject()

    def _export_models(self):
        folder = QFileDialog.getExistingDirectory(self, "Carpeta para exportar los modelos",
                                                  str(components_root().parent))
        if not folder:
            return
        target = Path(folder) / "modelos-mvs"
        if target.exists():
            QMessageBox.warning(self, "Exportar modelos", "Ya existe una carpeta modelos-mvs en ese destino.")
            return
        self._start("export_models", "Exportando modelos verificados…",
                    lambda cancel, progress: export_models(target, cancel=cancel, progress=progress),
                    "Exportar modelos")

    def _import_models(self):
        folder = QFileDialog.getExistingDirectory(self, "Carpeta del paquete de modelos",
                                                  str(components_root().parent))
        if not folder:
            return
        self._start("plan_models", "Revisando el paquete de modelos…",
                    lambda cancel, progress: plan_model_import(folder, cancel=cancel, progress=progress),
                    "Revisar modelos")

    def _export_preferences(self):
        suggested = str(components_root().parent / "preferencias-mvs.json")
        path, _selected = QFileDialog.getSaveFileName(
            self, "Exportar preferencias portables", suggested, "Preferencias Mi Video Studio (*.json)")
        if not path:
            return
        target = Path(path)
        if not target.suffix:
            target = target.with_suffix(".json")
        overwrite = target.exists()
        if overwrite and QMessageBox.question(
                self, "Reemplazar archivo", f"¿Reemplazar {target.name}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self._start("export_preferences", "Exportando preferencias portables…",
                    lambda cancel, progress: export_preferences(
                        self.settings, target, cancel=cancel, progress=progress, overwrite=overwrite),
                    "Exportar preferencias")

    def _import_preferences(self):
        path, _selected = QFileDialog.getOpenFileName(
            self, "Importar preferencias portables", str(components_root().parent),
            "Preferencias Mi Video Studio (*.json);;Todos los archivos (*)")
        if not path:
            return
        self._start("plan_preferences", "Revisando el paquete de preferencias…",
                    lambda cancel, progress: plan_preferences_import(path, cancel=cancel, progress=progress),
                    "Revisar preferencias")

    def _finished(self, result, error):
        kind = self.job_kind
        self.job_kind = None
        if self.closing:
            super().reject()
            return
        if isinstance(error, Cancelled):
            self.status.setText("Operación cancelada.")
            self._set_busy()
            return
        if error is not None:
            self.status.setText(str(error))
            self._set_busy()
            QMessageBox.warning(self, "Traslado sin internet", str(error))
            return
        if kind == "export_models":
            self.status.setText(f"Modelos exportados en {result}")
        elif kind == "plan_models":
            self.model_plan = result
            summary = (f"Modelos en el paquete: {len(result.packages)}\n"
                       f"Para importar: {len(result.install)}\n"
                       f"Ya verificados en este equipo: {len(result.skipped)}\n"
                       f"Tamaño verificado: {format_bytes(result.total_bytes)}")
            if QMessageBox.question(
                    self, "Importar modelos",
                    summary + "\n\nLos modelos dañados o incompletos se reemplazarán de forma recuperable.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
                plan = result
                self._start("import_models", "Importando modelos verificados…",
                            lambda cancel, progress: import_models(plan, cancel=cancel, progress=progress),
                            "Importar modelos")
                return
            self.status.setText("Importación de modelos cancelada por el usuario.")
        elif kind == "import_models":
            self.status.setText(f"Modelos importados: {len(result.installed)} · "
                                f"ya verificados: {len(result.skipped)}")
            self.models_changed.emit()
        elif kind == "export_preferences":
            self.status.setText(f"Preferencias exportadas en {result}")
        elif kind == "plan_preferences":
            self.preferences_plan = result
            keys = "\n".join(f"· {key}" for key in result.keys) or "· Sin claves"
            summary = (f"Se importarán {len(result.keys)} preferencias portables "
                       f"({format_bytes(result.total_bytes)}):\n{keys}\n\n"
                       "Antes se creará una copia verificada de la configuración actual. "
                       "Las rutas personales, recientes y ajustes de hardware locales no se modifican.")
            if QMessageBox.question(
                    self, "Importar preferencias", summary,
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
                plan = result
                self._start("import_preferences", "Importando preferencias portables…",
                            lambda cancel, progress: import_preferences(
                                plan, self.settings, cancel=cancel, progress=progress),
                            "Importar preferencias")
                return
            self.status.setText("Importación de preferencias cancelada por el usuario.")
        elif kind == "import_preferences":
            backup = str(result.backup) if result.backup is not None else "sin archivo previo"
            self.status.setText(f"Preferencias importadas: {len(result.applied)} · Respaldo: {backup}")
            self.preferences_imported.emit()
        self._set_busy()
