"""Previsualización y aplicación de actualizaciones locales verificadas."""

import sys
from pathlib import Path

from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import (QDialog, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout)

from ..component_catalog import format_bytes
from ..local_updates import activate_local_update, plan_local_update
from ..media import Cancelled
from .jobs import Jobs


class UpdateDialog(QDialog):
    updated = Signal(str)

    def __init__(self, parent, *, target=None, data_root=None):
        super().__init__(parent)
        self.setWindowTitle("Actualización local")
        self.resize(760, 590)
        self.data_root = data_root
        self.jobs = Jobs(self)
        self.jobs.finished.connect(self._finished)
        self.plan = None
        self.job_kind = None
        self.closing = False
        default_target = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else (
            Path(__file__).resolve().parents[2])
        layout = QVBoxLayout(self)
        intro = QLabel("Revisa un paquete local antes de aplicarlo. Se muestran la versión anterior y la nueva, "
                       "los cambios, el espacio necesario y el plan de recuperación. La carpeta portable y la "
                       "instalación instalada mantienen rutas de datos separadas.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        grid = QGridLayout()
        grid.addWidget(QLabel("Paquete"), 0, 0)
        self.package_edit = QLineEdit()
        self.package_edit.setReadOnly(True)
        self.package_edit.setPlaceholderText("Carpeta con actualizacion-mvs.json")
        grid.addWidget(self.package_edit, 0, 1)
        self.package_button = QPushButton("Elegir paquete…")
        self.package_button.setAutoDefault(False)
        self.package_button.clicked.connect(self._choose_package)
        grid.addWidget(self.package_button, 0, 2)
        grid.addWidget(QLabel("Destino"), 1, 0)
        self.target_edit = QLineEdit(str(target or default_target))
        self.target_edit.setReadOnly(True)
        grid.addWidget(self.target_edit, 1, 1)
        self.target_button = QPushButton("Elegir destino…")
        self.target_button.setAutoDefault(False)
        self.target_button.clicked.connect(self._choose_target)
        grid.addWidget(self.target_button, 1, 2)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        plan_label = QLabel("Plan de actualización")
        plan_label.setObjectName("heading")
        layout.addWidget(plan_label)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setAccessibleName("Plan de actualización local")
        self.preview.setPlaceholderText("Elige un paquete y revisa la actualización antes de aplicarla.")
        layout.addWidget(self.preview, 1)
        self.status = QLabel("Sin actualización seleccionada.")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.jobs.progress.connect(self.progress.setValue)
        layout.addWidget(self.progress)
        actions = QHBoxLayout()
        self.plan_button = QPushButton("Revisar actualización")
        self.plan_button.setAutoDefault(False)
        self.plan_button.clicked.connect(self._plan)
        actions.addWidget(self.plan_button)
        self.cancel_button = QPushButton("Cancelar operación")
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(self._cancel)
        actions.addWidget(self.cancel_button)
        actions.addStretch()
        self.apply_button = QPushButton("Aplicar actualización…")
        self.apply_button.setAutoDefault(False)
        self.apply_button.clicked.connect(self._apply)
        actions.addWidget(self.apply_button)
        self.close_button = QPushButton("Cerrar")
        self.close_button.setAutoDefault(False)
        self.close_button.clicked.connect(self.reject)
        actions.addWidget(self.close_button)
        layout.addLayout(actions)
        self._set_busy()

    def _set_busy(self):
        busy = self.jobs.cancel is not None
        self.package_button.setEnabled(not busy)
        self.target_button.setEnabled(not busy)
        self.plan_button.setEnabled(not busy and bool(self.package_edit.text().strip())
                                    and bool(self.target_edit.text().strip()))
        self.apply_button.setEnabled(not busy and self.plan is not None)
        self.cancel_button.setVisible(busy)
        self.cancel_button.setEnabled(busy and not self.jobs.cancel.is_set())
        self.close_button.setEnabled(True)

    def _plan_summary(self, plan):
        lines = [
            f"Tipo: {plan.kind}",
            f"Versión anterior: {plan.previous_version}",
            f"Versión nueva: {plan.new_version}",
            f"Modo de destino: {plan.target_mode} · modo del paquete: {plan.mode}",
            "",
            "Cambios:",
            *(f"· {change}" for change in plan.changes),
            "",
            f"Archivos nuevos: {len(plan.files)} · {format_bytes(plan.total_bytes)}",
            f"Respaldo de versión y configuración: {format_bytes(plan.backup_bytes + plan.settings_bytes)}",
            f"Espacio requerido: {format_bytes(plan.required_bytes)} · libre: {format_bytes(plan.free_bytes)}",
            "",
            "Plan de recuperación:",
            *(f"· {step}" for step in plan.recovery),
        ]
        return "\n".join(lines)

    def _choose_package(self):
        folder = QFileDialog.getExistingDirectory(self, "Carpeta del paquete de actualización",
                                                  str(Path(self.package_edit.text()).parent
                                                      if self.package_edit.text().strip() else ""))
        if folder:
            self.package_edit.setText(folder)
            self.plan = None
            self.preview.clear()
            self.status.setText("Revisa la actualización para ver versiones, cambios y recuperación.")
            self._set_busy()

    def _choose_target(self):
        folder = QFileDialog.getExistingDirectory(self, "Carpeta de la copia que quieres actualizar",
                                                  self.target_edit.text().strip())
        if folder:
            self.target_edit.setText(folder)
            self.plan = None
            self.preview.clear()
            self.status.setText("Revisa la actualización para ver versiones, cambios y recuperación.")
            self._set_busy()

    def _plan(self):
        package = self.package_edit.text().strip()
        target = self.target_edit.text().strip()
        if not package or not target or self.jobs.cancel is not None:
            return
        self.job_kind = "plan"
        self.status.setText("Revisando compatibilidad, archivos y espacio…")
        self.progress.setValue(0)
        self.jobs.start(lambda cancel, progress: plan_local_update(
            package, target, data_root=self.data_root, cancel=cancel, progress=progress), phase="Revisar actualización")
        self._set_busy()

    def _apply(self):
        if self.plan is None or self.jobs.cancel is not None:
            return
        plan = self.plan
        answer = QMessageBox.question(
            self, "Aplicar actualización local",
            f"¿Actualizar de la versión {plan.previous_version} a la {plan.new_version}?\n\n"
            f"Espacio requerido: {format_bytes(plan.required_bytes)}\n"
            f"Se guardará un respaldo recuperable en {plan.workspace / 'backups'}.\n"
            "Si la verificación posterior falla, se restaurará automáticamente la versión anterior. "
            "Si actualizas esta misma copia, ciérrala antes de continuar.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.job_kind = "apply"
        self.status.setText("Aplicando y verificando la actualización…")
        self.progress.setValue(0)
        self.jobs.start(lambda cancel, progress: activate_local_update(
            plan, cancel=cancel, progress=progress), phase="Aplicar actualización")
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
            QMessageBox.warning(self, "Actualización local", str(error))
            return
        if kind == "plan":
            self.plan = result
            self.preview.setPlainText(self._plan_summary(result))
            self.status.setText("Actualización revisada y compatible. Puedes aplicarla con confirmación.")
        elif kind == "apply":
            self.plan = None
            self.progress.setValue(100)
            self.preview.clear()
            self.status.setText(f"Actualización completada: {result.previous_version} → {result.new_version}. "
                                f"Respaldo recuperable en {result.backup_directory}")
            self.updated.emit(result.new_version)
            QMessageBox.information(
                self, "Actualización completada",
                f"Se actualizó de {result.previous_version} a {result.new_version}.\n"
                f"Respaldo recuperable: {result.backup_directory}\n"
                "Reinicia la aplicación para usar la nueva versión.")
        self._set_busy()
