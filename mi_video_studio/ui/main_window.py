import logging
import math
from dataclasses import replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSettings, QSignalBlocker, QTimer, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QAbstractSlider, QAbstractSpinBox, QApplication,
                               QComboBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QLayout, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QSplitter, QScrollArea, QScrollBar, QSizePolicy, QTextEdit, QVBoxLayout, QWidget)

from .. import APP_NAME, brand_profiles
from ..ai_runtime import (LANGUAGES, ai_available, install_ai, persist_matte, remove_background,
                          save_transparent, speech_sources, subtitles_from_audio, verify_ai)
from ..component_catalog import ComponentStatus, record_result
from ..audio_export import export_wav
from ..audio_tracks import AudioPart, audio_index, audio_items, audio_track_name, available_start
from ..block_copy import copy_blocks, paste_blocks
from ..components import VERSION, install_ffmpeg, verify_ffmpeg
from ..derived_media import freeze_frame, reverse_media
from ..edit_settings import DEFAULT_CANVAS_BACKGROUND
from ..groups import clean_groups, set_group
from ..library import MemeSettings, chroma_available, inspect_library, save_asset, verify_asset
from ..library_transfer import export_library, import_library, plan_import
from ..media import Cancelled, MediaError, Tools, components_root, protect_sources
from ..models import HUMAN, check_model, install_model
from ..overlay_geometry import overlay_at, overlay_span
from ..png_sequence import export_png_sequence
from ..projects import Project, referenced_paths, replace_media
from ..render import AudioClip, H264Encoder, Overlay, caption_frame_time, export_mp4, frame_time
from ..sequence import ClipLook, ClipTransform, VideoClip, clip_at, montage, prepare_video_replacement, reorder_group, split_clips
from ..subtitles import CaptionStyle, format_time
from ..trim import cut_at_head, move_blocks, remove_blocks, separate_audio, shift_caption, split_audio_at
from .audio_mixer import AudioMixer
from .dialogs import AlignmentReviewDialog, CaptionDialog, SpeechDialog, SpeechDraft
from .brand_dictionary import edit_dictionary, review_dictionary
from .clip_dialog import ClipDialog
from .components_dialog import MODEL_ACTIONS, ComponentAction, ComponentsDialog
from .derived_dialogs import FreezeDialog, ReverseDialog
from .export_audio_dialog import ExportAudioDialog
from .export_coordinator import ExportCoordinator
from .export_dialog import ExportSummaryDialog
from .export_profiles import PREDEFINED, ExportProfiles
from .inspector import Inspector
from .jobs import Jobs
from .library_dialog import EXPORT_LIBRARY, IMPORT_LIBRARY, LibraryDialog, LibraryMetadataDialog, LibraryPreferences
from .matte_review_dialog import MatteReviewDialog
from .matte_settings_dialog import MatteSettingsDialog
from .media_list import MediaList, media_tracks, media_usages
from .preview import Preview
from .preview_interval import PreviewIntervalDialog
from .png_sequence_dialog import PngSequenceDialog
from .project_menu import ProjectMenu
from .quick_preview import QuickPreview
from .remove_interval import RemoveIntervalDialog
from .silence_dialog import RemoveSilencesDialog
from .timeline import Timeline
from .timeline_markers import TimelineMarkers
from .timeline_thumbnails import TimelineThumbnails
from .title_dialog import TitleDialog
from .waveforms import Waveforms
from .workspace import OverflowRow


