from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout, QWidget)

from .. import brand_profiles
from ..brand_profiles import BrandPalette, load_profile, new_profile
from ..brand_templates import BRAND_TEMPLATES, build_brand_template
from ..edit_settings import PREVIEW_EDGE
from ..media import MediaError
from ..render import Overlay
from ..titles import TITLE_DESIGNS
from .dialogs import apply_buttons
from .layer_canvas import LayerCanvas


PALETTE_LABELS = (
    ("primary", "Color primario"),
    ("secondary", "Color secundario"),
    ("accent", "Color de acento"),
    ("background", "Color de fondo"),
    ("text", "Color de texto"),
)


class BrandProfileEditDialog(QDialog):
    def __init__(self, parent, profile=None):
        super().__init__(parent)
        self.original = profile
        self.profile = None
        self.logo_source = None
        self.logo_value = profile.logo if profile is not None else None
        self.setWindowTitle("Perfil de marca")
        self.resize(520, 430)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(profile.name if profile else "Mi marca")
        self.name.setMaxLength(60)
        form.addRow("Nombre", self.name)
        palette = profile.palette if profile is not None else BrandPalette()
        self.color_values = {}
        self.colors = {}
        for key, label in PALETTE_LABELS:
            button = QPushButton()
            button.setMinimumWidth(110)
            self.colors[key] = button
            self._set_color(key, getattr(palette, key))
            button.clicked.connect(lambda checked=False, name=key: self._choose_color(name))
            form.addRow(label, button)
        self.style = QComboBox()
        for style in TITLE_DESIGNS:
            self.style.addItem(style)
        self.style.setCurrentText(profile.style if profile else "Clásico")
        form.addRow("Estilo", self.style)
        self.font = QLabel()
        form.addRow("Tipografía", self.font)
        self.style.currentTextChanged.connect(self._style_changed)
        self._style_changed(self.style.currentText())
        logo_row = QHBoxLayout()
        self.logo_label = QLabel(profile.logo if profile and profile.logo else "Sin logo")
        self.logo_label.setTextFormat(Qt.TextFormat.PlainText)
        self.logo_label.setWordWrap(True)
        choose = QPushButton("Elegir logo…")
        choose.setAutoDefault(False)
        choose.clicked.connect(self._choose_logo)
        remove = QPushButton("Quitar logo")
        remove.setAutoDefault(False)
        remove.clicked.connect(self._remove_logo)
        logo_row.addWidget(self.logo_label, 1)
        logo_row.addWidget(choose)
        logo_row.addWidget(remove)
        form.addRow("Logo", logo_row)
        layout.addLayout(form)
        layout.addStretch()
        layout.addWidget(apply_buttons(self))

    def _style_changed(self, style):
        self.font.setText(_design_font(style))

    def _set_color(self, key, value):
        self.color_values[key] = value.upper()
        button = self.colors.get(key)
        if button is not None:
            button.setText(self.color_values[key])
            button.setStyleSheet(f"border-left: 18px solid {self.color_values[key]}")

    def set_color(self, key, value):
        BrandPalette(**{**self.color_values, key: value})
        self._set_color(key, value)

    def _choose_color(self, key):
        chosen = QColorDialog.getColor(QColor(self.color_values[key]), self, PALETTE_LABELS[
            tuple(item[0] for item in PALETTE_LABELS).index(key)][1])
        if chosen.isValid():
            self.set_color(key, chosen.name())

    def _choose_logo(self):
        path, _ = QFileDialog.getOpenFileName(self, "Elegir logo", "",
                                               "Imágenes (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            self.logo_source = Path(path)
            self.logo_label.setText(path)

    def _remove_logo(self):
        self.logo_source = None
        self.logo_value = None
        self.logo_label.setText("Sin logo")

    def accept(self):
        logo = self.logo_value
        if self.logo_source is not None:
            try:
                logo = brand_profiles.store_logo(self.logo_source)
            except (MediaError, OSError, ValueError) as error:
                QMessageBox.warning(self, "Perfil de marca", str(error))
                return
        try:
            palette = BrandPalette(**self.color_values)
            style = self.style.currentText()
            name = self.name.text().strip()
            if self.original is not None:
                profile = replace(self.original, name=name, palette=palette, font=_design_font(style),
                                  style=style, logo=logo)
            else:
                profile = new_profile(name, palette=palette, style=style, logo=logo)
            brand_profiles.save_profile(profile)
        except (MediaError, OSError, ValueError) as error:
            QMessageBox.warning(self, "Perfil de marca", str(error))
            return
        self.profile = profile
        super().accept()


def _design_font(style):
    return TITLE_DESIGNS[style].font


class BrandTemplateDialog(QDialog):
    def __init__(self, parent, tools, edit, duration=None, profiles=None):
        super().__init__(parent)
        self.tools = tools
        self.edit = edit
        self.duration = float(edit.duration if edit is not None else (duration or 0))
        self._initial_profiles = None if profiles is None else list(profiles)
        self.profiles = []
        self._profile_map = {}
        self.field_values = {}
        self.fields = {}
        self.result = None
        self.profile = None
        self.template_key = None
        self.values = None
        self.preview_edit = None
        self.preview = None
        self.closing = None
        self._logo_media = {}
        self.setWindowTitle("Plantilla de marca")
        self.resize(820, 650)
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Perfil"))
        self.profile_choice = QComboBox()
        self.profile_choice.setAccessibleName("Perfil de marca")
        self.profile_choice.currentIndexChanged.connect(self._update_result)
        top.addWidget(self.profile_choice, 1)
        for text, action in (("Nuevo perfil…", self._new_profile), ("Editar perfil…", self._edit_profile),
                             ("Quitar perfil", self._delete_profile)):
            button = QPushButton(text)
            button.setAutoDefault(False)
            button.clicked.connect(action)
            top.addWidget(button)
            if text == "Editar perfil…":
                self.edit_profile_button = button
            elif text == "Quitar perfil":
                self.delete_profile_button = button
        layout.addLayout(top)
        template_row = QHBoxLayout()
        template_row.addWidget(QLabel("Plantilla"))
        self.template_choice = QComboBox()
        self.template_choice.setAccessibleName("Plantilla de marca")
        for key, template in BRAND_TEMPLATES.items():
            self.template_choice.addItem(template.label, key)
        template_row.addWidget(self.template_choice, 1)
        layout.addLayout(template_row)
        self.description = QLabel()
        self.description.setWordWrap(True)
        layout.addWidget(self.description)
        self.fields_widget = QWidget()
        self.fields_form = QFormLayout(self.fields_widget)
        layout.addWidget(self.fields_widget)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        if tools is not None and edit is not None and edit.base is not None:
            self.preview = LayerCanvas()
            self.preview.setMinimumSize(300, 190)
            self.preview.setAccessibleName("Muestra de la plantilla de marca")
            self.preview.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.preview.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self.preview.idle.connect(self._preview_idle)
            layout.addWidget(self.preview, 1)
        else:
            layout.addStretch(1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = apply_buttons(self)
        self.confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm.setText("Insertar plantilla")
        self.confirm.setEnabled(False)
        layout.addWidget(buttons)
        self._reload_profiles()
        self._load_template_fields(self.template_choice.currentData())
        self.template_choice.currentIndexChanged.connect(self._template_changed)
        self._update_result()

    def _reload_profiles(self, select=None):
        self.profiles = (list(brand_profiles.list_profiles()) if self._initial_profiles is None
                         else list(self._initial_profiles))
        self._profile_map = {profile.identifier: profile for profile in self.profiles}
        with QSignalBlocker(self.profile_choice):
            self.profile_choice.clear()
            for profile in self.profiles:
                self.profile_choice.addItem(f"{profile.name} · {profile.font}", profile.identifier)
            index = self.profile_choice.findData(select) if select else -1
            if index < 0:
                index = 0 if self.profiles else -1
            self.profile_choice.setCurrentIndex(index)
        has_profile = bool(self.profiles)
        self.edit_profile_button.setEnabled(has_profile)
        self.delete_profile_button.setEnabled(has_profile)
        self._update_result()

    def _current_profile(self):
        return self._profile_map.get(self.profile_choice.currentData())

    def _new_profile(self):
        dialog = BrandProfileEditDialog(self)
        if dialog.exec() and dialog.profile is not None:
            self._reload_profiles(dialog.profile.identifier)
        dialog.deleteLater()

    def _edit_profile(self):
        profile = self._current_profile()
        if profile is None:
            return
        dialog = BrandProfileEditDialog(self, profile)
        if dialog.exec() and dialog.profile is not None:
            self._reload_profiles(dialog.profile.identifier)
        dialog.deleteLater()

    def _delete_profile(self):
        profile = self._current_profile()
        if profile is None:
            return
        if QMessageBox.question(self, "Quitar perfil",
                                f"¿Quitar el perfil «{profile.name}»? Los proyectos existentes conservarán sus "
                                "textos y su logo.") != QMessageBox.StandardButton.Yes:
            return
        try:
            brand_profiles.delete_profile(profile)
        except MediaError as error:
            QMessageBox.warning(self, "Quitar perfil", str(error))
            return
        self._reload_profiles()

    def _save_fields(self):
        if self.template_key is not None and self.fields:
            self.field_values[self.template_key] = {key: editor.text() for key, editor in self.fields.items()}

    def _load_template_fields(self, key):
        if key not in BRAND_TEMPLATES:
            return
        self._save_fields()
        self.template_key = key
        self.values = {}
        while self.fields_form.rowCount():
            self.fields_form.removeRow(0)
        self.fields = {}
        template = BRAND_TEMPLATES[key]
        self.description.setText(template.description)
        stored = self.field_values.get(key, {})
        for field in template.fields:
            editor = QLineEdit(stored.get(field.key, field.default))
            editor.setMaxLength(140)
            editor.textChanged.connect(self._update_result)
            self.fields_form.addRow(field.label, editor)
            self.fields[field.key] = editor

    def _template_changed(self, *_):
        key = self.template_choice.currentData()
        if key != self.template_key:
            self._load_template_fields(key)
            self._update_result()

    def _update_result(self, *_):
        profile = self._current_profile()
        if profile is None:
            self.result = None
            self.profile = None
            self.summary.setText("Crea un perfil de marca para usar las plantillas.")
            self.status.clear()
            self.confirm.setEnabled(False)
            if self.preview is not None:
                self.preview.stop()
            return
        values = {key: editor.text() for key, editor in self.fields.items()}
        try:
            result = build_brand_template(self.template_key, profile, values, self.duration)
        except (MediaError, ValueError) as error:
            self.result = None
            self.status.setText(str(error))
            self.confirm.setEnabled(False)
            if self.preview is not None:
                self.preview.stop()
            return
        preview_edit = self.edit
        logo_path = None
        has_preview = preview_edit is not None and preview_edit.base is not None
        if result.logo is not None and profile.logo is not None:
            try:
                logo_path = brand_profiles.logo_path(profile)
                if has_preview:
                    media = self._logo_media.get(logo_path)
                    if media is None:
                        if self.tools is None:
                            raise MediaError("FFmpeg no está disponible para preparar la muestra del logo.")
                        media = self.tools.probe(logo_path)
                        self._logo_media[logo_path] = media
                    layer = Overlay(media, 0, preview_edit.duration, scale=result.logo.scale,
                                    x=result.logo.x, y=result.logo.y, opacity=100)
                    preview_edit = replace(preview_edit, titles=result.titles, edge=PREVIEW_EDGE)
                    preview_edit = preview_edit.with_overlays((*preview_edit.overlays, layer))
            except (MediaError, OSError, ValueError) as error:
                self.result = None
                self.status.setText(str(error))
                self.confirm.setEnabled(False)
                if self.preview is not None:
                    self.preview.stop()
                return
        elif has_preview:
            preview_edit = replace(preview_edit, titles=result.titles, edge=PREVIEW_EDGE)
        if has_preview:
            try:
                preview_edit.validate()
            except (MediaError, ValueError) as error:
                self.result = None
                self.status.setText(str(error))
                self.confirm.setEnabled(False)
                return
        else:
            preview_edit = None
        self.result = result
        self.profile = profile
        self.template_key = self.template_choice.currentData()
        self.values = values
        self.preview_edit = preview_edit
        self.status.clear()
        self.summary.setText(f"{len(result.titles)} textos · "
                             f"{'logo gestionado incluido' if logo_path is not None else 'sin logo'}.")
        self.confirm.setEnabled(True)
        if self.preview is not None and preview_edit.base is not None:
            position = min(max(0.0, preview_edit.duration * 0.55),
                           max(0.0, preview_edit.duration - 1 / preview_edit.fps))
            self.preview.show_scene(self.tools, preview_edit, position, None)

    def accept(self):
        self._update_result()
        if self.result is None:
            return
        super().accept()

    def done(self, result):
        if self.preview is not None:
            self.preview.stop()
            if self.preview.jobs.cancel is not None:
                self.closing = result
                self.setEnabled(False)
                return
        super().done(result)

    def _preview_idle(self):
        if self.closing is not None:
            super().done(self.closing)
