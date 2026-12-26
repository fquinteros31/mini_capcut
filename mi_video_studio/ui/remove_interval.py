from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QMenu, QPushButton, QVBoxLayout

from ..media import MediaError
from ..subtitles import format_time
from ..trim import remove_interval
from .inspector import seconds


def interval_fields(duration, position, markers):
    times = QFormLayout()
    position = max(0, min(duration, position))
    first, last = seconds(position), seconds(position)
    controls = [first, last]
    available = tuple(marker for marker in markers if marker.time_ms <= round(duration * 1000))
    for label, field in (("Inicio", first), ("Fin", last)):
        field.setMaximum(round(duration, 3))
        field.setValue(position)
        if not available:
            times.addRow(label, field)
            continue
        row = QHBoxLayout()
        row.addWidget(field, 1)
        choose = QPushButton("Usar marcador")
        controls.append(choose)
        choose.setAutoDefault(False)
        choose.setAccessibleName(f"Usar un marcador para {label.lower()}")
        menu = QMenu(choose)
        for marker in available:
            name = f"{format_time(marker.seconds)} · {marker.label}".replace("&", "&&")
            menu.addAction(name, lambda checked=False, target=field, time=marker.seconds: target.setValue(time))
        choose.setMenu(menu)
        row.addWidget(choose)
        times.addRow(label, row)
    return times, first, last, controls


class IntervalDialog(QDialog):
    def __init__(self, parent, edit, position, markers, *, title, description):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(460, 235)
        self.edit = edit
        layout = QVBoxLayout(self)
        guide = QLabel(description)
        guide.setWordWrap(True)
        layout.addWidget(guide)
        times, self.first, self.last, self.range_controls = interval_fields(edit.duration, position, markers)
        layout.addLayout(times)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)


class RemoveIntervalDialog(IntervalDialog):
    def __init__(self, parent, edit, position, markers=()):
        super().__init__(parent, edit, position, markers, title="Quitar tramo y cerrar el hueco",
                         description="El tramo se quitará de todas las pistas. El contenido posterior se desplazará "
                                     "para cerrar el hueco.")
        self.result_edit = None
        self.cut_start = 0
        self.first.valueChanged.connect(self._review)
        self.last.valueChanged.connect(self._review)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.apply_cut = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.apply_cut.setText("Quitar tramo")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.layout().addWidget(buttons)
        self._review()
        self.last.setFocus()
        self.last.selectAll()

    def _review(self, *_):
        try:
            revised = remove_interval(self.edit, self.first.value(), self.last.value())
        except MediaError as error:
            self.result_edit = None
            self.summary.setText(str(error))
            self.apply_cut.setEnabled(False)
            return
        self.result_edit = revised
        fps = self.edit.fps
        self.cut_start = round(self.first.value() * fps) / fps
        cut_end = round(self.last.value() * fps) / fps
        self.summary.setText(f"Se quitará desde {format_time(self.cut_start)} hasta {format_time(cut_end)}. "
                             f"El montaje quedará en {format_time(revised.duration)}.")
        self.apply_cut.setEnabled(True)

    def accept(self):
        self.first.interpretText()
        self.last.interpretText()
        self._review()
        if self.result_edit is not None:
            super().accept()
