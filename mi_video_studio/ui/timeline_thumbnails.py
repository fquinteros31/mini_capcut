from collections import OrderedDict

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage

from ..managed_assets import file_signature
from ..media import Cancelled, MediaError
from ..thumbnails import read_thumbnail
from .jobs import Jobs


def _fingerprint(path):
    try:
        return file_signature(path.stat())
    except OSError:
        return None


class TimelineThumbnails(QObject):
    changed = Signal()
    idle = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.jobs = Jobs(self, discard_cancelled=True)
        self.jobs.finished.connect(self._loaded)
        self.timer = QTimer(self, singleShot=True, interval=120)
        self.timer.timeout.connect(self._start)
        self.cache = OrderedDict()
        self.pending = {}
        self.requested = ()
        self.scan_needed = False
        self.scanning = None
        self.loading = None
        self.stopping = False

    @staticmethod
    def _key(tools, clip):
        return tools, clip.media, 0 if clip.media.still else round(clip.start, 6)

    def prepare(self, tools, clips):
        self._prepare(self._key(tools, clip) for clip in clips if tools is not None)

    def prepare_media(self, tools, media):
        self._prepare((tools, item, 0) for item in media if tools is not None and item.has_video)

    def _prepare(self, requested):
        if self.stopping:
            return
        keys = tuple(dict.fromkeys(requested))
        if keys == self.requested and (self.jobs.cancel is not None or self.timer.isActive()):
            return
        self.requested = keys
        self.pending.clear()
        self.scan_needed = bool(keys)
        if (self.scanning is not None and self.scanning != keys
                or self.loading is not None and self.loading not in keys):
            self.jobs.cancel.set()
        if keys:
            self.timer.start()
        else:
            self.timer.stop()

    def get(self, tools, clip):
        cached = self.cache.get(self._key(tools, clip))
        return cached[1] if cached else None

    def get_media(self, tools, media):
        cached = self.cache.get((tools, media, 0))
        return cached[1] if cached else None

    def _start(self):
        if self.stopping or self.jobs.cancel is not None or self.timer.isActive():
            return
        if self.scan_needed:
            self.scan_needed = False
            self.scanning = self.requested
            paths = tuple(dict.fromkeys(media.path for _, media, _ in self.scanning))

            def scan(cancel, _):
                stamps = {}
                for path in paths:
                    if cancel.is_set():
                        raise Cancelled("Miniatura cancelada.")
                    stamps[path] = _fingerprint(path)
                return stamps

            self.jobs.start(scan)
            return
        if not self.pending:
            return
        self.loading = next(iter(self.pending))
        stamp = self.pending.pop(self.loading)
        tools, media, position = self.loading

        def work(cancel, _):
            try:
                data = read_thumbnail(tools, media, position, cancel)
                return (stamp, data) if _fingerprint(media.path) == stamp else None
            except Cancelled:
                raise
            except (OSError, MediaError):
                return None

        self.jobs.start(work)

    def _loaded(self, data, error):
        if self.scanning is not None:
            requested, self.scanning = self.scanning, None
            if not error and requested == self.requested and not self.stopping:
                invalid = [key for key, (stamp, _) in self.cache.items()
                           if key[1].path in data and data[key[1].path] != stamp]
                for key in invalid:
                    self.cache.pop(key)
                for key in requested:
                    stamp = data[key[1].path]
                    if key in self.cache:
                        self.cache.move_to_end(key)
                    elif stamp is not None:
                        self.pending[key] = stamp
                if invalid:
                    self.changed.emit()
        else:
            key, self.loading = self.loading, None
            if not error and data and not self.stopping:
                stamp, pixels = data
                image = QImage.fromData(pixels)
                if not image.isNull():
                    self.cache[key] = stamp, image
                    if len(self.cache) > 128:
                        self.cache.popitem(last=False)
                    self.changed.emit()
        self._start()
        if self.jobs.cancel is None:
            self.idle.emit()

    def stop(self):
        self.stopping = True
        self.timer.stop()
        self.requested = ()
        self.scan_needed = False
        self.pending.clear()
        if self.jobs.cancel is not None:
            self.jobs.cancel.set()