def button(label, action, *, accent=False):
    widget = QPushButton(label)
    if accent:
        widget.setObjectName("accent")
    widget.clicked.connect(action)
    return widget


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1200, 735)
        self.setMinimumSize(540, 320)
        self.setAcceptDrops(True)
        self.settings = QSettings(str(components_root() / "settings.ini"), QSettings.Format.IniFormat)
        self.tools = self._detect_tools()
        self.component_reports = {}
        self.cues = ()
        self.titles = ()
        self.sources = set()
        self.proxy = None
        self.proxy_stale = False
        self.close_pending = False
        self.close_complete = False
        self.close_prompting = False
        self.close_waiting_for_job = False
        self.document_revision = 0
        self._speech_edit = None
        self._has_speech = False
        self.job_callbacks = None
        self.assistant_engines = {}
        self.jobs = Jobs(self)
        self.quick_preview = QuickPreview(self)
        self.quick_preview.ready.connect(self._quick_ready)
        self.quick_preview.failed.connect(self._quick_failed)
        self.quick_preview.changed.connect(self._quick_controls)
        self.quick_preview.idle.connect(self._canvas_idle)
        self._automatic_preview = False
        self._monitor_seek = QTimer(self, interval=110, singleShot=True)
        self._monitor_seek.timeout.connect(self._load_edited_frame)
        self.engine_shutdown = Jobs(self)
        self.engine_shutdown.finished.connect(self._engines_stopped)
        self.jobs.status.connect(self.statusBar().showMessage)
        self.jobs.finished.connect(self._finished)
        self.output = ExportCoordinator(self, self.run_job, self.jobs.report_status, self.statusBar().showMessage,
                                        self._locate_export_issue)
        self._build()
        self._controls()
        self.statusBar().showMessage("Listo" if self.tools else "Configura FFmpeg en Componentes y dependencias.")

    def _build(self):
        workspace = QWidget()
        workspace.setObjectName("workspace")
        self.workspace_scroll = QScrollArea()
        self.workspace_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.workspace_scroll.setWidgetResizable(True)
        self.workspace_scroll.verticalScrollBar().setAccessibleName("Desplazar espacio de trabajo")
        self.setCentralWidget(self.workspace_scroll)
        main = QVBoxLayout(workspace)
        main.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        main.setContentsMargins(8, 6, 8, 6)
        top = QFrame()
        top.setObjectName("top")
        header = QVBoxLayout(top)
        header.setContentsMargins(10, 7, 10, 7)
        brand = QLabel(APP_NAME)
        brand.setObjectName("brand")
        self.project_menu = ProjectMenu(self)
        self.components_button = button("Componentes y dependencias", lambda: self.components())
        self.assistant_button = button("Asistente local", self.open_assistant)
        self.assistant_button.setToolTip("Prepara cambios con instrucciones en español")
        self.export_profiles = ExportProfiles(self)
        self.export_button = button("Exportar MP4", lambda: self.render(False), accent=True)
        self.export_button.setToolTip("Exporta el montaje actual, incluso antes de reproducir la edición.")
        self.header_row = OverflowRow((brand, self.project_menu),
                                      (self.components_button, self.assistant_button, self.export_profiles),
                                      (self.export_button,), label="Más",
                                      extra=("Restablecer paneles", self._reset_panels))
        self.header_row.menu.addAction("Atajos de teclado…", self._show_shortcut_help)
        self.storage_action = self.header_row.menu.addAction("Espacio y mantenimiento…",
                                                             self.open_storage_maintenance)
        self.diagnostics_action = self.header_row.menu.addAction("Diagnóstico y soporte…",
                                                                 self.open_diagnostics)
        self.transfer_action = self.header_row.menu.addAction("Traslado sin internet…",
                                                              self.open_transfer)
        self.update_action = self.header_row.menu.addAction("Actualización local…", self.open_update)
        header.addWidget(self.header_row)
        main.addWidget(top)
        self.workspace_split = QSplitter(Qt.Orientation.Vertical)
        self.workspace_split.setChildrenCollapsible(False)
        main.addWidget(self.workspace_split, 1)
        self.editor_split = split = QSplitter(Qt.Orientation.Horizontal)
        self.workspace_split.addWidget(split)
        library = QFrame()
        library.setObjectName("panel")
        library.setMinimumWidth(205)
        collection = QVBoxLayout(library)
        title = QLabel("Medios")
        title.setObjectName("heading")
        collection.addWidget(title)
        self.import_button = button("Importar archivos…", self.select_media, accent=True)
        collection.addWidget(self.import_button)
        self.library_button = button("Biblioteca de memes…", self.open_library)
        collection.addWidget(self.library_button)
        hint = QLabel("Arrastra un medio a una pista o elige su destino con clic derecho.")
        hint.setWordWrap(True)
        hint.setObjectName("muted")
        collection.addWidget(hint)
        self.library = MediaList()
        self.library.setAccessibleName("Medios importados en el proyecto")
        self.media_search = QLineEdit()
        self.media_search.setPlaceholderText("Buscar medios…")
        self.media_search.setAccessibleName("Buscar medios del proyecto")
        self.media_search.setClearButtonEnabled(True)
        self.media_type = QComboBox()
        self.media_type.setAccessibleName("Filtrar por tipo de medio")
        for label, value in (("Todos los medios", ""), ("Videos", "Video"), ("Imágenes", "Imagen"), ("Audio", "Audio")):
            self.media_type.addItem(label, value)
        self.media_search.textChanged.connect(self._filter_media)
        self.media_type.currentIndexChanged.connect(self._filter_media)
        collection.addWidget(self.media_search)
        collection.addWidget(self.media_type)
        self.library.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.library.customContextMenuRequested.connect(self.media_menu)
        self.library.currentItemChanged.connect(self._controls)
        collection.addWidget(self.library, 1)
        self.original_button = button("Usar como video principal", self.set_primary)
        self.original_button.setToolTip("Al reemplazar un clip se conservan su grupo, volumen, ajustes de imagen y "
                                        "transición.")
        self.append_button = button("Añadir a pista de video", self.append_clip)
        self.layer_button = button("Añadir superposición", self.set_layer)
        self.audio_button = button("Añadir como audio", self.set_sound)
        self.mixer_button = button("Mezclador de audio…", self.open_mixer)
        self.mixer_button.setToolTip("Ajusta la voz, la música y los videos. Escucha la mezcla antes de aplicarla.")
        self.captions_button = button("Editar subtítulos…", self.edit_captions)
        self.titles_button = button("Títulos y precios…", self.edit_titles)
        self.ai_button = QPushButton("Herramientas de IA")
        menu = QMenu(self.ai_button)
        self.transcribe_action = menu.addAction("Generar subtítulos automáticos…", lambda: self.speech(False))
        self.align_action = menu.addAction("Alinear transcripción…", lambda: self.speech(True))
        menu.addAction("Diccionario de marcas…", lambda: edit_dictionary(self, self.settings))
        self.matte_action = menu.addAction("Quitar fondo de una persona…", self.remove_background)
        self.alpha_action = menu.addAction("Guardar video transparente…", self.export_alpha)
        self.png_sequence_action = menu.addAction("Exportar secuencia PNG con alfa…", self.export_png)
        self.ai_button.setMenu(menu)
        for control in (self.original_button, self.append_button, self.layer_button,
                        self.audio_button, self.mixer_button, self.captions_button, self.titles_button, self.ai_button):
            collection.addWidget(control)
        for control in library.findChildren(QPushButton):
            control.setMinimumHeight(control.sizeHint().height())
        self.library.setMinimumHeight(68)
        library_scroll = QScrollArea()
        library_scroll.setFrameShape(QFrame.Shape.NoFrame)
        library_scroll.setWidgetResizable(True)
        library_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        library_scroll.verticalScrollBar().setAccessibleName("Desplazar medios")
        library_scroll.setWidget(library)
        library_scroll.verticalScrollBar().valueChanged.connect(self.library.queue_thumbnails)
        self.workspace_scroll.verticalScrollBar().valueChanged.connect(self.library.queue_thumbnails)
        library_scroll.setMinimumWidth(library.minimumWidth() + library_scroll.verticalScrollBar().sizeHint().width())
        self.preview = Preview(self.statusBar().showMessage, self.play_original, self.play_edit, self.play_quick_preview,
                               self.toggle_layer_canvas, self.toggle_caption_canvas)
        self.preview.player.mediaStatusChanged.connect(self._quick_playback_end)
        self.preview.player.playbackStateChanged.connect(self._quick_controls)
        self.render_button = self.preview.edited
        self.preview.interval.clicked.connect(self.preview_interval)
        self.preview.canvas.selected.connect(self.select_layer)
        self.preview.canvas.transformed.connect(self.transform_layer)
        self.preview.canvas.title_selected.connect(lambda index: self.select_track("title", index))
        self.preview.canvas.title_transformed.connect(self.transform_title)
        self.preview.canvas.title_edit_requested.connect(self.edit_title_text)
        self.preview.canvas.caption_positioned.connect(self.position_captions)
        self.preview.title_whole.clicked.connect(self._fill_selected_title)
        self.preview.canvas.idle.connect(self._canvas_idle)
        self.preview.photo.idle.connect(self._canvas_idle)
        self.preview.photo_seek.connect(self._seek_photo)
        self.inspector = Inspector(self.edit_changed, self.clear_layer, self.clear_sound, self.select_layer, self.reorder_layer)
        self.inspector.audio_stream_changed.connect(self._change_audio_stream)
        self.inspector.fit_audio.clicked.connect(self.fit_photo_to_audio)
        encoder = self.inspector.export_encoder
        encoder.setCurrentIndex(max(0, encoder.findData(self.settings.value("export_encoder", "", str))))
        encoder.currentIndexChanged.connect(lambda: self.settings.setValue("export_encoder", encoder.currentData()))
        self.inspector.clip_adjustments.clicked.connect(self.edit_clip)
        self.inspector.selection_edit.clicked.connect(self.edit_selected_text)
        self.inspector.selection_canvas.clicked.connect(self.show_selected_text)
        self.inspector.selection_design.clicked.connect(self.edit_titles)
        self.inspector.title_changed.connect(self.change_title_property)
        for panel in (library_scroll, self.preview, self.inspector):
            split.addWidget(panel)
        split.setStretchFactor(1, 1)
        split.setChildrenCollapsible(False)
        timeline = QFrame()
        timeline.setObjectName("controls")
        area = QVBoxLayout(timeline)
        area.setContentsMargins(8, 7, 8, 7)
        name = QLabel("Línea de tiempo")
        name.setObjectName("heading")
        self.split_button = button("Dividir", self.split_clip)
        self.split_button.setToolTip("Divide el clip de video o audio en el cabezal (Ctrl+B)")
        self.duplicate_button = button("Duplicar", self.duplicate_selected)
        self.duplicate_button.setToolTip("Duplica el video, la capa o el texto seleccionado (Ctrl+D)")
        self.previous_button = button("Mover antes", lambda: self.reorder_clip(-1))
        self.next_button = button("Mover después", lambda: self.reorder_clip(1))
        self.remove_button = button("Quitar clip", self.remove_selected)
        self.trim_button = QPushButton("Recortar…")
        self.trim_button.setToolTip("Acorta un bloque o quita un tramo de todas las pistas.")
        trim_menu = QMenu(self.trim_button)
        trim_menu.addSection("Bloque seleccionado")
        self.trim_selection = (
            trim_menu.addAction("Recortar antes del cabezal", partial(self.trim_at_head, True, False)),
            trim_menu.addAction("Recortar después del cabezal", partial(self.trim_at_head, False, False)),
        )
        trim_menu.addSection("Todas las pistas")
        trim_menu.addAction("Recortar antes del cabezal en todas las pistas", partial(self.trim_at_head, True, True))
        trim_menu.addAction("Recortar después del cabezal en todas las pistas", partial(self.trim_at_head, False, True))
        trim_menu.addSeparator()
        trim_menu.addAction("Quitar tramo y cerrar el hueco…", self.remove_timeline_interval)
        trim_menu.addAction("Quitar silencios…", self.remove_silences)
        self.trim_button.setMenu(trim_menu)
        self.range = QLabel()
        self.range.setObjectName("muted")
        self.timeline_go = QPushButton("Ir a…")
        self.timeline_go.setAccessibleName("Navegar por el montaje")
        self.timeline_go.setToolTip("Ir a un fotograma, a un corte o a un extremo del montaje")
        go_menu = QMenu(self.timeline_go)
        for _, _, keys, label, action in Timeline.navigation:
            go_menu.addAction(f"{label}\t{keys}", partial(self._navigate_timeline, action))
        self.timeline_go.setMenu(go_menu)
        self.timeline_play = button("Reproducir", self.toggle_playback)
        self.timeline_play.setToolTip("Reproduce o pausa la edición en el cabezal (Espacio).")
        self.timeline_tools = OverflowRow((name, self.timeline_play, self.split_button, self.trim_button, self.remove_button),
                                          (self.timeline_go, self.duplicate_button, self.previous_button,
                                           self.next_button),
                                          (self.range,))
        self.timeline_tools.more.setAccessibleName("Más acciones de la línea de tiempo")
        area.addWidget(self.timeline_tools)
        self.selection_status = QLabel("Añade un video o una imagen para empezar.")
        self.selection_status.setObjectName("muted")
        self.selection_status.setTextFormat(Qt.TextFormat.PlainText)
        self.selection_status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.selection_status.setWordWrap(True)
        area.addWidget(self.selection_status)
        self.timeline = Timeline()
        self.timeline.seek.connect(self.seek_timeline)
        self.timeline.frame_seek.connect(partial(self.seek_timeline, exact=True))
        self.timeline.clip_selected.connect(self.select_clip)
        self.timeline.moved.connect(self.move_track)
        self.timeline.group_moved.connect(self.move_group)
        self.timeline.group_reordered.connect(self.reorder_video_group)
        self.timeline.move_blocked.connect(lambda message: self.statusBar().showMessage(message, 4500))
        self.timeline.trimmed.connect(self.trim_edge)
        self.timeline.selected.connect(self.select_track)
        self.timeline.open_requested.connect(self.open_timeline_item)
        self.timeline.context_requested.connect(self.timeline_menu)
        self.copied_blocks = None
        self.timeline.copy_requested.connect(self.copy_selected)
        self.timeline.paste_requested.connect(self.paste_selected)
        self.timeline.group_requested.connect(self.change_group)
        self.timeline.remove_requested.connect(self.remove_selected)
        self.timeline.selection_changed.connect(self._clip_controls)
        self.timeline.media_source = self.library
        self.timeline.media_dropped.connect(self.place_dropped_media)
        self.timeline.audio_control.connect(self.audio_control)
        self.timeline.audio_menu_requested.connect(self.audio_track_menu)
        self.timeline.overlay_menu_requested.connect(self.overlay_track_menu)
        self.inspector.audio_selector.currentIndexChanged.connect(self.select_audio)
        self.inspector.validation_failed.connect(lambda message: self.statusBar().showMessage(message, 6500))
        self.waveforms = Waveforms(self)
        self.timeline.waveforms = self.waveforms
        self.waveforms.changed.connect(self.timeline.refresh_tracks)
        self.waveforms.idle.connect(self._canvas_idle)
        self.thumbnails = TimelineThumbnails(self)
        self.timeline.thumbnail_for = lambda clip: self.thumbnails.get(self.tools, clip)
        self.thumbnails.changed.connect(self.timeline.refresh_tracks)
        self.thumbnails.idle.connect(self._canvas_idle)
        self.library.thumbnails.idle.connect(self._canvas_idle)
        self.preview.player.positionChanged.connect(self.update_timeline_cursor)
        self._cursor_clips = None
        self.timeline_scroll = QScrollArea()
        self.timeline_scroll.setWidgetResizable(True)
        self.timeline_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.timeline_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.timeline_scroll.verticalScrollBar().setAccessibleName("Desplazar pistas")
        self.timeline_scroll.setWidget(self.timeline)
        self.timeline.media_scroll_area = self.timeline_scroll
        self.timeline_scroll.setMinimumHeight(self.timeline.ruler_height + self.timeline.row_height + 4)
        area.addWidget(self.timeline_scroll, 1)
        self.timeline_pan = QScrollBar(Qt.Orientation.Horizontal)
        self.timeline_pan.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.timeline_pan.setAccessibleName("Desplazar línea de tiempo")
        self.timeline_pan.setToolTip("Desplaza el tramo visible de la línea de tiempo")
        self.timeline_pan.valueChanged.connect(lambda value: self.timeline.set_view_start(value / 1000))
        area.addWidget(self.timeline_pan)
        navigation = QHBoxLayout()
        navigation.addWidget(self.preview.seek, 1)
        navigation.addWidget(QLabel("Zoom temporal"))
        self.zoom_out = button("−", lambda: self.timeline.set_zoom(self.timeline.zoom / 2))
        self.zoom_in = button("+", lambda: self.timeline.set_zoom(self.timeline.zoom * 2))
        self.zoom_fit = button("Todo", lambda: self.timeline.set_zoom(1))
        self.snap_button = QPushButton("Ajustar")
        self.snap_button.setObjectName("snap")
        self.snap_button.setCheckable(True)
        self.snap_button.setChecked(True)
        self.snap_button.setToolTip("Ajusta a los bordes, marcadores y cabezal. Mantén Mayús para mover libremente.")
        self.snap_button.toggled.connect(self._toggle_snap)
        for control, description in ((self.zoom_out, "Alejar la línea de tiempo"),
                                     (self.zoom_in, "Acercar la línea de tiempo"),
                                     (self.zoom_fit, "Ver el montaje completo")):
            control.setAccessibleName(description)
            control.setToolTip(description)
            navigation.addWidget(control)
        navigation.addWidget(self.snap_button)
        self.marker_button = TimelineMarkers(self)
        self.timeline.marker_menu_requested.connect(self.marker_button.open_at)
        navigation.addWidget(self.marker_button)
        self.add_marker_shortcut = QShortcut(QKeySequence("M"), self.timeline,
                                             activated=lambda: self.marker_button.add_at(self.timeline.time),
                                             context=Qt.ShortcutContext.WidgetShortcut)
        self.add_marker_shortcut.setAutoRepeat(False)
        area.addLayout(navigation)
        self.timeline.view_changed.connect(self._sync_timeline_view)
        self.timeline.view_changed.connect(self._queue_thumbnails)
        self._sync_timeline_view()
        self.workspace_split.addWidget(timeline)
        self.workspace_split.setStretchFactor(0, 1)
        self.workspace_split.handle(1).setAccessibleName("Ajustar altura del monitor y las pistas")
        self.workspace_split.handle(1).setToolTip("Arrastra para repartir el espacio entre el monitor y las pistas.")
        self.editor_split.handle(1).setAccessibleName("Ajustar ancho de medios y monitor")
        self.editor_split.handle(2).setAccessibleName("Ajustar ancho del inspector")
        self.workspace_scroll.setWidget(workspace)
        for splitter, key, _ in self._panel_preferences():
            splitter.splitterMoved.connect(lambda _p, _i, widget=splitter, setting=key:
                                           self.settings.setValue(setting, widget.sizes()))
        QTimer.singleShot(0, self._restore_panels)
        self.progress = QProgressBar()
        self.statusBar().addPermanentWidget(self.progress)
        self.jobs.progress.connect(self.progress.setValue)
        self.cancel_button = button("Cancelar", lambda: self.jobs.cancel.set() if self.jobs.cancel else None)
        self.statusBar().addPermanentWidget(self.cancel_button)
        self.shortcuts = {}
        for sequence, action in (("Ctrl+I", self.select_media), ("Space", self.toggle_playback),
                                 ("Ctrl+E", lambda: self.render(False)), ("Ctrl+S", self.project_menu.save),
                                 ("Ctrl+Z", self.project_menu.undo), ("Ctrl+Y", self.project_menu.redo),
                                 ("Ctrl+B", self.split_clip), ("Ctrl+D", self.duplicate_selected)):
            shortcut = QShortcut(QKeySequence(sequence), self, activated=action)
            shortcut.setAutoRepeat(False)
            self.shortcuts[sequence] = shortcut
        QApplication.instance().focusChanged.connect(self._update_shortcut_context)
        self._update_shortcut_context(None, self.focusWidget())
        self.setTabOrder(self.import_button, self.library_button)
        self.setTabOrder(self.library_button, self.media_search)
        self.setTabOrder(self.media_search, self.media_type)
        self.setTabOrder(self.media_type, self.library)
        self.setTabOrder(self.timeline, self.timeline_pan)
        self.setTabOrder(self.timeline_pan, self.preview.seek)
        self.setTabOrder(self.preview.seek, self.zoom_out)
        self.setTabOrder(self.zoom_out, self.zoom_in)
        self.setTabOrder(self.zoom_in, self.zoom_fit)
        self.setTabOrder(self.zoom_fit, self.snap_button)
        self.setTabOrder(self.snap_button, self.marker_button)

    def _update_shortcut_context(self, _, focus):
        editing = False
        consumes_space = False
        while focus is not None and focus is not self:
            editing |= isinstance(focus, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox))
            consumes_space |= (isinstance(focus, (QAbstractButton, QAbstractItemView, QAbstractSlider, QComboBox))
                               and focus is not self.timeline_pan)
            focus = focus.parentWidget()
        for sequence in ("Ctrl+B", "Ctrl+D", "Ctrl+Z", "Ctrl+Y"):
            self.shortcuts[sequence].setEnabled(not editing)
        self.shortcuts["Space"].setEnabled(not (editing or consumes_space))

    def _show_shortcut_help(self):
        navigation = "\n".join(f"{keys}  {label}" for _, _, keys, label, _ in Timeline.navigation)
        QMessageBox.information(self, "Atajos de teclado",
                                f"Con foco en la línea de tiempo\n{navigation}\n"
                                "M  Marcador\nSupr  Quitar bloque\nCtrl+C / Ctrl+V  Copiar / pegar bloques\n"
                                "Ctrl+G / Ctrl+Mayús+G  Agrupar / desagrupar\n"
                                "Ctrl+rueda  Zoom temporal\n\n"
                                "Ctrl+B  Dividir\nCtrl+D  Duplicar\nEspacio  Reproducir / pausar\n"
                                "Ctrl+Z / Ctrl+Y  Deshacer / rehacer\n"
                                "Ctrl+I  Importar\nCtrl+S  Guardar\nCtrl+E  Exportar\n\n"
                                "En el lienzo, las flechas mueven el texto o la capa seleccionada.\n"
                                "Esc vuelve de pantalla completa.")

    def _navigate_timeline(self, action):
        self.timeline.setFocus()
        self.timeline.navigate(action)

    def _controls(self, *_):
        self.library.set_thumbnail_tools(self.tools)
        busy = self.jobs.cancel is not None
        ready = self.inspector.base is not None
        selected = self.selected_media()
        tracks = media_tracks(selected)
        self.import_button.setEnabled(not busy)
        self.library_button.setEnabled(not busy)
        self.components_button.setEnabled(not busy)
        self.assistant_button.setEnabled(not busy)
        self.storage_action.setEnabled(not busy)
        self.diagnostics_action.setEnabled(not busy)
        self.transfer_action.setEnabled(not busy)
        self.update_action.setEnabled(not busy)
        self.project_menu.setEnabled(not busy)
        if self.timeline.can_edit != (not busy):
            self.timeline.can_edit = not busy
            self.timeline.refresh_tracks()
            self.timeline.update_audio_controls()
        self.inspector.setEnabled(ready and not busy)
        selected_video = "video" in tracks
        self.original_button.setText("Reemplazar clip" if ready else
                                     "Usar como fondo" if selected and selected.still else "Usar como video principal")
        self.original_button.setEnabled(not busy and selected_video)
        self.append_button.setEnabled(ready and not busy and selected_video)
        self.layer_button.setEnabled(ready and not busy and "overlay" in tracks)
        self.audio_button.setEnabled(ready and not busy and "audio" in tracks)
        self.captions_button.setEnabled(ready and not busy)
        self.titles_button.setEnabled(ready and not busy and any(clip.duration > 0 for clip in self.inspector.clips))
        self.export_button.setEnabled(ready and not busy and self.tools is not None)
        self.export_profiles.setEnabled(ready and not busy)
        self.render_button.setEnabled(self.export_button.isEnabled())
        self.preview.interval.setEnabled(self.export_button.isEnabled())
        self._quick_controls()
        self.preview.play.setEnabled(ready and not busy)
        self.ai_button.setEnabled(not busy and self.tools is not None)
        self.matte_action.setEnabled(bool(selected and selected.has_video and not selected.still))
        self.alpha_action.setEnabled(bool(selected and selected.alpha and selected.path.suffix.lower() == ".webm"))
        self.png_sequence_action.setEnabled(bool(selected and selected.alpha and selected.has_video and not selected.still))
        self.progress.setVisible(busy)
        self.cancel_button.setVisible(busy)
        self._clip_controls()

    def _clip_controls(self):
        enabled = self.jobs.cancel is None and bool(self.inspector.clips)
        self.marker_button.setEnabled(enabled and self.timeline.duration > 0)
        edit = self.timeline.edit
        if edit is not self._speech_edit:
            self._speech_edit = edit
            self._has_speech = bool(edit and speech_sources(edit))
        sources = enabled and self._has_speech
        self.transcribe_action.setEnabled(sources)
        self.mixer_button.setEnabled(bool(enabled and self.tools and (
            self.inspector.audio_tracks or any(c.media.has_audio for c in self.inspector.clips)
            or any(layer.media.has_audio for layer in self.inspector.layers))))
        self.align_action.setEnabled(sources)
        self.preview.layers.setEnabled(enabled and bool(self.inspector.layers or self.titles) and self.tools is not None)
        self.preview.captions.setEnabled(enabled and bool(self.cues) and self.tools is not None)
        item = self.timeline.item_selection
        selected = self.inspector.clip_index
        count = len(self.inspector.clips)
        photo = count and self.inspector.clips[selected].media.still
        self.preview.set_original_type(bool(photo))
        self.inspector.fit_audio.setEnabled(bool(enabled and photo and count == 1 and self._audio_end()))
        group = self.timeline.group_selection
        single = enabled and not group
        active_track = item[0] if item else "video"
        self.split_button.setEnabled(single and active_track in ("video", "audio"))
        self.duplicate_button.setEnabled(single and active_track in ("video", "title", "overlay"))
        duplicate_label = {"title": "Duplicar texto", "overlay": "Duplicar capa"}.get(active_track, "Duplicar")
        self.duplicate_button.setText(duplicate_label)
        self.previous_button.setEnabled(single and active_track == "video" and selected > 0)
        self.next_button.setEnabled(single and active_track == "video" and selected < count - 1)
        hint = "Quita el bloque completo."
        detail = "Añade un video o una imagen para empezar."
        title_selected = subtitle_selected = False
        if group:
            label, removable = f"Quitar {len(group)} bloques", False
            detail = f"{len(group)} bloques seleccionados"
            number = next((n for n, members in self.timeline.groups.items() if members == group), None)
            if number:
                detail = f"Grupo G{number} · {detail} · Ctrl+Mayús+G para desagrupar"
            elif not group.intersection(self.timeline.group_numbers) and len({k == "video" for k, _ in group}) == 1:
                detail += " · Ctrl+G para agrupar"
            if enabled:
                try:
                    remove_blocks(self.snapshot_edit(), group)
                except MediaError as error:
                    hint = str(error)
                    detail += f" · {hint}"
                else:
                    removable = True
                    detail += " · Arrastra un bloque para mover el grupo."
                    hint = "Arrastra un bloque para mover el grupo. Supr lo quita. Esc vuelve a un solo bloque."
        elif item is None:
            label, removable = "Quitar clip", count > 1
            if count:
                detail = f"Clip {selected + 1} de {count} · Video principal"
                if photo:
                    detail += " · Cambia la duración de la imagen en Lienzo."
        else:
            track, index = item
            kind, size = {
                "overlay": ("Capa", len(self.inspector.layers)),
                "audio": ("Audio", len(audio_items(self.inspector.audio_tracks))),
                "subtitle": ("Subtítulo", len(self.cues)),
                "title": ("Texto", len(self.titles)),
            }[track]
            label = f"Quitar {kind.lower()}"
            removable = 0 <= index < size
            detail = f"Selección · {kind} {index + 1}" if removable else "Selecciona un bloque en la línea de tiempo."
            if track == "audio" and removable:
                lane, part, _ = audio_items(self.inspector.audio_tracks)[index]
                sound = self.inspector.audio_tracks[lane]
                name = audio_track_name(sound, lane)
                detail = f"{name} · Clip {part + 1} · {self.timeline.audio_status(sound)}"
                removable = not sound.locked
                if not removable:
                    hint = f"Desbloquea «{name}» para quitar el clip."
            title_selected = removable and track == "title"
            subtitle_selected = removable and track == "subtitle"
        self.selection_status.setText(detail)
        self.preview.title_whole.setVisible(title_selected)
        title = self.titles[item[1]] if title_selected else None
        cue = self.cues[item[1]] if subtitle_selected else None
        self.inspector.set_text_selection(title, cue, single and self.tools is not None)
        covers_video = title is not None and title.start == 0 and title.end == self.timeline.duration
        self.preview.title_whole.setEnabled(single and title_selected and not covers_video)
        self.preview.title_whole.setToolTip("El texto ya cubre todo el video." if covers_video else
                                            "Extiende el texto seleccionado a todo el video.")
        self.preview.caption_scope.setVisible(subtitle_selected or
                                              (self.preview.canvas_mode and self.preview.canvas.caption_mode))
        self.remove_button.setText(label)
        self.remove_button.setToolTip(hint)
        self.remove_button.setEnabled(enabled and removable)
        self.trim_button.setEnabled(enabled)
        for action in self.trim_selection:
            action.setEnabled(not group and (item is None or removable))

    def selected_media(self):
        item = self.library.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item and not item.isHidden() else None

    def _filter_media(self, *_):
        self.library.set_filter(self.media_search.text(), self.media_type.currentData())

    def media_menu(self, position):
        if self.jobs.cancel is not None:
            return
        item = self.library.itemAt(position)
        if item is None:
            return
        media = item.data(Qt.ItemDataRole.UserRole)
        tracks = media_tracks(media)
        self.library.setCurrentItem(item)
        menu = QMenu(self.library)
        has_video = self.timeline.duration > 0
        labels = {
            "video": "Añadir al final de la pista principal" if has_video else
                     "Usar como fondo" if media.still else "Usar como video principal",
            "overlay": "Añadir como superposición",
            "audio": "Añadir a una nueva pista de audio" if self.inspector.audio_tracks else "Añadir a la pista de audio",
        }
        if not has_video and "video" not in tracks:
            menu.addSection("Añade primero un video o una imagen")
        for track in tracks:
            action = menu.addAction(labels[track], partial(self._place_media, media, track, start=self.timeline.time))
            action.setEnabled(track == "video" or has_video)
        if "video" in tracks and self.inspector.clips:
            index = self.inspector.clip_index
            menu.addAction(f"Reemplazar clip {index + 1} de Video principal…", partial(self._replace_primary, media, index))
        if media.has_video:
            self._background_actions(menu, media)
        if self.png_sequence_action.isEnabled():
            menu.addAction("Exportar secuencia PNG con alfa…", self.export_png)
        if "audio" in tracks and self.inspector.audio_tracks:
            existing = menu.addMenu("Añadir a una pista de audio existente")
            replacements = menu.addMenu("Reemplazar un clip de audio")
            for index, sound in enumerate(self.inspector.audio_tracks):
                label = (sound.name or f"Audio {index + 1}").replace("&", "&&")
                action = existing.addAction(label,
                    partial(self._place_media, media, "audio", start=self.timeline.time, index=index))
                action.setEnabled(not sound.locked)
                for part, clip in enumerate(sound.clips):
                    name = clip.media.path.name.replace("&", "&&")
                    action = replacements.addAction(f"{label} · {part + 1}. {name}",
                        partial(self._place_media, media, "audio", index=index, replace_audio=part))
                    action.setEnabled(not sound.locked)
        edit = self.snapshot_edit() if self.inspector.base is not None else None
        menu.addSeparator()
        uses = media_usages(edit).get(media.path, ())
        if uses:
            detail = uses[0] if len(uses) == 1 else f"{uses[0]} y {len(uses) - 1} más"
            menu.addSection(f"En uso · {detail}")
        in_use = media.path in referenced_paths(edit)
        menu.addAction("Quitar del proyecto…" if in_use else "Quitar del proyecto",
                       lambda: self._remove_project_media(media, include_uses=in_use))
        menu.exec(self.library.viewport().mapToGlobal(position))
        menu.deleteLater()

    def _remove_project_media(self, media, *, include_uses=False):
        if self.jobs.cancel is not None:
            return False
        project = self.project_snapshot()
        edit = project.edit
        if media.path in referenced_paths(edit):
            if not include_uses:
                self.statusBar().showMessage("El medio se está usando en el montaje.", 4500)
                return False
            video = {("video", index) for index, clip in enumerate(edit.clips) if clip.media.path == media.path}
            layers = {("overlay", index) for index, layer in enumerate(edit.overlays) if layer.media.path == media.path}
            sounds = {("audio", index) for index, (_, _, clip) in enumerate(audio_items(edit.audio_tracks))
                      if clip.media.path == media.path}
            clears_timeline = len(video) == len(edit.clips)
            try:
                updated = None if clears_timeline else remove_blocks(edit, video | layers | sounds)
            except MediaError as error:
                self.statusBar().showMessage(str(error), 4500)
                return False
            detail = ("Este archivo ocupa toda la pista principal. Quitar el medio vaciará la línea de tiempo."
                      if clears_timeline else "También se quitarán del montaje los bloques que usan este archivo.")
            if QMessageBox.question(self, "Quitar medio del proyecto",
                                    f"¿Quitar {media.path.name}?\n\n{detail}\nEl archivo se conserva en disco.",
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                    QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
                return False
            position = self.timeline.time
            self.project_menu.record_history()
            self.restore_project(replace(project, edit=updated, media=tuple(
                item for item in project.media if item.path != media.path)), keep_timeline_view=True)
            if updated is not None:
                self.seek_timeline(min(position, updated.duration), exact=True)
            self.project_menu.changed()
            self.statusBar().showMessage("Medio quitado del proyecto. Ctrl+Z para deshacer.", 4500)
            return True
        for entry in self.library.entries():
            if entry.data(Qt.ItemDataRole.UserRole).path == media.path:
                self.project_menu.record_history()
                self.library.takeItem(self.library.row(entry))
                self.sources.discard(media.path)
                self.library.queue_thumbnails()
                self.project_menu.changed()
                self._controls()
                return True
        return False

    def place_dropped_media(self, media, placement):
        if placement.replace_clip:
            self._replace_primary(media, placement.index)
        else:
            self._place_media(media, placement.track, start=placement.start, index=placement.index)

    def _place_media(self, media, track, *, start=0, index=None, replace_audio=None, chroma=False, overlay=None,
                     record_history=True):
        if self.jobs.cancel is not None or track not in media_tracks(media):
            return False
        if track == "video":
            clips = self.inspector.clips
            index = len(clips) if index is None else index
            clip = VideoClip.from_media(media)
            if overlay is not None:
                length = min(overlay.duration, overlay.loop.seconds) if overlay.loop else overlay.duration
                end = overlay.source_start + length
                clip = replace(clip, start=overlay.source_start, end=end if media.still else min(end, media.duration),
                               volume=overlay.volume)
            updated = (*clips[:index], clip, *clips[index:])
            if not self.inspector.valid_clips(updated):
                return False
            if record_history:
                self.project_menu.record_history()
            self._set_track(updated, index)
            return True
        if not self.timeline.duration:
            return False
        last_frame = self.timeline.duration - 1 / self.timeline.edit.fps
        start = round(max(0, min(start, last_frame)), 3)
        if track == "overlay":
            layers = self.inspector.layers
            index = len(layers) if index is None else index
            layer = (Overlay(media, start, 3 if media.still else media.duration, chroma=chroma) if overlay is None
                     else replace(overlay, media=media, start=start, chroma=chroma))
            if layer.duration <= 0 or (not media.still and layer.source_start >= media.duration):
                return False
            at_end = start >= round(last_frame, 3)
            layer = overlay_at(layer, start, self.timeline.duration, self.timeline.edit.fps)
            start = layer.start
            if record_history:
                self.project_menu.record_history()
            self.inspector.set_layers((*layers[:index], layer, *layers[index:]), index)
            self.select_layer(index)
        else:
            if not self._place_audio(media, index, start, round(last_frame, 3), replace_audio):
                return False
        self.edit_changed()
        if track == "overlay" and at_end:
            self.seek_timeline(start, exact=True)
        self._controls()
        return True

    def _place_audio(self, media, index, start, last_frame, replace_audio):
        tracks = self.inspector.audio_tracks
        index = len(tracks) if index is None else index
        if index == len(tracks):
            updated = (*tracks, AudioClip(media, start, media.duration))
            part = 0
        else:
            track = tracks[index]
            if track.locked:
                self.statusBar().showMessage("Desbloquea la pista de audio para editarla.", 4000)
                return False
            clips = track.clips
            if replace_audio is None:
                start = available_start(clips, media.duration, start, last_frame)
                if start is None:
                    self.statusBar().showMessage("Elige un espacio libre u otra pista de audio.", 4000)
                    return False
                part = len(clips)
                clips = (*clips, AudioPart(media, start, media.duration))
            else:
                part = replace_audio
                old = clips[part]
                start = old.start
                clip = AudioPart(media, start, min(media.duration, old.end - start))
                clips = (*clips[:part], clip, *clips[part + 1:])
            updated = (*tracks[:index], track.with_clips(clips), *tracks[index + 1:])
        self.project_menu.record_history()
        self.inspector.set_audio_tracks(updated, index, part)
        self.select_audio(index, part)
        label = "Audio reemplazado" if replace_audio is not None else "Audio añadido"
        hint = ""
        if len(self.inspector.clips) == 1 and self.inspector.base.still:
            hint = " Clic derecho en la imagen → Ajustar al audio."
        self.statusBar().showMessage(f"{label} en {format_time(start)}.{hint}", 5500)
        return True

    def select_media(self):
        if self.jobs.cancel is not None:
            return
        paths, _ = QFileDialog.getOpenFileNames(self, "Importar medios")
        self.import_media(paths)

    def dragEnterEvent(self, event):
        if self.jobs.cancel is None and any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.import_media(paths)
            event.acceptProposedAction()

    def import_media(self, paths):
        if not paths or self.jobs.cancel is not None:
            return
        tools = self.tools
        if tools is None:
            self.statusBar().showMessage("Instala o selecciona FFmpeg en Componentes y dependencias.")
            return
        imported = frozenset(self.sources)

        def probe_all(cancel, progress):
            media, errors = [], []
            unique = {}
            for path in dict.fromkeys(paths):
                if cancel.is_set():
                    raise Cancelled("Importación cancelada.")
                try:
                    resolved = Path(path).resolve()
                    if resolved not in imported:
                        unique.setdefault(resolved, None)
                except (OSError, RuntimeError, ValueError) as error:
                    errors.append(f"{Path(path).name}\n{error}")
            for index, path in enumerate(unique, 1):
                try:
                    media.append(tools.probe(path, cancel))
                except Cancelled:
                    raise
                except (OSError, MediaError, ValueError) as error:
                    errors.append(f"{Path(path).name}\n{error}")
                progress(round(index / len(unique) * 100))
            if not unique:
                progress(100)
            return media, errors

        self.run_job("Inspeccionando archivos…", probe_all, self._add_media)

    def _add_media(self, result, assign_primary=True):
        media, errors = result
        added = False
        first_video = first_photo = None
        for item in media:
            if item.path in self.sources:
                continue
            self.sources.add(item.path)
            added = True
            entry = self.library.add_media(item)
            if item.still and first_photo is None:
                first_photo = entry
            if item.has_video and not item.still and first_video is None:
                first_video = entry
        primary = first_video or first_photo
        if assign_primary and self.inspector.base is None and primary is not None:
            if not primary.isHidden():
                self.library.setCurrentItem(primary)
            self._use_primary(primary.data(Qt.ItemDataRole.UserRole))
        if errors:
            QMessageBox.warning(self, "Algunos archivos no se pudieron abrir", "\n\n".join(errors[:5]))
        if added:
            self.library.queue_thumbnails()
            self.project_menu.changed()
        self._controls()

    def open_library(self):
        if self.jobs.cancel is not None:
            return
        self.run_job("Revisando la biblioteca de memes…", lambda cancel, _: inspect_library(cancel),
                     self._show_library)

    def _show_library(self, scan):
        selected = self.selected_media()
        preferences = LibraryPreferences(self.settings)
        dialog = LibraryDialog(self, scan, bool(selected and selected.has_video),
                               can_overlay=self.inspector.base is not None, preferences=preferences,
                               tools=self.tools, fps=self.inspector.fps.currentData())
        result = dialog.exec()
        dialog.deleteLater()
        if result == EXPORT_LIBRARY:
            entries, directory, name = dialog.export_request
            self.run_job("Exportando biblioteca…",
                         lambda cancel, progress: export_library(entries, directory, name, cancel, progress),
                         lambda target: self.statusBar().showMessage(f"Biblioteca exportada en {target}"))
        elif result == IMPORT_LIBRARY:
            directory, tools = dialog.import_directory, self.tools
            self.run_job("Verificando biblioteca para importar…",
                         lambda cancel, progress: plan_import(directory, tools, cancel, progress),
                         lambda plan: self._confirm_library_import(plan, tools))
        elif result == 2 and selected:
            layers = self.inspector.layers
            layer = layers[self.inspector.layer_index] if layers else None
            chroma = bool(layer and layer.media.path == selected.path and layer.chroma)
            self._save_meme(selected, chroma=chroma)
        elif dialog.chosen is not None:
            entry = dialog.chosen
            chroma = dialog.chosen_chroma
            overlay = dialog.chosen_overlay
            tools = self.tools
            if tools is None:
                self.statusBar().showMessage("Configura FFmpeg para añadir un meme al proyecto.")
                return

            def verify(cancel, _):
                media = tools.probe(verify_asset(entry, cancel), cancel)
                prepared = overlay
                if prepared is None and entry.settings is not None:
                    prepared = entry.settings.overlay(media, chroma=chroma)
                return media, prepared

            def insert(result):
                media, prepared = result
                if self._add_as_layer(media, entry.name, chroma=chroma and chroma_available(media, entry.settings),
                                      overlay=prepared):
                    preferences.record_use(entry.identifier)

            self.run_job("Verificando y cargando meme…", verify, insert)

    def _confirm_library_import(self, plan, tools):
        summary = (f"Fichas que se añadirán    {len(plan.additions)}\n"
                   f"Fichas idénticas que se omitirán    {plan.skipped}\n"
                   f"Fichas que recibirán otro identificador    {plan.collisions}\n"
                   f"Recursos verificados    {len(plan.assets)}")
        if not plan.additions:
            QMessageBox.information(self, "Importar biblioteca", summary)
            return
        choice = QMessageBox.question(self, "Importar biblioteca", summary,
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                      QMessageBox.StandardButton.Cancel)
        if choice == QMessageBox.StandardButton.Yes:
            self.run_job("Importando biblioteca…",
                         lambda cancel, progress: import_library(plan, tools, cancel, progress),
                         lambda count: self.statusBar().showMessage(f"Biblioteca importada · {count} fichas añadidas"))

    def _save_meme(self, media, *, chroma=False, settings=None):
        key = settings.chroma_settings if settings else None
        metadata = LibraryMetadataDialog(self, media.path.stem, chroma=chroma and chroma_available(media, settings),
                                         key=key)
        if not metadata.exec():
            return
        fields = metadata.fields()
        tools = self.tools
        self.run_job("Guardando en la biblioteca…",
                     lambda cancel, progress: save_asset(media, **fields, cancel=cancel, progress=progress,
                                                         tools=tools, settings=settings),
                     lambda entry: self.statusBar().showMessage(f"Guardado en biblioteca · {entry.name}"))

    def project_snapshot(self):
        media = tuple(entry.data(Qt.ItemDataRole.UserRole) for entry in self.library.entries())
        edit = self.snapshot_edit() if self.inspector.base is not None else None
        auxiliary = self.sources - {item.path for item in media}
        return Project(media, edit, tuple(sorted(auxiliary)), self.timeline.markers)

    def restore_project(self, project, *, keep_timeline_view=False):
        self._monitor_seek.stop()
        self.document_revision += 1
        if self.jobs.cancel is not None:
            self.jobs.cancel.set()
        if not keep_timeline_view:
            self.copied_blocks = None
        captions = (keep_timeline_view and self.preview.canvas_mode and self.preview.canvas.caption_mode
                    and project.edit is not None and bool(project.edit.cues))
        position = self.timeline.time
        self.preview.detach_segment()
        self.quick_preview.invalidate()
        visual = (keep_timeline_view and self.preview.canvas_mode and not self.preview.canvas.caption_mode
                  and project.edit is not None and bool(project.edit.titles or project.edit.overlays))
        active = self.timeline.item_selection
        previous, self.proxy = self.proxy, None
        if project.edit is None:
            self.preview.load()
            self.inspector.set_background_color(DEFAULT_CANVAS_BACKGROUND)
        elif self.preview.canvas_mode:
            self.preview.show_canvas(False)
        self.cues = ()
        self.titles = ()
        self.range.clear()
        self.timeline.set_edit(None, reset_view=not keep_timeline_view)
        self._cursor_clips = None
        self.timeline.set_markers(project.markers)
        self.preview.photo.stop()
        self.thumbnails.prepare(self.tools, ())
        self.waveforms.prepare(self.tools, ())
        self.inspector.caption_height = 0
        self.inspector.set_clips(())
        self.inspector.set_layers(())
        self.inspector.set_audio_tracks(())
        self.sources = set(project.sources) - {item.path for item in project.media}
        self.library.clear()
        self.library.set_usages({})
        self._add_media((project.media, []), assign_primary=False)
        if project.edit is not None:
            self.cues = project.edit.cues
            self.titles = project.edit.titles
            self.inspector.restore(project.edit)
            self.edit_changed()
            self.seek_timeline(position if keep_timeline_view else 0, exact=True)
        self._discard_preview(previous)
        self._controls()
        if captions:
            self.timeline.set_position(position)
            self.toggle_caption_canvas(True)
        elif visual:
            self.timeline.set_position(position)
            if active and active[0] in ("title", "overlay"):
                items = self.titles if active[0] == "title" else self.inspector.layers
                if 0 <= active[1] < len(items):
                    self.select_track(*active)
            self.toggle_layer_canvas(True)

    def set_primary(self):
        media = self.selected_media()
        if media and media.has_video:
            self._use_primary(media)

    def _use_primary(self, media):
        if self.inspector.clips:
            self._replace_primary(media, self.inspector.clip_index)
        else:
            clips = (VideoClip.from_media(media),)
            if self.inspector.valid_clips(clips):
                self._set_track(clips, 0)

    def _replace_primary(self, media, index):
        if self.jobs.cancel is not None:
            return
        clips = self.inspector.clips
        fps = self.inspector.fps.currentData()
        try:
            candidate = prepare_video_replacement(clips, index, media, fps)
        except MediaError as error:
            self.statusBar().showMessage(str(error), 6000)
            return
        updated = candidate.full
        if updated[index].duration != clips[index].duration:
            updated = self._choose_replacement_duration(index, clips[index].duration, candidate)
            if updated is None:
                return
        if updated != clips and self.inspector.valid_clips(updated):
            self.project_menu.record_history()
            self._set_track(updated, index)

    def _choose_replacement_duration(self, index, old_duration, candidate):
        new_clip = candidate.full[index]
        can_keep = candidate.same_duration is not None
        before_end, after_end = candidate.before_end, candidate.after_end
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Reemplazar clip")
        dialog.setText(f"Clip {index + 1} · {new_clip.media.path.name}")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        details = ["Se conservan el grupo, el volumen, los ajustes de imagen y la transición.",
                   f"Duración actual: {format_time(old_duration)}. Video nuevo: {format_time(new_clip.duration)}."]
        if not can_keep:
            details.append("El video nuevo es demasiado corto para conservar la duración actual.")
        if before_end != after_end:
            details.append(f"Con el video completo, el montaje pasa de {format_time(before_end)} a "
                           f"{format_time(after_end)}. Las capas, los subtítulos y las demás pistas mantienen sus "
                           "tiempos. El contenido que quede fuera del montaje queda fuera de la exportación.")
        if candidate.adjusts_transition:
            details.append("Con el video completo, la duración visible de una transición se ajustará al espacio disponible.")
        dialog.setInformativeText("\n\n".join(details))
        keep = dialog.addButton("Conservar duración", QMessageBox.ButtonRole.AcceptRole) if can_keep else None
        use_full = dialog.addButton("Usar video completo", QMessageBox.ButtonRole.AcceptRole)
        cancel = dialog.addButton(QMessageBox.StandardButton.Cancel)
        dialog.setDefaultButton(keep or cancel)
        dialog.setEscapeButton(cancel)
        dialog.exec()
        chosen = dialog.clickedButton()
        if keep is not None and chosen is keep:
            return candidate.same_duration
        return candidate.full if chosen is use_full else None

    def _audio_end(self):
        return max((part.end for track in self.inspector.audio_tracks if not track.muted and track.volume
                    for part in track.clips), default=0)

    def fit_photo_to_audio(self):
        if not self.inspector.fit_audio.isEnabled():
            return
        fps = self.inspector.fps.currentData()
        duration = math.ceil(self._audio_end() * fps - 1e-8) / fps
        if duration > self.inspector.photo_duration.maximum():
            self.statusBar().showMessage("La duración del audio supera el máximo de 24 horas.", 4500)
            return
        self.project_menu.record_history()
        self.inspector.photo_duration.setValue(duration)
        self.statusBar().showMessage("Imagen ajustada al final del audio activo. Ctrl+Z para deshacer.", 4500)

    def _seek_photo(self, elapsed):
        if self.preview.photo_mode and self.timeline.spans:
            span = self.timeline.spans[self.inspector.clip_index]
            self.preview.set_photo_time(elapsed, span.clip.duration)
            self.timeline.set_position(span.start / self.timeline.edit.fps + elapsed, follow=True)

    def show_original(self, *, autoplay=False, position=None):
        self._monitor_seek.stop()
        self.quick_preview.cancel()
        if self.inspector.clips:
            clip = self.inspector.clips[self.inspector.clip_index]
            seconds = clip.start if position is None else position
            if clip.media.still:
                self.preview.show_photo(self.tools, clip, clip.timeline_offset(seconds))
                span = montage(self.inspector.clips, self.inspector.fps.currentData())[self.inspector.clip_index]
                self.timeline.set_position(span.start / self.inspector.fps.currentData() + clip.timeline_offset(seconds))
                return
            self.preview.load(clip.media.path, clip.media.path.name, round(seconds * 1000),
                              autoplay=autoplay, audio_index=clip.media.audio_index)
            self.update_timeline_cursor(round(seconds * 1000))

    def play_original(self):
        if not self.preview.play.isEnabled():
            return
        self._monitor_seek.stop()
        self.quick_preview.cancel()
        if self.preview.edition or self.preview.stack.currentWidget() is self.preview.edit_pending:
            position = self.timeline.time
            index, start = clip_at(self.inspector.clips, position, self.inspector.fps.currentData())
            self.select_clip(index)
            clip = self.inspector.clips[index]
            self.show_original(autoplay=True, position=min(clip.end, clip.source_time(position - start)))
            return
        index = self.inspector.clip_index
        clip = self.inspector.clips[index]
        if clip.media.still:
            self.show_original()
            return
        if (not self.preview.edition and not self.preview.canvas_mode and
                Path(self.preview.player.source().toLocalFile()) == clip.media.path):
            self.preview.edit_source = False
            self.preview.update_monitor()
            self.preview.toggle()
            return
        span = montage(self.inspector.clips, self.inspector.fps.currentData())[index]
        elapsed = self.timeline.time - span.start / self.inspector.fps.currentData()
        position = clip.source_time(elapsed) if 0 <= elapsed < clip.duration else clip.start
        self.show_original(autoplay=True, position=position)

    def preview_interval(self):
        if not self.preview.interval.isEnabled():
            return
        self.quick_preview.cancel()
        self.preview.player.pause()
        dialog = PreviewIntervalDialog(self, self.tools, self.snapshot_edit(preview=True),
                                       self.timeline.time, self.timeline.markers)
        dialog.exec()
        dialog.deleteLater()

    def play_edit(self):
        if not self.render_button.isEnabled():
            return
        self._monitor_seek.stop()
        self.quick_preview.cancel()
        if self.proxy and self.proxy.is_file() and not self.proxy_stale:
            if self.preview.edition and not self.preview.canvas_mode and not self.preview.segment:
                self.preview.toggle()
            else:
                self._play_render(self.proxy, position=self.timeline.time, autoplay=True)
        else:
            self.render(True, position=self.timeline.time, autoplay=True)

    def toggle_playback(self):
        if self.preview.player.isPlaying() and self.preview.edition:
            self.preview.player.pause()
            return
        if not self.render_button.isEnabled():
            return
        if self.preview.canvas_mode:
            self.preview.show_canvas(False)
        self.play_edit()

    def play_quick_preview(self):
        if not self.preview.quick.isEnabled():
            return
        self._monitor_seek.stop()
        if self.quick_preview.pending and not self._automatic_preview:
            self.quick_preview.cancel()
            self.statusBar().showMessage("Vista rápida cancelada.", 3500)
        elif self.preview.segment and self.preview.player.isPlaying() and not self._automatic_preview:
            self.preview.player.pause()
        else:
            position = self.timeline.time
            bounds = None if self._automatic_preview else self.preview.segment
            if bounds and not bounds[0] <= position < bounds[1]:
                bounds = None
            self._request_quick(position, autoplay=True, bounds=bounds)

    def _request_quick(self, position, *, autoplay, bounds=None, automatic=False):
        self._automatic_preview = automatic
        self.preview.player.pause()
        self.statusBar().showMessage("Preparando vista rápida…")
        self.quick_preview.request(self.tools, self.snapshot_edit(True), position, autoplay, bounds)

    def _quick_controls(self, *_):
        self.preview.quick.setEnabled(self.export_button.isEnabled() and bool(self.timeline.duration))
        self.timeline_play.setEnabled(self.render_button.isEnabled() and bool(self.timeline.duration))
        self.timeline_play.setText("Pausar" if self.preview.edition and self.preview.player.isPlaying() else "Reproducir")
        self.preview.quick.setText("Cancelar vista rápida" if self.quick_preview.pending and not self._automatic_preview else
                                   "Pausar vista rápida" if self.preview.segment and self.preview.player.isPlaying() else
                                   "Vista rápida")

    def _quick_ready(self, path, request):
        local = round((request.position - request.bounds[0]) * 1000)
        self.preview.load(path, position=local, edition=True, autoplay=request.autoplay,
                          exact=not request.autoplay, segment=request.bounds, montage_duration=request.edit.duration,
                          edit_source=self._automatic_preview)
        self.timeline.set_position(request.position, follow=True)
        self.statusBar().showMessage("Edición actualizada." if self._automatic_preview else "Vista rápida preparada.", 2500)

    def _quick_failed(self, message):
        if self._automatic_preview:
            self.preview.edit_pending.setText("No se pudo mostrar la edición.")
            self.statusBar().showMessage(f"Vista previa de la edición: {message}", 7000)
            return
        if self.preview.segment:
            position = self.timeline.time
            self.preview.detach_segment()
            self.seek_timeline(position)
        self.statusBar().showMessage(f"Vista rápida: {message}", 7000)

    def _quick_playback_end(self, status):
        if (self.preview.segment and not self.quick_preview.pending and not self.preview.changing_source
                and status == QMediaPlayer.MediaStatus.EndOfMedia):
            self.timeline.set_position(self.preview.segment[1], follow=True)

    def select_clip(self, index, *, panel=True):
        if index != self.inspector.clip_index:
            self.inspector.select_clip(index)
        if panel:
            self.inspector.setCurrentIndex(0)
        self.timeline.set_selection(index)
        self._clip_controls()

    def _set_track(self, clips, selected):
        self.timeline.select_item(None)
        self.inspector.set_clips(clips, selected)
        self.inspector.setCurrentIndex(0)
        position = montage(clips, self.inspector.fps.currentData())[selected].start / self.inspector.fps.currentData()
        self.timeline.set_position(position)
        self.edit_changed()
        self.seek_timeline(position, exact=True)
        self._controls()

    def append_clip(self):
        if self.append_button.isEnabled():
            self._place_media(self.selected_media(), "video")

    def split_clip(self):
        if not self.split_button.isEnabled():
            return
        item = self.timeline.item_selection
        if item and item[0] == "audio":
            self._split_audio(item[1], self.timeline.time)
            return
        fps = self.inspector.fps.currentData()
        position = round(self.timeline.time * fps) / fps
        index, start = clip_at(self.inspector.clips, position, fps)
        self._split_clip_at(index, position - start)

    def _split_clip_at(self, index, offset):
        if not self.split_button.isEnabled():
            return
        try:
            updated = split_clips(self.inspector.clips, index, offset, self.inspector.fps.currentData())
        except MediaError as error:
            self.statusBar().showMessage(str(error))
            return
        self.project_menu.record_history()
        self._set_track(updated, index + 1)

    def _split_audio(self, index, position):
        try:
            updated = split_audio_at(self.snapshot_edit(), index, position)
        except MediaError as error:
            self.statusBar().showMessage(str(error), 4000)
            return
        lane, part, _ = audio_items(updated.audio_tracks)[index + 1]
        self.project_menu.record_history()
        self.inspector.set_audio_tracks(updated.audio_tracks, lane, part)
        self.select_audio(lane, part)
        self.edit_changed()

    def duplicate_clip(self):
        if self.duplicate_button.isEnabled():
            clips = self.inspector.clips
            index = self.inspector.clip_index
            self.project_menu.record_history()
            self._set_track((*clips[:index + 1], replace(clips[index], group_id=0), *clips[index + 1:]), index + 1)

    def duplicate_selected(self):
        if self.jobs.cancel is not None or not self.inspector.clips or self.timeline.group_selection:
            return
        track, index = self.timeline.active_selection
        if track == "video":
            self.duplicate_clip()
        elif track == "title" and 0 <= index < len(self.titles):
            title = self.titles[index]
            self.project_menu.record_history()
            self.titles = (*self.titles, replace(title, group_id=0, y=title.y + (6 if title.y <= 94 else -6)))
            self.select_track("title", len(self.titles) - 1)
            self.edit_changed()
        elif track == "overlay" and 0 <= index < len(self.inspector.layers):
            layers = self.inspector.layers
            layer = layers[index]
            self.project_menu.record_history()
            copy = replace(layer, group_id=0, x=layer.x + (6 if layer.x <= 94 else -6))
            self.inspector.set_layers((*layers, copy), len(layers))
            self.select_layer(len(layers))
            self.edit_changed()

    def reorder_clip(self, offset):
        if self.jobs.cancel is not None:
            return
        clips = list(self.inspector.clips)
        index = self.inspector.clip_index
        destination = index + offset
        if 0 <= destination < len(clips):
            clips.insert(destination, clips.pop(index))
            self._set_track(clips, destination)

    def remove_selected(self):
        if self.timeline.group_selection and self.jobs.cancel is None:
            project = self.project_snapshot()
            group = self.timeline.group_selection
            try:
                edit = remove_blocks(project.edit, group)
            except MediaError as error:
                self.statusBar().showMessage(str(error), 4500)
                return
            position = self.timeline.time
            self.project_menu.record_history()
            self.restore_project(replace(project, edit=edit), keep_timeline_view=True)
            self.seek_timeline(min(position, edit.duration))
            self.statusBar().showMessage(f"Se quitaron {len(group)} bloques. Ctrl+Z para deshacer.", 4500)
            return
        if not self.remove_button.isEnabled():
            return
        self.project_menu.record_history()
        item = self.timeline.item_selection
        if item is None:
            clips = self.inspector.clips
            index = self.inspector.clip_index
            self._set_track((*clips[:index], *clips[index + 1:]), min(index, len(clips) - 2))
            return
        track, index = item
        if track == "overlay":
            self.inspector.select_layer(index)
            self.clear_layer()
        elif track == "audio":
            self.clear_sound(index)
        else:
            if track == "subtitle":
                self.cues = self.cues[:index] + self.cues[index + 1:]
            else:
                self.titles = self.titles[:index] + self.titles[index + 1:]
            self._forget_item(track)
            self.edit_changed()

    def _forget_item(self, track):
        item = self.timeline.item_selection
        if item is not None and item[0] == track:
            self.timeline.select_item((track, -1))

    def trim_at_head(self, from_left, all_tracks, *_):
        if not self.trim_button.isEnabled():
            return
        project = self.project_snapshot()
        selection = None if all_tracks else (self.timeline.item_selection or ("video", self.inspector.clip_index))
        position = self.timeline.time
        try:
            project.edit.validate()
            edit = cut_at_head(project.edit, position, from_left=from_left, selection=selection)
            edit.validate()
        except MediaError as error:
            self.statusBar().showMessage(str(error))
            return
        self.project_menu.record_history()
        self.restore_project(replace(project, edit=edit), keep_timeline_view=True)
        self.seek_timeline(0 if from_left and all_tracks else min(position, edit.duration))
        self.statusBar().showMessage("Recorte aplicado a todas las pistas." if all_tracks else "Recorte aplicado al bloque.")

    def remove_timeline_interval(self):
        if not self.trim_button.isEnabled():
            return
        project = self.project_snapshot()
        self.preview.player.pause()
        dialog = RemoveIntervalDialog(self, project.edit, self.timeline.time, project.markers)
        if dialog.exec() and dialog.result_edit is not None:
            updated = dialog.result_edit
            self.project_menu.record_history()
            self.restore_project(replace(project, edit=updated), keep_timeline_view=True)
            self.seek_timeline(min(dialog.cut_start, updated.duration))
            self.statusBar().showMessage("Tramo quitado de todas las pistas. Ctrl+Z deshace el corte.", 4500)
        dialog.deleteLater()

    def freeze_clip(self, index=None):
        if self.jobs.cancel is not None or self.tools is None or not self.inspector.clips:
            return
        index = self.inspector.clip_index if index is None else index
        if not 0 <= index < len(self.inspector.clips):
            return
        clip = self.inspector.clips[index]
        if clip.media.still:
            return
        self.preview.player.pause()
        dialog = FreezeDialog(self, self.snapshot_edit(), index, self.timeline.time)
        accepted = dialog.exec()
        moment, duration = dialog.values() if accepted else (0, 0)
        dialog.deleteLater()
        if not accepted:
            return
        tools, media = self.tools, clip.media
        self.run_job("Extrayendo fotograma…",
                     lambda cancel, progress: freeze_frame(tools, media, moment, cancel, progress=progress),
                     lambda still: self._insert_freeze(index, clip, still, duration))

    def _insert_freeze(self, index, original_clip, still, duration):
        clips = self.inspector.clips
        if not 0 <= index < len(clips) or clips[index] != original_clip:
            return
        base = clips[index]
        frozen = VideoClip(still, 0, duration, volume=base.volume, look=base.look, transition=base.transition,
                           group_id=base.group_id, transform=base.transform)
        updated = (*clips[:index], replace(base, transition=None), frozen, *clips[index + 1:])
        try:
            self.snapshot_edit().with_clips(updated).validate()
        except MediaError as error:
            self.statusBar().showMessage(str(error), 5500)
            return
        if not self.inspector.valid_clips(updated):
            return
        self.project_menu.record_history()
        self._add_media(([still], []), assign_primary=False)
        self._name_library_media(still, f"Congelado · {base.media.path.stem}")
        self._set_track(updated, index + 1)
        self.statusBar().showMessage("Fotograma congelado insertado. Cambia su duración en Lienzo. "
                                     "Ctrl+Z para deshacer.", 5000)

    def reverse_clip(self, index=None):
        if self.jobs.cancel is not None or self.tools is None or not self.inspector.clips:
            return
        index = self.inspector.clip_index if index is None else index
        if not 0 <= index < len(self.inspector.clips):
            return
        clip = self.inspector.clips[index]
        if clip.media.still:
            return
        self.preview.player.pause()
        dialog = ReverseDialog(self, clip)
        accepted = dialog.exec()
        reverse_audio = dialog.reverse_audio if accepted else False
        dialog.deleteLater()
        if not accepted:
            return
        tools, media, start, end = self.tools, clip.media, clip.start, clip.end
        self.run_job("Invirtiendo clip…",
                     lambda cancel, progress: reverse_media(tools, media, start, end, cancel,
                                                            reverse_audio=reverse_audio, progress=progress),
                     lambda derived: self._replace_reversed(index, clip, derived))

    def _replace_reversed(self, index, original_clip, derived):
        clips = self.inspector.clips
        if not 0 <= index < len(clips) or clips[index] != original_clip:
            return
        base = clips[index]
        end = min(base.source_duration, derived.duration)
        reversed_clip = replace(base, media=derived, start=0, end=end)
        updated = (*clips[:index], reversed_clip, *clips[index + 1:])
        try:
            self.snapshot_edit().with_clips(updated).validate()
        except MediaError as error:
            self.statusBar().showMessage(str(error), 5500)
            return
        if not self.inspector.valid_clips(updated):
            return
        self.project_menu.record_history()
        self._add_media(([derived], []), assign_primary=False)
        self._name_library_media(derived, f"{base.media.path.stem} · invertido")
        self._set_track(updated, index)
        self.statusBar().showMessage("Clip invertido y guardado como derivado. Ctrl+Z para deshacer.", 5000)

    def _name_library_media(self, media, label):
        for entry in self.library.entries():
            if entry.data(Qt.ItemDataRole.UserRole).path == media.path:
                self.library.set_media_name(entry, label)
                break
        self._filter_media()

    def remove_silences(self):
        if self.jobs.cancel is not None or self.tools is None or not self.inspector.clips:
            return
        project = self.project_snapshot()
        self.preview.player.pause()
        dialog = RemoveSilencesDialog(self, self.tools, project.edit)
        if dialog.exec() and dialog.result_edit is not None:
            updated = dialog.result_edit
            position = self.timeline.time
            self.project_menu.record_history()
            self.restore_project(replace(project, edit=updated), keep_timeline_view=True)
            self.seek_timeline(min(position, updated.duration))
            self.statusBar().showMessage("Silencios quitados de todas las pistas. Ctrl+Z deshace el cambio.", 4500)
        dialog.deleteLater()

    def trim_edge(self, track, index, from_left, position):
        if self.jobs.cancel is not None or not self.inspector.clips:
            return
        if track == "title":
            title = self.titles[index]
            start, end = (position, title.end) if from_left else (title.start, position)
            self._set_title_range(index, start, end)
            return
        edit = self.snapshot_edit()
        try:
            edit.validate()
            updated = cut_at_head(edit, position, from_left=from_left, selection=(track, index))
            updated.validate()
        except MediaError as error:
            self.statusBar().showMessage(str(error))
            return
        if edit == updated:
            return
        self.project_menu.record_history()
        if track == "video":
            self.inspector.replace_clip(index, updated.clips[index])
            self.select_clip(index)
        else:
            lane, part, _ = audio_items(updated.audio_tracks)[index]
            self.inspector.set_audio_tracks(updated.audio_tracks, lane, part)
            self.select_audio(lane, part)
        self.edit_changed()
        self.statusBar().showMessage("Recorte aplicado al bloque.")

    def edit_clip(self):
        index = self.inspector.clip_index
        clips = self.inspector.clips
        dialog = ClipDialog(self, self.snapshot_edit(), index, self.tools, self.timeline.time)
        if dialog.exec() and dialog.clip != clips[index]:
            self.inspector.replace_clip(index, dialog.clip)
            self.edit_changed()

    def set_layer(self):
        self._place_media(self.selected_media(), "overlay", start=self.timeline.time)

    def clear_layer(self):
        self._forget_item("overlay")
        index = self.inspector.layer_index
        layers = self.inspector.layers
        self.inspector.set_layers((*layers[:index], *layers[index + 1:]), index)
        if not (self.inspector.layers or self.titles) and self.preview.canvas_mode and not self.preview.canvas.caption_mode:
            self.toggle_layer_canvas(False)
        self.edit_changed()
        self._controls()

    def select_layer(self, index):
        if 0 <= index < len(self.inspector.layers):
            self.inspector.select_layer(index)
            self.inspector.setCurrentIndex(1)
            self.timeline.select_item(("overlay", index))
            self._clip_controls()
            if self.preview.canvas_mode and not self.preview.canvas.caption_mode:
                self._seek_selected_layer()
                self._update_canvas()

    def reorder_layer(self, offset):
        layers = list(self.inspector.layers)
        index = self.inspector.layer_index
        destination = index + offset
        if 0 <= destination < len(layers):
            layers.insert(destination, layers.pop(index))
            self.inspector.set_layers(layers, destination)
            self.timeline.select_item(("overlay", destination))
            self.edit_changed()

    def transform_layer(self, index, layer):
        if self.jobs.cancel is None and 0 <= index < len(self.inspector.layers):
            self.inspector.update_layer(index, layer)
            self.inspector.select_layer(index)
            self.edit_changed()

    def toggle_layer_canvas(self, enabled):
        if enabled and not self.preview.layers.isEnabled():
            return
        self._show_edit_canvas(enabled)

    def toggle_caption_canvas(self, enabled):
        if enabled and not self.preview.captions.isEnabled():
            return
        self._show_edit_canvas(enabled, captions=True)

    def _show_edit_canvas(self, enabled, *, captions=False):
        if enabled:
            self._monitor_seek.stop()
            self.quick_preview.cancel()
        position = self.timeline.time
        self.preview.show_canvas(enabled, captions=captions)
        if enabled:
            if captions:
                self.timeline.set_position(caption_frame_time(self.snapshot_edit(), position), follow=True)
            elif self.timeline.item_selection and self.timeline.item_selection[0] == "title":
                index = self.timeline.item_selection[1]
                if 0 <= index < len(self.titles):
                    self._seek_selected_title(index)
            elif self.inspector.layers:
                self._seek_selected_layer()
            self._update_canvas()
        else:
            self.seek_timeline(position, exact=True)
        self._clip_controls()

    def _seek_selected_layer(self):
        edit = self.snapshot_edit()
        layer = edit.overlays[self.inspector.layer_index]
        position = frame_time(edit, self.timeline.time)
        if not layer.start <= position < layer.start + overlay_span(layer, edit.duration):
            first = math.ceil(layer.start * edit.fps) / edit.fps
            self.timeline.set_position(min(edit.duration, first))

    def _update_canvas(self):
        if not self.preview.canvas_mode:
            return
        if self.preview.canvas.caption_mode and not self.cues:
            self._show_edit_canvas(False)
        elif not self.preview.canvas.caption_mode and not (self.titles or self.inspector.layers):
            self._show_edit_canvas(False)
        else:
            edit = self.snapshot_edit(True)
            item = self.timeline.item_selection
            title = item[1] if item and item[0] == "title" else None
            layer = self.inspector.layer_index if title is None else None
            self.preview.canvas.show_scene(self.tools, edit, self.timeline.time, layer, title)
            self.preview.set_time(self.preview.canvas.time, edit.duration)

    def position_captions(self, height):
        if self.jobs.cancel is None and self.cues and self.inspector.caption_height != height:
            self.project_menu.record_history()
            self.inspector.caption_height = height
            self.edit_changed()

    def _panel_preferences(self):
        return ((self.editor_split, "workspace/editor_sizes", [220, 675, 285]),
                (self.workspace_split, "workspace/timeline_sizes", [440, 210]))

    def _restore_panels(self):
        for splitter, key, defaults in self._panel_preferences():
            try:
                sizes = [int(value) for value in self.settings.value(key, defaults, list)]
            except (ValueError, TypeError):
                sizes = defaults
            if len(sizes) != splitter.count() or any(not 0 < value <= 32768 for value in sizes):
                sizes = defaults
            splitter.setSizes(sizes)

    def _reset_panels(self):
        for splitter, key, defaults in self._panel_preferences():
            self.settings.remove(key)
            splitter.setSizes(defaults)

    def _sync_timeline_view(self):
        timeline = self.timeline
        with QSignalBlocker(self.timeline_pan):
            self.timeline_pan.setRange(0, round(timeline.max_view_start * 1000))
            self.timeline_pan.setSingleStep(max(1, round(timeline.visible_duration * 100)))
            self.timeline_pan.setPageStep(round(timeline.visible_duration * 1000))
            self.timeline_pan.setValue(round(timeline.view_start * 1000))
        zoomed = timeline.max_view_start > 0
        self.timeline_pan.setVisible(zoomed)
        self.zoom_fit.setEnabled(zoomed)
        self.zoom_out.setEnabled(zoomed)
        self.zoom_in.setEnabled(timeline.zoom < timeline.max_zoom)
        self.timeline_go.setEnabled(bool(timeline.duration))

    def _queue_thumbnails(self):
        self.thumbnails.prepare(self.tools, self.timeline.thumbnail_clips())

    def _toggle_snap(self, enabled):
        self.timeline.snap_enabled = enabled

    def set_sound(self):
        self._place_media(self.selected_media(), "audio")

    def clear_sound(self, index=None, *, whole_track=False):
        tracks = self.inspector.audio_tracks
        if self.jobs.cancel is not None or not tracks:
            return
        if index is None:
            lane, part = self.inspector.audio_index, self.inspector.audio_part_index
        else:
            items = audio_items(tracks)
            if not 0 <= index < len(items):
                return
            lane, part, _ = items[index]
        track = tracks[lane]
        if track.locked:
            self.statusBar().showMessage(f"Desbloquea «{audio_track_name(track, lane)}» para quitar el clip.", 4500)
            return
        clips = () if whole_track else (*track.clips[:part], *track.clips[part + 1:])
        retained = (track.with_clips(clips),) if clips else ()
        self.project_menu.record_history()
        self.inspector.set_audio_tracks((*tracks[:lane], *retained, *tracks[lane + 1:]), lane, part if clips else 0)
        if self.timeline.item_selection and self.timeline.item_selection[0] == "audio":
            if self.inspector.audio_tracks:
                self.select_audio(self.inspector.audio_index, self.inspector.audio_part_index)
            else:
                self.timeline.select_item(("audio", -1))
        self.edit_changed()

    def select_audio(self, index, part=0):
        if 0 <= index < len(self.inspector.audio_tracks):
            self.inspector.select_audio(index, part)
            self.inspector.setCurrentIndex(2)
            self.timeline.select_item(("audio", audio_index(self.inspector.audio_tracks, index,
                                                           self.inspector.audio_part_index)))
            self._clip_controls()

    def _inspected_media(self):
        tab = self.inspector.currentIndex()
        if tab == 0 and self.inspector.clips:
            return self.inspector.clips[self.inspector.clip_index].media
        if tab == 1 and self.inspector.layers:
            return self.inspector.layers[self.inspector.layer_index].media
        if tab == 2 and self.inspector.audio_tracks:
            return self.inspector.sound
        return None

    def _change_audio_stream(self, index):
        media = self._inspected_media()
        if (self.jobs.cancel is not None or media is None or type(index) is not int
                or index == media.audio_index or not 0 <= index < media.audio_streams):
            self.inspector.sync_audio_streams()
            return
        tools = self.tools
        if tools is None:
            self.inspector.sync_audio_streams()
            self.statusBar().showMessage("Configura FFmpeg para cambiar el flujo de audio.", 4500)
            return
        path = media.path
        target_index = index
        tab = self.inspector.currentIndex()
        selected_clip = self.inspector.clip_index
        selected_layer = self.inspector.layer_index
        selected_audio = self.inspector.audio_index
        selected_part = self.inspector.audio_part_index

        def probe_stream(cancel, _progress):
            replacement = tools.probe(path, cancel, audio_index=target_index)
            if replacement != replace(media, audio_index=target_index):
                raise MediaError("El medio cambió. Vuelve a importarlo antes de cambiar el flujo de audio.")
            return replacement

        def apply_stream(replacement):
            current = self.project_snapshot()
            if not any(item.path == path for item in current.media):
                self.inspector.sync_audio_streams()
                return
            updated = replace_media(current, replacement)
            position = self.timeline.time
            self.project_menu.record_history()
            self.restore_project(updated, keep_timeline_view=True)
            if updated.edit is not None:
                if tab == 2 and updated.edit.audio_tracks:
                    self.select_audio(min(selected_audio, len(updated.edit.audio_tracks) - 1), selected_part)
                elif tab == 1 and updated.edit.overlays:
                    layer = min(selected_layer, len(updated.edit.overlays) - 1)
                    self.inspector.set_layers(updated.edit.overlays, layer)
                    self.select_layer(layer)
                elif updated.edit.clips:
                    self.select_clip(min(selected_clip, len(updated.edit.clips) - 1))
                self.seek_timeline(min(position, updated.edit.duration), exact=True)
            self.statusBar().showMessage(
                f"Flujo de audio {target_index + 1} de {replacement.audio_streams} aplicado a {path.name}. ", 5500)

        # Mantener visible el valor confirmado incluso si el trabajo se cancela o no llega a iniciarse.
        self.inspector.sync_audio_streams()
        self.run_job("Comprobando flujo de audio…", probe_stream, apply_stream)

    def audio_control(self, index, action):
        tracks = self.inspector.audio_tracks
        if self.jobs.cancel is not None or not 0 <= index < len(tracks):
            return
        sound = tracks[index]
        if action == "rename":
            value, accepted = QInputDialog.getText(self, "Renombrar pista", "Nombre",
                                                  text=sound.name or f"Audio {index + 1}")
            if not accepted:
                return
            changed = replace(sound, name=value.strip()[:60])
        elif action == "mute":
            changed = replace(sound, muted=not sound.muted)
        else:
            changed = replace(sound, locked=not sound.locked)
        if changed != sound:
            part = self.inspector.audio_part_index if self.inspector.audio_index == index else 0
            self.project_menu.record_history()
            self.inspector.set_audio_tracks((*tracks[:index], changed, *tracks[index + 1:]), index, part)
            self.select_audio(index, part)
            self.edit_changed()

    def open_mixer(self):
        if not self.mixer_button.isEnabled():
            return
        self.preview.player.pause()
        edit = self.snapshot_edit()
        dialog = AudioMixer(self, self.tools, edit, self.timeline.time)
        if dialog.exec() and dialog.edit != edit:
            updated = dialog.edit
            self.project_menu.record_history()
            inspector = self.inspector
            inspector.normalize_audio = updated.normalize_audio
            inspector.noise_reduction = updated.noise_reduction
            inspector.ducking = updated.ducking
            inspector.set_clips(updated.clips, inspector.clip_index)
            inspector.set_layers(updated.overlays, inspector.layer_index)
            inspector.set_audio_tracks(updated.audio_tracks, inspector.audio_index, inspector.audio_part_index)
            self.edit_changed()
            self.statusBar().showMessage("Mezcla aplicada. Ctrl+Z para deshacer.", 4000)
        dialog.deleteLater()

    def _audio_actions(self, menu, index):
        sound = self.inspector.audio_tracks[index]
        for text, action in (("Renombrar pista…", "rename"),
                             ("Activar sonido" if sound.muted else "Silenciar pista", "mute"),
                             ("Desbloquear pista" if sound.locked else "Bloquear pista", "lock")):
            menu.addAction(text, partial(self.audio_control, index, action))
        menu.addAction("Mezclador de audio…", self.open_mixer).setEnabled(self.mixer_button.isEnabled())

    def audio_track_menu(self, index, global_pos):
        if self.jobs.cancel is not None or not 0 <= index < len(self.inspector.audio_tracks):
            return
        self.select_audio(index)
        menu = QMenu(self.timeline)
        self._audio_actions(menu, index)
        if len(self.inspector.audio_tracks[index].clips) > 1:
            first = audio_index(self.inspector.audio_tracks, index, 0)
            remove = menu.addAction("Quitar pista completa", partial(self.clear_sound, first, whole_track=True))
            remove.setEnabled(not self.inspector.audio_tracks[index].locked)
        menu.exec(global_pos)
        menu.deleteLater()

    def edit_changed(self, *_):
        if self.inspector.base is None:
            return
        position = self.timeline.time
        self._monitor_seek.stop()
        self.preview.detach_segment()
        self.quick_preview.invalidate()
        edit = self.snapshot_edit()
        cleaned = clean_groups(edit)
        if cleaned is not edit:
            self._sync_group_metadata(cleaned)
            edit = cleaned
        previous = self.timeline.edit
        duration = edit.duration
        self.titles_button.setEnabled(self.jobs.cancel is None and duration > 0)
        self.range.setText(f"{len(edit.clips)} clips · {format_time(duration)}")
        self.timeline.set_edit(edit)
        self.library.set_usages(media_usages(edit))
        self._cursor_clips = self.inspector.clips
        if previous is None or previous.audio_tracks != edit.audio_tracks or self.waveforms.tools != self.tools:
            self.waveforms.prepare(self.tools, edit.audio_tracks)
        self.timeline.set_selection(self.inspector.clip_index)
        self._clip_controls()
        if self.proxy:
            self.proxy_stale = True
        self.timeline.set_position(min(duration, position))
        if self.preview.canvas_mode:
            self._update_canvas()
        else:
            self.seek_timeline(min(duration, position), exact=True)
        self.project_menu.changed()

    def seek_timeline(self, position, *, exact=False):
        edit = self.timeline.edit
        if edit is None:
            return
        self._monitor_seek.stop()
        position = max(0, min(position, edit.duration))
        if self.preview.canvas_mode:
            self.timeline.set_position(position, follow=True)
            self._update_canvas()
            return
        def milliseconds(seconds):
            return math.ceil(seconds * 1000 - 1e-7) if exact else round(seconds * 1000)

        pending, bounds = self.quick_preview.pending, self.preview.segment
        index, start = self.timeline.clip_at(position)
        if index != self.inspector.clip_index:
            self.select_clip(index, panel=False)
        if bounds and bounds[0] <= position < bounds[1]:
            self.quick_preview.cancel()
            self.preview.seek_to(milliseconds(position - bounds[0]), exact=exact)
        elif (pending or bounds) and not self._automatic_preview:
            autoplay = (pending.autoplay if pending else self.preview.player.isPlaying()) and not exact
            self._request_quick(position, autoplay=autoplay)
        elif self.preview.edition and not bounds and self.proxy and not self.proxy_stale:
            self.preview.seek_to(milliseconds(position), exact=exact)
        else:
            self.quick_preview.cancel()
            clip = edit.clips[index]
            source_time = min(clip.end, clip.source_time(position - start))
            transition = index > 0 and position < start + self.timeline.spans[index - 1].overlap / edit.fps
            if self.tools and (edit.overlays or edit.titles or edit.cues or edit.aspect != "Original"
                               or transition or clip.speed != 1 or clip.look != ClipLook() or clip.transform != ClipTransform()
                               or edit.clips[0].transform.swaps_axes or edit.canvas_background != DEFAULT_CANVAS_BACKGROUND):
                self.preview.wait_for_edit(position, edit.duration)
                self._monitor_seek.start()
            elif clip.media.still:
                self.preview.show_photo(self.tools, clip, clip.timeline_offset(source_time), edit_source=True)
            else:
                self.preview.player.pause()
                self.preview.load(clip.media.path, clip.media.path.name,
                                  milliseconds(source_time), exact=exact, edit_source=True,
                                  audio_index=clip.media.audio_index)
        self.timeline.set_position(position, follow=True)

    def _load_edited_frame(self):
        if (not self.close_pending and self.jobs.cancel is None and self.tools and self.timeline.edit is not None
                and self.preview.stack.currentWidget() is self.preview.edit_pending):
            self._request_quick(self.timeline.time, autoplay=False, automatic=True)

    def update_timeline_cursor(self, position):
        if (self.preview.changing_source or self.preview.canvas_mode or self.preview.photo_mode or self.preview.exact_seek
                or self.preview.pending_position is not None or self.quick_preview.pending
                or self.preview.stack.currentWidget() is self.preview.edit_pending):
            return
        time = self.preview.timeline_position(position)
        if not self.preview.edition and self.inspector.clips:
            index = self.inspector.clip_index
            fps = self.inspector.fps.currentData()
            # Al cambiar de original el reproductor puede emitir antes de actualizar la línea de tiempo.
            if self._cursor_clips is self.inspector.clips and self.timeline.edit and self.timeline.edit.fps == fps:
                span = self.timeline.spans[index]
            else:
                span = montage(self.inspector.clips, fps)[index]
            time = span.start / fps + max(0, min(span.frames / fps, span.clip.timeline_offset(time)))
        self.timeline.set_position(time, follow=self.preview.player.isPlaying())

    def select_track(self, track, index):
        if track == "overlay":
            self.select_layer(index)
        elif track == "audio":
            lane, part, _ = audio_items(self.inspector.audio_tracks)[index]
            self.select_audio(lane, part)
        else:
            self.timeline.select_item((track, index))
            self._clip_controls()
            if track in ("title", "subtitle") and self.inspector.isTabVisible(3):
                self.inspector.setCurrentWidget(self.inspector.selection_panel)
            if track == "title" and self.preview.canvas_mode and not self.preview.canvas.caption_mode:
                self._seek_selected_title(index)
                self._update_canvas()

    def open_timeline_item(self, track, index):
        if track == "video":
            self.edit_clip()
        elif track == "overlay":
            self.toggle_layer_canvas(True)
        elif track == "title":
            self.edit_title_text(index)
        elif track == "subtitle":
            self.edit_captions()

    def _seek_selected_title(self, index):
        title = self.titles[index]
        edit = self.snapshot_edit()
        position = frame_time(edit, self.timeline.time)
        if not title.start <= position < title.end:
            self.timeline.set_position(min(edit.duration, math.ceil(title.start * edit.fps) / edit.fps), follow=True)

    def show_selected_text(self):
        selection = self.timeline.item_selection
        if selection and selection[0] == "title":
            self.toggle_layer_canvas(True)
        elif selection and selection[0] == "subtitle":
            self.timeline.set_position(self.cues[selection[1]].start, follow=True)
            self.toggle_caption_canvas(True)

    def edit_selected_text(self):
        selection = self.timeline.item_selection
        if selection and selection[0] == "title":
            self.edit_title_text(selection[1])
        elif selection and selection[0] == "subtitle":
            self.edit_captions()

    def edit_title_text(self, index):
        if self.jobs.cancel is not None or not 0 <= index < len(self.titles):
            return
        self.select_track("title", index)
        title = self.titles[index]
        text, accepted = QInputDialog.getMultiLineText(self, "Editar texto", "Texto en el video", title.text)
        if accepted and text.strip():
            self.transform_title(index, replace(title, text=text.strip()))

    def transform_title(self, index, title):
        if self.jobs.cancel is None and 0 <= index < len(self.titles) and title != self.titles[index]:
            self.project_menu.record_history()
            self.titles = (*self.titles[:index], title, *self.titles[index + 1:])
            self.edit_changed()

    def change_title_property(self, name, value):
        item = self.timeline.item_selection
        if item and item[0] == "title" and 0 <= item[1] < len(self.titles):
            index = item[1]
            self.transform_title(index, replace(self.titles[index], **{name: value}))

    def _sync_group_metadata(self, edit):
        # Solo cambian las etiquetas de grupo. Conserva el reproductor y los controles actuales.
        self.inspector.clips = edit.clips
        self.inspector.layers = edit.overlays
        self.inspector.audio_tracks = edit.audio_tracks
        self.cues, self.titles = edit.cues, edit.titles

    def change_group(self, remove=False):
        if self.jobs.cancel is not None or not self.inspector.clips:
            return
        selection = self.timeline.group_selection
        try:
            edit = set_group(self.snapshot_edit(), selection, remove=remove)
        except MediaError as error:
            self.statusBar().showMessage(str(error), 5000)
            return
        self.project_menu.record_history()
        self._sync_group_metadata(edit)
        self.timeline.set_edit(edit)
        self._cursor_clips = self.inspector.clips
        self.timeline.select_group(() if remove else selection)
        self.project_menu.changed()
        message = ("Bloques desagrupados. Puedes moverlos por separado." if remove else
                   "Grupo creado. Arrastra cualquiera de sus bloques para moverlos juntos.")
        self.statusBar().showMessage(message, 4500)

    def copy_selected(self):
        if self.jobs.cancel is not None or not self.inspector.clips:
            return
        selection = self.timeline.group_selection or (self.timeline.active_selection,)
        try:
            self.copied_blocks = copy_blocks(self.snapshot_edit(), selection)
        except MediaError as error:
            self.statusBar().showMessage(str(error), 5000)
            return
        target = "después del clip o grupo bajo el cabezal" if self.copied_blocks.videos else "en el cabezal"
        self.statusBar().showMessage(f"Bloques copiados: {self.copied_blocks.count}. Ctrl+V para pegar {target}.", 5500)

    def paste_selected(self, position=None):
        if self.jobs.cancel is not None or not self.inspector.clips:
            return
        if not self.copied_blocks:
            self.statusBar().showMessage("Selecciona los bloques y pulsa Ctrl+C para copiarlos.", 4000)
            return
        previous = self.snapshot_edit()
        position = self.timeline.time if position is None else position
        try:
            media = (entry.data(Qt.ItemDataRole.UserRole) for entry in self.library.entries())
            edit, selected = paste_blocks(previous, self.copied_blocks, position,
                                          media_by_path={item.path: item for item in media})
        except MediaError as error:
            self.statusBar().showMessage(str(error), 5500)
            return
        self.project_menu.record_history()
        if self.copied_blocks.videos:
            self._set_track(edit.clips, selected[0][1])
        else:
            if edit.overlays != previous.overlays:
                self.inspector.set_layers(edit.overlays, self.inspector.layer_index)
            if edit.audio_tracks != previous.audio_tracks:
                self.inspector.set_audio_tracks(edit.audio_tracks, self.inspector.audio_index,
                                                self.inspector.audio_part_index)
            self.cues, self.titles = edit.cues, edit.titles
            self.edit_changed()
            self.seek_timeline(position)
            self.select_track(*selected[0])
        if len(selected) > 1:
            self.timeline.select_group(selected)
        self.timeline.setFocus()
        self.statusBar().showMessage(f"Bloques pegados: {len(selected)}. Ctrl+Z para deshacer.", 4000)

    def timeline_menu(self, block, position, global_pos):
        if block is None and not self.copied_blocks:
            return
        menu = QMenu(self.timeline)
        kinds = {kind for kind, _ in self.timeline.group_selection}
        selection = self.timeline.group_selection
        if block is not None and selection:
            if selection in self.timeline.groups.values():
                menu.addAction("Desagrupar\tCtrl+Mayús+G", lambda: self.change_group(True))
            elif not selection.intersection(self.timeline.group_numbers) and ("video" not in kinds or len(kinds) == 1):
                menu.addAction("Agrupar\tCtrl+G", lambda: self.change_group(False))
        if block is not None and not ("video" in kinds and len(kinds) > 1):
            menu.addAction("Copiar selección\tCtrl+C", self.copy_selected)
        if self.copied_blocks:
            label = "Pegar después del clip o grupo en" if self.copied_blocks.videos else "Pegar en"
            menu.addAction(f"{label} {format_time(position)}", lambda: self.paste_selected(position))
        if block is None:
            menu.exec(global_pos)
            menu.deleteLater()
            return
        track, index = block.selection
        if track == "overlay":
            layer = self.inspector.layers[index]
            save = menu.addAction("Guardar capa como meme…",
                                  lambda: self._save_meme(layer.media, chroma=layer.chroma,
                                                          settings=MemeSettings.from_overlay(layer)))
            save.setEnabled(self.jobs.cancel is None)
        if menu.actions():
            menu.addSeparator()
        if self.timeline.group_selection:
            if track == "overlay":
                menu.addAction("Quitar solo esta capa", lambda: self._remove_layer_at(index))
            remove = menu.addAction(self.remove_button.text(), self.remove_selected)
            remove.setEnabled(self.remove_button.isEnabled())
            if not remove.isEnabled():
                menu.addSection(self.remove_button.toolTip())
            menu.exec(global_pos)
            menu.deleteLater()
            return
        if track == "video":
            offset = position - block.start
            split = menu.addAction("Dividir aquí", lambda: self._split_clip_at(index, offset))
            try:
                split_clips(self.inspector.clips, index, offset, self.inspector.fps.currentData())
            except MediaError as error:
                split.setEnabled(False)
                menu.setToolTipsVisible(True)
                split.setToolTip(str(error))
            menu.addAction("Duplicar clip", self.duplicate_clip)
            if self.inspector.clips[index].media.still:
                menu.addAction("Duración de la imagen…", self._focus_photo_duration)
                if len(self.inspector.clips) == 1:
                    fit = menu.addAction("Ajustar al audio", self.fit_photo_to_audio)
                    fit.setEnabled(self.inspector.fit_audio.isEnabled())
            menu.addAction("Imagen y transición…", self.edit_clip)
            clip = self.inspector.clips[index]
            freeze = menu.addAction("Congelar fotograma…", lambda: self.freeze_clip(index))
            freeze.setEnabled(self.tools is not None and not clip.media.still)
            reverse = menu.addAction("Invertir clip…", lambda: self.reverse_clip(index))
            reverse.setEnabled(self.tools is not None and not clip.media.still)
            separate = menu.addAction("Separar audio del clip", lambda: self.separate_clip_audio(index))
            separate.setEnabled(not clip.media.still and clip.media.has_audio)
            self._background_actions(menu, clip.media)
        elif track == "overlay":
            menu.addAction("Editar sobre el video", lambda: self.toggle_layer_canvas(True))
            menu.addAction("Duplicar capa", self.duplicate_selected)
            behind = menu.addAction("Enviar hacia atrás", lambda: self.reorder_layer(-1))
            ahead = menu.addAction("Traer hacia delante", lambda: self.reorder_layer(1))
            behind.setEnabled(index > 0)
            ahead.setEnabled(index + 1 < len(self.inspector.layers))
            self._background_actions(menu, self.inspector.layers[index].media, index=index)
        elif track == "audio":
            lane, _, _ = audio_items(self.inspector.audio_tracks)[index]
            self._audio_actions(menu, lane)
            transcribe = menu.addAction("Generar subtítulos de esta pista…", lambda: self.speech(False, source=lane))
            transcribe.setEnabled(self.transcribe_action.isEnabled() and any(
                clip.start < self.timeline.duration for clip in self.inspector.audio_tracks[lane].clips))
            menu.addSeparator()
            sound = self.inspector.audio_tracks[lane]
            split = menu.addAction("Dividir aquí", partial(self._split_audio, index, position))
            split.setEnabled(not sound.locked and block.start < position < min(block.end, self.timeline.duration))
            for label, from_left in (("Recortar antes de aquí", True), ("Recortar después de aquí", False)):
                action = menu.addAction(label, lambda checked=False, side=from_left:
                                        self.trim_edge(track, index, side, position))
                action.setEnabled(not sound.locked and block.start < position < block.end)
        elif track == "subtitle":
            menu.addAction("Editar subtítulo…", self.edit_captions)
        elif track == "title":
            menu.addAction("Editar texto…", self.edit_titles)
            menu.addAction("Editar sobre el video", self.show_selected_text)
            menu.addAction("Duplicar texto", self.duplicate_selected)
            full = menu.addAction("Todo el video", lambda: self._set_title_range(index, 0, self.timeline.duration))
            full.setEnabled(block.start != 0 or block.end != self.timeline.duration)
        menu.addAction("Ir al inicio del bloque", lambda: self.seek_timeline(block.start))
        menu.addSeparator()
        remove = menu.addAction(self.remove_button.text(), self.remove_selected)
        remove.setEnabled(self.remove_button.isEnabled())
        menu.exec(global_pos)
        menu.deleteLater()

    def _remove_layer_at(self, index):
        if 0 <= index < len(self.inspector.layers) and self.jobs.cancel is None:
            self.select_layer(index)
            self.remove_selected()

    def overlay_track_menu(self, index, position, anchor):
        if not 0 <= index < len(self.inspector.layers) or self.jobs.cancel is not None:
            return
        self.select_layer(index)
        menu = QMenu(self.timeline)
        menu.addAction("Quitar capa", lambda: self._remove_layer_at(index))
        self._background_actions(menu, self.inspector.layers[index].media, index=index)
        if self.copied_blocks:
            label = "Pegar al cabezal" if position <= 0 else f"Pegar en {format_time(position)}"
            if position <= 0:
                position = self.timeline.time
            menu.addAction(label, lambda: self.paste_selected(position))
        menu.exec(anchor)
        menu.deleteLater()

    def _background_actions(self, menu, media, *, index=None):
        person = menu.addAction("Quitar fondo de una persona…", lambda: self._remove_background(media))
        person.setEnabled(self.tools is not None and not media.still)
        if index is None:
            green = menu.addAction("Quitar fondo verde como superposición",
                                   lambda: self._place_media(media, "overlay", start=self.timeline.time, chroma=True))
            green.setEnabled(bool(self.inspector.clips))
        else:
            layer = self.inspector.layers[index]
            green = menu.addAction("Quitar fondo verde",
                                   lambda: self.transform_layer(index, replace(layer, chroma=True, chroma_settings=None)))
            green.setEnabled(not layer.chroma or layer.chroma_settings is not None)

    def _focus_photo_duration(self):
        self.inspector.setCurrentIndex(0)
        self.inspector.photo_duration.setFocus()
        self.inspector.photo_duration.selectAll()

    def _set_title_range(self, index, start, end):
        title = self.titles[index]
        if not 0 <= start < end or (title.start, title.end) == (start, end):
            return
        self.project_menu.record_history()
        changed = replace(title, start=start, end=end)
        self.titles = (*self.titles[:index], changed, *self.titles[index + 1:])
        self.edit_changed()
        self.statusBar().showMessage(f"Texto de {format_time(start)} a {format_time(end)}.", 3500)

    def _fill_selected_title(self):
        item = self.timeline.item_selection
        if self.preview.title_whole.isEnabled() and item and item[0] == "title":
            self._set_title_range(item[1], 0, self.timeline.duration)

    def move_track(self, track, index, position):
        if self.jobs.cancel is not None or not self.inspector.clips:
            return
        self.project_menu.record_history()
        if track == "overlay":
            if index != self.inspector.layer_index:
                self.select_layer(index)
            self.inspector.layer_start.setValue(position)
        elif track == "audio":
            items = audio_items(self.inspector.audio_tracks)
            if 0 <= index < len(items):
                lane, part, _ = items[index]
                if not self.inspector.audio_tracks[lane].locked:
                    self.select_audio(lane, part)
                    self.inspector.sound_start.setValue(position)
        elif track == "subtitle":
            cue = shift_caption(self.cues[index], position)
            self.cues = (*self.cues[:index], cue, *self.cues[index + 1:])
            self.edit_changed()
        elif track == "title":
            title = self.titles[index]
            title = replace(title, start=position, end=position + (title.end - title.start))
            self.titles = (*self.titles[:index], title, *self.titles[index + 1:])
            self.edit_changed()

    def move_group(self, selection, delta):
        if self.jobs.cancel is not None or selection != self.timeline.group_selection or not selection:
            return
        previous = self.snapshot_edit()
        try:
            edit = move_blocks(previous, selection, delta)
        except MediaError as error:
            self.statusBar().showMessage(str(error), 4500)
            return
        if edit == previous:
            return
        self.project_menu.record_history()
        if edit.overlays != previous.overlays:
            self.inspector.set_layers(edit.overlays, self.inspector.layer_index)
        if edit.audio_tracks != previous.audio_tracks:
            self.inspector.set_audio_tracks(edit.audio_tracks, self.inspector.audio_index, self.inspector.audio_part_index)
        self.cues, self.titles = edit.cues, edit.titles
        self.edit_changed()
        self.timeline.select_group(selection)
        self.statusBar().showMessage(f"Se movieron {len(selection)} bloques. Ctrl+Z para deshacer.", 3500)

    def reorder_video_group(self, selection, slot):
        if self.jobs.cancel is not None or selection != self.timeline.group_selection or not selection:
            return
        first = min(index for _, index in selection)
        clips, index = reorder_group(self.inspector.clips, first, first + len(selection), slot)
        if clips == self.inspector.clips:
            return
        self.project_menu.record_history()
        self._set_track(clips, index + self.inspector.clip_index - first)
        self.timeline.select_group(("video", part) for part in range(index, index + len(selection)))
        self.statusBar().showMessage(f"Se movieron {len(selection)} clips. Ctrl+Z para deshacer.", 3500)

    def snapshot_edit(self, preview=False):
        return self.inspector.snapshot(self.cues, preview, titles=self.titles)

    def edit_captions(self):
        edit = self.snapshot_edit()
        if edit.duration <= 0:
            self.statusBar().showMessage("Ajusta el inicio y el fin del recorte.")
            return
        item = self.timeline.item_selection
        index = item[1] if item and item[0] == "subtitle" else None
        self.preview.player.pause()
        dialog = CaptionDialog(self, self.cues, edit, self.sources, selected=index, tools=self.tools)
        if dialog.exec():
            height = dialog.height_from_bottom.value()
            style = dialog.caption_style
            edit_changed = (dialog.cues, height, style) != (edit.cues, edit.caption_height, edit.style)
            sources_changed = dialog.sources != self.sources
            if edit_changed or sources_changed:
                self.project_menu.record_history()
                if sources_changed:
                    self.sources = set(dialog.sources)
            if edit_changed:
                if self.cues != dialog.cues:
                    self._forget_item("subtitle")
                self.cues = dialog.cues
                self.inspector.caption_height = height
                self.inspector.set_caption_style(style)
                self.edit_changed()
            elif sources_changed:
                self.project_menu.changed()
        dialog.deleteLater()

    def edit_titles(self):
        edit = self.snapshot_edit()
        item = self.timeline.item_selection
        selected = item[1] if item and item[0] == "title" else None
        dialog = TitleDialog(self, self.titles, edit.duration, self.timeline.time, self.sources, selected=selected,
                             tools=self.tools, edit=edit)
        if dialog.exec():
            new_media, new_overlays = [], []
            try:
                existing = {entry.data(Qt.ItemDataRole.UserRole).path: entry.data(Qt.ItemDataRole.UserRole)
                            for entry in self.library.entries()}
                for profile, placement in dialog.brand_logos:
                    path = brand_profiles.logo_path(profile)
                    media = existing.get(path)
                    if media is None:
                        if self.tools is None:
                            raise MediaError("FFmpeg no está disponible para cargar el logo del perfil.")
                        media = self.tools.probe(path)
                        new_media.append(media)
                    new_overlays.append(Overlay(media, 0, edit.duration, scale=placement.scale,
                                                x=placement.x, y=placement.y, opacity=100))
                candidate = edit.with_overlays((*edit.overlays, *new_overlays)) if new_overlays else edit
                candidate = replace(candidate, titles=dialog.titles)
                candidate.validate()
            except (MediaError, OSError, ValueError) as error:
                QMessageBox.warning(self, "Plantilla de marca", str(error))
                dialog.deleteLater()
                return
            titles_changed = self.titles != dialog.titles
            if titles_changed or new_overlays:
                self.project_menu.record_history()
                if new_media:
                    self._add_media((new_media, []), assign_primary=False)
                if new_overlays:
                    self.inspector.set_layers(candidate.overlays,
                                              min(self.inspector.layer_index, len(candidate.overlays) - 1))
                if titles_changed:
                    self.titles = dialog.titles
                    index = dialog.table.currentRow()
                    if 0 <= index < len(self.titles):
                        self.timeline.select_item(("title", index))
                    else:
                        self._forget_item("title")
                self.edit_changed()
        dialog.deleteLater()

    def _ready_for_ai(self, model):
        if ai_available() and model.available():
            return True
        missing = []
        if not ai_available():
            missing.append("el entorno local de IA")
        if not model.available():
            missing.append(model.label)
        box = QMessageBox(self)
        box.setWindowTitle("Componentes de IA")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(f"Falta preparar {' y '.join(missing)}.")
        box.setInformativeText("Puedes seguir editando y exportando sin IA. "
                               "Abre Componentes y dependencias para descargar solo lo que necesites.")
        open_button = box.addButton("Abrir Componentes", QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(open_button)
        box.setEscapeButton(cancel)
        box.exec()
        chosen = box.clickedButton() is open_button
        box.deleteLater()
        if not chosen or self.jobs.cancel is not None:
            return False
        self.components(focus=model)
        if self.jobs.cancel is not None:
            from PySide6.QtCore import QEventLoop

            loop = QEventLoop()

            def done(*_args):
                loop.quit()

            self.jobs.finished.connect(done)
            try:
                if self.jobs.cancel is not None:
                    loop.exec()
            finally:
                self.jobs.finished.disconnect(done)
        if ai_available() and model.available():
            return True
        self.statusBar().showMessage("Aún faltan componentes de IA. Puedes editar y exportar sin ellos.", 7000)
        return False

    def speech(self, alignment, *, source=None, draft=None):
        edit = self.snapshot_edit()
        sources = speech_sources(edit)
        if not sources:
            return
        selection = self.timeline.item_selection
        if draft is not None:
            source = draft.source
        elif source is None and selection and selection[0] == "audio" and selection[1] >= 0:
            source, _, _ = audio_items(edit.audio_tracks)[selection[1]]
        dialog = SpeechDialog(self, alignment, sources=sources, selected_source=source,
                              duration=edit.duration, position=self.timeline.time, markers=self.timeline.markers, draft=draft)
        if not dialog.exec():
            dialog.deleteLater()
            return
        model = dialog.model.currentData()
        text = dialog.transcript.toPlainText() if alignment else None
        fragment = dialog.fragment
        audio_source = dialog.source.currentData()
        language_name = dialog.language.currentText()
        language = LANGUAGES[language_name]
        long_alignment = dialog.long_alignment.isChecked() if alignment else False
        dialog.deleteLater()
        if not self._ready_for_ai(model):
            return
        if not alignment and self.cues and QMessageBox.question(self, "Reemplazar subtítulos",
                                               "¿Reemplazar los subtítulos actuales si se completa este trabajo?") != QMessageBox.StandardButton.Yes:
            return
        tools = self.tools
        on_success = lambda result: self._subtitled(edit, result)
        if alignment:
            request = SpeechDraft(fragment, text, audio_source, language_name, model, long_alignment)
            on_success = lambda result: self._review_alignment(edit, request, result)
        self.run_job("Alineando transcripción…" if alignment else "Reconociendo voz…",
                     lambda cancel, progress: subtitles_from_audio(tools, edit, language, cancel, progress,
                                                                  transcript=text, model=model,
                                                                  source=audio_source, fragment=fragment,
                                                                  long_alignment=long_alignment),
                     on_success)

    def _review_alignment(self, edit, draft, result):
        if self.snapshot_edit() != edit:
            self.statusBar().showMessage("La edición cambió. Vuelve a alinear el tramo.")
            return
        cues, warning = result
        self.preview.player.pause()
        revision = self.document_revision
        dialog = AlignmentReviewDialog(self, edit.cues, cues, draft.fragment, warning)
        outcome = dialog.exec()
        accepted = outcome == dialog.DialogCode.Accepted
        replacement = dialog.replacement() if accepted else None
        dialog.deleteLater()
        retry = outcome == AlignmentReviewDialog.ADJUST_RANGE
        if not retry and (not accepted or replacement == self.cues):
            return
        if revision != self.document_revision or self.snapshot_edit() != edit:
            self.statusBar().showMessage("La edición cambió. Vuelve a alinear el tramo.")
            return
        if retry:
            def adjust():
                if not self.close_pending and revision == self.document_revision and self.snapshot_edit() == edit:
                    self.speech(True, draft=draft)

            QTimer.singleShot(0, adjust)
            return
        self.project_menu.record_history()
        self._forget_item("subtitle")
        self.cues = replacement
        self.edit_changed()
        self.statusBar().showMessage(f"Tramo alineado · {len(cues)} segmentos nuevos")

    def _subtitled(self, edit, result):
        if self.snapshot_edit() != edit:
            self.statusBar().showMessage("La edición cambió. Vuelve a generar los subtítulos.")
            return
        cues, warning = result
        revision = self.document_revision
        reviewed = review_dictionary(self, self.settings, cues, recognized=True)
        if reviewed is None:
            self.statusBar().showMessage("Generación de subtítulos cancelada en la revisión.")
            return
        if revision != self.document_revision or self.snapshot_edit() != edit:
            self.statusBar().showMessage("La edición cambió. Vuelve a generar los subtítulos.")
            return
        self.project_menu.record_history()
        self._forget_item("subtitle")
        self.cues = reviewed
        if not isinstance(self.inspector.style.currentData(), CaptionStyle):
            self.inspector.set_caption_style("Resaltado")
        self.edit_changed()
        self.statusBar().showMessage(f"Subtítulos listos · {len(self.cues)} segmentos")
        if warning:
            QMessageBox.warning(self, "Revisa la alineación", warning)

    def remove_background(self):
        self._remove_background(self.selected_media())

    def _remove_background(self, media):
        if media is None or media.still or not media.has_video or self.tools is None:
            return
        if not self._ready_for_ai(HUMAN):
            return
        self.preview.player.pause()
        destination = (self.snapshot_edit(preview=True), self.timeline.time) if self.inspector.base is not None else None
        dialog = MatteSettingsDialog(self, self.tools, media, destination)
        accepted = dialog.exec()
        mode, settings = dialog.mode.currentText(), dialog.settings()
        dialog.deleteLater()
        if accepted:
            tools = self.tools
            self.run_job("Detectando persona y procesando el fondo…",
                         lambda cancel, progress: remove_background(tools, media, mode, cancel, progress, settings=settings),
                         lambda result: self._review_matte(media, result))

    def _review_matte(self, original, matte):
        tools, position = self.tools, self.timeline.time
        composition = None
        if self.inspector.base is not None:
            edit = self.snapshot_edit(preview=True)
            layer = overlay_at(Overlay(matte, 0, matte.duration), position, edit.duration, edit.fps)
            composition = edit, layer
        dialog = MatteReviewDialog(self, tools, original, matte, composition)
        accepted = dialog.exec()
        dialog.deleteLater()
        if accepted:
            self.run_job("Guardando recorte de persona…",
                         lambda cancel, _: persist_matte(tools, matte, cancel),
                         lambda result: self._apply_matte(original, result, position))

    def _apply_matte(self, original, result, position=None):
        if self._add_as_layer(result, f"{original.path.stem} · sin fondo", position=position):
            self.statusBar().showMessage("Recorte añadido al proyecto.")

    def _add_as_layer(self, result, label, *, chroma=False, overlay=None, position=None):
        has_base = self.inspector.base is not None
        self.project_menu.record_history()
        self._add_media(([result], []), assign_primary=False)
        for item in self.library.entries():
            if item.data(Qt.ItemDataRole.UserRole).path == result.path:
                result = item.data(Qt.ItemDataRole.UserRole)
                self.library.set_media_name(item, label)
                self._filter_media()
                if not item.isHidden():
                    self.library.setCurrentItem(item)
                break
        if has_base:
            start = self.timeline.time if position is None else position
            return self._place_media(result, "overlay", start=start, chroma=chroma, overlay=overlay,
                                     record_history=False)
        return self._place_media(result, "video", overlay=overlay, record_history=False)

    def export_alpha(self):
        media = self.selected_media()
        if media is None or not media.alpha or media.path.suffix.lower() != ".webm":
            return
        path, _ = QFileDialog.getSaveFileName(self, "Guardar video transparente", "sin_fondo.webm", "Video WebM (*.webm)",
                                               options=QFileDialog.Option.DontConfirmOverwrite)
        if not path:
            return
        target = Path(path)
        if not target.suffix:
            target = target.with_suffix(".webm")
        try:
            protect_sources(target, self.sources)
        except (MediaError, OSError) as error:
            QMessageBox.warning(self, "Guardar video transparente", str(error))
            return
        overwrite = target.exists()
        if overwrite and QMessageBox.question(self, "Reemplazar archivo", f"¿Reemplazar {target.name}?") != QMessageBox.StandardButton.Yes:
            return
        self.run_job("Guardando video transparente…",
                     lambda cancel, progress: save_transparent(media, target, overwrite, cancel, progress), self._exported)

    def export_audio(self):
        if self.jobs.cancel is not None or self.tools is None or not self.inspector.clips:
            return
        self.preview.player.pause()
        edit = self.snapshot_edit()
        dialog = ExportAudioDialog(self, edit, self.timeline.time, self.timeline.markers)
        accepted = dialog.exec()
        source = dialog.source_value if accepted else None
        fragment = dialog.fragment() if accepted else None
        dialog.deleteLater()
        if not accepted:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Exportar audio WAV", "audio.wav", "Audio WAV (*.wav)",
                                               options=QFileDialog.Option.DontConfirmOverwrite)
        if not path:
            return
        target = Path(path)
        if target.suffix.lower() != ".wav":
            target = target.with_suffix(".wav")
        try:
            protect_sources(target, self.sources)
        except (MediaError, OSError) as error:
            QMessageBox.warning(self, "Exportar audio WAV", str(error))
            return
        overwrite = target.exists()
        if overwrite and QMessageBox.question(
                self, "Reemplazar archivo", f"¿Reemplazar {target.name}?") != QMessageBox.StandardButton.Yes:
            return
        tools, protected = self.tools, tuple(self.sources)
        self.run_job("Exportando audio WAV…",
                     lambda cancel, progress: export_wav(tools, edit, source, target, cancel, progress,
                                                         fragment=fragment, overwrite=overwrite,
                                                         protected=protected),
                     lambda result: self.statusBar().showMessage(f"Audio exportado: {result}"))

    def separate_clip_audio(self, index=None):
        if self.jobs.cancel is not None or not self.inspector.clips:
            return False
        index = self.inspector.clip_index if index is None else index
        project = self.project_snapshot()
        try:
            updated, lane = separate_audio(project.edit, index)
        except MediaError as error:
            self.statusBar().showMessage(str(error), 6000)
            return False
        position = self.timeline.time
        self.preview.player.pause()
        self.project_menu.record_history()
        self.restore_project(replace(project, edit=updated), keep_timeline_view=True)
        self.select_audio(lane, 0)
        self.seek_timeline(min(position, updated.duration))
        self.statusBar().showMessage("Audio separado a una pista nueva y clip original silenciado. "
                                     "Ctrl+Z para deshacer.", 5000)
        return True

    def export_png(self):
        media, tools = self.selected_media(), self.tools
        if (self.jobs.cancel is not None or tools is None or media is None
                or not media.has_video or not media.alpha or media.still):
            return
        dialog = PngSequenceDialog(self, media)
        if dialog.exec():
            directory, name = dialog.directory, dialog.name.text()
            fps, audio = dialog.fps.currentData(), dialog.audio.isChecked()
            self.run_job("Exportando secuencia PNG…",
                         lambda cancel, progress: export_png_sequence(tools, media, directory, name, fps, audio,
                                                                      cancel, progress),
                         lambda result: self.statusBar().showMessage(
                             f"{result.frames} fotogramas PNG exportados en {result.directory}"))
        dialog.deleteLater()

    def apply_export_profile(self, profile):
        if self.jobs.cancel is not None or not self.inspector.clips:
            return False
        edit = self.snapshot_edit()
        updated = replace(edit, aspect=profile.aspect, edge=profile.edge, fps=profile.fps,
                          custom_width=profile.custom_width, custom_height=profile.custom_height)
        try:
            updated.validate()
        except MediaError as error:
            QMessageBox.warning(self, "Aplicar perfil de exportación", str(error))
            return False
        if updated != edit:
            self.project_menu.record_history()
            self.inspector.set_canvas(updated)
            self.edit_changed()
        if profile.encoder is not None:
            field = self.inspector.export_encoder
            field.setCurrentIndex(field.findData(profile.encoder))
        return True

    def _locate_export_issue(self, issue):
        self.preview.player.pause()
        kind, index = issue.selection
        position = min(issue.position, self.timeline.duration)
        if issue.blocking:
            self.timeline.set_position(position, follow=True)
        else:
            self.seek_timeline(position)
        if kind == "video":
            self.timeline.select_item(None)
            self.select_clip(index)
        else:
            self.select_track(kind, index)
        for row, blocks in enumerate(self.timeline.blocks.values()):
            if any(block.selection == issue.selection for block in blocks):
                y = self.timeline.ruler_height + row * self.timeline.row_height + self.timeline.row_height // 2
                self.timeline_scroll.ensureVisible(0, y)
                break
        self.workspace_scroll.ensureWidgetVisible(self.timeline_scroll)
        self.timeline.setFocus()
        self.statusBar().showMessage(issue.message, 8000)

    def render(self, preview, *, position=0, autoplay=False):
        if not self.export_button.isEnabled():
            return
        edit = self.snapshot_edit(preview)
        if preview:
            self.output.start_preview(self.tools, edit, exporter=export_mp4, pause=self.preview.player.pause,
                                      on_ready=partial(self._play_render, position=position, autoplay=autoplay),
                                      on_discard=self._discard_preview)
            return
        requested = H264Encoder(self.inspector.export_encoder.currentData())
        self.output.start_export(self.tools, edit, requested, self.sources,
                                 summary_factory=ExportSummaryDialog, exporter=export_mp4)

    def _play_render(self, path, *, position=0, autoplay=False):
        previous, self.proxy = self.proxy, path
        self.proxy_stale = False
        duration = self.snapshot_edit().duration
        if position >= duration:
            position = 0
        self.preview.load(path, position=round(position * 1000), edition=True, autoplay=autoplay)
        self.timeline.set_position(position)
        if previous != path:
            self._discard_preview(previous)

    @staticmethod
    def _discard_preview(path):
        if path:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def _remember_export(self, path):
        try:
            resolved = str(Path(path).resolve())
        except OSError:
            return
        recent = self.settings.value("storage/exports", [], list)
        values = [value for value in recent if isinstance(value, str) and value]
        values = [resolved, *(value for value in values if value != resolved)]
        self.settings.setValue("storage/exports", values[:50])
        self.settings.sync()

    def _exported(self, path):
        self._remember_export(path)
        self.statusBar().showMessage(f"Exportado: {path}")

    def open_storage_maintenance(self):
        if self.jobs.cancel is not None:
            return
        from .storage_dialog import StorageDialog

        dialog = StorageDialog(self, self.settings)
        dialog.exec()
        dialog.deleteLater()

    def open_diagnostics(self):
        if self.jobs.cancel is not None:
            return
        from .diagnostics_dialog import DiagnosticsDialog

        tools = self._detect_tools()
        if tools != self.tools:
            self.tools = tools
            self._controls()
        dialog = DiagnosticsDialog(self, self.tools, self.settings)
        dialog.preferences_reset.connect(self._preferences_reset)
        dialog.exec()
        dialog.deleteLater()

    def _preferences_reset(self, settings_path, backup):
        self.settings = QSettings(settings_path, QSettings.Format.IniFormat)
        self.settings.sync()
        self._controls()
        self.statusBar().showMessage(f"Preferencias restablecidas. Respaldo: {Path(backup).name}", 8000)

    def reload_settings(self):
        path = self.settings.fileName()
        self.settings = QSettings(path, QSettings.Format.IniFormat)
        self.settings.sync()
        self._restore_panels()
        self._controls()

    def open_transfer(self):
        if self.jobs.cancel is not None:
            return
        from .transfer_dialog import TransferDialog

        dialog = TransferDialog(self, self.settings)
        dialog.preferences_imported.connect(self.reload_settings)
        dialog.models_changed.connect(self._transfer_models_changed)
        dialog.exec()
        dialog.deleteLater()

    def _transfer_models_changed(self):
        self.component_reports.clear()
        self._controls()

    def open_update(self):
        if self.jobs.cancel is not None:
            return
        from .update_dialog import UpdateDialog

        dialog = UpdateDialog(self)
        dialog.updated.connect(lambda version: self.statusBar().showMessage(
            f"Actualización local preparada: versión {version}. Reinicia para usarla.", 10000))
        dialog.exec()
        dialog.deleteLater()

    def open_batch_export(self):
        if self.tools is None or self.jobs.cancel is not None:
            return
        from .batch_dialog import BatchDialog
        from ..batch import DEFAULT_PROFILE_NAME

        encoder = H264Encoder(self.inspector.export_encoder.currentData())
        saved = self.export_profiles.saved_profiles()
        saved.pop(DEFAULT_PROFILE_NAME, None)
        profiles = {DEFAULT_PROFILE_NAME: None}
        profiles.update(PREDEFINED)
        profiles.update(saved)
        dialog = BatchDialog(self, self.tools, encoder, profiles)
        dialog.exec()
        dialog.deleteLater()

    def _detect_tools(self):
        selected = self.settings.value("ffmpeg_folder", "", str)
        return (Tools.detect(selected) if selected else None) or Tools.detect()

    def open_assistant(self):
        from .assistant_dialog import AssistantDialog

        if self.jobs.cancel is None:
            dialog = AssistantDialog(self)
            dialog.exec()
            dialog.deleteLater()

    def components(self, focus=None):
        tools = self._detect_tools()
        if tools != self.tools:
            self.tools = tools
            self.component_reports.pop("ffmpeg", None)
            self._controls()
        result = ComponentsDialog(self, self.tools, self.component_reports, focus=focus).exec()
        if result == ComponentAction.SELECT_FFMPEG:
            folder = QFileDialog.getExistingDirectory(self, "Carpeta de FFmpeg y FFprobe")
            if folder:
                tools = Tools.detect(folder)
                if tools is None:
                    QMessageBox.warning(self, "FFmpeg", "La carpeta debe contener FFmpeg y FFprobe.")
                else:
                    self.tools = tools
                    self.settings.setValue("ffmpeg_folder", folder)
                    self.settings.sync()
                    self.component_reports.pop("ffmpeg", None)
                    self._controls()
                    self.statusBar().showMessage(f"FFmpeg seleccionado: {folder}")
        elif result == ComponentAction.VERIFY_FFMPEG:
            tools = self.tools
            self._component_job("ffmpeg", "Verificando FFmpeg y FFprobe…",
                                lambda cancel, _: verify_ffmpeg(tools, cancel))
        elif result in (ComponentAction.INSTALL_FFMPEG, ComponentAction.REPAIR_FFMPEG):
            repair = result == ComponentAction.REPAIR_FFMPEG
            self._component_job("ffmpeg", "Descargando y verificando FFmpeg…",
                                partial(install_ffmpeg, repair=repair), self._installed)
        elif result == ComponentAction.INSTALL_AI:
            if QMessageBox.question(self, "Instalar entorno de IA", "¿Descargar bibliotecas desde PyPI en el entorno local de IA?") == QMessageBox.StandardButton.Yes:
                self._component_job("ia", "Instalando bibliotecas de IA…", install_ai)
        elif result == ComponentAction.VERIFY_AI:
            self._component_job("ia", "Verificando entorno de IA…", verify_ai)
        elif result in MODEL_ACTIONS:
            self._manage_model(*MODEL_ACTIONS[result])

    def _manage_model(self, model, key, verify_requested):
        if verify_requested:
            def verify(cancel, progress):
                try:
                    check_model(model, cancel)
                except (MediaError, OSError) as error:
                    try:
                        record_result(key, ComponentStatus.DAMAGED, str(error))
                    except OSError:
                        logging.warning("No se pudo guardar la última prueba de %s", model.label, exc_info=True)
                    raise
                progress(100)
                return f"{model.label} verificado. Las huellas coinciden."

            self._component_job(key, f"Verificando {model.label}…", verify)
        else:
            self._component_job(key, f"Preparando {model.label}…", partial(install_model, model),
                                lambda label: self._component_result(key, f"{label} verificado y disponible."))

    def _component_job(self, key, label, action, on_success=None):
        self.run_job(label, action, on_success or partial(self._component_result, key),
                     on_error=lambda error: self.component_reports.update({key: f"Falló la operación. {error}"}))

    def _component_result(self, key, result):
        self.component_reports[key] = result
        try:
            record_result(key, ComponentStatus.VERIFIED, result, tools=self.tools if key == "ffmpeg" else None)
        except (OSError, KeyError, ValueError):
            logging.warning("No se pudo guardar la última prueba de %s", key, exc_info=True)
        self.statusBar().showMessage(result.splitlines()[-1])

    def _installed(self, tools):
        self.tools = tools
        self.settings.remove("ffmpeg_folder")
        self.settings.sync()
        self._component_result("ffmpeg", f"Paquete {VERSION} activo. Codificación y subtítulos comprobados.")
        self._controls()

    def run_job(self, label, action, on_success, *, on_error=None, on_discard=None):
        if self.close_pending or self.close_waiting_for_job or self.jobs.cancel is not None:
            return False
        if not self.jobs.start(action, phase=label):
            return False
        self.quick_preview.cancel()
        self.job_callbacks = self.document_revision, on_success, on_error, on_discard
        if self.preview.canvas_mode:
            self._show_edit_canvas(False)
        self.statusBar().showMessage(label)
        self.progress.setValue(0)
        self._controls()
        return True

    def _finished(self, result, error):
        revision, on_success, on_error, on_discard = self.job_callbacks
        self.job_callbacks = None
        self._controls()
        if self.close_waiting_for_job:
            if on_discard is not None and result is not None:
                on_discard(result)
            self.close_waiting_for_job = False
            self.statusBar().showMessage("Terminó la operación en curso." if error is None else str(error))
            self.close()
        elif revision != self.document_revision:
            if on_discard is not None and result is not None:
                on_discard(result)
        elif isinstance(error, Cancelled):
            self.statusBar().showMessage(str(error))
        elif error is not None:
            if on_error is not None:
                on_error(error)
            self.statusBar().showMessage("La operación falló.")
            QMessageBox.warning(self, APP_NAME, str(error))
        else:
            self.statusBar().showMessage("Listo")
            on_success(result)
        if (not self.close_pending and not self.close_complete and self.jobs.cancel is None
                and self.quick_preview.pending is None
                and self.preview.stack.currentWidget() is self.preview.edit_pending):
            self._monitor_seek.start()

    def closeEvent(self, event):
        if self.close_complete:
            super().closeEvent(event)
            return
        if self.close_prompting or self.close_waiting_for_job:
            event.ignore()
            return
        if not self.close_pending:
            self.close_prompting = True
            try:
                if self.jobs.cancel is not None:
                    answer = QMessageBox.question(
                        self, "Operación en curso", "¿Cancelar la operación en curso para cerrar el editor?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No,
                    )
                    if answer != QMessageBox.StandardButton.Yes:
                        event.ignore()
                        return
                    if self.jobs.cancel is not None:
                        self.close_waiting_for_job = True
                        self.jobs.cancel.set()
                        event.ignore()
                        return
                if not self.project_menu.prepare_close():
                    event.ignore()
                    return
            finally:
                self.close_prompting = False
            self.close_pending = True
            self._monitor_seek.stop()
            self.setEnabled(False)
            self.project_menu.stop_recent_check()
            self.quick_preview.cancel()
            self.preview.player.pause()
            self.preview.canvas.stop()
            self.preview.photo.stop()
            self.waveforms.stop()
            self.thumbnails.stop()
            self.library.stop_thumbnails()
        self.project_menu.stop_timers()
        if any(job.cancel is not None for job in (self.preview.canvas.jobs, self.preview.photo.jobs, self.quick_preview.jobs,
                                                   self.waveforms.jobs, self.thumbnails.jobs,
                                                   self.library.thumbnails.jobs, self.project_menu.recovery_jobs,
                                                   self.project_menu.recent_jobs, self.engine_shutdown)):
            event.ignore()
            return
        self.preview.detach()
        if self.assistant_engines:
            engines = tuple(self.assistant_engines.values())
            self.assistant_engines.clear()

            def stop_engines(_cancel, _progress):
                for engine in engines:
                    engine.stop()

            self.engine_shutdown.start(stop_engines)
            event.ignore()
            return
        if not self.quick_preview.cleanup():
            event.ignore()
            return
        if not self.output.cleanup():
            event.ignore()
            return
        self.close_pending = False
        self.close_complete = True
        super().closeEvent(event)

    def _canvas_idle(self, *_args):
        if self.close_pending and all(job.cancel is None for job in
                                        (self.jobs, self.preview.canvas.jobs, self.preview.photo.jobs, self.quick_preview.jobs,
                                         self.waveforms.jobs, self.thumbnails.jobs, self.project_menu.recovery_jobs,
                                         self.project_menu.recent_jobs, self.library.thumbnails.jobs,
                                         self.engine_shutdown)):
            self.close()

    def _engines_stopped(self, _result, error):
        if error:
            self.statusBar().showMessage(str(error))
        self._canvas_idle()
