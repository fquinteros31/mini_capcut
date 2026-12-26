from PySide6.QtCore import QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QSlider,
                               QVBoxLayout, QWidget)

from ..matte_review import comparison_frames
from ..media import Cancelled
from ..subtitles import format_time
from .dialogs import apply_buttons
from .jobs import Jobs


BACKGROUNDS = ("Damero", "Claro", "Oscuro", "Video de destino")


class MatteFrameView(QWidget):
    def __init__(self, name):
        super().__init__()
        self.setMinimumSize(160, 100)
        self.setAccessibleName(name)
        self.image = QImage()
        self.background = "Oscuro"
        tile = QPixmap(24, 24)
        tile.fill(QColor("#dedede"))
        with QPainter(tile) as painter:
            painter.fillRect(12, 0, 12, 12, QColor("#9a9a9a"))
            painter.fillRect(0, 12, 12, 12, QColor("#9a9a9a"))
        self.checker = QBrush(tile)

    def show_frame(self, data, background):
        self.image = QImage.fromData(data) if data else QImage()
        self.background = background
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor("#202128"))
            if self.image.isNull():
                return
            size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            target = QRect(QPoint(), size)
            target.moveCenter(self.rect().center())
            brush = self.checker if self.background == "Damero" else QColor(
                "#f4f4f4" if self.background == "Claro" else "#202128")
            painter.fillRect(target, brush)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(target, self.image)


class MatteReviewDialog(QDialog):
    def __init__(self, parent, tools, original, matte, composition=None, *, sample_start=None):
        super().__init__(parent)
        self.setWindowTitle("Prueba corta del recorte" if sample_start is not None else "Revisar recorte de persona")
        self.resize(850, 415)
        self.tools, self.original, self.matte, self.composition = tools, original, matte, composition
        self.original_start = sample_start or 0
        self.request = self.running = self.loaded = self.frames = self.closing = None
        self.jobs = Jobs(self, discard_cancelled=True)
        self.jobs.finished.connect(self._finished)
        self.timer = QTimer(self, interval=100, singleShot=True)
        self.timer.timeout.connect(self._start)

        layout = QVBoxLayout(self)
        columns = QHBoxLayout()
        self.original_view = MatteFrameView("Fotograma del video original")
        self.matte_view = MatteFrameView("Fotograma del recorte")
        for title, view in (("Original", self.original_view), ("Recorte", self.matte_view)):
            column = QVBoxLayout()
            column.addWidget(QLabel(title))
            column.addWidget(view, 1)
            columns.addLayout(column, 1)
        layout.addLayout(columns, 1)

        controls = QHBoxLayout()
        self.background = QComboBox()
        self.background.setAccessibleName("Fondo del recorte")
        self.background.addItems(BACKGROUNDS if composition is not None else BACKGROUNDS[:-1])
        controls.addWidget(QLabel("Fondo"))
        controls.addWidget(self.background)
        self.seek = QSlider(Qt.Orientation.Horizontal)
        self.seek.setAccessibleName("Posición del recorte")
        step = max(1, round(1000 / (matte.fps or 30)))
        seconds = min(original.duration - self.original_start, matte.duration)
        self.seek.setRange(0, max(0, round(seconds * 1000) - step))
        self.seek.setSingleStep(step)
        controls.addWidget(self.seek, 1)
        self.time = QLabel()
        controls.addWidget(self.time)
        layout.addLayout(controls)

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.confirm = None
        if sample_start is None:
            buttons = apply_buttons(self)
            self.confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
            self.confirm.setText("Añadir recorte")
        else:
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
            buttons.button(QDialogButtonBox.StandardButton.Close).setText("Volver a los ajustes")
            buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.background.currentTextChanged.connect(self._request_frame)
        self.seek.valueChanged.connect(self._request_frame)
        self._request_frame()

    def _request_frame(self):
        ms = self.seek.value()
        self.time.setText(format_time(self.original_start + ms / 1000))
        request = ms, self.background.currentText() == "Video de destino"
        if request == self.loaded:
            if self.jobs.cancel is not None and self.running != request:
                self.jobs.cancel.set()
            self.timer.stop()
            self.request = request
            self._show_frames()
            return
        if request != self.request or (self.jobs.cancel is None and not self.timer.isActive()):
            self.request = request
            self.timer.start()
            if self.jobs.cancel is not None:
                self.jobs.cancel.set()
        if self.confirm is not None:
            self.confirm.setEnabled(False)
        self.status.setText("Preparando fotogramas…")

    def _start(self):
        if self.closing is not None or self.jobs.cancel is not None or self.request == self.loaded:
            return
        self.running = self.request
        ms, destination = self.running
        tools, original, matte = self.tools, self.original, self.matte
        composition = self.composition if destination else None
        original_start = self.original_start
        self.jobs.start(lambda cancel, _: comparison_frames(tools, original, matte, ms / 1000, cancel,
                                                            composition=composition, original_start=original_start))

    def _finished(self, frames, error):
        completed, self.running = self.running, None
        if self.closing is not None:
            super().done(self.closing)
        elif completed != self.request or isinstance(error, Cancelled):
            if not self.timer.isActive():
                self._start()
        elif error is not None:
            self.status.setText(str(error))
        else:
            self.frames, self.loaded = frames, completed
            self._show_frames()

    def _show_frames(self):
        background = self.background.currentText()
        destination = background == "Video de destino"
        data = self.frames.destination if destination else self.frames.matte
        self.original_view.show_frame(self.frames.original, "Oscuro")
        self.matte_view.show_frame(data, background)
        self.status.setText("Esta posición queda fuera del tramo visible en el montaje."
                            if destination and data is None else "")
        if self.confirm is not None:
            self.confirm.setEnabled(not self.original_view.image.isNull() and
                                    (destination and data is None or not self.matte_view.image.isNull()))

    def done(self, result):
        if self.closing is not None:
            return
        self.timer.stop()
        if self.jobs.cancel is not None:
            self.closing = result
            self.jobs.cancel.set()
            self.setEnabled(False)
            return
        super().done(result)
