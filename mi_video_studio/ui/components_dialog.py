from enum import IntEnum

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from ..ai_runtime import ai_available, packaged_worker
from ..component_catalog import (STATUS_LABELS, ComponentStatus, MODEL_SPECS, format_bytes, get_component,
                                 inventory, inspect_component)
from ..media import Tools, managed_ffmpeg_paths
from .model_folders import ModelFolders


class ComponentAction(IntEnum):
    SELECT_FFMPEG = 2
    VERIFY_FFMPEG = 3
    INSTALL_FFMPEG = 4
    REPAIR_FFMPEG = 5
    INSTALL_AI = 6
    VERIFY_AI = 7
    INSTALL_WHISPER = 8
    VERIFY_WHISPER = 9
    INSTALL_HUMAN = 10
    VERIFY_HUMAN = 11
    INSTALL_WHISPER_BASE = 12
    VERIFY_WHISPER_BASE = 13
    INSTALL_WHISPER_TINY = 14
    VERIFY_WHISPER_TINY = 15
    INSTALL_WHISPER_MEDIUM = 16
    VERIFY_WHISPER_MEDIUM = 17


MODEL_ACTIONS_BY_KEY = {
    "whisper": (ComponentAction.INSTALL_WHISPER, ComponentAction.VERIFY_WHISPER),
    "whisper-base": (ComponentAction.INSTALL_WHISPER_BASE, ComponentAction.VERIFY_WHISPER_BASE),
    "whisper-tiny": (ComponentAction.INSTALL_WHISPER_TINY, ComponentAction.VERIFY_WHISPER_TINY),
    "whisper-medium": (ComponentAction.INSTALL_WHISPER_MEDIUM, ComponentAction.VERIFY_WHISPER_MEDIUM),
    "human": (ComponentAction.INSTALL_HUMAN, ComponentAction.VERIFY_HUMAN),
}
MODEL_CONTROLS = tuple((spec.model, spec.key, *MODEL_ACTIONS_BY_KEY[spec.key]) for spec in MODEL_SPECS)
MODEL_ACTIONS = {action: (spec.model, spec.key, is_verify)
                 for spec in MODEL_SPECS
                 for action, is_verify in zip(MODEL_ACTIONS_BY_KEY[spec.key], (False, True))}


def _test_date(value):
    return value.replace("T", " ")[:19] if isinstance(value, str) and value else "sin fecha"


def inventory_lines(item):
    location = str(item.location) if item.location is not None else "Sin ubicación detectada"
    if item.location is not None:
        location += " · carpeta vinculada" if item.linked else " · carpeta local"
    lines = [
        f"Estado: {item.label}",
        f"Ubicación: {location}",
        f"Categoría: {item.spec.category}",
        f"Versión: {item.spec.version}",
        f"Licencia registrada: {item.spec.license}",
        f"Espacio requerido: {format_bytes(item.spec.required_bytes)}",
        f"Capacidades: {', '.join(item.spec.capabilities)}",
        f"Acciones: {', '.join(item.spec.actions)}",
    ]
    if item.last_test_at:
        previous = STATUS_LABELS.get(item.last_status, "Prueba")
        detail = f" · {item.last_message}" if item.last_message else ""
        lines.append(f"Última prueba: {_test_date(item.last_test_at)} · {previous}{detail}")
    else:
        lines.append("Última prueba: sin registrar")
    return lines


