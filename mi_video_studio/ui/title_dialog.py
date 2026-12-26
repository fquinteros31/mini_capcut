from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QComboBox, QDialog, QFileDialog, QHeaderView, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from ..media import MediaError, protect_sources
from ..subtitles import format_time, parse_time
from ..title_templates import PRESETS, load_template, save_template, scale_titles
from ..titles import TITLE_DESIGNS, Title
from .brand_templates_dialog import BrandTemplateDialog
from .dialogs import apply_buttons


class TitleDialog(QDialog):
    def __init__(self, parent, titles, duration, cursor, sources=(), *, selected=None, tools=None, edit=None):
        super().__init__(parent)
        self.setWindowTitle("Títulos y precios")
        self.resize(840, 380)
        self.titles = titles
        self.duration = duration
        self.cursor = cursor
        self.sources = sources
        self.tools = tools
        self.edit = edit
        self.brand_logos = []
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("X e Y ubican el centro del texto. El tamaño usa el lado corto del video."))
        row = QHBoxLayout()
        for label, text, y, size, color in (("Añadir título", "Título", 23, 9, "#FFFFFF"),
                                             ("Añadir precio", "$9.990", 55, 13, "#FFD583"),
                                             ("Añadir llamada a la acción", "Compra ahora", 75, 8, "#FFB487")):
            action = QPushButton(label)
            action.clicked.connect(lambda checked=False, t=text, y=y, s=size, c=color: self._add(t, y, s, c))
            row.addWidget(action)
        for label, handler in (("Color…", self._choose_color), ("Quitar", self._remove)):
            action = QPushButton(label)
            action.clicked.connect(handler)
            row.addWidget(action)
        layout.addLayout(row)
        templates = QHBoxLayout()
        self.template = QComboBox()
        self.template.addItems(tuple(PRESETS))
        templates.addWidget(self.template, 1)
        for label, action in (("Añadir plantilla", self._preset), ("Abrir plantilla…", self._load),
                              ("Guardar como plantilla…", self._save), ("Plantilla de marca…", self._brand_template)):
            button = QPushButton(label)
            button.clicked.connect(action)
            templates.addWidget(button)
        layout.addLayout(templates)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(["Texto", "Inicio", "Fin", "X (%)", "Y (%)", "Tamaño (%)", "Color", "Diseño"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        for column, width in enumerate((102, 102, 46, 46, 82, 78, 148), 1):
            self.table.setColumnWidth(column, width)
        layout.addWidget(self.table, 1)
        footer = QHBoxLayout()
        self.full_duration = QPushButton("Todo el video")
        self.full_duration.setToolTip("Extiende el texto seleccionado desde el inicio hasta el final del montaje.")
        self.full_duration.setEnabled(False)
        self.full_duration.clicked.connect(self._use_full_duration)
        self.table.currentCellChanged.connect(lambda row, *_: self.full_duration.setEnabled(row >= 0 and duration > 0))
        footer.addWidget(self.full_duration)
        footer.addStretch()
        footer.addWidget(apply_buttons(self))
        layout.addLayout(footer)
        for title in titles:
            self._insert(title)
        if selected is not None and 0 <= selected < self.table.rowCount():
            self.table.setCurrentCell(selected, 0)

    def _use_full_duration(self):
        row = self.table.currentRow()
        self.table.item(row, 1).setText(format_time(0))
        self.table.item(row, 2).setText(format_time(self.duration))

    def _insert(self, title):
        row = self.table.rowCount()
        self.table.insertRow(row)
        values = (title.text, format_time(title.start), format_time(title.end), str(title.x), str(title.y),
                  str(title.size), title.color)
        for column, value in enumerate(values):
            self.table.setItem(row, column, QTableWidgetItem(value))
        self.table.item(row, 0).setData(Qt.ItemDataRole.UserRole, title.group_id)
        design = QComboBox()
        design.addItems(tuple(TITLE_DESIGNS))
        design.setCurrentText(title.design)
        design.setAccessibleName(f"Diseño del texto {row + 1}")
        self.table.setCellWidget(row, 7, design)
        self.table.setCurrentCell(row, 0)

    def _add(self, text, y, size, color):
        start = min(max(0, self.cursor), max(0, self.duration - 1))
        self._insert(Title(text, start, min(start + 3, self.duration), y=y, size=size, color=color))
        self.table.editItem(self.table.currentItem())

    def _choose_color(self):
        row = self.table.currentRow()
        if row >= 0:
            item = self.table.item(row, 6)
            chosen = QColorDialog.getColor(QColor(item.text()), self, "Color del texto")
            if chosen.isValid():
                item.setText(chosen.name().upper())

    def _remove(self):
        for row in sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(row)

    def _values(self):
        titles = []
        for row in range(self.table.rowCount()):
            text, start, end, x, y, size, color = (self.table.item(row, column).text() for column in range(7))
            try:
                design = self.table.cellWidget(row, 7).currentText()
                group = self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
                titles.append(Title(text.strip(), parse_time(start), parse_time(end), int(x), int(y), int(size),
                                    color.strip(), design, group or 0))
            except ValueError as error:
                raise MediaError(f"Fila {row + 1}. {error}") from error
        return tuple(titles)

    def _preset(self):
        for title in scale_titles(PRESETS[self.template.currentText()], self.duration):
            self._insert(title)

    def _brand_template(self):
        dialog = BrandTemplateDialog(self, self.tools, self.edit, duration=self.duration)
        if dialog.exec() and dialog.result is not None:
            for title in dialog.result.titles:
                self._insert(title)
            if dialog.result.logo is not None and dialog.profile.logo is not None:
                self.brand_logos.append((dialog.profile, dialog.result.logo))
        dialog.deleteLater()

    def _load(self):
        path, _ = QFileDialog.getOpenFileName(self, "Abrir plantilla de textos", "", "Plantilla Mi Video Studio (*.mvst)")
        if path:
            try:
                for title in load_template(path, self.duration):
                    self._insert(title)
            except (OSError, MediaError) as error:
                QMessageBox.warning(self, "Abrir plantilla", str(error))

    def _save(self):
        try:
            titles = self._values()
            path, _ = QFileDialog.getSaveFileName(self, "Guardar plantilla de textos", "textos.mvst", "Plantilla Mi Video Studio (*.mvst)",
                                                  options=QFileDialog.Option.DontConfirmOverwrite)
            if not path:
                return
            target = Path(path)
            if not target.suffix:
                target = target.with_suffix(".mvst")
            protect_sources(target, self.sources)
            overwrite = target.exists()
            if overwrite and QMessageBox.question(self, "Reemplazar plantilla", f"¿Reemplazar {target.name}?") != QMessageBox.StandardButton.Yes:
                return
            save_template(target, titles, self.duration, overwrite=overwrite)
        except (OSError, MediaError, ValueError) as error:
            QMessageBox.warning(self, "Guardar plantilla", str(error))

    def accept(self):
        try:
            self.titles = self._values()
        except MediaError as error:
            QMessageBox.warning(self, "Revisa el título", str(error))
            return
        super().accept()
