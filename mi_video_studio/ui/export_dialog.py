from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from ..edit_settings import EXPORT_ENCODERS, H264Encoder
from ..export_review import active_audio, review_export
from ..media import MediaError, validate_mp4_name
from ..subtitles import format_time
from .dialogs import apply_buttons
from .jobs import Jobs


class ExportSummaryDialog(QDialog):
    def __init__(self, parent, edit, encoder, tools):
        super().__init__(parent)
        self.setWindowTitle("Revisar exportación MP4")
        self.resize(620, 540)
        self.target = None
        self.edit = edit
        self.tools = tools
        self.focus_issue = None
        self.issues = ()
        self.ready = False
        self.closing = None
        self.jobs = Jobs(self)
        self.jobs.finished.connect(self._reviewed)
        layout = QVBoxLayout(self)
        heading = QLabel("Se exportará la edición actual")
        heading.setObjectName("heading")
        layout.addWidget(heading)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        panel = QWidget()
        scroll.setWidget(panel)
        layout.addWidget(scroll, 1)
        form = QFormLayout(panel)
        length = edit.duration
        width, height = edit.dimensions()
        form.addRow("Duración", QLabel(format_time(length)))
        form.addRow("Resolución", QLabel(f"{width} × {height} · {edit.fps} FPS"))
        encoding = EXPORT_ENCODERS[encoder]
        if encoder == H264Encoder.QUICK_SYNC:
            encoding += " · CPU como respaldo"
        form.addRow("Codificador", QLabel(encoding))
        caption_count = sum(cue.start < length for cue in edit.cues)
        captions = f"{caption_count} en el MP4" if caption_count else "Ninguno"
        form.addRow("Subtítulos", QLabel(captions))

        audio = list(active_audio(edit))
        if audio:
            tracks = QListWidget()
            tracks.setAccessibleName("Audio activo")
            tracks.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            tracks.addItems(audio)
            for row, label in enumerate(audio):
                tracks.item(row).setToolTip(label)
            form.addRow("Audio activo", tracks)
            tracks.ensurePolished()
            tracks.setFixedHeight(min(len(audio), 4) * tracks.sizeHintForRow(0) + 2 * tracks.frameWidth() + 6)
        else:
            form.addRow("Audio activo", QLabel("Ninguno"))

        review = QHBoxLayout()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        review.addWidget(self.status, 1)
        self.retry = QPushButton("Volver a revisar")
        self.retry.setAutoDefault(False)
        self.retry.clicked.connect(self._review)
        review.addWidget(self.retry)
        form.addRow(review)
        self.sample = QCheckBox("Decodificar muestras cortas")
        self.sample.setToolTip("Comprueba hasta 0,3 segundos cerca del inicio que usa cada bloque. "
                               "El muestreo puede pasar por alto daños en otros puntos del archivo.")
        self.sample.toggled.connect(self._review)
        form.addRow(self.sample)
        self.findings = QListWidget()
        self.findings.setAccessibleName("Revisión de la edición")
        self.findings.setWordWrap(True)
        self.findings.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.findings.setMinimumHeight(106)
        self.findings.currentRowChanged.connect(self._selection)
        self.findings.itemDoubleClicked.connect(self._go_to_block)
        form.addRow(self.findings)
        self.locate = QPushButton("Ir al bloque en la línea de tiempo")
        self.locate.setAutoDefault(False)
        self.locate.clicked.connect(self._go_to_block)
        form.addRow(self.locate)
        destination = QHBoxLayout()
        self.filename = QLineEdit()
        self.filename.setReadOnly(True)
        self.filename.setPlaceholderText("Elige el archivo de salida")
        destination.addWidget(self.filename, 1)
        choose = QPushButton("Elegir archivo…")
        choose.clicked.connect(self._choose_target)
        destination.addWidget(choose)
        form.addRow("Archivo", destination)
        self.folder = QLineEdit()
        self.folder.setReadOnly(True)
        form.addRow("Carpeta", self.folder)

        buttons = apply_buttons(self)
        self.confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm.setText("Exportar MP4")
        self.confirm.setEnabled(False)
        layout.addWidget(buttons)
        choose.setDefault(True)
        choose.setFocus()
        self._review()

    def _review(self):
        self.ready = False
        self.confirm.setEnabled(False)
        self.retry.setEnabled(False)
        self.sample.setEnabled(False)
        self.findings.clear()
        self.findings.hide()
        self.locate.hide()
        self.status.setText("Comprobando medios, audio y tiempos…")
        tools, edit, sample = self.tools, self.edit, self.sample.isChecked()
        self.jobs.start(lambda cancel, _: review_export(tools, edit, cancel, sample=sample))

    def _reviewed(self, issues, error):
        if self.closing is not None:
            super().done(self.closing)
            return
        self.retry.setEnabled(True)
        self.sample.setEnabled(True)
        if error:
            self.status.setText(f"No se pudo completar la revisión. {error}")
            return
        self.issues = issues
        blockers = sum(issue.blocking for issue in issues)
        self.ready = not blockers
        if blockers:
            self.status.setText(f"Problemas que impiden exportar ({blockers}). "
                                "Revisa los detalles abajo.")
        elif issues:
            self.status.setText(f"Avisos ({len(issues)}). Puedes exportar si estos ajustes son intencionales.")
        else:
            self.status.setText("Medios, audio y tiempos revisados sin avisos.")
        for issue in issues:
            self.findings.addItem(("Error · " if issue.blocking else "Aviso · ") + issue.message)
            self.findings.item(self.findings.count() - 1).setToolTip(issue.message)
        if issues:
            self.findings.show()
            self.locate.setVisible(any(i.selection for i in issues))
            self.findings.setCurrentRow(0)
        self.confirm.setEnabled(self.ready and self.target is not None)

    def _selection(self, row):
        self.locate.setEnabled(0 <= row < len(self.issues) and bool(self.issues[row].selection))

    def _go_to_block(self):
        if self.locate.isEnabled() and self.findings.currentRow() >= 0:
            self.focus_issue = self.issues[self.findings.currentRow()]
            self.reject()

    def done(self, result):
        if result and (not self.ready or self.target is None):
            return
        if self.jobs.cancel is not None:
            self.closing = result
            self.jobs.cancel.set()
            self.setEnabled(False)
            return
        super().done(result)

    def _choose_target(self):
        path, _ = QFileDialog.getSaveFileName(self, "Guardar MP4", str(self.target or "edicion.mp4"),
                                               "Video MP4 (*.mp4)", options=QFileDialog.Option.DontConfirmOverwrite)
        if not path:
            return
        target = Path(path)
        if not target.suffix:
            target = target.with_suffix(".mp4")
        try:
            validate_mp4_name(target)
        except MediaError as error:
            QMessageBox.warning(self, "Guardar MP4", str(error))
            return
        self.target = target
        self.filename.setText(target.name)
        self.folder.setText(str(target.parent))
        self.folder.setToolTip(str(target.parent))
        self.confirm.setEnabled(self.ready)
        self.confirm.setDefault(True)
        self.confirm.setFocus()