class ComponentsDialog(QDialog):
    def __init__(self, parent, tools, reports, *, focus=None):
        super().__init__(parent)
        self.setWindowTitle("Componentes y dependencias")
        self.setMinimumWidth(565)
        self.resize(610, 625)
        self.focus_model = focus
        self.tools = tools
        self.reports = reports
        self.inventory = {item.spec.key: item for item in inventory(tools)}
        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        panel = QWidget()
        layout = QVBoxLayout(panel)
        scroll.setWidget(panel)
        outer.addWidget(scroll)

        managed = managed_ffmpeg_paths()
        has_managed = any(path.exists() for path in managed)
        managed_tools = next((candidate for path in managed if (candidate := Tools.detect(path / "bin"))), None)
        if tools:
            state = f"Copia activa: {tools.ffmpeg.parent}"
            if has_managed and managed_tools is None:
                state += "\nLa copia administrada está incompleta."
        elif has_managed:
            state = "Copia administrada incompleta. Requiere reparación."
        else:
            state = "FFmpeg y FFprobe pendientes de instalar o localizar."
        ffmpeg_item = self.inventory["ffmpeg"]
        ffmpeg_text = "\n".join((state, *inventory_lines(ffmpeg_item)))
        self._section(layout, get_component("ffmpeg").name, ffmpeg_text, reports.get("ffmpeg"))
        row = QHBoxLayout()
        self._action(row, "Seleccionar carpeta…", ComponentAction.SELECT_FFMPEG)
        self._action(row, "Verificar", ComponentAction.VERIFY_FFMPEG, enabled=tools is not None)
        if has_managed:
            self._action(row, "Reparar FFmpeg…", ComponentAction.REPAIR_FFMPEG)
        else:
            label = "Instalar copia administrada…" if tools else "Instalar FFmpeg…"
            self._action(row, label, ComponentAction.INSTALL_FFMPEG)
        layout.addLayout(row)

        available = ai_available()
        bundled = packaged_worker() is not None
        if available:
            state = "Faster Whisper y ONNX Runtime detectados."
        elif bundled:
            state = "Falta el motor de IA incluido. Reinstala Mi Video Studio para recuperarlo."
        else:
            state = "Entorno local de IA pendiente de instalar."
        runtime_item = self.inventory["ia"]
        runtime_text = "\n".join((state, *inventory_lines(runtime_item)))
        self._section(layout, get_component("ia").name, runtime_text, reports.get("ia"))
        runtime = QHBoxLayout()
        if not bundled and not available:
            self._action(runtime, "Instalar entorno de IA…", ComponentAction.INSTALL_AI)
        self._action(runtime, "Verificar entorno", ComponentAction.VERIFY_AI, enabled=available)
        runtime.addStretch()
        layout.addLayout(runtime)

        self.model_folders = ModelFolders(getattr(parent, "settings", None))
        self.model_folders.preferences_imported.connect(self._preferences_imported)
        layout.addWidget(self.model_folders)
        self.model_rows = []
        for model, key, install, verify in MODEL_CONTROLS:
            description = self._section(layout, model.label, "", None)
            row = QHBoxLayout()
            verify_button = self._action(row, "Verificar modelo", verify)
            install_button = self._action(row, "", install)
            row.addStretch()
            layout.addLayout(row)
            self.model_rows.append((model, key, description, verify_button, install_button))
        self.model_folders.changed.connect(self._models_changed)
        self._refresh_models()
        if focus is not None:
            target = next((description for model, _, description, _, _ in self.model_rows if model == focus), None)
            if target is not None:
                QTimer.singleShot(0, lambda: scroll.ensureWidgetVisible(target))

        closing = QHBoxLayout()
        closing.addStretch()
        self._action(closing, "Cerrar", QDialog.DialogCode.Rejected)
        outer.addLayout(closing)

    def _models_changed(self):
        for _, key, *_ in self.model_rows:
            self.reports.pop(key, None)
        self.inventory = {item.spec.key: item for item in inventory(self.tools)}
        self._refresh_models()

    def _preferences_imported(self):
        reload_settings = getattr(self.parent(), "reload_settings", None)
        if callable(reload_settings):
            reload_settings()
            self.model_folders.settings = self.parent().settings

    def _refresh_models(self):
        for model, key, description, verify, install in self.model_rows:
            item = self.inventory.get(key) or inspect_component(model)
            description.setText("\n".join(inventory_lines(item)))
            verify.setEnabled(item.location is not None and item.status is not ComponentStatus.MISSING)
            install.setText("Reparar modelo…" if item.status is not ComponentStatus.MISSING
                            else "Descargar modelo…")

    def _section(self, layout, title, description, report):
        heading = QLabel(title)
        heading.setObjectName("heading")
        layout.addWidget(heading)
        text = QLabel("\n".join((description, report)) if report else description)
        text.setTextFormat(Qt.TextFormat.PlainText)
        text.setWordWrap(True)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(text)
        return text

    def _action(self, row, label, code, *, enabled=True):
        button = QPushButton(label)
        button.setEnabled(enabled)
        button.setAutoDefault(False)
        button.clicked.connect(lambda: self.done(int(code)))
        row.addWidget(button)
        return button
