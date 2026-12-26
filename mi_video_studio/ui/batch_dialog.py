from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView,
                               QLabel, QPlainTextEdit, QProgressBar, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)

from ..batch import (DEFAULT_PROFILE_NAME, BatchEntry, BatchRequest, BatchState, export_batch, plan_batch)
from ..edit_settings import EXPORT_ENCODERS, H264Encoder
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
    if state == BatchState.FAILED and detail:
        return f"{LABELS[state]} · {detail.splitlines()[0]}"
    if state in (BatchState.READY, BatchState.EXPORTING, BatchState.EXPORTED) and detail:
        return f"{LABELS[state]} · avisos"
    return LABELS[state]


def _profile_description(name, profile):
    if profile is None:
        return f"{name}: conserva proporción, resolución y FPS del proyecto."
    if profile.custom_width or profile.custom_height:
        size = f"{profile.custom_width} × {profile.custom_height}"
    elif profile.edge:
        size = f"{profile.aspect} · lado corto {profile.edge} px"
    else:
        size = f"{profile.aspect} · tamaño automático"
    encoder = EXPORT_ENCODERS.get(H264Encoder(profile.encoder), profile.encoder) if profile.encoder else "codificador actual"
    return f"{name}: {size}, {profile.fps} FPS, {encoder}."


def _time_label(item):
    if item.state == BatchState.PENDING and item.elapsed == 0:
        return "—"
    return f"{item.elapsed:.1f} s"


@dataclass
class QueuedJob:
    request: BatchRequest
    output: Path | None = None
    state: BatchState = BatchState.PENDING
    detail: str = ""
    progress: int = 0
    elapsed: float = 0.0


