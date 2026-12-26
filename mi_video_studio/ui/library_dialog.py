from dataclasses import replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox,
                               QPushButton, QScrollArea, QSplitter, QToolButton, QVBoxLayout)

from ..library import remove_entry, update_entry
from ..media import MediaError
from ..project_copy import project_folder
from .dialogs import apply_buttons
from .meme_preview import MemePreview
from .search import search_key


ADD_KEYED = "Añadir quitando el verde"
ADD_CUSTOM_KEY = "Añadir aplicando chroma"
ADD_ORIGINAL = "Añadir conservando el fondo"
FAVORITES_KEY = "library/favorites"
RECENT_USE_KEY = "library/recent_use"
EXPORT_LIBRARY = 3
IMPORT_LIBRARY = 4


class LibraryPreferences:
    def __init__(self, settings):
        self.settings = settings

    def _identifiers(self, key):
        return tuple(dict.fromkeys(value for value in self.settings.value(key, [], list)
                                   if isinstance(value, str) and value))

    def favorites(self):
        return set(self._identifiers(FAVORITES_KEY))

    def recent_use(self):
        return self._identifiers(RECENT_USE_KEY)

    def set_favorite(self, identifier, favorite):
        current = self.favorites()
        if favorite:
            current.add(identifier)
        else:
            current.discard(identifier)
        self.settings.setValue(FAVORITES_KEY, sorted(current))

    def record_use(self, identifier):
        self.settings.setValue(RECENT_USE_KEY, list(dict.fromkeys((identifier, *self.recent_use()))))

    def forget(self, identifier):
        for key in (FAVORITES_KEY, RECENT_USE_KEY):
            current = self._identifiers(key)
            if identifier in current:
                self.settings.setValue(key, [entry for entry in current if entry != identifier])


class LibraryMetadataDialog(QDialog):
    def __init__(self, parent, name, category="", tags="", *, chroma=False, key=None):
        super().__init__(parent)
        self.setWindowTitle("Datos del meme")
        layout = QFormLayout(self)
        self.name = QLineEdit(name)
        self.category = QLineEdit(category)
        self.tags = QLineEdit(tags)
        for label, widget in (("Nombre", self.name), ("Categoría", self.category), ("Etiquetas", self.tags)):
            layout.addRow(label, widget)
        self.chroma = QCheckBox(f"Aplicar chroma {key.color} al añadir" if key else "Quitar fondo verde al añadir")
        self.chroma.setChecked(chroma)
        layout.addRow(self.chroma)
        layout.addRow(apply_buttons(self))

    def fields(self):
        return {"name": self.name.text().strip(), "category": self.category.text().strip(),
                "tags": self.tags.text().strip(), "chroma": self.chroma.isChecked()}

    def accept(self):
        if not self.name.text().strip():
            QMessageBox.warning(self, "Datos del meme", "Ingresa un nombre para este elemento.")
            return
        super().accept()


class LibraryExportDialog(QDialog):
    def __init__(self, parent, cards, selected):
        super().__init__(parent)
        self.directory = None
        self.setWindowTitle("Exportar biblioteca")
        self.resize(475, 390)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Marca las fichas que quieres llevar a una carpeta nueva."))
        self.items = QListWidget()
        self.items.setAccessibleName("Fichas que se exportarán")
        for card in cards:
            entry = card.entry
            item = QListWidgetItem(f"{entry.name} · {entry.category}" if entry.category else entry.name, self.items)
            item.setData(Qt.ItemDataRole.UserRole, entry)
            item.setCheckState(Qt.CheckState.Checked if card == selected else Qt.CheckState.Unchecked)
        layout.addWidget(self.items, 1)
        selection = QHBoxLayout()
        for label, checked in (("Marcar todas", True), ("Desmarcar todas", False)):
            button = QPushButton(label)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _, value=checked: self._check_all(value))
            selection.addWidget(button)
        selection.addStretch()
        layout.addLayout(selection)
        form = QFormLayout()
        self.name = QLineEdit("Biblioteca de memes")
        self.name.setMaxLength(100)
        form.addRow("Nombre de la carpeta nueva", self.name)
        choose = QPushButton("Elegir destino…")
        choose.setAutoDefault(False)
        choose.clicked.connect(self._choose)
        form.addRow(choose)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        form.addRow(self.status)
        layout.addLayout(form)
        buttons = apply_buttons(self)
        self.confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm.setText("Exportar fichas")
        layout.addWidget(buttons)
        self.items.itemChanged.connect(self._destination)
        self.name.textChanged.connect(self._destination)
        self._destination()

    def _check_all(self, checked):
        with QSignalBlocker(self.items):
            for index in range(self.items.count()):
                self.items.item(index).setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self._destination()

    def selected(self):
        return tuple(item.data(Qt.ItemDataRole.UserRole) for item in
                     (self.items.item(index) for index in range(self.items.count()))
                     if item.checkState() == Qt.CheckState.Checked)

    def _choose(self):
        path = QFileDialog.getExistingDirectory(self, "Guardar la carpeta de la biblioteca en", str(self.directory or ""))
        if path:
            self.directory = Path(path)
            self._destination()

    def _destination(self, *_):
        self.confirm.setEnabled(False)
        if not self.directory:
            self.status.setText("Elige dónde crear la carpeta de la biblioteca.")
            return
        try:
            target = project_folder(self.directory, self.name.text())
        except MediaError as error:
            self.status.setText(str(error))
            return
        self.status.setText(str(target))
        self.confirm.setEnabled(bool(self.selected()))


