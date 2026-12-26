import json
import os
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QFile, QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMenu, QMessageBox, QPushButton

from ..ai_runtime import background_cache
from ..media import Cancelled, MediaError, components_root, protect_sources, publish_output
from ..projects import (MissingMedia, Project, checked_manifest, find_relinked_media, load_project,
                        referenced_paths, save_project)
from ..project_copy import copy_project, plan_copy, project_folder
from ..render import InvalidSource
from .jobs import Jobs
from .project_copy_dialog import ProjectCopyDialog

FILTER = "Proyecto Mi Video Studio (*.mvs)"
AUTOSAVE_MAX_DELAY = 30_000
RECENT_KEY = "projects/recent"


def _absolute(path):
    return Path(os.path.abspath(path))


def _move_manifest_to_trash(path):
    if os.name == "nt":
        from ctypes import windll, wintypes

        drive_type = windll.kernel32.GetDriveTypeW
        drive_type.argtypes = [wintypes.LPCWSTR]
        drive_type.restype = wintypes.UINT
        if drive_type(path.resolve(strict=True).anchor) != 3:  # DRIVE_FIXED
            return False
    return QFile(str(path)).moveToTrash()


@dataclass(frozen=True)
class RecoveryWrite:
    generation: int
    revision: int
    target: Path
    staged: Path
    name: str
    project: Project


def recovery_label(path):
    try:
        with path.open(encoding="utf-8") as source:
            source.readline(16)
            field = source.readline(1024).strip()
        if field.startswith('"recovery_name":'):
            name, _ = json.JSONDecoder().raw_decode(field.partition(":")[2].lstrip())
            if isinstance(name, str) and name.strip():
                return " ".join(name.split())
    except (OSError, ValueError):
        pass
    return "Copia sin nombre"


