import shutil
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QMessageBox, QPushButton, QScrollArea, QSpinBox,
                               QVBoxLayout, QWidget)

from ..edit_settings import (EXPORT_AUDIO_KBPS, EXPORT_ENCODERS, RATE_CONTROLS, ExportOptions, H264Encoder,
                             estimate_export_bytes)
from ..export_review import active_audio, review_export
from ..media import MediaError, validate_mp4_name
from ..subtitles import format_time
from .dialogs import apply_buttons
from .jobs import Jobs


def size_text(value):
    if value >= 1024 * 1024 * 1024:
        return f"{value / (1024 * 1024 * 1024):.2f} GiB"
    if value >= 1024 * 1024:
        return f"{value / (1024 * 1024):.1f} MiB"
    if value >= 1024:
        return f"{value / 1024:.1f} KiB"
    return f"{value} B"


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
        self.encoder = encoder
        self.export_options = ExportOptions()
        self.space_ok = False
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
        source_width, source_height = edit.clips[0].oriented_size
        if (width, height) == (source_width, source_height):
            scale_text = f"Sin reescalado ({source_width} × {source_height})."
        else:
            scale_text = f"Se reescalará de {source_width} × {source_height} a {width} × {height}."
            if width > source_width or height > source_height:
                scale_text += " Ampliar no añade detalle a un medio pequeño."
        self.rescale = QLabel(scale_text)
        self.rescale.setWordWrap(True)
        form.addRow("Reescalado", self.rescale)
        caption_count = sum(cue.start < length for cue in edit.cues)
        captions = f"{caption_count} en el MP4" if caption_count else "Ninguno"
        form.addRow("Subtítulos", QLabel(captions))
        self.rate_control = QComboBox()
        for key, label in RATE_CONTROLS.items():
            self.rate_control.addItem(label, key)
        form.addRow("Calidad de salida", self.rate_control)
        self.quality_label = QLabel("Calidad (CRF CPU)")
        self.quality_value = QSpinBox()
        if encoder == H264Encoder.QUICK_SYNC:
            self.quality_label.setText("Calidad (global_quality Quick Sync)")
            self.quality_value.setRange(1, 51)
            self.quality_value.setValue(23)
        else:
            self.quality_value.setRange(0, 51)
            self.quality_value.setValue(20)
        self.quality_value.setToolTip("Las escalas de calidad de CPU y Quick Sync no son equivalentes.")
        form.addRow(self.quality_label, self.quality_value)
        self.bitrate = QSpinBox()
        self.bitrate.setRange(100, 200000)
        self.bitrate.setValue(4000)
        self.bitrate.setSuffix(" kbps")
        form.addRow("Bitrate objetivo", self.bitrate)
        self.size_label = QLabel()
        self.size_label.setWordWrap(True)
        self.size_label.setTextFormat(Qt.TextFormat.PlainText)
        form.addRow("Espacio y tamaño", self.size_label)

        audio = list(active_audio(edit))
        self._audio_active = bool(audio)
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
        self.rate_control.currentIndexChanged.connect(self._options_changed)
        self.quality_value.valueChanged.connect(self._options_changed)
        self.bitrate.valueChanged.connect(self._options_changed)
        self._options_changed()
        choose.setDefault(True)
        choose.setFocus()
        self._review()

    def _options_changed(self, *_):
        mode = self.rate_control.currentData()
        if mode == "quality":
            if self.encoder == H264Encoder.QUICK_SYNC:
                self.export_options = ExportOptions("quality", qsv_quality=self.quality_value.value())
            else:
                self.export_options = ExportOptions("quality", crf=self.quality_value.value())
        elif mode == "bitrate":
            self.export_options = ExportOptions("bitrate", bitrate_kbps=self.bitrate.value())
        else:
            self.export_options = ExportOptions()
        self.quality_value.setEnabled(mode == "quality")
        self.quality_label.setEnabled(mode == "quality")
        self.bitrate.setEnabled(mode == "bitrate")
        self._refresh_space()

    def _update_confirm(self):
        self.confirm.setEnabled(self.ready and self.target is not None and self.space_ok)

    def _refresh_space(self):
        target = self.target
        if target is None:
            self.size_label.setText("Elige el archivo de destino para comprobar el espacio libre.")
            self.space_ok = False
            self._update_confirm()
            return
        try:
            free = shutil.disk_usage(target.parent).free
        except OSError as error:
            self.size_label.setText(f"No se pudo comprobar el espacio libre: {error}")
            self.space_ok = False
            self._update_confirm()
            return
        lines = []
        if self.export_options.mode == "bitrate":
            audio_kbps = EXPORT_AUDIO_KBPS if self._audio_active else 0
            estimate = estimate_export_bytes(self.edit.duration, self.export_options.bitrate_kbps, audio_kbps)
            lines.append(f"Estimación para bitrate fijo: {size_text(estimate)}.")
            required = estimate
        else:
            lines.append("Calidad variable: el tamaño depende del contenido; no hay estimación exacta.")
            required = 1024 * 1024
        lines.append(f"Espacio libre: {size_text(free)}.")
        if target.exists():
            lines.append(f"El archivo anterior ({size_text(target.stat().st_size)}) se conserva hasta publicar.")
        self.space_ok = free >= required
        if not self.space_ok:
            lines.append("No hay espacio libre suficiente para el temporal de exportación.")
        self.size_label.setText("\n".join(lines))
        self._update_confirm()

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
        self._update_confirm()

    def _selection(self, row):
        self.locate.setEnabled(0 <= row < len(self.issues) and bool(self.issues[row].selection))

    def _go_to_block(self):
        if self.locate.isEnabled() and self.findings.currentRow() >= 0:
            self.focus_issue = self.issues[self.findings.currentRow()]
            self.reject()

    def done(self, result):
        if result and (not self.ready or self.target is None or not self.space_ok):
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
        self._refresh_space()
        self.confirm.setDefault(True)
        self.confirm.setFocus()
