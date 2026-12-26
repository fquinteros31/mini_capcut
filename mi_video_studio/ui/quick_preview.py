"""Prepara y conserva tramos temporales para el monitor del editor."""

import math
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Signal

from ..components import VERSION
from ..managed_assets import file_signature
from ..media import Cancelled, MediaError, Tools
from ..projects import referenced_paths
from ..render import Edit, export_mp4, preview_bounds
from ..session_cleanup import RETRY_INTERVAL_MS, RETRY_SECONDS, TemporarySession, log_cleanup_failure
from .jobs import Jobs


@dataclass(frozen=True)
class PreviewRequest:
    tools: Tools
    edit: Edit
    revision: int
    bounds: tuple[float, float]
    position: float
    autoplay: bool


@dataclass(frozen=True)
class CachedPreview:
    path: Path
    size: int


def _source_state(edit, cancel):
    stamps = []
    for path in sorted(referenced_paths(edit)):
        if cancel.is_set():
            raise Cancelled("Vista rápida cancelada.")
        try:
            stamps.append((path, file_signature(path.stat())))
        except OSError as error:
            raise MediaError(f"No se puede leer el medio de la vista rápida. Archivo: {path.name}") from error
    return tuple(stamps)


class QuickPreview(QObject):
    ready = Signal(object, object)
    failed = Signal(str)
    changed = Signal()
    idle = Signal()
    window_seconds = 5
    max_segments = 3
    max_bytes = 48 * 1024 * 1024

    def __init__(self, parent):
        super().__init__(parent)
        self.jobs = Jobs(self, discard_cancelled=True)
        self.jobs.finished.connect(self._finished)
        self.session = None
        self.cleanup_deadline = None
        self.cleanup_timer = QTimer(self, interval=RETRY_INTERVAL_MS, singleShot=True)
        self.cleanup_timer.timeout.connect(self.idle)
        self.segments = OrderedDict()
        self.retired = set()
        self.revision = 0
        self.pending = self.running = None

    def request(self, tools, edit, position, autoplay, bounds=None):
        last_frame = round(edit.duration * edit.fps) - 1
        if last_frame < 0:
            return
        first = max(0, min(last_frame, math.floor(position * edit.fps + 1e-7))) / edit.fps
        bounds = bounds or preview_bounds(edit, first, min(first + self.window_seconds, edit.duration))
        request = PreviewRequest(tools, edit, self.revision, bounds, first, autoplay)
        if request == self.pending:
            return
        self.pending = request
        if self.jobs.cancel:
            self.jobs.cancel.set()
        else:
            self._start()
        self.changed.emit()

    def cancel(self):
        if self.pending is not None:
            self.pending = None
            if self.jobs.cancel is not None:
                self.jobs.cancel.set()
            self.changed.emit()

    def invalidate(self):
        self.cancel()
        self.revision += 1
        self.retired.update(entry.path for entry in self.segments.values())
        self.segments.clear()
        self._reap()

    def _start(self):
        request = self.pending
        try:
            if self.session is None:
                self.session = TemporarySession(prefix="mvs-vista-rapida-")
                self.cleanup_deadline = None
        except OSError as error:
            self.pending = None
            self.failed.emit(str(error))
            self.idle.emit()
            return
        self.running = request
        target = Path(self.session.name) / f"{uuid4().hex}.mp4"
        cache = dict(self.segments)

        def prepare(cancel, progress):
            stamp = _source_state(request.edit, cancel)
            key = (VERSION, request.revision, request.tools.ffmpeg, request.edit.dimensions(), request.bounds, stamp)
            cached = cache.get(key)
            if cached and cached.path.is_file():
                return key, cached, True
            try:
                export_mp4(request.tools, request.edit, target, cancel, progress,
                           preview=True, fragment=request.bounds)
                if stamp != _source_state(request.edit, cancel):
                    raise MediaError("Un medio cambió mientras se preparaba la vista rápida. Vuelve a intentarlo.")
                return key, CachedPreview(target, target.stat().st_size), False
            except Exception:
                target.unlink(missing_ok=True)
                raise

        self.jobs.start(prepare)

    def _finished(self, result, error):
        request, self.running = self.running, None
        if result is not None:
            key, entry, cached = result
            if request is not self.pending or error:
                if not cached:
                    self.retired.add(entry.path)
            else:
                self.segments[key] = entry
                self.segments.move_to_end(key)
                self.ready.emit(entry.path, request)
                for old in tuple(self.segments):
                    if old != key and old[-1] != key[-1]:
                        self.retired.add(self.segments.pop(old).path)
                while len(self.segments) > 1 and (len(self.segments) > self.max_segments or
                        sum(part.size for part in self.segments.values()) > self.max_bytes):
                    _, oldest = self.segments.popitem(last=False)
                    self.retired.add(oldest.path)
        if request is self.pending:
            self.pending = None
            if error and not isinstance(error, Cancelled):
                self.failed.emit(str(error))
        self._reap()
        if self.pending is not None:
            self._start()
        self.changed.emit()
        if self.jobs.cancel is None:
            self.idle.emit()

    def _reap(self):
        for path in tuple(self.retired):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                continue  # Se vuelve a intentar al cambiar de tramo o cerrar Qt.
            self.retired.remove(path)

    def cleanup(self):
        if self.cleanup_deadline is None:
            self.invalidate()
            self.cleanup_deadline = monotonic() + RETRY_SECONDS
        if self.session is None:
            return True
        error = self.session.cleanup()
        if self.session.path.exists():
            if monotonic() < self.cleanup_deadline:
                self.cleanup_timer.start()
                return False
            log_cleanup_failure(self.session.path, error)
        self.cleanup_timer.stop()
        self.session = None
        self.cleanup_deadline = None
        return True
