"""Prepara el destino y programa la vista completa o la exportación del montaje."""

from pathlib import Path
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox

from ..edit_settings import EXPORT_ENCODERS, ExportOptions, H264Encoder
from ..media import MediaError, protect_sources
from ..session_cleanup import RETRY_INTERVAL_MS, RETRY_SECONDS, TemporarySession, log_cleanup_failure


class ExportCoordinator:
    def __init__(self, parent, run_job, report_status, show_status, locate_issue):
        self.parent = parent
        self.run_job = run_job
        self.report_status = report_status
        self.show_status = show_status
        self.locate_issue = locate_issue
        self.preview_session = None
        self.cleanup_deadline = None
        self.cleanup_timer = QTimer(parent, interval=RETRY_INTERVAL_MS, singleShot=True)
        self.cleanup_timer.timeout.connect(self._retry_cleanup)

    def start_preview(self, tools, edit, *, exporter, pause, on_ready, on_discard):
        try:
            edit.validate()
            if self.preview_session is None:
                self.preview_session = TemporarySession(prefix="mi-video-studio-")
                self.cleanup_deadline = None
            target = Path(self.preview_session.name) / f"{uuid4().hex}.mp4"
        except (MediaError, OSError) as error:
            QMessageBox.warning(self.parent, "Preparar video", str(error))
            return
        pause()
        self.run_job("Generando previsualización…",
                     lambda cancel, progress: exporter(tools, edit, target, cancel, progress, preview=True),
                     on_ready, on_discard=on_discard)

    def start_export(self, tools, edit, requested, sources, *, summary_factory, exporter):
        try:
            edit.validate()
            destination = self._destination(edit, requested, tools, sources, summary_factory)
        except (MediaError, OSError) as error:
            QMessageBox.warning(self.parent, "Preparar video", str(error))
            return
        if destination is None:
            return
        target, overwrite, export_options = destination

        def render(cancel, progress):
            encoder = requested

            def encoder_started(current):
                nonlocal encoder
                encoder = current
                label = (f"Exportando MP4 con {EXPORT_ENCODERS[encoder]}…" if encoder == requested
                         else "Quick Sync falló. Exportando el MP4 con CPU…")
                self.report_status(cancel, label)

            options = {}
            if export_options is not None and export_options.mode != "default":
                options["export_options"] = export_options
            path = exporter(tools, edit, target, cancel, progress, overwrite=overwrite,
                            encoder=requested, on_encoder=encoder_started, **options)
            return path, encoder, requested

        label = "Comprobando Intel Quick Sync…" if requested == H264Encoder.QUICK_SYNC else "Exportando MP4…"
        self.run_job(label, render, self._exported)

    def _destination(self, edit, requested, tools, sources, summary_factory):
        summary = summary_factory(self.parent, edit, requested, tools)
        accepted = summary.exec()
        summary.deleteLater()
        if not accepted:
            if summary.focus_issue:
                self.locate_issue(summary.focus_issue)
            return None
        target = summary.target
        if target is None:
            return None
        protect_sources(target, sources)
        overwrite = target.exists()
        if overwrite and QMessageBox.question(self.parent, "Reemplazar archivo", f"¿Reemplazar {target.name}?") != (
                QMessageBox.StandardButton.Yes):
            return None
        export_options = getattr(summary, "export_options", None)
        if not isinstance(export_options, ExportOptions):
            export_options = None
        return target, overwrite, export_options

    def _exported(self, result):
        path, encoder, requested = result
        remember = getattr(self.parent, "_remember_export", None)
        if callable(remember):
            remember(path)
        label = EXPORT_ENCODERS[encoder] if encoder == requested else "CPU tras fallo de Quick Sync"
        self.show_status(f"Exportado con {label}: {path}")

    def _retry_cleanup(self):
        idle = getattr(self.parent, "_canvas_idle", None)
        if callable(idle):
            idle()

    def cleanup(self):
        if self.preview_session is None:
            self.cleanup_deadline = None
            return True
        if self.cleanup_deadline is None:
            self.cleanup_deadline = monotonic() + RETRY_SECONDS
        session = self.preview_session
        error = session.cleanup()
        if session.path.exists():
            if monotonic() < self.cleanup_deadline:
                self.cleanup_timer.start()
                return False
            log_cleanup_failure(session.path, error)
        self.cleanup_timer.stop()
        self.preview_session = None
        self.cleanup_deadline = None
        return True