class LibraryDialog(QDialog):
    def __init__(self, parent, scan, can_save, *, can_overlay, preferences, tools, fps):
        super().__init__(parent)
        self.cards = list(scan.cards)
        self.issues = list(scan.issues)
        self.chosen = None
        self.chosen_chroma = False
        self.chosen_overlay = None
        self.export_request = None
        self.import_directory = None
        self.closing_result = None
        self.can_overlay = can_overlay
        self.preferences = preferences
        self.setWindowTitle("Biblioteca de memes")
        self.resize(880, 520)
        layout = QVBoxLayout(self)
        self.issue_toggle = QToolButton()
        self.issue_toggle.setCheckable(True)
        self.issue_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.issue_toggle.toggled.connect(self._toggle_issues)
        layout.addWidget(self.issue_toggle)
        self.issue_list = QListWidget()
        self.issue_list.setAccessibleName("Incidencias de la biblioteca")
        self.issue_list.setMaximumHeight(115)
        self.issue_list.setWordWrap(True)
        layout.addWidget(self.issue_list)
        self._refresh_issues()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar por nombre, categoría o etiqueta")
        self.search.setAccessibleName("Buscar en la biblioteca de memes")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._refresh)
        layout.addWidget(self.search)
        filters = QHBoxLayout()
        self.category = QComboBox()
        self.category.setAccessibleName("Filtrar por categoría")
        self.category.currentIndexChanged.connect(self._refresh)
        self.favorites_only = QCheckBox("Solo favoritos")
        self.favorites_only.toggled.connect(self._refresh)
        self.order = QComboBox()
        self.order.setAccessibleName("Orden de la biblioteca de memes")
        self.order.addItem("Por nombre", False)
        self.order.addItem("Por uso reciente", True)
        self.order.currentIndexChanged.connect(self._refresh)
        filters.addWidget(self.category, 1)
        filters.addWidget(self.favorites_only)
        filters.addWidget(self.order)
        layout.addLayout(filters)
        self.items = QListWidget()
        self.items.setAccessibleName("Memes de la biblioteca")
        self.items.setIconSize(QSize(104, 58))
        self.items.itemActivated.connect(self._use)
        self.items.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.items.customContextMenuRequested.connect(self._menu)
        browser = QSplitter(Qt.Orientation.Horizontal)
        browser.setChildrenCollapsible(False)
        browser.addWidget(self.items)
        self.preview = MemePreview(tools, fps, can_overlay, self)
        preview_scroll = QScrollArea()
        preview_scroll.setFrameShape(QFrame.Shape.NoFrame)
        preview_scroll.setWidgetResizable(True)
        preview_scroll.setMinimumWidth(250)
        preview_scroll.verticalScrollBar().setAccessibleName("Desplazar la vista previa del meme")
        preview_scroll.setWidget(self.preview)
        browser.addWidget(preview_scroll)
        browser.setStretchFactor(0, 1)
        browser.setStretchFactor(1, 1)
        layout.addWidget(browser, 1)
        self.items.currentItemChanged.connect(self._selection_changed)
        self.preview.controls_changed.connect(self._controls)
        self.preview.idle.connect(self._preview_idle)
        bottom = QHBoxLayout()
        save = QPushButton("Guardar medio seleccionado…")
        save.setEnabled(can_save)
        save.clicked.connect(lambda: self.done(2))
        bottom.addWidget(save)
        bottom.addStretch()
        self.favorite = QPushButton("Favorito")
        self.favorite.setCheckable(True)
        self.favorite.setAccessibleName("Marcar el meme como favorito")
        self.favorite.clicked.connect(self._toggle_favorite)
        bottom.addWidget(self.favorite)
        self.use = QPushButton("Añadir al proyecto")
        self.edit = QPushButton("Editar…")
        self.remove = QPushButton("Quitar…")
        for button, handler in ((self.use, self._use), (self.edit, self._edit), (self.remove, self._remove)):
            button.clicked.connect(handler)
            bottom.addWidget(button)
        layout.addLayout(bottom)
        transfer = QHBoxLayout()
        self.export_button = QPushButton("Exportar biblioteca…")
        self.export_button.clicked.connect(self._export)
        transfer.addWidget(self.export_button)
        self.import_button = QPushButton("Importar biblioteca…")
        self.import_button.clicked.connect(self._import)
        self.import_button.setEnabled(tools is not None)
        if tools is None:
            self.import_button.setToolTip("Configura FFmpeg para verificar los medios importados.")
        transfer.addWidget(self.import_button)
        transfer.addStretch()
        layout.addLayout(transfer)
        self._refresh_categories()
        self._refresh()

    def _selection(self):
        item = self.items.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _selection_changed(self, *_):
        self.preview.select(self._selection())
        self._controls()

    def _controls(self, *_):
        card = self._selection()
        self.export_button.setEnabled(any(not current.asset_error for current in self.cards))
        self.edit.setEnabled(card is not None)
        self.remove.setEnabled(card is not None)
        self.favorite.setEnabled(card is not None)
        self.favorite.setChecked(bool(card and card.entry.identifier in self.preferences.favorites()))
        enabled_chroma = card is not None and self.preview.chroma.isChecked()
        self.use.setEnabled(card is not None and not card.asset_error and (not enabled_chroma or self.can_overlay))
        self.use.setText(self._keyed_label(card) if enabled_chroma else "Añadir al proyecto")
        hint = card.asset_error if card else ""
        if not hint and enabled_chroma and not self.can_overlay:
            hint = "Añade un video principal para superponer y aplicar chroma."
        self.use.setToolTip(hint)

    def _toggle_issues(self, expanded):
        self.issue_toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.issue_list.setVisible(expanded and bool(self.issues))

    def _refresh_issues(self):
        self.issue_list.clear()
        for issue in self.issues:
            self.issue_list.addItem(f"{issue.filename} · {issue.message}")
        self.issue_toggle.setVisible(bool(self.issues))
        count = len(self.issues)
        self.issue_toggle.setText("1 incidencia en la biblioteca" if count == 1 else
                                  f"{count} incidencias en la biblioteca")
        self._toggle_issues(self.issue_toggle.isChecked())

    def _refresh_categories(self):
        selected = self.category.currentData()
        categories = {}
        for card in self.cards:
            name = card.entry.category.strip()
            categories.setdefault(search_key(name), name or "Sin categoría")
        with QSignalBlocker(self.category):
            self.category.clear()
            self.category.addItem("Todas las categorías", None)
            for key in sorted(categories):
                self.category.addItem(categories[key], key)
            self.category.setCurrentIndex(max(0, self.category.findData(selected)))

    def _refresh(self, *_):
        phrase = search_key(self.search.text().strip())
        category = self.category.currentData()
        favorites = self.preferences.favorites()
        recent = {identifier: index for index, identifier in enumerate(self.preferences.recent_use())}

        def sort_key(card):
            entry = card.entry
            rank = recent.get(entry.identifier, len(recent)) if self.order.currentData() else 0
            return rank, search_key(entry.name), search_key(entry.category), entry.identifier

        selected = self._selection()
        with QSignalBlocker(self.items):
            self.items.clear()
            for card in sorted(self.cards, key=sort_key):
                entry = card.entry
                is_favorite = entry.identifier in favorites
                if self.favorites_only.isChecked() and not is_favorite:
                    continue
                if category is not None and search_key(entry.category.strip()) != category:
                    continue
                if phrase and phrase not in search_key(f"{entry.name} {entry.category} {entry.tags}"):
                    continue
                label = f"{entry.name} · {entry.category}" if entry.category else entry.name
                if is_favorite:
                    label = f"★ {label}"
                if card.asset_error:
                    label += " · Medio no disponible"
                elif entry.chroma:
                    key = entry.settings.chroma_settings if entry.settings else None
                    label += f" · Chroma {key.color} al añadir" if key else " · Quita el verde al añadir"
                item = QListWidgetItem(label)
                if card.thumbnail is not None:
                    item.setIcon(QIcon(str(card.thumbnail)))
                item.setToolTip(card.asset_error or entry.tags)
                item.setData(Qt.ItemDataRole.UserRole, card)
                self.items.addItem(item)
                if selected and selected.entry.identifier == entry.identifier:
                    self.items.setCurrentItem(item)
            if self.items.count() and self.items.currentItem() is None:
                self.items.setCurrentRow(0)
        self._selection_changed()

    def _toggle_favorite(self, checked):
        card = self._selection()
        if card is not None:
            self.preferences.set_favorite(card.entry.identifier, checked)
            self._refresh()

    def _export(self):
        dialog = LibraryExportDialog(self, [card for card in self.cards if not card.asset_error], self._selection())
        if dialog.exec():
            self.export_request = dialog.selected(), dialog.directory, dialog.name.text()
            self.done(EXPORT_LIBRARY)
        dialog.deleteLater()

    def _import(self):
        directory = QFileDialog.getExistingDirectory(self, "Seleccionar la carpeta que contiene biblioteca.json")
        if directory:
            self.import_directory = Path(directory)
            self.done(IMPORT_LIBRARY)

    def _use(self, *_):
        card = self._selection()
        if card and not card.asset_error:
            chroma = self.preview.chroma.isChecked()
            if chroma and not self.can_overlay:
                QMessageBox.information(self, "Biblioteca de memes", "Añade un video principal para superponer este meme.")
                return
            self._choose(card, chroma)

    def _choose(self, card, chroma):
        if card.asset_error:
            return
        self.chosen = card.entry
        self.chosen_chroma = chroma
        draft = self.preview.draft() if self.preview.card == card else None
        self.chosen_overlay = replace(draft, chroma=chroma) if draft is not None else None
        self.accept()

    @staticmethod
    def _keyed_label(card):
        settings = card.entry.settings
        return ADD_CUSTOM_KEY if settings and settings.chroma_settings is not None else ADD_KEYED

    def _menu(self, position):
        item = self.items.itemAt(position)
        if item is None:
            return
        self.items.setCurrentItem(item)
        card = self._selection()
        menu = QMenu(self)
        original = menu.addAction(ADD_ORIGINAL, partial(self._choose, card, False))
        original.setEnabled(not card.asset_error)
        remove_green = menu.addAction(self._keyed_label(card), partial(self._choose, card, True))
        remove_green.setEnabled(self.can_overlay and not card.asset_error
                                and self.preview.can_apply_chroma())
        menu.exec(self.items.viewport().mapToGlobal(position))
        menu.deleteLater()

    def _edit(self):
        card = self._selection()
        if card is None:
            return
        entry = card.entry
        key = entry.settings.chroma_settings if entry.settings else None
        dialog = LibraryMetadataDialog(self, entry.name, entry.category, entry.tags, chroma=entry.chroma, key=key)
        if dialog.exec():
            try:
                updated = update_entry(replace(entry, **dialog.fields()))
                self.cards[self.cards.index(card)] = replace(card, entry=updated)
                self._refresh_categories()
                self._refresh()
            except (OSError, MediaError, ValueError) as error:
                QMessageBox.warning(self, "Biblioteca de memes", str(error))

    def done(self, result):
        if self.closing_result is None:
            self.closing_result = result
        if not self.preview.stop():
            self.setEnabled(False)
            return
        super().done(self.closing_result)

    def _preview_idle(self):
        if self.closing_result is not None:
            self.done(self.closing_result)

    def _remove(self):
        card = self._selection()
        if card is None or QMessageBox.question(self, "Biblioteca de memes", f"¿Quitar {card.entry.name} de la biblioteca?") != QMessageBox.StandardButton.Yes:
            return
        try:
            remove_entry(card.entry)
            self.cards.remove(card)
            self.preferences.forget(card.entry.identifier)
            self.issues = [issue for issue in self.issues if issue.identifier != card.entry.identifier]
            self._refresh_issues()
            self._refresh_categories()
            self._refresh()
        except (OSError, MediaError) as error:
            QMessageBox.warning(self, "Biblioteca de memes", str(error))
