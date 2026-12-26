from collections import OrderedDict

from PySide6.QtCore import QObject, Signal

from ..managed_assets import file_signature
from ..media import Cancelled, MediaError
from ..waveforms import read_waveform
from .jobs import Jobs


class Waveforms(QObject):
    changed = Signal()
    idle = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.jobs = Jobs(self, discard_cancelled=True)
        self.jobs.finished.connect(self._finished)
        self.cache = OrderedDict()
        self.media = {}
        self.pending = {}
        self.loading = None
        self.tools = None
        self.stopping = False

    def prepare(self, tools, tracks):
        previous = self.media
        self.tools = tools
        self.pending = {}
        self.media = {}
        if tools is not None:
            sources = {(part.media.path, part.media.audio_index): part.media
                       for track in tracks for part in track.clips}
            for (path, audio_index), media in sources.items():
                try:
                    stamp = file_signature(path.stat())
                except OSError:
                    continue
                key = (tools, path, audio_index, stamp)
                self.media[(path, audio_index)] = key
                if key in self.cache:
                    self.cache.move_to_end(key)
                elif key != self.loading or self.jobs.cancel.is_set():
                    self.pending[key] = media
        if self.loading is not None and self.loading not in self.media.values():
            self.jobs.cancel.set()
        if self.media != previous:
            self.changed.emit()
        self._start()

    def get(self, path, audio_index=0):
        return self.cache.get(self.media.get((path, audio_index)))

    def _start(self):
        if self.jobs.cancel is not None or not self.pending or self.stopping:
            return
        self.loading = next(iter(self.pending))
        media = self.pending.pop(self.loading)
        tools = self.tools

        def work(cancel, _):
            try:
                return read_waveform(tools, media, cancel)
            except Cancelled:
                raise
            except (MediaError, OSError):
                return None

        self.jobs.start(work)

    def _finished(self, waveform, error):
        key, self.loading = self.loading, None
        if not isinstance(error, Cancelled):
            self.cache[key] = waveform
            if len(self.cache) > 64:
                self.cache.popitem(last=False)
        self.changed.emit()
        self._start()
        if self.jobs.cancel is None:
            self.idle.emit()

    def stop(self):
        self.stopping = True
        self.pending.clear()
        if self.jobs.cancel is not None:
            self.jobs.cancel.set()