class BatchDialog(QDialog):
    row_changed = Signal(int, object, str)
    row_progress = Signal(int, int, float)

    def __init__(self, parent, tools, encoder, profiles=None):
        super().__init__(parent)
        self.setWindowTitle("Exportar por lotes")
        self.resize(920, 500)
        self.tools, self.encoder = tools, encoder
        self.profiles = dict(profiles) if profiles is not None else {DEFAULT_PROFILE_NAME: None}
        if not self.profiles:
            self.profiles = {DEFAULT_PROFILE_NAME: None}
        self.directory = None
        self.queue = []
        self.running = ()
        self.active_items = ()
        self.plan = ()
        self.jobs = Jobs(self)
        self.jobs.finished.connect(self._finished)
        self.row_changed.connect(self._updated)
        self.row_progress.connect(self._progressed)

        layout = QVBoxLayout(self)
        intro = QLabel("Añade proyectos guardados y un perfil por trabajo. Se encolan combinaciones de proyecto y "
                       "perfil sin modificar el archivo .mvs original.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        controls = QHBoxLayout()
        self.add_projects = self._button(controls, "Añadir proyectos…", self._add)
        self.add_profile = self._button(controls, "Añadir perfil a seleccionados", self._add_profile)
        self.remove_projects = self._button(controls, "Quitar de la lista", self._remove)
        self.choose_directory = self._button(controls, "Elegir destino…", self._choose_directory)
        layout.addLayout(controls)

        profile_row = QHBoxLayout()
        profile_row.addWidget(QLabel("Perfil para añadir"))
        self.profile = QComboBox()
        self.profile.setAccessibleName("Perfil para nuevos trabajos")
        for index, (name, profile) in enumerate(self.profiles.items()):
            self.profile.addItem(name, profile)
            self.profile.setItemData(index, _profile_description(name, profile), Qt.ItemDataRole.ToolTipRole)
        self.profile.currentIndexChanged.connect(self._profile_changed)
        self._profile_changed()
        profile_row.addWidget(self.profile, 1)
        layout.addLayout(profile_row)

        self.folder = QLabel("Selecciona una carpeta de destino.")
        self.folder.setTextFormat(Qt.TextFormat.PlainText)
        self.folder.setWordWrap(True)
        layout.addWidget(self.folder)
        self.sample = QCheckBox("Decodificar muestras cortas")
        self.sample.setToolTip("Comprueba hasta 0,3 segundos cerca del inicio que usa cada bloque. "
                               "El muestreo puede pasar por alto daños en otros puntos del archivo.")
        layout.addWidget(self.sample)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(("Proyecto", "Perfil", "MP4", "Progreso", "Tiempo", "Estado / error"))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._controls)
        layout.addWidget(self.table, 1)
        self.detail = QPlainTextEdit()
        self.detail.setAccessibleName("Incidencias del trabajo seleccionado")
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
        self.retry_failed = self._button(actions, "Reintentar fallidos", self._retry)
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

    def _profile_changed(self, *_):
        self.profile.setToolTip(_profile_description(self.profile.currentText(), self.profile.currentData()))

    def enqueue(self, project, profile_name=DEFAULT_PROFILE_NAME, profile=None):
        request = BatchRequest(Path(project).resolve(), profile_name, profile)
        if any(item.request == request for item in self.queue):
            return False
        self.queue.append(QueuedJob(request))
        return True

    def _row_of(self, item):
        return next((index for index, candidate in enumerate(self.queue) if candidate is item), -1)

    def _controls(self):
        busy = self.jobs.cancel is not None
        selected = bool(self.table.selectionModel().selectedRows())
        for button in (self.add_projects, self.choose_directory, self.close_batch):
            button.setEnabled(not busy)
        self.add_profile.setEnabled(not busy and selected)
        self.remove_projects.setEnabled(not busy and selected)
        self.profile.setEnabled(not busy)
        self.open_directory.setEnabled(self.directory is not None)
        self.cancel_batch.setEnabled(busy and not self.jobs.cancel.is_set())
        pending = any(item.state in (BatchState.PENDING, BatchState.READY, BatchState.CANCELLED)
                      and item.output is not None for item in self.queue)
        failed = any(item.state == BatchState.FAILED for item in self.queue)
        self.start_batch.setEnabled(not busy and self.directory is not None and pending)
        self.retry_failed.setEnabled(not busy and self.directory is not None and failed)
        self.sample.setEnabled(not busy)
        row = self.table.currentRow()
        self.detail.setPlainText(self.queue[row].detail if 0 <= row < len(self.queue) else "")

    def _add(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Proyectos Mi Video Studio", "", "Proyectos (*.mvs)")
        if not paths:
            return
        name, profile = self.profile.currentText(), self.profile.currentData()
        changed = False
        for path in paths:
            changed |= self.enqueue(path, name, profile)
        if changed:
            self._replan_missing()
            self._refresh()

    def _add_profile(self):
        rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()})
        if not rows:
            return
        name, profile = self.profile.currentText(), self.profile.currentData()
        changed = False
        for row in rows:
            changed |= self.enqueue(self.queue[row].request.project, name, profile)
        if changed:
            self._replan_missing()
            self._refresh()

    def _remove(self):
        rows = {index.row() for index in self.table.selectionModel().selectedRows()}
        if not rows:
            return
        self.queue = [item for row, item in enumerate(self.queue) if row not in rows]
        self._refresh()

    def _choose_directory(self):
        selected = QFileDialog.getExistingDirectory(self, "Carpeta de exportación", str(self.directory or Path.home()))
        if not selected:
            return
        directory = Path(selected).resolve()
        if directory != self.directory:
            self.directory = directory
            for item in self.queue:
                item.output = None
                item.state = BatchState.PENDING
                item.detail = ""
                item.progress = 0
                item.elapsed = 0.0
        self._replan_missing()
        self._refresh()

    def _replan_missing(self):
        if self.directory is None:
            return
        missing = [item for item in self.queue if item.output is None]
        if not missing:
            return
        reserved = [item.output.name for item in self.queue if item.output is not None]
        try:
            planned = plan_batch([item.request for item in missing], self.directory, reserved=reserved)
        except (MediaError, OSError) as error:
            self.summary.setText(str(error))
            return
        outputs = {entry.request: entry.output for entry in planned}
        for item in missing:
            item.output = outputs.get(item.request)

    def _open_directory(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.directory)))

    def _write_row(self, row):
        item = self.queue[row]
        profile = item.request.profile
        cells = (
            (item.request.project.name, str(item.request.project)),
            (item.request.profile_name, _profile_description(item.request.profile_name, profile)),
            (item.output.name if item.output else "", str(item.output) if item.output else ""),
            (f"{item.progress} %", ""),
            (_time_label(item), ""),
            (_state_label(item.state, item.detail), item.detail),
        )
        for column, (text, tooltip) in enumerate(cells):
            cell = self.table.item(row, column)
            if cell is None:
                cell = QTableWidgetItem()
                self.table.setItem(row, column, cell)
            cell.setText(text)
            cell.setToolTip(tooltip)

    def _refresh(self, *, reset_progress=True):
        if reset_progress:
            self.summary.clear()
            self.progress.setValue(0)
        if self.directory is not None:
            destination = str(self.directory)
            self.folder.setText(destination)
            self.folder.setToolTip(destination)
        else:
            self.folder.setText("Selecciona una carpeta de destino.")
            self.folder.setToolTip("")
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.queue))
        for row in range(len(self.queue)):
            self._write_row(row)
        self.table.blockSignals(False)
        self._controls()

    def _launch(self, items):
        items = tuple(item for item in items if item.output is not None)
        if not items:
            return
        entries = tuple(BatchEntry(item.request.project, item.output, item.request.profile_name,
                                   item.request.profile, item.request.export_options) for item in items)
        self.active_items = items
        self.running = entries
        self.plan = entries
        self.summary.setText("Revisando los proyectos…")
        self.progress.setValue(0)
        self._refresh(reset_progress=False)
        sample = self.sample.isChecked()
        self.jobs.start(lambda cancel, progress: export_batch(
            self.tools, entries, self.encoder, cancel, progress, self.row_changed.emit,
            sample=sample, job_progress=self.row_progress.emit))
        self._controls()

    def _start(self):
        if not self.start_batch.isEnabled():
            return
        items = [item for item in self.queue
                 if item.state in (BatchState.PENDING, BatchState.READY, BatchState.CANCELLED)
                 and item.output is not None]
        for item in items:
            item.state = BatchState.PENDING
            item.detail = ""
            item.progress = 0
            item.elapsed = 0.0
        self._launch(items)

    def _retry(self):
        if not self.retry_failed.isEnabled():
            return
        failed = [item for item in self.queue if item.state == BatchState.FAILED]
        for item in failed:
            item.output = None
            item.state = BatchState.PENDING
            item.detail = ""
            item.progress = 0
            item.elapsed = 0.0
        self._replan_missing()
        runnable = [item for item in failed if item.output is not None]
        if not runnable:
            self._refresh(reset_progress=False)
            return
        self._launch(runnable)

    def _updated(self, index, state, detail):
        if not 0 <= index < len(self.active_items):
            return
        item = self.active_items[index]
        item.state, item.detail = state, detail
        row = self._row_of(item)
        if row < 0:
            return
        self._write_row(row)
        if self.table.currentRow() == row:
            self.detail.setPlainText(detail)
        if state == BatchState.EXPORTING:
            self.summary.setText(f"Exportando {item.request.project.name} · {item.request.profile_name}…")
        elif state == BatchState.EXPORTED:
            remember = getattr(self.parent(), "_remember_export", None) if callable(self.parent) else None
            if callable(remember) and item.output is not None:
                remember(item.output)

    def _progressed(self, index, percent, elapsed):
        if not 0 <= index < len(self.active_items):
            return
        item = self.active_items[index]
        item.progress, item.elapsed = percent, elapsed
        row = self._row_of(item)
        if row >= 0:
            self._write_row(row)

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
        active = self.active_items
        self.active_items = ()
        self.running = ()
        if error is None:
            done = states.count(BatchState.EXPORTED)
            failed = states.count(BatchState.FAILED)
            cancelled = states.count(BatchState.CANCELLED)
            self.summary.setText(f"{done} exportados · {failed} con error · {cancelled} cancelados")
        else:
            for item in active:
                if item.state not in (BatchState.EXPORTED, BatchState.FAILED, BatchState.CANCELLED):
                    item.state = BatchState.FAILED
                    item.detail = str(error)
            self.summary.setText(str(error))
        self._refresh(reset_progress=False)
