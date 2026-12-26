from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView,
                               QLabel, QPlainTextEdit, QProgressBar, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)

from ..batch import BatchState, export_batch, plan_batch
from ..media import MediaError
from .jobs import Jobs


LABELS = {
    BatchState.PENDING: "Pendiente",
    BatchState.CHECKING: "Revisando",
    BatchState.READY: "Listo para exportar",
    BatchState.EXPORTING: "Exportando",
    BatchState.EXPORTED: "Exportado",
    BatchState.FAILED: "Error",
    BatchState.CANCELLED: "Cancelado",
}


def _state_label(state, detail):
    if state in (BatchState.READY, BatchState.EXPORTING, BatchState.EXPORTED) and detail:
        return f"{LABELS[state]} · avisos"
    return LABELS[state]


class BatchDialog(QDialog):
    row_changed = Signal(int, object, str)

    def __init__(self, parent, tools, encoder):
        super().__init__(parent)
        self.setWindowTitle("Exportar por lotes")
        self.resize(740, 440)
        self.tools, self.encoder = tools, encoder
        self.directory = None
        self.projects = {}
        self.plan = ()
        self.running = ()
        self.jobs = Jobs(self)
        self.jobs.finished.connect(self._finished)
        self.row_changed.connect(self._updated)

        layout = QVBoxLayout(self)
        intro = QLabel("Añade proyectos guardados. Cada MP4 conserva el formato y la edición de su proyecto.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        controls = QHBoxLayout()
        self.add_projects = self._button(controls, "Añadir proyectos…", self._add)
        self.remove_projects = self._button(controls, "Quitar de la lista", self._remove)
        self.choose_directory = self._button(controls, "Elegir destino…", self._choose_directory)
        layout.addLayout(controls)

        self.folder = QLabel("Selecciona una carpeta de destino.")
        self.folder.setTextFormat(Qt.TextFormat.PlainText)
        self.folder.setWordWrap(True)
        layout.addWidget(self.folder)
        self.sample = QCheckBox("Decodificar muestras cortas")
        self.sample.setToolTip("Comprueba hasta 0,3 segundos cerca del inicio que usa cada bloque. "
                               "El muestreo puede pasar por alto daños en otros puntos del archivo.")
        layout.addWidget(self.sample)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(("Proyecto", "MP4", "Estado"))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._controls)
        layout.addWidget(self.table, 1)
        self.detail = QPlainTextEdit()
        self.detail.setAccessibleName("Incidencias del proyecto seleccionado")
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(82)
        layout.addWidget(self.detail)
        self.progress = QProgressBar()
        self.jobs.progress.connect(self.progress.setValue)
        layout.addWidget(self.progress)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        actions = QHBoxLayout()
        self.open_directory = self._button(actions, "Abrir destino", self._open_directory)
        actions.addStretch()
        self.cancel_batch = self._button(actions, "Cancelar lote", self._cancel)
        self.close_batch = self._button(actions, "Cerrar", self.reject)
        self.start_batch = self._button(actions, "Exportar pendientes", self._start)
        self.start_batch.setObjectName("accent")
        layout.addLayout(actions)
        self._controls()

    @staticmethod
    def _button(row, text, handler):
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(handler)
        row.addWidget(button)
        return button

    def _controls(self):
        busy = self.jobs.cancel is not None
        for button in (self.add_projects, self.choose_directory, self.close_batch):
            button.setEnabled(not busy)
        self.remove_projects.setEnabled(not busy and self.table.selectionModel().hasSelection())
        self.open_directory.setEnabled(self.directory is not None)
        self.cancel_batch.setEnabled(busy and not self.jobs.cancel.is_set())
        self.start_batch.setEnabled(not busy and bool(self.plan))
        self.sample.setEnabled(not busy)
        row = self.table.currentRow()
        self.detail.setPlainText(self.table.item(row, 2).toolTip() if row >= 0 else "")

    def _add(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Proyectos Mi Video Studio", "", "Proyectos (*.mvs)")
        for path in paths:
            self.projects.setdefault(Path(path).resolve(), (None, BatchState.PENDING, ""))
        if paths:
            self._refresh()

    def _remove(self):
        paths = tuple(self.projects)
        for index in self.table.selectionModel().selectedRows():
            del self.projects[paths[index.row()]]
        self._refresh()

    def _choose_directory(self):
        selected = QFileDialog.getExistingDirectory(self, "Carpeta de exportación", str(self.directory or Path.home()))
        if selected:
            directory = Path(selected).resolve()
            if directory != self.directory:
                self.directory = directory
                self.projects = dict.fromkeys(self.projects, (None, BatchState.PENDING, ""))
            self._refresh()

    def _open_directory(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.directory)))

    def _refresh(self, *, reset_progress=True):
        if reset_progress:
            self.summary.clear()
            self.progress.setValue(0)
        self.plan = ()
        if self.directory is not None:
            destination = str(self.directory)
            self.folder.setText(destination)
            self.folder.setToolTip(destination)
            try:
                projects = (path for path, (_, state, _) in self.projects.items() if state != BatchState.EXPORTED)
                self.plan = plan_batch(projects, self.directory)
            except (MediaError, OSError) as error:
                self.summary.setText(str(error))
        planned = {entry.project: entry.output for entry in self.plan}
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.projects))
        for index, (path, (output, state, detail)) in enumerate(self.projects.items()):
            if state != BatchState.EXPORTED:
                output = planned.get(path)
            for column, (text, tooltip) in enumerate(((path.name, str(path)),
                    (output.name if output else "", str(output) if output else ""), (_state_label(state, detail), detail))):
                item = QTableWidgetItem(text)
                item.setToolTip(tooltip)
                self.table.setItem(index, column, item)
        self.table.blockSignals(False)
        self._controls()

    def _start(self):
        if not self.start_batch.isEnabled():
            return
        self.running = self.plan
        self.plan = ()
        self.progress.setValue(0)
        self.summary.setText("Revisando los proyectos…")
        entries, sample = self.running, self.sample.isChecked()
        self.jobs.start(lambda cancel, progress:
                        export_batch(self.tools, entries, self.encoder, cancel, progress, self.row_changed.emit,
                                     sample=sample))
        self._controls()

    def _updated(self, index, state, detail):
        entry = self.running[index]
        self.projects[entry.project] = entry.output, state, detail
        row = tuple(self.projects).index(entry.project)
        status = self.table.item(row, 2)
        status.setText(_state_label(state, detail))
        status.setToolTip(detail)
        if self.table.currentRow() == row:
            self.detail.setPlainText(detail)
        if state == BatchState.EXPORTING:
            self.summary.setText(f"Exportando {entry.project.name}…")

    def _cancel(self):
        if self.jobs.cancel is not None:
            self.jobs.cancel.set()
            self.summary.setText("Cancelando lote…")
            self._controls()

    def reject(self):
        if self.jobs.cancel is not None:
            self._cancel()
        else:
            super().reject()

    def _finished(self, states, error):
        self.running = ()
        if error is None:
            done = states.count(BatchState.EXPORTED)
            failed = states.count(BatchState.FAILED)
            cancelled = states.count(BatchState.CANCELLED)
            self.summary.setText(f"{done} exportados · {failed} con error · {cancelled} cancelados")
        else:
            self.summary.setText(str(error))
        self._refresh(reset_progress=False)
