from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QVBoxLayout, QWidget)

from ..media import MediaError, components_root
from ..models import set_shared_models_folder, shared_models_folder


class ModelFolders(QWidget):
    changed = Signal()
    preferences_imported = Signal()

    def __init__(self, settings=None):
        super().__init__()
        self.settings = settings
        self.transfer_dialog = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        location = QHBoxLayout()
        location.addWidget(QLabel("Carpeta vinculada"))
        self.location = QLineEdit()
        self.location.setAccessibleName("Carpeta vinculada de modelos")
        self.location.setReadOnly(True)
        self.location.setPlaceholderText("Sin carpeta vinculada")
        location.addWidget(self.location, 1)
        layout.addLayout(location)
        row = QHBoxLayout()
        self.choose = QPushButton("Usar modelos existentes…")
        self.choose.clicked.connect(self._choose)
        self.open_local = QPushButton("Abrir carpeta local")
        self.open_local.clicked.connect(self._open_local)
        self.detach = QPushButton("Desvincular")
        self.detach.setToolTip("Deja de usar la carpeta vinculada y conserva todos sus archivos.")
        self.detach.clicked.connect(lambda: self._set_folder(None))
        for control in (self.choose, self.open_local, self.detach):
            control.setAutoDefault(False)
            row.addWidget(control)
        layout.addLayout(row)
        transfer_row = QHBoxLayout()
        self.transfer = QPushButton("Traslado sin internet…")
        self.transfer.setAutoDefault(False)
        self.transfer.setToolTip("Exporta o importa modelos y preferencias portables por separado.")
        self.transfer.clicked.connect(self._open_transfer)
        transfer_row.addWidget(self.transfer)
        transfer_row.addStretch()
        layout.addLayout(transfer_row)
        self._refresh()

    def _refresh(self):
        shared = shared_models_folder()
        self.detach.setEnabled(shared is not None)
        path = str(shared) if shared else ""
        self.location.setText(path)
        self.location.setToolTip(path)
        self.location.setCursorPosition(0)

    def _choose(self):
        initial = shared_models_folder() or components_root()
        folder = QFileDialog.getExistingDirectory(self, "Carpeta con modelos de Mi Video Studio", str(initial))
        if folder:
            self._set_folder(folder)

    def _set_folder(self, folder):
        try:
            set_shared_models_folder(folder)
        except (OSError, MediaError) as error:
            QMessageBox.warning(self, "Carpeta de modelos", str(error))
        else:
            self._refresh()
            self.changed.emit()

    def _open_local(self):
        path = components_root() / "models"
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            QMessageBox.warning(self, "Carpeta de modelos", str(error))
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _open_transfer(self):
        from .transfer_dialog import TransferDialog

        dialog = TransferDialog(self, self.settings)
        dialog.models_changed.connect(self._transfer_models_changed)
        dialog.preferences_imported.connect(self.preferences_imported)
        self.transfer_dialog = dialog
        try:
            dialog.exec()
        finally:
            self.transfer_dialog = None
            dialog.deleteLater()

    def _transfer_models_changed(self):
        self._refresh()
        self.changed.emit()
