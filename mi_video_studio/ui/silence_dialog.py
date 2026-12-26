from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHeaderView, QLabel,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from ..media import Cancelled, MediaError
from ..silence import apply_silence_removals, detect_silences
from ..subtitles import format_time
from .dialogs import apply_buttons
from .inspector import seconds
from .jobs import Jobs


class RemoveSilencesDialog(QDialog):
    def __init__(self, parent, tools, edit):
        super().__init__(parent)
        self.tools, self.edit = tools, edit
        self.intervals = ()
        self.result_edit = None
        self.closing = None
        self.setWindowTitle("Quitar silencios")
        self.resize(660, 500)
        layout = QVBoxLayout(self)
        guide = QLabel("Detecta tramos con poco audio en la mezcla activa. Revisa o excluye las propuestas y "
                       "quita los seleccionados en una sola acción que se puede deshacer.")
        guide.setWordWrap(True)
        layout.addWidget(guide)
        form = QFormLayout()
        self.threshold = QDoubleSpinBox()
        self.threshold.setRange(-80, 0)
        self.threshold.setDecimals(1)
        self.threshold.setSingleStep(2)
        self.threshold.setSuffix(" dB")
        self.threshold.setValue(-45)
        form.addRow("Umbral de silencio", self.threshold)
        self.min_duration = seconds(0.5)
        self.min_duration.setRange(0.05, max(0.05, edit.duration))
        form.addRow("Duración mínima", self.min_duration)
        self.margin = seconds(0.08)
        self.margin.setRange(0, max(0.0, edit.duration))
        self.margin.setToolTip("Tiempo que se conserva a cada lado del silencio para no cortar sílabas.")
        form.addRow("Margen de seguridad", self.margin)
        self.detect_button = QPushButton("Detectar silencios")
        self.detect_button.setAutoDefault(False)
        self.detect_button.clicked.connect(self._detect)
        form.addRow(self.detect_button)
        layout.addLayout(form)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(("Quitar", "Inicio", "Fin", "Duración"))
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.table, 1)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.summary)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        buttons = apply_buttons(self)
        self.apply = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.apply.setText("Quitar silencios")
        self.apply.setEnabled(False)
        layout.addWidget(buttons)
        self.jobs = Jobs(self, discard_cancelled=True)
        self.jobs.finished.connect(self._finished)
        self.threshold.valueChanged.connect(self._parameters_changed)
        self.min_duration.valueChanged.connect(self._parameters_changed)
        self.margin.valueChanged.connect(self._refresh)
        self.table.itemChanged.connect(self._refresh)
        self.status.setText("Configura el umbral, la duración mínima y pulsa Detectar silencios.")

    def _busy(self):
        self.threshold.setEnabled(not self.jobs.cancel)
        self.min_duration.setEnabled(not self.jobs.cancel)
        self.margin.setEnabled(not self.jobs.cancel)
        self.detect_button.setEnabled(not self.jobs.cancel)
        self.table.setEnabled(not self.jobs.cancel)

    def _parameters_changed(self, *_):
        if self.jobs.cancel is not None:
            return
        self.intervals = ()
        with QSignalBlocker(self.table):
            self.table.setRowCount(0)
        self.result_edit = None
        self.apply.setEnabled(False)
        self.summary.clear()
        self.status.setText("Configura los valores y pulsa Detectar silencios.")

    def _detect(self):
        if self.jobs.cancel is not None:
            return
        self.result_edit = None
        self.apply.setEnabled(False)
        self.summary.clear()
        self.intervals = ()
        with QSignalBlocker(self.table):
            self.table.setRowCount(0)
        tools, edit = self.tools, self.edit
        threshold, minimum = self.threshold.value(), self.min_duration.value()
        self.status.setText("Analizando el audio del montaje…")
        self.jobs.start(lambda cancel, _: detect_silences(tools, edit, threshold, minimum, cancel))
        self._busy()

    def _finished(self, result, error):
        if self.closing is not None:
            self.done(self.closing)
            return
        self._busy()
        if isinstance(error, Cancelled):
            self.status.setText("Detección cancelada.")
            return
        if error is not None:
            self.status.setText(str(error))
            return
        self.intervals = tuple(result)
        self._populate()
        if not self.intervals:
            self._refresh()
            self.status.setText("No se encontraron silencios con esos valores.")

    def _populate(self):
        with QSignalBlocker(self.table):
            self.table.setRowCount(len(self.intervals))
            for row, interval in enumerate(self.intervals):
                include = QTableWidgetItem()
                include.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
                include.setCheckState(Qt.CheckState.Checked)
                self.table.setItem(row, 0, include)
                for column, value in enumerate((interval.start, interval.end, interval.duration), 1):
                    self.table.setItem(row, column, QTableWidgetItem(format_time(value)))
        self._refresh()

    def _selected(self):
        selected = []
        for row, interval in enumerate(self.intervals):
            item = self.table.item(row, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                selected.append(interval)
        return selected

    def _refresh(self, *_):
        if not self.intervals:
            self.result_edit = None
            self.apply.setEnabled(False)
            self.summary.setText(f"Margen de seguridad: {format_time(self.margin.value())} a cada lado.")
            return
        selected = self._selected()
        self.summary.setText(
            f"{len(self.intervals)} silencios detectados · {len(selected)} seleccionados. "
            f"Margen de seguridad: {format_time(self.margin.value())} a cada lado. "
            f"Duración original {format_time(self.edit.duration)}.")
        if not selected:
            self.result_edit = None
            self.apply.setEnabled(False)
            self.status.setText("Marca al menos un silencio para quitar.")
            return
        try:
            candidate = apply_silence_removals(self.edit, selected, self.margin.value())
        except (MediaError, ValueError) as error:
            self.result_edit = None
            self.apply.setEnabled(False)
            self.status.setText(str(error))
            return
        self.result_edit = candidate
        self.apply.setEnabled(True)
        self.status.clear()
        self.summary.setText(self.summary.text() +
                             f" Duración resultante: {format_time(candidate.duration)}.")

    def accept(self):
        self.threshold.interpretText()
        self.min_duration.interpretText()
        self.margin.interpretText()
        self._refresh()
        if self.result_edit is not None:
            super().accept()

    def done(self, result):
        if self.jobs.cancel is not None:
            self.closing = result
            self.jobs.cancel.set()
            self.setEnabled(False)
            return
        super().done(result)
