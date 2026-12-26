from pathlib import Path

from PySide6.QtCore import QLockFile, QSettings, QSignalBlocker, Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QHeaderView, QInputDialog, QLabel, QMessageBox, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from ..brand_dictionary import Rule, apply_suggestions, read_profiles, suggestions, validate_rules, write_profiles
from ..subtitles import format_time

SETTINGS_KEY = "captions/brandDictionaries"


class DictionaryDialog(QDialog):
    def __init__(self, parent, settings):
        saved = settings.value(SETTINGS_KEY, "", str)
        profiles, active = read_profiles(saved)
        super().__init__(parent)
        self.setWindowTitle("Diccionario de marcas")
        self.resize(560, 370)
        self.settings = settings
        self.saved = saved
        self.profiles = profiles
        layout = QVBoxLayout(self)
        form = QFormLayout()
        choice = QHBoxLayout()
        self.profile = QComboBox()
        choice.addWidget(self.profile, 1)
        create = QPushButton("Nuevo perfil…")
        create.clicked.connect(self._create)
        choice.addWidget(create)
        self.remove = QPushButton("Quitar perfil")
        self.remove.clicked.connect(self._remove)
        choice.addWidget(self.remove)
        form.addRow("Perfil activo", choice)
        layout.addLayout(form)
        hint = QLabel("Las reglas del perfil activo se ofrecen al generar subtítulos automáticos. "
                      "Escribe una palabra oída y la grafía deseada en cada fila.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.rules = QTableWidget(0, 2)
        self.rules.setHorizontalHeaderLabels(("Palabra oída", "Grafía deseada"))
        self.rules.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.rules.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        layout.addWidget(self.rules)
        actions = QHBoxLayout()
        self.add_rule = QPushButton("Añadir regla")
        self.add_rule.clicked.connect(self._add_rule)
        actions.addWidget(self.add_rule)
        self.remove_rule = QPushButton("Quitar reglas seleccionadas")
        self.remove_rule.clicked.connect(self._remove_rules)
        actions.addWidget(self.remove_rule)
        actions.addStretch()
        layout.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Guardar diccionarios")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.profile.currentIndexChanged.connect(self._switch)
        self._populate(active)

    def _populate(self, active):
        with QSignalBlocker(self.profile):
            self.profile.clear()
            self.profile.addItem("Sin diccionario activo")
            for name in self.profiles:
                self.profile.addItem(name, name)
            self.profile.setCurrentIndex(max(0, self.profile.findData(active)))
        self._show(active)

    def _show(self, name):
        self.displayed = name
        enabled = name is not None
        for widget in (self.rules, self.remove, self.add_rule, self.remove_rule):
            widget.setEnabled(enabled)
        values = self.profiles.get(name, ())
        self.rules.setRowCount(len(values))
        for row, rule in enumerate(values):
            self.rules.setItem(row, 0, QTableWidgetItem(rule.heard))
            self.rules.setItem(row, 1, QTableWidgetItem(rule.desired))

    def _capture(self):
        if self.displayed is None:
            return True
        try:
            values = []
            for row in range(self.rules.rowCount()):
                heard, desired = (self.rules.item(row, col).text().strip() for col in range(2))
                if heard or desired:
                    values.append(Rule(heard, desired))
            validate_rules(values)
        except ValueError as error:
            QMessageBox.warning(self, "Diccionario de marcas", str(error))
            return False
        self.profiles[self.displayed] = tuple(values)
        return True

    def _switch(self):
        if self._capture():
            self._show(self.profile.currentData())
        else:
            with QSignalBlocker(self.profile):
                self.profile.setCurrentIndex(max(0, self.profile.findData(self.displayed)))

    def _create(self):
        if not self._capture():
            return
        name, accepted = QInputDialog.getText(self, "Nuevo perfil", "Nombre del perfil")
        name = name.strip()
        if not accepted or not name:
            return
        if len(name.splitlines()) != 1 or any(existing.casefold() == name.casefold() for existing in self.profiles):
            QMessageBox.warning(self, "Nuevo perfil", "Escribe un nombre distinto en una sola línea.")
            return
        self.profiles[name] = ()
        self._populate(name)

    def _remove(self):
        del self.profiles[self.displayed]
        self._populate(None)

    def _add_rule(self):
        row = self.rules.rowCount()
        self.rules.insertRow(row)
        for col in range(2):
            self.rules.setItem(row, col, QTableWidgetItem(""))
        cell = self.rules.item(row, 0)
        self.rules.setCurrentItem(cell)
        self.rules.editItem(cell)

    def _remove_rules(self):
        for row in sorted({item.row() for item in self.rules.selectedItems()}, reverse=True):
            self.rules.removeRow(row)

    def accept(self):
        if not self._capture():
            return
        data = write_profiles(self.profiles, self.displayed)
        settings_path = Path(self.settings.fileName())
        try:
            settings_path.parent.mkdir(parents=True, exist_ok=True)
            lock = QLockFile(str(settings_path) + ".brand.lock")
            if not lock.tryLock(0):
                raise ValueError("Otra ventana está guardando el diccionario.")
            try:
                self.settings.sync()
                if self.settings.status() != QSettings.Status.NoError:
                    raise ValueError("No se pudo leer el diccionario en este equipo.")
                if self.settings.value(SETTINGS_KEY, "", str) != self.saved:
                    raise ValueError("El diccionario cambió en otra ventana. Vuelve a abrirlo para editar.")
                existed = self.settings.contains(SETTINGS_KEY)
                self.settings.setValue(SETTINGS_KEY, data)
                self.settings.sync()
                if self.settings.status() != QSettings.Status.NoError:
                    if existed:
                        self.settings.setValue(SETTINGS_KEY, self.saved)
                    else:
                        self.settings.remove(SETTINGS_KEY)
                    raise ValueError("No se pudo guardar el diccionario en este equipo.")
            finally:
                lock.unlock()
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Diccionario de marcas", str(error))
            return
        super().accept()


class DictionaryReviewDialog(QDialog):
    def __init__(self, parent, cues, found, profile, *, recognized):
        super().__init__(parent)
        self.setWindowTitle("Revisar sugerencias de marcas")
        self.resize(720, 400)
        self.cues = cues
        self.found = found
        self.result_cues = cues
        layout = QVBoxLayout(self)
        label = QLabel(f"Perfil {profile}. Marca las sugerencias que quieres aplicar.")
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        self.table = QTableWidget(len(found), 5)
        self.table.setHorizontalHeaderLabels(("Aplicar", "Inicio de fila", "Texto oído", "Sugerencia", "Subtítulo"))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        for row, change in enumerate(found):
            cue = cues[change.row]
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
            check.setCheckState(Qt.CheckState.Unchecked)
            self.table.setItem(row, 0, check)
            context = cue.text[:change.start] + f"⟦{change.heard}⟧" + cue.text[change.end:]
            for col, value in enumerate((format_time(cue.start), change.heard, change.desired, context), 1):
                self.table.setItem(row, col, QTableWidgetItem(value))
        layout.addWidget(self.table)
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.apply = actions.button(QDialogButtonBox.StandardButton.Ok)
        self.apply.setText("Aplicar selección")
        self.apply.setEnabled(False)
        if len(found) > 1:
            select_all = actions.addButton("Marcar todas", QDialogButtonBox.ButtonRole.ActionRole)
            select_all.clicked.connect(self._select_all)
        actions.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        if recognized:
            keep = actions.addButton("Conservar texto reconocido", QDialogButtonBox.ButtonRole.ActionRole)
            keep.clicked.connect(self._keep)
        layout.addWidget(actions)
        actions.accepted.connect(self.accept)
        actions.rejected.connect(self.reject)
        self.table.itemChanged.connect(self._selection_changed)

    def _checked(self):
        return [change for row, change in enumerate(self.found)
                if self.table.item(row, 0).checkState() == Qt.CheckState.Checked]

    def _selection_changed(self):
        self.apply.setEnabled(bool(self._checked()))

    def _select_all(self):
        with QSignalBlocker(self.table):
            for row in range(len(self.found)):
                self.table.item(row, 0).setCheckState(Qt.CheckState.Checked)
        self._selection_changed()

    def _keep(self):
        super().accept()

    def accept(self):
        selected = self._checked()
        if selected:
            try:
                self.result_cues = apply_suggestions(self.cues, selected)
            except ValueError as error:
                QMessageBox.warning(self, "Sugerencias de marcas", str(error))
                return
            super().accept()


def edit_dictionary(parent, settings):
    try:
        dialog = DictionaryDialog(parent, settings)
    except ValueError as error:
        QMessageBox.warning(parent, "Diccionario de marcas", str(error))
        return
    dialog.exec()
    dialog.deleteLater()


def review_dictionary(parent, settings, cues, *, recognized=False):
    if settings is None:
        return cues
    try:
        profiles, active = read_profiles(settings.value(SETTINGS_KEY, "", str))
    except ValueError as error:
        QMessageBox.warning(parent, "Diccionario de marcas", str(error))
        return cues
    found = suggestions(cues, profiles[active]) if active else ()
    if not found:
        if not recognized:
            message = ("No hay coincidencias con el perfil activo." if active else
                       "Activa un perfil en Herramientas de IA → Diccionario de marcas…")
            QMessageBox.information(parent, "Sugerencias de marcas", message)
        return cues
    dialog = DictionaryReviewDialog(parent, cues, found, active, recognized=recognized)
    result = dialog.result_cues if dialog.exec() else None
    dialog.deleteLater()
    return result
