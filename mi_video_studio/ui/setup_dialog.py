from functools import partial

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton,
                               QVBoxLayout)

from ..ai_runtime import install_ai, packaged_worker
from ..component_catalog import PREPARATION_KEYS, get_component, inventory
from ..components import install_ffmpeg
from ..media import Cancelled, Tools, managed_ffmpeg_paths
from ..models import install_model
from .jobs import Jobs
from .model_folders import ModelFolders


REQUIRED_MODELS = tuple(get_component(key).model for key in ("whisper", "whisper-base", "human"))


def setup_inventory(tools):
    return inventory(tools, PREPARATION_KEYS)


def component_status(tools):
    return {item.spec.name: item.ready for item in setup_inventory(tools)}


class SetupDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("Preparar Mi Video Studio")
        self.setMinimumWidth(530)
        self.jobs = Jobs(self)
        self.jobs.finished.connect(self._finished)
        self.jobs.status.connect(self._show_status)
        self.exit_requested = False
        self.basic_mode = False
        layout = QVBoxLayout(self)
        intro = QLabel("Instala los componentes pendientes para abrir el editor. "
                       "Puedes reutilizar los archivos que ya tengas en este equipo. "
                       "Si FFmpeg y FFprobe funcionan, también puedes abrir solo para editar sin modelos de IA.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.checklist = QLabel()
        self.checklist.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.checklist)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.jobs.progress.connect(self.progress.setValue)
        layout.addWidget(self.progress)
        locations = QHBoxLayout()
        self.ffmpeg_folder = self._button(locations, "Buscar FFmpeg…", self._select_ffmpeg)
        self.refresh = self._button(locations, "Volver a comprobar", self._refresh)
        layout.addLayout(locations)
        self.model_folders = ModelFolders(self.window.settings)
        self.model_folders.changed.connect(self._refresh)
        self.model_folders.preferences_imported.connect(self._preferences_imported)
        layout.addWidget(self.model_folders)
        actions = QHBoxLayout()
        self.exit_button = self._button(actions, "Salir", self.reject)
        self.cancel_button = self._button(actions, "Cancelar instalación", self._cancel)
        actions.addStretch()
        self.install = self._button(actions, "Instalar pendientes", self._install_missing)
        self.open_basic = self._button(actions, "Abrir solo para editar", self.accept_basic)
        self.open_basic.setToolTip("Abre el editor con FFmpeg y las funciones de edición. "
                                   "Las funciones de IA se habilitan al preparar sus componentes.")
        self.open_editor = self._button(actions, "Abrir editor", self.accept)
        self.open_editor.setObjectName("accent")
        layout.addLayout(actions)
        self._refresh()

    def _button(self, row, label, handler):
        button = QPushButton(label)
        button.setAutoDefault(False)
        button.clicked.connect(handler)
        row.addWidget(button)
        return button

    def _show_status(self, message):
        self.status.setText(message)

    def _preferences_imported(self):
        reload_settings = getattr(self.window, "reload_settings", None)
        if callable(reload_settings):
            reload_settings()
        self.model_folders.settings = self.window.settings

    def _refresh(self):
        self.window.tools = self.window._detect_tools()
        items = setup_inventory(self.window.tools)
        self.inventory = {item.spec.key: item for item in items}
        pending = [item for item in items if not item.ready]
        self.checklist.setText("\n".join(f"{item.spec.name}   {item.label}" for item in items))
        busy = self.jobs.cancel is not None
        bundled_missing = not self.inventory["ia"].ready and packaged_worker() is not None
        for control in (self.ffmpeg_folder, self.model_folders, self.refresh, self.exit_button):
            control.setEnabled(not busy)
        self.progress.setVisible(busy)
        self.cancel_button.setVisible(busy)
        self.open_editor.setEnabled(not busy and not pending)
        self.open_basic.setEnabled(not busy and self.inventory["ffmpeg"].ready)
        self.install.setEnabled(not busy and bool(pending) and not bundled_missing)
        if bundled_missing:
            self._show_status("Falta el motor incluido. Vuelve a instalar el programa o extrae el ZIP completo.")
        elif not busy:
            size = sum(file.size for item in pending if item.spec.model is not None for file in item.spec.model.files)
            message = f"Modelos pendientes: hasta {size / 1_000_000:.0f} MB de descarga." if size else ""
            if pending and self.inventory["ffmpeg"].ready:
                message = " ".join(filter(None, (message, "Puedes abrir solo para editar y preparar la IA más tarde.")))
            self._show_status(message)

    def _select_ffmpeg(self):
        folder = QFileDialog.getExistingDirectory(self, "Carpeta de FFmpeg y FFprobe")
        if folder:
            tools = Tools.detect(folder)
            if tools is None:
                self._show_status("Selecciona la carpeta que contiene ffmpeg.exe y ffprobe.exe.")
                return
            self.window.settings.setValue("ffmpeg_folder", folder)
            self.window.settings.sync()
            self._refresh()

    def _install_missing(self):
        items = {item.spec.key: item for item in setup_inventory(self.window.tools)}
        tasks = []
        if not items["ffmpeg"].ready:
            repair = any(path.exists() for path in managed_ffmpeg_paths())
            tasks.append((items["ffmpeg"].spec.name, partial(install_ffmpeg, repair=repair)))
        if not items["ia"].ready:
            tasks.append((items["ia"].spec.name, install_ai))
        for key in ("whisper", "whisper-base", "human"):
            if not items[key].ready:
                spec = items[key].spec
                tasks.append((spec.name, partial(install_model, spec.model)))
        if not tasks:
            self._refresh()
            return

        def install(cancel, progress):
            for index, (name, action) in enumerate(tasks):
                if cancel.is_set():
                    raise Cancelled("Instalación cancelada.")
                self.jobs.report_status(cancel, f"Preparando {name}…")
                action(cancel, lambda value: progress((index * 100 + value) // len(tasks)))

        self.progress.setValue(0)
        self.jobs.start(install)
        self._refresh()

    def _finished(self, _, error):
        if self.exit_requested:
            super().reject()
            return
        self._refresh()
        if error is not None:
            self._show_status(str(error))
        elif self.open_editor.isEnabled():
            self._show_status("Todos los componentes están listos.")

    def _cancel(self):
        if self.jobs.cancel is not None:
            self.jobs.cancel.set()

    def accept(self):
        tools = self.window._detect_tools()
        if self.jobs.cancel is None and all(component_status(tools).values()):
            self.window.tools = tools
            self.basic_mode = False
            super().accept()
        else:
            self._refresh()

    def accept_basic(self):
        if self.jobs.cancel is not None:
            return
        tools = self.window._detect_tools()
        if not component_status(tools)["FFmpeg y FFprobe"]:
            self._refresh()
            return
        self.window.tools = tools
        self.basic_mode = True
        super().accept()

    def reject(self):
        if self.jobs.cancel is not None:
            self.exit_requested = True
            self._cancel()
        else:
            super().reject()
