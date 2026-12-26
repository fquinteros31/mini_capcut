import json
from dataclasses import asdict, dataclass
from functools import partial

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QInputDialog, QMenu, QMessageBox, QPushButton

from ..edit_settings import ASPECTS, EXPORT_EDGES, EXPORT_FRAME_RATES, H264Encoder, valid_custom_size


@dataclass(frozen=True)
class ExportProfile:
    aspect: str
    edge: int
    fps: int
    encoder: str | None = None
    custom_width: int = 0
    custom_height: int = 0

    def __post_init__(self):
        custom = (self.custom_width, self.custom_height)
        if not (isinstance(self.aspect, str) and self.aspect in ASPECTS
                and type(self.edge) is int and self.edge in (0, *EXPORT_EDGES)
                and type(self.fps) is int and self.fps in EXPORT_FRAME_RATES
                and (self.encoder is None or self.encoder in tuple(H264Encoder))
                and (custom == (0, 0) or valid_custom_size(*custom))):
            raise ValueError("El perfil contiene ajustes de exportación inválidos.")


PREDEFINED = {
    "Vertical 1080p (9:16)": ExportProfile("9:16", 1080, 30),
    "Horizontal 1080p (16:9)": ExportProfile("16:9", 1080, 30),
    "Sugerencia Reels · 1080 × 1920": ExportProfile("9:16", 1080, 30),
    "Sugerencia TikTok · 1080 × 1920": ExportProfile("9:16", 1080, 30),
    "Sugerencia Facebook · 1920 × 1080": ExportProfile("16:9", 1080, 30),
    "Sugerencia YouTube · 1920 × 1080": ExportProfile("16:9", 1080, 30),
}
SETTINGS_KEY = "export/profiles"


class ExportProfiles(QPushButton):
    def __init__(self, window):
        super().__init__("Perfiles de exportación", window)
        self.window = window
        self.setToolTip("Elige o guarda los ajustes que utilizará Exportar MP4")
        self.entries = QMenu(self)
        self.entries.aboutToShow.connect(self._populate)
        self.setMenu(self.entries)

    def saved_profiles(self):
        try:
            values = json.loads(self.window.settings.value(SETTINGS_KEY, "{}", str))
        except (TypeError, ValueError):
            return {}
        if not isinstance(values, dict):
            return {}
        profiles = {}
        for name, data in values.items():
            try:
                profiles[name] = ExportProfile(**data)
            except (TypeError, ValueError):
                continue
        return profiles

    def _populate(self):
        self.entries.clear()
        profiles = self.saved_profiles()
        for heading, entries in (("Predefinidos y sugerencias para redes (orientativas, no límites oficiales)",
                                  PREDEFINED), ("Guardados", profiles)):
            if entries:
                self.entries.addSection(heading)
                for name, profile in entries.items():
                    self.entries.addAction(name.replace("&", "&&"), partial(self.apply, name, profile))
        self.entries.addSeparator()
        self.entries.addAction("Guardar configuración actual…", self.save)
        self.entries.addAction("Quitar perfil guardado…", self.remove).setEnabled(bool(profiles))

    def apply(self, name, profile):
        if self.window.apply_export_profile(profile):
            self.window.statusBar().showMessage(f"Perfil aplicado · {name}")

    def _store(self, profiles):
        settings = self.window.settings
        settings.setValue(SETTINGS_KEY, json.dumps({name: asdict(profile) for name, profile in profiles.items()},
                                                   ensure_ascii=False))
        settings.sync()
        if settings.status() != QSettings.Status.NoError:
            QMessageBox.warning(self, "Perfiles de exportación", "No se pudieron guardar los perfiles en este equipo.")
            return False
        return True

    def save(self):
        name, accepted = QInputDialog.getText(self, "Guardar perfil", "Nombre del perfil")
        name = name.strip()
        if not accepted or not name:
            return
        profiles = self.saved_profiles()
        if name in profiles and QMessageBox.question(self, "Reemplazar perfil", f"¿Reemplazar el perfil «{name}»?") != (
                QMessageBox.StandardButton.Yes):
            return
        inspector = self.window.inspector
        width, height = inspector.custom_size_values()
        try:
            profiles[name] = ExportProfile(inspector.aspect.currentData(), inspector.edge.currentData(),
                                           inspector.fps.currentData(), inspector.export_encoder.currentData(),
                                           width, height)
        except ValueError as error:
            QMessageBox.warning(self, "Guardar perfil", str(error))
            return
        if self._store(profiles):
            self.window.statusBar().showMessage(f"Perfil guardado · {name}")

    def remove(self):
        profiles = self.saved_profiles()
        if not profiles:
            return
        name, accepted = QInputDialog.getItem(self, "Quitar perfil guardado", "Perfil", list(profiles), editable=False)
        if accepted:
            del profiles[name]
            if self._store(profiles):
                self.window.statusBar().showMessage(f"Perfil quitado · {name}")
