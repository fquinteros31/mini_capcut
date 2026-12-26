from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
                               QProgressBar, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import storage_maintenance
from ..component_catalog import format_bytes
from ..media import Cancelled
from .jobs import Jobs


class StorageDialog(QDialog):
    def __init__(self, parent, settings=None, *, locations=None):
        super().__init__(parent)
        self.setWindowTitle("Espacio y mantenimiento")
        self.resize(980, 610)
        self.settings = settings
        self.locations = locations
        self.locations_used = None
        self.inventory = storage_maintenance.StorageInventory(())
        self.jobs = Jobs(self)
        self.jobs.finished.connect(self._finished)
        self.job_kind = None
        self.closing = False

        layout = QVBoxLayout(self)
        intro = QLabel("Inventario de las raíces administradas. Los proyectos, medios derivados, fondos "
                       "referenciables, recuperaciones, biblioteca y modelos compartidos quedan protegidos. "
                       "No se analizan ni limpian en bloque .cache, .components, build o dist.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.summary = QLabel("Analizando espacio…")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(("Liberar", "Categoría", "Ruta", "Tamaño", "Modificado",
                                              "Protección o aviso"))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.table.itemChanged.connect(self._selection_changed)
        layout.addWidget(self.table, 1)
        self.progress = QProgressBar()
        self.jobs.progress.connect(self.progress.setValue)
        layout.addWidget(self.progress)
        actions = QHBoxLayout()
        self.rescan = QPushButton("Volver a analizar")
        self.rescan.setAutoDefault(False)
        self.rescan.clicked.connect(self._scan)
        actions.addWidget(self.rescan)
        self.select_regenerable = QPushButton("Seleccionar regenerables")
        self.select_regenerable.setAutoDefault(False)
        self.select_regenerable.clicked.connect(self._select_regenerable)
        actions.addWidget(self.select_regenerable)
        self.cancel_job = QPushButton("Cancelar operación")
        self.cancel_job.setAutoDefault(False)
        self.cancel_job.clicked.connect(self._cancel)
        actions.addWidget(self.cancel_job)
        actions.addStretch()
        self.release = QPushButton("Liberar seleccionados…")
        self.release.setAutoDefault(False)
        self.release.clicked.connect(self._release)
        actions.addWidget(self.release)
        self.close_button = QPushButton("Cerrar")
        self.close_button.setAutoDefault(False)
        self.close_button.clicked.connect(self.reject)
        actions.addWidget(self.close_button)
        layout.addLayout(actions)
        self._controls()
        self._scan()

    def _exports(self):
        if self.settings is None:
            return ()
        values = self.settings.value("storage/exports", [], list)
        return tuple(Path(value) for value in values if isinstance(value, str) and value.strip())

    def _scan(self, *, note=""):
        if self.jobs.cancel is not None:
            return
        self.job_kind = "scan"
        self.scan_note = note
        self.summary.setText("Analizando espacio…")
        self.progress.setValue(0)
        locations = self.locations
        if locations is None:
            locations = storage_maintenance.default_locations(self._exports())
        self.locations_used = locations
        self.jobs.start(lambda cancel, progress: storage_maintenance.inventory_storage(
            cancel, progress, locations=locations))
        self._controls()

    def _controls(self):
        busy = self.jobs.cancel is not None
        self.rescan.setEnabled(not busy)
        self.select_regenerable.setEnabled(not busy and bool(self.inventory.removable_items))
        self.release.setEnabled(not busy and bool(self._selected_items()))
        self.close_button.setEnabled(not busy)
        self.cancel_job.setVisible(busy)
        self.cancel_job.setEnabled(busy and not self.jobs.cancel.is_set())

    def _fill_table(self):
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.inventory.items))
        for row, item in enumerate(self.inventory.items):
            check = QTableWidgetItem()
            check.setData(Qt.ItemDataRole.UserRole, str(item.path))
            flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
            if item.removable:
                flags |= Qt.ItemFlag.ItemIsUserCheckable
                check.setCheckState(Qt.CheckState.Unchecked)
                check.setToolTip("Selección independiente" if item.independent else "Elemento regenerable")
            else:
                check.setToolTip(item.protection_reason)
            check.setFlags(flags)
            self.table.setItem(row, 0, check)
            values = (
                (item.label, item.label),
                (str(item.path), str(item.path)),
                (format_bytes(item.size_bytes), f"{item.size_bytes} bytes"),
                (datetime.fromtimestamp(item.modified_ns / 1_000_000_000).strftime("%Y-%m-%d %H:%M:%S")
                 if item.modified_ns else "", ""),
                (item.protection_reason if not item.removable else (item.warning or "Regenerable"),
                 item.protection_reason if not item.removable else (item.warning or item.protection_reason)),
            )
            for column, (text, tooltip) in enumerate(values, 1):
                cell = QTableWidgetItem(text)
                cell.setToolTip(tooltip)
                self.table.setItem(row, column, cell)
        self.table.blockSignals(False)
        self._selection_changed()

    def _selected_items(self):
        selected = []
        for row, item in enumerate(self.inventory.items):
            cell = self.table.item(row, 0)
            if cell is not None and cell.checkState() == Qt.CheckState.Checked:
                selected.append(item)
        return tuple(selected)

    def _selection_changed(self, *_):
        selected = self._selected_items()
        size = sum(item.size_bytes for item in selected)
        protected = sum(1 for item in self.inventory.items if not item.removable)
        note = f"{self.scan_note} · " if getattr(self, "scan_note", "") else ""
        self.summary.setText(f"{note}Total inventariado: {format_bytes(self.inventory.total_bytes)} · "
                             f"Seleccionado: {format_bytes(size)} ({len(selected)} elementos) · "
                             f"Protegidos: {protected}")
        self._controls()

    def _select_regenerable(self):
        self.table.blockSignals(True)
        for row, item in enumerate(self.inventory.items):
            if item.removable and not item.independent:
                self.table.item(row, 0).setCheckState(Qt.CheckState.Checked)
        self.table.blockSignals(False)
        self._selection_changed()

    def _release(self):
        if self.jobs.cancel is not None:
            return
        selected = self._selected_items()
        if not selected:
            return
        total = sum(item.size_bytes for item in selected)
        lines = [f"Se eliminarán {len(selected)} elementos ({format_bytes(total)}):"]
        for item in selected:
            lines.append(f"• [{item.label}] {item.path} · {format_bytes(item.size_bytes)}")
            if item.warning:
                lines.append(f"  Aviso: {item.warning}")
        lines.append("Los elementos protegidos no se modifican. Esta acción no se puede deshacer.")
        answer = QMessageBox.question(self, "Liberar espacio", "\n".join(lines),
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                      QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.job_kind = "cleanup"
        self.summary.setText("Liberando espacio…")
        self.progress.setValue(0)
        locations = self.locations_used
        self.jobs.start(lambda cancel, progress: storage_maintenance.cleanup_selected(
            self.inventory, selected, cancel, progress, locations=locations))
        self._controls()

    def _cancel(self):
        if self.jobs.cancel is not None:
            self.jobs.cancel.set()
            self.summary.setText("Cancelando operación…")
            self._controls()

    def reject(self):
        if self.jobs.cancel is not None:
            self.closing = True
            self._cancel()
        else:
            super().reject()

    def _finished(self, result, error):
        if self.closing:
            super().reject()
            return
        kind = self.job_kind
        self.job_kind = None
        if error is not None:
            self.summary.setText(f"Operación cancelada. {error}" if isinstance(error, Cancelled) else str(error))
            self._controls()
            return
        if kind == "scan":
            self.inventory = result
            self._fill_table()
            self._controls()
            return
        deleted = len(result.deleted)
        skipped = len(result.skipped)
        failed = len(result.failed)
        note = f"{deleted} liberados · {skipped} omitidos · {failed} con error"
        if result.cancelled:
            note += " · cancelado"
        if result.failed:
            note += f" · {result.failed[0][1]}"
        self._scan(note=note)
