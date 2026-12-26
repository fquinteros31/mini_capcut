import math
import re
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHeaderView, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ..media import MediaError, protect_sources
from ..ai_runtime import LANGUAGES, MAX_ALIGNMENT, alignment_bounds, speech_sources
from ..models import SPEECH_MODELS, Model
from ..subtitles import (MAX_CAPTION_HEIGHT, READABLE_CHARACTERS_PER_LINE, READABLE_CHARACTERS_PER_SECOND,
                         READABLE_LINES, Word, caption_readability, format_time, import_cues, join_cues,
                         parse_time, read_text, revise_cue, save_cues, split_cue)
from .brand_dictionary import review_dictionary
from .caption_audio import CaptionAudioPreview
from .caption_style import CaptionStyleDialog
from .remove_interval import interval_fields


SUBTITLE_EXPORT_FILTERS = {"SubRip (*.srt)": ".srt", "WebVTT (*.vtt)": ".vtt", "ASS (*.ass)": ".ass"}


def timing_table(headers):
    table = QTableWidget(0, 3)
    table.setHorizontalHeaderLabels(headers)
    table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
    table.setColumnWidth(0, 118)
    table.setColumnWidth(1, 118)
    table.setAlternatingRowColors(True)
    return table


def apply_buttons(dialog):
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Aplicar")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    return buttons


def edited_time(text, original=None):
    value = parse_time(text)
    if original is not None and value == parse_time(format_time(original)):
        return original
    return value


class WordTimingDialog(QDialog):
    def __init__(self, parent, cue):
        super().__init__(parent)
        self.cue = cue
        self.setWindowTitle("Tiempos y color por palabra")
        self.resize(590, 345)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Ingresa tiempos entre {format_time(cue.start)} y {format_time(cue.end)}."))
        self.table = timing_table(["Inicio", "Fin", "Palabra"])
        self.table.insertColumn(3)
        self.table.setHorizontalHeaderItem(3, QTableWidgetItem("Color de palabra"))
        self.table.setColumnWidth(3, 118)
        layout.addWidget(self.table)
        entries = [(format_time(word.start), format_time(word.end), word.text, word.color or "") for word in cue.words]
        if not entries:
            entries = [("", "", word, "") for word in cue.text.split()]
        for row, values in enumerate(entries):
            self.table.insertRow(row)
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 2:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(row, column, item)
        color_tools = QHBoxLayout()
        choose = QPushButton("Elegir color…")
        choose.clicked.connect(self._choose_color)
        reset = QPushButton("Usar color del estilo")
        reset.clicked.connect(self._reset_color)
        for button in (choose, reset):
            button.setAutoDefault(False)
            color_tools.addWidget(button)
        color_tools.addStretch()
        layout.addLayout(color_tools)
        self.table.setCurrentCell(0, 0)
        layout.addWidget(apply_buttons(self))

    def _choose_color(self):
        cell = self.table.item(self.table.currentRow(), 3)
        if cell:
            previous = QColor(cell.text() or "#FFFFFF")
            color = QColorDialog.getColor(previous, self, "Color de palabra")
            if color.isValid():
                cell.setText(color.name().upper())

    def _reset_color(self):
        cell = self.table.item(self.table.currentRow(), 3)
        if cell:
            cell.setText("")

    def accept(self):
        try:
            words = []
            for row in range(self.table.rowCount()):
                start, end, text, color = (self.table.item(row, column).text() for column in range(4))
                previous = self.cue.words[row] if self.cue.words else None
                words.append(Word(edited_time(start, previous.start if previous else None),
                                  edited_time(end, previous.end if previous else None), text, color.strip() or None))
            self.cue = replace(self.cue, words=tuple(words))
        except ValueError as error:
            QMessageBox.warning(self, "Revisa los tiempos", str(error))
            return
        super().accept()