class ProjectMenu(QPushButton):
    def __init__(self, window):
        super().__init__("Proyecto", window)
        self.window = window
        self.path = None
        self.dirty = False
        self.loading = False
        self.checkpoints = components_root().parent / ".cache" / "recovery"
        self.checkpoint = self.checkpoints / f"{uuid4().hex}.mvs"
        self.recovered = None
        self.history = [Project()]
        self.saved_snapshot = self.history[0]
        self.history_index = 0
        self.history_timer = QTimer(self)
        self.history_timer.setSingleShot(True)
        self.history_timer.setInterval(300)
        self.history_timer.timeout.connect(self.record_history)
        self.autosave = QTimer(self)
        self.autosave.setSingleShot(True)
        self.autosave.setInterval(1800)
        self.autosave.timeout.connect(self.write_checkpoint)
        self.autosave_deadline = QTimer(self, singleShot=True, interval=AUTOSAVE_MAX_DELAY)
        self.autosave_deadline.timeout.connect(self.write_checkpoint)
        self.recovery_jobs = Jobs(self)
        self.recovery_jobs.finished.connect(self._recovery_written)
        self.recent_jobs = Jobs(self, discard_cancelled=True)
        self.recent_jobs.finished.connect(self._recent_checked)
        self.recent_entries = {}
        self.pending_recents = ()
        self.recovery_generation = 0
        self.recovery_revision = 0
        self.active_recovery = None
        self.pending_recovery = None
        self.close_recovery_revision = None
        self.close_recovery_saved = False
        self.entries = QMenu(self)
        self.entries.addAction("Nuevo", self.new)
        self.entries.addAction("Abrir…", self.choose)
        self.recent = self.entries.addMenu("Recientes")
        self.recovery = self.entries.addMenu("Recuperar copia automática")
        self.recovery.aboutToShow.connect(self._populate_recovery)
        self.entries.addSeparator()
        self.entries.addAction("Guardar", self.save)
        self.entries.addAction("Guardar como…", lambda: self.save(as_new=True))
        self.duplicate_action = self.entries.addAction("Duplicar proyecto…", self.duplicate)
        self.copy_action = self.entries.addAction("Guardar copia con medios…", self.copy_with_media)
        self.rename_action = self.entries.addAction("Renombrar proyecto…", self.rename_project)
        self.trash_action = self.entries.addAction("Enviar proyecto a la papelera…", self.trash_project)
        self.entries.addSeparator()
        self.batch_action = self.entries.addAction("Exportar por lotes…", self.window.open_batch_export)
        self.audio_action = self.entries.addAction("Exportar audio WAV…", self.window.export_audio)
        self.entries.addSeparator()
        self.undo_action = self.entries.addAction("Deshacer", self.undo)
        self.redo_action = self.entries.addAction("Rehacer", self.redo)
        self.entries.aboutToShow.connect(self._populate)
        self.setMenu(self.entries)

    def _populate(self):
        self._populate_recents()
        self.recovery.setEnabled(bool(self._recovery_files()))
        self.record_history()
        self.batch_action.setEnabled(self.window.tools is not None and self.window.jobs.cancel is None)
        self.audio_action.setEnabled(self.window.tools is not None and self.window.jobs.cancel is None
                                     and self.window.inspector.base is not None)
        self.copy_action.setEnabled(bool(self.window.library.count()) and self.window.jobs.cancel is None)
        idle = self.window.jobs.cancel is None
        self.duplicate_action.setEnabled(idle and bool(self.path or self.window.library.count()
                                                      or self.window.timeline.markers))
        self.rename_action.setEnabled(idle and self.path is not None and not self.dirty)
        self.trash_action.setEnabled(self.rename_action.isEnabled())
        self.undo_action.setEnabled(self.history_index > 0)
        self.redo_action.setEnabled(self.history_index + 1 < len(self.history))

    def _recents(self):
        paths = self.window.settings.value(RECENT_KEY, [], list)
        return tuple(dict.fromkeys(_absolute(path) for path in paths if isinstance(path, str) and path.strip()))[:8]

    def _store_recents(self, paths):
        self.window.settings.setValue(RECENT_KEY, [str(path) for path in tuple(dict.fromkeys(paths))[:8]])

    def _populate_recents(self):
        self.recent.clear()
        self.recent_entries.clear()
        paths = self._recents()
        for path in paths:
            parent = self.recent.fontMetrics().elidedText(str(path.parent), Qt.TextElideMode.ElideMiddle, 265)
            menu = self.recent.addMenu(f"{path.name} · {parent}".replace("&", "&&"))
            state = menu.addAction("Comprobando disponibilidad…")
            state.setEnabled(False)
            action = menu.addAction("Abrir proyecto", lambda checked=False, file=path: self.open(file))
            menu.addAction("Quitar de recientes", lambda checked=False, file=path: self._forget(file))
            menu.menuAction().setToolTip(str(path))
            self.recent_entries[path] = state, action
        self.recent.setEnabled(bool(paths))
        self.recent.setToolTipsVisible(True)
        self.pending_recents = paths
        self._check_recents()

    def _check_recents(self):
        if not self.pending_recents or self.recent_jobs.cancel is not None or self.window.close_pending:
            return
        paths, self.pending_recents = self.pending_recents, ()

        def check(cancel, _):
            status = {}
            for path in paths:
                if cancel.is_set():
                    break
                try:
                    status[path] = path.is_file()
                except OSError:
                    status[path] = False
            return status

        self.recent_jobs.start(check)

    def _recent_checked(self, status, error):
        if not error and not self.window.close_pending:
            for path, present in status.items():
                if path in self.recent_entries:
                    label, action = self.recent_entries[path]
                    label.setText("Disponible" if present else "No disponible")
                    action.setEnabled(present)
            self._check_recents()
        self.window._canvas_idle()

    def _forget(self, path):
        self._store_recents(item for item in self._recents() if item != _absolute(path))

    def stop_recent_check(self):
        self.pending_recents = ()
        if self.recent_jobs.cancel is not None:
            self.recent_jobs.cancel.set()

    def stop_timers(self):
        self.history_timer.stop()
        self.autosave.stop()
        self.autosave_deadline.stop()

    def _recovery_files(self):
        copies = []
        for path in self.checkpoints.glob("*.mvs"):
            if path.name.startswith(".pending-"):
                continue
            try:
                copies.append((path.stat().st_mtime, path))
            except OSError:
                continue
        return sorted(copies, reverse=True)[:8]

    def _populate_recovery(self):
        self.recovery.clear()
        for updated, path in self._recovery_files():
            stamp = datetime.fromtimestamp(updated).strftime("%d/%m/%Y %H:%M:%S")
            name = recovery_label(path).replace("&", "&&")
            self.recovery.addAction(f"{name} · {stamp}",
                                    lambda checked=False, file=path: self.open(file, recovery=True))

    def offer_recovery(self):
        if not self.window.isVisible() or not self._recovery_files():
            return
        answer = QMessageBox.question(self.window, "Copias de recuperación disponibles",
                                      "¿Revisar las copias de recuperación guardadas?",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self._populate_recovery()
            self.recovery.popup(self.mapToGlobal(self.rect().bottomLeft()))

    def changed(self):
        if self.loading:
            return
        self.dirty = True
        self._title()
        self.history_timer.start()
        self._schedule_recovery()

    def _schedule_recovery(self):
        if self.pending_recovery is not None:
            self.write_checkpoint()
            return
        self.autosave.start()
        if not self.autosave_deadline.isActive():
            self.autosave_deadline.start()

    def record_history(self):
        if self.loading:
            return
        self.history_timer.stop()
        current = self.window.project_snapshot()
        if current != self.history[self.history_index]:
            self.history = [*self.history[:self.history_index + 1], current][-32:]
            self.history_index = len(self.history) - 1
        self._refresh_dirty(current)

    def _refresh_dirty(self, project):
        dirty = project != self.saved_snapshot
        if self.dirty and not dirty:
            self._clear_checkpoint(keep=self.path)
        self.dirty = dirty
        self._title()

    def undo(self):
        self._restore_history(-1)

    def redo(self):
        self._restore_history(1)

    def _restore_history(self, offset):
        if self.window.jobs.cancel is not None:
            return
        self.record_history()
        position = self.history_index + offset
        if not 0 <= position < len(self.history):
            return
        current = self.history[self.history_index]
        target = self.history[position]
        self.history_index = position
        self.loading = True
        try:
            if replace(current, markers=target.markers) == target:
                self.window.timeline.set_markers(target.markers)
            else:
                self.window.restore_project(target, keep_timeline_view=True)
        finally:
            self.loading = False
        self._refresh_dirty(target)
        if self.dirty:
            self._schedule_recovery()

    def write_checkpoint(self):
        self.autosave.stop()
        self.autosave_deadline.stop()
        if not self.dirty or self.loading or self.close_recovery_revision is not None:
            return None
        self.recovery_revision += 1
        self.pending_recovery = RecoveryWrite(
            self.recovery_generation, self.recovery_revision, self.checkpoint,
            self.checkpoint.with_name(f".pending-{uuid4().hex}.mvs"),
            self.path.stem if self.path else (recovery_label(self.recovered) if self.recovered else "Sin título"),
            self.window.project_snapshot(),
        )
        self._start_recovery()
        return self.recovery_revision

    def _start_recovery(self):
        if self.active_recovery is not None or self.pending_recovery is None:
            return
        write, self.pending_recovery = self.pending_recovery, None
        self.active_recovery = write

        def stage(_cancel, _progress):
            write.target.parent.mkdir(parents=True, exist_ok=True)
            protect_sources(write.target, (*(media.path for media in write.project.media), *write.project.sources))
            save_project(write.staged, write.project, recovery_name=write.name)

        self.recovery_jobs.start(stage)

    def _recovery_written(self, _result, error):
        write = self.active_recovery
        self.active_recovery = None
        current = write.generation == self.recovery_generation and write.target == self.checkpoint
        if current and error is None:
            try:
                publish_output(write.staged, write.target, overwrite=True)
            except OSError as failure:
                error = failure
        try:
            write.staged.unlink(missing_ok=True)
        except OSError as failure:
            self.window.statusBar().showMessage(f"No se pudo retirar la copia temporal. {failure}")
        if current and error is not None:
            self.window.statusBar().showMessage(f"Guardado automático: {error}")
        self._start_recovery()
        if write.revision == self.close_recovery_revision:
            self._finish_close_recovery(current and error is None)
        self.window._canvas_idle()

    def _invalidate_recovery(self):
        self.autosave.stop()
        self.autosave_deadline.stop()
        self.recovery_generation += 1
        self.pending_recovery = None

    def _clear_checkpoint(self, *, keep=None):
        self._invalidate_recovery()
        if keep is not None and self.checkpoint.resolve() == keep.resolve():
            self.checkpoint = self.checkpoint.with_name(f"{uuid4().hex}.mvs")
        else:
            try:
                self.checkpoint.unlink(missing_ok=True)
            except OSError:
                self.window.statusBar().showMessage("La copia de recuperación sigue disponible.")
        self.recovered = None

    def _title(self):
        from .. import APP_NAME

        caption = self.path.stem if self.path else "Sin título"
        self.window.setWindowTitle(f"{APP_NAME} · {caption}{' *' if self.dirty else ''}")

    def _remember(self, target):
        self._store_recents((_absolute(target), *self._recents()))

    def save(self, as_new=False):
        if self.window.jobs.cancel is not None:
            return False
        target = self.path
        overwrite = True
        if target is None or as_new:
            path, _ = QFileDialog.getSaveFileName(self.window, "Guardar proyecto", str(target or "edicion.mvs"), FILTER,
                                                  options=QFileDialog.Option.DontConfirmOverwrite)
            if not path:
                return False
            target = Path(path)
            if not target.suffix:
                target = target.with_suffix(".mvs")
            overwrite = target.exists()
            if overwrite and QMessageBox.question(self.window, "Reemplazar proyecto",
                                                   f"¿Reemplazar {target.name}?") != QMessageBox.StandardButton.Yes:
                return False
        try:
            snapshot = self.window.project_snapshot()
            self.path = save_project(target, snapshot, overwrite=overwrite)
        except (MediaError, OSError, ValueError) as error:
            QMessageBox.warning(self.window, "Guardar proyecto", str(error))
            return False
        self.saved_snapshot = snapshot
        self.dirty = False
        self._clear_checkpoint(keep=self.path)
        self._title()
        self._remember(self.path)
        self.window.statusBar().showMessage(f"Proyecto guardado · {self.path.name}")
        return True

    def copy_with_media(self):
        if self.window.jobs.cancel is not None:
            return
        project = self.window.project_snapshot()
        self.window.run_job("Revisando archivos del proyecto…", lambda cancel, _: plan_copy(project, cancel),
                            self._choose_copy)

    def duplicate(self):
        if self.window.jobs.cancel is not None:
            return
        project = self.window.project_snapshot()
        if self.path is None and project == Project():
            return
        suggested = self.path.with_name(f"{self.path.stem} - copia.mvs") if self.path else "edicion - copia.mvs"
        path, _ = QFileDialog.getSaveFileName(self.window, "Duplicar proyecto (solo manifiesto)", str(suggested),
                                             FILTER, options=QFileDialog.Option.DontConfirmOverwrite)
        if not path:
            return
        target = Path(path)
        if not target.suffix:
            target = target.with_suffix(".mvs")

        def write(cancel, _):
            if cancel.is_set():
                raise Cancelled("Duplicación cancelada.")
            if os.path.lexists(target):
                raise MediaError("Ya existe un archivo con ese nombre. Elige un destino nuevo para la copia.")
            return save_project(target, project)

        def saved(copy):
            self._remember(copy)
            self.window.statusBar().showMessage(f"Proyecto duplicado con referencias a los mismos medios · {copy.name}")

        self.window.run_job("Duplicando el manifiesto del proyecto…", write, saved)

    def _managed_manifest(self):
        self.record_history()
        if self.path is None or self.dirty or self.window.jobs.cancel is not None:
            self.window.statusBar().showMessage("Guarda el proyecto y termina el trabajo en curso.")
            return None
        path = checked_manifest(self.path)
        snapshot = self.window.project_snapshot()
        protect_sources(path, {*referenced_paths(snapshot.edit), *snapshot.sources, *(media.path for media in snapshot.media)})
        return path

    def rename_project(self):
        try:
            path = self._managed_manifest()
            if path is None:
                return
            name, accepted = QInputDialog.getText(self.window, "Renombrar proyecto", "Nombre del proyecto", text=path.stem)
            if not accepted or self._managed_manifest() != path:
                return
            if name.strip().lower().endswith(".mvs"):
                name = name.strip()[:-4]
            try:
                base = project_folder(path.parent, name)
            except MediaError as error:
                raise MediaError("Escribe un nombre de proyecto válido y sin barras.") from error
            target = base.with_name(base.name + ".mvs")
            if target == path:
                return
            if os.path.lexists(target):
                raise MediaError("Ya existe un archivo con ese nombre. Elige otro nombre para el proyecto.")
            if os.name == "nt":
                path.rename(target)
            else:
                manifest = QFile(str(path))
                if not manifest.rename(str(target)):
                    raise MediaError(f"No se pudo renombrar el proyecto. {manifest.errorString()}")
        except (MediaError, OSError, ValueError) as error:
            QMessageBox.warning(self.window, "Renombrar proyecto", str(error))
            return
        self.path = target
        self._forget(path)
        self._remember(target)
        self._title()
        self.window.statusBar().showMessage(f"Proyecto renombrado · {target.name}")

    def trash_project(self):
        try:
            path = self._managed_manifest()
            if path is None:
                return
            buttons = QMessageBox.StandardButton
            if QMessageBox.question(self.window, "Enviar proyecto a la papelera",
                                    f"¿Enviar solo este manifiesto a la papelera?\n{path}\n\n"
                                    "Los archivos de medios permanecen en sus carpetas.",
                                    buttons.Yes | buttons.No, buttons.No) != buttons.Yes:
                return
            if self._managed_manifest() != path:
                return
            if not _move_manifest_to_trash(path):
                raise MediaError("No se pudo usar una papelera segura en esta ubicación. El proyecto se conserva.")
        except (MediaError, OSError, ValueError) as error:
            QMessageBox.warning(self.window, "Enviar proyecto a la papelera", str(error))
            return
        self._forget(path)
        self._show(Project(), None, False)
        self.window.statusBar().showMessage(f"Proyecto enviado a la papelera · {path.name}")

    def _choose_copy(self, plan):
        dialog = ProjectCopyDialog(self.window, plan, self.path)
        try:
            if not dialog.exec():
                return
            folder, name = dialog.directory, dialog.name.text()
            only_used, texts = dialog.only_used.isChecked(), dialog.texts.isChecked()
        finally:
            dialog.deleteLater()
        self.window.run_job("Copiando y verificando archivos…",
                            lambda cancel, progress: copy_project(plan, folder, name, cancel, progress,
                                                                  only_used=only_used, include_text=texts),
                            self._copied)

    def _copied(self, path):
        self._remember(path)
        self.window.statusBar().showMessage(f"Copia guardada en {path.parent}")
        if QMessageBox.question(self.window, "Copia verificada",
                                f"Lleva la carpeta completa «{path.parent.name}» al otro equipo y abre "
                                f"«{path.name}» desde allí.\n\n¿Abrir ahora la carpeta de la copia?",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def ask_pending_changes(self, *, closing=False):
        buttons = QMessageBox.StandardButton
        if not closing:
            return QMessageBox.question(self.window, "Cambios pendientes",
                                        "¿Guardar los cambios del proyecto actual?",
                                        buttons.Save | buttons.Discard | buttons.Cancel, buttons.Save)
        prompt = QMessageBox(self.window)
        prompt.setWindowTitle("Cambios pendientes")
        prompt.setIcon(QMessageBox.Icon.Question)
        prompt.setText("¿Qué quieres hacer con los cambios antes de cerrar?")
        prompt.setInformativeText("Guardar actualiza el proyecto. Conservar una copia permite recuperarla después.")
        prompt.setStandardButtons(buttons.Save | buttons.Discard | buttons.Cancel)
        prompt.button(buttons.Save).setText("Guardar")
        prompt.button(buttons.Discard).setText("Descartar")
        prompt.button(buttons.Cancel).setText("Cancelar")
        keep = prompt.addButton("Cerrar conservando copia", QMessageBox.ButtonRole.ActionRole)
        prompt.setDefaultButton(buttons.Save)
        prompt.setEscapeButton(buttons.Cancel)
        prompt.exec()
        clicked = prompt.clickedButton()
        if clicked is keep:
            choice = "recovery"
        else:
            choice = prompt.standardButton(clicked) if clicked else buttons.Cancel
        prompt.deleteLater()
        return choice

    def prepare_close(self):
        if self.close_recovery_revision is not None:
            return False
        if self.close_recovery_saved:
            return True
        self.record_history()
        if not self.dirty:
            return True
        buttons = QMessageBox.StandardButton
        answer = self.ask_pending_changes(closing=True)
        if answer == buttons.Save:
            return self.save()
        if answer == buttons.Discard:
            self._clear_checkpoint(keep=self.path)
            return True
        if answer != "recovery":
            return False
        self.close_recovery_revision = self.write_checkpoint()
        self.window.setEnabled(False)
        self.window.statusBar().showMessage("Guardando copia de recuperación…")
        return False

    def _finish_close_recovery(self, saved):
        self.window.setEnabled(True)
        if not saved:
            buttons = QMessageBox.StandardButton
            answer = QMessageBox.question(self.window, "No se pudo guardar la copia",
                                          "El proyecto sigue abierto. ¿Guardar como proyecto en otra ubicación?",
                                          buttons.Yes | buttons.Cancel, buttons.Cancel)
            saved = answer == buttons.Yes and self.save(as_new=True)
        self.close_recovery_revision = None
        if saved:
            self.close_recovery_saved = True
            self.window.close()

    def _can_switch(self):
        self.record_history()
        if not self.dirty:
            return True
        buttons = QMessageBox.StandardButton
        answer = self.ask_pending_changes()
        return answer == buttons.Discard or (answer == buttons.Save and self.save())

    def new(self):
        if self._can_switch():
            self._show(Project(), None, False)

    def choose(self):
        path, _ = QFileDialog.getOpenFileName(self.window, "Abrir proyecto", "", FILTER)
        if path:
            self.open(Path(path))

    def open(self, path, recovery=False):
        if self.window.tools is None:
            QMessageBox.information(self.window, "Abrir proyecto", "Configura FFmpeg para volver a localizar y comprobar los medios.")
            return
        if self._can_switch():
            self._load(path, recovery, {})

    def _load(self, path, recovery, replacements):
        tools = self.window.tools

        def restore(cancel, progress):
            try:
                return load_project(path, tools, cancel, progress, replacements)
            except (MissingMedia, InvalidSource) as error:
                return error

        def result(project):
            if isinstance(project, MissingMedia):
                self._offer_relink(path, recovery, replacements, project.paths)
                return
            if isinstance(project, InvalidSource):
                buttons = QMessageBox.StandardButton
                answer = QMessageBox.question(self.window, "Medio incompatible", f"{project}\n\n"
                                              "¿Localizar un archivo que cubra el intervalo del proyecto?",
                                              buttons.Yes | buttons.No, buttons.No)
                if answer == buttons.Yes:
                    self._choose_relinked(path, recovery, replacements, {project.path: ()}, confirm=False)
                return
            self._show(project, path, recovery)
            if replacements:
                self.saved_snapshot = None
                self.changed()
            cache = background_cache().resolve()
            if any(media.path.is_relative_to(cache) for media in project.media):
                buttons = QMessageBox.StandardButton
                answer = QMessageBox.question(
                    self.window, "Recortes de fondo en la caché",
                    "Este proyecto usa recortes guardados en la caché. ¿Crear una copia con sus medios "
                    "para conservarlos juntos?",
                    buttons.Yes | buttons.No, buttons.No,
                )
                if answer == buttons.Yes:
                    self.copy_with_media()

        self.window.run_job("Abriendo proyecto…", restore, result)

    def _offer_relink(self, path, recovery, replacements, missing):
        dialog = QMessageBox(self.window)
        dialog.setWindowTitle("Localizar medios del proyecto")
        dialog.setText(f"Faltan {len(missing)} archivos de medios. Elige cómo localizarlos.")
        folder = dialog.addButton("Buscar en una carpeta…", QMessageBox.ButtonRole.AcceptRole)
        manual = dialog.addButton("Elegir uno por uno…", QMessageBox.ButtonRole.ActionRole)
        cancel = dialog.addButton(QMessageBox.StandardButton.Cancel)
        dialog.setDefaultButton(folder)
        dialog.setEscapeButton(cancel)
        dialog.exec()
        chosen = dialog.clickedButton()
        dialog.deleteLater()
        if chosen is manual:
            self._choose_relinked(path, recovery, replacements, dict.fromkeys(missing, ()))
        elif chosen is folder:
            directory = QFileDialog.getExistingDirectory(self.window, "Buscar medios en una carpeta", str(path.parent))
            if not directory:
                self._cancel_relink()
                return
            tools = self.window.tools
            self.window.run_job("Comprobando los medios de la carpeta…",
                                lambda stop, progress: find_relinked_media(path, directory, missing, replacements,
                                                                          tools, stop, progress),
                                lambda options: self._choose_relinked(path, recovery, replacements, options))
        else:
            self._cancel_relink()

    def _choose_relinked(self, project, recovery, replacements, options, *, confirm=True):
        proposed = dict(replacements)
        selected_paths = set()
        changes = []
        for missing, candidates in options.items():
            original = next((source for source, alternate in proposed.items()
                             if Path(alternate).resolve() == missing), missing)
            matches = [media.path for media in candidates if media.path not in selected_paths]
            if len(matches) == 1:
                selected = matches[0]
            elif matches:
                labels = [str(path) for path in matches]
                choice, accepted = QInputDialog.getItem(
                    self.window, "Elegir entre medios homónimos", f"Selecciona la coincidencia para {original}",
                    labels, 0, False)
                if not accepted:
                    self._cancel_relink()
                    return
                selected = matches[labels.index(choice)]
            else:
                name, _ = QFileDialog.getOpenFileName(self.window, f"Localizar {original.name}", str(missing.parent))
                if not name:
                    self._cancel_relink()
                    return
                selected = Path(name).resolve()
            if selected in selected_paths:
                QMessageBox.warning(self.window, "Localizar medios del proyecto",
                                    "Selecciona archivos distintos para cada medio faltante.")
                return
            selected_paths.add(selected)
            changes.append((original, selected))
            proposed[original] = selected
        if confirm:
            dialog = QMessageBox(QMessageBox.Icon.Question, "Confirmar medios localizados",
                                 f"¿Abrir el proyecto con estos {len(changes)} reemplazos?",
                                 QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, self.window)
            lines = [f"{original.name} → {selected}" for original, selected in changes[:4]]
            if len(changes) > 4:
                lines.append(f"Ver los {len(changes) - 4} reemplazos restantes en los detalles.")
            dialog.setTextFormat(Qt.TextFormat.PlainText)
            dialog.setInformativeText("\n".join(lines))
            dialog.setDetailedText("\n\n".join(f"{original}\n→ {selected}" for original, selected in changes))
            dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
            accepted = dialog.exec() == QMessageBox.StandardButton.Yes
            dialog.deleteLater()
            if not accepted:
                self._cancel_relink()
                return
        self._load(project, recovery, proposed)

    def _cancel_relink(self):
        self.window.statusBar().showMessage("Apertura cancelada. Los cambios actuales siguen disponibles.")

    def _show(self, project, path, recovery):
        self.loading = True
        try:
            self.window.restore_project(project)
        finally:
            self.loading = False
        if recovery and path.resolve() == self.checkpoint.resolve():
            self._invalidate_recovery()
        else:
            self._clear_checkpoint(keep=path)
        self.path = None if recovery else path
        self.dirty = recovery
        self.recovered = path if recovery else None
        self.history_timer.stop()
        self.history = [self.window.project_snapshot()]
        self.saved_snapshot = None if recovery else self.history[0]
        self.history_index = 0
        if self.path:
            self._remember(self.path)
        self._title()
