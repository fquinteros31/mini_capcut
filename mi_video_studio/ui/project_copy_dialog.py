from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QPushButton, QVBoxLayout)

from ..media import MediaError
from ..project_copy import project_folder
from .dialogs import apply_buttons


def _size(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return f"{n:.1f} {unit}"
        n /= 1000


class ProjectCopyDialog(QDialog):
    def __init__(self, parent, plan, current):
        super().__init__(parent)
        self.plan = plan
        self.directory = None
        self.setWindowTitle("Guardar copia con medios")
        self.resize(605, 465)
        layout = QVBoxLayout(self)
        intro = QLabel("Crea una carpeta nueva con el proyecto y sus archivos originales sin recomprimir. "
                       "Seguirás editando el proyecto actual.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.name = QLineEdit(current.stem if current else "Mi edición")
        self.name.setMaxLength(100)
        self.name.textChanged.connect(self._destination)
        form.addRow("Nombre de la copia", self.name)
        row = QHBoxLayout()
        self.folder = QLineEdit()
        self.folder.setReadOnly(True)
        self.folder.setPlaceholderText("Elige una carpeta o disco externo")
        row.addWidget(self.folder, 1)
        self.choose = QPushButton("Elegir destino…")
        self.choose.setAutoDefault(False)
        self.choose.clicked.connect(self._choose)
        row.addWidget(self.choose)
        form.addRow("Guardar en", row)
        layout.addLayout(form)
        self.only_used = QCheckBox("Solo medios del montaje · omitir importados sin usar")
        self.only_used.setEnabled(bool(plan.used))
        self.texts = QCheckBox("Incluir archivos de texto y subtítulos importados")
        self.texts.setToolTip("Los subtítulos editados siempre quedan dentro del proyecto.")
        self.texts.setVisible(bool(plan.auxiliary))
        for box in (self.only_used, self.texts):
            layout.addWidget(box)
            box.toggled.connect(self._refresh)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.files = QListWidget()
        self.files.setAccessibleName("Archivos que se copiarán")
        layout.addWidget(self.files, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        buttons = apply_buttons(self)
        self.confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm.setText("Crear copia")
        layout.addWidget(buttons)
        self._refresh()

    def _choose(self):
        path = QFileDialog.getExistingDirectory(self, "Guardar la carpeta del proyecto en", str(self.directory or ""))
        if path:
            self.directory = Path(path)
            self.folder.setText(str(self.directory))
            self.folder.setToolTip(str(self.directory))
            self._destination()

    def _refresh(self):
        entries = self.plan.selected(self.only_used.isChecked(), self.texts.isChecked())
        self.files.clear()
        self.missing = sum(size < 0 for _, size, _ in entries)
        total = sum(max(0, size) for _, size, _ in entries)
        self.summary.setText(f"{len(entries)} archivos · {_size(total)} de medios. "
                             "Los textos y subtítulos editados siempre se incluyen en el proyecto.")
        for path, size, _ in sorted(entries, key=lambda item: item[1] >= 0):
            label = "Falta" if size < 0 else _size(size)
            self.files.addItem(f"{label} · {path.name} · {path.parent}")
            self.files.item(self.files.count() - 1).setToolTip(str(path))
        self._destination()

    def _destination(self):
        self.confirm.setEnabled(False)
        if self.missing:
            self.status.setText(f"Faltan {self.missing} archivos. Restáuralos y vuelve a abrir esta ventana.")
        elif not self.files.count():
            self.status.setText("No hay medios para copiar.")
        elif not self.directory:
            self.status.setText("Elige dónde crear la copia. Para trasladarla, lleva la carpeta completa.")
        else:
            try:
                target = project_folder(self.directory, self.name.text())
            except MediaError as error:
                self.status.setText(str(error))
                return
            self.status.setText(f"Se creará la carpeta {target}")
            self.confirm.setEnabled(True)