class CaptionDialog(QDialog):
    def __init__(self, parent, cues, edit, sources=None, *, selected=None, tools=None):
        super().__init__(parent)
        self.setWindowTitle("Editor de subtítulos")
        self.style_settings = getattr(parent, "settings", None)
        self.resize(690, 445)
        self.edit = edit
        self.tools = tools
        self.caption_style = edit.style
        self.cues = cues
        self.sources = set(sources or ())
        self.audio_close_result = None
        audio_sources = speech_sources(edit) if tools else ()
        self.audio = CaptionAudioPreview(self, tools, edit, audio_sources) if audio_sources else None
        layout = QVBoxLayout(self)
        position = QFormLayout()
        self.height_from_bottom = QSpinBox()
        self.height_from_bottom.setRange(0, MAX_CAPTION_HEIGHT)
        self.height_from_bottom.setSpecialValueText("Automática")
        self.height_from_bottom.setSuffix(" %")
        self.height_from_bottom.setValue(edit.caption_height)
        self.height_from_bottom.setToolTip("Sube los subtítulos al aumentar el porcentaje.")
        caption_tools = QHBoxLayout()
        caption_tools.addWidget(self.height_from_bottom)
        self.style_button = QPushButton(f"Estilo · {self.caption_style}…")
        self.style_button.setToolTip("El estilo se aplica a todos los subtítulos. La vista previa usa la fila elegida.")
        self.style_button.setAutoDefault(False)
        self.style_button.clicked.connect(self._choose_style)
        caption_tools.addWidget(self.style_button)
        caption_tools.addStretch()
        self.search_toggle = QPushButton("Buscar y reemplazar…")
        self.search_toggle.setCheckable(True)
        caption_tools.addWidget(self.search_toggle)
        position.addRow("Altura desde abajo", caption_tools)
        layout.addLayout(position)
        toolbar = QHBoxLayout()
        for label, action in (("Importar…", self._import), ("Pegar texto…", self._paste),
                              ("Añadir fila", self._add), ("Tiempos y color…", self._edit_words),
                              ("Quitar fila", self._remove),
                              ("Guardar archivo…", self._save)):
            button = QPushButton(label)
            button.clicked.connect(action)
            toolbar.addWidget(button)
        layout.addLayout(toolbar)
        self.table = timing_table(["Inicio", "Fin", "Texto"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._search_panel(layout)
        layout.addWidget(self.table)
        segment_tools = QHBoxLayout()
        self.split_segment = QPushButton("Dividir fila…")
        self.split_segment.setToolTip("Elige después de qué palabra empieza el segundo subtítulo.")
        self.join_segment = QPushButton("Unir con la siguiente")
        self.join_segment.setToolTip("Combina ambas frases en un subtítulo que abarca los dos intervalos.")
        for button, action in ((self.split_segment, self._split_segment), (self.join_segment, self._join_segment)):
            button.setAutoDefault(False)
            button.clicked.connect(action)
            segment_tools.addWidget(button)
        segment_tools.addStretch()
        self.brand_suggestions = QPushButton("Sugerencias de marcas…")
        self.brand_suggestions.setAutoDefault(False)
        self.brand_suggestions.clicked.connect(self._review_brands)
        segment_tools.addWidget(self.brand_suggestions)
        self.review_button = QPushButton("Revisar legibilidad…")
        self.review_button.setAutoDefault(False)
        self.review_button.clicked.connect(self._review_readability)
        segment_tools.addWidget(self.review_button)
        layout.addLayout(segment_tools)
        if self.audio is not None:
            layout.addWidget(self.audio)
            self.audio.idle.connect(self._finish_audio_close)
        layout.addWidget(apply_buttons(self))
        self.table.currentCellChanged.connect(self._segment_controls)
        self.table.itemChanged.connect(self._segment_controls)
        self.table.model().rowsRemoved.connect(self._segment_controls)
        self._replace(cues)
        if selected is not None and 0 <= selected < self.table.rowCount():
            self.table.selectRow(selected)
        self._segment_controls()

    def _choose_style(self):
        cue = None
        if self.table.rowCount():
            try:
                cue = self._row_cue(max(0, self.table.currentRow()))
            except ValueError:
                pass
        if self.audio is not None:
            self.audio.stop()
        sample = replace(self.edit, style=self.caption_style, caption_height=self.height_from_bottom.value())
        dialog = CaptionStyleDialog(self, self.tools, sample, cue)
        if dialog.exec():
            self.caption_style = dialog.selected_style
            self.style_button.setText(f"Estilo · {self.caption_style}…")
        dialog.deleteLater()

    def _review_readability(self):
        issues = []
        for row in range(self.table.rowCount()):
            try:
                cue = self._row_cue(row)
                notes = caption_readability(cue, self.caption_style, self.edit.duration) if cue else ()
            except ValueError as error:
                notes = (str(error),)
            if notes:
                issues.append((row, notes))
        if not issues:
            QMessageBox.information(self, "Revisar legibilidad",
                                    "No se encontraron avisos con los límites de referencia.")
            return

        dialog = QDialog(self)
        dialog.setWindowTitle("Revisar legibilidad")
        dialog.resize(580, 360)
        layout = QVBoxLayout(dialog)
        guidance = QLabel(f"Referencia de lectura. Hasta {READABLE_CHARACTERS_PER_SECOND} caracteres por segundo, "
                          f"{READABLE_CHARACTERS_PER_LINE} por línea escrita y {READABLE_LINES} líneas.")
        guidance.setWordWrap(True)
        layout.addWidget(guidance)
        findings = QListWidget()
        findings.setAccessibleName("Filas con avisos de legibilidad")
        for row, notes in issues:
            start = self.table.item(row, 0).text()
            number = f"Fila {row + 1} · {start}"
            item = QListWidgetItem(f"{number} · {notes[0]}")
            item.setData(Qt.ItemDataRole.UserRole, row)
            item.setToolTip(f"{number}\n" + "\n".join(notes))
            findings.addItem(item)
        layout.addWidget(findings)
        detail = QLabel()
        detail.setTextFormat(Qt.TextFormat.PlainText)
        detail.setWordWrap(True)
        findings.currentItemChanged.connect(lambda item, _: detail.setText(item.toolTip() if item else ""))
        layout.addWidget(detail)
        findings.setCurrentRow(0)
        buttons = apply_buttons(dialog)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Ir a la fila")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cerrar")
        findings.itemDoubleClicked.connect(dialog.accept)
        layout.addWidget(buttons)
        if dialog.exec():
            row = findings.currentItem().data(Qt.ItemDataRole.UserRole)
            cell = self.table.item(row, 2)
            self.table.setCurrentItem(cell)
            self.table.scrollToItem(cell)
            self.table.setFocus()
        dialog.deleteLater()

    def _review_brands(self):
        cues = []
        for row in range(self.table.rowCount()):
            try:
                cue, loss = self._row_revision(row)
                cues.append(None if loss else cue)
            except ValueError:
                cues.append(None)
        if self.audio is not None:
            self.audio.stop()
        updated = review_dictionary(self, self.style_settings, tuple(cues))
        if updated is not None:
            for row, (original, revised) in enumerate(zip(cues, updated)):
                if original != revised:
                    cell = self.table.item(row, 2)
                    cell.setData(Qt.ItemDataRole.UserRole, revised)
                    cell.setText(revised.text)

    def _segment_controls(self, *_):
        row = self.table.currentRow()
        cell = self.table.item(row, 2) if row >= 0 else None
        next_cell = self.table.item(row + 1, 2) if 0 <= row < self.table.rowCount() - 1 else None
        self.split_segment.setEnabled(bool(cell and len(cell.text().split()) > 1))
        self.join_segment.setEnabled(bool(cell and next_cell and cell.text().strip() and next_cell.text().strip()))
        self.review_button.setEnabled(self.table.rowCount() > 0)
        self.brand_suggestions.setEnabled(self.table.rowCount() > 0)
        if self.audio is not None:
            interval = None
            if cell:
                try:
                    start = parse_time(self.table.item(row, 0).text())
                    end = min(self.edit.duration, parse_time(self.table.item(row, 1).text()))
                    if start < end:
                        interval = start, end
                except ValueError:
                    pass
            self.audio.set_interval(interval)

    def _split_segment(self):
        row = self.table.currentRow()
        try:
            cue, loss = self._row_revision(row)
            if not cue:
                return
            words = cue.text.split()
            choices = [f"{index}. {left[:36]} | {right[:36]}"
                       for index, (left, right) in enumerate(zip(words, words[1:]), 1)]
            selection, accepted = QInputDialog.getItem(self, "Dividir subtítulo",
                                                        "Elige el corte entre dos palabras",
                                                        choices, (len(choices) - 1) // 2, False)
            if not accepted:
                return
            left, right = split_cue(cue, choices.index(selection) + 1)
        except ValueError as error:
            QMessageBox.warning(self, "Dividir subtítulo", str(error))
            return
        if (loss or (cue.words and not left.words)) and not self._confirm_timing_loss("Dividir subtítulo"):
            return
        self.table.removeRow(row)
        self._insert(left.start, left.end, left.text, left, row=row)
        self._insert(right.start, right.end, right.text, right, row=row + 1)
        self.table.selectRow(row)

    def _join_segment(self):
        row = self.table.currentRow()
        try:
            first, first_loss = self._row_revision(row)
            second, second_loss = self._row_revision(row + 1)
            if not first or not second:
                return
            merged = join_cues(first, second)
        except ValueError as error:
            QMessageBox.warning(self, "Unir subtítulos", str(error))
            return
        loses_timings = first_loss or second_loss or ((first.words or second.words) and not merged.words)
        if loses_timings and not self._confirm_timing_loss("Unir subtítulos"):
            return
        self.table.removeRow(row + 1)
        self.table.removeRow(row)
        self._insert(merged.start, merged.end, merged.text, merged, row=row)
        self.table.selectRow(row)

    def _confirm_timing_loss(self, title, losses=()):
        details = "\n".join(f"Fila {row + 1}. {reason}" for row, reason in losses[:8])
        if len(losses) > 8:
            details += f"\nY {len(losses) - 8} filas más."
        message = "Se quitarán los tiempos por palabra de las filas afectadas. ¿Continuar?"
        if details:
            message += "\n\n" + details
        return QMessageBox.question(self, title, message,
                                    defaultButton=QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def _search_panel(self, layout):
        panel = QWidget()
        form = QFormLayout(panel)
        self.find_text = QLineEdit()
        self.replacement_text = QLineEdit()
        self.replacement_text.setPlaceholderText("Déjalo vacío para quitar la palabra")
        self.whole_word = QCheckBox("Palabra completa")
        self.whole_word.setChecked(True)
        form.addRow("Buscar", self.find_text)
        form.addRow("Reemplazar con", self.replacement_text)
        actions = QHBoxLayout()
        actions.addWidget(self.whole_word)
        self.find_next = QPushButton("Siguiente")
        self.replace_row = QPushButton("Reemplazar en fila")
        self.replace_all = QPushButton("Reemplazar todo")
        controls = ((self.find_next, self._find_next),
                    (self.replace_row, lambda: self._replace_matches((self.table.currentRow(),))),
                    (self.replace_all, lambda: self._replace_matches(range(self.table.rowCount()))))
        for button, action in controls:
            button.setAutoDefault(False)
            button.setEnabled(False)
            button.clicked.connect(action)
            actions.addWidget(button)
        form.addRow(actions)
        self.search_status = QLabel()
        self.search_status.setWordWrap(True)
        form.addRow(self.search_status)
        panel.hide()
        layout.addWidget(panel)

        def toggle(visible):
            panel.setVisible(visible)
            if visible:
                self.find_text.setFocus()
                self.find_text.selectAll()

        self.search_toggle.toggled.connect(toggle)
        self.find_text.installEventFilter(self)
        self.replacement_text.installEventFilter(self)
        self.find_text.textChanged.connect(self._search_changed)
        self.whole_word.toggled.connect(self._search_changed)
        self.table.currentCellChanged.connect(self._search_changed)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if watched is self.find_text:
                self._find_next()
                return True
            if watched is self.replacement_text:
                self._replace_matches((self.table.currentRow(),))
                return True
        return super().eventFilter(watched, event)

    def _search_changed(self, *_):
        has_search = bool(self.find_text.text().strip())
        self.find_next.setEnabled(has_search)
        self.replace_all.setEnabled(has_search)
        self.replace_row.setEnabled(has_search and self.table.currentRow() >= 0)
        self.search_status.clear()

    def _search_pattern(self):
        value = self.find_text.text().strip()
        if not value:
            return None
        escaped = re.escape(value)
        return re.compile(rf"(?<!\w){escaped}(?!\w)" if self.whole_word.isChecked() else escaped, re.IGNORECASE)

    def _find_next(self):
        pattern = self._search_pattern()
        count = self.table.rowCount()
        if pattern is None:
            return
        for offset in range(1, count + 1):
            row = (self.table.currentRow() + offset) % count
            cell = self.table.item(row, 2)
            if pattern.search(cell.text()):
                self.table.setCurrentItem(cell)
                self.table.scrollToItem(cell)
                self.search_status.setText(f"Coincidencia en la fila {row + 1} de {count}.")
                return
        self.search_status.setText("Sin coincidencias.")

    def _replace_matches(self, rows):
        pattern = self._search_pattern()
        if pattern is None:
            return
        value = self.replacement_text.text()
        changed = reset_timings = empty = 0
        for row in rows:
            if row < 0:
                continue
            cell = self.table.item(row, 2)
            text = cell.text()
            updated = pattern.sub(lambda _match: value, text).strip()
            if text.strip() == updated:
                continue
            if not updated:
                empty += 1
                continue
            try:
                _, loss = self._row_revision(row, text=updated)
                if loss:
                    reset_timings += 1
            except ValueError:
                # Los tiempos del borrador se validan al guardar o aplicar.
                pass
            cell.setText(updated)
            changed += 1
        message = f"Filas modificadas: {changed}." if changed else "Sin cambios."
        if reset_timings:
            message += f" {reset_timings} perderán los tiempos por palabra al aplicar."
        if empty:
            message += f" Se conservaron {empty} filas que habrían quedado vacías."
        self.search_status.setText(message)

    def _insert(self, start, end, text, cue=None, *, row=None):
        row = self.table.rowCount() if row is None else row
        self.table.insertRow(row)
        for column, value in enumerate((format_time(start), format_time(end), text)):
            self.table.setItem(row, column, QTableWidgetItem(value))
        if cue is not None:
            self.table.item(row, 2).setData(Qt.ItemDataRole.UserRole, cue)

    def _replace(self, cues):
        self.table.setRowCount(0)
        for cue in cues:
            self._insert(cue.start, cue.end, cue.text, cue)

    def _add(self, text=""):
        self._insert(0, min(2, self.edit.duration), text if isinstance(text, str) else "")
        cell = self.table.item(self.table.rowCount() - 1, 2)
        self.table.setCurrentItem(cell)
        self.table.editItem(cell)

    def _remove(self):
        for row in sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(row)

    def _paste(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Pegar texto para un subtítulo")
        layout = QVBoxLayout(dialog)
        area = QPlainTextEdit()
        layout.addWidget(area)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() and area.toPlainText().strip():
            self._add(area.toPlainText().strip())

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(self, "Importar subtítulos", "", "Subtítulos (*.srt *.vtt *.ass *.txt)")
        if not path:
            return
        try:
            if Path(path).suffix.lower() == ".txt":
                self._add(read_text(path).strip())
            else:
                for cue in import_cues(path):
                    self._insert(cue.start, cue.end, cue.text, cue)
            self.sources.add(Path(path).resolve())
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Importar subtítulos", str(error))

    def _values(self):
        cues = []
        losses = []
        for row in range(self.table.rowCount()):
            try:
                cue, loss = self._row_revision(row)
                if loss:
                    losses.append((row, loss))
                if cue is not None:
                    cues.append(cue)
            except ValueError as error:
                raise ValueError(f"Fila {row + 1}. {error}") from error
        return tuple(sorted(cues, key=lambda cue: cue.start)), losses

    def _row_cue(self, row):
        cue, _ = self._row_revision(row)
        return cue

    def _row_revision(self, row, *, text=None):
        start_cell, end_cell, text_cell = (self.table.item(row, column) for column in range(3))
        old = text_cell.data(Qt.ItemDataRole.UserRole)
        text = text_cell.text() if text is None else text
        if not text.strip():
            return revise_cue(old, 0, 0, text)
        start = edited_time(start_cell.text(), old.start if old else None)
        end = edited_time(end_cell.text(), old.end if old else None)
        if old:
            delta_start = parse_time(start_cell.text()) - parse_time(format_time(old.start))
            delta_end = parse_time(end_cell.text()) - parse_time(format_time(old.end))
            if delta_start and math.isclose(delta_start, delta_end, rel_tol=0, abs_tol=1e-9):
                # La precisión oculta por la tabla no debe colocar el inicio antes de cero.
                offset = max(-old.start, delta_start)
                start, end = old.start + offset, old.end + offset
        return revise_cue(old, start, end, text)

    def _edit_words(self):
        row = self.table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Tiempos por palabra", "Selecciona primero una fila de subtítulos.")
            return
        try:
            cue = self._row_cue(row)
            if cue is None:
                raise ValueError("Ingresa el texto del subtítulo antes de asignar los tiempos.")
        except ValueError as error:
            QMessageBox.warning(self, "Tiempos por palabra", str(error))
            return
        dialog = WordTimingDialog(self, cue)
        if dialog.exec():
            self.table.item(row, 0).setText(format_time(dialog.cue.start))
            self.table.item(row, 1).setText(format_time(dialog.cue.end))
            self.table.item(row, 2).setText(dialog.cue.text)
            self.table.item(row, 2).setData(Qt.ItemDataRole.UserRole, dialog.cue)

    def _save(self):
        try:
            cues, losses = self._values()
            if not cues:
                raise ValueError("No hay subtítulos para guardar.")
            path, selected_filter = QFileDialog.getSaveFileName(
                self, "Guardar subtítulos", "subtitulos", ";;".join(SUBTITLE_EXPORT_FILTERS),
                options=QFileDialog.Option.DontConfirmOverwrite,
            )
            if not path:
                return
            target = Path(path)
            if not target.suffix:
                target = target.with_suffix(SUBTITLE_EXPORT_FILTERS.get(selected_filter, ".srt"))
            target = target.resolve()
            if target.suffix.lower() not in SUBTITLE_EXPORT_FILTERS.values():
                raise ValueError("Elige una extensión SRT, VTT o ASS.")
            protect_sources(target, self.sources)
            if losses and not self._confirm_timing_loss("Guardar subtítulos", losses):
                return
            overwrite = target.exists()
            if overwrite and QMessageBox.question(
                self, "Reemplazar archivo", f"¿Reemplazar {target.name}?",
                defaultButton=QMessageBox.StandardButton.No,
            ) != QMessageBox.StandardButton.Yes:
                return
            save_cues(target, cues, *self.edit.dimensions(), self.caption_style,
                      caption_height=self.height_from_bottom.value(), sources=self.sources, overwrite=overwrite)
        except (ValueError, OSError, MediaError) as error:
            QMessageBox.warning(self, "Guardar subtítulos", str(error))

    def accept(self):
        try:
            cues, losses = self._values()
        except ValueError as error:
            QMessageBox.warning(self, "Revisa los tiempos", str(error))
            return
        if losses and not self._confirm_timing_loss("Aplicar subtítulos", losses):
            return
        self.cues = cues
        super().accept()

    def done(self, result):
        if self.audio is not None:
            self.audio.stop()
            if self.audio.jobs.cancel is not None:
                self.audio_close_result = result
                self.setEnabled(False)
                return
        super().done(result)

    def _finish_audio_close(self):
        if self.audio_close_result is not None:
            result, self.audio_close_result = self.audio_close_result, None
            self.setEnabled(True)
            self.done(result)


@dataclass(frozen=True)
class SpeechDraft:
    fragment: tuple[float, float]
    text: str
    source: int | str | None
    language: str
    model: Model
    long_alignment: bool


class SpeechDialog(QDialog):
    def __init__(self, parent, alignment, *, sources=(), selected_source=None, duration=0, position=0, markers=(),
                 draft=None):
        super().__init__(parent)
        self.setWindowTitle("Alinear transcripción local" if alignment else "Generar subtítulos automáticos")
        self.setMinimumWidth(470)
        layout = QVBoxLayout(self)
        self.source = QComboBox()
        if sources:
            for value, label in sources:
                self.source.addItem(label, value)
            self.source.setCurrentIndex(max(0, self.source.findData(selected_source)))
            layout.addWidget(QLabel("¿De dónde quieres obtener la voz?"))
            layout.addWidget(self.source)
            source_help = QLabel()
            source_help.setWordWrap(True)
            def update_source_help():
                value = self.source.currentData()
                source_help.setText({
                    "mix": "Usa el volumen, los fundidos y el silencio de la edición.",
                    None: "Usa la voz del video principal y conserva sus recortes."
                }.get(value, "Transcribe solo esta pista. Conserva los recortes y la posición de sus clips."))

            self.source.currentIndexChanged.connect(update_source_help)
            update_source_help()
            layout.addWidget(source_help)
        layout.addWidget(QLabel("Idioma del audio"))
        self.language = QComboBox()
        self.language.addItems(LANGUAGES)
        layout.addWidget(self.language)
        layout.addWidget(QLabel("Modelo de transcripción"))
        self.model = QComboBox()
        for model in SPEECH_MODELS:
            suffix = "" if model.available() else " · requiere descarga"
            self.model.addItem(model.label + suffix, model)
        layout.addWidget(self.model)
        self.transcript = None
        self.fragment = None
        self.long_alignment = QCheckBox("Alinear texto largo por ventanas", self)
        self.long_alignment.setVisible(alignment and duration > MAX_ALIGNMENT)
        if alignment:
            self.duration = duration
            start = 0 if duration <= MAX_ALIGNMENT else min(position, duration - MAX_ALIGNMENT)
            # El inicio redondeado hacia abajo deja el tramo sugerido dentro del límite.
            start = math.floor(max(0, start) * 1000) / 1000
            times, self.first, self.last, _ = interval_fields(duration, start, markers)
            last = min(duration, start + MAX_ALIGNMENT)
            self.last.setValue(last)
            layout.addLayout(times)
            if duration > MAX_ALIGNMENT:
                layout.addWidget(self.long_alignment)
            self.range_status = QLabel()
            self.range_status.setWordWrap(True)
            layout.addWidget(self.range_status)
            layout.addWidget(QLabel("Pega el texto exacto hablado en el tramo elegido."))
            self.transcript = QPlainTextEdit()
            self.transcript.setPlaceholderText("Transcripción del recorte")
            layout.addWidget(self.transcript)
            select = QPushButton("Abrir TXT…")
            select.clicked.connect(self._load_text)
            layout.addWidget(select)
        layout.addWidget(QLabel("Procesamiento local en CPU"))
        buttons = apply_buttons(self)
        layout.addWidget(buttons)
        if alignment:
            if draft is not None:
                self.first.setValue(draft.fragment[0])
                self.last.setValue(draft.fragment[1])
                self.language.setCurrentText(draft.language)
                self.model.setCurrentIndex(self.model.findData(draft.model))
                self.transcript.setPlainText(draft.text)
                self.long_alignment.setChecked(draft.long_alignment)
            self.continue_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
            self.continue_button.setText("Alinear tramo")
            self.first.valueChanged.connect(self._review_range)
            self.last.valueChanged.connect(self._review_range)
            self.long_alignment.toggled.connect(self._review_range)
            self._review_range()

    def _review_range(self):
        end = self.last.value()
        long_alignment = self.long_alignment.isChecked()
        # Mostrar milisegundos y conservar el último fotograma cuando se elige el fin del montaje.
        if end == self.last.maximum() and (long_alignment or self.duration - self.first.value() <= MAX_ALIGNMENT + 1e-9):
            end = self.duration
        else:
            end = min(end, self.duration)
        try:
            self.fragment = alignment_bounds(self.duration, self.first.value(), end, long_alignment=long_alignment)
        except MediaError as error:
            self.fragment = None
            hint = " Activa la alineación por ventanas para usar un tramo más largo." if (
                not long_alignment and end - self.first.value() > MAX_ALIGNMENT) else ""
            self.range_status.setText(str(error) + hint)
        else:
            self.range_status.setText(f"Duración del tramo {format_time(end - self.first.value())}.")
        self.continue_button.setEnabled(self.fragment is not None)

    def _load_text(self):
        path, _ = QFileDialog.getOpenFileName(self, "Abrir transcripción", "", "Texto (*.txt)")
        if path:
            try:
                self.transcript.setPlainText(read_text(path))
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, "Abrir transcripción", str(error))

    def accept(self):
        if self.transcript is not None:
            self.first.interpretText()
            self.last.interpretText()
            self._review_range()
            if self.fragment is None:
                return
            if not self.transcript.toPlainText().strip():
                QMessageBox.warning(self, "Alinear transcripción", "Ingresa la transcripción antes de continuar.")
                return
        super().accept()


class AlignmentReviewDialog(QDialog):
    ADJUST_RANGE = 2

    def __init__(self, parent, previous, aligned, fragment, warning):
        super().__init__(parent)
        self.setWindowTitle("Revisar alineación del tramo")
        self.resize(700, 415)
        start, end = fragment
        self.outside = tuple(cue for cue in previous if cue.end <= start or cue.start >= end)
        inside = tuple(cue for cue in previous if start <= cue.start and cue.end <= end)
        self.crossing = tuple(cue for cue in previous if cue.start < end and cue.end > start
                              and (cue.start < start or cue.end > end))
        self.aligned = aligned
        self.conflict = any(old.start < cue.end and old.end > cue.start for old in self.crossing for cue in aligned)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Tramo {format_time(start)} a {format_time(end)}. "
                                f"Se conservan {len(self.outside)} filas exteriores."))
        if warning:
            note = QLabel(warning)
            note.setWordWrap(True)
            layout.addWidget(note)
        table = timing_table(("Inicio", "Fin", "Texto"))
        table.insertColumn(3)
        table.setHorizontalHeaderItem(3, QTableWidgetItem("Cambio"))
        table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        rows = [(cue, "Quitar") for cue in inside] if aligned else []
        if aligned:
            rows += [(cue, "Cruza el límite") for cue in self.crossing]
            rows += [(cue, "Añadir" if cue.words else "Añadir · revisar tiempos") for cue in aligned]
        table.setRowCount(len(rows))
        for row, (cue, action) in enumerate(sorted(rows, key=lambda item: item[0].start)):
            for column, value in enumerate((format_time(cue.start), format_time(cue.end), cue.text, action)):
                table.setItem(row, column, QTableWidgetItem(value))
        table.resizeRowsToContents()
        if aligned:
            layout.addWidget(table)
        self.crossing_action = QComboBox()
        self.crossing_status = QLabel()
        self.crossing_status.setWordWrap(True)
        if aligned and self.crossing:
            layout.addWidget(QLabel("¿Qué hacer con las filas que cruzan un límite?"))
            self.crossing_action.addItem("Elige una opción")
            self.crossing_action.addItem("Conservar las filas completas", "keep")
            self.crossing_action.addItem("Quitar las filas completas, incluida su parte exterior", "remove")
            layout.addWidget(self.crossing_action)
            layout.addWidget(self.crossing_status)
        buttons = apply_buttons(self)
        self.apply = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.apply.setText("Aplicar alineación")
        self.retry = buttons.addButton("Ajustar tramo…", QDialogButtonBox.ButtonRole.ActionRole)
        self.retry.setAutoDefault(False)
        self.retry.clicked.connect(lambda: self.done(self.ADJUST_RANGE))
        layout.addWidget(buttons)
        self.crossing_action.currentIndexChanged.connect(self._update_apply)
        self._update_apply()

    def _update_apply(self):
        action = self.crossing_action.currentData()
        overlap = action == "keep" and self.conflict
        self.crossing_status.setText("Las filas conservadas se superponen con el texto nuevo. "
                                     "Cancela para ajustar el tramo o elige quitarlas." if overlap else "")
        self.apply.setEnabled(bool(self.aligned) and (not self.crossing or (action is not None and not overlap)))

    def accept(self):
        if self.apply.isEnabled():
            super().accept()

    def replacement(self):
        kept = self.crossing if self.crossing_action.currentData() == "keep" else ()
        return tuple(sorted((*self.outside, *kept, *self.aligned), key=lambda cue: cue.start))
